"""Datos de la carpeta oficial del inventario físico anual (anexos 3, 4, 5, 6, 8, 9 y 11).

Parte de la foto del sistema y de las capturas de la campaña de conteo (ver
servicio_supervision_conteo.diferencias) y las agrupa como piden los formatos de la
Coordinación de Recursos Materiales: por partida presupuestal, fuente de financiamiento y clave.

Criterios (los formatos no los definen o los datos del sistema vienen incompletos):
- Partida: la del lote, la de su orden de suministro o la del producto ("2531" se lee 25301).
  Si ninguna es válida, se deduce de la categoría del producto.
- Fuente: la del catálogo de la orden de suministro; si falta, el sufijo del número de orden
  ("IMB-09-02-2026-09275489-U013" → U013).
- Precio: el del lote. Un lote sin precio real (0.01 o menos) toma el promedio de los lotes
  con precio de la misma clave, o el precio de referencia del producto.
- Una clave tiene un solo renglón por partida + fuente; su precio es el promedio ponderado de
  la cifra inicial, y los importes se calculan con ese precio.
- Los conteos de una clave se muestran cuando todas sus ubicaciones terminaron esa vuelta; la
  existencia física es el último conteo y queda en blanco mientras falten vueltas.
"""
import calendar
import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Optional

from django.conf import settings
from django.db.models import Avg
from django.utils import timezone

from .conteo_campana_models import CampanaAlmacen, normalizar_lote
from .models import Lote, Producto
from . import servicio_supervision_conteo as ss

SIN_PARTIDA = 'SIN PARTIDA'
SIN_FUENTE = 'SIN FUENTE'
PRECIO_MINIMO = Decimal('0.01')
CENTAVO = Decimal('0.01')

# Clasificador por Objeto del Gasto: partidas que aparecen en los formatos.
PARTIDAS = {
    '22301': 'UTENSILIOS PARA EL SERVICIO DE ALIMENTACIÓN',
    '25101': 'PRODUCTOS QUÍMICOS BÁSICOS',
    '25301': 'MEDICINAS Y PRODUCTOS FARMACÉUTICOS',
    '25401': 'MATERIALES, ACCESORIOS Y SUMINISTROS MÉDICOS',
    '25501': 'MATERIALES, ACCESORIOS Y SUMINISTROS DE LABORATORIO',
    '25901': 'OTROS PRODUCTOS QUÍMICOS',
    '27101': 'VESTUARIO Y UNIFORMES',
    '27501': 'BLANCOS Y OTROS PRODUCTOS TEXTILES, EXCEPTO PRENDAS DE VESTIR',
    '29501': 'REFACCIONES Y ACCESORIOS MENORES DE EQUIPO E INSTRUMENTAL MÉDICO Y DE LABORATORIO',
    '53101': 'EQUIPO MÉDICO Y DE LABORATORIO',
}
# Partidas que el Anexo 11 lista siempre, aunque no tengan existencias.
PARTIDAS_CONCENTRADO = ['25101', '25301', '25401', '25501', '25901', '27101', '27501', '29501']

# Categoría del producto → partida, cuando el lote no trae una válida. El orden importa:
# "REFACCIONES ... DE LABORATORIO" debe ganar antes que "LABORATORIO".
CATEGORIA_PARTIDA = [
    ('REFACCIONES', '29501'),
    ('MEDICAMENTO', '25301'),
    ('MATERIAL DE CURACION', '25401'),
    ('LABORATORIO', '25501'),
    ('BLANCOS', '27501'),
    ('VESTUARIO', '27101'),
    ('QUIMICOS BASICOS', '25101'),
    ('OTROS PRODUCTOS QUIMICOS', '25901'),
    ('EQUIPO MEDICO', '53101'),
]


def _sin_acentos(texto) -> str:
    texto = unicodedata.normalize('NFKD', str(texto or ''))
    return ''.join(c for c in texto if not unicodedata.combining(c)).upper()


def sumar_meses(fecha: date, meses: int) -> date:
    total = fecha.month - 1 + meses
    anio, mes = fecha.year + total // 12, total % 12 + 1
    return date(anio, mes, min(fecha.day, calendar.monthrange(anio, mes)[1]))


