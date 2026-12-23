"""
Reglas del conteo físico por campaña (conteo inicial 2027).

- Solo se cuenta en almacenes congelados e iniciados en la campaña.
- Cada ubicación se cuenta en vueltas sucesivas (1, 2, 3); una vuelta la toma
  una persona y la termina ella misma. Con `usuarios_distintos`, nadie cuenta
  dos vueltas de la misma ubicación.
- Conteo ciego: quien cuenta solo ve lo que él capturó en su vuelta.
- Nada de este módulo modifica existencias.
"""
from dataclasses import dataclass, field
from datetime import date
import logging
import re

from django.db import IntegrityError, transaction
from django.db.models import Q, Sum
from django.utils import timezone

from .conteo_campana_models import (
    CampanaAlmacen, CampanaConteo, CapturaConteo, CodigoBarrasProducto, FotoSistemaConteo,
    LineaConteo, UbicacionVuelta, normalizar_lote,
)

logger = logging.getLogger(__name__)


class ConteoInvalido(Exception):
    """Operación no permitida por las reglas del conteo; el mensaje es para el usuario."""


# ---------------------------------------------------------------- campaña

def iniciar_almacen(campana: CampanaConteo, almacen, usuario) -> int:
    """Toma la foto del sistema del almacén y lo abre para contar. Devuelve cuántas claves se fotografiaron."""
    from .models import LoteUbicacion
    from .servicio_congelamiento import almacen_congelado

    if campana.estado not in (CampanaConteo.PREPARACION, CampanaConteo.EN_CONTEO):
        raise ConteoInvalido(f'La campaña está {campana.get_estado_display().lower()}.')
    if not almacen_congelado(almacen.pk):
        raise ConteoInvalido(
            f'Congela primero el almacén «{almacen.nombre}»: la foto del sistema solo vale si no hay movimientos.'
        )
    with transaction.atomic():
        ca, _ = CampanaAlmacen.objects.select_for_update().get_or_create(campana=campana, almacen=almacen)
        if ca.iniciado:
            raise ConteoInvalido(f'El almacén «{almacen.nombre}» ya está iniciado en esta campaña.')
        filas = [
            FotoSistemaConteo(
                campana=campana, ubicacion_id=lu.ubicacion_id, lote_id=lu.lote_id,
                lote_ubicacion_id=lu.pk, cantidad=lu.cantidad,
            )
            for lu in LoteUbicacion.objects.filter(ubicacion__almacen=almacen, cantidad__gt=0).only(
                'pk', 'ubicacion_id', 'lote_id', 'cantidad')
        ]
        FotoSistemaConteo.objects.bulk_create(filas, batch_size=2000)
        ca.fecha_inicio = timezone.now()
        ca.iniciado_por = usuario
        ca.save(update_fields=['fecha_inicio', 'iniciado_por'])
        if campana.estado == CampanaConteo.PREPARACION:
            campana.estado = CampanaConteo.EN_CONTEO
            campana.save(update_fields=['estado'])
    logger.warning('Campaña %s: almacén %s iniciado por %s (%s claves en la foto)', campana, almacen.codigo, usuario, len(filas))
    return len(filas)


def campanas_para_usuario(usuario):
    """Campañas en conteo del almacén asignado al usuario, con el almacén ya iniciado."""
    from .conteo_mobile_services import queryset_almacenes_usuario

    almacenes = queryset_almacenes_usuario(usuario)
    salida = []
    for campana in CampanaConteo.objects.filter(estado=CampanaConteo.EN_CONTEO).order_by('-fecha_creacion'):
        alms = [
            ca.almacen for ca in campana.almacenes.select_related('almacen').filter(
                fecha_inicio__isnull=False, fecha_cierre__isnull=True, almacen__in=almacenes)
        ]
        if alms:
            salida.append((campana, alms))
    return salida


