#!/usr/bin/env python3
"""
Repara lotes donde el número de orden de suministro quedó en ``partida`` (P.P.)
y ``orden_suministro_id`` está vacío.

  1) Busca/crea OrdenSuministro con numero_orden = partida
  2) Enlaza lote.orden_suministro_id
  3) Limpia lote.partida

Uso:
  PGPASSWORD=... python scripts/reparar_partida_como_orden_suministro.py
  PGPASSWORD=... python scripts/reparar_partida_como_orden_suministro.py --aplicar
  PGPASSWORD=... python scripts/reparar_partida_como_orden_suministro.py \\
      --rollback ~/Downloads/backups_reparar_partida_orden/backup_....json --aplicar
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import date, datetime
from pathlib import Path

import psycopg2
from psycopg2.extras import RealDictCursor, execute_batch, execute_values

BACKUP_DIR = Path.home() / 'Downloads' / 'backups_reparar_partida_orden'
PARTIDA_COMO_ORDEN_SQL = r"partida ~* '^(IMB|IMBB|CEN)[-_]'"


def pg_connect():
    if not os.environ.get('PGPASSWORD'):
        raise SystemExit('Define PGPASSWORD')
    return psycopg2.connect(
        host=os.environ.get('PGHOST', '34.51.109.90'),
        port=os.environ.get('PGPORT', '5432'),
        dbname=os.environ.get('PGDATABASE', 'inventario_bd'),
        user=os.environ.get('PGUSER', 'postgres'),
        password=os.environ['PGPASSWORD'],
        connect_timeout=30,
    )


def fetch_candidatos(cur):
    cur.execute(
        f"""
        SELECT l.id AS lote_id, l.numero_lote, l.partida, l.orden_suministro_id,
               l.cantidad_disponible, l.fecha_recepcion, l.proveedor, l.rfc_proveedor,
               p.clave_cnis
        FROM inventario_lote l
        JOIN inventario_producto p ON p.id = l.producto_id
        WHERE l.orden_suministro_id IS NULL
          AND l.partida IS NOT NULL AND BTRIM(l.partida) <> ''
          AND {PARTIDA_COMO_ORDEN_SQL}
        ORDER BY l.id
        """
    )
    return [dict(r) for r in cur.fetchall()]


def aplicar_batch(cur, cands):
    nums = sorted({(c['partida'] or '').strip() for c in cands if (c['partida'] or '').strip()})
    exist = {}
    for i in range(0, len(nums), 500):
        chunk = nums[i : i + 500]
        cur.execute(
            'SELECT id, numero_orden FROM inventario_ordensuministro WHERE numero_orden = ANY(%s)',
            (chunk,),
        )
        for r in cur.fetchall():
            exist[r['numero_orden']] = int(r['id'])

    meta = {}
    for c in cands:
        n = (c['partida'] or '').strip()
        meta.setdefault(n, c)

    cur.execute('SELECT id, rfc FROM inventario_proveedor WHERE rfc IS NOT NULL')
    prov_by_rfc = {(r['rfc'] or '').strip(): int(r['id']) for r in cur.fetchall()}

    missing = [n for n in nums if n not in exist]
    for i in range(0, len(missing), 200):
        chunk = missing[i : i + 200]
        rows = []
        for n in chunk:
            m = meta.get(n) or {}
            rfc = (m.get('rfc_proveedor') or '').strip()[:20]
            proveedor_id = prov_by_rfc.get(rfc) if rfc else None
            fecha = m.get('fecha_recepcion') or date.today()
            if hasattr(fecha, 'date'):
                fecha = fecha.date()
            rows.append(
                (
                    n[:200],
                    proveedor_id,
                    'N/A',
                    fecha,
                    'Creada por reparación: partida tenía el número de orden de suministro.',
                )
            )
        execute_values(
            cur,
            """
            INSERT INTO inventario_ordensuministro
              (numero_orden, proveedor_id, fuente_financiamiento_id, partida_presupuestal,
               fecha_orden, fecha_entrega_programada, observaciones, activo,
               fecha_creacion, fecha_actualizacion)
            VALUES %s
            ON CONFLICT (numero_orden) DO NOTHING
            """,
            rows,
            template='(%s, %s, NULL, %s, %s, NULL, %s, true, NOW(), NOW())',
            page_size=200,
        )

    for i in range(0, len(nums), 500):
        chunk = nums[i : i + 500]
        cur.execute(
            'SELECT id, numero_orden FROM inventario_ordensuministro WHERE numero_orden = ANY(%s)',
            (chunk,),
        )
        for r in cur.fetchall():
            exist[r['numero_orden']] = int(r['id'])

    updates = []
    for c in cands:
        n = (c['partida'] or '').strip()
        oid = exist.get(n)
        if oid:
            updates.append((oid, c['lote_id']))
    execute_batch(
        cur,
        """
        UPDATE inventario_lote
        SET orden_suministro_id = %s, partida = NULL, fecha_actualizacion = NOW()
        WHERE id = %s
        """,
        updates,
        page_size=500,
    )
    return len(updates), len(missing)


def rollback(cur, backup):
    n = 0
    for row in backup.get('snapshot_lotes', []):
        cur.execute(
            """
            UPDATE inventario_lote
            SET orden_suministro_id = %s, partida = %s, fecha_actualizacion = NOW()
            WHERE id = %s
            """,
            (row.get('orden_suministro_id'), row.get('partida'), row['lote_id']),
        )
        n += cur.rowcount
    return n


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--aplicar', action='store_true')
    ap.add_argument('--rollback', type=Path, default=None)
    ap.add_argument('--backup-dir', type=Path, default=BACKUP_DIR)
    args = ap.parse_args()

    conn = pg_connect()
    try:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        if args.rollback:
            data = json.loads(args.rollback.read_text(encoding='utf-8'))
            if not args.aplicar:
                print('DRY-RUN rollback', len(data.get('snapshot_lotes', [])))
                return
            n = rollback(cur, data)
            conn.commit()
            print(f'Rollback OK: {n} lotes')
            return

        cands = fetch_candidatos(cur)
        print(f'Candidatos: {len(cands)}')
        if not args.aplicar:
            out = Path.home() / 'Downloads' / 'DRYRUN_reparar_partida_orden.json'
            out.write_text(
                json.dumps(
                    {'generated_at': datetime.now().isoformat(), 'total': len(cands),
                     'sample': cands[:50]},
                    ensure_ascii=False, indent=2, default=str,
                ),
                encoding='utf-8',
            )
            print('DRY-RUN', out)
            return

        if not cands:
            print('Nada que reparar')
            return

        run_id = datetime.now().strftime('%Y%m%d_%H%M%S')
        args.backup_dir.mkdir(parents=True, exist_ok=True)
        backup_path = args.backup_dir / f'backup_reparar_partida_orden_{run_id}.json'
        backup_path.write_text(
            json.dumps(
                {
                    'run_id': run_id,
                    'created_at': datetime.now().isoformat(),
                    'snapshot_lotes': [
                        {
                            'lote_id': c['lote_id'],
                            'numero_lote': c['numero_lote'],
                            'clave_cnis': c['clave_cnis'],
                            'partida': c['partida'],
                            'orden_suministro_id': c['orden_suministro_id'],
                            'cantidad_disponible': c['cantidad_disponible'],
                        }
                        for c in cands
                    ],
                },
                ensure_ascii=False, indent=2, default=str,
            ),
            encoding='utf-8',
        )
        os.chmod(backup_path, 0o600)
        print('Backup:', backup_path)
        updated, created = aplicar_batch(cur, cands)
        conn.commit()
        print(f'OK actualizados={updated} ordenes_nuevas≈{created}')
        print(
            f'Respillback: python scripts/reparar_partida_como_orden_suministro.py '
            f'--rollback "{backup_path}" --aplicar'
        )
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


if __name__ == '__main__':
    main()
