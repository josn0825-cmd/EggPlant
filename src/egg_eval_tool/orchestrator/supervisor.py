"""Supervised worker pool for S2 (replaces ProcessPoolExecutor).

Why not ProcessPoolExecutor: when one worker process dies abruptly the whole executor is
marked broken and every pending future fails. Here each worker is an individual process
with its own pipe, so one crash only re-queues that worker's unit.

What the supervisor does (every option lives in ``work.supervisor``):

* worker count: at most ``work.max_workers`` (and never more than the CPU count);
  the live target moves between 1 and that maximum.
* memory governor (system memory used, as a fraction):
  ``mem_pause``  -> no new units are started,
  ``mem_shrink`` -> target - 1 (the next worker that becomes idle is retired),
  ``mem_kill``   -> the busiest worker by memory is terminated and its unit re-queued,
  ``mem_resume`` -> after ``grow_after_s`` seconds at or below it, the target grows by as many
  workers as the free memory holds (at most half again at a time). Workers the governor stops
  are not counted as crashes.
  A unit only starts when available memory minus ``reserve_gb`` covers the
  estimated per-unit peak (learned from observed worker memory).
* crash fallback: a dead worker's unit is re-queued (``max_attempts`` per unit, then the
  unit is recorded as failed); the worker slot respawns after an exponential back-off.
  Too many crashes in ``crash_window_s`` lower the target by one.
* hang guard: no heartbeat for ``hb_timeout_s`` or a unit running longer than
  ``max(unit_timeout_min_s, unit_timeout_factor x median unit time)`` -> terminate + re-queue.
* recycling: a worker exits after ``max_units_per_worker`` units and is replaced by a fresh
  process (returns fragmented memory to the OS).
* ``db_max_concurrent`` caps simultaneous source queries (0 = no cap).
* ``low_priority`` runs workers below normal priority so the PC stays usable.
* ``order``: ``largest_first`` (by ``UnitRef.extra['size_hint']`` when the adapter
  provides it) shortens the tail; otherwise units keep their time order.
"""
from __future__ import annotations

import multiprocessing as mp
import os
import statistics
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from multiprocessing.connection import wait as mp_wait

from . import sysmem

SUP_DEFAULTS = {
    "mem_pause": 0.85, "mem_shrink": 0.90, "mem_kill": 0.95, "mem_resume": 0.75,
    "grow_after_s": 30, "shrink_cooldown_s": 15, "reserve_gb": 1.5,
    "max_units_per_worker": 20, "max_attempts": 3,
    "backoff_base_s": 2, "backoff_max_s": 60, "crash_window_s": 300, "crash_limit": 5,
    "hb_interval_s": 5, "hb_timeout_s": 120,
    "unit_timeout_factor": 4, "unit_timeout_min_s": 1800,
    "db_max_concurrent": 0, "low_priority": True, "order": "largest_first",
    "status_interval_s": 1.0, "governor_interval_s": 2.0,
}


def admission_idle(sup) -> bool:
    """True when a worker sits idle below the target (so the wait is about memory, not work)."""
    return any(x.state == "idle" for x in sup.slots) and len(sup._busy()) < sup.target


def sup_options(cfg: dict) -> dict:
    return {**SUP_DEFAULTS, **(cfg["work"].get("supervisor") or {})}


# ------------------------------------------------------------------ worker side
def worker_main(slot: int, conn, cfg: dict, base_dir: str, payload: dict, opts: dict, db_sem) -> None:
    from ..pipeline import stages

    if opts.get("low_priority"):
        sysmem.lower_priority()
    lock = threading.Lock()

    def send(msg):
        with lock:
            try:
                conn.send(msg)
            except (OSError, ValueError, BrokenPipeError):
                pass

    stages.DB_SEM = db_sem
    stages.UNIT_HOOK = lambda ph: send(("phase", ph, time.time()))
    stop = threading.Event()

    def beat():
        while not stop.wait(float(opts["hb_interval_s"])):
            send(("hb", time.time(), sysmem.rss(os.getpid())))

    threading.Thread(target=beat, daemon=True).start()
    send(("ready", os.getpid(), sysmem.rss(os.getpid())))
    crash_unit = os.environ.get("EGG_EVAL_FAULT_WORKER_CRASH")
    n = 0
    while True:
        try:
            msg = conn.recv()
        except (EOFError, OSError):
            break
        if msg is None:
            break
        unit, attempt = msg["unit"], msg["attempt"]
        send(("start", unit["unit_id"], time.time()))
        if crash_unit and unit["unit_id"] == crash_unit and attempt == 1:
            os._exit(9)  # test hook: abrupt worker death on the first attempt of this unit
        res = stages.process_unit(cfg, base_dir, unit, payload)
        n += 1
        last = bool(opts.get("max_units_per_worker") and n >= int(opts["max_units_per_worker"]))
        # the result says whether the worker retires now: told separately, a new tray could be
        # handed to it in between and be lost with it
        send(("done", res, sysmem.rss(os.getpid()), last))
        if last:
            break
    stop.set()