def _campana_almacen_abierto(campana_id: int, almacen_id: int, usuario) -> CampanaConteo:
    from .conteo_mobile_services import asegurar_acceso_almacen

    asegurar_acceso_almacen(usuario, almacen_id)
    campana = CampanaConteo.objects.filter(pk=campana_id).first()
    if not campana:
        raise ConteoInvalido('La campaña no existe.')
    if campana.estado != CampanaConteo.EN_CONTEO:
        raise ConteoInvalido(f'La campaña «{campana}» no está en conteo.')
    ca = CampanaAlmacen.objects.filter(campana=campana, almacen_id=almacen_id, fecha_inicio__isnull=False).first()
    if not ca:
        raise ConteoInvalido('Este almacén no está iniciado en la campaña.')
    if ca.cerrado:
        raise ConteoInvalido('El conteo de este almacén ya se cerró; no se aceptan más capturas.')
    return campana


# ---------------------------------------------------------------- ubicaciones

def _ubicacion(almacen_id: int, ubicacion_id: int):
    from .models import UbicacionAlmacen
    u = UbicacionAlmacen.objects.filter(pk=ubicacion_id, almacen_id=almacen_id, activo=True).first()
    if not u:
        raise ConteoInvalido('La ubicación no existe en este almacén o está inactiva.')
    return u


def estado_ubicaciones(campana: CampanaConteo, ubicacion_ids) -> dict:
    """{ubicacion_id: {'cerradas': n, 'en_curso': (vuelta, username) | None}}"""
    estado = {i: {'cerradas': 0, 'en_curso': None, 'usuarios': set()} for i in ubicacion_ids}
    for uv in UbicacionVuelta.objects.filter(campana=campana, ubicacion_id__in=ubicacion_ids).select_related('usuario'):
        e = estado[uv.ubicacion_id]
        e['usuarios'].add(uv.usuario_id)
        if uv.cerrada:
            e['cerradas'] += 1
        else:
            e['en_curso'] = (uv.vuelta, uv.usuario.username)
    return estado


def buscar_ubicaciones(campana_id: int, almacen_id: int, usuario, texto: str = '', limite: int = 50):
    """Ubicaciones del catálogo (captura manual o lectura de etiqueta) con su avance."""
    from .models import UbicacionAlmacen

    campana = _campana_almacen_abierto(campana_id, almacen_id, usuario)
    texto = (texto or '').strip()
    qs = UbicacionAlmacen.objects.filter(almacen_id=almacen_id, activo=True)
    exacta = None
    if texto:
        exacta = qs.filter(codigo__iexact=texto).first()
        qs = qs.filter(codigo__icontains=texto)
    ubicaciones = list(qs.order_by('codigo')[:limite])
    if exacta and exacta not in ubicaciones:
        ubicaciones.insert(0, exacta)
    estado = estado_ubicaciones(campana, [u.pk for u in ubicaciones])
    filas = []
    for u in ubicaciones:
        e = estado[u.pk]
        filas.append({
            'id': u.pk,
            'codigo': u.codigo,
            'descripcion': u.descripcion or '',
            'vueltas_cerradas': e['cerradas'],
            'vueltas_total': campana.vueltas,
            'en_curso_vuelta': e['en_curso'][0] if e['en_curso'] else None,
            'en_curso_usuario': e['en_curso'][1] if e['en_curso'] else None,
            'ya_contada_por_mi': usuario.pk in e['usuarios'],
            'coincidencia_exacta': exacta is not None and u.pk == exacta.pk,
        })
    return filas


def tomar_ubicacion(campana_id: int, almacen_id: int, ubicacion_id: int, usuario) -> UbicacionVuelta:
    """Asigna al usuario la siguiente vuelta pendiente de la ubicación (o la que ya tiene abierta)."""
    campana = _campana_almacen_abierto(campana_id, almacen_id, usuario)
    ubicacion = _ubicacion(almacen_id, ubicacion_id)
    with transaction.atomic():
        vueltas = list(
            UbicacionVuelta.objects.select_for_update().filter(campana=campana, ubicacion=ubicacion)
            .select_related('usuario').order_by('vuelta')
        )
        abierta = next((v for v in vueltas if not v.cerrada), None)
        if abierta:
            if abierta.usuario_id == usuario.pk:
                return abierta
            raise ConteoInvalido(
                f'La ubicación {ubicacion.codigo} está en conteo (vuelta {abierta.vuelta}) por {abierta.usuario.username}.'
            )
        siguiente = len(vueltas) + 1
        if siguiente > campana.vueltas:
            raise ConteoInvalido(f'La ubicación {ubicacion.codigo} ya tiene sus {campana.vueltas} vueltas.')
        if campana.usuarios_distintos and any(v.usuario_id == usuario.pk for v in vueltas):
            hechas = ', '.join(str(v.vuelta) for v in vueltas if v.usuario_id == usuario.pk)
            raise ConteoInvalido(
                f'Ya contaste la vuelta {hechas} de {ubicacion.codigo}; la vuelta {siguiente} la debe hacer otra persona.'
            )
        try:
            return UbicacionVuelta.objects.create(
                campana=campana, ubicacion=ubicacion, vuelta=siguiente, usuario=usuario)
        except IntegrityError:
            raise ConteoInvalido('Otra persona acaba de tomar esta ubicación. Vuelve a intentarlo.')


