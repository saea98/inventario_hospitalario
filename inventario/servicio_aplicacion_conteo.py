"""
Aplicación del conteo físico a las existencias (fase 5).

Flujo por almacén:
1. Cerrar el conteo del almacén: la app deja de aceptar capturas.
2. Simular: lista de cambios que haría la aplicación, sin escribir nada.
3. Aplicar: en una sola transacción, con el almacén congelado.
4. Revertir (si hizo falta): regresa cada existencia a lo que había, mientras el
   almacén siga congelado.

Reglas de la aplicación (decididas para el conteo inicial 2027):
- Solo cambian las ubicaciones con todas sus vueltas terminadas. En ellas, cada
  CNIS + lote queda con la cantidad de la última vuelta; lo que el sistema tenía
  y nadie encontró queda en 0. Las ubicaciones pendientes no cambian (para
  aplicar con pendientes hay que confirmarlo).
- Un lote contado que el sistema no tenía en esa ubicación se agrega a ella: se
  usa el lote existente (primero el de este almacén) o, si no existe en ningún
  lado, se crea.
- Cada cambio deja un movimiento AJUSTE_POSITIVO / AJUSTE_NEGATIVO con
  documento CONTEO:<aplicación>.
- Reservas: si una ubicación queda con menos piezas que sus reservas activas,
  se mueven a otras ubicaciones del mismo lote (como la edición de ubicaciones);
  lo que no cabe se reporta.
"""
import logging
import re
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from datetime import date
from decimal import Decimal
from typing import Optional

from django.db import transaction
from django.utils import timezone

from .conteo_campana_models import (
    AplicacionConteo, AplicacionConteoDetalle, CampanaAlmacen, CampanaConteo, UbicacionVuelta, normalizar_lote,
)
from .servicio_conteo_campana import ConteoInvalido
from . import servicio_supervision_conteo as ss

logger = logging.getLogger(__name__)

ROLES_APLICACION = ('Administrador', 'Supervisión')


def puede_aplicar(user) -> bool:
    if not user or not user.is_authenticated:
        return False
    if user.is_superuser or user.has_perm('inventario.aplicar_campana_conteo'):
        return True
    return user.groups.filter(name__in=ROLES_APLICACION).exists()


def _campana_almacen(campana, almacen, bloquear=False) -> CampanaAlmacen:
    qs = CampanaAlmacen.objects.filter(campana=campana, almacen=almacen)
    if bloquear:
        qs = qs.select_for_update()
    ca = qs.first()
    if not ca or not ca.iniciado:
        raise ConteoInvalido('El almacén no está iniciado en la campaña.')
    return ca


def aplicacion_activa(campana, almacen) -> Optional[AplicacionConteo]:
    return AplicacionConteo.objects.filter(campana=campana, almacen=almacen, fecha_reversa__isnull=True).first()


# ---------------------------------------------------------------- cierre del conteo

def vueltas_en_curso(campana, almacen) -> list:
    return list(UbicacionVuelta.objects.filter(campana=campana, ubicacion__almacen=almacen, fecha_cierre__isnull=True)
                .select_related('ubicacion', 'usuario').order_by('ubicacion__codigo'))


def cerrar_conteo(campana, almacen, usuario) -> CampanaAlmacen:
    """Termina el conteo del almacén: la app ya no acepta capturas ni tomar ubicaciones."""
    if not ss.puede_supervisar(usuario):
        raise PermissionError('Solo un supervisor o administrador puede cerrar el conteo.')
    if campana.estado != CampanaConteo.EN_CONTEO:
        raise ConteoInvalido(f'La campaña «{campana}» no está en conteo.')
    with transaction.atomic():
        ca = _campana_almacen(campana, almacen, bloquear=True)
        if ca.cerrado:
            raise ConteoInvalido('El conteo de este almacén ya está cerrado.')
        abiertas = vueltas_en_curso(campana, almacen)
        if abiertas:
            ejemplos = ', '.join(f'{v.ubicacion.codigo} (vuelta {v.vuelta}, {v.usuario.username})' for v in abiertas[:5])
            raise ConteoInvalido(
                f'Hay {len(abiertas)} vuelta(s) en curso: {ejemplos}. Que las terminen o libéralas antes de cerrar.')
        ca.fecha_cierre = timezone.now()
        ca.cerrado_por = usuario
        ca.save(update_fields=['fecha_cierre', 'cerrado_por'])
    logger.warning('Conteo %s: %s cerró el conteo del almacén %s', campana, usuario, almacen)
    return ca


