"""Construction checks. Each check returns findings in plain language."""

from __future__ import annotations

import math
from dataclasses import dataclass

from home_renovations.findings import Finding, Severity
from home_renovations.library import Catalog, CatalogType
from home_renovations.spec.model import (
    ALONG_FROM,
    ALONG_TO,
    CEILING_FROM,
    CEILING_TO,
    ELEMENT_EDGES,
    PLAN_TO,
    SIZE_KEYS,
    UNKNOWN_REF,
    UP_FROM,
    UP_TO,
    Between,
    Element,
    Opening,
    Placement,
    Position,
    Renovation,
    Space,
    Wall,
)
from home_renovations.spec.units import format_length

CLOSURE_TOLERANCE_MM = 6.35  # 1/4 in


@dataclass
class Context:
    renovation: Renovation
    space: Space
    catalog: Catalog
    unit: str
    findings: list[Finding]

    def add(
        self,
        id: str,
        severity: Severity,
        summary: str,
        subject: str | None,
        where: str | None,
        options: tuple[str, ...] = (),
    ) -> None:
        self.findings.append(Finding(id, severity, summary, subject, where, options))

    def fmt(self, mm: float) -> str:
        return format_length(mm, self.unit)

    @property
    def walls(self) -> dict[str, Wall]:
        return {w.id: w for w in self.space.walls}

    @property
    def items(self) -> set[str]:
        ids = {e.id for e in self.space.elements}
        ids.update(o.id for o in self.space.openings)
        return ids


def check_renovation(renovation: Renovation, catalog: Catalog) -> list[Finding]:
    findings: list[Finding] = []
    unit = renovation.default_unit or "in"
    _check_objects(renovation, catalog, findings)
    for space in renovation.spaces:
        ctx = Context(renovation, space, catalog, unit, findings)
        _check_ids(ctx)
        _check_ceiling(ctx)
        _check_walls(ctx)
        _check_floor_layers(ctx)
        for element in space.elements:
            _check_element(ctx, element)
        _check_finished_floor_known(ctx)
        _check_finish_materials(ctx)
    return findings


def _check_objects(renovation: Renovation, catalog: Catalog, findings: list[Finding]) -> None:
    """Each object in objects.yaml has a catalog type, and its materials go on parts that
    type has."""
    for obj in renovation.objects.values():
        ctype = catalog.get(obj.type)
        if ctype is None:
            findings.append(
                Finding(
                    "unknown-type",
                    Severity.ERROR,
                    f"Object '{obj.id}' is a '{obj.type}', which is not in the catalog. Known "
                    f"types: {', '.join(sorted(catalog))}.",
                    obj.id,
                    f"{obj.where} › type",
                )
            )
            continue
        for part in obj.materials:
            if part not in ctype.surfaces:
                findings.append(
                    Finding(
                        "unknown-part",
                        Severity.ERROR,
                        f"Object '{obj.id}' ({ctype.label}) has no part called '{part}'. "
                        f"Its parts are: {', '.join(ctype.surfaces)}.",
                        obj.id,
                        f"{obj.where} › materials › {part}",
                    )
                )


def _check_finish_materials(ctx: Context) -> None:
    """Tile layouts need materials of kind tile."""
    materials = ctx.renovation.materials
    for finish in ctx.space.finishes:
        uses = [finish.field.tile] if finish.field else []
        uses += [f.tile for f in finish.features]
        for mid in dict.fromkeys(uses):
            material = materials.get(mid)
            if material is None:
                ctx.add(
                    "unknown-material",
                    Severity.ERROR,
                    f"Finish '{finish.id}' uses '{mid}', which is not in materials.yaml.",
                    finish.id,
                    finish.where,
                )
            elif material.kind != "tile":
                ctx.add(
                    "not-a-tile",
                    Severity.ERROR,
                    f"Finish '{finish.id}' lays out '{mid}' as tile, but '{mid}' is "
                    f"{material.kind}, not tile. Choose a material with 'kind: tile'.",
                    finish.id,
                    finish.where,
                )


def _check_ids(ctx: Context) -> None:
    seen: dict[str, str] = {}
    entries = [(w.id, w.where) for w in ctx.space.walls]
    entries += [(o.id, o.where) for o in ctx.space.openings]
    entries += [(e.id, e.where) for e in ctx.space.elements]
    for item_id, where in entries:
        if item_id in seen:
            ctx.add(
                "duplicate-id",
                Severity.ERROR,
                f"The name '{item_id}' is used twice. Every wall, opening, and element "
                "needs its own name.",
                item_id,
                where,
            )
        seen[item_id] = where


