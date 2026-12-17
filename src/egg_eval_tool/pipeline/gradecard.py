"""The reference card of a grade: what is already known about it, to judge new monitoring items against.

Built once per aggregation into ``grade_card.json`` (sample trays) and ``grade_tray.parquet`` (all trays):

* per gate item of the grade: how many of the grade's elements it judges, and its most affected sample
  eggs as small maps (which elements failed first at that item);
* where on the egg the grade occurs, all sample eggs laid over each other;
* the grades that occur on the grade's eggs clearly more often than on eggs in general;
* per week, how far the eggs differ in the grade's share (the quartiles of the per-egg share);
* how many of the grade's elements stopped at their judgement (later items not measured for them);
* per tray, the grade's share of the elements (is the grade spread evenly or carried by a few trays).

The distribution of a gate item (good against the grade) and how close the good elements sit to its
limit come from the tray histograms, looked up per grade when the card is opened (``gate_shapes``).
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from ..config import Job
from ..state.store import FileStateStore, read_json, safe_replace
from .stages import S2

CELLS = 32          # the egg as a CELLS x CELLS picture
REP_EGGS = 3        # representative eggs kept per gate item
CO_TOP = 6


def _week(t) -> str | None:
    if not t:
        return None
    ts = pd.Timestamp(t)
    return (ts - pd.Timedelta(days=ts.weekday())).strftime("%Y-%m-%d")


def tray_table(job: Job) -> pd.DataFrame:
    """Every finished tray: its time and, per grade, the element count (plus the tray's total)."""
    store = FileStateStore(job.state_dir)
    parts = []
    for u in store.list_done(S2):
        d = store.unit_dir(u, S2)
        p = d / "groups.parquet"
        t = (read_json(d / "_DONE.json", {}) or {}).get("unit_time")
        if not p.exists() or not t:
            continue
        g = pd.read_parquet(p, columns=["group_grade", "n_elements"])
        parts.append(g.assign(tray_id=str(u), unit_time=str(t)))
    if not parts:
        return pd.DataFrame(columns=["tray_id", "unit_time", "group_grade", "n", "total"])
    a = pd.concat(parts, ignore_index=True)
    a["group_grade"] = a["group_grade"].astype(str)
    a = a.groupby(["tray_id", "unit_time", "group_grade"], as_index=False)["n_elements"].sum().rename(columns={"n_elements": "n"})
    a["total"] = a.groupby("tray_id")["n"].transform("sum")
    return a.sort_values(["unit_time", "tray_id"]).reset_index(drop=True)


def _cells(sm) -> tuple[np.ndarray, list[int]] | tuple[None, None]:
    """Cell of every element in the CELLS x CELLS picture, and the cells that hold any element."""
    pos = sm.positions()
    if pos is None:
        return None, None
    x, y = np.asarray(pos[0], float), np.asarray(pos[1], float)
    ok = np.isfinite(x) & np.isfinite(y)
    if not ok.any():
        return None, None
    def norm(v):
        lo, hi = np.nanmin(v[ok]), np.nanmax(v[ok])
        return np.clip(((v - lo) / (hi - lo if hi > lo else 1.0) * CELLS).astype(int, casting="unsafe"), 0, CELLS - 1)
    cell = np.where(ok, norm(np.where(ok, y, 0)) * CELLS + norm(np.where(ok, x, 0)), -1)
    return cell, sorted(int(c) for c in np.unique(cell[cell >= 0]))


def build_cards(job: Job, out_dir: Path, sm=None) -> dict:
    out_dir = Path(out_dir)
    tt = tray_table(job)
    tmp = out_dir / ".grade_tray.parquet.tmp"
    tt.to_parquet(tmp, index=False)
    safe_replace(tmp, out_dir / "grade_tray.parquet")
    card: dict = {"cells": CELLS, "mask": None, "grades": {}}
    if sm is not None and sm.rc.n:
        rc, good = sm.rc, sm.rc.good_i
        cell, mask = _cells(sm)
        card["mask"] = mask
        n_el = np.bincount(sm.egg, minlength=sm.n_eggs).astype(float)
        units = {u["unit_id"]: u.get("unit_time") for u in (FileStateStore(job.state_dir).read_global("s0_resolved", {}) or {}).get("units", [])}
        tray_week = [_week(units.get(u)) for u in rc.units]
        egg_week = np.array([tray_week[t] or "" for t in sm.egg_tray], dtype=object)
        has = {}
        for gi, g in enumerate(rc.grades):
            if gi != good:
                has[g] = np.bincount(sm.egg[rc.label == gi], minlength=sm.n_eggs)
        order = {c.check_code: i for i, c in enumerate(sorted(job.checks(), key=lambda c: c.check_order))}
        first = rc.ff[:, 0]
        for gi, g in enumerate(rc.grades):
            if gi == good or not has[g].any():
                continue
            m = rc.label == gi
            cnt = has[g]
            w = cnt > 0
            rate = cnt / np.maximum(n_el, 1)
            c: dict = {"eggs_with": int(w.sum()), "eggs": int(sm.n_eggs), "elements": int(m.sum()),
                       "stopped": round(float(rc.stopped[m].mean()), 4)}
            band = []
            for wk in sorted(set(egg_week) - {""}):
                r = rate[egg_week == wk]
                if len(r) >= 3:
                    q = np.quantile(r, [0.25, 0.5, 0.75])
                    band.append([wk, round(float(q[0]), 6), round(float(q[1]), 6), round(float(q[2]), 6), round(float(r.mean()), 6), int(len(r))])
            c["band"] = band
            # grades found on this grade's eggs clearly more often than on eggs in general: [grade, share here, share overall]
            co = [(h, float((has[h][w] > 0).mean()), float((has[h] > 0).mean())) for h in has if h != g]
            co = [x for x in co if x[1] - x[2] >= 0.1]
            c["co"] = [[h, round(s, 3), round(b0, 3)] for h, s, b0 in sorted(co, key=lambda x: x[2] - x[1])[:CO_TOP]]
            if cell is not None:
                tot = np.bincount(cell[cell >= 0], minlength=CELLS * CELLS).astype(float)
                hit = np.bincount(cell[m & (cell >= 0)], minlength=CELLS * CELLS)
                r = hit / np.maximum(tot, 1)
                top = r.max()
                c["place"] = [int(round(v / top * 9)) if top > 0 else 0 for v in r[mask]]      # 0..9 per masked cell
            gates = []
            for pi, gt in enumerate(rc.gates):
                if str(gt.grade_code) != g:
                    continue
                mg = m & (first == pi)
                per = np.bincount(sm.egg[mg], minlength=sm.n_eggs)
                reps = []
                if cell is not None:
                    for e in np.argsort(-per)[:REP_EGGS]:
                        if per[e] <= 0:
                            break
                        el = mg & (sm.egg == e) & (cell >= 0)
                        reps.append({"tray": rc.units[int(sm.egg_tray[e])], "n": int(per[e]),
                                     "cells": sorted(int(x) for x in np.unique(cell[el]))})
                gates.append({"check": gt.check_code, "n": int(mg.sum()), "eggs": int((per > 0).sum()),
                              "order": order.get(gt.check_code), "reps": reps})
            c["gates"] = gates
            c["checks"] = len(order)
            card["grades"][g] = c
    tmpj = out_dir / ".grade_card.json.tmp"
    tmpj.write_text(json.dumps(card))
    safe_replace(tmpj, out_dir / "grade_card.json")
    return {"cards": len(card["grades"]), "trays": int(tt["tray_id"].nunique()) if len(tt) else 0}


def gate_shapes(dist: dict | None, bins: int = 40) -> dict | None:
    """A gate item's distribution as two short outlines (good, grade) and the share of the good
    elements within one good sigma inside each limit (how much room a tighter line has)."""
    if not dist or not dist.get("edges"):
        return None
    e = np.asarray(dist["edges"], float)
    good = np.asarray(dist["counts"].get(dist["good_grade"], []), float)
    grade = np.asarray(dist["counts"].get(dist["grade"], []), float)
    if len(good) != len(e) + 1 or len(e) < 3:
        return None
    lo, hi, sd = dist.get("lower"), dist.get("upper"), dist.get("sigma_good")
    inner_g, inner_b = good[1:-1], grade[1:-1]
    mids = (e[:-1] + e[1:]) / 2
    keep = np.flatnonzero((inner_g + inner_b) > 0)
    if not len(keep):
        return None
    a, b = max(0, keep[0] - 1), min(len(mids), keep[-1] + 2)
    step = max(1, int(np.ceil((b - a) / bins)))
    starts = np.arange(0, b - a, step)
    width = np.add.reduceat(np.diff(e)[a:b], starts)               # the bins are not equally wide: outlines are densities
    def fold(v):
        d = np.add.reduceat(v[a:b], starts) / np.where(width > 0, width, 1.0)
        return np.round(d / d.max(), 3).tolist() if d.max() > 0 else [0.0] * len(d)
    x0, x1 = float(e[a]), float(e[b])
    left = e[a] + np.concatenate([[0.0], np.cumsum(width)[:-1]])
    out = {"x0": x0, "x1": x1, "x": np.round((left + width / 2 - x0) / (x1 - x0 if x1 > x0 else 1.0), 4).tolist(),
           "good": fold(inner_g), "grade": fold(inner_b),
           "lower": None if lo is None or not np.isfinite(lo) else float(lo), "upper": None if hi is None or not np.isfinite(hi) else float(hi), "room": {}}
    tot = good.sum()
    if sd and tot > 0:
        for side, L in (("lower", out["lower"]), ("upper", out["upper"])):
            if L is None:
                continue
            x0, x1 = (L, L + sd) if side == "lower" else (L - sd, L)
            sel = (mids >= x0) & (mids <= x1)
            out["room"][side] = round(float(inner_g[sel].sum() / tot), 5)
    return out


def grade_card(job: Job, out_dir: Path, grade: str, dist_fn=None) -> dict:
    """The card's data for one grade (merged into the grade info by the caller)."""
    out_dir = Path(out_dir)
    full = read_json(out_dir / "grade_card.json", {}) or {}
    c = dict((full.get("grades") or {}).get(grade) or {})
    out = {"card": c, "cells": full.get("cells"), "mask": full.get("mask"), "trays": [], "spread": None}
    tp = out_dir / "grade_tray.parquet"
    if tp.exists():
        t = pd.read_parquet(tp)
        all_t = t.drop_duplicates("tray_id")[["tray_id", "unit_time", "total"]]
        mine = t[t["group_grade"] == grade][["tray_id", "n"]]
        j = all_t.merge(mine, on="tray_id", how="left").fillna({"n": 0})
        r = (j["n"] / j["total"].clip(lower=1)).to_numpy()
        if len(r):
            k = max(1, int(np.ceil(len(r) / 120)))          # at most 120 bars
            out["trays"] = [round(float(r[i:i + k].mean()), 6) for i in range(0, len(r), k)]
            out["tray_span"] = [str(j["unit_time"].iloc[0])[:10], str(j["unit_time"].iloc[-1])[:10], int(len(r)), k]
            n = j["n"].to_numpy(float)
            if n.sum() > 0 and len(n) >= 10:                # share of the grade's elements carried by the top tenth of the trays
                top = np.sort(n)[::-1][: max(1, len(n) // 10)].sum() / n.sum()
                out["spread"] = {"top10": round(float(top), 3), "with": round(float((n > 0).mean()), 3)}
    if dist_fn is not None:
        for g in c.get("gates") or []:
            try:
                g["shape"] = gate_shapes(dist_fn(grade, g["check"]))
            except Exception:          # the card still opens without the small distribution
                g["shape"] = None
    return out
