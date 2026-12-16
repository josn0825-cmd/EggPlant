"""Public result table schemas (spec section 6). Required columns must not be removed or renamed."""
from __future__ import annotations

import pandas as pd

SCHEMAS: dict[str, list[str]] = {
    "unit_stats": ["tray_id", "stage_code", "group_grade", "check_code", "n", "n_null", "n_reached", "sum",
                   "sumsq", "min", "max", "hist_idx", "hist_cnt", "n_out_low", "n_out_high", "n_margin_low",
                   "n_margin_high", "bin_edges_version"],
    "unit_assoc": ["tray_id", "stage_code", "group_grade", "check_code", "r", "n", "n_eff", "mean_diff",
                   "effect_size", "egg_sign_consistency", "coverage", "extra_json"],
    "meta_assoc": ["group_grade", "stage_code", "check_code", "path", "n_units_present", "n_total", "n_eff_total",
                   "r_meta", "ci_lo", "ci_hi", "sign_consistency", "sig_unit_ratio", "heterogeneity", "drift_slope",
                   "coverage", "known_here", "known_elsewhere", "known_grades", "margin_sigma", "score",
                   "score_C", "theta_shrunk", "lfsr", "pi_stability", "tau2", "i2", "data_margin_edge"],
    "case_table": ["group_grade", "stage_code", "check_code", "case_type", "two_sided_dir",
                   "opposite_across_grades", "evidence_json"],
    "criteria_proposal": ["group_grade", "stage_code", "check_code", "direction", "cur_lower", "cur_upper",
                          "prop_lower", "prop_upper", "auc", "recall", "false_alarm", "ci_lo", "ci_hi", "target",
                          "operating_point", "decision"],
    "validation": ["group_grade", "stage_code", "check_code", "split_group", "recall", "false_alarm", "stability",
                   "decision"],
    "first_fail_share": ["group_grade", "gate_check_code", "n_first_fail", "share", "trend_slope"],
    "grade_impact": ["proposal_id", "changed_checks_json", "grade_code", "cur_value", "new_value", "delta",
                     "target_type", "target_value", "status", "side_effect"],
    "sweet_spot": ["scenario_id", "targets_json", "checks_json", "feasible", "region_json", "best_point_json",
                   "violation_sum", "conflict_pairs_json"],
    # supporting tables (additional, allowed by spec 6)
    "importance": ["check_code", "importance_volume", "importance_critical", "best_grade", "case_type",
                   "redundancy_cluster_id"],
    "tradeoff": ["scenario_id", "check_1", "t1", "check_2", "t2", "grade_code", "metric", "value"],
}

CASE_TYPES = ("case1", "case2", "case3", "case1_weak", "screened")


def check_schema(name: str, df: pd.DataFrame) -> list[str]:
    """Return the list of missing required columns (empty when valid)."""
    return [c for c in SCHEMAS[name] if c not in df.columns]
