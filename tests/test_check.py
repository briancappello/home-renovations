import json
import textwrap
from pathlib import Path

from home_renovations.cli import main
from home_renovations.construction.checks import check_renovation
from home_renovations.findings import Severity
from home_renovations.library import load_catalog
from home_renovations.spec.loader import load_renovation

RENOVATION = """
renovation: test-room
title: Test room
default_unit: in
phases: [existing, rough-in, trim-out]
spaces: [room]
"""

WALLS = """
walls:
  - id: north
    length: 96
    framing: {stud: 2x4, spacing: 16 in}
  - id: east
    length: 60
  - id: south
    length: 96
  - id: west
    length: 60
openings:
  - id: recess
    wall: north
    kind: recess
    phase: rough-in
    width: 14
    height: 24
    depth: 3.5
    along: {offset: 48, from: left-corner, to: center}
    up: {offset: 48, from: subfloor, to: bottom}
"""


def make_room(tmp_path: Path, body: str, walls: str = WALLS, renovation: str = RENOVATION):
    (tmp_path / "spaces").mkdir()
    (tmp_path / "renovation.yaml").write_text(textwrap.dedent(renovation))
    space = "space: room\nceiling: {offset: 96, from: subfloor, to: joists}\n"
    space += textwrap.dedent(walls) + textwrap.dedent(body)
    (tmp_path / "spaces" / "room.yaml").write_text(space)
    return tmp_path


def run(path: Path):
    renovation, findings = load_renovation(path)
    assert renovation is not None
    return findings + check_renovation(renovation, load_catalog())


def ids(findings, severity=None):
    return {f.id for f in findings if severity is None or f.severity == severity}


def test_complete_room_has_no_errors(tmp_path):
    room = make_room(
        tmp_path,
        """
    elements:
      - id: outlet-box
        type: electrical-box
        phase: rough-in
        wall: north
        along: {offset: 20, from: left-corner, to: center}
        up: {offset: 42, from: subfloor, to: center}
        size: {width: 2, depth: 3.5, height: 3}
    """,
    )
    findings = run(room)
    assert findings == []


def test_tbd_values_are_needed_not_errors(tmp_path):
    room = make_room(
        tmp_path,
        """
    elements:
      - id: toilet
        type: toilet
        phase: trim-out
        plan: TBD
        back_to: TBD
        size: {width: TBD, depth: 28, height: 30}
    """,
        walls=WALLS.replace("length: 60\n  - id: south", "length: TBD\n  - id: south"),
    )
    findings = run(room)
    assert ids(findings, Severity.ERROR) == set()
    needed = [f.summary for f in findings if f.severity == Severity.NEEDED]
    assert any("length of wall 'east'" in s for s in needed)
    assert any("width of 'toilet'" in s for s in needed)
    assert any("where 'toilet' is in the room" in s for s in needed)


def test_unknown_key_is_reported(tmp_path):
    room = make_room(
        tmp_path,
        """
    elements:
      - id: box
        type: electrical-box
        phase: rough-in
        wall: north
        along: {offset: 20, from: left-corner, to: center}
        up: {offset: 42, from: subfloor, to: center}
        colour: red
    """,
    )
    assert "unknown-key" in ids(run(room), Severity.ERROR)


def test_walls_that_do_not_close_need_a_decision(tmp_path):
    room = make_room(
        tmp_path, "", walls=WALLS.replace("length: 60\n  - id: south", "length: 61\n  - id: south")
    )
    findings = run(room)
    gap = next(f for f in findings if f.id == "walls-do-not-close")
    assert gap.severity == Severity.DECISION
    assert "1 in" in gap.summary


def test_wrong_turns_are_an_error(tmp_path):
    room = make_room(
        tmp_path,
        "",
        walls=WALLS.replace(
            "length: 60\n  - id: south", "length: 60\n    turn: left\n  - id: south"
        ),
    )
    assert "walls-do-not-close" in ids(run(room), Severity.ERROR)


def test_recess_wider_than_stud_bay_needs_a_decision(tmp_path):
    room = make_room(tmp_path, "", walls=WALLS.replace("width: 14", "width: 16"))
    findings = run(room)
    bay = next(f for f in findings if f.id == "recess-exceeds-stud-bay")
    assert bay.severity == Severity.DECISION
    assert "14.5 in" in bay.summary
    assert bay.options


