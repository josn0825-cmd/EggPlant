"""Local web UI server (spec 11). Standard library only; no external assets.

The UI never runs long computations itself: ``start`` launches the pipeline as a
separate worker process, and pause/resume/stop are written to the StateStore
control file that the orchestrator polls.
"""
from __future__ import annotations

import json
import math
import mimetypes
import os
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import numpy as np
import pandas as pd
import yaml

from .. import __version__
from ..config import build_job, load_config_dict, load_job
from ..export.evidence import export_evidence
from ..export.results import RESULT_TABLES, ResultSource
from ..state.store import atomic_write_json, FileStateStore, read_json, safe_replace

STATIC = Path(__file__).parent / "static"
mimetypes.add_type("font/woff2", ".woff2")
mimetypes.add_type("image/webp", ".webp")


def _clean(v):
    if isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
        return None
    if hasattr(v, "tolist"):
        return v.tolist()
    if isinstance(v, (pd.Timestamp,)):
        return v.isoformat()
    return v


def _finite(o):
    """NaN / ±inf anywhere -> None (browsers reject them in JSON)."""
    if isinstance(o, float):
        return None if (math.isnan(o) or math.isinf(o)) else o
    if isinstance(o, dict):
        return {k: _finite(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_finite(v) for v in o]
    if hasattr(o, "tolist") and not isinstance(o, (str, bytes)):
        return _finite(o.tolist())
    return o


def to_json(obj) -> bytes:
    """Strict JSON for the browser. Fast path when the data is clean; otherwise NaN/inf become null."""
    try:
        return json.dumps(obj, ensure_ascii=False, default=_clean, allow_nan=False).encode("utf-8")
    except ValueError:
        return json.dumps(_finite(obj), ensure_ascii=False, default=_clean, allow_nan=False).encode("utf-8")


def df_records(df: pd.DataFrame, limit: int | None = None) -> list[dict]:
    if limit is not None:
        df = df.head(limit)
    return [{k: _clean(v) for k, v in row.items()} for row in df.to_dict("records")]


def dir_size(p: Path) -> int:
    if not p.exists():
        return 0
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file())


SLOW_REQUEST_S = 1.0


def _changed_keys(old: dict, new: dict, prefix: str = "") -> list[str]:
    """Dotted keys whose values differ (for the 'saved' message)."""
    out = []
    for k in sorted(set(old) | set(new), key=str):
        a, b = old.get(k), new.get(k)
        key = f"{prefix}{k}"
        if isinstance(a, dict) or isinstance(b, dict):
            out += _changed_keys(a if isinstance(a, dict) else {}, b if isinstance(b, dict) else {}, key + ".")
        elif a != b:
            out.append(key)
    return out


def check_config_shape(cfg: dict) -> None:
    """Fast checks without touching the data source: types, ranges, dates, adapter class paths."""
    import datetime as _dt

    from ..adapters.loader import load_class

    d = cfg.get("data") or {}
    days = {}
    for k in ("date_from", "date_to"):
        v = d.get(k)
        if v in (None, ""):
            continue
        try:
            days[k] = _dt.date.fromisoformat(str(v)[:10])
        except ValueError:
            raise ValueError(f"data.{k}: 날짜는 YYYY-MM-DD 형식이어야 합니다 ({v})") from None
    if len(days) == 2 and days["date_from"] > days["date_to"]:
        raise ValueError("분석 시작일이 종료일보다 늦습니다")
    w = cfg.get("work") or {}
    wd = w.get("window_days")
    if wd not in (None, "") and (isinstance(wd, bool) or not isinstance(wd, (int, float)) or wd < 0 or wd != int(wd)):
        raise ValueError("work.window_days: 최근 기간은 0 이상의 정수(일)여야 합니다 · 0은 전체 기간")
    for k, lo in (("max_workers", 1), ("memory_budget_gb", 0.1)):
        try:
            if float(w.get(k)) < lo:
                raise ValueError
        except (TypeError, ValueError):
            raise ValueError(f"work.{k}: {lo} 이상의 숫자여야 합니다") from None
    dbm = (w.get("supervisor") or {}).get("db_max_concurrent", 0)
    try:
        if int(dbm or 0) < 0:
            raise ValueError
    except (TypeError, ValueError):
        raise ValueError("work.supervisor.db_max_concurrent: 0 이상의 정수여야 합니다") from None
    if not (cfg.get("source") or {}).get("adapter_class"):
        raise ValueError("source.adapter_class 가 필요합니다")
    for sec in ("source", "criteria", "policy"):
        path = (cfg.get(sec) or {}).get("adapter_class")
        if path:
            try:
                load_class(path)   # import only: no connection is made
            except Exception as exc:  # noqa: BLE001
                raise ValueError(f"{sec}.adapter_class 를 불러올 수 없습니다: {path} ({exc})") from None


