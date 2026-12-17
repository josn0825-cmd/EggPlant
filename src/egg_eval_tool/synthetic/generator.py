"""Synthetic egg-farm dataset generator (spec 12.1). Not real data.

Produces::

    <out>/check_catalog.csv      normalised catalog (file mode)
    <out>/units.csv              tray_id, unit_time
    <out>/trays/<tray_id>.parquet  wide frame per tray
    <out>/truth.json             planted signals for tests

Planted signals
  * ``g0010``: elements carrying a hidden weakness fail g0010's gate check more
    often AND show a lower value on the non-gate reference check ``check_0007``
    (expected CASE3).
  * two-sided pair: ``check_0012`` is high for ``g0020`` and low for ``g0030``.
  * egg-level clustering (random egg effect) and slow tray drift.
  * early_stop stage: after the first failure in that stage the element is not
    measured further (nulls).
  * a rare grade with very few elements.
  * a cascade pair: some elements fail an upstream gate and a later gate of another grade
    (measured after the failure), so loosening the upstream limit moves them downstream.
  * with ``map_signals`` (off by default, so the signals above stay as they are): round map
    coordinates and five checks for the signal screening. Some eggs carry a round weak zone;
    the "regional" grade fails inside it, the "isolated" grade fails at single random elements.
      ramp    rises smoothly towards the zone                      -> a wanted signal
      halo    jumps to a far plateau inside, with a transition band -> wanted (abrupt, but continuous around)
      sharp   the same plateau with a sharp edge                    -> screened (step)
      binary  0 everywhere, 1 on isolated-grade elements            -> screened (discrete)
      spike   +3 sd on isolated-grade elements only                 -> wanted (random positions, values joined to the body)
      jump    +14 sd on isolated-grade elements only                -> screened (tail: cut off from the distribution)
"""
from __future__ import annotations

import os

import json
from dataclasses import dataclass, asdict
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from ..adapters.base import CheckMeta
from ..adapters.file_criteria import write_catalog


@dataclass
class SynthSpec:
    n_trays: int = 24
    eggs_per_tray: int = 5
    elements_per_egg: int = 400
    n_checks: int = 120
    early_stop_fraction: float = 0.6      # first part of checks belongs to the early_stop stage
    gate_fraction: float = 0.4
    n_grades: int = 18                    # non-good grades
    target_fail_per_gate: float = 0.006
    egg_icc: float = 0.08
    missing_rate: float = 0.003
    start_date: str = "2025-01-06"
    days_between_trays: int = 3
    seed: int = 7
    map_signals: bool = False             # map coordinates + checks for the signal screening
    siblings: int = 0                     # per planted signal item: near-copies named <item>_v1.. (one name family)

    @classmethod
    def profile(cls, name: str) -> "SynthSpec":
        if name == "tiny":
            return cls(n_trays=6, eggs_per_tray=3, elements_per_egg=150, n_checks=40, n_grades=8)
        if name == "small":
            return cls()
        if name == "large":
            return cls(n_trays=12, eggs_per_tray=10, elements_per_egg=2000, n_checks=600, n_grades=60)
        raise ValueError(f"unknown profile {name!r} (tiny|small|large)")


GOOD = "g0001"
SIGNAL_GRADE = "g0010"


def _code(i: int) -> str:
    if os.environ.get("EGG_SYNTH_LONG_NAMES"):      # layout checks: names of about 50 characters, some alike each other
        kinds = ("ratio_low_side_edge_mean", "ratio_low_side_edge_peak", "gain_curve_fit_residual_p95", "offset_drift_window_median")
        return f"item_block_{'abcd'[i % 4]}_{kinds[(i // 4) % 4]}_stage_{i % 7:02d}_{i:04d}"
    return f"check_{i:04d}"


SIGNAL_CHECK = _code(7)
TWO_SIDED_CHECK = _code(12)
TWO_SIDED_HIGH = "g0020"
TWO_SIDED_LOW = "g0030"


