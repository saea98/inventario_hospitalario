"""
Contadores ligeros de señales de seguridad (sin escanear red ni saturar BD).

Estado en JSON bajo /tmp (o SECURITY_MONITOR_STATE_DIR). Varios workers de
Gunicorn pueden incrementar con flock. El comando monitorear_seguridad lee,
alerta por Telegram y reinicia la ventana.
"""
from __future__ import annotations

import fcntl
import json
import os
import time
from pathlib import Path
from typing import Any

DEFAULT_STATE_DIR = os.environ.get(
    'SECURITY_MONITOR_STATE_DIR', '/tmp/inventario_security'
)

# Umbrales por ventana (override con env)
THRESHOLDS = {
    'login_fail': int(os.environ.get('SEC_THRESH_LOGIN_FAIL', '5')),
    'probe': int(os.environ.get('SEC_THRESH_PROBE', '15')),
    'api_fail': int(os.environ.get('SEC_THRESH_API_FAIL', '8')),
    'db_error': int(os.environ.get('SEC_THRESH_DB_ERROR', '3')),
}

COOLDOWN_SECONDS = int(os.environ.get('SEC_ALERT_COOLDOWN', '900'))  # 15 min

PROBE_PATH_MARKERS = (
    '/wp-',
    '/wordpress',
    '/xmlrpc',
    'wp-login',
    '/.env',
    '/.git',
    '/phpmyadmin',
    '/administrator',
    '/actuator',
    '/vendor/phpunit',
    '/cgi-bin',
    '/shell',
    '/.aws',
    '/config.json',
    '/debug/default',
)


def _state_dir() -> Path:
    path = Path(DEFAULT_STATE_DIR)
    path.mkdir(parents=True, exist_ok=True)
    return path


def _counters_path() -> Path:
    return _state_dir() / 'counters.json'


def _cooldown_path() -> Path:
    return _state_dir() / 'cooldowns.json'


def _empty_counters(now: float | None = None) -> dict[str, Any]:
    return {
        'window_start': now if now is not None else time.time(),
        'login_fail': {},
        'probe': {},
        'api_fail': {},
        'db_error': {},
        'details': [],
    }


