"""Square grids of elements (optional ``grid_x`` / ``grid_y`` of the source).

Every element belongs to one grid; all grids have the same size. Three ways a marginal signal can
follow the grids, each measured on the marginal elements of one definition:

* whole grid  - the elements of a grid lean together: neighbours agree inside a grid far more often
                than across a grid border (``align_ratio``);
* inside      - the same place inside every grid: marginal elements pile up at a few places of the
                folded grid (``fold_lift``);
* fixed grid  - the same grid on every egg: marginal elements pile up at a few grid places of the
                stacked eggs (``stack_lift``) and stop at the grid borders.

A lift is measured on the odd eggs for places chosen on the even eggs, so picking the busiest places
does not inflate it. ``mates`` compares, among elements that are *not* of the grade, the grids of an
egg in which the grade occurs with the other grids of the same egg.
"""
from __future__ import annotations

import numpy as np
import pandas as pd


class Grid:
    def __init__(self, egg: np.ndarray, n_eggs: int, px, py, gx, gy):
        ok = np.isfinite(gx) & np.isfinite(gy) & np.isfinite(px) & np.isfinite(py)
        self.valid, self.egg, self.n_eggs = ok, egg, n_eggs
        gxi = np.where(ok, gx - np.nanmin(gx[ok]), 0).astype(np.int64)
        gyi = np.where(ok, gy - np.nanmin(gy[ok]), 0).astype(np.int64)
        self.ngx, self.ngy = int(gxi.max()) + 1, int(gyi.max()) + 1
        self.place = gxi * self.ngy + gyi                       # the same number on every egg
        self.n_place = self.ngx * self.ngy
        eg = egg.astype(np.int64) * self.n_place + self.place
        self.eg, self.eg_key = pd.factorize(eg)[0], None
        self.n_eg = int(self.eg.max()) + 1
        first = np.zeros(self.n_eg, np.int64)
        first[self.eg] = np.arange(len(eg))
        self.eg_egg, self.eg_place = egg[first], self.place[first]
        # lattice index of every element, the grid size in elements and the place inside the grid
        self.ix, self.iy = self._lattice(px, ok), self._lattice(py, ok)
        self.lattice = self.ix is not None and self.iy is not None
        self.w = self.h = 0
        if self.lattice:
            self.w, self.lx = self._local(self.ix, gxi, ok)
            self.h, self.ly = self._local(self.iy, gyi, ok)
            self.cell = self.lx * self.h + self.ly
            self._pairs(ok)
        full = max(self.w * self.h, 1) if self.lattice else int(np.bincount(self.eg[ok]).max())
        self.gmin = max(5, int(0.3 * full))                     # measured elements a grid needs to count

    @staticmethod
    def _lattice(p, ok):
        u = np.unique(p[ok])
        if len(u) < 2 or len(u) > 4000:
            return None
        step = float(np.min(np.diff(u)))
        idx = np.rint((np.where(ok, p, u[0]) - u[0]) / step).astype(np.int64)
        return idx if idx.max() < 4000 else None                # not on a lattice: no folded view

    @staticmethod
    def _local(idx, g, ok):
        lo, hi = np.full(int(g.max()) + 1, np.iinfo(np.int64).max), np.full(int(g.max()) + 1, -1)
        np.minimum.at(lo, g[ok], idx[ok])
        np.maximum.at(hi, g[ok], idx[ok])
        ext = hi - lo + 1
        w = int(ext.max())
        whole = np.flatnonzero(ext == w)                        # grids not cut by the edge of the egg
        a = int(np.median(lo[whole] - whole * w))
        return w, np.clip(idx - a - g * w, 0, w - 1)

    def _pairs(self, ok):
        ny = int(self.iy.max()) + 2
        key = (self.egg.astype(np.int64) * (int(self.ix.max()) + 2) + self.ix) * ny + self.iy
        key = np.where(ok, key, -1 - np.arange(len(key)))
        order = np.argsort(key, kind="stable")
        skey = key[order]
        a_all, b_all = [], []
        for step in (ny, 1):                                    # the neighbour to the right, the one above
            pos = np.searchsorted(skey, key + step)
            hit = ok & (pos < len(skey))
            hit[hit] = skey[pos[hit]] == key[hit] + step
            a_all.append(np.flatnonzero(hit))
            b_all.append(order[pos[hit]])
        self.pa, self.pb = np.concatenate(a_all), np.concatenate(b_all)
        self.psame = self.eg[self.pa] == self.eg[self.pb]

    # ------------------------------------------------------------------ per definition
    def measured(self, ok: np.ndarray) -> np.ndarray:
        """Per grid of every egg: its measured elements (the same for every line of one item)."""
        return np.bincount(self.eg[ok & self.valid], minlength=self.n_eg)

    def worst(self, band: np.ndarray, ok: np.ndarray, nn: np.ndarray | None = None) -> np.ndarray:
        """Per egg: the marginal share of its worst grid. ``nn`` = ``measured(ok)`` when already at hand."""
        nm = np.bincount(self.eg[band & self.valid], minlength=self.n_eg)
        if nn is None:
            nn = self.measured(ok)
        sh = np.where(nn >= self.gmin, nm / np.maximum(nn, 1), 0.0)
        out = np.zeros(self.n_eggs)
        np.maximum.at(out, self.eg_egg, sh)
        return out

    def _lift(self, cell, ncell, band, ok) -> float:
        even = self.egg % 2 == 0
        md = np.bincount(cell[band & even], minlength=ncell)
        nd = np.bincount(cell[ok & even], minlength=ncell)
        rate = np.where(nd >= 20, md / np.maximum(nd, 1), 0.0)
        top = np.argsort(-rate)[: max(1, int(round(0.1 * ncell)))]
        top = top[rate[top] > 0]
        mv, nv = int((band & ~even).sum()), int((ok & ~even).sum())
        if not len(top) or mv < 10:
            return float("nan")
        sel = np.isin(cell, top) & ~even
        return float(((band & sel).sum() / mv) / max((ok & sel).sum() / nv, 1e-9))

    def profile(self, band: np.ndarray, ok: np.ndarray, is_g: np.ndarray, P: dict) -> dict:
        band, ok = band & self.valid, ok & self.valid
        out = {"fold_lift": float("nan"), "stack_lift": self._lift(self.place, self.n_place, band, ok),
               "align_ratio": float("nan")}
        if self.lattice:
            out["fold_lift"] = self._lift(self.cell, self.w * self.h, band, ok)
            both = ok[self.pa] & ok[self.pb]
            a, b = band[self.pa] & both, band[self.pb] & both
            j = []
            for sel in (self.psame, ~self.psame):
                n11, n1x = int((a & b & sel).sum()), int(((a | b) & sel).sum())
                j.append((n11, n1x))
            if j[0][0] >= 10 and j[1][1] >= 20:
                out["align_ratio"] = float((j[0][0] / j[0][1]) / max(j[1][0] / j[1][1], 1.0 / j[1][1]))
        lift, align = float(P.get("grid_lift_min", 3.0)), float(P.get("grid_align_min", 2.0))
        # a zone that returns to the same part of the egg without following grid borders is not a grid pattern
        aligned = out["align_ratio"] >= align
        out["grid_type"] = ("fixed" if out["stack_lift"] >= lift and aligned else "inner" if out["fold_lift"] >= lift
                            else "whole" if aligned else "")
        # grid-mates: elements that are not of the grade, in grids with the grade against the rest of the same egg
        rest = ok & ~is_g
        has = np.bincount(self.eg[is_g & self.valid], minlength=self.n_eg) > 0
        m = np.bincount(self.eg[band & rest], minlength=self.n_eg).astype(float)
        n = np.bincount(self.eg[rest], minlength=self.n_eg).astype(float)
        E = self.n_eggs                                    # per egg: its grids with the grade against its other grids
        m1, n1 = np.bincount(self.eg_egg, m * has, E), np.bincount(self.eg_egg, n * has, E)
        m0, n0 = np.bincount(self.eg_egg, m * ~has, E), np.bincount(self.eg_egg, n * ~has, E)
        okp = (n0 >= 20) & (n1 > 0)
        out["mate_with"] = float(m1[okp].sum() / n1[okp].sum()) if okp.any() else float("nan")
        out["mate_expected"] = float((n1[okp] * m0[okp] / n0[okp]).sum() / n1[okp].sum()) if okp.any() else float("nan")
        out["mate_grids"] = int(has.sum())
        return out

    def heat(self, band: np.ndarray, ok: np.ndarray, is_g: np.ndarray) -> dict:
        """Marginal rate and grade rate per place of the stacked eggs and of the folded grid."""
        band, ok = band & self.valid, ok & self.valid

        def rate(cell, ncell):
            n = np.bincount(cell[ok], minlength=ncell)
            nall = np.bincount(cell[self.valid], minlength=ncell)
            return {"n": nall.tolist(), "marg": np.round(np.bincount(cell[band], minlength=ncell) / np.maximum(n, 1), 5).tolist(),
                    "grade": np.round(np.bincount(cell[is_g & self.valid], minlength=ncell) / np.maximum(nall, 1), 5).tolist()}

        out = {"stack": {"nx": self.ngx, "ny": self.ngy, **rate(self.place, self.n_place)}}
        if self.lattice:
            out["fold"] = {"nx": self.w, "ny": self.h, **rate(self.cell, self.w * self.h)}
        return out
