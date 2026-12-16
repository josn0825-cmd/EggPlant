from egg_eval_tool.ui.server import App

from conftest import write_config


def test_config_form_roundtrip(job_dir):
    d, _ = job_dir
    cfg = write_config(d)
    app = App(str(cfg))
    f = app.config_form()
    assert f["work.max_workers"] == 1 and f["targets"][0]["group_grade"] == "g0010"
    r = app.save_config_form({"work.max_workers": 3, "work.supervisor.db_max_concurrent": 2, "data.date_to": "",
                              "targets": [{"group_grade": "g0020", "type": "count", "value": 15}, {"group_grade": "", "value": 1}]})
    assert r["ok"], r
    f = app.config_form()
    assert f["work.max_workers"] == 3 and f["work.supervisor.db_max_concurrent"] == 2
    assert f["targets"] == [{"group_grade": "g0020", "type": "count", "value": 15.0}]
    assert list(d.glob("job.bak.*.yaml"))


def test_save_is_offline_and_probe_is_on_request(job_dir):
    from conftest import write_config
    from egg_eval_tool.ui.server import App

    d, _ = job_dir
    app = App(str(write_config(d)))

    def boom(*a, **k):
        raise AssertionError("save must not query the data source")

    app.job.source.list_units = boom
    import egg_eval_tool.ui.server as srv
    orig_build = srv.__dict__.get("build_job")
    r = app.save_config_form({"data.date_from": "2025-01-10", "data.date_to": "2025-02-01"})
    assert r["ok"] and set(r["changed"]) >= {"data.date_from", "data.date_to"} and "saved_at" in r
    bad = app.save_config_form({"data.date_from": "2025-03-01", "data.date_to": "2025-02-01"})
    assert not bad["ok"] and "시작일" in bad["message"]
    bad2 = app.save_config_form({"data.date_from": "2025/03/01"})
    assert not bad2["ok"] and "YYYY-MM-DD" in bad2["message"]
    p = app.config_probe()                       # the reloaded job has a real source again
    assert p["ok"] and p["units"] > 0 and p["checks"] > 0
    _ = orig_build
