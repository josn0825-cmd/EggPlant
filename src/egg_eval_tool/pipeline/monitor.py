"""Monitoring definitions on the sample cache.

The judgement limits stay as they are. A monitoring definition adds, for one grade and one
check, a line inside the limit and an alert level per egg:

* an element is *marginal* when its value lies between the line and the limit and it is not an
  abrupt outlier of its own egg (cut off from the egg's distribution: beyond ``extreme_sigma``
  robust sigmas of the egg with next to nothing in the zone before it). Where the element sits
  on the map does not matter;
* an egg's *marginal share* is the share of its measured elements that are marginal;
* an egg is on *alert* when that share reaches the alert level.

What ties a check to a grade: eggs in which the grade occurs carry a larger marginal share.
``capture`` is the share of those eggs on alert, ``burden`` the share of the other eggs on
alert. Line and level are chosen on the earlier part of the period and checked on the rest.
Everything here is computed on the sample trays of the replay cache.
"""
from __future__ import annotations

import threading
import time
from pathlib import Path

import numpy as np
import pandas as pd

from ..config import Job
from ..methods.replay import ReplayCache, _safe
from ..state.store import FileStateStore, atomic_write_json, read_json, safe_replace
from .gradeinfo import build as build_background, name_likeness

S7 = "S7_monitor"
TYPES = {"case3": "new", "case1": "tighten", "case2": "other"}
COLS = ["group_grade", "check_code", "type", "side", "limit", "sigma", "line_k", "line", "alert", "eggs", "eggs_with",
        "with_rule", "share_with", "share_without", "rho", "capture", "burden", "lift", "val_capture", "val_burden",
        "cut_off", "score", "position", "note", "parts",
        # the same definition counted on the egg's worst grid, and how the marginal elements follow the grids
        "unit", "g_line_k", "g_alert", "g_capture", "g_burden", "g_val_capture", "g_val_burden",
        "grid_type", "fold_lift", "stack_lift", "align_ratio", "mate_with", "mate_expected", "via",
        # the grade's own gate item this candidate's name is most alike, and how alike (share of common '_' tokens)
        "similar_to", "similar", "theta",
        # without a definition: how far inside the limit the grade's elements stay (their nearest 5 %, in good sigmas)
        "gap_sigma",
        # name family (first '_' tokens), the family's representative this row is folded under ("" = shown on
        # its own), passing members of the family in this grade, affected eggs this row adds to the representative
        "family", "family_of", "family_n", "family_new"]
TEXT_COLS = ("group_grade", "check_code", "type", "side", "with_rule", "position", "note", "parts", "unit", "grid_type", "via", "similar_to", "family", "family_of")
MIX_MAX, MIX_GAIN = 3, 0.03          # parts in a mixed index; capture a further part has to add


def mcfg(job: Job) -> dict:
    from ..config import DEFAULTS

    return {**DEFAULTS["analysis"]["monitor"], **(job.config["analysis"].get("monitor") or {})}


def family_key(name: str, n: int) -> str:
    """The first ``n`` '_' tokens of an item name. A name with no more tokens than that is its own family
    and the head of every longer name that starts with it. ``n`` <= 0 turns families off."""
    return "_".join(str(name).split("_")[:n]) if n > 0 else str(name)


def pick_pairs(job: Job, results_dir: Path) -> pd.DataFrame:
    """Candidates: per grade the strongest unscreened families, a grade's own gate checks included.

    A grade gets ``per_grade`` families (same type, same leading name tokens), not pairs, so one family with
    many branches cannot take every slot. Of each family the strongest ``family_keep`` members are loaded,
    which is what lets ``fold_families`` check on the values whether they flag the same eggs."""
    cols = ["group_grade", "check_code", "type", "score", "theta", "position", "via", "family", "family_n"]
    mp, cp = Path(results_dir) / "meta_assoc.parquet", Path(results_dir) / "case_table.parquet"
    if not mp.exists() or not cp.exists():
        return pd.DataFrame(columns=cols)
    P = mcfg(job)
    m = pd.read_parquet(mp)
    c = pd.read_parquet(cp, columns=["group_grade", "check_code", "case_type"])
    j = c[c["case_type"].isin(list(TYPES))].merge(m, on=["group_grade", "check_code"])
    j = j[j["score"] > 0].sort_values("score", ascending=False)
    j["type"] = j["case_type"].map(TYPES)
    j["theta"] = j["theta_shrunk"]
    j["via"] = j["signal_via"].fillna("") if "signal_via" in j.columns else ""
    via = j["via"] == "grid"                # a signal seen only in the grid-mates leans the way they do
    if via.any():
        j.loc[via, "theta"] = j.loc[via, "grid_theta"]
    if "position" not in j.columns:
        j["position"] = ""
    j["family"] = [family_key(c, int(P.get("family_tokens", 3))) for c in j["check_code"]]
    fam = ["group_grade", "type", "family"]
    j["family_n"] = j.groupby(fam)["check_code"].transform("size")
    j["_m"] = j.groupby(fam, sort=False).cumcount()                      # 0 = the family's strongest member
    lead = j[j["_m"] == 0]
    slot = lead.assign(_f=lead.groupby("group_grade", sort=False).cumcount())[fam + ["_f"]]
    j = j.merge(slot, on=fam, how="left", sort=False)
    top = j[(j["_f"] < int(P["per_grade"])) & (j["_m"] < max(1, int(P.get("family_keep", 4))))]
    top = top.sort_values(["_m", "score"], ascending=[True, False], kind="stable")   # every family's lead first
    top = pd.concat([top[top["_m"] == 0], top[top["_m"] > 0].sort_values("score", ascending=False)])
    keep, seen = [], set()
    for r in top.itertuples(index=False):          # leads first, then strongest first, within the column budget
        if r.check_code in seen or len(seen) < int(P["max_checks"]):
            seen.add(r.check_code)
            keep.append(r)
    out = pd.DataFrame(keep, columns=top.columns)[cols].reset_index(drop=True) if keep else pd.DataFrame(columns=cols)
    out.attrs["cut"] = int(len(top) - len(keep))          # pairs left out because the item budget was full
    return out


