import json

from egg_eval_tool.state import FileStateStore, Status


def _commit(store, unit="u1", stage="S2", payload=b"abc"):
    tmp = store.tmp_dir(unit, stage)
    (tmp / "a.bin").write_bytes(payload)
    store.commit_unit(unit, stage, tmp)


def test_commit_and_status(tmp_path):
    s = FileStateStore(tmp_path)
    assert s.get_unit_status("u1", "S2") is Status.MISSING
    _commit(s)
    assert s.get_unit_status("u1", "S2") is Status.DONE
    assert s.list_done("S2") == ["u1"]


def test_checksum_tamper_and_cleanup(tmp_path):
    s = FileStateStore(tmp_path)
    _commit(s, "u1")
    _commit(s, "u2")
    (s.unit_dir("u1", "S2") / "a.bin").write_bytes(b"tampered")
    (s.unit_dir("u2", "S2") / "_DONE.json").unlink()
    assert s.get_unit_status("u1", "S2") is Status.INCOMPLETE
    assert s.get_unit_status("u2", "S2") is Status.INCOMPLETE
    assert sorted(s.list_incomplete("S2")) == ["u1", "u2"]
    removed = s.cleanup("S2")
    assert len(removed) == 2
    assert s.get_unit_status("u1", "S2") is Status.MISSING


def test_stale_tmp_dirs_removed(tmp_path):
    s = FileStateStore(tmp_path)
    stale = s.root / "units" / "S2" / ".tmp-u9-999999-1"
    stale.mkdir(parents=True)
    s.cleanup("S2")
    assert not stale.exists()


def test_recommit_replaces(tmp_path):
    s = FileStateStore(tmp_path)
    _commit(s, payload=b"one")
    _commit(s, payload=b"two")
    assert (s.unit_dir("u1", "S2") / "a.bin").read_bytes() == b"two"
    assert s.get_unit_status("u1", "S2") is Status.DONE


def test_lock_is_exclusive_and_reclaims_dead(tmp_path):
    s = FileStateStore(tmp_path)
    assert s.acquire_lock("u1", "S2")
    assert not s.acquire_lock("u1", "S2")
    s.release_lock("u1", "S2")
    lock = s.root / "locks" / "S2__u1.lock"
    lock.write_text("999999")  # pid that does not exist
    assert s.acquire_lock("u1", "S2")


def test_control_status_manifest_log(tmp_path):
    s = FileStateStore(tmp_path)
    s.set_control("pause")
    assert s.get_control() == "pause"
    s.write_status({"state": "running"})
    assert s.read_status()["state"] == "running"
    _commit(s)
    s.write_manifest({"x": 1})
    m = json.loads((s.root / "manifest.json").read_text())
    assert m["stages"]["S2"] == ["u1"] and m["x"] == 1
    assert any(r["event"] == "unit_committed" for r in s.tail_log())
