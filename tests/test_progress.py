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
    for i in range(10):                       # workers halved: the recent rate follows within the window
        p.add(seconds=120.0, load_seconds=100.0, now=t0 + 600 + 60 * (i + 1))
    s = p.snapshot(busy=2, now=t0 + 1200)
    assert abs(s["rate_recent_per_min"] - 1.0) < 1e-9 and s["rate_overall_per_min"] == 1.5


def test_history_is_thinned():
    p = Progress(total=10_000, done=0, workers=1, sample_s=1, max_points=50)
    for i in range(500):
        p.add(1.0, 0.5, now=p.started + i + 1)
        p.snapshot(now=p.started + i + 1)
    assert len(p.hist) <= 50 and p.hist[0][1] == 0
