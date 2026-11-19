import textwrap

import pytest
from PIL import Image
from shapely.geometry import Point, Polygon
from shapely.ops import unary_union

from home_renovations.construction.finishes import BOARD, FLOOR_SETTING, WALL_SETTING
from home_renovations.construction.geometry import build_scenes
from home_renovations.library import load_catalog
from home_renovations.spec.loader import load_renovation

IN = 25.4

MATERIALS = """
materials:
  marble:
    kind: tile
    size: { length: 23.62 in, width: 11.81 in }
    thickness: 9.5 mm
    finish: polished
    images: [t/a.jpg, t/b.jpg]
  plank:
    kind: tile
    size: { length: 47.24 in, width: 7.87 in }
    thickness: 10 mm
    finish: polished
    images: [t/a.jpg]
  mosaic:
    kind: tile
    mosaic: true
    size: { length: 11.81 in, width: 11.81 in }
    thickness: 8 mm
    finish: glass
    images: [t/a.jpg]
"""

# A 90 x 60 room; the tub fills the bottom-right corner alcove (60 x 30).
SPACE = """
space: room
ceiling: {offset: 96, from: subfloor, to: joists}
walls:
  - {id: top, length: 90}
  - {id: right, length: 60}
  - {id: bottom, length: 90}
  - {id: left, length: 60}
openings:
  - id: window-opening
    wall: right
    kind: window
    phase: existing
    width: 20
    height: 30
    along: {offset: 35, from: left-corner, to: left-edge}
    up: {offset: 50, from: subfloor, to: bottom}
  - id: niche
    wall: bottom
    kind: recess
    phase: existing
    width: 12
    height: 24
    depth: 3
    along: {offset: 30, from: left-corner, to: center}
    up: {offset: 40, from: subfloor, to: bottom}
elements:
  - id: tub
    type: alcove-tub
    phase: existing
    back_to: bottom
    plan:
      - {offset: 0, from: bottom, to: near-edge}
      - {offset: 0, from: right, to: near-edge}
    size: {width: 60, depth: 30, height: 15}
finishes:
  - id: shower
    phase: tile
    region:
      walls:
        - { wall: right, start: { offset: 30, from: right-corner } }
        - { wall: bottom, end: { offset: 60, from: left-corner } }
      bottom: tub.top
      top: ceiling
    field: { tile: marble, offset: 1/3 }
    features:
      - band: { tile: mosaic, at: { offset: 48 in, from: subfloor } }
  - id: niche-back
    phase: tile
    region: { opening: niche }
    field: { tile: mosaic }
  - id: floor
    phase: tile
    region: { floor: true, except: [tub] }
    field: { tile: marble, pattern: grid }
    features:
      - border: { tile: plank }
"""


@pytest.fixture
def scene(tmp_path):
    return make_scene(tmp_path, SPACE)


def make_scene(tmp_path, space):
    (tmp_path / "spaces").mkdir()
    (tmp_path / "t").mkdir()
    for name in "ab":
        Image.new("RGB", (8, 8)).save(tmp_path / "t" / f"{name}.jpg")
    (tmp_path / "renovation.yaml").write_text(
        textwrap.dedent("""
        renovation: test
        default_unit: in
        phases: [existing, tile]
        spaces: [room]
    """)
    )
    (tmp_path / "materials.yaml").write_text(MATERIALS)
    (tmp_path / "spaces" / "room.yaml").write_text(space)
    renovation, findings = load_renovation(tmp_path)
    assert not [f for f in findings if f.severity.value == "error"], findings
    (result,) = build_scenes(renovation, load_catalog())
    return result


def by_name(scene, prefix):
    return [s for s in scene.surfaces if s.name.startswith(prefix)]


def test_shower_tile_wraps_the_corner_and_skips_the_window(scene):
    tiles = by_name(scene, "Tile/shower/")
    assert {s.wall for s in tiles} == {"right", "bottom"}
    for surface in tiles:
        for face in surface.faces:
            assert min(z for _, _, z in face) >= 15 * IN - 0.01  # above the tub rim
            assert max(z for _, _, z in face) <= 96 * IN + 0.01
    # The right wall runs down at x = 90; its tile face sits in front of the studs.
    right = [f for s in tiles if s.wall == "right" and s.tile == "marble" for f in s.faces]
    expected_x = 90 * IN - WALL_SETTING - 9.5
    assert all(x == pytest.approx(expected_x) for f in right for x, _, _ in f)
    # No tile inside the window opening (30 in of the right wall, 50..80 in up).
    window = Polygon(
        [(35 * IN, 50 * IN), (55 * IN, 50 * IN), (55 * IN, 80 * IN), (35 * IN, 80 * IN)]
    )
    for face in right:
        flat = Polygon([(60 * IN - y, z) for _, y, z in face])
        assert flat.intersection(window).area < 1.0


