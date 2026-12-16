"""Sweet-spot search over trade-off grids (spec 5.15).

Input is a ``tradeoff`` table: for each scenario, a 1-D (``t1``) or 2-D (``t1``,
``t2``) grid of candidate thresholds and, for every grade and metric, the
resulting value. In M3 that table comes from cascade re-grading on the replay
cache; in M1 it comes from fixtures. The search itself is final code.

Targets are upper bounds (spec 5.15): ``{"group_grade", "type": ratio|count, "value"}``.
Grades without an explicit target are held at their current value (``hold``): their
implicit upper bound is ``current x (1 + tolerance)``. Metrics that are not grades
(``NON_GRADE``, e.g. good-element loss) are not held unless targeted explicitly.
"""
from __future__ import annotations

import itertools
import json
from dataclasses import dataclass

import numpy as np
import pandas as pd

NON_GRADE = {"good_loss"}
SIDE_EFFECT_REL = 0.001  # any grade rising by more than 0.1 % of its current value is a side effect
HOLD_FOCUS = 5           # held grades plotted besides explicit targets (100-200 grades exist)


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
    targets: list = None         # effective targets (explicit + hold)
    point_viol: list = None      # [t1, t2|None, violation] per grid point, over all effective targets
    focus: list = None           # (grade, metric) pairs worth plotting: explicit + worst held grades
    grade_info: list = None      # per grade: current values, largest rise/fall over the grid, moving flag
    good: dict | None = None     # final good-grade ratio: current, at the chosen point, range over the grid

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


def effective_targets(wide: pd.DataFrame, targets: list[dict], base_i: int, hold: dict | None,
                      skip: frozenset = frozenset()) -> list[dict]:
    explicit = [dict(t, hold=False) for t in targets if (t["group_grade"], t["type"]) in wide.columns]
    if hold is None or hold.get("enabled", True) is False:
        return explicit
    tol = float(hold.get("tolerance", 0.0))
    pref = hold.get("metric", "ratio")
    done = {t["group_grade"] for t in explicit}
    out = list(explicit)
    for g in sorted({g for g, _ in wide.columns} - NON_GRADE - done - set(skip)):
        metric = pref if (g, pref) in wide.columns else next(m for gg, m in wide.columns if gg == g)
        cur = float(wide[(g, metric)].iloc[base_i])
        # sampling noise: a held grade may rise by z * sqrt(count) elements (Poisson), so a grade
        # with a few elements in the sample is not 'violated' by one more element
        size = hold.get("n") if metric == "ratio" else hold.get("eggs")
        noise = float(hold.get("noise_z", 2.0)) * np.sqrt(max(cur * size, 1.0)) / size if size else 0.0
        out.append({"group_grade": g, "type": metric, "value": max(cur * (1 + tol), cur + noise), "hold": True})
    return out


