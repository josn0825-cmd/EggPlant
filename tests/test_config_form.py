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
