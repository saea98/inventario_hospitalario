#!/usr/bin/env bash
# Carga un respaldo de producción en el Postgres local y deja listas las dos bases.
#
#   comparativo/restaurar.sh <archivo_respaldo>
#
# Formatos aceptados:
#   *.dump / *.backup   formato custom de pg_dump (-Fc)   → pg_restore
#   *.sql               SQL plano                          → psql
#   *.sql.gz            SQL plano comprimido               → gunzip | psql
#
# Qué hace:
#   1. Detiene web_base y web_rama (liberan conexiones).
#   2. Recrea inventario_respaldo y carga ahí el archivo (sin dueños ni permisos).
#   3. Apaga notificaciones guardadas en la base (Telegram / correo).
#   4. Crea inventario_base e inventario_rama como copias exactas (reiniciar.sh).

source "$(dirname "$0")/comun.sh"
requiere_env

archivo="${1:?Uso: restaurar.sh <archivo_respaldo>}"
[ -f "$archivo" ] || { echo "✗ No existe el archivo: $archivo" >&2; exit 1; }

esperar_db
compose stop web_base web_rama >/dev/null 2>&1 || true

echo "• Recreando inventario_respaldo"
psql_db postgres -q <<'SQL'
DROP DATABASE IF EXISTS inventario_base WITH (FORCE);
DROP DATABASE IF EXISTS inventario_rama WITH (FORCE);
DROP DATABASE IF EXISTS inventario_respaldo WITH (FORCE);
CREATE DATABASE inventario_respaldo;
SQL

echo "• Cargando $(basename "$archivo") ($(du -h "$archivo" | cut -f1)); puede tardar"
set +e
if [ "$(head -c 5 "$archivo")" = "PGDMP" ]; then
    compose exec -T db pg_restore -U postgres -d inventario_respaldo --no-owner --no-acl < "$archivo" 2> "$COMP_DIR/salidas/restauracion_errores.log"
    rc=$?
elif [[ "$archivo" == *.gz ]]; then
    gunzip -c "$archivo" | compose exec -T db psql -U postgres -d inventario_respaldo -q > /dev/null 2> "$COMP_DIR/salidas/restauracion_errores.log"
    rc=$?
else
    compose exec -T db psql -U postgres -d inventario_respaldo -q < "$archivo" > /dev/null 2> "$COMP_DIR/salidas/restauracion_errores.log"
    rc=$?
fi
set -e

errores=$(grep -c "ERROR" "$COMP_DIR/salidas/restauracion_errores.log" || true)
if [ "$rc" -ne 0 ] || [ "$errores" -gt 0 ]; then
    echo "⚠️  La carga terminó con $errores error(es) (código $rc). Detalle: comparativo/salidas/restauracion_errores.log"
    echo "   Los errores de roles/permisos (role \"...\" does not exist) son normales y se pueden ignorar."
fi

tablas=$(psql_db inventario_respaldo -tAc "SELECT count(*) FROM information_schema.tables WHERE table_schema='public'")
lotes=$(psql_db inventario_respaldo -tAc "SELECT count(*) FROM inventario_lote" 2>/dev/null || echo "?")
echo "✓ Respaldo cargado: $tablas tablas, $lotes lotes"

echo "• Apagando notificaciones guardadas en la base"
psql_db inventario_respaldo -q <<'SQL'
DO $$
BEGIN
    IF to_regclass('public.inventario_configuracionnotificaciones') IS NOT NULL THEN
        UPDATE inventario_configuracionnotificaciones
           SET telegram_habilitado = FALSE,
               telegram_token      = '',
               telegram_chat_id    = '',
               email_habilitado    = FALSE;
    END IF;
END $$;
SQL

"$COMP_DIR/reiniciar.sh"
