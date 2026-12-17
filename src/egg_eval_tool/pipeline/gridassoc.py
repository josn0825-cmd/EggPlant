"""Grid-mate effects over the trays (``methods.gridmates`` gives one effect per tray).

The tray effects of a grade x check pair are pooled with inverse-variance weights; when the trays
disagree more than their errors allow, the pooled error is widened by that factor. A pair counts as
a grid signal when enough trays carry it, the pooled effect is clear and large enough, most trays
agree on its direction, and at least ``core_min`` of the effect remains without extreme values (a
grid that jumps away from the distribution is not a marginal trend). Its score is ``|effect| x share of agreeing trays``.

A pair that is a signal only this way (its element-level score is zero) takes the grid score as
its score and is marked ``signal_via = "grid"``: the elements of the grade do not stand out on the
check themselves, the good elements around them do.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from ..config import DEFAULTS, Job
from ..state.store import FileStateStore
from .stages import S2

OUT_COLS = ["grid_theta", "grid_se", "grid_z", "grid_trays", "grid_sign", "grid_core", "grid_score", "signal_via"]
CUT_OFF = ("discrete", "tail", "step")      # element-level reasons that mean "values cut off from the distribution"


def gcfg(job: Job) -> dict:
    return {**DEFAULTS["analysis"]["grid"], **(job.config.get("analysis", {}).get("grid", {}) or {})}


def collect(store: FileStateStore, ids: list[str]) -> pd.DataFrame | None:
    """Per pair: sums over the trays that carry grid-mate statistics. None when no tray does."""
    parts, trays = [], 0
    for u in ids:
        p = store.unit_dir(u, S2) / "unit_grid.parquet"
        if not p.exists():
            continue
        trays += 1
        f = pd.read_parquet(p, columns=["group_grade", "check_code", "n", "n_grids", "effect", "se", "core_effect"])
        f = f[np.isfinite(f["effect"]) & np.isfinite(f["se"]) & (f["se"] > 0)]
        if not len(f):
            continue
        w = 1 / np.clip(f["se"].to_numpy(float), 1e-4, None) ** 2
        e = f["effect"].to_numpy(float)
        parts.append(pd.DataFrame({"group_grade": f["group_grade"].astype(str).to_numpy(), "check_code": f["check_code"].astype(str).to_numpy(),
                                   "w": w, "we": w * e, "wee": w * e * e, "wc": w * np.nan_to_num(f["core_effect"].to_numpy(float)), "k": 1.0, "pos": (e > 0).astype(float),
                                   "n": f["n"].to_numpy(float), "grids": f["n_grids"].to_numpy(float)}))
        if len(parts) >= 16:                         # keep the running sums small
            parts = [pd.concat(parts).groupby(["group_grade", "check_code"], sort=False).sum().reset_index()]
    if not trays:
        return None
    if not parts:
        return pd.DataFrame(columns=["group_grade", "check_code", "w", "we", "wee", "wc", "k", "pos", "n", "grids"]).assign(trays=trays)
    acc = pd.concat(parts).groupby(["group_grade", "check_code"], sort=False).sum().reset_index()
    acc.attrs["trays"] = trays
    return acc


PAIR_ZERO = ("n_units_present", "n_total", "n_eff_total", "r_meta", "sig_unit_ratio", "coverage", "score", "score_C",
             "theta_shrunk", "pi_stability", "score_raw")
PAIR_NAN = ("ci_lo", "ci_hi", "sign_consistency", "heterogeneity", "drift_slope", "lfsr", "tau2", "i2", "margin_n",
            "margin_lift", "margin_tail_sigma", "margin_good_share")


def _add_unmeasured(m: pd.DataFrame, sig: pd.DataFrame, good: str) -> pd.DataFrame:
    """Grid signals of pairs that have no row yet: the grade's own elements were never measured on the
    check (they stop at their gate), so only their grid-mates can speak for it. The new row takes what
    belongs to the check from another row of that check and carries no element-level statistics."""
    if not len(sig) or not len(m):
        return m
    for c in m.columns:                                # categories would turn a new grade into a missing value
        if isinstance(m[c].dtype, pd.CategoricalDtype):
            m[c] = m[c].astype(str)
    have = set(zip(m["group_grade"].astype(str), m["check_code"].astype(str)))
    new = [(g, c) for g, c in zip(sig["group_grade"], sig["check_code"]) if (g, c) not in have and g != good]
    if not new:
        return m
    tmpl = m.drop_duplicates("check_code").set_index(m.drop_duplicates("check_code")["check_code"].astype(str))
    rows = []
    for g, c in new:
        if c not in tmpl.index:
            continue
        r = tmpl.loc[c].copy()
        r["group_grade"] = g
        for k in PAIR_ZERO:
            if k in r.index:
                r[k] = 0
        for k in PAIR_NAN:
            if k in r.index:
                r[k] = np.nan
        for k in r.index:                              # screening statistics describe the other pair
            if k in ("screen", "screen_basis", "position"):
                r[k] = ""
        if "known_grades" in r.index:
            r["known_here"] = r["known_grades"] == g
            r["known_elsewhere"] = pd.notna(r["known_grades"]) and not r["known_here"]
        rows.append(r)
    if not rows:
        return m
    out = pd.concat([m, pd.DataFrame(rows)], ignore_index=True)
    for c in m.columns:                                # keep the column types of the table
        try:
            out[c] = out[c].astype(m[c].dtype)
        except (TypeError, ValueError):
            pass
    out.attrs.update(m.attrs)
    return out


def apply_grid(job: Job, m: pd.DataFrame, acc: pd.DataFrame | None) -> pd.DataFrame:
    """Add the grid columns to the pair table and promote the pairs that are a signal only by their grid-mates."""
    P = gcfg(job)
    m = m.copy()
    for c in OUT_COLS:
        m[c] = "" if c == "signal_via" else (0.0 if c in ("grid_score", "grid_trays") else np.nan)
    if acc is None or not len(acc) or not P.get("enabled", True):
        m.attrs["grid"] = {"trays": 0 if acc is None else int(acc.attrs.get("trays", 0)), "signals": 0, "promoted": 0}
        return m
    theta = acc["we"] / acc["w"]
    k = acc["k"]
    q = np.maximum(acc["wee"] - acc["we"] ** 2 / acc["w"], 0.0)
    infl = np.sqrt(np.maximum(1.0, q / np.maximum(k - 1, 1)))          # trays disagree beyond their errors
    se = infl / np.sqrt(acc["w"])
    sign = np.where(theta >= 0, acc["pos"], k - acc["pos"]) / k
    z = theta / se
    core = (acc["wc"] / acc["w"]) / np.where(theta == 0, np.nan, theta)   # share of the effect left without extreme values
    ok = (core >= float(P["core_min"])) & (k >= int(P["min_trays"])) & (np.abs(z) >= float(P["z_min"])) & (np.abs(theta) >= float(P["min_effect"])) \
        & (sign >= float(P["sign_min"]))
    g = pd.DataFrame({"group_grade": acc["group_grade"], "check_code": acc["check_code"], "grid_theta": theta, "grid_se": se,
                      "grid_z": z, "grid_trays": k, "grid_sign": sign, "grid_core": core, "grid_score": np.where(ok, np.abs(theta) * sign, 0.0)})
    m = _add_unmeasured(m, g[ok.to_numpy()], job.policy.good_grade())
    j = m[["group_grade", "check_code"]].astype(str).merge(g, on=["group_grade", "check_code"], how="left")
    for c in OUT_COLS[:-1]:
        v = j[c].to_numpy(float)
        m[c] = np.nan_to_num(v) if c in ("grid_score", "grid_trays") else v
    good = job.policy.good_grade()
    promote = (m["grid_score"].to_numpy() > 0) & (m["score"].to_numpy() <= 0) & (m["group_grade"].astype(str).to_numpy() != good)
    if "screen" in m.columns:                      # set aside because its values are cut off: the grids do not bring it back
        promote &= ~m["screen"].isin(CUT_OFF).to_numpy()
    m.loc[promote, "signal_via"] = "grid"
    m.loc[promote, "score"] = m.loc[promote, "grid_score"]
    if "screen" in m.columns:                      # the element-level reason no longer describes the pair
        m.loc[promote, "screen"] = ""
    m.attrs["grid"] = {"trays": int(acc.attrs.get("trays", 0)), "signals": int((m["grid_score"] > 0).sum()), "promoted": int(promote.sum())}
    return m
