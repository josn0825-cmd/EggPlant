"""What a start would process again among the trays already committed.

A run keeps the statistics of every committed tray, except in three cases, and then it throws them away
and queries and computes those trays again:

- ``analysis.screen.backfill`` / ``analysis.grid.backfill`` is on and a tray was committed without those
  statistics (the switches fill them in for older trays);
- the check list, the bin count, the margin width or the good grade changed since the histogram edges
  were frozen: the edges are made anew and every committed tray follows;
- ``work.resume`` is off: everything starts over.

``plan`` counts them before the run starts, so the UI can ask first. It reads markers only and never
queries the data source.
"""
from __future__ import annotations

import hashlib
import json

from ..state.store import FileStateStore

S2 = "S2_unit_association"  # same as pipeline.stages.S2 (kept here to avoid an import cycle)


def select_predictors(job, checks: list) -> list:
    """The checks a run profiles (S0): no composites, narrowed by ``data.checks`` / ``data.stages``."""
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
    return predictors


def edge_signature(job, predictors: list) -> str:
    """What the frozen histogram edges were made from (S1): another signature, other edges, every tray again."""
    cfg = job.config
    return hashlib.sha256(json.dumps({
        "checks": [c.to_dict() for c in predictors], "bins": int(cfg["analysis"]["stats"]["hist_bins"]),
        "k": float(cfg["analysis"]["margin"]["k_sigma"]),
        "good": job.policy.good_grade()}, sort_keys=True, default=str).encode()).hexdigest()[:16]


def flags(cfg: dict) -> dict:
    an = cfg.get("analysis", {}) or {}
    g, s = an.get("grid", {}) or {}, an.get("screen", {}) or {}
    return {"screen": bool(s.get("backfill", False)), "grid": bool(g.get("enabled", True) and g.get("backfill", False))}


def plan(job, store: FileStateStore, with_catalog: bool = True) -> dict:
    """``committed``: trays with statistics on disk. ``redo``: how many of them a start processes again.
    ``reasons``: why, each with its own count. ``with_catalog=False`` leaves the edge check out (it needs
    the check catalog; ``edges`` is then None)."""
    cfg = job.config
    done = store.list_done(S2, verify=False)
    fl = flags(cfg)
    out = {"committed": len(done), "redo": 0, "reasons": [], "flags": fl, "edges": None}
    if not done:
        return out
    if not cfg["work"].get("resume", True):
        out.update(redo=len(done), reasons=[{"key": "resume_off", "trays": len(done)}])
        return out
    prev = store.read_global("s1_profile")
    if prev and with_catalog:
        try:
            out["edges"] = edge_signature(job, select_predictors(job, job.checks())) != prev.get("signature")
        except Exception:  # noqa: BLE001 - an unreadable catalog is the run's to report, not this count's
            out["edges"] = None
    if out["edges"]:
        out.update(redo=len(done), reasons=[{"key": "edges", "trays": len(done)}])
        return out
    if not (fl["screen"] or fl["grid"]):
        return out
    n = {"screen": 0, "grid": 0}
    redo = 0
    for uid in done:
        try:
            m = json.loads((store.unit_dir(uid, S2) / "_DONE.json").read_text())
        except (OSError, ValueError):
            continue
        a, b = fl["screen"] and not m.get("screen"), fl["grid"] and not m.get("grid")
        n["screen"] += a
        n["grid"] += b
        redo += bool(a or b)
    out["redo"] = redo
    out["reasons"] = [{"key": k, "trays": n[k]} for k in ("screen", "grid") if n[k]]
    return out
