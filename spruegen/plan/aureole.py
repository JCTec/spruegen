"""Geometría del venteo con aureola (frame del job: eje del dedo = +Z por el origen, stem abajo, base en z=0).

Cada rayo sale de la cara interna en el canto lejano (donde el metal llega último), da la vuelta de 180° por encima
del canto, baja por fuera de la pieza, sigue junto al stem hasta la base y ahí se abre hacia afuera para salir por
fuera del botón: la salida queda abierta en la superficie del cilindro. La aureola, un aro a la altura del canto del
lado de la base, une los rayos. Al colar el cilindro va invertido: los rayos salen del fondo de la pieza y suben
hasta la superficie, donde escapa el gas. Ni los rayos ni la aureola tocan el árbol.

Se imprime con el stem en la placa y sin soportes: cada rayo arranca en la placa (su salida), la apertura sube hacia
adentro con pendiente >= 45°, la vuelta es una ojiva (cada lado >= `slope_deg`) y la aureola es arqueada entre rayos.
Funciones puras (sin mallas ni I/O) para poder testearlas solas.
"""

from __future__ import annotations

import itertools
import math

import numpy as np

from spruegen.schemas import VentPath

HALO_STEP_DEG = 4.0
MAX_GAP_DEG = 181.0  # rayos opuestos (180°) siguen cerrando la aureola
EPS_SLOPE = 1e-6


def _polar(p) -> tuple[float, float]:
    return math.hypot(p[0], p[1]), math.atan2(p[1], p[0])


def arch_rise(r_mm: float, gap_deg: float, slope_deg: float) -> float:
    """Cuánto sube el pico de un arco de la aureola entre dos rayos a radio r separados gap_deg."""
    return math.tan(math.radians(slope_deg)) * r_mm * math.radians(gap_deg) / 2


def halo(anchors: list, slope_deg: float, d_mm: float, max_gap_deg: float = MAX_GAP_DEG,
         role: str = "halo") -> VentPath:
    """Aureola que pasa por las anclas (puntas de los rayos).

    Entre anclas consecutivas (por ángulo) sigue el círculo con dos rampas de pendiente `slope_deg` que se juntan
    en un pico. Si los rayos quedan todos de un lado (un hueco > `max_gap_deg`), no da la vuelta larga: queda abierta
    en ese hueco.
    """
    if len(anchors) < 2:
        raise ValueError("la aureola necesita al menos 2 rayos")
    k = math.tan(math.radians(slope_deg))
    pol = sorted((_polar(a) + (float(a[2]),) for a in anchors), key=lambda x: x[1])
    n = len(pol)
    gaps = [(pol[(i + 1) % n][1] - pol[i][1]) % (2 * math.pi) or 2 * math.pi for i in range(n)]
    i_big = int(np.argmax(gaps))
    closed = math.degrees(gaps[i_big]) <= max_gap_deg
    if not closed:
        pol = pol[i_big + 1:] + pol[:i_big + 1]  # empieza justo después del hueco grande
    pts: list[list[float]] = []
    for i in range(n if closed else n - 1):
        ra, pa, za = pol[i]
        rb, pb, zb = pol[(i + 1) % n]
        gap = (pb - pa) % (2 * math.pi) or 2 * math.pi
        L = max(ra, rb) * gap + abs(rb - ra)  # cota del largo horizontal (así la pendiente nunca queda por debajo)
        if abs(za - zb) > 0.9 * k * L:
            raise ValueError("rayos a alturas muy distintas para una aureola autoportante")
        steps = max(4, math.ceil(math.degrees(gap) / HALO_STEP_DEG))
        # pico exacto; las muestras muy cercanas al pico se omiten (un tramo más corto que el radio del tubo
        # cruzaría el inglete del pico)
        t_pk = 0.5 + (zb - za) / (2 * k * L)
        near = max(d_mm, 0.8) / L
        ts = [j / steps for j in range(steps)]  # el ancla b la agrega el siguiente tramo
        ts = [t for t in ts if t == 0 or abs(t - t_pk) >= near] + ([t_pk] if 0 < t_pk < 1 else [])
        for t in sorted(ts):
            phi = pa + gap * t
            r = ra + (rb - ra) * t
            z = min(za + k * L * t, zb + k * L * (1 - t))
            pts.append([r * math.cos(phi), r * math.sin(phi), z])
    if not closed:
        r, ph, z = pol[-1]
        pts.append([r * math.cos(ph), r * math.sin(ph), z])
    return VentPath(role=role, points=pts, d_mm=d_mm, closed=closed)


