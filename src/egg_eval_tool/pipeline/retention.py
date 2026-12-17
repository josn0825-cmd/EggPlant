"""Rolling window, retention, result snapshots and the storage budget (spec 9.2, 9.3).

* Window: S3+ aggregate only trays whose ISO week starts within ``work.window_days`` of the
  newest tray (week resolution, same as the weekly merge). ``window_days`` 0/None = no window.
* Retention: committed weeks that fall out of the window are turned into monthly summaries
  (``after_window: monthly_summary``; grade x check effect / grade share / margin share as
  additive sums in ``<state>/longterm/<yyyy-mm>.parquet``) or dropped (``delete``). Their tray
  folders and weekly statistics are removed and the trays are recorded as *retired* so that
  they are never queried again. Monthly summaries older than ``summary_keep_years`` go.
* Snapshots: after every aggregation the small result tables are copied to
  ``<out>/snapshots/<time>/`` (latest ``snapshots_keep`` kept); the importance table gets the
  rank of each check in the previous snapshot (``rank_prev``).
* Budget: usage above ``storage_target_gb`` is a warning; at 90 % of ``storage_max_gb`` the
  replay cache, older snapshots (one kept) and the evidence pack are removed in that order;
  if usage would still exceed the maximum, new trays are paused until the user retires the
  oldest weeks (analysis data is never deleted without confirmation).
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

from ..config import Job
from ..state.store import FileStateStore, atomic_write_json, read_json, safe_replace
from .statsio import weekly_dir, weekly_index, week_of

GB = 1e9
NEAR_MAX = 0.9


# --------------------------------------------------------------------------- window
def _week_start(week: str) -> dt.date:
    y, w = week.split("-W")
    return dt.date.fromisocalendar(int(y), int(w), 1)


def window_start_week(times: list[str | None], window_days) -> str | None:
    """First ISO week inside the window (None = no window)."""
    if not window_days:
        return None
    ts = [t for t in times if t]
    if not ts:
        return None
    ref = max(dt.date.fromisoformat(str(t)[:10]) for t in ts)
    start = ref - dt.timedelta(days=int(window_days))
    return week_of(start.isoformat())


def in_window(unit_time: str | None, start_week: str | None) -> bool:
    if start_week is None or not unit_time:
        return True
    return _week_start(week_of(unit_time)) >= _week_start(start_week)


def retired(store: FileStateStore) -> dict:
    return read_json(store.root / "retired.json", {}) or {}


def filter_units(units: list, cfg: dict, store: FileStateStore) -> tuple[list, dict]:
    """Units to process: inside the window and not retired. Works on UnitRef or dicts."""
    get_t = (lambda u: u.get("unit_time")) if units and isinstance(units[0], dict) else (lambda u: u.unit_time)
    get_id = (lambda u: u["unit_id"]) if units and isinstance(units[0], dict) else (lambda u: u.unit_id)
    start = window_start_week([get_t(u) for u in units], cfg["work"].get("window_days"))
    gone = retired(store)
    keep = [u for u in units if in_window(get_t(u), start) and get_id(u) not in gone]
    return keep, {"window_start_week": start, "out_of_window": sum(1 for u in units if not in_window(get_t(u), start)),
                  "retired": sum(1 for u in units if get_id(u) in gone)}


# --------------------------------------------------------------------------- retention
def _longterm_dir(store: FileStateStore) -> Path:
    return store.root / "longterm"


def _summarise_week(store: FileStateStore, ids: list[str], week: str) -> pd.DataFrame:
    from .stages import S2
    from .statsio import load_table

    month = _week_start(week).strftime("%Y-%m")
    rows = []
    a = load_table(store, ids, "unit_assoc", columns=["group_grade", "check_code", "effect_size", "se", "n"])
    if len(a):
        a = a[np.isfinite(a["effect_size"]) & (a["se"] > 0)]
        w = 1 / a["se"].astype(float) ** 2
        e = a.assign(w=w, wy=w * a["effect_size"].astype(float), units=1).groupby(
            ["group_grade", "check_code"], observed=True)[["w", "wy", "n", "units"]].sum().reset_index()
        rows.append(e.assign(kind="effect"))
    g = load_table(store, ids, "groups")
    if len(g):
        gg = g.groupby("group_grade", observed=True)["n_elements"].sum().reset_index().rename(columns={"n_elements": "n"})
        gg["check_code"] = ""
        rows.append(gg.assign(kind="grade", units=len(ids)))
    st = None
    wp = weekly_dir(store) / f"{week}.parquet"
    if wp.exists():
        st = pd.read_parquet(wp, columns=["group_grade", "check_code", "n", "n_margin_low", "n_margin_high"])
    else:
        st = load_table(store, ids, "unit_stats")
    if st is not None and len(st):
        mm = st.assign(margin=st["n_margin_low"] + st["n_margin_high"]).groupby(
            ["group_grade", "check_code"], observed=True)[["n", "margin"]].sum().reset_index()
        rows.append(mm.assign(kind="margin"))
    if not rows:
        return pd.DataFrame()
    df = pd.concat(rows, ignore_index=True)
    for k in ("group_grade", "check_code"):
        df[k] = df[k].astype(str)
    df.insert(0, "month", month)
    return df


def _merge_month(path: Path, new: pd.DataFrame) -> None:
    keys = ["month", "kind", "group_grade", "check_code"]
    old = pd.read_parquet(path) if path.exists() else None
    df = pd.concat([old, new], ignore_index=True) if old is not None else new
    num = [c for c in df.columns if c not in keys]
    df = df.groupby(keys, dropna=False)[num].sum(min_count=1).reset_index()
    tmp = path.with_suffix(".tmp")
    df.to_parquet(tmp, index=False, compression="zstd")
    safe_replace(tmp, path)


def _done_by_week(store: FileStateStore) -> dict[str, list[str]]:
    from .stages import S2

    out: dict[str, list[str]] = {}
    for u in store.list_done(S2):
        m = read_json(store.unit_dir(u, S2) / "_DONE.json", {}) or {}
        w = week_of(m.get("unit_time"))
        if w:
            out.setdefault(w, []).append(u)
    return out


def retire_weeks(job: Job, weeks: list[str], mode: str | None = None) -> dict:
    """Summarise (or drop) whole weeks and remove their per-tray data. Idempotent."""
    from .stages import S2

    store = FileStateStore(job.state_dir)
    mode = mode or job.config["work"]["retention"].get("after_window", "monthly_summary")
    by_week = _done_by_week(store)
    idx = weekly_index(store)
    gone = retired(store)
    lt = _longterm_dir(store)
    done = []
    for w in sorted(set(weeks)):
        ids = sorted(set(by_week.get(w, [])) | set(idx.get(w, [])))
        ids = [u for u in ids if store.unit_dir(u, S2).exists()]
        if mode == "monthly_summary" and ids:
            s = _summarise_week(store, ids, w)
            if len(s):
                lt.mkdir(parents=True, exist_ok=True)
                _merge_month(lt / f"{s['month'].iloc[0]}.parquet", s)
        for u in ids:   # record before deleting: an interrupted retire never re-queries the tray
            gone[u] = w
        atomic_write_json(store.root / "retired.json", gone)
        for u in ids:
            shutil.rmtree(store.unit_dir(u, S2), ignore_errors=True)
        wp = weekly_dir(store) / f"{w}.parquet"
        if wp.exists():
            wp.unlink()
        if w in idx:
            idx.pop(w)
            atomic_write_json(weekly_dir(store) / "_index.json", idx)
        store.log("week_retired", week=w, trays=len(ids), mode=mode)
        done.append(w)
    return {"weeks": done, "mode": mode}


def apply_retention(job: Job) -> dict:
    store = FileStateStore(job.state_dir)
    w = job.config["work"]
    by_week = _done_by_week(store)
    times = [u.get("unit_time") for u in (store.read_global("s0_resolved", {}) or {}).get("units", [])]
    times += [_week_start(x).isoformat() for x in by_week]
    start = window_start_week(times, w.get("window_days"))
    out = {"window_start_week": start, "retired_weeks": []}
    mode = w["retention"].get("after_window", "monthly_summary")
    if start and mode in ("monthly_summary", "delete"):
        old = [wk for wk in by_week if _week_start(wk) < _week_start(start)]
        if old:
            out["retired_weeks"] = retire_weeks(job, old, mode)["weeks"]
    keep_years = w["retention"].get("summary_keep_years")
    lt = _longterm_dir(store)
    if keep_years and lt.exists() and start:
        limit = _week_start(start).replace(day=1)
        limit = limit.replace(year=limit.year - int(keep_years))
        for p in lt.glob("*.parquet"):
            if dt.date.fromisoformat(p.stem + "-01") < limit:
                p.unlink()
                store.log("longterm_pruned", month=p.stem)
    return out


# --------------------------------------------------------------------------- snapshots
def snapshot_results(job: Job) -> dict:
    res = job.out_dir / "results"
    snaps = job.out_dir / "snapshots"
    if not (res / "results_info.json").exists():
        return {}
    prev = sorted(p for p in snaps.glob("*") if p.is_dir()) if snaps.exists() else []
    imp_p = res / "importance.parquet"
    if imp_p.exists() and prev and (prev[-1] / "importance.parquet").exists():
        cur = pd.read_parquet(imp_p)
        old = pd.read_parquet(prev[-1] / "importance.parquet")
        old_rank = old.sort_values("importance_volume", ascending=False).reset_index(drop=True)
        rmap = {c: i + 1 for i, c in enumerate(old_rank["check_code"])}
        cur["rank_prev"] = cur["check_code"].map(rmap)
        cur["snapshot_prev"] = prev[-1].name
        tmp = res / ".importance.parquet.tmp"
        cur.to_parquet(tmp, index=False)
        safe_replace(tmp, imp_p)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    d = snaps / stamp
    n = 1
    while d.exists():
        d = snaps / f"{stamp}-{n}"
        n += 1
    tmp = snaps / f".{d.name}.tmp"
    tmp.mkdir(parents=True)
    for f in res.iterdir():
        if f.is_file() and (f.suffix == ".parquet" or f.name == "results_info.json") and not f.name.startswith("."):
            shutil.copy2(f, tmp / f.name)
    safe_replace(tmp, d)
    keep = max(1, int(job.config["work"].get("snapshots_keep", 5)))
    all_s = sorted(p for p in snaps.glob("*") if p.is_dir() and not p.name.startswith("."))
    for p in all_s[:-keep]:
        shutil.rmtree(p, ignore_errors=True)
    return {"snapshot": d.name, "kept": min(len(all_s), keep)}


# --------------------------------------------------------------------------- storage budget
def _size(p: Path) -> int:
    """Bytes under ``p``. Walks with ``os.scandir``: where the folder listing already carries the
    sizes (Windows) no file is touched one by one."""
    import os

    try:
        if not p.is_dir():
            return p.stat().st_size if p.exists() else 0
    except OSError:
        return 0
    total, stack = 0, [str(p)]
    while stack:
        try:
            with os.scandir(stack.pop()) as it:
                for e in it:
                    try:
                        if e.is_dir(follow_symlinks=False):
                            stack.append(e.path)
                        elif e.is_file(follow_symlinks=False):
                            total += e.stat(follow_symlinks=False).st_size
                    except OSError:
                        continue
        except OSError:
            continue
    return total


def storage_usage(job: Job) -> dict:
    s, o = job.state_dir, job.out_dir
    parts = {
        "unit_trays": _size(s / "units"),
        "stats_weekly": _size(s / "stats_weekly"),
        "replay": _size(s / "replay"),
        "longterm": _size(s / "longterm"),
        "results": _size(o / "results"),
        "snapshots": _size(o / "snapshots"),
        "evidence": _size(o / "evidence"),
        "fixtures": _size(o / "fixtures"),
        "ai_bundle": _size(o / "ai_bundle"),
        "reports": sum(_size(p) for p in o.glob("report_*.xlsx")) if o.exists() else 0,
    }
    # the rest of the state folder: everything beside the four folders counted above (no second walk over them)
    named = {"units", "stats_weekly", "replay", "longterm"}
    try:
        parts["state_other"] = sum(_size(c) for c in s.iterdir() if c.name not in named) if s.exists() else 0
    except OSError:
        parts["state_other"] = 0
    total = sum(parts.values())
    w = job.config["work"]
    target, mx = float(w["storage_target_gb"]) * GB, float(w["storage_max_gb"]) * GB
    level = "ok" if total <= target else ("over_target" if total < NEAR_MAX * mx else
                                          ("near_max" if total <= mx else "over_max"))
    return {"parts": parts, "total": total, "target": target, "max": mx, "level": level}


def cleanup_candidates(job: Job) -> list[dict]:
    """What may be removed without losing analysis data, in the order spec 9.3 uses."""
    out = []
    rp = job.state_dir / "replay"
    if _size(rp):
        out.append({"key": "replay", "label": "표본 캐시", "bytes": _size(rp), "note": "다음 모니터링 정의 계산 때 다시 만들어짐(재조회)"})
    snaps = sorted(p for p in (job.out_dir / "snapshots").glob("*") if p.is_dir()) if (job.out_dir / "snapshots").exists() else []
    if len(snaps) > 1:
        out.append({"key": "snapshots", "label": f"이전 스냅샷 {len(snaps) - 1}개", "bytes": sum(_size(p) for p in snaps[:-1]),
                    "note": "최근 1개는 남김"})
    ev = job.out_dir / "evidence"
    if _size(ev):
        out.append({"key": "evidence", "label": "이전 근거 패키지", "bytes": _size(ev), "note": "다시 내보낼 수 있음"})
    return out


def cleanup(job: Job, keys: list[str]) -> list[str]:
    store = FileStateStore(job.state_dir)
    done = []
    for k in keys:
        if k == "replay":
            shutil.rmtree(job.state_dir / "replay", ignore_errors=True)
        elif k == "snapshots":
            snaps = sorted(p for p in (job.out_dir / "snapshots").glob("*") if p.is_dir())
            for p in snaps[:-1]:
                shutil.rmtree(p, ignore_errors=True)
        elif k == "evidence":
            shutil.rmtree(job.out_dir / "evidence", ignore_errors=True)
        else:
            continue
        store.log("storage_cleanup", item=k)
        done.append(k)
    return done


def enforce_budget(job: Job, pending_units: int = 0) -> dict:
    """Auto-clean near the maximum; report whether new trays must wait for the user."""
    u = storage_usage(job)
    actions = []
    if u["total"] >= NEAR_MAX * u["max"]:
        for c in cleanup_candidates(job):
            actions += cleanup(job, [c["key"]])
            u = storage_usage(job)
            if u["total"] < NEAR_MAX * u["max"]:
                break
    growth = per_unit_growth(job)
    projected = u["total"] + growth * max(pending_units, 0)
    blocked = u["total"] >= u["max"] or (pending_units > 0 and projected > u["max"] and u["total"] >= NEAR_MAX * u["max"])
    return {**u, "actions": actions, "per_unit_bytes": growth, "projected": projected, "blocked": bool(blocked),
            "warn_projected": bool(projected > u["max"])}


def per_unit_growth(job: Job) -> float:
    from .stages import S2

    store = FileStateStore(job.state_dir)
    n = len(store.list_done(S2))
    if not n:
        return 0.0
    return (_size(job.state_dir / "units") + _size(job.state_dir / "stats_weekly")) / n


def oldest_weeks(job: Job, n: int = 1) -> list[str]:
    store = FileStateStore(job.state_dir)
    return sorted(_done_by_week(store))[:n]


__all__ = ["filter_units", "apply_retention", "retire_weeks", "snapshot_results", "storage_usage",
           "enforce_budget", "cleanup_candidates", "cleanup", "oldest_weeks", "window_start_week"]
_ = json