def search(tradeoff: pd.DataFrame, scenario_id: str, targets: list[dict],
           baseline: dict | None = None, hold: dict | None = None,
           side_effect_rel: float = SIDE_EFFECT_REL, good_grade: str | None = None,
           objective: str = "max_good") -> SweetSpotResult:
    """``good_grade`` (higher is better) is never held or targeted; it is reported on its own.

    ``objective``: ``max_good`` picks, among the feasible points (or the least-violating ones),
    the point with the highest good-grade ratio; ties go to the most central point.
    ``center`` keeps the most central feasible point. ``min_change`` keeps the feasible point
    closest to the current limits (used for automatic proposals).
    """
    df = tradeoff[tradeoff["scenario_id"] == scenario_id].copy()
    if df.empty:
        raise KeyError(f"unknown scenario {scenario_id!r}")
    dims = 2 if df["t2"].notna().any() else 1
    keys = ["t1", "t2"] if dims == 2 else ["t1"]
    wide = df.pivot_table(index=keys, columns=["grade_code", "metric"], values="value", aggfunc="first")
    wide = wide.sort_index()
    pts = wide.index.to_frame(index=False)
    base_i = 0
    if baseline:
        d = sum((pts[k].to_numpy() - float(baseline.get(k, pts[k].iloc[0]))) ** 2 for k in keys)
        base_i = int(np.argmin(d))

    skip = frozenset([good_grade]) if good_grade else frozenset()
    targets = [t for t in targets if t["group_grade"] not in skip]
    tgt = effective_targets(wide, targets, base_i, hold, skip)
    viol = np.zeros(len(wide))
    sat = {}
    for t in tgt:
        v = wide[(t["group_grade"], t["type"])].to_numpy()
        excess = np.clip(v - float(t["value"]), 0, None) / max(float(t["value"]), 1e-9, abs(float(t["value"])) * 1e-6)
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

    if objective == "min_change":
        # smallest move from the current limits that meets every target (spec: highest recall
        # under the target); when nothing meets them, the least violating point nearest to now
        cand = np.flatnonzero(ok) if ok.any() else np.flatnonzero(viol <= viol.min() + 1e-12)
        span = {k: max(float(pts[k].max() - pts[k].min()), 1e-12) for k in keys}
        d = sum(((pts[k].to_numpy()[cand] - float(pts[k].iloc[base_i])) / span[k]) ** 2 for k in keys)
        best_i = int(cand[np.argmin(d)])
    elif objective == "max_good" and good_grade and (good_grade, "ratio") in wide.columns:
        gv = wide[(good_grade, "ratio")].to_numpy()
        cand = np.flatnonzero(ok) if ok.any() else np.flatnonzero(viol <= viol.min() + 1e-12)
        top = gv[cand].max()
        keep = cand[gv[cand] >= top - max(abs(top), 1e-12) * 1e-9]
        if best_i not in keep:
            if dims == 1:
                ref = pts["t1"].to_numpy()
                best_i = int(keep[np.argmin(np.abs(ref[keep] - ref[best_i]))])
            else:
                d = (pts["t1"].to_numpy()[keep] - pts["t1"].iloc[best_i]) ** 2 + \
                    (pts["t2"].to_numpy()[keep] - pts["t2"].iloc[best_i]) ** 2
                best_i = int(keep[np.argmin(d)])

    conflicts = []
    hmap = {(t["group_grade"], t["type"]): t.get("hold", False) for t in tgt}
    for a, b in itertools.combinations(sat.keys(), 2):
        if sat[a].any() and sat[b].any() and not (sat[a] & sat[b]).any():
            conflicts.append([{"group_grade": a[0], "type": a[1], "hold": hmap.get(a, False)},
                              {"group_grade": b[0], "type": b[1], "hold": hmap.get(b, False)}])

    best = {k: float(pts[k].iloc[best_i]) for k in keys}
    tmap = {(t["group_grade"], t["type"]): float(t["value"]) for t in tgt}
    rows = []
    for (g, metric) in wide.columns:
        cur, new = float(wide[(g, metric)].iloc[base_i]), float(wide[(g, metric)].iloc[best_i])
        tv = tmap.get((g, metric))
        status = "none" if tv is None else ("met" if new <= tv else "exceeded")
        rel = (new - cur) / abs(cur) if cur else 0.0
        side = bool(new > cur and (rel > side_effect_rel if cur else new > 0))
        rows.append({"proposal_id": scenario_id, "changed_checks_json": json.dumps(best),
                     "grade_code": g, "metric": metric, "cur_value": cur, "new_value": new, "delta": new - cur,
                     "target_type": ("hold" if hmap.get((g, metric)) else metric) if tv is not None else None,
                     "target_value": tv, "status": status, "side_effect": side})
    # held grades ranked by how badly they rise at the chosen point, then anywhere on the grid
    held = [t for t in tgt if t.get("hold")]
    def _rank(t):
        v = wide[(t["group_grade"], t["type"])].to_numpy()
        den = max(float(t["value"]), 1e-12)
        return (float(v[best_i] / den), float(v.max() / den))
    worst = sorted(held, key=_rank, reverse=True)
    worst = [t for t in worst if _rank(t)[1] > 1][:HOLD_FOCUS]
    focus = [(t["group_grade"], t["type"]) for t in tgt if not t.get("hold")] + \
            [(t["group_grade"], t["type"]) for t in worst]
    pv = [[float(pts["t1"].iloc[i]), float(pts["t2"].iloc[i]) if dims == 2 else None, float(viol[i])]
          for i in range(len(pts))]
    good = None
    if good_grade and (good_grade, "ratio") in wide.columns:
        v = wide[(good_grade, "ratio")].to_numpy()
        good = {"grade_code": good_grade, "cur": float(v[base_i]), "new": float(v[best_i]),
                "min": float(v.min()), "max": float(v.max())}
    info = []
    for g in sorted({g for g, _ in wide.columns} - set(skip)):
        metric = "ratio" if (g, "ratio") in wide.columns else next(m for gg, m in wide.columns if gg == g)
        v = wide[(g, metric)].to_numpy()
        cur = float(v[base_i])
        rel = (v - cur) / abs(cur) if cur else np.where(v > 0, np.inf, 0.0)
        up, down = float(np.nanmax(rel)), float(np.nanmin(rel))
        info.append({"grade_code": g, "metric": metric, "cur_ratio": cur if metric == "ratio" else None,
                     "cur_count": float(wide[(g, "count")].iloc[base_i]) if (g, "count") in wide.columns else None,
                     "max_up": up if np.isfinite(up) else 1e9, "max_down": down,
                     "moving": bool(max(up, -down) > side_effect_rel)})
    tg_grades = {g for g, _ in tmap}
    rows = [r for r in rows if r["grade_code"] not in skip]
    rows = [r for r in rows if (r["grade_code"], r["metric"]) in tmap
            or (r["grade_code"] not in tg_grades and (r["metric"] == "ratio" or r["grade_code"] in NON_GRADE))]
    impact = pd.DataFrame(rows)
    return SweetSpotResult(scenario_id, dims, bool(ok.any()), region, bbox, best, float(viol[best_i]),
                           conflicts, impact, df, tgt, pv, focus, info, good)
