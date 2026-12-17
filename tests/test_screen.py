"""Signal screening: 0/1-like checks, effects owed to isolated extremes, effects without map continuity."""
import json

import numpy as np
import pandas as pd
import pytest

from conftest import write_config
from egg_eval_tool.config import load_job
from egg_eval_tool.methods.screen import MapIndex, ScreenParams, check_screen
from egg_eval_tool.orchestrator.runner import run_job
from egg_eval_tool.pipeline import aggregate
from egg_eval_tool.pipeline.aggregate import run_aggregate
from egg_eval_tool.pipeline.stages import S2, s2_unit_status
from egg_eval_tool.state.store import FileStateStore
from egg_eval_tool.synthetic import SynthSpec, generate_dataset


def _screen(v, g, mp=None):
    valid = ~np.isnan(v)
    return check_screen(v, valid, g, 2, 0, np.sort(v[valid & (g == 0)]), ScreenParams(), mp)


def test_zones_and_body_effect():
    rng = np.random.default_rng(1)
    good = rng.normal(0, 1, 6000)
    g = np.r_[np.zeros(6000, int), np.ones(400, int)]
    # a shift inside the body: nothing extreme, the body effect is the whole effect
    s = _screen(np.r_[good, rng.normal(1.0, 1, 400)], g)
    assert s["n_ext"][1] == 0 and s["n_core"][1] > 390 and 2 * s["auc_core"][1] - 1 > 0.4
    # the same elements far away: all extreme, none left in the body
    s = _screen(np.r_[good, rng.normal(40.0, 1, 400)], g)
    assert s["n_ext"][1] == 400 and s["n_core"][1] == 0 and s["n_bridge"].sum() == 0
    # a constant check with a few ones: robust sigma is 0, every one is extreme
    v = np.r_[np.zeros(6000), np.r_[np.ones(200), np.zeros(200)]]
    s = _screen(v, g)
    assert s["sigma_r"] == 0 and s["n_ext"][1] == 200 and s["n_core"][1] == 200


def test_map_statistics_tell_a_gradient_from_scattered_points():
    rng = np.random.default_rng(2)
    side = 40
    yy, xx = np.divmod(np.arange(side * side), side)
    rows = np.arange(side * side)
    nb = np.stack([np.clip(yy + dy, 0, side - 1) * side + np.clip(xx + dx, 0, side - 1)
                   for dy in (-1, 0, 1) for dx in (-1, 0, 1) if (dy, dx) != (0, 0)], axis=1)
    mp = MapIndex(rows, nb)
    noise = rng.normal(0, 1, side * side)
    zone = xx > 30                                         # the grade lives in a band on one side
    g = (zone & (rng.random(side * side) < 0.5)).astype(int)
    smooth = _screen(noise + 2.0 * np.clip((xx - 22) / 10, 0, 1), g, mp)["map"]
    assert smooth["moran_num"] / smooth["moran_den"] > 0.2
    assert 2 * smooth["auc_smooth"][1] - 1 >= 0.9 * (2 * smooth["auc_raw"][1] - 1)
    g2 = (rng.random(side * side) < 0.05).astype(int)       # single elements anywhere, each +3 sd
    spiky = _screen(noise + 3.0 * g2, g2, mp)["map"]
    assert abs(spiky["moran_num"] / spiky["moran_den"]) < 0.1
    assert 2 * spiky["auc_smooth"][1] - 1 < 0.4 * (2 * spiky["auc_raw"][1] - 1)


@pytest.fixture(scope="module")
def mapped(tmp_path_factory):
    d = tmp_path_factory.mktemp("mapped")
    spec = SynthSpec(n_trays=30, eggs_per_tray=6, elements_per_egg=900, n_checks=120, n_grades=14, seed=5,
                     map_signals=True)
    truth = generate_dataset(d / "data", spec)
    cfg = write_config(d, work={"max_workers": 2, "memory_budget_gb": 4, "state_dir": "./.state",
                                             "sampling_trays": 6, "monitor_after_aggregate": False})
    st = run_job(cfg)
    assert st["state"] == "completed"
    return d, cfg, truth["map"]


def _pairs(d):
    m = pd.read_parquet(d / "out" / "results" / "meta_assoc.parquet")
    return m.set_index(["group_grade", "check_code"])


