import numpy as np
import pandas as pd

from egg_eval_tool.methods.sweetspot import search


def _grid():
    rows = []
    for t in np.linspace(0, 1, 11):
        for g, v in (("gA", 1.0 - 0.5 * t), ("gB", 0.2 + 0.3 * t), ("gG", 0.9 - 0.1 * (t - 0.3) ** 2)):
            rows.append({"scenario_id": "s", "check_1": "c", "t1": float(t), "check_2": None, "t2": np.nan,
                         "grade_code": g, "metric": "ratio", "value": float(v)})
    return pd.DataFrame(rows)


def test_max_good_picks_highest_good_ratio_inside_feasible_region():
    tg = [{"group_grade": "gA", "type": "ratio", "value": 0.85}, {"group_grade": "gB", "type": "ratio", "value": 0.5}]
    c = search(_grid(), "s", tg, hold=None, good_grade="gG", objective="center")
    m = search(_grid(), "s", tg, hold=None, good_grade="gG", objective="max_good")
    assert c.feasible and m.feasible
    assert abs(m.best_point["t1"] - 0.3) < 1e-9            # good grade peaks at 0.3, inside [0.3, 1.0]
    assert m.good["new"] >= c.good["new"]
    assert all(r["grade_code"] != "gG" for r in m.impact.to_dict("records"))  # never held or listed
