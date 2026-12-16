"""Evidence pack exporter (spec 10.4): chart-ready aggregates only, never element-level values."""
from __future__ import annotations

import json
import shutil
import time
from pathlib import Path

import pandas as pd

from .results import ResultSource

_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}


def safe_name(raw: str, maxlen: int = 80) -> str:
    """Folder name that every OS accepts (Windows forbids <>:"/\\|?* and control characters,
    trailing dots/spaces, reserved names and very long paths). Changed names get a short hash
    of the original so two codes never share a folder; the manifest keeps the original."""
    import hashlib

    raw = str(raw)
    s = "".join(ch if (ch.isalnum() or ch in "-_.@+=,()[]") else "_" for ch in raw).rstrip(". ") or "_"
    if s.split(".")[0].upper() in _RESERVED:
        s = "_" + s
    if s != raw or len(s) > maxlen:
        h = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:8]
        s = f"{s[: maxlen - 9]}_{h}"
    return s


def _write(df: pd.DataFrame, base: Path, also_json: bool) -> None:
    df.to_parquet(base.with_suffix(".parquet"), index=False)
    if also_json:
        base.with_suffix(".json").write_text(df.to_json(orient="records", force_ascii=False), encoding="utf-8")


def export_evidence(src: ResultSource, findings: list[dict] | None = None, proposals: list[str] | None = None,
                    top_n: int = 10, also_json: bool = True, out_dir: Path | None = None) -> dict:
    job = src.job
    out = out_dir or (job.out_dir / "evidence")
    if out.exists():
        shutil.rmtree(out)
    (out / "findings").mkdir(parents=True)
    (out / "proposals").mkdir(parents=True)
    meta, msrc = src.table("meta_assoc")
    cases, _ = src.table("case_table")
    if not findings:
        top = meta[meta["score"] > 0].head(top_n)
        findings = [{"group_grade": r.group_grade, "check_code": r.check_code} for r in top.itertuples()]
    ctype = cases.set_index(["group_grade", "check_code"])["case_type"].to_dict()
    written, items = [], []
    for f in findings:
        fid = safe_name(f"{f['group_grade']}__{f['check_code']}")
        d = out / "findings" / fid
        d.mkdir()
        dist = src.distribution(f["group_grade"], f["check_code"])
        if dist:
            rows = []
            edges = dist["edges"]
            for g, counts in dist["counts"].items():
                tot = max(sum(counts), 1)
                for i, c in enumerate(counts):
                    lo = edges[i - 1] if i > 0 else None
                    hi = edges[i] if i < len(edges) else None
                    rows.append({"group": g, "bin": i, "lo": lo, "hi": hi, "count": int(c), "share": c / tot})
            _write(pd.DataFrame(rows), d / "dist", also_json)
        tr = src.trend(f["group_grade"], f["check_code"])
        if tr:
            _write(pd.DataFrame(tr), d / "trend", also_json)
        row = meta[(meta["group_grade"] == f["group_grade"]) & (meta["check_code"] == f["check_code"])]
        info = row.iloc[0].to_dict() if len(row) else {}
        info = {k: (None if pd.isna(v) else v) if not isinstance(v, (list, dict)) else v for k, v in info.items()}
        info["case_type"] = ctype.get((f["group_grade"], f["check_code"]))
        info["source"] = msrc
        (d / "meta.json").write_text(json.dumps(info, ensure_ascii=False, default=str, indent=2), encoding="utf-8")
        written.append(fid)
        items.append({"dir": f"findings/{fid}", "group_grade": f["group_grade"], "check_code": f["check_code"]})
    impact, isrc = src.table("grade_impact")
    trade, _ = src.table("tradeoff")
    sweet, _ = src.table("sweet_spot")
    pids = proposals or sorted(impact["proposal_id"].unique())
    pdirs = []
    for pid in pids:
        d = out / "proposals" / safe_name(str(pid))
        d.mkdir()
        pdirs.append({"dir": f"proposals/{d.name}", "proposal_id": str(pid)})
        _write(impact[impact["proposal_id"] == pid], d / "impact", also_json)
        _write(trade[trade["scenario_id"] == pid], d / "tradeoff", also_json)
        s = sweet[sweet["scenario_id"] == pid]
        (d / "sweet_spot.json").write_text(s.to_json(orient="records", force_ascii=False), encoding="utf-8")
    from ..pipeline import basis as rb

    rinfo = json.loads((job.out_dir / "results" / "results_info.json").read_text(encoding="utf-8")) \
        if (job.out_dir / "results" / "results_info.json").exists() else {}
    cmp = rb.compare(rinfo, rb.current(job), None)
    manifest = {"created": time.time(), "job_id": job.job_id, "config_hash": job.config_hash(),
                "result_basis": {"scope": rb._range(((rinfo.get("basis") or {}).get("S3") or {}).get("scope") or {}),
                                 "basis": rinfo.get("basis"), "earlier_settings": bool(cmp.get("stale")),
                                 "changed": cmp.get("diff", [])},
                "findings": written, "proposals": [str(p) for p in pids], "result_source": msrc,
                "folders": {"findings": items, "proposals": pdirs},
                "note": "aggregates only; no element-level values"}
    (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"dir": str(out), **manifest}