def fold_families(sm: "Sample", rows: list[dict]) -> None:
    """Within a grade and type, fold the members of one name family under its representative.

    Representative: the member whose definition separates best (capture - burden; the burden target is the
    same for all; among near ties the shortest name), the strongest by score if none has a definition. Another member stays a candidate of its
    own only if its alert flags affected eggs nobody kept so far flags, at least ``family_split`` of them:
    alike names that see a different set of eggs are a different thing to monitor. The rest get ``family_of``."""
    P = sm.P
    need = float(P.get("family_split", 0.15))
    groups: dict[tuple, list[dict]] = {}
    for r in rows:
        if r.get("type") != "mix" and r.get("family"):
            groups.setdefault((r["group_grade"], r["type"], r["family"]), []).append(r)

    def gain(r):
        ok = (r["group_grade"], r["check_code"]) in sm.kept and pd.notna(r.get("capture"))
        return (1, float(r["capture"]) - float(r["burden"]), float(r["score"])) if ok else (0, 0.0, float(r["score"]))

    for (grade, _, _), ms in groups.items():
        if len(ms) < 2:
            continue
        ms.sort(key=gain, reverse=True)
        top = gain(ms[0])
        if top[0]:          # members that separate about as well: the shortest name leads (the item the branches start from)
            near = [r for r in ms if gain(r)[0] and gain(r)[1] >= top[1] - 0.02]
            lead = min(near, key=lambda r: (len(str(r["check_code"]).split("_")), -gain(r)[1]))
            ms.remove(lead)
            ms.insert(0, lead)
        head = ms[0]
        _, w, _ = sm.grade_eggs(grade)
        caught = None
        if gain(head)[0]:
            share, use = sm.kept[(grade, head["check_code"])]
            caught = use & w & (share >= float(head["alert"]))
        for r in ms[1:]:
            r["family_of"] = head["check_code"]
            if caught is None or not gain(r)[0]:
                continue
            share, use = sm.kept[(grade, r["check_code"])]
            mine = use & w & (share >= float(r["alert"]))
            base = max(int((use & w).sum()), 1)
            r["family_new"] = float((mine & ~caught).sum() / base)
            if r["family_new"] >= need:
                r["family_of"] = ""                 # sees other eggs: a candidate of its own
                caught = caught | mine