def _check_phase(ctx: Context, phase: str | None, subject: str, where: str) -> None:
    if phase is not None and phase not in ctx.renovation.phases:
        ctx.add(
            "unknown-phase",
            Severity.ERROR,
            f"'{subject}' is in phase '{phase}', which is not in the phase list "
            f"({', '.join(ctx.renovation.phases)}).",
            subject,
            where,
        )


def _check_ceiling(ctx: Context) -> None:
    pos = ctx.space.ceiling
    if pos is None or not pos.known:
        return
    where = f"{ctx.space.file} › ceiling"
    if pos.from_ not in CEILING_FROM:
        ctx.add(
            "bad-datum",
            Severity.ERROR,
            f"Measure the ceiling height from one of: {', '.join(CEILING_FROM)}.",
            ctx.space.id,
            where,
        )
    if pos.to not in CEILING_TO:
        ctx.add(
            "bad-datum",
            Severity.ERROR,
            f"Say what the ceiling height is measured to: {', '.join(CEILING_TO)}.",
            ctx.space.id,
            where,
        )


def _check_position(
    ctx: Context, pos: Placement | None, axis: str, subject: str, where: str
) -> None:
    if pos is None or not pos.known:
        return
    if axis == "plan":
        if pos.from_ not in ctx.walls:
            ctx.add(
                "bad-datum",
                Severity.ERROR,
                f"Distances in the room are measured from a wall. '{pos.from_}' is not "
                f"one of the walls ({', '.join(ctx.walls)}).",
                subject,
                where,
            )
        if pos.to not in PLAN_TO:
            ctx.add(
                "bad-datum",
                Severity.ERROR,
                f"'to' must be one of: {', '.join(PLAN_TO)}.",
                subject,
                where,
            )
        return

    fixed_from, allowed_to = (ALONG_FROM, ALONG_TO) if axis == "along" else (UP_FROM, UP_TO)
    if isinstance(pos, Between):
        for ref in pos.refs:
            _check_ref(ctx, ref, fixed_from, subject, where)
        if pos.start == pos.end:
            ctx.add(
                "bad-datum",
                Severity.ERROR,
                f"'{subject}' is placed between '{pos.start}' and itself.",
                subject,
                where,
            )
        return
    _check_ref(ctx, pos.from_, fixed_from, subject, where)
    if pos.to not in allowed_to:
        ctx.add(
            "bad-datum",
            Severity.ERROR,
            f"'to' must be one of: {', '.join(allowed_to)}.",
            subject,
            where,
        )


def _check_ref(ctx: Context, datum: str, fixed: tuple[str, ...], subject: str, where: str) -> None:
    if datum in fixed:
        return
    ref, _, edge = datum.rpartition(".")
    if not ref or ref not in ctx.items or edge not in ELEMENT_EDGES:
        ctx.add(
            "bad-datum",
            Severity.ERROR,
            f"'{datum}' is not a starting point I know. Use one of "
            f"{', '.join(fixed)}, or another item's edge such as 'tub.top'.",
            subject,
            where,
        )
    elif ref == subject:
        ctx.add(
            "bad-datum", Severity.ERROR, f"'{subject}' is measured from itself.", subject, where
        )


def _check_walls(ctx: Context) -> None:
    walls = ctx.space.walls
    if len(walls) < 3:
        ctx.add(
            "too-few-walls",
            Severity.ERROR,
            "A room needs at least three walls, listed in order going clockwise (seen from above).",
            ctx.space.id,
            ctx.space.file,
        )
        return

    for opening in ctx.space.openings:
        _check_phase(ctx, opening.phase, opening.id, opening.where)
        _check_position(ctx, opening.along, "along", opening.id, opening.where)
        _check_position(ctx, opening.up, "up", opening.id, opening.where)
        wall_id = _infer_wall(ctx, opening.wall, opening.along)
        wall = _check_wall_ref(ctx, wall_id, opening.id, opening.where)
        if wall:
            _check_fits_on_wall(ctx, wall, opening.along, opening.width, opening.id, opening.where)
            if opening.kind == "recess":
                _check_recess(ctx, wall, opening)

    for wall in walls:
        if wall.framing and wall.framing.studs:
            for stud in wall.framing.studs:
                _check_position(ctx, stud, "along", wall.id, wall.framing.where)

    _check_closure(ctx)


