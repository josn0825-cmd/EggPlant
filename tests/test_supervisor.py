"""Supervised worker pool: crash fallback, recycling, hang guard, memory governor."""
import os
import time

from egg_eval_tool.orchestrator import runner, supervisor, sysmem
from egg_eval_tool.pipeline import S2
from egg_eval_tool.state import FileStateStore

from conftest import write_config


def _units(d):
    import pandas as pd
    return sorted(pd.read_csv(d / "data" / "units.csv", dtype=str)["tray_id"])


def test_worker_crash_is_requeued_and_slot_respawns(job_dir, monkeypatch):
    d, _ = job_dir
    cfg = write_config(d, work={"max_workers": 2, "supervisor": {"backoff_base_s": 0.2, "low_priority": False}})
    victim = _units(d)[0]
    monkeypatch.setenv("EGG_EVAL_FAULT_WORKER_CRASH", victim)
    st = runner.run_job(cfg, workers=2)
    store = FileStateStore(d / ".state")
    assert st["state"] == "completed" and len(store.list_done(S2)) == 8
    kinds = [e["kind"] for e in st["governor"]["events"]]
    assert "worker_exit" in kinds and "unit_retry" in kinds
    assert sum(w["restarts"] for w in st["workers_live"]) >= 1


def test_workers_recycle_after_n_units(job_dir):
    d, _ = job_dir
    cfg = write_config(d, work={"max_workers": 2, "supervisor": {"max_units_per_worker": 1, "low_priority": False}})
    st = runner.run_job(cfg, workers=2)
    assert st["state"] == "completed"
    assert all(w["restarts"] == 0 for w in st["workers_live"])            # recycling is not a crash
    assert sum(w["units_done"] for w in st["workers_live"]) == 8


def test_hang_guard_gives_up_after_max_attempts(job_dir, monkeypatch):
    d, _ = job_dir
    cfg = write_config(d, work={"max_workers": 2, "supervisor": {
        "unit_timeout_min_s": 0.6, "unit_timeout_factor": 0, "max_attempts": 2, "backoff_base_s": 0.1,
        "governor_interval_s": 0.2, "crash_limit": 1000, "low_priority": False}})
    monkeypatch.setenv("EGG_EVAL_TEST_UNIT_DELAY", "3")
    st = runner.run_job(cfg, workers=2, max_units=2)
    assert st["units_failed"] == 2
    assert any(e["kind"] == "hang_kill" for e in st["governor"]["events"])


class _Store:
    def __init__(self):
        self.logged = []

    def log(self, ev, **kw):
        self.logged.append(ev)

    def write_status(self, s):
        pass

    def get_control(self):
        return "run"


def _sup(monkeypatch, used):
    monkeypatch.setattr(sysmem, "system", lambda: (32.0, 32.0 * (1 - used)))
    s = supervisor.Supervisor(cfg={"work": {"supervisor": {"grow_after_s": 0, "shrink_cooldown_s": 0}}},
                              base_dir=".", payload={}, store=_Store(), status={}, units=[], n_max=8,
                              est_unit_gb=1.0, on_result=lambda r: None, unit_seconds=lambda: [])
    return s


def test_memory_governor_thresholds(monkeypatch):
    s = _sup(monkeypatch, 0.50)
    s.n_max = 8  # pretend an 8-core PC
    s.target = 6
    monkeypatch.setattr(sysmem, "system", lambda: (32.0, 32.0 * 0.12))   # 88 % used -> pause new units
    s._govern(); assert s.admission == "mem_pause" and s.target == 6
    monkeypatch.setattr(sysmem, "system", lambda: (32.0, 32.0 * 0.08))   # 92 % used -> shrink
    s._govern(); assert s.admission == "mem_shrink" and s.target < 6
    t = s.target
    monkeypatch.setattr(sysmem, "system", lambda: (32.0, 32.0 * 0.5))    # calm -> grow back (needs queued work)
    s.queue.append({"unit_id": "u"})
    s._calm_since = time.time() - 1; s.last_change = time.time() - 1
    s._govern(); assert s.target == t + 1
    # admission needs room for the estimated unit peak on top of the reserve
    monkeypatch.setattr(sysmem, "system", lambda: (32.0, 2.0))
    s._govern()
    assert s._can_admit() is False


def test_initial_target_fits_memory(monkeypatch):
    monkeypatch.setattr(sysmem, "system", lambda: (32.0, 5.5))   # (5.5 - 1.5 reserve) // 1.0 GB = 4
    s = _sup(monkeypatch, 0.0)
    monkeypatch.setattr(sysmem, "system", lambda: (32.0, 5.5))
    assert s._initial_target() == min(4, s.n_max)


def test_regrow_in_steps_and_memory_stops_are_not_crashes(monkeypatch):
    s = _sup(monkeypatch, 0.50)
    s.n_max, s.target = 8, 2
    for i in range(10):
        s.queue.append({"unit_id": f"u{i}"})
    # 80 % used: between resume (75 %) and pause (85 %) -> hold, and say why
    monkeypatch.setattr(sysmem, "system", lambda: (32.0, 32.0 * 0.20))
    s._govern(); assert s.target == 2 and "75%" in s.grow_wait
    # plenty of room: grows by more than one at a time, capped at half again (at least 2)
    monkeypatch.setattr(sysmem, "system", lambda: (32.0, 20.0))
    s._calm_since = s.last_change = time.time() - 1
    s._govern(); assert s.target == 4
    s._calm_since = s.last_change = time.time() - 1
    s._govern(); assert s.target == 6
    # a worker the governor stopped for memory is not a crash: no back-off growth, no grow hold
    slot = s.slots[0]
    slot.proc = type("P", (), {"poll": lambda self: -9, "returncode": -9, "join": lambda self, t=None: None,
                               "is_alive": lambda self: False, "exitcode": -9})()
    slot.state, slot.unit, slot.kill_reason = "busy", {"unit_id": "u0"}, "memory"
    slot.conn = None
    s._reap()
    assert slot.state == "empty" and slot.last_exit == "memory"
    assert not s.crashes and slot.crash_streak == 0 and slot.restarts == 0
    assert list(s.queue)[0]["unit_id"] == "u0"   # its tray goes back to the front
