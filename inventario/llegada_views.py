"""
Vistas para la Fase 2.2.2: Llegada de Proveedores
"""

from django.shortcuts import render, redirect, get_object_or_404
from django.views import View
from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin, PermissionRequiredMixin
from django.db import transaction, models
from django.db.models import Q, Prefetch
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.http import JsonResponse, HttpResponse
from django.views.decorators.http import require_GET
from django.core.paginator import Paginator
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from io import BytesIO
import os
from django.conf import settings
from .access_control import requiere_rol, usuario_tiene_rol

from .llegada_models import LlegadaProveedor, ItemLlegada, DocumentoLlegada


def puede_editar_llegada(llegada, user):
    """True si la llegada se puede editar: en recepción, o corrección por administrador_local.

    Tras aprobar sin ubicación default el estado pasa a UBICACION (aún sin lote).
    En ese caso también debe poder corregirse almacén/datos — igual que en APROBADA.
    """
    if llegada.puede_editar_recepcion():
        return True
    if llegada.estado in ('APROBADA', 'UBICACION') and usuario_tiene_rol(user, 'administrador_local'):
        return True
    return False


def _registrar_edicion_correccion_llegada(llegada, usuario):
    """Registra en movimientos de inventario que se realizó una edición de corrección (solo administrador_local, llegada APROBADA)."""
    from .models import MovimientoInventario
    motivo = f'Edición de corrección - Llegada {llegada.folio}'
    for item in llegada.items.filter(lote_creado__isnull=False).select_related('lote_creado'):
        lote = item.lote_creado
        total = lote.cantidad_disponible
        if total < 1:
            total = 1
        MovimientoInventario.objects.create(
            lote=lote,
            tipo_movimiento='AJUSTE_DATOS_LOTE',
            cantidad=total,
            cantidad_anterior=total,
            cantidad_nueva=total,
            motivo=motivo,
            documento_referencia=llegada.remision or str(llegada.pk),
            folio=llegada.folio,
            usuario=usuario,
        )
from .models import Almacen

# Compat: código histórico del almacén Central (fallback si aún no hay flag marcado).
STAGING_ALMACEN_CODIGO = 'XXXX010101'
STAGING_UBICACION_CODIGO = 'staging'


def get_ubicacion_default_entrada(almacen):
    """
    Ubicación temporal de recepción marcada en catálogo (es_default_entrada=True).
    """
    from .models import UbicacionAlmacen

    if not almacen:
        return None
    return (
        UbicacionAlmacen.objects.filter(
            almacen=almacen,
            activo=True,
            es_default_entrada=True,
        )
        .order_by('id')
        .first()
    )


def get_staging_almacen_ubicacion():
    """
    Compat: (Almacen Central, su ubicación default de entrada).
    Preferir get_ubicacion_default_entrada(almacen) con el almacén de la llegada.
    """
    from .models import UbicacionAlmacen

    almacen = Almacen.objects.filter(codigo=STAGING_ALMACEN_CODIGO).first()
    if not almacen:
        return None, None
    ubicacion = get_ubicacion_default_entrada(almacen)
    if not ubicacion:
        ubicacion = UbicacionAlmacen.objects.filter(almacen=almacen).filter(
            Q(codigo__iexact=STAGING_UBICACION_CODIGO) | Q(descripcion__icontains='staging')
        ).first()
    return almacen, ubicacion


def asignar_llegada_a_staging(llegada, usuario):
    """
    Asigna los ítems de la llegada a la ubicación default de entrada del almacén
    seleccionado en la llegada (flag es_default_entrada en catálogo).
    Crea o reutiliza lotes, LoteUbicacion y MovimientoInventario. Marca APROBADA.
    Returns (True, mensajes_lote_existente) on success, (False, error_message) on failure.
    """
    from .models import Lote, LoteUbicacion, MovimientoInventario

    almacen = getattr(llegada, 'almacen', None)
    if not almacen:
        return False, (
            'La llegada no tiene almacén asignado. Seleccione el almacén antes de aprobar '
            'o asigne ubicaciones manualmente.'
        )

    ubicacion_default = get_ubicacion_default_entrada(almacen)
    if not ubicacion_default:
        return False, (
            f'No hay ubicación default de entrada para el almacén «{almacen.nombre}». '
            'Márquela en el catálogo de ubicaciones (casilla «Ubicación default de entrada») '
            'o asigne ubicaciones manualmente.'
        )

    institucion = almacen.institucion
    mensajes_lote_existente = []
    motivo_base = (
        f'Entrada de proveedor - Folio: {llegada.folio} '
        f'(asignación automática a {ubicacion_default.codigo} / {almacen.nombre})'
    )

    with transaction.atomic():
        for item in llegada.items.all():
            producto_desc = (item.producto.descripcion if item.producto else "Item sin producto") or "Item sin producto"
            cantidad_recibida = item.cantidad_recibida

            lote_existente = Lote.objects.filter(
                numero_lote=item.numero_lote,
                producto=item.producto,
                institucion=institucion
            ).first()

            if lote_existente:
                lote = lote_existente
                cantidad_anterior_lote = lote.cantidad_disponible
                lote.cantidad_inicial += cantidad_recibida
                lote.cantidad_disponible += cantidad_recibida
                lote.valor_total += (item.precio_unitario_sin_iva or 0) * cantidad_recibida
                lote.almacen = almacen
                lote.save()
                lote_ubi, created = LoteUbicacion.objects.get_or_create(
                    lote=lote,
                    ubicacion=ubicacion_default,
                    defaults={'cantidad': cantidad_recibida, 'usuario_asignacion': usuario}
                )
                if not created:
                    lote_ubi.cantidad += cantidad_recibida
                    lote_ubi.save(update_fields=['cantidad'])
                MovimientoInventario.objects.create(
                    lote=lote,
                    tipo_movimiento='ENTRADA',
                    cantidad=cantidad_recibida,
                    cantidad_anterior=cantidad_anterior_lote,
                    cantidad_nueva=lote.cantidad_disponible,
                    motivo=motivo_base,
                    documento_referencia=llegada.remision,
                    contrato=getattr(llegada, 'numero_contrato', None) or '',
                    remision=llegada.remision,
                    folio=llegada.folio,
                    usuario=usuario
                )
                desc = (producto_desc or '')[:40]
                if len(producto_desc or '') > 40:
                    desc += '…'
                mensajes_lote_existente.append(f"Lote {lote.numero_lote} ({desc}): se sumaron {cantidad_recibida} unidades.")
            elif item.lote_creado:
                lote = item.lote_creado
                lote.almacen = almacen
                lote.save()
                lote.ubicaciones_detalle.all().delete()
                LoteUbicacion.objects.create(
                    lote=lote,
                    ubicacion=ubicacion_default,
                    cantidad=cantidad_recibida,
                    usuario_asignacion=usuario
                )
                MovimientoInventario.objects.create(
                    lote=lote,
                    tipo_movimiento='ENTRADA',
                    cantidad=cantidad_recibida,
                    cantidad_anterior=0,
                    cantidad_nueva=cantidad_recibida,
                    motivo=motivo_base,
                    documento_referencia=llegada.remision,
                    contrato=getattr(llegada, 'numero_contrato', None) or '',
                    remision=llegada.remision,
                    folio=llegada.folio,
                    usuario=usuario
                )
            else:
                lote = Lote.objects.create(
                    producto=item.producto,
                    numero_lote=item.numero_lote,
                    fecha_caducidad=item.fecha_caducidad,
                    fecha_fabricacion=getattr(item, 'fecha_elaboracion', None),
                    cantidad_inicial=cantidad_recibida,
                    cantidad_disponible=cantidad_recibida,
                    cantidad_reservada=0,
                    almacen=almacen,
                    institucion=institucion,
                    precio_unitario=item.precio_unitario_sin_iva or 0,
                    valor_total=(item.precio_unitario_sin_iva or 0) * cantidad_recibida,
                    fecha_recepcion=llegada.fecha_llegada_real.date() if llegada.fecha_llegada_real else timezone.now().date(),
                    estado=1
                )
                item.lote_creado = lote
                item.save()
                try:
                    from .lote_utils import completar_datos_lote_desde_llegada
                    completar_datos_lote_desde_llegada(lote, item)
                except Exception:
                    pass
                LoteUbicacion.objects.create(
                    lote=lote,
                    ubicacion=ubicacion_default,
                    cantidad=cantidad_recibida,
                    usuario_asignacion=usuario
                )
                MovimientoInventario.objects.create(
                    lote=lote,
                    tipo_movimiento='ENTRADA',
                    cantidad=cantidad_recibida,
                    cantidad_anterior=0,
                    cantidad_nueva=cantidad_recibida,
                    motivo=motivo_base,
                    documento_referencia=llegada.remision,
                    contrato=getattr(llegada, 'numero_contrato', None) or '',
                    remision=llegada.remision,
                    folio=llegada.folio,
                    usuario=usuario
                )

        llegada.estado = 'APROBADA'
        llegada.usuario_ubicacion = usuario
        llegada.fecha_ubicacion = timezone.now()
        llegada.save()

    return True, mensajes_lote_existente


from .llegada_forms import (
    LlegadaProveedorForm,
    ItemLlegadaFormSet,
    ControlCalidadForm,
    FacturacionForm,
    ItemFacturacionFormSet,
    SupervisionForm,
    UbicacionFormSet,
    DocumentoLlegadaForm,
)


