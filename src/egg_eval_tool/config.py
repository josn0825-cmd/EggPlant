"""Job config loading, defaults and adapter resolution (spec section 7)."""
from __future__ import annotations

import copy
import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from .adapters.base import CheckMeta, validate_checks
from .adapters.file_criteria import FileCriteriaAdapter
from .adapters.loader import instantiate
from .adapters.policy import ConfigPolicy

DEFAULTS: dict[str, Any] = {
    "job_id": "job",
    "criteria": {"mode": "file"},
    "policy": {},
    "methodology": {
        "association": "egg_eval_tool.methods:AucAssociation",
    },
    "data": {"date_from": None, "date_to": None, "trays": None, "stages": None, "checks": None},
    "policy_params": {"good_grade": "g0001", "label_mode": "provided"},
    "targets": [],
    "analysis": {
        "item_pairs": {"enabled": False, "top_k": 50},
        "stats": {"hist_bins": 20, "compaction": "weekly"},
        "trend": {"min_week_fails": 5, "min_weeks": 4},   # first-fail share trend: weeks with fewer fails are left out
        "margin": {"k_sigma": 2.0, "data_edge": True, "min_count": 10},   # score C needs >= min_count grade elements in the band
        "score": {
            "lfsr_max": 0.05,
            "stability_blocks": 10,
            "stability_min_units_per_block": 10,
            "pi_min": 0.6,
            "top_n_volume": 50,
            "top_n_critical": 50,
            "mash": False,
        },
        # monitoring definitions on the sample cache: candidates per grade, the lines tried (good
        # sigmas inside the limit), the share of unaffected eggs a definition may flag, and the
        # part of the period used to choose a definition (the rest checks it)
        "monitor": {"per_grade": 6, "max_checks": 150, "lines": [0.5, 1.0, 1.5, 2.0, 2.5, 3.0],
                    "burden_target": 0.05, "min_eggs": 5, "discovery_share": 0.7, "body_sigma": 4.0,
                     "extreme_sigma": 6.0, "valley_min": 0.2},
        "replay": {"sample_trays": 40, "max_candidate_checks": 100, "cluster_top_k": 30, "scenarios_top": 12,
                   "scenarios_2d": 3, "proposal_objective": "min_change",
                   "min_fidelity": 0.95},   # below: proposals are kept as 'review' (criteria table vs recorded grades)
        "validation": {"groups": 10, "discovery_share": 0.7, "pass_share": 0.8, "rank_top": 50, "rank_check": True,
                       "min_val_trays": 3},   # groups shrink so each keeps >= 3 validation trays
        "sweetspot": {"hold_tolerance": 0.001, "side_effect_rel": 0.001, "objective": "max_good", "noise_z": 2.0},
        "rare_grade": {"min_n_unit": 30, "min_units_meta": 20, "min_n_total": 30},
        # signal screening (pipeline.screen): 0/1-like checks, effects owed to extreme values with nothing
        # in between, effects that vanish after smoothing over map neighbours, effects below min_effect
        "screen": {
            "enabled": True,
            "backfill": False,          # True: trays committed without screening statistics are processed again
            "body_sigma": 4.0, "extreme_sigma": 6.0, "min_good": 30,   # zones in robust sigmas of the good group
            "min_effect": 0.05, "confidence_z": 1.645,
            "tail_share_max": 0.5, "valley_min": 0.2, "mode_mass_max": 0.95,
            "retention_min": 0.5, "halo_min": 0.5, "adjacent_min": 0.5,
            "min_coverage": 0.5,        # share of trays with screening statistics needed to use them
            "map": {"enabled": True, "eggs_per_tray": 10, "neighbors": 8, "min_elements": 50, "min_extremes": 20},
        },
        "cluster": {"enabled": True},
        "stratify_by": [],
        "raw_recheck": {"enabled": False, "top_k": 100, "max_samples": 20000},
    },
    "work": {
        "max_workers": 8,
        "memory_budget_gb": 24,
        "threads_per_worker": 1,
        "aggregate_after_s2": True,    # run S3-S8 right after every tray is committed
        "max_failed_share": 0.02,      # ...also when only this share of trays failed (they are left out)
        "propose_after_aggregate": True,  # S7 (builds the replay cache: re-queries the sample trays)
        "auto_resume": True,           # UI restarts a run that died abnormally (resumes from committed units)
        "auto_resume_max_per_hour": 5,
        "supervisor": {},  # see orchestrator.supervisor.SUP_DEFAULTS (memory governor, respawn, hang guard)
        "prefetch": 1,
        "checkpoint_unit": "tray",
        "state_dir": "./.state",
        "resume": True,
        "sampling_trays": 8,
        "mode": "full",
        "window_days": 365,
        "keep_raw": False,
        "storage_target_gb": 3,
        "storage_max_gb": 5,
        "snapshots_keep": 5,
        "retention": {
            "window_partitions": "weekly",
            "after_window": "monthly_summary",
            "summary_keep_years": 5,
        },
        "seed": 20240101,
    },
    "output": {"dir": "./out", "excel": True, "parquet": True, "ai_bundle": True, "evidence_pack": True},
}


def _deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


class ConfigError(ValueError):
    pass


