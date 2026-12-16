"""Excel report for people (spec 10.1). Built only from real result tables; a sheet whose
table has not been computed yet is listed in README as pending, never filled with sample values."""
from __future__ import annotations

import json
import time
from pathlib import Path

import pandas as pd

from ..config import Job
from ..state.store import read_json

S7_SHEETS = ["합격기준_제안", "리스크", "등급간영향", "스윗스팟"]
DECISION = {"adopt": "채택 권장", "propose": "제안", "review": "검토 필요", "keep": "유지"}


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


def s7_sheets(res: Path) -> dict[str, pd.DataFrame]:
    out = {}
    props, impact, sweet = _read(res, "criteria_proposal"), _read(res, "grade_impact"), _read(res, "sweet_spot")
    val = _read(res, "validation")
    if props is not None and len(props):
        p = props.copy()
        p["현행"] = [_limits(a, b) for a, b in zip(p["cur_lower"], p["cur_upper"])]
        p["제안"] = [_limits(a, b) for a, b in zip(p["prop_lower"], p["prop_upper"])]
        p["판정"] = p["decision"].map(DECISION).fillna(p["decision"])
        if val is not None and len(val):
            v = val.groupby("check_code").agg(검증_통과구간=("decision", lambda s: f"{int((s == 'pass').sum())}/{len(s)}"),
                                              검증_검출_최소=("recall", "min"), 검증_검출_최대=("recall", "max"))
            p = p.join(v, on="check_code")
        cols = {"group_grade": "등급", "check_code": "평가항목", "현행": "현행 기준", "제안": "제안 기준",
                "change": "변경", "auc": "AUC", "recall": "검출", "false_alarm": "과검", "target": "목표",
                "good_cur": "양품률 현행", "good_new": "양품률 제안", "side_effects": "부작용 등급 수", "판정": "판정",
                "검증_통과구간": "검증 통과 구간", "검증_검출_최소": "검증 검출 최소", "검증_검출_최대": "검증 검출 최대"}
        p["change"] = p.get("change", pd.Series(dtype=str)).map({"loosen": "완화", "tighten": "조임", "none": "유지"})
        out["합격기준_제안"] = _fmt(p, cols)
        r = p.assign(released=p.get("released_uncertain"), loss=p.get("good_loss"))
        out["리스크"] = _fmt(r, {"group_grade": "등급", "check_code": "평가항목", "제안": "제안 기준", "change": "변경",
                                "released": "측정 없이 통과로 바뀌는 비율", "loss": "양품 → 불량 비율",
                                "false_alarm": "과검", "side_effects": "부작용 등급 수", "판정": "판정"})
    if impact is not None and len(impact):
        i = impact.copy()
        i["이중 효과"] = i["side_effect"].map({True: "⚠ 상승", False: ""})
        out["등급간영향"] = _fmt(i.sort_values(["proposal_id", "side_effect", "delta"], ascending=[True, False, False]), {
            "proposal_id": "시나리오", "changed_checks_json": "기준점", "grade_code": "등급", "metric": "지표",
            "cur_value": "현행", "new_value": "변경 후", "delta": "증감", "target_type": "목표 종류",
            "target_value": "목표", "status": "상태", "이중 효과": "이중 효과"})
    if sweet is not None and len(sweet):
        s = sweet.copy()
        s["실현 가능"] = s["feasible"].map({True: "가능", False: "불가"})
        out["스윗스팟"] = _fmt(s, {"scenario_id": "시나리오", "checks_json": "조정 항목", "실현 가능": "실현 가능",
                                 "region_json": "가능 영역", "best_point_json": "대표점", "violation_sum": "초과 합",
                                 "conflict_pairs_json": "충돌 목표 쌍", "targets_json": "목표"})
    return out


MON_TYPE = {"new": "신규 아이템", "tighten": "기존 기준 강화", "other": "타 아이템", "mix": "혼합"}
MON_STATUS = {"candidate": "후보", "confirmed": "확정", "hold": "보류", "excluded": "제외"}
MON_COLS = {"group_grade": "등급", "check_code": "항목", "type": "유형", "side": "기준 쪽", "limit": "판정 기준",
            "line_k": "선 위치(σ 안쪽)", "line": "모니터링 선", "alert": "egg 주의 기준(마지널 비율)", "eggs": "egg 수",
            "eggs_with": "등급 나온 egg", "share_with": "마지널 비율(등급 나온 egg)", "share_without": "마지널 비율(그 외)",
            "capture": "포착률", "burden": "부담률", "lift": "농축 배수", "val_capture": "검증 포착률",
            "val_burden": "검증 부담률", "cut_off": "분포와 끊긴 값 비율", "position": "위치 유형", "note": "비고"}


