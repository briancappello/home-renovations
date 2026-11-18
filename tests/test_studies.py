import textwrap

import pytest

from home_renovations.construction.geometry import build_scenes
from home_renovations.findings import Severity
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
    question: How far below the ceiling should the light be?
    options:
      high: { light.up: { offset: 10, from: ceiling, to: top } }
      low:  { light.up: { offset: 18, from: ceiling, to: top } }
    chosen: high
  mirror-height:
    question: Where should the mirror sit?
    options:
      low:      { mirror.up.at: 0.25 }
      centered: { mirror.up.at: 0.5, mirror.size.width: 20 }
"""


def setup(tmp_path, studies=STUDIES):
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
    (tmp_path / "studies.yaml").write_text(textwrap.dedent(studies))
    return tmp_path


def boxes(path, selection=None):
    renovation, findings = load_renovation(path, selection)
    (scene,) = build_scenes(renovation, load_catalog())
    return {b.id: b for b in scene.boxes}, findings + scene.findings


def test_chosen_option_is_used_and_open_study_is_reported(tmp_path):
    b, findings = boxes(setup(tmp_path))
    assert b["light"].z + b["light"].height == pytest.approx(86 * IN)
    assert "mirror" not in b  # its study is still open
    open_study = next(f for f in findings if f.id == "open-study")
    assert open_study.severity == Severity.DECISION
    assert open_study.subject == "mirror-height"
    assert open_study.options == ("low", "centered")


def test_selection_overrides_and_combines(tmp_path):
    b, findings = boxes(setup(tmp_path), {"light-height": "low", "mirror-height": "centered"})
    light, mirror = b["light"], b["mirror"]
    assert light.z + light.height == pytest.approx(78 * IN)
    # Space between cabinet top (34) and light bottom (72) is 38; mirror 26: gaps of 6.
    assert mirror.z == pytest.approx(40 * IN)
    assert mirror.width == pytest.approx(20 * IN)  # one option sets two values
    assert not [f for f in findings if f.severity == Severity.ERROR]


def test_bad_studies_are_errors(tmp_path):
    studies = """
    studies:
      a:
        question: A?
        options:
          one: { nothing-here.up.at: 0.5 }
        chosen: two
      b:
        options:
          x: { light.up: TBD }
        chosen: x
      c:
        options:
          y: { light.up: TBD }
        chosen: y
    """
    _, findings = load_renovation(setup(tmp_path, studies))
    errors = {f.summary for f in findings if f.severity == Severity.ERROR}
    assert any("'two' is not one of the options" in e for e in errors)
    assert any("both set 'light.up'" in e for e in errors)

    _, findings = load_renovation(tmp_path, {"a": "one"})
    assert any("no item 'nothing-here'" in f.summary for f in findings)
