"""Result table access for UI/exporters: real results first, fixtures otherwise (spec 17)."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from ..config import Job
from ..pipeline.stages import S2, load_unit_tables
from ..state.store import FileStateStore, read_json

RESULT_TABLES = ("meta_assoc", "case_table", "criteria_proposal", "validation", "first_fail_share",
                 "grade_impact", "sweet_spot", "importance", "tradeoff")


class ResultSource:
    def __init__(self, job: Job):
        self.job = job
        self.results_dir = job.out_dir / "results"
        self.fixtures_dir = job.out_dir / "fixtures"
        self.store = FileStateStore(job.state_dir)
        self._cache: dict[tuple, tuple[float, pd.DataFrame]] = {}

    def ensure_fixtures(self) -> None:
        if not (self.fixtures_dir / "fixture_info.json").exists():
            from ..fixtures import generate_fixtures

            generate_fixtures(job=self.job, out=self.fixtures_dir)

    def table(self, name: str) -> tuple[pd.DataFrame, str]:
        if name not in RESULT_TABLES:
            raise KeyError(name)
        real = self.results_dir / f"{name}.parquet"
        if real.exists():
            return self._read(real), "result"
        self.ensure_fixtures()
        return self._read(self.fixtures_dir / f"{name}.parquet"), "fixture"

    def _read(self, path: Path) -> pd.DataFrame:
        mt = path.stat().st_mtime
        hit = self._cache.get((str(path),))
        if hit and hit[0] == mt:
            return hit[1]
        df = pd.read_parquet(path)
        self._cache[(str(path),)] = (mt, df)
        return df

    def evidence_cache(self):
        """Return (EvidenceCache, source) preferring real results, else fixtures."""
        from .evidence_cache import EvidenceCache

        if not hasattr(self, "_ev"):
            self._ev = {"result": EvidenceCache(self.results_dir), "fixture": EvidenceCache(self.fixtures_dir)}
        if self._ev["result"].available():
            return self._ev["result"], "result"
        self.ensure_fixtures()
        if self._ev["fixture"].available():
            return self._ev["fixture"], "fixture"
        return None, ""

    def fixture_info(self) -> dict:
        return read_json(self.fixtures_dir / "fixture_info.json", {}) or {}

    # ---------------------------------------------------------- S2 (real) views
    def s2_units(self) -> list[str]:
        """Committed trays inside the analysis window (S0's unit list)."""
        done = set(self.store.list_done(S2))
        units = (self.store.read_global("s0_resolved", {}) or {}).get("units", [])
        return [u["unit_id"] for u in units if u["unit_id"] in done] or sorted(done)

    def distribution(self, grade: str, check: str) -> dict | None:
        ids = self.s2_units()
        if not ids:
            return None
        prof = self.store.read_global("s1_profile") or {}
        edges = prof.get("bin_edges", {}).get(check)
        if edges is None:
            return None
        good = self.job.policy.good_grade()
        st = load_unit_tables(self.store, ids, "unit_stats", filters=[("check_code", "==", check)])
        st = st[st["group_grade"].isin([good, grade])]
        nb = len(edges) + 1
        out = {}
        for g in (good, grade):
            h = np.zeros(nb, dtype=np.int64)
            for idx, cnt in zip(st.loc[st["group_grade"] == g, "hist_idx"], st.loc[st["group_grade"] == g, "hist_cnt"]):
                np.add.at(h, np.asarray(idx, dtype=int), np.asarray(cnt, dtype=np.int64))
            out[g] = h.tolist()
        c = next((c for c in self.job.checks() if c.check_code == check), None)
        return {"edges": edges, "counts": out, "good_grade": good, "grade": grade,
                "lower": getattr(c, "lower", None), "upper": getattr(c, "upper", None),
                "sigma_good": prof.get("sigma_good", {}).get(check), "k_sigma": prof.get("k_sigma", 2.0),
                "source": "s2_results"}

    def trend(self, grade: str, check: str) -> list[dict]:
        ids = self.s2_units()
        if not ids:
            return []
        a = load_unit_tables(self.store, ids, "unit_assoc",
                             filters=[("check_code", "==", check), ("group_grade", "==", grade)])
        units = {u["unit_id"]: u.get("unit_time") for u in (self.store.read_global("s0_resolved", {}) or {}).get("units", [])}
        a = a.assign(unit_time=a["tray_id"].map(units))
        a = a.sort_values("unit_time")
        return [{"label": f"{r.tray_id} · {r.unit_time}", "effect": float(r.effect_size), "se": float(r.se),
                 "n": int(r.n)} for r in a.itertuples()]