class ListaLlegadasView(LoginRequiredMixin, View):
    """Muestra la lista de llegadas de proveedores con filtros y paginación"""
    
    def get(self, request):
        llegadas = LlegadaProveedor.objects.select_related('proveedor', 'cita').all()
        
        # Filtros de búsqueda
        folio = request.GET.get('folio', '').strip()
        proveedor = request.GET.get('proveedor', '').strip()
        fecha_inicio = request.GET.get('fecha_inicio', '').strip()
        fecha_fin = request.GET.get('fecha_fin', '').strip()
        estado = request.GET.get('estado', '').strip()
        orden_suministro = request.GET.get('orden_suministro', '').strip()
        remision = request.GET.get('remision', '').strip()
        clave_producto = request.GET.get('clave_producto', '').strip()
        
        # Aplicar filtros
        if folio:
            llegadas = llegadas.filter(folio__icontains=folio)
        
        if proveedor:
            llegadas = llegadas.filter(
                Q(proveedor__razon_social__icontains=proveedor) |
                Q(proveedor__rfc__icontains=proveedor)
            )
        
        # Filtro de rango de fechas
        if fecha_inicio:
            try:
                from datetime import datetime
                fecha_inicio_obj = datetime.strptime(fecha_inicio, '%Y-%m-%d').date()
                llegadas = llegadas.filter(cita__fecha_cita__date__gte=fecha_inicio_obj)
            except ValueError:
                pass
        
        if fecha_fin:
            try:
                from datetime import datetime, time as dt_time
                fecha_fin_obj = datetime.strptime(fecha_fin, '%Y-%m-%d').date()
                # Incluir todo el día
                fecha_fin_obj = datetime.combine(fecha_fin_obj, dt_time.max)
                llegadas = llegadas.filter(cita__fecha_cita__lte=fecha_fin_obj)
            except ValueError:
                pass
        
        if estado:
            llegadas = llegadas.filter(estado=estado)
        
        if orden_suministro:
            llegadas = llegadas.filter(
                Q(numero_orden_suministro__icontains=orden_suministro) |
                Q(cita__numero_orden_suministro__icontains=orden_suministro)
            )
        
        if remision:
            llegadas = llegadas.filter(
                Q(remision__icontains=remision) |
                Q(cita__numero_orden_remision__icontains=remision)
            )
        
        if clave_producto:
            llegadas = llegadas.filter(
                Q(items__clave__icontains=clave_producto) |
                Q(items__producto__clave_cnis__icontains=clave_producto)
            ).distinct()
        
        # Ordenar por fecha de creación descendente
        llegadas = llegadas.order_by('-fecha_creacion')
        
        # Paginación
        paginator = Paginator(llegadas, 25)  # 25 registros por página
        page_number = request.GET.get('page')
        page_obj = paginator.get_page(page_number)
        
        # Obtener opciones de estado para el select
        estados_choices = LlegadaProveedor.ESTADO_CHOICES
        
        context = {
            'page_obj': page_obj,
            'paginator': paginator,
            'folio': folio,
            'proveedor': proveedor,
            'fecha_inicio': fecha_inicio,
            'fecha_fin': fecha_fin,
            'estado': estado,
            'orden_suministro': orden_suministro,
            'remision': remision,
            'clave_producto': clave_producto,
            'estados_choices': estados_choices,
        }
        
        return render(request, "inventario/llegadas/lista_llegadas.html", context)


def _cantidad_recibida_inferida_desde_facturacion(item):
    """
    Cantidad implícita por línea: subtotal / precio unitario sin IVA (captura facturación).
    Sirve cuando cantidad_recibida en BD repitió el total de la llegada en cada fila.
    """
    if not item:
        return None
    try:
        p = item.precio_unitario_sin_iva
        s = item.subtotal
        if p is None or s is None:
            return None
        pf = float(p)
        sf = float(s)
        if pf <= 0:
            return None
        q = int(round(sf / pf))
        return q if q >= 0 else None
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def _piezas_emitidas_recibidas_fila_excel(item, llegada, items_misma_llegada):
    """
    Cantidades para el Excel.

    - Una sola partida: emitidas y recibidas desde el ítem (captura).
    - Varias partidas (mismo folio, varios lotes/í­tems): en cada fila las **recibidas** son
      las del ítem; las **emitidas** repiten el total de cabecera (`numero_piezas_emitidas`),
      que es lo capturado a nivel llegada (p. ej. 14 841 en cada fila mientras las recibidas
      van 10 912 y 3 929).
    """
    if item is None:
        return _totales_piezas_emitidas_recibidas_reporte(llegada)

    n = len(items_misma_llegada)
    if n >= 2:
        ce = int(llegada.numero_piezas_emitidas or 0)
        if ce <= 0:
            ce = int(item.cantidad_emitida or 0)
    else:
        ce = int(item.cantidad_emitida or 0)

    cr = int(item.cantidad_recibida or 0)
    if n < 2:
        return ce, cr

    qi = _cantidad_recibida_inferida_desde_facturacion(item)
    hdr_r = int(llegada.numero_piezas_recibidas or 0)
    rec_vals = [int(x.cantidad_recibida or 0) for x in items_misma_llegada]
    if (
        qi is not None
        and qi > 0
        and hdr_r > 0
        and len(set(rec_vals)) == 1
        and rec_vals[0] == hdr_r
        and rec_vals[0] != qi
    ):
        cr = qi
    return ce, cr


def _totales_piezas_emitidas_recibidas_reporte(llegada):
    """
    Totales de cabecera cuando una llegada no tiene ítems en BD: usa numero_piezas_*.
    Cuando hay ítems, el Excel debe mostrar por fila las cantidades del ítem (partida),
    no estos totales; ver exportar_llegadas_excel.
    """
    items = list(llegada.items.all())
    if not items:
        return llegada.numero_piezas_emitidas, llegada.numero_piezas_recibidas
    total_emitidas = sum(int(i.cantidad_emitida or 0) for i in items)
    total_recibidas = sum(int(i.cantidad_recibida or 0) for i in items)
    return total_emitidas, total_recibidas


