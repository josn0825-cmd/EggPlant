"""Excel report for people (spec 10.1). Built only from real result tables; sheets whose
tables are not computed yet (S7/S8 = M3/M4) are listed in README as pending, never filled
with sample values."""
from __future__ import annotations

import json
import time
from pathlib import Path

import pandas as pd

from ..config import Job
from ..state.store import read_json

SHEETS_PENDING = ["합격기준_제안", "리스크", "등급간영향", "스윗스팟"]


def _fmt(df: pd.DataFrame, cols: dict[str, str]) -> pd.DataFrame:
    out = df[[c for c in cols if c in df.columns]].rename(columns=cols)
    return out


def export_excel(job: Job, path: str | Path | None = None) -> Path:
    res = job.out_dir / "results"
    info = read_json(res / "results_info.json", {}) or {}
    if not (res / "meta_assoc.parquet").exists():
        raise FileNotFoundError("no aggregated results yet: run the pipeline (S3) first")
    meta = pd.read_parquet(res / "meta_assoc.parquet")
    cases = pd.read_parquet(res / "case_table.parquet")
    ffs = pd.read_parquet(res / "first_fail_share.parquet") if (res / "first_fail_share.parquet").exists() else pd.DataFrame()
    good = job.policy.good_grade()

    path = Path(path) if path else job.out_dir / f"report_{time.strftime('%Y%m%d_%H%M')}.xlsx"
    path.parent.mkdir(parents=True, exist_ok=True)
    pair_cols = {"group_grade": "등급", "check_code": "평가항목", "stage_code": "단계", "path": "경로",
                 "theta_shrunk": "효과 δ(축소)", "ci_lo": "CI 하한", "ci_hi": "CI 상한", "lfsr": "lfsr",
                 "pi_stability": "안정성 π", "score": "score A", "score_C": "score C", "n_total": "표본",
                 "n_units_present": "tray 수", "tau2": "τ²", "i2": "I²", "margin_sigma": "마지널 σ",
                 "coverage": "도달률", "known_grades": "판정 등급"}
    readme = pd.DataFrame({"항목": [
        "생성", "집계 tray", "등급 × 평가항목 쌍", "경로", "안정성 블록", "방법", "점수", "미포함 시트"],
        "내용": [
        time.strftime("%Y-%m-%d %H:%M", time.localtime(info.get("generated", time.time()))),
        info.get("units"), info.get("pairs"), json.dumps(info.get("paths", {}), ensure_ascii=False),
        info.get("stability_blocks"), info.get("method", ""),
        "score A = |δ축소| × π (lfsr < 기준, π ≥ 기준) · score C = 마지널 비율 상승(로그, 축소) × π · A와 C는 별도 랭킹",
        ", ".join(SHEETS_PENDING) + " — 기준 재판정(M3)·검증(M4) 이후 추가"]})
    by_grade = meta[meta["group_grade"] != good].groupby("group_grade").agg(
        평가쌍=("check_code", "count"), 유의=("score", lambda s: int((s > 0).sum())),
        최고점수=("score", "max")).reset_index().rename(columns={"group_grade": "등급"})
    top = meta[meta["score"] > 0].sort_values("score", ascending=False).groupby("group_grade").head(1)
    by_grade = by_grade.merge(top[["group_grade", "check_code"]].rename(columns={"group_grade": "등급", "check_code": "최상위 항목"}),
                              on="등급", how="left")
    if len(ffs):
        lead = ffs.sort_values("share", ascending=False).groupby("group_grade").head(1)
        by_grade = by_grade.merge(lead[["group_grade", "gate_check_code", "share"]].rename(
            columns={"group_grade": "등급", "gate_check_code": "주 판정항목", "share": "판정 기여율"}), on="등급", how="left")
    full = meta.set_index(["group_grade", "check_code"])

    def case_sheet(kind):
        c = cases[cases["case_type"] == kind][["group_grade", "check_code", "two_sided_dir", "opposite_across_grades"]]
        c = c.join(full, on=["group_grade", "check_code"], rsuffix="_m")
        c = c.sort_values("score" if kind != "case1_weak" else "group_grade", ascending=kind == "case1_weak")
        return _fmt(c, {**pair_cols, "two_sided_dir": "방향", "opposite_across_grades": "등급 간 반대"})

    sheets = {
        "README": readme,
        "등급요약": by_grade,
        "CASE1": case_sheet("case1"),
        "CASE2": case_sheet("case2"),
        "CASE3": case_sheet("case3"),
        "양방향/반대연관": _fmt(cases[cases["opposite_across_grades"]].join(full, on=["group_grade", "check_code"],
                                                                     rsuffix="_m"),
                          {**pair_cols, "two_sided_dir": "방향"}),
        "CASE1_약함": case_sheet("case1_weak"),
        "판정기여율": ffs.rename(columns={"group_grade": "등급", "gate_check_code": "판정항목", "n_first_fail": "최초 불합격 수",
                                     "share": "기여율", "trend_slope": "주별 추세"}),
        "전체 점수": _fmt(meta.sort_values("score", ascending=False), pair_cols),
    }
    with pd.ExcelWriter(path, engine="openpyxl") as w:
        for name, df in sheets.items():
            safe = name.replace("/", "·")[:31]
            df.to_excel(w, sheet_name=safe, index=False)
            ws = w.sheets[safe]
            ws.freeze_panes = "A2"
            for col in ws.columns:
                width = max(len(str(col[0].value or "")), *(len(str(c.value)) for c in col[1:60] if c.value is not None), 6)
                ws.column_dimensions[col[0].column_letter].width = min(width + 2, 60)
    return path
