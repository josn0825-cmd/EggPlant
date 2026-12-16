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


def replay_dir(job: Job) -> Path:
    return job.state_dir / "replay"


def sample_units(units: list[dict], k: int) -> list[dict]:
    """Evenly spaced over time (units are already in time order)."""
    if not units:
        return []
    k = max(1, min(int(k), len(units)))
    pick = np.unique(np.linspace(0, len(units) - 1, k).round().astype(int))
    return [units[i] for i in pick]


def pick_candidates(job: Job, results_dir: Path, limit: int, extra_top: int = 0) -> tuple[list[str], list[str]]:
    """Candidate gate checks (limits that may move) and extra top-ranked checks kept for the
    redundancy clusters. Gates are ranked by importance, then by how many first failures they
    decide; extra checks are the most important non-gate checks."""
    gates = ordered_gates(job.checks())
    gate_codes = [c.check_code for c in gates]
    rank: dict[str, float] = {}
    imp_p = results_dir / "importance.parquet"
    if imp_p.exists():
        imp = pd.read_parquet(imp_p)
        rank = dict(zip(imp["check_code"], imp["importance_volume"].fillna(0)))
    ff = {}
    ffs_p = results_dir / "first_fail_share.parquet"
    if ffs_p.exists():
        f = pd.read_parquet(ffs_p)
        ff = f.groupby("gate_check_code")["n_first_fail"].sum().to_dict()
    targeted = {t["group_grade"] for t in job.config.get("targets") or []}
    grade_of = {c.check_code: c.grade_code for c in gates}
    gate_sorted = sorted(gate_codes, key=lambda c: (grade_of[c] not in targeted, -rank.get(c, 0.0),
                                                    -ff.get(c, 0), gate_codes.index(c)))
    gate_sorted = [c for c in gate_sorted if grade_of[c] in targeted or rank.get(c, 0) > 0
                   or ff.get(c, 0) > 0] or gate_sorted
    cand = gate_sorted[: max(1, int(limit))]
    extra = []
    if extra_top and rank:
        non_gate = [c for c, _ in sorted(rank.items(), key=lambda kv: -kv[1]) if c not in set(gate_codes)]
        extra = non_gate[: int(extra_top)]
    # checks of the monitoring candidates: their raw values are needed per egg
    from .monitor import pick_pairs

    mon = [c for c in pick_pairs(job, results_dir)["check_code"].unique() if c not in set(cand)]
    extra = list(dict.fromkeys(extra + mon))
    return cand, extra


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
    for src, dst in (("position_x", "px"), ("position_y", "py")):   # trays cached before positions were kept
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
    """Create or complete the replay cache. Returns the manifest.

    The cache is tied to the sample trays, the gate limits and the label policy. When only
    the wanted candidate checks change (for example new targets), cached trays are kept
    and just the missing check columns are queried and added."""
    store = FileStateStore(job.state_dir)
    cfg = job.config
    rcfg = cfg["analysis"]["replay"]
    results_dir = results_dir or job.out_dir / "results"
    resolved = store.read_global("s0_resolved", {}) or {}
    units = resolved.get("units", [])
    sample = sample_units(units, int(rcfg.get("sample_trays", 40)))
    gates = ordered_gates(job.checks())
    if not gates:
        raise RuntimeError("no gate checks: nothing to replay")
    cand, extra = pick_candidates(job, results_dir, int(rcfg.get("max_candidate_checks", 100)),
                                  int(rcfg.get("cluster_top_k", 30)))
    want = list(dict.fromkeys(cand + extra))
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
    for u in sample:
        p = paths[u["unit_id"]]
        if not p.exists():
            full.append(u)
        elif missing:
            import pyarrow.parquet as pq

            names = set(pq.read_schema(p).names)
            if "key" not in names:             # cache from an older version: rebuild the tray
                p.unlink()
                full.append(u)
            elif any(f"v:{c}" not in names for c in missing):
                add.append(u)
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
        _run(store, [(cfg, str(job.base_dir), u, missing, str(paths[u["unit_id"]])) for u in add], _add_cols, n, log)
    manifest["complete"] = True
    manifest["bytes"] = sum(p.stat().st_size for p in d.glob("*.parquet"))
    atomic_write_json(man_p, manifest)
    store.log("replay_build_done", trays=len(sample), built=len(full), extended=len(add),
              mb=round(manifest["bytes"] / 1e6, 1))
    return manifest
