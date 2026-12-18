"""Monitoring definitions: marginal share per egg, alert level, capture and burden, decisions."""
import json

import numpy as np
import pandas as pd
import pytest

from conftest import write_config
from egg_eval_tool.config import DEFAULTS
from egg_eval_tool.orchestrator.runner import run_job
from egg_eval_tool.pipeline.monitor import Sample, choose, rates
from egg_eval_tool.synthetic import SynthSpec, generate_dataset


def _sample(egg):
    sm = Sample.__new__(Sample)
    sm.P = dict(DEFAULTS["analysis"]["monitor"])
    sm.egg, sm.n_eggs = np.asarray(egg), int(np.max(egg)) + 1
    return sm


def test_only_values_cut_off_from_the_egg_are_left_out():
    rng = np.random.default_rng(3)
    egg = np.repeat([0, 1, 2], 2000)
    v = rng.normal(0, 1, 6000)
    v[rng.choice(2000, 40, replace=False)] += 2.5            # egg 0: moderate values at scattered elements
    far = 2000 + rng.choice(2000, 12, replace=False)
    v[far] = 30.0                                            # egg 1: a few values far from everything else
    tail = 4000 + rng.choice(2000, 120, replace=False)
    v[tail] = rng.uniform(3, 12, 120)                        # egg 2: a tail that leads up to its far values
    cut = _sample(egg).cut_off(v, "upper")
    assert not cut[:2000].any()                              # scattered but joined to the distribution: counted
    assert cut[far].all() and cut[2000:4000].sum() == 12     # abrupt outliers of their own egg: left out
    assert not cut[4000:].any()                              # far values with a bridge before them: counted
    assert not _sample(egg).cut_off(v, "lower").any()        # nothing on the other side


def test_alert_level_follows_the_burden_target():
    rng = np.random.default_rng(5)
    w = np.r_[np.zeros(400, bool), np.ones(60, bool)]
    use = np.ones(460, bool)
    weak = np.r_[rng.uniform(0, 0.02, 400), rng.uniform(0, 0.03, 60)]
    strong = np.r_[rng.uniform(0, 0.02, 400), rng.uniform(0.03, 0.08, 60)]
    P = dict(DEFAULTS["analysis"]["monitor"])
    k, alert = choose({1.0: weak, 2.0: strong}, w, use, P)
    assert k == 2.0
    cap, bur, lift = rates(strong, w, use, alert)
    assert cap == 1.0 and bur <= P["burden_target"] + 0.01 and lift > 3
    assert choose({1.0: np.zeros(460)}, w, use, P) == (None, None)     # nothing near the limit: no definition


@pytest.fixture(scope="module")
def mon_job(tmp_path_factory):
    d = tmp_path_factory.mktemp("mon")
    spec = SynthSpec(n_trays=20, eggs_per_tray=6, elements_per_egg=900, n_checks=110, n_grades=12, seed=5, map_signals=True)
    truth = generate_dataset(d / "data", spec)
    cfg = write_config(d, work={"max_workers": 2, "memory_budget_gb": 4, "state_dir": "./.state", "sampling_trays": 6})
    assert run_job(cfg)["state"] == "completed"
    return d, cfg, truth["map"]


def test_definitions_for_planted_signals(mon_job):
    d, _, mp = mon_job
    m = pd.read_parquet(d / "out" / "results" / "monitor_def.parquet").set_index(["group_grade", "check_code"])
    halo = m.loc[(mp["regional_grade"], mp["halo"])]
    assert halo["type"] == "new" and halo["side"] == "upper" and halo["capture"] > 0.8 and halo["burden"] <= 0.15
    assert halo["share_with"] > 3 * halo["share_without"] and halo["lift"] > 1.5
    ramp = m.loc[(mp["regional_grade"], mp["ramp"])]
    assert ramp["capture"] > ramp["burden"] + 0.2 and 0 < ramp["line_k"] <= 3
    # values at scattered positions stay a candidate; values cut off from the distribution never get here
    assert (mp["isolated_grade"], mp["spike"]) in m.index
    assert m.loc[(mp["isolated_grade"], mp["spike"]), "position"] == "random"
    codes = set(m.index.get_level_values("check_code"))
    assert not {mp["jump"], mp["binary"], mp["sharp"]} & codes
    assert set(m["type"]) <= {"new", "tighten", "other", "mix"}
    info = json.loads((d / "out" / "results" / "results_info.json").read_text())
    assert info["monitor"]["defined"] > 0 and "monitor_def" in info["tables"]


