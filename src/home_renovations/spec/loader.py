"""Read a renovation folder into the spec model, collecting findings instead of stopping.

Layout:
    <renovation>/renovation.yaml
    <renovation>/spaces/<space>.yaml
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from home_renovations.findings import Finding, Severity
from home_renovations.spec.model import (
    MOUNTS,
    OPENING_KINDS,
    SIZE_KEYS,
    STUD_SIZES,
    STUD_THICKNESS,
    TURNS,
    UNKNOWN,
    UNKNOWN_REF,
    Between,
    Element,
    Framing,
    Layer,
    Opening,
    Placement,
    Position,
    Renovation,
    Space,
    Wall,
)
from home_renovations.spec.studies import apply_overrides, load_studies, selected_overrides
from home_renovations.spec.units import MM_PER, LengthError, is_rough, is_tbd, parse_length

RENOVATION_KEYS = {"renovation", "title", "default_unit", "phases", "spaces"}
SPACE_KEYS = {"space", "ceiling", "walls", "openings", "floor", "elements"}
WALL_KEYS = {"id", "length", "turn", "framing"}
FRAMING_KEYS = {"stud", "spacing", "studs"}
OPENING_KEYS = {"id", "wall", "kind", "phase", "width", "height", "depth", "along", "up"}
ELEMENT_KEYS = {
    "id",
    "type",
    "phase",
    "mount",
    "wall",
    "along",
    "up",
    "plan",
    "back_to",
    "fills",
    "size",
    "notes",
}
LAYER_KEYS = {"material", "thickness", "phase"}
POSITION_KEYS = {"offset", "from", "to"}
BETWEEN_KEYS = {"between", "at"}


class Reader:
    def __init__(self, default_unit: str | None) -> None:
        self.default_unit = default_unit
        self.findings: list[Finding] = []

    def error(self, id: str, where: str, summary: str, subject: str | None = None) -> None:
        self.findings.append(Finding(id, Severity.ERROR, summary, subject, where))

    def needed(self, where: str, summary: str, subject: str | None) -> None:
        self.findings.append(Finding("value-needed", Severity.NEEDED, summary, subject, where))

    def mapping(self, node: Any, where: str, allowed: set[str]) -> dict[str, Any]:
        if not isinstance(node, dict):
            self.error("not-a-mapping", where, "This section should be a list of named values.")
            return {}
        for key in node.keys() - allowed:
            self.error(
                "unknown-key",
                f"{where} › {key}",
                f"'{key}' is not a recognised setting here. Allowed: {', '.join(sorted(allowed))}.",
            )
        return node

    def items(self, node: Any, where: str) -> list[Any]:
        if node is None:
            return []
        if not isinstance(node, list):
            self.error("not-a-list", where, "This section should be a list.")
            return []
        return node

    def text(self, node: dict[str, Any], key: str, where: str, required: bool = True) -> str | None:
        value = node.get(key)
        if value is None:
            if required:
                self.error("missing-value", f"{where} › {key}", f"'{key}' is required here.")
            return None
        return str(value)

    def length(
        self,
        node: dict[str, Any],
        key: str,
        where: str,
        describe: str,
        subject: str | None,
        required: bool = True,
    ) -> float | None:
        here = f"{where} › {key}"
        if key not in node:
            if required:
                self.error(
                    "missing-value", here, f"'{key}' is required here ({describe}).", subject
                )
            return None
        value = node[key]
        if is_tbd(value):
            self.needed(here, f"Needed: {describe}.", subject)
            return None
        try:
            length = parse_length(value, self.default_unit)
        except LengthError as exc:
            self.error("bad-length", here, str(exc), subject)
            return None
        if is_rough(value):
            self.findings.append(
                Finding(
                    "rough-value",
                    Severity.ASSUMPTION,
                    f"Rough value for {describe}: {str(value).strip()[1:].strip()}. "
                    "Measure it to confirm.",
                    subject,
                    here,
                    ("Keep this value", "Give the measured value"),
                )
            )
        return length

    def position(
        self,
        node: dict[str, Any],
        key: str,
        where: str,
        describe: str,
        subject: str | None,
    ) -> Position | None:
        here = f"{where} › {key}"
        value = node.get(key)
        if value is None:
            return None
        if is_tbd(value):
            self.needed(here, f"Needed: {describe}.", subject)
            return UNKNOWN
        data = self.mapping(value, here, POSITION_KEYS)
        if not data:
            return None
        offset = self.length(data, "offset", here, describe, subject)
        origin = self.text(data, "from", here)
        to = self.text(data, "to", here)
        if origin is None or to is None:
            return None
        return Position(offset, origin, to)


def _placement(
    r: Reader, node: dict[str, Any], key: str, where: str, describe: str, subject: str | None
) -> Placement | None:
    value = node.get(key)
    if not (isinstance(value, dict) and "between" in value):
        return r.position(node, key, where, describe, subject)
    here = f"{where} › {key}"
    data = r.mapping(value, here, BETWEEN_KEYS)
    ends = data.get("between")
    if not (isinstance(ends, list) and len(ends) == 2 and all(isinstance(e, str) for e in ends)):
        r.error(
            "bad-between",
            f"{here} › between",
            "'between' needs exactly two starting points, like [faucet.top, light.bottom].",
            subject,
        )
        return None
    at = data.get("at")
    if is_tbd(at):
        r.needed(f"{here} › at", f"Needed: {describe} (how far between the two).", subject)
        at = None
    elif isinstance(at, bool) or not isinstance(at, int | float) or not 0 <= at <= 1:
        r.error(
            "bad-between",
            f"{here} › at",
            "'at' must be a number from 0 to 1 (0.5 leaves equal gaps).",
            subject,
        )
        return None
    return Between(ends[0], ends[1], None if at is None else float(at))


def load_renovation(
    path: Path, selection: dict[str, str] | None = None
) -> tuple[Renovation | None, list[Finding]]:
    """Load a renovation. Each study's chosen option is applied, unless `selection`
    names a different option for it."""
    path = Path(path)
    spec_file = path / "renovation.yaml"
    if not spec_file.is_file():
        finding = Finding(
            "renovation-missing",
            Severity.ERROR,
            f"There is no renovation.yaml in {path}.",
            where=str(path),
        )
        return None, [finding]

    raw = _read_yaml(spec_file)
    where = "renovation.yaml"
    unit = raw.get("default_unit") if isinstance(raw, dict) else None
    reader = Reader(unit if unit in MM_PER else None)
    data = reader.mapping(raw, where, RENOVATION_KEYS)
    if unit is not None and unit not in MM_PER:
        reader.error(
            "bad-unit",
            f"{where} › default_unit",
            f"'{unit}' is not a unit I know. Use one of: {', '.join(MM_PER)}.",
        )

    phases = [str(p) for p in reader.items(data.get("phases"), f"{where} › phases")]
    if not phases:
        reader.error("no-phases", f"{where} › phases", "List at least one construction phase.")
    for dup in {p for p in phases if phases.count(p) > 1}:
        reader.error("duplicate-phase", f"{where} › phases", f"Phase '{dup}' is listed twice.")

    renovation = Renovation(
        id=str(data.get("renovation", path.name)),
        title=str(data.get("title", path.name)),
        root=path,
        default_unit=reader.default_unit,
        phases=phases,
    )
    raw_spaces: dict[str, Any] = {}
    for name in reader.items(data.get("spaces"), f"{where} › spaces"):
        space_file = path / "spaces" / f"{name}.yaml"
        rel = f"spaces/{name}.yaml"
        if not space_file.is_file():
            reader.error("space-missing", f"{where} › spaces", f"The file {rel} does not exist.")
            continue
        raw_spaces[rel] = _read_yaml(space_file)

    studies, study_findings = load_studies(path)
    renovation.studies = studies
    overrides, override_findings = selected_overrides(studies, selection)
    raw_spaces, apply_findings = apply_overrides(raw_spaces, overrides)
    reader.findings += study_findings + override_findings + apply_findings

    for rel, raw_space in raw_spaces.items():
        renovation.spaces.append(_read_space(reader, raw_space, rel))
    return renovation, reader.findings


def _read_yaml(path: Path) -> Any:
    with path.open(encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def _read_space(r: Reader, raw: Any, rel: str) -> Space:
    data = r.mapping(raw, rel, SPACE_KEYS)
    space_id = str(data.get("space", Path(rel).stem))
    ceiling = r.position(data, "ceiling", rel, "the ceiling height", space_id)
    if "ceiling" not in data:
        r.error("missing-value", f"{rel} › ceiling", "The ceiling height is required.", space_id)

    walls = [
        _read_wall(r, node, f"{rel} › walls › {i + 1}")
        for i, node in enumerate(r.items(data.get("walls"), f"{rel} › walls"))
    ]
    openings = [
        _read_opening(r, node, f"{rel} › openings › {i + 1}")
        for i, node in enumerate(r.items(data.get("openings"), f"{rel} › openings"))
    ]
    floor = r.mapping(data.get("floor") or {}, f"{rel} › floor", {"layers"})
    layers = [
        _read_layer(r, node, f"{rel} › floor › layers › {i + 1}")
        for i, node in enumerate(r.items(floor.get("layers"), f"{rel} › floor › layers"))
    ]
    elements = [
        _read_element(r, node, f"{rel} › elements › {i + 1}")
        for i, node in enumerate(r.items(data.get("elements"), f"{rel} › elements"))
    ]
    return Space(space_id, rel, ceiling, walls, openings, layers, elements)


def _read_wall(r: Reader, raw: Any, where: str) -> Wall:
    data = r.mapping(raw, where, WALL_KEYS)
    wall_id = r.text(data, "id", where) or "?"
    where = where.rsplit(" › ", 1)[0] + f" › {wall_id}"
    length = r.length(
        data,
        "length",
        where,
        f"the length of wall '{wall_id}', corner to corner along the face of the studs",
        wall_id,
    )
    turn = str(data.get("turn", "right"))
    if turn not in TURNS:
        r.error("bad-turn", f"{where} › turn", "'turn' must be 'right' or 'left'.", wall_id)
    framing = (
        _read_framing(r, data["framing"], f"{where} › framing", wall_id)
        if ("framing" in data)
        else None
    )
    return Wall(wall_id, length, turn, framing, where)


def _read_framing(r: Reader, raw: Any, where: str, wall_id: str) -> Framing | None:
    data = r.mapping(raw, where, FRAMING_KEYS)
    stud = str(data.get("stud", ""))
    if is_tbd(stud):
        r.needed(
            f"{where} › stud", f"Needed: the stud size on wall '{wall_id}' (2x4 or 2x6).", wall_id
        )
        width, depth = STUD_THICKNESS, None
    elif stud not in STUD_SIZES:
        r.error(
            "bad-stud",
            f"{where} › stud",
            f"Stud size must be one of: {', '.join(STUD_SIZES)}.",
            wall_id,
        )
        return None
    else:
        width, depth = STUD_SIZES[stud]
    spacing = r.length(
        data,
        "spacing",
        where,
        f"the stud spacing on wall '{wall_id}', center to center",
        wall_id,
        required=False,
    )
    studs = None
    if "studs" in data:
        studs = []
        for i, node in enumerate(r.items(data["studs"], f"{where} › studs")):
            pos = r.position(
                {"at": node},
                "at",
                f"{where} › studs › {i + 1}",
                f"the position of stud {i + 1} on wall '{wall_id}'",
                wall_id,
            )
            if pos:
                studs.append(pos)
    return Framing(stud, width, depth, spacing, studs, where)


def _read_opening(r: Reader, raw: Any, where: str) -> Opening:
    data = r.mapping(raw, where, OPENING_KEYS)
    oid = r.text(data, "id", where) or "?"
    where = where.rsplit(" › ", 1)[0] + f" › {oid}"
    wall = data.get("wall")
    if is_tbd(wall):
        r.needed(f"{where} › wall", f"Needed: which wall opening '{oid}' is in.", oid)
        wall = UNKNOWN_REF
    kind = r.text(data, "kind", where) or "?"
    if kind not in OPENING_KINDS:
        r.error(
            "bad-kind",
            f"{where} › kind",
            f"Opening kind must be one of: {', '.join(OPENING_KINDS)}.",
            oid,
        )
    return Opening(
        id=oid,
        wall=str(wall) if wall is not None else None,
        kind=kind,
        phase=r.text(data, "phase", where, required=False),
        width=r.length(data, "width", where, f"the width of opening '{oid}'", oid),
        height=r.length(data, "height", where, f"the height of opening '{oid}'", oid),
        depth=r.length(
            data,
            "depth",
            where,
            f"how deep recess '{oid}' goes into the wall",
            oid,
            required=kind == "recess",
        ),
        along=_placement(r, data, "along", where, f"where opening '{oid}' is along its wall", oid),
        up=_placement(r, data, "up", where, f"how high opening '{oid}' is", oid),
        where=where,
    )


def _read_layer(r: Reader, raw: Any, where: str) -> Layer:
    data = r.mapping(raw, where, LAYER_KEYS)
    material = r.text(data, "material", where) or "?"
    return Layer(
        material=material,
        thickness=r.length(data, "thickness", where, f"the thickness of the {material}", None),
        phase=r.text(data, "phase", where),
        where=where,
    )


def _read_element(r: Reader, raw: Any, where: str) -> Element:
    data = r.mapping(raw, where, ELEMENT_KEYS)
    eid = r.text(data, "id", where) or "?"
    where = where.rsplit(" › ", 1)[0] + f" › {eid}"
    mount = r.text(data, "mount", where, required=False)
    if mount is not None and mount not in MOUNTS:
        r.error("bad-mount", f"{where} › mount", "'mount' must be 'wall' or 'plan'.", eid)

    wall = data.get("wall")
    if is_tbd(wall):
        r.needed(f"{where} › wall", f"Needed: which wall '{eid}' goes on.", eid)
        wall = UNKNOWN_REF

    plan = None
    if "plan" in data:
        if is_tbd(data["plan"]):
            r.needed(f"{where} › plan", f"Needed: where '{eid}' is in the room.", eid)
            plan = [UNKNOWN, UNKNOWN]
        else:
            plan = []
            for i, node in enumerate(r.items(data["plan"], f"{where} › plan")):
                pos = r.position(
                    {"at": node},
                    "at",
                    f"{where} › plan › {i + 1}",
                    f"where '{eid}' is in the room",
                    eid,
                )
                if pos:
                    plan.append(pos)

    size_node = r.mapping(data.get("size") or {}, f"{where} › size", set(SIZE_KEYS))
    size = {
        key: r.length(size_node, key, f"{where} › size", f"the {key} of '{eid}'", eid)
        for key in SIZE_KEYS
        if key in size_node
    }
    back_to = data.get("back_to")
    if is_tbd(back_to):
        r.needed(f"{where} › back_to", f"Needed: which wall the back of '{eid}' faces.", eid)
        back_to = UNKNOWN_REF

    return Element(
        id=eid,
        type=r.text(data, "type", where) or "?",
        phase=r.text(data, "phase", where),
        mount=mount,
        wall=str(wall) if wall is not None else None,
        along=_placement(r, data, "along", where, f"where '{eid}' is along its wall", eid),
        up=_placement(r, data, "up", where, f"how high '{eid}' is", eid),
        plan=plan,
        back_to=str(back_to) if back_to is not None else None,
        fills=r.text(data, "fills", where, required=False),
        size=size,
        notes=r.text(data, "notes", where, required=False),
        where=where,
    )
