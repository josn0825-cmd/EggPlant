"""What a result was built from, so the UI can tell a result made under earlier settings.

Each S3/S7/S8 run stamps the part of the settings it depends on into ``results_info.json``;
``compare`` checks the stamp against the current settings and the trays now committed.
Settings that do not change results (workers, memory, storage, UI) are left out.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any

# result steps and the settings parts each one depends on (later steps inherit earlier ones)
STEP_PARTS = {"S3": ["scope", "criteria", "profile", "analysis"], "S7": ["monitor"], "S8": ["validate"]}
PART_LABEL = {"scope": "분석 범위", "criteria": "스크린 디스크립션", "profile": "구간 설정", "analysis": "분석 설정", "monitor": "모니터링 정의 설정",
              "validate": "검증 설정"}


def _h(obj: Any) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()[:12]


def _s(v: Any) -> str:
    return "" if v is None else str(v)


def current(job, wait: bool = True) -> dict:
    """The parts of the settings results depend on. ``wait=False`` (the status poll): when the check
    catalog is not in memory yet it is left out (``criteria`` None, ``pending`` True) instead of read."""
    cfg = job.config
    data, an = cfg.get("data") or {}, cfg.get("analysis") or {}
    work = cfg.get("work") or {}
    scope = {"date_from": _s(data.get("date_from")), "date_to": _s(data.get("date_to")),
             "trays": data.get("trays"), "stages": data.get("stages"), "checks": data.get("checks"),
             "window_days": work.get("window_days")}
    pending = not wait and not job.checks_ready()
    try:
        crit = None if pending else _crit_hash(job)
    except Exception:  # noqa: BLE001 - an unreadable catalog must not break the status view
        crit = None
    core = {k: v for k, v in an.items() if k not in ("replay", "validation", "monitor")}
    for k in ("screen", "grid"):   # the fill-in switches say which trays to process again, not what a result is
        if isinstance(core.get(k), dict) and "backfill" in core[k]:
            core[k] = {**core[k], "backfill": False}
    return {
        "scope": scope,
        "criteria": crit[0] if crit is not None else None,
        "n_checks": crit[1] if crit is not None else None,
        "pending": pending,
        "profile": _h([(an.get("stats") or {}).get("hist_bins"), (an.get("margin") or {}).get("k_sigma"),
                       (cfg.get("policy_params") or {}).get("good_grade")]),
        "analysis": _h([core, cfg.get("policy_params"), cfg.get("methodology")]),
        "monitor": _h([an.get("replay"), an.get("monitor")]),
        "validate": _h(an.get("validation")),
    }


_CRIT: dict = {}


def _crit_hash(job) -> tuple[str, int]:
    """(hash, count) of the catalog as far as results depend on it; hashed once per catalog object."""
    checks = job.checks()
    key = (id(checks[0]) if checks else 0, len(checks))
    hit = _CRIT.get("last")
    if hit and hit[0] == key and hit[1] is (checks[0] if checks else None):
        return hit[2]
    crit = [(c.check_code, c.check_order, c.direction, c.lower, c.upper, c.grade_code, c.is_gate, c.env) for c in checks]
    out = (_h(crit), len(crit))
    _CRIT["last"] = (key, checks[0] if checks else None, out)
    return out


def stamp(job, step: str, units: int | None = None) -> dict:
    """The parts of the current settings that ``step`` depends on."""
    cur = current(job)
    out = {p: cur[p] for p in STEP_PARTS[step]}
    if step == "S3":
        out.update(n_checks=cur["n_checks"], units=units)
    return out


def _range(scope: dict) -> str:
    a, b = scope.get("date_from") or "처음", scope.get("date_to") or "끝"
    return f"{a} ~ {b}"


def compare(info: dict | None, cur: dict, units_now: int | None) -> dict:
    """Per result step: fresh / stale / none, with the differences in plain words."""
    info = info or {}
    b = info.get("basis") or {}
    out: dict[str, Any] = {"recorded": bool(b), "steps": {}, "diff": []}
    if not b.get("S3"):
        return out
    s3 = b["S3"]
    diff = []
    if s3.get("scope") != cur["scope"]:
        old, new = s3.get("scope") or {}, cur["scope"]
        if _range(old) != _range(new):
            diff.append({"part": "scope", "label": "분석 기간", "old": _range(old), "new": _range(new)})
        for k, lab in (("trays", "tray 지정"), ("stages", "단계 지정"), ("checks", "아이템 지정"), ("window_days", "분석 창(일)")):
            if old.get(k) != new.get(k):
                diff.append({"part": "scope", "label": lab, "old": _s(old.get(k)) or "전체", "new": _s(new.get(k)) or "전체"})
    if cur["criteria"] is not None and s3.get("criteria") != cur["criteria"]:      # None: catalog not read (yet)
        diff.append({"part": "criteria", "label": "스크린 디스크립션", "old": f"{s3.get('n_checks') or '–'}개 아이템 · {_s(s3.get('criteria'))[:6]}",
                     "new": f"{cur['n_checks'] or '–'}개 아이템 · {_s(cur['criteria'])[:6]}"})
    if s3.get("profile") is not None and s3.get("profile") != cur["profile"]:
        diff.append({"part": "profile", "label": "구간 설정", "old": _s(s3.get("profile"))[:6], "new": _s(cur["profile"])[:6]})
    if s3.get("analysis") != cur["analysis"]:
        diff.append({"part": "analysis", "label": "분석 설정", "old": _s(s3.get("analysis"))[:6], "new": _s(cur["analysis"])[:6]})
    if units_now is not None and s3.get("units") is not None and int(units_now) != int(s3["units"]):
        diff.append({"part": "units", "label": "포함 tray", "old": str(s3["units"]), "new": str(units_now)})
    s7, s8 = b.get("S7"), b.get("S8")
    if s7 and s7.get("monitor") != cur["monitor"]:
        diff.append({"part": "monitor", "label": "모니터링 정의 설정", "old": _s(s7.get("monitor"))[:6], "new": _s(cur["monitor"])[:6]})
    if s8 and s8.get("validate") != cur["validate"]:
        diff.append({"part": "validate", "label": "검증 설정", "old": _s(s8.get("validate"))[:6], "new": _s(cur["validate"])[:6]})
    parts = {d["part"] for d in diff}
    base = bool(parts & {"scope", "criteria", "profile", "analysis", "units"})
    out["steps"] = {"S3": "stale" if base else "fresh",
                    "S7": "none" if not s7 else ("stale" if base or "monitor" in parts else "fresh"),
                    "S8": "none" if not s8 else ("stale" if base or "validate" in parts else "fresh")}
    out["diff"] = diff
    out["stale"] = any(v == "stale" for v in out["steps"].values())
    out["scope_changed"] = "scope" in parts
    # scope / criteria / bins change S0-S2 (tray list, histogram edges): a resumed run is needed;
    # otherwise re-aggregating the committed trays is enough
    out["needs_run"] = bool(parts & {"scope", "criteria", "profile"})
    out["result_scope"] = _range(s3.get("scope") or {})
    out["result_units"] = s3.get("units")
    out["current_scope"] = _range(cur["scope"])
    out["generated"] = info.get("generated")
    return out
