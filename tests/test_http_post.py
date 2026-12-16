"""POST bodies through the real HTTP handler (each body can be read only once)."""
import json
import threading
import urllib.request

from egg_eval_tool.ui.server import make_server

from conftest import write_config


def test_post_routes_read_body_once(job_dir):
    d, _ = job_dir
    srv, app = make_server(str(write_config(d)), port=0)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        url = f"http://127.0.0.1:{srv.server_address[1]}"

        def post(path, body):
            req = urllib.request.Request(url + path, data=json.dumps(body).encode(), method="POST",
                                         headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=10) as r:
                return json.loads(r.read())

        p = post("/api/criteria/parse", {"envs": [{"name": "환경1", "text": "등급\t아이템\t상한\ng0010\tcheck_0016\t15\n"}]})
        assert p["envs"][0]["rows"] == 1
        d = post("/api/decision", {"key": "g0010|check_0016", "status": "hold", "memo": "m"})["decisions"]
        assert d["g0010|check_0016"]["status"] == "hold" and post("/api/decision", {"key": "g0010|check_0016", "status": ""})["decisions"] == {}
        assert post("/api/config_form", {"values": {"work.max_workers": 2}})["ok"]
    finally:
        srv.shutdown()


def test_detail_json_is_strict_for_one_sided_limits(tmp_path):
    """Gate checks with only an upper (or lower) limit gave NaN for the missing side -> browser JSON error."""
    import json as _json
    import math

    from egg_eval_tool.ui.server import to_json

    obj = {"dist": {"lower": float("nan"), "upper": 3.0, "bins": [1.0, float("inf")]}, "meta": {"tau2": float("nan")}}
    out = _json.loads(to_json(obj))   # strict parse, like the browser
    assert out["dist"]["lower"] is None and out["dist"]["upper"] == 3.0 and out["dist"]["bins"] == [1.0, None]
    assert out["meta"]["tau2"] is None
    assert not any(isinstance(v, float) and math.isnan(v) for v in out["dist"].values())