class Sample:
    """Per-element arrays of the cache that the monitoring statistics need."""

    def __init__(self, job: Job, rc: ReplayCache):
        self.job, self.rc = job, rc
        self.P = mcfg(job)
        self.egg, self.n_eggs = rc.egg, int(rc.egg.max()) + 1 if rc.n else 0
        self.egg_tray = np.zeros(self.n_eggs, np.int32)
        self.egg_tray[rc.egg] = rc.tray
        self.sigma = (FileStateStore(job.state_dir).read_global("s1_profile", {}) or {}).get("sigma_good", {})
        self.checks = {c.check_code: c for c in job.checks()}
        # discovery / validation by time: the sample trays are stored in time order
        nt = len(rc.units)
        cut = max(1, int(round(nt * float(self.P["discovery_share"])))) if nt > 3 else nt
        self.egg_val = self.egg_tray >= cut
        self._pos = self._grid = None
        self._eorder = None                # elements grouped by egg (per-egg quantiles), built on first use
        self._shares: dict = {}            # the shares of the items looked at last
        self._slock = threading.Lock()
        self.kept: dict[tuple[str, str], tuple[np.ndarray, np.ndarray]] = {}   # (grade, check) -> share, usable eggs

    def prepare(self) -> "Sample":
        """Build what is otherwise built on first use (positions, grids, the egg index), so that cards
        may then be computed by several threads without one of them finding it half built."""
        self.positions()
        self.grid()
        self.egg_quantiles(np.zeros(len(self.egg)), (0.5,))
        return self

    def side(self, check: str, theta: float) -> tuple[str, float] | None:
        """The limit the grade leans to (upper for higher values); None when the check has none there."""
        c = self.checks.get(check)
        if c is None:
            return None
        want = "upper" if theta >= 0 else "lower"
        for s in (want, "lower" if want == "upper" else "upper"):
            L = c.upper if s == "upper" else c.lower
            if L is not None and np.isfinite(L):
                return (s, float(L)) if s == want else None
        return None

    def sd(self, check: str) -> float | None:
        s = self.sigma.get(check)
        if s and np.isfinite(s) and s > 0:
            return float(s)
        v = self.rc.values(check)[self.rc.label == self.rc.good_i]
        v = v[np.isfinite(v)]
        return float(np.std(v)) if len(v) > 10 and np.std(v) > 0 else None

    def egg_quantiles(self, v: np.ndarray, qs: tuple[float, ...]) -> np.ndarray:
        """Per egg the quantiles of its measured values (linear interpolation; NaN for an egg with none)."""
        if getattr(self, "_eorder", None) is None:              # elements grouped by egg, found once
            self._eorder = np.argsort(self.egg, kind="stable")
            self._estart = np.searchsorted(self.egg[self._eorder], np.arange(self.n_eggs + 1))
        vs, st = v[self._eorder], self._estart
        out = np.full((self.n_eggs, len(qs)), np.nan)
        q = np.asarray(qs, float)
        m = np.diff(st)
        if self.n_eggs and m.min() == m.max() and m[0] > 0:        # every egg has the same number of elements: one sort
            a = np.sort(vs.reshape(self.n_eggs, int(m[0])), axis=1)                 # NaN sorts to the end of its row
            n = np.isfinite(a).sum(axis=1)
            pos = np.clip(n - 1, 0, None)[:, None] * q[None, :]
            lo = np.floor(pos).astype(np.int64)
            hi = np.minimum(lo + 1, np.clip(n - 1, 0, None)[:, None])
            x0, x1 = np.take_along_axis(a, lo, axis=1), np.take_along_axis(a, hi, axis=1)
            out = np.where(n[:, None] > 0, x0 + (x1 - x0) * (pos - lo), np.nan)
            return out
        for e in range(self.n_eggs):
            a = vs[st[e]:st[e + 1]]
            a = a[a == a]
            if a.size:
                out[e] = np.quantile(a, q)
        return out

    def cut_off(self, v: np.ndarray, side: str, q: np.ndarray | None = None) -> np.ndarray:
        """Elements that are abrupt outliers of their own egg on the limit's side
        (``q``: the eggs' 16 / 50 / 84 % points when the caller already has them)."""
        ok = np.isfinite(v)
        if q is None:
            q = self.egg_quantiles(v, (0.16, 0.5, 0.84))
        med, sr = q[:, 1], (q[:, 2] - q[:, 0]) / 2
        with np.errstate(divide="ignore", invalid="ignore"):
            t = (v - med[self.egg]) / sr[self.egg] * (1 if side == "upper" else -1)
        t = np.where(ok, np.where(np.isfinite(t), t, np.where(v == med[self.egg], 0.0, np.inf)), -np.inf)
        ext, bridge = t > float(self.P["extreme_sigma"]), (t > float(self.P["body_sigma"])) & (t <= float(self.P["extreme_sigma"]))
        n_ext = np.bincount(self.egg[ext], minlength=self.n_eggs)
        n_br = np.bincount(self.egg[bridge], minlength=self.n_eggs)
        lone = (n_ext > 0) & (n_br < float(self.P["valley_min"]) * n_ext)     # nothing leads up to them
        return ext & lone[self.egg]

    @staticmethod
    def band(v, ok, out_el, side: str, limit: float, sd: float, k: float) -> np.ndarray:
        """Marginal elements: between the line and the limit, not cut off from their egg."""
        line = limit - k * sd if side == "upper" else limit + k * sd
        return ok & ~out_el & ((v >= line) & (v < limit) if side == "upper" else (v <= line) & (v > limit))

    def shares(self, check: str, side: str, limit: float, sd: float) -> dict:
        """Per egg, for every line: the marginal share. Plus measured counts and the cut-off share.

        The result of the last few items is kept: a definition and its card, or the same item for
        several grades, are computed from one pass over the values."""
        key = (check, side, float(limit), float(sd), tuple(float(k) for k in self.P["lines"]),
               float(self.P["extreme_sigma"]), float(self.P["body_sigma"]), float(self.P["valley_min"]))
        with self._slock:
            if key in self._shares:
                self._shares[key] = self._shares.pop(key)
                return self._shares[key]
        v = self.rc.values(check).astype(np.float64)
        ok = np.isfinite(v)
        eq = self.egg_quantiles(v, (0.05, 0.16, 0.5, 0.84, 0.95))     # one sort per egg for both uses below
        out_el = self.cut_off(v, side, eq[:, 1:4])
        n = np.bincount(self.egg[ok], minlength=self.n_eggs).astype(float)
        res, gres, G = {}, {}, self.grid()
        gn = G.measured(ok) if G is not None else None
        for k in self.P["lines"]:
            band = self.band(v, ok, out_el, side, limit, sd, k)
            res[float(k)] = np.bincount(self.egg[band], minlength=self.n_eggs) / np.maximum(n, 1)
            if G is not None:
                gres[float(k)] = G.worst(band, ok, gn)
        beyond = ok & ((v >= limit) if side == "upper" else (v <= limit))
        out = {"n": n, "shares": res, "gshares": gres, "ok": ok, "cut": float(out_el.sum() / max(ok.sum(), 1)),
               "beyond": np.bincount(self.egg[beyond], minlength=self.n_eggs) / np.maximum(n, 1), "v": v, "out_el": out_el,
               "eq": eq[:, [0, 2, 4]]}                           # per egg: the 5 / 50 / 95 % points (the egg scatter)
        with self._slock:
            self._shares[key] = out
            while len(self._shares) > 3:
                self._shares.pop(next(iter(self._shares)))
        return out

    def grade_eggs(self, grade: str) -> tuple[np.ndarray, np.ndarray, str]:
        """Per egg: the grade's element count, whether the egg counts as affected, and the rule used."""
        gi = self.rc.grades.index(grade) if grade in self.rc.grades else -1
        cnt = np.bincount(self.egg[self.rc.label == gi], minlength=self.n_eggs)
        w = cnt >= 1
        if w.mean() > 0.6:     # the grade is in nearly every egg: compare eggs with more of it than usual
            return cnt, cnt > np.median(cnt), "above_median"
        return cnt, w, "present"

    def positions(self) -> tuple[np.ndarray, ...] | None:
        """Per element: map position and, when the source gives them, grid indexes (NaN otherwise)."""
        if self._pos is None:
            import pyarrow.parquet as pq

            cols = {c: [] for c in ("px", "py", "gx", "gy")}
            for u in self.rc.units:
                p = self.rc.dir / f"{_safe(u)}.parquet"
                names = set(pq.read_schema(p).names)
                if not {"px", "py"} <= names:
                    self._pos = False
                    return None
                t = pd.read_parquet(p, columns=[c for c in cols if c in names])
                for c in cols:
                    cols[c].append(t[c].to_numpy(np.float32) if c in t.columns else np.full(len(t), np.nan, np.float32))
            self._pos = tuple(np.concatenate(v) for v in cols.values())
        return self._pos or None

    def grid(self):
        """The grid view of the sample, or None when the cache carries no grid indexes."""
        if self._grid is None:
            from .gridview import Grid

            pos = self.positions()
            self._grid = Grid(self.egg, self.n_eggs, *pos) if pos is not None and np.isfinite(pos[2]).any() else False
        return self._grid or None


