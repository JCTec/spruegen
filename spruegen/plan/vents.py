"""Venteo con aureola y salidas abiertas.

Al imprimir el extremo lejano del anillo queda arriba (lejos del stem); al colar el cilindro se invierte y queda
abajo: el metal recorre todo el anillo y termina ahí.

- rayos: cada uno sale de la cara interna en el canto lejano (pata paralela al eje del dedo, recortada con un
  cilindro coaxial r_interno + pen como los feeders, nunca toca la cara externa), sube `len_mm`, da la vuelta de 180°
  sobre el canto, baja por fuera de la pieza (a `halo_gap_mm` de su parte más ancha), sigue junto al stem y en la
  base se abre hacia afuera hasta salir por fuera del botón (`exit_margin_mm`), abierto en la superficie del
  cilindro: por ahí escapa el gas;
- aros que atan los rayos entre sí: la aureola (a la altura del canto de la pieza del lado de la base), uno a media
  bajada junto al stem y uno en la base que une las salidas. Nada de esto toca el árbol, y cada rayo queda
  sostenido de los dos lados (anillo y base).

Todo imprime con el stem en la placa y sin soportes (cada rayo arranca en la placa). La geometría está en `aureole`.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from spruegen.construct import sprues as build
from spruegen.detect.features import OuterGrid, angdist, plane_basis, probe
from spruegen.plan import aureole
from spruegen.plan.policy import SKIN_MARGIN_MM
from spruegen.schemas import Features, Profile, Sphere, Stem, Vent, VentPath

SHIFT_STEPS_DEG = [0, 3, -3, 6, -6, 10, -10, 15, -15, 20, -20]
FEEDER_SEP_DEG = 25.0  # un rayo no sale pegado al attach de un feeder
MIN_RAYS = 3  # con menos no se cierra la aureola
KNOT_FRAC = 0.7  # radio del nudo del codo / Ø del rayo
EXIT_SLOPE_DEG = 45.0  # apertura de la salida hacia afuera del botón
EXIT_STUB_MM = 1.5  # tramo vertical final: la salida apoya plana en la base


@dataclass
class VentPlan:
    legs: list[Vent] = field(default_factory=list)
    paths: list[VentPath] = field(default_factory=list)
    knots: list[Sphere] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def ray_angles(p: Profile, feeder_thetas: list[float], last_to_fill: list[dict] | None) -> list[float]:
    """Ángulos (frame de entrada, grados) de los rayos: repartidos parejos alrededor del canto lejano.

    En `auto` el primero apunta a donde el metal llega último; si no, al medio del hueco más grande entre feeders.
    """
    n = max(MIN_RAYS, p.vents.count)
    step = 360.0 / n
    if p.vents.mode == "auto" and last_to_fill:
        base = last_to_fill[0]["theta_deg"]
    elif feeder_thetas:
        ths = sorted(t % 360.0 for t in feeder_thetas)
        gaps = [((ths[(i + 1) % len(ths)] - ths[i]) % 360.0 or 360.0, ths[i]) for i in range(len(ths))]
        g, start = max(gaps)
        base = start + g / 2
    else:
        base = 0.0
    if feeder_thetas:
        # girar el abanico para que ningún rayo caiga sobre un feeder, lo menos posible lejos de `base`
        def clearance(rot: float) -> float:
            return min(abs((base + rot + k * step - f + 180.0) % 360.0 - 180.0)
                       for k in range(n) for f in feeder_thetas)

        rots = [r * 0.5 for r in range(-int(step), int(step) + 1)]  # ±step/2 en pasos de 0.5°
        ok = [r for r in rots if clearance(r) >= FEEDER_SEP_DEG]
        base += min(ok, key=abs) if ok else max(rots, key=clearance)
    return [(base + k * step) % 360.0 for k in range(n)]


class _Placer:
    """Pone la pata de cada rayo sobre la cara interna, junto al canto lejano local."""

    def __init__(self, ring_in, feats: Features, grid: OuterGrid | None, T: np.ndarray, p: Profile):
        self.ring, self.feats, self.grid, self.T, self.p = ring_in, feats, grid, T, p
        self.axis = np.array(feats.axis)
        self.c = np.array(feats.center)
        self.u, self.v = plane_basis(self.axis)
        self.hmax = float(((ring_in.vertices - self.c) @ self.axis).max())

    def leg(self, th: float) -> Vent | None:
        vc = self.p.vents
        # canto lejano local: bajando desde arriba, primera altura con cara interna sólida
        # (el tope global puede ser una cabeza/garras, no el shank)
        found = None
        for h_try in np.arange(self.hmax - 0.3, 0.0, -0.2):
            r1, r2, n = probe(self.ring, self.feats, th, float(h_try))
            if n >= 2 and np.isfinite(r2) and (r2 - r1) >= vc.pen_mm + SKIN_MARGIN_MM:
                found = (float(h_try), r1, r2)
                break
        if found is None:
            return None
        h_edge, r1, r2 = found
        h_edge += 0.2
        d = math.cos(th) * self.u + math.sin(th) * self.v
        r_ax = r1 - vc.d_mm / 2 + vc.pen_mm
        base_in = self.c + (h_edge - vc.overlap_mm) * self.axis + r_ax * d
        top_in = self.c + (h_edge + vc.len_mm) * self.axis + r_ax * d
        Rm, t = self.T[:3, :3], self.T[:3, 3]
        vent = Vent(
            base=(Rm @ base_in + t).tolist(),
            top=(Rm @ top_in + t).tolist(),
            d_mm=vc.d_mm,
            clip_r_mm=r1 + vc.pen_mm,
            theta_deg=math.degrees(th),
            attach_thickness_mm=float(r2 - r1),
        )
        if self.grid is not None and "outer_surface" in self.p.keepout:
            rod = build.build_vent(vent)
            rod.apply_transform(np.linalg.inv(self.T))
            if self.grid.min_clearance(rod) < SKIN_MARGIN_MM:
                return None
        return vent


def _place_legs(pl: _Placer, p: Profile, feeder_thetas, last_to_fill, warnings) -> list[Vent]:
    angles = ray_angles(p, feeder_thetas, last_to_fill)
    min_sep = math.radians(0.5 * 360.0 / len(angles))
    legs: list[Vent] = []
    for tgt in angles:
        for dth in SHIFT_STEPS_DEG:
            th = math.radians(tgt + dth)
            if any(float(angdist(th, math.radians(f))) < math.radians(FEEDER_SEP_DEG) for f in feeder_thetas):
                continue
            if any(float(angdist(th, math.radians(lg.theta_deg))) < min_sep for lg in legs):
                continue
            lg = pl.leg(th)
            if lg is not None:
                legs.append(lg)
                break
        else:
            warnings.append(f"no se pudo poner varilla cerca de theta={tgt:.0f}° (canto delgado o pegado a un feeder)")
    return legs


def _with_top(v: Vent, z: float) -> Vent:
    return v.model_copy(update={"top": [v.top[0], v.top[1], float(z)]})


def _max_z(legs: list[Vent], paths: list[VentPath], knots: list[Sphere]) -> float:
    zs = [lg.top[2] for lg in legs]
    zs += [pt[2] + pa.d_mm / 2 for pa in paths for pt in pa.points]
    zs += [k.center[2] + k.r_mm for k in knots]
    return max(zs)


def _gaps_deg(dirs: list[np.ndarray]) -> list[float]:
    th = sorted(math.degrees(math.atan2(dv[1], dv[0])) % 360.0 for dv in dirs)
    return [((th[(i + 1) % len(th)] - th[i]) % 360.0) or 360.0 for i in range(len(th))]


def _wedge_top(v: np.ndarray, d: np.ndarray, half_w: float, r_from: float) -> float:
    """z máx. del anillo en la franja del plano radial de dirección d (ancho ±half_w), desde r_from hacia afuera."""
    along = v[:, :2] @ d[:2]
    across = np.abs(v[:, 0] * d[1] - v[:, 1] * d[0])
    sel = (across <= half_w) & (along >= r_from)
    return float(v[sel, 2].max()) if sel.any() else -math.inf


def _build_aureole(legs: list[Vent], ring_job_v: np.ndarray, p: Profile) -> VentPlan:
    vc = p.vents
    d, hd = vc.d_mm, vc.halo_d_mm
    warnings: list[str] = []
    r_out = float(np.hypot(ring_job_v[:, 0], ring_job_v[:, 1]).max())  # lo más ancho de la pieza (cabeza incluida)
    r_h = r_out + vc.halo_gap_mm + hd / 2  # radio de la bajada por fuera y de la aureola
    z_foot = float(ring_job_v[:, 2].min())  # aureola a la altura del canto del lado de la base
    dirs = [np.array([lg.top[0], lg.top[1], 0.0]) / math.hypot(lg.top[0], lg.top[1]) for lg in legs]
    r_legs = [math.hypot(lg.top[0], lg.top[1]) for lg in legs]
    # arranque de la vuelta, común a todos: sobre la punta natural de cada pata y con la vuelta libre del canto
    z_turn = max(
        max(lg.top[2], _wedge_top(ring_job_v, dv, d / 2 + vc.clearance_mm + 0.3, r + d / 2) + vc.clearance_mm + d / 2)
        for lg, dv, r in zip(legs, dirs, r_legs)
    )
    # salidas: abiertas en la base (z=0), por fuera del botón; la apertura va a 45°, o más plana si el stem es corto
    exit_r = max(p.button_d_mm / 2 + vc.exit_margin_mm + d / 2, r_h)
    exit_deg = EXIT_SLOPE_DEG
    if exit_r > r_h:
        room = z_foot - EXIT_STUB_MM - hd  # la apertura empieza por debajo de la aureola
        if room <= 0:
            return VentPlan(warnings=["salidas: no hay altura bajo la pieza para abrirlas por fuera del botón"])
        exit_deg = min(EXIT_SLOPE_DEG, math.degrees(math.atan(room / (exit_r - r_h))))
        if exit_deg < vc.min_slope_deg:
            warnings.append(f"salidas: la apertura queda más plana que {vc.min_slope_deg:.0f}° (stem muy corto)")
    out_legs, paths, knots, anchors = [], [], [], []
    for lg, dv in zip(legs, dirs):
        leg = _with_top(lg, z_turn)
        out_legs.append(leg)
        paths.append(aureole.ray(leg.top, r_h, z_foot, d, vc.min_slope_deg, exit_r, exit_deg, EXIT_STUB_MM))
        knots.append(Sphere(center=list(leg.top), r_mm=KNOT_FRAC * d, role="vent_knot"))
        anchors.append((r_h * dv + np.array([0.0, 0.0, z_foot])).tolist())
    if len(anchors) >= 2:
        paths.insert(0, aureole.halo(anchors, vc.min_slope_deg, hd))
        # aro del medio: a media bajada junto al stem, entre la apertura de las salidas y la aureola, arqueado
        # entre rayos; su pico no debe llegar a la aureola
        rise = max(aureole.arch_rise(r_h, g, vc.min_slope_deg) for g in _gaps_deg(dirs))
        z_lo = EXIT_STUB_MM + math.tan(math.radians(exit_deg)) * (exit_r - r_h) + hd  # sobre la apertura
        z_hi = z_foot - hd - rise  # el pico queda bajo la aureola
        if z_hi - z_lo >= hd:
            z_mid = (z_lo + z_hi) / 2
            paths.insert(1, aureole.halo([(r_h * dv + np.array([0.0, 0.0, z_mid])).tolist() for dv in dirs],
                                         vc.min_slope_deg, hd, role="halo_mid"))
        else:
            warnings.append("aro del medio omitido: no hay altura entre la pieza y la base")
        # aro de las salidas: apoyado en la base, une los pies de los rayos
        paths.insert(2 if paths[1].role == "halo_mid" else 1, aureole.base_ring(exit_r, hd))
    slope = min(vc.min_slope_deg, exit_deg)  # la apertura ya avisó arriba si es más plana
    warnings += [f"varillas: {b}" for b in aureole.self_supporting(paths, slope)]
    return VentPlan(legs=out_legs, paths=paths, knots=knots, warnings=warnings)


def plan_vents(ring_in, feats: Features, grid: OuterGrid | None, T: np.ndarray, p: Profile,
               feeder_thetas: list[float], last_to_fill: list[dict] | None,
               stem: Stem | None = None) -> VentPlan:
    vc = p.vents
    if vc.mode == "off":
        return VentPlan()
    warnings: list[str] = []
    if vc.count < MIN_RAYS:
        warnings.append(f"la aureola necesita al menos {MIN_RAYS} rayos; se usan {MIN_RAYS}")
    legs = _place_legs(_Placer(ring_in, feats, grid, T, p), p, feeder_thetas, last_to_fill, warnings)
    if not legs:
        return VentPlan(warnings=warnings)
    ring_job_v = ring_in.vertices @ T[:3, :3].T + T[:3, 3]
    plan = _build_aureole(legs, ring_job_v, p)
    plan.warnings = warnings + plan.warnings
    top_limit = (stem.h_mm + p.ring_space_mm) if stem is not None else math.inf
    if _max_z(plan.legs, plan.paths, plan.knots) > top_limit:
        need = _max_z(plan.legs, plan.paths, plan.knots) - (stem.h_mm if stem is not None else 0.0)
        return VentPlan(warnings=warnings + [
            f"la aureola no cabe en ring_space_mm (necesita {need:.1f} mm > {p.ring_space_mm:g}); sin varillas"
        ])
    return plan
