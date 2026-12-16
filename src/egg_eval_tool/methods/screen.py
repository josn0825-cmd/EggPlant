"""Per-tray statistics for screening out signals that are not what the analysis is after.

Two kinds of (grade x check) signal are screened (see README, "signal screening"):

* value space: the difference between a grade and the good group comes only from elements at
  extreme values, with nothing in between (a 0/1-like check, or isolated far outliers);
* map space: the difference does not follow the position on the egg's map (isolated points),
  i.e. it disappears once every element is replaced by the median of its neighbours.

Everything is expressed in robust units of the good group of the same tray::

    z = (x - median_good) / sigma_r,   sigma_r = (q84 - q16) / 2 of the good group

    body    |z| <= body_sigma
    bridge  body_sigma < |z| <= extreme_sigma      (values on the way to the extremes)
    extreme |z| > extreme_sigma

The "core effect" is the grade-vs-good effect among body elements only: a handful of elements
on the lower edge of a far cluster must not count as a core effect. With sigma_r = 0 (more
than two thirds of the good values equal) every value different from the median is extreme.

The map part needs ``position_x`` / ``position_y`` in the frame. It runs on a fixed number of
eggs per tray (evenly spaced) to bound the cost; neighbours are the k nearest positions on the
same egg.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

SCREEN_VERSION = "1"
POS_X, POS_Y = "position_x", "position_y"
Z_BINS = 64          # bins over [-extreme_sigma, +extreme_sigma] for the map AUCs


@dataclass
class ScreenParams:
    body_sigma: float = 4.0
    extreme_sigma: float = 6.0
    min_good: int = 30
    map_enabled: bool = True
    map_eggs: int = 10
    map_neighbors: int = 8

    @classmethod
    def from_config(cls, cfg: dict | None) -> "ScreenParams":
        s = (cfg or {}).get("analysis", {}).get("screen", {}) or {}
        m = s.get("map", {}) or {}
        return cls(body_sigma=float(s.get("body_sigma", 4.0)), extreme_sigma=float(s.get("extreme_sigma", 6.0)),
                   min_good=int(s.get("min_good", 30)), map_enabled=bool(m.get("enabled", True)),
                   map_eggs=int(m.get("eggs_per_tray", 10)), map_neighbors=int(m.get("neighbors", 8)))

    def tag(self, has_map: bool) -> str:
        """Identifies what a tray's screen tables hold (stored in the tray marker)."""
        m = f"m{self.map_eggs}k{self.map_neighbors}" if has_map else "nomap"
        return f"v{SCREEN_VERSION}-b{self.body_sigma:g}-e{self.extreme_sigma:g}-{m}"


@dataclass
class MapIndex:
    rows: np.ndarray      # (m,) frame row numbers of the elements on the chosen eggs
    nb: np.ndarray        # (m, k) frame row numbers of each element's neighbours (itself where none)


def build_map_index(frame, eidx: np.ndarray, n_eggs: int, p: ScreenParams) -> MapIndex | None:
    """Neighbour table for up to ``map_eggs`` evenly spaced eggs, or None without coordinates."""
    if not p.map_enabled or POS_X not in frame.columns or POS_Y not in frame.columns:
        return None
    from scipy.spatial import cKDTree

    x = frame[POS_X].to_numpy(np.float64, na_value=np.nan)
    y = frame[POS_Y].to_numpy(np.float64, na_value=np.nan)
    ok = np.isfinite(x) & np.isfinite(y)
    if not ok.any():
        return None
    k = max(int(p.map_neighbors), 2)
    pick = np.unique(np.linspace(0, n_eggs - 1, min(max(p.map_eggs, 1), n_eggs)).round().astype(int))
    rows_all, nb_all = [], []
    for e in pick:
        r = np.flatnonzero((eidx == e) & ok)
        if len(r) <= k + 1:
            continue
        pts = np.c_[x[r], y[r]]
        d, j = cKDTree(pts).query(pts, k=k + 1)
        d, j = d[:, 1:], j[:, 1:]                       # drop the point itself
        near = np.median(d[:, 0])
        far = d > 2.5 * near if near > 0 else np.zeros_like(d, bool)   # across a gap / past the edge
        nb = r[j]
        nb[far] = np.broadcast_to(r[:, None], nb.shape)[far]
        rows_all.append(r)
        nb_all.append(nb)
    if not rows_all:
        return None
    return MapIndex(np.concatenate(rows_all), np.concatenate(nb_all))


def _auc_rows(h: np.ndarray, good_i: int) -> tuple[np.ndarray, np.ndarray]:
    """AUC of every group (rows of ``h``: counts per z bin) against the good row, and group sizes."""
    h0 = h[good_i].astype(float)
    below = np.cumsum(h0) - h0
    n = h.sum(1).astype(float)
    with np.errstate(divide="ignore", invalid="ignore"):
        auc = (h * (below + 0.5 * h0)).sum(1) / (n * n[good_i])
    return auc, n