def test_planted_signals_are_kept_or_screened_for_the_right_reason(mapped):
    d, cfg, mp = mapped
    m = _pairs(d)
    reg, iso = mp["regional_grade"], mp["isolated_grade"]
    ramp, halo, sharp = m.loc[(reg, mp["ramp"])], m.loc[(reg, mp["halo"])], m.loc[(reg, mp["sharp"])]
    binary, spike, jump = m.loc[(iso, mp["binary"])], m.loc[(iso, mp["spike"])], m.loc[(iso, mp["jump"])]
    # wanted: a smooth rise, and an abrupt plateau with a transition band around it
    assert ramp["screen"] == "" and ramp["score"] > 0 and ramp["retention"] > 0.8 and ramp["tail_share"] < 0.1
    assert halo["screen"] == "" and halo["score"] > 0 and halo["tail_share"] > 0.9
    assert halo["valley_ratio"] > 0.2 and halo["halo"] > 0.5
    assert ramp["position"] == "region" and halo["position"] == "region"
    # wanted as well: moderate values at random positions. Joined to the distribution, so a
    # marginal signal; the map only says where it sits
    assert spike["screen"] == "" and spike["score"] > 0 and spike["position"] == "random" and spike["retention"] < 0.4
    assert spike["tail_share"] < 0.5
    # screened: values cut off from the distribution (a plateau with a sharp edge, far jumps at
    # random positions) and a 0/1 check
    assert sharp["screen"] == "step" and sharp["score"] == 0 and sharp["score_raw"] > 0.5
    assert sharp["valley_ratio"] < 0.2 and sharp["ext_adjacent"] > 0.9
    assert jump["screen"] == "tail" and jump["score"] == 0 and jump["score_raw"] > 0.3 and jump["valley_ratio"] < 0.2
    assert binary["screen"] == "discrete" and binary["score"] == 0 and binary["score_raw"] > 0.3
    assert set(m.loc[m["signal_via"] != "grid", "screen_basis"]) == {"raw"}     # a pair known only by its grid-mates has none
    # a grade's own gate check is annotated, never removed from the ranking
    gate = m.loc[(iso, mp["isolated_gate"])]
    assert gate["known_here"] and gate["score"] == gate["score_raw"] > 0

    cases = pd.read_parquet(d / "out" / "results" / "case_table.parquet").set_index(["group_grade", "check_code"])
    assert cases.loc[(reg, mp["sharp"]), "case_type"] == "screened"
    assert cases.loc[(iso, mp["binary"]), "screen"] == "discrete"
    assert cases.loc[(reg, mp["ramp"]), "case_type"] in ("case2", "case3")
    imp = pd.read_parquet(d / "out" / "results" / "importance.parquet").set_index("check_code")
    assert imp.loc[mp["binary"], "importance_volume"] == 0 and imp.loc[mp["ramp"], "importance_volume"] > 0
    info = json.loads((d / "out" / "results" / "results_info.json").read_text())["screen"]
    assert info["trays_with_stats"] == info["units"] == 30
    assert info["by_reason"]["step"] >= 1 and info["by_reason"]["discrete"] >= 1 and info["by_reason"]["tail"] >= 1
    assert "scatter" not in info["by_reason"]
    assert info["screened"] == sum(info["by_reason"].values()) <= info["scored_before"]


def test_histograms_alone_screen_only_the_unambiguous_cases(mapped, monkeypatch, tmp_path):
    d, cfg, mp = mapped
    job = load_job(cfg)
    monkeypatch.setattr(aggregate, "collect_screen", lambda *a, **k: None)   # trays from before the screening
    info = run_aggregate(job, out_dir=tmp_path / "res")
    m = pd.read_parquet(tmp_path / "res" / "meta_assoc.parquet").set_index(["group_grade", "check_code"])
    assert set(m.loc[m["signal_via"] != "grid", "screen_basis"]) == {"hist"} and info["screen"]["trays_with_stats"] == 0
    assert m.loc[(mp["isolated_grade"], mp["binary"]), "screen"] == "discrete"
    assert m.loc[(mp["regional_grade"], mp["ramp"]), "screen"] == ""
    assert m["retention"].isna().all()     # no map evidence without the per-tray statistics


def test_backfill_marks_trays_without_screening_statistics(mapped):
    d, cfg, mp = mapped
    job = load_job(cfg)
    store = FileStateStore(job.state_dir)
    version = store.read_global("s1_profile")["bin_edges_version"]
    u = store.list_done(S2)[0]
    marker = store.unit_dir(u, S2) / "_DONE.json"
    saved = marker.read_text()
    assert json.loads(saved)["screen"].endswith("m10k8")
    try:
        marker.write_text(json.dumps({k: v for k, v in json.loads(saved).items() if k != "screen"}))
        assert s2_unit_status(store, u, version).name == "DONE"
        assert s2_unit_status(store, u, version, need_screen=True).name == "INCOMPLETE"
    finally:
        marker.write_text(saved)


def test_small_effects_need_to_clear_the_minimum(mapped, tmp_path):
    d, cfg, mp = mapped
    base = _pairs(d)
    kept = int((base["score"] > 0).sum())
    raw = json.loads(json.dumps(__import__("yaml").safe_load(cfg.read_text())))
    raw.setdefault("analysis", {})["screen"] = {"min_effect": 0.6}
    p = d / "strict.yaml"
    p.write_text(__import__("yaml").safe_dump(raw))
    run_aggregate(load_job(p), out_dir=tmp_path / "res")
    m = pd.read_parquet(tmp_path / "res" / "meta_assoc.parquet")
    assert 0 < int((m["score"] > 0).sum()) < kept
    assert ((m["screen"] == "small") & (m["score_raw"] > 0)).any()


def test_signal_list_and_previews(mapped):
    """The explorer's one request: every classified pair, with screened pairs available as quick previews."""
    from egg_eval_tool.ui.server import App

    d, cfg, mp = mapped
    app = App(str(cfg))
    s = app.signals()
    rows = [dict(zip(s["columns"], r)) for r in s["rows"]]
    by = {(r["group_grade"], r["check_code"]): r for r in rows}
    assert s["total_pairs"] >= len(rows) > 0 and s["significant"] == sum(1 for r in rows if (r["score"] or 0) > 0)
    ramp, sharp = by[(mp["regional_grade"], mp["ramp"])], by[(mp["regional_grade"], mp["sharp"])]
    assert ramp["case_type"] in ("case2", "case3") and ramp["cached"] and ramp["retention"] > 0.8
    assert sharp["case_type"] == "screened" and sharp["screen"] == "step" and sharp["cached"]
    assert json.loads(json.dumps(s))   # plain JSON: no NaN
    key = f'{mp["regional_grade"]}|{mp["sharp"]}'
    it = app.evidence_items([key, "g9999|nope"], cached_only=True)["items"]
    assert it[0]["dist"]["counts"] and it[1]["dist"] is None
    ranked = {r["key"] for r in app.evidence_keys()["items"]}   # the evidence package lists ranked findings only
    assert key not in ranked and f'{mp["regional_grade"]}|{mp["ramp"]}' in ranked
