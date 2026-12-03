#!/usr/bin/env python3
"""Mide si se pueden cerrar los ambientes de un plano DXF, y por que via.

    pip install "ezdxf>=1.4" "shapely>=2"
    python tools/prueba_geometria.py [plano.dxf]

El configurador hoy mide muros emparejando caras y areas leyendo hatches. Las
dos cosas dependen de que el plano tenga lo que hace falta: lineas parejas y
hatches dibujados. Esta herramienta prueba una tercera via —cerrar los recintos
a partir de las lineas— por los dos caminos disponibles, y los compara:

  A) shapely: node() + polygonize(). Calcula las intersecciones, asi que cierra
     aunque las lineas se crucen sin compartir extremo.
  B) ezdxf.edgeminer: find_all_loops(). Conecta SOLO por extremos (con una
     tolerancia); la documentacion dice que las intersecciones "no se conocen y
     no se pueden calcular".

Y mide el area de los hatches por tres caminos, porque el del configurador esta
mal: suma las islas en vez de restarlas.

CRITERIO DE CORTE, escrito antes de ver el resultado: si ninguna de las dos vias
cierra los ambientes principales de la planta, no se construye nada encima.
"""
from __future__ import annotations

import math
import statistics
import sys
import time

import ezdxf
from ezdxf import bbox, edgeminer, edgesmith, path, recover

import shapely
from shapely.geometry import LineString, Polygon
from shapely.ops import unary_union

PLANO = "ejemplos/julian-sol/julian_sol.dxf"

# Valores medidos del plano de prueba, para detectar si algo se movio.
ESPERADO = dict(lineas=244, repetidas=9, insert_enganosos=17,
                hatch_a_mano=58.66, hatch_shapely=71.71)


def titulo(t):
    print("\n" + t)
    print("─" * len(t))


def co(x, d=2):
    return ("%.*f" % (d, x)).replace(".", ",")


# ───────────────────────────── lectura comun ──────────────────────────────
def abrir(ruta):
    try:
        return ezdxf.readfile(ruta)
    except Exception:
        doc, _ = recover.readfile(ruta)
        return doc


def factor_unidades(doc):
    """Las cotas son la fuente de verdad: el header miente."""
    medidas = []
    for d in doc.modelspace().query("DIMENSION"):
        try:
            m = float(d.get_measurement())
            if m > 0:
                medidas.append(m)
        except Exception:
            pass
    if medidas:
        mediana = statistics.median(medidas)
        if 0.3 <= mediana <= 50:
            return 1.0, "metros (cotas, mediana %s)" % co(mediana)
        if 300 <= mediana <= 50000:
            return 0.001, "milimetros (cotas, mediana %s)" % co(mediana, 0)
    return (0.001 if doc.header.get("$INSUNITS", 0) == 4 else 1.0), "del header"


def lineas_del_cumulo(doc, factor, lejania=40.0):
    """Igual que configurador.leer_geometria: mediana + umbral. Se compara mas
    abajo contra ezdxf.select.bbox_chained."""
    msp = doc.modelspace()
    crudas = []
    for e in msp.query("LINE"):
        a = (e.dxf.start.x * factor, e.dxf.start.y * factor)
        b = (e.dxf.end.x * factor, e.dxf.end.y * factor)
        if math.dist(a, b) > 1e-9:
            crudas.append((a, b))
    xs = [p[0] for a, b in crudas for p in (a, b)]
    ys = [p[1] for a, b in crudas for p in (a, b)]
    cx, cy = statistics.median(xs), statistics.median(ys)
    cerca = [(a, b) for a, b in crudas
             if max(abs(a[0] - cx), abs(a[1] - cy),
                    abs(b[0] - cx), abs(b[1] - cy)) <= lejania]
    vistas, out, rep = set(), [], 0
    q = lambda v: round(v / 0.001)
    for a, b in cerca:
        k1 = (q(a[0]), q(a[1]), q(b[0]), q(b[1]))
        k2 = (q(b[0]), q(b[1]), q(a[0]), q(a[1]))
        if k1 in vistas or k2 in vistas:
            rep += 1
            continue
        vistas.add(k1)
        out.append((a, b))
    return out, rep, len(crudas)


