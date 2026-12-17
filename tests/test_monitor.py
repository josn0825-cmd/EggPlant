"""Monitoring definitions: marginal share per egg, alert level, capture and burden, decisions."""
import json

import numpy as np
import pandas as pd
import pytest

from conftest import write_config
from egg_eval_tool.config import DEFAULTS
from egg_eval_tool.orchestrator.runner import run_job
from egg_eval_tool.pipeline.monitor import Sample, choose, rates
from egg_eval_tool.synthetic import SynthSpec, generate_dataset


def _sample(egg):
    sm = Sample.__new__(Sample)
    sm.P = dict(DEFAULTS["analysis"]["monitor"])
    sm.egg, sm.n_eggs = np.asarray(egg), int(np.max(egg)) + 1
    return sm


def test_only_values_cut_off_from_the_egg_are_left_out():
    rng = np.random.default_rng(3)
    egg = np.repeat([0, 1, 2], 2000)
    v = rng.normal(0, 1, 6000)
    v[rng.choice(2000, 40, replace=False)] += 2.5            # egg 0: moderate values at scattered elements
    far = 2000 + rng.choice(2000, 12, replace=False)
    v[far] = 30.0                                            # egg 1: a few values far from everything else
    tail = 4000 + rng.choice(2000, 120, replace=False)
    v[tail] = rng.uniform(3, 12, 120)                        # egg 2: a tail that leads up to its far values
    cut = _sample(egg).cut_off(v, "upper")
    assert not cut[:2000].any()                              # scattered but joined to the distribution: counted
    assert cut[far].all() and cut[2000:4000].sum() == 12     # abrupt outliers of their own egg: left out
    assert not cut[4000:].any()                              # far values with a bridge before them: counted
    assert not _sample(egg).cut_off(v, "lower").any()        # nothing on the other side


def test_alert_level_follows_the_burden_target():
    rng = np.random.default_rng(5)
    w = np.r_[np.zeros(400, bool), np.ones(60, bool)]
    use = np.ones(460, bool)
    weak = np.r_[rng.uniform(0, 0.02, 400), rng.uniform(0, 0.03, 60)]
    strong = np.r_[rng.uniform(0, 0.02, 400), rng.uniform(0.03, 0.08, 60)]
    P = dict(DEFAULTS["analysis"]["monitor"])
    k, alert = choose({1.0: weak, 2.0: strong}, w, use, P)
    assert k == 2.0
    cap, bur, lift = rates(strong, w, use, alert)
    assert cap == 1.0 and bur <= P["burden_target"] + 0.01 and lift > 3
    assert choose({1.0: np.zeros(460)}, w, use, P) == (None, None)     # nothing near the limit: no definition


@pytest.fixture(scope="module")
def mon_job(tmp_path_factory):
    d = tmp_path_factory.mktemp("mon")
    spec = SynthSpec(n_trays=20, eggs_per_tray=6, elements_per_egg=900, n_checks=110, n_grades=12, seed=5, map_signals=True)
    truth = generate_dataset(d / "data", spec)
    cfg = write_config(d, work={"max_workers": 2, "memory_budget_gb": 4, "state_dir": "./.state", "sampling_trays": 6})
    assert run_job(cfg)["state"] == "completed"
    return d, cfg, truth["map"]


def test_definitions_for_planted_signals(mon_job):
    d, _, mp = mon_job
    m = pd.read_parquet(d / "out" / "results" / "monitor_def.parquet").set_index(["group_grade", "check_code"])
    halo = m.loc[(mp["regional_grade"], mp["halo"])]
    assert halo["type"] == "new" and halo["side"] == "upper" and halo["capture"] > 0.8 and halo["burden"] <= 0.15
    assert halo["share_with"] > 3 * halo["share_without"] and halo["lift"] > 1.5
    ramp = m.loc[(mp["regional_grade"], mp["ramp"])]
    assert ramp["capture"] > ramp["burden"] + 0.2 and 0 < ramp["line_k"] <= 3
    # values at scattered positions stay a candidate; values cut off from the distribution never get here
    assert (mp["isolated_grade"], mp["spike"]) in m.index
    assert m.loc[(mp["isolated_grade"], mp["spike"]), "position"] == "random"
    codes = set(m.index.get_level_values("check_code"))
    assert not {mp["jump"], mp["binary"], mp["sharp"]} & codes
    assert set(m["type"]) <= {"new", "tighten", "other", "mix"}
    info = json.loads((d / "out" / "results" / "results_info.json").read_text())
    assert info["monitor"]["defined"] > 0 and "monitor_def" in info["tables"]


