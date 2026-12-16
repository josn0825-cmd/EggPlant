"""M3/M4: replay cache & cascade re-grading, proposals, sweet spots, validation, retention,
storage budget, incremental mode, exports (spec 5.15, 8, 9.2, 9.3, 10, 12.2)."""
import json
import shutil
from dataclasses import replace

import numpy as np
import pandas as pd
import pytest

from egg_eval_tool.adapters.base import UnitRef
from egg_eval_tool.adapters.policy import first_fail_index
from egg_eval_tool.config import load_job
from egg_eval_tool.methods.replay import NONE, Move, ReplayCache, ordered_gates, tidy_grid
from egg_eval_tool.methods.sweetspot import search
from egg_eval_tool.orchestrator.runner import run_job
from egg_eval_tool.pipeline.replay import replay_dir
from egg_eval_tool.pipeline.retention import enforce_budget, storage_usage
from egg_eval_tool.pipeline.stages import S2
from egg_eval_tool.schemas import check_schema
from egg_eval_tool.state import FileStateStore

from conftest import write_config

REPLAY = {"replay": {"sample_trays": 6, "max_candidate_checks": 25}}


@pytest.fixture
def full(job_dir):
    d, truth = job_dir
    cfg = write_config(d, analysis=REPLAY)
    st = run_job(cfg)
    assert st["state"] == "completed" and st["phase"] == "done", st.get("post")
    return d, cfg, load_job(cfg), truth


def _brute(job, rc, frames, changes):
    gates = []
    for c in ordered_gates(job.checks()):
        if c.check_code in changes:
            c = replace(c, **changes[c.check_code])
        gates.append(c)
    raw = pd.concat(frames, ignore_index=True)
    idx = first_fail_index(raw, gates)
    gr = np.array([c.grade_code for c in gates] + [job.policy.good_grade()], dtype=object)
    new = np.where(rc.fixed, raw["grade_code"].astype(str).to_numpy(), gr[np.where(idx >= 0, idx, len(gates))])
    gi = {g: i for i, g in enumerate(rc.grades)}
    return np.bincount([gi[x] for x in new], minlength=len(rc.grades))


def test_cascade_engine_equals_full_regrading(full):
    d, cfg, job, _ = full
    rc = ReplayCache(replay_dir(job))
    assert rc.fidelity() > 0.99 and len(rc.units) == 6
    frames = [job.source.load_unit(UnitRef(u, rc.manifest["unit_time"][u]), [g.check_code for g in rc.gates])
              for u in rc.units]
    c1, c2 = rc.candidates[:2]
    moves = []
    for c in (c1, c2):
        g = rc.gate(c)
        b = "upper" if g.direction in ("below", "range") else "lower"
        lim = getattr(g, b)
        s = float(np.nanstd(rc.values(c))) or 1.0
        moves.append(Move(c, b, np.linspace(lim - 2 * s, lim + 2 * s, 5)))
    res = rc.grid(moves)
    for i, t1 in enumerate(moves[0].ts):
        for j, t2 in enumerate(moves[1].ts):
            want = _brute(job, rc, frames, {c1: {moves[0].bound: t1}, c2: {moves[1].bound: t2}})
            assert np.array_equal(res["counts"][i, j], want), (i, j)


def _cascade_pair(rc, truth):
    """A gate whose released elements fail a later gate of another grade (planted in the data)."""
    cas = truth.get("cascade")
    if cas and cas["up"] in rc.candidates:
        return cas["up"], cas["down_grade"]
    for c in rc.candidates:
        p = rc.pos[c]
        sel = (rc.ff[:, 0] == p) & (rc.ff[:, 1] != NONE) & ~rc.fixed
        if sel.sum() < 3:
            continue
        down = pd.Series(rc._pos_grade[rc.ff[sel, 1]]).value_counts()
        for gi, n in down.items():
            if rc.grades[gi] != rc.gate(c).grade_code and n >= 3:
                return c, rc.grades[gi]
    return None, None


