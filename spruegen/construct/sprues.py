"""Construye las mallas separadas (stem, feeders, troncos, nudos, varillas) y exporta previews sin unir."""

from __future__ import annotations

import itertools
import math
from pathlib import Path

import manifold3d
import numpy as np
import trimesh

from spruegen.mesh import io
from spruegen.schemas import Branch, Feeder, Hub, Sphere, Stem, Vent, VentPath

STEM_SECTIONS = 48
FEEDER_SECTIONS = 32
VENT_SECTIONS = 24
TUBE_SECTIONS = 24  # lados del tubo barrido (aro, grapas, rayos, retorno)
SPHERE_SUBDIV = 3
CLIP_SECTIONS = 256


def build_stem(stem: Stem) -> trimesh.Trimesh:
    m = trimesh.creation.cylinder(radius=stem.d_mm / 2, height=stem.h_mm, sections=STEM_SECTIONS)
    m.apply_translation(np.array(stem.origin) + [0.0, 0.0, stem.h_mm / 2])  # base en z=0
    return m


def build_feeder(feeder: Feeder) -> trimesh.Trimesh:
    return trimesh.creation.cylinder(
        radius=feeder.d_mm / 2, segment=np.array([feeder.start, feeder.end]), sections=FEEDER_SECTIONS
    )


def build_fillet(s: Sphere) -> trimesh.Trimesh:
    m = trimesh.creation.icosphere(subdivisions=SPHERE_SUBDIV, radius=s.r_mm)
    m.apply_translation(s.center)
    return m


def _clip_cylinder(r: float, z0: float, z1: float) -> trimesh.Trimesh:
    clip = trimesh.creation.cylinder(radius=r, height=z1 - z0, sections=CLIP_SECTIONS)
    clip.apply_translation([0.0, 0.0, (z0 + z1) / 2])
    return clip


def _clip_to_radius(parts: list[trimesh.Trimesh], r: float) -> trimesh.Trimesh:
    top = max(float(m.bounds[1, 2]) for m in parts) + 1.0
    bot = min(float(m.bounds[0, 2]) for m in parts) - 1.0
    joined = trimesh.boolean.union(parts, engine="manifold") if len(parts) > 1 else parts[0]
    return trimesh.boolean.intersection([joined, _clip_cylinder(r, bot, top)], engine="manifold")


def build_ring_join(feeder: Feeder, fillets: list[Sphere] | None = None) -> trimesh.Trimesh:
    """Feeder + filete del lado del anillo, recortados por el cilindro r=clip_r (penetración acotada)."""
    parts = [build_feeder(feeder)]
    if feeder.ring_fillet is not None:
        parts.append(build_fillet(feeder.ring_fillet))
    elif fillets:  # compatibilidad: filete del anillo en la lista global
        parts += [build_fillet(s) for s in fillets if s.role == "ring_join"]
    return _clip_to_radius(parts, feeder.clip_r_mm)


def build_branch(b: Branch) -> trimesh.Trimesh:
    return trimesh.creation.cylinder(radius=b.d_mm / 2, segment=np.array([b.start, b.end]), sections=FEEDER_SECTIONS)


def build_vent(v: Vent) -> trimesh.Trimesh:
    rod = trimesh.creation.cylinder(radius=v.d_mm / 2, segment=np.array([v.base, v.top]), sections=VENT_SECTIONS)
    return _clip_to_radius([rod], v.clip_r_mm)


def _manifold_to_trimesh(man: manifold3d.Manifold, process: bool = True) -> trimesh.Trimesh:
    out = man.to_mesh()
    return trimesh.Trimesh(vertices=np.asarray(out.vert_properties)[:, :3], faces=out.tri_verts, process=process)


def _perp(t: np.ndarray) -> np.ndarray:
    ref = np.array([0.0, 0.0, 1.0]) if abs(t[2]) < 0.9 else np.array([1.0, 0.0, 0.0])
    n = np.cross(t, ref)
    return n / np.linalg.norm(n)


def _rotate(v: np.ndarray, axis: np.ndarray, ang: float) -> np.ndarray:
    """Rodrigues."""
    return v * math.cos(ang) + np.cross(axis, v) * math.sin(ang) + axis * np.dot(axis, v) * (1 - math.cos(ang))


def _transport(n: np.ndarray, t0: np.ndarray, t1: np.ndarray) -> np.ndarray:
    """Lleva el vector normal n del marco con tangente t0 al de tangente t1 (rotación mínima)."""
    ax = np.cross(t0, t1)
    s = float(np.linalg.norm(ax))
    if s > 1e-12:
        n = _rotate(n, ax / s, math.atan2(s, float(np.dot(t0, t1))))
    n = n - np.dot(n, t1) * t1
    return n / np.linalg.norm(n)


