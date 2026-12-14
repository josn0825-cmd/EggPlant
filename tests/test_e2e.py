import json
import os
import subprocess
import sys
import textwrap

import pandas as pd

from egg_eval_tool.config import load_job
from egg_eval_tool.orchestrator import run_job
from egg_eval_tool.pipeline import S2, load_unit_tables
from egg_eval_tool.schemas import check_schema
from egg_eval_tool.state import FileStateStore

from conftest import ROOT, write_config


def _markers(store, ids):
    return {u: json.loads((store.unit_dir(u, S2) / "_DONE.json").read_text())["committed"] for u in ids}


def test_full_run_schema_and_signal(job_dir):
    d, truth = job_dir
    cfg = write_config(d)
    st = run_job(cfg)
    assert st["state"] == "completed" and st["units_done"] == st["units_total"] == 8
    store = FileStateStore(d / ".state")
    ids = store.list_done(S2)
    assoc = load_unit_tables(store, ids, "unit_assoc")
    stats = load_unit_tables(store, ids, "unit_stats")
    assert not check_schema("unit_assoc", assoc) and not check_schema("unit_stats", stats)
    assert truth["composite_check"] not in set(assoc["check_code"])  # label leakage guard
    sig = assoc[(assoc.group_grade == truth["signal"]["grade"]) & (assoc.check_code == truth["signal"]["check"])]
    w = 1 / sig["se"] ** 2
    pooled = (w * sig["effect_size"]).sum() / w.sum()
    assert pooled < -0.15  # planted: lower values for the signal grade
    two = truth["two_sided"]
    t = assoc[assoc.check_code == two["check"]].groupby("group_grade")["effect_size"].mean()
    assert t[two["high_grade"]] > 0 > t[two["low_grade"]]


def test_rerun_skips_committed_units(job_dir):
    d, _ = job_dir
    cfg = write_config(d)
    run_job(cfg)
    store = FileStateStore(d / ".state")
    before = _markers(store, store.list_done(S2))
    st = run_job(cfg)
    assert st["units_pending"] == 0
    assert _markers(store, store.list_done(S2)) == before


def test_corrupted_unit_is_recomputed_alone(job_dir):
    d, _ = job_dir
    cfg = write_config(d)
    run_job(cfg)
    store = FileStateStore(d / ".state")
    ids = store.list_done(S2)
    before = _markers(store, ids)
    victim, gone = ids[2], ids[5]
    with open(store.unit_dir(victim, S2) / "unit_stats.parquet", "ab") as f:
        f.write(b"x")  # checksum mismatch
    (store.unit_dir(gone, S2) / "_DONE.json").unlink()  # missing marker
    st = run_job(cfg)
    assert st["state"] == "completed" and st["units_pending"] == 2
    after = _markers(store, store.list_done(S2))
    changed = {u for u in ids if after[u] != before[u]}
    assert changed == {victim, gone}


def _run_cli(d, env_extra):
    env = dict(os.environ, **env_extra)
    env["PYTHONPATH"] = str(ROOT / "src")
    return subprocess.run([sys.executable, "-m", "egg_eval_tool", "run", "--config", str(d / "job.yaml")],
                          env=env, capture_output=True, text=True, cwd=d)


def test_hard_crash_then_resume_no_duplicates(job_dir):
    d, _ = job_dir
    write_config(d)
    r = _run_cli(d, {"EGG_EVAL_FAULT_AFTER_UNITS": "3"})
    assert r.returncode == 18, r.stderr
    store = FileStateStore(d / ".state")
    assert len(store.list_done(S2)) == 3
    r2 = _run_cli(d, {})
    assert r2.returncode == 0, r2.stderr
    ids = store.list_done(S2)
    assert len(ids) == len(set(ids)) == 8
    assoc = load_unit_tables(store, ids, "unit_assoc")
    assert not assoc.duplicated(["tray_id", "group_grade", "check_code"]).any()


def test_crash_between_write_and_commit_leaves_no_partial(job_dir):
    d, _ = job_dir
    write_config(d)
    r = _run_cli(d, {"EGG_EVAL_FAULT_BEFORE_COMMIT": "tray_0002"})
    assert r.returncode == 17
    store = FileStateStore(d / ".state")
    assert "tray_0002" not in store.list_done(S2)
    assert any(p.name.startswith(".tmp-") for p in (store.root / "units" / S2).iterdir())
    r2 = _run_cli(d, {})
    assert r2.returncode == 0, r2.stderr
    assert len(store.list_done(S2)) == 8
    assert not any(p.name.startswith(".tmp-") for p in (store.root / "units" / S2).iterdir())


def test_parallel_workers_and_criteria_xlsx(job_dir):
    d, _ = job_dir
    from egg_eval_tool.adapters.file_criteria import FileCriteriaAdapter, write_catalog

    checks = FileCriteriaAdapter(str(d / "data" / "check_catalog.csv")).list_checks()
    write_catalog(checks, d / "catalog.xlsx")
    cfg = write_config(d, criteria={"mode": "file", "path": "./catalog.xlsx"}, work={"max_workers": 2})
    st = run_job(cfg, workers=2)
    assert st["state"] == "completed" and st["workers"] == 2


def test_injected_adapter_without_code_change(job_dir):
    """An internal adapter package is registered only through config (spec 0.3)."""
    d, _ = job_dir
    pkg = d / "my_decoder"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    (pkg / "adapters.py").write_text(textwrap.dedent("""
        from egg_eval_tool.synthetic import SyntheticSource
        from egg_eval_tool.adapters import FileCriteriaAdapter

        class EggSource(SyntheticSource):
            pass

        class EggCriteria(FileCriteriaAdapter):
            def __init__(self, catalog_path):
                super().__init__(catalog_path)

        class EggPolicy:
            def good_grade(self): return "g0001"
            def label_mode(self): return "provided"
            def grade_order(self): return []
            def stage_order(self): return []
    """))
    sys.path.insert(0, str(d))
    try:
        cfg = write_config(
            d,
            source={"adapter_class": "my_decoder.adapters:EggSource", "params": {"data_dir": "./data"}},
            criteria={"mode": "adapter", "adapter_class": "my_decoder.adapters:EggCriteria",
                      "params": {"catalog_path": "./data/check_catalog.csv"}},
            policy={"adapter_class": "my_decoder.adapters:EggPolicy"},
        )
        job = load_job(cfg)
        assert type(job.source).__name__ == "EggSource"
        assert run_job(cfg)["state"] == "completed"
    finally:
        sys.path.remove(str(d))
        for m in [m for m in sys.modules if m.startswith("my_decoder")]:
            del sys.modules[m]


def test_cli_validate(job_dir):
    d, _ = job_dir
    write_config(d)
    env = dict(os.environ, PYTHONPATH=str(ROOT / "src"))
    r = subprocess.run([sys.executable, "-m", "egg_eval_tool", "validate", "--config", str(d / "job.yaml"), "--probe"],
                       env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    rep = json.loads(r.stdout)
    assert rep["units"] == 8 and rep["probe_unit"]["rows"] > 0