def test_recess_overlapping_a_measured_stud(tmp_path):
    walls = WALLS.replace(
        "framing: {stud: 2x4, spacing: 16 in}",
        "framing:\n      stud: 2x4\n      studs:\n"
        "        - {offset: 40, from: left-corner, to: center}\n"
        "        - {offset: 56, from: left-corner, to: center}",
    )
    assert "recess-hits-stud" not in ids(run(make_room(tmp_path, "", walls=walls)))

    walls_hit = walls.replace("offset: 40,", "offset: 44,")
    other = tmp_path / "hit"
    other.mkdir()
    findings = run(make_room(other, "", walls=walls_hit))
    hit = next(f for f in findings if f.id == "recess-hits-stud")
    assert "stud 1" in hit.summary


def test_recess_deeper_than_wall(tmp_path):
    room = make_room(tmp_path, "", walls=WALLS.replace("depth: 3.5", "depth: 4"))
    assert "recess-too-deep" in ids(run(room), Severity.DECISION)


def test_bad_references_are_errors(tmp_path):
    room = make_room(
        tmp_path,
        """
    elements:
      - id: box
        type: electrical-box
        phase: framing
        wall: up-there
        along: {offset: 20, from: middle, to: center}
        up: {offset: 42, from: recess.top, to: center}
      - id: thing
        type: hot-tub
        phase: trim-out
    """,
    )
    errors = ids(run(room), Severity.ERROR)
    assert {"unknown-phase", "unknown-wall", "bad-datum", "unknown-type"} <= errors


def test_finished_floor_needs_floor_layers(tmp_path):
    room = make_room(
        tmp_path,
        """
    elements:
      - id: toilet
        type: toilet
        phase: trim-out
        back_to: north
        plan:
          - {offset: 0, from: north, to: near-edge}
          - {offset: 15, from: west, to: center}
    """,
    )
    findings = run(room)
    assert "floor-layers-needed" in ids(findings, Severity.NEEDED)
    assert "typical-size-used" in ids(findings, Severity.ASSUMPTION)
    assert ids(findings, Severity.ERROR) == set()


def test_element_past_the_corner(tmp_path):
    room = make_room(
        tmp_path,
        """
    elements:
      - id: light
        type: vanity-light
        phase: trim-out
        wall: north
        along: {offset: 5, from: right-corner, to: center}
        up: {offset: 80, from: subfloor, to: center}
    """,
    )
    assert "past-corner" in ids(run(room), Severity.ERROR)


def test_bare_number_needs_a_unit(tmp_path):
    room = make_room(tmp_path, "", renovation=RENOVATION.replace("default_unit: in\n", ""))
    assert "bad-length" in ids(run(room), Severity.ERROR)


