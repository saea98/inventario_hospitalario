"""
Supervisión del conteo físico por campaña (fase 4).

Solo lectura del avance y de las diferencias, más dos acciones sobre la última
vuelta de una ubicación: reabrirla (la misma persona sigue contando) o
liberarla (se anulan sus capturas y otra persona la vuelve a contar). Nada de
esto toca existencias.

A diferencia de la app, aquí sí se ve la foto del sistema: solo entra quien
supervisa.
"""
import logging
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from typing import Optional

from django.db import transaction
from django.db.models import Count, Sum
from django.utils import timezone

from .conteo_campana_models import (
    BitacoraConteo, CampanaConteo, CapturaConteo, FotoSistemaConteo, LineaConteo, UbicacionVuelta,
    normalizar_lote,
)
from .servicio_conteo_campana import ConteoInvalido

logger = logging.getLogger(__name__)

ROLES_SUPERVISION = ('Administrador', 'Supervisión')

# Estados de una fila de diferencias.
PENDIENTE = 'pendiente'
COINCIDE = 'coincide'
DIFIERE_VUELTAS = 'difiere_vueltas'
DIFIERE_SISTEMA = 'difiere_sistema'
ESTADOS_FILA = {
    PENDIENTE: 'Pendiente',
    COINCIDE: 'Coincide',
    DIFIERE_VUELTAS: 'Vueltas distintas',
    DIFIERE_SISTEMA: 'Distinto al sistema',
}

# Estados de una ubicación.
SIN_INICIAR = 'sin_iniciar'
EN_CURSO = 'en_curso'
PARCIAL = 'parcial'
COMPLETA = 'completa'
ESTADOS_UBICACION = {
    SIN_INICIAR: 'Sin iniciar',
    EN_CURSO: 'En curso',
    PARCIAL: 'Vueltas pendientes',
    COMPLETA: 'Completa',
}


def puede_supervisar(user) -> bool:
    if not user or not user.is_authenticated:
        return False
    if user.is_superuser or user.has_perm('inventario.gestionar_campana_conteo'):
        return True
    return user.groups.filter(name__in=ROLES_SUPERVISION).exists()


# ---------------------------------------------------------------- avance

def _vueltas_por_ubicacion(campana, almacen) -> dict:
    por_ubi = defaultdict(list)
    for uv in (UbicacionVuelta.objects.filter(campana=campana, ubicacion__almacen=almacen)
               .select_related('usuario', 'ubicacion').order_by('vuelta')):
        por_ubi[uv.ubicacion_id].append(uv)
    return por_ubi


def estado_ubicacion(vueltas: list, total_vueltas: int) -> str:
    if not vueltas:
        return SIN_INICIAR
    if any(not v.cerrada for v in vueltas):
        return EN_CURSO
    if len(vueltas) >= total_vueltas:
        return COMPLETA
    return PARCIAL


def _ubicaciones_foto(campana, almacen) -> dict:
    """{ubicacion_id: {'claves': n, 'piezas': n}} de la foto del sistema."""
    return {
        r['ubicacion_id']: {'claves': r['claves'], 'piezas': r['piezas'] or 0}
        for r in FotoSistemaConteo.objects.filter(campana=campana, ubicacion__almacen=almacen)
        .values('ubicacion_id').annotate(claves=Count('id'), piezas=Sum('cantidad'))
    }


def resumen_almacen(campana, almacen) -> dict:
    foto = _ubicaciones_foto(campana, almacen)
    por_ubi = _vueltas_por_ubicacion(campana, almacen)
    estados = {u: estado_ubicacion(v, campana.vueltas) for u, v in por_ubi.items()}
    con_foto = set(foto)
    completas = {u for u, e in estados.items() if e == COMPLETA}
    cerradas_por_vuelta = {
        n: sum(1 for vs in por_ubi.values() if any(v.vuelta == n and v.cerrada for v in vs))
        for n in range(1, campana.vueltas + 1)
    }
    total = len(con_foto) or 1
    return {
        'ubicaciones_foto': len(con_foto),
        'piezas_foto': sum(f['piezas'] for f in foto.values()),
        'claves_foto': sum(f['claves'] for f in foto.values()),
        'completas_foto': len(completas & con_foto),
        'porcentaje': round(100 * len(completas & con_foto) / total, 1),
        'sin_iniciar_foto': len(con_foto - set(por_ubi)),
        'en_curso': sum(1 for e in estados.values() if e == EN_CURSO),
        'parciales': sum(1 for e in estados.values() if e == PARCIAL),
        'contadas_fuera_foto': len(set(por_ubi) - con_foto),
        'completas_fuera_foto': len(completas - con_foto),
        'cerradas_por_vuelta': cerradas_por_vuelta,
    }


