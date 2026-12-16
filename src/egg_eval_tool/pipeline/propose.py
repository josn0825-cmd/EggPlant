"""S7: criteria proposals, grade impact and sweet spots on the replay cache (spec 5.15).

For every candidate gate check one limit (the side the grade sits on) is moved over a grid
around the current value. Each grid point is re-graded with the cascade engine, so every
grade's amount at that point is exact for the cached trays. The sweet-spot search (targets
from the config, every other grade held at its current value within the tolerance, highest
good-grade ratio first) picks the operating point; that point is the proposal.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

import numpy as np
import pandas as pd

from ..config import Job
from ..methods.replay import Move, ReplayCache, tidy_grid
from ..methods.sweetspot import search
from ..schemas import SCHEMAS, check_schema
from ..state.store import FileStateStore, atomic_write_json, read_json, safe_replace
from .replay import build_replay, replay_dir

S7 = "S7_proposal"
N_1D, N_2D = 41, 21


def limit_side(gate, meta: pd.DataFrame | None, rc: ReplayCache) -> str:
    """Which limit of a gate check moves: the one its grade sits beyond."""
    if gate.direction == "below":
        return "upper"
    if gate.direction == "above":
        return "lower"
    if meta is not None and len(meta):
        r = meta[(meta["group_grade"] == gate.grade_code) & (meta["check_code"] == gate.check_code)]
        if len(r) and pd.notna(r["r_meta"].iloc[0]) and r["r_meta"].iloc[0] != 0:
            return "lower" if r["r_meta"].iloc[0] < 0 else "upper"
    v = rc.values(gate.check_code)
    with np.errstate(invalid="ignore"):
        return "lower" if np.nansum(v < gate.lower) > np.nansum(v > gate.upper) else "upper"


def grid_for(gate, bound: str, rc: ReplayCache, sigma: float | None, n: int, span: float = 3.0) -> np.ndarray:
    cur = float(gate.upper if bound == "upper" else gate.lower)
    s = sigma if sigma is not None and np.isfinite(sigma) and sigma > 0 else None
    if s is None:
        v = rc.values(gate.check_code)[rc.base == rc.good_i]
        v = v[np.isfinite(v)]
        s = float(np.std(v)) if len(v) > 4 and np.std(v) > 0 else max(abs(cur) * 0.05, 1e-6)
    half = (n - 1) // 2
    ts = cur + np.arange(-half, half + 1) * (span * s / half)
    ts[half] = cur   # the current limit itself is a grid point, exactly
    if gate.direction == "range":   # the moved side never crosses the other side
        if bound == "upper":
            ts = ts[ts > gate.lower] if (ts > gate.lower).sum() >= 3 else ts
        else:
            ts = ts[ts < gate.upper] if (ts < gate.upper).sum() >= 3 else ts
    return ts


def _targets(job: Job) -> list[dict]:
    return [{"group_grade": t["group_grade"], "type": t["type"], "value": float(t["value"])}
            for t in job.config.get("targets") or [] if t.get("value") not in (None, "")]


def _tgt_str(targets: list[dict], g: str) -> str:
    t = next((t for t in targets if t["group_grade"] == g), None)
    return f"{t['type']}<={t['value']}" if t else ""


def _auc(meta: pd.DataFrame, g: str, c: str) -> tuple[float, float, float]:
    r = meta[(meta["group_grade"] == g) & (meta["check_code"] == c)] if meta is not None else pd.DataFrame()
    if not len(r) or pd.isna(r["r_meta"].iloc[0]):
        return np.nan, np.nan, np.nan
    d, lo, hi = (float(r[k].iloc[0]) for k in ("r_meta", "ci_lo", "ci_hi"))
    if d < 0:
        d, lo, hi = -d, -hi, -lo
    return (d + 1) / 2, (lo + 1) / 2, (hi + 1) / 2


class Proposer:
    """Search state shared by S7 (all trays) and S8 (discovery / validation trays)."""

    def __init__(self, job: Job, rc: ReplayCache, meta: pd.DataFrame | None):
        self.job, self.rc, self.meta = job, rc, meta
        prof = FileStateStore(job.state_dir).read_global("s1_profile", {}) or {}
        self.sigma = prof.get("sigma_good", {})
        ss = job.config["analysis"].get("sweetspot", {})
        self.hold = {"tolerance": float(ss.get("hold_tolerance", 0.001)), "noise_z": float(ss.get("noise_z", 2.0))}
        self.side_rel = float(ss.get("side_effect_rel", 0.001))
        self.objective = ss.get("objective", "max_good")        # interactive sweet spot
        self.prop_objective = job.config["analysis"]["replay"].get("proposal_objective", "min_change")
        self.targets = _targets(job)
        self.good = job.policy.good_grade()
        self.moves: dict[str, Move] = {}

    def move(self, code: str, n: int = N_1D) -> Move:
        key = f"{code}:{n}"
        if key not in self.moves:
            g = self.rc.gate(code)
            b = limit_side(g, self.meta, self.rc)
            self.moves[key] = Move(code, b, grid_for(g, b, self.rc, self.sigma.get(code), n))
        return self.moves[key]

    def scenario(self, sid: str, codes: list[str], mask=None, n: int | None = None) -> tuple[pd.DataFrame, list[Move], dict]:
        n = n or (N_1D if len(codes) == 1 else N_2D)
        mv = [self.move(c, n) for c in codes]
        res = self.rc.grid(mv, mask)
        self.size = {"n": res["n"], "eggs": res["eggs"]}   # sample size for the hold noise allowance
        return tidy_grid(sid, mv, res), mv, res

    def run_search(self, trade: pd.DataFrame, sid: str, mv: list[Move], targets: list[dict] | None = None,
                   objective: str | None = None):
        if targets is None:
            # an explicit target this move cannot change (flat over the grid) neither blocks nor
            # steers the search; it is reported as unaffected
            sub = trade[trade["metric"].isin(["ratio", "count"])]
            span = sub.groupby(["grade_code", "metric"])["value"].agg(lambda v: v.max() - v.min())
            targets = [t for t in self.targets if span.get((t["group_grade"], t["type"]), 0) > 0]
        base = {"t1": float(self._cur(mv[0]))}
        if len(mv) > 1:
            base["t2"] = float(self._cur(mv[1]))
        return search(trade, sid, targets, baseline=base, hold={**self.hold, **getattr(self, "size", {})},
                      side_effect_rel=self.side_rel, good_grade=self.good,
                      objective=objective or self.prop_objective)

    def _cur(self, m: Move) -> float:
        g = self.rc.gate(m.check)
        return float(g.upper if m.bound == "upper" else g.lower)


def _proposal_row(p: Proposer, code: str, mv: Move, res, grid: dict, sid: str) -> dict:
    rc, g = p.rc, p.rc.gate(code)
    t = float(res.best_point["t1"])
    cur = p._cur(mv)
    if abs(t - cur) <= 1e-9 * max(1.0, abs(cur)):
        t = cur
    grade = g.grade_code
    gi = rc.grades.index(grade) if grade in rc.grades else -1
    in_g = (rc.base == gi) & ~rc.fixed
    in_good = rc.base == rc.good_i
    f_new = rc.fails(code, mv.bound, t)
    recall = float(f_new[in_g].mean()) if in_g.any() else np.nan
    false_alarm = float(f_new[in_good].mean()) if in_good.any() else np.nan
    auc, lo, hi = _auc(p.meta, grade, code)
    j = int(np.argmin(np.abs(np.asarray(mv.ts) - t)))
    side = int(res.impact["side_effect"].sum()) if len(res.impact) else 0
    changed = abs(t - cur) > 1e-12
    tight = (mv.bound == "upper" and t < cur) or (mv.bound == "lower" and t > cur)
    has_target = any(x["group_grade"] == grade for x in p.targets)
    if not changed:
        decision = "review" if (has_target and not res.feasible) else "keep"
    else:
        decision = "propose" if res.feasible and side == 0 else "review"
    good = res.good or {}
    n = max(grid["n"], 1)
    return {
        "group_grade": grade, "stage_code": g.stage_code, "check_code": code,
        "direction": "below" if mv.bound == "upper" else "above",
        "cur_lower": g.lower, "cur_upper": g.upper,
        "prop_lower": t if mv.bound == "lower" else g.lower, "prop_upper": t if mv.bound == "upper" else g.upper,
        "auc": auc, "recall": recall, "false_alarm": false_alarm, "ci_lo": lo, "ci_hi": hi,
        "target": _tgt_str(p.targets, grade),
        "operating_point": "max_recall_under_target" if res.feasible else "min_violation",
        "decision": decision,
        # supporting columns
        "proposal_id": sid, "bound": mv.bound, "change": ("tighten" if tight else "loosen") if changed else "none",
        "good_cur": good.get("cur"), "good_new": good.get("new"), "violation_sum": res.violation_sum,
        "side_effects": side, "released_uncertain": float(grid["released_uncertain"][j, 0]) / n,
        "good_loss": float(grid["good_loss"][j, 0]) / n,
    }


def redundancy_clusters(rc: ReplayCache, codes: list[str], importance: dict[str, float],
                        threshold: float = 0.8, sample: int = 50000, seed: int = 1,
                        min_overlap: int = 200) -> dict[str, tuple[str, str]]:
    """{check: (cluster id, representative)} for checks that move together (|Spearman| >= threshold)."""
    codes = [c for c in codes if f"v:{c}" in _columns(rc)]
    if len(codes) < 2:
        return {}
    rng = np.random.default_rng(seed)
    idx = rng.choice(rc.n, size=min(sample, rc.n), replace=False)
    cols = {}
    for c in codes:
        v = rc.values(c)[idx].astype(np.float64)
        ok = np.isfinite(v)
        if ok.sum() >= min_overlap and np.nanstd(v) > 0:
            cols[c] = v
    if len(cols) < 2:
        return {}
    # ranks over each check's measured values; correlation only over elements measured on both
    # (missing values are not filled: checks measured on few elements would look alike)
    df = pd.DataFrame(cols).rank()
    rho_df = df.corr(min_periods=min_overlap)
    keep = list(rho_df.columns)
    rho = rho_df.to_numpy()
    from scipy.cluster.hierarchy import fcluster, linkage
    from scipy.spatial.distance import squareform

    dist = np.clip(1 - np.abs(np.nan_to_num(rho)), 0, None)
    np.fill_diagonal(dist, 0)
    lab = fcluster(linkage(squareform(dist, checks=False), "average"), t=1 - threshold, criterion="distance")
    out, n = {}, 0
    for k in sorted(set(lab)):
        members = [c for c, x in zip(keep, lab) if x == k]
        if len(members) < 2:
            continue
        n += 1
        rep = max(members, key=lambda c: importance.get(c, 0.0))
        for c in members:
            out[c] = (f"R{n}", rep)
    return out


def _columns(rc: ReplayCache) -> set[str]:
    import pyarrow.parquet as pq

    if not hasattr(rc, "_colset"):
        from ..methods.replay import _safe

        rc._colset = set(pq.read_schema(rc.dir / f"{_safe(rc.units[0])}.parquet").names)
    return rc._colset


def _write(out_dir: Path, name: str, df: pd.DataFrame) -> None:
    if name in SCHEMAS:
        missing = check_schema(name, df)
        if missing:
            raise AssertionError(f"{name} missing columns {missing}")
    tmp = out_dir / f".{name}.parquet.tmp"
    df.to_parquet(tmp, index=False)
    safe_replace(tmp, out_dir / f"{name}.parquet")


def run_propose(job: Job, out_dir: Path | None = None, build: bool = True, log=None) -> dict:
    t0 = time.time()
    store = FileStateStore(job.state_dir)
    out_dir = Path(out_dir) if out_dir else job.out_dir / "results"
    rcfg = job.config["analysis"]["replay"]
    if build:
        build_replay(job, out_dir, log=log)
    rc = ReplayCache(replay_dir(job))
    meta = pd.read_parquet(out_dir / "meta_assoc.parquet") if (out_dir / "meta_assoc.parquet").exists() else None
    p = Proposer(job, rc, meta)
    props, trades, impacts, sweets, scen = [], [], [], [], {}
    keep_top = int(rcfg.get("scenarios_top", 12))
    for code in rc.candidates:
        sid = f"P_{code}"
        trade, mvs, grid = p.scenario(sid, [code])
        res = p.run_search(trade, sid, mvs)
        row = _proposal_row(p, code, mvs[0], res, grid, sid)
        props.append((row, trade, res, mvs[0]))
    # proposals worth showing: a change, or a grade with an explicit target
    shown = [x for x in props if x[0]["decision"] != "keep"]
    shown.sort(key=lambda x: (x[0]["decision"] != "propose", -abs((x[0]["good_new"] or 0) - (x[0]["good_cur"] or 0))))
    for row, trade, res, mv in shown[:keep_top]:
        sid = row["proposal_id"]
        trades.append(trade)
        impacts.append(res.impact)
        sweets.append(res.to_row(p.targets, [mv.check]))
        scen[sid] = {"title": f"{mv.check} {'상한' if mv.bound == 'upper' else '하한'}", "checks": [mv.check],
                     "dims": 1, "bounds": [mv.bound], "base": {"t1": p._cur(mv)}, "n": rc.n, "eggs": rc.n_eggs()}
    # 2-D scenarios: the two strongest proposals of a grade (or overall) moved together
    pairs = []
    by_grade: dict[str, list[str]] = {}
    for row, *_ in shown:
        by_grade.setdefault(row["group_grade"], []).append(row["check_code"])
    for g, cs in by_grade.items():
        if len(cs) >= 2:
            pairs.append((cs[0], cs[1]))
    if not pairs and len(shown) >= 2:
        pairs.append((shown[0][0]["check_code"], shown[1][0]["check_code"]))
    for c1, c2 in pairs[: int(rcfg.get("scenarios_2d", 3))]:
        sid = f"S_{c1}+{c2}"
        trade, mv, grid = p.scenario(sid, [c1, c2])
        res = p.run_search(trade, sid, mv)
        trades.append(trade)
        impacts.append(res.impact)
        sweets.append(res.to_row(p.targets, [c1, c2]))
        scen[sid] = {"title": f"{c1} + {c2}", "checks": [c1, c2], "dims": 2, "bounds": [m.bound for m in mv],
                     "base": {"t1": p._cur(mv[0]), "t2": p._cur(mv[1])}, "n": rc.n, "eggs": rc.n_eggs()}

    out_dir.mkdir(parents=True, exist_ok=True)
    prop_df = pd.DataFrame([x[0] for x in shown]) if shown else pd.DataFrame(columns=SCHEMAS["criteria_proposal"])
    fid, min_fid = rc.fidelity(), float(rcfg.get("min_fidelity", 0.95))
    warning = None
    if np.isfinite(fid) and fid < min_fid:
        # the current limits do not reproduce the recorded grades well (criteria table mismatch?):
        # nothing is proposed as is
        warning = (f"현행 기준으로 다시 판정한 결과가 실제 등급과 {fid:.1%}만 일치합니다 (기준 {min_fid:.0%}). "
                   "기준표가 실제 판정과 다를 수 있어 제안을 모두 ‘검토’로 둡니다")
        if len(prop_df):
            prop_df.loc[prop_df["decision"].isin(["propose", "adopt"]), "decision"] = "review"
    prop_df["warning"] = warning
    trade_df = pd.concat(trades, ignore_index=True) if trades else pd.DataFrame(columns=SCHEMAS["tradeoff"])
    impact_df = pd.concat(impacts, ignore_index=True) if impacts else pd.DataFrame(columns=SCHEMAS["grade_impact"])
    sweet_df = pd.DataFrame(sweets) if sweets else pd.DataFrame(columns=SCHEMAS["sweet_spot"])
    _write(out_dir, "criteria_proposal", prop_df)
    _write(out_dir, "tradeoff", trade_df)
    _write(out_dir, "grade_impact", impact_df)
    _write(out_dir, "sweet_spot", sweet_df)

    # redundancy clusters on the cached columns, written into the importance table
    imp_p = out_dir / "importance.parquet"
    clusters = {}
    if imp_p.exists():
        imp = pd.read_parquet(imp_p)
        clusters = redundancy_clusters(rc, rc.candidates + list(rc.manifest.get("extra", [])),
                                       dict(zip(imp["check_code"], imp["importance_volume"].fillna(0))))
        imp["redundancy_cluster_id"] = imp["check_code"].map(lambda c: clusters.get(c, (None, None))[0])
        imp["cluster_rep"] = imp["check_code"].map(lambda c: clusters.get(c, (None, None))[1])
        _write(out_dir, "importance", imp)

    info_p = out_dir / "results_info.json"
    info = read_json(info_p, {}) or {}
    s7 = {"seconds": round(time.time() - t0, 2), "candidates": len(rc.candidates), "proposals": len(prop_df),
          "propose": int((prop_df["decision"] == "propose").sum()) if len(prop_df) else 0,
          "scenarios": len(scen), "replay_trays": len(rc.units), "replay_elements": rc.n,
          "replay_fidelity": rc.fidelity(), "clusters": len({v[0] for v in clusters.values()}), "warning": warning}
    info.update({"scenarios": scen, "s7": s7})
    from .basis import stamp
    info.setdefault("basis", {})["S7"] = stamp(job, "S7")
    info["basis"].pop("S8", None)
    info["tables"] = sorted(set(info.get("tables", [])) | {"criteria_proposal", "tradeoff", "grade_impact", "sweet_spot"})
    atomic_write_json(info_p, info)
    store.log("stage_done", stage=S7, **{k: v for k, v in s7.items() if k != "replay_fidelity"})
    if log:
        log(s7)
    return s7


def live_scenario(job: Job, rc: ReplayCache, meta: pd.DataFrame | None, codes: list[str]) -> tuple[pd.DataFrame, dict]:
    """Trade-off grid for any 1-2 cached candidate checks (UI: seconds)."""
    p = Proposer(job, rc, meta)
    unknown = [c for c in codes if c not in rc.pos or c not in rc.candidates]
    if unknown:
        raise KeyError(f"not in the replay cache: {unknown}")
    sid = "C_" + "+".join(codes)
    trade, mv, _ = p.scenario(sid, codes)
    info = {"title": " + ".join(codes), "checks": codes, "dims": len(codes), "bounds": [m.bound for m in mv],
            "base": {f"t{i + 1}": p._cur(m) for i, m in enumerate(mv)}, "custom": True, "n": rc.n, "eggs": rc.n_eggs()}
    return trade, {sid: info}


__all__ = ["run_propose", "live_scenario", "Proposer", "redundancy_clusters", "S7"]
_ = json
