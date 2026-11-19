"""Work out where everything is, in millimetres, from a checked spec.

World coordinates: x and y on the floor plan, z up, z = 0 at the top of the subfloor.
Walls are listed clockwise, so the room is on the right-hand side of each wall's
direction. A wall's stud face is its room-side surface; the wall body extends outward.

Items whose position is not known yet are left out and reported. Nothing is guessed.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from home_renovations.construction.errors import Unresolved
from home_renovations.construction.finishes import Surface, build_surfaces
from home_renovations.findings import Finding, Severity
from home_renovations.library import Catalog, CatalogType, IfcMapping
from home_renovations.spec.model import (
    SIZE_KEYS,
    Between,
    Element,
    Opening,
    Placement,
    Renovation,
    Space,
    Wall,
)
from home_renovations.spec.units import format_length

if TYPE_CHECKING:
    from home_renovations.spec.materials import Material, Tile
    from home_renovations.spec.objects import InventoryObject

Vec = tuple[float, float]

DISPLAY_STUD_DEPTH = 88.9  # a 2x4, used for drawing walls whose stud size is not known
SUBFLOOR_THICKNESS = 19.05
CEILING_THICKNESS = 12.7
FILLING_DEPTH = 50.8


@dataclass(frozen=True)
class WallLine:
    id: str
    start: Vec
    direction: Vec
    length: float
    thickness: float

    @property
    def inward(self) -> Vec:
        return (self.direction[1], -self.direction[0])

    def point(self, u: float, out: float = 0.0) -> Vec:
        """A point `u` along the wall, `out` into the room from the stud face."""
        n = self.inward
        return (
            self.start[0] + self.direction[0] * u + n[0] * out,
            self.start[1] + self.direction[1] * u + n[1] * out,
        )


@dataclass(frozen=True)
class Box:
    """A solid box. `center` is the middle of its footprint; `z` is its bottom."""

    id: str
    kind: str  # wall | opening | element
    label: str
    ifc: IfcMapping
    phase: str | None
    center: Vec
    x_axis: Vec  # width direction; depth runs along the perpendicular
    z: float
    width: float
    depth: float
    height: float
    host: str | None = None
    fills: str | None = None
    type: str | None = None
    shape: tuple = ()  # library Parts; empty means a plain box
    look: str = "neutral"  # built-in look for parts without a chosen material
    materials: tuple[tuple[str, str], ...] = ()  # (part name, material id) from objects.yaml
    model: str | None = None  # a 3D model file that stands in for the shape in renders

    def style(self, surface: str = "body", look: str | None = None) -> str:
        """The name of a part's appearance: its chosen material, or else a built-in look."""
        material = dict(self.materials).get(surface)
        return f"material/{material}" if material else f"look/{look or self.look}"

    @property
    def y_axis(self) -> Vec:
        return (-self.x_axis[1], self.x_axis[0])

    def half_extent(self, axis: Vec) -> float:
        x, y = self.x_axis, self.y_axis
        return (
            abs(axis[0] * x[0] + axis[1] * x[1]) * self.width / 2
            + abs(axis[0] * y[0] + axis[1] * y[1]) * self.depth / 2
        )


@dataclass(frozen=True)
class Slab:
    id: str
    label: str
    ifc: IfcMapping
    outline: list[Vec]
    z: float
    thickness: float


@dataclass
class Scene:
    space: str
    walls: list[WallLine]
    outline: list[Vec]
    ceiling_z: float
    slabs: list[Slab] = field(default_factory=list)
    boxes: list[Box] = field(default_factory=list)
    surfaces: list[Surface] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    materials: dict[str, Material] = field(default_factory=dict)


def build_scenes(renovation: Renovation, catalog: Catalog) -> list[Scene]:
    unit = renovation.default_unit or "in"
    scenes = [
        _Builder(space, catalog, unit, renovation.tiles, renovation.objects).build()
        for space in renovation.spaces
    ]
    for scene in scenes:
        scene.materials = renovation.materials
    return scenes


