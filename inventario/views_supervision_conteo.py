"""Pantallas web de supervisión del conteo físico por campaña (fase 4)."""
from functools import wraps

from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone

from .conteo_campana_models import BitacoraConteo, CampanaAlmacen, CampanaConteo, CapturaConteo, UbicacionVuelta
from .models import UbicacionAlmacen
from . import servicio_supervision_conteo as ss
from .servicio_conteo_campana import ConteoInvalido


def solo_supervision(vista):
    @wraps(vista)
    def envoltura(request, *args, **kwargs):
        if not ss.puede_supervisar(request.user):
            messages.error(request, 'Solo un supervisor o administrador puede ver la supervisión del conteo.')
            return redirect('dashboard')
        return vista(request, *args, **kwargs)
    return login_required(envoltura)


def _campana_almacen(campana_id, almacen_id) -> CampanaAlmacen:
    return get_object_or_404(
        CampanaAlmacen.objects.select_related('campana', 'almacen'), campana_id=campana_id, almacen_id=almacen_id)


@solo_supervision
def campanas(request):
    filas = []
    for campana in CampanaConteo.objects.exclude(estado=CampanaConteo.CANCELADA).prefetch_related('almacenes__almacen'):
        almacenes = []
        for ca in campana.almacenes.all():
            almacenes.append({
                'ca': ca,
                'resumen': ss.resumen_almacen(campana, ca.almacen) if ca.iniciado else None,
            })
        filas.append({'campana': campana, 'almacenes': almacenes})
    return render(request, 'inventario/conteo2027/campanas.html', {'filas': filas})


def _params_busqueda(request):
    return {
        'estado': request.GET.get('estado', ''),
        'ubicacion': request.GET.get('ubicacion', '').strip(),
        'clave': request.GET.get('clave', '').strip(),
        'lote': request.GET.get('lote', '').strip(),
        'q': request.GET.get('q', '').strip(),
    }


@solo_supervision
def almacen(request, campana_id, almacen_id):
    """Dashboard KPI del almacén: avance y accesos al seguimiento detallado."""
    ca = _campana_almacen(campana_id, almacen_id)
    campana = ca.campana
    p = _params_busqueda(request)
    if any(p.values()):
        qs = urlencode({k: v for k, v in p.items() if v})
        return redirect(f"{reverse('conteo2027_seguimiento', args=[campana.pk, ca.almacen_id])}?{qs}")

    filas_dif = ss.diferencias(campana, ca.almacen)
    kpi = ss.kpi_almacen(campana, ca.almacen, filas_dif)
    mapa = {
        ss.PENDIENTE: 'filas_pendientes',
        ss.COINCIDE: 'filas_coinciden',
        ss.DIFIERE_VUELTAS: 'filas_difieren_vueltas',
        ss.DIFIERE_SISTEMA: 'filas_difieren_sistema',
    }
    return render(request, 'inventario/conteo2027/almacen.html', {
        'ca': ca,
        'campana': campana,
        'kpi': kpi,
        'resumen': kpi,
        'resumen_dif': [(ss.ESTADOS_FILA[k], kpi[mapa[k]]) for k in ss.ESTADOS_FILA],
        'no_encontrados': kpi['lotes_no_encontrados'],
        'carga_usuarios': ss.carga_por_usuario(campana, ca.almacen),
        'ubicaciones_curso': ss.ubicaciones_en_curso(campana, ca.almacen),
        'rango_vueltas': range(1, campana.vueltas + 1),
    })


