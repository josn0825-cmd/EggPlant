"""M2: S3-S6 statistics, weekly compaction, result tables, Excel (spec 5.9, 5.10, 5.13, 5.16, 10.1)."""
import numpy as np
import pandas as pd
import pytest

from egg_eval_tool.config import load_job
from egg_eval_tool.methods.meta import ash, pooled_auc, reml_hksj
from egg_eval_tool.orchestrator.runner import run_job
from egg_eval_tool.pipeline.aggregate import run_aggregate
from egg_eval_tool.pipeline.stages import S2
from egg_eval_tool.pipeline.statsio import load_stats, sum_stats, weekly_index
from egg_eval_tool.schemas import check_schema
from egg_eval_tool.state import FileStateStore

from conftest import write_config

# BCG vaccine trials (13 studies): tpos, tneg, cpos, cneg
BCG = [(4, 119, 11, 128), (6, 300, 29, 274), (3, 228, 11, 209), (62, 13536, 248, 12619), (33, 5036, 47, 5761),
       (180, 1361, 372, 1079), (8, 2537, 10, 619), (505, 87886, 499, 87892), (29, 7470, 45, 7232),
       (17, 1699, 65, 1600), (186, 50448, 141, 27197), (5, 2493, 3, 2338), (27, 16886, 29, 17825)]


def test_reml_matches_reference_bcg():
    a, b, c, d = np.array(BCG, float).T
    yi = np.log((a / (a + b)) / (c / (c + d)))
    vi = 1 / a - 1 / (a + b) + 1 / c - 1 / (c + d)
    r = reml_hksj(yi, vi, np.array([0]))
    assert r.tau2[0] == pytest.approx(0.3132, abs=2e-3)     # REML reference value
    assert r.theta[0] == pytest.approx(-0.7145, abs=2e-3)
    assert r.ci_lo[0] < r.theta[0] < r.ci_hi[0] and r.k[0] == 13


def test_reml_segments_and_single_study():
    y = np.array([0.5, 0.52, 0.48, -0.2])
    v = np.array([0.01, 0.01, 0.01, 0.04])
    r = reml_hksj(y, v, np.array([0, 3]))
    assert r.theta[0] == pytest.approx(0.5, abs=1e-6) and r.tau2[0] == 0
    assert r.k.tolist() == [3, 1] and r.theta[1] == pytest.approx(-0.2) and r.tau2[1] == 0


def test_ash_shrinks_noisy_big_effect_below_precise_one():
    rng = np.random.default_rng(1)
    b = np.r_[rng.normal(0, 0.05, 2000), 0.9, 0.3]
    s = np.r_[np.full(2000, 0.05), 0.6, 0.03]       # tiny-sample fake effect vs well measured effect
    r = ash(b, s)
    assert abs(r.post_mean[-2]) < abs(r.post_mean[-1])
    assert r.lfsr[-1] < 0.01 and r.lfsr[-2] > 0.05
    assert np.mean(r.lfsr[:2000] < 0.05) < 0.02


def test_pooled_auc_from_histograms():
    auc, n1, n0 = pooled_auc(np.array([[0, 0, 10]]), np.array([[10, 0, 0]]))
    assert auc[0] == 1.0 and n1[0] == 10 and n0[0] == 10
    auc, *_ = pooled_auc(np.array([[5, 5]]), np.array([[5, 5]]))
    assert auc[0] == pytest.approx(0.5)


@pytest.fixture
def aggregated(job_dir):
    d, truth = job_dir
    cfg = write_config(d, analysis={"rare_grade": {"min_n_unit": 10, "min_units_meta": 4, "min_n_total": 30}},
                       work={"aggregate_after_s2": False})
    st = run_job(cfg)
    assert st["state"] == "completed"
    job = load_job(cfg)
    store = FileStateStore(job.state_dir)
    ids = store.list_done(S2)
    before = sum_stats(load_stats(store, ids))
    info = run_aggregate(job)
    return d, truth, job, store, ids, before, info


