"""Grid-mates: do the *good* elements of a grid lean when a grade occurs in that grid?

Elements are grouped into square grids (``grid_x`` / ``grid_y``). For a grade g and a check, the
good elements of the grids in which g occurs ("mates") are compared with the good elements of the
*same egg's* other grids, after taking off what each grid place usually shows relative to its egg.
An egg that differs as a whole therefore does not count: only a difference between the grids of one
egg does. The elements of grade g themselves are left out, so their own extreme values cannot drive
the effect.

The comparison is on ranks among all good elements of the tray (to the resolution of the histogram
bins), so the effect is on the scale of Cliff's delta: twice the mean rank difference. Its error
treats a grid, not an element, as the unit.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

GX, GY = "grid_x", "grid_y"
COLS = ["tray_id", "stage_code", "group_grade", "check_code", "n", "n_grids", "effect", "se", "core_effect"]
MIN_GRIDS, MIN_MATES, MIN_REST, EXTREME = 3, 30, 20, 6.0


class GridMates:
    def __init__(self, eg: np.ndarray, eg_place: np.ndarray, eg_egg: np.ndarray, is_good: np.ndarray, gidx: np.ndarray,
                 G: int, good_i: int):
        self.n_eg, self.eg_place, self.n_place, self.G = len(eg_place), eg_place, int(eg_place.max()) + 1, G
        self.eg_egg, self.n_egg = eg_egg, int(eg_egg.max()) + 1
        on = eg >= 0
        self.good_rows = np.flatnonzero(on & is_good)
        self.eg_good = eg[self.good_rows]
        bad = on & ~is_good & (gidx != good_i)
        pair = np.unique(gidx[bad].astype(np.int64) * self.n_eg + eg[bad])     # (grade, grid) where the grade occurs
        self.hg, self.he = pair // self.n_eg, pair % self.n_eg
        self.key = self.hg * self.n_egg + eg_egg[self.he]            # (grade, egg)

    @classmethod
    def build(cls, frame: pd.DataFrame, eidx: np.ndarray, is_good: np.ndarray, gidx: np.ndarray, G: int, good_i: int):
        if GX not in frame.columns or GY not in frame.columns:
            return None
        gx = pd.to_numeric(frame[GX], errors="coerce").to_numpy(np.float64)
        gy = pd.to_numeric(frame[GY], errors="coerce").to_numpy(np.float64)
        ok = np.isfinite(gx) & np.isfinite(gy)
        if ok.sum() < 100:
            return None
        gxi = (gx[ok] - gx[ok].min()).astype(np.int64)
        gyi = (gy[ok] - gy[ok].min()).astype(np.int64)
        n_place = (int(gxi.max()) + 1) * (int(gyi.max()) + 1)
        place = gxi * (int(gyi.max()) + 1) + gyi
        code, uniq = pd.factorize(eidx[ok].astype(np.int64) * n_place + place)
        eg = np.full(len(frame), -1, np.int64)
        eg[ok] = code
        return cls(eg, (uniq % n_place).astype(np.int64), (uniq // n_place).astype(np.int64), is_good, gidx, G, good_i)

    def _contrast(self, C: np.ndarray, T: np.ndarray):
        """Mates against the rest of their egg: mean rank difference per grade, its variance, mates, grids."""
        G, P, E = self.G, self.n_place, self.n_egg
        Ce, Te = np.bincount(self.eg_egg, C, E), np.bincount(self.eg_egg, T, E)
        # what a place usually shows relative to its egg (all eggs of the tray)
        nu = np.bincount(self.eg_place, T - C * (Te / np.maximum(Ce, 1))[self.eg_egg], P) / np.maximum(np.bincount(self.eg_place, C, P), 1)
        c1, t1 = C[self.he], T[self.he]
        C1, T1 = np.bincount(self.key, c1, G * E), np.bincount(self.key, t1, G * E)
        eg_e = self.eg_egg[self.he]
        c0 = Ce[eg_e] - C1[self.key]                                     # good elements of the same egg, grids without the grade
        use = (c0 >= MIN_REST) & (c1 > 0)
        mu0 = np.where(use, (Te[eg_e] - T1[self.key]) / np.maximum(c0, 1), 0.0) + nu[self.eg_place[self.he]]
        r = np.where(use, t1 - c1 * mu0, 0.0)                            # per grid: rank sum above the rest of its egg
        c = np.where(use, c1, 0.0)
        N = np.bincount(self.hg, c, G)
        K = np.bincount(self.hg, use, G)
        ok = (K >= MIN_GRIDS) & (N >= MIN_MATES)
        A = np.where(ok, np.bincount(self.hg, r, G) / np.maximum(N, 1), 0.0)
        var = np.bincount(self.hg, (r - A[self.hg] * c) ** 2, G) / np.maximum(N, 1) ** 2 * K / np.maximum(K - 1, 1)
        return A, var, N, K, ok

    def effects(self, b: np.ndarray, valid: np.ndarray, hist_good: np.ndarray, edges: np.ndarray):
        """Per grade: effect, standard error, mates, grids, and the effect without extreme values
        (bins beyond 6 robust sigmas of the good elements): a grid that jumps away from the
        distribution keeps its full effect but loses the second one. NaN / 0 where there is too little."""
        G = self.G
        eff, se, core = np.full(G, np.nan), np.full(G, np.nan), np.full(G, np.nan)
        n, k = np.zeros(G), np.zeros(G)
        n0 = float(hist_good.sum())
        if n0 < 2 * MIN_MATES or not len(self.hg):
            return eff, se, n, k, core
        cum = np.cumsum(hist_good)
        mid = (cum - 0.5 * hist_good) / n0                               # mean rank of a bin among the good elements
        lo, hi = np.r_[-np.inf, edges], np.r_[edges, np.inf]
        q16, q50, q84 = (hi[min(int(np.searchsorted(cum, q * n0)), len(hi) - 2)] for q in (0.16, 0.5, 0.84))
        sr = (q84 - q16) / 2
        body = ((lo >= q50 - EXTREME * sr) & (hi <= q50 + EXTREME * sr)).astype(np.float64)
        keep = valid[self.good_rows]
        e, bb = self.eg_good[keep], b[self.good_rows[keep]]
        A, var, N, K, ok = self._contrast(np.bincount(e, minlength=self.n_eg).astype(np.float64),
                                          np.bincount(e, weights=mid[bb], minlength=self.n_eg))
        eff[ok] = 2 * A[ok]
        se[ok] = np.maximum(2 * np.sqrt(var[ok]), 1 / np.sqrt(3 * N[ok]))   # a few grids in perfect agreement must not look precise
        Ac, _, _, _, okc = self._contrast(np.bincount(e, weights=body[bb], minlength=self.n_eg),
                                          np.bincount(e, weights=(mid * body)[bb], minlength=self.n_eg))
        core[ok] = np.where(okc[ok], 2 * Ac[ok], 0.0)
        return eff, se, N, K, core
