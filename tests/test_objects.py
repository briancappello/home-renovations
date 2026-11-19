import textwrap

import ifcopenshell
import ifcopenshell.util.representation
import pytest

from home_renovations import render
from home_renovations.construction.checks import check_renovation
from home_renovations.construction.geometry import build_scenes
from home_renovations.findings import Severity
from home_renovations.ifc.writer import write_ifc
from home_renovations.library import load_catalog
from home_renovations.spec.loader import load_renovation

IN = 25.4

MATERIALS = """
materials:
  cabinet-paint:
    kind: paint
    color: ~#3f5a6b
    sheen: satin
  quartz:
    kind: slab
    color: "#f2f0eb"
  bronze:
    kind: metal
    color: "#2a1d16"
    highlight: "#b5733f"
    finish: satin
  oak:
    kind: wood
    images: [models/oak.jpg]
    image_size: { width: 80 cm, height: 40 cm }
"""

OBJECTS = """
objects:
  my-toilet:
    type: toilet
    label: Two-piece toilet
    materials: { handle: bronze }
    size: { width: 15 in, depth: ~28 in, height: TBD }
  my-vanity:
    type: vanity-cabinet
    size: { width: 48 in, depth: 21 in, height: 30 in }
    materials: { body: cabinet-paint }
    model: models/vanity.glb
"""

SPACE = """
space: room
ceiling: {offset: 96, from: subfloor, to: joists}
walls:
  - {id: top, length: 90}
  - {id: right, length: 60}
  - {id: bottom, length: 90}
  - {id: left, length: 60}
elements:
  - id: toilet
    object: my-toilet
    phase: trim
    back_to: top
    plan:
      - {offset: 0, from: top, to: near-edge}
      - {offset: 18, from: right, to: center}
  - id: vanity
    object: my-vanity
    phase: trim
    back_to: top
    plan:
      - {offset: 0, from: top, to: near-edge}
      - {offset: 0, from: left, to: near-edge}
"""


def setup(tmp_path, objects=OBJECTS, space=SPACE):
    (tmp_path / "spaces").mkdir(parents=True)
    (tmp_path / "models").mkdir()
    (tmp_path / "models" / "vanity.glb").write_bytes(b"glTF")
    (tmp_path / "models" / "oak.jpg").write_bytes(b"jpg")
    (tmp_path / "renovation.yaml").write_text(
        "renovation: test\ndefault_unit: in\nphases: [trim]\nspaces: [room]\n"
    )
    (tmp_path / "materials.yaml").write_text(textwrap.dedent(MATERIALS))
    (tmp_path / "objects.yaml").write_text(textwrap.dedent(objects))
    (tmp_path / "spaces" / "room.yaml").write_text(textwrap.dedent(space))
    renovation, findings = load_renovation(tmp_path)
    return renovation, findings + check_renovation(renovation, load_catalog())


def errors(findings):
    return " | ".join(f.summary for f in findings if f.severity == Severity.ERROR)


def test_elements_take_type_size_and_materials_from_their_object(tmp_path):
    renovation, findings = setup(tmp_path)
    assert not errors(findings)
    obj = renovation.objects["my-vanity"]
    assert obj.materials == {"body": "cabinet-paint"}
    assert obj.model == tmp_path / "models" / "vanity.glb"
    toilet, vanity = renovation.spaces[0].elements
    assert (toilet.type, vanity.type) == ("toilet", "vanity-cabinet")
    assert vanity.size["width"] == pytest.approx(48 * IN)
    # Rough and unknown sizes are reported where they are written: in objects.yaml.
    rough = [f for f in findings if f.id == "rough-value" and f.subject == "my-toilet"]
    assert rough and rough[0].where == "objects.yaml › my-toilet › size › depth"
    needed = [f for f in findings if f.severity == Severity.NEEDED and f.subject == "my-toilet"]
    assert needed and "height" in needed[0].summary