def test_aggregate_tables_and_planted_signals(aggregated):
    d, truth, job, store, ids, _, info = aggregated
    res = d / "out" / "results"
    for name in ("meta_assoc", "case_table", "importance", "first_fail_share"):
        assert not check_schema(name, pd.read_parquet(res / f"{name}.parquet")), name
    m = pd.read_parquet(res / "meta_assoc.parquet")
    assert set(m["path"]) <= {"meta", "pooled", "insufficient"} and info["scored"] > 0
    sig = truth["signal"]
    row = m[(m.group_grade == sig["grade"]) & (m.check_code == sig["check"])].iloc[0]
    assert row["theta_shrunk"] < 0 and row["score"] > 0
    # the planted signal leads its grade among non-gate checks
    grade_rows = m[(m.group_grade == sig["grade"]) & ~m["known_here"].astype(bool) & ~m["known_elsewhere"].astype(bool)]
    assert grade_rows.sort_values("score", ascending=False).iloc[0]["check_code"] == sig["check"]
    cases = pd.read_parquet(res / "case_table.parquet")
    assert ((cases.group_grade == sig["grade"]) & (cases.check_code == sig["check"]) & (cases.case_type == "case3")).any()
    two = truth["two_sided"]
    t = m[m.check_code == two["check"]].set_index("group_grade")["theta_shrunk"]
    assert t[two["high_grade"]] > 0 > t[two["low_grade"]]
    rare = m[m.group_grade == truth["rare_grade"]]
    assert (rare["score"] == 0).all()                      # tiny grade never ranks on noise
    imp = pd.read_parquet(res / "importance.parquet")
    assert imp["importance_volume"].is_monotonic_decreasing
    ffs = pd.read_parquet(res / "first_fail_share.parquet")
    assert np.allclose(ffs.groupby("group_grade")["share"].sum(), 1)


def test_weekly_compaction_keeps_totals_and_done_state(aggregated):
    d, truth, job, store, ids, before, info = aggregated
    idx = weekly_index(store)
    assert idx and info["weeks_merged"]
    compacted = [u for w in idx.values() for u in w]
    for u in compacted:
        assert not (store.unit_dir(u, S2) / "unit_stats.parquet").exists()
    assert sorted(store.list_done(S2)) == sorted(ids)      # trays stay DONE after their stats file moved
    after = sum_stats(load_stats(store, ids))
    k = ["stage_code", "group_grade", "check_code"]
    x = before.set_index(k).sort_index()
    y = after.set_index(k).sort_index()
    for col in ("n", "n_margin_low", "n_margin_high"):
        assert (x[col] == y[col]).all()
    assert np.allclose(x["sum"], y["sum"])
    assert [sum(c) for c in x["hist_cnt"]] == [sum(c) for c in y["hist_cnt"]]
    again = run_aggregate(job)                              # idempotent rerun on compacted data
    assert again["pairs"] == info["pairs"] and again["scored"] == info["scored"]


def test_ui_prefers_real_tables_and_excel(aggregated):
    from egg_eval_tool.export.excel import export_excel
    from egg_eval_tool.ui.server import App

    d, truth, job, *_ = aggregated
    app = App(str(d / "job.yaml"))
    assert app.table("meta_assoc", {})["source"] == "result"
    assert app.table("criteria_proposal", {})["source"] == "fixture"   # S7 is M3
    p = export_excel(job)
    sheets = pd.ExcelFile(p).sheet_names
    for s in ("README", "등급요약", "CASE1", "CASE3", "판정기여율", "CASE1_약함"):
        assert s in sheets


