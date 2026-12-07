# Funciones compartidas por los scripts del ambiente comparativo.
# Se carga con: source "$(dirname "$0")/comun.sh"

set -euo pipefail

COMP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "$COMP_DIR/.." && pwd)"
ENV_FILE="$COMP_DIR/.env"

compose() {
    docker compose -f "$COMP_DIR/docker-compose.yml" --env-file "$ENV_FILE" "$@"
}

psql_db() {
    # psql_db <base_de_datos> [args...]
    local db="$1"; shift
    compose exec -T db psql -U postgres -d "$db" -v ON_ERROR_STOP=1 "$@"
}

requiere_env() {
    if [ ! -f "$ENV_FILE" ]; then
        echo "✗ No existe $ENV_FILE. Ejecuta primero: comparativo/worktrees.sh crear <ref_base> <rama>" >&2
        exit 1
    fi
}

esperar_db() {
    compose up -d db >/dev/null
    for _ in $(seq 1 40); do
        if compose exec -T db pg_isready -U postgres >/dev/null 2>&1; then
            return 0
        fi
        sleep 1
    done
    echo "✗ Postgres local no respondió" >&2
    exit 1
}

mkdir -p "$COMP_DIR/salidas"
