"""Excel report for people (spec 10.1). Built only from real result tables; a sheet whose
table has not been computed yet is listed in README as pending, never filled with sample values."""
from __future__ import annotations

import json
import time
from pathlib import Path

import pandas as pd

from ..config import Job
from ..state.store import read_json



def _read(res: Path, name: str) -> pd.DataFrame | None:
    p = res / f"{name}.parquet"
    return pd.read_parquet(p) if p.exists() else None


def _limits(lo, hi) -> str:
    f = lambda x: f"{x:.6g}"  # noqa: E731
    if pd.notna(lo) and pd.notna(hi):
        return f"{f(lo)} ~ {f(hi)}"
    if pd.notna(lo):
        return f"≥ {f(lo)}"
    if pd.notna(hi):
        return f"≤ {f(hi)}"
    return "–"


MON_TYPE = {"new": "신규 아이템", "tighten": "기존 기준 강화", "other": "타 아이템", "mix": "혼합"}
MON_STATUS = {"candidate": "후보", "confirmed": "확정", "hold": "보류", "excluded": "제외"}
MON_COLS = {"group_grade": "등급", "check_code": "아이템", "type": "유형", "side": "기준 쪽", "limit": "판정 기준",
            "line_k": "선 위치(σ 안쪽)", "line": "모니터링선", "alert": "egg 주의 기준(마지널 비율)", "eggs": "egg 수",
            "eggs_with": "등급 나온 egg", "share_with": "마지널 비율(등급 나온 egg)", "share_without": "마지널 비율(그 외)",
            "capture": "Warning률", "burden": "부담률", "lift": "농축 배수", "val_capture": "검증 Warning률",
            "val_burden": "검증 부담률", "cut_off": "분포와 끊긴 값 비율", "position": "위치 유형", "grid_type": "그리드 유형", "unit": "권장 단위",
            "g_line_k": "그리드 단위 선 위치", "g_alert": "그리드 단위 주의 기준", "g_capture": "그리드 단위 Warning률",
            "g_burden": "그리드 단위 부담률", "mate_with": "등급 그리드의 나머지 원소 마지널 비율",
            "mate_expected": "같은 egg의 다른 그리드", "note": "비고"}