# ---------------------------------------------------------------- diferencias

@dataclass
class FilaDiferencia:
    ubicacion_id: int
    ubicacion_codigo: str
    producto_id: int
    clave_cnis: str
    descripcion: str
    numero_lote: str
    caducidad_sistema: Optional[date] = None
    caducidad_conteo: Optional[date] = None
    sistema: Optional[int] = None
    conteos: list = field(default_factory=list)
    estado: str = PENDIENTE
    linea_id: Optional[int] = None
    # Lotes de la foto que caen en esta fila: [(lote_id, cantidad)]. Normalmente uno; dos si el
    # sistema tiene el mismo lote escrito con y sin ceros a la izquierda.
    lotes_foto: list = field(default_factory=list)
    lote_linea_id: Optional[int] = None

    @property
    def final(self) -> Optional[int]:
        return self.conteos[-1] if self.conteos else None

    @property
    def diferencia(self) -> Optional[int]:
        if self.final is None:
            return None
        return self.final - (self.sistema or 0)

    @property
    def tipo(self) -> str:
        """Detalle para la columna de estado: nuevo, no encontrado, sobrante o faltante."""
        if self.estado != DIFIERE_SISTEMA:
            return ESTADOS_FILA[self.estado]
        if not self.sistema:
            return 'No estaba en el sistema'
        if not self.final:
            return 'No encontrado'
        return 'Sobrante' if self.diferencia > 0 else 'Faltante'

    @property
    def caducidad_distinta(self) -> bool:
        return bool(self.caducidad_conteo and self.caducidad_sistema
                    and self.caducidad_conteo != self.caducidad_sistema)


def diferencias(campana, almacen, ubicacion_id: int = None) -> list:
    """Una fila por ubicación + clave + lote, uniendo la foto del sistema con lo contado.

    Una vuelta terminada sin capturas para la fila cuenta como 0 (no encontrado);
    una vuelta sin terminar queda vacía y la fila queda pendiente.
    """
    foto = FotoSistemaConteo.objects.filter(campana=campana, ubicacion__almacen=almacen).select_related(
        'ubicacion', 'lote', 'lote__producto')
    lineas = LineaConteo.objects.filter(campana=campana, ubicacion__almacen=almacen).select_related(
        'ubicacion', 'producto')
    vueltas = UbicacionVuelta.objects.filter(campana=campana, ubicacion__almacen=almacen)
    if ubicacion_id:
        foto = foto.filter(ubicacion_id=ubicacion_id)
        lineas = lineas.filter(ubicacion_id=ubicacion_id)
        vueltas = vueltas.filter(ubicacion_id=ubicacion_id)

    cerradas = defaultdict(set)
    for uv in vueltas:
        if uv.cerrada:
            cerradas[uv.ubicacion_id].add(uv.vuelta)

    filas = {}
    for f in foto:
        p = f.lote.producto
        clave = (f.ubicacion_id, p.pk, normalizar_lote(f.lote.numero_lote))
        fila = filas.get(clave)
        if fila:  # dos lotes del sistema que solo difieren en ceros a la izquierda
            fila.sistema += f.cantidad
            fila.lotes_foto.append((f.lote_id, f.cantidad))
            continue
        filas[clave] = FilaDiferencia(
            ubicacion_id=f.ubicacion_id, ubicacion_codigo=f.ubicacion.codigo, producto_id=p.pk,
            clave_cnis=p.clave_cnis, descripcion=p.descripcion or '', numero_lote=f.lote.numero_lote,
            caducidad_sistema=f.lote.fecha_caducidad, sistema=f.cantidad, lotes_foto=[(f.lote_id, f.cantidad)],
        )

    lineas_por_clave = {}
    for l in lineas:
        clave = (l.ubicacion_id, l.producto_id, l.numero_lote_normalizado)
        lineas_por_clave[clave] = l
        if clave not in filas:
            filas[clave] = FilaDiferencia(
                ubicacion_id=l.ubicacion_id, ubicacion_codigo=l.ubicacion.codigo, producto_id=l.producto_id,
                clave_cnis=l.producto.clave_cnis, descripcion=l.producto.descripcion or '',
                numero_lote=l.numero_lote,
            )

    salida = []
    for clave, fila in filas.items():
        linea = lineas_por_clave.get(clave)
        if linea:
            fila.linea_id = linea.pk
            fila.lote_linea_id = linea.lote_id
            fila.caducidad_conteo = linea.fecha_caducidad
        hechas = cerradas[fila.ubicacion_id]
        fila.conteos = [
            ((linea.cantidad_vuelta(n) if linea else None) or 0) if n in hechas else None
            for n in range(1, campana.vueltas + 1)
        ]
        if fila.sistema is None and not any(fila.conteos) and (not linea or not _tiene_capturas_vigentes(linea)):
            continue  # línea cuyas capturas se anularon todas: no hay nada que comparar
        if len(hechas) < campana.vueltas or None in fila.conteos:
            fila.estado = PENDIENTE
        elif len(set(fila.conteos)) > 1:
            fila.estado = DIFIERE_VUELTAS
        elif fila.final != (fila.sistema or 0):
            fila.estado = DIFIERE_SISTEMA
        else:
            fila.estado = COINCIDE
        salida.append(fila)
    salida.sort(key=lambda f: (f.ubicacion_codigo, f.clave_cnis, f.numero_lote))
    return salida


