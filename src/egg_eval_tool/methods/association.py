"""Unit-level sufficient statistics and grade x check association (spec 5.8-5.12, 5.16 step 1).

Everything here works on one unit (tray) at a time and is vectorised per check:
one pass over each check column produces, for every group (good grade and each
grade present), the sufficient statistics, the sparse histogram, egg-level sums,
and the AUC-based effect size versus the good group.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from ..adapters.base import CheckMeta
from ..adapters.policy import first_fail_index
from .screen import CHECK_COLS, SCREEN_COLS, ScreenParams, build_map_index, check_screen
from .gridmates import COLS as GRID_COLS, GridMates

INF_ORDER = np.iinfo(np.int64).max


@dataclass
class UnitContext:
    """Frozen, job-level inputs shared by all units (built by S0/S1)."""

    checks: list[CheckMeta]                 # predictor checks (non-composite), ordered
    gate_checks: list[CheckMeta]            # gate checks, ordered
    good_grade: str
    bin_edges: dict[str, np.ndarray]        # per check, increasing inner edges
    sigma_good: dict[str, float]            # good-group sd per check (margin definition)
    stage_reach: dict[str, dict[str, bool]] # fail_stage -> check_stage -> measured after failure?
    k_sigma: float = 2.0
    bin_edges_version: str = ""
    screen: ScreenParams | None = None      # None: no screening statistics (older callers)
    grid: bool = False                      # grid-mate statistics when the frame carries grid indexes


# --------------------------------------------------------------------------- #
# reach (early_stop) handling
# --------------------------------------------------------------------------- #

def element_fail_info(frame: pd.DataFrame, gate_checks: list[CheckMeta]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return (first fail gate index, fail check_order, fail stage index into gate list)."""
    idx = first_fail_index(frame, gate_checks)
    orders = np.array([c.check_order for c in gate_checks] + [INF_ORDER], dtype=np.int64)
    fail_order = orders[np.where(idx >= 0, idx, len(gate_checks))]
    return idx, fail_order, idx


def reach_mask(check: CheckMeta, fail_order: np.ndarray, fail_stage: np.ndarray,
               stage_reach: dict[str, dict[str, bool]]) -> np.ndarray:
    """True where the check is expected to be measured for the element.

    An element is always considered to have reached checks ordered before its
    first failure. For later checks, the S1 profile says whether the stage of the
    failure keeps measuring the check's stage (full_scan) or stops (early_stop).
    """
    reached = fail_order >= check.check_order
    after = ~reached
    if after.any():
        stop_stages = [s for s, row in stage_reach.items() if not row.get(check.stage_code, True)]
        reached |= after & ~np.isin(fail_stage, stop_stages)
    return reached


# --------------------------------------------------------------------------- #
# effect size helpers
# --------------------------------------------------------------------------- #

def hanley_mcneil_se(auc: np.ndarray, n1: np.ndarray, n0: np.ndarray) -> np.ndarray:
    a = np.clip(auc, 1e-6, 1 - 1e-6)
    q1 = a / (2 - a)
    q2 = 2 * a * a / (1 + a)
    with np.errstate(divide="ignore", invalid="ignore"):
        var = (a * (1 - a) + (n1 - 1) * (q1 - a * a) + (n0 - 1) * (q2 - a * a)) / (n1 * n0)
    return np.sqrt(np.clip(var, 0, None))


def anova_icc(m: np.ndarray, s: np.ndarray, q: np.ndarray) -> float:
    """One-way ANOVA ICC from per-cluster counts, sums and sums of squares."""
    keep = m > 0
    m, s, q = m[keep], s[keep], q[keep]
    k = len(m)
    N = m.sum()
    if k < 2 or N - k < 1:
        return 0.0
    means = s / m
    grand = s.sum() / N
    msb = (m * (means - grand) ** 2).sum() / (k - 1)
    msw = (q - s * s / m).sum() / (N - k)
    m0 = (N - (m * m).sum() / N) / (k - 1)
    denom = msb + (m0 - 1) * msw
    if denom <= 0:
        return 0.0
    return float(np.clip((msb - msw) / denom, 0.0, 0.99))


# --------------------------------------------------------------------------- #
# main unit computation
# --------------------------------------------------------------------------- #

