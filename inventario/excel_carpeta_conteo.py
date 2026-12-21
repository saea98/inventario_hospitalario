"""Excel de la carpeta del inventario físico con la estructura de los formatos oficiales.

Cada anexo es una hoja con el encabezado institucional, los datos de la unidad, las
secciones por partida presupuestal, totales y el bloque de firmas. Las cifras se escriben
como valores (no fórmulas) para que el archivo se lea igual en cualquier programa.
"""
from io import BytesIO
from pathlib import Path

from openpyxl import Workbook
from openpyxl.drawing.image import Image
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from . import servicio_carpeta_conteo as sc

RECURSOS = Path(__file__).resolve().parent / 'recursos' / 'carpeta_inventario'
VERDE = '235B4E'
DORADO = 'CC9900'
VINO = '9F2241'
BEIGE = 'DDC9A3'
FRANJA = 'EFF5F3'

FMT = {
    'int': '#,##0',
    'money': '"$"#,##0.00',
    'date': 'DD/MM/YYYY',
}
_LINEA = Side(style='thin', color='808080')
BORDE = Border(left=_LINEA, right=_LINEA, top=_LINEA, bottom=_LINEA)

FIRMAS = [
    'JEFATURA DE SERVICIOS ADMINISTRATIVOS Y FINANZAS',
    'JEFATURA DEL DEPARTAMENTO DE CONTROL DE ABASTO',
    'RESPONSABLE DEL ALMACÉN',
]
FIRMAS_CONCENTRADO = [
    'JEFATURA DE SERVICIOS ADMINISTRATIVOS Y FINANZAS',
    'JEFATURA DEL DEPARTAMENTO DE CONTROL DE ABASTO',
    'JEFATURA DE OFICINA DE INSUMOS',
    'JEFE O RESPONSABLE DEL ALMACÉN',
]


def _suma(valores):
    """Total de una columna; en blanco si algún renglón está en blanco (conteo pendiente)."""
    valores = list(valores)
    if any(v is None for v in valores):
        return None
    return sum(valores)