def test_mosaic_band_in_the_shower(scene):
    band = [s for s in by_name(scene, "Tile/shower/") if s.tile == "mosaic"]
    zs = [z for s in band for f in s.faces for _, _, z in f]
    assert min(zs) == pytest.approx(48 * IN) and max(zs) == pytest.approx(50 * IN)


def test_floor_border_goes_around_the_tub(scene):
    planks = [s for s in by_name(scene, "Tile/floor/") if s.tile == "plank"]
    assert planks
    z = FLOOR_SETTING + 10.0
    assert all(p[2] == pytest.approx(z) for s in planks for f in s.faces for p in f)
    tub = Polygon([(30 * IN, 0), (90 * IN, 0), (90 * IN, 30 * IN), (30 * IN, 30 * IN)])
    for surface in by_name(scene, "Tile/floor/"):
        for face in surface.faces:
            assert Polygon([(x, y) for x, y, _ in face]).intersection(tub).area < 1.0


def test_niche_back_sits_inside_the_wall(scene):
    (niche,) = by_name(scene, "Tile/niche-back/")
    ys = {round(y, 3) for f in niche.faces for _, y, _ in f}
    # Bottom wall at y = 0, niche 3 in deep, back tiled with board and mosaic.
    assert ys == {round(-3 * IN + WALL_SETTING + 8.0, 3)}
    assert by_name(scene, "Grout/niche-back/")


def test_texture_coordinates_match_faces(scene):
    for surface in scene.surfaces:
        assert len(surface.faces) == len(surface.uvs)
        for face, uv in zip(surface.faces, surface.uvs, strict=True):
            assert len(face) == len(uv) >= 3


def test_thinner_tile_sits_flush_and_grout_stays_behind_every_face(scene):
    for finish in ("shower", "floor"):
        tiles = by_name(scene, f"Tile/{finish}/")
        grout = by_name(scene, f"Grout/{finish}/")
        if finish == "shower":
            depth = {
                round(x, 3) for s in tiles if s.wall == "right" for f in s.faces for x, _, _ in f
            }
            grout_depth = {
                round(x, 3) for s in grout if s.wall == "right" for f in s.faces for x, _, _ in f
            }
            assert len(depth) == 1  # the 8 mm mosaic band is flush with the 9.5 mm marble
            assert min(grout_depth) > max(depth)  # grout is behind (larger x = deeper)
        else:
            depth = {round(z, 3) for s in tiles for f in s.faces for _, _, z in f}
            grout_depth = {round(z, 3) for s in grout for f in s.faces for _, _, z in f}
            assert len(depth) == 1
            assert max(grout_depth) < min(depth)


def test_vertical_center_strip_and_floor_along_a_wall(tmp_path):
    space = (
        SPACE.replace(
            """      - band: { tile: mosaic, at: { offset: 48 in, from: subfloor } }""",
            """      - band: { tile: plank, wall: right, center: { offset: 15, from: right-corner } }""",
        )
        .replace(
            "    field: { tile: marble, pattern: grid }",
            "    field: { tile: marble, pattern: grid, along: right }",
        )
        .replace("      - border: { tile: plank }\n", "")
    )
    scene = make_scene(tmp_path, space)
    planks = [s for s in by_name(scene, "Tile/shower/") if s.tile == "plank"]
    assert planks and {s.wall for s in planks} == {"right"}
    # The right wall runs from y = 60 down to y = 0; 15 in from its right corner is y = 15.
    ys = [y for s in planks for f in s.faces for _, y, _ in f]
    assert min(ys) == pytest.approx((15 - 7.87 / 2) * IN)
    assert max(ys) == pytest.approx((15 + 7.87 / 2) * IN)
    # Floor tile now runs parallel to the right wall: whole tiles are 23.62 in along y.
    floor_faces = [f for s in by_name(scene, "Tile/floor/") for f in s.faces]
    spans_y = [max(p[1] for p in f) - min(p[1] for p in f) for f in floor_faces]
    assert max(spans_y) == pytest.approx(23.62 * IN)