def check_screen(v: np.ndarray, valid: np.ndarray, gidx: np.ndarray, G: int, good_i: int,
                 gv_sorted: np.ndarray, p: ScreenParams, mp: MapIndex | None, ranks=None) -> dict | None:
    """Zone counts, the effect among body elements and the map statistics for one check.

    ``gv_sorted``: the good group's valid values, sorted. Returns None when the good group is
    too small. Arrays in the result are per group (length ``G``). ``ranks``: optional
    ``(mask, lt, le)`` already computed by the caller - positions of the valid non-good values
    in ``gv_sorted`` (left / right) - so the values are not searched a second time.
    """
    n0 = len(gv_sorted)
    if n0 < p.min_good:
        return None
    med = float(gv_sorted[(n0 - 1) // 2])
    sr = float(gv_sorted[int(0.8413 * (n0 - 1))] - gv_sorted[int(0.1587 * (n0 - 1))]) / 2.0
    zb, ze = p.body_sigma, p.extreme_sigma
    with np.errstate(invalid="ignore", divide="ignore"):
        if sr > 0:
            z = (v - med) / sr
        else:
            z = np.where(v == med, 0.0, np.where(v > med, np.inf, -np.inf))
    with np.errstate(invalid="ignore"):
        az = np.abs(z)
        zone = (az > zb).view(np.int8) + (az > ze).view(np.int8)      # 0 body, 1 bridge, 2 extreme (NaN -> 0)
    cnt = np.bincount((gidx * 3 + zone)[valid], minlength=G * 3).reshape(G, 3).astype(float)
    n_core, n_bridge, n_ext = cnt[:, 0], cnt[:, 1], cnt[:, 2]
    ext = valid & (zone == 2)
    # effect among body elements (grade vs good, both within the body)
    lo_v, hi_v = (med - zb * sr, med + zb * sr) if sr > 0 else (med, med)
    lo = int(np.searchsorted(gv_sorted, lo_v, "left"))
    hi = int(np.searchsorted(gv_sorted, hi_v, "right"))
    n_cg = hi - lo                                     # good elements inside the body
    u = np.zeros(G)
    if n_cg > 0:
        if ranks is not None and ranks[0] is not None:
            other, lt, le = ranks
        else:
            other = valid & (gidx != good_i)
            lt = np.searchsorted(gv_sorted, v[other], "left")
            le = np.searchsorted(gv_sorted, v[other], "right")
        oc = zone[other] == 0                           # body elements: lo <= lt <= le <= hi
        if oc.any():
            u = np.bincount(gidx[other][oc], weights=0.5 * (lt[oc] + le[oc]) - lo, minlength=G)
    with np.errstate(divide="ignore", invalid="ignore"):
        nco = n_core.copy()
        nco[good_i] = 0
        auc_core = np.where((nco > 0) & (n_cg > 0), u / (nco * max(n_cg, 1)), np.nan)
    out = {"sigma_r": sr, "n_core": n_core, "n_ext": n_ext, "n_bridge": n_bridge, "auc_core": auc_core,
           "n_core_good": float(n_cg), "map": None}
    if mp is None:
        return out

    # ---- map statistics on the chosen eggs (values clipped to the extreme threshold) ----
    with np.errstate(invalid="ignore"):
        zc = np.clip(np.where(valid, z, 0.0), -ze, ze).astype(np.float32)
    zs = zc[mp.rows]
    nb = zc[mp.nb]
    k = nb.shape[1]
    mean = float(zs.mean())
    dz = zs - mean
    moran_num = float((dz * (nb.mean(1) - mean)).sum())
    moran_den = float((dz * dz).sum())
    both = np.concatenate([zs[:, None], nb], axis=1)
    h = (k + 1) // 2
    sm = np.partition(both, h, axis=1)[:, h]                       # median of the element and its neighbours
    vs = valid[mp.rows]
    gs = gidx[mp.rows][vs]
    scale = Z_BINS / (2 * ze)
    b_raw = np.clip(((zs[vs] + ze) * scale).astype(np.int32), 0, Z_BINS - 1)
    b_sm = np.clip(((sm[vs] + ze) * scale).astype(np.int32), 0, Z_BINS - 1)
    h_raw = np.bincount(gs * Z_BINS + b_raw, minlength=G * Z_BINS).reshape(G, Z_BINS)
    h_sm = np.bincount(gs * Z_BINS + b_sm, minlength=G * Z_BINS).reshape(G, Z_BINS)
    auc_raw, n_map = _auc_rows(h_raw, good_i)
    auc_sm, _ = _auc_rows(h_sm, good_i)
    # extremes on the map: do they touch each other, and do their other neighbours lean their way?
    es = ext[mp.rows]
    ext_n = int(es.sum())
    ext_adj = 0
    halo_sum = halo_cnt = 0.0
    if ext_n:
        e_nb = ext[mp.nb][es]
        ext_adj = int(e_nb.any(1).sum())
        okn = ~e_nb & valid[mp.nb][es] & (mp.nb[es] != mp.rows[es][:, None])
        sgn = np.sign(zs[es])[:, None]
        halo_sum = float((nb[es] * sgn * okn).sum())
        halo_cnt = float(okn.sum())
    out["map"] = {"moran_num": moran_num, "moran_den": moran_den, "auc_raw": auc_raw, "auc_smooth": auc_sm,
                  "n_map": n_map, "ext_n": ext_n, "ext_adj": ext_adj, "halo_sum": halo_sum, "halo_cnt": halo_cnt,
                  "n": int(len(zs))}
    return out


SCREEN_COLS = ["tray_id", "stage_code", "group_grade", "check_code", "n", "n_good", "effect", "core_effect",
               "core_se", "n_core", "n_core_good", "n_ext", "n_bridge", "map_effect", "smooth_effect", "map_se",
               "n_map", "n_map_good"]
CHECK_COLS = ["tray_id", "stage_code", "check_code", "n", "sigma_zero", "n_ext", "n_bridge", "moran_num",
              "moran_den", "map_n", "map_ext", "map_ext_adj", "halo_sum", "halo_cnt"]