def ray(leg_top, r_ret: float, z_foot: float, d_mm: float, slope_deg: float,
        exit_r: float | None = None, exit_slope_deg: float = 45.0, exit_stub_mm: float = 1.5) -> VentPath:
    """Rayo: desde la punta de la pata (sobre el canto lejano) vuelta de 180° hacia afuera y bajada vertical por fuera.

    La vuelta es una ojiva en el plano radial: dos arcos de radio rho (la mitad del ancho de la vuelta) mientras su
    pendiente sea >= slope, y dos rampas rectas a `slope_deg` que se juntan en el pico. Baja a radio `r_ret` hasta
    `z_foot` (la aureola). Con `exit_r`, sigue bajando y se abre hacia afuera (a `exit_slope_deg`) hasta la salida:
    un tramo vertical de `exit_stub_mm` que termina plano en z=0 (la base / la superficie del cilindro).
    """
    t = np.asarray(leg_top, float)
    r_leg = math.hypot(t[0], t[1])
    d = np.array([t[0] / r_leg, t[1] / r_leg, 0.0])
    up = np.array([0.0, 0.0, 1.0])
    rho = (r_ret - r_leg) / 2
    if rho <= d_mm / 2:
        raise ValueError("la vuelta del rayo es más angosta que el rayo")
    c = (r_leg + rho) * d + t[2] * up
    f1 = math.pi / 2 - math.radians(slope_deg)  # hasta acá la pendiente del arco es >= slope
    fs = np.linspace(0.0, f1, max(3, math.ceil(math.degrees(f1) / 10)))
    rise = [c + rho * (-math.cos(f) * d + math.sin(f) * up) for f in fs]
    x1, z1 = -rho * math.cos(f1), rho * math.sin(f1)
    peak = c + (z1 + math.tan(math.radians(slope_deg)) * (-x1)) * up
    fall = [c + rho * (math.cos(f) * d + math.sin(f) * up) for f in fs[::-1]]
    pts = [*rise, peak, *fall, r_ret * d + z_foot * up]
    flat = False
    if exit_r is not None:
        z_stub = exit_stub_mm
        z_flare = z_stub + math.tan(math.radians(exit_slope_deg)) * (exit_r - r_ret)
        if z_flare >= z_foot:
            raise ValueError("no hay altura para abrir la salida por fuera del botón")
        pts += [r_ret * d + z_flare * up, exit_r * d + z_stub * up, exit_r * d]
        flat = True
    return VentPath(role="ray", points=[[float(x) for x in q] for q in pts], d_mm=d_mm, flat_end=flat)


def base_ring(r_mm: float, d_mm: float, step_deg: float = HALO_STEP_DEG) -> VentPath:
    """Aro plano apoyado en la base (z=0): une las salidas. Su parte de abajo toca la placa al imprimir."""
    n = max(12, math.ceil(360.0 / step_deg))
    pts = [[r_mm * math.cos(2 * math.pi * i / n), r_mm * math.sin(2 * math.pi * i / n), d_mm / 2] for i in range(n)]
    return VentPath(role="halo_base", points=pts, d_mm=d_mm, closed=True)


def self_supporting(paths: list[VentPath], slope_deg: float) -> list[str]:
    """Tramos que se imprimirían en el aire: pendiente menor a `slope_deg` (los verticales y lo apoyado en la base
    sí valen)."""
    k = math.tan(math.radians(slope_deg))
    bad = []
    for p in paths:
        pts = np.asarray(p.points, float)
        if pts[:, 2].max() <= p.d_mm / 2 + 1e-6:  # apoyado en la placa
            continue
        segs = list(itertools.pairwise(pts))
        if p.closed:
            segs.append((pts[-1], pts[0]))
        for a, b in segs:
            dxy = float(np.hypot(*(b - a)[:2]))
            if dxy > 1e-9 and abs(float(b[2] - a[2])) < k * dxy - EPS_SLOPE * max(1.0, dxy):
                bad.append(f"{p.role}: tramo con pendiente {math.degrees(math.atan2(abs(b[2] - a[2]), dxy)):.0f}° "
                           f"< {slope_deg:.0f}° en z={min(a[2], b[2]):.1f} mm")
                break
    return bad
