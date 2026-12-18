"""Start-up and after-settings loading stay quick: the first screens do not hash tray files,
wait for the check catalog, or read the result tables again."""
import threading
import time

from egg_eval_tool import config as cfgmod
from egg_eval_tool.config import load_job
from egg_eval_tool.pipeline import basis as rb
from egg_eval_tool.state import FileStateStore
from egg_eval_tool.state import store as storemod

from conftest import write_config


def _commit(st, unit, stage="S"):
    tmp = st.tmp_dir(unit, stage)
    (tmp / "a.txt").write_text(unit)
    st.commit_unit(unit, stage, tmp)


def test_screen_listing_opens_no_data_file(tmp_path, monkeypatch):
    st = FileStateStore(tmp_path)
    for u in ("u1", "u2", "u3"):
        _commit(st, u)
    hashed = []
    orig = storemod.dir_checksum
    monkeypatch.setattr(storemod, "dir_checksum", lambda p, *a, **k: (hashed.append(p), orig(p, *a, **k))[1])
    storemod._LISTED.clear(), storemod._MARKED.clear()
    assert st.list_done("S", verify=False) == ["u1", "u2", "u3"]
    assert hashed == []                                    # markers only
    time.sleep(0.01)
    _commit(st, "u4")                                      # a new commit shows up, older markers are not read again
    reads = []
    orig_read = storemod.read_json
    monkeypatch.setattr(storemod, "read_json", lambda p, *a, **k: (reads.append(str(p)), orig_read(p, *a, **k))[1])
    assert st.list_done("S", verify=False) == ["u1", "u2", "u3", "u4"]
    assert len([r for r in reads if "u1" in r or "u2" in r or "u3" in r]) == 0
    assert st.list_done("S") == ["u1", "u2", "u3", "u4"] and hashed    # the pipeline still verifies


def test_screen_listing_skips_folders_without_a_marker(tmp_path):
    st = FileStateStore(tmp_path)
    _commit(st, "u1")
    stage_dir = next(p.parent for p in st.root.rglob(storemod.MARKER))
    half = stage_dir.parent / "half"
    half.mkdir()
    (half / "a.txt").write_text("x")
    storemod._LISTED.clear(), storemod._MARKED.clear()
    assert st.list_done("S", verify=False) == ["u1"]


def test_catalog_survives_a_settings_reload_and_a_restart(job_dir, monkeypatch):
    d, _ = job_dir
    cfgmod._CHECKS.clear()
    job = load_job(write_config(d))
    a = job.checks()
    assert (job.state_dir / "catalog_cache.json").exists()
    # the same settings loaded again (what saving the settings does): no read at all
    job2 = load_job(write_config(d, data={"date_to": "2099-01-01"}))
    calls = []
    orig = job2.criteria.list_checks
    job2.criteria.list_checks = lambda: (calls.append(1), orig())[1]
    assert job2.checks_ready()
    assert job2.checks() == a and calls == []
    # a new process: read from the state folder, not from the catalog file
    cfgmod._CHECKS.clear()
    assert not job2.checks_ready()
    assert job2.checks() == a and calls == []
    # the catalog file changed: the kept copy is not used
    cfgmod._CHECKS.clear()
    f = d / "data" / "check_catalog.csv"
    real = f.resolve()
    (d / "data").unlink()
    (d / "data").mkdir()
    for p in real.parent.iterdir():
        if p.name != f.name:
            (d / "data" / p.name).symlink_to(p)
    f.write_text(real.read_text() + "\n")
    job3 = load_job(write_config(d))
    orig3 = job3.criteria.list_checks
    job3.criteria.list_checks = lambda: (calls.append(1), orig3())[1]
    assert job3.checks() == a and calls == [1]


def test_two_callers_read_the_catalog_once(job_dir):
    d, _ = job_dir
    cfgmod._CHECKS.clear()
    job = load_job(write_config(d))
    (job.state_dir / "catalog_cache.json").unlink(missing_ok=True)
    calls = []
    orig = job.criteria.list_checks

    def slow():
        calls.append(1)
        time.sleep(0.2)
        return orig()

    job.criteria.list_checks = slow
    ts = [threading.Thread(target=job.checks) for _ in range(4)]
    [t.start() for t in ts], [t.join() for t in ts]
    assert len(calls) == 1


