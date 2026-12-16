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
from dataclasses import dataclass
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
    for src, dst in (("position_x", "px"), ("position_y", "py")):   # element position on the egg, when the adapter gives it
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


@dataclass
class Move:
    """One moved limit: ``bound`` is 'lower' (fail when value < t) or 'upper' (fail when value > t)."""

    check: str
    bound: str
    ts: np.ndarray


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
    def values(self, code: str) -> np.ndarray:
        if code not in self._vals:
            col = f"v:{code}"
            parts = [pd.read_parquet(self.dir / f"{_safe(u)}.parquet", columns=[col])[col].to_numpy(np.float32)
                     for u in self.units]
            self._vals[code] = np.concatenate(parts)
        return self._vals[code]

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

    def _rest(self, excl: list[int]) -> np.ndarray:
        """First failure position among unchanged gates."""
        out = np.full(self.n, NONE, dtype=np.int16)
        todo = np.ones(self.n, dtype=bool)
        for k in range(K_FAIL):
            col = self.ff[:, k]
            take = todo & ~np.isin(col, excl)
            out[take] = col[take]
            todo &= ~take
        return out

    @staticmethod
    def fail_index(v: np.ndarray, bound: str, ts: np.ndarray) -> np.ndarray:
        """Per element: k such that the element fails exactly at grid indices ``j < k`` (upper) or
        ``j >= k`` (lower). NaN never fails (k = 0 for upper, k = len for lower)."""
        nan = np.isnan(v)
        if bound == "upper":
            k = np.searchsorted(ts, np.where(nan, -np.inf, v), side="left")
        else:
            k = np.searchsorted(ts, np.where(nan, np.inf, v), side="right")
        return k.astype(np.int32)

    @staticmethod
    def fails_at(bound: str, k: int, ts_len: int) -> np.ndarray:
        j = np.arange(ts_len)
        return j < k if bound == "upper" else j >= k

    # -------------------------------------------------------------- cascade grid
    def grid(self, moves: list[Move], mask: np.ndarray | None = None) -> dict:
        """Grade counts on the grid of 1 or 2 moved limits.

        Returns ``counts`` (G1, G2, n_grades), ``good_loss`` (G1, G2) = elements good now and not
        good at the point, ``released_uncertain`` (G1, G2) = elements that stop failing a moved
        check although they were not measured after it (their later result is unknown, counted
        as pass), and the element/egg totals."""
        if not 1 <= len(moves) <= 2:
            raise ValueError("1 or 2 moved checks")
        R = len(self.grades)
        sel = np.arange(self.n) if mask is None else np.flatnonzero(mask)
        pos = [self.pos[m.check] for m in moves]
        rest = self._rest(pos)[sel]
        fixed = self.fixed[sel]
        rest_g = np.where(fixed, self.label[sel], self._pos_grade[rest])
        is_good0 = (self.base[sel] == self.good_i).astype(np.int64)
        stopped = self.stopped[sel].astype(np.int64)
        G = [len(m.ts) for m in moves] + ([1] if len(moves) == 1 else [])
        kk, aff = [], []
        for m, p in zip(moves, pos):
            v = self.values(m.check)[sel]
            a = ~fixed & (p < rest) & ~np.isnan(v)
            ts = np.asarray(m.ts, dtype=np.float64)
            k = self.fail_index(v, m.bound, ts)
            other = self.other_fail(m.check, m.bound, v)   # the unmoved side of a range check
            k = np.where(other, len(ts) if m.bound == "upper" else 0, k)
            kk.append(np.where(a, k + 1, 0))          # 0 = never fails at any grid point
            aff.append(a)
        if len(moves) == 1:
            kk.append(np.zeros(len(sel), dtype=np.int64))
        K1, K2 = G[0] + 2, G[1] + 2
        # was the element failing a moved check at the current limit? (only those can be "released")
        key = ((kk[0] * K2 + kk[1]) * R + rest_g) * 4 + is_good0 * 2 + stopped
        w = np.bincount(key, minlength=K1 * K2 * R * 4)
        nz = np.flatnonzero(w)
        counts = np.zeros((G[0], G[1], R))
        loss = np.zeros((G[0], G[1]))
        unc = np.zeros((G[0], G[1]))
        g_mv = [int(self._pos_grade[p]) for p in pos]
        first1 = len(pos) == 1 or pos[0] < pos[1]
        f_cache: dict = {}

        def F(dim, code):
            if (dim, code) not in f_cache:
                n = G[dim]
                if code == 0 or (dim == 1 and len(moves) == 1):
                    f_cache[(dim, code)] = np.zeros(n, dtype=bool)
                else:
                    f_cache[(dim, code)] = self.fails_at(moves[dim].bound, code - 1, n)
            return f_cache[(dim, code)]

        for key_v in nz:
            wt = float(w[key_v])
            st = key_v & 1
            gd = (key_v >> 1) & 1
            rest_r = (key_v >> 2) % R
            k12 = (key_v >> 2) // R
            k1, k2 = divmod(int(k12), K2)
            f1, f2 = F(0, k1)[:, None], F(1, k2)[None, :]
            to1 = f1 & (~f2 | first1)
            to2 = f2 & (~f1 | (not first1))
            none = ~f1 & ~f2
            if k1 == 0 and k2 == 0:
                counts[:, :, rest_r] += wt
            else:
                if len(moves) and to1.any():
                    counts[:, :, g_mv[0]] += wt * to1
                if len(moves) == 2 and to2.any():
                    counts[:, :, g_mv[1]] += wt * to2
                counts[:, :, rest_r] += wt * none
            if gd:
                loss += wt * (~none if rest_r == self.good_i else 1.0)
            if st and rest_r == self.good_i:
                # was failing and not measured afterwards; where it passes every moved check it is
                # counted good although its later checks are unknown
                unc += wt * none
        return {"counts": counts, "good_loss": loss, "released_uncertain": unc, "n": len(sel),
                "eggs": self.n_eggs(mask), "grades": self.grades}

    def other_fail(self, code: str, bound: str, v: np.ndarray) -> np.ndarray:
        """Fails the side of the check that is not being moved (range checks only)."""
        c = self.gate(code)
        with np.errstate(invalid="ignore"):
            if bound == "upper" and c.direction in ("range", "above") and c.lower is not None:
                return v < c.lower
            if bound == "lower" and c.direction in ("range", "below") and c.upper is not None:
                return v > c.upper
        return np.zeros(len(v), dtype=bool)

    def fails(self, code: str, bound: str, t: float, mask: np.ndarray | None = None) -> np.ndarray:
        """Fails the check when the moved side sits at ``t`` (the other side unchanged)."""
        v = self.values(code) if mask is None else self.values(code)[mask]
        with np.errstate(invalid="ignore"):
            f = (v > t) if bound == "upper" else (v < t)
        return f | self.other_fail(code, bound, v)