def test_wall_tile_goes_around_items_standing_against_the_wall(tmp_path):
    space = (
        SPACE
        + """
  - id: base
    phase: tile
    region:
      walls:
        - { wall: top }
      bottom: subfloor
      top: { offset: 8, from: subfloor }
      except: [cabinet]
    field: { tile: plank, pattern: grid }
""".replace("finishes:\n", "")
    )
    space = space.replace(
        """    size: {width: 60, depth: 30, height: 15}
finishes:""",
        """    size: {width: 60, depth: 30, height: 15}
  - id: cabinet
    type: vanity-cabinet
    phase: existing
    back_to: top
    plan:
      - {offset: 0, from: top, to: near-edge}
      - {offset: 0, from: left, to: near-edge}
    size: {width: 30, depth: 21, height: 34}
finishes:""",
    )
    scene = make_scene(tmp_path, space)
    base = [s for s in scene.surfaces if s.name.startswith("Tile/base/")]
    xs = [x for s in base for f in s.faces for x, _, _ in f]
    assert min(xs) == pytest.approx(30 * IN)  # starts where the 30 in cabinet ends
    assert max(xs) == pytest.approx(90 * IN - BOARD)  # the right wall's board is in the way


def test_center_strip_fills_between_whole_tiles_on_a_short_wall(tmp_path):
    # Shower walls: right (30 in of it, the alcove end) and bottom (60 in). The right wall
    # butts into the bottom wall's tile, so it loses that finished face at the corner.
    space = SPACE.replace(
        "    field: { tile: marble, offset: 1/3 }\n    features:\n"
        "      - band: { tile: mosaic, at: { offset: 48 in, from: subfloor } }",
        "    field: { tile: marble, offset: 1/3, orientation: vertical }\n    features:\n"
        "      - band: { tile: plank, width: fill, wall: right, center: middle }",
    )
    scene = make_scene(tmp_path, space)
    shower = by_name(scene, "Tile/shower/")
    face = WALL_SETTING + 10.0  # flush with the thickest tile, the 10 mm plank
    usable = 30 * IN - face  # the bottom wall's tile face takes the corner
    marble_w = 11.81 * IN
    strip = usable - 2 * (marble_w + IN / 8)
    planks = [f for s in shower if s.tile == "plank" for f in s.faces]
    ys = [y for f in planks for _, y, _ in f]
    # The right wall runs down at x = 90; its alcove part is y = 30 down to y = 0 + face.
    assert max(ys) - min(ys) == pytest.approx(strip, abs=0.01)
    assert (max(ys) + min(ys)) / 2 == pytest.approx(face + usable / 2, abs=0.01)
    # Both marble columns beside it are whole: 11.81 in wide.
    right_marble = [f for s in shower if s.tile == "marble" and s.wall == "right" for f in s.faces]
    widths = {round(max(p[1] for p in f) - min(p[1] for p in f), 2) for f in right_marble}
    assert widths == {round(marble_w, 2)}


def test_side_borders_stay_at_the_ends_of_a_run_not_at_its_corners(tmp_path):
    space = SPACE.replace(
        "      - band: { tile: mosaic, at: { offset: 48 in, from: subfloor } }",
        "      - border: { tile: plank, sides: [left, right] }",
    )
    scene = make_scene(tmp_path, space)
    planks = [s for s in by_name(scene, "Tile/shower/") if s.tile == "plank"]
    assert {s.wall for s in planks} == {"right", "bottom"}
    # The inside corner between the two walls is at (90, 0); no plank comes near it.
    corner = (90 * IN, 0.0)
    for surface in planks:
        for face in surface.faces:
            nearest = min(((x - corner[0]) ** 2 + (y - corner[1]) ** 2) ** 0.5 for x, y, _ in face)
            assert nearest > 20 * IN


L_BACKSPLASH = """
  - id: splash
    phase: tile
    region:
      walls:
        - { wall: top, end: cabinet.right-edge }
        - { wall: top, start: cabinet.right-edge, end: { offset: 7.87, from: cabinet.right-edge },
            bottom: subfloor }
      bottom: cabinet.top
      top: ceiling
    field: { tile: marble, orientation: vertical }
    features:
      - border: { tile: plank, sides: [top, right] }
  - id: base
    phase: tile
    region:
      walls:
        - { wall: top }
      bottom: subfloor
      top: { offset: 8, from: subfloor }
      except: [cabinet]
    field: { tile: plank, pattern: grid }
"""

CABINET = """    size: {width: 60, depth: 30, height: 15}
  - id: cabinet
    type: vanity-cabinet
    phase: existing
    back_to: top
    plan:
      - {offset: 0, from: top, to: near-edge}
      - {offset: 0, from: left, to: near-edge}
    size: {width: 54, depth: 21, height: 34}
finishes:"""