def exportar_llegadas_excel(request):
    """Exporta la lista de llegadas a Excel con campos de cita y llegada"""
    
    # Obtener llegadas con los mismos filtros que la vista de lista (incl. items para detalle por ítem)
    llegadas = LlegadaProveedor.objects.select_related(
        'proveedor', 'cita', 'almacen',
        'usuario_calidad', 'usuario_facturacion',
        'usuario_supervision', 'usuario_ubicacion', 'creado_por',
        'cita__usuario_autorizacion'
    ).prefetch_related(
        Prefetch(
            'items',
            queryset=ItemLlegada.objects.select_related('producto').order_by(
                'fecha_creacion', 'numero_lote'
            ),
        )
    ).all()
    
    # Aplicar los mismos filtros que la vista de lista
    folio = request.GET.get('folio', '').strip()
    proveedor = request.GET.get('proveedor', '').strip()
    fecha_inicio = request.GET.get('fecha_inicio', '').strip()
    fecha_fin = request.GET.get('fecha_fin', '').strip()
    estado = request.GET.get('estado', '').strip()
    orden_suministro = request.GET.get('orden_suministro', '').strip()
    remision = request.GET.get('remision', '').strip()
    clave_producto = request.GET.get('clave_producto', '').strip()
    
    if folio:
        llegadas = llegadas.filter(folio__icontains=folio)
    
    if proveedor:
        llegadas = llegadas.filter(
            Q(proveedor__razon_social__icontains=proveedor) |
            Q(proveedor__rfc__icontains=proveedor)
        )
    
    # Filtro de rango de fechas
    if fecha_inicio:
        try:
            from datetime import datetime
            fecha_inicio_obj = datetime.strptime(fecha_inicio, '%Y-%m-%d').date()
            llegadas = llegadas.filter(cita__fecha_cita__date__gte=fecha_inicio_obj)
        except ValueError:
            pass
    
    if fecha_fin:
        try:
            from datetime import datetime, time as dt_time
            fecha_fin_obj = datetime.strptime(fecha_fin, '%Y-%m-%d').date()
            # Incluir todo el día
            fecha_fin_obj = datetime.combine(fecha_fin_obj, dt_time.max)
            llegadas = llegadas.filter(cita__fecha_cita__lte=fecha_fin_obj)
        except ValueError:
            pass
    
    if estado:
        llegadas = llegadas.filter(estado=estado)
    
    if orden_suministro:
        llegadas = llegadas.filter(
            Q(numero_orden_suministro__icontains=orden_suministro) |
            Q(cita__numero_orden_suministro__icontains=orden_suministro)
        )
    
    if remision:
        llegadas = llegadas.filter(
            Q(remision__icontains=remision) |
            Q(cita__numero_orden_remision__icontains=remision)
        )
    
    if clave_producto:
        llegadas = llegadas.filter(
            Q(items__clave__icontains=clave_producto) |
            Q(items__producto__clave_cnis__icontains=clave_producto)
        ).distinct()
    
    # Ordenar por fecha de creación descendente
    llegadas = llegadas.order_by('-fecha_creacion')
    
    # Crear workbook
    wb = Workbook()
    ws = wb.active
    ws.title = 'Llegadas de Proveedores'
    
    # Estilos
    header_fill = PatternFill(start_color='0070C0', end_color='0070C0', fill_type='solid')
    header_font = Font(bold=True, color='FFFFFF')
    border = Border(
        left=Side(style='thin'),
        right=Side(style='thin'),
        top=Side(style='thin'),
        bottom=Side(style='thin')
    )

    def _nombre_usuario(u):
        """Nombre para Excel: get_full_name() o username si no hay nombre completo."""
        if not u:
            return ''
        name = (getattr(u, 'get_full_name', lambda: '')() or '').strip()
        return name or (getattr(u, 'username', '') or '')
    
    # Encabezados - Campos de Cita, Llegada y detalle por ítem (una fila por ítem)
    headers = [
        
        # # Campos de Cita
        # 'Folio Cita', 'Fecha Cita', 'Estado Cita', 'Tipo Entrega',
        # 'Orden Suministro (Cita)', 'Orden Remisión (Cita)', 'Contrato (Cita)', 'Clave Medicamento (Cita)',
        # 'Usuario Autorización Cita',
        # # Campos de Llegada
        # 'Folio Llegada', 'Estado Llegada', 'Remisión',
        # 'Piezas Emitidas (total llegada)', 'Piezas Recibidas (por partida)', 'Tipo Red', 'Almacén',
        # 'Orden Suministro (Llegada)', 'Contrato (Llegada)', 'Procedimiento',
        # # Control de Calidad
        # 'Estado Calidad', 'Observaciones Calidad', 'Usuario Calidad', 'Fecha Validación Calidad',
        # # Facturación
        # 'Fecha Facturación',
        # # Supervisión
        # 'Estado Supervisión', 'Observaciones Supervisión', 'Usuario Supervisión', 'Fecha Supervisión',
        # # Ubicación
        # 'Usuario Ubicación', 'Fecha Ubicación',
        # # Observaciones
        # 'Observaciones Recepción',
        # # Proveedor
        # 'Proveedor', 'RFC Proveedor',
        # # Detalle por ítem (nuevos campos solicitados)
        # 'FECHA REAL DE LA ENTREGA',
        # 'DESCRIPCION',
        # 'UNIDAD DE MEDIDA',
        # 'LOTE',
        # 'CADUCIDAD',
        # 'PRECIO UNITARIO SIN IVA',
        # 'PRECIO UNITARIO CON IVA',
        # 'SUBTOTAL',
        # 'IVA',
        # 'IMPORTE TOTAL',
        # 'MARCA',
        # 'FABRICANTE',
        # 'FECHA DE FABRICACION',
        # 'OBSERVACIONES',
        # 'NOMBRE DE LA PERSONA QUE CAPTURO',
        # 'FECHA DE CAPTURA',
        'Folio Cita', 'Fecha Cita', 'Estado Cita', 'Tipo Entrega', 'Almacén', 'RFC Proveedor', 'Proveedor',
        'Orden Suministro (Cita)', 'Orden Remisión (Cita)', 'Contrato (Cita)', 'Usuario Autorización Cita',
        'Folio Llegada', 'Estado Llegada', 'Remisión', 'Orden Suministro (Llegada)', 'Contrato (Llegada)',
        'Procedimiento','Clave Medicamento (Cita)', 'Descripción', 'UNIDAD DE MEDIDA', 'Piezas Emitidas (total llegada)',
        'Piezas Recibidas (por partida)', 'LOTE', 'CADUCIDAD', 'PRECIO UNITARIO SIN IVA', 'PRECIO UNITARIO CON IVA',
        'SUBTOTAL', 'IVA', 'IMPORTE TOTAL', 'Tipo Red', 'MARCA', 'FABRICANTE', 'FECHA DE FABRICACION',
        'Observaciones Recepción', 'OBSERVACIONES', 'NOMBRE DE LA PERSONA QUE CAPTURO', 'FECHA DE CAPTURA',
        'FECHA REAL DE LA ENTREGA', 'Estado Supervisión', 'Observaciones Supervisión', 'Usuario Supervisión', 
        'Fecha Supervisión', 'Usuario Ubicación', 'Estado Calidad', 'Observaciones Calidad', 'Usuario Calidad',
        'Fecha Validación Calidad', 'Fecha Ubicación',
    ]
    
    # Escribir encabezados
    for col, header in enumerate(headers, 1):
        cell = ws.cell(row=1, column=col)
        cell.value = header
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
        cell.border = border
    
    # Datos: una fila por ítem de llegada (si no hay ítems, una fila con campos ítem vacíos)
    row_num = 2
    for llegada in llegadas:
        items_list = list(llegada.items.all())
        if not items_list:
            items_list = [None]  # una fila con datos de llegada y columnas ítem vacías

        for item in items_list:
            col = 1

            # Folio Cita
            ws.cell(row=row_num, column=col).value = llegada.cita.folio if llegada.cita and llegada.cita.folio else ''  
            col += 1
            # Fecha Cita
            ws.cell(row=row_num, column=col).value = llegada.cita.fecha_cita.strftime('%d/%m/%Y %H:%M') if llegada.cita and llegada.cita.fecha_cita else ''  
            col += 1
            # Estado Cita
            ws.cell(row=row_num, column=col).value = dict(llegada.cita.ESTADOS_CITA).get(llegada.cita.estado, llegada.cita.estado) if llegada.cita else ''  
            col += 1
            # Tipo Entrega
            ws.cell(row=row_num, column=col).value = dict([(t[0], t[1]) for t in llegada.cita.TIPOS_ENTREGA]).get(llegada.cita.tipo_entrega, llegada.cita.tipo_entrega) if llegada.cita else ''  
            col += 1
            # Almacén
            ws.cell(row=row_num, column=col).value = llegada.almacen.nombre if llegada.almacen else ''  
            col += 1
            # RFC Proveedor
            ws.cell(row=row_num, column=col).value = llegada.proveedor.rfc if llegada.proveedor else ''  
            col += 1
            # Proveedor
            ws.cell(row=row_num, column=col).value = llegada.proveedor.razon_social if llegada.proveedor else ''  
            col += 1
            # Orden Suministro (Cita)
            ws.cell(row=row_num, column=col).value = llegada.cita.numero_orden_suministro if llegada.cita else ''  
            col += 1
            # Orden Remisión (Cita)
            ws.cell(row=row_num, column=col).value = llegada.cita.numero_orden_remision if llegada.cita else ''  
            col += 1
            # Contrato (Cita)
            ws.cell(row=row_num, column=col).value = llegada.cita.numero_contrato if llegada.cita else ''  
            col += 1
            # Usuario Autorización Cita
            ws.cell(row=row_num, column=col).value = _nombre_usuario(llegada.cita.usuario_autorizacion if (llegada.cita and llegada.cita.usuario_autorizacion) else None)
            col += 1

            # Folio Llegada
            ws.cell(row=row_num, column=col).value = llegada.folio  
            col += 1
            # Estado Llegada
            ws.cell(row=row_num, column=col).value = dict(LlegadaProveedor.ESTADO_CHOICES).get(llegada.estado, llegada.estado)
            col += 1
            # Remisión
            ws.cell(row=row_num, column=col).value = llegada.remision 
            col += 1
            # Orden Suministro (Llegada)
            ws.cell(row=row_num, column=col).value = llegada.numero_orden_suministro or ''  
            col += 1
            # Contrato (Llegada)
            ws.cell(row=row_num, column=col).value = llegada.numero_contrato or ''  
            col += 1
            # Procedimiento
            ws.cell(row=row_num, column=col).value = llegada.numero_procedimiento or ''  
            col += 1
            # Clave Medicamento (Cita)
            ws.cell(row=row_num, column=col).value = llegada.cita.clave_medicamento if llegada.cita else ''  
            col += 1
            # DESCRIPCION (solo descripción)
            if item:
                desc = (item.descripcion or (item.producto.descripcion if item.producto else '') or '').strip()
                ws.cell(row=row_num, column=col).value = desc
            else:
                ws.cell(row=row_num, column=col).value = ''
            col += 1
            # UNIDAD DE MEDIDA (solo unidad de medida)
            if item:
                um = (item.unidad_medida or 'Pieza').strip()
                ws.cell(row=row_num, column=col).value = um
            else:
                ws.cell(row=row_num, column=col).value = ''
            col += 1
            piezas_em, piezas_rec = _piezas_emitidas_recibidas_fila_excel(item, llegada, items_list)
            # Piezas Emitidas (total llegada)
            ws.cell(row=row_num, column=col).value = piezas_em  
            col += 1
            # Piezas Recibidas (por partida)
            ws.cell(row=row_num, column=col).value = piezas_rec  
            col += 1
            # LOTE 
            ws.cell(row=row_num, column=col).value = item.numero_lote if item else ''
            col += 1
            # CADUCIDAD
            ws.cell(row=row_num, column=col).value = item.fecha_caducidad.strftime('%d/%m/%Y') if item and item.fecha_caducidad else ''
            col += 1
            # PRECIO UNITARIO SIN IVA
            ws.cell(row=row_num, column=col).value = float(item.precio_unitario_sin_iva) if item and item.precio_unitario_sin_iva is not None else ''
            col += 1
            # PRECIO UNITARIO CON IVA
            ws.cell(row=row_num, column=col).value = float(item.precio_unitario_con_iva) if item and item.precio_unitario_con_iva is not None else ''
            col += 1
            # SUBTOTAL
            ws.cell(row=row_num, column=col).value = float(item.subtotal) if item and item.subtotal is not None else ''  
            col += 1
            # IVA
            ws.cell(row=row_num, column=col).value = float(item.importe_iva) if item and item.importe_iva is not None else ''  
            col += 1
            # IMPORTE TOTAL
            ws.cell(row=row_num, column=col).value = float(item.importe_total) if item and item.importe_total is not None else ''  
            col += 1
            # Tipo Red
            if llegada.tipo_red:
                tipo_red_display = dict([('FRIA', 'Red Fría'), ('SECA', 'Red Seca')]).get(llegada.tipo_red, llegada.tipo_red)
            else:
                tipo_red_display = ''
            ws.cell(row=row_num, column=col).value = tipo_red_display
            col += 1
            # MARCA
            ws.cell(row=row_num, column=col).value = item.marca or '' if item else ''
            col += 1
            # FABRICANTE
            ws.cell(row=row_num, column=col).value = item.fabricante or '' if item else ''
            col += 1
            # FECHA DE FABRICACION
            ws.cell(row=row_num, column=col).value = item.fecha_elaboracion.strftime('%d/%m/%Y') if item and item.fecha_elaboracion else ''
            col += 1
            # Observaciones Recepción
            ws.cell(row=row_num, column=col).value = llegada.observaciones_recepcion or ''
            col += 1
            # OBSERVACIONES
            ws.cell(row=row_num, column=col).value = llegada.observaciones_recepcion or ''
            col += 1
            # NOMBRE DE LA PERSONA QUE CAPTURO
            ws.cell(row=row_num, column=col).value = _nombre_usuario(llegada.creado_por)
            col += 1
            # FECHA DE CAPTURA
            ws.cell(row=row_num, column=col).value = llegada.fecha_creacion.strftime('%d/%m/%Y %H:%M') if llegada.fecha_creacion else ''
            col += 1
            # FECHA REAL DE LA ENTREGA
            ws.cell(row=row_num, column=col).value = llegada.cita.fecha_cita.strftime('%d/%m/%Y %H:%M') if llegada.cita and llegada.cita.fecha_cita else '' 
            col += 1
            # Estado Supervisión
            ws.cell(row=row_num, column=col).value = dict(LlegadaProveedor.ESTADO_CHOICES).get(llegada.estado, llegada.estado or '')
            col += 1
            # Observaciones Supervisión
            ws.cell(row=row_num, column=col).value = llegada.observaciones_supervision or '' 
            col += 1
            # Usuario Supervisión
            ws.cell(row=row_num, column=col).value = _nombre_usuario(llegada.usuario_supervision)
            col += 1
            # Fecha Supervisión
            ws.cell(row=row_num, column=col).value = llegada.fecha_supervision.strftime('%d/%m/%Y %H:%M') if getattr(llegada, 'fecha_supervision', None) else ''
            col += 1
            # Usuario Ubicación
            ws.cell(row=row_num, column=col).value = _nombre_usuario(llegada.usuario_ubicacion)  # Usuario Ubicació
            col += 1
            # Estado Calidad
            ws.cell(row=row_num, column=col).value = dict([('APROBADO', 'Aprobado'), ('RECHAZADO', 'Rechazado')]).get(llegada.estado_calidad, llegada.estado_calidad or '')
            col += 1
            # Observaciones Calidad
            ws.cell(row=row_num, column=col).value = llegada.observaciones_calidad or ''
            col += 1
            # Usuario Calidad
            ws.cell(row=row_num, column=col).value = _nombre_usuario(llegada.usuario_calidad)
            col += 1
            # Fecha Validación Calidad
            ws.cell(row=row_num, column=col).value = llegada.fecha_validacion_calidad.strftime('%d/%m/%Y %H:%M') if llegada.fecha_validacion_calidad else '' 
            col += 1
            # Fecha Ubicación
            ws.cell(row=row_num, column=col).value = llegada.fecha_ubicacion.strftime('%d/%m/%Y %H:%M') if llegada.fecha_ubicacion else '' 

            # Aplicar bordes a toda la fila
            for col_num in range(1, len(headers) + 1):
                ws.cell(row=row_num, column=col_num).border = border

            row_num += 1
    
    # Ajustar ancho de columnas (incl. nuevas columnas de detalle ítem)
    from openpyxl.utils import get_column_letter
    column_widths = {
        'A': 15, 'B': 18, 'C': 15, 'D': 15, 'E': 20, 'F': 20, 'G': 15, 'H': 20,
        'I': 18, 'J': 20, 'K': 15, 'L': 18, 'M': 15, 'N': 15, 'O': 12, 'P': 12,
        'Q': 12, 'R': 20, 'S': 20, 'T': 15, 'U': 15, 'V': 15, 'W': 25, 'X': 20,
        'Y': 18, 'Z': 15, 'AA': 20, 'AB': 18, 'AC': 15, 'AD': 25, 'AE': 20,
        'AF': 18, 'AG': 20, 'AH': 18, 'AI': 25, 'AJ': 30, 'AK': 15,
    }
    for col_letter, width in column_widths.items():
        ws.column_dimensions[col_letter].width = width
    for c in range(40, len(headers) + 1):
        ws.column_dimensions[get_column_letter(c)].width = 18
    
    # Respuesta HTTP
    response = HttpResponse(
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )
    filename = f"llegadas_proveedores_{timezone.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    response['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
    response['Pragma'] = 'no-cache'
    wb.save(response)
    return response