@solo_supervision
def seguimiento(request, campana_id, almacen_id):
    """Seguimiento detallado: ubicaciones + filas clave/lote con filtros de búsqueda."""
    ca = _campana_almacen(campana_id, almacen_id)
    campana = ca.campana
    p = _params_busqueda(request)
    filas_dif = ss.diferencias(campana, ca.almacen)
    base_ubi = ss.filas_ubicaciones(campana, ca.almacen, filas_dif)

    ubicaciones = ss.filtrar_ubicaciones(
        base_ubi, estado=p['estado'], ubicacion=p['ubicacion'], clave=p['clave'],
        lote=p['lote'], q=p['q'], filas_dif=filas_dif,
    )

    estado_filas = p['estado']
    if estado_filas in ss.ESTADOS_UBICACION or estado_filas in ('diferencias', 'fuera_foto', ''):
        # Filtros de ubicación no aplican a filas. Por omisión: pendientes (vueltas
        # abiertas con avance) + diferencias, para que se vea lo que se está capturando.
        if p['q'] or p['ubicacion'] or p['clave'] or p['lote']:
            estado_filas = 'todas'
        else:
            estado_filas = 'con_avance'
    if estado_filas == 'con_avance':
        filas = [
            f for f in filas_dif
            if f.estado in (ss.PENDIENTE, ss.DIFIERE_VUELTAS, ss.DIFIERE_SISTEMA)
            and (f.estado != ss.PENDIENTE or any(c is not None for c in f.conteos))
        ]
        filas = ss.filtrar_diferencias(
            filas, estado='todas', ubicacion=p['ubicacion'],
            clave=p['clave'], lote=p['lote'], q=p['q'],
        )
    else:
        filas = ss.filtrar_diferencias(
            filas_dif, estado=estado_filas, ubicacion=p['ubicacion'],
            clave=p['clave'], lote=p['lote'], q=p['q'],
        )

    return render(request, 'inventario/conteo2027/seguimiento.html', {
        'ca': ca,
        'campana': campana,
        'pagina': Paginator(ubicaciones, 100).get_page(request.GET.get('page')),
        'pagina_filas': Paginator(filas, 100).get_page(request.GET.get('page_filas')),
        'estado': p['estado'],
        'ubicacion': p['ubicacion'],
        'clave': p['clave'],
        'lote': p['lote'],
        'q': p['q'],
        'estados_ubicacion': ss.ESTADOS_UBICACION,
        'rango_vueltas': range(1, campana.vueltas + 1),
        'total_ubicaciones': len(ubicaciones),
        'total_filas': len(filas),
    })


@solo_supervision
def diferencias(request, campana_id, almacen_id):
    ca = _campana_almacen(campana_id, almacen_id)
    campana = ca.campana
    filas = ss.diferencias(campana, ca.almacen)
    resumen = ss.resumen_diferencias(filas)
    p = _params_busqueda(request)
    estado = p['estado'] or 'con_diferencia'
    filas = ss.filtrar_diferencias(
        filas, estado=estado, ubicacion=p['ubicacion'], clave=p['clave'], lote=p['lote'], q=p['q'],
    )

    if request.GET.get('formato') == 'excel':
        nombre = f'diferencias_{ca.almacen.codigo or ca.almacen.pk}_{timezone.localtime():%Y%m%d_%H%M}.xlsx'
        resp = HttpResponse(
            ss.excel_diferencias(campana, ca.almacen, filas),
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        )
        resp['Content-Disposition'] = f'attachment; filename="{nombre}"'
        return resp

    pagina = Paginator(filas, 200).get_page(request.GET.get('page'))
    return render(request, 'inventario/conteo2027/diferencias.html', {
        'ca': ca,
        'campana': campana,
        'opciones': [(k, t, resumen[k]) for k, t in ss.ESTADOS_FILA.items()],
        'pagina': pagina,
        'estado': estado,
        'q': p['q'],
        'ubicacion': p['ubicacion'],
        'clave': p['clave'],
        'lote': p['lote'],
        'rango_vueltas': range(1, campana.vueltas + 1),
    })


