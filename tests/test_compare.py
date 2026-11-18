import textwrap

import pytest
from PIL import Image

from home_renovations import compare

SPACE = """
space: room
ceiling: {offset: 96, from: subfloor, to: joists}
walls:
  - {id: top, length: 90}
  - {id: right, length: 60}
  - {id: bottom, length: 90}
  - {id: left, length: 60}
elements:
  - id: cabinet
    type: vanity-cabinet
    phase: trim-out
    back_to: top
    plan:
      - {offset: 0, from: top, to: near-edge}
      - {offset: 0, from: left, to: near-edge}
    size: {width: 54, depth: 21, height: 34}
  - id: light
    type: vanity-light
    phase: trim-out
    along: {offset: 0, from: cabinet.center, to: center}
    up: TBD
  - id: mirror
    type: recessed-medicine-cabinet
    phase: trim-out
    along: {offset: 0, from: cabinet.center, to: center}
    up: {between: [cabinet.top, light.bottom], at: TBD}
    size: {width: 16, depth: 3.5, height: 26}
"""

STUDIES = """
studies:
  light-height:
    question: How far below the ceiling?
    options:
      high: { light.up: { offset: 10, from: ceiling, to: top } }
      low:  { light.up: { offset: 40, from: ceiling, to: top } }
  mirror-height:
    question: Where should the mirror sit?
    options:
      low:      { mirror.up.at: 0.25 }
      centered: { mirror.up.at: 0.5 }
      high:     { mirror.up.at: 0.75 }
    frame: [cabinet, light, mirror]
"""


@pytest.fixture
def room(tmp_path):
    (tmp_path / "spaces").mkdir()
    (tmp_path / "renovation.yaml").write_text(
        textwrap.dedent("""
        renovation: test
        default_unit: in
        phases: [trim-out]
        spaces: [room]
    """)
    )
    (tmp_path / "spaces" / "room.yaml").write_text(SPACE)
    (tmp_path / "studies.yaml").write_text(textwrap.dedent(STUDIES))
    return tmp_path


def test_every_combination_through_one_camera(room):
    plan = compare.plan_compare(room, ["light-height", "mirror-height"])
    assert not plan.findings
    assert len(plan.cells) == 6
    assert {tuple(c.selection.values()) for c in plan.cells} == {
        (light, mirror) for light in ("high", "low") for mirror in ("low", "centered", "high")
    }
    views = [run["views"][0] for run in plan.job["runs"]]
    assert len(views) == 6
    assert all(v["location"] == views[0]["location"] for v in views)
    assert all(v["lens"] == views[0]["lens"] for v in views)
    assert all(cell.ifc.is_file() for cell in plan.cells)


def test_combination_that_does_not_fit_is_reported(room):
    # With the light 40 in below the ceiling, its bottom is at 50 in: the 26 in mirror
    # no longer fits above the 34 in cabinet.
    plan = compare.plan_compare(room, ["light-height", "mirror-height"])
    low = [c for c in plan.cells if c.selection["light-height"] == "low"]
    assert all(any("does not fit" in p for p in c.problems) for c in low)
    assert len(plan.job["runs"]) == 6  # the light is still drawn, so the cell renders


def test_unknown_study(room):
    plan = compare.plan_compare(room, ["nope"])
    assert plan.findings and "no study named 'nope'" in plan.findings[0].summary


def test_grid_layout(room):
    plan = compare.plan_compare(room, ["light-height", "mirror-height"])
    width, height = plan.job["runs"][0]["views"][0]["resolution"]
    for cell in plan.cells:
        cell.image.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (width, height), "steelblue").save(cell.image)
    out = compare.compose_grid(plan)
    grid = Image.open(out)
    cell_w, cell_h = compare._cell_size(plan)
    # Rows: the two light options. Columns: the three mirror options.
    assert grid.size == (260 + 3 * cell_w, 110 + 2 * cell_h)
    # The rendered elevation shows in its cell; the missing perspective is a gray block.
    elevation_w = compare._elevation_width(plan)
    assert grid.getpixel((260 + elevation_w // 2, 110 + cell_h // 2)) == (70, 130, 180)
    assert grid.getpixel((260 + elevation_w + 20, 110 + cell_h // 2)) == (238, 238, 238)


def test_elevation_shows_only_the_wall_being_designed(room):
    plan = compare.plan_compare(room, ["light-height", "mirror-height"])
    views = [run["views"][0] for run in plan.job["runs"]]
    assert all("ortho_scale" in v for v in views)
    assert len({v["ortho_scale"] for v in views}) == 1
    shown = set(views[0]["show_only"])
    assert {"IfcWall/top", "IfcFurniture/cabinet", "IfcLightFixture/light"} <= shown
    assert {"IfcWall/bottom", "IfcWall/left", "IfcWall/right"}.isdisjoint(shown)


def test_elevation_includes_items_standing_in_front_and_stops_at_corners(room):
    space = (
        (room / "spaces" / "room.yaml").read_text()
        + """
  - id: sink
    type: vessel-sink
    phase: trim-out
    back_to: top
    plan:
      - {offset: 3, from: top, to: near-edge}
      - {offset: 27, from: left, to: center}
    up: {offset: 0, from: cabinet.top, to: bottom}
  - id: far-thing
    type: toilet
    phase: trim-out
    back_to: bottom
    plan:
      - {offset: 0, from: bottom, to: near-edge}
      - {offset: 60, from: left, to: center}
"""
    )
    (room / "spaces" / "room.yaml").write_text(space)
    plan = compare.plan_compare(room, ["light-height", "mirror-height"])
    view = plan.job["runs"][0]["views"][0]
    shown = set(view["show_only"])
    assert "IfcSanitaryTerminal/sink" in shown
    assert "IfcSanitaryTerminal/far-thing" not in shown
    # The cabinet starts at the left corner (x = 0), so the view must not reach past it.
    width, height = view["resolution"]
    half_width = view["ortho_scale"] / 2 * width / max(width, height)
    assert view["look_at"][0] - half_width >= -0.001


def test_study_can_choose_the_wall(room):
    studies = (
        (room / "studies.yaml")
        .read_text()
        .replace(
            "    frame: [cabinet, light, mirror]",
            "    frame: [cabinet, light, mirror]\n    wall: left",
        )
    )
    (room / "studies.yaml").write_text(studies)
    plan = compare.plan_compare(room, ["mirror-height"])
    view = plan.job["runs"][0]["views"][0]
    assert view["wall"] == "left"
    assert "IfcWall/left" in view["show_only"]


def test_each_combination_has_an_elevation_and_a_perspective(room):
    plan = compare.plan_compare(room, ["light-height", "mirror-height"])
    for run, cell in zip(plan.job["runs"], [c for c in plan.cells if c.scene], strict=True):
        elevation, perspective = run["views"]
        assert "ortho_scale" in elevation and "ortho_scale" not in perspective
        assert perspective["output"] == str(cell.perspective)
        assert perspective["location"][2] == pytest.approx(1.6)  # eye height, in metres
        assert "show_only" not in perspective  # the whole room is in the picture