class CrearLlegadaView(LoginRequiredMixin, PermissionRequiredMixin, View):
    """Crea una nueva llegada de proveedor"""
    permission_required = 'inventario.add_llegadaproveedor'
    
    def get(self, request):
        form = LlegadaProveedorForm()
        formset = ItemLlegadaFormSet(prefix="items")
        
        # Debug: Verificar cuántas citas están disponibles
        import logging
        logger = logging.getLogger(__name__)
        citas_disponibles = form.fields['cita'].queryset
        total_citas = citas_disponibles.count()
        logger.info(f"[DEBUG CREAR_LLEGADA] Total citas disponibles: {total_citas}")
        
        # Obtener todas las citas autorizadas para comparar
        from django.apps import apps
        CitaProveedor = apps.get_model('inventario', 'CitaProveedor')
        LlegadaProveedor = apps.get_model('inventario', 'LlegadaProveedor')
        todas_autorizadas = CitaProveedor.objects.filter(estado='autorizada').count()
        logger.info(f"[DEBUG CREAR_LLEGADA] Total citas autorizadas: {todas_autorizadas}")
        
        # Verificar llegadas en estado EN_RECEPCION
        llegadas_en_recepcion = LlegadaProveedor.objects.filter(estado='EN_RECEPCION').count()
        logger.info(f"[DEBUG CREAR_LLEGADA] Total llegadas en EN_RECEPCION: {llegadas_en_recepcion}")
        
        # Listar todas las citas disponibles con detalles
        logger.info(f"[DEBUG CREAR_LLEGADA] === LISTA DE CITAS DISPONIBLES ===")
        for cita in citas_disponibles[:10]:  # Primeras 10 para debug
            tiene_llegada = False
            estado_llegada = None
            llegada_id = None
            try:
                if hasattr(cita, 'llegada_proveedor'):
                    try:
                        llegada = cita.llegada_proveedor
                        tiene_llegada = True
                        estado_llegada = llegada.estado
                        llegada_id = str(llegada.id)
                    except:
                        tiene_llegada = False
            except Exception as e:
                logger.error(f"[DEBUG CREAR_LLEGADA] Error al acceder a llegada_proveedor: {str(e)}")
            
            logger.info(f"[DEBUG CREAR_LLEGADA] Cita ID: {cita.id}, Folio: {cita.folio or 'Sin folio'}, Estado: {cita.estado}, Fecha: {cita.fecha_cita}, Tiene llegada: {tiene_llegada}, Estado llegada: {estado_llegada}, Llegada ID: {llegada_id}")
        
        # Verificar específicamente las citas con folios IB-2026-000031 e IB-2026-000032
        try:
            cita_31 = CitaProveedor.objects.filter(folio='IB-2026-000031').first()
            if cita_31:
                logger.info(f"[DEBUG CREAR_LLEGADA] Cita IB-2026-000031 - ID: {cita_31.id}, Estado: {cita_31.estado}")
                try:
                    llegada_31 = cita_31.llegada_proveedor
                    logger.info(f"[DEBUG CREAR_LLEGADA] Cita IB-2026-000031 - Tiene llegada: True, Estado llegada: {llegada_31.estado}, Llegada ID: {llegada_31.id}")
                    esta_en_queryset_31 = citas_disponibles.filter(id=cita_31.id).exists()
                    logger.info(f"[DEBUG CREAR_LLEGADA] Cita IB-2026-000031 - Está en queryset: {esta_en_queryset_31}")
                except:
                    logger.info(f"[DEBUG CREAR_LLEGADA] Cita IB-2026-000031 - Tiene llegada: False")
                    esta_en_queryset_31 = citas_disponibles.filter(id=cita_31.id).exists()
                    logger.info(f"[DEBUG CREAR_LLEGADA] Cita IB-2026-000031 - Está en queryset: {esta_en_queryset_31}")
            
            cita_32 = CitaProveedor.objects.filter(folio='IB-2026-000032').first()
            if cita_32:
                logger.info(f"[DEBUG CREAR_LLEGADA] Cita IB-2026-000032 - ID: {cita_32.id}, Estado: {cita_32.estado}")
                try:
                    llegada_32 = cita_32.llegada_proveedor
                    logger.info(f"[DEBUG CREAR_LLEGADA] Cita IB-2026-000032 - Tiene llegada: True, Estado llegada: {llegada_32.estado}, Llegada ID: {llegada_32.id}")
                    esta_en_queryset_32 = citas_disponibles.filter(id=cita_32.id).exists()
                    logger.info(f"[DEBUG CREAR_LLEGADA] Cita IB-2026-000032 - Está en queryset: {esta_en_queryset_32}")
                except:
                    logger.info(f"[DEBUG CREAR_LLEGADA] Cita IB-2026-000032 - Tiene llegada: False")
                    esta_en_queryset_32 = citas_disponibles.filter(id=cita_32.id).exists()
                    logger.info(f"[DEBUG CREAR_LLEGADA] Cita IB-2026-000032 - Está en queryset: {esta_en_queryset_32}")
        except Exception as e:
            logger.error(f"[DEBUG CREAR_LLEGADA] Error al verificar citas específicas: {str(e)}")
        
        logger.info(f"[DEBUG CREAR_LLEGADA] === FIN LISTA ===")
        
        # Debug: Mostrar el SQL generado
        try:
            sql_query = str(citas_disponibles.query)
            logger.info(f"[DEBUG CREAR_LLEGADA] SQL Query generado: {sql_query}")
        except Exception as e:
            logger.error(f"[DEBUG CREAR_LLEGADA] Error al obtener SQL: {str(e)}")
        
        # Agregar información de debug al contexto para mostrarla en el template
        context = {
            "form": form,
            "formset": formset,
            "debug_total_citas": total_citas,
            "debug_citas_list": list(citas_disponibles.values('id', 'folio', 'estado')[:10])
        }
        
        return render(request, "inventario/llegadas/crear_llegada.html", context)
    
    def post(self, request):
        form = LlegadaProveedorForm(request.POST)
        formset = ItemLlegadaFormSet(request.POST, prefix="items")
        
        if form.is_valid() and formset.is_valid():
            with transaction.atomic():
                cita = form.cleaned_data.get('cita')
                
                # Verificar si ya existe una llegada para esta cita en estado EN_RECEPCION
                if cita and hasattr(cita, 'llegada_proveedor') and cita.llegada_proveedor:
                    llegada = cita.llegada_proveedor
                    # Actualizar los datos del formulario
                    llegada.proveedor = form.cleaned_data.get('proveedor', llegada.proveedor)
                    llegada.remision = form.cleaned_data.get('remision', llegada.remision)
                    llegada.numero_piezas_emitidas = form.cleaned_data.get('numero_piezas_emitidas', llegada.numero_piezas_emitidas)
                    llegada.numero_piezas_recibidas = form.cleaned_data.get('numero_piezas_recibidas', llegada.numero_piezas_recibidas)
                    llegada.almacen = form.cleaned_data.get('almacen', llegada.almacen)
                    llegada.tipo_red = form.cleaned_data.get('tipo_red', llegada.tipo_red)
                    llegada.numero_orden_suministro = form.cleaned_data.get('numero_orden_suministro', llegada.numero_orden_suministro)
                    llegada.numero_contrato = form.cleaned_data.get('numero_contrato', llegada.numero_contrato)
                    llegada.numero_procedimiento = form.cleaned_data.get('numero_procedimiento', llegada.numero_procedimiento)
                    llegada.observaciones_recepcion = form.cleaned_data.get('observaciones_recepcion', llegada.observaciones_recepcion)
                    llegada.creado_por = request.user
                    llegada.save()
                    
                    formset.instance = llegada
                    formset.save()
                    
                    messages.success(request, f"Llegada {llegada.folio} actualizada exitosamente")
                else:
                    # Crear nueva llegada
                    llegada = form.save(commit=False)
                    llegada.creado_por = request.user
                    llegada.save()
                    
                    formset.instance = llegada
                    formset.save()
                    
                    messages.success(request, f"Llegada {llegada.folio} creada exitosamente")
                
                return redirect('logistica:llegadas:detalle_llegada', pk=llegada.pk)
        
        return render(request, "inventario/llegadas/crear_llegada.html", {"form": form, "formset": formset})


