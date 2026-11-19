"""Señales Django para registrar intentos de autenticación fallidos."""
import logging

from django.contrib.auth.signals import user_login_failed
from django.dispatch import receiver

logger = logging.getLogger(__name__)


@receiver(user_login_failed)
def on_user_login_failed(sender, credentials, request=None, **kwargs):
    username = ''
    if isinstance(credentials, dict):
        username = (
            credentials.get('username')
            or credentials.get('email')
            or ''
        )
    ip = None
    if request is not None:
        xff = request.META.get('HTTP_X_FORWARDED_FOR')
        if xff:
            ip = xff.split(',')[0].strip()
        else:
            ip = request.META.get('REMOTE_ADDR')

    try:
        from inventario.security_monitor_utils import record_event

        record_event(
            'login_fail',
            ip=ip,
            detail=f'usuario={username or "?"}',
        )
    except Exception:
        logger.debug('No se pudo registrar login_fail en monitor', exc_info=True)

    try:
        from inventario.models import LogSistema

        LogSistema.crear_log(
            nivel='WARNING',
            tipo='AUTENTICACION',
            titulo='Intento de login fallido',
            mensaje=f'Credenciales inválidas para usuario: {username or "(vacío)"}',
            url=getattr(request, 'path', None) if request else None,
            ip_cliente=ip,
            user_agent=(
                request.META.get('HTTP_USER_AGENT', '')[:500] if request else ''
            ),
            detalles={'username': username},
        )
    except Exception:
        logger.debug('No se pudo escribir LogSistema login_fail', exc_info=True)