def rates(share: np.ndarray, w: np.ndarray, use: np.ndarray, alert: float) -> tuple[float, float, float]:
    """capture, burden and lift of 'share >= alert' among the eggs in ``use``."""
    a, b = use & w, use & ~w
    if not a.any() or not b.any():
        return np.nan, np.nan, np.nan
    flag = share >= alert
    cap, bur = float(flag[a].mean()), float(flag[b].mean())
    tot = flag[use].sum()
    lift = float((flag[a].sum() / tot) / w[use].mean()) if tot and w[use].any() else np.nan
    return cap, bur, lift


def choose(sh: dict, w: np.ndarray, use: np.ndarray, P: dict) -> tuple[float, float]:
    """Line and alert level: the alert level that keeps the burden at the target, then the line
    with the highest capture (the narrower band on a tie)."""
    best = (None, None, -1.0)
    for k, share in sh.items():
        other = share[use & ~w]
        if not len(other):
            continue
        alert = float(np.quantile(other, 1 - float(P["burden_target"])))
        pos = share[share > alert]
        if not len(pos):                                         # nothing above the unaffected eggs: no level to set
            continue
        alert = float(pos.min())                                 # the first level that is actually exceeded
        cap = rates(share, w, use, alert)[0]
        if np.isfinite(cap) and cap > best[2] + 1e-9:
            best = (k, alert, cap)
    return best[0], best[1]


def define(sm: Sample, grade: str, check: str, theta: float) -> dict:
    """One candidate's default definition and its figures (NaN where the sample is too thin)."""
    row = {c: np.nan for c in COLS}
    row.update(group_grade=grade, check_code=check, side="", with_rule="", note="", parts="", unit="", grid_type="", via="", similar_to="",
               family="", family_of="")
    sl = sm.side(check, theta)
    sd = sm.sd(check)
    if sl is None or sd is None:
        row["note"] = "no_limit" if sl is None else "no_sigma"
        return row
    side, limit = sl
    S = sm.shares(check, side, limit, sd)
    cnt, w, rule = sm.grade_eggs(grade)
    use = S["n"] >= 30
    row.update(side=side, limit=limit, sigma=sd, eggs=int(use.sum()), eggs_with=int((use & w).sum()), with_rule=rule,
               cut_off=S["cut"])
    P = sm.P
    if (use & w).sum() < int(P["min_eggs"]) or (use & ~w).sum() < int(P["min_eggs"]):
        row["note"] = "few_eggs"
        return row
    disc = use & ~sm.egg_val if (use & ~sm.egg_val & w).sum() >= int(P["min_eggs"]) else use
    k, alert = choose(S["shares"], w, disc, P)
    if k is None:
        # why no line works: nothing sits between the widest line and the limit ("no_margin"), or values do
        # but the eggs with the grade carry no more of them than the others ("no_split")
        widest = S["shares"][max(S["shares"])]
        row["note"] = "no_split" if (widest[use] > 0).any() else "no_margin"
        gi = sm.rc.grades.index(grade) if grade in sm.rc.grades else -1
        gv = S["v"][S["ok"] & (sm.rc.label == gi)]
        if len(gv) >= 5:
            near = np.quantile(gv, 0.95 if side == "upper" else 0.05)
            row["gap_sigma"] = float((limit - near) / sd if side == "upper" else (near - limit) / sd)
        return row
    share = S["shares"][k]
    sm.kept[(grade, check)] = (share, use)
    cap, bur, lift = rates(share, w, use, alert)
    vcap, vbur, _ = rates(share, w, use & sm.egg_val, alert) if disc is not use else (np.nan, np.nan, np.nan)
    rate = cnt / np.maximum(S["n"], 1)
    rho = float(pd.Series(rate[use]).corr(pd.Series(share[use]), method="spearman")) if use.sum() > 5 else np.nan
    row.update(line_k=k, line=limit - k * sd if side == "upper" else limit + k * sd, alert=alert,
               share_with=float(share[use & w].mean()), share_without=float(share[use & ~w].mean()), rho=rho,
               capture=cap, burden=bur, lift=lift, val_capture=vcap, val_burden=vbur, unit="egg")
    G = sm.grid()
    if G is not None:
        kg, ag = choose(S["gshares"], w, disc, P)
        use_k = k
        if kg is not None:
            gs = S["gshares"][kg]
            gcap, gbur, _ = rates(gs, w, use, ag)
            gv = rates(gs, w, use & sm.egg_val, ag) if disc is not use else (np.nan, np.nan, np.nan)
            row.update(g_line_k=kg, g_alert=ag, g_capture=gcap, g_burden=gbur, g_val_capture=gv[0], g_val_burden=gv[1])
            if gcap - gbur >= cap - bur + 0.05:         # the worst grid separates clearly better over the whole period
                row["unit"], use_k = "grid", kg
        gi = sm.rc.grades.index(grade) if grade in sm.rc.grades else -1
        prof = G.profile(sm.band(S["v"], S["ok"], S["out_el"], side, limit, sd, use_k), S["ok"], sm.rc.label == gi, P)
        row.update({c: prof[c] for c in ("grid_type", "fold_lift", "stack_lift", "align_ratio", "mate_with", "mate_expected")})
    return row


