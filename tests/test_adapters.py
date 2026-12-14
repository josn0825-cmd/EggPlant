import numpy as np
import pandas as pd
import pytest

from egg_eval_tool.adapters import CheckMeta, ConfigPolicy, ContractError, FileCriteriaAdapter, load_class
from egg_eval_tool.adapters.base import validate_checks, validate_wide_frame
from egg_eval_tool.adapters.file_criteria import write_catalog
from egg_eval_tool.adapters.policy import resolve_labels
from egg_eval_tool.config import load_job
from egg_eval_tool.synthetic import SyntheticSource

from conftest import write_config


def test_load_class_and_errors():
    assert load_class("egg_eval_tool.synthetic:SyntheticSource") is SyntheticSource
    with pytest.raises(ValueError):
        load_class("no_colon_path")


def test_file_criteria_roundtrip_csv_and_xlsx(tmp_path, dataset):
    src, _ = dataset
    checks = FileCriteriaAdapter(str(src / "data" / "check_catalog.csv")).list_checks()
    assert checks == sorted(checks, key=lambda c: c.check_order)
    p = write_catalog(checks, tmp_path / "cat.xlsx")
    again = FileCriteriaAdapter(str(p)).list_checks()
    assert [c.check_code for c in again] == [c.check_code for c in checks]
    assert sum(c.is_composite for c in again) == 1
    assert all(c.grade_code for c in again if c.is_gate)


def test_catalog_validation_rejects_bad_rows():
    with pytest.raises(ContractError):
        validate_checks([CheckMeta("c1", 1, "s", "range", False, False, lower=1.0)])  # range without upper
    with pytest.raises(ContractError):
        validate_checks([CheckMeta("c1", 1, "s", "above", True, False, lower=1.0)])  # gate without grade
    with pytest.raises(ContractError):
        validate_checks([CheckMeta("c1", 1, "s", "sideways", False, False)])


def test_wide_frame_contract_rejects_duplicates_and_missing():
    f = pd.DataFrame({"tray_id": ["t", "t"], "egg_id": ["e", "e"], "element_id": [1, 1], "grade_code": ["g", "g"],
                      "c1": [1.0, 2.0]})
    with pytest.raises(ContractError):
        validate_wide_frame(f, ["c1"])  # duplicated element key (retest not collapsed)
    with pytest.raises(ContractError):
        validate_wide_frame(f.iloc[:1], ["c2"])


def test_first_fail_labels_match_provided(job_dir):
    d, _ = job_dir
    job = load_job(write_config(d))
    checks = job.checks()
    gates = [c for c in checks if c.is_gate]
    unit = job.source.list_units(job.config)[0]
    frame = job.source.load_unit(unit, [c.check_code for c in checks])
    provided = resolve_labels(frame, gates, "g0001", "provided")
    computed = resolve_labels(frame, gates, "g0001", "first_fail")
    # synthetic missing values can hide a few failures; agreement must still be near-perfect
    assert (provided.astype(str).to_numpy() == computed.astype(str).to_numpy()).mean() > 0.99


def test_config_policy_defaults():
    p = ConfigPolicy()
    assert p.good_grade() == "g0001" and p.label_mode() == "provided"


def test_check_passes_directions():
    c = CheckMeta("c", 1, "s", "range", True, False, grade_code="g2", lower=0.0, upper=1.0)
    assert c.passes(np.array([-1, 0.5, 2, np.nan])).tolist() == [False, True, False, True]
    a = CheckMeta("c", 1, "s", "above", True, False, grade_code="g2", lower=0.0)
    assert a.passes(np.array([-1, 5])).tolist() == [False, True]
    b = CheckMeta("c", 1, "s", "below", True, False, grade_code="g2", upper=0.0)
    assert b.passes(np.array([-1, 5])).tolist() == [True, False]