class EditarLlegadaView(LoginRequiredMixin, PermissionRequiredMixin, View):
    """Edita una llegada existente"""
    permission_required = 'inventario.change_llegadaproveedor'
    
    def get(self, request, pk):
        llegada = get_object_or_404(LlegadaProveedor, pk=pk)
        if not puede_editar_llegada(llegada, request.user):
            messages.error(request, "No se puede editar esta llegada en su estado actual")
            return redirect('logistica:llegadas:detalle_llegada', pk=pk)
        
        form = LlegadaProveedorForm(instance=llegada)
        
        # Si hay items existentes, no mostrar formularios extra (extra=0)
        # Si no hay items, mostrar 1 formulario vacío (extra=1)
        if llegada.items.exists():
            # Hay items existentes, solo mostrar esos (sin extra)
            from django.forms import inlineformset_factory
            from .llegada_forms import ItemLlegadaForm
            formset = inlineformset_factory(
                LlegadaProveedor,
                ItemLlegada,
                form=ItemLlegadaForm,
                extra=0,  # No mostrar formularios extra si hay items existentes
                can_delete=True,
                can_delete_extra=True,
                fk_name="llegada",
                min_num=1,
                validate_min=True,
            )(instance=llegada, prefix="items")
        else:
            # No hay items, mostrar solo 1 formulario vacío (extra=1)
            from django.forms import inlineformset_factory
            from .llegada_forms import ItemLlegadaForm
            formset = inlineformset_factory(
                LlegadaProveedor,
                ItemLlegada,
                form=ItemLlegadaForm,
                extra=1,  # Mostrar 1 formulario vacío cuando no hay items
                can_delete=True,
                can_delete_extra=True,
                fk_name="llegada",
                min_num=0,  # No requerir mínimo cuando no hay items (solo mostrar extra=1)
                validate_min=False,
            )(instance=llegada, prefix="items")
        
        return render(request, "inventario/llegadas/editar_llegada.html", {
            "form": form, 
            "formset": formset, 
            "llegada": llegada
        })
    
    def post(self, request, pk):
        llegada = get_object_or_404(LlegadaProveedor, pk=pk)
        if not puede_editar_llegada(llegada, request.user):
            messages.error(request, "No se puede editar esta llegada en su estado actual")
            return redirect('logistica:llegadas:detalle_llegada', pk=pk)
        
        form = LlegadaProveedorForm(request.POST, instance=llegada)
        formset = ItemLlegadaFormSet(request.POST, instance=llegada, prefix="items")
        
        if form.is_valid() and formset.is_valid():
            with transaction.atomic():
                es_correccion_aprobada = (
                    llegada.estado in ('APROBADA', 'UBICACION')
                    and usuario_tiene_rol(request.user, 'administrador_local')
                )
                llegada = form.save(commit=False)
                llegada.creado_por = request.user
                llegada.save()
                if 'tipo_entrega' in form.cleaned_data and llegada.cita_id:
                    llegada.cita.tipo_entrega = form.cleaned_data['tipo_entrega'] or llegada.cita.tipo_entrega
                    llegada.cita.save()
                formset.save()
                if es_correccion_aprobada:
                    _registrar_edicion_correccion_llegada(llegada, request.user)
                messages.success(request, f"Llegada {llegada.folio} actualizada exitosamente")
                return redirect('logistica:llegadas:detalle_llegada', pk=llegada.pk)
        
        return render(request, "inventario/llegadas/editar_llegada.html", {"form": form, "formset": formset, "llegada": llegada})


class AprobarEntradaView(LoginRequiredMixin, PermissionRequiredMixin, View):
    """Aprueba la entrada de una llegada"""
    permission_required = 'inventario.change_llegadaproveedor'
    
    def post(self, request, pk):
        llegada = get_object_or_404(LlegadaProveedor, pk=pk)
        if not llegada.puede_editar_recepcion():
            messages.error(request, "No se puede aprobar esta llegada en su estado actual")
            return redirect('logistica:llegadas:detalle_llegada', pk=pk)
        
        # Verificar si se solicita inspección visual
        solicita_inspeccion_visual = request.POST.get('solicita_inspeccion_visual') == '1'

        # Excel columna "Usuario Supervisión" lee usuario_supervision
        llegada.usuario_supervision = request.user
        llegada.fecha_supervision = timezone.now()
        
        if solicita_inspeccion_visual:
            # Si solicita inspección visual, pasar a CONTROL_CALIDAD
            llegada.estado = 'CONTROL_CALIDAD'
            llegada.save()
            messages.success(request, f"Llegada {llegada.folio} aprobada. Pendiente de validación de calidad (inspección visual)")
        else:
            # Sin inspección: asignar a ubicación default de entrada del almacén de la llegada
            ok, result = asignar_llegada_a_staging(llegada, request.user)
            if ok:
                alm = llegada.almacen
                ubi = get_ubicacion_default_entrada(alm) if alm else None
                if alm and ubi:
                    ubi_txt = f"'{ubi.codigo}' del almacén '{alm.nombre}'"
                else:
                    ubi_txt = 'ubicación default de entrada'
                messages.success(
                    request,
                    f"Llegada {llegada.folio} aprobada. Cantidades asignadas a {ubi_txt}.",
                )
                if result:
                    messages.info(request, "Lotes existentes actualizados: " + " | ".join(result))
            else:
                messages.error(request, result)
                # Sin default configurado: asignación manual
                llegada.estado = 'UBICACION'
                llegada.save()
                messages.warning(
                    request,
                    "Asigne ubicaciones manualmente o marque una ubicación default de entrada "
                    "en el catálogo del almacén seleccionado.",
                )
        
        return redirect('logistica:llegadas:detalle_llegada', pk=pk)


