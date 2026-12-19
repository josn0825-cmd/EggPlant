"""A start that would process committed trays again asks first; a finished fill-in turns its switches off."""
import json
import os
import time

import yaml

from egg_eval_tool.orchestrator.runner import run_job
from egg_eval_tool.pipeline import basis, rework
from egg_eval_tool.state.store import FileStateStore
from egg_eval_tool.ui.server import App

from conftest import write_config

S2 = "S2_unit_association"


def _strip(store, uid, key="screen"):
    m = store.unit_dir(uid, S2) / "_DONE.json"
    j = json.loads(m.read_text())
    j.pop(key, None)
    m.write_text(json.dumps(j))


def _starts(app):
    calls = []
    app.start = lambda: calls.append(1) or {"ok": True, "pid": 0}   # no real worker in a test
    return calls


def test_plan_counts_fill_in_and_the_start_asks_first(job_dir):
    d, _ = job_dir
    cfg = write_config(d, work={"max_workers": 1, "memory_budget_gb": 2, "state_dir": "./.state", "sampling_trays": 4,
                                "monitor_after_aggregate": False})
    app = App(str(cfg))
    assert app.rework_plan()["redo"] == 0                                    # nothing committed yet
    assert run_job(cfg)["state"] == "completed"
    app.reload()
    store = FileStateStore(app.job.state_dir)
    done = store.list_done(S2)
    assert app.rework_plan() == {**app.rework_plan(), "committed": len(done), "redo": 0}
    _strip(store, done[0])
    _strip(store, done[1])
    assert app.rework_plan()["redo"] == 0                                    # switch off: those trays are kept as they are
    before = basis.current(app.job)["analysis"]
    assert app.save_config_form({"analysis.screen.backfill": True})["ok"]
    assert basis.current(app.job)["analysis"] == before                       # the switch does not make results look stale
    p = app.rework_plan()
    assert p["redo"] == 2 and p["reasons"] == [{"key": "screen", "trays": 2}] and p["flags"]["screen"]

    calls = _starts(app)
    r = app.control("start")
    assert r["need_confirm"] and r["rework"]["redo"] == 2 and not calls    # asked, nothing started
    assert app.control("resume").get("need_confirm") and not calls
    assert app.control("start", confirm_rework=True)["ok"] and calls == [1]
    assert app.control("resume")["ok"] and calls == [1, 1]                   # a confirmed fill-in is not asked about again
    assert app.save_config_form({"analysis.grid.backfill": True})["ok"]
    if rework.flags(app.job.config)["grid"]:
        _strip(store, done[2], "grid")
        assert app.control("start").get("need_confirm")                     # other switches: asked again


def test_skip_turns_the_switches_off_and_starts(job_dir):
    d, _ = job_dir
    cfg = write_config(d, analysis={"screen": {"backfill": True}},
                       work={"max_workers": 1, "memory_budget_gb": 2, "state_dir": "./.state", "sampling_trays": 4, "monitor_after_aggregate": False})
    assert run_job(cfg)["state"] == "completed"
    app = App(str(cfg))
    store = FileStateStore(app.job.state_dir)
    _strip(store, store.list_done(S2)[0])
    calls = _starts(app)
    assert app.control("start").get("need_confirm") and not calls
    assert app.control("start", skip_backfill=True)["ok"] and calls == [1]
    assert app.config_form()["analysis.screen.backfill"] in (None, False)
    assert app.rework_plan()["redo"] == 0


def test_changed_edges_ask_every_time(job_dir):
    d, _ = job_dir
    cfg = write_config(d, work={"max_workers": 1, "memory_budget_gb": 2, "state_dir": "./.state", "sampling_trays": 4, "monitor_after_aggregate": False})
    assert run_job(cfg)["state"] == "completed"
    raw = yaml.safe_load(cfg.read_text())
    raw.setdefault("analysis", {}).setdefault("stats", {})["hist_bins"] = 17
    app = App(str(cfg))
    assert app.save_config(yaml.safe_dump(raw))["ok"]
    p = app.rework_plan()
    n = len(FileStateStore(app.job.state_dir).list_done(S2))
    assert p["edges"] and p["redo"] == n and p["reasons"] == [{"key": "edges", "trays": n}]
    calls = _starts(app)
    assert app.control("start").get("need_confirm")
    assert app.control("start", confirm_rework=True)["ok"] and calls == [1]
    assert app.control("start").get("need_confirm")                         # not remembered: the next start asks again


def test_a_finished_run_turns_the_switches_off(job_dir):
    d, _ = job_dir
    cfg = write_config(d, analysis={"screen": {"backfill": True}},
                       work={"max_workers": 1, "memory_budget_gb": 2, "state_dir": "./.state", "sampling_trays": 4, "monitor_after_aggregate": False})
    assert run_job(cfg)["state"] == "completed"
    store = FileStateStore(d / ".state")
    _strip(store, store.list_done(S2)[0])
    time.sleep(0.05)
    os.utime(cfg, (time.time() - 5, time.time() - 5))                        # the settings were saved before this run
    st = run_job(cfg)
    assert st["rework"] == {"trays": 1, "screen": True, "grid": False, "done": True}
    app = App(str(cfg))
    note = app.status()["backfill_reset"]
    assert note and note["switches"] == ["screen"] and note["trays"] == 1
    assert app.config_form()["analysis.screen.backfill"] in (None, False)
    assert app.status()["backfill_reset"]["at"] == note["at"]                # shown for a while, written once
    assert len(list(d.glob("job.bak.*.yaml"))) == 1


def test_settings_saved_during_the_run_are_left_alone(job_dir):
    d, _ = job_dir
    cfg = write_config(d, analysis={"screen": {"backfill": True}},
                       work={"max_workers": 1, "memory_budget_gb": 2, "state_dir": "./.state", "sampling_trays": 4, "monitor_after_aggregate": False})
    st = run_job(cfg)
    os.utime(cfg, (time.time() + 60, time.time() + 60))                     # saved after the run started
    app = App(str(cfg))
    app.store.write_status({**st, "rework": {"trays": 3, "screen": True, "grid": False, "done": True}})
    assert app.status()["backfill_reset"] is None
    assert app.config_form()["analysis.screen.backfill"] is True
