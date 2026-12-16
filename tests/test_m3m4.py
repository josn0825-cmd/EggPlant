"""Sample cache, ranking check, retention, storage budget, incremental mode, exports."""
import json
import shutil

import numpy as np
import pandas as pd
import pytest

from egg_eval_tool.config import load_job
from egg_eval_tool.methods.replay import ReplayCache
from egg_eval_tool.orchestrator.runner import run_job
from egg_eval_tool.pipeline.replay import replay_dir
from egg_eval_tool.pipeline.retention import enforce_budget, storage_usage
from egg_eval_tool.pipeline.stages import S2
from egg_eval_tool.state import FileStateStore

from conftest import write_config

REPLAY = {"replay": {"sample_trays": 6}}


@pytest.fixture
def full(job_dir):
    d, truth = job_dir
    cfg = write_config(d, analysis=REPLAY)
    st = run_job(cfg)
    assert st["state"] == "completed" and st["phase"] == "done", st.get("post")
    return d, cfg, load_job(cfg), truth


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


def test_more_candidates_extend_cache_without_rebuild(job_dir):
    from egg_eval_tool.pipeline.monitor import pick_pairs
    from egg_eval_tool.pipeline.replay import build_replay

    d, truth = job_dir
    cfg = write_config(d, analysis={"replay": {"sample_trays": 4}, "monitor": {"per_grade": 1}})
    assert run_job(cfg)["state"] == "completed"
    job = load_job(cfg)
    rc = ReplayCache(replay_dir(job))
    have = list(rc.manifest["columns"])
    before = {p.name: p.stat().st_mtime_ns for p in replay_dir(job).glob("*.parquet")}
    assert have and set(have) == set(pick_pairs(job, d / "out" / "results")["check_code"])
    job.config["analysis"]["monitor"]["per_grade"] = 4            # more candidates: more raw columns
    man = build_replay(job)
    assert set(have) < set(man["columns"])
    log = [json.loads(x) for x in (job.state_dir / "log.jsonl").read_text().splitlines()]
    last = [x for x in log if x["event"] == "replay_build_done"][-1]
    assert last["built"] == 0 and last["extended"] == 4          # same trays, only the new columns queried
    rc2 = ReplayCache(replay_dir(job))
    assert np.array_equal(rc2.values(have[0]), rc.values(have[0]), equal_nan=True)
    assert np.array_equal(rc2.label, rc.label) and set(before) == {p.name for p in replay_dir(job).glob("*.parquet")}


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
    b = basis(analysis__monitor__burden_target=0.1)   # monitoring definitions only
    assert b["steps"] == {"S3": "fresh", "S7": "stale", "S8": "fresh"} and not b["needs_run"]
    assert [x["part"] for x in b["diff"]] == ["monitor"]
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