class App:
    def __init__(self, config_path: str):
        self.config_path = Path(config_path).resolve()
        self.lock = threading.Lock()
        self.mon_lock = threading.RLock()   # sample cache and decisions
        self.det_lock = threading.Lock()    # which cards are being computed
        self.proc: subprocess.Popen | None = None
        self.restarts: list[float] = []
        self._reset_note: dict | None = None   # fill-in switches a finished run turned off (shown for a while)
        self.reload()
        threading.Thread(target=self._watchdog, daemon=True, name="job-watchdog").start()

    def _watchdog(self) -> None:
        """Job-level fallback: if the run this UI started dies abnormally while it should be
        running, start it again (it resumes from committed units) with a growing delay."""
        while True:
            time.sleep(10)
            try:
                w = self.job.config["work"]
                if not w.get("auto_resume", True) or self.proc is None or self.proc.poll() is None:
                    continue
                code = self.proc.returncode
                st = self.store.read_status()
                if code == 0 or self.store.get_control() != "run" or st.get("state") in ("completed", "stopped"):
                    continue
                if st.get("finished") and st.get("started") and st["finished"] >= st["started"]:
                    continue   # the run reached its end (e.g. some trays failed): not a crash

                now = time.time()
                self.restarts = [t for t in self.restarts if now - t < 3600]
                if len(self.restarts) >= int(w.get("auto_resume_max_per_hour", 5)):
                    continue
                delay = min(300, 15 * 2 ** len(self.restarts))
                if now - (self.restarts[-1] if self.restarts else 0) < delay:
                    continue
                self.restarts.append(now)
                self.store.log("job_auto_resume", exitcode=code, attempt=len(self.restarts))
                self.proc = None
                self.start()
            except Exception:  # noqa: BLE001 - the watchdog must never die
                pass

    def reload(self):
        old = getattr(self, "src", None)
        self.job = load_job(self.config_path)
        self.store = FileStateStore(self.job.state_dir)
        self.src = ResultSource(self.job)
        # the tables already read stay read: they are keyed by file and change time, not by the settings
        if old is not None and old.results_dir == self.src.results_dir and old.store.root == self.src.store.root:
            self.src._cache = old._cache
            if hasattr(old, "_ev"):
                self.src._ev = old._ev
        self._catalog_warm()
        self._boot_warm()

    def _catalog_warm(self) -> None:
        """Read the check catalog in the background (once: a second caller waits for the first)."""
        job = self.job
        if job.checks_ready():
            return
        t = getattr(self, "_cat_thread", None)
        if t is not None and t.is_alive() and getattr(self, "_cat_job", None) is job:
            return

        def warm():
            try:
                job.checks()
            except Exception:  # noqa: BLE001 - shown by the screen that needs it
                pass

        self._cat_job = job
        self._cat_thread = threading.Thread(target=warm, daemon=True, name="catalog-warm")
        self._cat_thread.start()

    def _boot_warm(self) -> None:
        """Once per process: have what the first screens ask for at hand before they ask (the list of
        finished trays, the result tables, the summary and the signal list)."""
        if getattr(self, "_booted", False):
            return
        self._booted = True

        def warm():
            todo = [lambda: self.src.s2_units(), lambda: self.src._profile()]
            if (self.src.results_dir / "meta_assoc.parquet").exists():       # real results only: never build samples here
                todo += [self.overview, self.signals, self.monitor]
            for fn in todo:
                try:
                    fn()
                except Exception:  # noqa: BLE001 - the screen that needs it reports the problem
                    pass

        threading.Thread(target=warm, daemon=True, name="boot-warm").start()

    # ----------------------------------------------------------- process ctl
    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def start(self) -> dict:
        with self.lock:
            if self.running():
                return {"ok": False, "message": "already running"}
            self.store.set_control("run")
            env = dict(os.environ)
            src_root = str(Path(__file__).resolve().parents[2])
            env["PYTHONPATH"] = src_root + os.pathsep + env.get("PYTHONPATH", "")
            log = open(self.job.state_dir / "worker_stdout.log", "a", encoding="utf-8")
            self.proc = subprocess.Popen([sys.executable, "-m", "egg_eval_tool", "run", "--config",
                                          str(self.config_path)], stdout=log, stderr=subprocess.STDOUT, env=env,
                                         cwd=str(self.config_path.parent))
            return {"ok": True, "pid": self.proc.pid}

    # ---- trays a start would process again: asked about before the run, switched off after it ----
    BACKFILL = {"screen": "analysis.screen.backfill", "grid": "analysis.grid.backfill"}

    def rework_plan(self) -> dict:
        from ..pipeline import rework

        return rework.plan(self.job, self.store)

    def _rework_gate(self, confirm: bool, skip_backfill: bool) -> dict | None:
        """None: go ahead. Otherwise the answer that asks first. A confirmed fill-in is not asked about
        again while the same switches are on (a stopped run goes on without another question)."""
        if skip_backfill:
            on = [k for k, v in self.BACKFILL.items() if self._flag(k)]
            if on:
                res = self.save_config_form({self.BACKFILL[k]: False for k in on})
                if not res.get("ok"):
                    return {"ok": False, "message": res.get("message")}
                self.store.log("backfill_off", by="user", switches=on)
        plan = self.rework_plan()
        if not plan["redo"]:
            return None
        keys = sorted(r["key"] for r in plan["reasons"])
        memo = self.store.read_global("rework_ok") or {}
        fill_only = set(keys) <= {"screen", "grid"}
        if confirm or (fill_only and memo.get("flags") == plan["flags"]):
            if fill_only:
                self.store.write_global("rework_ok", {"flags": plan["flags"], "at": time.time()})
            self.store.log("rework_confirmed", trays=plan["redo"], reasons=keys)
            return None
        return {"ok": False, "need_confirm": True, "rework": plan}

    def _flag(self, key: str) -> bool:
        from ..pipeline import rework

        return rework.flags(self.job.config)[key]

    def backfill_reset(self, st: dict) -> dict | None:
        """A run that started after the settings were last saved and finished every tray has done what the
        fill-in switches ask for: turn them off, so the next start does not carry them along. Returns what
        was switched off (shown once), else None."""
        rw = st.get("rework") or {}
        if not (rw.get("done") and (rw.get("screen") or rw.get("grid"))) or self.running():
            return self._reset_note if time.time() - (self._reset_note or {}).get("at", 0) < 180 else None
        on = [k for k in self.BACKFILL if rw.get(k) and self._flag(k)]
        try:
            fresh = self.config_path.stat().st_mtime <= float(st.get("started") or 0)
        except OSError:
            fresh = False
        if on and fresh:
            res = self.save_config_form({self.BACKFILL[k]: False for k in on})
            if res.get("ok"):
                self.store.write_global("rework_ok", {})
                self.store.log("backfill_off", by="run", switches=on, trays=rw.get("trays"))
                self._reset_note = {"at": time.time(), "switches": on, "trays": rw.get("trays")}
        return self._reset_note if time.time() - (self._reset_note or {}).get("at", 0) < 180 else None

    def control(self, cmd: str, confirm_rework: bool = False, skip_backfill: bool = False) -> dict:
        if cmd in ("start", "resume") and not self.running():
            ask = self._rework_gate(confirm_rework, skip_backfill)
            if ask is not None:
                return ask
        if cmd == "start":
            return self.start()
        if cmd == "resume":
            self.store.set_control("run")
            if not self.running():
                return self.start()
            return {"ok": True}
        if cmd in ("pause", "stop"):
            self.store.set_control(cmd)
            return {"ok": True}
        return {"ok": False, "message": f"unknown command {cmd}"}

    # ---------------------------------------------------------------- views
    def basis(self, info: dict | None, st: dict, n_s2: int) -> dict:
        from ..pipeline import basis as rb

        try:
            cur = rb.current(self.job, wait=False)       # the status poll never waits for the catalog
            out = rb.compare(info, cur, n_s2 if info else None)
            out["run_scope_changed"] = bool(st.get("scope")) and st.get("scope") != cur["scope"]
            out["pending"] = bool(cur.get("pending"))
            if out["pending"]:
                self._catalog_warm()
            return out
        except Exception as exc:  # noqa: BLE001 - never break the status view
            return {"recorded": False, "error": str(exc)}

    def status(self) -> dict:
        st = self.store.read_status()
        info = read_json(self.job.out_dir / "results" / "results_info.json", None)
        n_s2 = len(self.src.s2_units())
        alive = self.running()
        return {"status": st, "control": self.store.get_control(), "worker_alive": alive,
                "worker_pid": self.proc.pid if alive and self.proc is not None else None,
                "auto_resumes": len(self.restarts),
                "results": info, "basis": self.basis(info, st, n_s2),
                "log": self.store.tail_log(300), "version": __version__, "job_id": self.job.job_id,
                "credit": self.credit(), "backfill_reset": self.backfill_reset(st),
                "fixture": self.src.fixture_info(), "s2_units": n_s2,
                "post_running": self.post_running(),
                "catalog_ready": self.job.checks_ready(),
                "s1": {k: v for k, v in self.src._profile().items()
                       if k in ("bin_edges_version", "stage_mode", "unit_peak_gb", "sample_units")}}

    def storage(self) -> dict:
        from ..pipeline.retention import cleanup_candidates, oldest_weeks, storage_usage, retired

        u = storage_usage(self.job)
        free = shutil.disk_usage(self.job.state_dir if self.job.state_dir.exists() else Path.cwd()).free
        w = self.job.config["work"]
        return {**u, "target_gb": w["storage_target_gb"], "max_gb": w["storage_max_gb"], "disk_free": free,
                "candidates": cleanup_candidates(self.job), "oldest_weeks": oldest_weeks(self.job, 4),
                "retired": len(retired(self.store)), "window_days": w.get("window_days"),
                "after_window": w["retention"].get("after_window"),
                "blocked": bool((self.store.read_status() or {}).get("storage_blocked"))}

    def storage_cleanup(self, body: dict) -> dict:
        from ..pipeline.retention import cleanup

        return {"ok": True, "done": cleanup(self.job, list(body.get("keys") or [])), **self.storage()}

    def storage_retire(self, body: dict) -> dict:
        """User-confirmed: summarise and remove the oldest week(s) (spec 9.3 step 3)."""
        from ..pipeline.retention import oldest_weeks, retire_weeks

        if self.running():
            return {"ok": False, "message": "실행 중에는 정리할 수 없습니다. 일시정지 후 다시 시도하세요"}
        weeks = body.get("weeks") or oldest_weeks(self.job, int(body.get("n", 1)))
        r = retire_weeks(self.job, weeks)
        st = self.store.read_status() or {}
        if st.get("storage_blocked"):
            st["storage_blocked"] = False
            self.store.write_status(st)
        return {"ok": True, **r, **self.storage()}

    def config_text(self) -> str:
        return self.config_path.read_text(encoding="utf-8")

    def credit(self) -> dict | None:
        """The source credit shown at the foot of the sidebar: ui.credit in the job file ({name, by, label}).
        It lives in the job file only, so the names appear on the machine that has that file and nowhere else."""
        c = (self.job.config.get("ui") or {}).get("credit")
        if not isinstance(c, dict) or not str(c.get("name") or "").strip():
            return None
        by = c.get("by") or ""
        by = " · ".join(str(x).strip() for x in by if str(x).strip()) if isinstance(by, (list, tuple)) else str(by).strip()
        return {"label": (str(c.get("label") or "").strip() or "DB from")[:24], "name": str(c["name"]).strip()[:32], "by": by[:60]}

    def save_config(self, text: str) -> dict:
        """Check the file's shape and save it. No data-source or catalog access: the run's S0
        lists the trays and validates everything again when 'start' / 'resume' is pressed."""
        try:
            raw = yaml.safe_load(text)
            if not isinstance(raw, dict):
                raise ValueError("설정 최상위는 키: 값 형태여야 합니다")
            tmp = self.config_path.with_suffix(".check.yaml")
            tmp.write_text(text, encoding="utf-8")
            try:
                cfg, _ = load_config_dict(tmp)
            finally:
                tmp.unlink(missing_ok=True)
            check_config_shape(cfg)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "message": f"{type(exc).__name__}: {exc}" if not isinstance(exc, ValueError) else str(exc)}
        old = yaml.safe_load(self.config_text()) or {}
        backup = self.config_path.with_suffix(f".bak.{int(time.time())}.yaml")
        shutil.copy2(self.config_path, backup)
        self.config_path.write_text(text, encoding="utf-8")
        self.reload()
        return {"ok": True, "backup": backup.name, "saved_at": time.time(), "changed": _changed_keys(old, raw),
                "running": self.running()}

    def config_probe(self) -> dict:
        """On request only: read the catalog and list the trays of the saved date range."""
        try:
            t0 = time.time()
            n = len(self.job.checks())
            units = len(self.job.source.list_units(self.job.config))
            return {"ok": True, "checks": n, "units": units, "seconds": round(time.time() - t0, 1)}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "message": f"{type(exc).__name__}: {exc}"}

    def post_running(self) -> bool:
        return getattr(self, "post_proc", None) is not None and self.post_proc.poll() is None

    def aggregate(self) -> dict:
        """Rerun S3-S8 + exports in a separate process (the UI never blocks on long work)."""
        with self.lock:
            if self.running():
                return {"ok": False, "message": "실행 중에는 집계를 다시 돌릴 수 없습니다"}
            if self.post_running():
                return {"ok": False, "message": "이미 집계 중입니다"}
            env = dict(os.environ)
            src_root = str(Path(__file__).resolve().parents[2])
            env["PYTHONPATH"] = src_root + os.pathsep + env.get("PYTHONPATH", "")
            self.job.state_dir.mkdir(parents=True, exist_ok=True)
            log = open(self.job.state_dir / "worker_stdout.log", "a", encoding="utf-8")
            self.post_proc = subprocess.Popen([sys.executable, "-m", "egg_eval_tool", "aggregate", "--config",
                                               str(self.config_path)], stdout=log, stderr=subprocess.STDOUT,
                                              env=env, cwd=str(self.config_path.parent))
            return {"ok": True, "started": True, "pid": self.post_proc.pid}

    def export_excel(self) -> dict:
        from ..export.excel import export_excel

        try:
            p = export_excel(self.job)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "message": f"{type(exc).__name__}: {exc}"}
        return {"ok": True, "path": str(p), "name": p.name}

    # ---- current criteria per evaluation environment (Excel: 2 sheets, or pasted cells) ----
    def _env_parse(self, body: dict) -> list[dict]:
        from ..adapters import env_criteria as ec

        if body.get("excel_b64"):
            import base64

            sheets = ec.read_excel_sheets(base64.b64decode(body["excel_b64"]))
            parsed = []
            for name, res in sheets:  # import gate: both sheets carry the criteria columns
                bad = ec.check_columns(res)
                if bad:
                    res = {**res, "table": None, "errors": [f"시트 ‘{name}’: {bad}"]}
                elif res["table"] is None or not len(res["table"]):
                    res = {**res, "errors": [f"시트 ‘{name}’: 읽을 수 있는 기준 행이 없습니다"]}
                parsed.append((name, res))
            if len(parsed) < 2:
                parsed.append(("환경2", {"table": None, "errors": ["엑셀에 두 번째 시트가 없습니다 (시트 2개 = 환경1 · 환경2)"], "warnings": []}))
        else:
            parsed = [((e.get("name") or f"환경{i + 1}").strip(), ec.parse_text(e.get("text", "")))
                      for i, e in enumerate((body.get("envs") or [])[:2])]
        # an empty paste box means "this environment is not used" (not an error); env 2 needs env 1
        parsed = [(n, ({"table": None, "errors": [], "warnings": []} if not body.get("excel_b64") and r["table"] is not None and not len(r["table"])
                       and r["errors"] == ["표가 비어 있습니다"] else r)) for n, r in parsed]
        if len(parsed) == 2 and parsed[0][1]["table"] is None and not parsed[0][1]["errors"] \
                and parsed[1][1]["table"] is not None and len(parsed[1][1]["table"]):
            parsed[0] = (parsed[0][0], {"table": None, "errors": ["환경1 표가 비어 있습니다 (환경2만 넣을 수 없습니다)"], "warnings": []})
        names = body.get("names") or []
        parsed = [((names[i].strip() if i < len(names) and names[i] and names[i].strip() else n), r) for i, (n, r) in enumerate(parsed)]
        out = []
        for i, (name, res) in enumerate(parsed):
            df = res["table"]
            empty = df is None or not len(df)
            out.append({"id": f"E{i + 1}", "name": name, "errors": res["errors"], "warnings": res["warnings"],
                        "skipped": len(res.get("skipped") or []), "skipped_rows": (res.get("skipped") or [])[:20],
                        **(ec.summary(df) if not empty else {"rows": 0, "grades": 0, "items": 0}),
                        "preview": [] if empty else [{k: (None if isinstance(v, float) and v != v else v) for k, v in r.items()}
                                                     for r in df.head(8).drop(columns=["row"]).astype(object).to_dict("records")],
                        "_df": df})
        return out

    def criteria_status(self) -> dict:
        from ..adapters import env_criteria as ec

        crit = self.job.config.get("criteria") or {}
        envs = []
        for i, t in enumerate(crit.get("env_tables") or []):
            p = Path(t["path"])
            p = p if p.is_absolute() else (self.config_path.parent / p)
            info = {"id": t.get("id") or f"E{i + 1}", "name": t.get("name") or f"환경{i + 1}", "path": t["path"],
                    "saved_at": t.get("saved_at"), "source": t.get("source")}
            try:
                df = ec.read_table(p)
                info.update(ec.summary(df))
                info["grade_list"] = sorted(df["grade"].astype(str).unique().tolist())[:40]
            except Exception as e:  # noqa: BLE001
                info["error"] = str(e)
            envs.append(info)
        try:
            checks = self.job.checks()
            gate = sum(1 for c in checks if c.is_gate)
            merged = {"checks": len(checks), "gate": gate, "ok": True}
        except Exception as e:  # noqa: BLE001
            merged = {"ok": False, "error": str(e)}
        return {"envs": envs, "merged": merged, "good_grade": self.job.policy.good_grade()}

    def criteria_parse(self, body: dict) -> dict:
        try:
            envs = self._env_parse(body)
        except Exception as exc:  # noqa: BLE001
            return {"envs": [], "error": f"{type(exc).__name__}: {exc}"}
        for e in envs:
            e.pop("_df", None)
        return {"envs": envs}

    def criteria_save(self, body: dict) -> dict:
        from ..adapters import env_criteria as ec

        try:
            envs = self._env_parse(body)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "message": f"{type(exc).__name__}: {exc}"}
        bad = [f"{e['name']}: {msg}" for e in envs for msg in e["errors"]]
        if bad:
            return {"ok": False, "message": " / ".join(bad[:6])}
        envs = [e for e in envs if e["rows"]]
        if not envs:
            return {"ok": False, "message": "저장할 기준이 없습니다"}
        cdir = self.config_path.parent / "criteria"
        now = int(time.time())
        tables = []
        for e in envs:
            path = cdir / f"{e['id'].lower()}_{ec.table_sha(e['_df'])}.csv"  # new name per content: old tables stay intact
            ec.write_table(e["_df"], path)
            tables.append({"id": e["id"], "name": e["name"], "path": f"criteria/{path.name}",
                           "sha256": ec.table_sha(e["_df"]), "saved_at": now,
                           "source": "excel" if body.get("excel_b64") else "paste"})
        raw = yaml.safe_load(self.config_text()) or {}
        raw.setdefault("criteria", {})["env_tables"] = tables
        res = self.save_config(yaml.safe_dump(raw, allow_unicode=True, sort_keys=False))
        if not res.get("ok"):
            return res
        return {"ok": True, **self.criteria_status(),
                "imported": [{"name": e["name"], "rows": e["rows"], "skipped": e.get("skipped", 0),
                              "skipped_rows": e.get("skipped_rows", [])} for e in envs]}

    def criteria_clear(self) -> dict:
        raw = yaml.safe_load(self.config_text()) or {}
        (raw.get("criteria") or {}).pop("env_tables", None)
        res = self.save_config(yaml.safe_dump(raw, allow_unicode=True, sort_keys=False))
        return {"ok": bool(res.get("ok")), "message": res.get("message"), **self.criteria_status()}

    # ---- form view of the most-changed settings (YAML stays the source of truth) ----
    FORM_KEYS = [("data", "date_from"), ("data", "date_to"), ("work", "window_days"), ("work", "max_workers"), ("work", "memory_budget_gb"),
                 ("work", "supervisor", "db_max_concurrent"),
                 ("analysis", "screen", "min_effect"), ("analysis", "screen", "tail_share_max"),
                 ("analysis", "screen", "valley_min"), ("analysis", "screen", "retention_min"),
                 ("analysis", "screen", "mode_mass_max"), ("analysis", "screen", "backfill"), ("analysis", "grid", "backfill"),
                 ("analysis", "monitor", "per_grade"), ("analysis", "monitor", "family_tokens"), ("analysis", "monitor", "burden_target"),
                 ("analysis", "replay", "sample_trays"), ("source", "columns", "position_x"),
                 ("source", "columns", "position_y"), ("source", "columns", "grid_x"), ("source", "columns", "grid_y")]

    def config_form(self) -> dict:
        cfg = self.job.config
        out = {}
        raw = yaml.safe_load(self.config_text()) or {}
        for path in self.FORM_KEYS:
            v = raw if path[0] in ("source",) or path[:2] in (("analysis", "monitor"), ("analysis", "replay")) else cfg   # as written: empty = default
            for k in path:
                v = (v or {}).get(k) if isinstance(v, dict) else None
            if v is None and path[-1] == "db_max_concurrent":
                v = 0
            out[".".join(path)] = v
        return out

    def save_config_form(self, values: dict) -> dict:
        raw = yaml.safe_load(self.config_text()) or {}
        for key, v in values.items():
            path = key.split(".")
            if tuple(path) not in self.FORM_KEYS:
                continue
            node = raw
            for k in path[:-1]:
                nxt = node.get(k)
                if not isinstance(nxt, dict):
                    nxt = node[k] = {}
                node = nxt
            if v in ("", None) or (v is False and path[-1] == "backfill"):
                node.pop(path[-1], None)
            else:
                node[path[-1]] = v
        return self.save_config(yaml.safe_dump(raw, allow_unicode=True, sort_keys=False))

    # ---- response memo: results only change when a result/fixture file or the config changes ----
    def _sig(self) -> tuple:
        out = [self.job.config_hash()]
        for d in (self.job.out_dir / "results", self.src.fixtures_dir):
            try:
                out += sorted((e.name, e.stat().st_mtime_ns) for e in os.scandir(d) if e.name.endswith(".parquet")
                              or e.name.endswith(".json"))
            except OSError:
                pass
        return tuple(out)

    def memo(self, key, fn):
        """Answers that only change with the results. Two requests for the same one compute it once."""
        import collections

        if not hasattr(self, "_memo"):
            self._memo = collections.OrderedDict()
            self._memo_locks = {}
        k = (key, self._sig())
        if k in self._memo:
            self._memo.move_to_end(k)
            return self._memo[k]
        with self._memo_locks.setdefault(k, threading.Lock()):
            if k in self._memo:
                return self._memo[k]
            v = fn()
            self._memo[k] = v
            while len(self._memo) > 64:
                old, _ = self._memo.popitem(last=False)
                self._memo_locks.pop(old, None)
        self._memo_locks.pop(k, None)
        return v

    def table(self, name: str, q: dict) -> dict:
        return self.memo(("table", name, tuple(sorted(q.items()))), lambda: self._table(name, q))

    def _table(self, name: str, q: dict) -> dict:
        df, source = self.src.table(name)
        for col in ("group_grade", "check_code", "case_type", "scenario_id", "proposal_id", "grade_code"):
            if q.get(col) and col in df.columns:
                df = df[df[col] == q[col]]
        if q.get("min_score") and "score" in df.columns:
            df = df[df["score"] >= float(q["min_score"])]
        if q.get("sort") and q["sort"] in df.columns:
            df = df.sort_values(q["sort"], ascending=q.get("asc") == "1")
        if q.get("cols"):   # only the columns a screen uses
            keep = [c for c in q["cols"].split(",") if c in df.columns]
            df = df[keep] if keep else df
        total = len(df)
        limit = int(q.get("limit", 500))
        return {"table": name, "source": source, "total": total, "rows": df_records(df, limit),
                "columns": list(df.columns)}

    def overview(self) -> dict:
        return self.memo(("overview",), self._overview)

    def _overview(self) -> dict:
        meta, source = self.src.table("meta_assoc")
        ff, _ = self.src.table("first_fail_share")
        grades = sorted(set(meta["group_grade"]))
        per = meta.assign(_sig=meta["score"] > 0).groupby("group_grade", observed=True).agg(
            n_checks=("check_code", "nunique"), n_sig=("_sig", "sum"), top=("score", "max")).reset_index()
        cnt = ff.groupby("group_grade")["n_first_fail"].sum().rename("n_first_fail").reset_index()
        per = per.merge(cnt, on="group_grade", how="left")
        return {"source": source, "grades": grades, "per_grade": df_records(per),
                "good_grade": self.job.policy.good_grade(),
                "gate_grade": {c.check_code: c.grade_code for c in self.job.checks() if c.is_gate and c.grade_code}}

    @staticmethod
    def _chart_item(it: dict) -> dict:
        m = it["meta"]
        d = it.get("dist")
        dist = None
        if d:
            edges = list(d["lo"]) + [d["hi"][-1]] if d["lo"] else []
            dist = {"edges": edges, "counts": {m["good_grade"]: [0] + list(d["n_good"]) + [0],
                                               m["group_grade"]: [0] + list(d["n_grade"]) + [0]},
                    "good_grade": m["good_grade"], "grade": m["group_grade"], "lower": _clean(m.get("lower")),
                    "upper": _clean(m.get("upper")), "sigma_good": _clean(m.get("sigma_good")),
                    "k_sigma": _clean(m.get("k_sigma", 2.0)) or 2.0}
        trend = [{"label": t["week"], "effect": t["effect"], "se": t["se"], "n": t["n"]} for t in it.get("trend", [])]
        return {"key": it["key"], "meta": {k: _clean(v) for k, v in m.items()}, "dist": dist, "trend": trend}

    def evidence_bundle(self) -> bytes:
        from ..export.evidence_cache import bundle_bytes

        cache, src = self.src.evidence_cache()
        if cache is None:
            return b""
        cache.keys()  # load
        key = (src, cache._mtime)
        if getattr(self, "_bundle_key", None) != key:
            self._bundle, self._bundle_key = bundle_bytes(cache), key
        return self._bundle

    def evidence_keys(self) -> dict:
        cache, src = self.src.evidence_cache()
        if cache is None:
            return {"source": src, "items": []}
        rows = sorted((cache.index[k] for k in cache.ranked_keys()), key=lambda r: r["rank"])
        return {"source": src, "items": [{k: _clean(r[k]) for k in ("key", "group_grade", "check_code", "rank",
                                                                     "case_type", "theta_shrunk", "score")} for r in rows]}

    def evidence_items(self, keys: list[str], cached_only: bool = False) -> dict:
        """``cached_only``: answer from the evidence cache alone (row previews must stay quick)."""
        cache, src = self.src.evidence_cache()
        out = []
        for k in keys[:50]:
            it = cache.item(k) if cache else None
            if it is None and cached_only:
                out.append({"key": k, "meta": None, "dist": None, "trend": []})
            elif it is None:
                g, _, c = k.partition("|")
                d = self.detail(g, c)
                out.append({"key": k, **d})
            else:
                out.append({**self._chart_item(it), "source": src})
        return {"source": src, "items": out}

    SIGNAL_COLS = ("grid_theta", "grid_score", "grid_trays", "grid_sign", "signal_via",
                   "score", "score_C", "score_raw", "screen", "screen_basis", "known_here", "theta_shrunk", "pi_stability",
                   "lfsr", "margin_sigma", "margin_n", "retention", "halo", "tail_share", "valley_ratio", "moran", "mode_mass", "position")

    def signals(self) -> dict:
        return self.memo(("signals",), self._signals)

    def _signals(self) -> dict:
        """Every classified grade x check pair with the columns the signal screens read, column-wise."""
        meta, source = self.src.table("meta_assoc")
        cases, _ = self.src.table("case_table")
        imp, _ = self.src.table("importance")
        key = ["group_grade", "check_code"]
        cc = [c for c in ("case_type", "two_sided_dir", "opposite_across_grades") if c in cases.columns]
        j = cases[key + cc].merge(meta[key + [c for c in self.SIGNAL_COLS if c in meta.columns]], on=key, how="left")
        j = j.merge(imp[["check_code", "importance_volume"]], on="check_code", how="left")
        cache, _ = self.src.evidence_cache()
        have = set(cache.keys()) if cache else set()
        j["cached"] = [f"{g}|{c}" in have for g, c in zip(j["group_grade"], j["check_code"])]
        num = j.select_dtypes("number").columns
        j[num] = j[num].astype(float).round(4)
        sig = int((meta["score"] > 0).sum())
        return {"source": source, "total_pairs": int(len(meta)), "significant": sig, "columns": list(j.columns),
                "rows": [[_clean(v) for v in r] for r in j.itertuples(index=False, name=None)]}

    # ------------------------------------------------------------ monitoring definitions
    DECISIONS = ("candidate", "confirmed", "hold", "excluded")

    def _decisions_path(self) -> Path:
        return self.job.out_dir / "decisions.json"

    def decisions(self) -> dict:
        return read_json(self._decisions_path(), {}) or {}

    def save_decision(self, body: dict) -> dict:
        """Keep (or drop, with an empty status) the user's decision on one grade x item definition."""
        key, status = str(body.get("key") or ""), str(body.get("status") or "")
        if "|" not in key or (status and status not in self.DECISIONS):
            raise ValueError("bad decision")
        with self.mon_lock:
            d = self.decisions()
            if not status:
                d.pop(key, None)
            else:
                keep = {k: body.get(k) for k in ("type", "side", "unit", "line_k", "line", "alert", "capture", "burden",
                                                 "val_capture", "val_burden", "parts") if body.get(k) is not None}
                d[key] = {**keep, "status": status, "memo": str(body.get("memo") or "")[:500], "updated": time.time()}
            self.job.out_dir.mkdir(parents=True, exist_ok=True)
            atomic_write_json(self._decisions_path(), d)
        return {"ok": True, "decisions": d}

    def monitor(self) -> dict:
        p = self.job.out_dir / "results" / "monitor_def.parquet"
        if not p.exists():
            return {"available": False, "decisions": self.decisions()}
        df = self.src._read(p)
        info = (read_json(self.job.out_dir / "results" / "results_info.json", {}) or {}).get("monitor", {})
        from ..pipeline.replay import replay_dir

        man = read_json(replay_dir(self.job) / "_manifest.json", {}) or {}
        def rows():
            num = df.select_dtypes("number").columns
            return df_records(df.assign(**{c: df[c].astype(float).round(5) for c in num}))

        self._warm_start()          # the sample view is built before the first candidate is opened
        return {"available": True, "rows": self.memo(("monitor_rows",), rows), "decisions": self.decisions(), "info": info,
                "trays": len(man.get("units", [])), "burden_target": float(self._mon_cfg()["burden_target"])}

    def item_ladder(self, check: str, side: str, grades: list[str]) -> dict:
        from ..methods.replay import ReplayCache
        from ..pipeline.monitor import Sample, ladder
        from ..pipeline.replay import replay_dir

        man_p = replay_dir(self.job) / "_manifest.json"
        if not man_p.exists():
            raise ValueError("표본 캐시가 없습니다. 실행(또는 다시 집계)을 먼저 하세요")
        sig = (read_json(man_p, {}).get("signature"), man_p.stat().st_mtime)
        with self.mon_lock:
            if getattr(self, "_mon_sig", None) != sig:
                self._mon = Sample(self.job, ReplayCache(replay_dir(self.job)))
                self._mon_sig = sig
            if check not in set(self._mon.rc.manifest.get("columns") or []):
                raise ValueError("이 아이템의 원본 값이 표본 캐시에 없습니다")
            return ladder(self._mon, check, side if side in ("upper", "lower") else "upper", [g for g in grades if g][:12])

    def _mon_sample(self):
        """The sample cache view the monitoring figures are computed on (call with ``mon_lock`` held)."""
        from ..methods.replay import ReplayCache
        from ..pipeline.monitor import Sample
        from ..pipeline.replay import replay_dir

        man_p = replay_dir(self.job) / "_manifest.json"
        if not man_p.exists():
            raise ValueError("표본 캐시가 없습니다. 실행(또는 다시 집계)을 먼저 하세요")
        sig = (read_json(man_p, {}).get("signature"), man_p.stat().st_mtime)
        if getattr(self, "_mon_sig", None) != sig:
            self._mon = Sample(self.job, ReplayCache(replay_dir(self.job))).prepare()
            self._mon_sig = sig
        return self._mon

    def monitor_try(self, grade: str, check: str, side: str) -> dict:
        """A definition settled for another grade, tried on this one: the default line and its figures
        for ``grade`` x ``check`` on the given side of the item, whether or not the pair is a candidate."""
        from ..pipeline.monitor import define

        with self.mon_lock:
            sm = self._mon_sample()
            if check not in set(sm.rc.manifest.get("columns") or []):
                raise ValueError("이 아이템의 원본 값이 표본 캐시에 없습니다")
            if grade not in sm.rc.grades:
                raise ValueError("표본 tray에 이 등급이 없습니다")
            keep = dict(sm.kept)
            row = define(sm, grade, check, 1.0 if side != "lower" else -1.0)
            sm.kept = keep                       # a trial leaves nothing behind
        out = {"group_grade": grade, "check_code": check}
        for k in ("side", "note", "unit", "line_k", "line", "alert", "capture", "burden", "val_capture", "val_burden", "eggs", "eggs_with"):
            v = row.get(k)
            out[k] = None if (isinstance(v, float) and not np.isfinite(v)) else (v.item() if hasattr(v, "item") else v)
        return out

    def item_grades(self, check: str) -> list[dict]:
        """Every grade the item gives a passing signal for (strongest first): one item, several grades."""
        meta, _ = self.src.table("meta_assoc")
        case, _ = self.src.table("case_table")
        if not len(meta) or not len(case):
            return []
        m = meta[meta["check_code"].astype(str) == check].merge(case[["group_grade", "check_code", "case_type"]], on=["group_grade", "check_code"])
        m = m[(m["score"] > 0) & m["case_type"].isin(["case1", "case2", "case3"])].sort_values("score", ascending=False).head(16)
        out = []
        for r in m.itertuples(index=False):
            via = getattr(r, "signal_via", None) == "grid"
            th = getattr(r, "grid_theta", None) if via else r.theta_shrunk
            out.append({"grade": str(r.group_grade), "theta": None if th is None or not np.isfinite(th) else round(float(th), 4),
                        "score": round(float(r.score), 4), "case_type": r.case_type, "via": "grid" if via else ""})
        return out

    def grade_info(self, grade: str) -> dict:
        from ..pipeline.gradeinfo import grade_info

        from ..pipeline.gradecard import grade_card

        res = self.job.out_dir / "results"
        info = grade_info(self.job, res, grade)
        key = (grade, (res / "grade_card.json").stat().st_mtime if (res / "grade_card.json").exists() else 0)
        cache = self.__dict__.setdefault("_gcards", {})
        if key not in cache:                      # the gate distributions read the tray histograms: once per grade
            if len(cache) > 400:
                cache.clear()
            cache[key] = grade_card(self.job, res, grade, self.src.distribution)
        return {**info, **cache[key]}

    def _mon_cfg(self) -> dict:
        from ..pipeline.monitor import mcfg

        return mcfg(self.job)

    # ---- the definition card's data: computed once per pair, kept compressed in memory and on disk
    DETAIL_MEM = 400        # payloads kept in memory (a payload is some tens of KB compressed)

    def _detail_tag(self) -> str | None:
        from ..export.cards import card_tag

        return card_tag(self.job)

    def monitor_detail_gz(self, grade: str, check: str, warm: bool = True) -> bytes:
        """The card's JSON, gzip-compressed. Memory, then disk, then computed (and stored in both)."""
        from ..export.cards import card_dump, card_read, card_write

        tag = self._detail_tag()
        if tag is None:
            raise ValueError("표본 캐시가 없습니다. 실행(또는 다시 집계)을 먼저 하세요")
        mem = self.__dict__.setdefault("_det_mem", {})
        key = (tag, grade, check)
        body = mem.pop(key, None)
        if body is None:
            body = card_read(self.job, tag, grade, check)
        if body is None:
            # a card already being computed (being warmed, or asked for twice) is waited for, not computed again
            busy = self.__dict__.setdefault("_det_busy", {})
            with self.det_lock:
                ev = busy.get(key)
                mine = ev is None
                if mine:
                    ev = busy[key] = threading.Event()
            if not mine:
                ev.wait(60)
                body = mem.get(key) or card_read(self.job, tag, grade, check)
            if body is None:
                try:
                    body = card_dump(self.monitor_detail(grade, check))
                    card_write(self.job, tag, grade, check, body)
                    mem[key] = body
                finally:
                    if mine:
                        busy.pop(key, None)
                        ev.set()
        mem.pop(key, None)
        mem[key] = body                                      # most recently used last
        while len(mem) > self.DETAIL_MEM:
            mem.pop(next(iter(mem)), None)
        if warm:
            self._warm_grade(grade, check)
        return body

    def monitor_detail_peek(self, grade: str, check: str) -> bytes | None:
        """The stored card if there is one; otherwise it goes to the front of the warming queue."""
        from ..export.cards import card_read

        tag = self._detail_tag()
        if tag is None:
            return None
        mem = self.__dict__.setdefault("_det_mem", {})
        body = mem.get((tag, grade, check))
        if body is None:
            body = card_read(self.job, tag, grade, check)
            if body is not None:
                mem[(tag, grade, check)] = body
        if body is None:
            q = self.__dict__.setdefault("_warm_q", [])
            if (tag, grade, check) not in q:                 # keep the order the screen asked for
                self._warm_q = [(tag, grade, check)] + q
            self._warm_start()
        return body

    def monitor_warm(self, grade: str, checks: list[str]) -> dict:
        """The screen's own order of a grade's candidates (as listed, from the one after the open card):
        prepare them in that order, before anything else that was queued."""
        from ..export.cards import card_path

        tag = self._detail_tag()
        if tag is None:
            return {"queued": 0}
        mem = self.__dict__.setdefault("_det_mem", {})
        want = [(tag, grade, c) for c in dict.fromkeys(checks[:60])
                if (tag, grade, c) not in mem and not card_path(self.job, tag, grade, c).exists()]
        rest = [j for j in self.__dict__.setdefault("_warm_q", []) if j not in set(want) and j[1] == grade]
        self._warm_q = want + rest
        if want:
            self._warm_start()
        return {"queued": len(want)}

    # ---- warming: while one candidate of a grade is looked at, the grade's other cards are prepared
    def _warm_start(self) -> None:
        if getattr(self, "_warm_thread", None) and self._warm_thread.is_alive():
            return
        self.__dict__.setdefault("_warm_q", [])
        self.__dict__.setdefault("_fg", 0)
        self._warm_thread = threading.Thread(target=self._warm_loop, name="detail-warm", daemon=True)
        self._warm_thread.start()

    def _warm_loop(self) -> None:
        try:
            with self.mon_lock:
                self._mon_sample()
        except Exception:  # noqa: BLE001 - nothing to warm without a sample cache
            return
        idle = 0
        while idle < 600:                     # the thread ends after a minute without work; a request starts it again
            job = None
            if not self._fg and self._warm_q:
                try:
                    job = self._warm_q.pop(0)
                except IndexError:
                    job = None
            if job is None:
                idle += 1
                time.sleep(0.1)
                continue
            idle = 0
            try:
                if job[0] == self._detail_tag():
                    self.monitor_detail_gz(job[1], job[2], warm=False)
            except Exception:  # noqa: BLE001 - a card that cannot be computed is reported when it is opened
                pass

    def _warm_grade(self, grade: str, check: str) -> None:
        """Queue the grade's other candidates (the ones shown first come first), replacing what was queued."""
        tag = self._detail_tag()
        try:
            df = self.src._read(self.job.out_dir / "results" / "monitor_def.parquet")
        except OSError:
            return
        g = df[df["group_grade"] == grade]
        can = g["capture"].notna() | g["note"].isin(["no_margin", "no_split"])
        g = g[can & (g["check_code"] != check)]
        if not len(g):
            return
        gain = (g["capture"].fillna(0) - g["burden"].fillna(0)).to_numpy()
        lead = (g["family_of"].fillna("") == "").to_numpy() if "family_of" in g.columns else np.ones(len(g), bool)
        order = np.lexsort((-gain, ~lead))                   # representatives first, best separating first
        mem = self.__dict__.setdefault("_det_mem", {})
        self._warm_q = [(tag, grade, c) for c in g["check_code"].to_numpy()[order] if (tag, grade, c) not in mem][:40]
        self._warm_start()

    def _mon_pair(self, grade: str, check: str):
        """The sample and what a card of this pair is computed from: (sample, mix parts | None, effect, line)."""
        import json as _json

        with self.mon_lock:
            sm = self._mon_sample()
            df = self.src._read(self.job.out_dir / "results" / "monitor_def.parquet")
            row = df[(df["group_grade"] == grade) & (df["check_code"] == check)]
            if len(row) and row.iloc[0]["type"] == "mix":
                return sm, _json.loads(row.iloc[0]["parts"]), None, None
            meta, _ = self.src.table("meta_assoc")
            m = meta[(meta["group_grade"] == grade) & (meta["check_code"] == check)]
            if not len(m):
                raise ValueError("unknown pair")
            k = None
            if len(row):
                r0 = row.iloc[0]
                k = r0["g_line_k"] if r0.get("unit") == "grid" else r0["line_k"]
            m0 = m.iloc[0]
            theta = m0["grid_theta"] if m0.get("signal_via") == "grid" else m0["theta_shrunk"]
        return sm, None, float(theta), None if k is None or pd.isna(k) else float(k)

    def monitor_detail(self, grade: str, check: str) -> dict:
        from ..pipeline.monitor import detail, detail_mix

        sm, parts, theta, k = self._mon_pair(grade, check)
        # the card itself is computed outside the lock: one being warmed does not hold up one being waited for
        return detail_mix(sm, grade, parts) if parts is not None else detail(sm, grade, check, theta, k)

    def monitor_egg(self, grade: str, check: str, egg: int) -> dict:
        """Another egg of the sample on the map (picked in the card's egg scatter)."""
        from ..pipeline.monitor import egg_detail

        if self._detail_tag() is None:
            raise ValueError("표본 캐시가 없습니다. 실행(또는 다시 집계)을 먼저 하세요")
        sm, parts, theta, _ = self._mon_pair(grade, check)
        if parts is not None:
            raise ValueError("혼합 정의에는 맵이 없습니다")
        return egg_detail(sm, grade, check, theta, egg)

    def monitor_eggs(self, grade: str, check: str, eggs: list, maps: list | None = None) -> dict:
        """Several eggs picked in the card's egg scatter, laid over one another (and the single maps of a few)."""
        from ..pipeline.monitor import eggs_overlay

        if self._detail_tag() is None:
            raise ValueError("표본 캐시가 없습니다. 실행(또는 다시 집계)을 먼저 하세요")
        sm, parts, theta, _ = self._mon_pair(grade, check)
        if parts is not None:
            raise ValueError("혼합 정의에는 맵이 없습니다")
        return eggs_overlay(sm, grade, check, theta, [int(e) for e in eggs or []], [int(e) for e in maps or []])

    def detail(self, grade: str, check: str) -> dict:
        cache, src = self.src.evidence_cache()
        it = cache.item(f"{grade}|{check}") if cache else None
        if it is not None:
            meta, msrc = self.src.table("meta_assoc")
            row = meta[(meta["group_grade"] == grade) & (meta["check_code"] == check)]
            ci = self._chart_item(it)
            return {"source": msrc, "meta": df_records(row)[0] if len(row) else ci["meta"], "dist": ci["dist"],
                    "trend": ci["trend"]}
        return self._detail_scan(grade, check)

    def _detail_scan(self, grade: str, check: str) -> dict:
        meta, source = self.src.table("meta_assoc")
        row = meta[(meta["group_grade"] == grade) & (meta["check_code"] == check)]
        return {"source": source, "meta": df_records(row)[0] if len(row) else None,
                "dist": self.src.distribution(grade, check), "trend": self.src.trend(grade, check)}


