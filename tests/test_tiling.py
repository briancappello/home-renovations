import itertools
from pathlib import Path

import pytest
from shapely.geometry import box
from shapely.ops import unary_union

from home_renovations.construction.tiling import Band, Border, lay_out
from home_renovations.spec.materials import Tile
from home_renovations.spec.model import Layout

IN = 25.4
GROUT = IN / 8

CALACATTA = Tile(
    "calacatta",
    23.62 * IN,
    11.81 * IN,
    9.5,
    "polished",
    (Path("a.jpg"), Path("b.jpg")),
    False,
    GROUT,
    "#ccc",
)
PLANK = Tile(
    "plank", 47.24 * IN, 7.87 * IN, 10.0, "polished", (Path("p.jpg"),), False, GROUT, "#ccc"
)
MOSAIC = Tile("mosaic", 11.81 * IN, 11.81 * IN, 8.0, "glass", (Path("m.jpg"),), True, GROUT, "#ccc")


def gaps_respected(pieces):
    for a, b in itertools.combinations(pieces, 2):
        assert a.polygon.distance(b.polygon) >= GROUT - 0.01


def test_field_counts_full_and_cut_tiles():
    area = box(0, 0, 48 * IN, 24 * IN)
    pieces = lay_out(area, (Layout("calacatta", "grid"), CALACATTA), [])
    assert sum(p.full for p in pieces) == 4  # two whole tiles per row, two rows
    assert all(p.polygon.within(area.buffer(0.01)) for p in pieces)
    gaps_respected(pieces)
    covered = unary_union([p.polygon for p in pieces]).area
    assert covered == pytest.approx(area.area, rel=0.03)  # the rest is grout


def test_offset_rows_shift_by_a_share_of_a_tile():
    area = box(0, 0, 72 * IN, 24 * IN)
    pieces = lay_out(area, (Layout("calacatta", "offset", offset=1 / 3), CALACATTA), [])
    step = 23.62 * IN + GROUT
    first_row = sorted(p.polygon.bounds[0] for p in pieces if p.polygon.bounds[1] < 1)
    row_step = 11.81 * IN + GROUT
    second_row = sorted(
        p.polygon.bounds[0] for p in pieces if p.polygon.bounds[1] == pytest.approx(row_step)
    )
    # Row 2 joints sit a third of a tile to the left of row 1's.
    assert first_row[1] == pytest.approx(step)
    assert second_row[1] == pytest.approx(step - step / 3)


def test_vertical_orientation_and_texture_frame():
    area = box(0, 0, 24 * IN, 48 * IN)
    pieces = lay_out(area, (Layout("calacatta", "grid", orientation="vertical"), CALACATTA), [])
    full = next(p for p in pieces if p.full)
    _, miny, _, maxy = full.polygon.bounds
    assert maxy - miny == pytest.approx(23.62 * IN)  # long side runs up
    corners = [full.frame.uv(x, y) for x, y in full.polygon.exterior.coords]
    us = [round(u, 6) for u, _ in corners]
    vs = [round(abs(v), 6) for _, v in corners]
    assert min(us) == 0 and max(us) == 1
    assert min(vs) == 0 and max(vs) == 1


def test_border_on_all_sides_then_field_inside():
    area = box(0, 0, 60 * IN, 40 * IN)
    border = Border(PLANK, ("top", "bottom", "left", "right"), PLANK.width)
    pieces = lay_out(area, (Layout("calacatta", "offset"), CALACATTA), [border])
    planks = [p for p in pieces if p.role == "border"]
    field = [p for p in pieces if p.role == "field"]
    assert planks and field
    inner = area.buffer(-(PLANK.width + GROUT - 0.01))
    assert all(p.polygon.within(inner) for p in field)
    for p in planks:
        assert not p.polygon.intersects(area.buffer(-(PLANK.width + 0.01)))
    gaps_respected(pieces)


def test_border_only_on_chosen_sides():
    area = box(0, 0, 60 * IN, 30 * IN)
    pieces = lay_out(area, None, [Border(PLANK, ("top",), PLANK.width)])
    assert pieces
    assert all(p.polygon.bounds[1] >= (30 - 7.87) * IN - 0.01 for p in pieces)