def _lock_rw(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.write_text('{}', encoding='utf-8')
    fh = open(path, 'r+', encoding='utf-8')
    fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
    return fh


def _read_json(fh) -> dict:
    fh.seek(0)
    raw = fh.read().strip()
    if not raw:
        return {}
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except json.JSONDecodeError:
        return {}


def _write_json(fh, data: dict) -> None:
    fh.seek(0)
    fh.truncate()
    json.dump(data, fh, ensure_ascii=False)
    fh.flush()
    os.fsync(fh.fileno())


def record_event(
    kind: str,
    ip: str | None = None,
    detail: str = '',
    max_details: int = 30,
) -> None:
    """Incrementa contador de tipo kind (login_fail|probe|api_fail|db_error)."""
    if kind not in ('login_fail', 'probe', 'api_fail', 'db_error'):
        return
    ip_key = (ip or 'unknown').strip() or 'unknown'
    path = _counters_path()
    try:
        with _lock_rw(path) as fh:
            data = _read_json(fh)
            if not data.get('window_start'):
                data = _empty_counters()
            bucket = data.setdefault(kind, {})
            bucket[ip_key] = int(bucket.get(ip_key, 0)) + 1
            details = data.setdefault('details', [])
            if len(details) < max_details:
                details.append(
                    {
                        't': int(time.time()),
                        'kind': kind,
                        'ip': ip_key,
                        'detail': (detail or '')[:200],
                    }
                )
            _write_json(fh, data)
    except OSError:
        # Nunca tumbar la petición por el monitor
        pass


def path_looks_like_probe(path: str) -> bool:
    lower = (path or '').lower()
    return any(marker in lower for marker in PROBE_PATH_MARKERS)


def peek_counters() -> dict[str, Any]:
    """Lee contadores sin reiniciar."""
    path = _counters_path()
    try:
        with _lock_rw(path) as fh:
            data = _read_json(fh)
            if not data.get('window_start'):
                return _empty_counters()
            return data
    except OSError:
        return _empty_counters()


def snapshot_and_reset() -> dict[str, Any]:
    """Lee contadores actuales y reinicia la ventana. Thread/process-safe."""
    path = _counters_path()
    try:
        with _lock_rw(path) as fh:
            data = _read_json(fh)
            if not data.get('window_start'):
                data = _empty_counters()
            _write_json(fh, _empty_counters())
            return data
    except OSError:
        return _empty_counters()


def summarize(data: dict[str, Any]) -> dict[str, Any]:
    """Totales y top IPs por categoría."""
    summary = {}
    for kind in ('login_fail', 'probe', 'api_fail', 'db_error'):
        bucket = data.get(kind) or {}
        total = sum(int(v) for v in bucket.values())
        top = sorted(bucket.items(), key=lambda x: int(x[1]), reverse=True)[:5]
        summary[kind] = {
            'total': total,
            'top_ips': top,
            'threshold': THRESHOLDS[kind],
            'triggered': total >= THRESHOLDS[kind],
        }
    summary['window_start'] = data.get('window_start')
    summary['details'] = data.get('details') or []
    return summary


def cooldown_allows(alert_key: str, now: float | None = None) -> bool:
    now = now if now is not None else time.time()
    path = _cooldown_path()
    try:
        with _lock_rw(path) as fh:
            data = _read_json(fh)
            last = float(data.get(alert_key, 0) or 0)
            if now - last < COOLDOWN_SECONDS:
                return False
            data[alert_key] = now
            # Limpiar cooldowns viejos
            cutoff = now - COOLDOWN_SECONDS * 4
            data = {k: v for k, v in data.items() if float(v) >= cutoff}
            data[alert_key] = now
            _write_json(fh, data)
            return True
    except OSError:
        return True


def build_telegram_message(summary: dict[str, Any], hostname: str = '') -> str | None:
    """Devuelve texto HTML si hay umbrales cruzados; None si no hay alerta."""
    triggered = [
        k
        for k in ('login_fail', 'probe', 'api_fail', 'db_error')
        if summary.get(k, {}).get('triggered')
    ]
    if not triggered:
        return None

    labels = {
        'login_fail': 'Logins fallidos (app)',
        'probe': 'Rutas de sondeo / bots',
        'api_fail': 'API key inválida',
        'db_error': 'Errores de base de datos',
    }
    host = hostname or os.environ.get('HOSTNAME', 'servidor')
    lines = [
        '🛡 <b>Alerta de seguridad — Inventario</b>',
        f'Host: <code>{host}</code>',
        '',
    ]
    for kind in triggered:
        info = summary[kind]
        lines.append(
            f"• <b>{labels[kind]}</b>: {info['total']} "
            f"(umbral {info['threshold']})"
        )
        for ip, count in info.get('top_ips') or []:
            lines.append(f'  — <code>{ip}</code>: {count}')
    details = summary.get('details') or []
    if details:
        lines.append('')
        lines.append('<b>Muestras recientes:</b>')
        for d in details[-8:]:
            lines.append(
                f"• [{d.get('kind')}] <code>{d.get('ip')}</code> "
                f"{(d.get('detail') or '')[:80]}"
            )
    lines.append('')
    lines.append(
        '<i>Monitor ligero (ventana actual). No bloquea IPs; revisar logs si persiste.</i>'
    )
    return '\n'.join(lines)


def send_telegram(mensaje: str) -> tuple[bool, str]:
    """Envía a TELEGRAM_CHAT_ID_ALERTAS (o TELEGRAM_CHAT_ID)."""
    try:
        from decouple import config
        import requests
    except ImportError as e:
        return False, f'dependencia faltante: {e}'

    token = config('TELEGRAM_BOT_TOKEN', default='').strip()
    chat = (
        config('TELEGRAM_CHAT_ID_ALERTAS', default='').strip()
        or config('TELEGRAM_CHAT_ID', default='').strip()
    )
    if not token or not chat:
        return False, 'Telegram no configurado (TOKEN / CHAT_ID_ALERTAS)'

    url = f'https://api.telegram.org/bot{token}/sendMessage'
    try:
        r = requests.post(
            url,
            json={
                'chat_id': chat,
                'text': mensaje,
                'parse_mode': 'HTML',
                'disable_web_page_preview': True,
            },
            timeout=12,
        )
        if r.status_code == 200:
            return True, 'ok'
        return False, f'{r.status_code}: {r.text[:300]}'
    except Exception as e:
        return False, str(e)