@solo_supervision
def lotes(request, campana_id, almacen_id):
    """Cada clave + lote sumado en todo el almacén; por omisión, los que nadie ha encontrado."""
    ca = _campana_almacen(campana_id, almacen_id)
    campana = ca.campana
    filas = ss.lotes_almacen(campana, ca.almacen)
    resumen = ss.resumen_lotes(filas)
    r_alm = ss.resumen_almacen(campana, ca.almacen)
    faltan = r_alm['ubicaciones_foto'] - r_alm['completas_foto']

    estado = request.GET.get('estado', ss.LOTE_NO_ENCONTRADO)
    q = request.GET.get('q', '').strip().upper()
    if estado == 'con_diferencia':
        filas = [f for f in filas if f.estado in (ss.LOTE_NO_ENCONTRADO, ss.LOTE_FALTANTE, ss.LOTE_SOBRANTE)]
    elif estado in ss.ESTADOS_LOTE:
        filas = [f for f in filas if f.estado == estado]
    if q:
        filas = [f for f in filas if q in f.clave_cnis.upper() or q in f.numero_lote.upper()
                 or any(q in u.upper() for u in f.ubicaciones_sistema + f.ubicaciones_encontrado)]

    if request.GET.get('formato') == 'excel':
        nombre = f'lotes_conteo_{ca.almacen.codigo or ca.almacen.pk}_{timezone.localtime():%Y%m%d_%H%M}.xlsx'
        resp = HttpResponse(
            ss.excel_lotes(campana, ca.almacen, filas, faltan),
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        )
        resp['Content-Disposition'] = f'attachment; filename="{nombre}"'
        return resp

    return render(request, 'inventario/conteo2027/lotes.html', {
        'ca': ca,
        'campana': campana,
        'opciones': [(k, t, resumen[k]) for k, t in ss.ESTADOS_LOTE.items()],
        'pagina': Paginator(filas, 200).get_page(request.GET.get('page')),
        'estado': estado,
        'q': request.GET.get('q', '').strip(),
        'faltan': faltan,
        'no_encontrados': resumen[ss.LOTE_NO_ENCONTRADO],
    })


@solo_supervision
def ubicacion(request, campana_id, ubicacion_id):
    campana = get_object_or_404(CampanaConteo, pk=campana_id)
    ubi = get_object_or_404(UbicacionAlmacen.objects.select_related('almacen'), pk=ubicacion_id)
    ca = _campana_almacen(campana.pk, ubi.almacen_id)

    if request.method == 'POST':
        accion = request.POST.get('accion')
        motivo = request.POST.get('motivo', '')
        try:
            vuelta = int(request.POST.get('vuelta', '0'))
            if accion == 'reabrir':
                ss.reabrir_vuelta(campana, ubi, vuelta, request.user, motivo)
                messages.success(request, f'Vuelta {vuelta} de {ubi.codigo} reabierta: quien la contó puede retomarla en la app.')
            elif accion == 'liberar':
                n = ss.liberar_vuelta(campana, ubi, vuelta, request.user, motivo)
                messages.warning(request, f'Vuelta {vuelta} de {ubi.codigo} liberada ({n} captura(s) anuladas). '
                                          'Otra persona la puede contar desde la app.')
            else:
                messages.error(request, 'Acción no reconocida.')
        except (ConteoInvalido, PermissionError, ValueError) as exc:
            messages.error(request, str(exc))
        return redirect('conteo2027_ubicacion', campana_id=campana.pk, ubicacion_id=ubi.pk)

    vueltas = list(UbicacionVuelta.objects.filter(campana=campana, ubicacion=ubi)
                   .select_related('usuario').order_by('vuelta'))
    capturas = (CapturaConteo.objects.filter(linea__campana=campana, linea__ubicacion=ubi)
                .select_related('linea', 'linea__producto', 'usuario').order_by('vuelta', 'fecha'))
    return render(request, 'inventario/conteo2027/ubicacion.html', {
        'ca': ca,
        'campana': campana,
        'ubi': ubi,
        'vueltas': vueltas,
        'ultima': vueltas[-1] if vueltas else None,
        'estado_texto': ss.ESTADOS_UBICACION[ss.estado_ubicacion(vueltas, campana.vueltas)],
        'filas': ss.diferencias(campana, ubi.almacen, ubicacion_id=ubi.pk),
        'capturas': capturas,
        'bitacora': BitacoraConteo.objects.filter(campana=campana, ubicacion=ubi).select_related('usuario'),
        'en_conteo': campana.estado == CampanaConteo.EN_CONTEO,
        'rango_vueltas': range(1, campana.vueltas + 1),
    })


# ---------------------------------------------------------------- fase 5: cierre, simulación y aplicación

FILTROS_CAMBIO = {
    'todos': ('Todos', lambda c: True),
    'suman': ('Suman piezas', lambda c: c.diferencia > 0),
    'restan': ('Restan piezas', lambda c: c.diferencia < 0),
    'cero': ('Quedan en 0', lambda c: c.nueva == 0),
    'nuevos': ('Lote nuevo o agregado a la ubicación', lambda c: c.lote_ubicacion_id is None),
    'reservas': ('Con reservas por mover', lambda c: c.reservado > c.nueva),
    'foto': ('Cambiaron después de la foto', lambda c: c.cambio_desde_foto),
    'otro_almacen': ('Lote registrado en otro almacén', lambda c: bool(c.lote_de_otro_almacen)),
}


