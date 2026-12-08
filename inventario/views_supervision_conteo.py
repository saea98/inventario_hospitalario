"""Pantallas web de supervisión del conteo físico por campaña (fase 4)."""
from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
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


@solo_supervision
def almacen(request, campana_id, almacen_id):
    ca = _campana_almacen(campana_id, almacen_id)
    campana = ca.campana
    filas_dif = ss.diferencias(campana, ca.almacen)
    ubicaciones = ss.filas_ubicaciones(campana, ca.almacen, filas_dif)

    estado = request.GET.get('estado', '')
    q = request.GET.get('q', '').strip()
    if estado == 'diferencias':
        ubicaciones = [u for u in ubicaciones if u['diferencias']]
    elif estado == 'fuera_foto':
        ubicaciones = [u for u in ubicaciones if not u['en_foto']]
    elif estado in ss.ESTADOS_UBICACION:
        ubicaciones = [u for u in ubicaciones if u['estado'] == estado]
    if q:
        ubicaciones = [u for u in ubicaciones if q.upper() in u['ubicacion'].codigo.upper()]

    pagina = Paginator(ubicaciones, 100).get_page(request.GET.get('page'))
    return render(request, 'inventario/conteo2027/almacen.html', {
        'ca': ca,
        'campana': campana,
        'resumen': ss.resumen_almacen(campana, ca.almacen),
        'resumen_dif': [(ss.ESTADOS_FILA[k], n) for k, n in ss.resumen_diferencias(filas_dif).items()],
        'pagina': pagina,
        'estado': estado,
        'q': q,
        'estados_ubicacion': ss.ESTADOS_UBICACION,
        'rango_vueltas': range(1, campana.vueltas + 1),
    })


@solo_supervision
def diferencias(request, campana_id, almacen_id):
    ca = _campana_almacen(campana_id, almacen_id)
    campana = ca.campana
    filas = ss.diferencias(campana, ca.almacen)
    resumen = ss.resumen_diferencias(filas)

    estado = request.GET.get('estado', 'con_diferencia')
    q = request.GET.get('q', '').strip().upper()
    if estado == 'con_diferencia':
        filas = [f for f in filas if f.estado in (ss.DIFIERE_VUELTAS, ss.DIFIERE_SISTEMA)]
    elif estado == 'caducidad':
        filas = [f for f in filas if f.caducidad_distinta]
    elif estado in ss.ESTADOS_FILA:
        filas = [f for f in filas if f.estado == estado]
    if q:
        filas = [f for f in filas if q in f.ubicacion_codigo.upper() or q in f.clave_cnis.upper()
                 or q in f.numero_lote.upper()]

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
        'q': request.GET.get('q', '').strip(),
        'rango_vueltas': range(1, campana.vueltas + 1),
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
