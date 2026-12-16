"""Fixture result tables for UI-first development (spec 17, M1).

Fixtures follow the section-6 schemas exactly so that the UI can be built once
and later pointed at real results without change. When S2 results exist they
are aggregated with a deliberately simple method (fixed-effect pooling and
normal shrinkage) so that fixtures look plausible; this is NOT the M2 method.
Trade-off grids for the sweet-spot screen are designed scenarios (feasible,
infeasible, 2-D) so every UI state can be exercised.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats as sps

from ..config import Job, load_job
from ..methods.sweetspot import search
from ..pipeline.stages import S2, load_unit_tables
from ..schemas import SCHEMAS, check_schema
from ..state.store import FileStateStore, atomic_write_json

FIXTURE_NOTE = "fixture: simple pooling for UI development, replaced by M2/M3 computations"


def _random_assoc(job: Job, rng: np.random.Generator) -> pd.DataFrame:
    checks = [c for c in job.checks() if not c.is_composite]
    grades = sorted({c.grade_code for c in checks if c.is_gate})
    rows = []
    for u in range(12):
        for g in grades:
            for c in checks:
                base = 0.5 if (c.is_gate and c.grade_code == g) else rng.normal(0, 0.04)
                n = int(rng.integers(5, 60))
                se = 1 / np.sqrt(n)
                rows.append({"tray_id": f"tray_{u:04d}", "stage_code": c.stage_code, "group_grade": g,
                             "check_code": c.check_code, "r": base / 3, "n": n, "n_good": 1500, "n_eff": n * 0.8,
                             "mean_diff": base, "auc": (base + 1) / 2, "effect_size": base + rng.normal(0, se),
                             "se": se, "egg_sign_consistency": 0.7, "coverage": 0.98, "extra_json": ""})
    return pd.DataFrame(rows)


def _meta(assoc: pd.DataFrame, job: Job, unit_order: dict[str, int]) -> pd.DataFrame:
    cfg = job.config["analysis"]
    rare = cfg["rare_grade"]
    score_cfg = cfg["score"]
    a = assoc.copy()
    a["se"] = a["se"].clip(lower=1e-4)
    a["w"] = 1 / a["se"] ** 2
    a["wt"] = a["w"] * a["effect_size"]
    a["ord"] = a["tray_id"].map(unit_order).fillna(0)
    blocks = max(int(score_cfg["stability_blocks"]), 1)
    n_units = max(len(unit_order), 1)
    a["block"] = (a["ord"] * blocks // n_units).astype(int)
    keys = ["group_grade", "stage_code", "check_code"]
    g = a.groupby(keys)
    m = g.agg(sw=("w", "sum"), swt=("wt", "sum"), k=("tray_id", "nunique"), n_total=("n", "sum"),
              n_eff_total=("n_eff", "sum"), r_meta=("r", "mean"), coverage=("coverage", "mean"),
              n_big=("n", lambda s: int((s >= rare["min_n_unit"]).sum()))).reset_index()
    m["theta"] = m["swt"] / m["sw"]
    a = a.merge(m[keys + ["theta"]], on=keys)
    a["q"] = a["w"] * (a["effect_size"] - a["theta"]) ** 2
    a["sig"] = (a["effect_size"] / a["se"]).abs() > 1.96
    a["same"] = np.sign(a["effect_size"]) == np.sign(a["theta"])
    g2 = a.groupby(keys)
    extra = g2.agg(Q=("q", "sum"), sign_consistency=("same", "mean"), sig_unit_ratio=("sig", "mean"),
                   sw2=("w", lambda s: float((s ** 2).sum()))).reset_index()
    m = m.merge(extra, on=keys)
    df_ = (m["k"] - 1).clip(lower=0)
    c = m["sw"] - m["sw2"] / m["sw"]
    m["tau2"] = np.where(c > 0, ((m["Q"] - df_) / c).clip(lower=0), 0.0)
    m["i2"] = np.where(m["Q"] > 0, ((m["Q"] - df_) / m["Q"]).clip(lower=0), 0.0)
    m["se_theta"] = np.sqrt(1 / m["sw"] + m["tau2"] / m["k"].clip(lower=1))
    m["ci_lo"] = m["theta"] - 1.96 * m["se_theta"]
    m["ci_hi"] = m["theta"] + 1.96 * m["se_theta"]
    m["heterogeneity"] = m["Q"]
    m["path"] = np.where(m["n_big"] >= rare["min_units_meta"], "meta",
                         np.where(m["n_total"] >= rare["min_n_total"], "pooled", "insufficient"))
    # drift: slope of unit effects over unit order
    slopes = a.groupby(keys).apply(
        lambda d: float(np.polyfit(d["ord"], d["effect_size"], 1)[0]) if d["ord"].nunique() > 2 else 0.0,
        include_groups=False).rename("drift_slope").reset_index()
    m = m.merge(slopes, on=keys)
    # normal shrinkage (placeholder for adaptive shrinkage in M2)
    tau0 = max(float(np.var(m["theta"]) - np.mean(m["se_theta"] ** 2)), 1e-4)
    shrink = tau0 / (tau0 + m["se_theta"] ** 2)
    m["theta_shrunk"] = m["theta"] * shrink
    post_sd = np.sqrt(tau0 * m["se_theta"] ** 2 / (tau0 + m["se_theta"] ** 2))
    m["lfsr"] = sps.norm.cdf(-np.abs(m["theta_shrunk"]) / post_sd)
    # stability over time blocks
    b = a.groupby(keys + ["block"]).agg(sw=("w", "sum"), swt=("wt", "sum")).reset_index()
    b["tb"] = b["swt"] / b["sw"]
    b["zb"] = b["tb"] * np.sqrt(b["sw"])
    b = b.merge(m[keys + ["theta"]], on=keys)
    b["ok"] = (np.sign(b["tb"]) == np.sign(b["theta"])) & (b["zb"].abs() > 1.64)
    pi = b.groupby(keys)["ok"].mean().rename("pi_stability").reset_index()
    m = m.merge(pi, on=keys)
    eligible = (m["lfsr"] < score_cfg["lfsr_max"]) & (m["pi_stability"] >= score_cfg["pi_min"])
    m["score"] = np.where(eligible, m["theta_shrunk"].abs() * m["pi_stability"], 0.0)
    m["n_units_present"] = m["k"]
    return m


def _catalog_flags(m: pd.DataFrame, job: Job) -> pd.DataFrame:
    by = {c.check_code: c for c in job.checks()}
    m["known_grades"] = m["check_code"].map(lambda c: by[c].grade_code if by[c].is_gate else None)
    m["known_here"] = m["known_grades"] == m["group_grade"]
    m["known_elsewhere"] = m["known_grades"].notna() & ~m["known_here"]
    return m


def _margin(m: pd.DataFrame, job: Job, stats: pd.DataFrame | None, profile: dict | None) -> pd.DataFrame:
    by = {c.check_code: c for c in job.checks()}
    good = job.policy.good_grade()
    sigma = (profile or {}).get("sigma_good", {})
    if stats is None or stats.empty:
        m["margin_sigma"] = np.nan
        m["score_C"] = 0.0
        m["data_margin_edge"] = np.nan
        return m
    s = stats.groupby(["group_grade", "check_code"]).agg(
        n=("n", "sum"), sm=("sum", "sum"), ml=("n_margin_low", "sum"), mh=("n_margin_high", "sum")).reset_index()
    s["rate"] = (s["ml"] + s["mh"] + 0.5) / (s["n"] + 1)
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
    lift = s.merge(gs[["rate"]].rename(columns={"rate": "rate_good"}), left_on="check_code", right_index=True)
    lift["log_lift"] = np.log(lift["rate"] / lift["rate_good"])
    m = m.merge(lift[["group_grade", "check_code", "log_lift"]], on=["group_grade", "check_code"], how="left")
    m["score_C"] = np.where((m["log_lift"] > 0) & (m["pi_stability"] >= job.config["analysis"]["score"]["pi_min"]),
                            m["log_lift"].fillna(0) * m["pi_stability"], 0.0)
    m["data_margin_edge"] = np.nan
    return m.drop(columns=["log_lift"])


SCREEN_COLS = ["screen", "screen_basis", "score_raw", "core_theta", "tail_share", "ext_share", "valley_ratio",
               "retention", "moran", "halo", "ext_adjacent", "mode_mass", "screen_trays"]


def _screen_demo(m: pd.DataFrame, seed: int) -> pd.DataFrame:
    """Sample screening columns so the screens show the feature before real results exist: about
    one in seven significant non-gate pairs is set aside, with values that fit its reason."""
    r = np.random.default_rng(seed + 4242)   # own stream: the other sample tables stay as they were
    m = m.reset_index(drop=True)
    n = len(m)
    th = m["theta_shrunk"].to_numpy(float)
    m["score_raw"] = m["score"].astype(float)
    m["screen"], m["screen_basis"], m["screen_trays"] = "", "raw", 24
    m["core_theta"] = th * r.uniform(0.85, 1.0, n)
    m["tail_share"] = r.uniform(0.0, 0.12, n)
    m["ext_share"] = r.uniform(0.0, 0.01, n)
    m["valley_ratio"] = np.nan
    m["retention"] = r.uniform(0.75, 1.35, n)
    m["moran"] = r.uniform(0.08, 0.6, n)
    m["halo"], m["ext_adjacent"] = np.nan, np.nan
    m["mode_mass"] = r.uniform(0.08, 0.3, n)
    cand = np.flatnonzero((m["score"].to_numpy() > 0) & ~m["known_here"].to_numpy(bool))
    pick = cand[r.random(len(cand)) < 0.15]
    why = r.choice(["discrete", "tail", "step", "scatter", "small"], size=len(pick), p=[0.25, 0.25, 0.1, 0.25, 0.15])
    for i, w in zip(pick, why):
        m.loc[i, "screen"] = w
        if w == "discrete":
            m.loc[i, ["mode_mass", "tail_share", "core_theta", "valley_ratio"]] = [r.uniform(0.96, 0.999), 1.0, 0.0, 0.0]
        elif w in ("tail", "step"):
            m.loc[i, ["tail_share", "core_theta", "valley_ratio", "ext_share"]] = [
                r.uniform(0.8, 1.0), th[i] * r.uniform(0, 0.05), r.uniform(0.0, 0.1), r.uniform(0.3, 0.9)]
            m.loc[i, ["halo", "ext_adjacent"]] = [r.uniform(0.0, 0.3), r.uniform(0.7, 1.0) if w == "step" else r.uniform(0, 0.2)]
        elif w == "scatter":
            m.loc[i, ["retention", "moran"]] = [r.uniform(0.0, 0.3), r.uniform(0.0, 0.04)]
        else:
            m.loc[i, "core_theta"] = np.sign(th[i]) * r.uniform(0.01, 0.045)
    out = (m["screen"] != "") & ~m["known_here"].astype(bool)
    m.loc[out, ["score", "score_C"]] = 0.0
    return m


def _case_table(m: pd.DataFrame) -> pd.DataFrame:
    strong = m[m["score"] > 0].copy()
    strong["case_type"] = np.where(strong["known_here"], "case1",
                                   np.where(strong["known_elsewhere"], "case2", "case3"))
    weak = m[(m["known_here"]) & (m["score"] == 0)].copy()
    weak["case_type"] = "case1_weak"
    parts = [strong, weak]
    if "screen" in m.columns:
        out = m[(m["score"] == 0) & (m["score_raw"] > 0) & (m["screen"] != "") & ~m["known_here"]].copy()
        out["case_type"] = "screened"
        parts.append(out)
    t = pd.concat(parts, ignore_index=True)
    sig_dirs = strong.groupby("check_code")["theta_shrunk"].agg(lambda s: (s > 0).any() and (s < 0).any())
    t["two_sided_dir"] = np.where(t["theta_shrunk"] > 0, "high", np.where(t["theta_shrunk"] < 0, "low", "none"))
    t["opposite_across_grades"] = t["check_code"].map(sig_dirs).fillna(False).astype(bool)
    t["evidence_json"] = [json.dumps({"theta": round(float(a), 4), "lfsr": float(b), "pi": float(c), "n": int(d)})
                          for a, b, c, d in zip(t["theta_shrunk"], t["lfsr"], t["pi_stability"], t["n_total"])]
    return t[SCHEMAS["case_table"] + ["score", "score_C"] + [c for c in ("screen", "score_raw") if c in t.columns]]


def _importance(m: pd.DataFrame, groups: pd.DataFrame | None, good: str, cases: pd.DataFrame) -> pd.DataFrame:
    if groups is not None and not groups.empty:
        tot = groups.groupby("group_grade")["n_elements"].sum()
        tot = tot[tot.index != good]
        w = (tot / tot.sum()).to_dict()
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
    imp["redundancy_cluster_id"] = None
    return imp.sort_values(["importance_volume", "importance_critical"], ascending=False)


def _first_fail_share(ff: pd.DataFrame | None, job: Job) -> pd.DataFrame:
    if ff is None or ff.empty:
        rows = []
        for c in job.checks():
            if c.is_gate:
                rows.append({"group_grade": c.grade_code, "gate_check_code": c.check_code, "n_first_fail": 10})
        ff = pd.DataFrame(rows)
    s = ff.groupby(["group_grade", "gate_check_code"])["n_first_fail"].sum().reset_index()
    s["share"] = s["n_first_fail"] / s.groupby("group_grade")["n_first_fail"].transform("sum")
    s["trend_slope"] = 0.0
    return s.sort_values(["group_grade", "share"], ascending=[True, False])


def _targets(job: Job) -> list[dict]:
    t = list(job.config.get("targets") or [])
    if len(t) < 2:
        t = t + [{"group_grade": "g0010", "type": "ratio", "value": 0.01},
                 {"group_grade": "g0020", "type": "count", "value": 20}][len(t):]
    return [{"group_grade": x["group_grade"], "type": x["type"], "value": float(x["value"])} for x in t[:2]]


PER_EGG = 400.0  # fixture only: elements per egg used to express a ratio as a per-egg count
N_GRADES = 150  # fixture only: grades on the trade-off grid (real runs: 100-200)


def _tradeoff(cases: pd.DataFrame, targets: list[dict], m: pd.DataFrame, good: str | None = None) -> tuple[pd.DataFrame, dict]:
    """Designed trade-off grids. Every grade carries both metrics (ratio and per-egg count)."""
    ta, tb = targets
    others = [g for g in sorted(m["group_grade"].unique()) if g not in (ta["group_grade"], tb["group_grade"])][:3]
    cand = cases[(cases["group_grade"] == ta["group_grade"]) & cases["case_type"].isin(["case3", "case1"])]
    cand = cand.sort_values("score", ascending=False)["check_code"].tolist()
    pool = cand + [c for c in m.sort_values("score", ascending=False)["check_code"].unique() if c not in cand]
    c1 = pool[0]
    c2 = pool[1] if len(pool) > 1 else pool[0]
    rows, scen = [], {}
    # real runs carry 100-200 grades: pad the grid with quiet grades so the UI is exercised at scale
    rng = np.random.default_rng(7)
    taken = set(m["group_grade"].unique()) | {ta["group_grade"], tb["group_grade"]} | ({good} if good else set())
    extra = [f"g{k:04d}" for k in range(1, 400) if f"g{k:04d}" not in taken][:N_GRADES - len(taken)]
    ebase = np.exp(rng.normal(np.log(0.004), 0.8, len(extra)))
    egrow = {"S1_feasible": -rng.uniform(0, 0.08, len(extra)) * (rng.random(len(extra)) > 0.3),
             "S2_conflict": rng.uniform(-0.05, 0.04, len(extra)) * (rng.random(len(extra)) > 0.3)}

    BASE_DEFECT: dict = {}

    def sig(x, x0, w):
        return 1 / (1 + np.exp(-(x - x0) / w))

    def as_ratio(t, v):  # target value expressed as a ratio
        return v if t["type"] == "ratio" else v / PER_EGG

    def add(sid, check1, t1, check2, t2, ratios: dict, loss: float):
        BASE_DEFECT.setdefault(sid, sum(ratios.values()))
        if good:  # the good grade is whatever the defect grades leave over (defect total scaled to ~12 %)
            ratios = dict(ratios)
            ratios[good] = 1 - 0.12 * sum(ratios.values()) / max(BASE_DEFECT[sid], 1e-9)
        for grade, r in ratios.items():
            for metric, v in (("ratio", r), ("count", r * PER_EGG)):
                rows.append({"scenario_id": sid, "check_1": check1, "t1": float(t1), "check_2": check2,
                             "t2": float(t2) if t2 is not None else np.nan, "grade_code": grade, "metric": metric,
                             "value": float(v)})
        rows.append({"scenario_id": sid, "check_1": check1, "t1": float(t1), "check_2": check2,
                     "t2": float(t2) if t2 is not None else np.nan, "grade_code": "good_loss", "metric": "ratio",
                     "value": float(loss)})

    ra, rb = as_ratio(ta, ta["value"]), as_ratio(tb, tb["value"])
    ts = np.linspace(0, 1, 41)  # normalised threshold position (0 = current limit)
    for sid, b_scale, b_growth, o_growth, title in (
            ("S1_feasible", 0.6, 0.9, (-0.15, 0.0, -0.05), "single check, feasible band"),
            ("S2_conflict", 0.9, 0.9, (0.35, 0.0, 0.1), "single check, conflicting targets")):
        check = c1 if sid == "S1_feasible" else c2
        for t in ts:
            s_ = sig(t, 0.5, 0.12)
            ratios = {ta["group_grade"]: ra * 1.4 * (1 - 0.7 * s_), tb["group_grade"]: rb * b_scale * (1 + b_growth * s_)}
            for g, gr in zip(others, o_growth):
                ratios[g] = 0.004 * (1 + gr * s_)
            for g, b, gr in zip(extra, ebase, egrow[sid]):
                ratios[g] = b * (1 + gr * s_)
            add(sid, check, t, None, None, ratios, 0.002 + 0.02 * s_)
        scen[sid] = {"title": title, "checks": [check], "dims": 1}
    t2s = np.linspace(0, 1, 21)
    for t in t2s:
        for u in t2s:
            s1, s2 = sig(t, 0.5, 0.15), sig(u, 0.5, 0.15)
            ratios = {ta["group_grade"]: ra * 1.5 * (1 - 0.45 * s1 - 0.35 * s2),
                      tb["group_grade"]: rb * 0.65 * (1 + 0.6 * s1 + 0.25 * s2)}
            for g in others[:2]:
                ratios[g] = 0.004 * (1 - 0.1 * s1)
            for g, b in zip(extra[:40], ebase[:40]):
                ratios[g] = b * (1 - 0.05 * s1 * (int(g[1:]) % 3) / 2)
            add("S3_two_checks", c1, t, c2, u, ratios, 0.002 + 0.012 * s1 + 0.01 * s2)
    scen["S3_two_checks"] = {"title": "two checks, 2-D region", "checks": [c1, c2], "dims": 2}
    return pd.DataFrame(rows), scen


def _proposals(cases: pd.DataFrame, m: pd.DataFrame, job: Job, profile: dict | None,
               stats: pd.DataFrame | None, targets: list[dict]) -> pd.DataFrame:
    by = {c.check_code: c for c in job.checks()}
    sigma = (profile or {}).get("sigma_good", {})
    good = job.policy.good_grade()
    means = {}
    if stats is not None and not stats.empty:
        gs = stats[stats["group_grade"] == good].groupby("check_code")[["sum", "n"]].sum()
        means = (gs["sum"] / gs["n"]).to_dict()
    tmap = {t["group_grade"]: f"{t['type']}<={t['value']}" for t in targets}
    rows = []
    for grade in list(tmap) + [g for g in cases["group_grade"].unique() if g not in tmap][:3]:
        sub = cases[(cases["group_grade"] == grade) & cases["case_type"].isin(["case3", "case1"])]
        for r in sub.sort_values("score", ascending=False).head(3).itertuples():
            c = by[r.check_code]
            sd = sigma.get(r.check_code) or 1.0
            mu = means.get(r.check_code, 0.0)
            theta = float(json.loads(r.evidence_json)["theta"])
            auc = (abs(theta) + 1) / 2
            low = theta < 0
            rows.append({
                "group_grade": grade, "stage_code": r.stage_code, "check_code": r.check_code,
                "direction": "above" if low else "below", "cur_lower": c.lower, "cur_upper": c.upper,
                "prop_lower": mu - 1.5 * sd if low else c.lower, "prop_upper": None if low else mu + 1.5 * sd,
                "auc": auc, "recall": max(0.05, auc - 0.35), "false_alarm": 0.002 + (1 - auc) * 0.02,
                "ci_lo": max(0.0, auc - 0.05), "ci_hi": min(1.0, auc + 0.05), "target": tmap.get(grade, ""),
                "operating_point": "max_recall_under_target", "decision": "review",
            })
    return pd.DataFrame(rows, columns=SCHEMAS["criteria_proposal"])


def _validation(props: pd.DataFrame, rng: np.random.Generator) -> pd.DataFrame:
    rows = []
    for r in props.itertuples():
        for k in range(10):
            rows.append({"group_grade": r.group_grade, "stage_code": r.stage_code, "check_code": r.check_code,
                         "split_group": k + 1, "recall": float(np.clip(r.recall + rng.normal(0, 0.03), 0, 1)),
                         "false_alarm": float(abs(r.false_alarm + rng.normal(0, 0.001))),
                         "stability": float(np.clip(0.85 + rng.normal(0, 0.05), 0, 1)), "decision": "pass"})
    return pd.DataFrame(rows, columns=SCHEMAS["validation"])


def generate_fixtures(config_path: str | Path | None = None, out: str | Path | None = None,
                      job: Job | None = None) -> list[Path]:
    job = job or load_job(config_path)
    rng = np.random.default_rng(int(job.config["work"].get("seed", 1)))
    store = FileStateStore(job.state_dir)
    ids = store.list_done(S2)
    profile = store.read_global("s1_profile")
    resolved = store.read_global("s0_resolved", {}) or {}
    order = {u["unit_id"]: i for i, u in enumerate(resolved.get("units", []))}
    if ids:
        assoc = load_unit_tables(store, ids, "unit_assoc")
        stats = load_unit_tables(store, ids, "unit_stats")
        ff = load_unit_tables(store, ids, "first_fail")
        groups = load_unit_tables(store, ids, "groups")
        basis = "s2_results"
    else:
        assoc = _random_assoc(job, rng)
        order = {u: i for i, u in enumerate(sorted(assoc["tray_id"].unique()))}
        stats = ff = groups = None
        basis = "random"
    if not order:
        order = {u: i for i, u in enumerate(sorted(assoc["tray_id"].unique()))}

    m = _meta(assoc, job, order)
    m = _catalog_flags(m, job)
    m = _margin(m, job, stats, profile)
    m = _screen_demo(m, int(job.config["work"].get("seed", 1)))
    meta = m[SCHEMAS["meta_assoc"] + SCREEN_COLS].sort_values("score", ascending=False)
    cases = _case_table(m)
    importance = _importance(m, groups, job.policy.good_grade(), cases)
    ffs = _first_fail_share(ff, job)
    targets = _targets(job)
    tradeoff, scenarios = _tradeoff(cases, targets, m, job.policy.good_grade())
    sweet_rows, impacts = [], []
    for sid, info in scenarios.items():
        res = search(tradeoff, sid, targets, hold={"tolerance": 0.0}, good_grade=job.policy.good_grade())
        sweet_rows.append(res.to_row(targets, info["checks"]))
        impacts.append(res.impact)
    sweet = pd.DataFrame(sweet_rows)
    impact = pd.concat(impacts, ignore_index=True)
    props = _proposals(cases, m, job, profile, stats, targets)
    valid = _validation(props, rng)

    out_dir = Path(out) if out else job.out_dir / "fixtures"
    out_dir.mkdir(parents=True, exist_ok=True)
    tables = {"meta_assoc": meta, "case_table": cases, "criteria_proposal": props, "validation": valid,
              "first_fail_share": ffs, "grade_impact": impact, "sweet_spot": sweet, "importance": importance,
              "tradeoff": tradeoff}
    written = []
    for name, df in tables.items():
        missing = check_schema(name, df)
        if missing:
            raise AssertionError(f"fixture {name} missing columns {missing}")
        p = out_dir / f"{name}.parquet"
        df.to_parquet(p, index=False)
        written.append(p)
    from ..export.evidence_cache import build_evidence_cache

    written += build_evidence_cache(job, m.assign(score=m["score"]), cases, out_dir)
    atomic_write_json(out_dir / "fixture_info.json", {
        "generated": time.time(), "basis": basis, "note": FIXTURE_NOTE, "targets": targets,
        "scenarios": scenarios, "units": len(order), "tables": list(tables)})
    written.append(out_dir / "fixture_info.json")
    return written