def _dinero(valor) -> Decimal:
    return Decimal(valor).quantize(CENTAVO, rounding=ROUND_HALF_UP)


def normalizar_partida(valor) -> Optional[str]:
    """'25301' y '2531' → '25301'. Cualquier otra cosa ('N/A', '000', un número de orden) → None."""
    texto = str(valor or '').strip()
    if re.fullmatch(r'[2-5]\d{4}', texto):
        return texto
    if re.fullmatch(r'[2-5]\d{3}', texto):
        return texto[:3] + '0' + texto[3]
    return None


def partida_por_categoria(nombre_categoria) -> Optional[str]:
    nombre = _sin_acentos(nombre_categoria)
    for patron, partida in CATEGORIA_PARTIDA:
        if patron in nombre:
            return partida
    return None


def fuente_de_orden(numero_orden) -> Optional[str]:
    """Sufijo del número de orden de suministro: '...-U013' → 'U013'; 'U0013' → 'U013'."""
    if not numero_orden or '-' not in numero_orden:
        return None
    sufijo = numero_orden.rsplit('-', 1)[1].strip().upper()
    m = re.fullmatch(r'([A-Z]{1,4})(\d{0,4})', sufijo)
    if not m:
        return None
    letras, digitos = m.groups()
    if len(digitos) > 3:
        digitos = digitos.lstrip('0').zfill(3)
    return letras + digitos


def fuentes_recursos_propios() -> set:
    """Fuentes que van al Anexo 5 (recursos propios); las demás van al Anexo 4 (IMSS-BIENESTAR).

    Se configura con CONTEO_FUENTES_RECURSOS_PROPIOS en settings (lista de códigos).
    """
    return {str(f).strip().upper() for f in getattr(settings, 'CONTEO_FUENTES_RECURSOS_PROPIOS', []) if f}


def tipo_insumo(producto, tipo_red) -> str:
    """'MEDICAMENTO - RED SECA' a partir de la categoría y del tipo de red del lote."""
    red = _sin_acentos(tipo_red)
    if 'FRI' in red:
        red = 'RED FRÍA'
    elif 'SECA' in red:
        red = 'RED SECA'
    else:
        red = ''
    categoria = (producto.categoria.nombre if producto.categoria_id else '').upper()
    return ' - '.join(p for p in (categoria, red) if p)


@dataclass
class AtributosLote:
    partida: str
    fuente: str
    precio: Decimal
    precio_estimado: bool = False
    tipo_red: str = ''
    orden_suministro: str = ''
    fecha_ingreso: Optional[date] = None


