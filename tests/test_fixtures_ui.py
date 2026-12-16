import json
import threading
import urllib.request

import numpy as np
import pandas as pd
import pytest

from egg_eval_tool.fixtures import generate_fixtures
from egg_eval_tool.methods.sweetspot import search
from egg_eval_tool.orchestrator import run_job
from egg_eval_tool.schemas import SCHEMAS, check_schema

from conftest import write_config


@pytest.fixture
def ran(job_dir):
    d, truth = job_dir
    cfg = write_config(d)
    run_job(cfg)
    return d, cfg, truth


def test_fixtures_follow_schemas_and_show_signal(ran):
    d, cfg, truth = ran
    generate_fixtures(cfg)
    fx = d / "out" / "fixtures"
    for name in ("meta_assoc", "case_table", "criteria_proposal", "validation", "first_fail_share",
                 "grade_impact", "sweet_spot", "importance", "tradeoff"):
        df = pd.read_parquet(fx / f"{name}.parquet")
        assert not check_schema(name, df), name
    ff = pd.read_parquet(fx / "first_fail_share.parquet")
    assert np.allclose(ff.groupby("group_grade")["share"].sum(), 1.0)
    cases = pd.read_parquet(fx / "case_table.parquet")
    sig = cases[(cases.group_grade == truth["signal"]["grade"]) & (cases.check_code == truth["signal"]["check"])]
    assert len(sig) == 1 and sig.iloc[0]["case_type"] == "case3"
    sweet = pd.read_parquet(fx / "sweet_spot.parquet").set_index("scenario_id")
    assert bool(sweet.loc["S1_feasible", "feasible"]) and not bool(sweet.loc["S2_conflict", "feasible"])
    assert json.loads(sweet.loc["S2_conflict", "conflict_pairs_json"])


def _grid1d():
    ts = np.linspace(0, 1, 11)
    rows = []
    for t in ts:
        rows += [{"scenario_id": "s", "check_1": "c", "t1": t, "check_2": None, "t2": np.nan, "grade_code": "a",
                  "metric": "ratio", "value": 0.02 - 0.015 * t},
                 {"scenario_id": "s", "check_1": "c", "t1": t, "check_2": None, "t2": np.nan, "grade_code": "b",
                  "metric": "count", "value": 10 + 20 * t}]
    return pd.DataFrame(rows)


def test_sweetspot_feasible_band_and_side_effect():
    tr = _grid1d()
    res = search(tr, "s", [{"group_grade": "a", "type": "ratio", "value": 0.01},
                           {"group_grade": "b", "type": "count", "value": 27}])
    assert res.feasible and res.dims == 1
    lo, hi = res.region[0]
    assert np.isclose(lo, 0.7) and np.isclose(hi, 0.8)  # a: t >= 0.667, b: t <= 0.85 on a 0.1 grid
    imp = res.impact.set_index("grade_code")
    assert imp.loc["a", "status"] == "met" and imp.loc["b", "delta"] > 0


def test_sweetspot_conflict_detected():
    res = search(_grid1d(), "s", [{"group_grade": "a", "type": "ratio", "value": 0.01},
                                  {"group_grade": "b", "type": "count", "value": 15}])
    assert not res.feasible and res.violation_sum > 0 and len(res.conflict_pairs) == 1


def _get(url):
    with urllib.request.urlopen(url, timeout=30) as r:
        return json.loads(r.read().decode())


def _post(url, body):
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read().decode())