def test_tray_without_gate_failures_does_not_break_s3(tmp_path):
    """A tray with no gate failure writes an empty first_fail table; mixing it in must keep numbers numeric."""
    from egg_eval_tool.pipeline.aggregate import first_fail_share
    from egg_eval_tool.pipeline.statsio import load_table
    from egg_eval_tool.pipeline.stages import S2
    from egg_eval_tool.state import FileStateStore

    st = FileStateStore(tmp_path)
    rows = {"t1": [("t1", "g0010", "check_0001", 5)], "t2": [], "t3": [("t3", "g0010", "check_0001", 3)],
            "t4": [("t4", "g0010", "check_0001", 9), ("t4", "g0010", "check_0002", 1)]}
    for u, r in rows.items():
        d = st.unit_dir(u, S2)
        d.mkdir(parents=True)
        pd.DataFrame(r, columns=["tray_id", "group_grade", "gate_check_code", "n_first_fail"]).to_parquet(d / "first_fail.parquet")
    ff = load_table(st, list(rows), "first_fail")
    assert ff["n_first_fail"].dtype.kind in "iu"
    ff_obj = ff.astype({"n_first_fail": object})          # older committed trays may still give object columns
    out = first_fail_share(ff_obj, {"t1": "2025-W01", "t2": "2025-W02", "t3": "2025-W03", "t4": "2025-W04"})
    assert np.isfinite(out["trend_slope"]).all() and abs(out["share"].groupby(out["group_grade"]).sum().iloc[0] - 1) < 1e-9


def test_margin_band_weights_follow_distance():
    """score C weights elements by closeness to the limit: 1 at the limit, 0 at the band's inner edge,
    nothing beyond the limit (failing side) or deeper inside."""
    from egg_eval_tool.adapters.base import CheckMeta
    from egg_eval_tool.pipeline.aggregate import _band_weights

    c = CheckMeta("c", 1, "s", "below", True, False, None, "g0010", None, 10.0, "u")   # upper limit 10, sigma 1, k 2
    edges = [6.0, 7.0, 8.0, 8.5, 9.0, 9.5, 10.0, 11.0]
    w = _band_weights(c, edges, 1.0, 2.0, 5.0, 12.0)
    # bins: [5,6) [6,7) [7,8) [8,8.5) [8.5,9) [9,9.5) [9.5,10) [10,11) [11,12]
    assert w[0] == w[1] == w[2] == 0 and w[7] == 0 and w[8] == 0            # outside the band
    assert w[3] < w[4] < w[5] < w[6]                                         # closer to the limit -> heavier
    assert abs(w[3] - 0.125) < 1e-9 and abs(w[6] - 0.875) < 1e-9             # average of the linear weight
    lower = CheckMeta("d", 1, "s", "above", True, False, None, "g0010", 0.0, None, "u")
    wl = _band_weights(lower, [-1.0, 0.0, 0.5, 1.0, 2.0, 3.0], 1.0, 2.0, -2.0, 4.0)
    assert wl[0] == wl[1] == 0 and wl[2] > wl[3] > wl[4] > 0 and wl[5] == 0 and wl[6] == 0


def test_first_fail_trend_ignores_sparse_weeks():
    """A rising share over well-filled weeks is detected; weeks with 1-2 failures do not steer the line."""
    from egg_eval_tool.pipeline.aggregate import first_fail_share

    rows, week = [], {}
    for w in range(8):
        t = f"t{w}"
        week[t] = f"2025-W{w + 1:02d}"
        a = 20 + 5 * w                         # check A's share rises week by week
        rows += [(t, "g1", "A", a), (t, "g1", "B", 100 - a)]
    rows += [("tx", "g1", "A", 0), ("tx", "g1", "B", 1)]   # a sparse week (one failure, share 0 for A)
    week["tx"] = "2025-W09"
    ff = pd.DataFrame(rows, columns=["tray_id", "group_grade", "gate_check_code", "n_first_fail"])
    out = first_fail_share(ff, week).set_index("gate_check_code")
    assert out.loc["A", "trend_slope"] > 0.04 and out.loc["A", "trend_z"] > 2 and out.loc["A", "trend_weeks"] == 8
    few = first_fail_share(ff[ff["tray_id"].isin(["t0", "t1", "t2"])], week)   # fewer than 4 usable weeks
    assert (few["trend_slope"] == 0).all() and (few["trend_weeks"] == 0).all()


def test_split_groups_keep_validation_trays():
    from egg_eval_tool.pipeline.validate import split_groups

    parts = split_groups(list(range(40)), 10, 0.7, min_val=3)
    assert len(parts) == 4 and all(len(v) >= 3 for _, v in parts)
    small = split_groups(list(range(6)), 10, 0.7, min_val=3)
    assert len(small) == 1 and len(small[0][1]) == 3
