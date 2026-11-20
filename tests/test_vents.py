import json
import math

import numpy as np
import pytest
import rings
import trimesh

from spruegen.construct import sprues as build
from spruegen.construct.validate import load_ring_job, print_islands
from spruegen.detect.features import angdist
from spruegen.mesh import union as union_mod
from spruegen.pipeline import run_apply, run_propose
from spruegen.plan import aureole
from spruegen.schemas import VentPath


@pytest.fixture(scope="module")
def band_path(tmp_path_factory):
    p = tmp_path_factory.mktemp("v") / "band.stl"
    rings.plain_band().export(p)
    return p


@pytest.fixture(scope="module")
def sun(band_path, tmp_path_factory):
    """Banda lisa, 1 feeder, aureola de 6 rayos: propose + apply una sola vez."""
    wd = tmp_path_factory.mktemp("sun")
    prop = run_propose(band_path, None, None, wd, tree_mode="single", vents_opt="6")
    rep = run_apply(wd / "proposal.json", wd / "out.stl")
    return wd, prop, rep


def test_aureole_validates_and_prints_without_supports(sun):
    wd, prop, rep = sun
    assert rep["ok"], rep["errors"]
    m = rep["metrics"]
    assert m["bodies"] == 1
    assert m["outer_surface_max_diff_mm"] < 0.05
    assert m["piece_height_mm"] <= prop.profile.ring_space_mm
    assert m["hole_blocked_frac"] <= prop.profile.hole_block_max_frac
    assert m["vent_islands"] == 0
    assert aureole.self_supporting(prop.vent_paths, prop.profile.vents.min_slope_deg) == []
    assert (wd / "preview_vents.stl").exists()
    assert prop.tree["vent_halo"] is True


def test_rays_leave_the_far_edge_from_the_inside(sun):
    _, prop, _ = sun
    assert len(prop.vents) == 6
    ring_top = prop.ring_job["z_span"][1]
    for v in prop.vents:
        assert math.hypot(*v.base[:2]) < prop.features.inner_radius_mm + 0.5  # pegada por dentro
        assert v.base[2] < ring_top < v.top[2]  # nace en el canto lejano y lo pasa
    # repartidos parejos y lejos del feeder
    ths = sorted(v.theta_deg % 360 for v in prop.vents)
    gaps = [(ths[(i + 1) % 6] - ths[i]) % 360 for i in range(6)]
    assert max(gaps) - min(gaps) <= 12.0  # parejos salvo los corrimientos chicos del planner (±3°, ±6°)
    f = math.radians(prop.attach.theta_deg)
    assert all(float(angdist(math.radians(t), f)) >= math.radians(25) - 1e-6 for t in ths)


def test_rays_turn_back_down_the_outside_to_a_halo_at_the_base(sun):
    _, prop, _ = sun
    vc = prop.profile.vents
    z0, z1 = prop.ring_job["z_span"]
    r_piece = prop.features.outer_radius_max_mm
    rays = [p for p in prop.vent_paths if p.role == "ray"]
    assert len(rays) == 6
    for leg, ray in zip(prop.vents, rays):
        pts = np.asarray(ray.points)
        assert np.allclose(pts[0], leg.top)  # sale de la punta de la pata
        assert pts[:, 2].max() > z1  # la vuelta pasa sobre el canto lejano
        assert pts[-1][2] == pytest.approx(0.0)  # sigue hasta la base
        on_halo = [q for q in pts if abs(q[2] - z0) < 1e-6]
        assert on_halo and math.hypot(*on_halo[0][:2]) - ray.d_mm / 2 >= r_piece + vc.halo_gap_mm - 0.05
    halo = next(p for p in prop.vent_paths if p.role == "halo")
    assert halo.closed
    hp = np.asarray(halo.points)
    assert np.hypot(hp[:, 0], hp[:, 1]).min() - halo.d_mm / 2 >= r_piece + vc.halo_gap_mm - 0.05
    assert hp[:, 2].min() == pytest.approx(z0, abs=1e-6)  # sus puntos bajos son los pies de los rayos


def test_rays_keep_going_to_open_exits_outside_the_button(sun):
    wd, prop, _ = sun
    vc = prop.profile.vents
    r_exit_min = prop.profile.button_d_mm / 2 + vc.exit_margin_mm
    for ray in (p for p in prop.vent_paths if p.role == "ray"):
        exit_pt = np.asarray(ray.points[-1])
        assert ray.flat_end
        assert exit_pt[2] == pytest.approx(0.0)  # llega a la base (la superficie del cilindro)
        assert math.hypot(*exit_pt[:2]) - ray.d_mm / 2 >= r_exit_min - 1e-6  # por fuera del botón
    out = trimesh.load(wd / "out.stl")
    assert out.bounds[0, 2] == pytest.approx(0.0, abs=1e-4)  # nada baja de la base
    # en la base: el pie del stem y las salidas, abiertas (sección no vacía en z≈0)
    planar, _ = out.section(plane_origin=[0, 0, 0.05], plane_normal=[0, 0, 1]).to_2D()
    assert len(planar.polygons_full) == 2  # el pie del stem y el aro de las salidas (que une todos los pies)