def _vuelta_abierta_del_usuario(campana_id, almacen_id, ubicacion_id, vuelta, usuario) -> UbicacionVuelta:
    campana = _campana_almacen_abierto(campana_id, almacen_id, usuario)
    uv = UbicacionVuelta.objects.filter(
        campana=campana, ubicacion_id=ubicacion_id, ubicacion__almacen_id=almacen_id, vuelta=vuelta).first()
    if not uv or uv.usuario_id != usuario.pk:
        raise ConteoInvalido('Esta vuelta no está asignada a tu usuario. Vuelve a tomar la ubicación.')
    if uv.cerrada:
        raise ConteoInvalido(f'La vuelta {vuelta} de esta ubicación ya se terminó.')
    return uv


def lineas_de_mi_vuelta(campana_id, almacen_id, ubicacion_id, vuelta, usuario) -> list:
    """Lo que el usuario lleva capturado en su vuelta (conteo ciego: nada del sistema ni de otras vueltas)."""
    uv = _vuelta_abierta_del_usuario(campana_id, almacen_id, ubicacion_id, vuelta, usuario)
    capturas = (
        CapturaConteo.objects.filter(linea__campana_id=uv.campana_id, linea__ubicacion_id=ubicacion_id,
                                     vuelta=vuelta, anulada=False)
        .select_related('linea', 'linea__producto').order_by('linea__producto__clave_cnis', 'linea__numero_lote', 'fecha')
    )
    lineas = {}
    for c in capturas:
        l = c.linea
        d = lineas.setdefault(l.pk, {
            'linea_id': l.pk,
            'clave_cnis': l.producto.clave_cnis,
            'descripcion': (l.producto.descripcion or '')[:120],
            'unidad_medida': (l.producto.unidad_medida or 'PIEZA').strip().upper(),
            'numero_lote': l.numero_lote,
            'fecha_caducidad': l.fecha_caducidad.isoformat() if l.fecha_caducidad else None,
            'total': 0,
            'capturas': [],
        })
        d['total'] += c.cantidad
        d['capturas'].append({'id': c.pk, 'cantidad': c.cantidad, 'detalle': c.detalle,
                              'hora': timezone.localtime(c.fecha).strftime('%H:%M')})
    return list(lineas.values())


# ---------------------------------------------------------------- captura

def _resolver_producto(clave_cnis: str = None, producto_id: int = None):
    from .models import Producto
    p = None
    if producto_id:
        p = Producto.objects.filter(pk=producto_id).first()
    elif clave_cnis:
        p = Producto.objects.filter(clave_cnis__iexact=clave_cnis.strip()).first()
    if not p:
        raise ConteoInvalido('La clave CNIS no existe en el catálogo de productos.')
    return p


def _lote_existente(producto, numero_lote: str):
    from .models import Lote
    norm = normalizar_lote(numero_lote)
    if norm == 'S/L':
        return Lote.objects.filter(producto=producto, numero_lote__iexact='S/L').first()
    patron = r'^\s*0*' + re.escape(norm) + r'\s*$'
    return Lote.objects.filter(producto=producto, numero_lote__iregex=patron).order_by('-fecha_recepcion').first()


@dataclass
class ResultadoCaptura:
    captura_id: int
    linea_id: int
    total_linea_vuelta: int
    repetida: bool = False
    lote_conocido: bool = True


