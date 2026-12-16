"""Reading per-unit statistics and weekly compaction of ``unit_stats`` (spec 5.9).

``unit_stats`` is committed per tray. Once every tray of an ISO week is committed, the week's
rows are summed into ``stats_weekly/<yyyy-Www>.parquet`` and the per-tray file is removed from
each tray directory (the tray stays DONE: its marker is rewritten with a new checksum and
``stats_compacted`` set to the week). Readers use ``load_stats`` and never care which form a
tray is in.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import shutil
import time
from pathlib import Path

import numpy as np
import pandas as pd

from ..state.store import MARKER, FileStateStore, atomic_write_json, dir_checksum, read_json, safe_replace

S2 = "S2_unit_association"  # same as pipeline.stages.S2 (kept here to avoid an import cycle)
SUM_COLS = ["n", "n_null", "n_reached", "sum", "sumsq", "n_out_low", "n_out_high", "n_margin_low", "n_margin_high"]
KEYS = ["stage_code", "group_grade", "check_code"]


def week_of(unit_time: str | None) -> str | None:
    if not unit_time:
        return None
    try:
        d = dt.date.fromisoformat(str(unit_time)[:10])
    except ValueError:
        return None
    y, w, _ = d.isocalendar()
    return f"{y}-W{w:02d}"


def _dense(idx_col, cnt_col) -> tuple[np.ndarray, int]:
    lens = np.fromiter((len(x) for x in idx_col), int, len(idx_col))
    nb = int(max((max(x) for x in idx_col if len(x)), default=-1)) + 1
    dense = np.zeros((len(idx_col), max(nb, 1)), np.int64)
    if lens.sum():
        rows = np.repeat(np.arange(len(idx_col)), lens)
        cols = np.concatenate([np.asarray(x, int) for x in idx_col if len(x)])
        vals = np.concatenate([np.asarray(x, np.int64) for x in cnt_col if len(x)])
        np.add.at(dense, (rows, cols), vals)
    return dense, nb


def sum_stats(df: pd.DataFrame, keys: list[str] = KEYS) -> pd.DataFrame:
    """Sum unit_stats rows over everything but ``keys`` (counts add, min/max combine, hist adds)."""
    if df.empty:
        return df
    codes, uniq = pd.MultiIndex.from_frame(df[keys]).factorize()
    out = pd.DataFrame(uniq.to_list(), columns=keys)
    for c in SUM_COLS:
        out[c] = np.bincount(codes, weights=df[c].to_numpy(float), minlength=len(uniq))
    for c in ("n", "n_null", "n_reached") + tuple(x for x in SUM_COLS if x.startswith("n_")):
        out[c] = out[c].round().astype(np.int64)
    mn = pd.Series(df["min"].to_numpy(float)).groupby(codes).min()
    mx = pd.Series(df["max"].to_numpy(float)).groupby(codes).max()
    out["min"] = mn.reindex(range(len(uniq))).to_numpy()
    out["max"] = mx.reindex(range(len(uniq))).to_numpy()
    dense, nb = _dense(df["hist_idx"].to_numpy(), df["hist_cnt"].to_numpy())
    agg = np.zeros((len(uniq), dense.shape[1]), np.int64)
    np.add.at(agg, codes, dense)
    out["hist_idx"] = [np.flatnonzero(r).astype(np.int16).tolist() for r in agg]
    out["hist_cnt"] = [r[r > 0].astype(np.int64).tolist() for r in agg]
    out["bin_edges_version"] = df["bin_edges_version"].iloc[0]
    if "n_units" in df.columns:
        out["n_units"] = np.bincount(codes, weights=df["n_units"].to_numpy(float), minlength=len(uniq)).astype(int)
    else:
        unit = df["tray_id"] if "tray_id" in df.columns else df.get("period", pd.Series(0, index=df.index))
        out["n_units"] = pd.Series(unit.to_numpy()).groupby(codes).nunique().reindex(range(len(uniq))).to_numpy()
    return out


def dense_hist(df: pd.DataFrame) -> np.ndarray:
    return _dense(df["hist_idx"].to_numpy(), df["hist_cnt"].to_numpy())[0]


# -------------------------------------------------------------------- weekly
def weekly_dir(store: FileStateStore) -> Path:
    return store.root / "stats_weekly"


def weekly_index(store: FileStateStore) -> dict:
    return read_json(weekly_dir(store) / "_index.json", {}) or {}


def _drop_stats_file(store: FileStateStore, unit_id: str, week: str) -> None:
    """Rewrite a DONE tray directory without unit_stats (atomic swap, marker re-checksummed)."""
    d = store.unit_dir(unit_id, S2)
    marker = read_json(d / MARKER, {}) or {}
    if marker.get("stats_compacted"):
        return
    tmp = d.with_name(f".compact-{d.name}-{time.time_ns()}")
    tmp.mkdir()
    for f in d.iterdir():
        if f.name in (MARKER, "unit_stats.parquet"):
            continue
        os.link(f, tmp / f.name) if hasattr(os, "link") else shutil.copy2(f, tmp / f.name)
    marker = {**marker, "checksum": dir_checksum(tmp), "stats_compacted": week}
    atomic_write_json(tmp / MARKER, marker)
    trash = d.with_name(f".trash-{d.name}-{time.time_ns()}")
    safe_replace(d, trash)
    safe_replace(tmp, d)
    shutil.rmtree(trash, ignore_errors=True)


def compact_weeks(store: FileStateStore, units: list[dict], done: set[str]) -> list[str]:
    """Merge every fully committed week. Safe to interrupt: the weekly file is committed (and
    indexed) before tray files are dropped, and both steps are idempotent."""
    by_week: dict[str, list[str]] = {}
    for u in units:
        w = week_of(u.get("unit_time"))
        if w:
            by_week.setdefault(w, []).append(u["unit_id"])
    idx = weekly_index(store)
    wdir = weekly_dir(store)
    wdir.mkdir(parents=True, exist_ok=True)
    merged = []
    for week, ids in sorted(by_week.items()):
        if not set(ids) <= done:
            continue
        if week not in idx:
            frames = [pd.read_parquet(store.unit_dir(u, S2) / "unit_stats.parquet") for u in ids
                      if (store.unit_dir(u, S2) / "unit_stats.parquet").exists()]
            if len(frames) < len(ids):
                continue  # some tray files already gone without an index entry: leave the week alone
            s = sum_stats(pd.concat(frames, ignore_index=True))
            s.insert(0, "week", week)
            tmp = wdir / f".{week}.parquet.tmp"
            s.to_parquet(tmp, index=False, compression="zstd")
            safe_replace(tmp, wdir / f"{week}.parquet")
            idx[week] = sorted(ids)
            atomic_write_json(wdir / "_index.json", idx)
            store.log("stats_week_merged", week=week, units=len(ids))
            merged.append(week)
        else:
            late = [u for u in ids if u not in idx[week]
                    and (store.unit_dir(u, S2) / "unit_stats.parquet").exists()]
            wp = wdir / f"{week}.parquet"
            if late and wp.exists():   # trays of an already merged week (incremental runs)
                frames = [pd.read_parquet(wp).drop(columns=["week"])] + \
                         [pd.read_parquet(store.unit_dir(u, S2) / "unit_stats.parquet").assign(n_units=1) for u in late]
                s = sum_stats(pd.concat(frames, ignore_index=True))
                s.insert(0, "week", week)
                tmp = wdir / f".{week}.parquet.tmp"
                s.to_parquet(tmp, index=False, compression="zstd")
                safe_replace(tmp, wp)
                idx[week] = sorted(set(idx[week]) | set(late))
                atomic_write_json(wdir / "_index.json", idx)
                store.log("stats_week_merged", week=week, units=len(late), late=True)
                merged.append(week)
        for u in idx[week]:
            _drop_stats_file(store, u, week)
    return merged


def load_stats(store: FileStateStore, unit_ids: list[str], filters: list | None = None,
               columns: list[str] | None = None) -> pd.DataFrame:
    """unit_stats for the given trays: weekly merged rows (``period`` = week) for compacted
    weeks fully inside ``unit_ids``, per-tray rows (``period`` = tray id) for the rest."""
    want = set(unit_ids)
    idx = weekly_index(store)
    frames = []
    covered = set()
    for week, ids in idx.items():
        if set(ids) <= want:
            p = weekly_dir(store) / f"{week}.parquet"
            if p.exists():
                cols = None if columns is None else list(dict.fromkeys(columns + ["n_units"]))
                f = pd.read_parquet(p, filters=filters, columns=cols)
                f = f.assign(period=week)
                if "tray_id" not in f.columns and (columns is None or "tray_id" in columns):
                    f.insert(0, "tray_id", week)   # merged rows: the period stands in for the tray
                frames.append(f)
                covered |= set(ids)
    for u in sorted(want - covered):
        p = store.unit_dir(u, S2) / "unit_stats.parquet"
        if p.exists():
            f = pd.read_parquet(p, filters=filters, columns=columns)
            frames.append(f.assign(period=u, n_units=1))
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


def sum_stats_streaming(store: FileStateStore, unit_ids: list[str], keys: list[str] = KEYS) -> pd.DataFrame:
    """Total statistics over the given trays, one file at a time (memory stays at one week)."""
    want = set(unit_ids)
    idx = weekly_index(store)
    paths, covered = [], set()
    for week, ids in idx.items():
        if set(ids) <= want and (weekly_dir(store) / f"{week}.parquet").exists():
            paths.append(weekly_dir(store) / f"{week}.parquet")
            covered |= set(ids)
    paths += [store.unit_dir(u, S2) / "unit_stats.parquet" for u in sorted(want - covered)
              if (store.unit_dir(u, S2) / "unit_stats.parquet").exists()]
    acc = None
    batch: list[pd.DataFrame] = []
    for i, p in enumerate(paths):
        f = pd.read_parquet(p)
        if "n_units" not in f.columns:
            f["n_units"] = 1
        batch.append(f)
        if len(batch) >= 8 or i == len(paths) - 1:
            parts = ([acc] if acc is not None else []) + batch
            acc = sum_stats(pd.concat(parts, ignore_index=True), keys)
            batch = []
    return acc if acc is not None else pd.DataFrame()


def load_table(store: FileStateStore, unit_ids: list[str], table: str, filters: list | None = None,
               columns: list[str] | None = None) -> pd.DataFrame:
    if table == "unit_stats":
        return load_stats(store, unit_ids, filters, columns)
    frames, empty = [], None
    for u in unit_ids:
        p = store.unit_dir(u, S2) / f"{table}.parquet"
        if p.exists():
            f = pd.read_parquet(p, filters=filters, columns=columns)
            if len(f):
                frames.append(f)
            elif empty is None:
                empty = f
    # an empty tray table (e.g. no gate failure in that tray) is stored with untyped columns;
    # concatenating it would turn every numeric column into object, so it is left out
    if not frames:
        return empty if empty is not None else pd.DataFrame()
    return pd.concat(frames, ignore_index=True)


def json_default(o):
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (np.floating,)):
        return float(o)
    return str(o)


__all__ = ["compact_weeks", "load_stats", "load_table", "sum_stats", "dense_hist", "week_of", "json_default"]
_ = json  # keep import for callers that dump with json_default
