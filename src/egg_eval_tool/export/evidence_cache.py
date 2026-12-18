"""Evidence cache: chart-ready tables derived once from the existing aggregates.

Built from the section-6 data only (``unit_stats`` sparse histograms,
``unit_assoc`` per-unit effects, ``meta_assoc`` scores); raw element data is
never needed. Rebuilding is cheap and happens after aggregation (M1: with the
fixtures, M2: at the end of S3), so the UI never scans per-unit files on a click.

Tables (Parquet, zstd)::

    evidence_index  one row per finding: key, grade, check, rank, case, scores, limits, sigma
    evidence_dist   finding x group(good|grade) x bin: lo, hi, count, share   (pooled over the window)
    evidence_trend  finding x week: effect, se, n, n_units                    (inverse-variance pooled per week)

Size: ~ findings x (2 x bins + weeks) rows, e.g. 500 x (2 x 28 + 52) = 54k rows, about 1-2 MB.
"""
from __future__ import annotations

import threading
from pathlib import Path

import numpy as np
import pandas as pd

from ..config import Job
from ..pipeline.stages import S2, load_unit_tables
from ..state.store import FileStateStore

TABLES = ("evidence_index", "evidence_dist", "evidence_trend")


def _week(s: pd.Series) -> pd.Series:
    d = pd.to_datetime(s, errors="coerce")
    iso = d.dt.isocalendar()
    return iso["year"].astype(str) + "-W" + iso["week"].astype(int).astype(str).str.zfill(2)


def weekly_effect(ua: pd.DataFrame, units: dict) -> pd.DataFrame:
    """Per-tray effects pooled into one point per week (inverse-variance weights).

    ``ua`` needs key, tray_id, effect_size, se, n. Every screen that shows an effect over time
    goes through here, so the time step is a week wherever the pair is looked up from."""
    ua = ua.assign(week=_week(ua["tray_id"].map(units)))
    ua["w"] = 1 / ua["se"].clip(lower=1e-4) ** 2
    ua["wt"] = ua["w"] * ua["effect_size"]
    wk = ua.groupby(["key", "week"]).agg(sw=("w", "sum"), swt=("wt", "sum"), n=("n", "sum"),
                                         n_units=("tray_id", "nunique")).reset_index()
    wk["effect"] = wk["swt"] / wk["sw"]
    wk["se"] = 1 / np.sqrt(wk["sw"])
    return wk[["key", "week", "effect", "se", "n", "n_units"]]


