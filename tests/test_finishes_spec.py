import textwrap

import pytest
from PIL import Image

from home_renovations.findings import Severity
from home_renovations.spec.loader import load_renovation

IN = 25.4

MATERIALS = """
materials:
  grout:
    kind: grout
    width: 1/8 in
    color: "#bbbbbb"
  marble:
    kind: tile
    size: { length: 23.62 in, width: 11.81 in }
    thickness: 9.5 mm
    finish: polished
    images: [t/marble.jpg]
  mosaic:
    kind: tile
    mosaic: true
    size: { length: 11.81 in, width: 11.81 in }
    thickness: 8 mm
    finish: glass
    images: [t/mosaic.jpg]
"""

SPACE = """
space: room
ceiling: {offset: 96, from: subfloor, to: joists}
walls:
  - {id: top, length: 90}
  - {id: right, length: 60}
  - {id: bottom, length: 90}
  - {id: left, length: 60}
finishes:
  - id: wall-tile
    phase: tile
    region:
      walls:
        - { wall: right, start: { offset: 30, from: right-corner } }
        - { wall: bottom }
      bottom: { offset: 15, from: subfloor }
      top: ceiling
    field: { tile: marble, pattern: offset, offset: 1/3 }
    features:
      - band: { tile: mosaic, width: 2 in, at: { offset: 48 in, from: subfloor } }
      - border: { tile: mosaic, sides: [top, left], width: 2 in }
  - id: floor-tile
    phase: tile
    region: { floor: true, except: [] }
    field: { tile: marble, pattern: grid }
"""


def setup(tmp_path, space=SPACE, materials=MATERIALS):
    (tmp_path / "spaces").mkdir()
    (tmp_path / "t").mkdir()
    for name in ("marble", "mosaic"):
        Image.new("RGB", (8, 8)).save(tmp_path / "t" / f"{name}.jpg")
    (tmp_path / "renovation.yaml").write_text(
        textwrap.dedent("""
        renovation: test
        default_unit: in
        phases: [tile]
        spaces: [room]
    """)
    )
    (tmp_path / "materials.yaml").write_text(textwrap.dedent(materials))
    (tmp_path / "spaces" / "room.yaml").write_text(textwrap.dedent(space))
    return load_renovation(tmp_path)


def test_tiles_and_finishes_load(tmp_path):
    renovation, findings = setup(tmp_path)
    assert not [f for f in findings if f.severity == Severity.ERROR]
    marble = renovation.tiles["marble"]
    assert marble.length == pytest.approx(23.62 * IN)
    assert marble.grout_width == pytest.approx(IN / 8)
    assert renovation.tiles["mosaic"].mosaic

    wall, floor = renovation.spaces[0].finishes
    assert [s.wall for s in wall.region.walls] == ["right", "bottom"]
    assert wall.region.walls[0].start.datum == "right-corner"
    assert wall.region.walls[1].end.datum == "right-corner"
    assert wall.region.top.datum == "ceiling"
    assert wall.field.offset == pytest.approx(1 / 3)
    band, border = wall.features
    assert band.kind == "band" and band.at.offset == pytest.approx(48 * IN)
    assert border.sides == ("top", "left")
    assert floor.region.floor and floor.field.pattern == "grid"


def test_bad_finishes_are_reported(tmp_path):
    space = (
        SPACE.replace("pattern: offset, offset: 1/3", "pattern: herringbone")
        .replace("sides: [top, left]", "sides: [up]")
        .replace("      bottom: { offset: 15, from: subfloor }\n", "")
    )
    materials = MATERIALS.replace("t/mosaic.jpg", "t/missing.jpg")
    _, findings = setup(tmp_path, space, materials)
    errors = " | ".join(f.summary for f in findings if f.severity == Severity.ERROR)
    assert "Pattern must be one of" in errors
    assert "'up' is not a side" in errors
    assert "needs a 'bottom' and a 'top'" in errors
    assert "missing.jpg does not exist" in errors
