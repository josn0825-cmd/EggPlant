"""The source credit at the foot of the sidebar comes from the job file only and never counts as a change of the analysis."""
from egg_eval_tool.config import load_job
from egg_eval_tool.ui.server import App

from conftest import write_config


def test_no_credit_unless_the_job_file_names_one(job_dir):
    d, _ = job_dir
    app = App(str(write_config(d)))
    assert app.credit() is None and app.status()["credit"] is None
    app = App(str(write_config(d, ui={"credit": {"by": "someone"}})))      # no name: nothing to credit
    assert app.credit() is None


def test_credit_is_read_from_the_job_file(job_dir):
    d, _ = job_dir
    app = App(str(write_config(d, ui={"credit": {"name": " SomePkg ", "by": ["A", "B", ""]}})))
    assert app.status()["credit"] == {"label": "DB from", "name": "SomePkg", "by": "A · B"}
    app = App(str(write_config(d, ui={"credit": {"name": "SomePkg", "by": "A, B", "label": "data via"}})))
    assert app.credit() == {"label": "data via", "name": "SomePkg", "by": "A, B"}


def test_credit_does_not_change_the_settings_fingerprint(job_dir):
    d, _ = job_dir
    plain = load_job(write_config(d)).config_hash()
    assert load_job(write_config(d, ui={"credit": {"name": "SomePkg", "by": "A"}})).config_hash() == plain
    assert load_job(write_config(d, work={"max_workers": 2})).config_hash() != plain


def test_credit_text_is_escaped_on_screen():
    from pathlib import Path
    js = (Path(__file__).parent.parent / "src/egg_eval_tool/ui/static/app.js").read_text(encoding="utf-8")
    body = js[js.index("function paintCredit"):js.index("async function refreshHeader")]
    assert "esc(c.name)" in body and "esc(c.by)" in body and "esc(c.label)" in body
    assert "${c.name}" not in body and "${c.by}" not in body
