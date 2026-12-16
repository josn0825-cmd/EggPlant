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
from ..state.store import FileStateStore, atomic_write_json
from .statsio import compact_weeks, dense_hist, load_table, sum_stats_streaming, week_of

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
    t = pd.concat([strong, weak], ignore_index=True)
    sig_dirs = strong.groupby("check_code")["theta_shrunk"].agg(lambda s: bool((s > 0).any() and (s < 0).any()))
    t["two_sided_dir"] = np.where(t["theta_shrunk"] > 0, "high", np.where(t["theta_shrunk"] < 0, "low", "none"))
    t["opposite_across_grades"] = t["check_code"].map(sig_dirs).fillna(False).astype(bool)
    t["evidence_json"] = [json.dumps({"theta": round(float(a), 4) if pd.notna(a) else None,
                                      "lfsr": float(b) if pd.notna(b) else None, "pi": float(c), "n": int(d),
                                      "path": p})
                          for a, b, c, d, p in zip(t["theta_shrunk"], t["lfsr"], t["pi_stability"], t["n_total"],
                                                   t["path"])]
    return t[SCHEMAS["case_table"] + ["score", "score_C"]]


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


def first_fail_share(ff: pd.DataFrame, week: dict[str, str]) -> pd.DataFrame:
    if ff is None or ff.empty:
        return pd.DataFrame(columns=SCHEMAS["first_fail_share"])
    ff = ff.assign(group_grade=ff["group_grade"].astype(str), gate_check_code=ff["gate_check_code"].astype(str),
                   n_first_fail=pd.to_numeric(ff["n_first_fail"], errors="coerce").fillna(0).astype(np.int64))
    s = ff.groupby(["group_grade", "gate_check_code"])["n_first_fail"].sum().reset_index()
    s["share"] = s["n_first_fail"] / s.groupby("group_grade")["n_first_fail"].transform("sum")
    f = ff.assign(week=ff["tray_id"].map(week))
    f = f[f["week"].notna()]
    slopes = {}
    if len(f) and f["week"].nunique() > 2:
        wk = f.groupby(["group_grade", "gate_check_code", "week"])["n_first_fail"].sum().reset_index()
        wk["share"] = wk["n_first_fail"] / wk.groupby(["group_grade", "week"])["n_first_fail"].transform("sum")
        order = {w: i for i, w in enumerate(sorted(wk["week"].unique()))}
        wk["t"] = wk["week"].map(order).astype(float)
        wk["share"] = pd.to_numeric(wk["share"], errors="coerce").astype(float)
        for key, d in wk.groupby(["group_grade", "gate_check_code"]):
            d = d[np.isfinite(d["share"])]
            slopes[key] = (float(np.polyfit(d["t"].to_numpy(float), d["share"].to_numpy(float), 1)[0])
                           if d["t"].nunique() > 2 else 0.0)
    s["trend_slope"] = [slopes.get((g, c), 0.0) for g, c in zip(s["group_grade"], s["gate_check_code"])]
    return s.sort_values(["group_grade", "share"], ascending=[True, False])


