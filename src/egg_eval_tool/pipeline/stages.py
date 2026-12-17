"""Pipeline stages S0-S2 (spec section 8). S3-S8 live in aggregate / propose / validate."""
from __future__ import annotations

import hashlib
import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from ..adapters.base import CheckMeta, UnitRef, validate_wide_frame
from ..adapters.loader import instantiate
from ..adapters.policy import resolve_labels
from ..config import Job
from ..methods.association import UnitContext, element_fail_info
from ..methods.screen import ScreenParams
from ..state.store import FileStateStore, Status

S2 = "S2_unit_association"
UNIT_TABLES = ("unit_stats", "unit_assoc", "first_fail", "groups")
SCREEN_TABLES = ("unit_screen", "unit_checkshape", "unit_grid")   # written when the strategy provides them


@dataclass
class StageContext:
    job: Job
    store: FileStateStore
    logger: Any = None
    temp_dir: Path | None = None
    shared: dict = field(default_factory=dict)


@dataclass
class StageResult:
    name: str
    ok: bool
    info: dict = field(default_factory=dict)


# --------------------------------------------------------------------------- #
# S0 validate / resolve
# --------------------------------------------------------------------------- #

class S0Validate:
    name = "S0_validate"

    def run(self, ctx: StageContext) -> StageResult:
        job = ctx.job
        checks = job.checks()
        predictors = [c for c in checks if not c.is_composite]
        requested = job.config["data"].get("checks")
        stages = job.config["data"].get("stages")
        if requested:
            want = {code for codes in requested.values() for code in (codes or [])}
            unknown = want - {c.check_code for c in checks}
            if unknown:
                raise ValueError(f"data.checks contains unknown check codes: {sorted(unknown)[:5]}")
            predictors = [c for c in predictors if c.check_code in want]
        if stages:
            predictors = [c for c in predictors if c.stage_code in stages]
        gates = [c for c in checks if c.is_gate]
        units = job.source.list_units(job.config)
        if not units:
            raise ValueError("source adapter returned no units for this job")
        units = sorted(units, key=lambda u: (u.unit_time or "", u.unit_id))
        from .retention import filter_units

        units, window = filter_units(units, job.config, ctx.store)   # rolling window, retired trays
        if not units:
            raise ValueError("no units inside the analysis window")
        load_codes = sorted({c.check_code for c in predictors} | {c.check_code for c in gates},
                            key=lambda code: next(c.check_order for c in checks if c.check_code == code))
        ctx.shared.update({"checks": checks, "predictors": predictors, "gates": gates,
                           "units": units, "load_codes": load_codes})
        ctx.store.write_global("s0_resolved", {
            "n_checks": len(checks), "n_predictors": len(predictors), "n_gates": len(gates),
            "n_units": len(units), "good_grade": job.policy.good_grade(), "label_mode": job.policy.label_mode(),
            "composite_excluded": [c.check_code for c in checks if c.is_composite],
            "units": [u.to_dict() for u in units], "window": window,
        })
        return StageResult(self.name, True, {"units": len(units), "predictors": len(predictors)})


# --------------------------------------------------------------------------- #
# S1 coverage profile, early-stop mask, frozen bin edges
# --------------------------------------------------------------------------- #

