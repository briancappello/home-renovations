"""Lay out tile in a flat area: borders and bands first, then the field.

Works in 2D, in millimetres. The caller turns the area of a floor or a run of walls into
a flat polygon, and turns the resulting pieces back into 3D.
"""

from __future__ import annotations

import itertools
import math
import zlib
from dataclasses import dataclass

from shapely import affinity
from shapely.geometry import MultiPolygon, Polygon, box
from shapely.geometry.base import BaseGeometry
from shapely.ops import unary_union

from home_renovations.spec.materials import Tile
from home_renovations.spec.model import Layout

MIN_AREA = 1.0  # mm²: smaller slivers are dropped
FULL_TOLERANCE = 2.0  # mm²: a piece this close to a whole tile's area is a full tile


@dataclass(frozen=True)
class Frame:
    """Maps points in the area to texture coordinates: `origin`, then `axis` along the
    tile's length, scaled so one tile (or one mosaic sheet) is 0..1."""

    origin: tuple[float, float]
    axis: tuple[float, float]
    length: float
    width: float

    def uv(self, x: float, y: float) -> tuple[float, float]:
        dx, dy = x - self.origin[0], y - self.origin[1]
        ax, ay = self.axis
        return ((dx * ax + dy * ay) / self.length, (-dx * ay + dy * ax) / self.width)


@dataclass(frozen=True)
class Piece:
    polygon: Polygon
    tile: str
    image: int
    frame: Frame
    full: bool
    role: str  # field | border | band


@dataclass(frozen=True)
class Band:
    """A strip across the area (from `start` up), or up it (from `start` to the right)."""

    tile: Tile
    start: float
    width: float
    vertical: bool = False


@dataclass(frozen=True)
class Border:
    tile: Tile
    sides: tuple[str, ...]
    width: float


def polygons(geometry: BaseGeometry) -> list[Polygon]:
    if geometry.is_empty:
        return []
    if isinstance(geometry, Polygon):
        return [geometry] if geometry.area > MIN_AREA else []
    if isinstance(geometry, MultiPolygon):
        return [p for p in geometry.geoms if p.area > MIN_AREA]
    return [p for g in getattr(geometry, "geoms", []) for p in polygons(g)]


def lay_out(
    area: BaseGeometry,
    field: tuple[Layout, Tile] | None,
    features: list[Band | Border],
    field_axis: tuple[float, float] | None = None,
) -> list[Piece]:
    """`field_axis` overrides the field's orientation: the direction its length runs."""
    pieces, remaining = lay_features(area, features)
    if field is not None:
        layout, tile = field
        pieces += lay_field(remaining, layout, tile, field_axis)
    return pieces


def lay_features(
    area: BaseGeometry, features: list[Band | Border]
) -> tuple[list[Piece], BaseGeometry]:
    """Lay borders and bands in order. Returns their pieces and the area left for the field."""
    pieces: list[Piece] = []
    remaining = area
    for feature in features:
        placed = (
            _band(remaining, feature) if isinstance(feature, Band) else _border(remaining, feature)
        )
        pieces += placed
        if placed:
            gap = feature.tile.grout_width
            taken = unary_union([p.polygon for p in placed]).buffer(gap, join_style="mitre")
            remaining = remaining.difference(taken)
    return pieces, remaining


def lay_field(
    area: BaseGeometry, layout: Layout, tile: Tile, axis: tuple[float, float] | None = None
) -> list[Piece]:
    return _field(area, layout, tile, axis)


def _image(tile: Tile, *key: object) -> int:
    if len(tile.images) <= 1:
        return 0
    return zlib.crc32(repr((tile.id, *key)).encode()) % len(tile.images)


def _sheet(
    area: BaseGeometry, tile: Tile, role: str, axis: tuple[float, float] = (1.0, 0.0)
) -> list[Piece]:
    """Mosaic: one piece per area, with the sheet photo repeated at its real size. The
    sheet's rows run along `axis`, so a strip cut from it runs along the strip."""
    frame = Frame((0.0, 0.0), axis, tile.length, tile.width)
    return [Piece(p, tile.id, 0, frame, False, role) for p in polygons(area)]