def _grade(i: int) -> str:
    return f"g{i:04d}"


def build_catalog(spec: SynthSpec, rng: np.random.Generator) -> tuple[list[CheckMeta], dict]:
    n = spec.n_checks
    n_early = int(round(n * spec.early_stop_fraction))
    grades = [_grade(i) for i in range(2, 2 + spec.n_grades)]
    for must in (SIGNAL_GRADE, TWO_SIDED_HIGH, TWO_SIDED_LOW):
        if must not in grades:
            grades.append(must)
    rare_grade = grades[-1] if grades[-1] not in (SIGNAL_GRADE, TWO_SIDED_HIGH, TWO_SIDED_LOW) else grades[0]

    reserved_nongate = {SIGNAL_CHECK, TWO_SIDED_CHECK}
    composite_code = _code(n)  # last check is a derived judgement value
    candidates = [i for i in range(1, n) if _code(i) not in reserved_nongate]
    n_gate = max(len(grades) + 2, int(n * spec.gate_fraction))
    gate_idx = sorted(rng.choice(candidates, size=min(n_gate, len(candidates)), replace=False).tolist())

    # every grade gets at least one gate check; the rest are spread (1:N)
    shuffled = list(gate_idx)
    rng.shuffle(shuffled)
    others = [g for g in grades if g != rare_grade]
    assign = {shuffled[0]: rare_grade}            # the rare grade keeps exactly one gate check
    for g, i in zip(others, shuffled[1:]):
        assign[i] = g
    for i in shuffled[1 + len(others):]:
        assign[i] = others[int(rng.integers(0, len(others)))]

    checks: list[CheckMeta] = []
    dist = {}
    for i in range(1, n + 1):
        code = _code(i)
        stage = "stage_a" if i <= n_early else "stage_b"
        kind = ["normal", "normal", "normal", "lognormal", "bimodal", "zero_inflated"][i % 6]
        if code in reserved_nongate:
            kind = "normal"
        mu, sd = 10.0 + (i % 7), 1.0 + 0.1 * (i % 5)
        dist[code] = {"kind": kind, "mu": mu, "sd": sd}
        if code == composite_code:
            checks.append(CheckMeta(code, i, stage, "below", False, True, "derived", None, None, 1e9, "count"))
            continue
        if i in assign:
            z = 2.5 + rng.uniform(0, 0.4)  # pass limit in sd units -> ~0.5% tail per gate
            direction = ["above", "below", "range"][i % 3]
            if kind != "normal":
                direction = "below"
            lower = mu - z * sd if direction in ("above", "range") else None
            upper = mu + z * sd if direction in ("below", "range") else None
            if kind == "lognormal":
                upper = float(np.exp(np.log(mu) + z * 0.25))
            if kind == "zero_inflated":
                upper = mu + z * sd
            if kind == "bimodal":
                upper = mu + 1.5 * sd + z * sd * 0.6
            checks.append(CheckMeta(code, i, stage, direction, True, False, f"cat{i % 4}", assign[i],
                                    None if lower is None else float(lower),
                                    None if upper is None else float(upper), "u"))
        else:
            checks.append(CheckMeta(code, i, stage, "range", False, False, f"cat{i % 4}", None,
                                    float(mu - 6 * sd), float(mu + 6 * sd), "u"))
    def gate_after(grade: str, ref_code: str, used: set[str]) -> str:
        """A gate check of ``grade`` ordered after the reference check, so that the
        reference is still measured for elements that fail it (early-stop aware)."""
        ref = int(ref_code.split("_")[-1])
        cands = [c for c in checks if c.is_gate and c.grade_code == grade and c.check_order > ref]
        if cands:
            return cands[0].check_code
        donors = [c for c in checks if c.is_gate and c.check_order > ref and c.grade_code != rare_grade
                  and c.check_code not in used
                  and sum(1 for x in checks if x.is_gate and x.grade_code == c.grade_code) > 1]
        donor = donors[-1]
        i = checks.index(donor)
        checks[i] = CheckMeta(**{**donor.to_dict(), "grade_code": grade})
        return donor.check_code

    used: set[str] = set()
    signal_gate = gate_after(SIGNAL_GRADE, SIGNAL_CHECK, used)
    used.add(signal_gate)
    high_gate = gate_after(TWO_SIDED_HIGH, TWO_SIDED_CHECK, used)
    used.add(high_gate)
    low_gate = gate_after(TWO_SIDED_LOW, TWO_SIDED_CHECK, used)
    # cascade pair (full-scan stage, so the downstream gate is still measured after a failure)
    special = {signal_gate, high_gate, low_gate}
    late = [c for c in checks if c.is_gate and c.stage_code == "stage_b" and c.check_code not in special
            and c.grade_code not in (rare_grade, SIGNAL_GRADE, TWO_SIDED_HIGH, TWO_SIDED_LOW)]
    cascade = None
    for up in late:
        down = next((d for d in late if d.check_order > up.check_order and d.grade_code != up.grade_code), None)
        if down is not None:
            cascade = {"up": up.check_code, "down": down.check_code, "up_grade": up.grade_code,
                       "down_grade": down.grade_code}
            break
    map_truth = None
    if spec.map_signals:
        taken = special | ({cascade["up"], cascade["down"]} if cascade else set())
        free = [c for c in late if c.check_code not in taken]
        plain = [c for c in checks if not c.is_gate and not c.is_composite and c.stage_code == "stage_b"
                 and dist[c.check_code]["kind"] == "normal" and c.check_code not in reserved_nongate]
        if len(free) < 2 or len(plain) < 6:
            raise ValueError("map_signals needs a larger profile (more checks in the full-scan stage)")
        names = {}
        for gate, grade, key in ((free[0], "g0090", "regional"), (free[1], "g0091", "isolated")):
            checks[checks.index(gate)] = CheckMeta(**{**gate.to_dict(), "grade_code": grade})
            names[key + "_grade"], names[key + "_gate"] = grade, gate.check_code
        for c, key in zip(plain[:6], ("ramp", "halo", "sharp", "binary", "spike", "jump")):
            names[key] = c.check_code
        dist[names["binary"]] = {"kind": "binary", "mu": 0.0, "sd": 1.0}
        if len(free) >= 5 and len(plain) >= 9:     # grid signals: see generate_tray
            for gate, (key, grade) in zip(free[2:5], (("grid", "g0092"), ("gpos", "g0093"), ("gfix", "g0094"))):
                checks[checks.index(gate)] = CheckMeta(**{**gate.to_dict(), "grade_code": grade})
                names[key + "_grade"], names[key + "_gate"] = grade, gate.check_code
            for c, key in zip(plain[6:9], ("gmate", "gcorner", "gspot")):
                names[key] = c.check_code
        map_truth = names
    truth = {
        "good_grade": GOOD,
        "cascade": cascade,
        "map": map_truth,
        "signal": {"grade": SIGNAL_GRADE, "check": SIGNAL_CHECK, "direction": "low", "gate": signal_gate},
        "two_sided": {"check": TWO_SIDED_CHECK, "high_grade": TWO_SIDED_HIGH, "low_grade": TWO_SIDED_LOW,
                      "high_gate": high_gate, "low_gate": low_gate},
        "rare_grade": rare_grade,
        "composite_check": composite_code,
        "early_stop_stage": "stage_a",
        "full_scan_stage": "stage_b",
        "dist": dist,
    }
    return checks, truth