class _Atributos:
    """Calcula y guarda partida, fuente y precio por lote y por producto (pocas consultas)."""

    def __init__(self, lote_ids, producto_ids):
        self.lotes = {
            l.pk: l for l in Lote.objects.filter(pk__in=set(lote_ids)).select_related(
                'orden_suministro__fuente_financiamiento', 'producto__categoria')
        }
        self.productos = {p.pk: p for p in Producto.objects.filter(pk__in=set(producto_ids)).select_related('categoria')}
        self.precio_promedio = dict(
            Lote.objects.filter(producto_id__in=set(producto_ids), precio_unitario__gt=PRECIO_MINIMO)
            .order_by().values_list('producto_id').annotate(p=Avg('precio_unitario'))
        )
        self._por_lote = {}
        self._por_producto = {}

    def _precio_producto(self, producto) -> tuple:
        if producto.pk in self.precio_promedio:
            return _dinero(self.precio_promedio[producto.pk]), True
        ref = producto.precio_unitario_referencia
        if ref and ref > PRECIO_MINIMO:
            return _dinero(ref), True
        return Decimal('0'), True

    def de_lote(self, lote_id) -> Optional[AtributosLote]:
        if lote_id in self._por_lote:
            return self._por_lote[lote_id]
        lote = self.lotes.get(lote_id)
        if lote is None:
            return None
        os_ = lote.orden_suministro
        partida = (normalizar_partida(lote.partida)
                   or normalizar_partida(os_ and os_.partida_presupuestal)
                   or normalizar_partida(lote.producto.partida_presupuestal)
                   or partida_por_categoria(lote.producto.categoria.nombre if lote.producto.categoria_id else '')
                   or SIN_PARTIDA)
        fuente = None
        if os_ and os_.fuente_financiamiento:
            ff = os_.fuente_financiamiento
            fuente = (ff.codigo or ff.nombre or '').strip().upper() or None
        fuente = fuente or fuente_de_orden(os_ and os_.numero_orden) or (lote.fuente_datos or '').strip().upper() or SIN_FUENTE
        if lote.precio_unitario and lote.precio_unitario > PRECIO_MINIMO:
            precio, estimado = _dinero(lote.precio_unitario), False
        else:
            precio, estimado = self._precio_producto(lote.producto)
        attrs = AtributosLote(
            partida=partida, fuente=fuente, precio=precio, precio_estimado=estimado,
            tipo_red=lote.tipo_red or '', orden_suministro=(os_.numero_orden if os_ else '') or '',
            fecha_ingreso=lote.fecha_recepcion,
        )
        self._por_lote[lote_id] = attrs
        return attrs

    def de_producto(self, producto_id, sugerido: Optional[AtributosLote] = None) -> AtributosLote:
        """Para lo contado que no estaba en el sistema: los datos del lote principal de la clave."""
        if sugerido:
            return sugerido
        if producto_id not in self._por_producto:
            producto = self.productos[producto_id]
            precio, _ = self._precio_producto(producto)
            self._por_producto[producto_id] = AtributosLote(
                partida=(normalizar_partida(producto.partida_presupuestal)
                         or partida_por_categoria(producto.categoria.nombre if producto.categoria_id else '')
                         or SIN_PARTIDA),
                fuente=SIN_FUENTE, precio=precio, precio_estimado=True,
            )
        return self._por_producto[producto_id]


@dataclass
class FilaClave:
    """Un renglón de los anexos 3, 4 y 5: una clave dentro de una partida y una fuente."""
    partida: str
    fuente: str
    producto_id: int
    clave: str
    descripcion: str
    unidad_medida: str
    vueltas: int
    inicial: int = 0
    importe_inicial: Decimal = Decimal('0')
    precio_respaldo: Decimal = Decimal('0')
    precio_estimado: bool = False
    pendiente: bool = False
    sumas: list = field(default_factory=list)
    incompletas: set = field(default_factory=set)

    @property
    def precio(self) -> Decimal:
        if self.inicial:
            return _dinero(self.importe_inicial / self.inicial)
        return self.precio_respaldo

    @property
    def conteos(self) -> list:
        """Siempre tres columnas (primer, segundo y tercer conteo)."""
        valores = [None if n in self.incompletas else self.sumas[n] for n in range(self.vueltas)]
        return (valores + [None, None, None])[:3]

    @property
    def existencia(self) -> Optional[int]:
        if self.pendiente:
            return None
        return self.conteos[min(self.vueltas, 3) - 1]

    @property
    def importe_existencia(self) -> Optional[Decimal]:
        return None if self.existencia is None else _dinero(self.existencia * self.precio)

    @property
    def diferencia(self) -> Optional[int]:
        return None if self.existencia is None else self.existencia - self.inicial

    @property
    def importe_menos(self) -> Decimal:
        d = self.diferencia
        return _dinero(d * self.precio) if d and d < 0 else Decimal('0')

    @property
    def importe_mas(self) -> Decimal:
        d = self.diferencia
        return _dinero(d * self.precio) if d and d > 0 else Decimal('0')


@dataclass
class FilaLoteCarpeta:
    """Un renglón de los anexos 8 y 9: una clave + lote en el almacén."""
    partida: str
    fuente: str
    clave: str
    descripcion: str
    unidad_medida: str
    tipo_insumo: str
    numero_lote: str
    caducidad: Optional[date]
    precio: Decimal
    cantidad: int = 0
    pendiente: bool = False

    @property
    def importe(self) -> Decimal:
        return _dinero(self.cantidad * self.precio)


