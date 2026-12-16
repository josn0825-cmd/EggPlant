"""S7 step 1: build the replay cache (spec 5.15). The only S3+ step that queries the source.

Trays are sampled evenly over time (``analysis.replay.sample_trays``). Each sampled tray is
queried for the gate checks (to know every element's failure positions) plus the candidate
checks; only the failure positions and the candidate columns are kept (float32, zstd).
Trays already cached with the same signature are skipped, so an interrupted build resumes.
"""
from __future__ import annotations

import os
import shutil
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

import numpy as np
import pandas as pd

from ..adapters.base import CheckMeta, UnitRef, validate_wide_frame
from ..config import Job
from ..methods.replay import _safe, cache_signature, ordered_gates, replay_unit_frame
from ..state.store import FileStateStore, atomic_write_json, read_json, safe_replace

S7_CACHE = "S7_replay_cache"
META_V = 2      # element meta kept per cached tray: 1 = none or positions, 2 = positions and grid indexes


def replay_dir(job: Job) -> Path:
    return job.state_dir / "replay"


def sample_units(units: list[dict], k: int) -> list[dict]:
    """Evenly spaced over time (units are already in time order)."""
    if not units:
        return []
    k = max(1, min(int(k), len(units)))
    pick = np.unique(np.linspace(0, len(units) - 1, k).round().astype(int))
    return [units[i] for i in pick]


def _build_one(cfg: dict, base_dir: str, unit: dict, gates: list[dict], cols: list[str], good: str,
               label_mode: str, out_path: str) -> dict:
    from .stages import _worker_job

    t0 = time.time()
    job = _worker_job(cfg, base_dir)
    g = [CheckMeta(**x) for x in gates]
    load = list(dict.fromkeys([c.check_code for c in g] + cols))
    frame = job.source.load_unit(UnitRef(**unit), load)
    validate_wide_frame(frame, load)
    t_load = time.time() - t0
    df = replay_unit_frame(frame, g, cols, good, label_mode)
    n = len(frame)
    del frame
    tmp = out_path + ".tmp"
    df.to_parquet(tmp, index=False, compression="zstd")
    safe_replace(tmp, out_path)
    return {"unit_id": unit["unit_id"], "rows": n, "seconds": round(time.time() - t0, 2),
            "load_seconds": round(t_load, 2)}


def _add_cols(cfg: dict, base_dir: str, unit: dict, cols: list[str], out_path: str) -> dict:
    """Query only ``cols`` for a cached tray and add them, aligned on the element key."""
    from ..methods.replay import element_keys
    from .stages import _worker_job

    t0 = time.time()
    job = _worker_job(cfg, base_dir)
    frame = job.source.load_unit(UnitRef(**unit), cols)
    validate_wide_frame(frame, cols)
    t_load = time.time() - t0
    old = pd.read_parquet(out_path)
    pos = pd.Index(element_keys(frame)).get_indexer(old["key"].to_numpy())
    add = {}
    for c in cols:
        v = frame[c].to_numpy(np.float32, na_value=np.nan)
        add[f"v:{c}"] = np.where(pos >= 0, v[np.clip(pos, 0, None)], np.float32(np.nan)).astype(np.float32)
    for src, dst in (("position_x", "px"), ("position_y", "py"), ("grid_x", "gx"), ("grid_y", "gy")):   # trays cached before positions were kept
        if dst not in old.columns and src in frame.columns:
            v = pd.to_numeric(frame[src], errors="coerce").to_numpy(np.float32)
            add[dst] = np.where(pos >= 0, v[np.clip(pos, 0, None)], np.float32(np.nan)).astype(np.float32)
    df = pd.concat([old.drop(columns=[k for k in add if k in old.columns]), pd.DataFrame(add)], axis=1)
    tmp = out_path + ".tmp"
    df.to_parquet(tmp, index=False, compression="zstd")
    safe_replace(tmp, out_path)
    return {"unit_id": unit["unit_id"], "rows": len(df), "added": len(cols), "seconds": round(time.time() - t0, 2),
            "load_seconds": round(t_load, 2)}


