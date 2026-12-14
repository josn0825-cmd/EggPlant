"""Reference CriteriaAdapter reading the normalised check catalog (spec 5.2.1, mode=file)."""
from __future__ import annotations

import math
from pathlib import Path

import pandas as pd

from .base import CheckMeta, ContractError, validate_checks

REQUIRED = ["check_code", "check_order", "stage_code", "direction", "is_gate", "is_composite"]
OPTIONAL = ["category", "grade_code", "lower", "upper", "unit"]


def _bool(v) -> bool:
    if isinstance(v, bool):
        return v
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return False
    return str(v).strip().lower() in ("1", "true", "t", "y", "yes", "o")


def _opt(v):
    if v is None:
        return None
    if isinstance(v, float) and math.isnan(v):
        return None
    if isinstance(v, str) and v.strip() == "":
        return None
    return v


def _float(v):
    v = _opt(v)
    return None if v is None else float(v)


class FileCriteriaAdapter:
    """Reads ``check_catalog.csv`` or ``.xlsx`` with the fixed header of spec 5.2.1."""

    def __init__(self, path: str):
        self.path = Path(path)

    def read_frame(self) -> pd.DataFrame:
        if not self.path.exists():
            raise FileNotFoundError(self.path)
        if self.path.suffix.lower() in (".xlsx", ".xls"):
            df = pd.read_excel(self.path, dtype={"check_code": str, "stage_code": str, "grade_code": str})
        else:
            df = pd.read_csv(self.path, dtype={"check_code": str, "stage_code": str, "grade_code": str})
        missing = [c for c in REQUIRED if c not in df.columns]
        if missing:
            raise ContractError(f"catalog missing required columns: {missing}")
        for c in OPTIONAL:
            if c not in df.columns:
                df[c] = None
        return df

    def list_checks(self) -> list[CheckMeta]:
        df = self.read_frame()
        checks = [
            CheckMeta(
                check_code=str(r.check_code),
                check_order=int(r.check_order),
                stage_code=str(r.stage_code),
                direction=str(r.direction).strip(),
                is_gate=_bool(r.is_gate),
                is_composite=_bool(r.is_composite),
                category=_opt(r.category),
                grade_code=_opt(r.grade_code),
                lower=_float(r.lower),
                upper=_float(r.upper),
                unit=_opt(r.unit),
            )
            for r in df.itertuples(index=False)
        ]
        checks.sort(key=lambda c: c.check_order)
        validate_checks(checks)
        return checks


def write_catalog(checks: list[CheckMeta], path: str | Path) -> Path:
    path = Path(path)
    df = pd.DataFrame([c.to_dict() for c in checks])
    cols = REQUIRED + OPTIONAL
    df = df[cols]
    if path.suffix.lower() == ".xlsx":
        df.to_excel(path, index=False)
    else:
        df.to_csv(path, index=False)
    return path
