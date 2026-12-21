#!/usr/bin/env python3
"""
Dry-run de retiro de caducos desde los Excel de destrucción / dic-2026.

Grupos:
  A  Caducos totales, fecha_caducidad <= 2026-11-30
  B  Caducos totales, fecha_caducidad == 2026-12-01
  C  Caducos a 30 días, 2026-12-02 .. 2026-12-31

No escribe en BD. Genera:
  - resumen por grupo / status de match
  - Excel de detalle
  - Excel de reservas activas → pedidos/propuestas

Uso:
  PGHOST=34.51.109.90 PGPASSWORD=... \\
    python scripts/dryrun_caducos_retiro.py [--grupo A|B|C|ALL]
"""
from __future__ import annotations

import argparse
import os
import sys
from collections import Counter, defaultdict
from datetime import date, datetime
from pathlib import Path

import openpyxl
import psycopg2
from openpyxl.styles import Font
from psycopg2.extras import RealDictCursor

XLSX_TOTALES = Path.home() / 'Downloads' / 'Caducos totales hasta el dia 2-12-2026.xlsx'
XLSX_DIC = (
    Path.home()
    / 'Downloads'
    / 'Caducos a 30 dias de aducar (desde el 2 de diciembre al 31).xlsx'
)
OUT_DIR = Path.home() / 'Downloads' / 'dryrun_caducos_retiro'

OBS_COL = 'Observacion para justificar salida de insumo'
CORTE_A = date(2026, 11, 30)
DIA_B = date(2026, 12, 1)
DIC_INI = date(2026, 12, 2)
DIC_FIN = date(2026, 12, 31)


def pg_connect():
    if not os.environ.get('PGPASSWORD'):
        raise SystemExit('Define PGPASSWORD (y opcionalmente PGHOST/PGUSER/PGDATABASE)')
    return psycopg2.connect(
        host=os.environ.get('PGHOST', '34.51.109.90'),
        port=os.environ.get('PGPORT', '5432'),
        dbname=os.environ.get('PGDATABASE', 'inventario_bd'),
        user=os.environ.get('PGUSER', 'postgres'),
        password=os.environ['PGPASSWORD'],
        connect_timeout=30,
    )


def parse_date(v):
    if v is None:
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    s = str(v).strip()[:10]
    for fmt in ('%Y-%m-%d', '%d/%m/%Y', '%Y/%m/%d'):
        try:
            return datetime.strptime(s, fmt).date()
        except Exception:
            pass
    return None


def to_int(v):
    if v is None or v == '':
        return 0
    try:
        return int(float(v))
    except Exception:
        return 0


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


def norm_lote(s):
    return (s or '').strip().upper()


def norm_ubi(s):
    return (s or '').strip().upper()


def load_excel(path: Path, grupo: str):
    wb = openpyxl.load_workbook(path, data_only=True)
    ws = wb[wb.sheetnames[0]]
    headers = [ws.cell(1, c).value for c in range(1, ws.max_column + 1)]
    rows = []
    for r in range(2, ws.max_row + 1):
        d = {headers[i]: ws.cell(r, i + 1).value for i in range(len(headers))}
        if not d.get('numero_lote'):
            continue
        fc = parse_date(d.get('fecha_caducidad'))
        if grupo == 'A':
            if not fc or fc > CORTE_A:
                continue
        elif grupo == 'B':
            if fc != DIA_B:
                continue
        elif grupo == 'C':
            if not fc or not (DIC_INI <= fc <= DIC_FIN):
                continue
        rows.append(
            {
                'grupo': grupo,
                'excel_row': r,
                'archivo': path.name,
                'numero_lote': str(d.get('numero_lote') or '').strip(),
                'clave_cnis': str(d.get('producto__clave_cnis') or '').strip(),
                'ubicacion': str(d.get('ubicacion__codigo') or '').strip(),
                'fecha_caducidad': fc,
                'cantidad_disponible_excel': to_int(d.get('cantidad_disponible')),
                'cantidad_reservada_excel': to_int(d.get('cantidad_reservada')),
                'cantidad_inicial_excel': to_int(d.get('cantidad_inicial')),
                'estado_excel': d.get('estado'),
                'observacion': (d.get(OBS_COL) or '').strip(),
                'descripcion': str(d.get('producto__descripcion') or '')[:120],
            }
        )
    wb.close()
    return rows


