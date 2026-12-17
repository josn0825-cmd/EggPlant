"""File-system StateStore (spec 5.6 and section 9).

Layout under ``state_dir``::

    job.json                      job id, config hash, interface version
    status.json                   live progress (atomic rewrite)
    control.json                  pause/stop requests from the UI
    manifest.json                 committed unit list per stage
    log.jsonl                     structured event log
    locks/<stage>__<unit>.lock    per-unit lock (pid inside)
    units/<stage>/<unit>/         committed results + _DONE.json marker

A unit result is committed by renaming a fully written temporary directory that
already contains its ``_DONE.json`` marker, so a unit is either completely
present with a valid checksum or treated as incomplete and recomputed.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import threading
import time
from enum import Enum
from pathlib import Path
from typing import Any

MARKER = "_DONE.json"


class Status(str, Enum):
    DONE = "done"
    INCOMPLETE = "incomplete"
    MISSING = "missing"


def _safe(name: str) -> str:
    return "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in str(name))


_SHARING = (5, 32, 33)   # Windows: access denied / file in use by another process / locked region


def safe_replace(src, dst, tries: int = 40) -> None:
    """``os.replace`` that waits out a reader. On Windows a file (or a folder holding a file)
    that another process has open cannot be replaced: the screen reading status.json or a
    result table at that moment made the run crash. Retries for about 6 s, then raises."""
    delay = 0.02
    for i in range(tries):
        try:
            os.replace(src, dst)
            return
        except OSError as exc:
            if not isinstance(exc, PermissionError) and getattr(exc, "winerror", None) not in _SHARING:
                raise
            if i == tries - 1:
                raise
        time.sleep(delay)
        delay = min(delay * 1.5, 0.25)


def atomic_write_text(path: Path, text: str, durable: bool = True) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
        if durable:
            f.flush()
            os.fsync(f.fileno())
    try:
        safe_replace(tmp, path)
    except OSError:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def atomic_write_json(path: Path, obj: Any, durable: bool = True) -> None:
    atomic_write_text(path, json.dumps(obj, ensure_ascii=False, indent=2, default=str), durable)


def read_json(path: Path, default: Any = None) -> Any:
    for i in range(5):   # a writer replacing the file at this moment (Windows): try again shortly
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        except (FileNotFoundError, json.JSONDecodeError):
            return default
        except OSError:
            time.sleep(0.02 * (i + 1))
    return default


def dir_checksum(directory: Path) -> str:
    h = hashlib.sha256()
    for p in sorted(directory.rglob("*")):
        if p.is_file() and p.name != MARKER:
            h.update(p.relative_to(directory).as_posix().encode())
            with open(p, "rb") as f:
                for chunk in iter(lambda: f.read(1 << 20), b""):
                    h.update(chunk)
    return h.hexdigest()


_VERIFIED: dict[str, tuple] = {}


_LISTED: dict = {}
_MARKED: dict[str, dict[str, str]] = {}      # stage folder -> {unit folder: unit id} of units seen committed


def verified(directory: Path, marker: dict | None) -> bool:
    """Checksum check with a per-process memo keyed by file names, sizes and mtimes, so
    repeated scans (UI polling, aggregation) do not re-hash every tray directory."""
    if not marker or not marker.get("checksum"):
        return False
    try:
        sig = tuple(sorted((p.name, st.st_size, st.st_mtime_ns) for p in directory.iterdir()
                           if p.is_file() and p.name != MARKER for st in (p.stat(),)))
    except OSError:
        return False
    key = str(directory)
    hit = _VERIFIED.get(key)
    if hit and hit[0] == sig and hit[1] == marker["checksum"]:
        return True
    ok = dir_checksum(directory) == marker["checksum"]
    if ok:
        _VERIFIED[key] = (sig, marker["checksum"])
    return ok


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


class FileStateStore:
    def __init__(self, state_dir: str | Path):
        self.root = Path(state_dir)
        self.root.mkdir(parents=True, exist_ok=True)
        (self.root / "units").mkdir(exist_ok=True)
        (self.root / "locks").mkdir(exist_ok=True)

    # ------------------------------------------------------------------ job
    def init_job(self, job: dict) -> None:
        """Record job identity. A changed config hash is logged, not fatal; stage
        implementations decide which committed results remain valid."""
        prev = read_json(self.root / "job.json", {})
        if prev and prev.get("config_hash") != job.get("config_hash"):
            self.log("config_changed", previous=prev.get("config_hash"), current=job.get("config_hash"))
        atomic_write_json(self.root / "job.json", {**job, "updated": time.time()})

    def job_info(self) -> dict:
        return read_json(self.root / "job.json", {})

    # ---------------------------------------------------------------- units
    def unit_dir(self, unit_id: str, stage: str) -> Path:
        return self.root / "units" / _safe(stage) / _safe(unit_id)

    def tmp_dir(self, unit_id: str, stage: str) -> Path:
        d = self.root / "units" / _safe(stage) / f".tmp-{_safe(unit_id)}-{os.getpid()}-{time.time_ns()}"
        d.mkdir(parents=True, exist_ok=False)
        return d

    def get_unit_status(self, unit_id: str, stage: str) -> Status:
        d = self.unit_dir(unit_id, stage)
        if not d.exists():
            return Status.MISSING
        marker = read_json(d / MARKER)
        if not marker or "checksum" not in marker:
            return Status.INCOMPLETE
        if not verified(d, marker):
            return Status.INCOMPLETE
        return Status.DONE

    def commit_unit(self, unit_id: str, stage: str, result_path: str | Path, checksum: str | None = None,
                    meta: dict | None = None) -> str:
        """Commit a fully written temporary directory as the unit result."""
        tmp = Path(result_path)
        checksum = checksum or dir_checksum(tmp)
        atomic_write_json(tmp / MARKER, {"unit_id": unit_id, "stage": stage, "checksum": checksum,
                                         "committed": time.time(), **(meta or {})})
        final = self.unit_dir(unit_id, stage)
        if final.exists():
            trash = final.with_name(f".trash-{final.name}-{time.time_ns()}")
            safe_replace(final, trash)
            shutil.rmtree(trash, ignore_errors=True)
        safe_replace(tmp, final)
        self.log("unit_committed", unit=unit_id, stage=stage)
        return checksum

    def mark_incomplete(self, unit_id: str, stage: str) -> None:
        d = self.unit_dir(unit_id, stage)
        if d.exists():
            shutil.rmtree(d, ignore_errors=True)
        self.log("unit_marked_incomplete", unit=unit_id, stage=stage)

    LIST_TTL = 30.0
    LIST_TTL_MARKED = 300.0   # unverified listings follow the folder's change time; this is only a fallback

    def list_done(self, stage: str, verify: bool = True) -> list[str]:
        """Committed units. Re-scanned only when the stage folder changes (a commit or a
        removal renames a folder in it) or after ``LIST_TTL`` seconds.

        ``verify=True`` (the pipeline): a unit counts only if its files match the checksum in its
        marker; the first scan of a process reads every file. ``verify=False`` (screens that show
        counts and lists): a unit counts when its marker is there. No data file is opened, and a
        marker is read once per process, so a start-up with thousands of trays stays quick."""
        base = self.root / "units" / _safe(stage)
        if not base.exists():
            return []
        try:
            mt = base.stat().st_mtime_ns
        except OSError:
            mt = None
        key = (str(base), bool(verify))
        hit = _LISTED.get(key)
        if hit and hit[0] == mt and time.time() - hit[1] < (self.LIST_TTL if verify else self.LIST_TTL_MARKED):
            return list(hit[2])
        out = self._scan_done(base) if verify else self._scan_marked(base)
        _LISTED[key] = (mt, time.time(), out)
        return list(out)

    def _scan_marked(self, base: Path) -> list[str]:
        seen = _MARKED.setdefault(str(base), {})
        try:
            names = sorted(e.name for e in os.scandir(base) if not e.name.startswith(".") and e.is_dir())
        except OSError:
            return []
        for gone in set(seen) - set(names):
            seen.pop(gone, None)
        out = []
        for n in names:
            if n not in seen:
                marker = read_json(base / n / MARKER, None)
                if not marker or not marker.get("checksum"):
                    continue                              # not committed (yet): looked at again next time
                seen[n] = marker.get("unit_id", n)
            out.append(seen[n])
        return out

    def _scan_done(self, base: Path) -> list[str]:
        out = []
        for d in sorted(base.iterdir()):
            if d.name.startswith("."):
                continue
            marker = read_json(d / MARKER, {})
            if verified(d, marker):
                out.append(marker.get("unit_id", d.name))
        return out

    def list_incomplete(self, stage: str) -> list[str]:
        base = self.root / "units" / _safe(stage)
        if not base.exists():
            return []
        bad = []
        for d in sorted(base.iterdir()):
            if d.name.startswith("."):
                continue
            marker = read_json(d / MARKER, {})
            if not marker.get("checksum") or dir_checksum(d) != marker["checksum"]:
                bad.append(marker.get("unit_id", d.name))
        return bad

    def cleanup(self, stage: str) -> list[str]:
        """Delete incomplete unit results and stale temporary directories."""
        base = self.root / "units" / _safe(stage)
        removed = []
        if not base.exists():
            return removed
        for d in list(base.iterdir()):
            if d.name.startswith(".tmp-") or d.name.startswith(".trash-"):
                parts = d.name.split("-")
                pid = int(parts[-2]) if len(parts) >= 3 and parts[-2].isdigit() else -1
                if d.name.startswith(".trash-") or not _pid_alive(pid):
                    shutil.rmtree(d, ignore_errors=True)
                continue
            marker = read_json(d / MARKER, {})
            if not marker.get("checksum") or dir_checksum(d) != marker["checksum"]:
                shutil.rmtree(d, ignore_errors=True)
                removed.append(d.name)
        if removed:
            self.log("cleanup_incomplete", stage=stage, units=removed)
        return removed

    # ---------------------------------------------------------------- locks
    def acquire_lock(self, unit_id: str, stage: str) -> bool:
        p = self.root / "locks" / f"{_safe(stage)}__{_safe(unit_id)}.lock"
        for _ in range(2):
            try:
                fd = os.open(p, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                with os.fdopen(fd, "w") as f:
                    f.write(str(os.getpid()))
                return True
            except FileExistsError:
                try:
                    pid = int(p.read_text().strip() or -1)
                except (OSError, ValueError):
                    pid = -1
                if _pid_alive(pid):
                    return False
                p.unlink(missing_ok=True)
        return False

    def release_lock(self, unit_id: str, stage: str) -> None:
        p = self.root / "locks" / f"{_safe(stage)}__{_safe(unit_id)}.lock"
        p.unlink(missing_ok=True)

    # ------------------------------------------------------- status/control
    def write_status(self, status: dict) -> None:
        # status is rewritten many times a second and only read by the screen: no fsync, and a
        # write that stays blocked is skipped (the next one catches up) instead of ending the run
        try:
            atomic_write_json(self.root / "status.json", {**status, "updated": time.time()}, durable=False)
        except OSError as exc:
            now = time.time()
            if now - getattr(self, "_status_skip_logged", 0) > 60:
                self._status_skip_logged = now
                self.log("status_write_skipped", error=f"{type(exc).__name__}: {exc}")

    def read_status(self) -> dict:
        return read_json(self.root / "status.json", {})

    def set_control(self, command: str) -> None:
        atomic_write_json(self.root / "control.json", {"command": command, "ts": time.time()})

    def get_control(self) -> str:
        return (read_json(self.root / "control.json", {}) or {}).get("command", "run")

    def write_manifest(self, extra: dict | None = None) -> None:
        stages = {}
        base = self.root / "units"
        for d in sorted(base.iterdir()) if base.exists() else []:
            if d.is_dir():
                stages[d.name] = self.list_done(d.name)
        atomic_write_json(self.root / "manifest.json", {"stages": stages, **(extra or {}), "written": time.time()})

    def log(self, event: str, **fields) -> None:
        rec = {"ts": time.time(), "event": event, "pid": os.getpid(), **fields}
        with open(self.root / "log.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")

    def tail_log(self, n: int = 50) -> list[dict]:
        p = self.root / "log.jsonl"
        if not p.exists():
            return []
        size, chunk = p.stat().st_size, max(4096, n * 600)
        with open(p, "rb") as f:   # read only the end of the file, growing the window if needed
            while True:
                f.seek(max(0, size - chunk))
                data = f.read()
                if size <= chunk or data.count(b"\n") > n:
                    break
                chunk *= 2
        lines = data.decode("utf-8", errors="replace").splitlines()
        if size > chunk:
            lines = lines[1:]      # first line may be cut
        lines = lines[-n:]
        out = []
        for ln in lines:
            try:
                out.append(json.loads(ln))
            except json.JSONDecodeError:
                pass
        return out

    # ------------------------------------------------------------ globals
    def write_global(self, name: str, obj: Any) -> None:
        atomic_write_json(self.root / f"{name}.json", obj)

    def read_global(self, name: str, default: Any = None) -> Any:
        return read_json(self.root / f"{name}.json", default)
