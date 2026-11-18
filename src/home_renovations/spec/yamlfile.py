"""Read a YAML file, turning syntax errors into findings instead of crashes."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from home_renovations.findings import Finding, Severity


def read_yaml(path: Path, name: str) -> tuple[Any, list[Finding]]:
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8")) or {}, []
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        where = f" near line {mark.line + 1}" if mark else ""
        problem = getattr(exc, "problem", None) or "it could not be read"
        return {}, [
            Finding(
                "bad-yaml",
                Severity.ERROR,
                f"{name} has a formatting mistake{where}: {problem}. Check the indentation "
                "and the brackets on that line.",
                None,
                name,
            )
        ]
