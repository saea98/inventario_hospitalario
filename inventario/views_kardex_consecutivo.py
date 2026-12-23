"""Kardex consecutivo por renglón de la lista de lotes."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.text import get_valid_filename

from .kardex_consecutivo import (
    construir_kardex_consecutivo,
    libro_kardex_consecutivo,
    texto_conciliacion,
)
from .models import Lote, MenuItemRol


def _lote_permitido(request, lote_id):
    """Mismo alcance que la lista de lotes: permiso de menú e institución."""
    menu = MenuItemRol.objects.filter(url_name='lista_lotes', activo=True).first()
    if menu and not request.user.is_superuser and not menu.puede_ver_usuario(request.user):
        return None
    lotes = Lote.objects.select_related('producto', 'almacen', 'institucion')
    institucion = getattr(request.user, 'institucion', None)
    if institucion:
        lotes = lotes.filter(institucion=institucion)
    return get_object_or_404(lotes, id=lote_id)


def _sin_permiso(request):
    messages.error(request, "No tienes permiso para consultar el kardex de lotes.")
    return redirect('dashboard')


@login_required
def kardex_consecutivo_lote(request, lote_id):
    lote = _lote_permitido(request, lote_id)
    if lote is None:
        return _sin_permiso(request)
    kardex = construir_kardex_consecutivo(lote)
    volver = request.GET.get('next', '')
    if not url_has_allowed_host_and_scheme(volver, allowed_hosts={request.get_host()}):
        volver = ''
    return render(request, 'inventario/lotes/kardex_consecutivo.html', {
        'lote': lote,
        'kardex': kardex,
        'conciliacion': texto_conciliacion(kardex),
        'renglones_vacios': range(max(0, 12 - len(kardex['filas']))),
        'volver': volver,
    })


@login_required
def kardex_consecutivo_excel(request, lote_id):
    lote = _lote_permitido(request, lote_id)
    if lote is None:
        return _sin_permiso(request)
    kardex = construir_kardex_consecutivo(lote)
    respuesta = HttpResponse(
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )
    nombre = get_valid_filename(f"kardex_{kardex['clave']}_{kardex['lote']}.xlsx")
    respuesta['Content-Disposition'] = f'attachment; filename="{nombre}"'
    libro_kardex_consecutivo(kardex).save(respuesta)
    return respuesta