def reabrir_conteo(campana, almacen, usuario) -> CampanaAlmacen:
    if not ss.puede_supervisar(usuario):
        raise PermissionError('Solo un supervisor o administrador puede reabrir el conteo.')
    with transaction.atomic():
        ca = _campana_almacen(campana, almacen, bloquear=True)
        if not ca.cerrado:
            raise ConteoInvalido('El conteo de este almacén no está cerrado.')
        if aplicacion_activa(campana, almacen):
            raise ConteoInvalido('El conteo ya se aplicó; revierte la aplicación antes de reabrirlo.')
        ca.fecha_cierre = None
        ca.cerrado_por = None
        ca.save(update_fields=['fecha_cierre', 'cerrado_por'])
    logger.warning('Conteo %s: %s reabrió el conteo del almacén %s', campana, usuario, almacen)
    return ca


# ---------------------------------------------------------------- simulación

@dataclass
class Cambio:
    ubicacion_id: int
    ubicacion_codigo: str
    producto_id: int
    clave_cnis: str
    descripcion: str
    numero_lote: str
    lote_id: Optional[int]          # None: hay que crear el lote
    lote_ubicacion_id: Optional[int]  # None: hay que agregar el lote a la ubicación
    anterior: int                   # existencia actual en la ubicación
    nueva: int
    sistema_foto: Optional[int]
    estado_conteo: str
    caducidad: Optional[date] = None
    fabricacion: Optional[date] = None
    lote_de_otro_almacen: str = ''
    reservado: int = 0

    @property
    def diferencia(self) -> int:
        return self.nueva - self.anterior

    @property
    def accion(self) -> str:
        if self.lote_id is None:
            return 'Crear lote'
        if self.lote_ubicacion_id is None:
            return 'Agregar a la ubicación'
        return 'Ajustar'

    @property
    def cambio_desde_foto(self) -> bool:
        return self.sistema_foto is not None and self.lote_ubicacion_id is not None and self.anterior != self.sistema_foto


@dataclass
class Plan:
    cambios: list = field(default_factory=list)
    sin_cambio: int = 0
    filas_pendientes: int = 0
    ubicaciones_pendientes: list = field(default_factory=list)
    caducidades_distintas: int = 0
    vueltas_distintas: int = 0

    @property
    def piezas_mas(self) -> int:
        return sum(c.diferencia for c in self.cambios if c.diferencia > 0)

    @property
    def piezas_menos(self) -> int:
        return -sum(c.diferencia for c in self.cambios if c.diferencia < 0)

    @property
    def lotes_nuevos(self) -> int:
        return len({(c.producto_id, normalizar_lote(c.numero_lote)) for c in self.cambios if c.lote_id is None})

    @property
    def con_reserva_en_riesgo(self) -> list:
        return [c for c in self.cambios if c.reservado > c.nueva]

    @property
    def cambios_desde_foto(self) -> list:
        return [c for c in self.cambios if c.cambio_desde_foto]

    def resumen(self) -> dict:
        return {
            'cambios': len(self.cambios),
            'sin_cambio': self.sin_cambio,
            'piezas_mas': self.piezas_mas,
            'piezas_menos': self.piezas_menos,
            'lotes_nuevos': self.lotes_nuevos,
            'agregados_a_ubicacion': sum(1 for c in self.cambios if c.accion == 'Agregar a la ubicación'),
            'puestos_en_cero': sum(1 for c in self.cambios if c.nueva == 0),
            'filas_pendientes': self.filas_pendientes,
            'ubicaciones_pendientes': len(self.ubicaciones_pendientes),
            'reservas_en_riesgo': len(self.con_reserva_en_riesgo),
            'cambios_desde_foto': len(self.cambios_desde_foto),
            'caducidades_distintas': self.caducidades_distintas,
            'vueltas_distintas': self.vueltas_distintas,
        }


