"""
Edición de las ubicaciones de un lote (pantalla "Editar ubicaciones").

Reglas:
- Todo ocurre en una transacción, con bloqueo del lote y de sus ubicaciones.
- Manda la realidad física: la edición nunca se bloquea por reservas.
- Si una ubicación queda con menos piezas que sus reservas activas (LoteAsignado sin
  surtir), esas reservas se mueven a otras ubicaciones del mismo lote con piezas
  libres, primero a las que se crearon o aumentaron en esta edición (reubicación).
  Lo que no cabe se queda y se reporta para reasignar lote en la propuesta.
- "Eliminar" una ubicación con cualquier asignación (activa o ya surtida) no borra
  nada: la deja en 0 para conservar reservas e historial de surtido. Solo se borra
  la fila si nunca tuvo asignaciones.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Tuple

from django.db import transaction
from django.db.models import Sum

from .models import Lote, LoteUbicacion, MovimientoInventario, UbicacionAlmacen
from .pedidos_models import LoteAsignado

logger = logging.getLogger(__name__)

MOTIVO_AJUSTE = 'Ajuste de cantidad en ubicación {codigo} (Edición de ubicaciones)'
MOTIVO_NUEVA = 'Nueva ubicación {codigo} agregada (Edición de ubicaciones)'
MOTIVO_ELIMINADA = 'Ubicación {codigo} eliminada (Edición de ubicaciones)'
MOTIVO_CERO = 'Ubicación {codigo} puesta en 0 en lugar de eliminarse: tiene asignaciones de pedidos (Edición de ubicaciones)'


class EdicionInvalida(Exception):
    """La edición no se puede aplicar (no se guarda nada)."""


@dataclass
class ReservaMovida:
    folio: str
    cantidad: int
    origen: str
    destino: str


@dataclass
class ReservaSinCubrir:
    folio: str
    cantidad: int
    ubicacion: str


@dataclass
class ResultadoEdicion:
    agregadas: List[str] = field(default_factory=list)
    ya_asignadas: List[str] = field(default_factory=list)
    eliminadas: List[str] = field(default_factory=list)
    conservadas_en_cero: List[str] = field(default_factory=list)
    reservas_movidas: List[ReservaMovida] = field(default_factory=list)
    reservas_sin_cubrir: List[ReservaSinCubrir] = field(default_factory=list)


def reservado_activo_por_ubicacion(lote_ubicacion_ids: Iterable[int]) -> Dict[int, int]:
    """Reserva real (LoteAsignado sin surtir) por LoteUbicacion."""
    filas = (
        LoteAsignado.objects.filter(lote_ubicacion_id__in=list(lote_ubicacion_ids), surtido=False)
        .values('lote_ubicacion_id')
        .annotate(total=Sum('cantidad_asignada'))
    )
    return {f['lote_ubicacion_id']: int(f['total'] or 0) for f in filas}


def _folio(asignacion: LoteAsignado) -> str:
    solicitud = getattr(asignacion.item_propuesta.propuesta, 'solicitud', None)
    if not solicitud:
        return '-'
    pedido_ib = (getattr(solicitud, 'observaciones_solicitud', '') or '').strip()
    return f"{solicitud.folio} (IB {pedido_ib})" if pedido_ib else solicitud.folio


def _registrar(lote, tipo, cantidad, anterior, nueva, motivo, usuario):
    MovimientoInventario.objects.create(
        lote=lote,
        tipo_movimiento=tipo,
        cantidad=cantidad,
        cantidad_anterior=anterior,
        cantidad_nueva=nueva,
        motivo=motivo,
        usuario=usuario,
    )


def _mover_reserva(asignacion: LoteAsignado, destino: LoteUbicacion, cantidad: int) -> None:
    """
    Mueve `cantidad` de una asignación activa a otra ubicación del mismo lote.
    Si es toda la asignación, solo cambia su ubicación; si es una parte, la divide.
    Ajusta el campo denormalizado cantidad_reservada de ambas ubicaciones (el del lote
    no cambia: la reserva sigue en el mismo lote).
    """
    origen_id = asignacion.lote_ubicacion_id
    if cantidad == asignacion.cantidad_asignada:
        asignacion.lote_ubicacion = destino
        asignacion.save(update_fields=['lote_ubicacion'])
    else:
        asignacion.cantidad_asignada -= cantidad
        asignacion.save(update_fields=['cantidad_asignada'])
        nueva = LoteAsignado.objects.create(
            item_propuesta=asignacion.item_propuesta,
            lote_ubicacion=destino,
            cantidad_asignada=cantidad,
        )
        # Conserva la fecha original de la reserva (auto_now_add la pondría en ahora).
        LoteAsignado.objects.filter(pk=nueva.pk).update(fecha_asignacion=asignacion.fecha_asignacion)

    origen = LoteUbicacion.objects.get(pk=origen_id)
    origen.cantidad_reservada = max(0, origen.cantidad_reservada - cantidad)
    origen.save(update_fields=['cantidad_reservada'])
    destino.cantidad_reservada += cantidad
    destino.save(update_fields=['cantidad_reservada'])


def _reacomodar_reservas(
    ubicaciones: Dict[int, LoteUbicacion],
    preferidas: List[int],
    resultado: ResultadoEdicion,
) -> None:
    """Mueve reservas de ubicaciones sobre-reservadas a ubicaciones del mismo lote con piezas libres."""
    reservado = reservado_activo_por_ubicacion(ubicaciones.keys())
    libre = {lu_id: lu.cantidad - reservado.get(lu_id, 0) for lu_id, lu in ubicaciones.items()}

    def orden_destinos(excluir: int) -> List[int]:
        candidatos = [i for i in ubicaciones if i != excluir and libre[i] > 0]
        # Primero las que se crearon o aumentaron en esta edición, luego las de más piezas libres.
        return sorted(candidatos, key=lambda i: (i not in preferidas, -libre[i], i))

    for lu_id, lu in ubicaciones.items():
        exceso = reservado.get(lu_id, 0) - lu.cantidad
        if exceso <= 0:
            continue
        # Se mueven primero las reservas más recientes; las antiguas pueden tener picking impreso.
        asignaciones = list(
            LoteAsignado.objects.select_related('item_propuesta__propuesta__solicitud')
            .filter(lote_ubicacion_id=lu_id, surtido=False)
            .order_by('-fecha_asignacion')
        )
        for asignacion in asignaciones:
            if exceso <= 0:
                break
            por_mover = min(asignacion.cantidad_asignada, exceso)
            folio = _folio(asignacion)
            for destino_id in orden_destinos(lu_id):
                if por_mover <= 0:
                    break
                cantidad = min(por_mover, libre[destino_id])
                destino = ubicaciones[destino_id]
                _mover_reserva(asignacion, destino, cantidad)
                libre[destino_id] -= cantidad
                libre[lu_id] += cantidad
                por_mover -= cantidad
                exceso -= cantidad
                resultado.reservas_movidas.append(
                    ReservaMovida(folio, cantidad, lu.ubicacion.codigo, destino.ubicacion.codigo)
                )
                asignacion.refresh_from_db()
            if por_mover > 0:
                resultado.reservas_sin_cubrir.append(ReservaSinCubrir(folio, por_mover, lu.ubicacion.codigo))
                exceso -= por_mover


def aplicar_edicion_ubicaciones(
    lote_id: int,
    cantidades: Dict[int, int],
    nuevas: List[Tuple[int, int]],
    eliminar_ids: Iterable[int],
    usuario,
) -> ResultadoEdicion:
    """
    Aplica la edición completa o nada.

    cantidades: {lote_ubicacion_id: cantidad_nueva} de ubicaciones existentes.
    nuevas: [(ubicacion_almacen_id, cantidad)] para agregar.
    eliminar_ids: LoteUbicacion a quitar del lote.
    """
    resultado = ResultadoEdicion()
    eliminar_ids = {int(i) for i in eliminar_ids}

    with transaction.atomic():
        lote = Lote.objects.select_for_update().get(pk=lote_id)
        ubicaciones = {
            lu.id: lu
            for lu in LoteUbicacion.objects.select_for_update()
            .select_related('ubicacion')
            .filter(lote=lote)
            .order_by('id')
        }
        originales = {i: lu.cantidad for i, lu in ubicaciones.items()}

        # Candado existente: la suma no puede superar la cantidad total del lote.
        total = sum(
            (cantidades.get(i, lu.cantidad) if i not in eliminar_ids else 0)
            for i, lu in ubicaciones.items()
        ) + sum(c for _, c in nuevas)
        if total > lote.cantidad_disponible:
            raise EdicionInvalida(
                f"La suma de las cantidades ({total}) no puede superar la cantidad total "
                f"del lote ({lote.cantidad_disponible} unidades)."
            )

        preferidas: List[int] = []

        # 1. Cantidades de ubicaciones existentes (eliminar = poner en 0 primero).
        for lu_id, lu in ubicaciones.items():
            nueva = 0 if lu_id in eliminar_ids else cantidades.get(lu_id)
            if nueva is None or nueva == lu.cantidad:
                continue
            if nueva < 0:
                raise EdicionInvalida(f"Cantidad negativa en la ubicación {lu.ubicacion.codigo}.")
            anterior = lu.cantidad
            if lu_id not in eliminar_ids:
                _registrar(
                    lote, 'AJUSTE_POSITIVO' if nueva > anterior else 'AJUSTE_NEGATIVO',
                    abs(nueva - anterior), anterior, nueva,
                    MOTIVO_AJUSTE.format(codigo=lu.ubicacion.codigo), usuario,
                )
            if nueva > anterior:
                preferidas.append(lu_id)
            lu.cantidad = nueva
            lu.save(update_fields=['cantidad', 'fecha_actualizacion'])

        # 2. Ubicaciones nuevas.
        for ubicacion_id, cantidad in nuevas:
            ubicacion = UbicacionAlmacen.objects.filter(pk=ubicacion_id).first()
            if ubicacion is None:
                raise EdicionInvalida("Una de las ubicaciones nuevas no existe.")
            if any(lu.ubicacion_id == ubicacion.id for lu in ubicaciones.values()):
                resultado.ya_asignadas.append(ubicacion.codigo)
                continue
            lu = LoteUbicacion.objects.create(
                lote=lote, ubicacion=ubicacion, cantidad=cantidad, usuario_asignacion=usuario,
            )
            ubicaciones[lu.id] = lu
            preferidas.append(lu.id)
            _registrar(lote, 'AJUSTE_POSITIVO', cantidad, 0, cantidad,
                       MOTIVO_NUEVA.format(codigo=ubicacion.codigo), usuario)
            resultado.agregadas.append(ubicacion.codigo)

        # 3. Reservas que quedaron sin piezas en su ubicación.
        _reacomodar_reservas(ubicaciones, preferidas, resultado)

        # 4. Eliminar: solo si la ubicación nunca tuvo asignaciones.
        con_asignaciones = set(
            LoteAsignado.objects.filter(lote_ubicacion_id__in=eliminar_ids)
            .values_list('lote_ubicacion_id', flat=True)
        )
        for lu_id in sorted(eliminar_ids):
            lu = ubicaciones.get(lu_id)
            if lu is None:
                continue
            cantidad_original = originales.get(lu_id, 0)
            if lu_id in con_asignaciones:
                if cantidad_original:
                    _registrar(lote, 'AJUSTE_NEGATIVO', cantidad_original, cantidad_original, 0,
                               MOTIVO_CERO.format(codigo=lu.ubicacion.codigo), usuario)
                resultado.conservadas_en_cero.append(lu.ubicacion.codigo)
                continue
            _registrar(lote, 'AJUSTE_NEGATIVO', cantidad_original, cantidad_original, 0,
                       MOTIVO_ELIMINADA.format(codigo=lu.ubicacion.codigo), usuario)
            resultado.eliminadas.append(lu.ubicacion.codigo)
            lu.delete()

        lote.sincronizar_cantidad_disponible()

    if resultado.reservas_movidas or resultado.reservas_sin_cubrir:
        logger.info(
            "Edición de ubicaciones lote %s por %s: reservas movidas=%s, sin cubrir=%s",
            lote_id, getattr(usuario, 'username', usuario),
            [(r.folio, r.cantidad, r.origen, r.destino) for r in resultado.reservas_movidas],
            [(r.folio, r.cantidad, r.ubicacion) for r in resultado.reservas_sin_cubrir],
        )
    return resultado
