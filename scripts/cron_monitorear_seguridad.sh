#!/bin/sh
# Monitor ligero de seguridad → Telegram (mismo patrón que caducos).
#
# Crontab en el HOST (el que tiene Docker), cada 5 minutos:
#   */5 * * * * /ruta/al/repo/scripts/cron_monitorear_seguridad.sh
#
# Variables opcionales:
#   RUN_INSIDE_DOCKER=0     — no usar docker; usar PROJECT_ROOT + PYTHON en el host
#   CONTAINER_NAME          — default: inventario_dev
#   CONTAINER_WORKDIR       — default: /app
#   DOCKER                  — default: docker
#   LOG                     — default: $HOME/logs/inventario_security_monitor.log
#   PROJECT_ROOT / PYTHON   — solo si RUN_INSIDE_DOCKER=0
#
# Compatible con /bin/sh. Requiere TELEGRAM_BOT_TOKEN y TELEGRAM_CHAT_ID_ALERTAS
# en el .env del contenedor.

set -eu

if [ -z "${LOG:-}" ]; then
  LOG="${HOME:-/tmp}/logs/inventario_security_monitor.log"
  if ! mkdir -p "$(dirname "$LOG")" 2>/dev/null; then
    LOG="/tmp/inventario_security_monitor.log"
  fi
fi

RUN_INSIDE_DOCKER="${RUN_INSIDE_DOCKER:-1}"
CONTAINER_NAME="${CONTAINER_NAME:-inventario_dev}"
CONTAINER_WORKDIR="${CONTAINER_WORKDIR:-/app}"
DOCKER="${DOCKER:-docker}"

PROJECT_ROOT="${PROJECT_ROOT:-/var/www/inventario_hospitalario}"
PYTHON="${PYTHON:-python3}"

exec >>"$LOG" 2>&1
echo "===== $(date '+%Y-%m-%dT%H:%M:%S') monitorear_seguridad ====="

if [ "$RUN_INSIDE_DOCKER" = "1" ]; then
  if ! "$DOCKER" inspect -f '{{.State.Running}}' "$CONTAINER_NAME" 2>/dev/null | grep -q true; then
    echo "ERROR: contenedor $CONTAINER_NAME no está en ejecución."
    exit 1
  fi
  "$DOCKER" exec "$CONTAINER_NAME" sh -c "cd ${CONTAINER_WORKDIR} && python manage.py monitorear_seguridad"
else
  cd "$PROJECT_ROOT"
  "$PYTHON" manage.py monitorear_seguridad
fi

echo "===== fin ====="