class _Builder:
    def __init__(
        self,
        space: Space,
        catalog: Catalog,
        unit: str,
        tiles: dict[str, Tile] | None = None,
        objects: dict[str, InventoryObject] | None = None,
    ) -> None:
        self.space = space
        self.catalog = catalog
        self.tiles = tiles or {}
        self.objects = objects or {}
        self.unit = unit
        self.findings: list[Finding] = []
        self.boxes: dict[str, Box] = {}
        self.failed: dict[str, str] = {}
        self.resolving: set[str] = set()
        self.openings = {o.id: o for o in space.openings}
        self.elements = {e.id: e for e in space.elements}
        self.lines: dict[str, WallLine] = {}
        self.finished_floor = 0.0
        self.ceiling_z = 0.0
        self.space_outline: list[Vec] = []

    def note(self, id: str, severity: Severity, summary: str, subject: str | None) -> None:
        self.findings.append(Finding(id, severity, summary, subject, self.space.file))

    def fmt(self, mm: float) -> str:
        return format_length(mm, self.unit)

    # -- room -------------------------------------------------------------------------

    def build(self) -> Scene:
        lines = self._wall_lines()
        if lines is None:
            return Scene(self.space.id, [], [], 0.0, findings=self.findings)
        self.lines = {line.id: line for line in lines}
        outline = [line.start for line in lines]
        self.space_outline = outline
        self.finished_floor = self._finished_floor()
        self.ceiling_z = self._ceiling()

        scene = Scene(self.space.id, lines, outline, self.ceiling_z)
        scene.slabs.append(
            Slab(
                "subfloor",
                "subfloor",
                IfcMapping("IfcSlab", "FLOOR", None),
                outline,
                -SUBFLOOR_THICKNESS,
                SUBFLOOR_THICKNESS,
            )
        )
        scene.slabs.append(
            Slab(
                "ceiling",
                "ceiling",
                IfcMapping("IfcCovering", "CEILING", None),
                outline,
                self.ceiling_z,
                CEILING_THICKNESS,
            )
        )
        for line in lines:
            self.boxes[line.id] = self._wall_box(line)

        for item_id in [*self.openings, *self.elements]:
            self._try(item_id)
        for item_id, reason in self.failed.items():
            self.note(
                "not-shown", Severity.NOTE, f"Not shown yet: '{item_id}' ({reason}).", item_id
            )

        scene.boxes = list(self.boxes.values())
        scene.surfaces = build_surfaces(self)
        scene.findings = self.findings
        return scene

    def _wall_lines(self) -> list[WallLine] | None:
        walls = self.space.walls
        if len(walls) < 3:
            self.note(
                "room-unknown",
                Severity.ERROR,
                "The room needs at least three walls.",
                self.space.id,
            )
            return None
        headings = []
        heading = 0.0
        for wall in walls:
            headings.append(heading)
            heading += -math.pi / 2 if wall.turn == "right" else math.pi / 2
        dirs = [(round(math.cos(h), 12), round(math.sin(h), 12)) for h in headings]

        lengths = [w.length for w in walls]
        missing = [i for i, length in enumerate(lengths) if length is None]
        if len(missing) > 1:
            names = ", ".join(walls[i].id for i in missing)
            self.note(
                "room-unknown",
                Severity.ERROR,
                f"The room cannot be drawn yet: the lengths of these walls are needed: {names}.",
                self.space.id,
            )
            return None
        if missing:
            i = missing[0]
            sx = sum(d[0] * length for d, length in zip(dirs, lengths, strict=True) if length)
            sy = sum(d[1] * length for d, length in zip(dirs, lengths, strict=True) if length)
            derived = -(sx * dirs[i][0] + sy * dirs[i][1])
            if derived <= 0:
                self.note(
                    "room-unknown",
                    Severity.ERROR,
                    f"The length of wall '{walls[i].id}' cannot be worked out from the "
                    "other walls.",
                    walls[i].id,
                )
                return None
            lengths[i] = derived
            self.note(
                "derived-wall-length",
                Severity.ASSUMPTION,
                f"Drawing wall '{walls[i].id}' as {self.fmt(derived)} long, worked out "
                "from the other walls. Measure it to confirm.",
                walls[i].id,
            )

        points = [(0.0, 0.0)]
        for d, length in zip(dirs, lengths, strict=True):
            x, y = points[-1]
            points.append((x + d[0] * length, y + d[1] * length))
        min_x = min(p[0] for p in points)
        min_y = min(p[1] for p in points)
        return [
            WallLine(
                wall.id,
                (points[i][0] - min_x, points[i][1] - min_y),
                dirs[i],
                lengths[i],
                _wall_thickness(wall),
            )
            for i, wall in enumerate(walls)
        ]

    def _wall_box(self, line: WallLine) -> Box:
        walls = self.space.walls
        index = next(i for i, w in enumerate(walls) if w.id == line.id)
        # Convex (right-turn) corners: extend both walls so the corner is filled.
        extend_start = walls[index - 1].turn == "right"
        extend_end = walls[index].turn == "right"
        start = -line.thickness if extend_start else 0.0
        end = line.length + (line.thickness if extend_end else 0.0)
        center = line.point((start + end) / 2, -line.thickness / 2)
        return Box(
            line.id,
            "wall",
            f"wall {line.id}",
            IfcMapping("IfcWall", "SOLIDWALL", None),
            None,
            center,
            line.direction,
            0.0,
            end - start,
            line.thickness,
            self.ceiling_z,
        )

    def _finished_floor(self) -> float:
        layers = self.space.floor_layers
        if any(layer.thickness is None for layer in layers):
            return 0.0
        return sum(layer.thickness or 0.0 for layer in layers)

    def _ceiling(self) -> float:
        pos = self.space.ceiling
        if pos is None or not pos.known or pos.offset is None:
            self.note(
                "ceiling-unknown",
                Severity.ASSUMPTION,
                "The ceiling height is not known yet; drawing it at 96 in.",
                self.space.id,
            )
            return 2438.4
        base = self.finished_floor if pos.from_ == "finished-floor" else 0.0
        return base + pos.offset

    # -- items ------------------------------------------------------------------------

    def _resolve(self, item_id: str) -> Box:
        if item_id in self.boxes:
            return self.boxes[item_id]
        if item_id in self.failed:
            raise Unresolved(f"depends on '{item_id}', which is not placed yet")
        if item_id in self.resolving:
            raise Unresolved("its position depends on itself")
        self.resolving.add(item_id)
        try:
            if item_id in self.openings:
                box = self._opening(self.openings[item_id])
            elif item_id in self.elements:
                box = self._element(self.elements[item_id])
            else:
                raise Unresolved(f"'{item_id}' does not exist")
        except Unresolved as exc:
            self.failed[item_id] = str(exc)
            raise
        finally:
            self.resolving.discard(item_id)
        self.boxes[item_id] = box
        return box

    def _ref(self, item_id: str) -> Box:
        """Resolve an item that another item is measured from."""
        try:
            return self._resolve(item_id)
        except Unresolved as exc:
            if item_id in self.failed:
                raise Unresolved(f"depends on '{item_id}', which is not placed yet") from exc
            raise

    def _try(self, item_id: str) -> Box | None:
        try:
            return self._resolve(item_id)
        except Unresolved:
            return None

    def _line(self, wall_id: str | None, along: Placement | None) -> WallLine:
        if wall_id is None and along is not None and along.known:
            refs = along.refs if isinstance(along, Between) else (along.from_,)
            items = [r for r in refs if "." in r]
            if items:
                ref = self._ref(items[0].rpartition(".")[0])
                wall_id = ref.host or self._wall_facing(ref)
        if wall_id is None or wall_id not in self.lines:
            raise Unresolved("its wall is not known")
        return self.lines[wall_id]

    def _wall_facing(self, box: Box) -> str | None:
        for item in (self.elements.get(box.id), self.openings.get(box.id)):
            if isinstance(item, Element) and item.back_to in self.lines:
                return item.back_to
            if isinstance(item, Element) and item.wall in self.lines:
                return item.wall
            if isinstance(item, Opening) and item.wall in self.lines:
                return item.wall
        return None

    def _datum_u(self, datum: str, line: WallLine) -> float:
        """Distance along the wall, from its left corner, to a starting point."""
        if datum == "left-corner":
            return 0.0
        if datum == "right-corner":
            return line.length
        ref_id, _, edge = datum.rpartition(".")
        ref = self._ref(ref_id)
        c = ref.center
        u = (c[0] - line.start[0]) * line.direction[0] + (c[1] - line.start[1]) * line.direction[1]
        h = ref.half_extent(line.direction)
        return {"left-edge": u - h, "center": u, "right-edge": u + h}.get(edge, u)

    def _datum_z(self, datum: str) -> float:
        """Height of a starting point."""
        if datum == "subfloor":
            return 0.0
        if datum == "finished-floor":
            return self.finished_floor
        if datum == "ceiling":
            return self.ceiling_z
        ref_id, _, edge = datum.rpartition(".")
        ref = self._ref(ref_id)
        return {"bottom": ref.z, "center": ref.z + ref.height / 2, "top": ref.z + ref.height}.get(
            edge, ref.z
        )

    def _between(self, pos: Between, start: float, end: float, size: float) -> float:
        """Where the item starts, given the two ends of the space it sits in."""
        if pos.at is None:
            raise Unresolved("how far between its two starting points it sits is not known")
        free = end - start - size
        if free < -0.5:
            raise Unresolved(
                f"it does not fit between '{pos.start}' and '{pos.end}': it is "
                f"{self.fmt(size)}, the space is {self.fmt(max(end - start, 0.0))}"
            )
        return start + pos.at * max(free, 0.0)

    def _along(self, pos: Placement | None, line: WallLine, width: float) -> float:
        """Distance from the wall's left corner to the item's center."""
        if pos is None or not pos.known:
            raise Unresolved("its position along the wall is not known")
        if isinstance(pos, Between):
            start = self._datum_u(pos.start, line)
            end = self._datum_u(pos.end, line)
            return self._between(pos, start, end, width) + width / 2
        if pos.offset is None:
            raise Unresolved("its position along the wall is not known")
        if pos.from_ == "right-corner":
            point = line.length - pos.offset
        else:
            point = self._datum_u(pos.from_, line) + pos.offset
        return {"left-edge": point + width / 2, "center": point, "right-edge": point - width / 2}[
            pos.to
        ]

    def _up(self, pos: Placement | None, height: float) -> float:
        """Height of the item's bottom."""
        if pos is None or not pos.known:
            raise Unresolved("its height is not known")
        if isinstance(pos, Between):
            return self._between(pos, self._datum_z(pos.start), self._datum_z(pos.end), height)
        if pos.offset is None:
            raise Unresolved("its height is not known")
        # Distances from the ceiling are measured downward.
        sign = -1.0 if pos.from_ == "ceiling" else 1.0
        point = self._datum_z(pos.from_) + sign * pos.offset
        return {"bottom": point, "center": point - height / 2, "top": point - height}[pos.to]

    def _opening(self, opening: Opening) -> Box:
        if opening.width is None or opening.height is None:
            raise Unresolved("its width or height is not known")
        line = self._line(opening.wall if opening.wall != "TBD" else None, opening.along)
        u = self._along(opening.along, line, opening.width)
        z = self._up(opening.up, opening.height)
        if opening.kind == "recess":
            if opening.depth is None:
                raise Unresolved("its depth is not known")
            depth, out = opening.depth, -opening.depth / 2
        else:
            depth, out = line.thickness + 20.0, -line.thickness / 2
        return Box(
            opening.id,
            "opening",
            f"{opening.kind} {opening.id}",
            IfcMapping(
                "IfcOpeningElement", "OPENING" if opening.kind != "recess" else "RECESS", None
            ),
            opening.phase,
            line.point(u, out),
            line.direction,
            z,
            opening.width,
            depth,
            opening.height,
            host=line.id,
        )

    def _size(self, element: Element, ctype: CatalogType) -> tuple[float, float, float]:
        size = {}
        stand_ins = []
        for key in SIZE_KEYS:
            value = element.size.get(key)
            if value is None:
                value = ctype.size.get(key)
                if value is None:
                    raise Unresolved(f"its {key} is not known")
                if key in element.size:
                    stand_ins.append(key)
            size[key] = value
        if stand_ins:
            self.note(
                "typical-size-shown",
                Severity.ASSUMPTION,
                f"'{element.id}' is shown with a typical {', '.join(stand_ins)} until "
                "it is measured.",
                element.id,
            )
        return size["width"], size["depth"], size["height"]

    def _element(self, element: Element) -> Box:
        ctype = self.catalog.get(element.type)
        if ctype is None:
            raise Unresolved(f"type '{element.type}' is not in the catalog")
        mount = element.mount or ctype.mount

        if element.fills:
            opening = self._ref(element.fills)
            depth = min(FILLING_DEPTH, opening.depth)
            return Box(
                element.id,
                "element",
                ctype.label,
                ctype.ifc,
                element.phase,
                opening.center,
                opening.x_axis,
                opening.z,
                opening.width,
                depth,
                opening.height,
                host=opening.host,
                fills=opening.id,
                type=ctype.id,
                **self._appearance(element, ctype),
            )

        width, depth, height = self._size(element, ctype)
        if mount == "wall":
            wall_id = element.wall if element.wall != "TBD" else None
            if element.wall == "TBD":
                raise Unresolved("its wall is not known")
            line = self._line(wall_id, element.along)
            u = self._along(element.along, line, width)
            z = self._up(element.up, height)
            out = -depth / 2 if ctype.in_wall else depth / 2
            return Box(
                element.id,
                "element",
                ctype.label,
                ctype.ifc,
                element.phase,
                line.point(u, out),
                line.direction,
                z,
                width,
                depth,
                height,
                host=line.id,
                type=ctype.id,
                **self._appearance(element, ctype),
            )

        x_axis: Vec = (1.0, 0.0)
        if ctype.oriented:
            if element.back_to not in self.lines:
                raise Unresolved("the wall it backs onto is not known")
            x_axis = self.lines[element.back_to].direction
        center = self._plan_center(element, x_axis, width, depth)
        z = self._up(element.up or ctype.up, height)
        return Box(
            element.id,
            "element",
            ctype.label,
            ctype.ifc,
            element.phase,
            center,
            x_axis,
            z,
            width,
            depth,
            height,
            type=ctype.id,
            **self._appearance(element, ctype),
        )

    def _appearance(self, element: Element, ctype: CatalogType) -> dict:
        obj = self.objects.get(element.object or "")
        return {
            "shape": ctype.shape,
            "look": ctype.look,
            "materials": tuple(sorted(obj.materials.items())) if obj else (),
            "model": str(obj.model) if obj and obj.model else None,
        }

    def _plan_center(self, element: Element, x_axis: Vec, width: float, depth: float) -> Vec:
        plan = element.plan or []
        if len(plan) != 2 or not all(p.known and p.offset is not None for p in plan):
            raise Unresolved("its position in the room is not known")
        probe = Box(
            element.id,
            "element",
            "",
            IfcMapping("", "", None),
            None,
            (0.0, 0.0),
            x_axis,
            0.0,
            width,
            depth,
            0.0,
        )
        rows = []
        for pos in plan:
            line = self.lines.get(pos.from_)
            if line is None:
                raise Unresolved(f"wall '{pos.from_}' is not known")
            n = line.inward
            h = probe.half_extent(n)
            distance = {
                "near-edge": pos.offset + h,
                "center": pos.offset,
                "far-edge": pos.offset - h,
            }[pos.to]
            rows.append((n[0], n[1], distance + n[0] * line.start[0] + n[1] * line.start[1]))
        (a1, b1, c1), (a2, b2, c2) = rows
        det = a1 * b2 - a2 * b1
        if abs(det) < 1e-9:
            raise Unresolved("it is measured from two parallel walls")
        return ((c1 * b2 - c2 * b1) / det, (a1 * c2 - a2 * c1) / det)


def _wall_thickness(wall: Wall) -> float:
    if wall.framing and wall.framing.stud_depth:
        return wall.framing.stud_depth
    return DISPLAY_STUD_DEPTH