def _tiene_capturas_vigentes(linea) -> bool:
    return linea.capturas.filter(anulada=False).exists()


def resumen_diferencias(filas: list) -> dict:
    conteo = defaultdict(int)
    for f in filas:
        conteo[f.estado] += 1
    return {e: conteo[e] for e in ESTADOS_FILA}


def filas_ubicaciones(campana, almacen, filas_dif: list = None) -> list:
    """Ubicaciones con existencia en la foto o con alguna vuelta, con su avance."""
    from .models import UbicacionAlmacen

    foto = _ubicaciones_foto(campana, almacen)
    por_ubi = _vueltas_por_ubicacion(campana, almacen)
    if filas_dif is None:
        filas_dif = diferencias(campana, almacen)
    con_dif = defaultdict(int)
    for f in filas_dif:
        if f.estado in (DIFIERE_VUELTAS, DIFIERE_SISTEMA):
            con_dif[f.ubicacion_id] += 1
    ids = set(foto) | set(por_ubi)
    salida = []
    for u in UbicacionAlmacen.objects.filter(pk__in=ids).order_by('codigo'):
        vs = por_ubi.get(u.pk, [])
        estado = estado_ubicacion(vs, campana.vueltas)
        salida.append({
            'ubicacion': u,
            'en_foto': u.pk in foto,
            'claves_foto': foto.get(u.pk, {}).get('claves', 0),
            'piezas_foto': foto.get(u.pk, {}).get('piezas', 0),
            'vueltas': vs,
            # Una casilla por vuelta (None si nadie la ha tomado), para la tabla.
            'por_vuelta': [next((v for v in vs if v.vuelta == n), None) for n in range(1, campana.vueltas + 1)],
            'estado': estado,
            'estado_texto': ESTADOS_UBICACION[estado],
            'diferencias': con_dif[u.pk],
        })
    return salida


# ---------------------------------------------------------------- acciones del supervisor

def _ultima_vuelta(campana, ubicacion) -> UbicacionVuelta:
    uv = (UbicacionVuelta.objects.select_for_update().filter(campana=campana, ubicacion=ubicacion)
          .select_related('usuario').order_by('-vuelta').first())
    if not uv:
        raise ConteoInvalido(f'La ubicación {ubicacion.codigo} no tiene vueltas.')
    return uv


