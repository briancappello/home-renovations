import math

import pytest

from home_renovations.construction.shapes import Extrusion, Mesh, outline, part_solid, volume
from home_renovations.library import Part, load_catalog, parse_catalog

CATALOG = load_catalog()
SIZE = (400.0, 300.0, 200.0)
SHAPED = [c for c in CATALOG.values() if c.shape]


def points(solid):
    if isinstance(solid, Mesh):
        return solid.points
    return [(x, y, z) for x, y in solid.outline for z in (solid.z0, solid.z1)]


def bounds(part, width, depth, height):
    """The part's extent in item coordinates (back at +depth/2)."""
    y = (depth / 2 - part.y[1] * depth, depth / 2 - part.y[0] * depth)
    if part.out:
        y = (-depth / 2 - part.out[1], -depth / 2 - part.out[0])
    return (
        (-width / 2 + part.x[0] * width, -width / 2 + part.x[1] * width),
        y,
        (part.z[0] * height, part.z[1] * height),
    )


@pytest.mark.parametrize("ctype", SHAPED, ids=lambda c: c.id)
def test_every_part_stays_in_its_box_and_meshes_face_outward(ctype):
    for part in ctype.shape:
        solid = part_solid(part, *SIZE)
        box = bounds(part, *SIZE)
        for p in points(solid):
            for value, (lo, hi) in zip(p, box, strict=True):
                assert lo - 0.01 <= value <= hi + 0.01
        if isinstance(solid, Mesh):
            assert volume(solid) > 0


def test_cylinder_runs_along_its_axis():
    part = Part("cylinder", (0.0, 1.0), (0.0, 1.0), (0.4, 0.6), axis="y")
    mesh = part_solid(part, 100.0, 1000.0, 100.0)
    ys = [p[1] for p in mesh.points]
    assert min(ys) == pytest.approx(-500) and max(ys) == pytest.approx(500)
    # Round across: as wide (x) as it is tall (z), 20 mm.
    assert volume(mesh) == pytest.approx(math.pi * 50 * 10 * 1000, rel=0.01)


def test_a_bowl_is_hollow_and_a_ring_is_open():
    solid = Part("loft", (0, 1), (0, 1), (0, 1))
    bowl = Part("loft", (0, 1), (0, 1), (0, 1), wall=10.0)
    full = volume(part_solid(solid, 200.0, 200.0, 100.0))
    shell = volume(part_solid(bowl, 200.0, 200.0, 100.0))
    assert full == pytest.approx(math.pi * 100 * 100 * 100, rel=0.01)
    # Walls 10 mm thick: outside minus a 90 mm radius, 90 mm deep inside.
    assert shell == pytest.approx(full - math.pi * 90 * 90 * 90, rel=0.02)

    ring = part_solid(Part("ring", (0, 1), (0, 1), (0, 1), wall=10.0), 200.0, 200.0, 20.0)
    assert volume(ring) == pytest.approx(math.pi * (100**2 - 90**2) * 20, rel=0.02)


def test_rounded_box_has_rounded_corners():
    part = Part("box", (0, 1), (0, 1), (0, 1), round=20.0)
    solid = part_solid(part, 200.0, 100.0, 50.0)
    assert isinstance(solid, Extrusion) and len(solid.outline) > 4
    # No point sits in the sharp corner.
    assert all(math.dist(p, (100.0, 50.0)) > 5 for p in solid.outline)
    assert len(outline("rect", 0, 10, 0, 10)) == 4


def by_surface(ctype, surface):
    return [p for p in ctype.shape if p.surface == surface]


def test_fallback_shapes_read_as_the_real_thing():
    toilet = CATALOG["toilet"]
    assert by_surface(toilet, "seat")[0].kind == "ring"
    assert any(p.kind == "loft" and p.wall for p in toilet.shape)  # an open bowl
    assert sum(p.kind == "box" and p.round for p in toilet.shape) >= 2  # tank and lid

    vanity = CATALOG["vanity-cabinet"]
    fronts = [p for p in vanity.shape if p.surface == "body" and p.y[0] >= 0.95]
    assert len(fronts) >= 4  # doors and drawer fronts
    assert any(p.z[1] <= 0.12 and p.y[1] < 0.95 for p in vanity.shape)  # toe kick, set back
    assert by_surface(vanity, "handles")

    (bowl, *_) = CATALOG["vessel-sink"].shape
    assert bowl.kind == "loft" and bowl.wall > 0

    faucet = CATALOG["faucet"]
    assert any(p.kind == "cylinder" and p.axis == "y" and p.y[1] > 0.9 for p in faucet.shape)

    light = CATALOG["vanity-light"]
    assert [p.look for p in light.shape if p.surface == "shade"] == ["light"]

    cabinet = CATALOG["recessed-medicine-cabinet"]
    (mirror,) = by_surface(cabinet, "mirror")
    assert mirror.look == "mirror" and mirror.in_front  # the door is in front of the wall
    (box,) = [p for p in cabinet.shape if not p.in_front]
    assert box.x[1] - box.x[0] < 0.95  # the box is narrower than the door, to fit the recess


def catalog_with(part: dict):
    return parse_catalog(
        {
            "types": {
                "thing": {
                    "label": "thing",
                    "ifc": {"class": "IfcFurniture", "predefined": "NOTDEFINED"},
                    "mount": "wall",
                    "shape": [{"x": [0, 1], "z": [0, 1], **part}],
                }
            }
        }
    )


def test_bad_parts_are_rejected():
    y = {"y": [0, 1]}
    with pytest.raises(ValueError, match="has no setting"):
        catalog_with({"kind": "box", "axis": "x", **y})
    with pytest.raises(ValueError, match="rings must go up"):
        catalog_with({"kind": "loft", "rings": [[0, 1], [0.5, 1]], **y})
    with pytest.raises(ValueError, match="not in looks.yaml"):
        catalog_with({"kind": "box", "look": "gold-leaf", **y})
    with pytest.raises(ValueError, match="within 0..1"):
        catalog_with({"kind": "box", "y": [1, 1.2]})
    with pytest.raises(ValueError, match="either y or out"):
        catalog_with({"kind": "box", "out": ["1 in", "2 in"], **y})
    (part,) = catalog_with({"kind": "box", "out": ["1 in", "2 in"]})["thing"].shape
    assert part.out == (25.4, 50.8)


def test_out_is_measured_in_front_of_the_front_face():
    part = Part("box", (0, 1), (0, 1), (0, 1), out=(25.4, 50.8))
    solid = part_solid(part, 100.0, 80.0, 100.0)
    ys = [y for _, y in solid.outline]
    assert min(ys) == pytest.approx(-40 - 50.8) and max(ys) == pytest.approx(-40 - 25.4)
