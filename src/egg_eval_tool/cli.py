"""Command line: ``python -m egg_eval_tool {run,ui,validate,synth,fixtures,aggregate,export-excel}``."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def _cmd_run(a) -> int:
    from .orchestrator import run_job

    st = run_job(a.config, max_units=a.max_units, workers=a.workers)
    print(json.dumps({k: st.get(k) for k in ("state", "phase", "units_done", "units_total", "units_failed",
                                             "workers", "elapsed_seconds")}, indent=2))
    # failed trays are recorded in the status (and retried by the next run): the run itself ended
    # normally, so it is not reported as a crash (a non-zero code makes the UI auto-resume)
    return 0 if st["state"] in ("completed", "partial", "stopped", "paused") else 1


def _cmd_validate(a) -> int:
    from .config import load_job
    from .adapters.base import validate_wide_frame

    job = load_job(a.config)
    checks = job.checks()
    units = job.source.list_units(job.config)
    report = {
        "job_id": job.job_id, "checks": len(checks), "gate_checks": sum(c.is_gate for c in checks),
        "composite_checks": sum(c.is_composite for c in checks), "units": len(units),
        "good_grade": job.policy.good_grade(), "label_mode": job.policy.label_mode(),
    }
    if units and a.probe:
        codes = [c.check_code for c in checks if not c.is_composite][:50]
        frame = job.source.load_unit(units[0], codes)
        validate_wide_frame(frame, codes)
        report["probe_unit"] = {"unit_id": units[0].unit_id, "rows": len(frame), "columns": len(frame.columns)}
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


def _cmd_synth(a) -> int:
    from .synthetic import SynthSpec, generate_dataset

    spec = SynthSpec.profile(a.profile)
    if a.trays:
        spec.n_trays = a.trays
    truth = generate_dataset(a.out, spec)
    print(json.dumps({"out": str(Path(a.out).resolve()), "trays": spec.n_trays, "signal": truth["signal"]}, indent=2))
    return 0


def _cmd_fixtures(a) -> int:
    from .fixtures import generate_fixtures

    paths = generate_fixtures(a.config, a.out)
    print(json.dumps({"written": [str(p) for p in paths]}, indent=2))
    return 0


def _cmd_ui(a) -> int:
    from .ui.server import serve

    serve(a.config, host=a.host, port=a.port, open_browser=not a.no_browser)
    return 0


def _cmd_aggregate(a) -> int:
    import time as _t

    from .config import load_job
    from .pipeline.aggregate import run_aggregate
    from .state.store import FileStateStore

    job = load_job(a.config)
    if a.only_s3:
        info = run_aggregate(job)
        print(json.dumps({k: v for k, v in info.items() if k != "method"}, ensure_ascii=False, default=str, indent=1))
        return 0
    from .pipeline.post import run_post

    store = FileStateStore(job.state_dir)
    st = store.read_status() or {}

    def phase(name):
        st["phase"] = name
        st["post_started"] = st.get("post_started") or _t.time()
        store.write_status(st)

    post = run_post(job, phase=phase, build_replay=not a.no_replay_build)
    st.update(phase="done" if not any("error" in v for v in post.values() if isinstance(v, dict)) else "post_partial",
              aggregate=post.get("S3_aggregate", {}), post={k: v for k, v in post.items() if k != "S3_aggregate"})
    st.pop("post_started", None)
    store.write_status(st)
    print(json.dumps(post, ensure_ascii=False, default=str, indent=1))
    return 0 if st["phase"] == "done" else 1


def _cmd_excel(a) -> int:
    from .config import load_job
    from .export.excel import export_excel

    print(export_excel(load_job(a.config), a.out))
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="egg_eval_tool", description="evaluation check ranking skeleton")
    sub = p.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("run", help="run the pipeline (resumable)")
    r.add_argument("--config", required=True)
    r.add_argument("--max-units", type=int, default=None, help="process at most N pending units this run")
    r.add_argument("--workers", type=int, default=None, help="override planned worker count")
    r.set_defaults(func=_cmd_run)

    v = sub.add_parser("validate", help="validate config and adapters")
    v.add_argument("--config", required=True)
    v.add_argument("--probe", action="store_true", help="also load the first unit with a few checks")
    v.set_defaults(func=_cmd_validate)

    u = sub.add_parser("ui", help="start the local web UI")
    u.add_argument("--config", required=True)
    u.add_argument("--host", default="127.0.0.1")
    u.add_argument("--port", type=int, default=8765)
    u.add_argument("--no-browser", action="store_true")
    u.set_defaults(func=_cmd_ui)

    s = sub.add_parser("synth", help="generate a synthetic demo dataset")
    s.add_argument("--out", required=True)
    s.add_argument("--profile", default="small", choices=["tiny", "small", "large"])
    s.add_argument("--trays", type=int, default=None)
    s.set_defaults(func=_cmd_synth)

    f = sub.add_parser("fixtures", help="write fixture result tables for UI development")
    f.add_argument("--config", required=True)
    f.add_argument("--out", default=None, help="default: <output.dir>/fixtures")
    f.set_defaults(func=_cmd_fixtures)

    g = sub.add_parser("aggregate", help="run S3-S8 + exports on committed tray statistics "
                                         "(S7 re-queries only the replay sample when its cache is missing)")
    g.add_argument("--config", required=True)
    g.add_argument("--only-s3", action="store_true", help="S3-S6 only (no data access at all)")
    g.add_argument("--no-replay-build", action="store_true", help="use the existing replay cache as is")
    g.set_defaults(func=_cmd_aggregate)

    x = sub.add_parser("export-excel", help="write the Excel report from aggregated results")
    x.add_argument("--config", required=True)
    x.add_argument("--out", default=None)
    x.set_defaults(func=_cmd_excel)

    a = p.parse_args(argv)
    return a.func(a)


if __name__ == "__main__":
    sys.exit(main())