def test_tube_sizes_and_three_rings_tie_the_rays(sun):
    _, prop, _ = sun
    vc = prop.profile.vents
    assert vc.d_mm == pytest.approx(1.3) and vc.halo_d_mm == pytest.approx(1.73)
    rings_ = {p.role: p for p in prop.vent_paths if p.role != "ray"}
    assert set(rings_) == {"halo", "halo_mid", "halo_base"}
    assert all(r.closed and r.d_mm == pytest.approx(vc.halo_d_mm) for r in rings_.values())
    z = {k: np.asarray(r.points)[:, 2] for k, r in rings_.items()}
    assert z["halo_base"].max() == pytest.approx(vc.halo_d_mm / 2)  # apoyado en la base
    assert z["halo_base"].max() < z["halo_mid"].min() < z["halo_mid"].max() < z["halo"].min()  # en orden, sin tocarse
    r_exit = prop.profile.button_d_mm / 2 + vc.exit_margin_mm + vc.d_mm / 2
    assert np.hypot(*np.asarray(rings_["halo_base"].points)[:, :2].T) == pytest.approx(r_exit)  # pasa por las salidas


def _tree(prop):
    return build.build_sprues(prop.stem, prop.feeders, prop.fillets, prop.branches, None, prop.hub)


def test_rays_and_halo_never_touch_the_tree(sun):
    _, prop, _ = sun
    tree = trimesh.boolean.union(_tree(prop), engine="manifold")
    for p in prop.vent_paths:
        if p.role in ("halo", "ray"):
            inter = trimesh.boolean.intersection([tree, build.build_vent_path(p)], engine="manifold")
            assert len(inter.faces) == 0 or abs(inter.volume) < 1e-6, p.role


def _cut_leg(out: trimesh.Trimesh, leg) -> int:
    """'Rompe' una pata justo sobre el canto del anillo y cuenta cuántas piezas quedan."""
    z_edge = leg.base[2] + 1.2  # overlap_mm por defecto: la base baja 1.2 mm bajo el canto
    cutter = trimesh.creation.box(extents=[2.4, 2.4, 0.4])
    cutter.apply_translation([leg.base[0], leg.base[1], z_edge + 0.45])
    cut = trimesh.boolean.difference([out, cutter], engine="manifold")
    return len(cut.split(only_watertight=False))


def test_breaking_one_ray_leaves_everything_attached(sun):
    """Romper un rayo justo sobre el canto no suelta nada: la aureola y la salida lo sostienen."""
    _, prop, _ = sun
    parts = [load_ring_job(prop)] + _tree(prop) + build.build_vents(prop.vents, prop.vent_paths, prop.vent_knots)
    out = union_mod.union(parts)
    for leg in prop.vents:
        assert _cut_leg(out, leg) == 1, f"al romper el rayo en θ={leg.theta_deg:.0f}° algo se suelta"


def test_auto_points_the_first_ray_where_metal_arrives_last(band_path, tmp_path):
    prop = run_propose(band_path, None, None, tmp_path, tree_mode="auto", vents_opt="auto")
    assert len(prop.vents) == prop.profile.vents.count == 6
    target = math.radians(prop.analysis["last_to_fill"][0]["theta_deg"])
    nearest = min(float(angdist(math.radians(v.theta_deg), target)) for v in prop.vents)
    assert nearest <= math.radians(30)  # medio paso entre rayos como máximo


@pytest.mark.parametrize("ring,tree", [("solitaire", "auto"), ("wide_band", "spider"), ("signet", "auto")])
def test_aureole_on_other_rings(tmp_path, ring, tree):
    stl = tmp_path / f"{ring}.stl"
    getattr(rings, ring)().export(stl)
    kw = {"feeders": 3} if tree == "spider" else {}
    prop = run_propose(stl, None, None, tmp_path, tree_mode=tree, vents_opt="auto", **kw)
    assert any(p.role == "halo" for p in prop.vent_paths)
    rep = run_apply(tmp_path / "proposal.json", tmp_path / "out.stl")
    assert rep["ok"], rep["errors"]
    assert rep["metrics"]["vent_islands"] == 0


def test_aureole_with_stub(band_path, tmp_path):
    prop = run_propose(band_path, None, None, tmp_path, tree_mode="single", vents_opt="4", stem_opt="off")
    assert prop.stem.kind == "stub" and len(prop.vents) == 4
    roles = {p.role for p in prop.vent_paths}
    assert {"halo", "halo_base"} <= roles and "halo_mid" not in roles  # sin altura para el aro del medio
    assert any("aro del medio omitido" in w for w in prop.warnings)
    rep = run_apply(tmp_path / "proposal.json", tmp_path / "out.stl")
    assert rep["ok"], rep["errors"]
    assert rep["metrics"]["vent_islands"] == 0