def _patron_lote(numero) -> str:
    norm = normalizar_lote(numero)
    if norm == 'S/L':
        return r'^\s*S/L\s*$'
    return r'^\s*0*' + re.escape(norm) + r'\s*$'


def _lote_para_fila(fila, almacen):
    """Lote del sistema para un lote contado que no estaba en la foto: (lote, nombre de otro almacén)."""
    from .models import Lote

    candidatos = list(Lote.objects.filter(producto_id=fila.producto_id, numero_lote__iregex=_patron_lote(fila.numero_lote))
                      .select_related('almacen').order_by('-fecha_recepcion'))
    if not candidatos:
        return None, ''
    for lote in candidatos:
        if lote.almacen_id == almacen.pk:
            return lote, ''
    lote = next((l for l in candidatos if l.pk == fila.lote_linea_id), candidatos[0])
    return lote, (lote.almacen.nombre if lote.almacen else 'sin almacén')


def simular(campana, almacen) -> Plan:
    from .models import LoteUbicacion
    from .servicio_ubicaciones import reservado_activo_por_ubicacion

    plan = Plan()
    filas = ss.diferencias(campana, almacen)
    lus = {(lu.lote_id, lu.ubicacion_id): lu for lu in LoteUbicacion.objects.filter(ubicacion__almacen=almacen)}
    pendientes = set()
    for f in filas:
        if f.estado == ss.PENDIENTE:
            plan.filas_pendientes += 1
            pendientes.add(f.ubicacion_codigo)
            continue
        if f.estado == ss.DIFIERE_VUELTAS:
            plan.vueltas_distintas += 1
        if f.caducidad_distinta:
            plan.caducidades_distintas += 1
        otro_almacen = ''
        if f.lotes_foto:
            # Toda la cantidad contada va al primer lote; los repetidos (con ceros) quedan en 0.
            destinos = [(f.lotes_foto[0][0], f.final)] + [(lid, 0) for lid, _ in f.lotes_foto[1:]]
        else:
            if not f.final:
                continue
            lote, otro_almacen = _lote_para_fila(f, almacen)
            destinos = [(lote.pk if lote else None, f.final)]
        foto_por_lote = dict(f.lotes_foto)
        for lote_id, nueva in destinos:
            lu = lus.get((lote_id, f.ubicacion_id)) if lote_id else None
            anterior = lu.cantidad if lu else 0
            if nueva == anterior:
                plan.sin_cambio += 1
                continue
            plan.cambios.append(Cambio(
                ubicacion_id=f.ubicacion_id, ubicacion_codigo=f.ubicacion_codigo, producto_id=f.producto_id,
                clave_cnis=f.clave_cnis, descripcion=f.descripcion, numero_lote=f.numero_lote,
                lote_id=lote_id, lote_ubicacion_id=lu.pk if lu else None, anterior=anterior, nueva=nueva,
                sistema_foto=foto_por_lote.get(lote_id), estado_conteo=f.tipo, caducidad=f.caducidad_conteo,
                lote_de_otro_almacen=otro_almacen,
            ))
    reservado = reservado_activo_por_ubicacion([c.lote_ubicacion_id for c in plan.cambios if c.lote_ubicacion_id])
    for c in plan.cambios:
        c.reservado = reservado.get(c.lote_ubicacion_id, 0)
    # También las ubicaciones con vueltas a medias en las que no se capturó nada.
    for ubicacion_id, vueltas in ss._vueltas_por_ubicacion(campana, almacen).items():
        if ss.estado_ubicacion(vueltas, campana.vueltas) != ss.COMPLETA:
            pendientes.add(vueltas[0].ubicacion.codigo)
    plan.ubicaciones_pendientes = sorted(pendientes)
    # Fabricación capturada (etiqueta IMSS) para los lotes que se crean.
    if any(c.lote_id is None for c in plan.cambios):
        from .conteo_campana_models import LineaConteo
        fab = {
            (l.ubicacion_id, l.producto_id, l.numero_lote_normalizado): l.fecha_fabricacion
            for l in LineaConteo.objects.filter(campana=campana, ubicacion__almacen=almacen, fecha_fabricacion__isnull=False)
        }
        for c in plan.cambios:
            if c.lote_id is None:
                c.fabricacion = fab.get((c.ubicacion_id, c.producto_id, normalizar_lote(c.numero_lote)))
    plan.cambios.sort(key=lambda c: (c.ubicacion_codigo, c.clave_cnis, c.numero_lote))
    return plan


