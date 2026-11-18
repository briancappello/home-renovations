import subprocess
from pathlib import Path

from home_renovations import doctor


def _completed(stdout: str) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(args=[], returncode=0, stdout=stdout, stderr="")


def _fake_runner(version_output: str, probe_output: str):
    def run(cmd):
        return _completed(version_output if "--version" in cmd else probe_output)

    return run


def _by_id(checks):
    return {c.id: c for c in checks}


def test_parse_blender_version():
    assert doctor.parse_blender_version("Blender 5.3.0\n\tbuild date: ...") == (5, 3, 0)
    assert doctor.parse_blender_version("Blender 5.1") == (5, 1, 0)
    assert doctor.parse_blender_version("nonsense") is None


def test_missing_blender_and_inkscape_report_fixes():
    checks = _by_id(doctor.run_checks(run=_fake_runner("", ""), which=lambda _: None))
    assert not checks["blender-installed"].ok
    assert not checks["inkscape-installed"].ok
    assert checks["blender-installed"].fix


def test_distro_blender_is_flagged(tmp_path: Path):
    exe = tmp_path / "blender"
    exe.touch()
    checks = _by_id(
        doctor.run_checks(
            run=_fake_runner("Blender 5.3.0", "BONSAI_LOADED"),
            which=lambda name: str(exe) if name == "blender" else None,
        )
    )
    assert checks["blender-installed"].ok
    assert not checks["blender-official-build"].ok
    assert "bonsai-enabled" not in checks


def test_official_blender_with_bonsai_passes(tmp_path: Path):
    exe = tmp_path / "blender"
    exe.touch()
    (tmp_path / "5.3" / "python").mkdir(parents=True)
    checks = _by_id(
        doctor.run_checks(
            run=_fake_runner("Blender 5.3.0", "BONSAI_LOADED"),
            which=lambda name: str(exe),
        )
    )
    assert checks["blender-official-build"].ok
    assert checks["bonsai-enabled"].ok
    assert checks["inkscape-installed"].ok


def test_missing_bonsai_is_reported(tmp_path: Path):
    exe = tmp_path / "blender"
    exe.touch()
    (tmp_path / "5.3" / "python").mkdir(parents=True)
    checks = _by_id(
        doctor.run_checks(
            run=_fake_runner("Blender 5.3.0", "BONSAI_MISSING"),
            which=lambda name: str(exe),
        )
    )
    assert not checks["bonsai-enabled"].ok


def test_old_blender_is_rejected(tmp_path: Path):
    exe = tmp_path / "blender"
    exe.touch()
    checks = _by_id(
        doctor.run_checks(run=_fake_runner("Blender 4.2.0", ""), which=lambda name: str(exe))
    )
    assert not checks["blender-version"].ok


def test_enabled_but_unloadable_bonsai_is_reported(tmp_path: Path):
    exe = tmp_path / "blender"
    exe.touch()
    (tmp_path / "5.3" / "python").mkdir(parents=True)
    checks = _by_id(
        doctor.run_checks(
            run=_fake_runner("Blender 5.3.0", "BONSAI_BROKEN"),
            which=lambda name: str(exe),
        )
    )
    assert not checks["bonsai-enabled"].ok
    assert "failed to load" in checks["bonsai-enabled"].summary
