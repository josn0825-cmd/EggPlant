"""Build a single-file static demo of the UI on synthetic data.

    python tools/build_static_demo.py [--out demo/index.html] [--profile small]

The page embeds the API responses (status, overview, all result tables, detail
views of notable grade x check pairs) and a shim that answers ``/api/*`` in the
browser, so it opens without the local server. Run it again after UI changes
to refresh the demo. The data is synthetic; never build it from real data.
"""
from __future__ import annotations

import argparse
import base64
import time
import datetime as dt
import hashlib
import json
import shutil
import sys
import tempfile
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from egg_eval_tool.export.results import RESULT_TABLES  # noqa: E402
from egg_eval_tool.fixtures import generate_fixtures  # noqa: E402
from egg_eval_tool.orchestrator import run_job  # noqa: E402
from egg_eval_tool.synthetic import SynthSpec, generate_dataset  # noqa: E402
from egg_eval_tool.ui.server import STATIC, App, df_records  # noqa: E402

CONFIG = """job_id: "demo-001"
source:
  adapter_class: "egg_eval_tool.synthetic:SyntheticSource"
  params: {data_dir: "./data"}
criteria: {mode: "file", path: "./data/check_catalog.csv"}
policy_params: {good_grade: "g0001", label_mode: "provided"}
work: {max_workers: 2, memory_budget_gb: 4, state_dir: "./.state", sampling_trays: 6}
output: {dir: "./out"}
analysis: {monitor: {family_tokens: 2}}
"""


