"""Forbidden-term scan (spec 14.5).

The token list is an internal policy and is NOT part of this repository. Point
``EGG_EVAL_FORBIDDEN_TOKENS`` at a UTF-8 file with one token (or regex prefixed
with ``re:``) per line. Without it the test is skipped, visibly.
"""
import os
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCAN_DIRS = ["src", "tests", "sample", "README.md", "pyproject.toml"]
SKIP_DIRS = {"__pycache__", ".state", "out", "data", ".git"}


def _patterns():
    path = os.environ.get("EGG_EVAL_FORBIDDEN_TOKENS")
    if not path or not Path(path).exists():
        pytest.skip("EGG_EVAL_FORBIDDEN_TOKENS not set: token list is internal policy")
    pats = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        pats.append(re.compile(line[3:] if line.startswith("re:") else re.escape(line), re.IGNORECASE))
    return pats


def _files():
    for entry in SCAN_DIRS:
        p = ROOT / entry
        if p.is_file():
            yield p
        elif p.is_dir():
            for f in p.rglob("*"):
                if f.is_file() and not (set(f.relative_to(ROOT).parts) & SKIP_DIRS) and f.suffix in (
                        ".py", ".md", ".yaml", ".yml", ".toml", ".js", ".css", ".html", ".txt", ".csv", ".json"):
                    yield f


def test_no_forbidden_terms():
    pats = _patterns()
    hits = []
    for f in _files():
        text = f.read_text(encoding="utf-8", errors="ignore")
        for p in pats:
            for m in p.finditer(text):
                line = text.count("\n", 0, m.start()) + 1
                hits.append(f"{f.relative_to(ROOT)}:{line}")  # never print the matched token itself
    assert not hits, f"forbidden terms found at: {hits[:20]}"