def test_detail_decisions_and_export(mon_job):
    from openpyxl import load_workbook

    from egg_eval_tool.ui.server import App

    d, cfg, mp = mon_job
    app = App(str(cfg))
    mon = app.monitor()
    assert mon["available"] and mon["rows"] and mon["decisions"] == {}
    g, c = mp["regional_grade"], mp["halo"]
    det = app.monitor_detail(g, c)
    row = next(r for r in mon["rows"] if r["group_grade"] == g and r["check_code"] == c)
    E = det["eggs"]
    share, w = np.array(E["shares"][str(row["line_k"])]), np.array(E["with"], bool)
    assert len(share) == len(w) == row["eggs"] and set(E["val"]) <= {0, 1}
    assert abs((share[w] >= row["alert"]).mean() - row["capture"]) < 1e-4      # the card can redo the table's figures
    assert det["map"] and len(det["map"]["x"]) == len(det["map"]["v"]) and sum(det["dist"]["good_counts"]) > 0
    assert len(det["dist"]["good_counts"]) == len(det["dist"]["grade_counts"]) == len(det["dist"]["edges"]) + 1
    mixes = [r for r in mon["rows"] if r["type"] == "mix"]
    for r in mixes[:1]:
        dm = app.monitor_detail(r["group_grade"], r["check_code"])
        x, wm = np.array(dm["eggs"]["index"]), np.array(dm["eggs"]["with"], bool)
        assert dm["mix"] and abs((x[wm] >= r["alert"]).mean() - r["capture"]) < 1e-4
    key = f"{g}|{c}"
    out = app.save_decision({"key": key, "status": "confirmed", "memo": "watch", "type": "new", "side": "upper",
                             "line_k": row["line_k"], "line": row["line"], "alert": row["alert"],
                             "capture": row["capture"], "burden": row["burden"]})
    assert out["decisions"][key]["status"] == "confirmed" and app.monitor()["decisions"][key]["memo"] == "watch"
    with pytest.raises(ValueError):
        app.save_decision({"key": key, "status": "nonsense"})
    wb = load_workbook(app.export_excel()["path"])
    assert "모니터링 정의" in wb.sheetnames and wb["확정 목록"]["C2"].value == "확정"
    assert app.save_decision({"key": key, "status": ""})["decisions"] == {}


def test_ladder_shows_where_a_grade_sets_in(mon_job):
    from egg_eval_tool.ui.server import App

    d, cfg, mp = mon_job
    app = App(str(cfg))
    L = app.item_ladder(mp["halo"], "upper", [mp["regional_grade"], "no_such_grade"])
    r = L["grades"][mp["regional_grade"]]
    assert len(L["bands"]) == len(L["eggs"]) == len(r) == 4 and sum(L["eggs"]) > 0 and L["cuts"] == sorted(L["cuts"], reverse=True)
    assert r[-1] > r[0] + 0.5                          # the eggs whose values come nearest the limit carry the grade
    assert L["grades"]["no_such_grade"] == [0.0, 0.0, 0.0, 0.0] and sum(L["dist"]["all"]) > 0
    with pytest.raises(ValueError):
        app.item_ladder("not_cached_item", "upper", [mp["regional_grade"]])


def test_candidates_without_a_definition_say_why_and_still_open(mon_job, monkeypatch):
    from egg_eval_tool.config import load_job
    from egg_eval_tool.methods.replay import ReplayCache
    from egg_eval_tool.pipeline import monitor
    from egg_eval_tool.pipeline.replay import replay_dir

    d, cfg, mp = mon_job
    job = load_job(cfg)
    sm = monitor.Sample(job, ReplayCache(replay_dir(job)))
    g, c = mp["regional_grade"], mp["halo"]
    assert monitor.define(sm, g, c, 1.0)["note"] == ""
    # lines so close to the limit that nothing lies between them and the limit
    sm.P = {**sm.P, "lines": [1e-9]}
    row = monitor.define(sm, g, c, 1.0)
    assert row["note"] == "no_margin" and np.isnan(row["capture"]) and np.isfinite(row["gap_sigma"]) and row["side"] == "upper"
    # values near the limit in every egg alike: nothing to tell the eggs apart
    sm.P = {**sm.P, "lines": [3.0]}
    monkeypatch.setattr(monitor.Sample, "grade_eggs", lambda self, grade: (np.zeros(self.n_eggs, int), np.arange(self.n_eggs) % 2 == 0, "present"))
    monkeypatch.setattr(monitor.Sample, "shares", lambda self, *a: {**orig(self, *a), "shares": {3.0: np.full(self.n_eggs, 0.02)}, "gshares": {}})
    assert monitor.define(sm, g, c, 1.0)["note"] == "no_split"
    monkeypatch.undo()
    det = monitor.detail(sm, g, c, 1.0)                # the card's data does not depend on a definition
    assert det["eggs"]["shares"] and sum(det["dist"]["grade_counts"]) > 0


orig = __import__("egg_eval_tool.pipeline.monitor", fromlist=["Sample"]).Sample.shares
