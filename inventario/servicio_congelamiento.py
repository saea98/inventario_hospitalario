"""
Congelamiento de inventario por almacén.

El candado real es el trigger `trg_bloquear_inventario_congelado` (migración
0114): rechaza cualquier cambio de LoteUbicacion.cantidad en un almacén
congelado, venga de donde venga. Este módulo da las operaciones de alto nivel y
los mensajes para el usuario.
"""
from contextlib import contextmanager
import logging

from django.db import connection, transaction
from django.utils import timezone

logger = logging.getLogger(__name__)

MARCA = 'INVENTARIO_CONGELADO'
ROLES_GESTION = ('Administrador', 'Supervisión')


class InventarioCongelado(Exception):
    """Se intentó mover existencias de un almacén congelado."""


def usuario_puede_gestionar(user) -> bool:
    if not user or not user.is_authenticated:
        return False
    if user.is_superuser or user.has_perm('inventario.gestionar_congelamiento'):
        return True
    return user.groups.filter(name__in=ROLES_GESTION).exists()


def congelamientos_activos():
    from .models import CongelamientoInventario
    return CongelamientoInventario.objects.filter(activo=True).select_related('almacen', 'usuario_inicio')


def hay_congelamiento_activo() -> bool:
    from .models import CongelamientoInventario
    return CongelamientoInventario.objects.filter(activo=True).exists()


def almacen_congelado(almacen_id):
    """Devuelve el congelamiento activo del almacén o None."""
    return congelamientos_activos().filter(almacen_id=almacen_id).first()


def asegurar_no_congelado(almacen_id) -> None:
    """Revisión previa (opcional) para dar el aviso antes de intentar guardar."""
    c = almacen_congelado(almacen_id)
    if c:
        raise InventarioCongelado(mensaje_congelado(c.almacen.nombre))


def mensaje_congelado(nombre_almacen: str) -> str:
    return (
        f'El almacén «{nombre_almacen}» está congelado por conteo físico: no se pueden registrar '
        'entradas, surtidos, ajustes ni cambios de ubicación hasta que un supervisor lo libere. '
        'No se guardó ningún cambio.'
    )


def congelar(almacen, usuario, motivo: str, fin_previsto=None):
    from .models import CongelamientoInventario
    motivo = (motivo or '').strip()
    if not motivo:
        raise ValueError('Indica el motivo del congelamiento.')
    with transaction.atomic():
        if CongelamientoInventario.objects.select_for_update().filter(almacen=almacen, activo=True).exists():
            raise ValueError(f'El almacén «{almacen.nombre}» ya está congelado.')
        c = CongelamientoInventario.objects.create(
            almacen=almacen, usuario_inicio=usuario, motivo=motivo, fin_previsto=fin_previsto,
        )
    logger.warning('Inventario CONGELADO: almacén %s por %s. Motivo: %s', almacen.codigo, usuario, motivo)
    return c


def descongelar(almacen, usuario, motivo: str):
    from .models import CongelamientoInventario
    motivo = (motivo or '').strip()
    if not motivo:
        raise ValueError('Indica el motivo para liberar el almacén.')
    with transaction.atomic():
        c = CongelamientoInventario.objects.select_for_update().filter(almacen=almacen, activo=True).first()
        if not c:
            raise ValueError(f'El almacén «{almacen.nombre}» no está congelado.')
        c.activo = False
        c.fecha_fin = timezone.now()
        c.usuario_fin = usuario
        c.motivo_fin = motivo
        c.save(update_fields=['activo', 'fecha_fin', 'usuario_fin', 'motivo_fin'])
    logger.warning('Inventario LIBERADO: almacén %s por %s. Motivo: %s', almacen.codigo, usuario, motivo)
    return c


@contextmanager
def permitir_movimientos_en_congelamiento():
    """
    Solo para la aplicación del conteo físico: permite mover existencias de un
    almacén congelado dentro de la transacción actual (SET LOCAL).
    """
    with transaction.atomic():
        with connection.cursor() as cur:
            cur.execute("SET LOCAL inventario.permitir_congelado = 'on'")
        try:
            yield
        finally:
            if not connection.needs_rollback:
                with connection.cursor() as cur:
                    cur.execute("SET LOCAL inventario.permitir_congelado = 'off'")


def almacen_en_error(exc) -> str | None:
    """Si `exc` (o su causa) es el rechazo del trigger, devuelve el nombre del almacén."""
    while exc is not None:
        texto = str(exc)
        if MARCA in texto:
            try:
                return texto.split('el almacén ', 1)[1].split(' está congelado', 1)[0]
            except IndexError:
                return ''
        exc = exc.__cause__ or exc.__context__
    return None


def almacen_en_avisos_bd() -> str | None:
    """Revisa los avisos de PostgreSQL de la conexión actual (el trigger deja uno antes de fallar)."""
    raw = getattr(connection, 'connection', None)
    for aviso in reversed(getattr(raw, 'notices', None) or []):
        if MARCA + '|' in aviso:
            return aviso.split(MARCA + '|', 1)[1].strip()
    return None


def limpiar_avisos_bd() -> None:
    raw = getattr(connection, 'connection', None)
    avisos = getattr(raw, 'notices', None)
    if avisos is not None:
        del avisos[:]