# ---------------------------------------------------------------- aplicación

def _motivo(campana, ubicacion_codigo, texto='') -> str:
    return f'Conteo físico «{campana.nombre}», ubicación {ubicacion_codigo}{texto}'


def _registrar(lote, anterior, nueva, motivo, documento, usuario):
    from .models import MovimientoInventario
    if anterior == nueva:
        return
    MovimientoInventario.objects.create(
        lote=lote, tipo_movimiento='AJUSTE_POSITIVO' if nueva > anterior else 'AJUSTE_NEGATIVO',
        cantidad=abs(nueva - anterior), cantidad_anterior=anterior, cantidad_nueva=nueva,
        motivo=motivo, documento_referencia=documento, usuario=usuario,
    )


def _crear_lote(cambio: Cambio, almacen, usuario):
    from .models import Lote

    # Si otro cambio de esta misma aplicación ya lo creó, se reutiliza.
    existente = Lote.objects.filter(producto_id=cambio.producto_id,
                                    numero_lote__iregex=_patron_lote(cambio.numero_lote)).first()
    if existente:
        return existente, False
    previo = (Lote.objects.filter(producto_id=cambio.producto_id, precio_unitario__gt=0)
              .order_by('-fecha_recepcion').values_list('precio_unitario', flat=True).first())
    lote = Lote.objects.create(
        numero_lote=cambio.numero_lote.strip().upper()[:50], producto_id=cambio.producto_id,
        institucion=almacen.institucion, almacen=almacen,
        cantidad_inicial=cambio.nueva, cantidad_disponible=cambio.nueva,
        precio_unitario=previo or Decimal('0.01'), valor_total=Decimal('0.01'),
        fecha_recepcion=timezone.localdate(), fecha_caducidad=cambio.caducidad,
        fecha_fabricacion=cambio.fabricacion, fuente_datos='Conteo físico',
        observaciones=f'Creado al aplicar el conteo físico (encontrado en {cambio.ubicacion_codigo}).',
        creado_por=usuario,
    )
    return lote, True


def _reacomodar_si_falta(lote_ids, preferidas: dict, conocidas) -> tuple:
    """Reacomoda solo los lotes que recibieron reservas después de aplicar y ya no caben.
    Lo demás queda exactamente como el respaldo (aunque viniera sobre-reservado)."""
    from .models import LoteUbicacion
    from .pedidos_models import LoteAsignado
    from .servicio_ubicaciones import reservado_activo_por_ubicacion

    lote_ids = set(LoteAsignado.objects.filter(lote_ubicacion__lote_id__in=lote_ids, surtido=False)
                   .exclude(pk__in=conocidas).values_list('lote_ubicacion__lote_id', flat=True))
    if not lote_ids:
        return [], []
    lus = dict(LoteUbicacion.objects.filter(lote_id__in=lote_ids).values_list('pk', 'cantidad'))
    reservado = reservado_activo_por_ubicacion(lus)
    faltan = set(LoteUbicacion.objects.filter(
        pk__in=[pk for pk, r in reservado.items() if r > lus[pk]]).values_list('lote_id', flat=True))
    if not faltan:
        return [], []
    return _reacomodar(faltan, preferidas)