def test_detail_decisions_and_export(mon_job):
    from openpyxl import load_workbook

    from egg_eval_tool.ui.server import App

    d, cfg, mp = mon_job
    app = App(str(cfg))
    mon = app.monitor()
    assert mon["available"] and mon["rows"] and mon["decisions"] == {}
    g, c = mp["regional_grade"], mp["halo"]
    det = app.monitor_detail(g, c)
    row = next(r for r in mon["rows"] if r["group_grade"] == g and r["check_code"] == c)
    E = det["eggs"]
    share, w = np.array(E["shares"][str(row["line_k"])]), np.array(E["with"], bool)
    assert len(share) == len(w) == row["eggs"] and set(E["val"]) <= {0, 1}
    assert abs((share[w] >= row["alert"]).mean() - row["capture"]) < 1e-4      # the card can redo the table's figures
    assert det["map"] and len(det["map"]["x"]) == len(det["map"]["v"]) and sum(det["dist"]["good_counts"]) > 0
    assert len(det["dist"]["good_counts"]) == len(det["dist"]["grade_counts"]) == len(det["dist"]["edges"]) + 1
    mixes = [r for r in mon["rows"] if r["type"] == "mix"]
    for r in mixes[:1]:
        dm = app.monitor_detail(r["group_grade"], r["check_code"])
        x, wm = np.array(dm["eggs"]["index"]), np.array(dm["eggs"]["with"], bool)
        assert dm["mix"] and abs((x[wm] >= r["alert"]).mean() - r["capture"]) < 1e-4
    key = f"{g}|{c}"
    out = app.save_decision({"key": key, "status": "confirmed", "memo": "watch", "type": "new", "side": "upper",
                             "line_k": row["line_k"], "line": row["line"], "alert": row["alert"],
                             "capture": row["capture"], "burden": row["burden"]})
    assert out["decisions"][key]["status"] == "confirmed" and app.monitor()["decisions"][key]["memo"] == "watch"
    with pytest.raises(ValueError):
        app.save_decision({"key": key, "status": "nonsense"})
    wb = load_workbook(app.export_excel()["path"])
    assert "모니터링 정의" in wb.sheetnames and wb["확정 목록"]["C2"].value == "확정"
    assert app.save_decision({"key": key, "status": ""})["decisions"] == {}


def test_ladder_shows_where_a_grade_sets_in(mon_job):
    from egg_eval_tool.ui.server import App

    d, cfg, mp = mon_job
    app = App(str(cfg))
    L = app.item_ladder(mp["halo"], "upper", [mp["regional_grade"], "no_such_grade"])
    r = L["grades"][mp["regional_grade"]]
    assert len(L["bands"]) == len(L["eggs"]) == len(r) == 4 and sum(L["eggs"]) > 0 and L["cuts"] == sorted(L["cuts"], reverse=True)
    assert r[-1] > r[0] + 0.5                          # the eggs whose values come nearest the limit carry the grade
    assert L["grades"]["no_such_grade"] == [0.0, 0.0, 0.0, 0.0] and sum(L["dist"]["all"]) > 0
    with pytest.raises(ValueError):
        app.item_ladder("not_cached_item", "upper", [mp["regional_grade"]])


