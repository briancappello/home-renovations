"""Rebuild everything a renovation produces: the model, the renders, every comparison.

The new build is made in a separate folder and moved into the build folder only when all
of it succeeds; files the new build does not produce are removed. A stamp records a fingerprint of
everything the output depends on: the renovation's files and the tool's own code.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from home_renovations import compare, render
from home_renovations.construction.checks import check_renovation
from home_renovations.construction.geometry import build_scenes
from home_renovations.findings import Finding, Severity
from home_renovations.ifc.writer import write_ifc
from home_renovations.library import load_catalog
from home_renovations.spec.loader import load_renovation
from home_renovations.spec.studies import comparison_groups

STAMP = "STAMP.json"
BUILD_FOLDERS = ("build", "build.new")
TOOL_ROOT = Path(__file__).parent


@dataclass
class Result:
    ok: bool
    outputs: list[Path] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    problems: dict[str, list[str]] = field(default_factory=dict)
    message: str = ""


def fingerprint(path: Path) -> str:
    """Hash of the renovation's files (except build output) and the tool's code."""
    digest = hashlib.sha256()
    files = [
        f
        for f in sorted(path.rglob("*"))
        if f.is_file()
        and f.relative_to(path).parts[0] not in BUILD_FOLDERS
        and not any(part.startswith(".") for part in f.relative_to(path).parts)
    ]
    files += sorted(f for f in TOOL_ROOT.rglob("*") if f.suffix in (".py", ".yaml"))
    for f in files:
        digest.update(str(f.relative_to(path if f.is_relative_to(path) else TOOL_ROOT)).encode())
        digest.update(f.read_bytes())
    return digest.hexdigest()


def stale(path: Path) -> Finding | None:
    """A note when the build folder does not match the current spec and tool."""
    stamp = path / "build" / STAMP
    current = None
    if stamp.is_file():
        current = json.loads(stamp.read_text()).get("fingerprint")
    if current == fingerprint(path):
        return None
    reason = "There are no renders yet" if current is None else "The renders are out of date"
    return Finding(
        "renders-stale",
        Severity.NOTE,
        f"{reason}. Run `homereno refresh` to rebuild them.",
        None,
        "build/",
    )


def refresh(path: Path, samples: int = 96, run: Callable = render.run_blender) -> Result:
    path = Path(path)
    staging = path / "build.new"
    shutil.rmtree(staging, ignore_errors=True)
    try:
        result = _build_into(path, staging, samples, run)
        if result.ok:
            _swap(path, staging)
            result.outputs = [path / "build" / p.relative_to(staging) for p in result.outputs]
        return result
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def _build_into(path: Path, staging: Path, samples: int, run: Callable) -> Result:
    renovation, findings = load_renovation(path)
    if renovation is None or any(f.severity == Severity.ERROR for f in findings):
        return Result(False, findings=findings, message="The spec has problems to fix first.")
    catalog = load_catalog()
    errors = [f for f in check_renovation(renovation, catalog) if f.severity == Severity.ERROR]
    if errors:
        return Result(False, findings=errors, message="The spec has problems to fix first.")
    scenes = build_scenes(renovation, catalog)
    findings = [f for scene in scenes for f in scene.findings]
    if not all(scene.walls for scene in scenes):
        return Result(False, findings=findings, message="The room could not be drawn.")
    model = write_ifc(scenes, renovation.title, staging / "model.ifc")

    runs = []
    for scene in scenes:
        runs += render.plan_job(scene, model, staging / "renders", samples)["runs"]
    plans = []
    for group in comparison_groups(path, renovation.studies):
        plan = compare.plan_compare(path, group, samples, out_root=staging / "studies")
        plans.append(plan)
        if plan.job:
            runs += plan.job["runs"]

    job = {"resolution": list(render.RESOLUTION), "samples": samples, "runs": runs}
    expected = [Path(view["output"]) for r in runs for view in r["views"]]
    outcome = run(job, staging / "render-job.json")
    missing = [p for p in expected if not p.is_file()]
    if outcome.returncode != 0 or missing:
        tail = "\n".join((outcome.stdout + outcome.stderr).splitlines()[-20:])
        return Result(
            False,
            findings=findings,
            message=f"Blender could not finish the renders. Its last messages:\n{tail}",
        )

    outputs = [p for p in expected if "renders" in p.parts]
    problems: dict[str, list[str]] = {}
    for plan in plans:
        outputs.append(compare.compose_grid(plan))
        for cell in plan.cells:
            if cell.problems:
                label = ", ".join(f"{k}={v}" for k, v in cell.selection.items())
                problems[label] = cell.problems
    (staging / STAMP).write_text(
        json.dumps(
            {
                "fingerprint": fingerprint(path),
                "built": datetime.now(UTC).isoformat(timespec="seconds"),
                "outputs": [str(p.relative_to(staging)) for p in outputs],
            },
            indent=2,
        )
    )
    return Result(True, outputs, findings, problems)


def _swap(path: Path, staging: Path) -> None:
    """Move the new build into place, keeping the existing folders.

    Folders are reused rather than replaced, so a file browser or image viewer that has
    one open sees the new files. Each file is replaced in one step; files the new build
    does not have are removed.
    """
    build = path / "build"
    build.mkdir(exist_ok=True)
    keep = set()
    for source in sorted(staging.rglob("*")):
        target = build / source.relative_to(staging)
        keep.add(target)
        if source.is_dir():
            if target.exists() and not target.is_dir():
                target.unlink()
            target.mkdir(exist_ok=True)
        else:
            if target.is_dir():
                shutil.rmtree(target)
            os.replace(source, target)
    for leftover in sorted(build.rglob("*"), key=lambda p: len(p.parts), reverse=True):
        if leftover not in keep:
            if leftover.is_dir():
                shutil.rmtree(leftover)
            else:
                leftover.unlink()
