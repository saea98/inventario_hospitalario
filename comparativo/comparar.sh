#!/usr/bin/env bash
# Toma un snapshot de las tablas críticas en inventario_base e inventario_rama y los compara.
#
#   comparativo/comparar.sh <etiqueta> [opciones de comparar.py]
#
#   <etiqueta>   nombre de la corrida, p. ej. "surtido_pedido_123". Resultados en
#                comparativo/salidas/<etiqueta>/{base,rama,diferencias}
#
# Opciones (se pasan a comparar.py):
#   --ignorar tabla:columna   excluye una columna de la comparación (repetible),
#                             p. ej. --ignorar 04_movimientoinventario:motivo
#   --muestra N               filas de ejemplo por tabla en pantalla (default 5)
#
# Código de salida: 0 = idénticos, 1 = hay diferencias.

source "$(dirname "$0")/comun.sh"
requiere_env

etiqueta="${1:?Uso: comparar.sh <etiqueta> [--ignorar tabla:columna ...]}"
shift
salida="$COMP_DIR/salidas/$etiqueta"
rm -rf "$salida"
esperar_db

for lado in base rama; do
    mkdir -p "$salida/$lado"
    for sql in "$COMP_DIR"/consultas/*.sql; do
        nombre="$(basename "$sql" .sql)"
        consulta="$(grep -v '^[[:space:]]*--' "$sql")"
        psql_db "inventario_$lado" -q -c "COPY ($consulta) TO STDOUT WITH CSV HEADER" > "$salida/$lado/$nombre.csv"
    done
    echo "✓ snapshot $lado → salidas/$etiqueta/$lado"
done

python3 "$COMP_DIR/comparar.py" "$salida" "$@"