def test_candidates_without_a_definition_say_why_and_still_open(mon_job, monkeypatch):
    from egg_eval_tool.config import load_job
    from egg_eval_tool.methods.replay import ReplayCache
    from egg_eval_tool.pipeline import monitor
    from egg_eval_tool.pipeline.replay import replay_dir

    d, cfg, mp = mon_job
    job = load_job(cfg)
    sm = monitor.Sample(job, ReplayCache(replay_dir(job)))
    g, c = mp["regional_grade"], mp["halo"]
    assert monitor.define(sm, g, c, 1.0)["note"] == ""
    # lines so close to the limit that nothing lies between them and the limit
    sm.P = {**sm.P, "lines": [1e-9]}
    row = monitor.define(sm, g, c, 1.0)
    assert row["note"] == "no_margin" and np.isnan(row["capture"]) and np.isfinite(row["gap_sigma"]) and row["side"] == "upper"
    # values near the limit in every egg alike: nothing to tell the eggs apart
    sm.P = {**sm.P, "lines": [3.0]}
    monkeypatch.setattr(monitor.Sample, "grade_eggs", lambda self, grade: (np.zeros(self.n_eggs, int), np.arange(self.n_eggs) % 2 == 0, "present"))
    monkeypatch.setattr(monitor.Sample, "shares", lambda self, *a: {**orig(self, *a), "shares": {3.0: np.full(self.n_eggs, 0.02)}, "gshares": {}})
    assert monitor.define(sm, g, c, 1.0)["note"] == "no_split"
    monkeypatch.undo()
    det = monitor.detail(sm, g, c, 1.0)                # the card's data does not depend on a definition
    assert det["eggs"]["shares"] and sum(det["dist"]["grade_counts"]) > 0


orig = __import__("egg_eval_tool.pipeline.monitor", fromlist=["Sample"]).Sample.shares


def test_candidate_slots_go_to_name_families(tmp_path):
    """One family with many branches must not take every slot of a grade."""
    from types import SimpleNamespace

    from egg_eval_tool.pipeline.monitor import family_key, pick_pairs

    assert family_key("aa_bb_cc_dd_ee", 3) == "aa_bb_cc" and family_key("aa_bb", 3) == "aa_bb"
    assert family_key("aa_bb_cc", 3) == family_key("aa_bb_cc_x_y_z", 3)      # the short name heads its branches
    assert family_key("aa_bb_cc_dd", 0) == "aa_bb_cc_dd"                     # off
    big = [f"aa_bb_cc_{i:02d}" for i in range(20)]                           # 20 branches, all stronger than the rest
    rest = [f"k{i}_x_y_z" for i in range(6)]
    names = big + rest
    pd.DataFrame({"group_grade": "g1", "check_code": names, "score": np.linspace(9, 1, len(names)),
                  "theta_shrunk": 1.0}).to_parquet(tmp_path / "meta_assoc.parquet")
    pd.DataFrame({"group_grade": "g1", "check_code": names, "case_type": "case1"}).to_parquet(tmp_path / "case_table.parquet")
    P = dict(DEFAULTS["analysis"]["monitor"], per_grade=5)
    job = SimpleNamespace(config={"analysis": {"monitor": P}})
    got = pick_pairs(job, tmp_path)
    fams = list(dict.fromkeys(got["family"]))
    assert len(fams) == 5 and fams[0] == "aa_bb_cc" and set(fams[1:]) == {f"k{i}_x_y" for i in range(4)}
    mine = got[got["family"] == "aa_bb_cc"]
    assert list(mine["check_code"]) == big[:P["family_keep"]] and (mine["family_n"] == 20).all()
    off = pick_pairs(SimpleNamespace(config={"analysis": {"monitor": dict(P, family_tokens=0)}}), tmp_path)
    assert list(off["check_code"]) == big[:5]                                # families off: the old top-N


