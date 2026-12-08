"""Pantalla para congelar y liberar el inventario de un almacén (conteo físico)."""
from datetime import date

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Exists, OuterRef, Q
from django.shortcuts import get_object_or_404, redirect, render

from .models import Almacen, CongelamientoInventario, LoteUbicacion
from .servicio_congelamiento import congelar, descongelar, usuario_puede_gestionar


@login_required
def congelamiento_inventario(request):
    if not usuario_puede_gestionar(request.user):
        messages.error(request, 'Solo un supervisor o administrador puede congelar o liberar el inventario.')
        return redirect('dashboard')

    if request.method == 'POST':
        almacen = get_object_or_404(Almacen, pk=request.POST.get('almacen_id'))
        accion = request.POST.get('accion')
        motivo = request.POST.get('motivo', '')
        try:
            if accion == 'congelar':
                fin = request.POST.get('fin_previsto') or None
                congelar(almacen, request.user, motivo, date.fromisoformat(fin) if fin else None)
                messages.warning(
                    request,
                    f'Almacén «{almacen.nombre}» congelado. Desde ahora no se pueden mover sus existencias.',
                )
            elif accion == 'descongelar':
                descongelar(almacen, request.user, motivo)
                messages.success(request, f'Almacén «{almacen.nombre}» liberado. La operación vuelve a la normalidad.')
            else:
                messages.error(request, 'Acción no reconocida.')
        except ValueError as exc:
            messages.error(request, str(exc))
        return redirect('congelamiento_inventario')

    con_existencias = LoteUbicacion.objects.filter(ubicacion__almacen=OuterRef('pk'), cantidad__gt=0)
    activos = {c.almacen_id: c for c in CongelamientoInventario.objects.filter(activo=True).select_related('usuario_inicio')}
    almacenes = (
        Almacen.objects.annotate(tiene_existencias=Exists(con_existencias))
        .filter(Q(tiene_existencias=True) | Q(pk__in=list(activos)))
        .order_by('nombre')
    )
    filas = [{'almacen': a, 'congelamiento': activos.get(a.pk)} for a in almacenes]
    historial = CongelamientoInventario.objects.select_related('almacen', 'usuario_inicio', 'usuario_fin')[:50]
    return render(request, 'inventario/congelamiento/congelamiento.html', {
        'filas': filas,
        'historial': historial,
    })