def _reacomodar(lote_ids, preferidas: dict) -> tuple:
    """Mueve reservas que se quedaron sin piezas; sincroniza el total de cada lote."""
    from .models import Lote, LoteUbicacion
    from .servicio_ubicaciones import ResultadoEdicion, _reacomodar_reservas

    resultado = ResultadoEdicion()
    for lote_id in sorted(lote_ids):
        lote = Lote.objects.select_for_update().get(pk=lote_id)
        ubicaciones = {lu.id: lu for lu in LoteUbicacion.objects.select_for_update().select_related('ubicacion')
                       .filter(lote=lote).order_by('id')}
        _reacomodar_reservas(ubicaciones, preferidas.get(lote_id, []), resultado)
        lote.sincronizar_cantidad_disponible()
    movidas = [asdict(r) for r in resultado.reservas_movidas]
    sin_cubrir = [asdict(r) for r in resultado.reservas_sin_cubrir]
    return movidas, sin_cubrir


def _respaldo(lote_ids) -> dict:
    """Lo que la aplicación puede mover además de las cantidades: reservas activas, el reservado
    de cada ubicación y el total de cada lote (aunque viniera descuadrado)."""
    from .models import Lote, LoteUbicacion
    from .pedidos_models import LoteAsignado

    lote_ids = sorted(lote_ids)
    return {
        # Las llaves de reservas y partidas pueden ser UUID: se guardan como texto.
        'asignaciones': [[str(pk), lu, cant, str(partida)] for pk, lu, cant, partida in LoteAsignado.objects.filter(
            lote_ubicacion__lote_id__in=lote_ids, surtido=False).order_by('pk')
            .values_list('pk', 'lote_ubicacion_id', 'cantidad_asignada', 'item_propuesta_id')],
        'reservado': [list(r) for r in LoteUbicacion.objects.filter(lote_id__in=lote_ids)
                      .values_list('pk', 'cantidad_reservada')],
        'disponible': [list(r) for r in Lote.objects.filter(pk__in=lote_ids).values_list('pk', 'cantidad_disponible')],
    }


def _restaurar_respaldo(respaldo: dict, avisos: list):
    """Regresa reservas, reservado y totales de lote a lo guardado al aplicar."""
    from .models import Lote, LoteUbicacion
    from .pedidos_models import LoteAsignado

    LoteAsignado.objects.filter(pk__in=respaldo.get('asignaciones_creadas', []), surtido=False).delete()
    for pk, lu_id, cantidad, _partida in respaldo.get('asignaciones', []):
        n = LoteAsignado.objects.filter(pk=pk, surtido=False).update(lote_ubicacion_id=lu_id, cantidad_asignada=cantidad)
        if not n:
            avisos.append(f'La reserva {pk} ya no está activa; no se regresó.')
    for pk, reservada in respaldo.get('reservado', []):
        LoteUbicacion.objects.filter(pk=pk).update(cantidad_reservada=reservada)
    for pk, disponible in respaldo.get('disponible', []):
        Lote.objects.filter(pk=pk).update(cantidad_disponible=disponible)