def test_family_members_fold_unless_they_flag_other_eggs():
    from egg_eval_tool.pipeline.monitor import fold_families

    n = 200
    w = np.zeros(n, bool); w[:40] = True
    use = np.ones(n, bool)

    def share(idx):
        x = np.zeros(n); x[list(idx)] = 1.0
        return x

    sm = Sample.__new__(Sample)
    sm.P = dict(DEFAULTS["analysis"]["monitor"])
    sm.grade_eggs = lambda g: (w.astype(float), w, "any")
    sm.kept = {("g1", "a_b_c"): (share(range(0, 20)), use),             # flags affected eggs 0..19
               ("g1", "a_b_c_1"): (share(range(2, 20)), use),           # the same eggs, fewer: a duplicate
               ("g1", "a_b_c_2"): (share(range(20, 36)), use),          # other affected eggs: its own candidate
               ("g1", "z_z_z"): (share(range(0, 20)), use)}             # same eggs but another family: untouched
    def row(c, cap, fam):
        return {"group_grade": "g1", "check_code": c, "type": "new", "score": 1.0, "capture": cap, "burden": 0.0,
                "alert": 0.5, "family": fam, "family_of": ""}
    rows = [row("a_b_c_1", 0.45, "a_b_c"), row("a_b_c", 0.5, "a_b_c"), row("a_b_c_2", 0.4, "a_b_c"), row("z_z_z", 0.5, "z_z_z"),
            {**row("a_b_c_3", np.nan, "a_b_c"), "alert": np.nan}]      # no definition: nothing says it differs
    fold_families(sm, rows)
    by = {r["check_code"]: r for r in rows}
    assert by["a_b_c"]["family_of"] == "" and by["z_z_z"]["family_of"] == ""
    assert by["a_b_c_1"]["family_of"] == "a_b_c" and by["a_b_c_1"]["family_new"] == 0.0
    assert by["a_b_c_2"]["family_of"] == "" and by["a_b_c_2"]["family_new"] == pytest.approx(0.4)
    assert by["a_b_c_3"]["family_of"] == "a_b_c"


def test_near_copies_fold_in_a_full_run(tmp_path):
    d = tmp_path
    spec = SynthSpec(n_trays=20, eggs_per_tray=6, elements_per_egg=900, n_checks=110, n_grades=12, seed=5, map_signals=True, siblings=2)
    truth = generate_dataset(d / "data", spec)
    cfg = write_config(d, work={"max_workers": 2, "memory_budget_gb": 4, "state_dir": "./.state", "sampling_trays": 6},
                       analysis={"monitor": {"family_tokens": 2}})
    assert run_job(cfg)["state"] == "completed"
    df = pd.read_parquet(d / "out" / "results" / "monitor_def.parquet")
    sib = truth["siblings"]
    fam = df[df["family_n"] > 1]
    assert len(fam), "no family with more than one passing member"
    folded = df[df["family_of"] != ""]
    assert len(folded) and (folded["family_new"].fillna(0) < 0.15).all()
    for r in folded.itertuples():                                   # folded under a member of its own family
        assert r.family_of.split("_v")[0] == r.check_code.split("_v")[0]
        assert r.check_code in sib or r.family_of in sib
    lead = df[(df["type"] != "mix") & (df["family_of"] == "")]
    assert not lead.duplicated(["group_grade", "type", "family"]).any()     # copies never show twice on their own
    for m in df[df["type"] == "mix"].itertuples():                  # and never get mixed with each other
        parts = [p.split("_v")[0] for p in m.check_code.split(" + ")]
        assert len(parts) == len(set(parts))