def monitor_sheets(job: Job) -> dict[str, pd.DataFrame]:
    """Default monitoring definitions and the user's decisions (both only when they exist)."""
    out: dict[str, pd.DataFrame] = {}
    m = _read(job.out_dir / "results", "monitor_def")
    if m is not None and len(m):
        d = m.assign(type=m["type"].map(MON_TYPE).fillna(m["type"]),
                     side=m["side"].map({"upper": "상한", "lower": "하한"}).fillna(""),
                     position=m["position"].map({"region": "영역형", "random": "산발형"}).fillna(""),
                     grid_type=m["grid_type"].map({"fixed": "고정 그리드형", "inner": "그리드 내 위치형", "whole": "그리드형"}).fillna("") if "grid_type" in m.columns else "",
                     unit=m["unit"].map({"egg": "egg 전체", "grid": "가장 나쁜 그리드"}).fillna("") if "unit" in m.columns else "",
                     note=m["note"].map({"no_limit": "그 방향의 판정 기준 없음", "no_sigma": "산포를 알 수 없음",
                                         "few_eggs": "egg 수 부족", "no_margin": "기준 근처(안쪽 3σ)에 값이 없음", "no_split": "기준 근처 값이 등급 유무로 갈리지 않음"}).fillna(""))
        out["모니터링 정의"] = d[[k for k in MON_COLS if k in d.columns]].rename(columns=MON_COLS)
    dec = read_json(job.out_dir / "decisions.json", {}) or {}
    if dec:
        rows = []
        for key, v in sorted(dec.items(), key=lambda kv: (list(MON_STATUS).index(kv[1].get("status", "hold")), kv[0])):
            g, c = key.split("|", 1)
            rows.append({"등급": g, "아이템": c, "판단": MON_STATUS.get(v.get("status"), ""), "유형": MON_TYPE.get(v.get("type"), ""),
                         "기준 쪽": {"upper": "상한", "lower": "하한"}.get(v.get("side"), ""),
                         "단위": {"egg": "egg 전체", "grid": "가장 나쁜 그리드"}.get(v.get("unit"), ""), "선 위치(σ 안쪽)": v.get("line_k"),
                         "모니터링선": v.get("line"), "egg 주의 기준": v.get("alert"), "Warning률": v.get("capture"),
                         "부담률": v.get("burden"), "검증 Warning률": v.get("val_capture"), "검증 부담률": v.get("val_burden"),
                         "메모": v.get("memo", ""),
                         "판단 시각": time.strftime("%Y-%m-%d %H:%M", time.localtime(v.get("updated", 0)))})
        out["확정 목록"] = pd.DataFrame(rows)
    return out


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

    from ..pipeline import basis as rb

    cmp = rb.compare(info, rb.current(job), None)
    s3b = (info.get("basis") or {}).get("S3") or {}
    stale = bool(cmp.get("stale"))
    suffix = "_이전설정" if stale else ""
    path = Path(path) if path else job.out_dir / f"report_{time.strftime('%Y%m%d_%H%M%S')}{suffix}.xlsx"
    path.parent.mkdir(parents=True, exist_ok=True)
    pair_cols = {"group_grade": "등급", "check_code": "평가 아이템", "stage_code": "단계", "path": "경로",
                 "theta_shrunk": "효과 δ(축소)", "ci_lo": "CI 하한", "ci_hi": "CI 상한", "lfsr": "방향 오류 확률",
                 "pi_stability": "안정성 π", "score": "설명력 점수", "score_C": "마지널 점수", "n_total": "표본",
                 "n_units_present": "tray 수", "tau2": "tray 간 차이", "i2": "I²", "margin_sigma": "마지널 σ",
                 "coverage": "도달률", "known_grades": "판정 등급"}
    readme = pd.DataFrame({"아이템": [
        "설정 상태", "분석 기간", "스크린 디스크립션 지문", "생성", "집계 tray", "등급 × 평가 아이템 쌍", "경로", "안정성 블록", "방법", "점수", "모니터링 정의(S7)",
        "순위 일치도(S8)"],
        "내용": [
        ("이전 설정 결과 · 바뀐 설정: " + ", ".join(f"{d['label']} {d['old']} → {d['new']}" for d in cmp["diff"])) if stale
        else ("현재 설정과 같음" if cmp.get("recorded") else "기록 없음 (이전 버전에서 만든 결과)"),
        rb._range(s3b.get("scope") or {}) if s3b else "–",
        f"{s3b.get('criteria') or '–'} ({s3b.get('n_checks') or '–'}개 아이템)" if s3b else "–",
        time.strftime("%Y-%m-%d %H:%M", time.localtime(info.get("generated", time.time()))),
        info.get("units"), info.get("pairs"), json.dumps(info.get("paths", {}), ensure_ascii=False),
        info.get("stability_blocks"), info.get("method", ""),
        "설명력 점수 = |δ축소| × π (방향 오류 확률 < 기준, π ≥ 기준) · 마지널 점수 = 마지널 비율 상승(로그, 축소) × π · A와 C는 별도 랭킹",
        _s7_note(info), _rank_note(info)]})
    by_grade = meta[meta["group_grade"] != good].groupby("group_grade").agg(
        평가쌍=("check_code", "count"), 유의=("score", lambda s: int((s > 0).sum())),
        최고점수=("score", "max")).reset_index().rename(columns={"group_grade": "등급"})
    top = meta[meta["score"] > 0].sort_values("score", ascending=False).groupby("group_grade").head(1)
    by_grade = by_grade.merge(top[["group_grade", "check_code"]].rename(columns={"group_grade": "등급", "check_code": "최상위 아이템"}),
                              on="등급", how="left")
    if len(ffs):
        lead = ffs.sort_values("share", ascending=False).groupby("group_grade").head(1)
        by_grade = by_grade.merge(lead[["group_grade", "gate_check_code", "share"]].rename(
            columns={"group_grade": "등급", "gate_check_code": "주 판정 아이템", "share": "판정 기여율"}), on="등급", how="left")
    full = meta.set_index(["group_grade", "check_code"])

    def case_sheet(kind):
        c = cases[cases["case_type"] == kind][["group_grade", "check_code", "two_sided_dir", "opposite_across_grades"]]
        c = c.join(full, on=["group_grade", "check_code"], rsuffix="_m")
        c = c.sort_values("score" if kind != "case1_weak" else "group_grade", ascending=kind == "case1_weak")
        return _fmt(c, {**pair_cols, "two_sided_dir": "방향", "opposite_across_grades": "등급 간 반대"})

    def screened_sheet():
        """Significant pairs set aside by the signal screening, with the reason and its evidence."""
        names = {"discrete": "이산형", "tail": "극단값 주도", "step": "계단형", "small": "효과 작음"}
        c = cases[cases["case_type"] == "screened"][["group_grade", "check_code"]]
        c = c.join(full, on=["group_grade", "check_code"], rsuffix="_m").sort_values("score_raw", ascending=False)
        c["screen"] = c["screen"].map(names).fillna(c["screen"])
        cols = {"group_grade": "등급", "check_code": "평가 아이템", "screen": "걸러진 이유", "score_raw": "이전 설명력 점수",
                "theta_shrunk": "효과 δ", "core_theta": "몸통 효과", "tail_share": "꼬리 기여율",
                "valley_ratio": "중간값 비율", "retention": "평활 유지율", "moran": "Moran's I", "halo": "전이 띠",
                "screen_basis": "근거", "screen_trays": "정밀 통계 tray"}
        return c[[k for k in cols if k in c.columns]].rename(columns=cols)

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
        **({"가비지 후보": screened_sheet()} if (cases["case_type"] == "screened").any() else {}),
        "판정기여율": ffs.rename(columns={"group_grade": "등급", "gate_check_code": "판정 아이템", "n_first_fail": "최초 불합격 수",
                                     "share": "기여율", "trend_slope": "주별 추세", "trend_z": "추세 z", "trend_weeks": "추세 주 수"}),
        "전체 점수": _fmt(meta.sort_values("score", ascending=False), pair_cols),
    }
    sheets.update(monitor_sheets(job))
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


def _s7_note(info: dict) -> str:
    s = info.get("s7")
    if not s:
        return "아직 없음"
    return (f"후보 쌍 {s.get('pairs')}개 중 {s.get('defined')}개 정의 · 표본 tray {s.get('replay_trays')}개 "
            f"(원소 {s.get('replay_elements')}개)")


def _rank_note(info: dict) -> str:
    r = (info.get("s8") or {}).get("rank_agreement") or {}
    if not r:
        return "아직 없음"
    if r.get("skipped"):
        return f"건너뜀: {r['skipped']}"
    return (f"상위 {r.get('top')} 겹침 {r.get('overlap', 0):.0%} · Spearman {r.get('spearman', float('nan')):.3f} "
            f"(발견 {r.get('discovery_weeks')}주 / 검증 {r.get('validation_weeks')}주)")
