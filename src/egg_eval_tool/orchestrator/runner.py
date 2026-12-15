"""JobOrchestrator: unit enumeration, scheduling, pause/resume/stop, status (spec 4, 9, 9.1)."""
from __future__ import annotations

import os
import shutil
import time
from pathlib import Path

from .. import INTERFACE_VERSION, __version__
from ..config import Job, load_job
from ..pipeline.stages import (
    S2, S0Validate, S1Coverage, StageContext, process_unit, s2_unit_status,
)
from ..state.store import FileStateStore, Status
from .supervisor import Supervisor

THREAD_ENV = ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS",
              "VECLIB_MAXIMUM_THREADS")


def plan_workers(cfg: dict, unit_peak_gb: float) -> int:
    """Upper bound of workers for this run; the supervisor moves the live count below it."""
    w = cfg["work"]
    max_w = max(1, int(w["max_workers"]))
    budget = float(w["memory_budget_gb"])
    by_mem = max_w if unit_peak_gb <= 0 else max(1, int(budget // max(unit_peak_gb * (1 + int(w.get("prefetch", 0))), 1e-9)))
    return max(1, min(max_w, by_mem, os.cpu_count() or 1))


def _set_thread_env(n: int) -> None:
    for k in THREAD_ENV:
        os.environ[k] = str(n)


def _payload(shared: dict) -> dict:
    return {
        "predictors": [c.to_dict() for c in shared["predictors"]],
        "gates": [c.to_dict() for c in shared["gates"]],
        "s1": shared["s1"],
        "load_codes": shared["load_codes"],
    }


def run_job(config_path: str | Path, max_units: int | None = None, workers: int | None = None,
            job: Job | None = None) -> dict:
    job = job or load_job(config_path)
    cfg = job.config
    store = FileStateStore(job.state_dir)
    store.init_job({"job_id": job.job_id, "config_hash": job.config_hash(), "config_path": str(config_path),
                    "tool_version": __version__, "interface_version": INTERFACE_VERSION})
    if store.get_control() in ("stop", "pause"):
        store.set_control("run")
    started = time.time()
    status = {"job_id": job.job_id, "state": "running", "phase": "S0_validate", "units_total": 0,
              "units_done": 0, "units_failed": 0, "started": started, "pid": os.getpid(),
              "milestone": "M1", "stages": {}}
    store.write_status(status)
    store.log("job_start", job=job.job_id)
    ctx = StageContext(job=job, store=store)
    try:
        for stage in (S0Validate(), S1Coverage()):
            status["phase"] = stage.name
            store.write_status(status)
            res = stage.run(ctx)
            status["stages"][stage.name] = {"ok": res.ok, **res.info}
            store.log("stage_done", stage=stage.name, **res.info)
    except Exception as exc:  # noqa: BLE001
        status.update(state="failed", error=f"{type(exc).__name__}: {exc}")
        store.write_status(status)
        store.log("job_failed", error=status["error"])
        raise

    units = ctx.shared["units"]
    version = ctx.shared["s1"]["bin_edges_version"]
    if not cfg["work"].get("resume", True):
        shutil.rmtree(store.root / "units" / S2, ignore_errors=True)
    store.cleanup(S2)
    pending = [u for u in units if s2_unit_status(store, u.unit_id, version) is not Status.DONE]
    for u in pending:  # stale results with another bin-edge version
        if store.unit_dir(u.unit_id, S2).exists():
            store.mark_incomplete(u.unit_id, S2)
    done_before = len(units) - len(pending)
    if max_units is not None:
        pending = pending[:max_units]

    n_workers = workers or plan_workers(cfg, float(ctx.shared["s1"].get("unit_peak_gb", 0)))
    _set_thread_env(int(cfg["work"].get("threads_per_worker", 1)))
    status.update(phase=S2, units_total=len(units), units_done=done_before, workers=n_workers,
                  units_pending=len(pending), avg_unit_seconds=None, avg_load_seconds=None)
    store.write_status(status)

    payload = _payload(ctx.shared)
    base_dir = str(job.base_dir)
    fault_after = int(os.environ.get("EGG_EVAL_FAULT_AFTER_UNITS", "0") or 0)
    times, loads, completed_now = [], [], 0
    queue = list(pending)

    def handle(result: dict):
        nonlocal completed_now
        if result["status"] == "done":
            status["units_done"] += 1
            times.append(result["seconds"])
            loads.append(result["load_seconds"])
            completed_now += 1
        elif result["status"] == "failed":
            status["units_failed"] += 1
            status.setdefault("errors", []).append({"unit": result["unit_id"], "error": result["error"]})
            status["errors"] = status["errors"][-20:]
        if times:
            status["avg_unit_seconds"] = sum(times) / len(times)
            status["avg_load_seconds"] = sum(loads) / len(loads)
            remaining = status["units_total"] - status["units_done"]
            active = max(int(status.get("workers") or n_workers), 1)
            status["eta_seconds"] = remaining * status["avg_unit_seconds"] / active
        status["last_unit"] = result["unit_id"]
        store.write_status(status)
        if fault_after and completed_now >= fault_after:
            os._exit(18)  # test hook: simulated hard crash of the orchestrator

    if n_workers > 1:
        sup = Supervisor(cfg=cfg, base_dir=base_dir, payload=payload, store=store, status=status, units=queue,
                         n_max=n_workers, est_unit_gb=float(ctx.shared["s1"].get("unit_peak_gb", 0) or 0),
                         on_result=handle, unit_seconds=lambda: times)
        sup.run()
    else:
        while queue:
            control = store.get_control()
            if control == "stop":
                status["state"] = "stopping"
                break
            if control == "pause":
                status["state"] = "paused"
                store.write_status(status)
                time.sleep(0.5)
                continue
            status["state"] = "running"
            u = queue.pop(0)
            status["current"] = [u.unit_id]
            store.write_status(status)
            handle(process_unit(cfg, base_dir, u.to_dict(), payload))

    store.write_manifest({"job_id": job.job_id, "bin_edges_version": version})
    all_done = all(s2_unit_status(store, u.unit_id, version) is Status.DONE for u in units)
    status["current"] = []
    status["state"] = "completed" if all_done else ("stopped" if store.get_control() == "stop" else "partial")
    status["phase"] = "S2_done" if all_done else S2
    if all_done and cfg["work"].get("aggregate_after_s2", True):
        # S3-S6 on the committed statistics (no data-source access)
        from ..pipeline.aggregate import S3, run_aggregate

        status.update(phase=S3)
        store.write_status(status)
        try:
            info = run_aggregate(job)
            status["phase"] = "S3_done"
            status["aggregate"] = {k: info[k] for k in ("seconds", "units", "pairs", "scored", "paths")}
        except Exception as exc:  # noqa: BLE001 - S2 results stay valid; aggregation can be rerun alone
            store.log("stage_failed", stage=S3, error=f"{type(exc).__name__}: {exc}")
            status["aggregate"] = {"error": f"{type(exc).__name__}: {exc}"}
    status["finished"] = time.time()
    status["elapsed_seconds"] = status["finished"] - started
    store.write_status(status)
    store.log("job_end", state=status["state"], done=status["units_done"], total=status["units_total"])
    return status
