"""S8: validation of proposals and of the ranking (spec 8, 5.16 "검증").

Time is cut into ``validation.groups`` consecutive groups (default 10); inside each group the
first ``discovery_share`` (default 70 %) is *discovery* and the rest *validation*.

* Proposals: every proposal's operating point is searched again on the discovery trays of
  the replay cache only, then checked on each group's validation trays: recall, false alarm,
  and the share of constraints that still hold (targets met, held grades not rising beyond
  their tolerance plus Poisson noise). A group passes when every constraint holds.
  A proposal is ``adopt`` when it passes in at least ``pass_share`` of the groups.
* Ranking: S3 is run separately on discovery and validation weeks; the top-N overlap and the
  Spearman correlation of score_A are reported (``rank_agreement``).
"""
from __future__ import annotations

import os
import time
from pathlib import Path

import numpy as np
import pandas as pd

from ..config import Job
from ..methods.replay import Move, ReplayCache
from ..schemas import SCHEMAS, check_schema
from ..state.store import FileStateStore, atomic_write_json, read_json, safe_replace
from .propose import Proposer
from .replay import replay_dir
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


def _constraints(p: Proposer, res_all, base_counts: np.ndarray, new_counts: np.ndarray, n: int, eggs: int) -> tuple[int, int]:
    """(held, total) constraints at the discovery point on one validation group."""
    rc = p.rc
    tol = float(p.hold["tolerance"])
    total = held = 0
    tmap = {t["group_grade"]: t for t in p.targets}
    for gi, g in enumerate(rc.grades):
        if g == rc.good:
            continue
        cur, new = float(base_counts[gi]), float(new_counts[gi])
        if cur == 0 and new == 0:
            continue
        t = tmap.get(g)
        if t is not None:
            lim = t["value"] * (n if t["type"] == "ratio" else eggs)
            ok = new <= max(lim, cur * (1 + tol)) + 2 * np.sqrt(max(lim, 1.0))
        else:
            ok = new <= cur * (1 + tol) + 2 * np.sqrt(max(cur, 1.0))
        total += 1
        held += int(ok)
    return held, total


def validate_proposals(job: Job, out_dir: Path, rc: ReplayCache, meta: pd.DataFrame | None) -> tuple[pd.DataFrame, pd.DataFrame]:
    vcfg = job.config["analysis"].get("validation", {})
    props = pd.read_parquet(out_dir / "criteria_proposal.parquet")
    if not len(props):
        return pd.DataFrame(columns=SCHEMAS["validation"]), props
    trays = list(range(len(rc.units)))
    parts = split_groups(trays, int(vcfg.get("groups", 10)), float(vcfg.get("discovery_share", 0.7)),
                         int(vcfg.get("min_val_trays", 3)))
    disc = [t for d, _ in parts for t in d]
    m_disc = rc.mask_for(disc)
    p = Proposer(job, rc, meta)
    rows, summary = [], {}
    for r in props.itertuples():
        code = r.check_code
        if code not in rc.pos:
            continue
        sid = f"V_{code}"
        trade, mvs, _ = p.scenario(sid, [code], m_disc)
        res = p.run_search(trade, sid, mvs)
        t_d = float(res.best_point["t1"])
        mv = mvs[0]
        cur = p._cur(mv)
        g = rc.gate(code)
        gi = rc.grades.index(g.grade_code) if g.grade_code in rc.grades else -1
        passes = []
        for k, (_, val) in enumerate(parts):
            if not val:
                continue
            mk = rc.mask_for(val)
            ts = np.array(sorted({cur, t_d}))
            grid = rc.grid([Move(code, mv.bound, ts)], mk)
            i_cur, i_new = int(np.searchsorted(ts, cur)), int(np.searchsorted(ts, t_d))
            base_c, new_c = grid["counts"][i_cur, 0], grid["counts"][i_new, 0]
            held, total = _constraints(p, res, base_c, new_c, grid["n"], grid["eggs"])
            f = rc.fails(code, mv.bound, t_d, mk)
            in_g = ((rc.base == gi) & ~rc.fixed)[mk]
            in_good = (rc.base == rc.good_i)[mk]
            ok = total == 0 or held == total
            passes.append(ok)
            rows.append({"group_grade": r.group_grade, "stage_code": r.stage_code, "check_code": code,
                         "split_group": k + 1, "recall": float(f[in_g].mean()) if in_g.any() else np.nan,
                         "false_alarm": float(f[in_good].mean()) if in_good.any() else np.nan,
                         "stability": held / total if total else 1.0, "decision": "pass" if ok else "fail",
                         "proposal_id": r.proposal_id, "disc_point": t_d, "n_val_trays": len(val)})
        same_side = np.sign(t_d - cur) == np.sign(
            (r.prop_upper if mv.bound == "upper" else r.prop_lower) - cur)
        summary[code] = {"pass_share": float(np.mean(passes)) if passes else np.nan, "disc_point": t_d,
                         "same_side": bool(same_side)}
    val = pd.DataFrame(rows, columns=list(dict.fromkeys(SCHEMAS["validation"] + ["proposal_id", "disc_point", "n_val_trays"])))
    need = float(vcfg.get("pass_share", 0.8))
    ps = props["check_code"].map(lambda c: summary.get(c, {}).get("pass_share", np.nan))
    props = props.assign(validation_pass_share=ps,
                         validation_point=props["check_code"].map(lambda c: summary.get(c, {}).get("disc_point", np.nan)))
    adopt = (props["decision"] == "propose") & (ps >= need) & props["check_code"].map(
        lambda c: summary.get(c, {}).get("same_side", False))
    props.loc[adopt, "decision"] = "adopt"
    props.loc[(props["decision"] == "propose") & ~adopt, "decision"] = "review"
    return val, props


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
    meta = pd.read_parquet(out_dir / "meta_assoc.parquet") if (out_dir / "meta_assoc.parquet").exists() else None
    info = {}
    if (replay_dir(job) / "_manifest.json").exists() and (out_dir / "criteria_proposal.parquet").exists():
        rc = ReplayCache(replay_dir(job))
        val, props = validate_proposals(job, out_dir, rc, meta)
        for name, df in (("validation", val), ("criteria_proposal", props)):
            missing = check_schema(name, df)
            if missing:
                raise AssertionError(f"{name} missing columns {missing}")
            tmp = out_dir / f".{name}.parquet.tmp"
            df.to_parquet(tmp, index=False)
            safe_replace(tmp, out_dir / f"{name}.parquet")
        info.update(proposals=len(props), adopt=int((props["decision"] == "adopt").sum()) if len(props) else 0,
                    groups=int(val["split_group"].nunique()) if len(val) else 0)
    if vcfg.get("rank_check", True):
        info["rank_agreement"] = rank_agreement(job, int(vcfg.get("rank_top", 50)))
    info["seconds"] = round(time.time() - t0, 2)
    ip = out_dir / "results_info.json"
    ri = read_json(ip, {}) or {}
    ri["s8"] = info
    from .basis import stamp
    ri.setdefault("basis", {})["S8"] = stamp(job, "S8")
    ri["tables"] = sorted(set(ri.get("tables", [])) | {"validation"})
    atomic_write_json(ip, ri)
    store.log("stage_done", stage=S8, seconds=info["seconds"], adopt=info.get("adopt"))
    if log:
        log(info)
    return info
