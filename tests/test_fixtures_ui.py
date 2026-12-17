import json
import threading
import urllib.error
import urllib.request

import numpy as np
import pandas as pd
import pytest

from egg_eval_tool.fixtures import generate_fixtures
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
    for name in ("meta_assoc", "case_table", "first_fail_share", "importance"):
        df = pd.read_parquet(fx / f"{name}.parquet")
        assert not check_schema(name, df), name
    ff = pd.read_parquet(fx / "first_fail_share.parquet")
    assert np.allclose(ff.groupby("group_grade")["share"].sum(), 1.0)
    cases = pd.read_parquet(fx / "case_table.parquet")
    sig = cases[(cases.group_grade == truth["signal"]["grade"]) & (cases.check_code == truth["signal"]["check"])]
    assert len(sig) == 1 and sig.iloc[0]["case_type"] == "case3"
    assert not list(fx.glob("sweet_spot*")) and not list(fx.glob("criteria_proposal*"))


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
        for name in ("meta_assoc", "case_table", "importance", "first_fail_share"):
            j = _get(f"{base}/api/table/{name}?limit=5")
            assert j["source"] == "result" and set(SCHEMAS[name]) <= set(j["columns"]), name   # real results
        det = _get(f"{base}/api/detail?grade={truth['signal']['grade']}&check={truth['signal']['check']}")
        assert det["dist"]["counts"] and det["trend"]
        for gone in ("/api/sweetspot", "/api/proposal_targets"):          # the spec-change tools are gone
            with pytest.raises(urllib.error.HTTPError):
                _post(base + gone, {"targets": []})
        mon = _get(base + "/api/monitor")
        assert mon["available"] and st["results"]["s7"]["defined"] == sum(r["capture"] is not None for r in mon["rows"])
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
    r = export_evidence(ResultSource(job), findings=weird, out_dir=tmp_path / "ev")
    names = [p.name for p in (tmp_path / "ev" / "findings").iterdir()]
    bad = set('<>:"/\\\\|?*')
    assert len(names) == 4 and not any(set(n) & bad or n.endswith((".", " ")) or len(n) > 80 for n in names)
    assert {f["check_code"] for f in r["folders"]["findings"]} == {w["check_code"] for w in weird}
    assert safe_name("g0010__check_0016") == "g0010__check_0016"   # ordinary codes keep their names


def test_effect_over_time_is_weekly_on_both_paths(ran):
    """A pair outside the prepared evidence set is read straight from the tray results; it must
    still come back as one point per week, the same as a prepared pair."""
    import re

    from egg_eval_tool.ui.server import App

    app = App(str(ran[1]))
    meta, _ = app.src.table("meta_assoc")
    m = meta[meta["n_total"] > 0].iloc[0]
    scan = app._detail_scan(m["group_grade"], m["check_code"])["trend"]
    assert scan, "no trend points"
    labels = [p["label"] for p in scan]
    assert all(re.fullmatch(r"\d{4}-W\d{2}", x) for x in labels), labels
    assert labels == sorted(set(labels))