@dataclass
class Job:
    """A resolved job: merged config + instantiated adapters."""

    config: dict
    base_dir: Path
    source: Any
    criteria: Any
    policy: Any

    @property
    def job_id(self) -> str:
        return str(self.config["job_id"])

    def path(self, p: str | Path) -> Path:
        p = Path(p)
        return p if p.is_absolute() else (self.base_dir / p).resolve()

    @property
    def state_dir(self) -> Path:
        return self.path(self.config["work"]["state_dir"])

    @property
    def out_dir(self) -> Path:
        return self.path(self.config["output"]["dir"])

    def config_hash(self) -> str:
        blob = json.dumps(self.config, sort_keys=True, default=str).encode()
        return hashlib.sha256(blob).hexdigest()[:16]

    CHECKS_TTL = 600.0   # seconds; a catalog that lives in a database is not re-read on every screen

    def checks(self) -> list[CheckMeta]:
        """Check catalog (sorted). Cached per config + criteria-table files for ``CHECKS_TTL``:
        the UI asks often, and a database-backed catalog would otherwise be queried each time."""
        import time as _t

        # only the criteria part decides the catalog: date / worker changes keep the cache
        crit = json.dumps(self.config.get("criteria") or {}, sort_keys=True, default=str)
        key = (hashlib.sha256(crit.encode()).hexdigest()[:16], self._criteria_files_sig())
        hit = getattr(self, "_checks_cache", None)
        if hit and hit[0] == key and _t.time() - hit[1] < self.CHECKS_TTL:
            return list(hit[2])
        checks = self.criteria.list_checks()
        validate_checks(checks)
        out = sorted(checks, key=lambda c: c.check_order)
        self._checks_cache = (key, _t.time(), out)
        return list(out)

    def _criteria_files_sig(self) -> tuple:
        sig = []
        crit = self.config.get("criteria") or {}
        paths = [t.get("path") for t in crit.get("env_tables") or []]
        paths += [v for k, v in (crit.get("params") or {}).items() if isinstance(v, str) and k.endswith("path")]
        for p in paths:
            if not p:
                continue
            q = Path(p) if Path(p).is_absolute() else self.base_dir / p
            try:
                st = q.stat()
                sig.append((str(q), st.st_size, st.st_mtime_ns))
            except OSError:
                sig.append((str(q), None, None))
        return tuple(sig)


def load_config_dict(path: str | Path) -> tuple[dict, Path]:
    path = Path(path).resolve()
    with open(path, encoding="utf-8") as f:
        raw = yaml.safe_load(f) or {}
    if not isinstance(raw, dict):
        raise ConfigError("config root must be a mapping")
    return _deep_merge(DEFAULTS, raw), path.parent


def _resolve_path_params(params: dict, base_dir: Path) -> dict:
    out = dict(params or {})
    for k, v in list(out.items()):
        if isinstance(v, str) and (k.endswith("_dir") or k.endswith("_path") or k == "path") and not Path(v).is_absolute():
            out[k] = str((base_dir / v).resolve())
    return out


def build_job(cfg: dict, base_dir: Path) -> Job:
    if "source" not in cfg or "adapter_class" not in (cfg.get("source") or {}):
        raise ConfigError("source.adapter_class is required")
    src_cfg = cfg["source"]
    source = instantiate(src_cfg["adapter_class"], _resolve_path_params(src_cfg.get("params", {}), base_dir))

    crit_cfg = cfg.get("criteria") or {}
    mode = crit_cfg.get("mode", "file")
    if mode == "adapter":
        if "adapter_class" not in crit_cfg:
            raise ConfigError("criteria.mode=adapter requires criteria.adapter_class")
        criteria = instantiate(crit_cfg["adapter_class"], _resolve_path_params(crit_cfg.get("params", {}), base_dir))
    elif mode == "file":
        if "path" not in crit_cfg:
            raise ConfigError("criteria.mode=file requires criteria.path")
        p = Path(crit_cfg["path"])
        criteria = FileCriteriaAdapter(str(p if p.is_absolute() else (base_dir / p).resolve()))
    else:
        raise ConfigError(f"criteria.mode must be adapter|file, got {mode!r}")
    env_tables = crit_cfg.get("env_tables") or []
    if env_tables:
        from .adapters.env_criteria import EnvCriteriaOverlay

        tables = []
        for i, t in enumerate(env_tables):
            p = Path(t["path"])
            tables.append({"id": t.get("id") or f"E{i + 1}", "name": t.get("name") or f"환경{i + 1}",
                           "path": str(p if p.is_absolute() else (base_dir / p).resolve())})
        criteria = EnvCriteriaOverlay(criteria, tables)

    pol_cfg = cfg.get("policy") or {}
    if pol_cfg.get("adapter_class"):
        policy = instantiate(pol_cfg["adapter_class"], _resolve_path_params(pol_cfg.get("params", {}), base_dir))
    else:
        pp = cfg.get("policy_params") or {}
        policy = ConfigPolicy(
            good_grade=pp.get("good_grade", "g0001"),
            label_mode=pp.get("label_mode", "provided"),
            grade_order=pp.get("grade_order"),
            stage_order=pp.get("stage_order"),
        )
    return Job(config=cfg, base_dir=base_dir, source=source, criteria=criteria, policy=policy)


def load_job(path: str | Path) -> Job:
    cfg, base = load_config_dict(path)
    return build_job(cfg, base)
