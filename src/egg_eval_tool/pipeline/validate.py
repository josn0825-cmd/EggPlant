"""S8: does the ranking hold over time?

Time is cut into ``validation.groups`` consecutive groups (default 10); inside each group the
first ``discovery_share`` (default 70 %) is *discovery* and the rest *validation*. S3 is run
separately on the discovery and on the validation weeks; the overlap of the top-N and the
Spearman correlation of score A are reported (``rank_agreement``). Monitoring definitions
carry their own later-period figures (see ``monitor``).
"""
from __future__ import annotations

import time
from pathlib import Path

import numpy as np
import pandas as pd

from ..config import Job
from ..state.store import FileStateStore, atomic_write_json, read_json
from .statsio import week_of

S8 = "S8_validation"


def split_groups(items: list, groups: int, share: float, min_val: int = 1) -> list[tuple[list, list]]:
    """[(discovery, validation)] per time group; a group of one item has no validation part.

    The number of groups shrinks so that every group keeps at least ``min_val`` items for
    validation (one validation tray per group decides pass/fail by chance)."""
    if not items:
        return []
    per_group = max(2, int(np.ceil(min_val / max(1 - share, 1e-9))))
    k = max(1, min(int(groups), len(items) // 2 or 1, len(items) // per_group or 1))
    out = []
    for chunk in np.array_split(np.arange(len(items)), k):
        chunk = [items[i] for i in chunk]
        nd = int(np.ceil(len(chunk) * share))
        nd = min(max(nd, 1), len(chunk) - 1) if len(chunk) > 1 else 1
        if len(chunk) > 1:   # keep min_val for validation when the group allows it (half at most)
            nd = min(nd, len(chunk) - min(min_val, len(chunk) // 2))
        out.append((chunk[:nd], chunk[nd:]))
    return out


def rank_agreement(job: Job, top: int = 50) -> dict:
    """Top-N overlap and Spearman of score_A between discovery and validation weeks."""
    from .aggregate import meta_for_units
    from .stages import S2

    store = FileStateStore(job.state_dir)
    vcfg = job.config["analysis"].get("validation", {})
    units = (store.read_global("s0_resolved", {}) or {}).get("units", [])
    done = set(store.list_done(S2))
    weeks: dict[str, list[str]] = {}
    for u in units:
        if u["unit_id"] in done:
            weeks.setdefault(week_of(u.get("unit_time")) or "?", []).append(u["unit_id"])
    wk = sorted(weeks)
    if len(wk) < 2:
        return {"skipped": "기간이 2주 미만"}
    parts = split_groups(wk, int(vcfg.get("groups", 10)), float(vcfg.get("discovery_share", 0.7)))
    dw = [w for d, _ in parts for w in d]
    vw = [w for _, v in parts for w in v]
    if not vw:
        return {"skipped": "검증 구간 없음"}
    order = {u["unit_id"]: i for i, u in enumerate(units)}
    prof = store.read_global("s1_profile", {}) or {}
    ids_d = [u for w in dw for u in weeks[w]]
    ids_v = [u for w in vw for u in weeks[w]]
    md = meta_for_units(job, store, ids_d, order, prof)
    mv = meta_for_units(job, store, ids_v, order, prof)
    key = lambda m: (m["group_grade"].astype(str) + "|" + m["check_code"].astype(str))  # noqa: E731
    sd = pd.Series(md["score"].to_numpy(), index=key(md))
    sv = pd.Series(mv["score"].to_numpy(), index=key(mv))
    td = set(sd[sd > 0].sort_values(ascending=False).head(top).index)
    tv = set(sv[sv > 0].sort_values(ascending=False).head(top).index)
    union = sorted(td | tv)
    rho = np.nan
    if len(union) >= 3:
        a = sd.reindex(union).fillna(0).rank()
        b = sv.reindex(union).fillna(0).rank()
        rho = float(np.corrcoef(a, b)[0, 1]) if a.std() > 0 and b.std() > 0 else np.nan
    denom = max(min(len(td), len(tv)), 1)
    return {"top": top, "discovery_weeks": len(dw), "validation_weeks": len(vw), "groups": len(parts),
            "top_discovery": len(td), "top_validation": len(tv), "overlap": len(td & tv) / denom,
            "spearman": rho}


def run_validate(job: Job, out_dir: Path | None = None, log=None) -> dict:
    t0 = time.time()
    out_dir = Path(out_dir) if out_dir else job.out_dir / "results"
    store = FileStateStore(job.state_dir)
    vcfg = job.config["analysis"].get("validation", {})
    info = {}
    if vcfg.get("rank_check", True):
        info["rank_agreement"] = rank_agreement(job, int(vcfg.get("rank_top", 50)))
    info["seconds"] = round(time.time() - t0, 2)
    ip = out_dir / "results_info.json"
    ri = read_json(ip, {}) or {}
    ri["s8"] = info
    from .basis import stamp
    ri.setdefault("basis", {})["S8"] = stamp(job, "S8")
    atomic_write_json(ip, ri)
    store.log("stage_done", stage=S8, seconds=info["seconds"])
    if log:
        log(info)
    return info
