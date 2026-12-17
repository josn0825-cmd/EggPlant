"""Grids of elements: the worst-grid unit, the folded and stacked views, grid-mates."""
import numpy as np
import pandas as pd
import pytest

from conftest import write_config
from egg_eval_tool.config import DEFAULTS
from egg_eval_tool.orchestrator.runner import run_job
from egg_eval_tool.pipeline.gridview import Grid
from egg_eval_tool.synthetic import SynthSpec, generate_dataset
from egg_eval_tool.synthetic.generator import _lattice, _xy_round

P = DEFAULTS["analysis"]["monitor"]


def _eggs(n_el=700, eggs=12):
    li, lj, g = _lattice(n_el)
    x, y = _xy_round(n_el)
    t = lambda a: np.tile(a, eggs)  # noqa: E731
    egg = np.repeat(np.arange(eggs), n_el)
    grid = Grid(egg, eggs, t(x).astype(np.float32), t(y).astype(np.float32), t(li // g).astype(np.float32), t(lj // g).astype(np.float32))
    return grid, egg, t(li), t(lj), g


def test_places_inside_a_grid_survive_the_round_edge():
    grid, egg, li, lj, g = _eggs()
    assert grid.lattice and (grid.w, grid.h) == (g, g)
    assert np.array_equal(grid.lx, li % g) and np.array_equal(grid.ly, lj % g)     # also in grids cut by the edge
    assert grid.n_eg == 12 * len(np.unique(grid.place))


def test_three_grid_patterns_are_told_apart():
    grid, egg, li, lj, g = _eggs()
    rng = np.random.default_rng(2)
    n = len(egg)
    ok, none = np.ones(n, bool), np.zeros(n, bool)
    noise = rng.random(n) < 0.004
    places = np.unique(grid.place[(grid.lx == 0) & (grid.ly == 0)])     # every grid, also the ones cut by the edge
    whole = np.unique(grid.place[np.isin(grid.place, places) & (np.bincount(grid.place)[grid.place] == 12 * g * g)])
    # the same corner of every grid
    inner = grid.profile(noise | ((grid.lx == 0) & (grid.ly <= 1) & (rng.random(n) < 0.7)), ok, none, P)
    assert inner["grid_type"] == "inner" and inner["fold_lift"] > 5 and inner["stack_lift"] < 3
    # one grid, the same on every egg
    fixed = grid.profile(noise | ((grid.place == whole[3]) & (rng.random(n) < 0.6)), ok, none, P)
    assert fixed["grid_type"] == "fixed" and fixed["stack_lift"] > 3
    # a different grid on every egg: follows the grids, but no fixed place
    pick = rng.choice(whole, 12)[egg]
    moving = (grid.place == pick) & (rng.random(n) < 0.6)
    w = grid.profile(noise | moving, ok, none, P)
    assert w["grid_type"] == "whole" and w["align_ratio"] > 2 and w["stack_lift"] < 3 and w["fold_lift"] < 3
    # a round zone that ignores the grids, and scattered single elements
    cx, cy = (li - li.mean()) / g, (lj - lj.mean()) / g
    c = rng.uniform(-1.5, 1.5, (12, 2))[egg]
    zone = grid.profile(noise | (np.hypot(cx - c[:, 0], cy - c[:, 1]) < 1.1), ok, none, P)
    assert zone["grid_type"] == "" and zone["align_ratio"] < 2
    assert grid.profile(rng.random(n) < 0.02, ok, none, P)["grid_type"] == ""
    # the worst grid of an egg is not diluted by the rest of the egg
    worst = grid.worst(moving, ok)
    assert worst.min() > 0.4 and (np.bincount(egg[moving]) / np.bincount(egg)).max() < 0.05
    # grid-mates: elements that are not of the grade, compared at the same place
    is_g = moving & (rng.random(n) < 0.2)
    m = grid.profile(moving & ~is_g, ok, is_g, P)
    assert m["mate_with"] > 10 * max(m["mate_expected"], 0.001)


@pytest.fixture(scope="module")
def grid_job(tmp_path_factory):
    d = tmp_path_factory.mktemp("grid")
    spec = SynthSpec(n_trays=20, eggs_per_tray=6, elements_per_egg=900, n_checks=140, n_grades=14, seed=5, map_signals=True)
    truth = generate_dataset(d / "data", spec)
    assert "gmate" in truth["map"]
    cfg = write_config(d, work={"max_workers": 2, "memory_budget_gb": 4, "state_dir": "./.state", "sampling_trays": 6})
    assert run_job(cfg)["state"] == "completed"
    return d, cfg, truth["map"]


def test_definitions_carry_the_grid_view(grid_job):
    from egg_eval_tool.ui.server import App

    d, cfg, mp = grid_job
    m = pd.read_parquet(d / "out" / "results" / "monitor_def.parquet").set_index(["group_grade", "check_code"])
    corner = m.loc[(mp["gpos_grade"], mp["gcorner"])]
    assert corner["grid_type"] == "inner" and corner["fold_lift"] > 5 and corner["position"] == "random"
    spot = m.loc[(mp["gfix_grade"], mp["gspot"])]
    assert spot["grid_type"] == "fixed" and spot["unit"] == "grid" and spot["g_capture"] > spot["capture"]
    assert spot["mate_with"] > 3 * spot["mate_expected"]
    for key in ("ramp", "halo"):                       # round zones do not follow the grids
        assert m.loc[(mp["regional_grade"], mp[key]), "grid_type"] == ""
    assert set(m["unit"]) <= {"egg", "grid", ""} and (m.loc[m["type"] != "mix", "g_burden"].dropna() <= 0.5).all()
    app = App(str(cfg))
    det = app.monitor_detail(mp["gfix_grade"], mp["gspot"])
    g, E = det["grid"], det["eggs"]
    assert g["k"] == spot["g_line_k"] and g["grid_type"] == "fixed" and len(det["map"]["grid"]) == len(det["map"]["x"])
    assert len(g["stack"]["marg"]) == g["stack"]["nx"] * g["stack"]["ny"] and len(g["fold"]["marg"]) == g["fold"]["nx"] * g["fold"]["ny"]
    x, w = np.array(E["gshares"][str(spot["g_line_k"])]), np.array(E["with"], bool)
    assert abs((x[w] >= round(spot["g_alert"], 5)).mean() - spot["g_capture"]) < 1e-4       # the card can redo the grid figures


def test_without_grid_columns_everything_else_still_works(grid_job):
    from egg_eval_tool.config import load_job
    from egg_eval_tool.methods.replay import ReplayCache
    from egg_eval_tool.pipeline.monitor import Sample, define
    from egg_eval_tool.pipeline.replay import replay_dir

    d, cfg, mp = grid_job
    job = load_job(cfg)
    sm = Sample(job, ReplayCache(replay_dir(job)))
    px, py, gx, gy = sm.positions()
    sm._pos = (px, py, np.full_like(gx, np.nan), np.full_like(gy, np.nan))     # a source without grids
    assert sm.grid() is None
    row = define(sm, mp["gfix_grade"], mp["gspot"], 1.0)
    assert row["capture"] > 0.2 and row["unit"] == "egg" and row["grid_type"] == "" and np.isnan(row["g_capture"])


def _mates(shift):
    """Twelve eggs; a grade occurs in two grids of each; ``shift(weak, egg, n, rng)`` is added to the good elements."""
    from egg_eval_tool.methods.gridmates import GridMates

    n_el, eggs = 700, 12
    li, lj, g = _lattice(n_el)
    rng = np.random.default_rng(7)
    egg = np.repeat(np.arange(eggs), n_el)
    gx, gy = np.tile(li // g, eggs), np.tile(lj // g, eggs)
    gid = gx * 100 + gy
    ids = np.unique(gid)
    pick = ids[rng.integers(0, len(ids), (eggs, 2))]
    weak = (gid == pick[egg, 0]) | (gid == pick[egg, 1])
    is_g = weak & (rng.random(len(egg)) < 0.1)
    v = rng.normal(0, 1, len(egg)) + shift(weak & ~is_g, egg, len(egg), rng)
    edges = np.unique(np.quantile(v[~is_g], np.linspace(0, 1, 57)))
    b = np.searchsorted(edges, v, side="right")
    gidx = is_g.astype(int)                              # group 0 = good, 1 = the grade
    frame = pd.DataFrame({"grid_x": gx, "grid_y": gy})
    gm = GridMates.build(frame, egg, ~is_g, gidx, 2, 0)
    eff, se, n, k, core = gm.effects(b, np.ones(len(egg), bool), np.bincount(b[~is_g], minlength=len(edges) + 1), edges)
    return eff[1], se[1], core[1], k[1]


def test_grid_mates_tell_a_grid_trend_from_an_egg_shift_and_from_a_jump():
    eff, se, core, k = _mates(lambda weak, egg, n, rng: 2.0 * weak)                 # the grid-mates lean, inside the distribution
    assert eff > 0.4 and eff / se > 6 and core > 0.8 * eff and k >= 12
    eff, se, core, _ = _mates(lambda weak, egg, n, rng: rng.normal(0, 1.5, 12)[egg])   # whole eggs differ: not a grid effect
    assert abs(eff) < 0.1 and abs(eff / se) < 3
    eff, se, core, _ = _mates(lambda weak, egg, n, rng: 12.0 * weak)                # the grid jumps away from the distribution
    assert eff > 0.4 and abs(core) < 0.2 * eff
    eff, se, core, _ = _mates(lambda weak, egg, n, rng: np.zeros(n))                # nothing
    assert abs(eff / se) < 3


def test_signal_seen_only_in_grid_mates_is_ranked_and_defined(grid_job):
    import json

    from egg_eval_tool.pipeline.stages import S2, s2_unit_status
    from egg_eval_tool.state.store import FileStateStore, Status

    d, cfg, mp = grid_job
    res = d / "out" / "results"
    meta = pd.read_parquet(res / "meta_assoc.parquet").set_index(["group_grade", "check_code"])
    r = meta.loc[(mp["grid_grade"], mp["gmate"])]
    assert r["signal_via"] == "grid" and r["score"] > 0.3 and abs(r["theta_shrunk"]) < 0.1 and r["grid_core"] > 0.8
    assert r["n_total"] == 0 and not r["known_here"]      # the grade's elements are never measured here: the pair exists by its grid-mates alone
    cases = pd.read_parquet(res / "case_table.parquet").set_index(["group_grade", "check_code"])
    assert cases.loc[(mp["grid_grade"], mp["gmate"]), "case_type"] == "case3"
    sharp = meta.loc[(mp["regional_grade"], mp["sharp"])]          # mates jump with a knife-edge border: stays set aside
    assert sharp["screen"] == "step" and sharp["score"] == 0 and sharp["signal_via"] == "" and sharp["grid_core"] < 0.5
    info = json.loads((res / "results_info.json").read_text())
    assert info["grid"]["trays"] == 20 and 1 <= info["grid"]["promoted"] <= 3      # no flood of grid-only pairs
    m = pd.read_parquet(res / "monitor_def.parquet").set_index(["group_grade", "check_code"])
    row = m.loc[(mp["grid_grade"], mp["gmate"])]
    assert row["via"] == "grid" and row["side"] == "upper" and row["grid_type"] == "whole"
    assert max(row["capture"], row["g_capture"]) > 0.6 and row["mate_with"] > 5 * row["mate_expected"]
    # trays without grid statistics are picked up again only when asked to
    store = FileStateStore(d / ".state")
    u = store.list_done(S2)[0]
    marker = store.unit_dir(u, S2) / "_DONE.json"
    old = marker.read_text()
    j = json.loads(old)
    assert j["grid"] == "v1" and s2_unit_status(store, u, j["bin_edges_version"], need_grid=True) is Status.DONE
    try:
        marker.write_text(json.dumps({k: v for k, v in j.items() if k != "grid"}))
        assert s2_unit_status(store, u, j["bin_edges_version"]) is Status.DONE
        assert s2_unit_status(store, u, j["bin_edges_version"], need_grid=True) is Status.INCOMPLETE
    finally:
        marker.write_text(old)


def test_other_column_names_are_mapped(job_dir):
    import yaml

    from egg_eval_tool.config import _RenamedSource, load_job

    class Src:
        marker = 1

        def load_unit(self, unit, cols):
            return pd.DataFrame({"tray_id": [1], "BLK_X": [3], "BLK_Y": [4], "grid_y": [9]})

    s = _RenamedSource(Src(), {"BLK_X": "grid_x", "BLK_Y": "grid_y"})
    f = s.load_unit(None, [])
    assert f["grid_x"].iloc[0] == 3 and f["grid_y"].iloc[0] == 9 and "BLK_Y" in f.columns and s.marker == 1
    d, _ = job_dir
    cfg = write_config(d)
    raw = yaml.safe_load(cfg.read_text())
    assert not isinstance(load_job(cfg).source, _RenamedSource)
    raw["source"]["columns"] = {"grid_x": "BLK_X", "grid_y": "grid_y", "position_x": ""}     # same name / empty: nothing to map
    cfg.write_text(yaml.safe_dump(raw))
    job = load_job(cfg)
    assert isinstance(job.source, _RenamedSource) and job.source._names == {"BLK_X": "grid_x"}
    assert job.source.list_units is not None                                                  # the rest is the source itself


def test_grade_background_and_alike_names(grid_job):
    import json

    from egg_eval_tool.config import load_job
    from egg_eval_tool.pipeline.gradeinfo import grade_info, name_likeness

    assert name_likeness("item_a_b_c_mean_07", "item_a_b_c_peak_07") == pytest.approx(5 / 7)
    assert name_likeness("alpha_beta", "gamma_delta") == 0 and name_likeness("x_y", "y_x") == 1
    d, cfg, mp = grid_job
    res = d / "out" / "results"
    job = load_job(cfg)
    sp = json.loads((res / "grade_space.json").read_text())
    assert len(sp["grades"]) == len(sp["xyz"]) >= 3 and all(len(p) == 3 for p in sp["xyz"])
    assert job.policy.good_grade() not in sp["grades"] and sorted(sp["rank"].values()) == list(range(1, len(sp["rank"]) + 1))
    g = mp["regional_grade"]
    top = sp["top"][g]
    assert top and all(-1 <= s <= 1 for _, s in top) and top == sorted(top, key=lambda x: -x[1]) and g not in [o for o, _ in top]
    info = grade_info(job, res, g)
    assert info["rank"] == sp["rank"][g] and 0 < info["egg_rate"] <= 1 and len(info["weeks"]) == len(info["rate"]) >= 2
    assert mp["regional_gate"] in [x["check"] for x in info["gates"]] and info["alike"] == top
    m = pd.read_parquet(res / "monitor_def.parquet")
    assert {"similar_to", "similar", "theta"} <= set(m.columns) and (m["similar_to"] == "").all()   # check_0001-style names share one token of two
    assert m.loc[m["type"].isin(["new", "other"]), "similar"].between(0, 1).all()
