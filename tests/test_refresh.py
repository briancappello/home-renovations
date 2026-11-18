import json
import subprocess
import textwrap
from pathlib import Path

import pytest
from PIL import Image
from test_compare import SPACE, STUDIES

from home_renovations import refresh
from home_renovations.cli import main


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


def fake_blender(returncode=0):
    calls = []

    def run(job, job_path):
        calls.append(job)
        if returncode == 0:
            for r in job["runs"]:
                for view in r["views"]:
                    width, height = view.get("resolution", job["resolution"])
                    output = Path(view["output"])
                    output.parent.mkdir(parents=True, exist_ok=True)  # as Blender does
                    Image.new("RGB", (width // 10, height // 10), "gray").save(output)
        return subprocess.CompletedProcess([], returncode, "", "boom" if returncode else "")

    run.calls = calls
    return run


def test_refresh_rebuilds_everything_and_removes_old_output(room):
    old = room / "build" / "renders" / "old-view.png"
    old.parent.mkdir(parents=True)
    old.write_text("stale")
    run = fake_blender()
    result = refresh.refresh(room, run=run)
    assert result.ok, result.message
    build = room / "build"
    assert not old.exists()
    assert (build / "model.ifc").is_file()
    assert {p.name for p in (build / "renders").glob("*.png")} == {
        "cutaway.png",
        "plan.png",
        "interior.png",
    }
    # With no `compare:` groups, each study gets its own comparison.
    assert {p.name for p in (build / "studies").glob("*.png")} == {
        "light-height.png",
        "mirror-height.png",
    }
    assert len(run.calls) == 1  # one Blender session for everything
    stamp = json.loads((build / refresh.STAMP).read_text())
    assert "renders/plan.png" in stamp["outputs"]
    assert not (room / "build.new").exists() and not (room / "build.old").exists()


def test_stamp_notices_changes(room):
    assert refresh.stale(room).summary.startswith("There are no renders yet")
    refresh.refresh(room, run=fake_blender())
    assert refresh.stale(room) is None
    space = room / "spaces" / "room.yaml"
    space.write_text(space.read_text().replace("length: 90", "length: 91"))
    assert refresh.stale(room).summary.startswith("The renders are out of date")


def test_failed_refresh_leaves_the_previous_build_alone(room):
    refresh.refresh(room, run=fake_blender())
    before = sorted(p.relative_to(room) for p in (room / "build").rglob("*"))
    result = refresh.refresh(room, run=fake_blender(returncode=1))
    assert not result.ok and "boom" in result.message
    assert sorted(p.relative_to(room) for p in (room / "build").rglob("*")) == before
    assert not (room / "build.new").exists()


def test_compare_groups_render_studies_together(room):
    studies = room / "studies.yaml"
    studies.write_text("compare:\n  - [light-height, mirror-height]\n" + studies.read_text())
    result = refresh.refresh(room, run=fake_blender())
    assert result.ok
    assert {p.name for p in (room / "build" / "studies").glob("*.png")} == {
        "light-height-mirror-height.png"
    }


def test_check_reports_stale_renders(room, capsys):
    main(["check", str(room), "--json"])
    ids = [f["id"] for f in json.loads(capsys.readouterr().out)]
    assert "renders-stale" in ids


def test_refresh_keeps_the_same_folders_so_open_viewers_see_new_files(room):
    refresh.refresh(room, run=fake_blender())
    folders = [
        room / "build",
        room / "build" / "studies",
        room / "build" / "studies" / "light-height",
    ]
    inodes = [f.stat().st_ino for f in folders]
    stray = room / "build" / "studies" / "light-height" / "leftover.png"
    stray.write_text("old")
    gone = room / "build" / "scratch"
    gone.mkdir()
    (gone / "try.png").write_text("old")
    refresh.refresh(room, run=fake_blender())
    assert [f.stat().st_ino for f in folders] == inodes
    assert not stray.exists() and not gone.exists()
    assert (room / "build" / "studies" / "light-height" / "high.png").is_file()