def _margin(m: pd.DataFrame, job: Job, stats: pd.DataFrame, profile: dict, score_cfg: dict) -> pd.DataFrame:
    """margin_sigma (spec 5.14) and score_C = shrunk log lift of the margin-zone rate x pi."""
    by = {c.check_code: c for c in job.checks()}
    good = job.policy.good_grade()
    sigma = profile.get("sigma_good", {})
    s = stats.groupby(["group_grade", "check_code"], observed=True).agg(
        n=("n", "sum"), sm=("sum", "sum"), ml=("n_margin_low", "sum"), mh=("n_margin_high", "sum")).reset_index()
    s["x"] = s["ml"] + s["mh"]
    gs = s[s["group_grade"] == good].set_index("check_code")
    dist = {}
    for code, row in gs.iterrows():
        c, sd = by.get(code), sigma.get(code)
        if c is None or not sd or not np.isfinite(sd) or row["n"] == 0:
            continue
        mean = row["sm"] / row["n"]
        d = []
        if c.lower is not None and c.direction in ("range", "above"):
            d.append((mean - c.lower) / sd)
        if c.upper is not None and c.direction in ("range", "below"):
            d.append((c.upper - mean) / sd)
        if d:
            dist[code] = float(min(d))
    m["margin_sigma"] = m["check_code"].map(dist)
    lift = s[s["group_grade"] != good].merge(gs[["x", "n"]].rename(columns={"x": "x0", "n": "n0"}),
                                             left_on="check_code", right_index=True)
    lift = lift[lift["check_code"].isin(dist.keys()) & (lift["n"] > 0) & (lift["n0"] > 0)]
    lift["ll"] = np.log((lift["x"] + 0.5) / (lift["n"] + 1)) - np.log((lift["x0"] + 0.5) / (lift["n0"] + 1))
    lift["se"] = np.sqrt((1 / (lift["x"] + 0.5) - 1 / (lift["n"] + 1)).clip(lower=0)
                         + (1 / (lift["x0"] + 0.5) - 1 / (lift["n0"] + 1)).clip(lower=0)).clip(lower=1e-3)
    a = ash(lift["ll"].to_numpy(), lift["se"].to_numpy())
    lift["llc"], lift["lfsr_c"] = a.post_mean, a.lfsr
    m = m.merge(lift[["group_grade", "check_code", "llc", "lfsr_c"]], on=["group_grade", "check_code"], how="left")
    ok = (m["llc"] > 0) & (m["lfsr_c"] < score_cfg["lfsr_max"]) & (m["pi_stability"] >= score_cfg["pi_min"])
    m["score_C"] = np.where(ok, m["llc"].fillna(0) * m["pi_stability"], 0.0)
    m["data_margin_edge"] = np.nan   # optional data-driven edge: reported as missing (not enough support yet)
    return m.drop(columns=["llc", "lfsr_c"])


def compute_meta(job: Job, a: pd.DataFrame, st: pd.DataFrame, profile: dict, n_units: int) -> pd.DataFrame:
    """``a``: unit effects with integer ``ord`` (time order) and categorical keys;
    ``st``: unit_stats summed over all trays (one row per stage x grade x check)."""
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
    for c in SCHEMAS["meta_assoc"]:
        if c not in m.columns:
            m[c] = np.nan
    m.attrs["stability_blocks"] = blocks
    return m


def meta_for_units(job: Job, store: FileStateStore, ids: list[str], order: dict, profile: dict,
                   groups: pd.DataFrame | None = None) -> pd.DataFrame:
    """S3 on the given trays (all of them, or a discovery / validation subset in S8)."""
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
    return compute_meta(job, assoc, stats, profile, len(ids))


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
    m = meta_for_units(job, store, ids, order, profile, groups)
    for k in ("group_grade", "check_code", "stage_code"):
        m[k] = m[k].astype(str)
    meta = m[SCHEMAS["meta_assoc"]].sort_values("score", ascending=False)
    cases = case_table(m)
    imp = importance(m, groups, job.policy.good_grade(), cases)
    ffs = first_fail_share(ff, week)

    out_dir = Path(out_dir) if out_dir else job.out_dir / "results"
    out_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for name, df in (("meta_assoc", meta), ("case_table", cases), ("importance", imp), ("first_fail_share", ffs)):
        missing = check_schema(name, df)
        if missing:
            raise AssertionError(f"{name} missing columns {missing}")
        tmp = out_dir / f".{name}.parquet.tmp"
        df.to_parquet(tmp, index=False)
        os.replace(tmp, out_dir / f"{name}.parquet")
        written.append(name)
    build_evidence_cache(job, m, cases, out_dir)
    info = {"generated": time.time(), "seconds": round(time.time() - t0, 2), "units": len(ids),
            "pairs": int(len(m)), "paths": m["path"].value_counts().to_dict(),
            "scored": int((m["score"] > 0).sum()), "weeks_merged": merged,
            "stability_blocks": int(m.attrs.get("stability_blocks", 0)), "tables": written,
            "method": METHOD_NOTE}
    atomic_write_json(out_dir / "results_info.json", info)
    store.log("stage_done", stage=S3, seconds=info["seconds"], pairs=info["pairs"], scored=info["scored"])
    if log:
        log(info)
    return info
