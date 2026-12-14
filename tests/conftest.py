import os
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))
os.environ["PYTHONPATH"] = str(SRC) + os.pathsep + os.environ.get("PYTHONPATH", "")

from egg_eval_tool.synthetic import SynthSpec, generate_dataset  # noqa: E402


def write_config(dir_: Path, **overrides) -> Path:
    cfg = {
        "job_id": "test-job",
        "source": {"adapter_class": "egg_eval_tool.synthetic:SyntheticSource", "params": {"data_dir": "./data"}},
        "criteria": {"mode": "file", "path": "./data/check_catalog.csv"},
        "policy_params": {"good_grade": "g0001", "label_mode": "provided"},
        "targets": [{"group_grade": "g0010", "type": "ratio", "value": 0.01},
                    {"group_grade": "g0020", "type": "count", "value": 20}],
        "work": {"max_workers": 1, "memory_budget_gb": 2, "state_dir": "./.state", "sampling_trays": 4},
        "output": {"dir": "./out"},
    }
    for k, v in overrides.items():
        if isinstance(v, dict) and isinstance(cfg.get(k), dict):
            cfg[k].update(v)
        else:
            cfg[k] = v
    p = dir_ / "job.yaml"
    p.write_text(yaml.safe_dump(cfg, allow_unicode=True), encoding="utf-8")
    return p


@pytest.fixture(scope="session")
def dataset(tmp_path_factory):
    d = tmp_path_factory.mktemp("synth")
    spec = SynthSpec(n_trays=8, eggs_per_tray=4, elements_per_egg=300, n_checks=50, n_grades=8, seed=11)
    truth = generate_dataset(d / "data", spec)
    return d, truth


@pytest.fixture
def job_dir(dataset, tmp_path):
    """Fresh job directory that links to the shared synthetic dataset."""
    src, truth = dataset
    (tmp_path / "data").symlink_to(src / "data", target_is_directory=True)
    return tmp_path, truth