def _alert_at(x: np.ndarray, w: np.ndarray, use: np.ndarray, P: dict) -> float | None:
    other = x[use & ~w]
    if not len(other):
        return None
    a = float(np.quantile(other, 1 - float(P["burden_target"])))
    above = x[use & (x > a)]
    return float(above.min()) if len(above) else None


def mix_index(sm: Sample, grade: str, parts: list[dict]) -> tuple[np.ndarray, np.ndarray]:
    """Weighted sum of the parts' marginal shares, each on the scale of the unaffected eggs."""
    _, w, _ = sm.grade_eggs(grade)
    use = np.ones(sm.n_eggs, bool)
    x = np.zeros(sm.n_eggs)
    for p in parts:
        share, u = sm.kept[(grade, p["check"])]
        use &= u
        x += p["weight"] * (share - p["center"]) / p["scale"]
    return x, use


def mix(sm: Sample, grade: str, rows: list[dict]) -> dict | None:
    """A mixed index for one grade: the single definitions that separate the affected eggs best,
    weighted by how well each does, added one at a time while the capture keeps rising."""
    P = sm.P
    _, w, rule = sm.grade_eggs(grade)
    cand = []
    for r in rows:
        if (grade, r["check_code"]) not in sm.kept:
            continue
        share, use = sm.kept[(grade, r["check_code"])]
        disc = use & ~sm.egg_val
        o, a = share[disc & ~w], share[disc & w]
        if len(o) < int(P["min_eggs"]) or len(a) < int(P["min_eggs"]) or o.std() <= 0:
            continue
        d = float((a.mean() - o.mean()) / o.std())
        if d > 0:
            cand.append({"check": r["check_code"], "type": r["type"], "line_k": r["line_k"], "side": r["side"],
                         "family": r.get("family") or r["check_code"],
                         "center": float(o.mean()), "scale": float(o.std()), "d": d})
    cand.sort(key=lambda c: -c["d"])
    if len(cand) < 2:
        return None

    def score(parts):
        tot = sum(p["d"] for p in parts)
        for p in parts:
            p["weight"] = round(p["d"] / tot, 3)
        x, use = mix_index(sm, grade, parts)
        disc = use & ~sm.egg_val
        a = _alert_at(x, w, disc, P)
        return (rates(x, w, disc, a)[0] if a is not None else -1.0), a, x, use

    parts = [cand[0]]
    best, alert, x, use = score(parts)
    single = best
    for c in cand[1:]:
        if len(parts) >= MIX_MAX:
            break
        if any(p["family"] == c["family"] for p in parts):      # one family twice is the same information twice
            continue
        cap, a, x2, u2 = score(parts + [c])
        if cap >= best + MIX_GAIN:
            parts, best, alert, x, use = parts + [c], cap, a, x2, u2
        else:
            score(parts)                       # restore the weights of the kept parts
    if len(parts) < 2 or alert is None or best < single + MIX_GAIN:
        return None
    import json

    row = {c: np.nan for c in COLS}
    cap, bur, lift = rates(x, w, use, alert)
    vcap, vbur, _ = rates(x, w, use & sm.egg_val, alert)
    row.update(group_grade=grade, check_code=" + ".join(p["check"] for p in parts), type="mix", side="", with_rule=rule,
               note="", position="", unit="", grid_type="", via="", similar_to="", family="", family_of="", alert=alert, eggs=int(use.sum()), eggs_with=int((use & w).sum()),
               share_with=float(x[use & w].mean()), share_without=float(x[use & ~w].mean()), capture=cap, burden=bur,
               lift=lift, val_capture=vcap, val_burden=vbur, score=max(r["score"] for r in rows),
               parts=json.dumps([{k: p[k] for k in ("check", "type", "weight", "line_k", "side", "center", "scale")}
                                 for p in parts]))
    return row


