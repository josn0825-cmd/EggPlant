"""Sweet-spot search over trade-off grids (spec 5.15).

Input is a ``tradeoff`` table: for each scenario, a 1-D (``t1``) or 2-D (``t1``,
``t2``) grid of candidate thresholds and, for every grade and metric, the
resulting value. In M3 that table comes from cascade re-grading on the replay
cache; in M1 it comes from fixtures. The search itself is final code.

Targets are upper bounds (spec 5.15): ``{"group_grade", "type": ratio|count, "value"}``.
"""
from __future__ import annotations

import itertools
import json
from dataclasses import dataclass

import numpy as np
import pandas as pd


@dataclass
class SweetSpotResult:
    scenario_id: str
    dims: int
    feasible: bool
    region: list                 # 1-D: list of [lo, hi]; 2-D: list of [t1, t2] feasible points
    bbox: dict | None
    best_point: dict
    violation_sum: float
    conflict_pairs: list
    impact: pd.DataFrame         # grade_impact rows
    curves: pd.DataFrame         # tidy rows for plotting

    def to_row(self, targets: list[dict], checks: list[str]) -> dict:
        return {
            "scenario_id": self.scenario_id, "targets_json": json.dumps(targets),
            "checks_json": json.dumps(checks), "feasible": self.feasible,
            "region_json": json.dumps({"dims": self.dims, "region": self.region, "bbox": self.bbox}),
            "best_point_json": json.dumps(self.best_point), "violation_sum": self.violation_sum,
            "conflict_pairs_json": json.dumps(self.conflict_pairs),
        }


def _intervals(ts: np.ndarray, ok: np.ndarray) -> list[list[float]]:
    out, start = [], None
    for t, flag in zip(ts, ok):
        if flag and start is None:
            start = t
        if not flag and start is not None:
            out.append([float(start), float(prev)])
            start = None
        prev = t
    if start is not None:
        out.append([float(start), float(ts[-1])])
    return out


def search(tradeoff: pd.DataFrame, scenario_id: str, targets: list[dict],
           baseline: dict | None = None) -> SweetSpotResult:
    df = tradeoff[tradeoff["scenario_id"] == scenario_id].copy()
    if df.empty:
        raise KeyError(f"unknown scenario {scenario_id!r}")
    dims = 2 if df["t2"].notna().any() else 1
    keys = ["t1", "t2"] if dims == 2 else ["t1"]
    wide = df.pivot_table(index=keys, columns=["grade_code", "metric"], values="value", aggfunc="first")
    wide = wide.sort_index()
    pts = wide.index.to_frame(index=False)

    tgt = [t for t in targets if (t["group_grade"], t["type"]) in wide.columns]
    viol = np.zeros(len(wide))
    sat = {}
    for t in tgt:
        v = wide[(t["group_grade"], t["type"])].to_numpy()
        excess = np.clip(v - float(t["value"]), 0, None) / max(float(t["value"]), 1e-12)
        sat[(t["group_grade"], t["type"])] = excess == 0
        viol += excess
    ok = viol == 0

    if ok.any():
        # most central feasible point (furthest from infeasible neighbours in index space)
        idx_ok = np.flatnonzero(ok)
        if dims == 1:
            region = _intervals(pts["t1"].to_numpy(), ok)
            widest = max(region, key=lambda r: r[1] - r[0])
            mid = (widest[0] + widest[1]) / 2
            best_i = int(idx_ok[np.argmin(np.abs(pts["t1"].to_numpy()[idx_ok] - mid))])
            bbox = {"t1": [region[0][0], region[-1][1]]}
        else:
            region = pts.iloc[idx_ok][["t1", "t2"]].to_numpy().tolist()
            c1, c2 = pts["t1"].to_numpy()[idx_ok].mean(), pts["t2"].to_numpy()[idx_ok].mean()
            d = (pts["t1"].to_numpy()[idx_ok] - c1) ** 2 + (pts["t2"].to_numpy()[idx_ok] - c2) ** 2
            best_i = int(idx_ok[np.argmin(d)])
            bbox = {"t1": [float(pts["t1"].iloc[idx_ok].min()), float(pts["t1"].iloc[idx_ok].max())],
                    "t2": [float(pts["t2"].iloc[idx_ok].min()), float(pts["t2"].iloc[idx_ok].max())]}
    else:
        region, bbox = [], None
        best_i = int(np.argmin(viol))

    conflicts = []
    for a, b in itertools.combinations(sat.keys(), 2):
        if sat[a].any() and sat[b].any() and not (sat[a] & sat[b]).any():
            conflicts.append([{"group_grade": a[0], "type": a[1]}, {"group_grade": b[0], "type": b[1]}])

    best = {k: float(pts[k].iloc[best_i]) for k in keys}
    base_i = 0
    if baseline:
        d = sum((pts[k].to_numpy() - float(baseline.get(k, pts[k].iloc[0]))) ** 2 for k in keys)
        base_i = int(np.argmin(d))
    tmap = {(t["group_grade"], t["type"]): float(t["value"]) for t in tgt}
    rows = []
    for (g, metric) in wide.columns:
        cur, new = float(wide[(g, metric)].iloc[base_i]), float(wide[(g, metric)].iloc[best_i])
        tv = tmap.get((g, metric))
        status = "none" if tv is None else ("met" if new <= tv else "exceeded")
        rel = (new - cur) / abs(cur) if cur else 0.0
        side = bool(new > cur and ((tv is not None and new > tv) or (tv is None and rel > 0.10)))
        rows.append({"proposal_id": scenario_id, "changed_checks_json": json.dumps(best),
                     "grade_code": g, "metric": metric, "cur_value": cur, "new_value": new, "delta": new - cur,
                     "target_type": metric if tv is not None else None, "target_value": tv, "status": status,
                     "side_effect": side})
    impact = pd.DataFrame(rows)
    return SweetSpotResult(scenario_id, dims, bool(ok.any()), region, bbox, best, float(viol[best_i]),
                           conflicts, impact, df)