def aplicar(campana, almacen, usuario, incluir_pendientes: bool = False) -> AplicacionConteo:
    from .models import Lote, LoteUbicacion
    from .pedidos_models import LoteAsignado
    from .servicio_congelamiento import almacen_congelado, permitir_movimientos_en_congelamiento

    if not puede_aplicar(usuario):
        raise PermissionError('Solo un supervisor o administrador puede aplicar el conteo.')
    if campana.estado not in (CampanaConteo.EN_CONTEO, CampanaConteo.APLICADA):
        raise ConteoInvalido(f'La campaña «{campana}» no está en conteo.')
    if not almacen_congelado(almacen.pk):
        raise ConteoInvalido('El almacén debe seguir congelado para aplicar el conteo.')

    with transaction.atomic(), permitir_movimientos_en_congelamiento():
        ca = _campana_almacen(campana, almacen, bloquear=True)
        if not ca.cerrado:
            raise ConteoInvalido('Primero cierra el conteo del almacén.')
        if aplicacion_activa(campana, almacen):
            raise ConteoInvalido('El conteo de este almacén ya está aplicado.')
        plan = simular(campana, almacen)
        if plan.ubicaciones_pendientes and not incluir_pendientes:
            raise ConteoInvalido(
                f'Hay {len(plan.ubicaciones_pendientes)} ubicación(es) sin sus vueltas completas. '
                'Termínalas o confirma que se apliquen sin cambiar esas ubicaciones.')

        respaldo = _respaldo({c.lote_id for c in plan.cambios if c.lote_id})
        ap = AplicacionConteo.objects.create(
            campana=campana, almacen=almacen, usuario=usuario, incluyo_pendientes=bool(plan.ubicaciones_pendientes))
        documento = f'CONTEO:{ap.pk}'
        preferidas = defaultdict(list)
        lotes_tocados = set()
        for c in plan.cambios:
            lote_creado = False
            if c.lote_id is None:
                lote, lote_creado = _crear_lote(c, almacen, usuario)
            else:
                lote = Lote.objects.get(pk=c.lote_id)
            lu = LoteUbicacion.objects.select_for_update().filter(lote=lote, ubicacion_id=c.ubicacion_id).first()
            creada = lu is None
            anterior = 0 if creada else lu.cantidad
            if creada:
                lu = LoteUbicacion.objects.create(
                    lote=lote, ubicacion_id=c.ubicacion_id, cantidad=c.nueva, usuario_asignacion=usuario)
            elif anterior != c.nueva:
                lu.cantidad = c.nueva
                lu.save(update_fields=['cantidad', 'fecha_actualizacion'])
            texto = ' (no encontrado)' if c.nueva == 0 else ''
            _registrar(lote, anterior, c.nueva, _motivo(campana, c.ubicacion_codigo, texto), documento, usuario)
            AplicacionConteoDetalle.objects.create(
                aplicacion=ap, ubicacion_id=c.ubicacion_id, lote=lote, lote_ubicacion=lu,
                clave_cnis=c.clave_cnis, numero_lote=lote.numero_lote, cantidad_anterior=anterior,
                cantidad_nueva=c.nueva, lote_creado=lote_creado, lote_ubicacion_creada=creada,
            )
            if c.nueva > anterior:
                preferidas[lote.pk].append(lu.pk)
            lotes_tocados.add(lote.pk)

        movidas, sin_cubrir = _reacomodar(lotes_tocados, preferidas)
        # Asignaciones que nacieron al dividir una reserva movida (misma partida de la propuesta).
        antes = {a[0] for a in respaldo['asignaciones']}
        partidas = {a[3] for a in respaldo['asignaciones']}
        respaldo['asignaciones_creadas'] = [str(pk) for pk in
            LoteAsignado.objects.filter(lote_ubicacion__lote_id__in=lotes_tocados, surtido=False,
                                        item_propuesta_id__in=partidas)
            .exclude(pk__in=antes).values_list('pk', flat=True)]
        ap.resumen = {**plan.resumen(), 'reservas_movidas': movidas, 'reservas_sin_cubrir': sin_cubrir,
                      'ubicaciones_pendientes_lista': plan.ubicaciones_pendientes[:500]}
        ap.respaldo = respaldo
        ap.save(update_fields=['resumen', 'respaldo'])

        if not CampanaAlmacen.objects.filter(campana=campana, fecha_inicio__isnull=False).exclude(
                almacen_id__in=AplicacionConteo.objects.filter(campana=campana, fecha_reversa__isnull=True)
                .values('almacen_id')).exists():
            campana.estado = CampanaConteo.APLICADA
            campana.fecha_cierre = timezone.now()
            campana.cerrada_por = usuario
            campana.save(update_fields=['estado', 'fecha_cierre', 'cerrada_por'])

    logger.warning('Conteo %s aplicado en %s por %s: %s', campana, almacen, usuario,
                   {k: v for k, v in ap.resumen.items() if not isinstance(v, list)})
    return ap