@dataclass
class Carpeta:
    campana: object
    almacen: object
    fecha: date
    filas: list
    lotes: list
    propias: set

    @property
    def institucion(self):
        return self.almacen.institucion

    @property
    def clues(self) -> str:
        inst = self.institucion
        return inst.ib_clue or inst.clue

    def filas_imss(self) -> list:
        return [f for f in self.filas if f.fuente not in self.propias]

    def filas_propias(self) -> list:
        return [f for f in self.filas if f.fuente in self.propias]

    def caducos(self) -> list:
        return [l for l in self.lotes if l.caducidad and l.caducidad < self.fecha and l.cantidad > 0]

    def proximos(self, meses: int = 6) -> list:
        limite = sumar_meses(self.fecha, meses)
        return [l for l in self.lotes if l.caducidad and self.fecha <= l.caducidad <= limite and l.cantidad > 0]

    def diferencias_por_partida(self) -> list:
        """Anexo 6: una fila por partida + fuente con el importe total y las diferencias."""
        grupos = {}
        for f in self.filas:
            g = grupos.setdefault((f.partida, f.fuente), {
                'partida': f.partida, 'descripcion': PARTIDAS.get(f.partida, ''), 'fuente': f.fuente,
                'importe': Decimal('0'), 'menos': Decimal('0'), 'mas': Decimal('0'), 'pendientes': 0})
            if f.existencia is None:
                g['pendientes'] += 1
                continue
            g['importe'] += f.importe_existencia
            g['menos'] += f.importe_menos
            g['mas'] += f.importe_mas
        return [grupos[k] for k in sorted(grupos, key=lambda k: (orden_partida(k[0]), k[1]))]

    def calidad(self) -> dict:
        """Lo que conviene revisar antes de imprimir."""
        fuentes = defaultdict(lambda: {'claves': 0, 'piezas': 0, 'importe': Decimal('0')})
        for f in self.filas:
            d = fuentes[f.fuente]
            d['claves'] += 1
            d['piezas'] += f.inicial
            d['importe'] += _dinero(f.inicial * f.precio)
        return {
            'claves': len(self.filas),
            'pendientes': sum(1 for f in self.filas if f.pendiente),
            'sin_partida': sum(1 for f in self.filas if f.partida == SIN_PARTIDA),
            'sin_fuente': sum(1 for f in self.filas if f.fuente == SIN_FUENTE),
            'precio_estimado': sum(1 for f in self.filas if f.precio_estimado and f.precio),
            'sin_precio': sum(1 for f in self.filas if not f.precio),
            'fuentes': sorted(
                ({'fuente': k, 'propia': k in self.propias, **v} for k, v in fuentes.items()),
                key=lambda d: -d['piezas']),
        }


def orden_partida(partida) -> tuple:
    return (partida == SIN_PARTIDA, partida)


def por_partida(filas: list) -> list:
    """[(partida, descripción, filas)] en orden de partida; SIN PARTIDA al final."""
    grupos = defaultdict(list)
    for f in filas:
        grupos[f.partida].append(f)
    return [(p, PARTIDAS.get(p, ''), grupos[p]) for p in sorted(grupos, key=orden_partida)]