def test_grade_card_data(mon_job):
    """The reference card: gate items with their affected eggs, place, weekly spread, tray shares, gate outlines."""
    from egg_eval_tool.pipeline.gradecard import gate_shapes
    from egg_eval_tool.ui.server import App

    d, cfg, _ = mon_job
    res = d / "out" / "results"
    card = json.loads((res / "grade_card.json").read_text())
    assert card["cells"] and card["mask"] and card["grades"]
    tray = pd.read_parquet(res / "grade_tray.parquet")
    assert (tray.groupby("tray_id")["n"].sum() == tray.groupby("tray_id")["total"].first()).all()
    app = App(str(cfg))
    g = next(k for k, v in card["grades"].items() if v["gates"] and any(x["reps"] for x in v["gates"]))
    info = app.grade_info(g)
    c = info["card"]
    assert 0 < c["eggs_with"] <= c["eggs"] and 0 <= c["stopped"] <= 1
    assert len(c["place"]) == len(info["mask"]) and max(c["place"]) == 9
    gate = next(x for x in c["gates"] if x["reps"])
    assert gate["n"] >= gate["reps"][0]["n"] > 0 and set(gate["reps"][0]["cells"]) <= set(info["mask"])
    assert [r["n"] for r in gate["reps"]] == sorted((r["n"] for r in gate["reps"]), reverse=True)
    assert sum(x["n"] for x in c["gates"]) <= c["elements"]
    assert all(b[1] <= b[2] <= b[3] for b in c["band"]) and c["band"]
    assert info["trays"] and info["tray_span"][2] == tray["tray_id"].nunique()
    sh = gate["shape"]
    assert sh and len(sh["x"]) == len(sh["good"]) == len(sh["grade"]) and max(sh["good"]) == 1.0 and sh["room"]
    assert all(0 <= v <= 1 for v in sh["room"].values())
    assert app.grade_info(g) is not None and app.grade_info("no_such_grade")["card"] == {}
    # outlines are densities: a wide bin holding as many elements as a narrow one must come out lower
    shp = gate_shapes({"edges": [0, 1, 2, 6], "counts": {"ok": [0, 10, 10, 10, 0], "bad": [0, 0, 0, 4, 0]}, "good_grade": "ok", "grade": "bad",
                       "lower": None, "upper": 5.0, "sigma_good": 1.0})
    assert shp["good"] == [1.0, 1.0, 0.25] and shp["room"]["upper"] == pytest.approx(1 / 3, abs=1e-4)


def test_try_a_definition_on_another_grade_and_item_grades(mon_job):
    from egg_eval_tool.ui.server import App

    d, cfg, _ = mon_job
    app = App(str(cfg))
    rows = [r for r in app.monitor()["rows"] if r["type"] != "mix" and r.get("capture") is not None]
    r = rows[0]
    same = app.monitor_try(r["group_grade"], r["check_code"], r["side"])          # the pair's own default comes back
    assert same["capture"] == pytest.approx(r["capture"], abs=1e-4) and same["line_k"] == r["line_k"]
    other = next(g for g in sorted({x["group_grade"] for x in rows}) if g != r["group_grade"])
    t = app.monitor_try(other, r["check_code"], r["side"])
    assert t["group_grade"] == other and (t["capture"] is None or 0 <= t["capture"] <= 1) and (t["capture"] is not None or t["note"])
    assert not any(k[0] == other and k[1] == r["check_code"] for k in app._mon.kept) or (other, r["check_code"]) in {(x["group_grade"], x["check_code"]) for x in rows}
    with pytest.raises(ValueError):
        app.monitor_try(other, "no_such_item", "upper")
    gs = app.item_grades(r["check_code"])
    assert r["group_grade"] in [x["grade"] for x in gs]
    assert [x["score"] for x in gs] == sorted((x["score"] for x in gs), reverse=True)
    assert app.item_grades("no_such_item") == []


def test_per_egg_quantiles_match_the_grouped_ones():
    rng = np.random.default_rng(1)
    for egg in (np.repeat(np.arange(60), 400), rng.permutation(np.sort(rng.integers(0, 60, 24000)))):
        v = rng.normal(0, 1, len(egg))
        v[rng.random(len(egg)) < 0.03] = np.nan
        v[egg == 7] = np.nan                                           # an egg with nothing measured
        sm = _sample(egg)
        got = sm.egg_quantiles(v, (0.16, 0.5, 0.84))
        ref = pd.Series(v).groupby(egg).quantile([0.16, 0.5, 0.84]).unstack().reindex(range(60)).to_numpy()
        assert np.allclose(got, ref, equal_nan=True, atol=1e-12) and np.isnan(got[7]).all()