def test_cli_check_json(tmp_path, capsys):
    room = make_room(tmp_path, "", walls=WALLS.replace("width: 14", "width: 16"))
    assert main(["check", str(room), "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data[0]["id"] == "recess-exceeds-stud-bay"
    assert data[0]["options"]


def test_cli_check_fails_on_errors(tmp_path, capsys):
    assert main(["check", str(tmp_path)]) == 1
    assert "no renovation.yaml" in capsys.readouterr().out


def test_opening_on_tbd_wall_is_needed(tmp_path):
    room = make_room(
        tmp_path, "", walls=WALLS.replace("    wall: north\n    kind", "    wall: TBD\n    kind")
    )
    findings = run(room)
    assert ids(findings, Severity.ERROR) == set()
    assert any("which wall opening 'recess'" in f.summary for f in findings)


def test_opening_on_unknown_wall_is_an_error(tmp_path):
    room = make_room(
        tmp_path, "", walls=WALLS.replace("    wall: north\n    kind", "    wall: attic\n    kind")
    )
    assert "unknown-wall" in ids(run(room), Severity.ERROR)


def test_standard_parts_do_not_ask_about_size(tmp_path):
    room = make_room(
        tmp_path,
        """
    elements:
      - id: box
        type: electrical-box
        phase: rough-in
        wall: north
        along: {offset: 20, from: left-corner, to: center}
        up: {offset: 42, from: subfloor, to: center}
    """,
    )
    assert run(room) == []


def test_wall_is_taken_from_the_reference_item(tmp_path):
    room = make_room(
        tmp_path,
        """
    elements:
      - id: box
        type: electrical-box
        phase: rough-in
        wall: north
        along: {offset: 20, from: left-corner, to: center}
        up: {offset: 42, from: subfloor, to: center}
      - id: switch
        type: switch
        phase: trim-out
        along: {offset: 0, from: box.center, to: center}
        up: {offset: 0, from: box.center, to: center}
      - id: cabinet
        type: vanity-cabinet
        phase: trim-out
        back_to: east
        plan:
          - {offset: 0, from: east, to: near-edge}
          - {offset: 10, from: north, to: near-edge}
        size: {width: 30, depth: 21, height: 34}
      - id: light-box
        type: electrical-box
        phase: rough-in
        along: {offset: 0, from: cabinet.center, to: center}
        up: {offset: 80, from: subfloor, to: center}
    """,
    )
    assert ids(run(room), Severity.ERROR) == set()


def test_missing_wall_without_reference_is_an_error(tmp_path):
    room = make_room(
        tmp_path,
        """
    elements:
      - id: box
        type: electrical-box
        phase: rough-in
        along: {offset: 20, from: left-corner, to: center}
        up: {offset: 42, from: subfloor, to: center}
    """,
    )
    assert "missing-value" in ids(run(room), Severity.ERROR)


def test_filling_element_takes_the_opening_wall(tmp_path):
    room = make_room(
        tmp_path,
        """
    elements:
      - id: cabinet
        type: recessed-medicine-cabinet
        phase: trim-out
        fills: recess
    """,
    )
    assert ids(run(room), Severity.ERROR) == set()


def test_unknown_stud_size_is_needed_and_bay_still_checked(tmp_path):
    walls = WALLS.replace("stud: 2x4", "stud: TBD").replace("width: 14", "width: 16")
    findings = run(make_room(tmp_path, "", walls=walls))
    assert ids(findings, Severity.ERROR) == set()
    assert any("stud size on wall 'north'" in f.summary for f in findings)
    assert "recess-exceeds-stud-bay" in ids(findings, Severity.DECISION)


def test_rough_values_are_reported_as_assumptions(tmp_path):
    room = make_room(tmp_path, "", walls=WALLS.replace("width: 14", "width: ~14 in"))
    findings = run(room)
    rough = next(f for f in findings if f.id == "rough-value")
    assert rough.severity == Severity.ASSUMPTION
    assert "width of opening 'recess'" in rough.summary and "14 in" in rough.summary
    assert ids(findings, Severity.ERROR) == set()


def test_between_positions_are_checked(tmp_path):
    room = make_room(
        tmp_path,
        """
    elements:
      - id: box
        type: electrical-box
        phase: rough-in
        wall: north
        along: {between: [left-corner, recess.left-edge], at: TBD}
        up: {between: [subfloor, nowhere.top], at: 0.5}
      - id: box2
        type: electrical-box
        phase: rough-in
        wall: north
        along: {between: [left-corner, right-corner], at: 2}
        up: {offset: 42, from: subfloor, to: center}
    """,
    )
    findings = run(room)
    assert any("how far between" in f.summary for f in findings if f.severity == Severity.NEEDED)
    errors = [f for f in findings if f.severity == Severity.ERROR]
    assert any("'nowhere.top' is not a starting point" in f.summary for f in errors)
    assert any("from 0 to 1" in f.summary for f in errors)


def test_broken_yaml_is_a_finding_not_a_crash(tmp_path):
    room = make_room(tmp_path, "")
    (room / "spaces" / "room.yaml").write_text("space: room\nwalls:\n  - {id: a, length: 9\n")
    (room / "studies.yaml").write_text("studies: [unclosed\n")
    _, findings = load_renovation(room)
    messages = [f.summary for f in findings if f.id == "bad-yaml"]
    assert any(
        m.startswith("spaces/room.yaml has a formatting mistake near line") for m in messages
    )
    assert any(m.startswith("studies.yaml has a formatting mistake") for m in messages)
