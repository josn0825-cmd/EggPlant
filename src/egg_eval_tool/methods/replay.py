"""Replay cache and cascade re-grading (spec 5.15).

A grade is decided by the *first* failing gate check in check order, so moving one
limit changes the amount of every grade (loosening sends elements downstream,
tightening takes them away from later grades). Histograms cannot express that, so S7
keeps a small replay cache for a time-stratified sample of trays:

* for every element: egg, provided label, the positions of its first four failing gate
  checks under the current limits (``ff1..ff4``), whether its replayed grade disagrees
  with the provided label (``fixed``: kept at the label whatever the limits), and
  whether it stopped being measured after its first failure (``stopped``);
* raw values (float32) only for the candidate checks whose limits may move.

With the four failure positions the grade under new limits for up to three moved
checks is exact: the first failure among the unchanged checks is the first of
``ff1..ff4`` that is not one of the moved checks, and the moved checks are re-tested
on their raw values. Elements not measured on a moved check never fail it.
"""
from __future__ import annotations

import hashlib
import json
import threading
from pathlib import Path

import numpy as np
import pandas as pd

from ..adapters.base import CheckMeta

NONE = np.int16(32767)
K_FAIL = 4
BASE_COLS = ["egg", "label", "fixed", "stopped", "ff1", "ff2", "ff3", "ff4"]


def ordered_gates(checks: list[CheckMeta]) -> list[CheckMeta]:
    """Gate checks in judgement order (same order as ``first_fail_index``)."""
    return sorted([c for c in checks if c.is_gate], key=lambda c: c.check_order)


def fail_positions(frame: pd.DataFrame, gates: list[CheckMeta], k: int = K_FAIL) -> tuple[np.ndarray, np.ndarray]:
    """(n, k) int16 positions of the first ``k`` failing gates (NONE = no more), and a flag for
    elements that were not measured on some gate after their first failure (early stop)."""
    n = len(frame)
    ff = np.full((n, k), NONE, dtype=np.int16)
    cnt = np.zeros(n, dtype=np.int8)
    first = np.full(n, NONE, dtype=np.int16)
    stopped = np.zeros(n, dtype=bool)
    for p, c in enumerate(gates):
        if c.check_code not in frame.columns:
            continue
        v = frame[c.check_code].to_numpy(np.float64, na_value=np.nan)
        stopped |= np.isnan(v) & (first < p)
        fail = ~c.passes(v)
        rows = np.flatnonzero(fail & (cnt < k))
        if len(rows):
            ff[rows, cnt[rows]] = p
            first[rows] = np.minimum(first[rows], p)
            cnt[rows] += 1
    return ff, stopped


def replay_unit_frame(frame: pd.DataFrame, gates: list[CheckMeta], candidates: list[str], good: str,
                      label_mode: str) -> pd.DataFrame:
    """Cache rows of one tray (no element keys besides an egg code local to the tray)."""
    ff, stopped = fail_positions(frame, gates)
    grades = np.array([c.grade_code for c in gates] + [good], dtype=object)
    replayed = grades[np.where(ff[:, 0] == NONE, len(gates), ff[:, 0])]
    label = replayed if label_mode == "first_fail" else frame["grade_code"].astype(str).to_numpy()
    egg = pd.factorize(frame["egg_id"].astype(str))[0].astype(np.int32)
    out = pd.DataFrame({"key": element_keys(frame), "egg": egg, "label": pd.Categorical(label), "fixed": label != replayed,
                        "stopped": stopped})
    cols = {f"ff{i + 1}": ff[:, i] for i in range(K_FAIL)}
    for src, dst in (("position_x", "px"), ("position_y", "py"), ("grid_x", "gx"), ("grid_y", "gy")):   # element position on the egg, when the adapter gives it
        if src in frame.columns:
            cols[dst] = pd.to_numeric(frame[src], errors="coerce").to_numpy(np.float32)
    for c in candidates:
        cols[f"v:{c}"] = (frame[c].to_numpy(np.float32, na_value=np.nan) if c in frame.columns
                          else np.full(len(frame), np.nan, dtype=np.float32))
    return pd.concat([out, pd.DataFrame(cols, index=out.index)], axis=1)


def element_keys(frame: pd.DataFrame) -> np.ndarray:
    """Stable 64-bit key per element (used to add columns to cached trays later)."""
    return pd.util.hash_pandas_object(frame[["egg_id", "element_id"]].astype(str), index=False).to_numpy(np.uint64).view(np.int64)