def test_lookup_tables_give_what_the_tray_files_give(mon_job):
    """One pair's distribution and weekly effects come from tables the aggregation wrote, not from a scan."""
    from egg_eval_tool.ui.server import App

    d, cfg, _ = mon_job
    app = App(str(cfg))
    res = app.src.results_dir
    assert (res / "stats_total.parquet").exists() and (res / "trend_weekly.parquet").exists()
    meta, _ = app.src.table("meta_assoc")
    pick = meta.sample(8, random_state=1)[["group_grade", "check_code"]].astype(str).to_numpy().tolist()
    fast = [(app.src.distribution(g, c), app.src.trend(g, c)) for g, c in pick]
    hidden = [(res / f"{n}.parquet", res / f"{n}.parquet.off") for n in ("stats_total", "trend_weekly")]
    for a, b in hidden:
        a.rename(b)
    try:
        slow = [(app.src.distribution(g, c), app.src.trend(g, c)) for g, c in pick]
    finally:
        for a, b in hidden:
            b.rename(a)
    assert any(f[1] for f in fast)
    for (fd, ft), (sd, st) in zip(fast, slow):
        assert (fd is None) == (sd is None)
        if fd is not None:
            assert fd["counts"] == sd["counts"] and fd["edges"] == sd["edges"]
        assert [x["label"] for x in ft] == [x["label"] for x in st] and [x["n"] for x in ft] == [x["n"] for x in st]
        assert np.allclose([x["effect"] for x in ft], [x["effect"] for x in st], atol=1e-5)
        assert np.allclose([x["se"] for x in ft], [x["se"] for x in st], atol=1e-5)


def test_cards_are_stored_warmed_and_served_compressed(mon_job):
    import gzip
    import time
    import urllib.request

    from egg_eval_tool.export.cards import card_read
    from egg_eval_tool.ui.server import make_server

    d, cfg, _ = mon_job
    httpd, app = make_server(str(cfg), "127.0.0.1", 0)
    import threading
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    try:
        info = json.loads((d / "out" / "results" / "results_info.json").read_text())
        assert info["s7"]["cards_first"] > 0                               # the grades' opening cards were written by S7
        rows = [r for r in app.monitor()["rows"] if r.get("capture") is not None and r["type"] != "mix"]
        by: dict = {}
        for r in rows:
            by.setdefault(r["group_grade"], []).append(r)
        g = max(by, key=lambda k: len(by[k]))
        assert len(by[g]) >= 2
        tag = app._detail_tag()
        stored = [r for r in by[g] if card_read(app.job, tag, g, r["check_code"]) is not None]
        assert stored                                                      # at least the grade's best candidate
        fresh = next(r for r in by[g] if r not in stored) if len(stored) < len(by[g]) else None
        r0 = stored[0]
        url = f"{base}/api/monitor_detail?grade={g}&check={r0['check_code']}"
        req = urllib.request.Request(url, headers={"Accept-Encoding": "gzip"})
        with urllib.request.urlopen(req) as resp:
            assert resp.headers["Content-Encoding"] == "gzip"
            got = json.loads(gzip.decompress(resp.read()))
        with urllib.request.urlopen(url) as resp:                          # a client that does not take gzip
            assert resp.headers.get("Content-Encoding") is None and json.loads(resp.read()) == got
        want = json.loads(json.dumps(app.monitor_detail(g, r0["check_code"])))
        assert got["eggs"]["shares"] == want["eggs"]["shares"] and got["dist"] == want["dist"] and got["limit"] == want["limit"]
        if fresh is not None:                                              # opening one card prepares the grade's others
            c = fresh["check_code"]
            deadline = time.time() + 60
            while time.time() < deadline and card_read(app.job, tag, g, c) is None:
                time.sleep(0.2)
            assert card_read(app.job, tag, g, c) is not None
            with urllib.request.urlopen(f"{base}/api/monitor_detail?grade={g}&check={c}&pre=1") as resp:
                assert resp.status == 200 and json.loads(resp.read())["check"] == c
        # asked ahead for a card that is not ready: nothing is sent, and nothing is computed in the request
        other = next(k for k in by if k != g)
        c2 = by[other][-1]["check_code"]
        if card_read(app.job, tag, other, c2) is None:
            with urllib.request.urlopen(f"{base}/api/monitor_detail?grade={other}&check={c2}&pre=1") as resp:
                assert resp.status == 204 and resp.read() == b""
    finally:
        httpd.shutdown()