def test_ui_api_smoke_and_evidence_has_no_element_values(ran):
    from egg_eval_tool.ui.server import make_server

    d, cfg, truth = ran
    httpd, app = make_server(str(cfg), port=0)
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    try:
        with urllib.request.urlopen(base + "/", timeout=10) as r:
            assert b"<title>Egg Plant</title>" in r.read()
        st = _get(base + "/api/status")
        assert st["status"]["state"] == "completed"
        for name in ("meta_assoc", "case_table", "importance", "first_fail_share", "criteria_proposal", "validation",
                     "grade_impact", "sweet_spot", "tradeoff"):
            j = _get(f"{base}/api/table/{name}?limit=5")
            assert j["source"] == "result" and set(SCHEMAS[name]) <= set(j["columns"]), name   # S3-S8 all real
        det = _get(f"{base}/api/detail?grade={truth['signal']['grade']}&check={truth['signal']['check']}")
        assert det["dist"]["counts"] and det["trend"]
        ss = _post(base + "/api/sweetspot", {"targets": [{"group_grade": "g0010", "type": "ratio", "value": 0.01}]})
        assert ss["source"] == "result" and ss["scenarios"] and ss["scenario_info"][ss["scenario_id"]]["checks"]
        cands = _get(base + "/api/replay_candidates")["candidates"]
        live = _post(base + "/api/sweetspot", {"checks": [cands[0]["check_code"], cands[1]["check_code"]],
                                               "targets": []})
        assert live["dims"] == 2 and live["feasible"]      # nothing targeted: holding everything is feasible
        ev = _post(base + "/api/evidence", {"top_n": 3})
        out = d / "out" / "evidence"
        assert (out / "manifest.json").exists() and ev["findings"]
        for p in out.rglob("*.parquet"):
            cols = set(pd.read_parquet(p).columns)
            assert not ({"element_id", "egg_id"} & cols), p
        assert _get(base + "/api/storage")["total"] > 0
        bad = _post(base + "/api/config", {"text": "source: {adapter_class: 'nope:Nope'}"})
        assert not bad["ok"]
    finally:
        httpd.shutdown()


def test_evidence_bundle_roundtrip(ran):
    import struct

    from egg_eval_tool.export.evidence_cache import NULL16
    from egg_eval_tool.ui.server import App

    d, cfg, truth = ran
    generate_fixtures(cfg)
    app = App(str(cfg))
    b = app.evidence_bundle()
    n = struct.unpack("<I", b[:4])[0]
    head = json.loads(b[4:4 + n])
    base = 4 + n
    cols = {k: np.frombuffer(b, dtype=v[0], count=v[2], offset=base + v[1]) for k, v in head["cols"].items()}
    assert all((base + v[1]) % 4 == 0 for v in head["cols"].values())
    assert len(head["keys"]) == len(head["meta"]) == len(cols["d_off"]) - 1 == len(cols["t_off"]) - 1
    # dequantised shares match the cache within quantisation error
    cache, _ = app.src.evidence_cache()
    k0 = head["keys"][0]
    lo, hi = head["q"]["d_good"]
    got = lo + cols["d_good"][cols["d_off"][0]:cols["d_off"][1]] / (NULL16 - 1) * (hi - lo)
    assert np.allclose(got, cache.dist[k0]["good"], atol=(hi - lo) / 60000 + 1e-9)


def test_evidence_export_folder_names_are_os_safe(tmp_path):
    """Codes with characters Windows forbids (or '/') must not break the export."""
    from conftest import write_config
    from egg_eval_tool.config import load_job
    from egg_eval_tool.export.evidence import export_evidence, safe_name
    from egg_eval_tool.export.results import ResultSource

    (tmp_path / "data").mkdir()
    from egg_eval_tool.synthetic import SynthSpec, generate_dataset
    generate_dataset(tmp_path / "data", SynthSpec(n_trays=4, eggs_per_tray=2, elements_per_egg=50, n_checks=20, n_grades=5, seed=3))
    job = load_job(write_config(tmp_path))
    weird = [{"group_grade": "g0010", "check_code": 'A:B/C|D?*"<>'}, {"group_grade": "g0010", "check_code": "CON"},
             {"group_grade": "g0010", "check_code": "x" * 300}, {"group_grade": "g0010", "check_code": "end. "}]
    r = export_evidence(ResultSource(job), findings=weird, proposals=["P_a:b/c"], out_dir=tmp_path / "ev")
    names = [p.name for p in (tmp_path / "ev" / "findings").iterdir()] + [p.name for p in (tmp_path / "ev" / "proposals").iterdir()]
    bad = set('<>:"/\\\\|?*')
    assert len(names) == 5 and not any(set(n) & bad or n.endswith((".", " ")) or len(n) > 80 for n in names)
    assert {f["check_code"] for f in r["folders"]["findings"]} == {w["check_code"] for w in weird}
    assert safe_name("g0010__check_0016") == "g0010__check_0016"   # ordinary codes keep their names
