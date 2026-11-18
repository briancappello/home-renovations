import textwrap

import pytest

from home_renovations.construction.geometry import build_scenes
from home_renovations.library import load_catalog
from home_renovations.spec.loader import load_renovation

IN = 25.4

RENOVATION = """
renovation: l-room
default_unit: in
phases: [existing, rough-in, trim-out]
spaces: [room]
"""

# An L-shaped room: 90 wide, 83.75 deep, with a 60.5 x 32 alcove at the bottom right.
L_ROOM = """
space: room
ceiling: {offset: 96, from: subfloor, to: joists}
walls:
  - {id: top, length: 90}
  - {id: right, length: 83.75}
  - {id: bottom, length: 60.5}
  - {id: alcove-end, length: 32, turn: left}
  - {id: step, length: TBD}
  - {id: left, length: 51.75}
"""


def scene_for(tmp_path, body=""):
    (tmp_path / "spaces").mkdir()
    (tmp_path / "renovation.yaml").write_text(textwrap.dedent(RENOVATION))
    (tmp_path / "spaces" / "room.yaml").write_text(L_ROOM + textwrap.dedent(body))
    renovation, _ = load_renovation(tmp_path)
    assert renovation is not None
    (scene,) = build_scenes(renovation, load_catalog())
    return scene


def boxes(scene):
    return {b.id: b for b in scene.boxes}


def approx_point(a, b):
    assert a[0] == pytest.approx(b[0], abs=0.01)
    assert a[1] == pytest.approx(b[1], abs=0.01)


def test_l_shaped_room_outline_and_derived_wall(tmp_path):
    scene = scene_for(tmp_path)
    expected = [(0, 83.75), (90, 83.75), (90, 0), (29.5, 0), (29.5, 32), (0, 32)]
    for got, want in zip(scene.outline, expected, strict=True):
        approx_point(got, (want[0] * IN, want[1] * IN))
    derived = next(f for f in scene.findings if f.id == "derived-wall-length")
    assert "'step'" in derived.summary
    assert "29.5 in" in derived.summary
    assert scene.ceiling_z == pytest.approx(96 * IN)


def test_two_unknown_walls_stop_the_build(tmp_path):
    room = L_ROOM.replace("{id: left, length: 51.75}", "{id: left, length: TBD}")
    (tmp_path / "spaces").mkdir()
    (tmp_path / "renovation.yaml").write_text(textwrap.dedent(RENOVATION))
    (tmp_path / "spaces" / "room.yaml").write_text(room)
    renovation, _ = load_renovation(tmp_path)
    (scene,) = build_scenes(renovation, load_catalog())
    assert scene.walls == []
    assert any(f.id == "room-unknown" for f in scene.findings)


def test_plan_item_in_a_corner(tmp_path):
    scene = scene_for(
        tmp_path,
        """
    elements:
      - id: tub
        type: alcove-tub
        phase: existing
        back_to: bottom
        plan:
          - {offset: 0, from: bottom, to: near-edge}
          - {offset: 0, from: alcove-end, to: near-edge}
        size: {width: 60, depth: 30, height: TBD}
    """,
    )
    tub = boxes(scene)["tub"]
    # Back against the bottom wall, left end against the alcove end wall.
    approx_point(tub.center, ((29.5 + 30) * IN, 15 * IN))
    assert tub.width == pytest.approx(60 * IN)
    assert tub.height == pytest.approx(15 * IN)  # typical height stands in for TBD
    assert any(f.id == "typical-size-shown" for f in scene.findings)


def test_relative_positions_follow_the_reference(tmp_path):
    scene = scene_for(
        tmp_path,
        """
    elements:
      - id: cabinet
        type: vanity-cabinet
        phase: trim-out
        back_to: top
        plan:
          - {offset: 0, from: top, to: near-edge}
          - {offset: 0, from: left, to: near-edge}
        size: {width: 54, depth: 21, height: 34}
      - id: light-box
        type: electrical-box
        phase: rough-in
        along: {offset: 0, from: cabinet.center, to: center}
        up: {offset: 80, from: subfloor, to: center}
      - id: top-of-cabinet-thing
        type: vessel-sink
        phase: trim-out
        back_to: top
        plan:
          - {offset: 4, from: top, to: near-edge}
          - {offset: 27, from: left, to: center}
        up: {offset: 0, from: cabinet.top, to: bottom}
    """,
    )
    b = boxes(scene)
    approx_point(b["cabinet"].center, (27 * IN, (83.75 - 10.5) * IN))
    box = b["light-box"]
    assert box.center[0] == pytest.approx(27 * IN)
    assert box.center[1] > 83.75 * IN  # inside the wall cavity, behind the stud face
    assert box.z == pytest.approx((80 - 1.5) * IN)
    assert b["top-of-cabinet-thing"].z == pytest.approx(34 * IN)


