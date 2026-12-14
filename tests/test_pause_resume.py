import os
import subprocess
import sys
import time

from egg_eval_tool.pipeline import S2
from egg_eval_tool.state import FileStateStore

from conftest import ROOT, write_config


def _wait(pred, timeout=60):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if pred():
            return True
        time.sleep(0.2)
    return False


def test_pause_resume_stop_via_control_file(job_dir):
    d, _ = job_dir
    write_config(d)
    env = dict(os.environ, PYTHONPATH=str(ROOT / "src"), EGG_EVAL_TEST_UNIT_DELAY="0.6")
    p = subprocess.Popen([sys.executable, "-m", "egg_eval_tool", "run", "--config", str(d / "job.yaml")], env=env,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=d)
    store = FileStateStore(d / ".state")
    try:
        assert _wait(lambda: store.read_status().get("units_done", 0) >= 1)
        store.set_control("pause")
        assert _wait(lambda: store.read_status().get("state") == "paused")
        n_paused = len(store.list_done(S2))
        time.sleep(1.5)
        assert len(store.list_done(S2)) <= n_paused + 1  # at most the in-flight unit finishes
        store.set_control("stop")
        p.wait(timeout=60)
        st = store.read_status()
        assert st["state"] == "stopped" and st["units_done"] < st["units_total"]
    finally:
        if p.poll() is None:
            p.kill()
    # resume: a new run continues from the committed units
    r = subprocess.run([sys.executable, "-m", "egg_eval_tool", "run", "--config", str(d / "job.yaml")],
                       env=dict(os.environ, PYTHONPATH=str(ROOT / "src")), capture_output=True, text=True, cwd=d)
    assert r.returncode == 0, r.stderr
    assert store.read_status()["state"] == "completed"
    assert len(store.list_done(S2)) == 8
