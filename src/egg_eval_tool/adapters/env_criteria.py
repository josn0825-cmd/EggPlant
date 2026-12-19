"""Criteria tables per evaluation environment (current limits for each grade x item).

Each environment has one long table: one row = grade, item, lower, upper (unit optional).
Environments are tested in order. An element that comes out of environment 1 as the good
grade is tested again in environment 2 and takes that result; any other environment-1
grade is final. With checks ordered environment 1 first and environment 2 after, the
existing first-fail rule reproduces exactly this (environment-2 values are missing for
elements that were not retested, and missing counts as pass).

The same item may exist in both environments, so environment checks get the code
``<item>@<env id>`` (for example ``check_0012@E1``). Source adapters can use
``split_env_code`` to query each environment separately.
"""
from __future__ import annotations

import csv
import hashlib
import io
import math
from dataclasses import replace
from pathlib import Path

import pandas as pd

from .base import CheckMeta, ContractError

ENV_SEP = "@"
COLUMNS = ["grade", "item", "lower", "upper", "unit"]
ALIASES = {
    "grade": ["grade", "grade_code", "등급", "그레이드", "판정등급"],
    "item": ["item", "check", "check_code", "아이템", "아이템", "평가 아이템", "테스트", "test"],
    "lower": ["lower", "lsl", "low", "min", "하한", "하한값", "최소"],
    "upper": ["upper", "usl", "high", "max", "상한", "상한값", "최대"],
    "unit": ["unit", "단위"],
}
_ALIAS = {a.replace(" ", "").replace("_", "").lower(): k for k, al in ALIASES.items() for a in al}


def env_code(item: str, env_id: str) -> str:
    return f"{item}{ENV_SEP}{env_id}"


def split_env_code(code: str) -> tuple[str, str | None]:
    """``check_0012@E2`` -> (``check_0012``, ``E2``); a plain code -> (code, None)."""
    if ENV_SEP in code:
        item, env = code.rsplit(ENV_SEP, 1)
        return item, env
    return code, None


# ------------------------------------------------------------------ parsing
def _num(v):
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return None if isinstance(v, float) and math.isnan(v) else float(v)
    t = str(v).strip().replace(",", "")
    if t in ("", "-", "–", "nan", "NaN", "None"):
        return None
    return float(t)


def _header_map(cells: list) -> dict[str, int] | None:
    m = {}
    for i, c in enumerate(cells):
        k = _ALIAS.get(str(c or "").strip().replace(" ", "").replace("_", "").lower())
        if k and k not in m:
            m[k] = i
    return m if {"grade", "item"} <= m.keys() else None


def normalize_rows(rows: list[list], lenient: bool = False) -> dict:
    """Rows of cells (first row may be a header) -> {table, errors, warnings, header, columns, skipped}.

    ``lenient``: rows that cannot be read are skipped and counted instead of failing the table."""
    rows = [list(r) for r in rows if any(str(c).strip() for c in r if c is not None)]
    errors, warnings = [], []
    if not rows:
        return {"table": pd.DataFrame(columns=COLUMNS), "errors": ["표가 비어 있습니다"], "warnings": [],
                "header": False, "columns": [], "skipped": []}
    hm = _header_map(rows[0])
    header = hm is not None
    start = 1
    if hm is None:  # no header: grade, item, lower, upper, unit in this order
        hm, start = {k: i for i, k in enumerate(COLUMNS)}, 0
        warnings.append("머리글이 없어 열 순서를 등급 · 아이템 · 하한 · 상한 · 단위로 읽었습니다")
    for need in ("lower", "upper"):
        if need not in hm:
            warnings.append(f"‘{'하한' if need == 'lower' else '상한'}’ 열이 없습니다")
    out, seen = [], []
    for n, r in enumerate(rows[start:], start=start + 1):
        get = lambda k: r[hm[k]] if k in hm and hm[k] < len(r) else None  # noqa: E731
        g, it = str(get("grade") or "").strip(), str(get("item") or "").strip()
        if not g and not it:
            continue
        if it:
            seen.append(it)
        try:
            lo, hi = _num(get("lower")), _num(get("upper"))
        except ValueError:
            errors.append(f"{n}행: 하한/상한이 숫자가 아닙니다 ({get('lower')!r}, {get('upper')!r})")
            continue
        if not g or not it:
            errors.append(f"{n}행: 등급과 아이템이 모두 필요합니다")
            continue
        if lo is None and hi is None:
            errors.append(f"{n}행 {it}: 하한과 상한이 모두 비어 있습니다")
            continue
        if lo is not None and hi is not None and lo > hi:
            errors.append(f"{n}행 {it}: 하한({lo:g})이 상한({hi:g})보다 큽니다")
            continue
        unit = str(get("unit") or "").strip() or None
        out.append({"grade": g, "item": it, "lower": lo, "upper": hi, "unit": unit, "row": n})
    skipped = []
    if lenient:
        skipped, errors = errors, []
    s_seen = pd.Series(seen, dtype=object)
    items = sorted(s_seen[s_seen.duplicated(keep=False)].unique()) if len(s_seen) else []
    if items:
        errors.append(f"같은 환경에 같은 아이템이 두 번 이상 있습니다: {', '.join(items[:8])}"
                      + (f" 외 {len(items) - 8}개" if len(items) > 8 else ""))
    df = pd.DataFrame(out, columns=COLUMNS + ["row"])
    return {"table": df, "errors": errors, "warnings": warnings, "header": header,
            "columns": [k for k in COLUMNS if k in hm], "skipped": skipped}