def test_unknown_positions_are_left_out_and_listed(tmp_path):
    scene = scene_for(
        tmp_path,
        """
    openings:
      - id: window-opening
        wall: right
        kind: window
        phase: existing
        width: TBD
        height: 36
        along: {offset: 9, from: left-corner, to: left-edge}
        up: {offset: 40, from: subfloor, to: bottom}
    elements:
      - id: window
        type: window
        phase: existing
        fills: window-opening
      - id: toilet
        type: toilet
        phase: trim-out
        back_to: top
        plan: TBD
    """,
    )
    assert {"window-opening", "window", "toilet"}.isdisjoint(boxes(scene))
    notes = {f.subject: f.summary for f in scene.findings if f.id == "not-shown"}
    assert "width or height" in notes["window-opening"]
    assert "window-opening" in notes["window"]
    assert "position in the room" in notes["toilet"]


def test_opening_and_filling_share_a_place(tmp_path):
    scene = scene_for(
        tmp_path,
        """
    openings:
      - id: door-opening
        wall: left
        kind: door
        phase: existing
        width: 26
        height: 80
        along: {offset: 25, from: right-corner, to: right-edge}
        up: {offset: 0, from: subfloor, to: bottom}
    elements:
      - id: door
        type: door
        phase: existing
        fills: door-opening
    """,
    )
    b = boxes(scene)
    opening, door = b["door-opening"], b["door"]
    approx_point(door.center, opening.center)
    assert opening.host == "left"
    # The left wall runs up from (0, 32) to (0, 83.75); its right corner is at the top.
    assert opening.center[1] == pytest.approx((83.75 - 25 - 13) * IN)


def test_dependency_message_names_the_missing_item(tmp_path):
    scene = scene_for(
        tmp_path,
        """
    elements:
      - id: cabinet
        type: vanity-cabinet
        phase: trim-out
        back_to: top
        plan:
          - {offset: 0, from: top, to: near-edge}
          - {offset: 0, from: left, to: near-edge}
        size: {width: 54, depth: TBD, height: 34}
      - id: light-box
        type: electrical-box
        phase: rough-in
        along: {offset: 0, from: cabinet.center, to: center}
        up: {offset: 80, from: subfloor, to: center}
    """,
    )
    notes = {f.subject: f.summary for f in scene.findings if f.id == "not-shown"}
    assert "depth is not known" in notes["cabinet"]
    assert "depends on 'cabinet'" in notes["light-box"]


BETWEEN = """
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
    up: {offset: 10, from: ceiling, to: top}
  - id: mirror
    type: recessed-medicine-cabinet
    phase: trim-out
    along: {between: [left-corner, cabinet.right-edge], at: 0.5}
    up: {between: [cabinet.top, light.bottom], at: AT}
    size: {width: 16, depth: 3.5, height: 26}
"""


def test_between_leaves_equal_gaps(tmp_path):
    mirror = boxes(scene_for(tmp_path, BETWEEN.replace("AT", "0.5")))["mirror"]
    # Light bottom: 96 - 10 - 6 = 80. Space 34..80 = 46, mirror 26, so 10 above and below.
    assert mirror.z == pytest.approx(44 * IN)
    assert mirror.center[0] == pytest.approx(27 * IN)  # centered over the 54 in cabinet


def test_between_closer_to_the_start(tmp_path):
    mirror = boxes(scene_for(tmp_path, BETWEEN.replace("AT", "0.25")))["mirror"]
    assert mirror.z == pytest.approx((34 + 0.25 * 20) * IN)


def test_between_that_does_not_fit(tmp_path):
    body = BETWEEN.replace("AT", "0.5").replace("height: 26}", "height: 50}")
    scene = scene_for(tmp_path, body)
    assert "mirror" not in boxes(scene)
    note = next(f for f in scene.findings if f.subject == "mirror")
    assert "does not fit between 'cabinet.top' and 'light.bottom'" in note.summary


def test_distances_from_the_ceiling_go_down(tmp_path):
    light = boxes(scene_for(tmp_path, BETWEEN.replace("AT", "0.5")))["light"]
    assert light.z + light.height == pytest.approx((96 - 10) * IN)