# ---------------------------------------------------------------- reversa

def revertir(aplicacion: AplicacionConteo, usuario, motivo: str) -> dict:
    """Regresa cada existencia a lo que había antes de aplicar. Solo con el almacén todavía congelado."""
    from .models import Lote, LoteUbicacion
    from .pedidos_models import LoteAsignado
    from .servicio_congelamiento import almacen_congelado, permitir_movimientos_en_congelamiento

    if not puede_aplicar(usuario):
        raise PermissionError('Solo un supervisor o administrador puede revertir la aplicación.')
    motivo = (motivo or '').strip()
    if not motivo:
        raise ConteoInvalido('Escribe el motivo de la reversa.')
    if not almacen_congelado(aplicacion.almacen_id):
        raise ConteoInvalido('El almacén ya se liberó: hubo movimientos después de aplicar y no se puede revertir.')

    campana = aplicacion.campana
    avisos = []
    with transaction.atomic(), permitir_movimientos_en_congelamiento():
        ap = AplicacionConteo.objects.select_for_update().get(pk=aplicacion.pk)
        if not ap.activa:
            raise ConteoInvalido('Esta aplicación ya se revirtió.')
        documento = f'CONTEO:{ap.pk}:REVERSA'
        lotes_tocados = set()
        preferidas = defaultdict(list)
        borrar_lotes = set()
        creadas = []
        for d in ap.detalles.select_related('ubicacion').order_by('-id'):
            lu = LoteUbicacion.objects.select_for_update().filter(pk=d.lote_ubicacion_id).first() \
                if d.lote_ubicacion_id else None
            if lu is None:
                avisos.append(f'{d.clave_cnis} lote {d.numero_lote} en {d.ubicacion.codigo}: la ubicación ya no existe.')
                continue
            actual = lu.cantidad
            if actual != d.cantidad_nueva:
                avisos.append(f'{d.clave_cnis} lote {d.numero_lote} en {d.ubicacion.codigo}: tenía {actual}, '
                              f'no {d.cantidad_nueva}; se regresa a {d.cantidad_anterior}.')
            texto = f' (reversa: {motivo})'
            _registrar(lu.lote, actual, d.cantidad_anterior, _motivo(campana, d.ubicacion.codigo, texto), documento, usuario)
            lu.cantidad = d.cantidad_anterior
            lu.save(update_fields=['cantidad', 'fecha_actualizacion'])
            if d.lote_ubicacion_creada:
                creadas.append(lu.pk)
            if d.cantidad_anterior > actual:
                preferidas[lu.lote_id].append(lu.pk)
            lotes_tocados.add(d.lote_id)
            if d.lote_creado:
                borrar_lotes.add(d.lote_id)

        # Reservas, reservado y totales exactamente como estaban; luego se quita lo que creó la aplicación.
        _restaurar_respaldo(ap.respaldo, avisos)
        for lu in LoteUbicacion.objects.filter(pk__in=creadas):
            if lu.cantidad == 0 and not LoteAsignado.objects.filter(lote_ubicacion=lu).exists():
                lu.delete()
        # Solo si se hicieron reservas nuevas después de aplicar puede faltar lugar: se reacomodan.
        conocidas = {a[0] for a in ap.respaldo.get('asignaciones', [])} | set(ap.respaldo.get('asignaciones_creadas', []))
        movidas, sin_cubrir = _reacomodar_si_falta(lotes_tocados - borrar_lotes, preferidas, conocidas)
        for lote_id in borrar_lotes:
            if not LoteUbicacion.objects.filter(lote_id=lote_id).exists():
                Lote.objects.filter(pk=lote_id).delete()
            else:
                Lote.objects.get(pk=lote_id).sincronizar_cantidad_disponible()
                avisos.append(f'El lote creado {lote_id} se conservó: tiene ubicaciones con reservas.')

        ap.fecha_reversa = timezone.now()
        ap.revertida_por = usuario
        ap.motivo_reversa = motivo[:255]
        ap.resumen = {**ap.resumen, 'reversa': {'avisos': avisos, 'reservas_movidas': movidas,
                                                'reservas_sin_cubrir': sin_cubrir}}
        ap.save(update_fields=['fecha_reversa', 'revertida_por', 'motivo_reversa', 'resumen'])
        if campana.estado == CampanaConteo.APLICADA:
            campana.estado = CampanaConteo.EN_CONTEO
            campana.fecha_cierre = None
            campana.cerrada_por = None
            campana.save(update_fields=['estado', 'fecha_cierre', 'cerrada_por'])

    logger.warning('Conteo %s: aplicación %s en %s revertida por %s (%s). Avisos: %s',
                   campana, aplicacion.pk, aplicacion.almacen, usuario, motivo, avisos)
    return {'avisos': avisos, 'reservas_movidas': movidas, 'reservas_sin_cubrir': sin_cubrir}


