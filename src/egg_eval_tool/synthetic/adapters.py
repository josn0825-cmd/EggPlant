"""Reference SourceAdapter over a synthetic dataset directory (for tests/demo only)."""
from __future__ import annotations

from pathlib import Path

import pandas as pd

from ..adapters.base import RESERVED_COLUMNS, UnitRef


class SyntheticSource:
    def __init__(self, data_dir: str):
        self.data_dir = Path(data_dir)

    def list_units(self, job: dict) -> list[UnitRef]:
        units = pd.read_csv(self.data_dir / "units.csv", dtype=str)
        data = (job or {}).get("data") or {}
        if data.get("date_from"):
            units = units[units["unit_time"] >= str(data["date_from"])]
        if data.get("date_to"):
            units = units[units["unit_time"] <= str(data["date_to"])]
        if data.get("trays"):
            units = units[units["tray_id"].isin([str(t) for t in data["trays"]])]
        return [UnitRef(r.tray_id, r.unit_time) for r in units.itertuples(index=False)]

    def load_unit(self, unit: UnitRef, check_codes: list[str]) -> pd.DataFrame:
        path = self.data_dir / "trays" / f"{unit.unit_id}.parquet"
        import pyarrow.parquet as pq

        available = set(pq.read_schema(path).names)
        alias = {}
        for c in check_codes:  # environment codes (item@E1) read the item's column in synthetic data
            if c not in available and "@" in c and c.rsplit("@", 1)[0] in available:
                alias[c] = c.rsplit("@", 1)[0]
        items = [c for c in check_codes if c in available]
        need = list(dict.fromkeys(items + list(alias.values())))
        cols = [c for c in RESERVED_COLUMNS if c in available] + need
        frame = pd.read_parquet(path, columns=cols)
        for code, src in alias.items():
            frame[code] = frame[src]
        frame = frame[[c for c in RESERVED_COLUMNS if c in frame.columns] + items + list(alias)]
        for c in ("tray_id", "egg_id", "grade_code", "equipment_id", "position_ring", "position_sector",
                  "position_edge", "farm_id", "stage_code"):
            if c in frame.columns:
                frame[c] = frame[c].astype("category")
        return frame

    def describe(self) -> dict:
        return {"kind": "synthetic", "units": int(len(pd.read_csv(self.data_dir / "units.csv")))}
