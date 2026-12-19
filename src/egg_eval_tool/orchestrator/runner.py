"""JobOrchestrator: unit enumeration, scheduling, pause/resume/stop, status (spec 4, 9, 9.1)."""
from __future__ import annotations

import os
import shutil
import time
from pathlib import Path

from .. import INTERFACE_VERSION, __version__
from ..config import Job, load_job
from ..pipeline.stages import (
    S2, S0Validate, S1Coverage, StageContext, process_unit, s2_unit_status, screen_backfill, grid_backfill,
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
    """Run S0-S8. An unexpected error is written to the run log with where it happened, so the
    screen shows why a run stopped (the UI then resumes it), before it is raised again."""
    try:
        return _run_job(config_path, max_units=max_units, workers=workers, job=job)
    except BaseException as exc:
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        import traceback

        try:
            j = job or load_job(config_path)
            tb = traceback.extract_tb(exc.__traceback__)[-4:]
            FileStateStore(j.state_dir).log("job_crashed", error=f"{type(exc).__name__}: {exc}",
                                            where=" < ".join(f"{Path(f.filename).name}:{f.lineno} {f.name}" for f in reversed(tb)))
        except Exception:  # noqa: BLE001
            pass
        raise


def _run_job(config_path: str | Path, max_units: int | None = None, workers: int | None = None,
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
              "milestone": "M4", "stages": {}}
    from ..pipeline.basis import current as _basis_now
    status["scope"] = _basis_now(job)["scope"]   # S0-S2 of this run follow this range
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
    need_scr, need_grid = screen_backfill(cfg), grid_backfill(cfg)
    pending = [u for u in units if s2_unit_status(store, u.unit_id, version, need_scr, need_grid) is not Status.DONE]
    stale = [u for u in pending if store.get_unit_status(u.unit_id, S2) is Status.DONE]
    if stale and cfg["work"].get("mode") == "incremental":
        msg = (f"histogram edges changed for {len(stale)} committed trays: incremental mode refuses; "
               "run once with work.mode: full")
        status.update(state="failed", error=msg)
        store.write_status(status)
        store.log("job_failed", error=msg)
        raise RuntimeError(msg)
    # committed trays this run processes again (filled-in statistics, other edges): the UI turns the
    # fill-in switches off once such a run has finished them
    status["rework"] = {"trays": len(stale), "screen": need_scr, "grid": need_grid, "done": False}
    for u in pending:  # stale results with another bin-edge version
        if store.unit_dir(u.unit_id, S2).exists():
            store.mark_incomplete(u.unit_id, S2)
    done_before = len(units) - len(pending)
    if max_units is not None:
        pending = pending[:max_units]

    from ..pipeline.retention import enforce_budget

    budget = enforce_budget(job, len(pending))
    status["storage"] = {k: budget[k] for k in ("level", "total", "max", "projected", "blocked", "warn_projected", "actions")}
    if budget["warn_projected"]:
        store.log("storage_warning", projected_gb=round(budget["projected"] / 1e9, 2), max_gb=round(budget["max"] / 1e9, 2))
    if budget["blocked"] and pending:
        store.set_control("pause")
        status["storage_blocked"] = True
        store.log("storage_blocked", total_gb=round(budget["total"] / 1e9, 2))

    n_workers = workers or plan_workers(cfg, float(ctx.shared["s1"].get("unit_peak_gb", 0)))
    _set_thread_env(int(cfg["work"].get("threads_per_worker", 1)))
    status.update(phase=S2, units_total=len(units), units_done=done_before, workers=n_workers,
                  units_pending=len(pending), avg_unit_seconds=None, avg_load_seconds=None)
    store.write_status(status)

    payload = _payload(ctx.shared)
    base_dir = str(job.base_dir)
    fault_after = int(os.environ.get("EGG_EVAL_FAULT_AFTER_UNITS", "0") or 0)
    times, loads, completed_now = [], [], 0
    failed_ids: set = set()
    from .progress import Progress

    prog = Progress(len(units), done_before, n_workers,
                    replay_trays=min(int(cfg["analysis"]["replay"].get("sample_trays", 40)), len(units))
                    if cfg["work"].get("monitor_after_aggregate", cfg["work"].get("propose_after_aggregate", True)) else 0)
    status["progress"] = prog.snapshot(state="running")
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
            failed_ids.add(result["unit_id"])
            status.setdefault("errors", []).append({"unit": result["unit_id"], "error": result["error"]})
            status["errors"] = status["errors"][-20:]
        if result["status"] == "done":
            prog.add(result.get("seconds"), result.get("load_seconds"))
        busy = (status.get("governor") or {}).get("busy") or status.get("workers") or n_workers
        status["progress"] = prog.snapshot(busy=busy, state=store.get_control())
        if times:
            status["avg_unit_seconds"] = sum(times) / len(times)
            status["avg_load_seconds"] = sum(loads) / len(loads)
            status["eta_seconds"] = status["progress"]["eta_seconds"]
        status["last_unit"] = result["unit_id"]
        if completed_now and completed_now % 10 == 0:   # storage budget while trays keep arriving
            b = enforce_budget(job, len(queue))
            status["storage"] = {k: b[k] for k in ("level", "total", "max", "projected", "blocked", "warn_projected", "actions")}
            if b["blocked"] and store.get_control() == "run":
                store.set_control("pause")
                status["storage_blocked"] = True
                store.log("storage_blocked", total_gb=round(b["total"] / 1e9, 2))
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

    status["progress"] = prog.snapshot(state="finished")
    store.write_manifest({"job_id": job.job_id, "bin_edges_version": version})
    all_done = all(s2_unit_status(store, u.unit_id, version, need_scr, need_grid) is Status.DONE for u in units)
    status["current"] = []
    status["rework"]["done"] = bool(all_done)
    status["state"] = "completed" if all_done else ("stopped" if store.get_control() == "stop" else "partial")
    status["phase"] = "S2_done" if all_done else S2
    # trays that failed every attempt: aggregate without them when they are few, so a handful of
    # bad trays does not hold back S3-S8 (the next run retries them and re-aggregates)
    not_done = [u.unit_id for u in units if s2_unit_status(store, u.unit_id, version, need_scr, need_grid) is not Status.DONE]
    status["failed_units"] = sorted(failed_ids & set(not_done))[:200]
    share = len(not_done) / max(len(units), 1)
    few_failed = (not all_done and store.get_control() == "run" and set(not_done) <= failed_ids
                  and share <= float(cfg["work"].get("max_failed_share", 0.02)) and len(not_done) < len(units))
    if few_failed:
        status["excluded_units"] = len(not_done)
        store.log("aggregate_without_failed", units=len(not_done), share=round(share, 4))
    else:
        status.pop("excluded_units", None)
    if (all_done or few_failed) and cfg["work"].get("aggregate_after_s2", True):
        # S3-S8 on the committed statistics (S7 re-queries only the replay sample)
        from ..pipeline.post import run_post

        def phase(name):
            status["phase"] = name
            store.write_status(status)

        post = run_post(job, phase=phase)
        if few_failed:   # note the left-out trays on the result
            from ..state.store import atomic_write_json, read_json

            ip = job.out_dir / "results" / "results_info.json"
            ri = read_json(ip, None)
            if ri:
                ri["excluded_failed"] = len(not_done)
                atomic_write_json(ip, ri)
        s3 = post.get("S3_aggregate", {})
        status["aggregate"] = s3
        status["post"] = {k: v for k, v in post.items() if k != "S3_aggregate"}
        status["phase"] = "done" if not any("error" in v for v in post.values() if isinstance(v, dict)) else "post_partial"
    status["finished"] = time.time()
    status["elapsed_seconds"] = status["finished"] - started
    store.write_status(status)
    store.log("job_end", state=status["state"], done=status["units_done"], total=status["units_total"])
    return status