# ---------------------------------------------------------------- Excel de la simulación

def excel_simulacion(campana, almacen, plan: Plan) -> bytes:
    from io import BytesIO

    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    ws = wb.active
    ws.title = 'Cambios'
    ws.append(['Ubicación', 'Clave CNIS', 'Descripción', 'Lote', 'Acción', 'Actual', 'Nueva', 'Diferencia',
               'Foto del sistema', 'Conteo', 'Reservado', 'Lote de otro almacén', 'Caducidad capturada'])
    for c in ws[1]:
        c.font = Font(bold=True, color='FFFFFF')
        c.fill = PatternFill('solid', fgColor='0F766E')
    for c in plan.cambios:
        ws.append([c.ubicacion_codigo, c.clave_cnis, c.descripcion[:200], c.numero_lote, c.accion, c.anterior,
                   c.nueva, c.diferencia, c.sistema_foto, c.estado_conteo, c.reservado or None,
                   c.lote_de_otro_almacen or None, c.caducidad])
        ws.cell(ws.max_row, 13).number_format = 'DD/MM/YYYY'
    for i, ancho in enumerate([14, 18, 50, 14, 20, 10, 10, 11, 10, 22, 10, 18, 14], start=1):
        ws.column_dimensions[get_column_letter(i)].width = ancho
    ws.freeze_panes = 'A2'
    ws.auto_filter.ref = ws.dimensions

    r = wb.create_sheet('Resumen')
    r.append(['Campaña', campana.nombre])
    r.append(['Almacén', almacen.nombre])
    r.append(['Simulación', timezone.localtime().strftime('%d/%m/%Y %H:%M')])
    r.append([])
    etiquetas = {
        'cambios': 'Existencias que cambian', 'sin_cambio': 'Claves sin cambio', 'piezas_mas': 'Piezas que se suman',
        'piezas_menos': 'Piezas que se restan', 'lotes_nuevos': 'Lotes que se crean',
        'agregados_a_ubicacion': 'Lotes que se agregan a una ubicación', 'puestos_en_cero': 'Claves que quedan en 0',
        'filas_pendientes': 'Claves en ubicaciones pendientes (sin cambio)',
        'ubicaciones_pendientes': 'Ubicaciones pendientes', 'reservas_en_riesgo': 'Cambios con reservas por mover',
        'cambios_desde_foto': 'Existencias que cambiaron después de la foto',
        'caducidades_distintas': 'Caducidad capturada distinta (no se cambia)',
        'vueltas_distintas': 'Claves con vueltas distintas (se usa la última)',
    }
    for k, v in plan.resumen().items():
        r.append([etiquetas.get(k, k), v])
    r.column_dimensions['A'].width = 48
    r.column_dimensions['B'].width = 30

    if plan.ubicaciones_pendientes:
        p = wb.create_sheet('Ubicaciones pendientes')
        p.append(['Ubicación'])
        for codigo in plan.ubicaciones_pendientes:
            p.append([codigo])

    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()
