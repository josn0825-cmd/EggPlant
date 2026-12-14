import numpy as np
import pandas as pd

from egg_eval_tool.adapters import CheckMeta
from egg_eval_tool.methods.association import UnitContext, anova_icc, compute_unit, reach_mask


def _frame(n_eggs=4, per=50, seed=0):
    rng = np.random.default_rng(seed)
    n = n_eggs * per
    grade = np.where(rng.random(n) < 0.2, "g2", "g1")
    x = rng.normal(0, 1, n) + (grade == "g2") * 0.8
    x[::17] = np.nan
    return pd.DataFrame({"tray_id": "t", "egg_id": np.repeat([f"e{i}" for i in range(n_eggs)], per),
                         "element_id": np.arange(n), "grade_code": grade, "c1": x.astype(np.float32),
                         "gate": rng.normal(0, 1, n).astype(np.float32)})


def _ctx():
    c1 = CheckMeta("c1", 2, "s", "range", False, False, lower=-3.0, upper=3.0)
    gate = CheckMeta("gate", 1, "s", "below", True, False, grade_code="g3", upper=99.0)
    return UnitContext(checks=[c1], gate_checks=[gate], good_grade="g1", bin_edges={"c1": np.linspace(-3, 3, 13)},
                       sigma_good={"c1": 1.0}, stage_reach={}, k_sigma=2.0, bin_edges_version="v")


def test_stats_match_raw_and_auc_bruteforce():
    f = _frame()
    out = compute_unit(f, f["grade_code"], _ctx(), "t")
    st = out["unit_stats"].set_index("group_grade")
    for g in ("g1", "g2"):
        v = f.loc[f["grade_code"] == g, "c1"].dropna().to_numpy(np.float64)
        assert st.loc[g, "n"] == len(v)
        assert np.isclose(st.loc[g, "sum"], v.sum())
        assert np.isclose(st.loc[g, "sumsq"], (v * v).sum())
        assert sum(st.loc[g, "hist_cnt"]) == len(v)
    a = out["unit_assoc"].iloc[0]
    x1 = f.loc[f["grade_code"] == "g2", "c1"].dropna().to_numpy()
    x0 = f.loc[f["grade_code"] == "g1", "c1"].dropna().to_numpy()
    auc = ((x1[:, None] > x0[None, :]).sum() + 0.5 * (x1[:, None] == x0[None, :]).sum()) / (len(x1) * len(x0))
    assert np.isclose(a["auc"], auc)
    assert np.isclose(a["effect_size"], 2 * auc - 1)
    assert a["effect_size"] > 0.2 and a["se"] > 0 and a["n_eff"] <= a["n"] + 1e-9


def test_reach_mask_early_stop():
    c = CheckMeta("c", 10, "late", "range", False, False, lower=0.0, upper=1.0)
    fail_order = np.array([5, 5, np.iinfo(np.int64).max, 20])
    fail_stage = np.array(["early", "full", "__none__", "early"], dtype=object)
    stage_reach = {"early": {"late": False}, "full": {"late": True}}
    assert reach_mask(c, fail_order, fail_stage, stage_reach).tolist() == [False, True, True, True]


def test_icc_detects_clustering():
    rng = np.random.default_rng(1)
    m = np.full(10, 40.0)
    eff = rng.normal(0, 1, 10)
    vals = [rng.normal(e, 0.5, 40) for e in eff]
    s = np.array([v.sum() for v in vals])
    q = np.array([(v * v).sum() for v in vals])
    assert anova_icc(m, s, q) > 0.5
    flat = [rng.normal(0, 1, 40) for _ in range(10)]
    assert anova_icc(m, np.array([v.sum() for v in flat]), np.array([(v * v).sum() for v in flat])) < 0.1
