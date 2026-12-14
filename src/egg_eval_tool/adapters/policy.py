"""Policy helpers: a config-driven PolicyAdapter and label resolution (spec 5.3)."""
from __future__ import annotations

import numpy as np
import pandas as pd

from .base import CheckMeta


class ConfigPolicy:
    """PolicyAdapter built from ``policy_params`` when no adapter class is configured."""

    def __init__(self, good_grade: str = "g0001", label_mode: str = "provided",
                 grade_order: list[str] | None = None, stage_order: list[str] | None = None):
        self._good = good_grade
        self._mode = label_mode
        self._grades = list(grade_order or [])
        self._stages = list(stage_order or [])

    def good_grade(self) -> str:
        return self._good

    def label_mode(self) -> str:
        return self._mode

    def grade_order(self) -> list[str]:
        return self._grades

    def stage_order(self) -> list[str]:
        return self._stages


def first_fail_index(frame: pd.DataFrame, gate_checks: list[CheckMeta]) -> np.ndarray:
    """Index (into ``gate_checks`` sorted by order) of the first failing gate check, -1 if none."""
    gate_checks = sorted(gate_checks, key=lambda c: c.check_order)
    n = len(frame)
    first = np.full(n, -1, dtype=np.int32)
    undecided = np.ones(n, dtype=bool)
    for i, c in enumerate(gate_checks):
        if c.check_code not in frame.columns:
            continue
        fail = ~c.passes(frame[c.check_code].to_numpy())
        hit = fail & undecided
        first[hit] = i
        undecided &= ~hit
        if not undecided.any():
            break
    return first


def resolve_labels(frame: pd.DataFrame, gate_checks: list[CheckMeta], good_grade: str, mode: str) -> pd.Series:
    if mode == "provided":
        return frame["grade_code"].astype(str)
    if mode != "first_fail":
        raise ValueError(f"unknown label_mode {mode!r}")
    gate_checks = sorted(gate_checks, key=lambda c: c.check_order)
    idx = first_fail_index(frame, gate_checks)
    grades = np.array([c.grade_code for c in gate_checks] + [good_grade], dtype=object)
    return pd.Series(grades[np.where(idx >= 0, idx, len(gate_checks))], index=frame.index)