def _draw(kind: str, mu: float, sd: float, size: int, rng: np.random.Generator) -> np.ndarray:
    if kind == "lognormal":
        return np.exp(rng.normal(np.log(mu), 0.25, size))
    if kind == "bimodal":
        comp = rng.random(size) < 0.3
        return np.where(comp, rng.normal(mu + 1.5 * sd, sd * 0.6, size), rng.normal(mu, sd * 0.6, size))
    if kind == "zero_inflated":
        return np.where(rng.random(size) < 0.4, 0.0, rng.normal(mu, sd, size))
    if kind == "binary":
        rng.normal(mu, sd, size)   # same number of draws as a normal check
        return np.zeros(size)
    return rng.normal(mu, sd, size)


def _xy(n_el: int) -> tuple[np.ndarray, np.ndarray]:
    side = int(np.ceil(np.sqrt(n_el)))
    idx = np.arange(n_el)
    return (idx % side) / max(side - 1, 1) * 2 - 1, (idx // side) / max(side - 1, 1) * 2 - 1


def _lattice(n_el: int) -> tuple[np.ndarray, np.ndarray, int]:
    """The ``n_el`` lattice points nearest the centre, row by row (a round egg), counted from 0,
    and the side of the square grids the elements are grouped into (about seven across)."""
    rad = int(np.ceil(np.sqrt(n_el / np.pi))) + 1
    i, j = np.meshgrid(np.arange(-rad, rad + 1), np.arange(-rad, rad + 1))
    i, j = i.ravel(), j.ravel()
    keep = np.sort(np.argsort(i * i + j * j, kind="stable")[:n_el])
    i, j = i[keep] - i[keep].min(), j[keep] - j[keep].min()
    return i, j, max(3, int(round((max(i.max(), j.max()) + 1) / 7)))


def _xy_round(n_el: int) -> tuple[np.ndarray, np.ndarray]:
    """Map coordinates in [-1, 1] of the round lattice."""
    i, j, _ = _lattice(n_el)
    ci, cj = i - i.max() / 2, j - j.max() / 2
    rmax = float(np.sqrt((ci ** 2 + cj ** 2).max())) or 1.0
    return ci / rmax, cj / rmax


def _positions(n_el: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    x, y = _xy(n_el)
    r = np.sqrt(x ** 2 + y ** 2) / np.sqrt(2)
    ring = np.where(r < 0.35, "ring_in", np.where(r < 0.7, "ring_mid", "ring_out"))
    ang = (np.degrees(np.arctan2(y, x)) + 360) % 360
    sector = np.array([f"sec{int(a // 90)}" for a in ang])
    edge = np.where(r > 0.9, "edge", "core")
    return ring, sector, edge


def generate_tray(tray_no: int, spec: SynthSpec, checks: list[CheckMeta], truth: dict,
                  rng: np.random.Generator) -> pd.DataFrame:
    n_el = spec.elements_per_egg
    n = spec.eggs_per_tray * n_el
    tray_id = f"tray_{tray_no:04d}"
    egg = np.repeat(np.arange(spec.eggs_per_tray), n_el)
    drift = 0.15 * np.sin(tray_no / 5.0)
    sd_egg = np.sqrt(spec.egg_icc / (1 - spec.egg_icc))
    egg_eff = rng.normal(0, sd_egg, spec.eggs_per_tray)[egg]

    weak = rng.random(n) < 0.012              # hidden weakness -> g0010 + low check_0007
    high_mech = rng.random(n) < 0.008         # check_0012 high & g0020
    low_mech = rng.random(n) < 0.008          # check_0012 low  & g0030

    data: dict[str, np.ndarray] = {}
    for c in checks:
        d = truth["dist"][c.check_code]
        v = _draw(d["kind"], d["mu"], d["sd"], n, rng) + (egg_eff + drift) * d["sd"] * (1 if d["kind"] == "normal" else 0.3)
        data[c.check_code] = v
    sig = truth["signal"]
    two = truth["two_sided"]
    sd7 = truth["dist"][sig["check"]]["sd"]
    data[sig["check"]] = data[sig["check"]] - weak * 1.6 * sd7
    sd12 = truth["dist"][two["check"]]["sd"]
    data[two["check"]] = data[two["check"]] + high_mech * 1.5 * sd12 - low_mech * 1.5 * sd12

    by_code = {c.check_code: c for c in checks}

    def push_fail(code: str, mask: np.ndarray, strength: float):
        c = by_code[code]
        d = truth["dist"][code]
        if c.direction == "above" and c.lower is not None:
            data[code] = np.where(mask, c.lower - abs(rng.normal(strength, 0.5, n)) * d["sd"], data[code])
        elif c.upper is not None:
            target = c.upper + abs(rng.normal(strength, 0.5, n)) * (d["sd"] if d["kind"] != "lognormal" else 0.5)
            data[code] = np.where(mask, target, data[code])

    push_fail(sig["gate"], weak & (rng.random(n) < 0.7), 0.6)
    push_fail(two["high_gate"], high_mech & (rng.random(n) < 0.7), 0.6)
    push_fail(two["low_gate"], low_mech & (rng.random(n) < 0.7), 0.6)
    rare = [c for c in checks if c.is_gate and c.grade_code == truth["rare_grade"]][0]
    d_r = truth["dist"][rare.check_code]
    # rare grade: push almost nobody over the limit
    if rare.direction == "above" and rare.lower is not None:
        data[rare.check_code] = np.maximum(data[rare.check_code], rare.lower + 0.01)
    elif rare.upper is not None:
        data[rare.check_code] = np.minimum(data[rare.check_code], rare.upper - 0.01)
    push_fail(rare.check_code, rng.random(n) < 0.0008, 0.5)

    if truth.get("cascade"):   # separate stream: the other planted signals stay as they were
        r2 = np.random.default_rng(10_000 + tray_no * 7 + spec.seed)
        both = r2.random(n) < 0.01
        for code, k in ((truth["cascade"]["up"], 0.4), (truth["cascade"]["down"], 1.0)):
            c, d = by_code[code], truth["dist"][code]
            unit = d["sd"] if d["kind"] != "lognormal" else 0.5
            if c.direction == "above" and c.lower is not None:
                data[code] = np.where(both, c.lower - abs(r2.normal(k, 0.2, n)) * unit, data[code])
            elif c.upper is not None:
                data[code] = np.where(both, c.upper + abs(r2.normal(k, 0.2, n)) * unit, data[code])

    mp = truth.get("map")
    if mp:   # own stream: nothing above changes
        r3 = np.random.default_rng(20_000 + tray_no * 13 + spec.seed)
        ex, ey = _xy_round(n_el)
        px, py = np.tile(ex, spec.eggs_per_tray), np.tile(ey, spec.eggs_per_tray)
        has_zone = (r3.random(spec.eggs_per_tray) < 0.5)[egg]
        cx = r3.uniform(-0.6, 0.6, spec.eggs_per_tray)[egg]
        cy = r3.uniform(-0.6, 0.6, spec.eggs_per_tray)[egg]
        R = 0.45
        d = np.where(has_zone, np.sqrt((px - cx) ** 2 + (py - cy) ** 2), np.inf)
        inside = d < 0.6 * R
        iso = r3.random(n) < 0.012

        def force(code: str, mask: np.ndarray):
            c, dd = by_code[code], truth["dist"][code]
            unit = dd["sd"] if dd["kind"] != "lognormal" else 0.5
            if c.direction == "above" and c.lower is not None:
                base = np.maximum(data[code], c.lower + 0.01 * unit)
                data[code] = np.where(mask, c.lower - abs(r3.normal(0.6, 0.3, n)) * unit, base)
            else:
                base = data[code]
                if c.lower is not None:
                    base = np.maximum(base, c.lower + 0.01 * unit)
                base = np.minimum(base, c.upper - 0.01 * unit)
                data[code] = np.where(mask, c.upper + abs(r3.normal(0.6, 0.3, n)) * unit, base)

        force(mp["regional_gate"], inside & (r3.random(n) < 0.5))
        force(mp["isolated_gate"], iso)
        sd_ = lambda k: truth["dist"][mp[k]]["sd"]  # noqa: E731
        data[mp["ramp"]] = data[mp["ramp"]] + 2.0 * sd_("ramp") * np.clip(1 - d / (2 * R), 0, 1)
        plateau = np.where(inside, 1.0, np.clip((R - d) / (0.4 * R), 0, 1))
        data[mp["halo"]] = data[mp["halo"]] + 8.0 * sd_("halo") * plateau
        data[mp["sharp"]] = data[mp["sharp"]] + 8.0 * sd_("sharp") * inside
        data[mp["binary"]] = ((iso & (r3.random(n) < 0.6)) | (r3.random(n) < 0.0005)).astype(float)
        data[mp["spike"]] = data[mp["spike"]] + 3.0 * sd_("spike") * iso
        data[mp["jump"]] = data[mp["jump"]] + 14.0 * sd_("jump") * iso
        li, lj, gsz = _lattice(n_el)
        E = spec.eggs_per_tray
        gx, gy = np.tile(li // gsz, E), np.tile(lj // gsz, E)
        if "gmate" in mp:
            # grids: every element belongs to a square grid of gsz x gsz elements.
            #   gmate    two weak grids per affected egg: some of their elements fail the grid grade's gate and are
            #            not measured on this check, the others lean +2.2 sd -> seen only by comparing the grid-mates
            #   gcorner  the same corner of every grid leans +2.5 sd and partly fails -> scattered, but one place in the grid
            #   gspot    one fixed grid leans +2.2 sd and partly fails -> the same place on every affected egg
            ngy = int(gy.max()) + 1
            gid = gx * ngy + gy
            ids = np.unique(gid)
            pick = ids[r3.integers(0, len(ids), (E, 2))]
            weak = (r3.random(E) < 0.5)[egg] & ((gid == pick[egg, 0]) | (gid == pick[egg, 1]))
            hit = weak & (r3.random(n) < 0.12)
            force(mp["grid_gate"], hit)
            data[mp["gmate"]] = data[mp["gmate"]] + 2.2 * sd_("gmate") * (weak & ~hit)
            data[mp["gmate"]] = np.where(hit, np.nan, data[mp["gmate"]])      # the failing elements are never measured here
            corner = (r3.random(E) < 0.5)[egg] & (np.tile(li % gsz, E) == 0) & (np.tile(lj % gsz, E) <= 1)
            force(mp["gpos_gate"], corner & (r3.random(n) < 0.3))
            data[mp["gcorner"]] = data[mp["gcorner"]] + 2.5 * sd_("gcorner") * corner
            spot = (r3.random(E) < 0.5)[egg] & (gid == ids[len(ids) // 3])
            force(mp["gfix_gate"], spot & (r3.random(n) < 0.12))
            data[mp["gspot"]] = data[mp["gspot"]] + 2.2 * sd_("gspot") * spot

    # grading: first failing gate check in check order (competing structure)
    gates = [c for c in checks if c.is_gate]
    grade = np.full(n, GOOD, dtype=object)
    fail_order = np.full(n, np.iinfo(np.int32).max, dtype=np.int64)
    undecided = np.ones(n, dtype=bool)
    for c in gates:
        f = ~c.passes(data[c.check_code]) & undecided
        grade[f] = c.grade_code
        fail_order[f] = c.check_order
        undecided &= ~f

    # early stop: in the early_stop stage, nothing after the first failure is measured,
    # and a failure there also skips every later stage.
    es_last = max(c.check_order for c in checks if c.stage_code == truth["early_stop_stage"])
    failed_early = fail_order <= es_last
    for c in checks:
        stop = failed_early & (c.check_order > fail_order)
        if stop.any():
            data[c.check_code] = np.where(stop, np.nan, data[c.check_code])
        miss = rng.random(n) < spec.missing_rate
        data[c.check_code] = np.where(miss, np.nan, data[c.check_code])

    # derived judgement value (composite, must be excluded as a predictor)
    comp = truth["composite_check"]
    data[comp] = (grade != GOOD).astype(float) + (fail_order < es_last) * 1.0

    ring, sector, edge = _positions(n_el)
    unit_time = pd.Timestamp(spec.start_date) + pd.Timedelta(days=spec.days_between_trays * tray_no)
    frame = pd.DataFrame({
        "tray_id": tray_id,
        "egg_id": [f"{tray_id}_e{e:02d}" for e in egg],
        "element_id": np.tile(np.arange(n_el), spec.eggs_per_tray),
        "grade_code": grade.astype(str),
        "stage_code": "all",
        "check_time": unit_time,
        "equipment_id": f"eq{tray_no % 3}",
        "position_ring": np.tile(ring, spec.eggs_per_tray),
        "position_sector": np.tile(sector, spec.eggs_per_tray),
        "position_edge": np.tile(edge, spec.eggs_per_tray),
        "farm_id": "farm_demo",
    })
    if mp:
        frame["position_x"], frame["position_y"] = px.astype(np.float32), py.astype(np.float32)
        frame["grid_x"], frame["grid_y"] = gx.astype(np.int16), gy.astype(np.int16)
    metrics = pd.DataFrame({c.check_code: data[c.check_code].astype(np.float32) for c in checks})
    return pd.concat([frame, metrics], axis=1)


def generate_dataset(out_dir: str | Path, spec: SynthSpec | None = None) -> dict:
    spec = spec or SynthSpec()
    out = Path(out_dir)
    (out / "trays").mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(spec.seed)
    checks, truth = build_catalog(spec, rng)
    sib: list[tuple[str, str, float]] = []          # (new item, item it follows, noise in the item's sd)
    if spec.siblings:
        mp = truth.get("map") or {}
        bases = [mp[k] for k in ("ramp", "halo", "sharp", "spike", "jump", "gmate", "gcorner", "gspot") if k in mp] + [SIGNAL_CHECK]
        by = {c.check_code: c for c in checks}
        order = max(c.check_order for c in checks)
        for b0 in dict.fromkeys(bases):
            if b0 not in by:
                continue
            for j in range(1, spec.siblings + 1):
                order += 1
                code = f"{b0}_v{j}"
                checks.append(CheckMeta(**{**by[b0].to_dict(), "check_code": code, "check_order": order,
                                           "is_gate": False, "grade_code": None}))
                sib.append((code, b0, 0.15 * truth["dist"][b0]["sd"]))
        truth["siblings"] = {c: b0 for c, b0, _ in sib}
    write_catalog(checks, out / "check_catalog.csv")
    base_checks = [c for c in checks if c.check_code not in {x[0] for x in sib}]
    units = []
    for t in range(spec.n_trays):
        frame = generate_tray(t, spec, base_checks, truth, np.random.default_rng(spec.seed * 1000 + t))
        if sib:
            r2 = np.random.default_rng(spec.seed * 7919 + t)
            extra = {c: (frame[b0].to_numpy(np.float64) + r2.normal(0, sd, len(frame))).astype(np.float32) for c, b0, sd in sib}
            frame = pd.concat([frame, pd.DataFrame(extra, index=frame.index)], axis=1)
        tray_id = frame["tray_id"].iloc[0]
        frame.to_parquet(out / "trays" / f"{tray_id}.parquet", index=False)
        units.append({"tray_id": tray_id, "unit_time": str(pd.Timestamp(frame["check_time"].iloc[0]).date())})
    pd.DataFrame(units).to_csv(out / "units.csv", index=False)
    truth_out = {k: v for k, v in truth.items() if k != "dist"}
    truth_out["spec"] = asdict(spec)
    with open(out / "truth.json", "w", encoding="utf-8") as f:
        json.dump(truth_out, f, indent=2)
    return truth_out