def test_border_runs_up_a_floor_to_ceiling_leg_and_across_the_top(tmp_path):
    space = SPACE.replace("    size: {width: 60, depth: 30, height: 15}\nfinishes:", CABINET)
    scene = make_scene(tmp_path, space + L_BACKSPLASH)
    planks = [f for s in by_name(scene, "Tile/splash/") if s.tile == "plank" for f in s.faces]
    xs = [x for f in planks for x, _, _ in f]
    zs = [z for f in planks for _, _, z in f]
    # The leg: from the cabinet's end (54 in) for one plank width, from the floor up.
    leg = [f for f in planks if min(x for x, _, _ in f) >= 54 * IN - 0.5]
    assert min(z for f in leg for _, _, z in f) == pytest.approx(0.0, abs=0.5)
    assert max(xs) == pytest.approx((54 + 7.87) * IN, abs=0.5)
    # The top border is up against the ceiling, all the way across.
    top = [f for f in planks if min(z for _, _, z in f) > (96 - 8) * IN]
    assert min(x for f in top for x, _, _ in f) == pytest.approx(BOARD, abs=0.5)
    assert max(zs) == pytest.approx(96 * IN, abs=0.5)
    # No border where the backsplash steps down beside the cabinet (left side of the leg).
    marble = [f for s in by_name(scene, "Tile/splash/") if s.tile == "marble" for f in s.faces]
    assert max(x for f in marble for x, _, _ in f) <= 54 * IN + 0.5


def test_earlier_finishes_take_precedence_on_a_wall(tmp_path):
    space = SPACE.replace("    size: {width: 60, depth: 30, height: 15}\nfinishes:", CABINET)
    scene = make_scene(tmp_path, space + L_BACKSPLASH)
    base = [f for s in by_name(scene, "Tile/base/") for f in s.faces]
    xs = [x for f in base for x, _, _ in f]
    # The base starts after the leg and a grout joint, not at the cabinet.
    assert min(xs) == pytest.approx((54 + 7.87 + 1 / 8) * IN, abs=0.5)


def test_floor_tile_runs_into_a_cabinet_toe_kick(tmp_path):
    space = SPACE.replace("except: [tub]", "except: [tub, cabinet]").replace(
        """    size: {width: 60, depth: 30, height: 15}
finishes:""",
        """    size: {width: 60, depth: 30, height: 15}
  - id: cabinet
    type: vanity-cabinet
    phase: existing
    back_to: top
    plan:
      - {offset: 0, from: top, to: near-edge}
      - {offset: 0, from: left, to: near-edge}
    size: {width: 30, depth: 21, height: 34}
finishes:""",
    )
    scene = make_scene(tmp_path, space)
    tiled = unary_union(
        [Polygon([(x, y) for x, y, _ in f]) for s in by_name(scene, "Tile/floor/") for f in s.faces]
    ).buffer(1)
    # The cabinet's front is 21 in out from the top wall (y = 60 in); its toe kick is set
    # back, and tile runs up to it.
    assert tiled.contains(Point(15 * IN, 39.5 * IN))
    assert not tiled.contains(Point(15 * IN, 50 * IN))  # under the cabinet


def test_wall_tile_stops_at_a_recessed_cabinet_box_not_its_door(tmp_path):
    space = SPACE.replace(
        """    size: {width: 60, depth: 30, height: 15}
finishes:""",
        """    size: {width: 60, depth: 30, height: 15}
  - id: cabinet
    type: recessed-medicine-cabinet
    phase: existing
    wall: top
    along: {offset: 30, from: left-corner, to: center}
    up: {offset: 40, from: subfloor, to: bottom}
finishes:
  - id: splash
    phase: tile
    region:
      walls:
        - { wall: top }
      bottom: { offset: 30, from: subfloor }
      top: ceiling
    field: { tile: marble, pattern: grid }""",
    )
    scene = make_scene(tmp_path, space)
    # Unfold the top wall: x along it, z up.
    tiled = unary_union(
        [
            Polygon([(x, z) for x, _, z in f])
            for s in by_name(scene, "Tile/splash/")
            for f in s.faces
        ]
    ).buffer(1)
    # The 16 x 26 in door covers the edge; the box in the wall is about 14 1/4 x 24 1/4 in.
    assert not tiled.contains(Point(30 * IN, 53 * IN))  # the recess
    assert tiled.contains(Point((30 + 7.6) * IN, 53 * IN))  # behind the door's edge
    assert tiled.contains(Point(30 * IN, 40.6 * IN))