def _check_closure(ctx: Context) -> None:
    walls = ctx.space.walls
    turns = sum(1 if w.turn == "right" else -1 for w in walls)
    if turns != 4:
        ctx.add(
            "walls-do-not-close",
            Severity.ERROR,
            "The wall turns do not make a closed room. List the walls clockwise "
            "(seen from above); at each corner the next wall turns right, or left for "
            "a corner that points into the room.",
            ctx.space.id,
            ctx.space.file,
        )
        return
    if any(w.length is None for w in walls):
        return
    x = y = 0.0
    heading = 0.0
    for wall in walls:
        x += wall.length * math.cos(heading)
        y += wall.length * math.sin(heading)
        heading += -math.pi / 2 if wall.turn == "right" else math.pi / 2
    gap = math.hypot(x, y)
    if gap > CLOSURE_TOLERANCE_MM:
        ctx.add(
            "walls-do-not-close",
            Severity.DECISION,
            f"The wall lengths do not add up to a closed room: they miss by "
            f"{ctx.fmt(gap)}. Opposite walls should match. Older rooms are often "
            "slightly out of square, but a gap this size usually means one "
            "measurement is off.",
            ctx.space.id,
            ctx.space.file,
            (
                "Re-measure the walls",
                "Keep the measurements and let me adjust the longest wall to close the room",
            ),
        )


def _span(pos: Position | None, width: float | None, wall: Wall) -> tuple[float, float] | None:
    """Return (start, end) along the wall from its left corner, when it can be worked out."""
    if not isinstance(pos, Position) or not pos.known or pos.offset is None or width is None:
        return None
    if pos.from_ == "left-corner":
        point = pos.offset
    elif pos.from_ == "right-corner" and wall.length is not None:
        point = wall.length - pos.offset
    else:
        return None
    start = {"left-edge": point, "center": point - width / 2, "right-edge": point - width}.get(
        pos.to
    )
    return None if start is None else (start, start + width)


def _check_fits_on_wall(
    ctx: Context, wall: Wall, pos: Position | None, width: float | None, subject: str, where: str
) -> None:
    span = _span(pos, width, wall)
    if span is None or wall.length is None:
        return
    if span[0] < -0.5 or span[1] > wall.length + 0.5:
        ctx.add(
            "past-corner",
            Severity.ERROR,
            f"'{subject}' runs past the end of wall '{wall.id}'. Check its position and width.",
            subject,
            where,
        )


def _check_recess(ctx: Context, wall: Wall, opening: Opening) -> None:
    framing = wall.framing
    if framing is None:
        ctx.add(
            "framing-needed",
            Severity.NEEDED,
            f"Needed: the stud size and spacing on wall '{wall.id}', to check that "
            f"'{opening.id}' fits into the wall.",
            opening.id,
            wall.where,
        )
        return

    if (
        opening.depth is not None
        and framing.stud_depth is not None
        and opening.depth > framing.stud_depth + 0.5
    ):
        ctx.add(
            "recess-too-deep",
            Severity.DECISION,
            f"'{opening.id}' is {ctx.fmt(opening.depth)} deep, but a {framing.stud} wall "
            f"is only {ctx.fmt(framing.stud_depth)} deep inside.",
            opening.id,
            opening.where,
            ("Choose a shallower cabinet", "Let the cabinet stick out of the wall"),
        )

    span = _span(opening.along, opening.width, wall)
    options = (
        "Cut the stud and add a header above and a sill below (normal for recessed cabinets)",
        "Move the recess so it fits between two studs",
        "Choose a narrower cabinet",
    )
    if framing.studs:
        if span is None:
            return
        hits = []
        for i, stud in enumerate(framing.studs):
            stud_span = _span(stud, framing.stud_width, wall)
            if stud_span and stud_span[0] < span[1] and stud_span[1] > span[0]:
                hits.append(str(i + 1))
        if hits:
            ctx.add(
                "recess-hits-stud",
                Severity.DECISION,
                f"'{opening.id}' overlaps stud {', '.join(hits)} on wall '{wall.id}'.",
                opening.id,
                opening.where,
                options,
            )
        return

    if framing.spacing is None:
        ctx.add(
            "framing-needed",
            Severity.NEEDED,
            f"Needed: the stud spacing or stud positions on wall '{wall.id}', to check "
            f"that '{opening.id}' fits between the studs.",
            opening.id,
            framing.where,
        )
        return
    clear = framing.spacing - framing.stud_width
    if opening.width is not None and opening.width > clear + 0.5:
        ctx.add(
            "recess-exceeds-stud-bay",
            Severity.DECISION,
            f"'{opening.id}' is {ctx.fmt(opening.width)} wide, but the space between "
            f"studs on wall '{wall.id}' is only {ctx.fmt(clear)}.",
            opening.id,
            opening.where,
            options,
        )