def _edges_for(check: CheckMeta, good_vals: np.ndarray, n_bins: int, k_sigma: float) -> tuple[list[float], float]:
    good_vals = good_vals[np.isfinite(good_vals)]
    if len(good_vals) < 5:
        base = []
        sd = float("nan")
    else:
        sd = float(np.std(good_vals))
        n_q = max(n_bins - 8, 4)
        base = np.quantile(good_vals, np.linspace(0, 1, n_q + 1)).tolist()
    extra = []
    s = sd if np.isfinite(sd) and sd > 0 else 1.0
    for lim in (check.lower, check.upper):
        if lim is None:
            continue
        extra += [lim + d * s for d in (-1.0, 0.0, 0.5, -0.5, k_sigma, -k_sigma, 1.0, 3.0, -3.0)]
        extra.append(lim)
    edges = np.unique(np.round(np.array(base + extra, dtype=float), 9))
    if len(edges) > n_bins + 8:  # keep limit-adjacent edges, thin the rest
        must = set(np.round(extra, 9).tolist())
        keep = [e for e in edges if e in must]
        rest = [e for e in edges if e not in must]
        step = max(1, len(rest) // max(n_bins - len(keep), 1))
        edges = np.unique(np.array(keep + rest[::step]))
    return edges.tolist(), sd


class S1Coverage:
    name = "S1_coverage"

    def run(self, ctx: StageContext) -> StageResult:
        job, store = ctx.job, ctx.store
        cfg = job.config
        predictors: list[CheckMeta] = ctx.shared["predictors"]
        gates: list[CheckMeta] = ctx.shared["gates"]
        units: list[UnitRef] = ctx.shared["units"]
        n_bins = int(cfg["analysis"]["stats"]["hist_bins"])
        k_sigma = float(cfg["analysis"]["margin"]["k_sigma"])
        signature = hashlib.sha256(json.dumps({
            "checks": [c.to_dict() for c in predictors], "bins": n_bins, "k": k_sigma,
            "good": job.policy.good_grade()}, sort_keys=True, default=str).encode()).hexdigest()[:16]
        prev = store.read_global("s1_profile")
        if prev and prev.get("signature") != signature and cfg["work"].get("mode") == "incremental":
            raise RuntimeError("check list / bins / k changed since the frozen histogram edges: incremental mode "
                               "refuses; run once with work.mode: full")
        if prev and prev.get("signature") == signature:
            ctx.shared["s1"] = prev
            return StageResult(self.name, True, {"reused": True, "bin_edges_version": prev["bin_edges_version"]})

        k = min(int(cfg["work"]["sampling_trays"]), len(units))
        pick = np.unique(np.linspace(0, len(units) - 1, k).round().astype(int))
        sample = [units[i] for i in pick]
        good = job.policy.good_grade()
        goods: dict[str, list[np.ndarray]] = {c.check_code: [] for c in predictors}
        avail: dict[tuple[str, str], list[float]] = {}
        peaks = []
        for u in sample:
            t0 = time.time()
            frame = job.source.load_unit(u, ctx.shared["load_codes"])
            validate_wide_frame(frame, [c for c in ctx.shared["load_codes"]])
            peaks.append(float(frame.memory_usage(deep=True).sum()))
            labels = resolve_labels(frame, gates, good, job.policy.label_mode())
            is_good = (labels.astype(str) == good).to_numpy()
            for c in predictors:
                goods[c.check_code].append(frame[c.check_code].to_numpy(np.float64, na_value=np.nan)[is_good])
            ff_idx, fail_order, _ = element_fail_info(frame, gates)
            for gi, g in enumerate(gates):
                failed_here = ff_idx == gi
                if not failed_here.any():
                    continue
                for c in predictors:
                    if c.check_order <= g.check_order:
                        continue
                    v = frame[c.check_code].to_numpy(np.float64, na_value=np.nan)[failed_here]
                    avail.setdefault((g.stage_code, c.stage_code), []).append(float(np.mean(~np.isnan(v))))
            store.log("s1_sample", unit=u.unit_id, seconds=round(time.time() - t0, 3))
            del frame

        stage_reach: dict[str, dict[str, bool]] = {}
        for (fs, cs), vals in avail.items():
            stage_reach.setdefault(fs, {})[cs] = bool(np.mean(vals) >= 0.5)
        edges, sigma = {}, {}
        for c in predictors:
            vals = np.concatenate(goods[c.check_code]) if goods[c.check_code] else np.array([])
            e, sd = _edges_for(c, vals, n_bins, k_sigma)
            edges[c.check_code] = e
            sigma[c.check_code] = sd
        version = hashlib.sha256(json.dumps(edges, sort_keys=True).encode()).hexdigest()[:12]
        unit_peak_gb = (max(peaks) if peaks else 0) * 3.0 / 1e9  # frame + per-check work buffers
        profile = {
            "signature": signature, "bin_edges_version": version, "bin_edges": edges, "sigma_good": sigma,
            "stage_reach": stage_reach, "stage_mode": {
                s: ("early_stop" if not all(row.values()) else "full_scan") for s, row in stage_reach.items()},
            "sample_units": [u.unit_id for u in sample], "unit_peak_gb": unit_peak_gb, "k_sigma": k_sigma,
        }
        store.write_global("s1_profile", profile)
        ctx.shared["s1"] = profile
        return StageResult(self.name, True, {"reused": False, "bin_edges_version": version,
                                             "unit_peak_gb": round(unit_peak_gb, 4)})


def unit_context_from(shared: dict, good_grade: str) -> UnitContext:
    s1 = shared["s1"]
    return UnitContext(
        checks=shared["predictors"], gate_checks=shared["gates"], good_grade=good_grade,
        bin_edges={k: np.asarray(v, dtype=float) for k, v in s1["bin_edges"].items()},
        sigma_good={k: float(v) if v is not None else float("nan") for k, v in s1["sigma_good"].items()},
        stage_reach=s1["stage_reach"], k_sigma=float(s1.get("k_sigma", 2.0)),
        bin_edges_version=s1["bin_edges_version"], screen=shared.get("screen"), grid=bool(shared.get("grid")),
    )


# --------------------------------------------------------------------------- #
# S2 per-unit work (runs in worker processes)
# --------------------------------------------------------------------------- #

_WORKER_CACHE: dict[str, Any] = {}


def _worker_job(cfg: dict, base_dir: str) -> Job:
    from ..config import build_job

    key = json.dumps(cfg, sort_keys=True, default=str) + base_dir
    if _WORKER_CACHE.get("key") != key:
        _WORKER_CACHE["key"] = key
        _WORKER_CACHE["job"] = build_job(cfg, Path(base_dir))
    return _WORKER_CACHE["job"]


def s2_unit_status(store: FileStateStore, unit_id: str, bin_version: str, need_screen: bool = False,
                   need_grid: bool = False) -> Status:
    """``need_screen`` / ``need_grid``: also treat a tray committed without screening / grid-mate
    statistics as not done (``analysis.screen.backfill``, ``analysis.grid.backfill``: older trays are
    processed again to fill them in)."""
    st = store.get_unit_status(unit_id, S2)
    if st is Status.DONE:
        marker = json.loads((store.unit_dir(unit_id, S2) / "_DONE.json").read_text())
        if marker.get("bin_edges_version") != bin_version:
            return Status.INCOMPLETE
        if need_screen and not marker.get("screen"):
            return Status.INCOMPLETE
        if need_grid and not marker.get("grid"):
            return Status.INCOMPLETE
    return st


def grid_backfill(cfg: dict) -> bool:
    g = cfg.get("analysis", {}).get("grid", {}) or {}
    return bool(g.get("enabled", True) and g.get("backfill", False))


def screen_backfill(cfg: dict) -> bool:
    return bool((cfg.get("analysis", {}).get("screen", {}) or {}).get("backfill", False))


# Set inside supervised worker processes: phase callback and the shared DB-query semaphore.
UNIT_HOOK = None   # callable(phase: str) -> None
DB_SEM = None      # multiprocessing semaphore limiting concurrent source queries


def _phase(name: str) -> None:
    if UNIT_HOOK is not None:
        try:
            UNIT_HOOK(name)
        except Exception:  # noqa: BLE001 - reporting must never break a unit
            pass


def process_unit(cfg: dict, base_dir: str, unit: dict, shared_payload: dict) -> dict:
    """Compute and commit one unit. Returns a small status dict."""
    t0 = time.time()
    job = _worker_job(cfg, base_dir)
    store = FileStateStore(job.state_dir)
    unit_ref = UnitRef(**unit)
    if not store.acquire_lock(unit_ref.unit_id, S2):
        return {"unit_id": unit_ref.unit_id, "status": "locked"}
    tmp = None
    try:
        shared = {
            "predictors": [CheckMeta(**c) for c in shared_payload["predictors"]],
            "gates": [CheckMeta(**c) for c in shared_payload["gates"]],
            "s1": shared_payload["s1"],
            "screen": ScreenParams.from_config(cfg) if (cfg["analysis"].get("screen", {}) or {}).get("enabled", True) else None,
            "grid": bool((cfg["analysis"].get("grid", {}) or {}).get("enabled", True)),
        }
        uctx = unit_context_from(shared, job.policy.good_grade())
        if DB_SEM is not None:
            _phase("db_wait")
            DB_SEM.acquire()
            _phase("db_acquired")
        try:
            _phase("load")
            frame = job.source.load_unit(unit_ref, shared_payload["load_codes"])
        finally:
            if DB_SEM is not None:
                DB_SEM.release()
                _phase("db_released")
        validate_wide_frame(frame, shared_payload["load_codes"])
        t_load = time.time() - t0
        _phase("compute")
        if os.environ.get("EGG_EVAL_TEST_UNIT_DELAY"):
            time.sleep(float(os.environ["EGG_EVAL_TEST_UNIT_DELAY"]))  # test hook: slow units down
        labels = resolve_labels(frame, shared["gates"], job.policy.good_grade(), job.policy.label_mode())
        strategy = instantiate(cfg["methodology"]["association"])
        strategy.compute(frame, uctx.checks, labels, {"unit_context": uctx, "unit_id": unit_ref.unit_id})
        tables = strategy.last_tables
        n_rows = len(frame)
        del frame
        _phase("write")
        tmp = store.tmp_dir(unit_ref.unit_id, S2)
        for name in UNIT_TABLES + tuple(t for t in SCREEN_TABLES if t in tables):
            tables[name].to_parquet(tmp / f"{name}.parquet", index=False, compression="zstd")
        if os.environ.get("EGG_EVAL_FAULT_FAIL_UNIT") == unit_ref.unit_id:
            raise RuntimeError("test hook: this tray always fails")
        if os.environ.get("EGG_EVAL_FAULT_BEFORE_COMMIT") == unit_ref.unit_id:
            os._exit(17)  # test hook: crash after writing, before commit
        store.commit_unit(unit_ref.unit_id, S2, tmp, meta={
            "bin_edges_version": uctx.bin_edges_version, "unit_time": unit_ref.unit_time, "rows": n_rows,
            "screen": tables.get("_screen_tag"), "grid": tables.get("_grid_tag")})
        tmp = None
        return {"unit_id": unit_ref.unit_id, "status": "done", "seconds": round(time.time() - t0, 3),
                "load_seconds": round(t_load, 3), "rows": n_rows}
    except Exception as exc:  # noqa: BLE001 - recorded and reported, unit stays incomplete
        store.log("unit_failed", unit=unit_ref.unit_id, stage=S2, error=f"{type(exc).__name__}: {exc}")
        return {"unit_id": unit_ref.unit_id, "status": "failed", "error": f"{type(exc).__name__}: {exc}"}
    finally:
        if tmp is not None and Path(tmp).exists():
            import shutil

            shutil.rmtree(tmp, ignore_errors=True)
        store.release_lock(unit_ref.unit_id, S2)


def load_unit_tables(store: FileStateStore, unit_ids: list[str], table: str,
                     filters: list | None = None) -> pd.DataFrame:
    """Per-tray tables; ``unit_stats`` transparently includes weekly merged statistics."""
    from .statsio import load_table

    return load_table(store, unit_ids, table, filters)
