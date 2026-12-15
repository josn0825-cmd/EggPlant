"""S3 statistics (spec 5.16 steps 2-4), vectorised over all (grade, check) pairs.

* ``reml_hksj``: random-effects meta-analysis per group with tau^2 by REML (Fisher scoring,
  DerSimonian-Laird start) and Hartung-Knapp-Sidik-Jonkman intervals.
* ``pooled_auc``: effect from summed sparse histograms (rare grades, spec 5.10).
* ``ash``: adaptive shrinkage - zero-centred unimodal prior as a grid of normals plus a point
  mass at zero, mixture weights by EM with a null-favouring Dirichlet penalty; returns
  posterior means and local false sign rates.

Everything is numpy/scipy only and works on flat arrays sorted by group, so hundreds of
thousands of pairs (and tens of millions of unit rows) take seconds, not minutes.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy import stats as sps


# ------------------------------------------------------------------ segments
def _seg(starts: np.ndarray, x: np.ndarray) -> np.ndarray:
    """Segment sums of x for contiguous segments beginning at ``starts``."""
    return np.add.reduceat(x, starts) if len(x) else np.zeros(0)


@dataclass
class MetaResult:
    theta: np.ndarray      # pooled effect
    se: np.ndarray         # HKSJ standard error
    ci_lo: np.ndarray
    ci_hi: np.ndarray
    tau2: np.ndarray
    i2: np.ndarray
    q: np.ndarray          # Cochran's Q
    k: np.ndarray          # number of studies (units)


def reml_hksj(y: np.ndarray, v: np.ndarray, starts: np.ndarray, iters: int = 30, tol: float = 1e-8,
              level: float = 0.95) -> MetaResult:
    """Random-effects meta per segment. ``y``/``v`` sorted by group, ``starts`` = segment starts."""
    y = np.asarray(y, float)
    v = np.clip(np.asarray(v, float), 1e-10, None)
    k = np.diff(np.r_[starts, len(y)]).astype(float)
    seg_id = np.repeat(np.arange(len(starts)), k.astype(int))
    w0 = 1 / v
    sw = _seg(starts, w0)
    th0 = _seg(starts, w0 * y) / sw
    q = _seg(starts, w0 * (y - th0[seg_id]) ** 2)
    c = sw - _seg(starts, w0 * w0) / sw
    with np.errstate(divide="ignore", invalid="ignore"):
        tau2 = np.where((k > 1) & (c > 0), np.clip((q - (k - 1)) / c, 0, None), 0.0)  # DerSimonian-Laird
    multi = k > 1
    for _ in range(iters):
        w = 1 / (v + tau2[seg_id])
        sw = _seg(starts, w)
        th = _seg(starts, w * y) / sw
        r2 = (y - th[seg_id]) ** 2
        sw2 = _seg(starts, w * w)
        sw3 = _seg(starts, w * w * w)
        score = 0.5 * _seg(starts, w * w * r2) - 0.5 * sw + 0.5 * sw2 / sw
        info = 0.5 * sw2 - sw3 / sw + 0.5 * (sw2 / sw) ** 2
        with np.errstate(divide="ignore", invalid="ignore"):
            step = np.where(multi & (info > 0), score / info, 0.0)
        new = np.clip(tau2 + step, 0, None)
        done = np.nanmax(np.abs(new - tau2)) < tol if len(new) else True
        tau2 = np.where(np.isfinite(new), new, tau2)
        if done:
            break
    w = 1 / (v + tau2[seg_id])
    sw = _seg(starts, w)
    th = _seg(starts, w * y) / sw
    qw = _seg(starts, w * (y - th[seg_id]) ** 2)
    with np.errstate(divide="ignore", invalid="ignore"):
        hk = np.where(multi, np.maximum(1.0, qw / np.maximum(k - 1, 1)), 1.0)   # truncated HKSJ factor
    se = np.sqrt(hk / sw)
    df = np.maximum(k - 1, 1)
    tcrit = np.where(multi, sps.t.ppf(0.5 + level / 2, df), sps.norm.ppf(0.5 + level / 2))
    with np.errstate(divide="ignore", invalid="ignore"):
        i2 = np.where(q > 0, np.clip((q - (k - 1)) / q, 0, 1), 0.0)
    return MetaResult(th, se, th - tcrit * se, th + tcrit * se, tau2, i2, q, k.astype(int))


def hanley_mcneil_se(auc, n1, n0):
    a = np.clip(np.asarray(auc, float), 1e-6, 1 - 1e-6)
    q1 = a / (2 - a)
    q2 = 2 * a * a / (1 + a)
    with np.errstate(divide="ignore", invalid="ignore"):
        var = (a * (1 - a) + (n1 - 1) * (q1 - a * a) + (n0 - 1) * (q2 - a * a)) / (n1 * n0)
    return np.sqrt(np.clip(var, 0, None))


def pooled_auc(h_grade: np.ndarray, h_good: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """AUC = P(X_g > X_good) + 0.5 P(same bin) from dense histograms (rows = pairs, cols = bins).

    Returns (auc, n_grade, n_good).
    """
    n1 = h_grade.sum(1)
    n0 = h_good.sum(1)
    below = np.cumsum(h_good, 1) - h_good          # good counts strictly below each bin
    u = (h_grade * (below + 0.5 * h_good)).sum(1)
    with np.errstate(divide="ignore", invalid="ignore"):
        auc = np.where((n1 > 0) & (n0 > 0), u / (n1 * n0), np.nan)
    return auc, n1, n0


# ---------------------------------------------------------------- shrinkage
@dataclass
class AshResult:
    post_mean: np.ndarray
    post_sd: np.ndarray
    lfsr: np.ndarray
    weights: np.ndarray
    grid: np.ndarray


def _grid(betahat: np.ndarray, se: np.ndarray, mult: float = np.sqrt(2)) -> np.ndarray:
    """Prior sd grid (ash default): from min(se)/10 up to 2*sqrt(max(b^2 - se^2)), ratio sqrt(2)."""
    smin = max(float(np.min(se)) / 10, 1e-6)
    smax = 2 * np.sqrt(max(float(np.max(betahat ** 2 - se ** 2)), 0.0))
    smax = max(smax, 8 * smin)
    n = int(np.ceil(np.log(smax / smin) / np.log(mult))) + 1
    return np.r_[0.0, smin * mult ** np.arange(n)]


def ash(betahat: np.ndarray, se: np.ndarray, null_weight: float = 10.0, iters: int = 500,
        tol: float = 1e-6, fit_max: int = 20000, seed: int = 0) -> AshResult:
    """Adaptive shrinkage with a normal-mixture unimodal prior centred at 0 (spec 5.16 step 3)."""
    b = np.asarray(betahat, float)
    s = np.asarray(se, float)
    ok = np.isfinite(b) & np.isfinite(s) & (s > 0)
    pm = np.full(len(b), np.nan)
    psd = np.full(len(b), np.nan)
    lfsr = np.full(len(b), np.nan)
    if not ok.any():
        return AshResult(pm, psd, lfsr, np.array([1.0]), np.array([0.0]))
    bb, ss = b[ok], s[ok]
    grid = _grid(bb, ss)
    K = len(grid)
    def likelihood(b_, s_):
        return np.maximum(sps.norm.pdf(b_[:, None], 0, np.sqrt(s_[:, None] ** 2 + grid[None, :] ** 2)), 1e-300)

    # mixture weights are fitted on at most ``fit_max`` effects (seeded subsample), then applied to all
    if len(bb) > fit_max:
        pick = np.random.default_rng(seed).choice(len(bb), fit_max, replace=False)
        lik = likelihood(bb[pick], ss[pick])
    else:
        lik = likelihood(bb, ss)
    pi = np.full(K, 1.0 / K)
    prior = np.ones(K)
    prior[0] = null_weight                                         # favour the null component
    for _ in range(iters):
        num = lik * pi
        r = num / num.sum(1, keepdims=True)
        new = r.sum(0) + (prior - 1)
        new = np.clip(new, 1e-12, None)
        new /= new.sum()
        if np.max(np.abs(new - pi)) < tol:
            pi = new
            break
        pi = new
    lik = likelihood(bb, ss)
    num = lik * pi
    r = num / num.sum(1, keepdims=True)                            # posterior component weights
    g2 = grid[None, :] ** 2
    s2 = ss[:, None] ** 2
    with np.errstate(divide="ignore", invalid="ignore"):
        m = np.where(g2 > 0, bb[:, None] * g2 / (g2 + s2), 0.0)
        v = np.where(g2 > 0, g2 * s2 / (g2 + s2), 0.0)
    mean = (r * m).sum(1)
    var = (r * (v + m * m)).sum(1) - mean ** 2
    with np.errstate(divide="ignore", invalid="ignore"):
        sdk = np.sqrt(v)
        p_neg = np.where(sdk > 0, sps.norm.cdf(-m / np.where(sdk > 0, sdk, 1)), 0.0)
        p_pos = np.where(sdk > 0, sps.norm.sf(-m / np.where(sdk > 0, sdk, 1)), 0.0)
    zero = r[:, 0]
    p_le0 = (r[:, 1:] * p_neg[:, 1:]).sum(1) + zero
    p_ge0 = (r[:, 1:] * p_pos[:, 1:]).sum(1) + zero
    pm[ok] = mean
    psd[ok] = np.sqrt(np.clip(var, 0, None))
    lfsr[ok] = np.minimum(p_le0, p_ge0)
    return AshResult(pm, psd, lfsr, pi, grid)


def weighted_slope(t: np.ndarray, y: np.ndarray, w: np.ndarray, starts: np.ndarray) -> np.ndarray:
    """Weighted least-squares slope of y on t per segment (0 when undefined)."""
    k = np.diff(np.r_[starts, len(y)])
    seg_id = np.repeat(np.arange(len(starts)), k)
    sw = _seg(starts, w)
    tm = _seg(starts, w * t) / sw
    ym = _seg(starts, w * y) / sw
    dt = t - tm[seg_id]
    sxx = _seg(starts, w * dt * dt)
    sxy = _seg(starts, w * dt * (y - ym[seg_id]))
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(sxx > 0, sxy / sxx, 0.0)
