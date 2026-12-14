"""Methodology strategies (spec 5.4). Replaceable through the job config."""
from __future__ import annotations

import pandas as pd

from .association import UnitContext, compute_unit


class AucAssociation:
    """Default S2 association strategy: AUC effect size + sufficient statistics.

    ``compute`` follows the AssociationStrategy contract; it returns the
    ``unit_assoc`` table and keeps the other unit tables in ``last_tables``.
    """

    needs_raw = True  # S2 always sees raw data; downstream strategies use unit_stats

    def __init__(self):
        self.last_tables: dict[str, pd.DataFrame] = {}

    def compute(self, frame: pd.DataFrame, checks, label: pd.Series, cfg: dict) -> pd.DataFrame:
        ctx: UnitContext = cfg["unit_context"]
        tables = compute_unit(frame, label, ctx, cfg["unit_id"])
        self.last_tables = tables
        return tables["unit_assoc"]


__all__ = ["AucAssociation", "UnitContext", "compute_unit"]