def _safe(u: str) -> str:
    return "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in str(u))


def tidy_grid(sid: str, moves: list[Move], res: dict, keep_grades: set[str] | None = None) -> pd.DataFrame:
    """Long ``tradeoff`` rows (schema: scenario_id, check_1, t1, check_2, t2, grade_code, metric, value)."""
    counts, n, eggs = res["counts"], max(res["n"], 1), max(res["eggs"], 1)
    G1, G2, R = counts.shape
    t1 = np.asarray(moves[0].ts, dtype=float)
    t2 = np.asarray(moves[1].ts, dtype=float) if len(moves) > 1 else np.array([np.nan])
    T1, T2 = np.meshgrid(t1, t2, indexing="ij")
    frames = []
    for r, g in enumerate(res["grades"]):
        c = counts[:, :, r]
        if not c.any() or (keep_grades is not None and g not in keep_grades):
            continue
        for metric, val in (("ratio", c / n), ("count", c / eggs)):
            frames.append(pd.DataFrame({"t1": T1.ravel(), "t2": T2.ravel(), "grade_code": g, "metric": metric,
                                        "value": val.ravel()}))
    frames.append(pd.DataFrame({"t1": T1.ravel(), "t2": T2.ravel(), "grade_code": "good_loss", "metric": "ratio",
                                "value": (res["good_loss"] / n).ravel()}))
    df = pd.concat(frames, ignore_index=True)
    df.insert(0, "scenario_id", sid)
    df.insert(1, "check_1", moves[0].check)
    df.insert(3, "check_2", moves[1].check if len(moves) > 1 else None)
    return df[["scenario_id", "check_1", "t1", "check_2", "t2", "grade_code", "metric", "value"]]
