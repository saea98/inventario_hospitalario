"""
Monitor ligero de señales de ataque/intrusión → Telegram.

Revisa contadores de la ventana actual (logins fallidos, probes HTTP,
fallos de API key, errores recientes de BD) y envía alerta si se cruzan
umbrales. Pensado para cron cada 5 minutos vía docker exec.

  */5 * * * * /ruta/al/repo/scripts/cron_monitorear_seguridad.sh

Variables .env: TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID_ALERTAS
Opcionales: SEC_THRESH_LOGIN_FAIL, SEC_THRESH_PROBE, SEC_THRESH_API_FAIL,
SEC_THRESH_DB_ERROR, SEC_ALERT_COOLDOWN (segundos entre alertas del mismo tipo).
"""
from datetime import timedelta
from socket import gethostname

from django.core.management.base import BaseCommand
from django.db import connection
from django.utils import timezone


class Command(BaseCommand):
    help = 'Evalúa señales de seguridad y alerta por Telegram si hay umbrales cruzados.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='Mostrar resumen sin enviar Telegram ni aplicar cooldown',
        )
        parser.add_argument(
            '--no-reset',
            action='store_true',
            help='No reiniciar contadores (solo lectura; útil para depurar)',
        )
        parser.add_argument(
            '--force',
            action='store_true',
            help='Ignorar cooldown anti-spam',
        )

    def handle(self, *args, **options):
        from inventario.security_monitor_utils import (
            build_telegram_message,
            cooldown_allows,
            peek_counters,
            send_telegram,
            snapshot_and_reset,
            summarize,
        )

        dry_run = options['dry_run']
        no_reset = options['no_reset']
        force = options['force']

        # Errores recientes de BD en LogSistema (últimos 5 min)
        self._ingest_db_errors()

        if no_reset:
            data = peek_counters()
        else:
            data = snapshot_and_reset()

        summary = summarize(data)
        host = gethostname()

        self.stdout.write(f'Host: {host}')
        for kind in ('login_fail', 'probe', 'api_fail', 'db_error'):
            info = summary[kind]
            flag = 'ALERTA' if info['triggered'] else 'ok'
            self.stdout.write(
                f"  [{flag}] {kind}: {info['total']} (umbral {info['threshold']})"
            )

        mensaje = build_telegram_message(summary, hostname=host)
        if not mensaje:
            self.stdout.write(self.style.SUCCESS('Sin umbrales cruzados.'))
            return

        alert_key = 'security:' + '+'.join(
            k
            for k in ('login_fail', 'probe', 'api_fail', 'db_error')
            if summary[k]['triggered']
        )

        if dry_run:
            self.stdout.write(self.style.WARNING('Dry-run; no se envía Telegram:'))
            self.stdout.write(mensaje)
            return

        if not force and not cooldown_allows(alert_key):
            self.stdout.write(
                self.style.WARNING(
                    f'Alerta en cooldown ({alert_key}); no se reenvía.'
                )
            )
            return

        ok, detail = send_telegram(mensaje)
        if ok:
            self.stdout.write(self.style.SUCCESS('Alerta Telegram enviada.'))
        else:
            self.stdout.write(self.style.ERROR(f'Telegram falló: {detail}'))

    def _ingest_db_errors(self):
        """Cuenta LogSistema BASE_DATOS/ERROR recientes y prueba conectividad."""
        from inventario.security_monitor_utils import record_event

        try:
            connection.ensure_connection()
        except Exception as e:
            record_event('db_error', ip='local', detail=f'conexion: {e}'[:180])
            return

        try:
            from inventario.models import LogSistema

            desde = timezone.now() - timedelta(minutes=5)
            qs = LogSistema.objects.filter(
                fecha_creacion__gte=desde,
                tipo='BASE_DATOS',
                nivel__in=['ERROR', 'CRITICAL'],
            )
            # Solo contabilizar hasta 20 para no inflar
            for log in qs.order_by('-fecha_creacion')[:20]:
                record_event(
                    'db_error',
                    ip=str(log.ip_cliente or 'local'),
                    detail=(log.titulo or '')[:180],
                )
        except Exception:
            pass
