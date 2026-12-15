"""Everything after S2: S3-S6 aggregation, S7 proposals, S8 validation, exports, snapshot,
retention and the storage budget. Each step is recorded; a failing step does not undo the
others (S2 results always stay valid and the chain can be rerun alone)."""
from __future__ import annotations

import time

from ..config import Job
from ..state.store import FileStateStore


def run_post(job: Job, phase=None, log=None, build_replay: bool = True) -> dict:
    store = FileStateStore(job.state_dir)
    out: dict = {}
    t0 = time.time()

    def step(name: str, fn):
        if phase:
            phase(name)
        try:
            out[name] = fn() or {}
        except Exception as exc:  # noqa: BLE001
            msg = f"{type(exc).__name__}: {exc}"
            store.log("stage_failed", stage=name, error=msg)
            out[name] = {"error": msg}
        return out[name]

    from .aggregate import S3, run_aggregate

    s3 = step(S3, lambda: {k: v for k, v in run_aggregate(job, log=log).items()
                            if k in ("seconds", "units", "pairs", "scored", "paths")})
    if "error" in s3:
        return out
    cfg = job.config
    if cfg["work"].get("propose_after_aggregate", True):
        from .propose import S7, run_propose

        step(S7, lambda: run_propose(job, build=build_replay, log=log))
    from .validate import S8, run_validate

    step(S8, lambda: run_validate(job, log=log))
    o = cfg["output"]

    def exports():
        res = {}
        if o.get("excel", True):
            from ..export.excel import export_excel

            res["excel"] = str(export_excel(job))
        if o.get("ai_bundle", True):
            from ..export.ai_bundle import export_ai_bundle

            res["ai_bundle"] = str(export_ai_bundle(job))
        if o.get("evidence_pack", True):
            from ..export.evidence import export_evidence
            from ..export.results import ResultSource

            res["evidence"] = export_evidence(ResultSource(job), top_n=int(o.get("evidence_top_n", 20)))["dir"]
        return res

    step("exports", exports)
    from .retention import apply_retention, enforce_budget, snapshot_results

    step("snapshot", lambda: snapshot_results(job))
    step("retention", lambda: apply_retention(job))
    step("storage", lambda: {k: v for k, v in enforce_budget(job).items() if k != "parts"})
    out["seconds"] = round(time.time() - t0, 2)
    return out