def test_card_places_every_egg_and_any_egg_can_be_put_on_the_map(mon_job):
    """The egg scatter: per egg the median and both tails of its values and its share of the grade;
    the map of any of those eggs on request."""
    import urllib.error
    import urllib.request

    from egg_eval_tool.pipeline.monitor import egg_detail
    from egg_eval_tool.ui.server import make_server

    d, cfg, mp = mon_job
    httpd, app = make_server(str(cfg), "127.0.0.1", 0)
    import threading
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    try:
        g, c = mp["regional_grade"], mp["halo"]
        det = app.monitor_detail(g, c)
        E = det["eggs"]
        n = len(E["with"])
        q = {k: np.array(v, float) for k, v in E["q"].items()}
        assert set(q) == {"p5", "p50", "p95"} and all(len(v) == n for v in q.values()) and len(E["rate"]) == len(E["id"]) == n
        assert (q["p5"] <= q["p50"] + 1e-9).all() and (q["p50"] <= q["p95"] + 1e-9).all()
        rate, cnt = np.array(E["rate"]), np.array(E["grade_n"])
        assert ((rate > 0) == (cnt > 0)).all() and rate.max() <= 1
        # the quantiles are those of the egg's own values: checked against the map of the egg the card carries
        m = det["map"]
        i = m["i"]
        assert E["id"][i] == m["egg"] and m["tray"] and m["no"] >= 1
        v = np.array([x for x in m["v"] if x is not None])
        assert np.allclose([q[k][i] for k in ("p5", "p50", "p95")], np.quantile(v, [0.05, 0.5, 0.95]), rtol=2e-4)
        # another egg: the same shape, its own values; its share of the grade is the one listed for it
        j = int(np.argmax(rate)) if int(np.argmax(rate)) != i else (i + 1) % n
        with urllib.request.urlopen(f"{base}/api/monitor_egg?grade={g}&check={c}&egg={E['id'][j]}") as resp:
            other = json.loads(resp.read())
        assert other["egg"] == E["id"][j] and len(other["x"]) == len(other["v"]) == len(other["grade"]) == len(other["cut"])
        ov = np.array([x for x in other["v"] if x is not None])
        assert np.isclose(q["p50"][j], np.median(ov), rtol=2e-4) and sum(other["grade"]) == cnt[j]
        assert ("grid" in other) == ("grid" in m)
        for bad in (-1, 10 ** 9):
            with pytest.raises(urllib.error.HTTPError) as err:
                urllib.request.urlopen(f"{base}/api/monitor_egg?grade={g}&check={c}&egg={bad}")
            assert err.value.code == 400
        sm = app._mon_sample()
        with pytest.raises(ValueError):
            egg_detail(sm, g, c, 1.0, sm.n_eggs)
        mixes = [r for r in app.monitor()["rows"] if r["type"] == "mix"]
        for r in mixes[:1]:                                      # a mixed definition has no single item to draw
            with pytest.raises(ValueError):
                app.monitor_egg(r["group_grade"], r["check_code"], 0)
    finally:
        httpd.shutdown()


