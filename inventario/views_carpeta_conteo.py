"""Carpeta del inventario físico anual: descarga de los anexos oficiales desde la campaña de conteo."""
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, render
from django.utils import timezone

from .conteo_campana_models import CampanaConteo
from . import excel_carpeta_conteo as xl
from . import servicio_carpeta_conteo as sc
from .views_supervision_conteo import _campana_almacen, solo_supervision

XLSX = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'


def _meses(request) -> int:
    try:
        return min(max(int(request.GET.get('meses', 6)), 1), 24)
    except ValueError:
        return 6


def _excel(contenido, nombre):
    resp = HttpResponse(contenido, content_type=XLSX)
    resp['Content-Disposition'] = f'attachment; filename="{nombre}"'
    return resp


def ejercicio_de(fecha) -> int:
    """El inventario de enero corresponde al ejercicio del año anterior."""
    return fecha.year - 1 if fecha.month == 1 else fecha.year


@solo_supervision
def carpeta(request, campana_id, almacen_id):
    ca = _campana_almacen(campana_id, almacen_id)
    meses = _meses(request)
    if not ca.iniciado:
        return render(request, 'inventario/conteo2027/carpeta.html', {'ca': ca, 'campana': ca.campana})
    datos = sc.armar_carpeta(ca.campana, ca.almacen)

    anexo = request.GET.get('anexo')
    if anexo:
        anexos = list(xl.ANEXOS) if anexo == 'todos' else [anexo]
        if not set(anexos) <= set(xl.ANEXOS):
            anexos = list(xl.ANEXOS)
        sufijo = 'carpeta' if len(anexos) > 1 else f'anexo{anexos[0]}'
        nombre = f'{sufijo}_{ca.almacen.codigo or ca.almacen.pk}_{timezone.localtime():%Y%m%d_%H%M}.xlsx'
        return _excel(xl.libro_carpeta(datos, anexos, meses), nombre)

    return render(request, 'inventario/conteo2027/carpeta.html', {
        'ca': ca,
        'campana': ca.campana,
        'carpeta': datos,
        'calidad': datos.calidad(),
        'anexos': [
            ('3', xl.ANEXOS['3'], len(datos.filas), 'clave(s)'),
            ('4', xl.ANEXOS['4'], len(datos.filas_imss()), 'clave(s)'),
            ('5', xl.ANEXOS['5'], len(datos.filas_propias()), 'clave(s)'),
            ('6', xl.ANEXOS['6'], len(datos.diferencias_por_partida()), 'partida(s) y fuente(s)'),
            ('8', xl.ANEXOS['8'], len(datos.caducos()), 'lote(s)'),
            ('9', xl.ANEXOS['9'], len(datos.proximos(meses)), 'lote(s)'),
        ],
        'meses': meses,
        'ejercicio': ejercicio_de(datos.fecha),
    })


@solo_supervision
def concentrado(request, campana_id):
    campana = get_object_or_404(CampanaConteo, pk=campana_id)
    hoy = timezone.localdate()
    try:
        ejercicio = int(request.GET.get('ejercicio') or ejercicio_de(hoy))
    except ValueError:
        ejercicio = ejercicio_de(hoy)
    nombre = f'anexo11_concentrado_{campana.pk}_{timezone.localtime():%Y%m%d_%H%M}.xlsx'
    return _excel(xl.libro_concentrado(campana, sc.concentrado(campana, hoy), ejercicio), nombre)
