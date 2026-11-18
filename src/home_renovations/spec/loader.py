"""Read a renovation folder into the spec model, collecting findings instead of stopping.

Layout:
    <renovation>/renovation.yaml
    <renovation>/spaces/<space>.yaml
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from home_renovations.findings import Finding, Severity
from home_renovations.spec.materials import load_materials
from home_renovations.spec.model import (
    MOUNTS,
    OPENING_KINDS,
    ORIENTATIONS,
    PATTERNS,
    SIDES,
    SIZE_KEYS,
    STUD_SIZES,
    STUD_THICKNESS,
    TURNS,
    UNKNOWN,
    UNKNOWN_REF,
    Between,
    Element,
    Feature,
    Finish,
    Framing,
    Layer,
    Layout,
    Mark,
    Opening,
    Placement,
    Position,
    Region,
    Renovation,
    Space,
    Wall,
    WallSpan,
)
from home_renovations.spec.studies import apply_overrides, load_studies, selected_overrides
from home_renovations.spec.units import MM_PER, LengthError, is_rough, is_tbd, parse_length
from home_renovations.spec.yamlfile import read_yaml

RENOVATION_KEYS = {"renovation", "title", "default_unit", "phases", "spaces"}
SPACE_KEYS = {"space", "ceiling", "walls", "openings", "floor", "elements", "finishes"}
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

    raw, yaml_findings = read_yaml(spec_file, "renovation.yaml")
    where = "renovation.yaml"
    unit = raw.get("default_unit") if isinstance(raw, dict) else None
    reader = Reader(unit if unit in MM_PER else None)
    reader.findings += yaml_findings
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
        raw_spaces[rel], space_findings = read_yaml(space_file, rel)
        reader.findings += space_findings

    studies, study_findings = load_studies(path)
    renovation.studies = studies
    overrides, override_findings = selected_overrides(studies, selection)
    raw_spaces, apply_findings = apply_overrides(raw_spaces, overrides)
    reader.findings += study_findings + override_findings + apply_findings

    for rel, raw_space in raw_spaces.items():
        renovation.spaces.append(_read_space(reader, raw_space, rel))
    renovation.tiles, tile_findings = load_materials(path, reader.default_unit)
    reader.findings += tile_findings
    return renovation, reader.findings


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
    finishes = [
        f
        for i, node in enumerate(r.items(data.get("finishes"), f"{rel} › finishes"))
        if (f := _read_finish(r, node, f"{rel} › finishes › {i + 1}")) is not None
    ]
    return Space(space_id, rel, ceiling, walls, openings, layers, elements, finishes)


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


FINISH_KEYS = {"id", "phase", "region", "field", "features"}
REGION_KEYS = {"walls", "bottom", "top", "floor", "except", "opening"}
SPAN_KEYS = {"wall", "start", "end", "bottom", "top"}
LAYOUT_KEYS = {"tile", "pattern", "offset", "orientation", "along"}
BORDER_KEYS = {"tile", "sides", "width"}
BAND_KEYS = {"tile", "width", "at", "wall", "center"}


def _mark(r: Reader, value: Any, where: str, describe: str, subject: str) -> Mark | None:
    """A starting point with an optional distance: 'tub.top' or {offset: 2 in, from: ...}."""
    if value is None:
        return None
    if isinstance(value, str):
        return Mark(value, 0.0)
    data = r.mapping(value, where, {"offset", "from"})
    datum = r.text(data, "from", where)
    if datum is None:
        return None
    return Mark(datum, r.length(data, "offset", where, describe, subject))


def _layout(r: Reader, raw: Any, where: str, subject: str) -> Layout | None:
    data = r.mapping(raw, where, LAYOUT_KEYS)
    tile = r.text(data, "tile", where)
    if tile is None:
        return None
    pattern = str(data.get("pattern", "offset"))
    if pattern not in PATTERNS:
        r.error(
            "bad-pattern",
            f"{where} › pattern",
            f"Pattern must be one of: {', '.join(PATTERNS)}.",
            subject,
        )
    offset = data.get("offset", 0.5)
    if isinstance(offset, str) and "/" in offset:
        num, _, den = offset.partition("/")
        offset = float(num) / float(den)
    if isinstance(offset, bool) or not isinstance(offset, int | float) or not 0 <= offset < 1:
        r.error(
            "bad-pattern",
            f"{where} › offset",
            "'offset' is the share of a tile each row shifts: a number like 1/3 or 0.5.",
            subject,
        )
        offset = 0.5
    orientation = str(data.get("orientation", "horizontal"))
    if orientation not in ORIENTATIONS:
        r.error(
            "bad-pattern",
            f"{where} › orientation",
            f"Orientation must be one of: {', '.join(ORIENTATIONS)}.",
            subject,
        )
    along = data.get("along")
    return Layout(tile, pattern, float(offset), orientation, None if along is None else str(along))


def _feature(r: Reader, raw: Any, where: str, subject: str) -> Feature | None:
    if not (isinstance(raw, dict) and len(raw) == 1):
        r.error("bad-feature", where, "Each feature is one of: border, band.", subject)
        return None
    kind, value = next(iter(raw.items()))
    here = f"{where} › {kind}"
    if kind == "border":
        data = r.mapping(value, here, BORDER_KEYS)
        sides = data.get("sides", "all")
        sides = SIDES if sides == "all" else tuple(str(s) for s in sides or [])
        for side in sides:
            if side not in SIDES:
                r.error(
                    "bad-feature",
                    f"{here} › sides",
                    f"'{side}' is not a side. Use: {', '.join(SIDES)}, or all.",
                    subject,
                )
        tile = r.text(data, "tile", here)
        width = r.length(data, "width", here, "the width of the border", subject, required=False)
        return Feature("border", tile, sides, width) if tile else None
    if kind == "band":
        data = r.mapping(value, here, BAND_KEYS)
        tile = r.text(data, "tile", here)
        fill = data.get("width") == "fill"
        width = (
            None
            if fill
            else r.length(data, "width", here, "the height of the band", subject, required=False)
        )
        at = _mark(r, data.get("at"), f"{here} › at", "where the band starts", subject)
        wall = data.get("wall")
        center = _mark(
            r, data.get("center"), f"{here} › center", "where the band is centered", subject
        )
        if (at is None) == (wall is None or center is None):
            r.error(
                "missing-value",
                here,
                "A band runs across, with 'at' (like {offset: 48 in, from: subfloor}), or up "
                "a wall, with 'wall' and 'center' (like {offset: 16 in, from: left-corner}).",
                subject,
            )
        if tile is None:
            return None
        if fill and wall is None:
            r.error(
                "bad-feature",
                f"{here} › width",
                "'width: fill' works for bands that run up a wall.",
                subject,
            )
        return Feature(
            "band", tile, (), width, at, None if wall is None else str(wall), center, fill
        )
    r.error("bad-feature", where, f"'{kind}' is not a feature. Use: border, band.", subject)
    return None


def _read_finish(r: Reader, raw: Any, where: str) -> Finish | None:
    data = r.mapping(raw, where, FINISH_KEYS)
    fid = r.text(data, "id", where) or "?"
    where = where.rsplit(" › ", 1)[0] + f" › {fid}"
    region_raw = r.mapping(data.get("region") or {}, f"{where} › region", REGION_KEYS)
    region = Region(
        floor=bool(region_raw.get("floor", False)),
        except_=[str(x) for x in region_raw.get("except") or []],
        opening=region_raw.get("opening"),
    )
    for i, span in enumerate(r.items(region_raw.get("walls"), f"{where} › region › walls")):
        here = f"{where} › region › walls › {i + 1}"
        span_data = r.mapping(span, here, SPAN_KEYS)
        wall = r.text(span_data, "wall", here)
        if wall is None:
            continue
        start = _mark(r, span_data.get("start"), f"{here} › start", "where it starts", fid)
        end = _mark(r, span_data.get("end"), f"{here} › end", "where it ends", fid)
        bottom = _mark(r, span_data.get("bottom"), f"{here} › bottom", "where it starts", fid)
        top = _mark(r, span_data.get("top"), f"{here} › top", "where it stops", fid)
        region.walls.append(
            WallSpan(
                wall,
                start or Mark("left-corner", 0.0),
                end or Mark("right-corner", 0.0),
                bottom,
                top,
            )
        )
    if region.walls:
        region.bottom = _mark(
            r, region_raw.get("bottom"), f"{where} › region › bottom", "where the tile starts", fid
        )
        region.top = _mark(
            r, region_raw.get("top"), f"{where} › region › top", "where the tile stops", fid
        )
        if any(
            (s.bottom or region.bottom) is None or (s.top or region.top) is None
            for s in region.walls
        ):
            r.error(
                "missing-value",
                f"{where} › region",
                "Tile on walls needs a 'bottom' and a 'top', like tub.top and ceiling.",
                fid,
            )
    kinds = sum([bool(region.walls), region.floor, region.opening is not None])
    if kinds != 1:
        r.error(
            "bad-region",
            f"{where} › region",
            "A region is one of: walls (with bottom and top), floor: true, or an opening.",
            fid,
        )
    field_raw = data.get("field")
    layout = _layout(r, field_raw, f"{where} › field", fid) if field_raw else None
    features = [
        f
        for i, raw_f in enumerate(r.items(data.get("features"), f"{where} › features"))
        if (f := _feature(r, raw_f, f"{where} › features › {i + 1}", fid)) is not None
    ]
    if layout is None and not features:
        r.error("missing-value", where, "A finish needs a 'field' tile or features.", fid)
    return Finish(fid, r.text(data, "phase", where), region, layout, features, where)