# -------------------------------------------------------------- supervisor side
@dataclass
class Slot:
    idx: int
    proc: mp.Process | None = None
    conn: object = None
    pid: int | None = None
    state: str = "empty"          # empty | starting | idle | busy | retiring | backoff
    unit: dict | None = None
    attempt: int = 0
    unit_started: float = 0.0
    phase: str = ""
    last_hb: float = 0.0
    rss: float | None = None
    peak: float = 0.0
    units_done: int = 0
    restarts: int = 0
    crash_streak: int = 0
    backoff_until: float = 0.0
    db_held: bool = False
    expected_exit: bool = False
    kill_reason: str | None = None
    last_exit: str | None = None


@dataclass
class Supervisor:
    cfg: dict
    base_dir: str
    payload: dict
    store: object
    status: dict
    units: list               # UnitRef list (pending)
    n_max: int
    est_unit_gb: float
    on_result: callable       # handle(result_dict)
    unit_seconds: callable    # -> list of completed unit durations
    opts: dict = field(default_factory=dict)

    def __post_init__(self):
        self.opts = sup_options(self.cfg)
        o = self.opts
        self.ctx = mp.get_context("spawn")
        self.n_max = max(1, min(int(self.n_max), os.cpu_count() or 1))
        self.db_limit = int(o["db_max_concurrent"] or 0)
        self.db_sem = self.ctx.BoundedSemaphore(self.db_limit) if self.db_limit > 0 else None
        units = list(self.units)
        if o["order"] == "largest_first" and any((u.extra or {}).get("size_hint") for u in units):
            units.sort(key=lambda u: -float((u.extra or {}).get("size_hint") or 0))
        self.queue: deque = deque(u.to_dict() for u in units)
        self.attempts: dict[str, int] = {}
        self.slots = [Slot(i) for i in range(self.n_max)]
        self.peaks: deque = deque(maxlen=30)
        self.events: deque = deque(maxlen=30)
        self.crashes: deque = deque()
        self.target = self._initial_target()
        self.last_change = time.time()
        self.admission = "ok"
        self.mem = None
        self._t_status = self._t_gov = 0.0
        self._last_shrink = 0.0
        self._calm_since = None
        self.grow_wait = None

    # ---------------------------------------------------------------- helpers
    def _est(self) -> float:
        if self.peaks:
            xs = sorted(self.peaks)
            return max(xs[int(0.9 * (len(xs) - 1))], 0.05)
        return max(self.est_unit_gb, 0.25)

    def _initial_target(self) -> int:
        m = sysmem.system()
        if not m:
            return self.n_max
        _, avail = m
        fit = int(max(avail - float(self.opts["reserve_gb"]), 0) // max(self._est(), 1e-6))
        return max(1, min(self.n_max, fit))

    def event(self, kind: str, msg: str, **kw) -> None:
        e = {"t": round(time.time(), 1), "kind": kind, "msg": msg}
        self.events.append(e)
        self.store.log("supervisor_" + kind, msg=msg, **kw)

    def _live(self) -> list[Slot]:
        return [s for s in self.slots if s.state in ("starting", "idle", "busy", "retiring")]

    def _busy(self) -> list[Slot]:
        return [s for s in self.slots if s.state == "busy"]

    # -------------------------------------------------------------- lifecycle
    def _spawn(self, s: Slot) -> None:
        parent, child = self.ctx.Pipe(duplex=True)
        p = self.ctx.Process(target=worker_main, args=(s.idx, child, self.cfg, self.base_dir, self.payload,
                                                       self.opts, self.db_sem), daemon=True,
                             name=f"egg-worker-{s.idx}")
        p.start()
        child.close()
        s.proc, s.conn, s.pid = p, parent, p.pid
        s.state, s.unit, s.phase, s.peak, s.rss = "starting", None, "", 0.0, None
        s.last_hb, s.expected_exit, s.kill_reason, s.db_held = time.time(), False, None, False

    def _kill(self, s: Slot, reason: str) -> None:
        s.kill_reason = reason
        try:
            s.proc.terminate()
        except Exception:  # noqa: BLE001
            pass

    def _retire(self, s: Slot) -> None:
        s.state, s.expected_exit = "retiring", True
        try:
            s.conn.send(None)
        except Exception:  # noqa: BLE001
            pass

    def _dispatch(self, s: Slot, unit: dict) -> None:
        uid = unit["unit_id"]
        self.attempts[uid] = self.attempts.get(uid, 0) + 1
        s.unit, s.attempt, s.unit_started, s.phase, s.peak = unit, self.attempts[uid], time.time(), "start", s.rss or 0.0
        s.state = "busy"
        try:
            s.conn.send({"unit": unit, "attempt": s.attempt})
        except Exception:  # noqa: BLE001 - treated as a crash on the next reap
            self._kill(s, "pipe")

    # ---------------------------------------------------------------- messages
    def _on_msg(self, s: Slot, msg) -> None:
        kind = msg[0]
        now = time.time()
        s.last_hb = now
        if kind == "ready":
            s.pid, s.rss = msg[1], msg[2]
            s.state = "idle" if s.state == "starting" else s.state
        elif kind == "hb":
            s.rss = msg[2]
            if s.rss and s.state == "busy":
                s.peak = max(s.peak, s.rss)
        elif kind == "phase":
            ph = msg[1]
            if ph == "db_acquired":
                s.db_held = True
            elif ph == "db_released":
                s.db_held = False
            else:
                s.phase = ph
        elif kind == "start":
            s.phase = "start"
        elif kind == "done":
            res, r = msg[1], msg[2]
            if r:
                s.peak = max(s.peak, r)
            if res.get("status") == "done" and s.peak:
                self.peaks.append(s.peak)
            s.units_done += 1
            s.crash_streak = 0
            s.unit, s.phase, s.db_held = None, "", False
            if len(msg) > 3 and msg[3]:          # retiring after this tray (recycling)
                s.expected_exit, s.state, s.last_exit = True, "retiring", "recycle"
            else:
                s.state = "idle" if s.state == "busy" else s.state
            self.on_result(res)
        elif kind == "recycle":
            s.expected_exit = True
            s.state = "retiring"
            s.last_exit = "recycle"

    # ----------------------------------------------------------------- reaping
    def _reap(self) -> None:
        now = time.time()
        for s in self.slots:
            if s.proc is None or s.proc.is_alive():
                continue
            code = s.proc.exitcode
            try:
                s.conn.close()
            except Exception:  # noqa: BLE001
                pass
            if s.db_held and self.db_sem is not None:
                try:
                    self.db_sem.release()
                except ValueError:
                    pass
            unit, reason = s.unit, s.kill_reason
            s.proc, s.conn, s.unit, s.db_held = None, None, None, False
            if s.expected_exit and unit is None and reason is None:
                s.state = "empty"
                s.last_exit = s.last_exit or "retired"
                continue
            if reason == "memory":
                # stopped on purpose by the memory governor: not a crash, so no growing back-off,
                # no 'frequent exits' shrink and no hold on growing back
                s.last_exit = "memory"
                s.state = "empty"   # the target was lowered with it; it is spawned again when memory allows
                self.event("worker_exit", f"W{s.idx} 메모리 정지 · 여유가 생기면 다시 투입", slot=s.idx,
                           unit=unit and unit["unit_id"], exitcode=code)
            else:
                # abnormal exit
                s.restarts += 1
                s.crash_streak += 1
                s.last_exit = reason or f"exit {code}"
                delay = min(float(self.opts["backoff_max_s"]), float(self.opts["backoff_base_s"]) * 2 ** (s.crash_streak - 1))
                s.state, s.backoff_until = "backoff", now + delay
                self.crashes.append(now)
                self.event("worker_exit", f"W{s.idx} 종료 ({s.last_exit}) · {delay:.0f}초 후 재시작",
                           slot=s.idx, unit=unit and unit["unit_id"], exitcode=code)
            if unit is not None:
                uid = unit["unit_id"]
                if reason == "memory":
                    self.attempts[uid] = max(0, self.attempts.get(uid, 1) - 1)  # memory kills don't count
                    self.queue.appendleft(unit)
                    self.event("unit_retry", f"{uid} 대기열 앞으로 (메모리 정지, 시도 횟수 미차감)", unit=uid)
                elif self.attempts.get(uid, 0) >= int(self.opts["max_attempts"]):
                    self.event("unit_failed", f"{uid} {self.attempts[uid]}회 시도 후 실패 처리", unit=uid)
                    self.on_result({"unit_id": uid, "status": "failed",
                                    "error": f"워커 비정상 종료 ({s.last_exit}) · {self.attempts[uid]}회 시도"})
                else:
                    self.queue.append(unit)
                    self.event("unit_retry", f"{uid} 대기열로 (시도 {self.attempts[uid]} 중단)", unit=uid)
            while self.crashes and now - self.crashes[0] > float(self.opts["crash_window_s"]):
                self.crashes.popleft()
            if len(self.crashes) >= int(self.opts["crash_limit"]) and self.target > 1:
                self.target -= 1
                self.last_change = now
                self.crashes.clear()
                self.event("crash_shrink", f"워커 종료가 잦음 · 목표 {self.target}")

    # ---------------------------------------------------------------- watchdog
    def _watchdog(self) -> None:
        now = time.time()
        times = self.unit_seconds()
        med = statistics.median(times[-50:]) if times else None
        limit = max(float(self.opts["unit_timeout_min_s"]),
                    float(self.opts["unit_timeout_factor"]) * med if med else 0.0)
        for s in self.slots:
            if s.proc is None or s.kill_reason:
                continue
            if s.state != "starting" and now - s.last_hb > float(self.opts["hb_timeout_s"]):
                self.event("hang_kill", f"W{s.idx} 응답 없음 {now - s.last_hb:.0f}초 · 강제 종료", slot=s.idx)
                self._kill(s, "no heartbeat")
            elif s.state == "busy" and now - s.unit_started > limit:
                self.event("hang_kill", f"W{s.idx} tray 처리 {limit:.0f}초 초과 · 강제 종료", slot=s.idx)
                self._kill(s, "timeout")
            elif s.state == "starting" and now - s.last_hb > float(self.opts["hb_timeout_s"]):
                self._kill(s, "start timeout")

    # ---------------------------------------------------------------- governor
    def _govern(self) -> None:
        now = time.time()
        o = self.opts
        self.mem = sysmem.system()
        if not self.mem:
            self.admission = "ok"
            return
        total, avail = self.mem
        used = 1 - avail / total if total else 0
        busy = self._busy()
        if used >= o["mem_kill"] and len(busy) > 1:
            victim = max(busy, key=lambda s: s.rss or 0)
            self.event("mem_kill", f"메모리 {used:.0%} · W{victim.idx} ({victim.unit['unit_id']}) 정지 후 재대기",
                       slot=victim.idx)
            self._kill(victim, "memory")
            self.target = max(1, len(busy) - 1)
            self.last_change = self._last_shrink = now
            self.admission = "mem_kill"
        elif used >= o["mem_shrink"]:
            if now - self._last_shrink >= o["shrink_cooldown_s"] and self.target > 1:
                self.target = max(1, min(self.target, max(len(busy), 1)) - 1)
                self.last_change = self._last_shrink = now
                self.event("mem_shrink", f"메모리 {used:.0%} · 목표 {self.target}")
            self.admission = "mem_shrink"
        elif used >= o["mem_pause"]:
            self.admission = "mem_pause"
        else:
            self.admission = "ok"
        self.grow_wait = None
        want_more = self.target < self.n_max and len(self.queue) > 0
        fit = int(max(avail - float(o["reserve_gb"]), 0) // max(self._est(), 1e-6))
        if used <= o["mem_resume"]:
            self._calm_since = self._calm_since or now
            recent_crash = self.crashes and now - self.crashes[-1] < o["grow_after_s"]
            wait = max(o["grow_after_s"] - (now - self._calm_since), o["grow_after_s"] - (now - self.last_change), 0)
            if want_more and recent_crash:
                self.grow_wait = f"최근 워커 비정상 종료 · {o['grow_after_s'] - (now - self.crashes[-1]):.0f}초 뒤 증설 검토"
            elif want_more and wait > 0:
                self.grow_wait = f"메모리 안정 확인 중 · {wait:.0f}초 뒤 증설"
            elif want_more and fit < 1:
                self.grow_wait = (f"여유 {avail:.1f} GB < tray당 예상 {self._est():.1f} GB + 예약 {float(o['reserve_gb']):.1f} GB")
            elif want_more:
                # as many as the free memory holds, at most half again of the current target
                step = max(1, min(fit, self.n_max - self.target, max(2, -(-self.target // 2)), len(self.queue)))
                self.target += step
                self.last_change = now
                self.event("mem_grow", f"메모리 {used:.0%} · 여유 {avail:.1f} GB · 목표 +{step} → {self.target}")
        else:
            self._calm_since = None
            if want_more and used < o["mem_pause"]:
                self.grow_wait = f"증설 대기 · 메모리 {used:.0%} ({o['mem_resume']:.0%} 이하에서 증설)"
            elif want_more:
                self.grow_wait = f"메모리 {used:.0%} · 새 tray 투입 보류"
        if not self.grow_wait and self.queue and admission_idle(self) and not self._can_admit():
            self.grow_wait = f"새 tray 투입 대기 · 여유 {avail:.1f} GB < tray당 예상 {self._est():.1f} GB + 예약 {float(o['reserve_gb']):.1f} GB"

    def _can_admit(self) -> bool:
        if self.admission != "ok":
            return False
        if not self.mem:
            return True
        return self.mem[1] - float(self.opts["reserve_gb"]) >= self._est()

    # ------------------------------------------------------------------ status
    def snapshot(self) -> dict:
        now = time.time()
        total, avail = self.mem or (None, None)
        return {
            "workers": self.target,
            "workers_live": [{
                "slot": s.idx, "pid": s.pid if s.proc else None, "state": s.state,
                "unit": s.unit["unit_id"] if s.unit else None, "attempt": s.attempt if s.unit else None,
                "phase": s.phase if s.unit else "", "elapsed": round(now - s.unit_started, 1) if s.unit else None,
                "rss_gb": round(s.rss, 3) if s.rss else None, "peak_gb": round(s.peak, 3) if s.peak else None,
                "units_done": s.units_done, "restarts": s.restarts, "last_exit": s.last_exit,
                "backoff_s": round(max(0.0, s.backoff_until - now), 1) if s.state == "backoff" else None,
            } for s in self.slots],
            "governor": {
                "target": self.target, "max": self.n_max, "cpu": os.cpu_count(), "busy": len(self._busy()),
                "mem_total_gb": round(total, 2) if total else None, "mem_avail_gb": round(avail, 2) if avail else None,
                "mem_used": round(1 - avail / total, 3) if total else None, "est_unit_gb": round(self._est(), 3),
                "admission": self.admission, "queue": len(self.queue), "grow_wait": self.grow_wait,
                "db_limit": self.db_limit or None, "db_in_use": sum(1 for s in self.slots if s.db_held),
                "thresholds": {k: self.opts[k] for k in ("mem_pause", "mem_shrink", "mem_kill", "mem_resume")},
                "events": list(self.events)[-12:],
            },
        }

    def _write_status(self, force=False) -> None:
        now = time.time()
        if not force and now - self._t_status < float(self.opts["status_interval_s"]):
            return
        self._t_status = now
        self.status.update(self.snapshot())
        self.status["current"] = [s.unit["unit_id"] for s in self.slots if s.unit]
        self.store.write_status(self.status)

    # -------------------------------------------------------------------- loop
    def run(self) -> None:
        self.event("start", f"워커 목표 {self.target} / 최대 {self.n_max} · tray당 예상 {self._est():.2f} GB")
        try:
            while True:
                now = time.time()
                control = self.store.get_control()
                if control == "stop":
                    if self.queue:
                        self.queue.clear()
                    self.status["state"] = "stopping"
                elif control == "pause":
                    self.status["state"] = "paused"
                else:
                    self.status["state"] = "running"
                if now - self._t_gov >= float(self.opts["governor_interval_s"]):
                    self._t_gov = now
                    self._govern()
                    self._watchdog()
                self._reap()
                if not self.queue and not self._busy():
                    break
                # size the pool: retire idle extras, (re)spawn up to target while there is work
                live = self._live()
                extra = len(live) - self.target
                for s in [x for x in live if x.state == "idle"][:max(extra, 0)]:
                    self._retire(s)
                want = min(self.target, len(self.queue) + len(self._busy()))
                live = self._live()
                for s in self.slots:
                    if len(live) >= want:
                        break
                    if s.state == "empty" or (s.state == "backoff" and now >= s.backoff_until):
                        self._spawn(s)
                        live.append(s)
                # hand out units
                if control == "run":
                    for s in self.slots:
                        if not self.queue or len(self._busy()) >= self.target or not self._can_admit():
                            break
                        if s.state == "idle":
                            self._dispatch(s, self.queue.popleft())
                # wait for messages
                conns = {s.conn: s for s in self.slots if s.conn is not None}
                if conns:
                    for c in mp_wait(list(conns), timeout=0.25):
                        s = conns[c]
                        try:
                            while c.poll():
                                self._on_msg(s, c.recv())
                        except (EOFError, OSError):
                            pass
                else:
                    time.sleep(0.25)
                self._write_status()
        finally:
            for s in self.slots:
                if s.proc is not None and s.proc.is_alive():
                    self._retire(s)
            t0 = time.time()
            for s in self.slots:
                if s.proc is not None:
                    s.proc.join(timeout=max(0.1, 10 - (time.time() - t0)))
                    if s.proc.is_alive():
                        s.proc.terminate()
                    s.state = "empty"
            self._write_status(force=True)
