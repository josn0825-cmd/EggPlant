"""Environment criteria tables: parsing, catalog overlay, two-environment final grade."""
import base64
import io

import numpy as np
import pandas as pd

from egg_eval_tool.adapters import env_criteria as ec
from egg_eval_tool.adapters.base import CheckMeta
from egg_eval_tool.adapters.policy import first_fail_index
from egg_eval_tool.ui.server import App

from conftest import write_config

PASTE1 = "등급\t아이템\t하한\t상한\t단위\ng0010\tcheck_0016\t\t15.5\tmV\ng0020\tcheck_0012\t2\t9\t\n"
PASTE2 = "grade,item,LSL,USL\ng0030,check_0012,3,8\n"


def test_parse_header_aliases_and_errors():
    r = ec.parse_text(PASTE1)
    assert not r["errors"] and list(r["table"]["item"]) == ["check_0016", "check_0012"]
    assert r["table"]["upper"].iloc[0] == 15.5 and pd.isna(r["table"]["lower"].iloc[0])
    bad = ec.parse_text("등급\t아이템\t하한\t상한\ng1\ta\t5\t1\ng1\tb\t\t\ng2\ta\t1\t2\ng3\tc\tx\t1\n")
    msgs = " ".join(bad["errors"])
    assert "하한(5)" in msgs and "모두 비어" in msgs and "숫자가 아닙니다" in msgs and "두 번 이상" in msgs
    nohdr = ec.parse_text("g1\tc1\t\t3\n")
    assert nohdr["warnings"] and nohdr["table"]["upper"].iloc[0] == 3


def test_excel_two_sheets():
    buf = io.BytesIO()
    with pd.ExcelWriter(buf) as w:
        pd.DataFrame({"등급": ["g0010"], "아이템": ["check_0016"], "하한": [None], "상한": [15.5]}).to_excel(w, "환경1", index=False)
        pd.DataFrame({"grade": ["g0030"], "item": ["check_0016"], "lower": [1.0], "upper": [9.0]}).to_excel(w, "환경2", index=False)
    sheets = ec.read_excel_sheets(buf.getvalue())
    assert [n for n, _ in sheets] == ["환경1", "환경2"] and all(not r["errors"] for _, r in sheets)


def test_overlay_orders_env1_then_env2_and_keeps_other_items():
    base = [CheckMeta("check_0012", 1, "S1", "below", True, False, grade_code="gX", upper=1.0),
            CheckMeta("check_0016", 2, "S1", "below", False, False), CheckMeta("check_0099", 3, "S1", "below", False, False)]
    e1, e2 = ec.parse_text(PASTE1)["table"], ec.parse_text(PASTE2)["table"]
    checks = ec.env_checks([("E1", e1), ("E2", e2)], base)
    codes = [c.check_code for c in checks]
    assert codes == ["check_0016@E1", "check_0012@E1", "check_0012@E2", "check_0099"]
    assert [c.direction for c in checks[:3]] == ["below", "range", "range"]
    assert checks[-1].is_gate is False and checks[0].env == "E1" and checks[2].item == "check_0012"


def test_env2_result_only_overrides_env1_good():
    # env1 gate on a (upper 1 -> g10), env2 gate on b (upper 1 -> g20); env2 values missing when not retested
    checks = [CheckMeta("a@E1", 1, "E1", "below", True, False, grade_code="g10", upper=1.0, env="E1", item="a"),
              CheckMeta("b@E2", 2, "E2", "below", True, False, grade_code="g20", upper=1.0, env="E2", item="b")]
    frame = pd.DataFrame({"a@E1": [0.5, 2.0, 0.5], "b@E2": [0.5, np.nan, 3.0]})
    idx = first_fail_index(frame, checks)
    grades = ["g01" if i < 0 else checks[i].grade_code for i in idx]
    assert grades == ["g01", "g10", "g20"]   # env1 good + env2 good, env1 fail is final, env1 good -> env2 grade


