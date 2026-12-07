#!/usr/bin/env bash
# Regresa inventario_base e inventario_rama al estado exacto del respaldo (segundos).
# Úsalo antes de cada corrida de pruebas para que ambos lados partan de lo mismo.
#
#   comparativo/reiniciar.sh            reinicia bases y levanta web_base y web_rama
#   comparativo/reiniciar.sh --sin-web  solo reinicia las bases

source "$(dirname "$0")/comun.sh"
requiere_env
esperar_db

existe=$(psql_db postgres -tAc "SELECT 1 FROM pg_database WHERE datname='inventario_respaldo'")
[ "$existe" = "1" ] || { echo "✗ No hay respaldo cargado. Ejecuta: comparativo/restaurar.sh <archivo>" >&2; exit 1; }

compose stop web_base web_rama >/dev/null 2>&1 || true

echo "• Copiando inventario_respaldo → inventario_base, inventario_rama"
psql_db postgres -q <<'SQL'
DROP DATABASE IF EXISTS inventario_base WITH (FORCE);
DROP DATABASE IF EXISTS inventario_rama WITH (FORCE);
CREATE DATABASE inventario_base TEMPLATE inventario_respaldo;
CREATE DATABASE inventario_rama TEMPLATE inventario_respaldo;
SQL
echo "✓ Bases listas"

if [ "${1:-}" != "--sin-web" ]; then
    echo "• Levantando web_base (:8701) y web_rama (:8702); cada uno aplica sus migraciones al arrancar"
    compose up -d --build web_base web_rama
    echo "  Ver arranque: docker compose -f comparativo/docker-compose.yml --env-file comparativo/.env logs -f web_base web_rama"
fi
