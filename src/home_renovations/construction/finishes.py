"""Turn the finishes in a space (tile on walls, floors, and recess backs) into 3D surfaces.

A run of walls is unfolded into one flat strip, so tile runs on around inside corners;
the laid-out pieces are then folded back onto each wall.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import TYPE_CHECKING

import shapely
from shapely import affinity
from shapely.geometry import Polygon, box
from shapely.ops import unary_union

from home_renovations.construction.errors import Unresolved
from home_renovations.construction.tiling import (
    Band,
    Border,
    Piece,
    lay_features,
    lay_field,
    lay_out,
    polygons,
)
from home_renovations.findings import Severity
from home_renovations.spec.model import Feature, Finish, Mark

if TYPE_CHECKING:
    from home_renovations.construction.geometry import Box, WallLine, _Builder

# Distance from the stud face to the back of wall tile: 1/2 in board + 1/8 in thinset.
WALL_SETTING = 15.9
# Board on walls (cement board or drywall), at inside corners.
BOARD = 12.7
# Distance from the subfloor to the back of floor tile: 1/4 in underlayment + thinset.
FLOOR_SETTING = 9.5
GROUT_RECESS = 1.0  # grout sits slightly below the tile face
DEFAULT_STRIP = 50.8  # 2 in: mosaic borders and bands without a width
MIN_FILL = 25.4  # a 'fill' strip is at least 1 in wide


@dataclass
class Surface:
    """Flat faces of one material: tile of one photo, a mosaic, or the grout behind."""

    name: str
    wall: str | None  # the wall it is on, or None for the floor
    tile: str | None  # None for grout
    finish: str  # polished | matte | glass | grout
    image: str | None
    color: str | None
    faces: list[list[tuple[float, float, float]]]
    uvs: list[list[tuple[float, float]]]


@dataclass(frozen=True)
class Span:
    line: WallLine
    u0: float
    u1: float
    z0: float
    z1: float
    start: float  # where this wall starts in the unfolded strip
    trim0: float = 0.0  # lost at the start to the finished face of the wall at the corner
    trim1: float = 0.0  # lost at the end

    @property
    def length(self) -> float:
        return self.u1 - self.u0

    @property
    def usable(self) -> tuple[float, float]:
        """Where tile can go, in the unfolded strip."""
        return (self.start + self.trim0, self.start + self.length - self.trim1)


def build_surfaces(builder: _Builder) -> list[Surface]:
    """Finishes are built in the order they are listed. On a wall, a finish listed earlier
    takes precedence: later ones go around it, with a grout joint between."""
    surfaces: list[Surface] = []
    covered: dict[str, list[Polygon]] = defaultdict(list)  # per wall, in (along, up)
    for finish in builder.space.finishes:
        try:
            surfaces += _finish(builder, finish, covered)
        except Unresolved as exc:
            builder.note(
                "not-shown",
                Severity.NOTE,
                f"Tile '{finish.id}' is not shown yet ({exc}).",
                finish.id,
            )
    return surfaces


def _finish(builder: _Builder, finish: Finish, covered: dict[str, list[Polygon]]) -> list[Surface]:
    for tile_id in [finish.field.tile] if finish.field else []:
        if tile_id not in builder.tiles:
            raise Unresolved(f"tile '{tile_id}' is not in materials.yaml")
    for feature in finish.features:
        if feature.tile not in builder.tiles:
            raise Unresolved(f"tile '{feature.tile}' is not in materials.yaml")

    region = finish.region
    spans: list[Span] = []
    outline = None
    if region.walls:
        spans = _spans(builder, finish)
        (outline, area), place = _wall_area(builder, spans, region.except_)
        taken = [
            affinity.translate(poly, span.start - span.u0, 0.0)
            for span in spans
            for poly in covered.get(span.line.id, [])
        ]
        if taken:
            outline = outline.difference(unary_union(taken))
            area = area.difference(unary_union(taken))
    elif region.floor:
        area, place = _floor_area(builder, region.except_)
    else:
        area, place = _recess_area(builder, region.opening)

    field = (finish.field, builder.tiles[finish.field.tile]) if finish.field else None
    features = [_feature(builder, f, spans, field) for f in finish.features]
    axis = None
    if finish.field and finish.field.along:
        line = builder.lines.get(finish.field.along)
        if line is None:
            raise Unresolved(
                f"wall '{finish.field.along}', which the tile runs along, is not known"
            )
        axis = line.direction
    if spans:
        # Features follow the whole run's outline, then are trimmed at the corners.
        placed, _ = lay_features(outline, features)
        pieces = _clip(placed, area)
        taken = [
            p.polygon.buffer(builder.tiles[p.tile].grout_width, join_style="mitre") for p in pieces
        ]
        remaining = area.difference(unary_union(taken)) if taken else area
    if spans and field is not None:
        # Each wall is laid out on its own, from its own edges, the way a tiler works.
        for span in spans:
            x0, x1 = span.usable
            on_wall = remaining.intersection(box(x0, -1e9, x1, 1e9))
            for part in polygons(on_wall):
                pieces += lay_field(part, field[0], field[1])
    elif not spans:
        pieces = lay_out(area, field, features, field_axis=axis)

    grout = builder.tiles[finish.field.tile if finish.field else finish.features[0].tile]
    for span in spans:
        on_wall = area.intersection(box(span.start, -1e9, span.start + span.length, 1e9))
        if not on_wall.is_empty:
            covered[span.line.id].append(
                affinity.translate(on_wall, span.u0 - span.start, 0.0).buffer(
                    grout.grout_width, join_style="mitre"
                )
            )
    surfaces = _group(finish, pieces, place, builder)
    surfaces += _grout(finish, area, place, grout, _face_depth(builder, finish))
    return surfaces


def _clip(pieces: list[Piece], area) -> list[Piece]:
    out = []
    for piece in pieces:
        for part in polygons(piece.polygon.intersection(area)):
            out.append(
                Piece(
                    part,
                    piece.tile,
                    piece.image,
                    piece.frame,
                    piece.full and part.area >= piece.polygon.area - 1.0,
                    piece.role,
                )
            )
    return out


def _mark_u(builder: _Builder, mark: Mark, line: WallLine) -> float:
    if mark.offset is None:
        raise Unresolved("one of its edges is not known")
    if mark.datum == "right-corner":
        return line.length - mark.offset
    return builder._datum_u(mark.datum, line) + mark.offset


def _mark_z(builder: _Builder, mark: Mark) -> float:
    if mark.offset is None:
        raise Unresolved("one of its edges is not known")
    if mark.datum == "ceiling":
        return builder.ceiling_z - mark.offset
    return builder._datum_z(mark.datum) + mark.offset


def _spans(builder: _Builder, finish: Finish) -> list[Span]:
    region = finish.region
    spans = []
    start = 0.0
    for wall_span in region.walls:
        line = builder.lines.get(wall_span.wall)
        if line is None:
            raise Unresolved(f"wall '{wall_span.wall}' is not known")
        z0 = _mark_z(builder, wall_span.bottom or region.bottom)
        z1 = _mark_z(builder, wall_span.top or region.top)
        u0 = _mark_u(builder, wall_span.start, line)
        u1 = _mark_u(builder, wall_span.end, line)
        u0, u1 = max(min(u0, u1), 0.0), min(max(u0, u1), line.length)
        spans.append(Span(line, u0, u1, z0, z1, start))
        start += u1 - u0
    return [_trimmed(builder, finish, spans, i) for i in range(len(spans))]


def _trimmed(builder: _Builder, finish: Finish, spans: list[Span], index: int) -> Span:
    """Allow for the wall surfaces at inside corners.

    Where two tiled walls meet, the longer one runs through and the shorter one butts
    against its tile face. An untiled wall at an inside corner still has its board.
    """
    span = spans[index]
    walls = builder.space.walls
    order = [w.id for w in walls]
    i = order.index(span.line.id)
    lengths: dict[str, tuple[float, int]] = {}
    for n, s in enumerate(spans):  # a wall may have several spans: compare the total
        total, first = lengths.get(s.line.id, (0.0, n))
        lengths[s.line.id] = (total + s.length, first)
    face = _face_depth(builder, finish)

    def allowance(neighbour: str) -> float:
        if neighbour not in lengths:
            return BOARD
        mine, other = lengths[span.line.id], lengths[neighbour]
        runs_through = mine[0] > other[0] or (mine[0] == other[0] and mine[1] < other[1])
        return BOARD if runs_through else face

    trim0 = trim1 = 0.0
    if span.u0 <= 0.5 and walls[i - 1].turn == "right":  # an inside corner at the start
        trim0 = allowance(order[i - 1])
    if span.u1 >= span.line.length - 0.5 and walls[i].turn == "right":
        trim1 = allowance(order[(i + 1) % len(order)])
    return Span(span.line, span.u0, span.u1, span.z0, span.z1, span.start, trim0, trim1)


def _cutouts(builder: _Builder, span: Span) -> list[Polygon]:
    """Openings and built-in items on the wall: tile goes around them."""
    holes = []
    for box_ in builder.boxes.values():
        if box_.host != span.line.id:
            continue
        ctype = builder.catalog.get(box_.type or "")
        if box_.kind != "opening" and not (box_.kind == "element" and ctype and ctype.in_wall):
            continue
        u = (box_.center[0] - span.line.start[0]) * span.line.direction[0] + (
            box_.center[1] - span.line.start[1]
        ) * span.line.direction[1]
        # Only what is inside the wall is cut out: a cabinet door in front covers the edge.
        inside = [p for p in box_.shape if not p.in_front] if box_.kind == "element" else []
        for x, z in [(p.x, p.z) for p in inside] or [((0, 1), (0, 1))]:
            x0 = span.start + (u - box_.width / 2 + x[0] * box_.width - span.u0)
            x1 = span.start + (u - box_.width / 2 + x[1] * box_.width - span.u0)
            holes.append(box(x0, box_.z + z[0] * box_.height, x1, box_.z + z[1] * box_.height))
    return holes


def _standing(builder: _Builder, span: Span, item_ids: list[str]) -> list[Polygon]:
    """Items standing against the wall, like a vanity: tile stops at their sides."""
    holes = []
    for item_id in item_ids:
        item = builder.boxes.get(item_id)
        if item is None:
            raise Unresolved(f"'{item_id}', which the tile goes around, is not placed")
        line = span.line
        u = (item.center[0] - line.start[0]) * line.direction[0] + (
            item.center[1] - line.start[1]
        ) * line.direction[1]
        half = item.half_extent(line.direction)
        x0 = span.start + (u - half - span.u0)
        x1 = span.start + (u + half - span.u0)
        holes.append(box(x0, item.z, x1, item.z + item.height))
    return holes


def _wall_area(builder: _Builder, spans: list[Span], except_: list[str]):
    """The whole run of walls as one area, and the part tile can cover after allowing for
    the corners. Borders follow the outline of the whole run, not the corner gaps."""
    outline = unary_union([box(s.start, s.z0, s.start + s.length, s.z1) for s in spans])
    usable = unary_union([box(s.usable[0], s.z0, s.usable[1], s.z1) for s in spans])
    holes = [h for s in spans for h in _cutouts(builder, s)]
    holes += [h for s in spans for h in _standing(builder, s, except_)]
    if holes:
        outline = outline.difference(unary_union(holes))
    area = outline.intersection(usable)

    def place(polygon: Polygon, depth: float):
        """Fold a flat piece back onto the walls: one (wall, 3D polygon) per wall."""
        out = []
        for span in spans:
            part = polygon.intersection(box(span.start, -1e9, span.start + span.length, 1e9))
            for piece in polygons(part):
                out.append((span.line.id, piece, _wall_point(span, depth)))
        return out

    return (outline, area), place


def _wall_point(span: Span, depth: float):
    def to_3d(x: float, y: float) -> tuple[float, float, float]:
        px, py = span.line.point(span.u0 + (x - span.start), depth)
        return (px, py, y)

    return to_3d


def _footprint(item: Box) -> Polygon:
    """Where the item meets the floor: the parts of its shape that start at the bottom
    (so tile runs into a cabinet's toe kick), or its whole box."""
    ax, ay = item.x_axis
    bx, by = -ay, ax
    cx, cy = item.center
    ranges = [(p.x, p.y) for p in item.shape if p.z[0] == 0] or [((0, 1), (0, 1))]
    rects = []
    for (x0, x1), (y0, y1) in ranges:
        # Item coordinates: x from the left, y out from the back (at +depth/2).
        corners = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
        local = [((x - 0.5) * item.width, (0.5 - y) * item.depth) for x, y in corners]
        rects.append(Polygon([(cx + ax * u + bx * v, cy + ay * u + by * v) for u, v in local]))
    return unary_union(rects)


def _floor_area(builder: _Builder, except_: list[str]):
    area = Polygon(builder.space_outline)
    for item_id in except_:
        item = builder.boxes.get(item_id)
        if item is None:
            raise Unresolved(f"'{item_id}', which the floor tile goes around, is not placed")
        area = area.difference(_footprint(item))

    def place(polygon: Polygon, depth: float):
        return [(None, polygon, lambda x, y: (x, y, depth))]

    return area, place


def _recess_area(builder: _Builder, opening_id: str | None):
    opening = builder.boxes.get(opening_id or "")
    if opening is None or opening.host is None:
        raise Unresolved(f"recess '{opening_id}' is not placed")
    line = builder.lines[opening.host]
    u = (opening.center[0] - line.start[0]) * line.direction[0] + (
        opening.center[1] - line.start[1]
    ) * line.direction[1]
    span = Span(
        line,
        u - opening.width / 2,
        u + opening.width / 2,
        opening.z,
        opening.z + opening.height,
        0.0,
    )
    area = box(0.0, span.z0, span.length, span.z1)

    def place(polygon: Polygon, depth: float):
        return [(line.id, polygon, _wall_point(span, depth - opening.depth))]

    return area, place


def _fill_width(field: tuple | None, available: float) -> float:
    """Width left for a center strip with whole field tiles on both sides. A tile strip
    is ripped to this width."""
    if field is None:
        raise Unresolved("a 'fill' band needs field tile to fill around")
    layout, tile = field
    across = tile.width if layout.orientation == "vertical" else tile.length
    step = across + tile.grout_width
    per_side = int((available - MIN_FILL) / 2 // step)
    if per_side < 1:
        raise Unresolved("the wall is too narrow for whole tiles beside the strip")
    return available - 2 * per_side * step


def _feature(
    builder: _Builder, feature: Feature, spans: list[Span], field_tile: tuple | None = None
) -> Band | Border:
    tile = builder.tiles[feature.tile]
    width = feature.width or (DEFAULT_STRIP if tile.mosaic else tile.width)
    if feature.kind == "band" and feature.wall is not None:
        span = next((s for s in spans if s.line.id == feature.wall), None)
        if span is None:
            raise Unresolved(
                f"its band is on wall '{feature.wall}', which this tile does not cover"
            )
        x0, x1 = span.usable
        if feature.center.datum == "middle":
            middle = (x0 + x1) / 2 + (feature.center.offset or 0.0)
        else:
            middle = span.start + (_mark_u(builder, feature.center, span.line) - span.u0)
        if feature.fill:
            width = _fill_width(field_tile, x1 - x0)
        return Band(tile, middle - width / 2, width, vertical=True)
    if feature.kind == "band":
        return Band(tile, _mark_z(builder, feature.at), width)
    return Border(tile, feature.sides, width)


def _face_depth(builder: _Builder, finish: Finish) -> float:
    """Where the tile faces are. Thinner tile is built up with thinset to sit flush with
    the thickest tile in the finish."""
    base = WALL_SETTING if finish.region.walls or finish.region.opening else FLOOR_SETTING
    tile_ids = [finish.field.tile] if finish.field else []
    tile_ids += [f.tile for f in finish.features]
    return base + max(builder.tiles[t].thickness for t in tile_ids)


def _faces(polygon: Polygon) -> list[Polygon]:
    """Faces Blender can draw: the polygon itself, or triangles when it has holes."""
    if not polygon.interiors:
        return [polygon]
    return [t for t in shapely.constrained_delaunay_triangles(polygon).geoms]


def _group(finish: Finish, pieces: list[Piece], place, builder: _Builder) -> list[Surface]:
    groups: dict[tuple, list] = defaultdict(list)
    for piece in pieces:
        tile = builder.tiles[piece.tile]
        depth = _face_depth(builder, finish)
        for wall, part, to_3d in place(piece.polygon, depth):
            for face in _faces(part):
                ring = list(face.exterior.coords)[:-1]
                groups[(wall, tile.id, piece.image)].append(
                    ([to_3d(x, y) for x, y in ring], [piece.frame.uv(x, y) for x, y in ring])
                )
    surfaces = []
    for (wall, tile_id, image), faces in groups.items():
        tile = builder.tiles[tile_id]
        surfaces.append(
            Surface(
                f"Tile/{finish.id}/{wall or 'floor'}/{tile_id}-{image}",
                wall,
                tile_id,
                tile.finish,
                str(tile.images[image]),
                None,
                [f for f, _ in faces],
                [u for _, u in faces],
            )
        )
    return surfaces


def _grout(finish: Finish, area, place, tile, face_depth: float) -> list[Surface]:
    depth = face_depth - GROUT_RECESS
    by_wall: dict[str | None, list] = defaultdict(list)
    for polygon in polygons(area):
        for wall, part, to_3d in place(polygon, depth):
            for face in _faces(part):
                ring = list(face.exterior.coords)[:-1]
                by_wall[wall].append(([to_3d(x, y) for x, y in ring], [(0.0, 0.0)] * len(ring)))
    return [
        Surface(
            f"Grout/{finish.id}/{wall or 'floor'}",
            wall,
            None,
            "grout",
            None,
            tile.grout_color,
            [f for f, _ in faces],
            [u for _, u in faces],
        )
        for wall, faces in by_wall.items()
    ]