def make_handler(app: App):
    class Handler(BaseHTTPRequestHandler):
        server_version = "egg_eval_tool"

        def log_message(self, fmt, *args):  # keep the console quiet
            return

        def _send(self, code: int, body: bytes, ctype: str, headers: dict | None = None):
            t0 = getattr(self, "_t0", None)
            if t0 is not None:   # slow screen requests go to the run log with their path
                dt = time.time() - t0
                if dt >= SLOW_REQUEST_S and urlparse(self.path).path.startswith("/api/"):
                    try:
                        app.store.log("ui_slow", path=urlparse(self.path).path, seconds=round(dt, 2))
                    except Exception:  # noqa: BLE001
                        pass
                self._t0 = None
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _send_gz(self, body: bytes):
            """A stored gzip-compressed JSON body, sent as it is when the browser takes gzip."""
            import gzip

            if "gzip" not in (self.headers.get("Accept-Encoding") or ""):
                return self._send(200, gzip.decompress(body), "application/json; charset=utf-8")
            return self._send(200, body, "application/json; charset=utf-8", {"Content-Encoding": "gzip"})

        def _json(self, obj, code: int = 200):
            self._send(code, to_json(obj), "application/json; charset=utf-8")

        def _body(self) -> dict:
            n = int(self.headers.get("Content-Length") or 0)
            if not n:
                return {}
            return json.loads(self.rfile.read(n).decode("utf-8"))

        def do_GET(self):  # noqa: N802
            self._t0 = time.time()
            u = urlparse(self.path)
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            try:
                if u.path in ("/", "/index.html"):
                    return self._send(200, (STATIC / "index.html").read_bytes(), "text/html; charset=utf-8")
                if u.path.startswith("/download/"):
                    name = u.path[len("/download/"):]
                    p = (app.job.out_dir / name).resolve()
                    if p.parent != app.job.out_dir.resolve() or not p.name.startswith("report_") or p.suffix != ".xlsx" \
                            or not p.exists():
                        return self._json({"error": "not found"}, 404)
                    self.send_response(200)
                    self.send_header("Content-Type", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
                    self.send_header("Content-Disposition", f'attachment; filename="{p.name}"')
                    data = p.read_bytes()
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return None
                if u.path.startswith("/static/"):
                    p = (STATIC / u.path[len("/static/"):]).resolve()
                    if STATIC.resolve() not in p.parents or not p.exists():
                        return self._json({"error": "not found"}, 404)
                    ctype = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
                    if ctype.startswith("text/") or ctype.endswith("javascript"):
                        ctype += "; charset=utf-8"
                    return self._send(200, p.read_bytes(), ctype)
                if u.path == "/api/status":
                    return self._json(app.status())
                if u.path == "/api/storage":
                    return self._json(app.storage())
                if u.path == "/api/config":
                    return self._json({"path": str(app.config_path), "text": app.config_text(), "form": app.config_form()})
                if u.path == "/api/overview":
                    return self._json(app.overview())
                if u.path.startswith("/api/table/"):
                    name = u.path.rsplit("/", 1)[-1]
                    if name not in RESULT_TABLES:
                        return self._json({"error": "unknown table"}, 404)
                    return self._json(app.table(name, q))
                if u.path == "/api/evidence_bundle":
                    return self._send(200, app.evidence_bundle(), "application/octet-stream")
                if u.path == "/api/criteria":
                    return self._json(app.criteria_status())
                if u.path == "/api/signals":
                    return self._json(app.signals())
                if u.path == "/api/evidence_keys":
                    return self._json(app.evidence_keys())
                if u.path == "/api/evidence_items":
                    return self._json(app.evidence_items([k for k in q.get("keys", "").split(",") if k], q.get("cached") == "1"))
                if u.path == "/api/monitor":
                    return self._json(app.monitor())
                if u.path == "/api/item_ladder":
                    return self._json(app.item_ladder(q["check"], q.get("side", "upper"), q.get("grades", "").split(",")))
                if u.path == "/api/monitor_try":
                    return self._json(app.monitor_try(q["grade"], q["check"], q.get("side", "upper")))
                if u.path == "/api/item_grades":
                    return self._json({"check": q["check"], "grades": app.item_grades(q["check"])})
                if u.path == "/api/grade_info":
                    return self._json(app.grade_info(q["grade"]))
                if u.path == "/api/grade_space":
                    return self._json(read_json(app.job.out_dir / "results" / "grade_space.json", {}) or {})
                if u.path == "/api/monitor_egg":
                    try:
                        return self._json(app.monitor_egg(q["grade"], q["check"], int(q.get("egg", -1))))
                    except ValueError as e:
                        return self._json({"error": str(e)}, 400)
                if u.path == "/api/monitor_warm":
                    return self._json(app.monitor_warm(q["grade"], [c for c in q.get("checks", "").split("\x1f") if c]))
                if u.path == "/api/monitor_detail" and q.get("pre"):     # asked ahead: only what is ready
                    body = app.monitor_detail_peek(q["grade"], q["check"])
                    if body is None:
                        self.send_response(204)
                        self.send_header("Cache-Control", "no-store")
                        self.end_headers()
                        return None
                    return self._send_gz(body)
                if u.path == "/api/monitor_detail":
                    app._fg = getattr(app, "_fg", 0) + 1         # a card being waited for goes before warming
                    try:
                        body = app.monitor_detail_gz(q["grade"], q["check"])
                    finally:
                        app._fg -= 1
                    return self._send_gz(body)
                if u.path == "/api/detail":
                    return self._json(app.detail(q["grade"], q["check"]))
                return self._json({"error": "not found"}, 404)
            except Exception as exc:  # noqa: BLE001
                return self._json({"error": f"{type(exc).__name__}: {exc}"}, 500)

        def do_POST(self):  # noqa: N802
            self._t0 = time.time()
            u = urlparse(self.path)
            try:
                body = self._body()  # read once: the request stream cannot be read again
                if u.path == "/api/control":
                    return self._json(app.control(body.get("command", ""), bool(body.get("confirm_rework")), bool(body.get("skip_backfill"))))
                if u.path == "/api/config_form":
                    return self._json(app.save_config_form(body.get("values") or {}))
                if u.path == "/api/config":
                    return self._json(app.save_config(body.get("text", "")))
                if u.path == "/api/config_probe":
                    return self._json(app.config_probe())
                if u.path == "/api/aggregate":
                    return self._json(app.aggregate())
                if u.path == "/api/storage/cleanup":
                    return self._json(app.storage_cleanup(body))
                if u.path == "/api/storage/retire":
                    return self._json(app.storage_retire(body))
                if u.path == "/api/export_excel":
                    return self._json(app.export_excel())
                if u.path == "/api/criteria/parse":
                    return self._json(app.criteria_parse(body))
                if u.path == "/api/criteria/save":
                    return self._json(app.criteria_save(body))
                if u.path == "/api/criteria/clear":
                    return self._json(app.criteria_clear())
                if u.path == "/api/decision":
                    return self._json(app.save_decision(body))
                if u.path == "/api/monitor_eggs":
                    try:
                        return self._json(app.monitor_eggs(body.get("grade", ""), body.get("check", ""), body.get("eggs"), body.get("maps")))
                    except (ValueError, TypeError) as e:
                        return self._json({"error": str(e)}, 400)
                if u.path == "/api/evidence":
                    return self._json(export_evidence(app.src, body.get("findings"),
                                                      top_n=int(body.get("top_n", 10))))
                if u.path == "/api/fixtures":
                    from ..fixtures import generate_fixtures

                    generate_fixtures(job=app.job, out=app.job.out_dir / "fixtures")
                    return self._json({"ok": True})
                return self._json({"error": "not found"}, 404)
            except Exception as exc:  # noqa: BLE001
                return self._json({"error": f"{type(exc).__name__}: {exc}"}, 500)

    return Handler


def make_server(config_path: str, host: str = "127.0.0.1", port: int = 8765):
    app = App(config_path)
    return ThreadingHTTPServer((host, port), make_handler(app)), app


def serve(config_path: str, host: str = "127.0.0.1", port: int = 8765, open_browser: bool = True) -> None:
    httpd, app = make_server(config_path, host, port)
    url = f"http://{host}:{httpd.server_address[1]}/"
    print(f"egg_eval_tool UI: {url}  (Ctrl+C to quit)")
    if open_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