def build_tube(points, d_mm: float, closed: bool = False, sections: int = TUBE_SECTIONS,
               flat_end: bool = False) -> trimesh.Trimesh:
    """Tubo redondo barrido por una polilínea, en una sola malla (sin booleanos).

    Juntas a inglete (la sección en cada vértice es la intersección exacta de los dos cilindros), marco de
    transporte paralelo (sin torsión; en un aro cerrado la torsión residual se reparte), puntas semiesféricas
    si es abierto (`flat_end`: el último extremo es plano, p. ej. una salida apoyada en la placa). Los segmentos deben ser más largos que r·tan(giro/2) para que el inglete no se cruce.
    """
    P = [np.asarray(q, float) for q in points]
    dedup = [P[0]]
    for q in P[1:]:
        if np.linalg.norm(q - dedup[-1]) > 1e-6:
            dedup.append(q)
    if closed and len(dedup) > 2 and np.linalg.norm(dedup[0] - dedup[-1]) <= 1e-6:
        dedup.pop()
    P = np.array(dedup)
    n = len(P)
    if n < 2:
        raise ValueError("un tubo necesita al menos 2 puntos distintos")
    closed = closed and n >= 3
    r = d_mm / 2
    m = n if closed else n - 1
    D = np.array([(P[(i + 1) % n] - P[i]) / np.linalg.norm(P[(i + 1) % n] - P[i]) for i in range(m)])
    T = np.zeros((n, 3))
    for i in range(n):
        if closed:
            t = D[i - 1] + D[i]
        elif i == 0:
            t = D[0]
        elif i == n - 1:
            t = D[-1]
        else:
            t = D[i - 1] + D[i]
        T[i] = t / np.linalg.norm(t) if np.linalg.norm(t) > 1e-9 else D[min(i, m - 1)]
    N = np.zeros((n, 3))
    N[0] = _perp(T[0])
    for i in range(1, n):
        N[i] = _transport(N[i - 1], T[i - 1], T[i])
    if closed:  # repartir la torsión que queda al cerrar la vuelta
        n_end = _transport(N[-1], T[-1], T[0])
        delta = math.atan2(float(np.dot(np.cross(n_end, N[0]), T[0])), float(np.dot(n_end, N[0])))
        for i in range(n):
            N[i] = _rotate(N[i], T[i], delta * i / n)
    a = np.linspace(0.0, 2 * math.pi, sections, endpoint=False)
    ca, sa = np.cos(a)[:, None], np.sin(a)[:, None]

    def ring(i: int, miter: bool = True) -> np.ndarray:
        B = np.cross(T[i], N[i])
        off = r * (ca * N[i] + sa * B)
        has_prev = closed or i > 0
        has_next = closed or i < n - 1
        if miter and has_prev and has_next:
            d0, d1 = D[i - 1], D[i % m]
            c = float(np.dot(d0, T[i]))
            k = d1 - d0
            k = k - np.dot(k, T[i]) * T[i]
            if np.linalg.norm(k) > 1e-9 and c > 1e-3:
                k /= np.linalg.norm(k)
                off = off + (1.0 / c - 1.0) * (off @ k)[:, None] * k
        return P[i] + off

    rings = [ring(i) for i in range(n)]
    verts: list[np.ndarray] = []
    faces: list[list[int]] = []
    poles: list[int] = []
    order: list[int] = []  # índices base de cada anillo en el orden del tubo

    def add_ring(v: np.ndarray) -> int:
        base = sum(len(x) for x in verts)
        verts.append(v)
        return base

    def add_pole(v: np.ndarray) -> int:
        base = sum(len(x) for x in verts)
        verts.append(v[None])
        return base

    cap_steps = max(2, sections // 6)
    if not closed:  # semiesfera de arranque: polo -> anillos -> anillo 0
        B0 = np.cross(T[0], N[0])
        poles.append(add_pole(P[0] - r * T[0]))
        for k in range(cap_steps - 1, 0, -1):
            b = (math.pi / 2) * k / cap_steps
            order.append(add_ring(P[0] - r * math.sin(b) * T[0] + r * math.cos(b) * (ca * N[0] + sa * B0)))
    for v in rings:
        order.append(add_ring(v))
    if not closed and flat_end:  # tapa plana en el último punto
        poles.append(add_pole(P[-1]))
    elif not closed:  # semiesfera final
        Bn = np.cross(T[-1], N[-1])
        for k in range(1, cap_steps):
            b = (math.pi / 2) * k / cap_steps
            order.append(add_ring(P[-1] + r * math.sin(b) * T[-1] + r * math.cos(b) * (ca * N[-1] + sa * Bn)))
        poles.append(add_pole(P[-1] + r * T[-1]))

    S = sections
    pairs = list(itertools.pairwise(order)) + ([(order[-1], order[0])] if closed else [])
    for b0, b1 in pairs:
        for j in range(S):
            j1 = (j + 1) % S
            faces.append([b0 + j, b0 + j1, b1 + j1])
            faces.append([b0 + j, b1 + j1, b1 + j])
    if not closed:
        p0, p1 = poles
        f0, f1 = order[0], order[-1]
        for j in range(S):
            j1 = (j + 1) % S
            faces.append([p0, f0 + j1, f0 + j])
            faces.append([p1, f1 + j, f1 + j1])
    mesh = trimesh.Trimesh(vertices=np.vstack(verts), faces=np.array(faces), process=False)
    if mesh.volume < 0:
        mesh.invert()
    return mesh


def build_vent_path(vp: VentPath) -> trimesh.Trimesh:
    return build_tube(vp.points, vp.d_mm, vp.closed, flat_end=vp.flat_end)


def build_hub(h: Hub) -> trimesh.Trimesh:
    man = manifold3d.Manifold.cylinder(h.z1 - h.z0, h.r0, h.r1, 64).translate((0.0, 0.0, h.z0))
    return _manifold_to_trimesh(man)


def build_sprues(
    stem: Stem,
    feeders: list[Feeder] | Feeder,
    fillets: list[Sphere],
    branches: list[Branch] | None = None,
    vents: list[Vent] | None = None,
    hub: Hub | None = None,
) -> list[trimesh.Trimesh]:
    """stem (+hub), feeders recortados (+filete del anillo), troncos, nudos, varillas."""
    if isinstance(feeders, Feeder):
        feeders = [feeders]
    parts = [build_stem(stem)]
    if hub is not None:
        parts.append(build_hub(hub))
    parts += [build_ring_join(f, fillets) for f in feeders]
    parts += [build_branch(b) for b in branches or []]
    parts += [build_fillet(s) for s in fillets if s.role != "ring_join"]
    return parts


def build_vents(
    vents: list[Vent] | None, paths: list[VentPath] | None = None, knots: list[Sphere] | None = None
) -> list[trimesh.Trimesh]:
    """Patas (recortadas a la cara interna) + rayos / aureola + nudos."""
    return ([build_vent(v) for v in vents or []] + [build_vent_path(vp) for vp in paths or []]
            + [build_fillet(k) for k in knots or []])


def vent_parts_from(prop) -> list[trimesh.Trimesh]:
    return build_vents(prop.vents, prop.vent_paths, prop.vent_knots)


def sprue_parts_from(prop) -> list[trimesh.Trimesh]:
    """Todas las piezas no-anillo de una proposal (árbol + varillas)."""
    return build_sprues(prop.stem, prop.feeders, prop.fillets, prop.branches, None, prop.hub) + vent_parts_from(prop)


def ring_in_job_frame(ring: trimesh.Trimesh, transform) -> trimesh.Trimesh:
    m = ring.copy()
    m.apply_transform(np.asarray(transform, float))
    return m


def export_previews(
    ring_job: trimesh.Trimesh,
    sprues: list[trimesh.Trimesh],
    outdir: Path,
    vents: list[trimesh.Trimesh] | None = None,
) -> dict[str, str]:
    """preview_ring.stl, preview_sprues.stl (+ preview_vents.stl): piezas separadas para el slicer."""
    outdir.mkdir(parents=True, exist_ok=True)
    out = {}
    ring_p = outdir / "preview_ring.stl"
    sprue_p = outdir / "preview_sprues.stl"
    io.save_stl_atomic(ring_job, ring_p)
    io.save_stl_atomic(trimesh.util.concatenate(sprues), sprue_p)
    out["ring"] = str(ring_p.resolve())
    out["sprues"] = str(sprue_p.resolve())
    vent_p = outdir / "preview_vents.stl"
    if vents:
        io.save_stl_atomic(trimesh.util.concatenate(vents), vent_p)
        out["vents"] = str(vent_p.resolve())
    elif vent_p.exists():
        vent_p.unlink()
    return out