def test_loosening_upstream_raises_downstream_side_effect(full):
    d, cfg, job, truth = full
    rc = ReplayCache(replay_dir(job))
    c, down = _cascade_pair(rc, truth)
    assert c, "synthetic data should contain an upstream/downstream gate pair"
    g = rc.gate(c)
    b = "upper" if g.direction in ("below", "range") else "lower"
    lim = getattr(g, b)
    s = float(np.nanstd(rc.values(c)))
    ts = lim + np.linspace(0, 6 * s, 13) * (1 if b == "upper" else -1)
    mv = Move(c, b, np.sort(ts))
    trade = tidy_grid("X", [mv], rc.grid([mv]))
    # ask for grade g to vanish; nothing held: the search loosens and the downstream grade rises
    res = search(trade, "X", [{"group_grade": g.grade_code, "type": "ratio", "value": 0.0}],
                 baseline={"t1": lim}, hold={"enabled": False}, good_grade=rc.good, objective="min_change")
    imp = res.impact.set_index("grade_code")
    assert imp.loc[down, "new_value"] > imp.loc[down, "cur_value"] and bool(imp.loc[down, "side_effect"])
    # holding the downstream grade at its current value makes the two targets conflict
    cur_down = float(imp.loc[down, "cur_value"])
    reachable = float(trade[(trade.grade_code == g.grade_code) & (trade.metric == "ratio")]["value"].min())
    res2 = search(trade, "X", [{"group_grade": g.grade_code, "type": "ratio", "value": reachable},
                               {"group_grade": down, "type": "ratio", "value": cur_down}],
                  baseline={"t1": lim}, hold={"enabled": False}, good_grade=rc.good)
    assert not res2.feasible
    pair = {(x["group_grade"]) for p in res2.conflict_pairs for x in p}
    assert {g.grade_code, down} <= pair


def test_proposals_sweetspots_validation_tables(full):
    d, cfg, job, truth = full
    res = d / "out" / "results"
    for name in ("criteria_proposal", "grade_impact", "sweet_spot", "tradeoff", "validation"):
        df = pd.read_parquet(res / f"{name}.parquet")
        assert not check_schema(name, df), name
    props = pd.read_parquet(res / "criteria_proposal.parquet")
    # the config targets g0010 <= 1 %: its gate gets a proposal that meets it on the sample
    p = props[props["group_grade"] == "g0010"]
    assert len(p) and set(props["decision"]) <= {"adopt", "propose", "review", "keep"}
    sweet = pd.read_parquet(res / "sweet_spot.parquet")
    assert sweet["feasible"].any()
    val = pd.read_parquet(res / "validation.parquet")
    # 6 sample trays: groups shrink so validation keeps 3 trays (not 1 per group)
    assert set(val["decision"]) <= {"pass", "fail"} and (val["n_val_trays"] >= 3).all()
    info = json.loads((res / "results_info.json").read_text())
    assert info["s7"]["replay_trays"] == 6 and info["scenarios"]
    ra = info["s8"]["rank_agreement"]
    assert ("skipped" in ra) or (0 <= ra["overlap"] <= 1)
    # exports
    import openpyxl
    xl = sorted((d / "out").glob("report_*.xlsx"))[-1]
    names = openpyxl.load_workbook(xl, read_only=True).sheetnames
    assert {"합격기준_제안", "리스크", "등급간영향", "스윗스팟"} <= set(names)
    ab = d / "out" / "ai_bundle"
    assert {p.name for p in ab.iterdir()} == {"findings.parquet", "criteria_proposal.parquet", "methodology.json",
                                              "summary.md"}
    for p in (d / "out" / "evidence").rglob("*.parquet"):
        assert not ({"element_id", "egg_id"} & set(pd.read_parquet(p).columns)), p
    assert len(list((d / "out" / "snapshots").iterdir())) == 1


def test_snapshots_keep_and_rank_prev(full):
    from egg_eval_tool.pipeline.post import run_post

    d, cfg, job, _ = full
    for _ in range(2):
        run_post(job, build_replay=False)
    snaps = list((d / "out" / "snapshots").iterdir())
    assert len(snaps) == 3
    imp = pd.read_parquet(d / "out" / "results" / "importance.parquet")
    assert "rank_prev" in imp.columns and imp["rank_prev"].notna().any()


def test_window_retires_old_weeks_to_monthly_summary(job_dir):
    d, truth = job_dir
    w = {"max_workers": 1, "memory_budget_gb": 2, "state_dir": "./.state", "sampling_trays": 4}
    first = run_job(write_config(d, analysis=REPLAY, work={**w, "window_days": None}))
    cfg = write_config(d, analysis=REPLAY, work={**w, "window_days": 10})   # the window moves on
    st = run_job(cfg)
    assert st["state"] == "completed" and st["units_total"] < first["units_total"], st
    job = load_job(cfg)
    store = FileStateStore(job.state_dir)
    gone = json.loads((job.state_dir / "retired.json").read_text())
    assert gone and not any(store.unit_dir(u, S2).exists() for u in gone)
    lt = list((job.state_dir / "longterm").glob("*.parquet"))
    assert lt and {"effect", "grade", "margin"} <= set(pd.concat(pd.read_parquet(p) for p in lt)["kind"])
    # a second run neither queries nor re-adds retired trays
    st2 = run_job(cfg)
    assert st2["units_total"] == st["units_total"] and not set(gone) & set(store.list_done(S2))


