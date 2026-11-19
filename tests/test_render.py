import textwrap
from pathlib import Path

from home_renovations import render
from home_renovations.construction.geometry import build_scenes
from home_renovations.library import load_catalog
from home_renovations.spec.loader import load_renovation

SPACE = """
space: room
ceiling: {offset: 96, from: subfloor, to: joists}
walls:
  - {id: top, length: 90}
  - {id: right, length: 83.75}
  - {id: bottom, length: 60.5}
  - {id: alcove-end, length: 32, turn: left}
  - {id: step, length: 29.5}
  - {id: left, length: 51.75}
elements:
  - id: tub
    type: alcove-tub
    phase: existing
    back_to: bottom
    plan:
      - {offset: 0, from: bottom, to: near-edge}
      - {offset: 0, from: alcove-end, to: near-edge}
"""


def scene(tmp_path):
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
    (result,) = build_scenes(renovation, load_catalog())
    return result


def inside(point, outline):
    x, y = point
    hits = 0
    for (x1, y1), (x2, y2) in zip(outline, outline[1:] + outline[:1], strict=True):
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
            hits += 1
    return hits % 2 == 1


def test_plan_job(tmp_path):
    s = scene(tmp_path)
    job = render.plan_job(s, Path("model.ifc"), Path("out"))
    (run,) = job["runs"]
    views = {v["name"]: v for v in run["views"]}
    assert set(views) == {"cutaway", "plan", "interior"}
    assert run["materials"]["IfcSanitaryTerminal/tub"] == "look/porcelain"
    assert run["materials"]["IfcWall/top"] == "look/wall"
    assert run["looks"]["look/porcelain"]["roughness"] < 0.2
    assert views["cutaway"]["hide"] == ["IfcCovering/ceiling"]

    eye = [v / render.M for v in views["interior"]["location"][:2]]
    assert inside(eye, s.outline)
    # The camera stands in a corner away from the tub.
    tub = next(b for b in s.boxes if b.id == "tub")
    assert abs(eye[0] - tub.center[0]) + abs(eye[1] - tub.center[1]) > 1500

    # The plan view fits the whole room: 90 x 83.75 in, in a 16:10 picture.
    scale = views["plan"]["ortho_scale"] / render.M
    assert scale >= 83.75 * 25.4 * 1.6


def test_open_in_blender_launches_detached(monkeypatch):
    calls = []

    class FakeProcess:
        pid = 4242

    def fake_popen(cmd, **kwargs):
        calls.append((cmd, kwargs))
        return FakeProcess()

    monkeypatch.setattr(render.shutil, "which", lambda name: "/usr/bin/blender")
    assert render.open_in_blender(Path("/x/model.ifc"), popen=fake_popen) == 4242
    cmd, kwargs = calls[0]
    assert cmd[0] == "/usr/bin/blender" and "--background" not in cmd
    assert cmd[-1] == "/x/model.ifc" and cmd[2].endswith("open.py")
    assert kwargs["start_new_session"] is True


def test_stand_in_light_is_not_reflected_and_cabinet_is_a_mirror(tmp_path):
    job = render.plan_job(scene(tmp_path), Path("model.ifc"), Path("out"))
    (run,) = job["runs"]
    assert all(light["reflected"] is False for light in run["lights"])
    cabinet = load_catalog()["recessed-medicine-cabinet"]
    assert next(p for p in cabinet.shape if p.surface == "mirror").look == "mirror"
