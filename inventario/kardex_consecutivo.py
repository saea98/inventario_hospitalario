"""
Kardex consecutivo de un lote (formato MACHOTE KARDEX 2026).

La existencia sigue la misma regla que el reporte de Existencias
(``Lote.cantidad_disponible``): el último renglón termina en esa cifra y los
saldos anteriores se calculan hacia atrás con las entradas y salidas.
Los movimientos no guardan ubicación, por eso el kardex es por lote.
Los ajustes registrados dos veces se cuentan una sola vez (no se borra nada).
"""

from copy import copy
from datetime import timedelta
from pathlib import Path

import openpyxl
from django.utils import timezone
from openpyxl.styles import Alignment, Font

from .comparativo_inventario_utils import signo_movimiento
from .propuesta_utils import cantidad_existencia_fisica_lote_como_reporte_existencias

PLANTILLA = Path(__file__).resolve().parent / 'plantillas' / 'kardex_consecutivo.xlsx'
FILA_INICIAL = 4
COLUMNAS = 13  # A..M
VENTANA_REPETIDO = timedelta(minutes=5)
MARCA_EDICION = '(Edición de ubicaciones)'


def _detalle(mov):
    """Texto de la columna 'Unidad médica' (procedencia o destino)."""
    motivo = (mov.motivo or '').strip()
    if mov.tipo_movimiento == 'CONTEO_VERIFICADO':
        return f'Conteo físico verificado: {mov.cantidad_nueva}'
    if mov.institucion_destino:
        nombre = mov.institucion_destino.denominacion
        return f'Reversión: {nombre}' if motivo.lower().startswith('reversi') else nombre
    primera_linea = motivo.splitlines()[0] if motivo else mov.get_tipo_movimiento_display()
    return primera_linea.replace(' (Edición de ubicaciones)', '')[:90]


def separar_repetidos(movimientos):
    """
    Un mismo ajuste puede quedar registrado por el ajuste de inventario y otra
    vez por la edición de ubicaciones. Se considera repetido si coinciden tipo,
    cantidad y cantidad resultante, ocurren en menos de 5 minutos y solo uno de
    los dos viene de la edición de ubicaciones.

    Recibe los movimientos en orden cronológico y devuelve
    (movimientos_a_contar, ids_con_repetido).
    """
    repetidos = set()
    con_repetido = set()
    for i, primero in enumerate(movimientos):
        if primero.id in repetidos or not primero.tipo_movimiento.startswith('AJUSTE'):
            continue
        for segundo in movimientos[i + 1:]:
            if segundo.fecha_movimiento - primero.fecha_movimiento > VENTANA_REPETIDO:
                break
            if (
                segundo.id not in repetidos
                and segundo.tipo_movimiento == primero.tipo_movimiento
                and segundo.cantidad == primero.cantidad
                and segundo.cantidad_nueva == primero.cantidad_nueva
                and (MARCA_EDICION in (primero.motivo or '')) != (MARCA_EDICION in (segundo.motivo or ''))
            ):
                repetidos.add(segundo.id)
                con_repetido.add(primero.id)
                break
    return [m for m in movimientos if m.id not in repetidos], con_repetido


def construir_kardex_consecutivo(lote):
    movimientos = list(
        lote.movimientos.filter(anulado=False)
        .exclude(tipo_movimiento='AJUSTE_DATOS_LOTE')
        .select_related('usuario', 'institucion_destino')
        .order_by('fecha_movimiento', 'id')
    )
    movimientos, con_repetido = separar_repetidos(movimientos)

    existencia_actual = cantidad_existencia_fisica_lote_como_reporte_existencias(lote)
    neto = sum(signo_movimiento(m.tipo_movimiento) * m.cantidad for m in movimientos)
    saldo_inicial = existencia_actual - neto
    saldo_registrado = movimientos[0].cantidad_anterior if movimientos else existencia_actual
    saldo = saldo_inicial
    total_entradas = total_salidas = 0
    filas = []
    for mov in movimientos:
        signo = signo_movimiento(mov.tipo_movimiento)
        entrada = mov.cantidad if signo > 0 else 0
        salida = mov.cantidad if signo < 0 else 0
        saldo += entrada - salida
        total_entradas += entrada
        total_salidas += salida
        usuario = mov.usuario
        filas.append({
            'fecha': timezone.localtime(mov.fecha_movimiento).date(),
            'entrada': entrada or None,
            'salida': salida or None,
            'existencia': saldo,
            'unidad_medica': _detalle(mov) + (
                ' * (registrado 2 veces, se cuenta 1)' if mov.id in con_repetido else ''
            ),
            'folio': mov.folio or mov.pedido or mov.documento_referencia or '',
            'registro': (usuario.get_full_name() or usuario.username) if usuario else '',
        })

    ubicaciones = list(lote.ubicaciones_detalle.select_related('ubicacion').order_by('ubicacion__codigo'))
    if len(ubicaciones) == 1:
        texto_ubicacion = ubicaciones[0].ubicacion.codigo
    elif ubicaciones:
        texto_ubicacion = ' / '.join(f'{u.ubicacion.codigo} ({u.cantidad})' for u in ubicaciones)
    else:
        texto_ubicacion = 'SIN UBICACIÓN'

    producto = lote.producto
    clave_saica = (lote.clave_saica or '').strip()
    return {
        'etiqueta_clave': 'CLAVE SAICA' if clave_saica else 'CLAVE CNIS',
        'clave': clave_saica or producto.clave_cnis,
        'descripcion': producto.descripcion,
        'umd': (lote.unidad_saica if clave_saica else '') or producto.unidad_medida,
        'ubicacion': texto_ubicacion,
        'almacen': lote.almacen.nombre if lote.almacen else '',
        'lote': lote.numero_lote,
        'caducidad': lote.fecha_caducidad,
        'filas': filas,
        'saldo_inicial': saldo_inicial,
        'repetidos': len(con_repetido),
        'total_entradas': total_entradas,
        'total_salidas': total_salidas,
        'saldo_registrado': saldo_registrado,
        'existencia_actual': existencia_actual,
        'diferencia': saldo_inicial - saldo_registrado,
    }