def run_monitor(job: Job, out_dir: Path | None = None, build: bool = True, log=None) -> dict:
    """S7: complete the sample cache, then default definitions for every candidate pair -> ``monitor_def``."""
    from .replay import build_replay, replay_dir

    t0 = time.time()
    out_dir = Path(out_dir) if out_dir else job.out_dir / "results"
    pairs = pick_pairs(job, out_dir)
    man_p = replay_dir(job) / "_manifest.json"
    if build and len(pairs):
        build_replay(job, out_dir, log=log)
    rows = []
    sm = None
    gates: dict[str, list[str]] = {}
    for c in job.checks():
        if getattr(c, "grade_code", None):
            gates.setdefault(str(c.grade_code), []).append(c.check_code)
    if len(pairs) and man_p.exists():
        sm = Sample(job, ReplayCache(replay_dir(job)))
        have = set(sm.rc.manifest.get("columns") or [])
        todo = [r for r in pairs.itertuples(index=False) if r.check_code in have]
        at = {id(r): i for i, r in enumerate(todo)}
        done: dict[int, dict] = {}
        for r in sorted(todo, key=lambda r: r.check_code):        # one item's pairs together: its values are read once
            d = define(sm, r.group_grade, r.check_code, float(r.theta))
            d.update(type=r.type, score=float(r.score), position=r.position or "", via=r.via or "", similar_to="",
                     theta=float(r.theta), family=r.family, family_of="", family_n=int(r.family_n))
            if r.type in ("new", "other"):      # alike a gate item of this grade by name: an expected candidate
                best = max(((name_likeness(r.check_code, g), g) for g in gates.get(r.group_grade, []) if g != r.check_code),
                           default=(0.0, ""))
                d["similar"] = best[0]
                if best[0] >= float(sm.P.get("similar_min", 0.6)):
                    d["similar_to"] = best[1]
            done[at[id(r)]] = d
        rows = [done[i] for i in sorted(done)]                    # back in candidate order
        fold_families(sm, rows)
        for g in dict.fromkeys(r["group_grade"] for r in rows):
            m = mix(sm, g, [r for r in rows if r["group_grade"] == g and not r.get("similar_to") and not r.get("family_of")])
            if m:
                rows.append(m)
    df = pd.DataFrame(rows, columns=COLS) if rows else pd.DataFrame(columns=COLS)
    for c in COLS:
        df[c] = df[c].fillna("").astype(str) if c in TEXT_COLS else pd.to_numeric(df[c], errors="coerce")
    out_dir.mkdir(parents=True, exist_ok=True)
    tmp = out_dir / ".monitor_def.parquet.tmp"
    df.to_parquet(tmp, index=False)
    safe_replace(tmp, out_dir / "monitor_def.parquet")
    info_p = out_dir / "results_info.json"
    info = read_json(info_p, {}) or {}
    s = {"seconds": round(time.time() - t0, 2), "pairs": int(len(df)), "defined": int(df["capture"].notna().sum()) if len(df) else 0,
         "grades": int(df["group_grade"].nunique()) if len(df) else 0}
    s["background"] = build_background(job, out_dir, sm)
    from .gradecard import build_cards

    s["cards"] = build_cards(job, out_dir, sm)
    s.update(family_tokens=int(mcfg(job).get("family_tokens", 3)), folded=int((df["family_of"] != "").sum()) if len(df) else 0)
    s.update(per_grade=int(mcfg(job)["per_grade"]), max_checks=int(mcfg(job)["max_checks"]), cut_by_budget=int(pairs.attrs.get("cut", 0)))
    s.update(replay_trays=len(sm.rc.units) if sm else 0, replay_elements=int(sm.rc.n) if sm else 0,
             replay_checks=len(sm.rc.manifest.get("columns") or []) if sm else 0, cache=bool(sm))
    s["cards_first"] = write_first_cards(job, sm, df) if sm is not None and len(df) else 0
    info["monitor"] = info["s7"] = s
    from .basis import stamp

    info.setdefault("basis", {})["S7"] = stamp(job, "S7")
    info["tables"] = sorted(set(info.get("tables", [])) | {"monitor_def"})
    atomic_write_json(info_p, info)
    FileStateStore(job.state_dir).log("stage_done", stage=S7, **s)
    if log:
        log(s)
    return s


def write_first_cards(job: Job, sm: Sample, df: pd.DataFrame) -> int:
    """Store the cards a grade opens with (its best separating candidates), so that picking a grade
    shows a card at once. Every other card is computed, and stored, when it is first opened."""
    import json

    from ..export.cards import FIRST_PER_GRADE, card_dump, card_tag, card_write

    tag = card_tag(job)
    if tag is None:
        return 0
    d = df[df["capture"].notna()].copy()
    if not len(d):
        return 0
    d["_gain"] = np.where(d["val_capture"].notna(), (d["capture"] + d["val_capture"].fillna(0)) / 2, d["capture"]) - d["burden"].fillna(0)
    d["_back"] = (d["family_of"] != "").astype(int) * 2 + (d["similar_to"] != "").astype(int)     # shown later in the list
    n = 0
    for g, rows in d.sort_values(["_back", "_gain"], ascending=[True, False], kind="stable").groupby("group_grade", sort=False):
        for r in rows.head(FIRST_PER_GRADE).itertuples(index=False):
            try:
                if r.type == "mix":
                    payload = detail_mix(sm, g, json.loads(r.parts))
                else:
                    k = r.g_line_k if r.unit == "grid" else r.line_k
                    payload = detail(sm, g, r.check_code, float(r.theta), None if pd.isna(k) else float(k))
                card_write(job, tag, g, r.check_code, card_dump(payload))
                n += 1
            except Exception:  # noqa: BLE001 - the card is then computed when it is opened
                continue
    return n


def detail_mix(sm: Sample, grade: str, parts: list[dict]) -> dict:
    """Per egg the mixed index (the parts' definitions are recomputed from the cache)."""
    for p in parts:
        c = sm.checks[p["check"]]
        limit = c.upper if p["side"] == "upper" else c.lower
        S = sm.shares(p["check"], p["side"], float(limit), sm.sd(p["check"]))
        sm.kept[(grade, p["check"])] = (S["shares"][float(p["line_k"])], S["n"] >= 30)
    x, use = mix_index(sm, grade, parts)
    cnt, w, rule = sm.grade_eggs(grade)
    u = np.flatnonzero(use)
    return {"grade": grade, "check": " + ".join(p["check"] for p in parts), "mix": True, "parts": parts, "with_rule": rule,
            "burden_target": float(sm.P["burden_target"]),
            "eggs": {"with": w[u].astype(int).tolist(), "val": sm.egg_val[u].astype(int).tolist(),
                     "grade_n": cnt[u].astype(int).tolist(), "index": np.round(x[u], 5).tolist()}}