def test_size_and_type_are_written_in_one_place(tmp_path):
    space = SPACE.replace(
        "    object: my-toilet\n",
        "    object: my-toilet\n    type: toilet\n    size: {width: 14}\n",
    )
    _, findings = setup(tmp_path, space=space)
    ids = {f.id for f in findings if f.severity == Severity.ERROR}
    assert {"type-set-twice", "size-set-twice"} <= ids


def test_bad_objects_are_reported(tmp_path):
    objects = (
        OBJECTS.replace("body: cabinet-paint", "body: walnut, doors: cabinet-paint")
        .replace("models/vanity.glb", "models/vanity.fbx")
        .replace("type: toilet", "type: commode")
    )
    space = SPACE.replace("object: my-vanity", "object: their-vanity")
    _, findings = setup(tmp_path, objects, space)
    text = errors(findings)
    assert "'walnut' is not in materials.yaml" in text
    assert "models/vanity.fbx does not exist" in text
    assert "'commode', which is not in the catalog" in text
    assert "'their-vanity', which is not in objects.yaml" in text
    _, findings = setup(
        tmp_path / "b", OBJECTS.replace("body: cabinet-paint", "lid: cabinet-paint")
    )
    assert "has no part called 'lid'" in errors(findings)


def test_neither_type_nor_object_is_reported(tmp_path):
    _, findings = setup(tmp_path, space=SPACE.replace("    object: my-toilet\n", ""))
    assert "Say what 'toilet' is" in errors(findings)


def built(tmp_path):
    renovation, _ = setup(tmp_path, OBJECTS.replace("height: TBD", "height: 30 in"))
    (scene,) = build_scenes(renovation, load_catalog())
    return scene


def test_model_and_part_materials_reach_the_render_job(tmp_path):
    scene = built(tmp_path)
    job = render.plan_job(scene, tmp_path / "model.ifc", tmp_path / "out")
    (run,) = job["runs"]
    (model,) = run["models"]
    assert model["object"] == "IfcFurniture/vanity"
    assert model["path"] == str(tmp_path / "models" / "vanity.glb")
    assert model["size"] == pytest.approx([48 * IN / 1000, 21 * IN / 1000, 30 * IN / 1000])
    paint = run["looks"]["material/cabinet-paint"]
    assert paint["roughness"] == pytest.approx(0.3)  # satin
    assert paint["color"] == pytest.approx([0.0497, 0.1022, 0.1470], abs=1e-3)
    assert run["looks"]["look/porcelain"]["metallic"] == 0.0
    bronze = run["looks"]["material/bronze"]
    assert bronze["metallic"] == 1.0 and bronze["roughness"] == pytest.approx(0.3)
    assert bronze["specular_tint"][0] > bronze["specular_tint"][2]  # warm highlights
    assert max(bronze["color"]) < 0.05  # very dark


def test_a_photo_repeats_at_the_size_it_shows(tmp_path):
    from home_renovations.construction.appearance import resolve

    renovation, _ = setup(tmp_path)
    oak = resolve("material/oak", renovation.materials)
    assert oak["image"].endswith("oak.jpg")
    assert oak["image_size"] == pytest.approx([800, 400])


def test_each_part_carries_its_appearance_in_the_model(tmp_path):
    scene = built(tmp_path)
    path = write_ifc([scene], "test", tmp_path / "model.ifc")
    model = ifcopenshell.open(str(path))
    names = {}
    for product in model.by_type("IfcFurniture") + model.by_type("IfcSanitaryTerminal"):
        rep = ifcopenshell.util.representation.get_representation(product, "Model", "Body")
        styles = set()
        for item in rep.Items:
            for styled in item.StyledByItem:
                styles.update(s.Name for s in styled.Styles)
        names[product.Name] = styles
    assert "material/cabinet-paint" in names["vanity"]
    # The toilet's handle has its chosen material; its other parts keep built-in looks.
    assert names["toilet"] == {"look/porcelain", "look/white-paint", "material/bronze"}