def registrar_captura(*, campana_id, almacen_id, ubicacion_id, vuelta, usuario, cantidad, id_cliente,
                      clave_cnis=None, producto_id=None, numero_lote='', fecha_caducidad: date = None,
                      fecha_fabricacion: date = None, detalle='', codigo_leido='', asociar_codigo=False):
    """Suma `cantidad` piezas a la línea CNIS + lote de la ubicación en la vuelta del usuario."""
    if not id_cliente:
        raise ConteoInvalido('Falta el identificador de la captura.')
    previa = CapturaConteo.objects.filter(id_cliente=id_cliente).select_related('linea').first()
    if previa:  # reintento de la app: no se duplica
        return ResultadoCaptura(previa.pk, previa.linea_id, _total(previa.linea, previa.vuelta), repetida=True,
                                lote_conocido=previa.linea.lote_id is not None)
    if cantidad is None or int(cantidad) <= 0:
        raise ConteoInvalido('La cantidad debe ser mayor que cero.')

    uv = _vuelta_abierta_del_usuario(campana_id, almacen_id, ubicacion_id, vuelta, usuario)
    producto = _resolver_producto(clave_cnis, producto_id)
    numero_lote = (numero_lote or '').strip() or 'S/L'
    norm = normalizar_lote(numero_lote)
    lote = _lote_existente(producto, numero_lote)

    with transaction.atomic():
        linea, creada = LineaConteo.objects.select_for_update().get_or_create(
            campana_id=uv.campana_id, ubicacion_id=ubicacion_id, producto=producto,
            numero_lote_normalizado=norm,
            defaults={'numero_lote': lote.numero_lote if lote else numero_lote, 'lote': lote,
                      'fecha_caducidad': fecha_caducidad or (lote.fecha_caducidad if lote else None),
                      'fecha_fabricacion': fecha_fabricacion},
        )
        cambios = []
        if fecha_caducidad and linea.fecha_caducidad != fecha_caducidad and not linea.lote_id:
            linea.fecha_caducidad = fecha_caducidad
            cambios.append('fecha_caducidad')
        if fecha_fabricacion and not linea.fecha_fabricacion:
            linea.fecha_fabricacion = fecha_fabricacion
            cambios.append('fecha_fabricacion')
        if cambios:
            linea.save(update_fields=cambios)
        try:
            with transaction.atomic():
                captura = CapturaConteo.objects.create(
                    linea=linea, vuelta=vuelta, cantidad=int(cantidad), detalle=(detalle or '')[:120],
                    codigo_leido=(codigo_leido or '')[:120], id_cliente=id_cliente, usuario=usuario,
                )
        except IntegrityError:
            previa = CapturaConteo.objects.get(id_cliente=id_cliente)
            return ResultadoCaptura(previa.pk, previa.linea_id, _total(previa.linea, previa.vuelta), repetida=True)
        total = _recalcular(linea, vuelta)
        if codigo_leido and asociar_codigo:
            asociar_codigo_producto(codigo_leido, producto, usuario)
    return ResultadoCaptura(captura.pk, linea.pk, total, lote_conocido=lote is not None)


def _total(linea, vuelta) -> int:
    return linea.capturas.filter(vuelta=vuelta, anulada=False).aggregate(t=Sum('cantidad'))['t'] or 0


def _recalcular(linea, vuelta) -> int:
    total = _total(linea, vuelta)
    setattr(linea, f'cantidad_{vuelta}', total)
    linea.save(update_fields=[f'cantidad_{vuelta}'])
    return total


def anular_captura(*, campana_id, almacen_id, captura_id, usuario) -> int:
    c = CapturaConteo.objects.select_related('linea').filter(pk=captura_id, linea__campana_id=campana_id).first()
    if not c:
        raise ConteoInvalido('La captura no existe.')
    _vuelta_abierta_del_usuario(campana_id, almacen_id, c.linea.ubicacion_id, c.vuelta, usuario)
    if c.usuario_id != usuario.pk:
        raise ConteoInvalido('Solo puedes anular tus propias capturas.')
    with transaction.atomic():
        if not c.anulada:
            c.anulada = True
            c.fecha_anulacion = timezone.now()
            c.save(update_fields=['anulada', 'fecha_anulacion'])
        return _recalcular(c.linea, c.vuelta)