def test_fewer_than_three_rays_is_raised_to_three(band_path, tmp_path):
    prop = run_propose(band_path, None, None, tmp_path, tree_mode="single", vents_opt="2")
    assert len(prop.vents) == 3
    assert any("al menos 3 rayos" in w for w in prop.warnings)


def test_halo_that_does_not_fit_is_dropped_with_a_warning(band_path, tmp_path):
    job = tmp_path / "job.json"
    job.write_text(json.dumps({"overrides": {"ring_space_mm": 13.0}}))
    prop = run_propose(band_path, None, job, tmp_path, tree_mode="single", vents_opt="6")
    assert prop.vents == [] and prop.vent_paths == []
    assert any("la aureola no cabe" in w for w in prop.warnings)


def test_vents_off_by_default(band_path, tmp_path):
    prop = run_propose(band_path, None, None, tmp_path)
    assert prop.vents == [] and prop.vent_paths == []


def test_old_proposal_without_vent_paths_still_applies(band_path, tmp_path):
    run_propose(band_path, None, None, tmp_path, tree_mode="single")
    pj = tmp_path / "proposal.json"
    d = json.loads(pj.read_text())
    for k in ("vent_paths", "vent_knots"):
        d.pop(k)
    for k in ("halo_d_mm", "halo_gap_mm", "min_slope_deg", "clearance_mm"):
        d["profile"]["vents"].pop(k)
    d["profile"]["vents"].update(count=2, len_mm=5.0)  # defaults de v0.4
    pj.write_text(json.dumps(d))
    rep = run_apply(pj, tmp_path / "out.stl")
    assert rep["ok"], rep["errors"]


# ---------------------------------------------------------------- geometría pura


def test_ray_turns_180_in_a_self_supporting_ogive():
    r = aureole.ray([8.0, 0.0, 20.0], 14.0, 10.0, 1.2, 35)
    pts = np.asarray(r.points)
    assert pts[0] == pytest.approx([8.0, 0.0, 20.0])
    assert pts[-1] == pytest.approx([14.0, 0.0, 10.0]) and not r.flat_end
    assert pts[-2][0] == pytest.approx(14.0) and pts[-2][2] == pytest.approx(20.0)  # vuelve al mismo nivel, afuera
    assert pts[:, 2].max() > 20.0 + 3.0 - 1e-6  # pasa por encima (radio de la vuelta = 3 mm)
    assert aureole.self_supporting([r], 35) == []
    e = aureole.ray([8.0, 0.0, 20.0], 14.0, 10.0, 1.2, 35, exit_r=22.0, exit_slope_deg=45.0, exit_stub_mm=1.5)
    assert e.flat_end and e.points[-1] == pytest.approx([22.0, 0.0, 0.0])
    assert aureole.self_supporting([e], 35) == []
    t = build.build_vent_path(e)
    assert t.is_volume and t.bounds[0, 2] == pytest.approx(0.0, abs=1e-9)  # salida plana, no baja de la base


def test_halo_closed_when_spread_open_when_one_sided():
    spread = [[14 * math.cos(a), 14 * math.sin(a), 10.0] for a in np.radians([0, 60, 120, 180, 240, 300])]
    h = aureole.halo(spread, 35, 1.6)
    assert h.closed and aureole.self_supporting([h], 35) == []
    rise = max(p[2] for p in h.points) - 10.0
    assert rise == pytest.approx(aureole.arch_rise(14, 60, 35), rel=0.05)
    h = aureole.halo([[14.0, 0.0, 10.0], [0.0, 14.0, 10.0]], 35, 1.6)
    assert not h.closed and aureole.self_supporting([h], 35) == []


def test_flat_segment_is_flagged():
    flat = VentPath(role="ray", points=[[0, 0, 0], [5, 0, 1]], d_mm=1.2)  # ~11°
    assert aureole.self_supporting([flat], 35)


def test_swept_tube_is_watertight_after_stl_export():
    h = aureole.halo([[14 * math.cos(a), 14 * math.sin(a), 10.0] for a in (0, 2.1, 4.2)], 35, 1.6)
    for pts, closed in ((h.points, True), (aureole.ray([8.0, 0, 20], 14.0, 10.0, 1.2, 35, 22.0).points, False)):
        t = build.build_tube(pts, 1.2, closed)
        assert t.is_volume and union_mod.stl_roundtrip(t).is_watertight


def test_print_islands_detects_a_floating_part():
    post = trimesh.creation.cylinder(radius=1.0, height=5.0)
    post.apply_translation([0, 0, 2.5])
    blob = trimesh.creation.icosphere(radius=0.8)
    blob.apply_translation([4.0, 0, 4.0])
    both = trimesh.util.concatenate([post, blob])
    assert print_islands(post, 0.2, 5.0) == []
    isl = print_islands(both, 0.2, 5.0)
    assert isl and isl[0] == pytest.approx(3.2, abs=0.15)
    assert print_islands(both, 0.2, 5.0, only=[post]) == []  # filtrado: la isla no es de `only`