@solo_supervision
def aplicacion(request, campana_id, almacen_id):
    from .servicio_aplicacion_conteo import (
        aplicacion_activa, aplicar, cerrar_conteo, excel_simulacion, puede_aplicar, reabrir_conteo, revertir,
        simular, vueltas_en_curso,
    )
    from .servicio_congelamiento import almacen_congelado
    from .conteo_campana_models import AplicacionConteo

    ca = _campana_almacen(campana_id, almacen_id)
    campana, alm = ca.campana, ca.almacen
    url = redirect('conteo2027_aplicacion', campana_id=campana.pk, almacen_id=alm.pk)

    if request.method == 'POST':
        accion = request.POST.get('accion')
        try:
            if accion == 'cerrar':
                cerrar_conteo(campana, alm, request.user)
                messages.success(request, f'Conteo de {alm.nombre} cerrado: la app ya no acepta capturas.')
            elif accion == 'reabrir':
                reabrir_conteo(campana, alm, request.user)
                messages.warning(request, f'Conteo de {alm.nombre} reabierto: la app vuelve a aceptar capturas.')
            elif accion == 'aplicar':
                if request.POST.get('confirmacion', '').strip().upper() != 'APLICAR':
                    raise ConteoInvalido('Escribe APLICAR para confirmar.')
                ap = aplicar(campana, alm, request.user, incluir_pendientes=bool(request.POST.get('incluir_pendientes')))
                r = ap.resumen
                messages.success(
                    request,
                    f'Conteo aplicado en {alm.nombre}: {r["cambios"]} existencias cambiaron '
                    f'(+{r["piezas_mas"]:,} / −{r["piezas_menos"]:,} piezas). '
                    'Revisa las reservas sin cubrir y, cuando todo esté bien, libera el almacén en Congelamiento.')
            elif accion == 'revertir':
                ap = get_object_or_404(AplicacionConteo, pk=request.POST.get('aplicacion_id'), campana=campana, almacen=alm)
                res = revertir(ap, request.user, request.POST.get('motivo', ''))
                messages.warning(request, f'Aplicación revertida. Avisos: {len(res["avisos"])}.')
            else:
                messages.error(request, 'Acción no reconocida.')
        except (ConteoInvalido, PermissionError) as exc:
            messages.error(request, str(exc))
        return url

    activa = aplicacion_activa(campana, alm)
    plan = None if activa else simular(campana, alm)
    filtro = request.GET.get('filtro', 'todos')
    if plan and request.GET.get('formato') == 'excel':
        resp = HttpResponse(
            excel_simulacion(campana, alm, plan),
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        )
        nombre = f'simulacion_conteo_{alm.codigo or alm.pk}_{timezone.localtime():%Y%m%d_%H%M}.xlsx'
        resp['Content-Disposition'] = f'attachment; filename="{nombre}"'
        return resp
    cambios = []
    if plan:
        cond = FILTROS_CAMBIO.get(filtro, FILTROS_CAMBIO['todos'])[1]
        cambios = [c for c in plan.cambios if cond(c)]
    return render(request, 'inventario/conteo2027/aplicacion.html', {
        'ca': ca,
        'campana': campana,
        'congelado': almacen_congelado(alm.pk),
        'en_curso': vueltas_en_curso(campana, alm),
        'activa': activa,
        'plan': plan,
        'resumen': plan.resumen() if plan else None,
        'filtros': [(k, v[0]) for k, v in FILTROS_CAMBIO.items()],
        'filtro': filtro,
        'pagina': Paginator(cambios, 200).get_page(request.GET.get('page')),
        'aplicaciones': AplicacionConteo.objects.filter(campana=campana, almacen=alm).select_related('usuario', 'revertida_por'),
        'puede_aplicar': puede_aplicar(request.user),
        'no_encontrados': (ss.resumen_lotes(ss.lotes_almacen(campana, alm))[ss.LOTE_NO_ENCONTRADO]
                           if plan else 0),
    })