def fetch_db_index(cur, claves):
    variants = set()
    for c in claves:
        variants.update(clave_variants(c))
    variants = list(variants)
    if not variants:
        return {}
    cur.execute(
        """
        SELECT
          p.clave_cnis,
          l.id AS lote_id,
          l.numero_lote,
          l.fecha_caducidad,
          l.cantidad_disponible AS lote_cant_disp,
          l.cantidad_reservada AS lote_cant_res,
          l.estado AS lote_estado,
          lu.id AS lu_id,
          lu.cantidad AS lu_cantidad,
          COALESCE(lu.cantidad_reservada, 0) AS lu_reservada,
          ua.codigo AS ubi_codigo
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
        key = (base, norm_lote(r['numero_lote']))
        by[key].append(dict(r))
    return by


def ubi_match(db_code, code):
    return norm_ubi(db_code) == norm_ubi(code)


def resolve_row(e, by_clave_lote):
    nc = norm_clave(e['clave_cnis'])
    base = nc[:-3] if nc.endswith('.00') else nc
    lote_u = norm_lote(e['numero_lote'])
    cands = list(by_clave_lote.get((base, lote_u), []))
    if not cands:
        for (b, ln), vals in by_clave_lote.items():
            if b == base and ln.replace(' ', '') == lote_u.replace(' ', ''):
                cands.extend(vals)
    if not cands:
        return {**e, 'status': 'NO_ENCONTRADO'}

    cad = e['fecha_caducidad']
    if cad:
        exact = [c for c in cands if c['fecha_caducidad'] == cad]
        if exact:
            cands = exact

    matched = [c for c in cands if ubi_match(c['ubi_codigo'], e['ubicacion'])]
    if not matched:
        return {
            **e,
            'status': 'UBI_NO_MATCH',
            'ubi_db': ','.join(sorted({c['ubi_codigo'] or '' for c in cands})),
        }

    uniq = {c['lu_id']: c for c in matched}
    matched = list(uniq.values())
    if len({c['lote_id'] for c in matched}) > 1:
        return {**e, 'status': 'AMBIGUO', 'hits': len(matched)}

    c = matched[0]
    lu_cant = int(c['lu_cantidad'] or 0)
    lu_res = int(c['lu_reservada'] or 0)
    excel_disp = e['cantidad_disponible_excel']
    qty_mismatch = lu_cant != excel_disp

    if lu_res > 0:
        status = 'CON_RESERVA'
    elif lu_cant == 0:
        status = 'YA_CERO'
    else:
        status = 'A_CERO'

    return {
        **e,
        'status': status,
        'lu_id': c['lu_id'],
        'lote_id': c['lote_id'],
        'lu_cantidad_bd': lu_cant,
        'lu_reservada_bd': lu_res,
        'lote_disp_bd': int(c['lote_cant_disp'] or 0),
        'lote_res_bd': int(c['lote_cant_res'] or 0),
        'lote_estado_bd': c['lote_estado'],
        'ubi_codigo_bd': c['ubi_codigo'],
        'caducidad_bd': c['fecha_caducidad'],
        'qty_mismatch': qty_mismatch,
    }


def fetch_reservas_pedidos(cur, lu_ids):
    if not lu_ids:
        return []
    cur.execute(
        """
        SELECT
          la.id AS asignacion_id,
          la.cantidad_asignada,
          la.surtido,
          la.fecha_asignacion,
          lu.id AS lu_id,
          lu.cantidad AS lu_cantidad,
          COALESCE(lu.cantidad_reservada, 0) AS lu_reservada,
          l.id AS lote_id,
          l.numero_lote,
          l.fecha_caducidad,
          p.clave_cnis,
          ua.codigo AS ubicacion,
          ip.id AS item_propuesta_id,
          pp.id AS propuesta_id,
          pp.estado AS propuesta_estado,
          sp.folio AS solicitud_folio,
          sp.estado AS solicitud_estado,
          sp.fecha_solicitud,
          sp.observaciones_solicitud,
          COALESCE(i.nombre, i.denominacion, '') AS institucion,
          COALESCE(a.nombre, a.codigo, '') AS almacen_destino
        FROM inventario_loteasignado la
        JOIN inventario_loteubicacion lu ON lu.id = la.lote_ubicacion_id
        JOIN inventario_lote l ON l.id = lu.lote_id
        JOIN inventario_producto p ON p.id = l.producto_id
        JOIN inventario_ubicacionalmacen ua ON ua.id = lu.ubicacion_id
        JOIN inventario_itempropuesta ip ON ip.id = la.item_propuesta_id
        JOIN inventario_propuestapedido pp ON pp.id = ip.propuesta_id
        JOIN inventario_solicitudpedido sp ON sp.id = pp.solicitud_id
        LEFT JOIN inventario_institucion i ON i.id = sp.institucion_solicitante_id
        LEFT JOIN inventario_almacen a ON a.id = sp.almacen_destino_id
        WHERE la.lote_ubicacion_id = ANY(%s)
          AND la.surtido = FALSE
        ORDER BY sp.folio, p.clave_cnis, l.numero_lote
        """,
        (list(lu_ids),),
    )
    return [dict(r) for r in cur.fetchall()]


def excel_safe(v):
    if isinstance(v, datetime) and v.tzinfo is not None:
        return v.replace(tzinfo=None)
    return v


def write_xlsx(path: Path, sheet_name: str, headers, rows):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = sheet_name[:31]
    ws.append(headers)
    for c in ws[1]:
        c.font = Font(bold=True)
    for row in rows:
        ws.append([excel_safe(row.get(h)) for h in headers])
    wb.save(path)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--grupo', default='ALL', choices=['A', 'B', 'C', 'ALL'])
    args = ap.parse_args()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime('%Y%m%d_%H%M%S')

    wanted = ['A', 'B', 'C'] if args.grupo == 'ALL' else [args.grupo]
    entries = []
    if 'A' in wanted or 'B' in wanted:
        if not XLSX_TOTALES.exists():
            raise SystemExit(f'No existe {XLSX_TOTALES}')
        if 'A' in wanted:
            entries.extend(load_excel(XLSX_TOTALES, 'A'))
        if 'B' in wanted:
            entries.extend(load_excel(XLSX_TOTALES, 'B'))
    if 'C' in wanted:
        if not XLSX_DIC.exists():
            raise SystemExit(f'No existe {XLSX_DIC}')
        entries.extend(load_excel(XLSX_DIC, 'C'))

    print(f'Filas Excel cargadas: {len(entries)} grupos={wanted}')
    for g in wanted:
        sub = [e for e in entries if e['grupo'] == g]
        pcs = sum(e['cantidad_disponible_excel'] for e in sub)
        print(f'  {g}: filas={len(sub)} disp_excel={pcs}')

    claves = sorted({e['clave_cnis'] for e in entries})
    conn = pg_connect()
    cur = conn.cursor(cursor_factory=RealDictCursor)
    print(f'Consultando BD {os.environ.get("PGHOST")} ...')
    by = fetch_db_index(cur, claves)
    print(f'Índice BD: {sum(len(v) for v in by.values())} LoteUbicacion en {len(by)} claves+lote')

    detalle = [resolve_row(e, by) for e in entries]

    # Reservas: de filas CON_RESERVA + cualquier excel reservada>0 matched
    lu_res = {d['lu_id'] for d in detalle if d.get('status') == 'CON_RESERVA' and d.get('lu_id')}
    # también filas excel con reservada>0 que matchearon
    for d in detalle:
        if d.get('lu_id') and to_int(d.get('cantidad_reservada_excel')) > 0:
            lu_res.add(d['lu_id'])
    reservas = fetch_reservas_pedidos(cur, sorted(lu_res))
    conn.close()

    # Resumen
    print('\n=== RESUMEN POR GRUPO / STATUS ===')
    for g in wanted:
        sub = [d for d in detalle if d['grupo'] == g]
        print(f'\nGrupo {g} (filas={len(sub)})')
        st = Counter(d['status'] for d in sub)
        for k, n in st.most_common():
            pcs = sum(int(d.get('lu_cantidad_bd') or 0) for d in sub if d['status'] == k)
            excel_pcs = sum(d['cantidad_disponible_excel'] for d in sub if d['status'] == k)
            print(f'  {k:14s} filas={n:4d}  bd_pcs={pcs:8d}  excel_pcs={excel_pcs:8d}')
        mm = sum(1 for d in sub if d.get('qty_mismatch'))
        print(f'  qty_mismatch (excel vs LU): {mm}')

    # Outputs
    det_headers = [
        'grupo', 'status', 'excel_row', 'numero_lote', 'clave_cnis', 'ubicacion',
        'fecha_caducidad', 'cantidad_disponible_excel', 'cantidad_reservada_excel',
        'lu_id', 'lote_id', 'lu_cantidad_bd', 'lu_reservada_bd', 'lote_disp_bd',
        'lote_res_bd', 'lote_estado_bd', 'ubi_codigo_bd', 'caducidad_bd',
        'qty_mismatch', 'observacion', 'descripcion', 'ubi_db',
    ]
    det_path = OUT_DIR / f'dryrun_detalle_{ts}.xlsx'
    write_xlsx(det_path, 'detalle', det_headers, detalle)

    res_headers = [
        'grupo_excel', 'solicitud_folio', 'solicitud_estado', 'propuesta_estado',
        'institucion', 'almacen_destino', 'fecha_solicitud', 'clave_cnis',
        'numero_lote', 'ubicacion', 'fecha_caducidad', 'cantidad_asignada',
        'lu_cantidad', 'lu_reservada', 'lu_id', 'lote_id', 'observaciones_solicitud',
        'fecha_asignacion', 'surtido',
    ]
    # map lu_id -> grupos
    lu_grupos = defaultdict(set)
    for d in detalle:
        if d.get('lu_id'):
            lu_grupos[d['lu_id']].add(d['grupo'])
    res_rows = []
    for r in reservas:
        grupos = ','.join(sorted(lu_grupos.get(r['lu_id'], [])))
        res_rows.append(
            {
                'grupo_excel': grupos,
                'solicitud_folio': r['solicitud_folio'],
                'solicitud_estado': r['solicitud_estado'],
                'propuesta_estado': r['propuesta_estado'],
                'institucion': r['institucion'],
                'almacen_destino': r['almacen_destino'],
                'fecha_solicitud': r['fecha_solicitud'],
                'clave_cnis': r['clave_cnis'],
                'numero_lote': r['numero_lote'],
                'ubicacion': r['ubicacion'],
                'fecha_caducidad': r['fecha_caducidad'],
                'cantidad_asignada': r['cantidad_asignada'],
                'lu_cantidad': r['lu_cantidad'],
                'lu_reservada': r['lu_reservada'],
                'lu_id': r['lu_id'],
                'lote_id': r['lote_id'],
                'observaciones_solicitud': r['observaciones_solicitud'],
                'fecha_asignacion': r['fecha_asignacion'],
                'surtido': r['surtido'],
            }
        )
    res_path = OUT_DIR / f'dryrun_reservas_pedidos_{ts}.xlsx'
    write_xlsx(res_path, 'reservas', res_headers, res_rows)

    print('\n=== RESERVAS → PEDIDOS ===')
    print(f'LoteUbicacion con reserva en alcance: {len(lu_res)}')
    print(f'Asignaciones activas (surtido=False): {len(reservas)}')
    by_folio = Counter(r['solicitud_folio'] for r in reservas)
    print(f'Folios distintos: {len(by_folio)}')
    for folio, n in by_folio.most_common(25):
        pcs = sum(r['cantidad_asignada'] for r in reservas if r['solicitud_folio'] == folio)
        est = next(r['propuesta_estado'] for r in reservas if r['solicitud_folio'] == folio)
        inst = next(r['institucion'] for r in reservas if r['solicitud_folio'] == folio)
        print(f'  {folio}  asignaciones={n:3d}  pcs={pcs:5d}  propuesta={est}  inst={inst}')

    print(f'\nDetalle:  {det_path}')
    print(f'Reservas: {res_path}')


if __name__ == '__main__':
    main()