def terminar_vuelta(*, campana_id, almacen_id, ubicacion_id, vuelta, usuario) -> UbicacionVuelta:
    """Cierra la vuelta. Lo que no se capturó en ella cuenta como 0 (no encontrado)."""
    uv = _vuelta_abierta_del_usuario(campana_id, almacen_id, ubicacion_id, vuelta, usuario)
    uv.fecha_cierre = timezone.now()
    uv.save(update_fields=['fecha_cierre'])
    return uv


# ---------------------------------------------------------------- catálogos y códigos

def buscar_productos(texto: str, limite: int = 30) -> list:
    from .models import Producto
    texto = (texto or '').strip()
    if len(texto) < 3:
        return []
    qs = Producto.objects.filter(Q(clave_cnis__icontains=texto) | Q(descripcion__icontains=texto))
    exacto = Producto.objects.filter(clave_cnis__iexact=texto).first()
    filas = list(qs.order_by('clave_cnis')[:limite])
    if exacto and exacto not in filas:
        filas.insert(0, exacto)
    return [_producto_dict(p) for p in filas]


def lotes_conocidos(producto_id: int, almacen_id: int, limite: int = 100) -> list:
    """Números de lote registrados de la clave, sin cantidades (para no romper el conteo ciego)."""
    from .models import Lote
    qs = Lote.objects.filter(producto_id=producto_id)
    en_almacen = set(
        qs.filter(ubicaciones_detalle__ubicacion__almacen_id=almacen_id).values_list('pk', flat=True))
    lotes = sorted(qs.order_by('-fecha_recepcion')[:200], key=lambda l: (l.pk not in en_almacen, l.numero_lote))
    return [
        {'numero_lote': l.numero_lote,
         'fecha_caducidad': l.fecha_caducidad.isoformat() if l.fecha_caducidad else None,
         'en_este_almacen': l.pk in en_almacen}
        for l in lotes[:limite]
    ]


# O/0 e I/1 se confunden al leer la etiqueta; guiones, puntos y espacios se omiten al teclear.
_CONFUSIONES = str.maketrans('OI', '01')


def _llave_parecido(numero) -> str:
    texto = re.sub(r'[^0-9A-Z]', '', str(numero or '').upper()).translate(_CONFUSIONES)
    return texto.lstrip('0') or '0'


def _a_una_edicion(a: str, b: str) -> bool:
    """True si `b` sale de `a` cambiando, quitando o agregando un solo carácter."""
    if abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        return sum(x != y for x, y in zip(a, b)) <= 1
    corto, largo = sorted((a, b), key=len)
    return any(largo[:i] + largo[i + 1:] == corto for i in range(len(largo)))


def verificar_lote(producto_id: int, numero_lote: str, almacen_id: int, limite: int = 5) -> dict:
    """¿El lote tecleado existe para la clave? Si no, lotes parecidos (sin cantidades)."""
    from .models import Lote

    def dato(l, en_almacen):
        return {'numero_lote': l.numero_lote,
                'fecha_caducidad': l.fecha_caducidad.isoformat() if l.fecha_caducidad else None,
                'en_este_almacen': l.pk in en_almacen}

    if normalizar_lote(numero_lote) == 'S/L':
        return {'existe': True, 'lote': None, 'parecidos': []}
    qs = Lote.objects.filter(producto_id=producto_id)
    en_almacen = set(qs.filter(ubicaciones_detalle__ubicacion__almacen_id=almacen_id).values_list('pk', flat=True))
    lote = _lote_existente(producto_id, numero_lote)
    if lote:
        return {'existe': True, 'lote': dato(lote, en_almacen), 'parecidos': []}

    llave = _llave_parecido(numero_lote)
    parecidos, vistos = [], set()
    for l in sorted(qs, key=lambda l: (l.pk not in en_almacen, l.numero_lote)):
        otra = _llave_parecido(l.numero_lote)
        norm = normalizar_lote(l.numero_lote)
        if norm in vistos:
            continue
        if otra == llave or (len(llave) >= 4 and _a_una_edicion(llave, otra)):
            vistos.add(norm)
            parecidos.append(dato(l, en_almacen))
            if len(parecidos) >= limite:
                break
    return {'existe': False, 'lote': None, 'parecidos': parecidos}