def _check_floor_layers(ctx: Context) -> None:
    for layer in ctx.space.floor_layers:
        _check_phase(ctx, layer.phase, layer.material, layer.where)


def _check_finished_floor_known(ctx: Context) -> None:
    heights = [_effective_up(ctx, e) for e in ctx.space.elements]
    heights += [o.up for o in ctx.space.openings]
    heights.append(ctx.space.ceiling)
    uses = [p for p in heights if p is not None and p.known and "finished-floor" in _refs(p)]
    if uses and not ctx.space.floor_layers:
        ctx.add(
            "floor-layers-needed",
            Severity.NEEDED,
            "Needed: what goes on the floor (underlayment, mortar, tile) and how thick "
            "each layer is. Some heights are measured from the finished floor.",
            ctx.space.id,
            ctx.space.file,
        )


def _effective_up(ctx: Context, element: Element) -> Position | None:
    if element.up is not None:
        return element.up
    ctype = ctx.catalog.get(element.type)
    return ctype.up if ctype else None


def _check_element(ctx: Context, element: Element) -> None:
    eid, where = element.id, element.where
    _check_phase(ctx, element.phase, eid, where)
    ctype = ctx.catalog.get(element.type)
    if ctype is None and element.object is not None:
        return  # reported once, for the object
    if ctype is None:
        ctx.add(
            "unknown-type",
            Severity.ERROR,
            f"'{element.type}' is not in the catalog. Known types: "
            f"{', '.join(sorted(ctx.catalog))}.",
            eid,
            where,
        )
        return

    mount = element.mount or ctype.mount
    if mount == "wall":
        _check_wall_element(ctx, element, ctype)
    else:
        _check_plan_element(ctx, element, ctype)
    _check_size(ctx, element, ctype)


def _refs(pos: Placement) -> tuple[str, ...]:
    return pos.refs if isinstance(pos, Between) else (pos.from_,)


def _wall_of(ctx: Context, item_id: str, seen: frozenset[str] = frozenset()) -> str | None:
    """The wall an item is on or backs onto, following relative positions."""
    if item_id in seen:
        return None
    seen = seen | {item_id}
    for opening in ctx.space.openings:
        if opening.id == item_id:
            return _infer_wall(ctx, opening.wall, opening.along, seen)
    for element in ctx.space.elements:
        if element.id == item_id:
            if element.back_to is not None:
                return element.back_to
            return _infer_wall(ctx, element.wall, element.along, seen)
    return None


def _infer_wall(
    ctx: Context, wall_id: str | None, along: Placement | None, seen: frozenset[str] = frozenset()
) -> str | None:
    """Use the given wall, or the wall of the item that `along` is measured from."""
    if wall_id is not None:
        return wall_id
    item_refs = [r for r in _refs(along) if r not in ALONG_FROM] if along is not None else []
    if along is not None and along.known and item_refs:
        ref = item_refs[0].rpartition(".")[0]
        if ref:
            return _wall_of(ctx, ref, seen)
    return None


def _check_wall_ref(ctx: Context, wall_id: str | None, subject: str, where: str) -> Wall | None:
    if wall_id is None:
        ctx.add(
            "missing-value",
            Severity.ERROR,
            f"Say which wall '{subject}' is on ('wall'), or measure its 'along' position "
            "from another item on that wall.",
            subject,
            where,
        )
        return None
    if wall_id == UNKNOWN_REF:
        return None
    wall = ctx.walls.get(wall_id)
    if wall is None:
        ctx.add(
            "unknown-wall",
            Severity.ERROR,
            f"'{subject}' refers to wall '{wall_id}', which does not exist. Walls: "
            f"{', '.join(ctx.walls)}.",
            subject,
            where,
        )
    return wall


