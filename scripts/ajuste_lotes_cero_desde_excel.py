#!/usr/bin/env python3
"""
Pone en 0 LoteUbicacion.cantidad (mismo efecto que
/gestion-inventario/lotes/<id>/editar-ubicaciones/), SIN borrar registros.

Alcance: filas con CNIS en rojo (FFFF0000) del Excel; en esas filas todos los
lotes vienen en = 0. Se pone LoteUbicacion.cantidad = 0 (como editar-ubicaciones),
SIN borrar, con match CNIS + lote + ubicación (+ caducidad cuando ayuda).

Reservas: antes de ajustar avisa qué reservas activas (LoteAsignado sin surtir)
quedarán sobre ubicaciones en 0, separando pedidos pendientes (reasignar) de
reservas colgadas (liberar), y deja el detalle en CSV. No detiene el ajuste:
si físicamente no hay producto, la ubicación debe quedar en 0.

Uso:
  # Diagnóstico / dry-run (no escribe)
  PGHOST=... PGPASSWORD=... python scripts/ajuste_lotes_cero_desde_excel.py

  # Aplicar (genera backup JSON + aplica)
  PGHOST=... PGPASSWORD=... python scripts/ajuste_lotes_cero_desde_excel.py --aplicar

Rollback:
  python scripts/rollback_ajuste_lotes_cero.py --backup /ruta/al/backup.json
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
from collections import Counter, defaultdict
from datetime import date, datetime
from pathlib import Path

import openpyxl
import psycopg2
from psycopg2.extras import RealDictCursor

DEFAULT_XLSX = Path.home() / 'Downloads' / 'existencia claves (3).xlsx'
BACKUP_DIR = Path.home() / 'Downloads' / 'backups_ajuste_lotes_cero'

LINE_RE = re.compile(
    r'Lote:\s*(?P<lote>.+?)\s*'
    r'\(Ubicaci[oó]n:\s*(?P<ubicacion>.*?)\)\s*'
    r'\(Cad:\s*(?P<cad>\d{1,2}/\d{1,2}/\d{4})\)\s*'
    r'=\s*(?P<cant>-?\d+(?:[.,]\d+)?)'
    r'(?:\s*\((?P<obs>[^)]+)\))?',
    re.IGNORECASE | re.DOTALL,
)


def pg_connect():
    return psycopg2.connect(
        host=os.environ.get('PGHOST', '34.51.109.90'),
        port=os.environ.get('PGPORT', '5432'),
        dbname=os.environ.get('PGDATABASE', 'inventario_bd'),
        user=os.environ.get('PGUSER', 'postgres'),
        password=os.environ.get('PGPASSWORD', ''),
        connect_timeout=30,
    )


def parse_cad(s):
    for fmt in ('%d/%m/%Y', '%d/%m/%y'):
        try:
            return datetime.strptime(s.strip(), fmt).date()
        except Exception:
            pass
    return None


def norm_clave(c):
    return (c or '').strip().upper().replace(' ', '')


def clave_variants(c):
    c = norm_clave(c)
    if not c:
        return []
    out = [c]
    if c.endswith('.00'):
        out.append(c[:-3])
    else:
        out.append(c + '.00')
    return list(dict.fromkeys(out))


def split_ubicaciones(u):
    u = (u or '').strip()
    if not u:
        return []
    # No partir "PASILLO 4" si no parece código con puntos
    if ' ' in u and '.' not in u:
        return [u]
    return [p for p in re.split(r'\s+', u) if p]


def is_cnis_rojo(cell) -> bool:
    """Fill sólido rojo del Excel (FF0000)."""
    try:
        rgb = str(cell.fill.fgColor.rgb or '')
    except Exception:
        return False
    return rgb.endswith('FF0000')


def load_excel_red_zero_lines(path: Path):
    """Solo filas con CNIS en rojo; parsea lotes (=0 esperado)."""
    wb_styles = openpyxl.load_workbook(path, data_only=False)
    ws_styles = wb_styles['Resultados']
    red_rows = set()
    for i, row in enumerate(ws_styles.iter_rows(min_row=2, max_col=1), start=2):
        cell = row[0]
        if cell.value is None:
            continue
        if is_cnis_rojo(cell):
            red_rows.add(i)
    wb_styles.close()

    wb = openpyxl.load_workbook(path, data_only=True)
    ws = wb['Resultados']
    entries = []
    for i, row in enumerate(ws.iter_rows(values_only=True), start=1):
        if i == 1 or i not in red_rows:
            continue
        if not row or not row[0]:
            continue
        cnis = str(row[0]).strip()
        desc = row[1] or ''
        detalle = str(row[2] or '')
        chunks = [c.strip() for c in re.split(r'(?=Lote:\s*)', detalle) if c.strip()]
        for chunk in chunks:
            m = LINE_RE.search(chunk.replace('\n', ' '))
            if not m:
                continue
            d = m.groupdict()
            cant = float(str(d['cant']).replace(',', ''))
            obs = (d.get('obs') or '').strip()
            # En rojo deberían ser 0; si no, no tocar
            if cant != 0:
                continue
            entries.append(
                {
                    'excel_row': i,
                    'cnis': cnis,
                    'descripcion': str(desc)[:120],
                    'lote': d['lote'].strip(),
                    'ubicacion_raw': d['ubicacion'].strip(),
                    'ubicaciones': split_ubicaciones(d['ubicacion']),
                    'caducidad': parse_cad(d['cad']),
                    'cantidad_excel': cant,
                    'observacion': obs,
                    'raw_line': chunk[:300],
                }
            )
    wb.close()
    return entries, sorted(red_rows)


def fetch_db_index(cur, claves):
    variants = set()
    for c in claves:
        variants.update(clave_variants(c))
    variants = list(variants)
    cur.execute(
        """
        SELECT
          p.clave_cnis,
          l.id AS lote_id,
          l.numero_lote,
          l.fecha_caducidad,
          l.cantidad_disponible AS lote_cant_disp,
          l.estado AS lote_estado,
          lu.id AS lu_id,
          lu.cantidad AS lu_cantidad,
          COALESCE(lu.cantidad_reservada, 0) AS lu_reservada,
          ua.codigo AS ubi_codigo,
          ua.id AS ubi_id
        FROM inventario_producto p
        JOIN inventario_lote l ON l.producto_id = p.id
        JOIN inventario_loteubicacion lu ON lu.lote_id = l.id
        JOIN inventario_ubicacionalmacen ua ON ua.id = lu.ubicacion_id
        WHERE UPPER(REPLACE(p.clave_cnis, ' ', '')) = ANY(%s)
           OR UPPER(REPLACE(p.clave_cnis, ' ', '')) || '.00' = ANY(%s)
           OR regexp_replace(UPPER(REPLACE(p.clave_cnis, ' ', '')), '\\.00$', '') = ANY(%s)
        """,
        (variants, variants, variants),
    )
    by = defaultdict(list)
    for r in cur.fetchall():
        nc = norm_clave(r['clave_cnis'])
        base = nc[:-3] if nc.endswith('.00') else nc
        key = (base, (r['numero_lote'] or '').strip().upper())
        by[key].append(dict(r))
    return by


def ubi_match(db_code, code):
    dbc = (db_code or '').strip().upper()
    code = (code or '').strip().upper()
    if dbc == code:
        return True
    if code == 'STAGING' and 'STAGING' in dbc:
        return True
    return False


def resolve_targets(entries, by_clave_lote):
    """Devuelve targets únicos por lu_id listos para poner en 0."""
    stats = Counter()
    targets = {}  # lu_id -> info
    detalle = []

    for e in entries:
        nc = norm_clave(e['cnis'])
        base = nc[:-3] if nc.endswith('.00') else nc
        lote_u = e['lote'].strip().upper()
        cands = list(by_clave_lote.get((base, lote_u), []))
        if not cands:
            # retry without spaces in lote
            for (b, ln), vals in by_clave_lote.items():
                if b == base and ln.replace(' ', '') == lote_u.replace(' ', ''):
                    cands.extend(vals)
        if not cands:
            stats['NO_ENCONTRADO'] += 1
            detalle.append({**e, 'status': 'NO_ENCONTRADO'})
            continue

        cad = e['caducidad']
        if cad:
            exact = [c for c in cands if c['fecha_caducidad'] == cad]
            if exact:
                cands = exact

        ubis = e['ubicaciones'] or []
        matched = []
        if ubis:
            for code in ubis:
                for c in cands:
                    if ubi_match(c['ubi_codigo'], code):
                        matched.append(c)
        else:
            matched = list(cands)

        # unique by lu_id
        uniq = {c['lu_id']: c for c in matched}
        matched = list(uniq.values())

        if not matched:
            stats['UBI_NO_MATCH'] += 1
            detalle.append(
                {
                    **e,
                    'status': 'UBI_NO_MATCH',
                    'ubi_db': ','.join(sorted({c['ubi_codigo'] for c in cands})),
                }
            )
            continue

        if len(ubis) <= 1 and len({c['lote_id'] for c in matched}) > 1:
            stats['AMBIGUO'] += 1
            detalle.append({**e, 'status': 'AMBIGUO', 'hits': len(matched)})
            continue

        for c in matched:
            lu_id = c['lu_id']
            lu_cant = int(c['lu_cantidad'] or 0)
            if lu_cant == 0:
                stats['YA_CERO'] += 1
                detalle.append(
                    {
                        **e,
                        'status': 'YA_CERO',
                        'lu_id': lu_id,
                        'lote_id': c['lote_id'],
                        'lu_cantidad': 0,
                    }
                )
                continue
            stats['A_CERO'] += 1
            targets[lu_id] = {
                'lu_id': lu_id,
                'lote_id': c['lote_id'],
                'clave_cnis': c['clave_cnis'],
                'numero_lote': c['numero_lote'],
                'ubi_codigo': c['ubi_codigo'],
                'ubi_id': c['ubi_id'],
                'fecha_caducidad': c['fecha_caducidad'].isoformat()
                if c['fecha_caducidad']
                else None,
                'lu_cantidad_antes': lu_cant,
                'lu_reservada': int(c['lu_reservada'] or 0),
                'lote_cant_disp_antes': int(c['lote_cant_disp'] or 0),
                'excel_row': e['excel_row'],
                'observacion': e['observacion'],
                'raw_line': e['raw_line'],
            }
            detalle.append(
                {
                    **e,
                    'status': 'A_CERO',
                    'lu_id': lu_id,
                    'lote_id': c['lote_id'],
                    'lu_cantidad': lu_cant,
                }
            )

    return list(targets.values()), stats, detalle


def fetch_reservas_activas(cur, targets):
    """
    Reservas reales (LoteAsignado sin surtir) sobre las ubicaciones que se van a poner en 0.

    Usa LoteAsignado y no LoteUbicacion.cantidad_reservada (campo denormalizado que
    puede estar desfasado). No bloquea el ajuste: si físicamente no hay producto, la
    ubicación debe quedar en 0; el aviso sirve para que almacén reasigne esos pedidos.

    Cada reserva trae:
      - pendiente: True si el pedido aún espera surtido (solicitud VALIDADA y propuesta
        no SURTIDA/CANCELADA). False = reserva que se quedó colgada (liberar).
      - otras_ubicaciones: dónde más hay piezas del mismo lote (excluye las ubicaciones
        que este ajuste pondrá en 0), para reasignar la reserva.
    """
    lu_ids = [t['lu_id'] for t in targets]
    if not lu_ids:
        return []
    cur.execute(
        """
        SELECT
          la.lote_ubicacion_id AS lu_id,
          s.folio,
          s.observaciones_solicitud AS pedido_ib,
          s.estado AS estado_solicitud,
          pp.estado AS estado_propuesta,
          i.clue,
          p.clave_cnis,
          l.numero_lote,
          ua.codigo AS ubi_codigo,
          la.cantidad_asignada,
          la.fecha_asignacion,
          (
            SELECT string_agg(u2.codigo || ' (' || lu2.cantidad || ')', ', ' ORDER BY lu2.cantidad DESC)
            FROM inventario_loteubicacion lu2
            JOIN inventario_ubicacionalmacen u2 ON u2.id = lu2.ubicacion_id
            WHERE lu2.lote_id = l.id AND lu2.cantidad > 0 AND NOT (lu2.id = ANY(%s))
          ) AS otras_ubicaciones
        FROM inventario_loteasignado la
        JOIN inventario_loteubicacion lu   ON lu.id = la.lote_ubicacion_id
        JOIN inventario_lote l             ON l.id = lu.lote_id
        JOIN inventario_producto p         ON p.id = l.producto_id
        JOIN inventario_ubicacionalmacen ua ON ua.id = lu.ubicacion_id
        JOIN inventario_itempropuesta ip   ON ip.id = la.item_propuesta_id
        JOIN inventario_propuestapedido pp ON pp.id = ip.propuesta_id
        JOIN inventario_solicitudpedido s  ON s.id = pp.solicitud_id
        JOIN inventario_institucion i      ON i.id = s.institucion_solicitante_id
        WHERE la.surtido = false
          AND la.lote_ubicacion_id = ANY(%s)
        ORDER BY p.clave_cnis, l.numero_lote, ua.codigo, s.folio
        """,
        (lu_ids, lu_ids),
    )
    reservas = []
    for r in cur.fetchall():
        r = dict(r)
        r['pendiente'] = (
            r['estado_solicitud'] == 'VALIDADA'
            and r['estado_propuesta'] not in ('SURTIDA', 'CANCELADA')
        )
        reservas.append(r)
    return reservas


def reportar_reservas(reservas, csv_path: Path):
    """Imprime el aviso y escribe el detalle en CSV. Devuelve un resumen para los JSON."""
    pendientes = [r for r in reservas if r['pendiente']]
    colgadas = [r for r in reservas if not r['pendiente']]
    resumen = {
        'reservas_activas': len(reservas),
        'pendientes': len(pendientes),
        'piezas_pendientes': sum(r['cantidad_asignada'] for r in pendientes),
        'colgadas': len(colgadas),
        'piezas_colgadas': sum(r['cantidad_asignada'] for r in colgadas),
        'ubicaciones_con_reserva': len({r['lu_id'] for r in reservas}),
        'csv': str(csv_path) if reservas else None,
    }
    if not reservas:
        print('Reservas activas en las ubicaciones a ajustar: ninguna.')
        return resumen

    print()
    print('⚠️  AVISO: hay reservas activas en ubicaciones que quedarán en 0')
    print(
        f"   {resumen['ubicaciones_con_reserva']} ubicación(es), {len(reservas)} reserva(s). "
        'El ajuste NO se detiene; reasignar o liberar estas reservas después.'
    )
    if pendientes:
        print(
            f"   Pedidos pendientes de surtir ({len(pendientes)}, "
            f"{resumen['piezas_pendientes']} piezas) → reasignar ubicación/lote:"
        )
        for r in pendientes:
            otras = r['otras_ubicaciones'] or 'sin piezas en otras ubicaciones; reasignar a otro lote'
            print(
                f"     - {r['folio']} (IB {r['pedido_ib'] or '-'}, {r['clue']}): "
                f"{r['clave_cnis']} lote {r['numero_lote']} en {r['ubi_codigo']}, "
                f"{r['cantidad_asignada']} pzas. Otras ubicaciones: {otras}"
            )
    if colgadas:
        print(
            f"   Reservas colgadas ({len(colgadas)}, {resumen['piezas_colgadas']} piezas; "
            'la propuesta ya no espera surtido) → liberar:'
        )
        for r in colgadas:
            print(
                f"     - {r['folio']} ({r['estado_solicitud']}/{r['estado_propuesta']}): "
                f"{r['clave_cnis']} lote {r['numero_lote']} en {r['ubi_codigo']}, "
                f"{r['cantidad_asignada']} pzas"
            )

    campos = [
        'pendiente', 'folio', 'pedido_ib', 'clue', 'estado_solicitud', 'estado_propuesta',
        'clave_cnis', 'numero_lote', 'ubi_codigo', 'cantidad_asignada', 'fecha_asignacion',
        'otras_ubicaciones', 'lu_id',
    ]
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    with csv_path.open('w', newline='', encoding='utf-8') as f:
        w = csv.DictWriter(f, fieldnames=campos, extrasaction='ignore')
        w.writeheader()
        for r in reservas:
            w.writerow({**r, 'pendiente': 'SI' if r['pendiente'] else 'NO (colgada)'})
    os.chmod(csv_path, 0o600)
    print(f'   Detalle: {csv_path}')
    print()
    return resumen


def get_system_user_id(cur):
    # AUTH_USER_MODEL = inventario.User → tabla inventario_user
    cur.execute(
        """
        SELECT id FROM inventario_user
        WHERE is_superuser = true OR is_staff = true
        ORDER BY is_superuser DESC, id ASC
        LIMIT 1
        """
    )
    row = cur.fetchone()
    if not row:
        raise RuntimeError('No hay usuario staff/superuser para registrar movimientos')
    return int(row['id'])


def snapshot_for_backup(cur, targets):
    lu_ids = [t['lu_id'] for t in targets]
    lote_ids = sorted({t['lote_id'] for t in targets})
    cur.execute(
        """
        SELECT id, lote_id, ubicacion_id, cantidad, cantidad_reservada,
               fecha_asignacion, fecha_actualizacion, usuario_asignacion_id
        FROM inventario_loteubicacion
        WHERE id = ANY(%s)
        ORDER BY id
        """,
        (lu_ids,),
    )
    lus = [dict(r) for r in cur.fetchall()]
    for r in lus:
        for k in ('fecha_asignacion', 'fecha_actualizacion'):
            if r.get(k):
                r[k] = r[k].isoformat()

    cur.execute(
        """
        SELECT id, cantidad_disponible, estado
        FROM inventario_lote
        WHERE id = ANY(%s)
        ORDER BY id
        """,
        (lote_ids,),
    )
    lotes = [dict(r) for r in cur.fetchall()]
    return {'lote_ubicaciones': lus, 'lotes': lotes}


def apply_zero(cur, targets, user_id, run_id):
    """Misma lógica que editar_ubicaciones_lote: AJUSTE_NEGATIVO + cantidad=0 + sync lote."""
    applied = []
    lote_ids = sorted({t['lote_id'] for t in targets})

    for t in targets:
        lu_id = t['lu_id']
        cur.execute(
            'SELECT id, lote_id, cantidad FROM inventario_loteubicacion WHERE id=%s FOR UPDATE',
            (lu_id,),
        )
        row = cur.fetchone()
        if not row:
            applied.append({**t, 'result': 'SKIP_NO_EXISTE'})
            continue
        cantidad_anterior = int(row['cantidad'] or 0)
        if cantidad_anterior == 0:
            applied.append({**t, 'result': 'SKIP_YA_CERO'})
            continue

        # Movimiento (como la UI)
        motivo = (
            f"Ajuste de cantidad en ubicación {t['ubi_codigo']} "
            f"(Edición de ubicaciones / script ajuste Excel={run_id})"
        )
        cur.execute(
            """
            INSERT INTO inventario_movimientoinventario
              (lote_id, tipo_movimiento, cantidad, cantidad_anterior, cantidad_nueva,
               motivo, documento_referencia, estado, fecha_movimiento, usuario_id, anulado)
            VALUES
              (%s, 'AJUSTE_NEGATIVO', %s, %s, 0,
               %s, %s, 1, NOW(), %s, false)
            RETURNING id
            """,
            (
                t['lote_id'],
                cantidad_anterior,
                cantidad_anterior,
                motivo,
                f'AJUSTE_EXCEL_CERO:{run_id}',
                user_id,
            ),
        )
        mov_id = cur.fetchone()['id']

        # Poner en 0 SIN borrar (validators de Django no corren en SQL)
        cur.execute(
            """
            UPDATE inventario_loteubicacion
            SET cantidad = 0, fecha_actualizacion = NOW()
            WHERE id = %s
            """,
            (lu_id,),
        )
        applied.append(
            {
                **t,
                'result': 'OK',
                'movimiento_id': mov_id,
                'cantidad_anterior': cantidad_anterior,
            }
        )

    # Sync cantidad_disponible del lote = suma ubicaciones (incluye 0)
    for lote_id in lote_ids:
        cur.execute(
            """
            SELECT COALESCE(SUM(cantidad), 0)::int AS total
            FROM inventario_loteubicacion
            WHERE lote_id = %s
            """,
            (lote_id,),
        )
        total = int(cur.fetchone()['total'])
        cur.execute(
            """
            UPDATE inventario_lote
            SET cantidad_disponible = %s, fecha_actualizacion = NOW()
            WHERE id = %s
            """,
            (total, lote_id),
        )

    return applied


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--xlsx', type=Path, default=DEFAULT_XLSX)
    ap.add_argument('--aplicar', action='store_true', help='Escribe en BD (default: dry-run)')
    ap.add_argument('--backup-dir', type=Path, default=BACKUP_DIR)
    ap.add_argument(
        '--reporte-dir', type=Path, default=Path.home() / 'Downloads',
        help='Carpeta del reporte de dry-run (default: ~/Downloads)',
    )
    args = ap.parse_args()

    if not args.xlsx.exists():
        print('No existe Excel:', args.xlsx)
        sys.exit(1)
    if not os.environ.get('PGPASSWORD'):
        print('Define PGPASSWORD (y opcionalmente PGHOST/PGUSER/PGDATABASE)')
        sys.exit(1)

    entries, red_rows = load_excel_red_zero_lines(args.xlsx)
    print(f'Filas CNIS en rojo: {len(red_rows)}')
    print(f'Líneas de lote (=0) en esas filas: {len(entries)}')

    conn = pg_connect()
    try:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        by = fetch_db_index(cur, [e['cnis'] for e in entries])
        targets, stats, detalle = resolve_targets(entries, by)
        piezas = sum(t['lu_cantidad_antes'] for t in targets)
        print('Stats match:', dict(stats))
        print(f'Targets únicos LoteUbicacion a poner en 0: {len(targets)}')
        print(f'Piezas a descontar (suma LU): {piezas}')

        if not args.aplicar:
            reservas = fetch_reservas_activas(cur, targets)
            resumen_reservas = reportar_reservas(
                reservas, args.reporte_dir / 'DRYRUN_reservas_afectadas.csv'
            )
            print('DRY-RUN: no se escribió nada. Re-ejecuta con --aplicar para aplicar.')
            # mini reporte
            out = args.reporte_dir / 'DRYRUN_ajuste_lotes_cero.json'
            out.write_text(
                json.dumps(
                    {
                        'generated_at': datetime.now().isoformat(),
                        'stats': dict(stats),
                        'targets': targets,
                        'reservas_activas_resumen': resumen_reservas,
                        'reservas_activas': reservas,
                        'detalle_sample': detalle[:50],
                    },
                    ensure_ascii=False,
                    indent=2,
                    default=str,
                ),
                encoding='utf-8',
            )
            print('Dry-run detalle:', out)
            return

        if not targets:
            print('Nada que aplicar.')
            return

        run_id = datetime.now().strftime('%Y%m%d_%H%M%S')
        args.backup_dir.mkdir(parents=True, exist_ok=True)
        backup_path = args.backup_dir / f'backup_ajuste_cero_{run_id}.json'

        user_id = get_system_user_id(cur)
        snap = snapshot_for_backup(cur, targets)
        # Se vuelve a consultar dentro de la misma transacción, justo antes de aplicar,
        # por si se crearon reservas entre el dry-run y esta ejecución.
        reservas = fetch_reservas_activas(cur, targets)
        resumen_reservas = reportar_reservas(
            reservas, args.backup_dir / f'reservas_afectadas_{run_id}.csv'
        )
        backup = {
            'run_id': run_id,
            'created_at': datetime.now().isoformat(),
            'xlsx': str(args.xlsx),
            'alcance': 'cnis_rojo_y_cantidad_igual_0',
            'filas_cnis_rojo': red_rows,
            'user_id': user_id,
            'targets': targets,
            'snapshot_antes': snap,
            'reservas_activas_resumen': resumen_reservas,
            'reservas_activas': reservas,
            'nota': (
                'Rollback: scripts/rollback_ajuste_lotes_cero.py --backup este_archivo.json. '
                'Restaura LoteUbicacion.cantidad y Lote.cantidad_disponible; '
                'anula movimientos con documento_referencia AJUSTE_EXCEL_CERO:<run_id>.'
            ),
        }
        backup_path.write_text(
            json.dumps(backup, ensure_ascii=False, indent=2, default=str),
            encoding='utf-8',
        )
        # permiso restringido
        os.chmod(backup_path, 0o600)
        print('Backup escrito:', backup_path)

        applied = apply_zero(cur, targets, user_id, run_id)
        conn.commit()

        ok = [a for a in applied if a.get('result') == 'OK']
        piezas_ok = sum(a.get('cantidad_anterior', 0) for a in ok)
        result_path = args.backup_dir / f'resultado_ajuste_cero_{run_id}.json'
        result_path.write_text(
            json.dumps(
                {
                    'run_id': run_id,
                    'backup': str(backup_path),
                    'applied': applied,
                    'ok_count': len(ok),
                    'piezas': piezas_ok,
                    'reservas_activas_resumen': resumen_reservas,
                },
                ensure_ascii=False,
                indent=2,
                default=str,
            ),
            encoding='utf-8',
        )
        os.chmod(result_path, 0o600)
        print(f'Aplicado OK: {len(ok)} ubicaciones, {piezas_ok} piezas → 0')
        print('Resultado:', result_path)
        if resumen_reservas['pendientes']:
            print(
                f"⚠️  Reasignar {resumen_reservas['pendientes']} reserva(s) de pedidos pendientes: "
                f"{resumen_reservas['csv']}"
            )
        print(
            f'Rollback: python scripts/rollback_ajuste_lotes_cero.py --backup "{backup_path}"'
        )
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


if __name__ == '__main__':
    main()