PATRON_FECHAS_IMSS = re.compile(r'^(\d{8})(\d{8})(\d{1,6})$')


def _fecha_aaaammdd(texto):
    try:
        return date(int(texto[:4]), int(texto[4:6]), int(texto[6:8]))
    except ValueError:
        return None


@dataclass
class CodigoInterpretado:
    tipo: str  # producto | lote | fechas | desconocido
    codigo: str
    productos: list = field(default_factory=list)
    lotes: list = field(default_factory=list)
    fecha_fabricacion: date = None
    fecha_caducidad: date = None
    mensaje: str = ''


def interpretar_codigo(codigo: str, almacen_id: int) -> CodigoInterpretado:
    """Lo que la app puede saber de un código leído en una caja."""
    from .models import Lote, Producto

    codigo = (codigo or '').strip()
    r = CodigoInterpretado(tipo='desconocido', codigo=codigo)
    if not codigo:
        return r

    conocido = CodigoBarrasProducto.objects.select_related('producto').filter(codigo=codigo).first()
    if conocido:
        r.tipo = 'producto'
        r.productos = [_producto_dict(conocido.producto)]
        CodigoBarrasProducto.objects.filter(pk=conocido.pk).update(usos=conocido.usos + 1)
        return r

    p = Producto.objects.filter(clave_cnis__iexact=codigo).first()
    if p:
        r.tipo = 'producto'
        r.productos = [_producto_dict(p)]
        return r

    m = PATRON_FECHAS_IMSS.match(codigo)
    if m:
        fab, cad = _fecha_aaaammdd(m.group(1)), _fecha_aaaammdd(m.group(2))
        if fab and cad and fab < cad:
            r.tipo = 'fechas'
            r.fecha_fabricacion, r.fecha_caducidad = fab, cad
            r.mensaje = f'Fabricación {fab:%d/%m/%Y}, caducidad {cad:%d/%m/%Y}'
            return r

    norm = normalizar_lote(codigo)
    if norm != 'S/L' and len(norm) >= 3:
        patron = r'^\s*0*' + re.escape(norm) + r'\s*$'
        lotes = list(
            Lote.objects.filter(numero_lote__iregex=patron).select_related('producto')
            .order_by('-fecha_recepcion')[:20]
        )
        if lotes:
            en_almacen = set(Lote.objects.filter(pk__in=[l.pk for l in lotes],
                                                 ubicaciones_detalle__ubicacion__almacen_id=almacen_id)
                             .values_list('pk', flat=True))
            lotes.sort(key=lambda l: l.pk not in en_almacen)
            r.tipo = 'lote'
            r.lotes = [{
                'producto': _producto_dict(l.producto),
                'numero_lote': l.numero_lote,
                'fecha_caducidad': l.fecha_caducidad.isoformat() if l.fecha_caducidad else None,
                'en_este_almacen': l.pk in en_almacen,
            } for l in lotes]
            return r

    r.mensaje = 'Código no reconocido: elige la clave y quedará asociada para las siguientes cajas.'
    return r


def _producto_dict(p):
    # unidad_medida: la unidad en que el sistema lleva la existencia; la app cuenta en esa unidad.
    return {'id': p.pk, 'clave_cnis': p.clave_cnis, 'descripcion': (p.descripcion or '')[:160],
            'unidad_medida': (p.unidad_medida or 'PIEZA').strip().upper()}


def asociar_codigo_producto(codigo: str, producto, usuario):
    codigo = (codigo or '').strip()
    if not codigo or PATRON_FECHAS_IMSS.match(codigo):
        return None
    obj, creado = CodigoBarrasProducto.objects.get_or_create(
        codigo=codigo, defaults={'producto': producto, 'registrado_por': usuario})
    if not creado and obj.producto_id != producto.pk:
        logger.warning('Código %s ya asociado a %s; se pidió %s', codigo, obj.producto.clave_cnis, producto.clave_cnis)
    return obj