def _validar(campana, supervisor, motivo, ubicacion=None):
    from .conteo_campana_models import CampanaAlmacen

    if not puede_supervisar(supervisor):
        raise PermissionError('Solo un supervisor o administrador puede modificar vueltas.')
    if campana.estado != CampanaConteo.EN_CONTEO:
        raise ConteoInvalido(f'La campaña «{campana}» no está en conteo.')
    if ubicacion is not None and CampanaAlmacen.objects.filter(
            campana=campana, almacen_id=ubicacion.almacen_id, fecha_cierre__isnull=False).exists():
        raise ConteoInvalido('El conteo de este almacén está cerrado; reábrelo para modificar vueltas.')
    motivo = (motivo or '').strip()
    if not motivo:
        raise ConteoInvalido('Escribe el motivo.')
    return motivo[:255]


def reabrir_vuelta(campana, ubicacion, vuelta: int, supervisor, motivo: str) -> UbicacionVuelta:
    """Reabre la última vuelta terminada: la misma persona la retoma en la app y sigue capturando."""
    motivo = _validar(campana, supervisor, motivo, ubicacion)
    with transaction.atomic():
        uv = _ultima_vuelta(campana, ubicacion)
        if uv.vuelta != vuelta:
            raise ConteoInvalido(f'Solo se puede reabrir la última vuelta (la {uv.vuelta}).')
        if not uv.cerrada:
            raise ConteoInvalido(f'La vuelta {vuelta} sigue en curso.')
        uv.fecha_cierre = None
        uv.save(update_fields=['fecha_cierre'])
        BitacoraConteo.objects.create(
            campana=campana, ubicacion=ubicacion, vuelta=vuelta, accion=BitacoraConteo.REABRIR,
            usuario=supervisor, motivo=motivo, detalle=f'Vuelta de {uv.usuario.username}',
        )
    logger.warning('Conteo %s: %s reabrió la vuelta %s de %s (%s)', campana, supervisor, vuelta, ubicacion.codigo, motivo)
    return uv


def liberar_vuelta(campana, ubicacion, vuelta: int, supervisor, motivo: str) -> int:
    """Descarta la última vuelta (en curso o terminada): anula sus capturas y la deja libre
    para que otra persona la cuente. Devuelve cuántas capturas se anularon."""
    motivo = _validar(campana, supervisor, motivo, ubicacion)
    with transaction.atomic():
        uv = _ultima_vuelta(campana, ubicacion)
        if uv.vuelta != vuelta:
            raise ConteoInvalido(f'Solo se puede liberar la última vuelta (la {uv.vuelta}).')
        anuladas = CapturaConteo.objects.filter(
            linea__campana=campana, linea__ubicacion=ubicacion, vuelta=vuelta, anulada=False,
        ).update(anulada=True, fecha_anulacion=timezone.now())
        LineaConteo.objects.filter(campana=campana, ubicacion=ubicacion).update(**{f'cantidad_{vuelta}': None})
        quien = uv.usuario.username
        uv.delete()
        BitacoraConteo.objects.create(
            campana=campana, ubicacion=ubicacion, vuelta=vuelta, accion=BitacoraConteo.LIBERAR,
            usuario=supervisor, motivo=motivo, detalle=f'Vuelta de {quien}; {anuladas} captura(s) anuladas',
        )
    logger.warning('Conteo %s: %s liberó la vuelta %s de %s (%s capturas anuladas; %s)',
                   campana, supervisor, vuelta, ubicacion.codigo, anuladas, motivo)
    return anuladas


# ---------------------------------------------------------------- Excel

