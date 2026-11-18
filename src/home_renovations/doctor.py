"""Check that the tools the pipeline needs are installed and usable.

Messages are written for people who are not programmers: agent skills relay
them to the user as-is, so each failed check says what is wrong and how to fix it.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path

MIN_BLENDER = (5, 1)

BONSAI_PROBE = (
    "import sys, bpy; "
    "is_bonsai = lambda k: k == 'bonsai' or k.endswith('.bonsai'); "
    "enabled = any(is_bonsai(k) for k in bpy.context.preferences.addons.keys()); "
    "loaded = any(is_bonsai(k) for k in sys.modules) and hasattr(bpy.ops.bim, 'create_project'); "
    "print('BONSAI_LOADED' if enabled and loaded else "
    "'BONSAI_BROKEN' if enabled else 'BONSAI_MISSING')"
)

Runner = Callable[[Sequence[str]], subprocess.CompletedProcess[str]]
Which = Callable[[str], str | None]


@dataclass(frozen=True)
class Check:
    id: str
    ok: bool
    summary: str
    fix: str | None = None

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


def _run(cmd: Sequence[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(list(cmd), capture_output=True, text=True, timeout=180, check=False)


def parse_blender_version(output: str) -> tuple[int, int, int] | None:
    match = re.search(r"Blender\s+(\d+)\.(\d+)(?:\.(\d+))?", output)
    if not match:
        return None
    major, minor, patch = match.groups()
    return int(major), int(minor), int(patch or 0)


def has_bundled_python(blender_path: Path, version: tuple[int, int, int]) -> bool:
    """Official Blender builds ship their own Python next to the executable."""
    return (blender_path.parent / f"{version[0]}.{version[1]}" / "python").is_dir()


def run_checks(run: Runner = _run, which: Which = shutil.which) -> list[Check]:
    checks: list[Check] = []

    blender = which("blender")
    if blender is None:
        checks.append(
            Check(
                "blender-installed",
                False,
                "Blender is not installed (or not on your PATH).",
                "Install the official Blender build from blender.org and link it into "
                "~/.local/bin. See the README's Install section.",
            )
        )
    else:
        checks.extend(_blender_checks(Path(blender).resolve(), run))

    inkscape = which("inkscape")
    checks.append(
        Check("inkscape-installed", True, "Inkscape is installed.")
        if inkscape
        else Check(
            "inkscape-installed",
            False,
            "Inkscape is not installed. It is needed to turn drawings into PDFs.",
            "Install it with your package manager, e.g. `sudo pacman -Syu inkscape`.",
        )
    )

    checks.append(_ifcopenshell_check())
    return checks


def _blender_checks(blender: Path, run: Runner) -> list[Check]:
    result = run([str(blender), "--version"])
    version = parse_blender_version(result.stdout)
    if version is None:
        return [
            Check(
                "blender-installed",
                False,
                f"Found Blender at {blender}, but could not read its version.",
                "Run `blender --version` yourself to see what is wrong.",
            )
        ]

    label = ".".join(map(str, version))
    checks = [Check("blender-installed", True, f"Blender {label} is installed at {blender}.")]

    if version[:2] < MIN_BLENDER:
        checks.append(
            Check(
                "blender-version",
                False,
                f"Blender {label} is too old; version "
                f"{MIN_BLENDER[0]}.{MIN_BLENDER[1]} or newer is needed.",
                "Install a newer official build from blender.org.",
            )
        )
        return checks

    if not has_bundled_python(blender, version):
        checks.append(
            Check(
                "blender-official-build",
                False,
                "This Blender comes from your Linux distribution and uses the system Python. "
                "Bonsai's compiled parts may not load with it.",
                "Install the official Blender build from blender.org instead of the distro package.",
            )
        )
        return checks

    checks.append(Check("blender-official-build", True, "Blender is an official build."))

    probe = run([str(blender), "--background", "--python-expr", BONSAI_PROBE])
    if "BONSAI_LOADED" in probe.stdout:
        checks.append(Check("bonsai-enabled", True, "The Bonsai add-on is installed and working."))
    elif "BONSAI_BROKEN" in probe.stdout:
        checks.append(
            Check(
                "bonsai-enabled",
                False,
                "The Bonsai add-on is enabled, but it failed to load inside Blender.",
                "Open Blender and check Edit > Preferences > Add-ons > Bonsai for an error "
                "message, or reinstall Bonsai.",
            )
        )
    else:
        checks.append(
            Check(
                "bonsai-enabled",
                False,
                "The Bonsai add-on is not installed or not enabled in Blender.",
                "Run `blender --online-mode --command extension install --sync --enable bonsai`.",
            )
        )
    return checks


def _ifcopenshell_check() -> Check:
    try:
        import ifcopenshell
    except ImportError:
        return Check(
            "ifcopenshell-importable",
            False,
            "The ifcopenshell library is missing from this tool's Python environment.",
            "Run `uv sync` in the home-renovations folder.",
        )
    return Check(
        "ifcopenshell-importable", True, f"ifcopenshell {ifcopenshell.version} is available."
    )