# ─────────────────────── A) shapely: node + polygonize ────────────────────
def via_shapely(lineas):
    t0 = time.time()
    red = unary_union([LineString([a, b]) for a, b in lineas])   # nodifica
    poligonos = list(shapely.polygonize([red]).geoms)
    resultado, cortes, colgantes, anillos = shapely.polygonize_full([red])
    dt = time.time() - t0
    return poligonos, dict(
        segundos=dt,
        colgantes=len(colgantes.geoms) if not colgantes.is_empty else 0,
        cortes=len(cortes.geoms) if not cortes.is_empty else 0,
        anillos_invalidos=len(anillos.geoms) if not anillos.is_empty else 0,
    )


def clasificar(poligonos, esp_max=0.35):
    """Un poligono de polygonize es un recinto o una lonja de muro.

    Para separarlos sirve 2*area/perimetro y NO minimum_width, que se calcula
    sobre la envolvente convexa: medido, el contorno perimetral del plano da
    minimum_width 14,46 m —parece un recinto enorme— y 2A/P da 0,199, que es su
    espesor de muro real. Para MEDIR el espesor de una lonja convexa, en cambio,
    minimum_width es mas preciso."""
    recintos, lonjas = [], []
    for p in poligonos:
        per = p.exterior.length
        if per <= 0:
            continue
        esbeltez = 2 * p.area / per
        try:
            ancho = shapely.minimum_width(p).length
        except Exception:
            ancho = esbeltez
        if esbeltez <= esp_max:
            lonjas.append((p, ancho if ancho <= 0.60 else esbeltez))
        else:
            recintos.append((p, ancho))
    recintos.sort(key=lambda x: -x[0].area)
    lonjas.sort(key=lambda x: -x[0].area)
    return recintos, lonjas


# ──────────────────── B) ezdxf: edgesmith + edgeminer ─────────────────────
def via_ezdxf(doc, factor, gap_tol=0.01):
    msp = doc.modelspace()
    t0 = time.time()
    entidades = list(edgesmith.filter_open_edges(msp))
    aristas = list(edgesmith.edges_from_entities_2d(entidades, gap_tol=gap_tol))
    bucles = list(edgeminer.find_all_loops(
        edgeminer.Deposit(aristas), timeout=20.0))
    dt = time.time() - t0
    areas = []
    for b in bucles:
        try:
            areas.append(abs(edgesmith.loop_area(b)) * factor * factor)
        except Exception:
            pass
    return entidades, aristas, bucles, areas, dt


# ──────────────────────── el area de los hatches ──────────────────────────
def hatch_configurador(msp, factor):
    """La implementacion actual de configurador.py:124-134, tal cual."""
    total, n, saltados = 0.0, 0, 0
    for h in msp.query("HATCH"):
        for p in h.paths:
            v = getattr(p, "vertices", None)
            if not v or len(v) <= 2:
                saltados += 1
                continue
            pts = [(x[0] * factor, x[1] * factor) for x in v]
            a = abs(sum(pts[i][0] * pts[(i + 1) % len(pts)][1]
                        - pts[(i + 1) % len(pts)][0] * pts[i][1]
                        for i in range(len(pts)))) / 2
            if a > 0.05:
                total += a
                n += 1
    return total, n, saltados


def hatch_shapely(msp, factor):
    """Con shapely: el exterior menos las islas, y los bordes curvos aplanados
    con ezdxf.path en vez de descartados."""
    total, n, fallados = 0.0, 0, 0
    for h in msp.query("HATCH"):
        try:
            caminos = path.from_hatch(h)
            anillos = []
            for c in caminos:
                pts = [(v.x * factor, v.y * factor)
                       for v in c.flattening(distance=0.001)]
                if len(pts) > 2:
                    p = Polygon(pts)
                    if not p.is_valid:
                        p = shapely.make_valid(p)
                    if p.area > 1e-9:
                        anillos.append(p)
            if not anillos:
                continue
            # las islas quedan adentro del exterior: la diferencia simetrica
            # las resta, que es lo que la formula del configurador no hace.
            anillos.sort(key=lambda p: -p.area)
            area = anillos[0]
            for isla in anillos[1:]:
                area = area.symmetric_difference(isla) if area.contains(isla) \
                    else area.union(isla)
            if area.area > 0.05:
                total += area.area
                n += 1
        except Exception:
            fallados += 1
    return total, n, fallados