def _check_wall_element(ctx: Context, element: Element, ctype: CatalogType) -> None:
    wall_id = _infer_wall(ctx, element.wall, element.along)
    if wall_id is None and element.fills:
        wall_id = _wall_of(ctx, element.fills)
    wall = _check_wall_ref(ctx, wall_id, element.id, element.where)
    if element.fills:
        if wall and element.fills not in {o.id for o in ctx.space.openings if o.wall == wall.id}:
            ctx.add(
                "unknown-opening",
                Severity.ERROR,
                f"'{element.id}' fills opening '{element.fills}', but wall '{wall.id}' "
                "has no opening with that name.",
                element.id,
                element.where,
            )
        return
    if ctype.fills_opening:
        ctx.add(
            "missing-value",
            Severity.ERROR,
            f"Say which wall opening '{element.id}' fills ('fills').",
            element.id,
            element.where,
        )
        return
    for key, pos in (("along", element.along), ("up", element.up)):
        if pos is None:
            ctx.add(
                "missing-value",
                Severity.ERROR,
                f"Say where '{element.id}' goes ('{key}'), or write TBD if it is not known yet.",
                element.id,
                element.where,
            )
        else:
            _check_position(ctx, pos, key, element.id, element.where)
    if wall:
        size = _effective_size(element, ctype)
        _check_fits_on_wall(ctx, wall, element.along, size.get("width"), element.id, element.where)


def _check_plan_element(ctx: Context, element: Element, ctype: CatalogType) -> None:
    if element.plan is None or len(element.plan) != 2:
        ctx.add(
            "missing-value",
            Severity.ERROR,
            f"Place '{element.id}' with 'plan': its distance from two walls that meet at a corner.",
            element.id,
            element.where,
        )
    else:
        for pos in element.plan:
            _check_position(ctx, pos, "plan", element.id, element.where)
        refs = [p.from_ for p in element.plan if p.known]
        if len(refs) == 2 and refs[0] == refs[1]:
            ctx.add(
                "bad-datum",
                Severity.ERROR,
                f"'{element.id}' is measured twice from wall '{refs[0]}'. Use two walls "
                "that meet at a corner.",
                element.id,
                element.where,
            )
    if ctype.oriented:
        if element.back_to is None:
            ctx.add(
                "missing-value",
                Severity.ERROR,
                f"Say which wall the back of '{element.id}' faces ('back_to').",
                element.id,
                element.where,
            )
        elif element.back_to != UNKNOWN_REF and element.back_to not in ctx.walls:
            ctx.add(
                "unknown-wall",
                Severity.ERROR,
                f"'{element.id}' backs onto wall '{element.back_to}', which does not exist.",
                element.id,
                element.where,
            )
    up = _effective_up(ctx, element)
    if up is None:
        ctx.add(
            "missing-value",
            Severity.ERROR,
            f"Say how high '{element.id}' sits ('up'), for example measured from the "
            "top of another item.",
            element.id,
            element.where,
        )
    else:
        _check_position(ctx, up, "up", element.id, element.where)


def _effective_size(element: Element, ctype: CatalogType) -> dict[str, float | None]:
    return {**ctype.size, **element.size}


def _check_size(ctx: Context, element: Element, ctype: CatalogType) -> None:
    if element.fills:
        return
    missing = [k for k in SIZE_KEYS if k not in element.size and k not in ctype.size]
    if missing:
        ctx.add(
            "size-needed",
            Severity.NEEDED,
            f"Needed: the {', '.join(missing)} of '{element.id}' ({ctype.label}).",
            element.id,
            element.where,
        )
    assumed = [k for k in SIZE_KEYS if k not in element.size and k in ctype.size]
    if assumed and not ctype.standard_size:
        sizes = ", ".join(f"{ctx.fmt(ctype.size[k])} {k}" for k in assumed)
        ctx.add(
            "typical-size-used",
            Severity.ASSUMPTION,
            f"Using a typical size for '{element.id}' ({ctype.label}): {sizes}.",
            element.id,
            element.where,
            ("These sizes are right", "Give the real sizes"),
        )