class DetalleLlegadaView(LoginRequiredMixin, View):
    """Muestra el detalle de una llegada"""
    
    def get(self, request, pk):
        llegada = get_object_or_404(
            LlegadaProveedor.objects.prefetch_related(
                'items__producto',
                'items__lote_creado__almacen',
                'items__lote_creado__ubicaciones_detalle__ubicacion',
            ),
            pk=pk,
        )

        items_with_lotes = []
        tiene_lote_sin_ubicacion = False

        for item in llegada.items.all():
            # Solo el lote vinculado a este ítem de llegada. No buscar por número de lote + producto:
            # podía coincidir con otro lote (recepción anterior) y mostrar ubicaciones incorrectas.
            lote = getattr(item, 'lote_creado', None)

            if lote and not lote.ubicaciones_detalle.exists():
                tiene_lote_sin_ubicacion = True

            items_with_lotes.append({
                "item": item,
                "lote": lote,
            })

        # Regla combinada: regla normal + caso especial
        puede_ubicar_o_lote_sin_ubicacion = llegada.puede_ubicar() or tiene_lote_sin_ubicacion

        # Mostrar botón "Cancelar llegada (cita cancelada)" si la cita está cancelada pero la llegada no
        puede_cancelar_por_cita = (
            getattr(llegada, 'cita', None)
            and getattr(llegada.cita, 'estado', None) == 'cancelada'
            and llegada.estado != 'CANCELADA'
        )

        context = {
            "llegada": llegada,
            "items_with_lotes": items_with_lotes,
            "tiene_lote_sin_ubicacion": tiene_lote_sin_ubicacion,
            "puede_ubicar_o_lote_sin_ubicacion": puede_ubicar_o_lote_sin_ubicacion,
            "puede_editar_llegada": puede_editar_llegada(llegada, request.user),
            "puede_cancelar_por_cita": puede_cancelar_por_cita,
        }
        return render(request, "inventario/llegadas/detalle_llegada.html", context)


class CancelarLlegadaPorCitaCanceladaView(LoginRequiredMixin, View):
    """
    Acción del usuario: marcar la llegada como CANCELADA cuando la cita asociada ya está cancelada.
    Solo aplica si llegada tiene cita, cita.estado == 'cancelada' y llegada.estado != 'CANCELADA'.
    """
    def post(self, request, pk):
        llegada = get_object_or_404(LlegadaProveedor.objects.select_related('cita'), pk=pk)
        if not getattr(llegada, 'cita', None):
            messages.warning(request, 'Esta llegada no tiene cita asociada.')
            return redirect('logistica:llegadas:detalle_llegada', pk=pk)
        if getattr(llegada.cita, 'estado', None) != 'cancelada':
            messages.warning(request, 'Solo se puede usar esta acción cuando la cita asociada está cancelada.')
            return redirect('logistica:llegadas:detalle_llegada', pk=pk)
        if llegada.estado == 'CANCELADA':
            messages.info(request, 'Esta llegada ya está cancelada.')
            return redirect('logistica:llegadas:detalle_llegada', pk=pk)
        llegada.estado = 'CANCELADA'
        llegada.save(update_fields=['estado'])
        messages.success(request, 'Llegada marcada como cancelada (cita cancelada).')
        return redirect('logistica:llegadas:detalle_llegada', pk=pk)


class ControlCalidadView(LoginRequiredMixin, PermissionRequiredMixin, View):
    """Control de calidad de la llegada"""
    permission_required = 'inventario.change_llegadaproveedor'
    
    def get(self, request, pk):
        llegada = get_object_or_404(LlegadaProveedor, pk=pk)
        form = ControlCalidadForm(instance=llegada)
        return render(request, "inventario/llegadas/control_calidad.html", {"llegada": llegada, "form": form})
    
    def post(self, request, pk):
        from django.db import transaction
        from .models import Lote
        
        llegada = get_object_or_404(LlegadaProveedor, pk=pk)
        form = ControlCalidadForm(request.POST, instance=llegada)
        
        if form.is_valid():
            with transaction.atomic():
                llegada = form.save(commit=False)
                llegada.usuario_calidad = request.user
                llegada.fecha_validacion_calidad = timezone.now()
                
                # Si se aprueba la inspección visual, regresar estado a En Recepción
                if llegada.estado_calidad == 'APROBADO':
                    llegada.estado = 'EN_RECEPCION'
                    llegada.save()
                    messages.success(request, "Inspección visual aprobada. Estado actualizado a En Recepción.")
                else:
                    llegada.save()
                    messages.warning(request, "Inspección visual rechazada.")
            
            return redirect('logistica:llegadas:detalle_llegada', pk=llegada.pk)
        
        return render(request, "inventario/llegadas/control_calidad.html", {"llegada": llegada, "form": form})


class FacturacionView(LoginRequiredMixin, PermissionRequiredMixin, View):
    """Captura de datos de facturación"""
    permission_required = 'inventario.change_llegadaproveedor'
    
    def get(self, request, pk):
        llegada = get_object_or_404(LlegadaProveedor, pk=pk)
        form = FacturacionForm(instance=llegada)
        formset = ItemFacturacionFormSet(instance=llegada)
        return render(request, "inventario/llegadas/facturacion.html", {
            "llegada": llegada,
            "form": form,
            "formset": formset
        })
    
    def post(self, request, pk):
        llegada = get_object_or_404(LlegadaProveedor, pk=pk)
        form = FacturacionForm(request.POST, instance=llegada)
        formset = ItemFacturacionFormSet(request.POST, instance=llegada)
        
        if form.is_valid() and formset.is_valid():
            llegada = form.save(commit=False)
            llegada.usuario_facturacion = request.user
            llegada.save()
            formset.save()
            messages.success(request, "Datos de facturación guardados")
            return redirect('logistica:llegadas:detalle_llegada', pk=llegada.pk)
        
        return render(request, "inventario/llegadas/facturacion.html", {
            "llegada": llegada,
            "form": form,
            "formset": formset
        })


class SupervisionView(LoginRequiredMixin, PermissionRequiredMixin, View):
    """Supervisión de la llegada"""
    permission_required = 'inventario.change_llegadaproveedor'
    
    def get(self, request, pk):
        llegada = get_object_or_404(LlegadaProveedor, pk=pk)
        form = SupervisionForm(instance=llegada)
        return render(request, "inventario/llegadas/supervision.html", {"llegada": llegada, "form": form})
    
    def post(self, request, pk):
        llegada = get_object_or_404(LlegadaProveedor, pk=pk)
        form = SupervisionForm(request.POST, instance=llegada)
        
        if form.is_valid():
            llegada = form.save(commit=False)
            llegada.usuario_supervision = request.user
            llegada.fecha_supervision = timezone.now()
            llegada.save()
            messages.success(request, "Supervisión registrada")
            return redirect('logistica:llegadas:detalle_llegada', pk=llegada.pk)
        
        return render(request, "inventario/llegadas/supervision.html", {"llegada": llegada, "form": form})