def excel_diferencias(campana, almacen, filas: list):
    """Libro con las diferencias del almacén; devuelve bytes."""
    from io import BytesIO

    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    ws = wb.active
    ws.title = 'Diferencias'
    vueltas = [f'Vuelta {n}' for n in range(1, campana.vueltas + 1)]
    encabezado = (['Ubicación', 'Clave CNIS', 'Descripción', 'Lote', 'Caducidad sistema', 'Caducidad conteo',
                   'Sistema'] + vueltas + ['Diferencia (final − sistema)', 'Estado'])
    ws.append(encabezado)
    for c in ws[1]:
        c.font = Font(bold=True, color='FFFFFF')
        c.fill = PatternFill('solid', fgColor='0F766E')
    amarillo = PatternFill('solid', fgColor='FEF3C7')
    rojo = PatternFill('solid', fgColor='FEE2E2')
    for f in filas:
        ws.append([f.ubicacion_codigo, f.clave_cnis, f.descripcion[:200], f.numero_lote,
                   f.caducidad_sistema, f.caducidad_conteo, f.sistema] + list(f.conteos)
                  + [f.diferencia, f.tipo])
        relleno = {DIFIERE_VUELTAS: amarillo, DIFIERE_SISTEMA: rojo}.get(f.estado)
        if relleno:
            for c in ws[ws.max_row]:
                c.fill = relleno
    for fila in ws.iter_rows(min_row=2, min_col=5, max_col=6):
        for c in fila:
            c.number_format = 'DD/MM/YYYY'
    anchos = [14, 18, 50, 14, 14, 14, 10] + [10] * len(vueltas) + [14, 22]
    for i, ancho in enumerate(anchos, start=1):
        ws.column_dimensions[get_column_letter(i)].width = ancho
    ws.freeze_panes = 'A2'
    ws.auto_filter.ref = ws.dimensions

    r = wb.create_sheet('Resumen')
    r.append(['Campaña', campana.nombre])
    r.append(['Almacén', almacen.nombre])
    r.append(['Generado', timezone.localtime().strftime('%d/%m/%Y %H:%M')])
    r.append([])
    for estado, n in resumen_diferencias(filas).items():
        r.append([ESTADOS_FILA[estado], n])
    r.column_dimensions['A'].width = 24
    r.column_dimensions['B'].width = 30

    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ---------------------------------------------------------------- vista por lote (todo el almacén)
#
# Las diferencias por ubicación se llenan de ruido cuando el almacén se reacomodó antes de contar:
# un lote que cambió de lugar sale faltante en una ubicación y sobrante en otra. Aquí se suma cada
# clave + lote en todo el almacén para ver lo que importa para depurar: los lotes con existencia
# que nadie ha encontrado en ninguna ubicación.

LOTE_NO_ENCONTRADO = 'no_encontrado'
LOTE_EN_CONTEO = 'en_conteo'
LOTE_FALTANTE = 'faltante'
LOTE_SOBRANTE = 'sobrante'
LOTE_REUBICADO = 'reubicado'
LOTE_COINCIDE = 'coincide'
LOTE_NUEVO = 'nuevo'
ESTADOS_LOTE = {
    LOTE_NO_ENCONTRADO: 'No encontrado',
    LOTE_EN_CONTEO: 'En conteo',
    LOTE_FALTANTE: 'Faltante',
    LOTE_SOBRANTE: 'Sobrante',
    LOTE_REUBICADO: 'Completo en otra ubicación',
    LOTE_COINCIDE: 'Coincide',
    LOTE_NUEVO: 'No estaba en el sistema',
}


@dataclass
class FilaLote:
    producto_id: int
    clave_cnis: str
    descripcion: str
    numero_lote: str
    caducidad_sistema: Optional[date] = None
    sistema: int = 0
    contado: int = 0
    # Códigos de ubicación: donde el sistema lo tenía y donde alguna vuelta terminada lo encontró.
    ubicaciones_sistema: list = field(default_factory=list)
    ubicaciones_encontrado: list = field(default_factory=list)
    filas_pendientes: int = 0
    estado: str = LOTE_EN_CONTEO

    @property
    def diferencia(self) -> int:
        return self.contado - self.sistema

    @property
    def estado_texto(self) -> str:
        return ESTADOS_LOTE[self.estado]