def collect(profile: str) -> dict:
    work = Path(tempfile.mkdtemp(prefix="egg_demo_"))
    try:
        generate_dataset(work / "data", replace(SynthSpec.profile(profile), map_signals=True, elements_per_egg=1200, siblings=3))   # planted map signals (see README); enough elements for a round egg map
        cfg = work / "sample.yaml"
        cfg.write_text(CONFIG, encoding="utf-8")
        run_job(cfg, workers=1)
        generate_fixtures(cfg)
        app = App(str(cfg))
        tables = {}
        for name in RESULT_TABLES:
            df, source = app.src.table(name)
            tables[name] = {"source": source, "columns": list(df.columns), "rows": df_records(df)}
        pairs = set()
        for r in tables["meta_assoc"]["rows"]:
            if (r.get("score") or 0) > 0 or (r.get("score_C") or 0) > 0:
                pairs.add((r["group_grade"], r["check_code"]))
        for r in tables["case_table"]["rows"]:
            pairs.add((r["group_grade"], r["check_code"]))
        for r in tables["importance"]["rows"]:
            if r.get("best_grade"):
                pairs.add((r["best_grade"], r["check_code"]))
        ek = app.evidence_keys()
        for r in ek["items"]:
            pairs.add((r["group_grade"], r["check_code"]))
        details = {f"{g}|{c}": app.detail(g, c) for g, c in sorted(pairs)}
        monitor = app.monitor()
        mon_details = {}
        for r in monitor.get("rows", []):
            if r.get("capture") is not None or r.get("note") in ("no_margin", "no_split"):
                mon_details[f"{r['group_grade']}|{r['check_code']}"] = app.monitor_detail(r["group_grade"], r["check_code"])
        # the egg scatter puts another egg on the map on request: the page carries a handful per card (spread from far
        # from the limit to nearest, plus the egg with most of the grade). Maps share their layout, stored once.
        layouts, mon_eggs = {}, {}

        def pack_map(m: dict) -> dict:
            lay = {k: m[k] for k in ("x", "y", "grid") if k in m}
            key = hashlib.sha1(json.dumps(lay).encode()).hexdigest()[:10]
            layouts.setdefault(key, lay)
            out = {k: v for k, v in m.items() if k not in ("x", "y", "grid", "v", "grade", "cut")}
            out.update(layout=key, v=[None if x is None else float(f"{x:.5g}") for x in m["v"]],
                       grade_i=[i for i, g in enumerate(m["grade"]) if g], cut_i=[i for i, c in enumerate(m["cut"]) if c])
            return out

        for key, det in mon_details.items():
            if not det.get("map"):
                continue
            q, ids = det["eggs"].get("q"), det["eggs"].get("id")
            if q and ids:
                g, c = key.split("|", 1)
                tail = q["p95"] if det["side"] == "upper" else q["p5"]
                order = sorted((i for i, t in enumerate(tail) if t is not None), key=lambda i: tail[i] if det["side"] == "upper" else -tail[i])
                rate = det["eggs"]["rate"]
                picks = {order[round(f * (len(order) - 1))] for f in (0, 0.3, 0.6, 0.85, 1)} | {det["map"]["i"], max(order, key=lambda i: rate[i])}
                det["map_eggs"] = sorted(picks)
                for i in det["map_eggs"]:
                    if i != det["map"]["i"]:
                        mon_eggs[f"{key}|{ids[i]}"] = pack_map(app.monitor_egg(g, c, ids[i]))
            det["map"] = pack_map(det["map"])
        ladders = {}                      # items that are a candidate for several grades
        by_check: dict = {}
        for r in monitor.get("rows", []):
            if r.get("capture") is not None and r.get("type") != "mix":
                by_check.setdefault(r["check_code"], []).append(r)
        for c, rs in by_check.items():
            if len(rs) > 1:
                ladders[c] = app.item_ladder(c, rs[0]["side"], [r["group_grade"] for r in rs])
        rows = [r for r in monitor.get("rows", []) if r.get("type") != "mix"]
        item_grades = {c: app.item_grades(c) for c in sorted({r["check_code"] for r in rows})}
        space = json.loads((app.job.out_dir / "results" / "grade_space.json").read_text())
        tries = {}                        # a definition made for an alike grade, tried on this one (decisions are made in the page)
        own = {(r["group_grade"], r["check_code"]) for r in rows}
        for g in sorted({r["group_grade"] for r in rows}):
            for o, sim in (space.get("top") or {}).get(g, [])[:8]:
                for r in rows:
                    if sim >= 0.15 and r["group_grade"] == o and r.get("capture") is not None and (g, r["check_code"]) not in own:
                        key = f"{g}|{r['check_code']}|{r['side']}"
                        if key not in tries:
                            try:
                                tries[key] = app.monitor_try(g, r["check_code"], r["side"])
                            except ValueError:
                                pass
        status = app.status()
        status["worker_alive"] = True   # demo: frozen "running" snapshot (controls answer with the demo notice)
        status["status"].update(_demo_workers(time.time()))  # illustrative live-pool snapshot (demo only)
        storage = app.storage()
        storage["disk_free"] = 200e9
        config = {"path": "sample/sample.yaml (demo)", "text": CONFIG, "form": app.config_form()}
        return {"status": status, "storage": storage, "config": config, "overview": app.overview(), "criteria": app.criteria_status(),
                "tables": tables, "details": details, "evidence_keys": ek, "signals": app.signals(), "monitor": monitor, "monitor_details": mon_details, "monitor_eggs": mon_eggs, "map_layouts": layouts, "ladders": ladders, "monitor_tries": tries, "item_grades": item_grades,
                "grade_space": space,
                "grade_info": {g: app.grade_info(g) for g in sorted({r["group_grade"] for r in monitor.get("rows", [])})},
                "evidence_bundle_b64": base64.b64encode(app.evidence_bundle()).decode()}
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _demo_workers(now: float) -> dict:
    """A frozen example of the supervisor's live view so the run page shows the worker panel."""
    rows = [("busy", "tray_0412", "compute", 212, 1.84, 31, 0), ("busy", "tray_0413", "load", 74, 0.62, 30, 0),
            ("busy", "tray_0409", "db_wait", 12, 0.31, 29, 0), ("busy", "tray_0414", "compute", 160, 1.52, 31, 1),
            ("busy", "tray_0398", "write", 305, 1.91, 28, 0), ("idle", None, "", None, 0.29, 30, 0),
            ("backoff", None, "", None, None, 22, 2), ("empty", None, "", None, None, 27, 0)]
    live = [{"slot": i, "pid": 41000 + i if st not in ("empty", "backoff") else None, "state": st, "unit": u,
             "attempt": 2 if u == "tray_0398" else (1 if u else None), "phase": ph, "elapsed": el, "rss_gb": r,
             "peak_gb": r, "units_done": d, "restarts": rs, "last_exit": "exit -9" if rs else None,
             "backoff_s": 8 if st == "backoff" else None} for i, (st, u, ph, el, r, d, rs) in enumerate(rows)]
    ev = [(-900, "start", "워커 목표 8 / 최대 8 · tray당 예상 1.60 GB"),
          (-420, "worker_exit", "W6 종료 (exit -9) · 2초 후 재시작"), (-420, "unit_retry", "tray_0398 대기열로 (시도 1 중단)"),
          (-180, "mem_shrink", "메모리 91% · 목표 7"), (-120, "mem_shrink", "메모리 90% · 목표 6"),
          (-14, "worker_exit", "W6 종료 (exit -9) · 4초 후 재시작")]
    # running S2 snapshot: 412 / 1000 trays, about 2.9 trays a minute over the last hours
    import math
    started, done, hist = now - 2.4 * 3600, 0, []
    for k in range(0, 49):
        t = started + k * 180
        r = 2.9 + 0.5 * math.sin(k / 6) - (0.6 if 30 <= k < 34 else 0)
        hist.append([round(t, 1), int(done), round(r if k else 0, 3), 6 if k < 30 else 5])
        done += r * 3 * (412 / 422)
    rate = 2.9
    progress = {"total": 1000, "done": 412, "done_at_start": 0, "started": started, "rate_recent_per_min": rate,
                "rate_overall_per_min": 412 / (2.4 * 60), "per_tray_load_s": 41.6, "per_tray_compute_s": 4.8,
                "per_tray_s": 46.4, "busy": 5, "eta_seconds": 588 / rate * 60, "finish_at": now + 588 / rate * 60,
                "post_eta_seconds": 40 * 41.6 / 5 + 30, "state": "run", "updated": now, "history": hist}
    return {"workers": 6, "workers_live": live, "progress": progress, "state": "running", "units_done": 412,
            "units_total": 1000, "phase": "S2_unit_association", "governor": {
        "target": 6, "max": 8, "cpu": 8, "busy": 5, "mem_total_gb": 31.7, "mem_avail_gb": 4.4, "mem_used": 0.861,
        "est_unit_gb": 1.91, "admission": "mem_pause", "queue": 588, "db_limit": 4, "db_in_use": 1,
        "thresholds": {"mem_pause": 0.85, "mem_shrink": 0.9, "mem_kill": 0.95, "mem_resume": 0.75},
        "events": [{"t": now + dt, "kind": k, "msg": m} for dt, k, m in ev]}}


