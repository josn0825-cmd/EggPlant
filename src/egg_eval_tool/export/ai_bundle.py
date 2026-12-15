"""AI-bundle (spec 10.3): read-only result files for an analysis agent. No re-run trigger."""
from __future__ import annotations

import json
import shutil
import time
from pathlib import Path

import pandas as pd

from ..config import Job
from ..state.store import read_json


def export_ai_bundle(job: Job, out: Path | None = None, top: int = 200) -> Path:
    res = job.out_dir / "results"
    if not (res / "meta_assoc.parquet").exists():
        raise FileNotFoundError("no aggregated results yet")
    out = Path(out) if out else job.out_dir / "ai_bundle"
    tmp = out.with_name(f".{out.name}.tmp")
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    meta = pd.read_parquet(res / "meta_assoc.parquet")
    cases = pd.read_parquet(res / "case_table.parquet")
    f = meta[meta["score"] > 0].merge(cases[["group_grade", "check_code", "case_type", "two_sided_dir",
                                             "opposite_across_grades"]], on=["group_grade", "check_code"], how="left")
    f = f.sort_values("score", ascending=False)
    f.to_parquet(tmp / "findings.parquet", index=False)
    props = res / "criteria_proposal.parquet"
    p = pd.read_parquet(props) if props.exists() else pd.DataFrame()
    p.to_parquet(tmp / "criteria_proposal.parquet", index=False)
    info = read_json(res / "results_info.json", {}) or {}
    cfg = job.config
    methodology = {
        "tool": "egg_eval_tool", "generated": time.time(), "config_hash": job.config_hash(),
        "seed": cfg["work"].get("seed"), "good_grade": job.policy.good_grade(),
        "label_mode": job.policy.label_mode(), "analysis": cfg["analysis"], "targets": cfg.get("targets") or [],
        "s3": info.get("method"), "s7": info.get("s7"), "s8": info.get("s8"), "units": info.get("units"),
        "read_only": True,
    }
    (tmp / "methodology.json").write_text(json.dumps(methodology, ensure_ascii=False, indent=2, default=str),
                                          encoding="utf-8")
    lines = ["# 결과 요약", "", f"- 집계 tray: {info.get('units')} · 등급×평가항목 쌍: {info.get('pairs')} · "
             f"유의 쌍: {info.get('scored')}", ""]
    lines += ["## 상위 연관 (score A)", "", "| 등급 | 평가항목 | CASE | score A | δ(축소) |", "|---|---|---|---|---|"]
    for r in f.head(20).itertuples():
        lines.append(f"| {r.group_grade} | {r.check_code} | {r.case_type} | {r.score:.3f} | {r.theta_shrunk:+.3f} |")
    if len(p):
        lines += ["", "## 기준 제안", "", "| 등급 | 평가항목 | 현행 | 제안 | 판정 |", "|---|---|---|---|---|"]
        for r in p.head(30).itertuples():
            cur = f"{r.cur_lower if pd.notna(r.cur_lower) else ''}~{r.cur_upper if pd.notna(r.cur_upper) else ''}"
            new = f"{r.prop_lower if pd.notna(r.prop_lower) else ''}~{r.prop_upper if pd.notna(r.prop_upper) else ''}"
            lines.append(f"| {r.group_grade} | {r.check_code} | {cur} | {new} | {r.decision} |")
    ra = (info.get("s8") or {}).get("rank_agreement") or {}
    if ra and not ra.get("skipped"):
        lines += ["", f"순위 일치도: 상위 {ra.get('top')} 겹침 {ra.get('overlap', 0):.0%}, Spearman {ra.get('spearman')}"]
    lines += ["", "이 묶음은 읽기 전용입니다. 다시 실행하는 기능은 없습니다."]
    (tmp / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    if out.exists():
        shutil.rmtree(out)
    tmp.replace(out)
    return out