def _rows(
    area: BaseGeometry,
    tile: Tile,
    axis: tuple[float, float],
    offset: float,
    role: str,
    origin: tuple[float, float] | None = None,
    max_rows: int | None = None,
) -> list[Piece]:
    """Rows of tiles running along `axis`, each row shifted by `offset` of a tile."""
    if area.is_empty:
        return []
    angle = math.degrees(math.atan2(axis[1], axis[0]))
    local_area = affinity.rotate(area, -angle, origin=(0, 0))
    if origin is None:
        start_x, start_y = local_area.bounds[0], local_area.bounds[1]
    else:
        start_x, start_y = _turn(origin, -axis[1], axis[0])
    _, _, maxx, maxy = local_area.bounds
    minx = min(start_x, local_area.bounds[0])
    step_x = tile.length + tile.grout_width
    step_y = tile.width + tile.grout_width
    pieces = []
    row = 0
    y = start_y
    while y < maxy and (max_rows is None or row < max_rows):
        shift = (row * offset * step_x) % step_x
        x = start_x - shift
        while x > minx:
            x -= step_x
        col = 0
        while x < maxx:
            rect = box(x, y, x + tile.length, y + tile.width)
            cut = rect.intersection(local_area)
            for part in polygons(cut):
                world = affinity.rotate(part, angle, origin=(0, 0))
                frame = Frame(_turn((x, y), axis[1], axis[0]), axis, tile.length, tile.width)
                full = abs(part.area - tile.length * tile.width) < FULL_TOLERANCE
                pieces.append(Piece(world, tile.id, _image(tile, row, col), frame, full, role))
            x += step_x
            col += 1
        y += step_y
        row += 1
    return pieces


def _turn(point: tuple[float, float], sin: float, cos: float) -> tuple[float, float]:
    """Rotate a point about the origin."""
    x, y = point
    return (x * cos - y * sin, x * sin + y * cos)


def _field(
    area: BaseGeometry, layout: Layout, tile: Tile, axis: tuple[float, float] | None
) -> list[Piece]:
    if tile.mosaic:
        return _sheet(area, tile, "field")
    if axis is None:
        axis = (1.0, 0.0) if layout.orientation == "horizontal" else (0.0, 1.0)
    offset = layout.offset if layout.pattern == "offset" else 0.0
    return _rows(area, tile, axis, offset, "field")


def _band(area: BaseGeometry, band: Band) -> list[Piece]:
    minx, miny, maxx, maxy = area.bounds
    end = band.start + band.width
    if band.vertical:
        strip = box(band.start, miny - 1, end, maxy + 1).intersection(area)
    else:
        strip = box(minx - 1, band.start, maxx + 1, end).intersection(area)
    tile = band.tile
    if tile.mosaic:
        return _sheet(strip, tile, "band", (0.0, 1.0) if band.vertical else (1.0, 0.0))
    # Rows of tile along the strip, half offset like a mosaic sheet. Rows are centered,
    # so any cut rows at the two edges match; a strip narrower than one tile is one
    # ripped row.
    step = tile.width + tile.grout_width
    rows = max(int((band.width + tile.grout_width) // step), 1)
    used = rows * tile.width + (rows - 1) * tile.grout_width
    margin = (band.width - used) / 2 if band.width > tile.width else 0.0
    if band.vertical:
        # Rows build toward the left of the axis, so start at the right edge.
        origin = (end - margin + (step if margin > tile.grout_width else 0.0), miny)
        return _rows(strip, tile, (0.0, 1.0), 0.5, "band", origin=origin)
    origin = (minx, band.start + margin - (step if margin > tile.grout_width else 0.0))
    return _rows(strip, tile, (1.0, 0.0), 0.5, "band", origin=origin)


def _side(normal: tuple[float, float]) -> str | None:
    nx, ny = normal
    if ny > 0.7:
        return "top"
    if ny < -0.7:
        return "bottom"
    if nx < -0.7:
        return "left"
    if nx > 0.7:
        return "right"
    return None


def _border(area: BaseGeometry, border: Border) -> list[Piece]:
    pieces: list[Piece] = []
    available = area
    tile = border.tile
    for poly in polygons(area):
        ring = poly.exterior
        coords = list(ring.coords)
        if ring.is_ccw is False:
            coords.reverse()
        for (x0, y0), (x1, y1) in itertools.pairwise(coords):
            length = math.hypot(x1 - x0, y1 - y0)
            if length < 1.0:
                continue
            axis = ((x1 - x0) / length, (y1 - y0) / length)
            outward = (axis[1], -axis[0])  # counter-clockwise ring: outside is on the right
            side = _side(outward)
            if side is None or side not in border.sides:
                continue
            inward = (-outward[0], -outward[1])
            w = border.width
            strip = Polygon(
                [
                    (x0, y0),
                    (x1, y1),
                    (x1 + inward[0] * w, y1 + inward[1] * w),
                    (x0 + inward[0] * w, y0 + inward[1] * w),
                ]
            ).intersection(available)
            if strip.is_empty:
                continue
            if tile.mosaic:
                placed = _sheet(strip, tile, "border", axis)
            else:
                placed = _rows(strip, tile, axis, 0.0, "border", origin=(x0, y0), max_rows=1)
            pieces += placed
            if placed:
                taken = unary_union([p.polygon for p in placed])
                available = available.difference(taken.buffer(tile.grout_width, join_style="mitre"))
    return pieces
