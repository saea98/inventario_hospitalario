"""
Módulo para convertir Excel de Acuse de Entrega a PDF
Usa openpyxl para leer el Excel y reportlab para generar el PDF
"""

from openpyxl import load_workbook
from reportlab.lib.pagesizes import landscape, letter
from reportlab.lib.units import inch
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, Image
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
from io import BytesIO
import os
from django.conf import settings
from .models import Institucion

# Descripciones CNIS (fórmulas, nutrición, etc.) pueden superar miles de caracteres.
# Si se pintan completas en una columna angosta, la fila supera la altura de la página
# y ReportLab falla con "Flowable ... too large on page".
_MAX_DESC_PDF = 220
_MAX_CELL_PDF = 80


def _escape_pdf_text(valor):
    """Escapa caracteres especiales para Paragraph de ReportLab."""
    if valor is None:
        return ''
    texto = str(valor)
    return (
        texto.replace('&', '&amp;')
        .replace('<', '&lt;')
        .replace('>', '&gt;')
    )


def _truncar_texto(valor, max_len):
    texto = (str(valor) if valor is not None else '').strip()
    if len(texto) <= max_len:
        return texto
    return texto[: max_len - 1].rstrip() + '…'


def _celda_paragraph(valor, style, max_len):
    texto = _truncar_texto(valor, max_len)
    if not texto:
        return ''
    return Paragraph(_escape_pdf_text(texto), style)


