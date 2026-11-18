"""Command-line entry point: `homereno`.

Every command supports `--json` so agent skills can read results reliably.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from home_renovations import __version__, compare, doctor, render
from home_renovations.construction.checks import check_renovation
from home_renovations.construction.geometry import Scene, build_scenes
from home_renovations.findings import Finding, Severity, sort_findings
from home_renovations.ifc.writer import write_ifc
from home_renovations.library import load_catalog
from home_renovations.spec.loader import load_renovation

SECTION_TITLES = {
    Severity.ERROR: "Problems to fix",
    Severity.NEEDED: "Still needed",
    Severity.DECISION: "Decisions to make",
    Severity.ASSUMPTION: "Assumptions to confirm",
    Severity.NOTE: "Notes",
}


def _cmd_doctor(args: argparse.Namespace) -> int:
    checks = doctor.run_checks()
    if args.json:
        print(json.dumps([c.to_dict() for c in checks], indent=2))
    else:
        for check in checks:
            mark = "ok  " if check.ok else "FAIL"
            print(f"[{mark}] {check.summary}")
            if not check.ok and check.fix:
                print(f"       Fix: {check.fix}")
    return 0 if all(c.ok for c in checks) else 1


def _cmd_check(args: argparse.Namespace) -> int:
    renovation, findings = load_renovation(Path(args.renovation))
    if renovation is not None:
        findings += check_renovation(renovation, load_catalog())
    findings = sort_findings(findings)

    if args.json:
        print(json.dumps([f.to_dict() for f in findings], indent=2))
    elif not findings:
        print("No problems found.")
    else:
        for severity, title in SECTION_TITLES.items():
            group = [f for f in findings if f.severity == severity]
            if not group:
                continue
            print(f"\n{title} ({len(group)})")
            for f in group:
                print(f"  - {f.summary}")
                for option in f.options:
                    print(f"      option: {option}")
                if f.where:
                    print(f"      in: {f.where}")
    return 1 if any(f.severity == Severity.ERROR for f in findings) else 0


def _print_findings(findings: list[Finding], as_json: bool) -> None:
    findings = sort_findings(findings)
    if as_json:
        print(json.dumps([f.to_dict() for f in findings], indent=2))
        return
    for severity, title in SECTION_TITLES.items():
        group = [f for f in findings if f.severity == severity]
        if group:
            print(f"\n{title} ({len(group)})")
            for f in group:
                print(f"  - {f.summary}")


def _build(path: Path) -> tuple[list[Scene], Path | None, list[Finding]]:
    renovation, findings = load_renovation(path)
    if renovation is None or any(f.severity == Severity.ERROR for f in findings):
        return [], None, findings
    catalog = load_catalog()
    findings = [f for f in check_renovation(renovation, catalog) if f.severity == Severity.ERROR]
    if findings:
        return [], None, findings
    scenes = build_scenes(renovation, catalog)
    findings = [f for scene in scenes for f in scene.findings]
    if not all(scene.walls for scene in scenes):
        return scenes, None, findings
    model = write_ifc(scenes, renovation.title, path / "build" / "model.ifc")
    return scenes, model, findings


def _cmd_build(args: argparse.Namespace) -> int:
    _, model, findings = _build(Path(args.renovation))
    if args.json:
        _print_findings(findings, True)
    else:
        print(f"Model written to {model}" if model else "The model could not be built.")
        _print_findings(findings, False)
    return 0 if model else 1


def _cmd_render(args: argparse.Namespace) -> int:
    path = Path(args.renovation)
    scenes, model, findings = _build(path)
    if model is None:
        print("The model could not be built, so there is nothing to render.")
        _print_findings(findings, args.json)
        return 1
    out_dir = path / "build" / "renders"
    outputs = []
    for scene in scenes:
        job = render.plan_job(scene, model, out_dir, samples=args.samples)
        result = render.run_blender(job, path / "build" / f"render-{scene.space}.json")
        done = [
            line.split(" ", 1)[1]
            for line in result.stdout.splitlines()
            if line.startswith("RENDERED ")
        ]
        expected = sum(len(run["views"]) for run in job["runs"])
        if result.returncode != 0 or len(done) != expected:
            print("Blender could not finish the renders. Its last messages:")
            print("\n".join((result.stdout + result.stderr).splitlines()[-20:]))
            return 1
        outputs += done
    if args.json:
        print(
            json.dumps(
                {"renders": outputs, "findings": [f.to_dict() for f in sort_findings(findings)]},
                indent=2,
            )
        )
    else:
        print("Renders:")
        for output in outputs:
            print(f"  {output}")
        _print_findings(findings, False)
    return 0


def _cmd_compare(args: argparse.Namespace) -> int:
    plan = compare.plan_compare(Path(args.renovation), args.studies, samples=args.samples)
    if plan.findings or not plan.cells:
        _print_findings(plan.findings, args.json)
        return 1
    if plan.job:
        result = render.run_blender(plan.job, plan.out.with_suffix(".json"))
        expected = sum(len(run["views"]) for run in plan.job["runs"])
        done = [line for line in result.stdout.splitlines() if line.startswith("RENDERED ")]
        if result.returncode != 0 or len(done) != expected:
            print("Blender could not finish the renders. Its last messages:")
            print("\n".join((result.stdout + result.stderr).splitlines()[-20:]))
            return 1
    grid = compare.compose_grid(plan)
    problems = {
        ", ".join(f"{k}={v}" for k, v in cell.selection.items()): cell.problems
        for cell in plan.cells
        if cell.problems
    }
    if args.json:
        print(json.dumps({"grid": str(grid), "problems": problems}, indent=2))
    else:
        print(f"Comparison: {grid}")
        for combo, issues in problems.items():
            print(f"  {combo}:")
            for issue in issues:
                print(f"    - {issue}")
    return 0


NAVIGATION_HELP = """\
Blender is opening the model (it takes a few seconds). The ceiling is hidden.

  Orbit:          middle mouse drag (no middle button: Edit > Preferences > Input >
                  Emulate 3 Button Mouse, then Alt + left drag)
  Pan / zoom:     Shift + middle mouse drag / scroll wheel
  Walk around:    Shift + ` (backtick), then W A S D to move, mouse to look,
                  E / Q for up / down, left click to stop
  Views:          numpad 7 top, 1 front, 3 side, 0 back to normal
  Inspect:        click an object; its IFC data is in the panel on the right (N key)
  Hide / unhide:  H hides the selected object, Alt + H shows everything again
"""


def _cmd_open(args: argparse.Namespace) -> int:
    _, model, findings = _build(Path(args.renovation))
    if model is None:
        print("The model could not be built, so there is nothing to open.")
        _print_findings(findings, False)
        return 1
    pid = render.open_in_blender(model)
    print(f"Opened {model} in Blender (process {pid}).\n")
    print(NAVIGATION_HELP)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="homereno", description=__doc__)
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_doctor = sub.add_parser("doctor", help="check that required tools are installed")
    p_doctor.add_argument("--json", action="store_true", help="machine-readable output")
    p_doctor.set_defaults(func=_cmd_doctor)

    p_check = sub.add_parser("check", help="validate a renovation spec and list findings")
    p_check.add_argument("renovation", help="path to the renovation folder")
    p_check.add_argument("--json", action="store_true", help="machine-readable output")
    p_check.set_defaults(func=_cmd_check)

    p_build = sub.add_parser("build", help="build the IFC model into <renovation>/build/")
    p_build.add_argument("renovation", help="path to the renovation folder")
    p_build.add_argument("--json", action="store_true", help="machine-readable output")
    p_build.set_defaults(func=_cmd_build)

    p_render = sub.add_parser("render", help="build the model and render views of it")
    p_render.add_argument("renovation", help="path to the renovation folder")
    p_render.add_argument("--samples", type=int, default=128, help="render quality")
    p_render.add_argument("--json", action="store_true", help="machine-readable output")
    p_render.set_defaults(func=_cmd_render)

    p_compare = sub.add_parser(
        "compare", help="render every combination of options of one or more design studies"
    )
    p_compare.add_argument("renovation", help="path to the renovation folder")
    p_compare.add_argument("studies", nargs="+", help="study names from studies.yaml")
    p_compare.add_argument("--samples", type=int, default=96, help="render quality")
    p_compare.add_argument("--json", action="store_true", help="machine-readable output")
    p_compare.set_defaults(func=_cmd_compare)

    p_open = sub.add_parser("open", help="build the model and open it in Blender to explore")
    p_open.add_argument("renovation", help="path to the renovation folder")
    p_open.set_defaults(func=_cmd_open)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