def egg_map(sm: Sample, S: dict, grade: str, e: int) -> dict:
    """One egg drawn on the map: every element's position, value, whether it has the grade and whether it
    is cut off from its egg; which tray it is from and its number within that tray."""
    pos, v = sm.positions(), S["v"]
    gi = sm.rc.grades.index(grade) if grade in sm.rc.grades else -1
    el = np.flatnonzero(sm.egg == e)
    t = int(sm.egg_tray[e])
    out = {"egg": int(e), "tray": str(sm.rc.units[t]) if 0 <= t < len(sm.rc.units) else "", "no": int(e - np.flatnonzero(sm.egg_tray == t)[0]) + 1,
           "x": np.round(pos[0][el], 3).tolist(), "y": np.round(pos[1][el], 3).tolist(),
           "v": [None if not np.isfinite(x) else round(float(x), 5) for x in v[el]],
           "grade": (sm.rc.label[el] == gi).astype(int).tolist(), "cut": S["out_el"][el].astype(int).tolist()}
    G = sm.grid()
    if G is not None:
        out["grid"] = G.place[el].tolist()
    return out


def egg_detail(sm: Sample, grade: str, check: str, theta: float, e: int) -> dict:
    """The map of any one sample egg (the card carries one; the others are asked for when picked)."""
    sl, sd = sm.side(check, theta), sm.sd(check)
    if sl is None or sd is None or sm.positions() is None:
        raise ValueError("이 아이템은 맵을 그릴 수 없습니다")
    if not 0 <= int(e) < sm.n_eggs:
        raise ValueError("표본에 없는 egg입니다")
    return egg_map(sm, sm.shares(check, sl[0], sl[1], sd), grade, int(e))


OVERLAY_MAPS = 8        # single-egg maps sent along with an overlay


def eggs_overlay(sm: Sample, grade: str, check: str, theta: float, eggs: list[int], maps: list[int] | None = None) -> dict:
    """Several sample eggs laid over one another: for every place, in how many of them the element there was
    measured, marginal (for each line), beyond the limit, cut off, and had the grade. Plus the single maps of a few.

    A place is a distinct (x, y); eggs that do not have an element at a place simply do not count there."""
    sl, sd = sm.side(check, theta), sm.sd(check)
    pos = sm.positions()
    if sl is None or sd is None or pos is None:
        raise ValueError("이 아이템은 맵을 그릴 수 없습니다")
    eggs = sorted({int(e) for e in eggs})
    if not eggs or eggs[0] < 0 or eggs[-1] >= sm.n_eggs:
        raise ValueError("표본에 없는 egg입니다")
    side, limit = sl
    S = sm.shares(check, side, limit, sd)
    v, ok, cut = S["v"], S["ok"], S["out_el"]
    sel = np.zeros(sm.n_eggs, bool)
    sel[eggs] = True
    el = np.flatnonzero(sel[sm.egg])
    xy = np.round(np.stack([pos[0][el], pos[1][el]], axis=1), 3)
    uniq, inv = np.unique(xy, axis=0, return_inverse=True)
    inv, m = np.asarray(inv).ravel(), len(uniq)
    count = lambda mask: np.bincount(inv[mask[el]], minlength=m).astype(int).tolist()   # noqa: E731
    gi = sm.rc.grades.index(grade) if grade in sm.rc.grades else -1
    beyond = ok & ((v >= limit) if side == "upper" else (v <= limit))
    out = {"n": len(eggs), "x": uniq[:, 0].tolist(), "y": uniq[:, 1].tolist(),
           "meas": count(ok), "grade": count(sm.rc.label == gi), "beyond": count(beyond), "cut": count(cut & ok & ~beyond),
           "marg": {str(float(k)): count(sm.band(v, ok, cut, side, limit, sd, k)) for k in sm.P["lines"]}}
    G = sm.grid()
    if G is not None:
        place = np.zeros(m, dtype=G.place.dtype)
        place[inv] = G.place[el]
        out["grid"] = place.tolist()
    keep = [int(e) for e in (maps or []) if 0 <= int(e) < sm.n_eggs and sel[int(e)]][:OVERLAY_MAPS]
    out["maps"] = [egg_map(sm, S, grade, e) for e in keep]
    return out


