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
