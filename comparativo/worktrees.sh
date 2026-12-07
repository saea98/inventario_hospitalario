#!/usr/bin/env bash
# Crea o quita las dos copias de trabajo (git worktree) del ambiente comparativo.
#
#   comparativo/worktrees.sh crear <ref_base> <rama>
#       <ref_base>  commit/rama/tag de referencia (lo que está en producción), p. ej. origin/main
#       <rama>      rama con el cambio. Si no existe, se crea a partir de <ref_base>.
#
#   comparativo/worktrees.sh quitar
#       Quita ambas copias de trabajo. No borra la rama ni sus commits.
#
# Las copias quedan fuera del repo, en ../inventario_comparativo/{base,rama}
# (WT_DIR permite cambiar la ubicación).

source "$(dirname "$0")/comun.sh"

WT_DIR="${WT_DIR:-$(cd "$REPO_DIR/.." && pwd)/inventario_comparativo}"
BASE_DIR="$WT_DIR/base"
RAMA_DIR="$WT_DIR/rama"

accion="${1:-}"

case "$accion" in
crear)
    ref_base="${2:?Uso: worktrees.sh crear <ref_base> <rama>}"
    rama="${3:?Uso: worktrees.sh crear <ref_base> <rama>}"

    git -C "$REPO_DIR" fetch --quiet origin 2>/dev/null || echo "⚠️  No se pudo hacer fetch; se usan las referencias locales."
    git -C "$REPO_DIR" rev-parse --verify --quiet "$ref_base^{commit}" >/dev/null \
        || { echo "✗ No existe la referencia base: $ref_base" >&2; exit 1; }

    mkdir -p "$WT_DIR"

    if [ -d "$BASE_DIR" ]; then
        echo "• base ya existe; se mueve a $ref_base"
        git -C "$BASE_DIR" checkout --quiet --detach "$ref_base"
    else
        git -C "$REPO_DIR" worktree add --quiet --detach "$BASE_DIR" "$ref_base"
    fi

    if [ -d "$RAMA_DIR" ]; then
        echo "• rama ya existe en $RAMA_DIR (rama actual: $(git -C "$RAMA_DIR" branch --show-current))"
    elif git -C "$REPO_DIR" show-ref --verify --quiet "refs/heads/$rama"; then
        git -C "$REPO_DIR" worktree add --quiet "$RAMA_DIR" "$rama"
    else
        git -C "$REPO_DIR" worktree add --quiet -b "$rama" "$RAMA_DIR" "$ref_base"
    fi

    cat > "$ENV_FILE" <<EOF
BASE_DIR=$BASE_DIR
RAMA_DIR=$RAMA_DIR
EOF
    echo "✓ base: $BASE_DIR  ($(git -C "$BASE_DIR" log -1 --format='%h %s'))"
    echo "✓ rama: $RAMA_DIR  ($(git -C "$RAMA_DIR" branch --show-current))"
    echo "✓ escrito $ENV_FILE"
    ;;
quitar)
    for d in "$BASE_DIR" "$RAMA_DIR"; do
        if [ -d "$d" ]; then
            git -C "$REPO_DIR" worktree remove "$d" && echo "✓ quitado $d"
        fi
    done
    rm -f "$ENV_FILE"
    ;;
*)
    sed -n '2,13p' "$0"
    exit 1
    ;;
esac
