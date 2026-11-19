import textwrap

import ifcopenshell
import ifcopenshell.geom
import ifcopenshell.util.element
import ifcopenshell.util.placement
import pytest

from home_renovations.construction.geometry import build_scenes
from home_renovations.ifc.writer import PSET, write_ifc
from home_renovations.library import load_catalog
from home_renovations.spec.loader import load_renovation

IN = 25.4

SPACE = """
space: room
ceiling: {offset: 96, from: subfloor, to: joists}
walls:
  - {id: top, length: 90}
  - {id: right, length: 60}
  - {id: bottom, length: 90}
  - {id: left, length: 60}
openings:
  - id: door-opening
    wall: left
    kind: door
    phase: existing
    width: 30
    height: 80
    along: {offset: 10, from: left-corner, to: left-edge}
    up: {offset: 0, from: subfloor, to: bottom}
elements:
  - id: door
    type: door
    phase: existing
    fills: door-opening
  - id: tub
    type: alcove-tub
    phase: existing
    back_to: bottom
    plan:
      - {offset: 0, from: bottom, to: near-edge}
      - {offset: 0, from: right, to: near-edge}
"""


@pytest.fixture
def model(tmp_path):
    (tmp_path / "spaces").mkdir()
    (tmp_path / "renovation.yaml").write_text(
        textwrap.dedent("""
        renovation: test
        default_unit: in
        phases: [existing]
        spaces: [room]
    """)
    )
    (tmp_path / "spaces" / "room.yaml").write_text(SPACE)
    renovation, _ = load_renovation(tmp_path)
    path = write_ifc(build_scenes(renovation, load_catalog()), "Test", tmp_path / "model.ifc")
    return ifcopenshell.open(str(path))


def by_name(model, name):
    return next(p for p in model.by_type("IfcProduct") if p.Name == name)


def test_products_and_relationships(model):
    assert len(model.by_type("IfcWall")) == 4
    assert len(model.by_type("IfcSlab")) == 1
    assert len(model.by_type("IfcCovering")) == 1
    opening = by_name(model, "door-opening")
    assert opening.VoidsElements[0].RelatingBuildingElement.Name == "left"
    assert by_name(model, "door").FillsVoids[0].RelatingOpeningElement == opening
    tub = by_name(model, "tub")
    assert tub.is_a("IfcSanitaryTerminal") and tub.PredefinedType == "BATH"
    assert ifcopenshell.util.element.get_pset(tub, PSET)["Phase"] == "existing"


def test_geometry_is_valid_and_in_place(model):
    settings = ifcopenshell.geom.settings()
    for product in model.by_type("IfcProduct"):
        if product.Representation:
            ifcopenshell.geom.create_shape(settings, product)  # raises if invalid
    tub = by_name(model, "tub")
    matrix = ifcopenshell.util.placement.get_local_placement(tub.ObjectPlacement)
    # Room is 90 x 60; the tub sits in the bottom-right corner, back to the bottom wall.
    assert matrix[0][3] == pytest.approx((90 - 30) * IN)
    assert matrix[1][3] == pytest.approx(15 * IN)


def test_shaped_items_are_drawn_from_their_parts(tmp_path):
    (tmp_path / "spaces").mkdir()
    (tmp_path / "renovation.yaml").write_text(
        textwrap.dedent("""
        renovation: test
        default_unit: in
        phases: [existing]
        spaces: [room]
    """)
    )
    space = (
        SPACE
        + """
  - id: toilet
    type: toilet
    phase: existing
    back_to: top
    plan:
      - {offset: 1, from: top, to: near-edge}
      - {offset: 18, from: left, to: center}
"""
    )
    (tmp_path / "spaces" / "room.yaml").write_text(space)
    renovation, _ = load_renovation(tmp_path)
    path = write_ifc(build_scenes(renovation, load_catalog()), "Test", tmp_path / "m.ifc")
    model = ifcopenshell.open(str(path))
    toilet = by_name(model, "toilet")
    (body,) = toilet.Representation.Representations
    assert len(body.Items) == len(load_catalog()["toilet"].shape)
    # Curved and hollow parts are meshes; straight ones are extruded outlines.
    assert {i.is_a() for i in body.Items} == {"IfcPolygonalFaceSet", "IfcExtrudedAreaSolid"}
    settings = ifcopenshell.geom.settings()
    settings.set("use-world-coords", True)
    shape = ifcopenshell.geom.create_shape(settings, toilet)
    verts = [v * 1000 for v in shape.geometry.verts]  # metres to millimetres
    ys = verts[1::3]
    zs = verts[2::3]
    # The tank is at the back, against the top wall (y = 60 in), and reaches 30 in high.
    top_y = 60 * IN
    tank_ys = [y for y, z in zip(ys, zs, strict=True) if z > 20 * IN]
    assert max(tank_ys) == pytest.approx(top_y - 1 * IN, abs=1)
    assert min(tank_ys) > top_y - 1 * IN - 0.31 * 28 * IN
    assert max(zs) == pytest.approx(30 * IN, abs=1)
