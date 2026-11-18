"""Design studies: named options for one design question, compared before choosing.

    <renovation>/studies.yaml

    compare:              # optional: studies rendered together, every combination
      - [vanity-light-height, medicine-cabinet-height]
    studies:
      vanity-light-height:
        question: How far below the ceiling should the vanity light be?
        options:
          high: { vanity-light.up: { offset: 10 in, from: ceiling, to: top } }
          low:  { vanity-light.up: { offset: 18 in, from: ceiling, to: top } }
        chosen: high          # optional; applied in normal builds
        frame: [vanity-light, medicine-cabinet, sink]   # optional; what compare shows
        wall: vanity-wall     # optional; the wall compare looks at

An option sets any number of values. Each key is `<item-id>.<setting>[.<sub-setting>]`,
and each value is written exactly as it would be in the space file.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from home_renovations.findings import Finding, Severity
from home_renovations.spec.yamlfile import read_yaml

STUDY_KEYS = {"question", "options", "chosen", "frame", "wall"}
ITEM_LISTS = ("walls", "openings", "elements", "finishes")


@dataclass
class Study:
    id: str
    question: str
    options: dict[str, dict[str, Any]]
    chosen: str | None
    frame: list[str] = field(default_factory=list)
    wall: str | None = None  # the wall `compare` shows; by default the one most items are on

    @property
    def items(self) -> list[str]:
        """Items this study changes, in the order they first appear."""
        seen: dict[str, None] = {}
        for values in self.options.values():
            for key in values:
                seen.setdefault(key.split(".", 1)[0], None)
        return list(seen)


def comparison_groups(root: Path, studies: list[Study]) -> list[list[str]]:
    """Studies compared together (listed under `compare:`), then every other study alone."""
    path = root / "studies.yaml"
    raw = read_yaml(path, "studies.yaml")[0] if path.is_file() else {}
    known = {s.id for s in studies}
    groups = [
        [str(i) for i in group if str(i) in known]
        for group in (raw.get("compare") or [] if isinstance(raw, dict) else [])
        if isinstance(group, list)
    ]
    groups = [g for g in groups if g]
    grouped = {i for g in groups for i in g}
    return groups + [[s.id] for s in studies if s.id not in grouped]


def load_studies(root: Path) -> tuple[list[Study], list[Finding]]:
    path = root / "studies.yaml"
    if not path.is_file():
        return [], []
    raw, findings = read_yaml(path, "studies.yaml")
    studies: list[Study] = []

    def error(where: str, summary: str, subject: str | None = None) -> None:
        findings.append(Finding("bad-study", Severity.ERROR, summary, subject, where))

    if isinstance(raw, dict):
        for key in raw.keys() - {"studies", "compare"}:
            error(
                f"studies.yaml › {key}",
                f"'{key}' is not a setting here. Allowed: compare, studies.",
            )
        for group in raw.get("compare") or []:
            for study_id in group if isinstance(group, list) else [group]:
                if study_id not in (raw.get("studies") or {}):
                    error("studies.yaml › compare", f"'{study_id}' in 'compare' is not a study.")
    entries = raw.get("studies") if isinstance(raw, dict) else None
    if not isinstance(entries, dict):
        error("studies.yaml", "studies.yaml should have a 'studies' section with named studies.")
        return [], findings

    for study_id, data in entries.items():
        where = f"studies.yaml › {study_id}"
        if not isinstance(data, dict):
            error(where, f"Study '{study_id}' should be a list of named settings.", study_id)
            continue
        for key in data.keys() - STUDY_KEYS:
            error(
                f"{where} › {key}",
                f"'{key}' is not a study setting. Allowed: {', '.join(sorted(STUDY_KEYS))}.",
                study_id,
            )
        options = data.get("options")
        if not isinstance(options, dict) or not options:
            error(f"{where} › options", f"Study '{study_id}' needs at least one option.", study_id)
            continue
        if not all(isinstance(v, dict) and v for v in options.values()):
            error(
                f"{where} › options",
                "Each option must set at least one value, like 'medicine-cabinet.up.at: 0.5'.",
                study_id,
            )
            continue
        chosen = data.get("chosen")
        if chosen is not None and chosen not in options:
            error(
                f"{where} › chosen",
                f"'{chosen}' is not one of the options of '{study_id}' ({', '.join(options)}).",
                study_id,
            )
            chosen = None
        study = Study(
            str(study_id),
            str(data.get("question", study_id)),
            {str(k): dict(v) for k, v in options.items()},
            None if chosen is None else str(chosen),
            [str(f) for f in data.get("frame") or []],
            None if data.get("wall") is None else str(data["wall"]),
        )
        if study.chosen is None:
            findings.append(
                Finding(
                    "open-study",
                    Severity.DECISION,
                    f"Open design choice: {study.question}",
                    study.id,
                    where,
                    tuple(study.options),
                )
            )
        studies.append(study)
    return studies, findings


def selected_overrides(
    studies: list[Study], selection: dict[str, str] | None
) -> tuple[dict[str, Any], list[Finding]]:
    """Merge the values set by each study's selected option (or its chosen one)."""
    selection = selection or {}
    findings: list[Finding] = []
    overrides: dict[str, Any] = {}
    owner: dict[str, str] = {}
    for study in studies:
        option = selection.get(study.id, study.chosen)
        if option is None:
            continue
        if option not in study.options:
            findings.append(
                Finding(
                    "bad-study",
                    Severity.ERROR,
                    f"'{option}' is not one of the options of '{study.id}'.",
                    study.id,
                    "studies.yaml",
                )
            )
            continue
        for key, value in study.options[option].items():
            if key in owner and owner[key] != study.id:
                findings.append(
                    Finding(
                        "study-conflict",
                        Severity.ERROR,
                        f"Studies '{owner[key]}' and '{study.id}' both set '{key}'.",
                        study.id,
                        "studies.yaml",
                    )
                )
                continue
            owner[key] = study.id
            overrides[key] = value
    return overrides, findings


def apply_overrides(
    raw_spaces: dict[str, Any], overrides: dict[str, Any]
) -> tuple[dict[str, Any], list[Finding]]:
    """Return copies of the raw space files with the overrides written in."""
    spaces = copy.deepcopy(raw_spaces)
    findings: list[Finding] = []
    for key, value in overrides.items():
        item_id, _, path = key.partition(".")
        target = _find_item(spaces, item_id)
        if target is None or not path:
            findings.append(
                Finding(
                    "bad-study",
                    Severity.ERROR,
                    f"A study sets '{key}', but there is no item '{item_id}' with that setting.",
                    item_id,
                    "studies.yaml",
                )
            )
            continue
        *parents, last = path.split(".")
        node = target
        for part in parents:
            if not isinstance(node.get(part), dict):
                node[part] = {}
            node = node[part]
        node[last] = copy.deepcopy(value)
    return spaces, findings


def _find_item(spaces: dict[str, Any], item_id: str) -> dict[str, Any] | None:
    for raw in spaces.values():
        if not isinstance(raw, dict):
            continue
        for section in ITEM_LISTS:
            for item in raw.get(section) or []:
                if isinstance(item, dict) and item.get("id") == item_id:
                    return item
    return None