def texto_conciliacion(kardex):
    texto = (
        f"Existencia actual en sistema: {kardex['existencia_actual']}"
        f"  |  Saldo inicial calculado: {kardex['saldo_inicial']}"
    )
    if kardex['repetidos']:
        texto += f"  |  Ajustes repetidos contados una vez: {kardex['repetidos']}"
    if kardex['diferencia']:
        return (
            f"{texto}  |  EL HISTORIAL NO CUADRA: saldo inicial registrado "
            f"{kardex['saldo_registrado']} (diferencia {kardex['diferencia']:+d})"
        )
    return f'{texto}  |  Historial cuadrado'


def libro_kardex_consecutivo(kardex):
    """Llena la plantilla del machote y devuelve el libro de openpyxl."""
    wb = openpyxl.load_workbook(PLANTILLA)
    ws = wb.active

    estilos = [copy(ws.cell(FILA_INICIAL, c)._style) for c in range(1, COLUMNAS + 1)]
    for rango in list(ws.merged_cells.ranges):
        if rango.min_row >= FILA_INICIAL:
            ws.unmerge_cells(str(rango))
    if ws.max_row >= FILA_INICIAL:
        ws.delete_rows(FILA_INICIAL, ws.max_row - FILA_INICIAL + 1)

    def ajustar(celda, tamano, horizontal='center'):
        fuente = copy(celda.font)
        celda.font = Font(name=fuente.name, size=tamano, bold=fuente.bold)
        celda.alignment = Alignment(horizontal=horizontal, vertical='center', wrap_text=True)

    def escribir(celda, valor):
        ws[celda] = valor
        # Los textos del sistema nunca se interpretan como fórmula.
        if isinstance(valor, str):
            ws[celda].data_type = 's'

    escribir('A1', kardex['etiqueta_clave'])
    escribir('B1', kardex['clave'])
    escribir('G1', kardex['descripcion'])
    escribir('L1', kardex['umd'])
    escribir('L2', kardex['ubicacion'])
    ajustar(ws['B1'], 20)
    ajustar(ws['G1'], 12)
    ajustar(ws['L1'], 12)
    ajustar(ws['L2'], 14)
    ws.row_dimensions[1].height = 80

    filas = kardex['filas']
    total_filas = max(len(filas), 20)  # renglones en blanco para captura a mano
    for i in range(total_filas):
        r = FILA_INICIAL + i
        for c in range(1, COLUMNAS + 1):
            ws.cell(r, c)._style = copy(estilos[c - 1])
        for inicio, fin in (('H', 'I'), ('J', 'K'), ('L', 'M')):
            ws.merge_cells(f'{inicio}{r}:{fin}{r}')
        ws.row_dimensions[r].height = 42.75
        if i >= len(filas):
            continue
        fila = filas[i]
        valores = {
            'A': fila['fecha'], 'C': fila['entrada'], 'D': fila['salida'],
            'E': fila['existencia'], 'F': kardex['lote'], 'G': kardex['caducidad'],
            'H': fila['unidad_medica'], 'J': fila['folio'], 'L': fila['registro'],
        }
        for columna, valor in valores.items():
            escribir(f'{columna}{r}', valor)
        for columna in ('A', 'G'):
            ws[f'{columna}{r}'].number_format = 'dd/mm/yy'
            ajustar(ws[f'{columna}{r}'], 14)
        ajustar(ws[f'F{r}'], 14, 'left')
        for columna in ('H', 'J', 'L'):
            ajustar(ws[f'{columna}{r}'], 11)
        if fila['existencia'] < 0:
            fuente = copy(ws[f'E{r}'].font)
            ws[f'E{r}'].font = Font(name=fuente.name, size=fuente.size, bold=True, color='B00020')

    cierre = FILA_INICIAL + total_filas
    ws.merge_cells(f'A{cierre}:M{cierre}')
    escribir(f'A{cierre}', texto_conciliacion(kardex))
    ws[f'A{cierre}'].font = Font(name='Arial', size=14, bold=True)
    ws[f'A{cierre}'].alignment = Alignment(vertical='center', wrap_text=True)
    ws.row_dimensions[cierre].height = 42.75

    ws.print_area = f'A1:M{cierre}'
    ws.print_title_rows = '1:3'
    ws.page_setup.orientation = 'landscape'
    ws.page_setup.paperSize = ws.PAPERSIZE_LETTER
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    return wb