def compute_unit(frame: pd.DataFrame, labels: pd.Series, ctx: UnitContext, unit_id: str) -> dict[str, pd.DataFrame]:
    n = len(frame)
    labels = labels.astype(str).to_numpy()
    groups, gidx = np.unique(labels, return_inverse=True)
    G = len(groups)
    if ctx.good_grade not in groups:
        raise ValueError(f"unit {unit_id}: no element in good grade {ctx.good_grade!r}")
    good_i = int(np.where(groups == ctx.good_grade)[0][0])
    eggs, eidx = np.unique(frame["egg_id"].astype(str).to_numpy(), return_inverse=True)
    E = len(eggs)
    group_total = np.bincount(gidx, minlength=G)

    gate_present = [c for c in ctx.gate_checks if c.check_code in frame.columns]
    ff_idx, fail_order, _ = element_fail_info(frame, gate_present)
    gate_stage = np.array([c.stage_code for c in gate_present] + ["__none__"], dtype=object)
    fail_stage = gate_stage[np.where(ff_idx >= 0, ff_idx, len(gate_present))]

    stats_rows: list[dict] = []
    assoc_rows: list[dict] = []
    screen_rows: list[dict] = []
    check_rows: list[dict] = []
    is_good = gidx == good_i
    sp = ctx.screen
    mp = build_map_index(frame, eidx, E, sp) if sp is not None else None
    gm = GridMates.build(frame, eidx, is_good, gidx, G, good_i) if ctx.grid else None
    grid_rows: list[dict] = []

    for c in ctx.checks:
        if c.check_code not in frame.columns:
            continue
        v = frame[c.check_code].to_numpy(dtype=np.float64, na_value=np.nan)
        reached = reach_mask(c, fail_order, fail_stage, ctx.stage_reach)
        valid = reached & ~np.isnan(v)
        vz = np.where(valid, v, 0.0)

        n_reached = np.bincount(gidx, weights=reached, minlength=G)
        n_valid = np.bincount(gidx, weights=valid, minlength=G)
        s1 = np.bincount(gidx, weights=vz, minlength=G)
        s2 = np.bincount(gidx, weights=vz * vz, minlength=G)
        vmin = np.full(G, np.nan)
        vmax = np.full(G, np.nan)
        if valid.any():
            order = np.lexsort((v[valid], gidx[valid]))
            gv, vv = gidx[valid][order], v[valid][order]
            first = np.r_[0, np.flatnonzero(np.diff(gv)) + 1]
            last = np.r_[first[1:] - 1, len(gv) - 1]
            vmin[gv[first]] = vv[first]
            vmax[gv[last]] = vv[last]

        # spec limits and margin zone (sigma of the good group, spec 5.14)
        sig = ctx.sigma_good.get(c.check_code, np.nan)
        out_low = np.zeros(n, bool)
        out_high = np.zeros(n, bool)
        mar_low = np.zeros(n, bool)
        mar_high = np.zeros(n, bool)
        if c.lower is not None and c.direction in ("range", "above"):
            out_low = valid & (v < c.lower)
            if np.isfinite(sig):
                mar_low = valid & (v >= c.lower) & (v < c.lower + ctx.k_sigma * sig)
        if c.upper is not None and c.direction in ("range", "below"):
            out_high = valid & (v > c.upper)
            if np.isfinite(sig):
                mar_high = valid & (v <= c.upper) & (v > c.upper - ctx.k_sigma * sig)
        cnt = {k: np.bincount(gidx, weights=m, minlength=G) for k, m in
               (("n_out_low", out_low), ("n_out_high", out_high),
                ("n_margin_low", mar_low), ("n_margin_high", mar_high))}

        # sparse fixed-edge histogram (bin 0 = below first edge, last = above last edge)
        edges = ctx.bin_edges.get(c.check_code)
        nb = (len(edges) + 1) if edges is not None else 1
        b = np.searchsorted(edges, v, side="right") if edges is not None else np.zeros(n, int)
        key = gidx * nb + b
        hist = np.bincount(key[valid], minlength=G * nb).reshape(G, nb)

        # egg-level sums per group (for ICC / sign consistency)
        ekey = gidx * E + eidx
        em = np.bincount(ekey, weights=valid, minlength=G * E).reshape(G, E)
        es = np.bincount(ekey, weights=vz, minlength=G * E).reshape(G, E)
        eq = np.bincount(ekey, weights=vz * vz, minlength=G * E).reshape(G, E)

        # AUC vs good group: P(X_g > X_good) + 0.5 P(tie)
        gv_sorted = np.sort(v[valid & is_good])
        n0 = len(gv_sorted)
        u = np.zeros(G)
        other = lt = le = None
        if n0 > 0:
            other = valid & ~is_good
            vo = v[other]
            lt = np.searchsorted(gv_sorted, vo, side="left")
            le = np.searchsorted(gv_sorted, vo, side="right")
            u = np.bincount(gidx[other], weights=lt + 0.5 * (le - lt), minlength=G)

        if gm is not None and edges is not None and n0 > 0:
            ge, gs, gn, gk, gc = gm.effects(b, valid, hist[good_i], edges)
            for gi in np.flatnonzero(np.isfinite(ge)):
                grid_rows.append({"tray_id": unit_id, "stage_code": c.stage_code, "group_grade": groups[gi],
                                  "check_code": c.check_code, "n": int(gn[gi]), "n_grids": int(gk[gi]),
                                  "effect": float(ge[gi]), "se": float(gs[gi]), "core_effect": float(gc[gi])})
        sc = check_screen(v, valid, gidx, G, good_i, gv_sorted, sp, mp, (other, lt, le)) if sp is not None else None
        if sc is not None:
            mm = sc["map"] or {}
            check_rows.append({
                "tray_id": unit_id, "stage_code": c.stage_code, "check_code": c.check_code,
                "n": int(n_valid.sum()), "sigma_zero": bool(sc["sigma_r"] <= 0),
                "n_ext": int(sc["n_ext"].sum()), "n_bridge": int(sc["n_bridge"].sum()),
                "moran_num": mm.get("moran_num", np.nan), "moran_den": mm.get("moran_den", np.nan),
                "map_n": mm.get("n", 0), "map_ext": mm.get("ext_n", 0), "map_ext_adj": mm.get("ext_adj", 0),
                "halo_sum": mm.get("halo_sum", 0.0), "halo_cnt": mm.get("halo_cnt", 0.0)})

        for gi, grade in enumerate(groups):
            nv = int(n_valid[gi])
            hidx = np.flatnonzero(hist[gi])
            stats_rows.append({
                "tray_id": unit_id, "stage_code": c.stage_code, "group_grade": grade,
                "check_code": c.check_code, "n": nv, "n_null": int(n_reached[gi] - nv),
                "n_reached": int(n_reached[gi]), "sum": float(s1[gi]), "sumsq": float(s2[gi]),
                "min": float(vmin[gi]), "max": float(vmax[gi]),
                "hist_idx": hidx.astype(np.int16).tolist(), "hist_cnt": hist[gi, hidx].astype(np.int32).tolist(),
                "n_out_low": int(cnt["n_out_low"][gi]), "n_out_high": int(cnt["n_out_high"][gi]),
                "n_margin_low": int(cnt["n_margin_low"][gi]), "n_margin_high": int(cnt["n_margin_high"][gi]),
                "bin_edges_version": ctx.bin_edges_version,
            })
            if gi == good_i or nv == 0 or n0 == 0:
                continue
            auc = u[gi] / (nv * n0)
            delta = 2 * auc - 1
            m1, m0 = s1[gi] / nv, s1[good_i] / n0
            nt = nv + n0
            var_t = (s2[gi] + s2[good_i]) / nt - ((s1[gi] + s1[good_i]) / nt) ** 2
            sd_t = np.sqrt(max(var_t, 0.0))
            p = nv / nt
            r = float((m1 - m0) / sd_t * np.sqrt(p * (1 - p))) if sd_t > 0 else np.nan
            icc = anova_icc(em[gi], es[gi], eq[gi])
            mstar = float((em[gi] ** 2).sum() / max(em[gi].sum(), 1))
            deff = 1 + (mstar - 1) * icc
            se_delta = float(2 * hanley_mcneil_se(np.array([auc]), np.array([nv]), np.array([n0]))[0] * np.sqrt(deff))
            # egg-level sign consistency
            both = (em[gi] > 0) & (em[good_i] > 0)
            if both.any() and delta != 0:
                diff = es[gi][both] / em[gi][both] - es[good_i][both] / em[good_i][both]
                cons = float(np.mean(np.sign(diff) == np.sign(m1 - m0)))
            else:
                cons = np.nan
            assoc_rows.append({
                "tray_id": unit_id, "stage_code": c.stage_code, "group_grade": grade,
                "check_code": c.check_code, "r": r, "n": nv, "n_good": n0, "n_eff": nv / deff,
                "icc": icc, "deff": deff, "mean_diff": float(m1 - m0), "auc": float(auc),
                "effect_size": float(delta), "se": se_delta, "egg_sign_consistency": cons,
                "coverage": float(nv / group_total[gi]) if group_total[gi] else np.nan,
                "extra_json": "",
            })
            if sc is not None:
                ac, ncg, nc0 = sc["auc_core"][gi], sc["n_core"][gi], sc["n_core_good"]
                row = {"tray_id": unit_id, "stage_code": c.stage_code, "group_grade": grade,
                       "check_code": c.check_code, "n": nv, "n_good": n0, "effect": float(delta),
                       "core_effect": float(2 * ac - 1) if np.isfinite(ac) else np.nan,
                       # a few elements with a perfect separation must not look precise: floor on the error
                       "core_se": (float(max(2 * hanley_mcneil_se(np.array([ac]), np.array([ncg]), np.array([nc0]))[0],
                                             0.5 / np.sqrt(3 * ncg)) * np.sqrt(deff))
                                   if np.isfinite(ac) and ncg >= 5 and nc0 >= 5 else np.nan),
                       "n_core": int(ncg), "n_core_good": int(nc0), "n_ext": int(sc["n_ext"][gi]),
                       "n_bridge": int(sc["n_bridge"][gi]),
                       "map_effect": np.nan, "smooth_effect": np.nan, "map_se": np.nan, "n_map": 0, "n_map_good": 0}
                m_ = sc["map"]
                if m_ is not None and m_["n_map"][gi] > 0 and m_["n_map"][good_i] > 0:
                    ar, as_ = m_["auc_raw"][gi], m_["auc_smooth"][gi]
                    row.update(map_effect=float(2 * ar - 1), smooth_effect=float(2 * as_ - 1),
                               map_se=float(2 * hanley_mcneil_se(np.array([ar]), np.array([m_["n_map"][gi]]),
                                                                 np.array([m_["n_map"][good_i]]))[0] * np.sqrt(deff)),
                               n_map=int(m_["n_map"][gi]), n_map_good=int(m_["n_map"][good_i]))
                screen_rows.append(row)

    # first-fail share per grade x gate check (spec 5.2, v3)
    ff_rows = []
    if len(gate_present):
        has = ff_idx >= 0
        if has.any():
            key = pd.DataFrame({"group_grade": labels[has],
                                "gate_check_code": [gate_present[i].check_code for i in ff_idx[has]]})
            ff = key.value_counts().reset_index(name="n_first_fail")
            ff.insert(0, "tray_id", unit_id)
            ff_rows = ff.to_dict("records")

    stats = pd.DataFrame(stats_rows)
    assoc = pd.DataFrame(assoc_rows)
    first_fail = pd.DataFrame(ff_rows, columns=["tray_id", "group_grade", "gate_check_code", "n_first_fail"])
    first_fail = first_fail.astype({"tray_id": str, "group_grade": str, "gate_check_code": str, "n_first_fail": np.int64})
    groups_df = pd.DataFrame({"tray_id": unit_id, "group_grade": groups, "n_elements": group_total})
    out = {"unit_stats": stats, "unit_assoc": assoc, "first_fail": first_fail, "groups": groups_df}
    if sp is not None:
        out["unit_screen"] = pd.DataFrame(screen_rows, columns=SCREEN_COLS)
        out["unit_checkshape"] = pd.DataFrame(check_rows, columns=CHECK_COLS)
        out["_screen_tag"] = sp.tag(mp is not None)
    if ctx.grid:                             # "none": looked for grids, the source has none (nothing to redo later)
        out["_grid_tag"] = "v1" if gm is not None else "none"
        if gm is not None:
            out["unit_grid"] = pd.DataFrame(grid_rows, columns=GRID_COLS)
    return out