class UbicacionView(LoginRequiredMixin, PermissionRequiredMixin, View):
    """Asignación de ubicación de lotes"""
    permission_required = 'inventario.change_llegadaproveedor'
    
    def get(self, request, pk):
        from .models import Almacen
        import logging
        logger = logging.getLogger(__name__)
        
        llegada = get_object_or_404(LlegadaProveedor, pk=pk)
        items = list(llegada.items.all())
        
        logger.info(f"DEBUG: Llegada {llegada.pk} - Estado: {llegada.estado}")
        logger.info(f"DEBUG: Total de items: {len(items)}")
        for idx, item in enumerate(items):
            logger.info(f"DEBUG: Item {idx} - Lote creado: {item.lote_creado}")
        
        # Obtener almacenes disponibles
        almacenes = Almacen.objects.all()
        
        # Preparar datos para el template
        items_with_ubicaciones = []
        for idx, item in enumerate(items):
            # Verificar de forma segura si existe producto
            try:
                producto = item.producto if hasattr(item, 'producto_id') and item.producto_id else None
            except Exception:
                producto = None
            
            items_with_ubicaciones.append({
                'producto': producto,
                'lote': item.lote_creado,
                'cantidad_recibida': item.cantidad_recibida,
                'index': idx
            })
        
        logger.info(f"DEBUG: Items con ubicaciones preparados: {len(items_with_ubicaciones)}")
        
        return render(request, "inventario/llegadas/ubicacion.html", {
            "llegada": llegada,
            "items_with_ubicaciones": items_with_ubicaciones,
            "almacenes": almacenes
        })
    
    def post(self, request, pk):
        from .models import Almacen, Lote, LoteUbicacion, UbicacionAlmacen, MovimientoInventario, Institucion
        
        llegada = get_object_or_404(LlegadaProveedor, pk=pk)
        items = list(llegada.items.all())
        institucion = getattr(llegada.almacen, 'institucion', None) if llegada.almacen_id else None
        if not institucion:
            institucion = Institucion.objects.first()
        
        try:
            with transaction.atomic():
                mensajes_lote_existente = []
                for i, item in enumerate(items):
                    # Verificar que el item tenga producto
                    try:
                        producto_desc = item.producto.descripcion if item.producto else "Item sin producto"
                    except Exception:
                        producto_desc = "Item sin producto"
                    
                    almacen_id = request.POST.get(f'ubicacion-detalle-{i}-0-almacen')
                    
                    if not almacen_id:
                        messages.error(request, f"Debe seleccionar un almacén para {producto_desc}")
                        return redirect("logistica:llegadas:ubicacion", pk=llegada.pk)
                    
                    almacen = get_object_or_404(Almacen, pk=almacen_id)
                    
                    # Procesar ubicaciones desde POST
                    ubicacion_data = []
                    j = 0
                    while True:
                        ubicacion_id_key = f'ubicacion-detalle-{i}-{j}-ubicacion'
                        cantidad_key = f'ubicacion-detalle-{i}-{j}-cantidad'
                        
                        if ubicacion_id_key not in request.POST:
                            break
                        
                        ubicacion_id = request.POST.get(ubicacion_id_key)
                        cantidad_str = request.POST.get(cantidad_key, '0')
                        
                        if ubicacion_id and cantidad_str:
                            try:
                                cantidad = int(cantidad_str)
                                if cantidad > 0:
                                    ubicacion_data.append({
                                        'ubicacion_id': ubicacion_id,
                                        'cantidad': cantidad
                                    })
                            except ValueError:
                                pass
                        j += 1
                    
                    # Validar que hay al menos una ubicación
                    if not ubicacion_data:
                        messages.error(request, f"Debe asignar al menos una ubicación para {producto_desc}")
                        return redirect("logistica:llegadas:ubicacion", pk=llegada.pk)
                    
                    # Validar que la suma de cantidades sea igual a la cantidad recibida
                    total_cantidad = sum(u['cantidad'] for u in ubicacion_data)
                    if total_cantidad != item.cantidad_recibida:
                        messages.error(
                            request,
                            f"Para {producto_desc}: La suma de cantidades ({total_cantidad}) "
                            f"debe ser igual a la cantidad recibida ({item.cantidad_recibida})"
                        )
                        return redirect("logistica:llegadas:ubicacion", pk=llegada.pk)
                    
                    lote = None
                    lote_ya_existia = False
                    
                    # Buscar lote existente por (numero_lote, producto, institucion) para no duplicar
                    lote_existente = Lote.objects.filter(
                        numero_lote=item.numero_lote,
                        producto=item.producto,
                        institucion=institucion
                    ).first()
                    
                    if lote_existente:
                        # Reutilizar lote existente: sumar cantidades y ubicaciones
                        lote = lote_existente
                        lote_ya_existia = True
                        cantidad_anterior_lote = lote.cantidad_disponible
                        lote.cantidad_inicial += item.cantidad_recibida
                        lote.cantidad_disponible += item.cantidad_recibida
                        lote.valor_total += (item.precio_unitario_sin_iva or 0) * item.cantidad_recibida
                        lote.almacen = almacen
                        lote.save()
                        # Sumar a ubicaciones: si la ubicación ya existe, sumar cantidad; si no, crear
                        for ubi_data in ubicacion_data:
                            ubicacion = get_object_or_404(UbicacionAlmacen, pk=ubi_data['ubicacion_id'])
                            lote_ubi, created = LoteUbicacion.objects.get_or_create(
                                lote=lote,
                                ubicacion=ubicacion,
                                defaults={'cantidad': ubi_data['cantidad'], 'usuario_asignacion': request.user}
                            )
                            if not created:
                                lote_ubi.cantidad += ubi_data['cantidad']
                                lote_ubi.save(update_fields=['cantidad'])
                        # Movimiento de entrada con cantidades reales (anterior/nueva)
                        MovimientoInventario.objects.create(
                            lote=lote,
                            tipo_movimiento='ENTRADA',
                            cantidad=item.cantidad_recibida,
                            cantidad_anterior=cantidad_anterior_lote,
                            cantidad_nueva=lote.cantidad_disponible,
                            motivo=f'Entrada de proveedor - Folio: {llegada.folio} (suma a lote existente)',
                            documento_referencia=llegada.remision,
                            contrato=llegada.numero_contrato,
                            remision=llegada.remision,
                            folio=llegada.folio,
                            usuario=request.user
                        )
                        # No asignar item.lote_creado = lote: lote_creado es OneToOne, y este lote
                        # ya puede estar vinculado a otro ItemLlegada; la suma y el movimiento ya quedan registrados.
                        desc = (producto_desc or '')[:40]
                        if len(producto_desc or '') > 40:
                            desc += '…'
                        mensajes_lote_existente.append(
                            f"Lote {lote.numero_lote} ({desc}): se sumaron {item.cantidad_recibida} unidades al lote existente."
                        )
                    elif item.lote_creado:
                        lote = item.lote_creado
                        lote.almacen = almacen
                        lote.save()
                        lote.ubicaciones_detalle.all().delete()
                        for ubi_data in ubicacion_data:
                            ubicacion = get_object_or_404(UbicacionAlmacen, pk=ubi_data['ubicacion_id'])
                            LoteUbicacion.objects.create(
                                lote=lote,
                                ubicacion=ubicacion,
                                cantidad=ubi_data['cantidad'],
                                usuario_asignacion=request.user
                            )
                        MovimientoInventario.objects.create(
                            lote=lote,
                            tipo_movimiento='ENTRADA',
                            cantidad=item.cantidad_recibida,
                            cantidad_anterior=0,
                            cantidad_nueva=item.cantidad_recibida,
                            motivo=f'Entrada de proveedor - Folio: {llegada.folio}',
                            documento_referencia=llegada.remision,
                            contrato=llegada.numero_contrato,
                            remision=llegada.remision,
                            folio=llegada.folio,
                            usuario=request.user
                        )
                    else:
                        # Crear nuevo lote (fallback si no se creó en Control de Calidad)
                        lote = Lote.objects.create(
                            producto=item.producto,
                            numero_lote=item.numero_lote,
                            fecha_caducidad=item.fecha_caducidad,
                            fecha_fabricacion=item.fecha_elaboracion,
                            cantidad_inicial=item.cantidad_recibida,
                            cantidad_disponible=item.cantidad_recibida,
                            cantidad_reservada=0,
                            almacen=almacen,
                            institucion=institucion,
                            precio_unitario=item.precio_unitario_sin_iva or 0,
                            valor_total=(item.precio_unitario_sin_iva or 0) * item.cantidad_recibida,
                            fecha_recepcion=llegada.fecha_llegada_real.date(),
                            estado=1
                        )
                        item.lote_creado = lote
                        item.save()
                        try:
                            from .lote_utils import completar_datos_lote_desde_llegada
                            completar_datos_lote_desde_llegada(lote, item)
                        except Exception:
                            pass
                        for ubi_data in ubicacion_data:
                            ubicacion = get_object_or_404(UbicacionAlmacen, pk=ubi_data['ubicacion_id'])
                            LoteUbicacion.objects.create(
                                lote=lote,
                                ubicacion=ubicacion,
                                cantidad=ubi_data['cantidad'],
                                usuario_asignacion=request.user
                            )
                        MovimientoInventario.objects.create(
                            lote=lote,
                            tipo_movimiento='ENTRADA',
                            cantidad=item.cantidad_recibida,
                            cantidad_anterior=0,
                            cantidad_nueva=item.cantidad_recibida,
                            motivo=f'Entrada de proveedor - Folio: {llegada.folio}',
                            documento_referencia=llegada.remision,
                            contrato=llegada.numero_contrato,
                            remision=llegada.remision,
                            folio=llegada.folio,
                            usuario=request.user
                        )
                
                # Marcar llegada como completada
                llegada.estado = 'APROBADA'
                llegada.usuario_ubicacion = request.user
                llegada.fecha_ubicacion = timezone.now()
                llegada.save()
                
                messages.success(request, "Ubicaciones asignadas correctamente.")
                if mensajes_lote_existente:
                    messages.info(request, "Lotes existentes actualizados: " + " | ".join(mensajes_lote_existente))
                return redirect('logistica:llegadas:detalle_llegada', pk=llegada.pk)
        
        except Exception as e:
            import logging
            logger = logging.getLogger(__name__)
            logger.error(f"Error al asignar ubicaciones: {str(e)}", exc_info=True)
            messages.error(request, f"Error al asignar ubicaciones: {str(e)}")
            return redirect("logistica:llegadas:ubicacion", pk=llegada.pk)


class SubirDocumentoView(LoginRequiredMixin, View):
    """Subir documentos adjuntos"""
    
    def post(self, request, pk):
        llegada = get_object_or_404(LlegadaProveedor, pk=pk)
        form = DocumentoLlegadaForm(request.POST, request.FILES)
        
        if form.is_valid():
            documento = form.save(commit=False)
            documento.llegada = llegada
            documento.save()
            messages.success(request, "Documento subido exitosamente")
        
        return redirect('logistica:llegadas:detalle_llegada', pk=llegada.pk)


