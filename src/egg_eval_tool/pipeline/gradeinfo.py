"""Background of a grade, for the monitoring definition screen.

* how often the grade occurs, week by week, and its rank among the grades;
* how alike two grades are: every grade is a vector of its effects over all items (the shrunken
  effect of each grade x item pair, or the grid-mate effect where the pair is known only that way);
  the likeness of two grades is the cosine of their vectors. The vectors are laid out in three
  dimensions (the three leading directions of the row-normalised effect matrix) so that grades with
  alike vectors lie close to each other;
* on the sample trays: the share of eggs in which the grade occurs.

Written once per aggregation as ``grade_trend.parquet`` and ``grade_space.json``.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from ..config import Job
from ..state.store import FileStateStore, read_json, safe_replace
from .stages import S2

TOP = 8


def tokens(name: str) -> set[str]:
    return {t for t in str(name).lower().split("_") if t}


def name_likeness(a: str, b: str) -> float:
    """Share of the '_' tokens two item names have in common (common / all)."""
    ta, tb = tokens(a), tokens(b)
    return len(ta & tb) / len(ta | tb) if ta and tb else 0.0


def _trend(job: Job) -> pd.DataFrame:
    store = FileStateStore(job.state_dir)
    parts = []
    for u in store.list_done(S2):
        d = store.unit_dir(u, S2)
        p = d / "groups.parquet"
        t = (read_json(d / "_DONE.json", {}) or {}).get("unit_time")
        if not p.exists() or not t:
            continue
        ts = pd.Timestamp(t)
        g = pd.read_parquet(p, columns=["group_grade", "n_elements"])
        parts.append(g.assign(week=(ts - pd.Timedelta(days=ts.weekday())).strftime("%Y-%m-%d")))
    if not parts:
        return pd.DataFrame(columns=["group_grade", "week", "n", "total"])
    a = pd.concat(parts)
    a["group_grade"] = a["group_grade"].astype(str)
    w = a.groupby(["week", "group_grade"], as_index=False)["n_elements"].sum().rename(columns={"n_elements": "n"})
    return w.merge(w.groupby("week", as_index=False)["n"].sum().rename(columns={"n": "total"}), on="week")


def build(job: Job, out_dir: Path, sm=None) -> dict:
    out_dir = Path(out_dir)
    good = job.policy.good_grade()
    tr = _trend(job)
    tmp = out_dir / ".grade_trend.parquet.tmp"
    tr.to_parquet(tmp, index=False)
    safe_replace(tmp, out_dir / "grade_trend.parquet")
    tot = tr[tr["group_grade"] != good].groupby("group_grade")["n"].sum().sort_values(ascending=False)
    space = {"grades": [], "xyz": [], "top": {}, "n": {g: int(v) for g, v in tot.items()},
             "rank": {g: i + 1 for i, g in enumerate(tot.index)}, "egg_rate": {}}
    mp = out_dir / "meta_assoc.parquet"
    if mp.exists():
        m = pd.read_parquet(mp)
        m = m[m["group_grade"].astype(str) != good]
        v = m["theta_shrunk"].to_numpy(float)
        if "signal_via" in m.columns:
            v = np.where(m["signal_via"].to_numpy() == "grid", m["grid_theta"].to_numpy(float), v)
        X = pd.DataFrame({"g": m["group_grade"].astype(str).to_numpy(), "c": m["check_code"].astype(str).to_numpy(),
                          "v": np.nan_to_num(v)}).pivot_table(index="g", columns="c", values="v", aggfunc="first").fillna(0.0)
        norm = np.linalg.norm(X.to_numpy(), axis=1)
        X = X[norm > 0]
        if len(X) >= 2:
            U = X.to_numpy() / norm[norm > 0][:, None]
            sim = U @ U.T
            _, s, vt = np.linalg.svd(U, full_matrices=False)
            k = min(3, len(s))
            xyz = np.zeros((len(X), 3))
            xyz[:, :k] = U @ vt[:k].T
            space["grades"], space["xyz"] = list(X.index), np.round(xyz, 4).tolist()
            for i, g in enumerate(X.index):
                order = [j for j in np.argsort(-sim[i]) if j != i][:TOP]
                space["top"][g] = [[X.index[j], round(float(sim[i, j]), 3)] for j in order]
    if sm is not None:
        lab = sm.rc.label
        for gi, g in enumerate(sm.rc.grades):
            if g != good and gi != sm.rc.good_i:
                has = np.bincount(sm.egg[lab == gi], minlength=sm.n_eggs) > 0
                space["egg_rate"][g] = round(float(has.mean()), 4)
        space["eggs"] = int(sm.n_eggs)
    tmpj = out_dir / ".grade_space.json.tmp"
    tmpj.write_text(json.dumps(space))
    safe_replace(tmpj, out_dir / "grade_space.json")
    return {"grades": len(space["grades"]), "weeks": int(tr["week"].nunique()) if len(tr) else 0}


def grade_info(job: Job, out_dir: Path, grade: str) -> dict:
    """What the definition screen shows about one grade."""
    out_dir = Path(out_dir)
    sp = read_json(out_dir / "grade_space.json", {}) or {}
    info = {"grade": grade, "rank": (sp.get("rank") or {}).get(grade), "grades": len(sp.get("rank") or {}),
            "egg_rate": (sp.get("egg_rate") or {}).get(grade), "eggs": sp.get("eggs"), "alike": (sp.get("top") or {}).get(grade, []),
            "weeks": [], "rate": [], "gates": []}
    tp = out_dir / "grade_trend.parquet"
    if tp.exists():
        t = pd.read_parquet(tp)
        t = t[t["group_grade"] == grade].sort_values("week")
        info["weeks"], info["rate"] = t["week"].tolist(), np.round(t["n"] / t["total"].clip(lower=1), 6).tolist()
        if len(t) >= 6:
            r = (t["n"] / t["total"].clip(lower=1)).to_numpy()
            k = min(4, len(r) // 2)
            before = r[:-k].mean()
            info["recent"] = {"weeks": k, "change": float(r[-k:].mean() / before - 1) if before > 0 else None}
    fp = out_dir / "first_fail_share.parquet"
    share = {}
    if fp.exists():
        f = pd.read_parquet(fp)
        share = dict(zip(f.loc[f["group_grade"].astype(str) == grade, "gate_check_code"].astype(str),
                         f.loc[f["group_grade"].astype(str) == grade, "share"].astype(float)))
    for c in job.checks():
        if str(getattr(c, "grade_code", "") or "") == grade:
            info["gates"].append({"check": c.check_code, "lower": c.lower, "upper": c.upper, "share": share.get(c.check_code)})
    info["gates"].sort(key=lambda x: -(x["share"] or 0))
    return info