def test_mosaic_band():
    area = box(0, 0, 60 * IN, 80 * IN)
    band = Band(MOSAIC, 48 * IN, 2 * IN)
    pieces = lay_out(area, (Layout("calacatta"), CALACATTA), [band])
    strip = [p for p in pieces if p.role == "band"]
    assert len(strip) == 1
    assert strip[0].polygon.bounds[1] == pytest.approx(48 * IN)
    assert strip[0].polygon.bounds[3] == pytest.approx(50 * IN)
    # The sheet photo repeats at its real size: 60 in is about 5 sheets wide.
    u_end = strip[0].frame.uv(60 * IN, 48 * IN)[0]
    assert u_end == pytest.approx(60 / 11.81)
    gaps_respected(pieces)


def test_vertical_band_of_planks_runs_up_the_wall():
    area = box(0, 0, 32 * IN, 81 * IN)
    band = Band(PLANK, 12.065 * IN, PLANK.width, vertical=True)
    pieces = lay_out(area, (Layout("calacatta", orientation="vertical"), CALACATTA), [band])
    planks = [p for p in pieces if p.role == "band"]
    assert len(planks) == 2  # 81 in of wall: one whole 47.24 in plank and a cut one
    for p in planks:
        minx, _, maxx, _ = p.polygon.bounds
        assert minx == pytest.approx(12.065 * IN) and maxx == pytest.approx(19.935 * IN)
    assert sum(p.full for p in planks) == 1
    gaps_respected(pieces)


def test_field_axis_follows_a_given_direction():
    area = box(0, 0, 60 * IN, 60 * IN)
    pieces = lay_out(area, (Layout("calacatta", "grid"), CALACATTA), [], field_axis=(0.0, 1.0))
    full = next(p for p in pieces if p.full)
    _, miny, _, maxy = full.polygon.bounds
    assert maxy - miny == pytest.approx(23.62 * IN)


def test_mosaic_rows_run_along_the_strip():
    area = box(0, 0, 32 * IN, 80 * IN)
    vertical = lay_out(area, None, [Band(MOSAIC, 12 * IN, 7 * IN, vertical=True)])
    (strip,) = vertical
    # Moving up the strip moves along the sheet's rows (u); moving across changes v.
    u0, v0 = strip.frame.uv(14 * IN, 10 * IN)
    u1, v1 = strip.frame.uv(14 * IN, 20 * IN)
    assert u1 - u0 == pytest.approx(10 / 11.81) and v1 == pytest.approx(v0)

    side = lay_out(area, None, [Border(MOSAIC, ("left",), 2 * IN)])
    assert all(abs(p.frame.axis[0]) < 1e-9 for p in side)  # the left edge runs up

    flat = lay_out(area, None, [Band(MOSAIC, 40 * IN, 2 * IN)])
    assert flat[0].frame.axis == (1.0, 0.0)


GLASS = Tile("glass", 5.9 * IN, 1.85 * IN, 8.0, "glass", (Path("g.jpg"),), False, GROUT, "#ccc")


def test_strip_of_small_tile_is_centered_with_matching_edges():
    area = box(0, 0, 32 * IN, 80 * IN)
    start, width = 12.435 * IN, 7.13 * IN
    pieces = lay_out(area, None, [Band(GLASS, start, width, vertical=True)])
    columns = {}
    for p in pieces:
        minx, miny, maxx, maxy = p.polygon.bounds
        columns.setdefault((round(minx, 1), round(maxx, 1)), []).append(maxy - miny)
    spans = sorted(columns)
    widths = [b - a for a, b in spans]
    assert len(spans) == 5  # three whole columns, a cut column at each edge
    assert widths[0] == pytest.approx(widths[-1], abs=0.2)  # symmetric
    assert widths[1:4] == pytest.approx([1.85 * IN] * 3, abs=0.2)
    assert spans[0][0] == pytest.approx(start, abs=0.2) and spans[-1][1] == pytest.approx(
        start + width, abs=0.2
    )
    # Pieces run up the strip: whole pieces are 5.9 in tall.
    assert max(h for hs in columns.values() for h in hs) == pytest.approx(5.9 * IN, abs=0.2)
    gaps_respected(pieces)
