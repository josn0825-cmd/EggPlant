"""Live S2 throughput and ETA from tray completions only (no extra probing, no extra queries).

Every committed tray already reports its query (load) time and total time. From the
completion timestamps we keep:

* a recent rate: trays/minute over the last ``recent_s`` seconds (5 minutes), so a change in
  worker count shows within minutes; when fewer than 3 trays finished in that time (very
  slow trays), the span of the last ``window`` completions is used instead; and the overall rate;
* smoothed per-tray times (exponential average): query, compute, total;
* a history sample at most every ``sample_s`` seconds (time, done, rate, busy workers),
  thinned to ``max_points`` so a long run stays small;
* the ETA for the remaining trays plus a rough estimate of the post-S2 steps (the replay
  sample re-query dominates).
"""
from __future__ import annotations

import time
from collections import deque


class Progress:
    def __init__(self, total: int, done: int, workers: int, replay_trays: int = 0,
                 window: int = 40, sample_s: float = 30.0, max_points: int = 240, alpha: float = 0.15,
                 recent_s: float = 300.0):
        self.total, self.done0 = int(total), int(done)
        self.done = int(done)
        self.started = time.time()
        self.workers = max(1, int(workers))
        self.replay_trays = int(replay_trays)
        self.window, self.recent_s = int(window), float(recent_s)
        self.recent: deque = deque(maxlen=max(int(window), 2000))
        self.sample_s, self.max_points, self.alpha = sample_s, max_points, alpha
        self.hist: list[list[float]] = [[round(self.started, 1), self.done, 0.0, 0]]
        self.ema = {"load": None, "compute": None, "unit": None}

    def _ema(self, k: str, v: float | None) -> None:
        if v is None:
            return
        self.ema[k] = v if self.ema[k] is None else (1 - self.alpha) * self.ema[k] + self.alpha * v

    def add(self, seconds: float | None, load_seconds: float | None, now: float | None = None) -> None:
        now = now or time.time()
        self.done += 1
        self.recent.append(now)
        self._ema("unit", seconds)
        self._ema("load", load_seconds)
        if seconds is not None and load_seconds is not None:
            self._ema("compute", max(seconds - load_seconds, 0.0))

    def rate(self, now: float | None = None) -> tuple[float | None, float | None]:
        """(recent, overall) trays per second."""
        now = now or time.time()
        n_new = self.done - self.done0
        overall = n_new / (now - self.started) if n_new and now > self.started else None
        recent = None
        cutoff = now - self.recent_s
        n_in = sum(1 for t in self.recent if t > cutoff)
        if n_in >= 3:
            # completions per second over the last recent_s (or since the run started, if later)
            span = now - max(cutoff, self.started)
            if span > 0:
                recent = n_in / span
        elif len(self.recent) >= 3:
            last = list(self.recent)[-self.window:]
            span = last[-1] - last[0]
            if span > 0:
                recent = (len(last) - 1) / span
        return recent, overall

    def snapshot(self, busy: int | None = None, state: str = "running", now: float | None = None) -> dict:
        now = now or time.time()
        recent, overall = self.rate(now)
        r = recent or overall
        busy = int(busy) if busy is not None else self.workers
        if r is None and self.ema["unit"]:
            r = max(busy, 1) / self.ema["unit"]          # before three trays: per-tray time x workers
        remaining = max(self.total - self.done, 0)
        eta = remaining / r if r and remaining else (0.0 if not remaining else None)
        post = None
        if self.replay_trays and self.ema["load"]:
            post = self.replay_trays * self.ema["load"] / max(busy, 1) + 30.0
        if not self.hist or now - self.hist[-1][0] >= self.sample_s:
            self.hist.append([round(now, 1), self.done, round((recent or 0) * 60, 3), busy])
            if len(self.hist) > self.max_points:   # keep the first point, thin the rest evenly
                self.hist = [self.hist[0]] + self.hist[1::2]
        return {
            "total": self.total, "done": self.done, "done_at_start": self.done0, "started": self.started,
            "rate_recent_per_min": recent * 60 if recent else None,
            "rate_overall_per_min": overall * 60 if overall else None,
            "per_tray_load_s": self.ema["load"], "per_tray_compute_s": self.ema["compute"],
            "per_tray_s": self.ema["unit"], "busy": busy, "eta_seconds": eta,
            "finish_at": now + eta if eta is not None else None, "post_eta_seconds": post,
            "state": state, "updated": now, "history": self.hist,
        }
