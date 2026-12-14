"""Dynamic class loading from ``"package.module:ClassName"`` strings."""
from __future__ import annotations

import importlib
from typing import Any


def load_class(path: str):
    if not isinstance(path, str) or ":" not in path:
        raise ValueError(f"class path must look like 'package.module:ClassName', got {path!r}")
    module_name, _, attr = path.partition(":")
    module = importlib.import_module(module_name)
    obj = module
    for part in attr.split("."):
        obj = getattr(obj, part)
    return obj


def instantiate(path: str, params: dict[str, Any] | None = None):
    cls = load_class(path)
    return cls(**(params or {}))