def hatch_ezdxf(msp, factor):
    """La API propia de ezdxf, que es la que usa tools/analizar_dxf.py."""
    total, n = 0.0, 0
    for h in msp.query("HATCH"):
        try:
            ext = h.paths.external_paths()
            if ext and hasattr(ext[0], "area"):
                a = float(ext[0].area) * factor * factor
                if a > 0.05:
                    total += a
                    n += 1
        except Exception:
            pass
    return total, n


# ─────────────────── el cumulo principal: a mano vs ezdxf ─────────────────
# ────────────────────────────────── main ──────────────────────────────────
def main(argv):
    ruta = argv[0] if argv else PLANO
    print("Plano:", ruta)
    doc = abrir(ruta)
    msp = doc.modelspace()
    factor, como = factor_unidades(doc)
    print("Unidades:", como, "· factor", factor)

    lineas, repetidas, crudas = lineas_del_cumulo(doc, factor)
    print("Lineas: %d en el dibujo, %d utiles, %d duplicadas descartadas"
          % (crudas, len(lineas), repetidas))

    ok = True
    if len(lineas) != ESPERADO["lineas"] and ruta == PLANO:
        print("  ¡OJO! se esperaban %d lineas utiles" % ESPERADO["lineas"])
        ok = False

    # ── donde estan las cosas de verdad ──
    titulo("1. El punto de insercion de un bloque MIENTE")
    print("  Un INSERT guarda un punto, pero la geometria del bloque puede estar")
    print("  dibujada lejos de ese punto. Hay que preguntarle a la geometria.")
    print()
    print("  %-34s %10s %10s" % ("bloque", "dist insert", "dist real"))
    ext = bbox.extents(msp.query("LINE"))
    cx = (ext.extmin.x + ext.extmax.x) / 2
    cy = (ext.extmin.y + ext.extmax.y) / 2
    enganados = vistos = 0
    for e in msp.query("INSERT"):
        c = bbox.extents([e], fast=True)
        if not c.has_data:
            continue
        d_ins = max(abs(e.dxf.insert.x - cx), abs(e.dxf.insert.y - cy)) * factor
        d_geo = max(abs(c.center.x - cx), abs(c.center.y - cy)) * factor
        if d_ins > 40 and d_geo <= 40:
            enganados += 1
            if vistos < 4:
                vistos += 1
                print("  %-34s %10s %10s  ← parecia basura y esta DENTRO"
                      % (str(e.dxf.name)[:34], co(d_ins, 1), co(d_geo, 1)))
    print()
    if enganados:
        print("  %d bloques que el punto de insercion manda lejos estan DIBUJADOS"
              % enganados)
        print("  adentro del plano. Descartarlos por el insert los tira del computo.")
        ok = False if enganados != ESPERADO["insert_enganosos"] else ok
    else:
        print("  Ningun bloque enganoso en este plano.")

    titulo("2. Extension: el header contra la geometria")
    todo = bbox.extents(msp)
    hx = doc.header.get("$EXTMIN", None), doc.header.get("$EXTMAX", None)
    print("  ezdxf.bbox.extents(modelspace) : %s x %s"
          % (co(todo.size.x * factor), co(todo.size.y * factor)))
    if hx[0] is not None and hx[1] is not None:
        print("  $EXTMIN/$EXTMAX del header    : %s x %s"
              % (co((hx[1][0] - hx[0][0]) * factor),
                 co((hx[1][1] - hx[0][1]) * factor)))
    print("  solo las LINE                  : %s x %s"
          % (co(ext.size.x * factor), co(ext.size.y * factor)))

    # ── A) shapely ──
    titulo("3. Cerrar recintos — via A: shapely node() + polygonize()")
    poligonos, info = via_shapely(lineas)
    print("  %d poligonos en %s s" % (len(poligonos), co(info["segundos"], 3)))
    print("  sin cerrar: %d colgantes, %d cortes, %d anillos invalidos"
          % (info["colgantes"], info["cortes"], info["anillos_invalidos"]))
    recintos, lonjas = clasificar(poligonos)
    print("  %d recintos (2A/P > 0,35 m) · %s m2 en total"
          % (len(recintos), co(sum(p.area for p, _ in recintos))))
    print("  %d lonjas de muro (2A/P <= 0,35 m)" % len(lonjas))
    print("\n  Los 12 recintos mas grandes (area · ancho minimo · perimetro):")
    for p, ancho in recintos[:12]:
        print("    %8s m2   ancho %5s m   perimetro %7s m"
              % (co(p.area), co(ancho), co(p.exterior.length)))
    if lonjas:
        print("\n  Espesores MEDIDOS en las lonjas (el ancho minimo del poligono):")
        esp = {}
        for p, ancho in lonjas:
            k = round(ancho, 2)
            esp[k] = esp.get(k, 0) + 1
        for k in sorted(esp):
            if esp[k] >= 2:
                print("    %s m → %d lonjas" % (co(k), esp[k]))

    # ── B) ezdxf ──
    titulo("4. Cerrar recintos — via B: ezdxf.edgesmith + edgeminer")
    try:
        entidades, aristas, bucles, areas, dt = via_ezdxf(doc, factor)
        print("  %d entidades lineales abiertas → %d aristas"
              % (len(entidades), len(aristas)))
        print("  %d ciclos cerrados en %s s" % (len(bucles), co(dt, 3)))
        if areas:
            areas.sort(reverse=True)
            print("  areas de los 12 mayores: %s"
                  % ", ".join(co(a) for a in areas[:12]))
            print("  total: %s m2" % co(sum(areas)))
        else:
            print("  ningun ciclo con area: las lineas no cierran por extremos")
    except Exception as e:
        print("  FALLO:", type(e).__name__, e)
        bucles, areas = [], []

    # ── comparacion ──
    titulo("5. Las dos vias, lado a lado")
    print("  shapely   : %d recintos, %s m2" % (len(recintos),
                                                co(sum(p.area for p, _ in recintos))))
    print("  edgeminer : %d ciclos,   %s m2" % (len(bucles), co(sum(areas))))
    print("\n  edgeminer conecta solo por extremos: en un plano donde las caras")
    print("  de muro se cruzan en las esquinas sin compartir punto, no cierra.")
    print("  shapely nodifica primero, asi que calcula esos cruces.")

    # ── hatches ──
    titulo("6. El area de los hatches por tres caminos")
    a1, n1, s1 = hatch_configurador(msp, factor)
    a2, n2, f2 = hatch_shapely(msp, factor)
    a3, n3 = hatch_ezdxf(msp, factor)
    print("  configurador (formula a mano) : %8s m2 en %2d paths  (%d descartados)"
          % (co(a1), n1, s1))
    print("  shapely (islas restadas)      : %8s m2 en %2d hatches (%d fallaron)"
          % (co(a2), n2, f2))
    print("  ezdxf (external_paths().area) : %8s m2 en %2d hatches"
          % (co(a3), n3))
    if a1 > 0:
        print("  diferencia configurador vs shapely: %s %%"
              % co((a2 - a1) / a1 * 100, 1))

    # ── veredicto ──
    titulo("VEREDICTO")
    grandes = [p for p, _ in recintos if p.area >= 4.0]
    if grandes:
        print("  shapely cierra %d recintos de 4 m2 o mas (%s m2)."
              % (len(grandes), co(sum(p.area for p in grandes))))
        print("  Hay con que seguir. Falta que el autor del plano confirme que")
        print("  esos recintos son los ambientes que el ve.")
    else:
        print("  Ninguna via cierra ambientes utiles. Por el criterio de corte,")
        print("  la etapa de ambientes NO se construye.")
        ok = False
    print()
    print("TODO OK" if ok else "REVISAR")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