def convertir_acuse_excel_a_pdf(excel_buffer):
    """
    Convierte un buffer de Excel de Acuse a PDF usando openpyxl y reportlab.
    
    Args:
        excel_buffer: BytesIO con contenido del archivo Excel
        
    Returns:
        BytesIO: Buffer con contenido del PDF
        
    Raises:
        Exception: Si falla la conversión
    """
    
    try:
        # Leer el Excel
        excel_buffer.seek(0)
        workbook = load_workbook(excel_buffer)
        worksheet = workbook.active
        
        # Extraer datos del Excel
        folio = _obtener_valor_celda(worksheet['I1']).replace('#FOLIO: ', '')
        folio_pedido = _obtener_valor_celda(worksheet['I3']).replace('FOLIO DE PEDIDO: ', '')
        fecha = _obtener_valor_celda(worksheet['I4']).replace('FECHA: ', '')
        total_piezas_txt = _obtener_valor_celda(worksheet['I5'])
        direccion_txt = _obtener_valor_celda(worksheet['I6'])
        institucion = _obtener_valor_celda(worksheet['A10']).replace('INSTITUCIÓN: ', '')

        desc_style = ParagraphStyle(
            'DescripcionStyle',
            fontSize=7,
            leading=8,
            alignment=TA_LEFT,
            fontName='Helvetica',
        )
        cell_style = ParagraphStyle(
            'CeldaStyle',
            fontSize=6,
            leading=7,
            alignment=TA_CENTER,
            fontName='Helvetica',
        )
        cell_left_style = ParagraphStyle(
            'CeldaLeftStyle',
            fontSize=6,
            leading=7,
            alignment=TA_LEFT,
            fontName='Helvetica',
        )
        
        # Extraer datos de la tabla (a partir de fila 18)
        datos_tabla = []
        total_piezas_calc = 0
        for row_idx in range(18, worksheet.max_row + 1):
            valores = [
                _obtener_valor_celda(worksheet.cell(row=row_idx, column=col_idx))
                for col_idx in range(1, 12)
            ]
            if not any(valores):
                continue

            cantidad = valores[9]
            if cantidad not in (None, ''):
                try:
                    total_piezas_calc += int(float(str(cantidad).replace(',', '')))
                except (TypeError, ValueError):
                    pass

            # Todas las celdas como Paragraph + truncado para que ninguna fila
            # exceda la altura útil de la página (landscape letter).
            fila = [
                _celda_paragraph(valores[0], cell_style, 12),
                _celda_paragraph(valores[1], cell_style, _MAX_CELL_PDF),
                _celda_paragraph(valores[2], desc_style, _MAX_DESC_PDF),
                _celda_paragraph(valores[3], cell_style, _MAX_CELL_PDF),
                _celda_paragraph(valores[4], cell_style, _MAX_CELL_PDF),
                _celda_paragraph(valores[5], cell_style, _MAX_CELL_PDF),
                _celda_paragraph(valores[6], cell_style, _MAX_CELL_PDF),
                _celda_paragraph(valores[7], cell_style, _MAX_CELL_PDF),
                _celda_paragraph(valores[8], cell_style, _MAX_CELL_PDF),
                _celda_paragraph(valores[9], cell_style, 16),
                _celda_paragraph(valores[10], cell_left_style, _MAX_CELL_PDF),
            ]
            datos_tabla.append(fila)
        
        # Crear PDF
        pdf_buffer = BytesIO()

        # Márgenes compactos: el encabezado va en el story (solo 1.ª página).
        # Antes topMargin=1.8" en TODAS las páginas dejaba ~413 pt útiles y
        # cualquier fila alta fallaba en template 'Later'.
        page_w, page_h = landscape(letter)
        left_margin = 0.4 * inch
        right_margin = 0.4 * inch
        top_margin = 0.35 * inch
        bottom_margin = 0.45 * inch
        usable_width = page_w - left_margin - right_margin

        doc = SimpleDocTemplate(
            pdf_buffer,
            pagesize=landscape(letter),
            rightMargin=right_margin,
            leftMargin=left_margin,
            topMargin=top_margin,
            bottomMargin=bottom_margin,
        )
        
        # Contenido del documento
        story = []
        
        # Crear tabla de encabezado con logotipo y información
        # Buscar logotipo
        logo_paths = [
            os.path.join(settings.BASE_DIR, 'templates', 'inventario', 'images', 'logo_imss.jpg'),
            os.path.join(settings.BASE_DIR, 'static', 'images', 'logo_imss.jpg'),
        ]
        
        logo_img = None
        for logo_path in logo_paths:
            if os.path.exists(logo_path):
                try:
                    logo_img = Image(logo_path, width=1.5*inch, height=0.4*inch)
                    break
                except:
                    pass
        
        # Crear tabla de encabezado: logo + título a la izquierda, información a la derecha
        # Estilo para el título del sistema
        titulo_sistema_style = ParagraphStyle(
            'TituloSistema',
            fontSize=9,
            textColor=colors.HexColor('#8B1538'),
            alignment=TA_LEFT,
            fontName='Helvetica-Bold',
            leading=11,
            spaceAfter=0
        )
        
        # Información a la derecha
        info_style = ParagraphStyle(
            'InfoStyle',
            fontSize=8,
            alignment=TA_RIGHT,
            fontName='Helvetica',
            leading=10
        )

        # Total piezas: preferir celda del Excel; si no, suma de la columna CANTIDAD
        if total_piezas_txt and 'TOTAL PIEZAS' in total_piezas_txt.upper():
            total_line = total_piezas_txt
        else:
            total_line = f'TOTAL PIEZAS ENTREGADAS: {total_piezas_calc}'

        info_text = (
            f'#FOLIO: {_escape_pdf_text(folio)}<br/>'
            f'FECHA: {_escape_pdf_text(fecha)}<br/>'
            f'FOLIO DE PEDIDO: {_escape_pdf_text(_truncar_texto(folio_pedido, 90))}<br/>'
            f'{_escape_pdf_text(total_line)}'
        )
        if direccion_txt and 'sin dirección' not in direccion_txt.lower():
            info_text += f'<br/>{_escape_pdf_text(_truncar_texto(direccion_txt, 160))}'
        else:
            # Fallback: siempre almacén central
            denominacion_almacen = ''
            direccion_almacen = ''
            try:
                institucion_central = Institucion.objects.filter(
                    clue='DFSSA004936'
                ).values('denominacion', 'direccion').first()
                if institucion_central:
                    denominacion_almacen = str(institucion_central.get('denominacion') or '').strip()
                    direccion_almacen = str(institucion_central.get('direccion') or '').strip()
                    if denominacion_almacen.lower() in ('nan', 'none', 'null'):
                        denominacion_almacen = ''
                    if direccion_almacen.lower() in ('nan', 'none', 'null'):
                        direccion_almacen = ''
            except Exception:
                denominacion_almacen = ''
                direccion_almacen = ''
            if denominacion_almacen or direccion_almacen:
                partes = [p for p in [denominacion_almacen, direccion_almacen] if p]
                info_text += f'<br/>DIRECCIÓN: {_escape_pdf_text(_truncar_texto(", ".join(partes), 160))}'

        info_right = Paragraph(
            info_text,
            info_style
        )

        # Tabla de encabezado (ancho = área útil)
        header_left_w = usable_width * 0.55
        header_right_w = usable_width * 0.45
        titulo_sistema = Paragraph(
            'Sistema de Abasto, Inventarios y Control de<br/>Almacenes',
            titulo_sistema_style,
        )
        if logo_img:
            left_content = Table(
                [[logo_img], [titulo_sistema]],
                colWidths=[header_left_w],
            )
            left_content.setStyle(TableStyle([
                ('LEFTPADDING', (0, 0), (-1, -1), 0),
                ('RIGHTPADDING', (0, 0), (-1, -1), 0),
                ('TOPPADDING', (0, 0), (-1, -1), 0),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 2),
                ('VALIGN', (0, 0), (-1, -1), 'TOP'),
                ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
            ]))
        else:
            left_content = titulo_sistema

        header_data = [[left_content, info_right]]
        header_table = Table(header_data, colWidths=[header_left_w, header_right_w])
        header_table.setStyle(TableStyle([
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('ALIGN', (0, 0), (0, 0), 'LEFT'),
            ('ALIGN', (1, 0), (1, 0), 'RIGHT'),
            ('LEFTPADDING', (0, 0), (0, 0), 0),
            ('RIGHTPADDING', (0, 0), (0, 0), 0),
            ('LEFTPADDING', (1, 0), (1, 0), 10),
            ('RIGHTPADDING', (1, 0), (1, 0), 0),
            ('TOPPADDING', (0, 0), (-1, -1), 5),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 5),
        ]))
        
        story.append(header_table)
        story.append(Spacer(1, 0.05*inch))
        
        # Información adicional (TIPO) - alineada a la derecha
        info_adicional_style = ParagraphStyle(
            'InfoAdicional',
            fontSize=8,
            alignment=TA_RIGHT,
            fontName='Helvetica',
            leading=10
        )
        story.append(Paragraph('TIPO: TRANSFERENCIA (SURTIMIENTO)', info_adicional_style))
        story.append(Spacer(1, 0.12*inch))
        
        # Título de Acuse de Entrega
        titulo_style = ParagraphStyle(
            'TituloAcuse',
            fontSize=11,
            textColor=colors.HexColor('#8B1538'),
            alignment=TA_CENTER,
            fontName='Helvetica-Bold'
        )
        story.append(Paragraph('ACUSE DE ENTREGA', titulo_style))
        story.append(Spacer(1, 0.08*inch))
        
        institucion_style = ParagraphStyle(
            'InstitucionStyle',
            fontSize=7,
            leading=9,
            alignment=TA_LEFT,
            fontName='Helvetica',
            wordWrap='CJK',
            leftIndent=0,
            rightIndent=0,
        )
        firma_body_style = ParagraphStyle(
            'FirmaBodyStyle',
            fontSize=8,
            leading=10,
            alignment=TA_CENTER,
            fontName='Helvetica',
        )
        
        texto_institucion = (
            f'<b>INSTITUCIÓN:</b><br/>{_escape_pdf_text(_truncar_texto(institucion, 180))}'
        )
        firma_blank = Paragraph(
            'NOMBRE: __________________<br/><br/>'
            'PUESTO: __________________<br/><br/>'
            'FIRMA: __________________',
            firma_body_style,
        )
        firma_autoriza = Paragraph(
            'NOMBRE:<br/><br/>PUESTO:<br/><br/>FIRMA: __________________',
            firma_body_style,
        )
        
        firma_data = [
            ['UNIDAD DE DESTINO', 'AUTORIZA (ALMACEN)', 'RECIBE (UNIDAD DE DESTINO)', 'ENTREGA (ALMACEN)'],
            [
                Paragraph(texto_institucion, institucion_style),
                firma_autoriza,
                firma_blank,
                firma_blank,
            ]
        ]
        
        firma_col = usable_width / 4.0
        firma_table = Table(firma_data, colWidths=[firma_col] * 4)
        firma_table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#8B1538')),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
            ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, 0), 8),
            ('BOTTOMPADDING', (0, 0), (-1, 0), 6),
            ('TOPPADDING', (0, 0), (-1, 0), 6),
            ('GRID', (0, 0), (-1, -1), 1, colors.black),
            ('TOPPADDING', (0, 1), (-1, -1), 8),
            ('BOTTOMPADDING', (0, 1), (-1, -1), 20),
            ('LEFTPADDING', (0, 1), (0, 1), 6),
            ('RIGHTPADDING', (0, 1), (0, 1), 6),
            ('VALIGN', (0, 1), (0, 1), 'TOP'),
            ('ALIGN', (0, 1), (0, 1), 'LEFT'),
        ]))
        
        story.append(firma_table)
        story.append(Spacer(1, 0.08*inch))
        
        # Tabla de items — anchos proporcionales que caben en usable_width
        encabezado_style = ParagraphStyle(
            'EncabezadoItems',
            fontSize=6,
            leading=7,
            alignment=TA_CENTER,
            fontName='Helvetica-Bold',
            textColor=colors.whitesmoke,
        )
        encabezados_txt = [
            '#', 'CLAVE CNIS', 'DESCRIPCIÓN', 'U.M.', 'TIPO', 'LOTE',
            'CADUCIDAD', 'CLASIFICACIÓN', 'UBICACIÓN', 'CANTIDAD', 'FOLIO PEDIDO',
        ]
        encabezados = [Paragraph(t, encabezado_style) for t in encabezados_txt]
        datos_completos = [encabezados] + datos_tabla

        # Proporciones (~ sum 1.0); descripción un poco más ancha
        fracciones = [0.035, 0.09, 0.22, 0.06, 0.06, 0.09, 0.08, 0.08, 0.08, 0.065, 0.14]
        col_widths = [usable_width * f for f in fracciones]

        items_table = Table(
            datos_completos,
            colWidths=col_widths,
            repeatRows=1,
        )
        
        items_table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#8B1538')),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.whitesmoke),
            ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
            ('VALIGN', (0, 0), (-1, 0), 'MIDDLE'),
            ('BOTTOMPADDING', (0, 0), (-1, 0), 5),
            ('TOPPADDING', (0, 0), (-1, 0), 5),
            ('ALIGN', (0, 1), (1, -1), 'CENTER'),
            ('ALIGN', (2, 1), (2, -1), 'LEFT'),
            ('ALIGN', (3, 1), (9, -1), 'CENTER'),
            ('ALIGN', (10, 1), (10, -1), 'LEFT'),
            ('VALIGN', (0, 1), (-1, -1), 'TOP'),
            ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#f0f0f0')]),
            ('GRID', (0, 0), (-1, -1), 0.5, colors.black),
            ('LEFTPADDING', (0, 0), (-1, -1), 2),
            ('RIGHTPADDING', (0, 0), (-1, -1), 2),
            ('TOPPADDING', (0, 1), (-1, -1), 2),
            ('BOTTOMPADDING', (0, 1), (-1, -1), 2),
        ]))
        
        story.append(items_table)
        
        # Construir el PDF
        doc.build(story)
        pdf_buffer.seek(0)
        
        return pdf_buffer
        
    except Exception as e:
        raise Exception(f"Error al convertir Acuse Excel a PDF: {str(e)}")


def _obtener_valor_celda(celda):
    """Obtiene el valor de una celda."""
    
    if celda is None:
        return ""
    
    value = celda.value if hasattr(celda, 'value') else celda
    
    if value is None:
        return ""
    
    # Formatear fechas
    if hasattr(value, 'strftime'):
        return value.strftime('%d/%m/%Y')
    
    return str(value)