def build_evidence_cache(job: Job, meta: pd.DataFrame, cases: pd.DataFrame, out_dir: Path,
                         top_n: int = 300) -> list[Path]:
    store = FileStateStore(job.state_dir)
    done = set(store.list_done(S2))
    ids = [u["unit_id"] for u in (store.read_global("s0_resolved", {}) or {}).get("units", [])
           if u["unit_id"] in done] or sorted(done)   # the analysis window only
    prof = store.read_global("s1_profile") or {}
    edges_all = prof.get("bin_edges", {})
    sigma = prof.get("sigma_good", {})
    k_sigma = prof.get("k_sigma", 2.0)
    good = job.policy.good_grade()
    by = {c.check_code: c for c in job.checks()}
    sel = meta[meta["score"] > 0].sort_values("score", ascending=False).head(top_n).copy()
    sel["screened"] = False
    if "score_raw" in meta.columns:   # pairs set aside by the signal screening: kept so they can be checked by eye
        out = meta[(meta["score"] <= 0) & (meta["score_raw"] > 0) & (meta["screen"].fillna("") != "")]
        out = out.sort_values("score_raw", ascending=False).head(max(top_n // 2, 1)).copy()
        out["screened"] = True
        sel = pd.concat([sel, out], ignore_index=True)
    sel["key"] = sel["group_grade"] + "|" + sel["check_code"]
    ctype = cases.set_index(["group_grade", "check_code"])["case_type"].to_dict()
    idx = pd.DataFrame({
        "key": sel["key"], "group_grade": sel["group_grade"], "check_code": sel["check_code"],
        "rank": np.arange(1, len(sel) + 1), "screened": sel["screened"].to_numpy(bool),
        "case_type": [ctype.get((g, c)) for g, c in zip(sel["group_grade"], sel["check_code"])],
        "theta_shrunk": sel["theta_shrunk"], "score": sel["score"], "score_C": sel["score_C"], "lfsr": sel["lfsr"],
        "pi_stability": sel["pi_stability"], "n_total": sel["n_total"], "n_eff_total": sel["n_eff_total"],
        "tau2": sel["tau2"], "margin_sigma": sel["margin_sigma"],
        "lower": [by[c].lower if c in by else None for c in sel["check_code"]],
        "upper": [by[c].upper if c in by else None for c in sel["check_code"]],
        "sigma_good": [sigma.get(c) for c in sel["check_code"]], "k_sigma": k_sigma, "good_grade": good,
    })
    dist_rows, trend_rows = [], []
    if ids and len(sel):
        checks = sorted(set(sel["check_code"]))
        grades = sorted(set(sel["group_grade"]) | {good})
        st = load_unit_tables(store, ids, "unit_stats", filters=[("check_code", "in", checks)])
        st = st[st["group_grade"].isin(grades)]
        hist: dict[tuple[str, str], np.ndarray] = {}
        for (g, c), grp in st.groupby(["group_grade", "check_code"]):
            nb = len(edges_all.get(c, [])) + 1
            h = np.zeros(nb, dtype=np.int64)
            for hi, hc in zip(grp["hist_idx"], grp["hist_cnt"]):
                np.add.at(h, np.asarray(hi, dtype=int), np.asarray(hc, dtype=np.int64))
            hist[(g, c)] = h
        for key, g, c in zip(sel["key"], sel["group_grade"], sel["check_code"]):
            e = edges_all.get(c)
            if e is None:
                continue
            for grp_name, gg in (("good", good), ("grade", g)):
                h = hist.get((gg, c))
                if h is None:
                    continue
                tot = max(int(h.sum()), 1)
                for b in range(1, len(e)):  # inner bins only; overflow kept in share totals
                    dist_rows.append((key, grp_name, b, float(e[b - 1]), float(e[b]), int(h[b]), h[b] / tot))
        units = {u["unit_id"]: u.get("unit_time") for u in (store.read_global("s0_resolved", {}) or {}).get("units", [])}
        ua = load_unit_tables(store, ids, "unit_assoc", filters=[("check_code", "in", checks)])
        ua = ua.merge(sel[["group_grade", "check_code", "key"]], on=["group_grade", "check_code"])
        if len(ua):
            trend_rows = weekly_effect(ua, units)
    dist = pd.DataFrame(dist_rows, columns=["key", "group", "bin", "lo", "hi", "count", "share"])
    trend = pd.DataFrame(trend_rows, columns=["key", "week", "effect", "se", "n", "n_units"]) \
        if not isinstance(trend_rows, pd.DataFrame) else trend_rows
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    for name, df in (("evidence_index", idx), ("evidence_dist", dist), ("evidence_trend", trend)):
        p = out_dir / f"{name}.parquet"
        df.to_parquet(p, index=False, compression="zstd")
        paths.append(p)
    return paths


class EvidenceCache:
    """In-memory view of the evidence tables; one dict lookup per request."""

    def __init__(self, directory: Path):
        self.dir = directory
        self._lock = threading.Lock()
        self._mtime = None
        self.index: dict[str, dict] = {}
        self.dist: dict[str, dict] = {}
        self.trend: dict[str, list] = {}

    def available(self) -> bool:
        return all((self.dir / f"{t}.parquet").exists() for t in TABLES)

    def _load(self) -> None:
        mt = max((self.dir / f"{t}.parquet").stat().st_mtime for t in TABLES)
        if mt == self._mtime:
            return
        # one reader at a time, and the three views change together: a second caller (the start-up
        # warm-up and the first screen ask at the same moment) never sees an index without its curves
        with self._lock:
            if mt == self._mtime:
                return
            idx = pd.read_parquet(self.dir / "evidence_index.parquet")
            dist = pd.read_parquet(self.dir / "evidence_dist.parquet")
            trend = pd.read_parquet(self.dir / "evidence_trend.parquet")
            index = {r["key"]: r for r in idx.to_dict("records")}
            curves = {}
            for key, d in dist.groupby("key"):
                g = d[d["group"] == "good"].sort_values("bin")
                x = d[d["group"] == "grade"].sort_values("bin")
                curves[key] = {"lo": g["lo"].tolist() or x["lo"].tolist(), "hi": g["hi"].tolist() or x["hi"].tolist(),
                               "good": g["share"].round(6).tolist(), "grade": x["share"].round(6).tolist(),
                               "n_good": g["count"].tolist(), "n_grade": x["count"].tolist()}
            trends = {k: t.sort_values("week")[["week", "effect", "se", "n"]].to_dict("records")
                      for k, t in trend.groupby("key")}
            self.index, self.dist, self.trend = index, curves, trends
            self._mtime = mt

    def keys(self) -> list[str]:
        self._load()
        return list(self.index)

    def ranked_keys(self) -> list[str]:
        """Keys of the findings in the ranking (pairs set aside by the screening are left out)."""
        self._load()
        return [k for k, r in self.index.items() if not r.get("screened")]

    def item(self, key: str) -> dict | None:
        self._load()
        m = self.index.get(key)
        if m is None:
            return None
        return {"key": key, "meta": m, "dist": self.dist.get(key), "trend": self.trend.get(key, [])}


# --------------------------------------------------------------------------- #
# Binary bundle for the UI (columnar TypedArrays, uint16 quantisation)
# --------------------------------------------------------------------------- #
NULL16 = 65535


def _q16(v: np.ndarray, lo: float, hi: float) -> np.ndarray:
    v = np.asarray(v, dtype=np.float64)
    q = np.round((v - lo) / max(hi - lo, 1e-12) * (NULL16 - 1))
    q = np.clip(q, 0, NULL16 - 1)
    q[~np.isfinite(v)] = NULL16
    return q.astype(np.uint16)


def bundle_bytes(cache: "EvidenceCache") -> bytes:
    """Pack the evidence cache into one binary buffer.

    Layout: uint32 LE header length | header JSON (padded to 4 bytes) | column bytes.
    Header ``cols`` = {name: [dtype, byte offset from body start, count]}, offsets 4-byte aligned,
    so the client builds ``new Uint16Array(buf, base + off, n)`` views without copying.
    Statistics are computed at build time; the client only dequantises and draws.
    """
    import json

    keys = sorted(cache.ranked_keys(), key=lambda k: cache.index[k]["rank"])
    meta_fields = ("group_grade", "check_code", "rank", "case_type", "theta_shrunk", "score", "lfsr", "pi_stability",
                   "n_total", "n_eff_total", "lower", "upper", "sigma_good", "k_sigma", "good_grade")

    def clean(v):
        if isinstance(v, (np.floating, float)):
            return None if not np.isfinite(v) else float(v)
        if isinstance(v, np.integer):
            return int(v)
        return v

    meta = [{f: clean(cache.index[k].get(f)) for f in meta_fields} for k in keys]
    d_off, d_lo, d_hi, d_g, d_x, d_ng, d_nx = [0], [], [], [], [], [], []
    t_off, t_eff, t_se, t_n, t_wk = [0], [], [], [], []
    weeks: dict[str, int] = {}
    for k in keys:
        d = cache.dist.get(k) or {"lo": [], "hi": [], "good": [], "grade": [], "n_good": [], "n_grade": []}
        m = len(d["lo"])
        pad = lambda a: list(a) + [0] * (m - len(a))  # noqa: E731
        d_lo += d["lo"]; d_hi += d["hi"]; d_g += pad(d["good"]); d_x += pad(d["grade"])
        d_ng += pad(d["n_good"]); d_nx += pad(d["n_grade"]); d_off.append(d_off[-1] + m)
        tr = cache.trend.get(k, [])
        for t in tr:
            t_eff.append(t["effect"]); t_se.append(t["se"]); t_n.append(t["n"])
            t_wk.append(weeks.setdefault(t["week"], len(weeks)))
        t_off.append(t_off[-1] + len(tr))
    smax = float(max(max(d_g, default=0), max(d_x, default=0), 1e-9))
    semax = float(max(t_se, default=1.0)) or 1.0
    cols = {
        "d_off": np.asarray(d_off, np.uint32), "d_lo": np.asarray(d_lo, np.float32), "d_hi": np.asarray(d_hi, np.float32),
        "d_good": _q16(d_g, 0, smax), "d_grade": _q16(d_x, 0, smax),
        "d_ng": np.asarray(d_ng, np.uint32), "d_nx": np.asarray(d_nx, np.uint32),
        "t_off": np.asarray(t_off, np.uint32), "t_eff": _q16(t_eff, -1, 1), "t_se": _q16(t_se, 0, semax),
        "t_n": np.asarray(t_n, np.uint32), "t_wk": np.asarray(t_wk, np.uint16),
    }
    body, layout, off = [], {}, 0
    for name, arr in cols.items():
        b = arr.tobytes()
        layout[name] = [arr.dtype.name, off, int(arr.size)]
        body.append(b)
        off += len(b)
        padn = (-off) % 4
        if padn:
            body.append(b"\0" * padn)
            off += padn
    header = json.dumps({"version": 1, "keys": keys, "meta": meta, "weeks": list(weeks), "cols": layout,
                         "q": {"d_good": [0, smax], "d_grade": [0, smax], "t_eff": [-1, 1], "t_se": [0, semax]},
                         "null16": NULL16}, ensure_ascii=False).encode()
    header += b" " * ((-len(header)) % 4)
    return len(header).to_bytes(4, "little") + header + b"".join(body)
