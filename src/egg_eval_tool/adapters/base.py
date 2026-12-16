"""Adapter contracts (spec section 5.1-5.3).

The skeleton consumes only these interfaces. Concrete implementations that touch
real data sources are injected through the job config and are never imported by
this package.
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Any, Literal, Protocol, runtime_checkable

import pandas as pd

# --------------------------------------------------------------------------- #
# Value objects
# --------------------------------------------------------------------------- #

KEY_COLUMNS = ["tray_id", "egg_id", "element_id"]
LABEL_COLUMN = "grade_code"
META_COLUMNS = [
    "stage_code",
    "check_time",
    "equipment_id",
    "position_ring",
    "position_sector",
    "position_edge",
    "position_x",      # map coordinates of the element on its egg (optional; enable the map screening)
    "position_y",
    "grid_x",          # index of the square grid the element belongs to (optional; enables the grid views)
    "grid_y",
    "farm_id",
]
RESERVED_COLUMNS = KEY_COLUMNS + [LABEL_COLUMN] + META_COLUMNS

DIRECTIONS = ("range", "below", "above")


@dataclass(frozen=True)
class UnitRef:
    """Reference to one work unit (a tray)."""

    unit_id: str
    unit_time: str | None = None  # ISO date/time used for ordering, windows, weekly buckets
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class CheckMeta:
    """Metadata of one evaluation check (spec 5.2)."""

    check_code: str
    check_order: int
    stage_code: str
    direction: Literal["range", "below", "above"]
    is_gate: bool
    is_composite: bool
    category: str | None = None
    grade_code: str | None = None
    lower: float | None = None
    upper: float | None = None
    unit: str | None = None
    env: str | None = None    # evaluation environment id when the check comes from an environment table
    item: str | None = None   # source item code (check_code without the environment suffix)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def passes(self, values):
        """Vectorised pass test. NaN counts as pass (not measured)."""
        import numpy as np

        v = np.asarray(values, dtype="float64")
        ok = np.ones(v.shape, dtype=bool)
        if self.direction in ("range", "above") and self.lower is not None:
            ok &= ~(v < self.lower)
        if self.direction in ("range", "below") and self.upper is not None:
            ok &= ~(v > self.upper)
        return ok


# A WideFrame is a pandas DataFrame with RESERVED_COLUMNS plus one float32
# column per requested check_code (spec 5.1).
WideFrame = pd.DataFrame


# --------------------------------------------------------------------------- #
# Protocols
# --------------------------------------------------------------------------- #


@runtime_checkable
class SourceAdapter(Protocol):
    def list_units(self, job: dict) -> list[UnitRef]:
        """Return the units (trays) to analyse, honouring the job's period/filters."""

    def load_unit(self, unit: UnitRef, check_codes: list[str]) -> WideFrame:
        """Return the wide frame of one unit containing only the requested checks."""

    def describe(self) -> dict:
        """Optional, non-secret metadata about the source."""


@runtime_checkable
class CriteriaAdapter(Protocol):
    def list_checks(self) -> list[CheckMeta]: ...


@runtime_checkable
class PolicyAdapter(Protocol):
    def good_grade(self) -> str: ...

    def label_mode(self) -> Literal["provided", "first_fail"]: ...

    def grade_order(self) -> list[str]: ...

    def stage_order(self) -> list[str]: ...


# --------------------------------------------------------------------------- #
# Validation helpers
# --------------------------------------------------------------------------- #


class ContractError(ValueError):
    """Raised when an adapter result violates the public contract."""


def validate_wide_frame(frame: pd.DataFrame, check_codes: list[str]) -> None:
    missing = [c for c in KEY_COLUMNS + [LABEL_COLUMN] if c not in frame.columns]
    if missing:
        raise ContractError(f"WideFrame missing required columns: {missing}")
    absent = [c for c in check_codes if c not in frame.columns]
    if absent:
        raise ContractError(f"WideFrame missing {len(absent)} requested check columns (e.g. {absent[:3]})")
    if frame.duplicated(KEY_COLUMNS).any():
        raise ContractError(
            "WideFrame has duplicated element keys; retests must be collapsed to the final row by the adapter"
        )


def validate_checks(checks: list[CheckMeta]) -> None:
    codes = [c.check_code for c in checks]
    if len(set(codes)) != len(codes):
        raise ContractError("duplicated check_code in catalog")
    for c in checks:
        if c.direction not in DIRECTIONS:
            raise ContractError(f"{c.check_code}: invalid direction {c.direction!r}")
        if c.is_gate and not c.grade_code:
            raise ContractError(f"{c.check_code}: gate check without grade_code")
        if c.direction == "range" and (c.lower is None or c.upper is None):
            raise ContractError(f"{c.check_code}: range direction requires lower and upper")
        if c.direction == "above" and c.lower is None:
            raise ContractError(f"{c.check_code}: above direction requires lower")
        if c.direction == "below" and c.upper is None:
            raise ContractError(f"{c.check_code}: below direction requires upper")