def cache_signature(gates: list[CheckMeta], candidates: list[str], units: list[str], good: str,
                    label_mode: str) -> str:
    blob = json.dumps({"g": [(c.check_code, c.lower, c.upper, c.direction, c.grade_code) for c in gates],
                       "c": candidates, "u": units, "good": good, "lm": label_mode}, sort_keys=True, default=str)
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


class ReplayCache:
    """In-memory view of the cache directory written by ``pipeline.replay.build_replay``."""

    def __init__(self, directory: Path):
        self.dir = Path(directory)
        self.manifest = json.loads((self.dir / "_manifest.json").read_text(encoding="utf-8"))
        m = self.manifest
        self.gates = [CheckMeta(**g) for g in m["gates"]]
        self.pos = {c.check_code: i for i, c in enumerate(self.gates)}
        self.candidates = list(m["candidates"])
        self.good = m["good_grade"]
        self.units = [u for u in m["units"] if (self.dir / f"{_safe(u)}.parquet").exists()]
        frames = []
        for i, u in enumerate(self.units):
            f = pd.read_parquet(self.dir / f"{_safe(u)}.parquet", columns=BASE_COLS)
            f["label"] = f["label"].astype(str)
            f["tray"] = np.int32(i)
            frames.append(f)
        if not frames:
            raise FileNotFoundError("replay cache is empty")
        base = pd.concat(frames, ignore_index=True)
        self.n = len(base)
        self.tray = base["tray"].to_numpy(np.int32)
        offs = np.concatenate([[0], np.cumsum([f["egg"].max() + 1 for f in frames])[:-1]])
        self.egg = base["egg"].to_numpy(np.int64) + offs[self.tray]
        self.eggs_per_tray = np.array([int(f["egg"].max()) + 1 for f in frames])
        gate_grades = [c.grade_code for c in self.gates]
        self.grades = sorted(set(gate_grades) | set(base["label"].unique()) | {self.good})
        gi = {g: i for i, g in enumerate(self.grades)}
        self.good_i = gi[self.good]
        self.label = base["label"].map(gi).to_numpy(np.int32)
        self.fixed = base["fixed"].to_numpy(bool)
        self.stopped = base["stopped"].to_numpy(bool)
        self.ff = base[[f"ff{i + 1}" for i in range(K_FAIL)]].to_numpy(np.int16)
        # grade index of a gate position; NONE (no failure) -> good grade
        self._pos_grade = np.full(int(NONE) + 1, self.good_i, dtype=np.int32)
        self._pos_grade[: len(self.gates)] = [gi[g] for g in gate_grades]
        self.base = np.where(self.fixed, self.label, self._pos_grade[self.ff[:, 0]])
        self._vals: dict[str, np.ndarray] = {}

    # -------------------------------------------------------------- basics
    VALS_KEEP = 12      # item columns kept in memory (one is 4 bytes per sample element)

    def values(self, code: str) -> np.ndarray:
        """One item's values for every sample element. The last few items stay in memory; the
        bookkeeping is locked so that two threads may read at once (the file reads are not)."""
        lock = self.__dict__.setdefault("_vlock", threading.Lock())
        with lock:
            if code in self._vals:
                self._vals[code] = self._vals.pop(code)          # most recently used last
                return self._vals[code]
        col = f"v:{code}"

        def one(u):
            return pd.read_parquet(self.dir / f"{_safe(u)}.parquet", columns=[col])[col].to_numpy(np.float32)

        if len(self.units) > 4:               # the reads release the interpreter: a few at a time is quicker
            from concurrent.futures import ThreadPoolExecutor

            with ThreadPoolExecutor(max_workers=4) as ex:
                parts = list(ex.map(one, self.units))
        else:
            parts = [one(u) for u in self.units]
        v = np.concatenate(parts)
        with lock:
            self._vals[code] = v
            while len(self._vals) > self.VALS_KEEP:
                self._vals.pop(next(iter(self._vals)))
        return v

    def mask_for(self, trays: list[int] | None) -> np.ndarray | None:
        return None if trays is None else np.isin(self.tray, np.asarray(trays, dtype=np.int32))

    def n_eggs(self, mask: np.ndarray | None = None) -> int:
        if mask is None:
            return int(self.eggs_per_tray.sum())
        return int(self.eggs_per_tray[np.unique(self.tray[mask])].sum())

    def base_counts(self, mask: np.ndarray | None = None) -> np.ndarray:
        b = self.base if mask is None else self.base[mask]
        return np.bincount(b, minlength=len(self.grades)).astype(np.float64)

    def fidelity(self) -> float:
        return float(1 - self.fixed.mean()) if self.n else float("nan")

    def gate(self, code: str) -> CheckMeta:
        return self.gates[self.pos[code]]

def _safe(u: str) -> str:
    return "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in str(u))

