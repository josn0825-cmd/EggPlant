"""Live S2 throughput / ETA from tray completions (run page)."""
from egg_eval_tool.orchestrator.progress import Progress


def test_rate_eta_and_history():
    p = Progress(total=100, done=10, workers=4, replay_trays=8, window=10, sample_s=30)
    t0 = p.started
    for i in range(20):                       # 2 trays per minute
        p.add(seconds=120.0, load_seconds=100.0, now=t0 + 30 * (i + 1))
        s = p.snapshot(busy=4, now=t0 + 30 * (i + 1))
    assert abs(s["rate_recent_per_min"] - 2.0) < 1e-9 and abs(s["rate_overall_per_min"] - 2.0) < 1e-9
    assert s["done"] == 30 and abs(s["eta_seconds"] - 70 / 2 * 60) < 1e-6
    assert abs(s["per_tray_load_s"] - 100) < 1e-9 and abs(s["per_tray_compute_s"] - 20) < 1e-9
    assert s["post_eta_seconds"] == 8 * 100 / 4 + 30 and len(s["history"]) >= 10
    for i in range(10):                       # workers halved: the 5-minute rate follows within 5 minutes
        p.add(seconds=120.0, load_seconds=100.0, now=t0 + 600 + 60 * (i + 1))
    s = p.snapshot(busy=2, now=t0 + 1200)
    assert abs(s["rate_recent_per_min"] - 1.0) < 1e-9 and s["rate_overall_per_min"] == 1.5


def test_recent_rate_reacts_within_five_minutes_and_slow_trays_fall_back():
    p = Progress(total=1000, done=0, workers=2)
    t0 = p.started
    for i in range(40):                       # 1 tray per minute for 40 minutes
        p.add(60.0, 30.0, now=t0 + 60 * (i + 1))
    for i in range(20):                       # then 4 per minute (more workers) for 5 minutes
        p.add(60.0, 30.0, now=t0 + 2400 + 15 * (i + 1))
    assert abs(p.snapshot(now=t0 + 2700)["rate_recent_per_min"] - 4.0) < 1e-9
    q = Progress(total=100, done=0, workers=1)   # one tray every 4 minutes: fewer than 3 in 5 min
    for i in range(5):
        q.add(240.0, 200.0, now=q.started + 240 * (i + 1))
    assert abs(q.snapshot(now=q.started + 1200)["rate_recent_per_min"] - 0.25) < 1e-9


def test_history_is_thinned():
    p = Progress(total=10_000, done=0, workers=1, sample_s=1, max_points=50)
    for i in range(500):
        p.add(1.0, 0.5, now=p.started + i + 1)
        p.snapshot(now=p.started + i + 1)
    assert len(p.hist) <= 50 and p.hist[0][1] == 0


def test_replace_waits_out_a_reader_and_status_write_never_ends_the_run(tmp_path, monkeypatch):
    import os as _os
    from egg_eval_tool.state import store as st

    real, calls = _os.replace, {"n": 0}

    def flaky(a, b):   # Windows: the target is open in another process for a moment
        calls["n"] += 1
        if calls["n"] <= 3:
            raise PermissionError(13, "in use")
        return real(a, b)

    monkeypatch.setattr(st.os, "replace", flaky)
    st.atomic_write_json(tmp_path / "x.json", {"a": 1})
    assert st.read_json(tmp_path / "x.json") == {"a": 1} and calls["n"] == 4

    def always(a, b):
        raise PermissionError(13, "in use")

    monkeypatch.setattr(st.os, "replace", always)
    monkeypatch.setattr(st.time, "sleep", lambda s: None)
    s = st.FileStateStore(tmp_path / "state")
    s.write_status({"state": "running"})   # skipped, not raised
    assert any(r["event"] == "status_write_skipped" for r in s.tail_log(10))
    assert not list((tmp_path / "state").glob(".status.json.*.tmp"))
