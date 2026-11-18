"""Command-line entry point: `homereno`.

Every command supports `--json` so agent skills can read results reliably.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from home_renovations import __version__, doctor
from home_renovations.construction.checks import check_renovation
from home_renovations.findings import Severity, sort_findings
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

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
