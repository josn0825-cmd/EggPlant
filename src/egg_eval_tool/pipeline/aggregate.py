"""S3-S6: from per-tray statistics to the result tables (spec 5.10, 5.13, 5.14, 5.16).

Runs only on committed S2 output (no data-source access):

S3  path per (grade, check) (meta / pooled / insufficient), random-effects meta with REML +
    HKSJ, pooled histogram AUC for rare grades, adaptive shrinkage (posterior mean, lfsr),
    stability pi over time blocks, score_A, margin distance and score_C.
S4  candidate assembly with catalog flags (known here / elsewhere).
S5  CASE classification incl. case1_weak and opposite directions across grades.
S6  importance (volume / critical) and first-fail shares with a weekly trend.

Tables are written to ``<out>/results`` (same schemas as the fixtures, so the UI switches
to real results table by table). Weekly compaction of unit_stats runs first.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

import numpy as np
import pandas as pd

from ..config import Job
from ..methods.meta import ash, hanley_mcneil_se, pooled_auc, reml_hksj, weighted_slope
from ..schemas import SCHEMAS, check_schema
from ..state.store import FileStateStore, atomic_write_json, safe_replace
from .gridassoc import OUT_COLS as GRID_COLS, apply_grid, collect as collect_grid
from .screen import OUT_COLS as SCREEN_COLS, apply_screen, collect as collect_screen
from .statsio import compact_weeks, dense_hist, load_table, sum_stats, sum_stats_streaming, week_of

S3 = "S3_aggregate"
KEYS = ["group_grade", "stage_code", "check_code"]
ASSOC_COLS = ["tray_id", "stage_code", "group_grade", "check_code", "r", "n", "n_eff", "effect_size", "se",
              "coverage"]
FLOATS = ["r", "n_eff", "effect_size", "se", "coverage"]
METHOD_NOTE = ("S3: REML random effects + HKSJ (meta path), pooled histogram AUC (rare grades), adaptive "
               "shrinkage (ash) for posterior mean and lfsr, stability pi over time blocks")


def _segments(df: pd.DataFrame, keys: list[str]) -> tuple[pd.DataFrame, np.ndarray]:
    """Rows must already be sorted by ``keys`` (compute_meta sorts once); returns segment starts."""
    df = df.reset_index(drop=True)
    first = ~df.duplicated(keys)
    return df, np.flatnonzero(first.to_numpy())


def _unit_meta(rows: pd.DataFrame, keys: list[str]) -> pd.DataFrame:
    """REML + HKSJ per key over unit rows (effect_size, se)."""
    rows, starts = _segments(rows, keys)
    if not len(rows):
        return pd.DataFrame(columns=keys)
    y = rows["effect_size"].to_numpy(float)
    v = np.clip(rows["se"].to_numpy(float), 1e-4, None) ** 2
    r = reml_hksj(y, v, starts)
    out = rows.loc[starts, keys].reset_index(drop=True)
    out["theta"], out["se_theta"], out["ci_lo"], out["ci_hi"] = r.theta, r.se, r.ci_lo, r.ci_hi
    out["tau2"], out["i2"], out["heterogeneity"], out["k"] = r.tau2, r.i2, r.q, r.k
    seg = np.repeat(np.arange(len(starts)), np.diff(np.r_[starts, len(rows)]))
    th = r.theta[seg]
    out["sign_consistency"] = np.add.reduceat((np.sign(y) == np.sign(th)).astype(float), starts) / r.k
    sig = (np.abs(y) / np.sqrt(v)) > 1.96
    out["sig_unit_ratio"] = np.add.reduceat(sig.astype(float), starts) / r.k
    if "ord" in rows.columns:
        out["drift_slope"] = weighted_slope(rows["ord"].to_numpy(float), y, 1 / v, starts)
    return out


def _lists(df: pd.DataFrame) -> pd.DataFrame:
    """Histogram columns with missing rows as empty lists."""
    ok = lambda x: x if isinstance(x, (list, np.ndarray)) else []  # noqa: E731
    return pd.DataFrame({"hist_idx": [ok(x) for x in df["hist_idx"]], "hist_cnt": [ok(x) for x in df["hist_cnt"]]})


def _flags(m: pd.DataFrame, job: Job) -> pd.DataFrame:
    by = {c.check_code: c for c in job.checks()}
    m["known_grades"] = m["check_code"].map(lambda c: by[c].grade_code if c in by and by[c].is_gate else None)
    m["known_here"] = m["known_grades"] == m["group_grade"]
    m["known_elsewhere"] = m["known_grades"].notna() & ~m["known_here"]
    return m


def case_table(m: pd.DataFrame) -> pd.DataFrame:
    """S5 (spec 5.13)."""
    strong = m[m["score"] > 0].copy()
    strong["case_type"] = np.where(strong["known_here"], "case1", np.where(strong["known_elsewhere"], "case2", "case3"))
    weak = m[(m["known_here"]) & (m["score"] == 0)].copy()
    weak["case_type"] = "case1_weak"
    parts = [strong, weak]
    if "screen" in m.columns:   # significant before the screening, set aside by it (kept visible with the reason)
        out = m[(m["score"] == 0) & (m["score_raw"] > 0) & (m["screen"] != "") & ~m["known_here"]].copy()
        out["case_type"] = "screened"
        parts.append(out)
    t = pd.concat(parts, ignore_index=True)
    sig_dirs = strong.groupby("check_code")["theta_shrunk"].agg(lambda s: bool((s > 0).any() and (s < 0).any()))
    t["two_sided_dir"] = np.where(t["theta_shrunk"] > 0, "high", np.where(t["theta_shrunk"] < 0, "low", "none"))
    t["opposite_across_grades"] = t["check_code"].map(sig_dirs).fillna(False).astype(bool)
    t["evidence_json"] = [json.dumps({"theta": round(float(a), 4) if pd.notna(a) else None,
                                      "lfsr": float(b) if pd.notna(b) else None, "pi": float(c), "n": int(d),
                                      "path": p})
                          for a, b, c, d, p in zip(t["theta_shrunk"], t["lfsr"], t["pi_stability"], t["n_total"],
                                                   t["path"])]
    extra = [c for c in ("screen", "score_raw") if c in t.columns]
    return t[SCHEMAS["case_table"] + ["score", "score_C"] + extra]


def importance(m: pd.DataFrame, groups: pd.DataFrame | None, good: str, cases: pd.DataFrame) -> pd.DataFrame:
    """S6: importance_volume = sum_g w_g score_A, w_g = share of all non-good elements."""
    if groups is not None and not groups.empty:
        tot = groups.groupby("group_grade")["n_elements"].sum()
        tot = tot[tot.index != good]
        w = (tot / tot.sum()).to_dict() if tot.sum() else {}
    else:
        gr = m["group_grade"].unique()
        w = {g: 1 / len(gr) for g in gr}
    x = m.assign(w=m["group_grade"].map(w).fillna(0))
    x["wv"] = x["w"] * x["score"]
    imp = x.groupby("check_code").agg(importance_volume=("wv", "sum"), importance_critical=("score", "max")).reset_index()
    best = x.loc[x.groupby("check_code")["score"].idxmax(), ["check_code", "group_grade"]].rename(
        columns={"group_grade": "best_grade"})
    imp = imp.merge(best, on="check_code")
    ct = cases.set_index(["group_grade", "check_code"])["case_type"].to_dict()
    imp["case_type"] = [ct.get((g, c)) for g, c in zip(imp["best_grade"], imp["check_code"])]
    imp["redundancy_cluster_id"] = None   # needs the replay cache (M3)
    return imp.sort_values(["importance_volume", "importance_critical"], ascending=False)


def first_fail_share(ff: pd.DataFrame, week: dict[str, str], min_week_fails: int = 5,
                     min_weeks: int = 4) -> pd.DataFrame:
    """Share of each grade's first failures per gate check, and its weekly trend.

    trend_slope: weighted least squares of the weekly share on week number, each week weighted
    by that grade's failures in the week (a week with 1-2 failures has a share of 0 or 1 and
    must not steer the line); weeks below ``min_week_fails`` are left out, fewer than
    ``min_weeks`` usable weeks give 0. trend_z = slope / binomial standard error."""
    if ff is None or ff.empty:
        return pd.DataFrame(columns=SCHEMAS["first_fail_share"] + ["trend_z", "trend_weeks"])
    ff = ff.assign(group_grade=ff["group_grade"].astype(str), gate_check_code=ff["gate_check_code"].astype(str),
                   n_first_fail=pd.to_numeric(ff["n_first_fail"], errors="coerce").fillna(0).astype(np.int64))
    s = ff.groupby(["group_grade", "gate_check_code"])["n_first_fail"].sum().reset_index()
    s["share"] = s["n_first_fail"] / s.groupby("group_grade")["n_first_fail"].transform("sum")
    f = ff.assign(week=ff["tray_id"].map(week))
    f = f[f["week"].notna()]
    res: dict = {}
    if len(f) and f["week"].nunique() > 2:
        wk = f.groupby(["group_grade", "gate_check_code", "week"])["n_first_fail"].sum().reset_index()
        tot = wk.groupby(["group_grade", "week"])["n_first_fail"].sum().rename("tot").reset_index()
        tot = tot[tot["tot"] >= min_week_fails]
        order = {w: i for i, w in enumerate(sorted(f["week"].unique()))}
        for g, tg in tot.groupby("group_grade"):
            if len(tg) < min_weeks:
                continue
            t = tg["week"].map(order).to_numpy(float)
            n = tg["tot"].to_numpy(float)
            sub = wk[wk["group_grade"] == g].pivot_table(index="week", columns="gate_check_code",
                                                          values="n_first_fail", aggfunc="sum").fillna(0)
            sub = sub.reindex(tg["week"].to_numpy()).fillna(0)
            tm = np.sum(n * t) / n.sum()
            sxx = np.sum(n * (t - tm) ** 2)
            if sxx <= 0:
                continue
            for code in sub.columns:
                y = sub[code].to_numpy(float) / n
                p = float(np.sum(sub[code].to_numpy(float)) / n.sum())
                slope = float(np.sum(n * (t - tm) * (y - np.sum(n * y) / n.sum())) / sxx)
                se = np.sqrt(max(p * (1 - p), 1e-12) / sxx)
                res[(g, code)] = (slope, slope / se if se > 0 else 0.0, len(tg))
    s["trend_slope"] = [res.get((g, c), (0.0, 0.0, 0))[0] for g, c in zip(s["group_grade"], s["gate_check_code"])]
    s["trend_z"] = [res.get((g, c), (0.0, 0.0, 0))[1] for g, c in zip(s["group_grade"], s["gate_check_code"])]
    s["trend_weeks"] = [res.get((g, c), (0.0, 0.0, 0))[2] for g, c in zip(s["group_grade"], s["gate_check_code"])]
    return s.sort_values(["group_grade", "share"], ascending=[True, False])


def _band_weights(c, edges: list[float], sd: float, k: float, lo_v: float, hi_v: float) -> np.ndarray | None:
    """Per-histogram-bin weight of the margin band(s) of a check.

    The band is the passing side within ``k`` good-group sigmas of a limit. Weight falls
    linearly from 1 at the limit to 0 at the band's inner edge; values are taken as spread
    evenly inside a bin, so a bin counts with the average weight of its overlap with the band.
    Open-ended outer bins are closed with the observed min / max of the check."""
    e = np.asarray(edges, dtype=float)
    if not len(e) or not sd or not np.isfinite(sd) or sd <= 0:
        return None
    lo = np.r_[min(lo_v, e[0]) if np.isfinite(lo_v) else e[0], e]
    hi = np.r_[e, max(hi_v, e[-1]) if np.isfinite(hi_v) else e[-1]]
    width = hi - lo
    w = np.zeros(len(lo))
    bands = []
    if c.lower is not None and c.direction in ("range", "above"):
        bands.append((c.lower, c.lower + k * sd, lambda x: 1 - (x - c.lower) / (k * sd)))
    if c.upper is not None and c.direction in ("range", "below"):
        bands.append((c.upper - k * sd, c.upper, lambda x: 1 - (c.upper - x) / (k * sd)))
    for b0, b1, wf in bands:
        a_, b_ = np.maximum(lo, b0), np.minimum(hi, b1)
        ov = np.clip(b_ - a_, 0, None)
        frac = np.where(width > 0, ov / np.where(width > 0, width, 1), ((lo >= b0) & (lo <= b1)).astype(float))
        avg = np.where(ov > 0, (wf(a_) + wf(b_)) / 2, np.where(width == 0, np.clip(wf(lo), 0, 1), 0))
        w += frac * np.clip(avg, 0, 1)
    return w if bands else None


def _margin(m: pd.DataFrame, job: Job, stats: pd.DataFrame, profile: dict, score_cfg: dict) -> pd.DataFrame:
    """margin_sigma (spec 5.14) and score_C.

    score_C: how much more the grade group than the good group sits just inside a limit
    (the margin band, ``k_sigma`` good sigmas wide), each element weighted by its closeness to
    the limit (1 at the limit, 0 at the band's inner edge). Shrunk log ratio of the weighted
    band rates x stability. Zero unless at least ``margin.min_count`` grade elements are in the
    band (a handful of elements must not give a large ratio)."""
    by = {c.check_code: c for c in job.checks()}
    good = job.policy.good_grade()
    sigma = profile.get("sigma_good", {})
    edges_all = profile.get("bin_edges", {})
    mcfg = job.config["analysis"].get("margin", {})
    k = float(profile.get("k_sigma") or mcfg.get("k_sigma", 2.0))
    min_count = int(mcfg.get("min_count", 10))
    st2 = sum_stats(stats.assign(group_grade=stats["group_grade"].astype(str),
                                 check_code=stats["check_code"].astype(str)), keys=["group_grade", "check_code"])
    st2["x"] = st2["n_margin_low"] + st2["n_margin_high"]
    gs = st2[st2["group_grade"] == good].set_index("check_code")
    dist = {}
    for code, row in gs.iterrows():
        c, sd = by.get(code), sigma.get(code)
        if c is None or not sd or not np.isfinite(sd) or row["n"] == 0:
            continue
        mean = row["sum"] / row["n"]
        d = []
        if c.lower is not None and c.direction in ("range", "above"):
            d.append((mean - c.lower) / sd)
        if c.upper is not None and c.direction in ("range", "below"):
            d.append((c.upper - mean) / sd)
        if d:
            dist[code] = float(min(d))
    m["margin_sigma"] = m["check_code"].map(dist)
    # distance of the good group's 0.1 % tail to the nearest limit (sigma units) and the good
    # share inside the band: the mean can sit far away while the tail touches the limit
    tail = {}
    for code, row in gs.iterrows():
        c, sd, e = by.get(code), sigma.get(code), edges_all.get(code)
        if c is None or code not in dist or not e:
            continue
        h = dense_hist(gs.loc[[code]])[0].astype(float)
        if h.sum() <= 0:
            continue
        lo_b = np.r_[min(float(row["min"]), e[0]), e]
        hi_b = np.r_[e, max(float(row["max"]), e[-1])]
        nb = min(len(h), len(lo_b))
        cdf = np.cumsum(h[:nb]) / h[:nb].sum()

        def q(p):
            i = int(np.searchsorted(cdf, p))
            i = min(i, nb - 1)
            prev = cdf[i - 1] if i > 0 else 0.0
            f = (p - prev) / max(cdf[i] - prev, 1e-12)
            return lo_b[i] + np.clip(f, 0, 1) * (hi_b[i] - lo_b[i])

        d = []
        if c.lower is not None and c.direction in ("range", "above"):
            d.append((q(0.001) - c.lower) / sd)
        if c.upper is not None and c.direction in ("range", "below"):
            d.append((c.upper - q(0.999)) / sd)
        if d:
            tail[code] = float(min(d))
    m["margin_tail_sigma"] = m["check_code"].map(tail)
    m["margin_good_share"] = m["check_code"].map((gs["x"] / gs["n"]).where(gs["n"] > 0))
    # distance-weighted band counts from the stored histograms (no new data access)
    st2["wx"] = np.nan
    for code, idx in st2.groupby("check_code").groups.items():
        c = by.get(code)
        if c is None or code not in dist:
            continue
        sub = st2.loc[idx]
        wv = _band_weights(c, edges_all.get(code, []), sigma.get(code), k, float(sub["min"].min()),
                           float(sub["max"].max()))
        if wv is None:
            continue
        dense = dense_hist(sub)
        nb = min(dense.shape[1], len(wv))
        st2.loc[idx, "wx"] = dense[:, :nb] @ wv[:nb]
    gw = st2[st2["group_grade"] == good].set_index("check_code")
    lift = st2[st2["group_grade"] != good].merge(
        gw[["wx", "n"]].rename(columns={"wx": "wx0", "n": "n0"}), left_on="check_code", right_index=True)
    lift = lift[lift["check_code"].isin(dist.keys()) & (lift["n"] > 0) & (lift["n0"] > 0) & lift["wx"].notna()]
    lift["ll"] = np.log((lift["wx"] + 0.5) / (lift["n"] + 1)) - np.log((lift["wx0"] + 0.5) / (lift["n0"] + 1))
    lift["se"] = np.sqrt((1 / (lift["wx"] + 0.5) - 1 / (lift["n"] + 1)).clip(lower=0)
                         + (1 / (lift["wx0"] + 0.5) - 1 / (lift["n0"] + 1)).clip(lower=0)).clip(lower=1e-3)
    if len(lift):
        a = ash(lift["ll"].to_numpy(), lift["se"].to_numpy())
        lift["llc"], lift["lfsr_c"] = a.post_mean, a.lfsr
    else:
        lift["llc"], lift["lfsr_c"] = [], []
    lift["margin_n"] = lift["x"].astype(float)
    lift["margin_lift"] = ((lift["wx"] / lift["n"]) / (lift["wx0"] / lift["n0"]).replace(0, np.nan))
    m = m.merge(lift[["group_grade", "check_code", "llc", "lfsr_c", "margin_n", "margin_lift"]],
                on=["group_grade", "check_code"], how="left")
    ok = ((m["llc"] > 0) & (m["lfsr_c"] < score_cfg["lfsr_max"]) & (m["pi_stability"] >= score_cfg["pi_min"])
          & (m["margin_n"].fillna(0) >= min_count))
    m["score_C"] = np.where(ok, m["llc"].fillna(0) * m["pi_stability"], 0.0)
    m["data_margin_edge"] = np.nan   # optional data-driven edge: reported as missing (not enough support yet)
    return m.drop(columns=["llc", "lfsr_c"])

def compute_meta(job: Job, a: pd.DataFrame, st: pd.DataFrame, profile: dict, n_units: int,
                 screen_acc: dict | None = None) -> pd.DataFrame:
    """``a``: unit effects with integer ``ord`` (time order) and categorical keys;
    ``st``: unit_stats summed over all trays (one row per stage x grade x check);
    ``screen_acc``: summed per-tray screening statistics (``pipeline.screen.collect``)."""
    cfg = job.config["analysis"]
    rare, score_cfg = cfg["rare_grade"], cfg["score"]
    good = job.policy.good_grade()
    ok_rows = np.isfinite(a["effect_size"].to_numpy()) & np.isfinite(a["se"].to_numpy()) & (a["n"].to_numpy() > 0)
    a = a[ok_rows] if not ok_rows.all() else a
    a = a.sort_values(KEYS + ["ord"], kind="stable").reset_index(drop=True)   # one sort; subsets keep order
    n_units = max(int(n_units), 1)
    # time blocks for stability; each block needs enough trays to say anything (spec 5.16 step 4)
    blocks = max(min(int(score_cfg["stability_blocks"]),
                     n_units // max(int(score_cfg.get("stability_min_units_per_block", 10)), 1)), 1)
    a["block"] = np.minimum((a["ord"].to_numpy(np.int64) * blocks // n_units), blocks - 1)

    # descriptive per pair
    a["big"] = (a["n"] >= rare["min_n_unit"]).astype(np.int32)
    g = a.groupby(KEYS, observed=True)
    desc = g.agg(n_units_present=("ord", "nunique"), n_eff_total=("n_eff", "sum"),
                 coverage=("coverage", "mean"), n_big=("big", "sum")).reset_index()
    a["rn"] = a["r"].fillna(0) * a["n"]
    rr = a.groupby(KEYS, observed=True).agg(rn=("rn", "sum"), nn=("n", "sum")).reset_index()
    desc = desc.merge(rr.assign(r_meta=rr["rn"] / rr["nn"])[KEYS + ["r_meta"]], on=KEYS)

    # totals and histograms from the statistics
    tot = st[["stage_code", "group_grade", "check_code", "n"]].rename(columns={"n": "n_total"})
    m = desc.merge(tot, on=KEYS, how="left")
    m["n_total"] = m["n_total"].fillna(0).astype(int)
    m["path"] = np.where(m["n_big"] >= rare["min_units_meta"], "meta",
                         np.where(m["n_total"] >= rare["min_n_total"], "pooled", "insufficient"))

    # meta path: REML + HKSJ over unit effects
    meta_pairs = set(map(tuple, m.loc[m["path"] == "meta", KEYS].astype(str).to_numpy()))
    pair_first = ~a.duplicated(KEYS)
    seg_keys = a.loc[pair_first, KEYS].astype(str).to_numpy()
    seg_is_meta = np.array([tuple(k) in meta_pairs for k in seg_keys], bool)
    row_is_meta = np.repeat(seg_is_meta, np.diff(np.r_[np.flatnonzero(pair_first.to_numpy()), len(a)]))
    mm = _unit_meta(a[row_is_meta], KEYS)
    # pooled path: one AUC from summed histograms, conservative SE
    pk = m.loc[m["path"] == "pooled", KEYS + ["n_units_present"]]
    pooled = pd.DataFrame(columns=KEYS)
    if len(pk):
        gst = st[st["group_grade"] == good].set_index(["stage_code", "check_code"])
        sub = pk.merge(st, on=KEYS, how="left")
        good_rows = gst.reindex(pd.MultiIndex.from_frame(sub[["stage_code", "check_code"]])).reset_index()
        hg = dense_hist(_lists(sub))
        h0 = dense_hist(_lists(good_rows))
        nb = max(hg.shape[1], h0.shape[1])
        hg = np.pad(hg, ((0, 0), (0, nb - hg.shape[1])))
        h0 = np.pad(h0, ((0, 0), (0, nb - h0.shape[1])))
        auc, n1, n0 = pooled_auc(hg, h0)
        deff = a.merge(pk[KEYS], on=KEYS).assign(deff=lambda d: d["n"] / d["n_eff"].clip(lower=1e-9)) \
            .groupby(KEYS, observed=True)["deff"].mean()
        dmean = deff.reindex(pd.MultiIndex.from_frame(sub[KEYS])).fillna(1.0).to_numpy()
        kp = sub["n_units_present"].to_numpy(float)
        se = 2 * hanley_mcneil_se(auc, n1, n0) * np.sqrt(dmean) * np.sqrt(1 + 1 / np.maximum(kp, 1))
        pooled = sub[KEYS].copy()
        pooled["theta"], pooled["se_theta"] = 2 * auc - 1, se
        pooled["ci_lo"], pooled["ci_hi"] = pooled["theta"] - 1.96 * se, pooled["theta"] + 1.96 * se
        pooled["tau2"] = pooled["i2"] = pooled["heterogeneity"] = np.nan
        pooled["sign_consistency"] = pooled["sig_unit_ratio"] = np.nan
        pooled["drift_slope"] = 0.0
    est = pd.concat([x for x in (mm, pooled) if len(x)], ignore_index=True) if (len(mm) or len(pooled)) \
        else pd.DataFrame(columns=KEYS + ["theta", "se_theta"])
    m = m.merge(est.drop(columns=[c for c in ("k",) if c in est.columns]), on=KEYS, how="left")

    # adaptive shrinkage over every estimable pair
    sh = ash(m["theta"].to_numpy(float), m["se_theta"].to_numpy(float))
    m["theta_shrunk"], m["lfsr"] = sh.post_mean, sh.lfsr

    # stability: per time block, meta of that block's unit effects, shrinkage, sign + lfsr test
    ok = pd.Series(0.0, index=pd.MultiIndex.from_frame(m[KEYS]))
    present = pd.Series(0.0, index=ok.index)
    sign_all = pd.Series(np.sign(m["theta_shrunk"].to_numpy()), index=ok.index)
    for b in range(blocks):
        rows = a[a["block"] == b]
        if not len(rows):
            continue
        bm = _unit_meta(rows, KEYS)
        if not len(bm):
            continue
        bs = ash(bm["theta"].to_numpy(float), bm["se_theta"].to_numpy(float))
        idx = pd.MultiIndex.from_frame(bm[KEYS])
        good_b = (np.sign(bs.post_mean) == sign_all.reindex(idx).to_numpy()) & (bs.lfsr < score_cfg["lfsr_max"])
        ok = ok.add(pd.Series(good_b.astype(float), index=idx), fill_value=0)
        present = present.add(pd.Series(1.0, index=idx), fill_value=0)
    min_blocks = min(3, blocks)
    pi = ok.reindex(present.index) / np.maximum(present, min_blocks)
    m["pi_stability"] = pi.reindex(pd.MultiIndex.from_frame(m[KEYS])).fillna(0.0).to_numpy()

    # score_A, coverage demotion (spec 5.11: structurally unmeasured pairs rank lower)
    elig = (m["lfsr"] < score_cfg["lfsr_max"]) & (m["pi_stability"] >= score_cfg["pi_min"]) & (m["path"] != "insufficient")
    cov = m["coverage"].fillna(1.0).clip(0, 1)
    m["score"] = np.where(elig, m["theta_shrunk"].abs() * m["pi_stability"] * np.where(cov < 0.5, cov / 0.5, 1.0), 0.0)
    m = _flags(m, job)
    m = _margin(m, job, st, profile, score_cfg)
    m = apply_screen(m, job, st, profile, screen_acc)
    for c in SCHEMAS["meta_assoc"]:
        if c not in m.columns:
            m[c] = np.nan
    m.attrs["stability_blocks"] = blocks
    return m


def write_lookup_tables(out_dir: Path, stats: pd.DataFrame, assoc: pd.DataFrame, week_of_ord: dict) -> list[str]:
    """What a screen needs to draw one pair, for every pair, readable without touching the tray files:

    * ``stats_total``: the pooled histogram of every grade x item (summed over stages);
    * ``trend_weekly``: the effect of every grade x item week by week (inverse-variance pooled).

    Both are sorted by item and written in small row groups, so reading one item's rows opens one
    group. They are by-products of tables S3 has in memory anyway."""
    import pyarrow as pa
    import pyarrow.parquet as pq

    out_dir = Path(out_dir)
    written = []

    def put(df: pd.DataFrame, name: str, rows: int) -> None:
        tmp = out_dir / f".{name}.parquet.tmp"
        pq.write_table(pa.Table.from_pandas(df, preserve_index=False), tmp, row_group_size=rows, compression="zstd")
        safe_replace(tmp, out_dir / f"{name}.parquet")
        written.append(name)

    if len(stats):
        st = stats[["group_grade", "check_code", "hist_idx", "hist_cnt"]].copy()
        st["group_grade"], st["check_code"] = st["group_grade"].astype(str), st["check_code"].astype(str)
        put(st.sort_values(["check_code", "group_grade"], kind="stable").reset_index(drop=True), "stats_total", 2000)
    if len(assoc):
        gcat, ccat = assoc["group_grade"].cat, assoc["check_code"].cat
        weeks = sorted({w for w in week_of_ord.values() if w})
        wi = {w: i for i, w in enumerate(weeks)}
        lut = np.full(int(assoc["ord"].max()) + 1, -1, np.int64)
        for o, w in week_of_ord.items():
            if w and 0 <= o < len(lut):
                lut[o] = wi[w]
        g, c, w = gcat.codes.to_numpy(np.int64), ccat.codes.to_numpy(np.int64), lut[assoc["ord"].to_numpy(np.int64)]
        eff, se = assoc["effect_size"].to_numpy(np.float64), assoc["se"].to_numpy(np.float64)
        ok = (g >= 0) & (c >= 0) & (w >= 0) & np.isfinite(eff) & np.isfinite(se)
        nG, nW = len(gcat.categories), max(len(weeks), 1)
        code = ((c * nG + g) * nW + w)[ok]
        size = len(ccat.categories) * nG * nW
        wt = 1.0 / np.clip(se[ok], 1e-4, None) ** 2
        sw = np.bincount(code, wt, minlength=size)
        swt = np.bincount(code, wt * eff[ok], minlength=size)
        nn = np.bincount(code, assoc["n"].to_numpy(np.float64)[ok], minlength=size)
        nu = np.bincount(code, minlength=size)
        hit = np.flatnonzero(nu > 0)                          # ascending: item, grade, week
        tr = pd.DataFrame({"check_code": np.asarray(ccat.categories, dtype=object)[hit // (nG * nW)],
                           "group_grade": np.asarray(gcat.categories, dtype=object)[(hit // nW) % nG],
                           "week": np.asarray(weeks, dtype=object)[hit % nW] if weeks else "",
                           "effect": (swt[hit] / sw[hit]).astype(np.float32), "se": (1 / np.sqrt(sw[hit])).astype(np.float32),
                           "n": nn[hit].astype(np.int64), "n_units": nu[hit].astype(np.int32)})
        # the catalog order of the items is not their name order: sort so that a name maps to one stretch of rows
        put(tr.sort_values(["check_code", "group_grade", "week"], kind="stable").reset_index(drop=True), "trend_weekly", 20000)
    return written


def meta_for_units(job: Job, store: FileStateStore, ids: list[str], order: dict, profile: dict,
                   groups: pd.DataFrame | None = None, lookup: dict | None = None) -> pd.DataFrame:
    """S3 on the given trays (all of them, or a discovery / validation subset in S8).

    ``lookup`` = {"out_dir", "week_of_ord"}: also write the per-pair lookup tables (``write_lookup_tables``)."""
    if groups is None:
        groups = load_table(store, ids, "groups")
    grades = sorted(set(groups["group_grade"].astype(str))) if len(groups) else []
    checks = job.checks()
    cats = {"group_grade": pd.CategoricalDtype(grades),
            "check_code": pd.CategoricalDtype(list(dict.fromkeys(c.check_code for c in checks))),
            "stage_code": pd.CategoricalDtype(sorted({c.stage_code for c in checks}))}

    def compact(df: pd.DataFrame) -> pd.DataFrame:
        for k, t in cats.items():
            if k in df.columns:
                df[k] = df[k].astype(str).astype(t)
        return df

    parts = []
    for u in ids:  # one tray at a time: integer time order, categorical keys, float32 values
        f = load_table(store, [u], "unit_assoc", columns=ASSOC_COLS)
        if not len(f):
            continue
        f = compact(f.drop(columns=["tray_id"]))
        f.insert(0, "ord", np.int32(order.get(u, 0)))
        f[FLOATS] = f[FLOATS].astype(np.float32)
        f["n"] = f["n"].astype(np.int32)
        parts.append(f)
    assoc = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=["ord"] + ASSOC_COLS[1:])
    del parts
    stats = compact(sum_stats_streaming(store, ids, keys=["stage_code", "group_grade", "check_code"]))
    acc = collect_screen(store, ids, grades, list(cats["check_code"].categories))
    if lookup:
        try:
            lookup["written"] = write_lookup_tables(lookup["out_dir"], stats, assoc, lookup["week_of_ord"])
        except Exception as exc:  # noqa: BLE001 - the screens fall back to reading the tray files
            lookup["error"] = f"{type(exc).__name__}: {exc}"
    m = compute_meta(job, assoc, stats, profile, len(ids), acc)
    attrs = dict(m.attrs)
    m = apply_grid(job, m, collect_grid(store, ids))
    m.attrs.update(attrs)
    return m


def run_aggregate(job: Job, out_dir: Path | None = None, log=None) -> dict:
    """S3-S6 over every committed tray. Returns a summary dict."""
    from ..export.evidence_cache import build_evidence_cache
    from .stages import S2

    t0 = time.time()
    store = FileStateStore(job.state_dir)
    resolved = store.read_global("s0_resolved", {}) or {}
    profile = store.read_global("s1_profile", {}) or {}
    units = resolved.get("units", [])
    done = set(store.list_done(S2))
    if not done:
        raise RuntimeError("no committed S2 units: run the pipeline first")
    merged = compact_weeks(store, units, done)
    order = {u["unit_id"]: i for i, u in enumerate(units)}
    ids = [u["unit_id"] for u in units if u["unit_id"] in done] or sorted(done)
    week = {u["unit_id"]: week_of(u.get("unit_time")) for u in units}

    groups = load_table(store, ids, "groups")
    ff = load_table(store, ids, "first_fail")
    out_dir = Path(out_dir) if out_dir else job.out_dir / "results"
    out_dir.mkdir(parents=True, exist_ok=True)
    lookup = {"out_dir": out_dir, "week_of_ord": {order[u]: week.get(u) for u in ids if u in order}}
    m = meta_for_units(job, store, ids, order, profile, groups, lookup)
    for k in ("group_grade", "check_code", "stage_code"):
        m[k] = m[k].astype(str)
    extra = [c for c in ["margin_n", "margin_lift", "margin_tail_sigma", "margin_good_share"] + SCREEN_COLS + GRID_COLS
             if c in m.columns]
    meta = m[SCHEMAS["meta_assoc"] + extra].sort_values("score", ascending=False)
    cases = case_table(m)
    imp = importance(m, groups, job.policy.good_grade(), cases)
    tcfg = job.config["analysis"].get("trend", {})
    ffs = first_fail_share(ff, week, int(tcfg.get("min_week_fails", 5)), int(tcfg.get("min_weeks", 4)))

    out_dir = Path(out_dir) if out_dir else job.out_dir / "results"
    out_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for name, df in (("meta_assoc", meta), ("case_table", cases), ("importance", imp), ("first_fail_share", ffs)):
        missing = check_schema(name, df)
        if missing:
            raise AssertionError(f"{name} missing columns {missing}")
        tmp = out_dir / f".{name}.parquet.tmp"
        df.to_parquet(tmp, index=False)
        safe_replace(tmp, out_dir / f"{name}.parquet")
        written.append(name)
    build_evidence_cache(job, m, cases, out_dir)
    info = {"generated": time.time(), "seconds": round(time.time() - t0, 2), "units": len(ids),
            "pairs": int(len(m)), "paths": m["path"].value_counts().to_dict(),
            "scored": int((m["score"] > 0).sum()), "weeks_merged": merged,
            "stability_blocks": int(m.attrs.get("stability_blocks", 0)), "tables": written,
            "method": METHOD_NOTE, "screen": m.attrs.get("screen"), "grid": m.attrs.get("grid"),
            "cases": {str(k): int(v) for k, v in cases["case_type"].value_counts().items()},
            "lookup": {"tables": lookup.get("written", []), "error": lookup.get("error")}}
    from .basis import stamp
    info["basis"] = {"S3": stamp(job, "S3", units=len(ids))}   # S7/S8 add theirs when they run
    atomic_write_json(out_dir / "results_info.json", info)
    store.log("stage_done", stage=S3, seconds=info["seconds"], pairs=info["pairs"], scored=info["scored"])
    if log:
        log(info)
    return info