def check_columns(res: dict) -> str | None:
    """A sheet needs a header row naming grade, item and at least one limit column."""
    if not res.get("header"):
        return "머리글 행(등급 · 아이템 · 하한/상한)을 찾지 못했습니다"
    if not ({"lower", "upper"} & set(res.get("columns") or [])):
        return "하한 또는 상한 열이 없습니다"
    return None


def parse_text(text: str) -> dict:
    """Cells copied from a spreadsheet (tab separated) or CSV text."""
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n").strip("\n")
    if not text.strip():
        return normalize_rows([])
    first = text.split("\n", 1)[0]
    delim = "\t" if "\t" in first else ("," if "," in first else None)
    if delim is None:
        rows = [line.split() for line in text.split("\n")]
    else:
        rows = list(csv.reader(io.StringIO(text), delimiter=delim))
    return normalize_rows(rows)


def read_excel_sheets(data: bytes, max_sheets: int = 2) -> list[tuple[str, dict]]:
    """First ``max_sheets`` sheets of a workbook -> [(sheet name, parsed)]."""
    book = pd.read_excel(io.BytesIO(data), sheet_name=None, header=None, dtype=object)
    out = []
    for name, df in list(book.items())[:max_sheets]:
        rows = df.where(pd.notna(df), None).values.tolist()
        out.append((str(name), normalize_rows(rows, lenient=True)))
    if not out:
        raise ContractError("엑셀에 시트가 없습니다")
    return out


def summary(df: pd.DataFrame) -> dict:
    return {"rows": int(len(df)), "grades": int(df["grade"].nunique()) if len(df) else 0,
            "items": int(df["item"].nunique()) if len(df) else 0}


def table_sha(df: pd.DataFrame) -> str:
    return hashlib.sha256(df[COLUMNS].to_csv(index=False).encode()).hexdigest()[:16]


def write_table(df: pd.DataFrame, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    df[COLUMNS].to_csv(tmp, index=False, encoding="utf-8-sig")
    tmp.replace(path)


def read_table(path: Path) -> pd.DataFrame:
    df = pd.read_csv(path, dtype={"grade": str, "item": str, "unit": str}, encoding="utf-8-sig")
    for c in COLUMNS:
        if c not in df.columns:
            df[c] = None
    return df


# --------------------------------------------------------------- catalog
def env_checks(envs: list[tuple[str, pd.DataFrame]], base: list[CheckMeta]) -> list[CheckMeta]:
    """Gate checks of each environment (in order) + base items that no environment covers
    (kept as non-gate analysis items)."""
    base_by = {c.check_code: c for c in base}
    covered = set()
    out: list[CheckMeta] = []
    order = 0
    for env_id, df in envs:
        for r in df.itertuples(index=False):
            item = str(r.item)
            lo = None if pd.isna(r.lower) else float(r.lower)
            hi = None if pd.isna(r.upper) else float(r.upper)
            direction = "range" if lo is not None and hi is not None else ("below" if hi is not None else "above")
            b = base_by.get(item)
            order += 1
            out.append(CheckMeta(
                check_code=env_code(item, env_id), check_order=order, stage_code=env_id, direction=direction,
                is_gate=True, is_composite=bool(b.is_composite) if b else False,
                category=b.category if b else None, grade_code=str(r.grade), lower=lo, upper=hi,
                unit=(None if r.unit is None or (isinstance(r.unit, float) and math.isnan(r.unit)) else str(r.unit))
                or (b.unit if b else None),
                env=env_id, item=item))
            covered.add(item)
    for c in sorted(base, key=lambda c: c.check_order):
        if c.check_code in covered:
            continue
        order += 1
        out.append(replace(c, check_order=order, is_gate=False, grade_code=None))
    return out


class EnvCriteriaOverlay:
    """Wraps any CriteriaAdapter: environment tables become the current gate criteria."""

    def __init__(self, base, tables: list[dict]):
        self.base = base
        self.tables = tables   # [{"id": "E1", "name": ..., "path": <abs path>}]

    def env_frames(self) -> list[tuple[str, pd.DataFrame]]:
        return [(t["id"], read_table(Path(t["path"]))) for t in self.tables]

    def list_checks(self) -> list[CheckMeta]:
        base = self.base.list_checks() if self.base is not None else []
        return env_checks(self.env_frames(), base)