def test_status_does_not_wait_for_the_catalog(job_dir):
    d, _ = job_dir
    cfgmod._CHECKS.clear()
    job = load_job(write_config(d))
    (job.state_dir / "catalog_cache.json").unlink(missing_ok=True)
    gate = threading.Event()
    orig = job.criteria.list_checks
    job.criteria.list_checks = lambda: (gate.wait(5), orig())[1]
    t0 = time.time()
    cur = rb.current(job, wait=False)
    assert time.time() - t0 < 1 and cur["pending"] and cur["criteria"] is None
    # an unread catalog is never taken for a changed one
    recorded = {"basis": {"S3": {**cur, "criteria": "something else", "n_checks": 1}}}
    assert not [x for x in rb.compare(recorded, cur, None)["diff"] if x["part"] == "criteria"]
    gate.set()
    full = rb.current(job)
    assert not full["pending"] and full["criteria"] and full["n_checks"] > 0
    assert rb.current(job, wait=False)["criteria"] == full["criteria"]
    assert [x for x in rb.compare(recorded, full, None)["diff"] if x["part"] == "criteria"]


def test_first_status_is_quick_and_a_reload_keeps_what_was_read(job_dir):
    from egg_eval_tool.ui.server import App

    d, _ = job_dir
    cfgmod._CHECKS.clear()
    app = App(str(write_config(d)))
    gate = threading.Event()
    orig = app.job.criteria.list_checks
    app.job.criteria.list_checks = lambda: (gate.wait(5), orig())[1]
    t0 = time.time()
    st = app.status()
    assert time.time() - t0 < 2
    assert "catalog_ready" in st and "worker_pid" in st and st["worker_pid"] is None
    gate.set()
    app.job.checks()
    assert app.status()["catalog_ready"]
    # saving the settings loads them again: the tables already read and the catalog stay
    app.src._cache["marker"] = ("sig", "kept")
    app.reload()
    assert app.src._cache.get("marker") == ("sig", "kept")
    calls = []
    orig2 = app.job.criteria.list_checks
    app.job.criteria.list_checks = lambda: (calls.append(1), orig2())[1]
    assert app.status()["catalog_ready"] and app.job.checks() and calls == []


def test_evidence_views_load_together(tmp_path, monkeypatch):
    """Two callers at once (the start-up warm-up and the first screen): neither sees an index without its curves."""
    import pandas as pd

    from egg_eval_tool.export import evidence_cache as ec

    keys = [f"g{i:04d}|c" for i in range(40)]
    pd.DataFrame({"key": keys}).to_parquet(tmp_path / "evidence_index.parquet")
    pd.DataFrame([{"key": k, "group": g, "bin": b, "lo": 0.0, "hi": 1.0, "share": 0.5, "count": 1}
                  for k in keys for g in ("good", "grade") for b in (0, 1)]).to_parquet(tmp_path / "evidence_dist.parquet")
    pd.DataFrame({"key": keys, "week": 1, "effect": 0.0, "se": 0.0, "n": 1}).to_parquet(tmp_path / "evidence_trend.parquet")
    for t in ec.TABLES:
        assert (tmp_path / f"{t}.parquet").exists()
    cache = ec.EvidenceCache(tmp_path)
    orig, gate = pd.read_parquet, threading.Event()

    def slow(p, *a, **k):
        if "dist" in str(p):
            gate.set()
            time.sleep(0.15)
        return orig(p, *a, **k)

    monkeypatch.setattr(ec.pd, "read_parquet", slow)
    t = threading.Thread(target=cache.keys)
    t.start()
    gate.wait(5)
    ks = cache.keys()                                      # arrives while the first load is under way
    assert ks and all(k in cache.dist and k in cache.trend for k in ks)
    t.join()
