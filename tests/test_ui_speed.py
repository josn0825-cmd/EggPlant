"""Run page stays quick: catalog cached, done list re-scanned only on change, log tail read from the end."""
import json
import time

from egg_eval_tool.config import load_job
from egg_eval_tool.state import FileStateStore

from conftest import write_config


def test_catalog_cached_until_config_or_table_changes(job_dir):
    d, _ = job_dir
    job = load_job(write_config(d))
    calls = []
    orig = job.criteria.list_checks
    job.criteria.list_checks = lambda: (calls.append(1), orig())[1]
    a = job.checks()
    b = job.checks()
    assert a == b and len(calls) == 1
    job.config["data"]["date_to"] = "2099-01-01"   # dates / workers do not change the catalog
    job.checks()
    assert len(calls) == 1
    job.config["criteria"]["extra"] = 1             # a criteria change re-reads
    job.checks()
    assert len(calls) == 2


def test_tail_log_reads_end_only(tmp_path):
    st = FileStateStore(tmp_path)
    for i in range(5000):
        st.log("unit_committed", unit=f"t{i}", pad="x" * 200)
    t = st.tail_log(300)
    assert len(t) == 300 and t[-1]["unit"] == "t4999" and t[0]["unit"] == "t4700"
    assert st.tail_log(10)[-1]["unit"] == "t4999"


def test_done_list_rescans_after_commit(tmp_path):
    st = FileStateStore(tmp_path)

    def commit(u):
        tmp = st.tmp_dir(u, "S")
        (tmp / "a.txt").write_text(u)
        st.commit_unit(u, "S", tmp)

    commit("u1")
    assert st.list_done("S") == ["u1"]
    time.sleep(0.01)
    commit("u2")
    assert st.list_done("S") == ["u1", "u2"]
