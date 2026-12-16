"""Signal screening in S3: which (grade x check) effects are not what the analysis is after.

What counts is continuity of the VALUES: a marginal signal is one whose values join the body of
the distribution and approach the limit, wherever the elements sit on the map. Continuity of
POSITION (the elements forming one region) makes a signal clearer; its absence is no reason to
drop it. A pair is screened out (score set to 0, the original kept as ``score_raw``) for one
reason:

``discrete``  the check is 0/1-like: nearly all values fall on one value
``tail``      the effect comes from elements at extreme values with nothing in between
              (no bridge of intermediate values): abrupt outliers, cut off from the distribution
``step``      the same, with the extreme elements touching each other on the map and no
              transition band around them (a blob with a sharp edge)
``small``     the effect is not larger than ``min_effect`` (interval null instead of zero)

An effect driven by extreme values is kept when the values are connected: enough elements at
intermediate values (``valley_min``). Neighbours of the extreme elements leaning the same way on
the map (``halo``) are reported as supporting evidence, not required.

Position is reported, never used to screen: ``position`` is ``region`` when the effect survives
replacing every element by the median of its map neighbours (``retention_min``), ``random`` when
it does not (elements scattered over the map), empty without map data.

Two sources of evidence:

* ``raw``  per-tray screening statistics from S2 (``methods.screen``), exact zones in robust
  units of the good group, plus the map statistics when coordinates are present;
* ``hist`` the stored histograms only (trays processed before the screening existed): the
  end bins stand in for the extreme zone. Coarser, so it only screens the unambiguous cases.

``raw`` is used once at least ``min_coverage`` of the trays carry the statistics. The gate
check of the pair's own grade is never screened out (it is annotated only).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from ..methods.meta import hanley_mcneil_se, pooled_auc
from ..state.store import FileStateStore
from .statsio import S2, dense_hist

REASONS = ("discrete", "tail", "step", "small")
DEFAULTS = {
    "enabled": True, "backfill": False, "body_sigma": 4.0, "extreme_sigma": 6.0, "min_good": 30,
    "min_effect": 0.05, "confidence_z": 1.645, "tail_share_max": 0.5, "valley_min": 0.2,
    "mode_mass_max": 0.95, "retention_min": 0.5, "halo_min": 0.5, "adjacent_min": 0.5, "min_coverage": 0.5,
    "map": {"enabled": True, "eggs_per_tray": 10, "neighbors": 8, "min_elements": 50, "min_extremes": 20},
}
PAIR_SUMS = ("k", "cw", "cwy", "cwyy", "n", "ext", "bridge", "ncore", "contrib", "total", "mk", "mw", "mwy", "mwyy",
             "swy", "nmap")
CHECK_SUMS = ("trays", "sigma_zero", "n", "ext", "bridge", "moran_num", "moran_den", "map_trays", "map_ext",
              "map_ext_adj", "halo_sum", "halo_cnt")
OUT_COLS = ["screen", "screen_basis", "score_raw", "core_theta", "tail_share", "ext_share", "valley_ratio",
            "retention", "moran", "halo", "ext_adjacent", "mode_mass", "screen_trays", "position"]


def params(job) -> dict:
    s = {**DEFAULTS, **(job.config.get("analysis", {}).get("screen", {}) or {})}
    s["map"] = {**DEFAULTS["map"], **(s.get("map") or {})}
    return s


def collect(store: FileStateStore, ids: list[str], grades: list[str], checks: list[str]) -> dict | None:
    """Sums of the per-tray screening statistics over ``ids``, one tray file at a time.
    Pair arrays are indexed ``grade * n_checks + check``; None when no tray has the tables."""
    gi = {g: i for i, g in enumerate(grades)}
    ci = {c: i for i, c in enumerate(checks)}
    G, C = len(grades), len(checks)
    if not G or not C:
        return None
    pair = {k: np.zeros(G * C) for k in PAIR_SUMS}
    chk = {k: np.zeros(C) for k in CHECK_SUMS}
    trays = 0
    for u in ids:
        d = store.unit_dir(u, S2)
        ps, pc = d / "unit_screen.parquet", d / "unit_checkshape.parquet"
        if not ps.exists() or not pc.exists():
            continue
        trays += 1
        f = pd.read_parquet(ps)
        if len(f):
            g = f["group_grade"].astype(str).map(gi)
            c = f["check_code"].astype(str).map(ci)
            ok = (g.notna() & c.notna()).to_numpy()
            f = f[ok]
            idx = (g[ok].to_numpy(np.int64) * C + c[ok].to_numpy(np.int64))
            n = f["n"].to_numpy(float)
            eff, ce, cs = (f[x].to_numpy(float) for x in ("effect", "core_effect", "core_se"))
            np.add.at(pair["n"], idx, n)
            np.add.at(pair["ext"], idx, f["n_ext"].to_numpy(float))
            np.add.at(pair["bridge"], idx, f["n_bridge"].to_numpy(float))
            np.add.at(pair["ncore"], idx, f["n_core"].to_numpy(float))
            np.add.at(pair["total"], idx, n * np.nan_to_num(eff))
            share0 = f["n_core_good"].to_numpy(float) / np.maximum(f["n_good"].to_numpy(float), 1)
            np.add.at(pair["contrib"], idx, f["n_core"].to_numpy(float) * share0 * np.nan_to_num(ce))
            okc = np.isfinite(ce) & np.isfinite(cs) & (cs > 0)
            w = 1 / np.clip(cs[okc], 1e-4, None) ** 2
            np.add.at(pair["k"], idx[okc], 1.0)
            np.add.at(pair["cw"], idx[okc], w)
            np.add.at(pair["cwy"], idx[okc], w * ce[okc])
            np.add.at(pair["cwyy"], idx[okc], w * ce[okc] ** 2)
            me, se, ms = (f[x].to_numpy(float) for x in ("map_effect", "smooth_effect", "map_se"))
            okm = np.isfinite(me) & np.isfinite(se) & np.isfinite(ms) & (ms > 0)
            wm = 1 / np.clip(ms[okm], 1e-4, None) ** 2
            np.add.at(pair["mk"], idx[okm], 1.0)
            np.add.at(pair["mw"], idx[okm], wm)
            np.add.at(pair["mwy"], idx[okm], wm * me[okm])
            np.add.at(pair["mwyy"], idx[okm], wm * me[okm] ** 2)
            np.add.at(pair["swy"], idx[okm], wm * se[okm])
            np.add.at(pair["nmap"], idx[okm], f["n_map"].to_numpy(float)[okm])
        h = pd.read_parquet(pc)
        if len(h):
            c = h["check_code"].astype(str).map(ci)
            ok = c.notna().to_numpy()
            h = h[ok]
            j = c[ok].to_numpy(np.int64)
            np.add.at(chk["trays"], j, 1.0)
            np.add.at(chk["sigma_zero"], j, h["sigma_zero"].to_numpy(float))
            np.add.at(chk["n"], j, h["n"].to_numpy(float))
            np.add.at(chk["ext"], j, h["n_ext"].to_numpy(float))
            np.add.at(chk["bridge"], j, h["n_bridge"].to_numpy(float))
            has = np.isfinite(h["moran_den"].to_numpy(float)) & (h["map_n"].to_numpy(float) > 0)
            np.add.at(chk["map_trays"], j[has], 1.0)
            for k_, col in (("moran_num", "moran_num"), ("moran_den", "moran_den"), ("map_ext", "map_ext"),
                            ("map_ext_adj", "map_ext_adj"), ("halo_sum", "halo_sum"), ("halo_cnt", "halo_cnt")):
                np.add.at(chk[k_], j[has], h[col].to_numpy(float)[has])
    if not trays:
        return None
    return {"pair": pair, "check": chk, "grades": grades, "checks": checks, "trays": trays, "units": len(ids)}


def _ratio(a, b):
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(np.asarray(b) != 0, np.asarray(a, float) / np.asarray(b, float), np.nan)


def _hist_metrics(m: pd.DataFrame, st: pd.DataFrame, profile: dict, good: str) -> pd.DataFrame:
    """Per pair from the summed histograms: effect over the interior bins (everything between
    the outermost edges), the share of the effect owed to the end bins, and per check the mass
    of the fullest bin."""
    edges = profile.get("bin_edges", {})
    st = st.assign(group_grade=st["group_grade"].astype(str), check_code=st["check_code"].astype(str),
                   stage_code=st["stage_code"].astype(str)).reset_index(drop=True)
    dense = dense_hist(st).astype(float)
    nb = dense.shape[1]
    last = st["check_code"].map(lambda c: len(edges.get(c) or [])).to_numpy(int)   # index of the top end bin
    last = np.minimum(last, nb - 1)
    key = pd.MultiIndex.from_frame(st[["stage_code", "check_code"]])
    codes, _ = key.factorize()
    tot = np.zeros((codes.max() + 1 if len(codes) else 0, nb))
    np.add.at(tot, codes, dense)
    with np.errstate(divide="ignore", invalid="ignore"):
        mode = np.where(tot.sum(1) > 0, tot.max(1) / tot.sum(1), np.nan)
    st["mode_mass"] = mode[codes]
    good_row = pd.Series(np.arange(len(st)), index=key)[st["group_grade"].to_numpy() == good]
    gpos = good_row.reindex(key).to_numpy()
    has = ~np.isnan(gpos)
    h0 = np.zeros_like(dense)
    h0[has] = dense[gpos[has].astype(int)]
    auc_all, n1, n0 = pooled_auc(dense, h0)
    inner = dense.copy()
    inner0 = h0.copy()
    rows = np.arange(len(st))
    for a in (inner, inner0):
        a[:, 0] = 0
        a[rows, last] = 0
    auc_in, n1i, n0i = pooled_auc(inner, inner0)
    d_all, d_in = 2 * auc_all - 1, 2 * auc_in - 1
    st["h_delta"] = d_all
    st["h_core"] = d_in
    st["h_tail_share"] = 1 - _ratio(_ratio(n1i, n1) * _ratio(n0i, n0) * np.nan_to_num(d_in), d_all)
    st["h_prec"] = _ratio(hanley_mcneil_se(auc_in, np.maximum(n1i, 1), np.maximum(n0i, 1)),
                          hanley_mcneil_se(auc_all, np.maximum(n1, 1), np.maximum(n0, 1)))
    st.loc[(n1i <= 0) | (n0i <= 0), ["h_core", "h_prec"]] = np.nan
    keep = ["stage_code", "group_grade", "check_code", "mode_mass", "h_delta", "h_core", "h_tail_share", "h_prec"]
    return m.drop(columns=["mode_mass"], errors="ignore").merge(
        st[keep], on=["stage_code", "group_grade", "check_code"], how="left")


def apply_screen(m: pd.DataFrame, job, st: pd.DataFrame, profile: dict, acc: dict | None) -> pd.DataFrame:
    """Add the screening columns and zero the score of screened pairs (see the module text)."""
    P = params(job)
    for c in OUT_COLS:
        m[c] = np.nan if c not in ("screen", "screen_basis") else ""
    m["score_raw"] = m["score"].astype(float)
    m["screen_trays"] = 0
    if not P.get("enabled", True) or not len(m):
        return m
    good = job.policy.good_grade()
    for k in ("group_grade", "check_code", "stage_code"):
        m[k] = m[k].astype(str)
    m = _hist_metrics(m, st, profile, good)
    z, d0 = float(P["confidence_z"]), float(P["min_effect"])
    theta = m["theta"].to_numpy(float)
    se_t = m["se_theta"].to_numpy(float)
    n = len(m)

    raw = np.zeros(n, bool)
    core_t = np.full(n, np.nan)
    core_se = np.full(n, np.nan)
    tail = np.full(n, np.nan)
    ext_share = np.full(n, np.nan)
    valley = np.full(n, np.nan)
    ret = np.full(n, np.nan)
    moran = np.full(n, np.nan)
    halo = np.full(n, np.nan)
    adj = np.full(n, np.nan)
    sig0 = np.zeros(n, bool)
    has_map = np.zeros(n, bool)
    ext_map = np.zeros(n)
    strays = np.zeros(n)
    if acc is not None and acc["trays"] / max(acc["units"], 1) >= float(P["min_coverage"]):
        gi = {g: i for i, g in enumerate(acc["grades"])}
        ci = {c: i for i, c in enumerate(acc["checks"])}
        C = len(acc["checks"])
        g = m["group_grade"].map(gi).to_numpy(float)
        c = m["check_code"].map(ci).to_numpy(float)
        ok = np.isfinite(g) & np.isfinite(c)
        idx = (np.nan_to_num(g) * C + np.nan_to_num(c)).astype(np.int64)
        cj = np.nan_to_num(c).astype(np.int64)
        p, q = acc["pair"], acc["check"]
        k = np.where(ok, p["k"][idx], 0)
        raw = ok & (p["n"][idx] > 0)
        enough = raw & (k > 0) & (p["ncore"][idx] >= 30)     # grade elements inside the body, all trays
        strays = np.where(ok, q["trays"][cj], 0)
        with np.errstate(divide="ignore", invalid="ignore"):
            cw = p["cw"][idx]
            core_t = np.where(enough, p["cwy"][idx] / cw, np.nan)
            disp = np.where(k > 1, np.maximum((p["cwyy"][idx] - p["cwy"][idx] ** 2 / cw) / (k - 1), 1.0), 1.0)
            core_se = np.where(enough, np.sqrt(disp / cw), np.nan)
            tot = p["total"][idx]
            tail = np.where(raw & (np.abs(tot) > 0), 1 - p["contrib"][idx] / tot, np.nan)
            ext_share = np.where(raw, p["ext"][idx] / np.maximum(p["n"][idx], 1), np.nan)
            valley = np.where(ok & (q["ext"][cj] > 0), q["bridge"][cj] / q["ext"][cj], np.nan)
            sig0 = ok & (q["trays"][cj] > 0) & (q["sigma_zero"][cj] / np.maximum(q["trays"][cj], 1) >= 0.5)
            mw = p["mw"][idx]
            mk = p["mk"][idx]
            mp_ = P["map"]
            has_map = ok & (mk > 0) & (p["nmap"][idx] >= float(mp_["min_elements"]))
            map_t = np.where(has_map, p["mwy"][idx] / mw, np.nan)
            sm_t = np.where(has_map, p["swy"][idx] / mw, np.nan)
            dm = np.where(mk > 1, np.maximum((p["mwyy"][idx] - p["mwy"][idx] ** 2 / mw) / (mk - 1), 1.0), 1.0)
            map_se = np.where(has_map, np.sqrt(dm / mw), np.nan)
            clear = has_map & (np.abs(map_t) > 2 * map_se)        # the unsmoothed effect itself must be clear
            ret = np.where(clear, sm_t / map_t, np.nan)
            moran = np.where(ok & (q["moran_den"][cj] > 0), q["moran_num"][cj] / q["moran_den"][cj], np.nan)
            ext_map = np.where(ok, q["map_ext"][cj], 0)
            halo = np.where(ok & (q["halo_cnt"][cj] > 0), q["halo_sum"][cj] / q["halo_cnt"][cj], np.nan)
            adj = np.where(ok & (q["map_ext"][cj] > 0), q["map_ext_adj"][cj] / q["map_ext"][cj], np.nan)

    mode = m["mode_mass"].to_numpy(float)
    discrete = (np.nan_to_num(mode) >= float(P["mode_mass_max"])) | sig0
    tsm = float(P["tail_share_max"])
    # raw evidence
    tail_drv = raw & (np.nan_to_num(tail) > tsm)
    valley_ok = np.nan_to_num(valley) >= float(P["valley_min"])
    map_ext_ok = has_map & (ext_map >= float(P["map"]["min_extremes"]))
    supported = valley_ok      # connected in value: elements at intermediate values. The transition band
    #                            on the map (halo) is reported with the pair, not required
    use_core = tail_drv & ~supported
    # histogram evidence (pairs without raw statistics)
    h_core = m["h_core"].to_numpy(float)
    h_tail = m["h_tail_share"].to_numpy(float)
    h_se = se_t * np.nan_to_num(m["h_prec"].to_numpy(float), nan=1.0)
    use_h = ~raw & (np.nan_to_num(h_tail) > tsm)
    eff = np.where(use_core, core_t, np.where(use_h, h_core, theta))
    eff_se = np.where(use_core, core_se, np.where(use_h, h_se, se_t))
    eff = np.where(np.isfinite(eff), eff, 0.0)
    eff_se = np.where(np.isfinite(eff_se), eff_se, np.inf)
    same = np.sign(eff) == np.sign(theta)
    small = ~same | ((np.abs(eff) - z * eff_se) <= d0)
    clustered = map_ext_ok & (np.nan_to_num(adj) >= float(P["adjacent_min"]))
    # where the elements sit: one region or anywhere on the map. Reported, never a reason to screen
    position = np.where(np.isfinite(ret), np.where(ret >= float(P["retention_min"]), "region", "random"), "")

    reason = np.full(n, "", dtype=object)
    reason[small] = "small"
    reason[(use_core | use_h) & small] = "tail"
    reason[use_core & small & clustered] = "step"
    reason[discrete] = "discrete"
    estimable = np.isfinite(theta) & (m["path"].to_numpy() != "insufficient")
    reason[~estimable] = ""

    m["screen"] = reason
    m["screen_basis"] = np.where(raw, "raw", "hist")
    m["core_theta"] = np.where(raw, core_t, h_core)
    m["tail_share"] = np.clip(np.where(raw, tail, h_tail), 0, 1)
    m["ext_share"], m["valley_ratio"], m["retention"] = ext_share, valley, np.clip(ret, -1, 2)
    m["moran"], m["halo"], m["ext_adjacent"] = moran, halo, adj
    m["position"] = position
    m["screen_trays"] = strays.astype(int)
    out = (reason != "") & ~m["known_here"].to_numpy(bool)
    # a pair kept on its core effect is scored by it (never above the original score)
    with np.errstate(divide="ignore", invalid="ignore"):
        scale = np.where(use_core | use_h, np.clip(np.abs(eff) / np.abs(theta), 0, 1), 1.0)
    scale = np.where(np.isfinite(scale), scale, 0.0)
    m["score"] = np.where(out, 0.0, m["score_raw"] * scale)
    if "score_C" in m.columns:
        m["score_C"] = np.where(out, 0.0, m["score_C"])
    m = m.drop(columns=["h_delta", "h_core", "h_tail_share", "h_prec"])
    m.attrs["screen"] = summary(m, acc, P)
    return m


def summary(m: pd.DataFrame, acc: dict | None, P: dict) -> dict:
    """Counts for the run page and results_info: what was screened, and on what evidence."""
    was = m["score_raw"].to_numpy(float) > 0
    out = was & (m["screen"].to_numpy() != "") & ~m["known_here"].to_numpy(bool)
    by = m.loc[out, "screen"].value_counts().to_dict()
    return {"scored_before": int(was.sum()), "screened": int(out.sum()),
            "by_reason": {r: int(by.get(r, 0)) for r in REASONS},
            "trays_with_stats": int(acc["trays"]) if acc else 0, "units": int(acc["units"]) if acc else 0,
            "basis": {k: int(v) for k, v in m.loc[was, "screen_basis"].value_counts().items()},
            "map_pairs": int((was & m["retention"].notna().to_numpy()).sum()),
            "thresholds": {k: P[k] for k in ("min_effect", "tail_share_max", "valley_min", "mode_mass_max",
                                             "retention_min", "halo_min", "body_sigma", "extreme_sigma")}}