# API para obtener productos en formato JSON
@require_GET
def api_productos(request):
    """API que devuelve los productos disponibles en formato JSON"""
    from django.apps import apps
    Producto = apps.get_model('inventario', 'Producto')
    
    productos = Producto.objects.all().order_by('descripcion')
    data = []
    for producto in productos:
        data.append({
            'id': producto.id,
            'clave_cnis': producto.clave_cnis,
            'descripcion': f"{producto.clave_cnis} - {producto.descripcion[:50]}...",
            'iva': float(producto.iva)
        })
    return JsonResponse(data, safe=False)


@require_GET
def api_ubicaciones_por_almacen(request):
    """
    API que devuelve las ubicaciones disponibles para un almacén específico.
    Parámetro GET: almacen_id
    """
    from django.apps import apps
    UbicacionAlmacen = apps.get_model('inventario', 'UbicacionAlmacen')
    
    almacen_id = request.GET.get('almacen_id')
    
    if not almacen_id:
        return JsonResponse({'error': 'almacen_id es requerido'}, status=400)
    
    try:
        almacen_id = int(almacen_id)
    except ValueError:
        return JsonResponse({'error': 'almacen_id debe ser un número'}, status=400)
    
    ubicaciones = UbicacionAlmacen.objects.filter(
        almacen_id=almacen_id
    ).values('id', 'codigo', 'descripcion').order_by('codigo')
    
    return JsonResponse({
        'ubicaciones': list(ubicaciones)
    })


@require_GET
def api_debug_citas_disponibles(request):
    """
    Endpoint de debug para verificar qué citas están disponibles en el formulario.
    URL: /logistica/llegadas/api/debug/citas-disponibles/
    """
    from django.apps import apps
    from django.db.models import Q, OuterRef, Exists
    CitaProveedor = apps.get_model('inventario', 'CitaProveedor')
    LlegadaProveedor = apps.get_model('inventario', 'LlegadaProveedor')
    
    # Replicar EXACTAMENTE la lógica del formulario
    queryset = CitaProveedor.objects.filter(estado='autorizada').select_related('proveedor')
    
    # Subquery para verificar si existe una llegada en estado EN_RECEPCION para esta cita
    llegada_en_recepcion = LlegadaProveedor.objects.filter(
        cita=OuterRef('pk'),
        estado='EN_RECEPCION'
    )
    
    # Filtrar: citas sin llegada_proveedor O con llegada_proveedor en estado EN_RECEPCION
    queryset = queryset.filter(
        Q(llegada_proveedor__isnull=True) | Exists(llegada_en_recepcion)
    )
    queryset = queryset.order_by('-fecha_cita')
    
    # Obtener el SQL query
    sql_query = str(queryset.query)
    
    citas_data = []
    for cita in queryset[:20]:  # Primeras 20
        tiene_llegada = False
        estado_llegada = None
        llegada_id = None
        try:
            if hasattr(cita, 'llegada_proveedor'):
                try:
                    llegada = cita.llegada_proveedor
                    tiene_llegada = True
                    estado_llegada = llegada.estado
                    llegada_id = str(llegada.id)
                except:
                    tiene_llegada = False
        except:
            pass
        
        citas_data.append({
            'id': str(cita.id),
            'folio': cita.folio or 'Sin folio',
            'proveedor': cita.proveedor.razon_social if cita.proveedor else 'Sin proveedor',
            'fecha_cita': cita.fecha_cita.isoformat() if cita.fecha_cita else None,
            'estado': cita.estado,
            'tiene_llegada': tiene_llegada,
            'estado_llegada': estado_llegada,
            'llegada_id': llegada_id,
        })
    
    # Verificar específicamente las citas IB-2026-000031 e IB-2026-000032
    cita_31 = CitaProveedor.objects.filter(folio='IB-2026-000031').first()
    cita_32 = CitaProveedor.objects.filter(folio='IB-2026-000032').first()
    
    debug_info = {
        'total': queryset.count(),
        'sql_query': sql_query,
        'citas': citas_data,
        'cita_31_info': None,
        'cita_32_info': None,
    }
    
    if cita_31:
        tiene_llegada_31 = False
        estado_llegada_31 = None
        llegada_id_31 = None
        esta_en_queryset_31 = queryset.filter(id=cita_31.id).exists()
        try:
            if hasattr(cita_31, 'llegada_proveedor'):
                llegada_31 = cita_31.llegada_proveedor
                tiene_llegada_31 = True
                estado_llegada_31 = llegada_31.estado
                llegada_id_31 = str(llegada_31.id)
        except:
            pass
        
        debug_info['cita_31_info'] = {
            'id': str(cita_31.id),
            'folio': cita_31.folio,
            'estado': cita_31.estado,
            'tiene_llegada': tiene_llegada_31,
            'estado_llegada': estado_llegada_31,
            'llegada_id': llegada_id_31,
            'esta_en_queryset': esta_en_queryset_31,
        }
    
    if cita_32:
        tiene_llegada_32 = False
        estado_llegada_32 = None
        llegada_id_32 = None
        esta_en_queryset_32 = queryset.filter(id=cita_32.id).exists()
        try:
            if hasattr(cita_32, 'llegada_proveedor'):
                llegada_32 = cita_32.llegada_proveedor
                tiene_llegada_32 = True
                estado_llegada_32 = llegada_32.estado
                llegada_id_32 = str(llegada_32.id)
        except:
            pass
        
        debug_info['cita_32_info'] = {
            'id': str(cita_32.id),
            'folio': cita_32.folio,
            'estado': cita_32.estado,
            'tiene_llegada': tiene_llegada_32,
            'estado_llegada': estado_llegada_32,
            'llegada_id': llegada_id_32,
            'esta_en_queryset': esta_en_queryset_32,
        }
    
    return JsonResponse(debug_info, json_dumps_params={'indent': 2, 'ensure_ascii': False})


@require_GET
def api_cita_folio(request, cita_id):
    """
    API que devuelve los datos de una cita específica.
    URL: /logistica/llegadas/api/cita/<cita_id>/folio/
    Devuelve: folio, remisión, orden de suministro, almacén, y datos de llegada si existe
    """
    try:
        from django.apps import apps
        CitaProveedor = apps.get_model('inventario', 'CitaProveedor')
        LlegadaProveedor = apps.get_model('inventario', 'LlegadaProveedor')
        
        cita = CitaProveedor.objects.get(id=cita_id)
        
        response_data = {
            'folio': cita.folio or f"TEMP-{cita_id}",
            'remision': cita.numero_orden_remision or '',
            'orden_suministro': cita.numero_orden_suministro or '',
            'contrato': cita.numero_contrato or '',
            'almacen_id': cita.almacen_id or '',
            'proveedor_id': cita.proveedor_id or '',
            'clave_medicamento': cita.clave_medicamento or '',
            'cita_id': cita_id
        }
        
        # Si la cita tiene una llegada en estado EN_RECEPCION, incluir sus datos
        try:
            llegada = LlegadaProveedor.objects.get(cita=cita, estado='EN_RECEPCION')
            response_data['llegada_existe'] = True
            response_data['llegada_id'] = str(llegada.id)
            response_data['remision'] = llegada.remision or response_data['remision']
            response_data['orden_suministro'] = llegada.numero_orden_suministro or response_data['orden_suministro']
            response_data['contrato'] = llegada.numero_contrato or response_data['contrato']
            response_data['almacen_id'] = llegada.almacen_id or response_data['almacen_id']
            response_data['tipo_red'] = llegada.tipo_red or ''
            response_data['numero_piezas_emitidas'] = llegada.numero_piezas_emitidas or 0
            response_data['numero_piezas_recibidas'] = llegada.numero_piezas_recibidas or 0
            response_data['numero_procedimiento'] = llegada.numero_procedimiento or ''
            response_data['observaciones_recepcion'] = llegada.observaciones_recepcion or ''
        except LlegadaProveedor.DoesNotExist:
            response_data['llegada_existe'] = False
        
        return JsonResponse(response_data)
    except Exception as e:
        return JsonResponse({'error': 'Cita no encontrada'}, status=404)



# Firmas del EPA: nombres fijos (ajustar aquí cuando cambien los titulares)
EPA_ENCARGADA_AREA_ENTRADAS = 'Mtra. Lluvia Marlene Barona Franco'
EPA_ENCARGADA_OFICINA_INSUMOS = 'Ing. Rashab Rubio García'


class ImprimirEPAView(LoginRequiredMixin, View):
    """Genera e imprime el documento EPA (Entrada de Existencias en Almacén)"""
    
    def get(self, request, pk):
        llegada = get_object_or_404(LlegadaProveedor, pk=pk)
        
        # Verificar que la llegada esté en UBICACION o APROBADA (se puede imprimir EPA desde que está en UBICACION)
        if llegada.estado not in ['UBICACION', 'APROBADA']:
            messages.error(request, "Solo se pueden imprimir EPA de llegadas en estado 'Asignando Ubicación' o 'Aprobada'")
            return redirect('logistica:llegadas:detalle_llegada', pk=pk)
        
        # Preparar datos para el template
        context = {
            'llegada': llegada,
            'items': llegada.items.all(),
            'total_items': llegada.items.aggregate(total=models.Sum('cantidad_recibida'))['total'] or 0,
            'nombre_titular_entrada': EPA_ENCARGADA_AREA_ENTRADAS,
            'nombre_encargada_insumos': EPA_ENCARGADA_OFICINA_INSUMOS,
        }
        
        return render(request, 'inventario/llegadas/imprimir_epa.html', context)