def test_stored_cards_of_an_older_shape_are_not_served(mon_job, monkeypatch):
    from egg_eval_tool.export import cards

    from egg_eval_tool.config import load_job

    d, cfg, _ = mon_job
    job = load_job(cfg)
    tag = cards.card_tag(job)
    monkeypatch.setattr(cards, "CARD_FORMAT", cards.CARD_FORMAT + 1)
    assert cards.card_tag(job) != tag


def test_several_eggs_laid_over_one_another(mon_job):
    """The overlay of picked eggs counts, place by place, what the single maps of those eggs show."""
    import urllib.error
    import urllib.request

    from egg_eval_tool.pipeline.monitor import OVERLAY_MAPS
    from egg_eval_tool.ui.server import make_server

    d, cfg, mp = mon_job
    httpd, app = make_server(str(cfg), "127.0.0.1", 0)
    import threading
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"

    def post(body):
        req = urllib.request.Request(f"{base}/api/monitor_eggs", data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req) as resp:
            return json.loads(resp.read())

    try:
        g, c = mp["regional_grade"], mp["halo"]
        det = app.monitor_detail(g, c)
        ids = det["eggs"]["id"]
        rate = np.array(det["eggs"]["rate"])
        pick = [ids[i] for i in np.argsort(-rate)[:12]]
        ov = post({"grade": g, "check": c, "eggs": pick, "maps": pick})
        assert ov["n"] == 12 and len(ov["maps"]) == OVERLAY_MAPS and [m["egg"] for m in ov["maps"]] == pick[:OVERLAY_MAPS]
        m = len(ov["x"])
        assert all(len(ov[f]) == m for f in ("y", "meas", "grade", "beyond", "cut")) and set(ov["marg"]) == {str(float(k)) for k in det["lines"]}
        # rebuilt from the twelve single maps
        up, limit, sd = det["side"] == "upper", det["limit"], det["sigma"]
        want = {f: {} for f in ("meas", "grade", "beyond", "cut", "marg")}
        k0 = det["lines"][len(det["lines"]) // 2]
        line = limit - k0 * sd if up else limit + k0 * sd
        for e in pick:
            one = app.monitor_egg(g, c, e)
            for x, y, v, gr, ct in zip(one["x"], one["y"], one["v"], one["grade"], one["cut"]):
                p = (x, y)
                want["grade"][p] = want["grade"].get(p, 0) + gr
                if v is None:
                    continue
                want["meas"][p] = want["meas"].get(p, 0) + 1
                beyond = v >= limit if up else v <= limit
                want["beyond"][p] = want["beyond"].get(p, 0) + int(beyond)
                want["cut"][p] = want["cut"].get(p, 0) + int(bool(ct) and not beyond)
                want["marg"][p] = want["marg"].get(p, 0) + int(not beyond and not ct and (v >= line if up else v <= line))
        got = {f: dict(zip(zip(ov["x"], ov["y"]), ov[f] if f != "marg" else ov["marg"][str(float(k0))])) for f in want}
        for f in want:
            # values within a rounding step of the line or the limit may fall on either side
            diff = sum(abs(got[f].get(p, 0) - n) for p, n in want[f].items())
            assert diff <= max(2, 0.002 * sum(want["meas"].values())), f
        assert sum(ov["meas"]) == sum(want["meas"].values()) and sum(ov["grade"]) == sum(want["grade"].values())
        assert max(ov["meas"]) <= 12 and ("grid" in ov) == ("grid" in det["map"])
        assert len(post({"grade": g, "check": c, "eggs": pick[:3]})["maps"]) == 0          # no single maps unless asked for
        for bad in ({"grade": g, "check": c, "eggs": []}, {"grade": g, "check": c, "eggs": [10 ** 9]}, {"grade": g, "check": c}):
            with pytest.raises(urllib.error.HTTPError) as err:
                post(bad)
            assert err.value.code == 400
    finally:
        httpd.shutdown()
