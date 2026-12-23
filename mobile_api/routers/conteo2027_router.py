"""
API móvil del conteo físico por campaña (conteo inicial 2027).

Conteo ciego: ningún endpoint devuelve existencias del sistema ni conteos de
otras vueltas. Nada aquí modifica existencias.
"""
from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from inventario import servicio_conteo_campana as sc
from mobile_api.deps import get_current_user

router = APIRouter(prefix='/conteo2027', tags=['conteo2027'])


def _error(exc: Exception) -> HTTPException:
    if isinstance(exc, PermissionError):
        return HTTPException(status_code=403, detail=str(exc))
    if isinstance(exc, sc.ConteoInvalido):
        return HTTPException(status_code=409, detail=str(exc))
    return HTTPException(status_code=400, detail=str(exc))


def _puede(user):
    from inventario.conteo_mobile_services import usuario_puede_conteo_movil
    if not usuario_puede_conteo_movil(user):
        raise HTTPException(status_code=403, detail='Tu usuario no tiene rol para contar inventario.')


def _almacen(user, almacen_id: int):
    from inventario.conteo_mobile_services import asegurar_acceso_almacen
    try:
        asegurar_acceso_almacen(user, almacen_id)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@router.get('/campanas')
def campanas(user=Depends(get_current_user)):
    _puede(user)
    return [
        {
            'id': c.pk, 'nombre': c.nombre, 'vueltas': c.vueltas,
            'almacenes': [{'id': a.pk, 'nombre': a.nombre, 'codigo': a.codigo} for a in alms],
        }
        for c, alms in sc.campanas_para_usuario(user)
    ]


@router.get('/campanas/{campana_id}/almacenes/{almacen_id}/ubicaciones')
def ubicaciones(campana_id: int, almacen_id: int, q: Optional[str] = Query(None), user=Depends(get_current_user)):
    _puede(user)
    try:
        return sc.buscar_ubicaciones(campana_id, almacen_id, user, q or '')
    except Exception as exc:
        raise _error(exc) from exc


@router.post('/campanas/{campana_id}/almacenes/{almacen_id}/ubicaciones/{ubicacion_id}/tomar')
def tomar(campana_id: int, almacen_id: int, ubicacion_id: int, user=Depends(get_current_user)):
    _puede(user)
    try:
        uv = sc.tomar_ubicacion(campana_id, almacen_id, ubicacion_id, user)
    except Exception as exc:
        raise _error(exc) from exc
    return {'ubicacion_id': uv.ubicacion_id, 'codigo': uv.ubicacion.codigo, 'vuelta': uv.vuelta}


@router.get('/campanas/{campana_id}/almacenes/{almacen_id}/ubicaciones/{ubicacion_id}/vueltas/{vuelta}/lineas')
def lineas(campana_id: int, almacen_id: int, ubicacion_id: int, vuelta: int, user=Depends(get_current_user)):
    _puede(user)
    try:
        return sc.lineas_de_mi_vuelta(campana_id, almacen_id, ubicacion_id, vuelta, user)
    except Exception as exc:
        raise _error(exc) from exc


class CapturaRequest(BaseModel):
    id_cliente: str = Field(..., min_length=8, max_length=64)
    vuelta: int = Field(..., ge=1, le=9)
    cantidad: int = Field(..., gt=0, le=10_000_000)
    producto_id: Optional[int] = None
    clave_cnis: Optional[str] = None
    numero_lote: str = ''
    fecha_caducidad: Optional[date] = None
    fecha_fabricacion: Optional[date] = None
    detalle: str = ''
    codigo_leido: str = ''
    asociar_codigo: bool = False


@router.post('/campanas/{campana_id}/almacenes/{almacen_id}/ubicaciones/{ubicacion_id}/capturas')
def capturar(campana_id: int, almacen_id: int, ubicacion_id: int, body: CapturaRequest,
             user=Depends(get_current_user)):
    _puede(user)
    try:
        r = sc.registrar_captura(
            campana_id=campana_id, almacen_id=almacen_id, ubicacion_id=ubicacion_id, vuelta=body.vuelta,
            usuario=user, cantidad=body.cantidad, id_cliente=body.id_cliente, clave_cnis=body.clave_cnis,
            producto_id=body.producto_id, numero_lote=body.numero_lote, fecha_caducidad=body.fecha_caducidad,
            fecha_fabricacion=body.fecha_fabricacion, detalle=body.detalle, codigo_leido=body.codigo_leido,
            asociar_codigo=body.asociar_codigo,
        )
    except Exception as exc:
        raise _error(exc) from exc
    return {'captura_id': r.captura_id, 'linea_id': r.linea_id, 'total_linea_vuelta': r.total_linea_vuelta,
            'repetida': r.repetida, 'lote_conocido': r.lote_conocido}


@router.delete('/campanas/{campana_id}/almacenes/{almacen_id}/capturas/{captura_id}')
def anular(campana_id: int, almacen_id: int, captura_id: int, user=Depends(get_current_user)):
    _puede(user)
    try:
        total = sc.anular_captura(campana_id=campana_id, almacen_id=almacen_id, captura_id=captura_id, usuario=user)
    except Exception as exc:
        raise _error(exc) from exc
    return {'total_linea_vuelta': total}


@router.post('/campanas/{campana_id}/almacenes/{almacen_id}/ubicaciones/{ubicacion_id}/vueltas/{vuelta}/terminar')
def terminar(campana_id: int, almacen_id: int, ubicacion_id: int, vuelta: int, user=Depends(get_current_user)):
    _puede(user)
    try:
        uv = sc.terminar_vuelta(campana_id=campana_id, almacen_id=almacen_id, ubicacion_id=ubicacion_id,
                                vuelta=vuelta, usuario=user)
    except Exception as exc:
        raise _error(exc) from exc
    return {'ubicacion_id': uv.ubicacion_id, 'vuelta': uv.vuelta, 'terminada': True}


@router.get('/productos')
def productos(q: str = Query(..., min_length=3), user=Depends(get_current_user)):
    _puede(user)
    return sc.buscar_productos(q)


@router.get('/productos/{producto_id}/lotes')
def lotes(producto_id: int, almacen_id: int = Query(...), user=Depends(get_current_user)):
    _puede(user)
    _almacen(user, almacen_id)
    return sc.lotes_conocidos(producto_id, almacen_id)


@router.get('/productos/{producto_id}/lotes/verificar')
def verificar_lote(producto_id: int, numero_lote: str = Query(''), almacen_id: int = Query(...),
                   user=Depends(get_current_user)):
    _puede(user)
    _almacen(user, almacen_id)
    return sc.verificar_lote(producto_id, numero_lote, almacen_id)


@router.get('/codigos/interpretar')
def interpretar(codigo: str = Query(..., min_length=1), almacen_id: int = Query(...), user=Depends(get_current_user)):
    _puede(user)
    _almacen(user, almacen_id)
    r = sc.interpretar_codigo(codigo, almacen_id)
    return {
        'tipo': r.tipo, 'codigo': r.codigo, 'productos': r.productos, 'lotes': r.lotes,
        'fecha_fabricacion': r.fecha_fabricacion.isoformat() if r.fecha_fabricacion else None,
        'fecha_caducidad': r.fecha_caducidad.isoformat() if r.fecha_caducidad else None,
        'mensaje': r.mensaje,
    }