def lotes_almacen(campana, almacen, filas_dif: list = None) -> list:
    """Una fila por clave + lote en todo el almacén: sistema (foto) contra lo contado en cualquier ubicación.

    Un lote es *no encontrado* si tenía existencia y ninguna vuelta terminada lo capturó en ninguna
    ubicación. Mientras falten ubicaciones por contar puede aparecer todavía en otra.
    """
    if filas_dif is None:
        filas_dif = diferencias(campana, almacen)
    lotes = {}
    for f in filas_dif:
        clave = (f.producto_id, normalizar_lote(f.numero_lote))
        fl = lotes.get(clave)
        if fl is None:
            fl = lotes[clave] = FilaLote(
                producto_id=f.producto_id, clave_cnis=f.clave_cnis, descripcion=f.descripcion,
                numero_lote=f.numero_lote, caducidad_sistema=f.caducidad_sistema)
        if f.sistema:
            fl.sistema += f.sistema
            fl.ubicaciones_sistema.append(f.ubicacion_codigo)
            if fl.caducidad_sistema is None:
                fl.caducidad_sistema = f.caducidad_sistema
        if any(c for c in f.conteos if c):
            fl.ubicaciones_encontrado.append(f.ubicacion_codigo)
        if f.estado == PENDIENTE:
            fl.filas_pendientes += 1
        else:
            fl.contado += f.final or 0

    for fl in lotes.values():
        if fl.sistema and not fl.ubicaciones_encontrado:
            fl.estado = LOTE_NO_ENCONTRADO
        elif fl.filas_pendientes:
            fl.estado = LOTE_EN_CONTEO
        elif not fl.sistema:
            fl.estado = LOTE_NUEVO
        elif fl.contado == fl.sistema:
            fl.estado = (LOTE_COINCIDE if set(fl.ubicaciones_encontrado) == set(fl.ubicaciones_sistema)
                         else LOTE_REUBICADO)
        else:
            fl.estado = LOTE_FALTANTE if fl.contado < fl.sistema else LOTE_SOBRANTE
    return sorted(lotes.values(), key=lambda fl: (fl.clave_cnis, fl.numero_lote))


def resumen_lotes(filas: list) -> dict:
    conteo = defaultdict(int)
    for fl in filas:
        conteo[fl.estado] += 1
    return {e: conteo[e] for e in ESTADOS_LOTE}


def excel_lotes(campana, almacen, filas: list, pendientes_almacen: int = 0):
    """Libro con la vista por lote del almacén; devuelve bytes."""
    from io import BytesIO

    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    ws = wb.active
    ws.title = 'Por lote'
    ws.append(['Clave CNIS', 'Descripción', 'Lote', 'Caducidad sistema', 'Sistema', 'Contado',
               'Diferencia', 'Estado', 'Ubicaciones en el sistema', 'Encontrado en'])
    for c in ws[1]:
        c.font = Font(bold=True, color='FFFFFF')
        c.fill = PatternFill('solid', fgColor='0F766E')
    rojo = PatternFill('solid', fgColor='FEE2E2')
    amarillo = PatternFill('solid', fgColor='FEF3C7')
    for fl in filas:
        ws.append([fl.clave_cnis, fl.descripcion[:200], fl.numero_lote, fl.caducidad_sistema, fl.sistema,
                   fl.contado, fl.diferencia, fl.estado_texto, ', '.join(fl.ubicaciones_sistema),
                   ', '.join(fl.ubicaciones_encontrado)])
        relleno = {LOTE_NO_ENCONTRADO: rojo, LOTE_FALTANTE: amarillo, LOTE_SOBRANTE: amarillo}.get(fl.estado)
        if relleno:
            for c in ws[ws.max_row]:
                c.fill = relleno
    for c in ws['D'][1:]:
        c.number_format = 'DD/MM/YYYY'
    for i, ancho in enumerate([18, 50, 14, 14, 10, 10, 11, 24, 30, 30], start=1):
        ws.column_dimensions[get_column_letter(i)].width = ancho
    ws.freeze_panes = 'A2'
    ws.auto_filter.ref = ws.dimensions

    r = wb.create_sheet('Resumen')
    r.append(['Campaña', campana.nombre])
    r.append(['Almacén', almacen.nombre])
    r.append(['Generado', timezone.localtime().strftime('%d/%m/%Y %H:%M')])
    r.append(['Ubicaciones con vueltas pendientes', pendientes_almacen])
    r.append([])
    for estado, n in resumen_lotes(filas).items():
        r.append([ESTADOS_LOTE[estado], n])
    r.column_dimensions['A'].width = 34
    r.column_dimensions['B'].width = 30

    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()