class Hoja:
    def __init__(self, wb, nombre, titulo, columnas, datos_unidad=None, subtitulo=None):
        """columnas: [(encabezado, ancho, formato)] con formato en int, money, date, text o wrap."""
        self.ws = wb.create_sheet(nombre[:31])
        self.columnas = columnas
        self.n = len(columnas)
        for i, (_, ancho, _) in enumerate(columnas, start=1):
            self.ws.column_dimensions[get_column_letter(i)].width = ancho
        self.fila = 1
        self._imagen('encabezado.png', 'A1', alto_filas=6)
        self.fila = 8
        for texto, negrita in (('UNIDAD DE ADMINISTRACIÓN Y FINANZAS', True),
                               ('COORDINACIÓN DE RECURSOS MATERIALES', True),
                               ('COORDINACIÓN TÉCNICA DE ABASTO DE INSUMOS PARA LA SALUD', False)):
            self._linea(texto, Font(bold=negrita, size=11))
        self.fila += 1
        self._linea(titulo, Font(bold=True, size=12, color='FFFFFF'), relleno=DORADO, alto=22)
        if subtitulo:
            self._linea(subtitulo, Font(bold=True, size=11), relleno=BEIGE)
        self.fila += 1
        for etiqueta, valor in (datos_unidad or []):
            self.ws.cell(self.fila, 1, etiqueta).font = Font(bold=True)
            self.ws.merge_cells(start_row=self.fila, start_column=1, end_row=self.fila, end_column=3)
            c = self.ws.cell(self.fila, 4, valor)
            self.ws.merge_cells(start_row=self.fila, start_column=4, end_row=self.fila, end_column=min(self.n, 7))
            c.alignment = Alignment(horizontal='left')
            self.fila += 1
        self.fila += 1
        self._configurar_impresion()

    def _imagen(self, archivo, celda, alto_filas):
        ruta = RECURSOS / archivo
        if not ruta.exists():
            return
        img = Image(str(ruta))
        ancho_hoja = sum(a for _, a, _ in self.columnas) * 7
        escala = min(1.0, ancho_hoja / img.width)
        img.width, img.height = int(img.width * escala), int(img.height * escala)
        self.ws.add_image(img, celda)
        alto_fila = max(15, img.height / alto_filas * 0.75 + 1)
        for r in range(self.fila, self.fila + alto_filas):
            self.ws.row_dimensions[r].height = alto_fila

    def _linea(self, texto, fuente, relleno=None, alto=None):
        c = self.ws.cell(self.fila, 1, texto)
        self.ws.merge_cells(start_row=self.fila, start_column=1, end_row=self.fila, end_column=self.n)
        c.font = fuente
        c.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
        if relleno:
            c.fill = PatternFill('solid', fgColor=relleno)
        if alto:
            self.ws.row_dimensions[self.fila].height = alto
        self.fila += 1

    def seccion(self, texto):
        c = self.ws.cell(self.fila, 1, texto)
        c.font = Font(bold=True, color=VINO)
        self.ws.merge_cells(start_row=self.fila, start_column=1, end_row=self.fila, end_column=self.n)
        self.fila += 1

    def encabezados(self):
        for i, (texto, _, _) in enumerate(self.columnas, start=1):
            c = self.ws.cell(self.fila, i, texto)
            c.font = Font(bold=True, color='FFFFFF', size=9)
            c.fill = PatternFill('solid', fgColor=VERDE)
            c.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
            c.border = BORDE
        self.ws.row_dimensions[self.fila].height = 42
        self.fila += 1

    def renglon(self, valores, franja=False):
        for i, (valor, (_, _, formato)) in enumerate(zip(valores, self.columnas), start=1):
            c = self.ws.cell(self.fila, i, valor)
            c.border = BORDE
            c.font = Font(size=9)
            if formato in FMT:
                c.number_format = FMT[formato]
            c.alignment = Alignment(vertical='top', wrap_text=formato == 'wrap',
                                    horizontal='center' if formato in ('date', 'text') else None)
            if franja:
                c.fill = PatternFill('solid', fgColor=FRANJA)
        self.fila += 1

    def total(self, etiqueta, valores: dict, col_etiqueta: int, relleno=None):
        """valores: {número de columna (1 = A): valor}."""
        c = self.ws.cell(self.fila, col_etiqueta, etiqueta)
        c.font = Font(bold=True, size=9, color='FFFFFF' if relleno else None)
        c.alignment = Alignment(horizontal='left' if relleno else 'right', vertical='center', wrap_text=bool(relleno))
        if relleno:
            self.ws.row_dimensions[self.fila].height = 30
        for col, valor in valores.items():
            c = self.ws.cell(self.fila, col, valor)
            c.font = Font(bold=True, size=9, color='FFFFFF' if relleno else None)
            c.border = BORDE
            formato = self.columnas[col - 1][2]
            if formato in FMT:
                c.number_format = FMT[formato]
            c.alignment = Alignment(vertical='center', wrap_text=formato == 'wrap')
        if relleno:
            for col in range(1, self.n + 1):
                self.ws.cell(self.fila, col).fill = PatternFill('solid', fgColor=relleno)
        self.fila += 2

    def nota(self, texto):
        c = self.ws.cell(self.fila, 1, texto)
        c.font = Font(italic=True, size=9, color='555555')
        self.ws.merge_cells(start_row=self.fila, start_column=1, end_row=self.fila, end_column=self.n)
        self.fila += 1

    def firmas(self, cargos):
        self.fila += 3
        bloques = len(cargos)
        ancho = max(1, self.n // bloques)
        for k, cargo in enumerate(cargos):
            ini = 1 + k * ancho
            fin = self.n if k == bloques - 1 else ini + ancho - 1
            if fin - ini >= 2:  # deja un margen entre firmas
                fin -= 1
            for r, (texto, negrita) in enumerate((('NOMBRE, CARGO Y FIRMA', False), (cargo, True))):
                c = self.ws.cell(self.fila + r, ini, texto)
                c.font = Font(bold=negrita, size=9)
                c.alignment = Alignment(horizontal='center', vertical='top', wrap_text=True)
                self.ws.merge_cells(start_row=self.fila + r, start_column=ini, end_row=self.fila + r, end_column=fin)
            for col in range(ini, fin + 1):
                self.ws.cell(self.fila, col).border = Border(top=Side(style='thin', color='000000'))
        self.ws.row_dimensions[self.fila + 1].height = 28
        self.fila += 3
        self._imagen('pie.png', f'A{self.fila}', alto_filas=3)
        self.fila += 3

    def _configurar_impresion(self):
        ws = self.ws
        ws.page_setup.orientation = 'landscape'
        ws.page_setup.paperSize = ws.PAPERSIZE_LETTER
        ws.page_setup.fitToWidth = 1
        ws.page_setup.fitToHeight = 0
        ws.sheet_properties.pageSetUpPr.fitToPage = True
        ws.print_options.horizontalCentered = True
        ws.page_margins.left = ws.page_margins.right = 0.4
        ws.oddFooter.center.text = 'Hoja &P de &N'
        ws.oddFooter.center.size = 8


def _datos_unidad(carpeta):
    return [
        ('UNIDAD:', carpeta.almacen.nombre),
        ('CLUES:', carpeta.clues),
        ('FECHA DE ELABORACIÓN:', carpeta.fecha.strftime('%d/%m/%Y')),
    ]


def _titulo_partida(partida, descripcion):
    return f'PARTIDA: {partida}  "{descripcion}"' if descripcion else f'PARTIDA: {partida}'


COLS_LISTADO = [
    ('CONSECUTIVO', 9, 'int'),
    ('FUENTE DE FINANCIAMIENTO', 14, 'text'),
    ('CLAVE', 17, 'text'),
    ('DESCRIPCIÓN', 55, 'wrap'),
    ('UNIDAD DE MEDIDA', 13, 'text'),
    ('CIFRA INICIAL', 11, 'int'),
    ('CIFRA PRIMER CONTEO', 11, 'int'),
    ('CIFRA SEGUNDO CONTEO', 11, 'int'),
    ('TERCER CONTEO', 11, 'int'),
]

COLS_INVENTARIO = [
    ('CONSECUTIVO', 9, 'int'),
    ('FUENTE DE FINANCIAMIENTO', 13, 'text'),
    ('CLAVE', 17, 'text'),
    ('DESCRIPCIÓN', 48, 'wrap'),
    ('UNIDAD DE MEDIDA', 12, 'text'),
    ('CIFRA INICIAL', 10, 'int'),
    ('PRECIO UNITARIO', 12, 'money'),
    ('CIFRA PRIMER CONTEO', 10, 'int'),
    ('CIFRA SEGUNDO CONTEO', 10, 'int'),
    ('TERCER CONTEO', 10, 'int'),
    ('EXISTENCIA FÍSICA (PIEZAS)', 11, 'int'),
    ('IMPORTE EXISTENCIA FÍSICA', 15, 'money'),
    ('DIFERENCIA EN PIEZAS', 11, 'int'),
    ('IMPORTE DIFERENCIA DE MENOS', 14, 'money'),
    ('IMPORTE DIFERENCIA DE MÁS', 14, 'money'),
]


def hoja_listado(wb, carpeta):
    """Anexo 3. Listado general de medicamentos, material de curación y demás insumos para la salud."""
    h = Hoja(wb, 'ANEXO 3 LISTADO GENERAL',
             'LISTADO GENERAL DE MEDICAMENTOS, MATERIAL DE CURACIÓN Y DEMÁS INSUMOS PARA LA SALUD',
             COLS_LISTADO, _datos_unidad(carpeta))
    for partida, descripcion, filas in sc.por_partida(carpeta.filas):
        h.seccion(_titulo_partida(partida, descripcion))
        h.encabezados()
        for i, f in enumerate(filas, start=1):
            h.renglon([i, f.fuente, f.clave, f.descripcion, f.unidad_medida, f.inicial, *f.conteos], franja=i % 2 == 0)
        h.total('TOTAL', {
            6: sum(f.inicial for f in filas),
            **{7 + n: _suma(f.conteos[n] for f in filas) for n in range(3)},
        }, col_etiqueta=5)
    if not carpeta.filas:
        h.nota('Sin existencias en la foto del sistema.')
    h.firmas(FIRMAS)


def hoja_inventario(wb, carpeta, filas, nombre, titulo):
    """Anexos 4 (IMSS-BIENESTAR) y 5 (recursos propios)."""
    h = Hoja(wb, nombre, titulo, COLS_INVENTARIO, _datos_unidad(carpeta))
    for partida, descripcion, grupo in sc.por_partida(filas):
        h.seccion(_titulo_partida(partida, descripcion))
        h.encabezados()
        for i, f in enumerate(grupo, start=1):
            h.renglon([
                i, f.fuente, f.clave, f.descripcion, f.unidad_medida, f.inicial, f.precio, *f.conteos,
                f.existencia, f.importe_existencia, f.diferencia,
                f.importe_menos if f.existencia is not None else None,
                f.importe_mas if f.existencia is not None else None,
            ], franja=i % 2 == 0)
        h.total('TOTAL', {
            6: sum(f.inicial for f in grupo),
            **{8 + n: _suma(f.conteos[n] for f in grupo) for n in range(3)},
            11: _suma(f.existencia for f in grupo),
            12: _suma(f.importe_existencia for f in grupo),
            13: _suma(f.diferencia for f in grupo),
            14: sum(f.importe_menos for f in grupo),
            15: sum(f.importe_mas for f in grupo),
        }, col_etiqueta=5)
    if not filas:
        h.nota('Sin insumos en este reporte.')
    h.firmas(FIRMAS)


def hoja_diferencias(wb, carpeta):
    """Anexo 6. Reporte de diferencias de inventario (por partida y fuente)."""
    cols = [
        ('PARTIDA PRESUPUESTAL', 13, 'text'),
        ('DESCRIPCIÓN DE LA PARTIDA', 45, 'wrap'),
        ('FUENTE DE FINANCIAMIENTO', 15, 'text'),
        ('IMPORTE TOTAL DE LA PARTIDA', 18, 'money'),
        ('IMPORTE DE DIFERENCIA DE MENOS', 18, 'money'),
        ('IMPORTE DE DIFERENCIA DE MÁS', 18, 'money'),
        ('OBSERVACIONES', 45, 'wrap'),
    ]
    h = Hoja(wb, 'ANEXO 6 DIFERENCIAS', 'REPORTE DE DIFERENCIAS DE INVENTARIO', cols, _datos_unidad(carpeta))
    h.encabezados()
    grupos = carpeta.diferencias_por_partida()
    for i, g in enumerate(grupos, start=1):
        obs = f'{g["pendientes"]} clave(s) con conteo pendiente' if g['pendientes'] else ''
        h.renglon([g['partida'], g['descripcion'], g['fuente'], g['importe'], g['menos'], g['mas'], obs],
                  franja=i % 2 == 0)
    h.total('TOTAL', {
        4: sum(g['importe'] for g in grupos),
        5: sum(g['menos'] for g in grupos),
        6: sum(g['mas'] for g in grupos),
    }, col_etiqueta=3)
    h.firmas(FIRMAS)


def _hoja_lotes(wb, carpeta, nombre, titulo, cols, lotes, renglon, col_cantidad, col_importe, subtitulo=None):
    h = Hoja(wb, nombre, titulo, cols, _datos_unidad(carpeta), subtitulo=subtitulo)
    h.encabezados()
    for i, l in enumerate(lotes, start=1):
        h.renglon(renglon(i, l), franja=i % 2 == 0)
    h.total('TOTAL', {
        col_cantidad: sum(l.cantidad for l in lotes),
        col_importe: sum(l.importe for l in lotes),
    }, col_etiqueta=col_cantidad - 1)
    if any(l.pendiente for l in lotes):
        h.nota('Los lotes marcados "Conteo pendiente" muestran la cantidad del sistema.')
    h.firmas(FIRMAS)


def hoja_caducos(wb, carpeta):
    """Anexo 8. Reporte de insumos para la salud caducos."""
    cols = [
        ('CONSECUTIVO', 9, 'int'),
        ('PARTIDA PRESUPUESTAL', 11, 'text'),
        ('CLAVE', 17, 'text'),
        ('DESCRIPCIÓN', 42, 'wrap'),
        ('UNIDAD DE MEDIDA', 12, 'text'),
        ('TIPO DE INSUMO', 16, 'wrap'),
        ('CANTIDAD', 10, 'int'),
        ('FUENTE DE FINANCIAMIENTO', 13, 'text'),
        ('PRECIO UNITARIO', 12, 'money'),
        ('IMPORTE', 14, 'money'),
        ('LOTE', 14, 'text'),
        ('CADUCIDAD', 12, 'date'),
        ('REPORTADO A IMSS-BIENESTAR A TRAVÉS DE LA CÉDULA DE VERIFICACIÓN (SI/NO)', 18, 'text'),
        ('OBSERVACIONES', 30, 'wrap'),
    ]

    def renglon(i, l):
        return [i, l.partida, l.clave, l.descripcion, l.unidad_medida, l.tipo_insumo, l.cantidad, l.fuente,
                l.precio, l.importe, l.numero_lote, l.caducidad, '', 'Conteo pendiente' if l.pendiente else '']

    _hoja_lotes(wb, carpeta, 'ANEXO 8 CADUCOS', 'REPORTE DE INSUMOS PARA LA SALUD CADUCOS', cols,
                carpeta.caducos(), renglon, col_cantidad=7, col_importe=10)


def hoja_proximos(wb, carpeta, meses):
    """Anexo 9. Reporte de insumos para la salud próximos a caducar."""
    cols = [
        ('CONSECUTIVO', 9, 'int'),
        ('PARTIDA PRESUPUESTAL', 11, 'text'),
        ('CLAVE', 17, 'text'),
        ('DESCRIPCIÓN', 45, 'wrap'),
        ('UNIDAD DE MEDIDA', 12, 'text'),
        ('CANTIDAD', 10, 'int'),
        ('FUENTE DE FINANCIAMIENTO', 13, 'text'),
        ('PRECIO UNITARIO', 12, 'money'),
        ('IMPORTE', 14, 'money'),
        ('LOTE', 14, 'text'),
        ('CADUCIDAD', 12, 'date'),
        ('CUENTA CON CARTA CANJE (SI/NO)', 12, 'text'),
        ('ACCIONES PARA SU ABASTO', 35, 'wrap'),
    ]

    def renglon(i, l):
        return [i, l.partida, l.clave, l.descripcion, l.unidad_medida, l.cantidad, l.fuente, l.precio,
                l.importe, l.numero_lote, l.caducidad, '', 'Conteo pendiente' if l.pendiente else '']

    _hoja_lotes(wb, carpeta, 'ANEXO 9 PROX A CADUCAR', 'REPORTE DE INSUMOS PARA LA SALUD PRÓXIMOS A CADUCAR',
                cols, carpeta.proximos(meses), renglon, col_cantidad=6, col_importe=9,
                subtitulo=f'CADUCIDAD DEL {carpeta.fecha:%d/%m/%Y} AL {sc.sumar_meses(carpeta.fecha, meses):%d/%m/%Y}'
                          f' ({meses} MESES)')


def hoja_concentrado(wb, campana, almacenes, ejercicio):
    """Anexo 11. Concentrado general por partida presupuestal del resultado del inventario físico."""
    cols = [
        ('CONSECUTIVO', 12, 'int'),
        ('ENTIDAD', 20, 'text'),
        ('CLUES', 20, 'text'),
        ('ALMACÉN / UNIDAD MÉDICA', 40, 'wrap'),
        ('PARTIDA PRESUPUESTAL', 14, 'text'),
        ('PIEZAS', 14, 'int'),
        ('MONTO', 18, 'money'),
    ]
    h = Hoja(wb, 'ANEXO 11 CONCENTRADO',
             'CONCENTRADO GENERAL POR PARTIDA PRESUPUESTAL DEL RESULTADO DEL INVENTARIO FÍSICO', cols,
             subtitulo=f'EJERCICIO {ejercicio}     |     ANEXO 11-A (INSUMOS PROPIOS-IMSS BIENESTAR)')
    h.encabezados()
    por_entidad = {}
    for a in almacenes:
        for i, (partida, d) in enumerate(a['partidas']):
            h.renglon([a['consecutivo'], a['entidad'], a['clues'], a['almacen'], partida, d['piezas'], d['monto']],
                      franja=i % 2 == 1)
        piezas = sum(d['piezas'] for _, d in a['partidas'])
        monto = sum(d['monto'] for _, d in a['partidas'])
        h.total('SUBTOTAL POR CLUES', {2: a['entidad'], 3: a['clues'], 4: a['almacen'], 6: piezas, 7: monto},
                col_etiqueta=1, relleno=VERDE)
        h.fila -= 1
        if a['pendientes']:
            h.nota(f'{a["almacen"]}: {a["pendientes"]} clave(s) con conteo pendiente no se incluyen.')
        e = por_entidad.setdefault(a['entidad'], [0, 0])
        e[0] += piezas
        e[1] += monto
    h.fila += 1
    for entidad, (piezas, monto) in por_entidad.items():
        h.total('TOTAL POR ENTIDAD FEDERATIVA', {2: entidad, 6: piezas, 7: monto}, col_etiqueta=1, relleno=VERDE)
        h.fila -= 1
    if not almacenes:
        h.nota('Ningún almacén de la campaña ha iniciado el conteo.')
    h.firmas(FIRMAS_CONCENTRADO)


ANEXOS = {
    '3': 'Anexo 3. Listado general',
    '4': 'Anexo 4. Inventario físico IMSS-BIENESTAR',
    '5': 'Anexo 5. Inventario físico con recursos propios',
    '6': 'Anexo 6. Reporte de diferencias',
    '8': 'Anexo 8. Insumos caducos',
    '9': 'Anexo 9. Insumos próximos a caducar',
}


def libro_carpeta(carpeta, anexos=None, meses=6) -> bytes:
    wb = Workbook()
    wb.remove(wb.active)
    for anexo in anexos or list(ANEXOS):
        if anexo == '3':
            hoja_listado(wb, carpeta)
        elif anexo == '4':
            hoja_inventario(wb, carpeta, carpeta.filas_imss(), 'ANEXO 4 IMSS-BIENESTAR',
                            'REPORTE DE INVENTARIO FÍSICO DE INSUMOS MÉDICOS IMSS-BIENESTAR')
        elif anexo == '5':
            hoja_inventario(wb, carpeta, carpeta.filas_propias(), 'ANEXO 5 RECURSOS PROPIOS',
                            'REPORTE DE INVENTARIO FÍSICO DE INSUMOS MÉDICOS CON RECURSOS PROPIOS')
        elif anexo == '6':
            hoja_diferencias(wb, carpeta)
        elif anexo == '8':
            hoja_caducos(wb, carpeta)
        elif anexo == '9':
            hoja_proximos(wb, carpeta, meses)
        else:
            raise ValueError(f'Anexo no disponible: {anexo}')
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def libro_concentrado(campana, almacenes, ejercicio) -> bytes:
    wb = Workbook()
    wb.remove(wb.active)
    hoja_concentrado(wb, campana, almacenes, ejercicio)
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()
