import textwrap

import pytest
from PIL import Image

from home_renovations.construction.checks import check_renovation
from home_renovations.findings import Severity
from home_renovations.library import load_catalog
from home_renovations.spec.loader import load_renovation

IN = 25.4

MATERIALS = """
materials:
  wide-grout:
    kind: grout
    width: 3/16 in
    color: "#999999"
  marble:
    kind: tile
    label: Marble look porcelain
    product: https://example.com/marble
    size: { length: 24 in, width: 12 in }
    thickness: 9.5 mm
    finish: polished
    images: [t/a.jpg]
  cabinet-paint:
    kind: paint
    color: ~#3F5A6B
    sheen: satin
  quartz:
    kind: slab
    color: "#f2f0eb"
    thickness: 1 1/4 in
    finish: honed
    photo: t/a.jpg
  brass:
    kind: metal
    finish: brushed
  bronze:
    kind: metal
    color: "#2a1d16"
    highlight: "#b5733f"
    finish: satin
  oak:
    kind: wood
    color: TBD
    species: ~white oak
    images: [t/a.jpg]
    image_size: { width: 80 cm, height: 80 cm }
  mirror-glass:
    kind: glass
  plain:
    kind: generic
    images: [t/a.jpg]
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
  - id: floor
    phase: tile
    region: { floor: true }
    field: { tile: marble, pattern: grid }
"""


def setup(tmp_path, materials=MATERIALS, space=SPACE):
    (tmp_path / "spaces").mkdir(parents=True)
    (tmp_path / "t").mkdir()
    Image.new("RGB", (8, 8)).save(tmp_path / "t" / "a.jpg")
    (tmp_path / "renovation.yaml").write_text(
        "renovation: test\ndefault_unit: in\nphases: [tile]\nspaces: [room]\n"
    )
    (tmp_path / "materials.yaml").write_text(textwrap.dedent(materials))
    (tmp_path / "spaces" / "room.yaml").write_text(textwrap.dedent(space))
    renovation, findings = load_renovation(tmp_path)
    return renovation, findings + check_renovation(renovation, load_catalog())


def errors(findings):
    return " | ".join(f.summary for f in findings if f.severity == Severity.ERROR)


def test_every_kind_loads(tmp_path):
    renovation, findings = setup(tmp_path)
    assert not errors(findings)
    m = renovation.materials
    assert {k: v.kind for k, v in m.items()} == {
        "wide-grout": "grout",
        "marble": "tile",
        "cabinet-paint": "paint",
        "quartz": "slab",
        "brass": "metal",
        "bronze": "metal",
        "oak": "wood",
        "mirror-glass": "glass",
        "plain": "generic",
    }
    assert m["cabinet-paint"].color == "#3f5a6b" and m["cabinet-paint"].finish == "satin"
    assert m["quartz"].thickness == pytest.approx(1.25 * IN)
    assert m["quartz"].photo == tmp_path / "t" / "a.jpg"
    assert m["marble"].product == "https://example.com/marble"
    assert m["bronze"].highlight == "#b5733f" and m["bronze"].finish == "satin"
    assert m["oak"].species == "white oak"
    assert m["oak"].image_size == pytest.approx((800, 800))
    # Only tile-kind materials can be laid out as tile.
    assert set(renovation.tiles) == {"marble"}
    # The inventory's only grout is used for tiles that do not name one.
    assert renovation.tiles["marble"].grout_width == pytest.approx(3 / 16 * IN)
    assert renovation.tiles["marble"].grout_color == "#999999"


def test_rough_and_missing_colors_are_reported(tmp_path):
    _, findings = setup(tmp_path)
    rough = [f for f in findings if f.id == "rough-value" and f.subject == "cabinet-paint"]
    assert rough and "#3f5a6b" in rough[0].summary
    needed = [f for f in findings if f.severity == Severity.NEEDED and f.subject == "oak"]
    assert needed and "color" in needed[0].summary
    species = [f for f in findings if f.where == "materials.yaml › oak › species"]
    assert species and species[0].id == "rough-value" and "white oak" in species[0].summary


def test_bad_settings_are_reported(tmp_path):
    materials = (
        MATERIALS.replace("sheen: satin", "sheen: shiny")
        .replace("kind: generic", "kind: plastic")
        .replace("    finish: brushed", "    finish: brushed\n    size: { length: 1 in }")
        .replace('color: "#f2f0eb"', "color: white")
    )
    _, findings = setup(tmp_path, materials)
    text = errors(findings)
    assert "sheen of 'cabinet-paint' must be one of" in text
    assert "Say what kind of material 'plain' is" in text
    assert "'size' is not a recognised setting here" in text
    assert 'like "#3f5a6b"' in text


def test_finishes_need_tile_kind_materials(tmp_path):
    space = SPACE.replace("tile: marble", "tile: quartz")
    _, findings = setup(tmp_path, space=space)
    not_tile = [f for f in findings if f.id == "not-a-tile"]
    assert not_tile and "'quartz' is slab, not tile" in not_tile[0].summary
    _, findings = setup(tmp_path / "b", space=SPACE.replace("tile: marble", "tile: granite"))
    assert any(f.id == "unknown-material" for f in findings)


def test_tile_must_name_its_grout_when_there_are_several(tmp_path):
    two = MATERIALS.replace(
        "  marble:\n",
        '  dark-grout:\n    kind: grout\n    width: 1/16 in\n    color: "#333333"\n  marble:\n',
    )
    renovation, findings = setup(tmp_path, two)
    assert "Say which one tile 'marble' uses" in errors(findings)
    chosen = two.replace("    finish: polished\n", "    finish: polished\n    grout: dark-grout\n")
    renovation, findings = setup(tmp_path / "b", chosen)
    assert not errors(findings)
    assert renovation.tiles["marble"].grout_color == "#333333"


def test_old_layout_says_how_to_migrate(tmp_path):
    old = """
    grout: { width: 1/8 in, color: "#bdbab3" }
    tiles:
      marble:
        size: { length: 24 in, width: 12 in }
        thickness: 9.5 mm
        images: [t/a.jpg]
    """
    _, findings = setup(
        tmp_path,
        old,
        SPACE.replace(
            "    field: { tile: marble, pattern: grid }\n", "    field: { tile: marble }\n"
        ),
    )
    old_format = [f for f in findings if f.id == "old-materials-format"]
    assert len(old_format) == 1
    assert "'kind: tile'" in old_format[0].summary
    assert "'kind: grout'" in old_format[0].summary
    assert not [f for f in findings if f.id == "unknown-key"]
