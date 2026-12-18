"""Stored definition cards: the data one candidate's card is drawn from, as gzip-compressed JSON.

A card takes a pass over the sample values of its item. It is computed once and kept in
``results/detail_cache/<tag>/``: by the definition stage for the candidates opened first when a grade
is picked, by the UI server for every other card the first time it is opened (and for the rest of that
grade in the background). ``tag`` changes whenever a card could come out differently, so cards of an
older result are never served.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import math
import os
import shutil
import threading
from pathlib import Path

from ..config import Job
from ..state.store import read_json, safe_replace

FIRST_PER_GRADE = 2      # cards the definition stage writes per grade
CARD_FORMAT = 2          # raised whenever a card gains or changes a field, so stored cards of the older shape are not served


def card_tag(job: Job) -> str | None:
    from ..pipeline.replay import replay_dir

    man_p, res = replay_dir(job) / "_manifest.json", job.out_dir / "results"
    if not man_p.exists():
        return None
    # of the settings only what the cards are computed from: a new date range or worker count keeps them
    cfg = job.config
    how = hashlib.sha1(json.dumps([cfg.get("analysis"), cfg.get("policy_params")], sort_keys=True, default=str).encode()).hexdigest()
    parts = [CARD_FORMAT, how, read_json(man_p, {}).get("signature"), man_p.stat().st_mtime_ns]
    for n in ("monitor_def.parquet", "meta_assoc.parquet"):
        parts.append((res / n).stat().st_mtime_ns if (res / n).exists() else 0)
    return hashlib.sha1(repr(parts).encode()).hexdigest()[:16]


def card_dir(job: Job, tag: str) -> Path:
    return job.out_dir / "results" / "detail_cache" / tag


def card_path(job: Job, tag: str, grade: str, check: str) -> Path:
    return card_dir(job, tag) / (hashlib.sha1(f"{grade}|{check}".encode()).hexdigest()[:24] + ".json.gz")


def _finite(o):
    if isinstance(o, float):
        return o if math.isfinite(o) else None
    if isinstance(o, dict):
        return {k: _finite(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_finite(v) for v in o]
    if hasattr(o, "item"):
        return _finite(o.item())
    return o


def card_dump(payload: dict) -> bytes:
    """Strict JSON (NaN and infinity become null), gzip-compressed."""
    try:
        raw = json.dumps(payload, ensure_ascii=False, allow_nan=False, default=lambda o: o.item() if hasattr(o, "item") else str(o))
    except ValueError:
        raw = json.dumps(_finite(payload), ensure_ascii=False, allow_nan=False, default=str)
    return gzip.compress(raw.encode("utf-8"), compresslevel=1)


def card_read(job: Job, tag: str, grade: str, check: str) -> bytes | None:
    f = card_path(job, tag, grade, check)
    try:
        return f.read_bytes() if f.exists() else None
    except OSError:
        return None


def card_write(job: Job, tag: str, grade: str, check: str, body: bytes) -> None:
    """Best effort: the store is a convenience. Cards of other results are dropped when a new tag starts."""
    d = card_dir(job, tag)
    try:
        if not d.exists():
            shutil.rmtree(d.parent, ignore_errors=True)
            d.mkdir(parents=True, exist_ok=True)
        f = card_path(job, tag, grade, check)
        tmp = f.with_name(f.name + f".{os.getpid()}.{threading.get_ident()}.tmp")
        tmp.write_bytes(body)
        safe_replace(tmp, f)
    except OSError:
        pass
