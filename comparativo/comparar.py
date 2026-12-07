#!/usr/bin/env python3
"""Compara los snapshots CSV de base y rama (solo biblioteca estándar).

Uso: python3 comparar.py <dir_salida> [--ignorar tabla:columna ...] [--muestra N]

<dir_salida> contiene base/*.csv y rama/*.csv generados por comparar.sh.
Las filas se comparan como multiconjunto (el orden y los duplicados cuentan,
la posición no). Las diferencias completas se escriben en <dir_salida>/diferencias/.
"""

from __future__ import annotations

import argparse
import csv
import sys
from collections import Counter, defaultdict
from pathlib import Path

INVARIANTES = "90_invariantes"
CONTEO = "99_conteo_tablas"


def leer(ruta: Path, ignorar: set[str]) -> tuple[list[str], Counter]:
    if not ruta.exists():
        return [], Counter()
    with ruta.open(newline="", encoding="utf-8") as f:
        lector = csv.reader(f)
        encabezado = next(lector, [])
        idx = [i for i, c in enumerate(encabezado) if c not in ignorar]
        filas = Counter(tuple(fila[i] for i in idx) for fila in lector)
    return [encabezado[i] for i in idx], filas


def escribir_diferencias(ruta: Path, encabezado, solo_base: Counter, solo_rama: Counter) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    with ruta.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["lado", "veces", *encabezado])
        for lado, cont in (("solo_base", solo_base), ("solo_rama", solo_rama)):
            for fila, n in sorted(cont.items()):
                w.writerow([lado, n, *fila])


def mostrar_muestra(encabezado, cont: Counter, etiqueta: str, n: int) -> None:
    for fila, veces in list(sorted(cont.items()))[:n]:
        pares = ", ".join(f"{c}={v}" for c, v in zip(encabezado, fila))
        extra = f"  (x{veces})" if veces > 1 else ""
        print(f"      {etiqueta} {pares}{extra}")


def comparar_conteo(base_dir: Path, rama_dir: Path) -> list[str]:
    def mapa(ruta):
        if not ruta.exists():
            return {}
        with ruta.open(newline="", encoding="utf-8") as f:
            return {r["tabla"]: int(r["filas"]) for r in csv.DictReader(f)}

    b, r = mapa(base_dir / f"{CONTEO}.csv"), mapa(rama_dir / f"{CONTEO}.csv")
    lineas = []
    for t in sorted(set(b) | set(r)):
        if t not in b:
            lineas.append(f"      {t}: tabla nueva en rama ({r[t]} filas)")
        elif t not in r:
            lineas.append(f"      {t}: tabla no existe en rama (base {b[t]} filas)")
        elif b[t] != r[t]:
            lineas.append(f"      {t}: base {b[t]} → rama {r[t]} ({r[t] - b[t]:+d})")
    return lineas


def resumen_invariantes(ruta: Path) -> Counter:
    _, filas = leer(ruta, set())
    por_regla = Counter()
    for fila, n in filas.items():
        por_regla[fila[0]] += n
    return por_regla


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("salida", type=Path)
    ap.add_argument("--ignorar", action="append", default=[], metavar="tabla:columna")
    ap.add_argument("--muestra", type=int, default=5)
    args = ap.parse_args()

    ignorar: dict[str, set[str]] = defaultdict(set)
    for item in args.ignorar:
        tabla, _, col = item.partition(":")
        ignorar[tabla].add(col)

    base_dir, rama_dir = args.salida / "base", args.salida / "rama"
    dif_dir = args.salida / "diferencias"
    nombres = sorted({p.stem for p in base_dir.glob("*.csv")} | {p.stem for p in rama_dir.glob("*.csv")})

    hay_diferencias = False
    print()
    print(f"Comparación: {args.salida.name}")
    print("=" * 60)

    for nombre in nombres:
        if nombre == CONTEO:
            continue
        enc_b, filas_b = leer(base_dir / f"{nombre}.csv", ignorar[nombre])
        enc_r, filas_r = leer(rama_dir / f"{nombre}.csv", ignorar[nombre])
        encabezado = enc_b or enc_r
        if enc_b and enc_r and enc_b != enc_r:
            print(f"✗ {nombre}: columnas distintas entre base y rama")
            hay_diferencias = True
            continue

        solo_base, solo_rama = filas_b - filas_r, filas_r - filas_b
        nb, nr = sum(filas_b.values()), sum(filas_r.values())

        if nombre == INVARIANTES:
            continue  # se reporta aparte

        if not solo_base and not solo_rama:
            print(f"✓ {nombre}: idéntico ({nb} filas)")
            continue

        hay_diferencias = True
        print(f"✗ {nombre}: base {nb} filas, rama {nr} filas — "
              f"{sum(solo_base.values())} solo en base, {sum(solo_rama.values())} solo en rama")
        mostrar_muestra(encabezado, solo_base, "- base:", args.muestra)
        mostrar_muestra(encabezado, solo_rama, "+ rama:", args.muestra)
        escribir_diferencias(dif_dir / f"{nombre}.csv", encabezado, solo_base, solo_rama)

    # Conteo de filas por tabla (detecta escrituras fuera de las tablas cubiertas)
    lineas = comparar_conteo(base_dir, rama_dir)
    if lineas:
        hay_diferencias = True
        print(f"✗ conteo de filas: {len(lineas)} tabla(s) con distinto número de filas")
        print("\n".join(lineas))
    else:
        print("✓ conteo de filas: todas las tablas con el mismo número de filas")

    # Invariantes: se reportan por lado (pueden existir ya en el respaldo)
    print("-" * 60)
    print("Invariantes (violaciones encontradas en cada lado):")
    inv_b = resumen_invariantes(base_dir / f"{INVARIANTES}.csv")
    inv_r = resumen_invariantes(rama_dir / f"{INVARIANTES}.csv")
    reglas = sorted(set(inv_b) | set(inv_r))
    if not reglas:
        print("  ✓ ninguna violación en base ni en rama")
    for regla in reglas:
        marca = "=" if inv_b[regla] == inv_r[regla] else "≠"
        print(f"  {marca} {regla}: base {inv_b[regla]}, rama {inv_r[regla]}")
    enc_i, fb = leer(base_dir / f"{INVARIANTES}.csv", set())
    _, fr = leer(rama_dir / f"{INVARIANTES}.csv", set())
    if fb != fr:
        hay_diferencias = True
        escribir_diferencias(dif_dir / f"{INVARIANTES}.csv", enc_i, fb - fr, fr - fb)

    print("=" * 60)
    if hay_diferencias:
        print(f"RESULTADO: HAY DIFERENCIAS. Detalle completo en {dif_dir}")
        return 1
    print("RESULTADO: base y rama idénticas")
    return 0


if __name__ == "__main__":
    sys.exit(main())
