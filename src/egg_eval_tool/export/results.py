"""Result table access for UI/exporters: real results first, fixtures otherwise (spec 17)."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from ..config import Job
from ..pipeline.stages import S2, load_unit_tables
from ..state.store import FileStateStore, read_json

RESULT_TABLES = ("meta_assoc", "case_table", "first_fail_share", "importance")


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
        """Committed trays inside the analysis window (S0's unit list). For display: the trays are
        taken by their commit markers, their files are not re-read (the pipeline verifies them)."""
        done = set(self.store.list_done(S2, verify=False))
        units = (self.store.read_global("s0_resolved", {}) or {}).get("units", [])
        return [u["unit_id"] for u in units if u["unit_id"] in done] or sorted(done)

    def _profile(self) -> dict:
        """S1's profile (bin edges, sigmas); read again only when the file changes."""
        p = self.store.root / "s1_profile.json"
        try:
            mt = p.stat().st_mtime_ns
        except OSError:
            return self.store.read_global("s1_profile") or {}
        hit = self._cache.get(("s1_profile",))
        if not hit or hit[0] != mt:
            hit = (mt, self.store.read_global("s1_profile") or {})
            self._cache[("s1_profile",)] = hit
        return hit[1]

    def _lookup(self, name: str, check: str) -> pd.DataFrame | None:
        """One item's rows of a per-pair lookup table written by the aggregation (None: not there)."""
        p = self.results_dir / f"{name}.parquet"
        if not p.exists():
            return None
        try:
            return pd.read_parquet(p, filters=[("check_code", "==", check)])
        except Exception:  # noqa: BLE001 - fall back to the tray files
            return None

    def distribution(self, grade: str, check: str) -> dict | None:
        prof = self._profile()
        edges = prof.get("bin_edges", {}).get(check)
        if edges is None:
            return None
        good = self.job.policy.good_grade()
        st = self._lookup("stats_total", check)         # pooled by the aggregation: no tray file is opened
        if st is None:
            ids = self.s2_units()
            if not ids:
                return None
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
        wk = self._lookup("trend_weekly", check)        # week by week for every pair, from the aggregation
        if wk is not None:
            wk = wk[wk["group_grade"] == grade].sort_values("week")
            return [{"label": r.week, "effect": float(r.effect), "se": float(r.se), "n": int(r.n)} for r in wk.itertuples()]
        ids = self.s2_units()
        if not ids:
            return []
        a = load_unit_tables(self.store, ids, "unit_assoc",
                             filters=[("check_code", "==", check), ("group_grade", "==", grade)])
        units = {u["unit_id"]: u.get("unit_time") for u in (self.store.read_global("s0_resolved", {}) or {}).get("units", [])}
        if not len(a):
            return []
        from .evidence_cache import weekly_effect
        wk = weekly_effect(a.assign(key=f"{grade}|{check}"), units).sort_values("week")
        return [{"label": r.week, "effect": float(r.effect), "se": float(r.se), "n": int(r.n)} for r in wk.itertuples()]