def _run(store, args: list, fn, n: int, log) -> None:
    if n == 1:
        for a in args:
            r = fn(*a)
            store.log("replay_tray", **r)
            if log:
                log(r)
        return
    import multiprocessing as mp

    with ProcessPoolExecutor(max_workers=n, mp_context=mp.get_context("spawn")) as ex:
        for fu in as_completed([ex.submit(fn, *a) for a in args]):
            r = fu.result()
            store.log("replay_tray", **r)
            if log:
                log(r)


def build_replay(job: Job, results_dir: Path | None = None, workers: int | None = None, log=None) -> dict:
    """Create or complete the sample cache. Returns the manifest.

    The cache is tied to the sample trays, the gate limits and the label policy. When only
    the wanted checks change (other monitoring candidates), cached trays are kept and just
    the missing check columns are queried and added."""
    store = FileStateStore(job.state_dir)
    cfg = job.config
    rcfg = cfg["analysis"]["replay"]
    results_dir = results_dir or job.out_dir / "results"
    resolved = store.read_global("s0_resolved", {}) or {}
    units = resolved.get("units", [])
    sample = sample_units(units, int(rcfg.get("sample_trays", 40)))
    gates = ordered_gates(job.checks())
    if not gates:
        raise RuntimeError("no gate checks in the catalog")
    from .monitor import pick_pairs

    cand: list[str] = []
    extra = list(dict.fromkeys(pick_pairs(job, results_dir)["check_code"]))   # raw values the definitions need
    want = extra
    good, mode = job.policy.good_grade(), job.policy.label_mode()
    sig = cache_signature(gates, [], [u["unit_id"] for u in sample], good, mode)
    d = replay_dir(job)
    man_p = d / "_manifest.json"
    old = read_json(man_p, {}) or {}
    if old.get("signature") != sig and d.exists():
        shutil.rmtree(d)
        old = {}
    d.mkdir(parents=True, exist_ok=True)
    have = list(old.get("columns") or [])
    missing = [c for c in want if c not in have]
    cols = have + missing                      # every tray file carries the same columns
    paths = {u["unit_id"]: d / f"{_safe(u['unit_id'])}.parquet" for u in sample}
    full, add = [], []
    refresh = int(old.get("meta_v", 1)) < META_V
    for u in sample:
        p = paths[u["unit_id"]]
        if not p.exists():
            full.append(u)
        elif missing or refresh:
            import pyarrow.parquet as pq

            names = set(pq.read_schema(p).names)
            if "key" not in names:             # cache from an older version: rebuild the tray
                p.unlink()
                full.append(u)
            elif any(f"v:{c}" not in names for c in missing) or (refresh and "gx" not in names and cols):
                add.append(u)                  # missing checks, or element positions / grids not kept yet
    manifest = {"signature": sig, "created": old.get("created") or time.time(), "good_grade": good,
                "label_mode": mode, "gates": [c.to_dict() for c in gates], "candidates": cand, "extra": extra,
                "columns": cols, "units": [u["unit_id"] for u in sample],
                "unit_time": {u["unit_id"]: u.get("unit_time") for u in sample}}
    atomic_write_json(man_p, manifest)
    if full or add:
        from ..orchestrator.runner import plan_workers

        peak = float((store.read_global("s1_profile", {}) or {}).get("unit_peak_gb", 0) or 0)
        n = workers or plan_workers(cfg, peak)
        lim = int((cfg["work"].get("supervisor") or {}).get("db_max_concurrent", 0) or 0)
        n = max(1, min(n, len(full) + len(add), lim or n))
        store.log("replay_build_start", trays=len(full), add_trays=len(add), workers=n, checks=len(cols),
                  added_checks=len(missing))
        _run(store, [(cfg, str(job.base_dir), u, manifest["gates"], cols, good, mode, str(paths[u["unit_id"]]))
                     for u in full], _build_one, n, log)
        _run(store, [(cfg, str(job.base_dir), u, missing or cols[:1], str(paths[u["unit_id"]])) for u in add], _add_cols, n, log)
    manifest["meta_v"] = META_V
    manifest["complete"] = True
    manifest["bytes"] = sum(p.stat().st_size for p in d.glob("*.parquet"))
    atomic_write_json(man_p, manifest)
    store.log("replay_build_done", trays=len(sample), built=len(full), extended=len(add),
              mb=round(manifest["bytes"] / 1e6, 1))
    return manifest