def monitor_sheets(job: Job) -> dict[str, pd.DataFrame]:
    """Default monitoring definitions and the user's decisions (both only when they exist)."""
    out: dict[str, pd.DataFrame] = {}
    m = _read(job.out_dir / "results", "monitor_def")
    if m is not None and len(m):
        d = m.assign(type=m["type"].map(MON_TYPE).fillna(m["type"]),
                     side=m["side"].map({"upper": "상한", "lower": "하한"}).fillna(""),
                     position=m["position"].map({"region": "영역형", "random": "산발형"}).fillna(""),
                     note=m["note"].map({"no_limit": "그 방향의 판정 기준 없음", "no_sigma": "산포를 알 수 없음",
                                         "few_eggs": "egg 수 부족", "no_margin": "기준 근처 값이 없음"}).fillna(""))
        out["모니터링 정의"] = d[[k for k in MON_COLS if k in d.columns]].rename(columns=MON_COLS)
    dec = read_json(job.out_dir / "decisions.json", {}) or {}
    if dec:
        rows = []
        for key, v in sorted(dec.items(), key=lambda kv: (list(MON_STATUS).index(kv[1].get("status", "hold")), kv[0])):
            g, c = key.split("|", 1)
            rows.append({"등급": g, "항목": c, "판단": MON_STATUS.get(v.get("status"), ""), "유형": MON_TYPE.get(v.get("type"), ""),
                         "기준 쪽": {"upper": "상한", "lower": "하한"}.get(v.get("side"), ""), "선 위치(σ 안쪽)": v.get("line_k"),
                         "모니터링 선": v.get("line"), "egg 주의 기준": v.get("alert"), "포착률": v.get("capture"),
                         "부담률": v.get("burden"), "검증 포착률": v.get("val_capture"), "검증 부담률": v.get("val_burden"),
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
    extra = s7_sheets(res)

    from ..pipeline import basis as rb

    cmp = rb.compare(info, rb.current(job), None)
    s3b = (info.get("basis") or {}).get("S3") or {}
    stale = bool(cmp.get("stale"))
    suffix = "_이전설정" if stale else ""
    path = Path(path) if path else job.out_dir / f"report_{time.strftime('%Y%m%d_%H%M%S')}{suffix}.xlsx"
    path.parent.mkdir(parents=True, exist_ok=True)
    pair_cols = {"group_grade": "등급", "check_code": "평가항목", "stage_code": "단계", "path": "경로",
                 "theta_shrunk": "효과 δ(축소)", "ci_lo": "CI 하한", "ci_hi": "CI 상한", "lfsr": "lfsr",
                 "pi_stability": "안정성 π", "score": "score A", "score_C": "score C", "n_total": "표본",
                 "n_units_present": "tray 수", "tau2": "τ²", "i2": "I²", "margin_sigma": "마지널 σ",
                 "coverage": "도달률", "known_grades": "판정 등급"}
    readme = pd.DataFrame({"항목": [
        "설정 상태", "분석 기간", "기준표 지문", "생성", "집계 tray", "등급 × 평가항목 쌍", "경로", "안정성 블록", "방법", "점수", "기준 제안(S7)",
        "검증(S8)", "순위 일치도", "미포함 시트"],
        "내용": [
        ("이전 설정 결과 · 바뀐 설정: " + ", ".join(f"{d['label']} {d['old']} → {d['new']}" for d in cmp["diff"])) if stale
        else ("현재 설정과 같음" if cmp.get("recorded") else "기록 없음 (이전 버전에서 만든 결과)"),
        rb._range(s3b.get("scope") or {}) if s3b else "–",
        f"{s3b.get('criteria') or '–'} ({s3b.get('n_checks') or '–'}개 항목)" if s3b else "–",
        time.strftime("%Y-%m-%d %H:%M", time.localtime(info.get("generated", time.time()))),
        info.get("units"), info.get("pairs"), json.dumps(info.get("paths", {}), ensure_ascii=False),
        info.get("stability_blocks"), info.get("method", ""),
        "score A = |δ축소| × π (lfsr < 기준, π ≥ 기준) · score C = 마지널 비율 상승(로그, 축소) × π · A와 C는 별도 랭킹",
        _s7_note(info), _s8_note(info), _rank_note(info),
        ", ".join(x for x in S7_SHEETS if x not in extra) or "없음"]})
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

    def screened_sheet():
        """Significant pairs set aside by the signal screening, with the reason and its evidence."""
        names = {"discrete": "이산형", "tail": "극단값 주도", "step": "계단형", "small": "효과 작음"}
        c = cases[cases["case_type"] == "screened"][["group_grade", "check_code"]]
        c = c.join(full, on=["group_grade", "check_code"], rsuffix="_m").sort_values("score_raw", ascending=False)
        c["screen"] = c["screen"].map(names).fillna(c["screen"])
        cols = {"group_grade": "등급", "check_code": "평가항목", "screen": "걸러진 이유", "score_raw": "이전 score A",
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
        "판정기여율": ffs.rename(columns={"group_grade": "등급", "gate_check_code": "판정항목", "n_first_fail": "최초 불합격 수",
                                     "share": "기여율", "trend_slope": "주별 추세", "trend_z": "추세 z", "trend_weeks": "추세 주 수"}),
        "전체 점수": _fmt(meta.sort_values("score", ascending=False), pair_cols),
    }
    sheets.update(monitor_sheets(job))
    for k in S7_SHEETS:   # spec 10.1 order: proposals and risk after the CASE sheets
        if k in extra:
            sheets[k] = extra[k]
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
    return (f"후보 {s.get('candidates')}개 · 제안 {s.get('proposals')}건 · 재판정 tray {s.get('replay_trays')}개 "
            f"(원소 {s.get('replay_elements')}개, 판정 재현율 {s.get('replay_fidelity', float('nan')):.4f})")


def _s8_note(info: dict) -> str:
    s = info.get("s8")
    if not s:
        return "아직 없음"
    return f"구간 {s.get('groups', 0)}개(앞 70% 발견 · 뒤 30% 검증) · 채택 권장 {s.get('adopt', 0)}건"


def _rank_note(info: dict) -> str:
    r = (info.get("s8") or {}).get("rank_agreement") or {}
    if not r:
        return "아직 없음"
    if r.get("skipped"):
        return f"건너뜀: {r['skipped']}"
    return (f"상위 {r.get('top')} 겹침 {r.get('overlap', 0):.0%} · Spearman {r.get('spearman', float('nan')):.3f} "
            f"(발견 {r.get('discovery_weeks')}주 / 검증 {r.get('validation_weeks')}주)")