def test_save_and_status_via_app(job_dir):
    d, _ = job_dir
    app = App(str(write_config(d)))
    res = app.criteria_save({"envs": [{"name": "환경1", "text": "등급\t아이템\t하한\t상한\ng0010\tcheck_0016\t\t15.5\n"},
                                      {"name": "환경2", "text": "등급\t아이템\t하한\t상한\ng0020\tcheck_0016\t\t14\n"}]})
    assert res["ok"], res
    assert [e["rows"] for e in res["envs"]] == [1, 1] and res["merged"]["ok"]
    codes = [c.check_code for c in app.job.checks()]
    assert codes[:2] == ["check_0016@E1", "check_0016@E2"]
    bad = app.criteria_save({"envs": [{"name": "환경1", "text": "등급\t아이템\t하한\t상한\ng1\tx\t5\t1\n"}]})
    assert not bad["ok"] and "하한" in bad["message"]
    assert app.criteria_status()["envs"][0]["rows"] == 1          # previous tables untouched
    xbuf = io.BytesIO()
    with pd.ExcelWriter(xbuf) as w:
        pd.DataFrame({"등급": ["g0010"], "아이템": ["check_0016"], "상한": [15.0]}).to_excel(w, "A", index=False)
        pd.DataFrame({"등급": ["g0020"], "아이템": ["check_0016"], "상한": [13.0]}).to_excel(w, "B", index=False)
    p = app.criteria_parse({"excel_b64": base64.b64encode(xbuf.getvalue()).decode()})
    assert [e["name"] for e in p["envs"]] == ["A", "B"]
    import json
    json.dumps(p, allow_nan=False)  # preview must be valid JSON (no NaN)
    def xl(*frames):
        b = io.BytesIO()
        with pd.ExcelWriter(b) as w:
            for i, f in enumerate(frames):
                f.to_excel(w, f"S{i + 1}", index=False)
        return {"excel_b64": base64.b64encode(b.getvalue()).decode()}
    good = pd.DataFrame({"등급": ["g0010", "g0011"], "아이템": ["check_0016", "check_0017"], "상한": [15.0, "abc"]})
    ok = app.criteria_save(xl(good, good.head(1)))                     # unreadable row skipped, not fatal
    assert ok["ok"] and [(i["rows"], i["skipped"]) for i in ok["imported"]] == [(1, 1), (1, 0)]
    nocol = app.criteria_save(xl(good, pd.DataFrame({"등급": ["g1"], "아이템": ["c"], "비고": [1]})))
    assert not nocol["ok"] and "S2" in nocol["message"] and "하한 또는 상한" in nocol["message"]
    onesheet = app.criteria_save(xl(good))
    assert not onesheet["ok"] and "두 번째 시트" in onesheet["message"]
    one = app.criteria_parse({"envs": [{"name": "환경1", "text": "등급\t아이템\t상한\ng0010\tcheck_0016\t15\n"},
                                       {"name": "환경2", "text": ""}]})
    assert one["envs"][1]["errors"] == [] and one["envs"][1]["rows"] == 0      # empty env 2 = not used
    only2 = app.criteria_parse({"envs": [{"name": "환경1", "text": ""}, {"name": "환경2", "text": "g\tc\t\t1\n"}]})
    assert only2["envs"][0]["errors"]
    assert app.criteria_clear()["ok"] and app.criteria_status()["envs"] == []


def test_run_with_env_tables(job_dir):
    from egg_eval_tool.orchestrator import runner

    d, _ = job_dir
    app = App(str(write_config(d)))
    cat = pd.read_csv(d / "data" / "check_catalog.csv", dtype=str)
    gates = cat[cat["is_gate"].str.lower().isin(["true", "1"])].head(6)
    rows = lambda part: "등급\t아이템\t하한\t상한\n" + "\n".join(  # noqa: E731
        f"{r.grade_code}\t{r.check_code}\t{r.lower if r.lower == r.lower else ''}\t{r.upper if r.upper == r.upper else ''}" for r in part.itertuples())
    res = app.criteria_save({"envs": [{"name": "환경1", "text": rows(gates.head(4))}, {"name": "환경2", "text": rows(gates.tail(3))}]})
    assert res["ok"], res
    st = runner.run_job(app.config_path, workers=1)
    assert st["state"] == "completed" and st["units_failed"] == 0