def _columnar(t: dict) -> dict:
    """Large grid tables travel as columns (strings dictionary-coded) to keep the page small."""
    rows = t.pop("rows")
    cols = {}
    for c in t["columns"]:
        vals = [r.get(c) for r in rows]
        if any(isinstance(v, str) for v in vals):
            dic = sorted({v for v in vals if v is not None})
            ix = {v: i for i, v in enumerate(dic)}
            cols[c] = {"dict": dic, "idx": [ix[v] if v is not None else -1 for v in vals]}
        else:
            cols[c] = [None if v is None or v != v else float(f"{v:.6g}") for v in vals]
    t["cols"], t["n"] = cols, len(rows)
    return t


def build(out: Path, profile: str) -> Path:
    data = collect(profile)
    data["built"] = dt.date.today().isoformat()
    blob = json.dumps(data, ensure_ascii=False, separators=(",", ":"), default=str).replace("</", "<\\/")
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    css = (STATIC / "style.css").read_text(encoding="utf-8")
    js = {n: (STATIC / n).read_text(encoding="utf-8") for n in ("charts.js", "evidence.js", "demo_shim.js", "signals.js", "monitor.js", "gradecard.js", "manual.js", "app.js")}
    for font in ("PretendardVariable.woff2", "GeistMono-Variable.woff2"):
        b64 = base64.b64encode((STATIC / "fonts" / font).read_bytes()).decode()
        css = css.replace(f'url("/static/fonts/{font}")', f'url("data:font/woff2;base64,{b64}")')
    html = html.replace('<link rel="stylesheet" href="/static/style.css">', f"<style>\n{css}\n</style>")
    html = html.replace("<title>Egg Plant</title>", "<title>Egg Plant 데모</title>")
    # the manual's pictures travel inside the file; the manual then asks for none by path
    shots = {f.stem: "data:image/webp;base64," + base64.b64encode(f.read_bytes()).decode() for f in sorted((STATIC / "manual").glob("*.webp"))}
    if 'const MAN_BASE = "/static/manual/";' not in js["manual.js"]:
        raise RuntimeError("manual.js: picture base not found")
    js["manual.js"] = js["manual.js"].replace('const MAN_BASE = "/static/manual/";', 'const MAN_BASE = "";')
    scripts = (f"<script>window.DEMO_DATA = {blob};</script>\n<script>window.MANUAL_IMG = {json.dumps(shots)};</script>\n"
               f"<script>\n{js['charts.js']}\n</script>\n<script>\n{js['evidence.js']}\n</script>\n<script>\n{js['demo_shim.js']}\n</script>\n<script>\n{js['signals.js']}\n</script>\n<script>\n{js['monitor.js']}\n</script>\n<script>\n{js['gradecard.js']}\n</script>\n<script>\n{js['manual.js']}\n</script>\n"
               f"<script>\n{js['app.js']}\n</script>")
    html = html.replace('<script src="/static/charts.js"></script>\n<script src="/static/evidence.js"></script>\n<script src="/static/signals.js"></script>\n<script src="/static/monitor.js"></script>\n<script src="/static/gradecard.js"></script>\n<script src="/static/manual.js"></script>\n<script src="/static/app.js"></script>', scripts)
    if "/static/" in html:
        raise RuntimeError("unresolved static reference in demo build")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html, encoding="utf-8")
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "demo" / "index.html"))
    ap.add_argument("--profile", default="small", choices=["tiny", "small"])
    a = ap.parse_args()
    p = build(Path(a.out), a.profile)
    print(f"demo written: {p} ({p.stat().st_size / 1e6:.2f} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