def armar_carpeta(campana, almacen, fecha: date = None) -> Carpeta:
    fecha = fecha or timezone.localdate()
    filas_dif = ss.diferencias(campana, almacen)
    lote_ids = {lid for f in filas_dif for lid, _ in f.lotes_foto}
    lote_ids |= {f.lote_linea_id for f in filas_dif if f.lote_linea_id}
    atributos = _Atributos(lote_ids, {f.producto_id for f in filas_dif})

    # Lote principal (más piezas en la foto) de cada clave: lo hereda lo contado fuera del sistema.
    principal = {}
    for f in filas_dif:
        for lid, cant in f.lotes_foto:
            if f.producto_id not in principal or cant > principal[f.producto_id][1]:
                principal[f.producto_id] = (lid, cant)

    def atributos_fila(f) -> AtributosLote:
        lid = f.lotes_foto[0][0] if f.lotes_foto else f.lote_linea_id
        attrs = atributos.de_lote(lid) if lid else None
        if attrs is None:
            sugerido = atributos.de_lote(principal[f.producto_id][0]) if f.producto_id in principal else None
            attrs = atributos.de_producto(f.producto_id, sugerido)
        return attrs

    claves = {}
    lotes = {}
    for f in filas_dif:
        attrs = atributos_fila(f)
        producto = atributos.productos[f.producto_id]
        um = (producto.unidad_medida or '').upper()

        fila = claves.get((attrs.partida, attrs.fuente, f.producto_id))
        if fila is None:
            fila = claves[(attrs.partida, attrs.fuente, f.producto_id)] = FilaClave(
                partida=attrs.partida, fuente=attrs.fuente, producto_id=f.producto_id, clave=f.clave_cnis,
                descripcion=f.descripcion, unidad_medida=um, vueltas=campana.vueltas,
                precio_respaldo=attrs.precio, sumas=[0] * campana.vueltas)
        for lid, cant in f.lotes_foto:
            a = atributos.de_lote(lid) or attrs
            fila.inicial += cant
            fila.importe_inicial += cant * a.precio
            fila.precio_estimado |= a.precio_estimado
        if not f.lotes_foto:
            fila.precio_estimado |= attrs.precio_estimado
        for n, c in enumerate(f.conteos):
            if c is None:
                fila.incompletas.add(n)
            else:
                fila.sumas[n] += c
        fila.pendiente |= f.estado == ss.PENDIENTE

        lote = lotes.get((f.producto_id, normalizar_lote(f.numero_lote)))
        if lote is None:
            lote = lotes[(f.producto_id, normalizar_lote(f.numero_lote))] = FilaLoteCarpeta(
                partida=attrs.partida, fuente=attrs.fuente, clave=f.clave_cnis, descripcion=f.descripcion,
                unidad_medida=um, tipo_insumo=tipo_insumo(producto, attrs.tipo_red), numero_lote=f.numero_lote,
                caducidad=f.caducidad_conteo or f.caducidad_sistema, precio=attrs.precio)
        if lote.caducidad is None:
            lote.caducidad = f.caducidad_conteo or f.caducidad_sistema
        if f.estado == ss.PENDIENTE:
            # Mientras no se termine de contar, se reporta lo que dice el sistema.
            lote.pendiente = True
            lote.cantidad += f.sistema or 0
        else:
            lote.cantidad += f.final or 0

    filas = sorted(claves.values(), key=lambda r: (orden_partida(r.partida), r.fuente, r.clave))
    filas_lote = sorted(lotes.values(), key=lambda r: (orden_partida(r.partida), r.clave, r.caducidad or date.max))
    return Carpeta(campana=campana, almacen=almacen, fecha=fecha, filas=filas, lotes=filas_lote,
                   propias=fuentes_recursos_propios())


def concentrado(campana, fecha: date = None) -> list:
    """Anexo 11: piezas y monto de la existencia física por almacén (CLUES) y partida."""
    salida = []
    cas = CampanaAlmacen.objects.filter(campana=campana, fecha_inicio__isnull=False).select_related(
        'almacen__institucion').order_by('almacen__nombre')
    for n, ca in enumerate(cas, start=1):
        carpeta = armar_carpeta(campana, ca.almacen, fecha)
        partidas = {p: {'piezas': 0, 'monto': Decimal('0')} for p in PARTIDAS_CONCENTRADO}
        pendientes = 0
        for f in carpeta.filas:
            if f.existencia is None:
                pendientes += 1
                continue
            d = partidas.setdefault(f.partida, {'piezas': 0, 'monto': Decimal('0')})
            d['piezas'] += f.existencia
            d['monto'] += f.importe_existencia
        salida.append({
            'consecutivo': n,
            'entidad': (carpeta.institucion.estado or '').upper(),
            'clues': carpeta.clues,
            'almacen': ca.almacen.nombre,
            'partidas': [(p, partidas[p]) for p in sorted(partidas, key=orden_partida)],
            'pendientes': pendientes,
        })
    return salida