def test_storage_budget_cleans_then_blocks(full):
    d, cfg, job, _ = full
    assert (job.state_dir / "replay").exists()
    used = storage_usage(job)["total"]
    job.config["work"]["storage_max_gb"] = used * 0.95 / 1e9      # already over 90 %: clean up
    job.config["work"]["storage_target_gb"] = used * 0.5 / 1e9
    b = enforce_budget(job, pending_units=5)
    assert "replay" in b["actions"] and not (job.state_dir / "replay").exists()
    job.config["work"]["storage_max_gb"] = 1e-6                  # nothing left to clean: wait for the user
    assert enforce_budget(job, pending_units=5)["blocked"]


def test_incremental_equals_full(dataset, tmp_path):
    src, truth = dataset
    units = pd.read_csv(src / "data" / "units.csv", dtype=str)
    cut = units["unit_time"].sort_values().iloc[len(units) // 2]
    b, c = tmp_path / "b", tmp_path / "c"
    for x in (b, c):
        x.mkdir()
        (x / "data").symlink_to(src / "data", target_is_directory=True)
    no_s7 = {"aggregate_after_s2": True, "propose_after_aggregate": False}
    wb = {"max_workers": 1, "memory_budget_gb": 2, "state_dir": "./.state", "sampling_trays": 4, **no_s7}
    cfg_b = write_config(b, data={"date_to": cut}, work=wb)
    run_job(cfg_b)
    cfg_b = write_config(b, data={"date_to": None}, work={**wb, "mode": "incremental"})
    st = run_job(cfg_b)
    assert st["state"] == "completed"
    cfg_c = write_config(c, work=wb)
    (c / ".state").mkdir()
    shutil.copy(b / ".state" / "s1_profile.json", c / ".state" / "s1_profile.json")   # same frozen edges
    run_job(cfg_c)
    mb = pd.read_parquet(b / "out" / "results" / "meta_assoc.parquet").set_index(["group_grade", "check_code"]).sort_index()
    mc = pd.read_parquet(c / "out" / "results" / "meta_assoc.parquet").set_index(["group_grade", "check_code"]).sort_index()
    assert mb.index.equals(mc.index)
    for col in ("n_total", "r_meta", "score", "theta_shrunk"):
        np.testing.assert_allclose(mb[col].to_numpy(float), mc[col].to_numpy(float), rtol=1e-9, atol=1e-12,
                                   equal_nan=True, err_msg=col)


def test_incremental_refuses_changed_edges(job_dir):
    d, _ = job_dir
    cfg = write_config(d, work={"max_workers": 1, "memory_budget_gb": 2, "state_dir": "./.state", "sampling_trays": 4,
                                "aggregate_after_s2": False})
    run_job(cfg)
    cfg = write_config(d, analysis={"stats": {"hist_bins": 16}},
                       work={"max_workers": 1, "memory_budget_gb": 2, "state_dir": "./.state", "sampling_trays": 4,
                             "aggregate_after_s2": False, "mode": "incremental"})
    with pytest.raises(RuntimeError, match="incremental"):
        run_job(cfg)


def test_new_targets_extend_cache_without_rebuild(job_dir):
    from egg_eval_tool.pipeline.replay import build_replay
    from egg_eval_tool.ui.server import App

    d, truth = job_dir
    cfg = write_config(d, analysis={"replay": {"sample_trays": 4, "max_candidate_checks": 3, "cluster_top_k": 0}})
    run_job(cfg)
    job = load_job(cfg)
    rc = ReplayCache(replay_dir(job))
    before = {p.name: p.stat().st_mtime_ns for p in replay_dir(job).glob("*.parquet")}
    have = set(rc.candidates)
    # target a grade whose gates are not cached yet, from the sweet-spot screen
    other = next(c for c in ordered_gates(job.checks()) if c.check_code not in have
                 and c.grade_code not in {t["group_grade"] for t in job.config["targets"]})
    app = App(str(cfg))
    r = app.set_proposal_targets({"targets": [{"group_grade": other.grade_code, "type": "ratio", "value": 0.001},
                                              {"group_grade": "g0001", "type": "ratio", "value": 0.5}]})
    assert r["ok"] and r["targets"] == [{"group_grade": other.grade_code, "type": "ratio", "value": 0.001}]
    job = load_job(cfg)
    man = build_replay(job)
    assert other.check_code in man["candidates"] and set(have) <= set(man["columns"])
    log = [json.loads(x) for x in (job.state_dir / "log.jsonl").read_text().splitlines()]
    last = [x for x in log if x["event"] == "replay_build_done"][-1]
    assert last["built"] == 0 and last["extended"] == 4          # same trays, only the new columns queried
    rc2 = ReplayCache(replay_dir(job))
    assert np.array_equal(rc2.values(rc.candidates[0]), rc.values(rc.candidates[0]), equal_nan=True)
    # added values line up with the elements: replaying the new gate at its own limit is unchanged
    g = rc2.gate(other.check_code)
    b = "upper" if g.direction in ("below", "range") else "lower"
    res = rc2.grid([Move(other.check_code, b, np.array([getattr(g, b)]))])
    assert np.array_equal(res["counts"][0, 0], rc2.base_counts())
    assert set(before) == {p.name for p in replay_dir(job).glob("*.parquet")}


def test_hold_allows_sampling_noise_and_fidelity_guard(full):
    from egg_eval_tool.methods.sweetspot import effective_targets
    from egg_eval_tool.pipeline.propose import run_propose

    wide = pd.DataFrame({("g9", "ratio"): [3 / 1000, 4 / 1000]})
    wide.columns = pd.MultiIndex.from_tuples(wide.columns)
    plain = effective_targets(wide, [], 0, {"tolerance": 0.001})[0]["value"]
    noisy = effective_targets(wide, [], 0, {"tolerance": 0.001, "n": 1000, "noise_z": 2.0})[0]["value"]
    assert plain < 4 / 1000 < noisy          # one more element out of three is not a violation any more

    d, cfg, job, _ = full
    job.config["analysis"]["replay"]["min_fidelity"] = 1.01   # nothing can reach it
    info = run_propose(job, build=False)
    props = pd.read_parquet(d / "out" / "results" / "criteria_proposal.parquet")
    assert info["warning"] and not props["decision"].isin(["propose", "adopt"]).any()
    assert props["warning"].notna().all() if len(props) else True


def test_results_marked_when_settings_change(full):
    import yaml
    from egg_eval_tool.ui.server import App

    d, cfg, job, truth = full

    def basis(**edit):
        raw = yaml.safe_load(cfg.read_text(encoding="utf-8"))
        for path, v in edit.items():
            node = raw
            keys = path.split("__")
            for k in keys[:-1]:
                node = node.setdefault(k, {})
            node[keys[-1]] = v
        p = d / "edited.yaml"
        p.write_text(yaml.safe_dump(raw, allow_unicode=True), encoding="utf-8")
        return App(p).status()["basis"]

    same = App(cfg).status()["basis"]
    assert same["recorded"] and not same["stale"] and same["steps"] == {"S3": "fresh", "S7": "fresh", "S8": "fresh"}
    b = basis(data__date_to="2001-01-01")
    assert b["stale"] and b["needs_run"] and b["steps"]["S3"] == "stale" and b["steps"]["S8"] == "stale"
    assert any(x["label"] == "분석 기간" for x in b["diff"])
    b = basis(analysis__score__pi_min=0.9)   # scoring only: re-aggregate is enough
    assert b["stale"] and not b["needs_run"] and [x["part"] for x in b["diff"]] == ["analysis"]
    b = basis(targets=[{"group_grade": "g0010", "type": "ratio", "value": 0.02}])   # proposals only
    assert b["steps"] == {"S3": "fresh", "S7": "stale", "S8": "stale"} and not b["needs_run"]
    b = basis(work__max_workers=3)   # no effect on results
    assert not b["stale"]


def test_failed_trays_do_not_look_like_a_crash_and_few_are_left_out(job_dir, monkeypatch):
    import argparse
    from egg_eval_tool.cli import _cmd_run
    from egg_eval_tool.state.store import read_json

    d, truth = job_dir
    job0 = load_job(write_config(d))
    bad = job0.source.list_units(job0.config)[0].unit_id
    monkeypatch.setenv("EGG_EVAL_FAULT_FAIL_UNIT", bad)
    # default share (2%): one of the trays failing holds back aggregation, but the run ends normally
    cfg = write_config(d, analysis=REPLAY)
    st = run_job(cfg)
    assert st["state"] == "partial" and st["failed_units"] == [bad] and "excluded_units" not in st
    assert not (d / "out" / "results" / "results_info.json").exists()
    assert _cmd_run(argparse.Namespace(config=str(cfg), max_units=None, workers=None)) == 0
    # a larger allowed share: aggregate without the failed tray and note it on the result
    cfg = write_config(d, analysis=REPLAY, work={"max_workers": 1, "memory_budget_gb": 2, "state_dir": "./.state",
                                                   "sampling_trays": 4, "max_failed_share": 0.5})
    st = run_job(cfg)
    assert st["excluded_units"] == 1 and st["phase"] in ("done", "post_partial")
    info = read_json(d / "out" / "results" / "results_info.json")
    assert info["excluded_failed"] == 1 and info["units"] == st["units_total"] - 1
