#!/usr/bin/env python3
"""
Rollback del ajuste a cero de LoteUbicacion (script ajuste_lotes_cero_desde_excel.py).

Restaura:
  - inventario_loteubicacion.cantidad (y reservada si venía en snapshot)
  - inventario_lote.cantidad_disponible
Anula movimientos creados por el run (documento_referencia AJUSTE_EXCEL_CERO:<run_id>).

Uso:
  PGPASSWORD=... python scripts/rollback_ajuste_lotes_cero.py \
    --backup ~/Downloads/backups_ajuste_lotes_cero/backup_ajuste_cero_YYYYMMDD_HHMMSS.json
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path

import psycopg2
from psycopg2.extras import RealDictCursor


def pg_connect():
    return psycopg2.connect(
        host=os.environ.get('PGHOST', '34.51.109.90'),
        port=os.environ.get('PGPORT', '5432'),
        dbname=os.environ.get('PGDATABASE', 'inventario_bd'),
        user=os.environ.get('PGUSER', 'postgres'),
        password=os.environ.get('PGPASSWORD', ''),
        connect_timeout=30,
    )


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--backup', type=Path, required=True)
    ap.add_argument(
        '--dry-run',
        action='store_true',
        help='Solo muestra qué restauraría',
    )
    args = ap.parse_args()

    if not args.backup.exists():
        print('No existe backup:', args.backup)
        sys.exit(1)
    if not os.environ.get('PGPASSWORD'):
        print('Define PGPASSWORD')
        sys.exit(1)

    data = json.loads(args.backup.read_text(encoding='utf-8'))
    run_id = data['run_id']
    snap = data['snapshot_antes']
    lus = snap['lote_ubicaciones']
    lotes = snap['lotes']
    doc_ref = f'AJUSTE_EXCEL_CERO:{run_id}'

    print(f'Rollback run_id={run_id}')
    print(f'  LoteUbicacion a restaurar: {len(lus)}')
    print(f'  Lotes a restaurar cantidad_disponible: {len(lotes)}')
    print(f'  Movimientos a anular (doc={doc_ref})')

    if args.dry_run:
        print('DRY-RUN: no se escribió nada.')
        return

    conn = pg_connect()
    try:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        # usuario para anulación
        cur.execute(
            """
            SELECT id FROM inventario_user
            WHERE is_superuser = true OR is_staff = true
            ORDER BY is_superuser DESC, id ASC LIMIT 1
            """
        )
        user_id = int(cur.fetchone()['id'])

        restored_lu = 0
        for lu in lus:
            cur.execute(
                """
                UPDATE inventario_loteubicacion
                SET cantidad = %s,
                    cantidad_reservada = %s,
                    fecha_actualizacion = NOW()
                WHERE id = %s
                """,
                (
                    int(lu['cantidad']),
                    int(lu.get('cantidad_reservada') or 0),
                    int(lu['id']),
                ),
            )
            restored_lu += cur.rowcount

        restored_lote = 0
        for lo in lotes:
            cur.execute(
                """
                UPDATE inventario_lote
                SET cantidad_disponible = %s,
                    fecha_actualizacion = NOW()
                WHERE id = %s
                """,
                (int(lo['cantidad_disponible']), int(lo['id'])),
            )
            restored_lote += cur.rowcount

        cur.execute(
            """
            UPDATE inventario_movimientoinventario
            SET anulado = true,
                fecha_anulacion = NOW(),
                usuario_anulacion_id = %s
            WHERE documento_referencia = %s
              AND COALESCE(anulado, false) = false
            """,
            (user_id, doc_ref),
        )
        anulados = cur.rowcount

        conn.commit()
        print(
            f'OK rollback: LU={restored_lu}, lotes={restored_lote}, '
            f'movimientos anulados={anulados} @ {datetime.now().isoformat()}'
        )
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


if __name__ == '__main__':
    main()