def detail(sm: Sample, grade: str, check: str, theta: float, k: float | None = None) -> dict:
    """Everything the definition card needs to recompute its figures in the browser: per egg the
    marginal share for every line, whether the grade occurs, which part of the period it is in;
    the pooled distribution; one affected egg drawn on the map."""
    sl, sd = sm.side(check, theta), sm.sd(check)
    if sl is None or sd is None:
        return {"grade": grade, "check": check, "note": "no_limit" if sl is None else "no_sigma"}
    side, limit = sl
    S = sm.shares(check, side, limit, sd)
    cnt, w, rule = sm.grade_eggs(grade)
    use = np.flatnonzero(S["n"] >= 30)
    v, gi = S["v"], sm.rc.grades.index(grade) if grade in sm.rc.grades else -1
    ok = np.isfinite(v)
    lo, hi = np.quantile(v[ok], [0.002, 0.998]) if ok.any() else (0.0, 1.0)
    far = max(float(k) for k in sm.P["lines"]) * sd
    lo, hi = (min(lo, limit - far * 1.3), max(hi, limit + sd)) if side == "upper" else (min(lo, limit - sd), max(hi, limit + far * 1.3))
    edges = np.linspace(lo, hi, 81)
    nb = len(edges)

    # bin of every measured value (the number of edges at or below it), found once for both groups.
    # The edges are evenly spaced: the bin comes from a division, then is put right where rounding missed
    vo = v[ok]
    b = np.clip(np.floor((vo - lo) / ((hi - lo) / (nb - 1) or 1.0)).astype(np.int64) + 1, 0, nb)
    b -= (b > 0) & (vo < edges[np.clip(b - 1, 0, nb - 1)])
    b += (b < nb) & (vo >= edges[np.clip(b, 0, nb - 1)])
    binned = np.full(len(v), -1, np.int64)
    binned[ok] = b

    def counts(sel):                      # [below] + bins + [above], as the signal explorer's distribution
        return np.bincount(binned[sel], minlength=nb + 1)[: nb + 1].tolist()

    c = sm.checks.get(check)
    good_i = sm.rc.good_i
    eq = S["eq"]                           # per egg: the median and both tails of its values
    out = {"grade": grade, "check": check, "side": side, "limit": limit, "sigma": sd, "lines": [float(k) for k in sm.P["lines"]],
           "with_rule": rule, "cut_off": S["cut"], "burden_target": float(sm.P["burden_target"]),
           "eggs": {"with": w[use].astype(int).tolist(), "val": sm.egg_val[use].astype(int).tolist(),
                    "grade_n": cnt[use].astype(int).tolist(), "id": use.tolist(),
                    "rate": np.round(cnt[use] / np.maximum(S["n"][use], 1), 5).tolist(),
                    "q": {n: [float(f"{x:.5g}") for x in col] for n, col in zip(("p5", "p50", "p95"), eq[use].T)},
                    "shares": {str(q): np.round(s[use], 5).tolist() for q, s in S["shares"].items()},
                    "gshares": {str(q): np.round(s[use], 5).tolist() for q, s in S["gshares"].items()}},
           "dist": {"edges": np.round(edges, 6).tolist(), "good": sm.rc.grades[good_i] if 0 <= good_i < len(sm.rc.grades) else "good",
                    "good_counts": counts(ok & (sm.rc.label == good_i)), "grade_counts": counts(ok & (sm.rc.label == gi)),
                    "lower": None if c is None or c.lower is None or not np.isfinite(c.lower) else float(c.lower),
                    "upper": None if c is None or c.upper is None or not np.isfinite(c.upper) else float(c.upper)}, "map": None}
    G = sm.grid()
    if G is not None:
        k = float(k) if k is not None and float(k) in S["shares"] else sorted(S["shares"])[len(S["shares"]) // 2]
        band = sm.band(v, S["ok"], S["out_el"], side, limit, sd, k)
        out["grid"] = {"k": k, **G.profile(band, S["ok"], sm.rc.label == gi, sm.P), **G.heat(band, S["ok"], sm.rc.label == gi)}
    pos = sm.positions()
    if pos is not None and len(use):
        k0 = sorted(S["shares"])[len(S["shares"]) // 2]
        cand = use[w[use]] if w[use].any() else use
        e = int(cand[np.argsort(S["shares"][k0][cand])[int(len(cand) * 0.75) if len(cand) > 3 else -1]])   # a clear but typical affected egg
        out["map"] = egg_map(sm, S, grade, e)
        out["map"]["i"] = int(np.searchsorted(use, e))          # its place among the eggs listed above
    return out


def _sig(x: float) -> str:
    return f"{x:.1f}σ" if x >= 0 else f"밖 {abs(x):.1f}σ"


def ladder(sm: Sample, check: str, side: str, grades: list[str], groups: int = 4) -> dict:
    """One item, several grades: which grade shows up as the item's values come closer to the limit.

    Every egg is placed by how near its values come to the limit: the 95th percentile of its
    elements towards the limit (values cut off from the egg's distribution not counted), as a
    distance inside the limit in good sigmas. The eggs are cut into ``groups`` equal groups from
    the farthest to the nearest; per group: the share of its eggs in which each grade occurs."""
    c = sm.checks.get(check)
    sd = sm.sd(check)
    limit = None if c is None else (c.upper if side == "upper" else c.lower)
    if limit is None or sd is None:
        return {"check": check, "note": "no_limit" if limit is None else "no_sigma"}
    v = sm.rc.values(check).astype(np.float64)
    ok = np.isfinite(v)
    keep = ok & ~sm.cut_off(v, side)
    n = np.bincount(sm.egg[ok], minlength=sm.n_eggs).astype(float)
    use = n >= 30
    q = pd.Series(v[keep]).groupby(sm.egg[keep]).quantile(0.95 if side == "upper" else 0.05).reindex(range(sm.n_eggs)).to_numpy()
    depth = (limit - q) / sd if side == "upper" else (q - limit) / sd           # sigmas left to the limit
    use &= np.isfinite(depth)
    if use.sum() < groups * 3:
        return {"check": check, "note": "few_eggs"}
    cuts = np.quantile(depth[use], np.linspace(0, 1, groups + 1))[::-1]          # far ... near
    band = np.clip(np.searchsorted(-cuts[1:-1], -depth, side="left"), 0, groups - 1)
    out = {"check": check, "side": side, "limit": float(limit), "sigma": float(sd), "cuts": np.round(cuts, 3).tolist(),
           "bands": [f"기준까지 {_sig(cuts[i])} ~ {_sig(cuts[i + 1])}" for i in range(groups)],
           "eggs": [int(((band == bi) & use).sum()) for bi in range(groups)], "grades": {}}
    for g in grades:
        cnt, _, _ = sm.grade_eggs(g)
        has = cnt >= 1
        out["grades"][g] = [round(float(has[(band == bi) & use].mean()), 4) if ((band == bi) & use).any() else None for bi in range(groups)]
    lo, hi = (limit - 6 * sd, limit + sd) if side == "upper" else (limit - sd, limit + 6 * sd)
    edges = np.linspace(lo, hi, 57)
    out["dist"] = {"edges": np.round(edges, 6).tolist(), "all": np.histogram(v[ok], edges)[0].tolist()}
    return out
