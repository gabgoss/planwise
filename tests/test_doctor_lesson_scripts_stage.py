"""Pins the doctor lesson scripts stage: its output lines and its exit-status contract.

Each tree is one lesson in tmp_path. Its script folder and its `scripts:` list come
from `lesson_scripts.py --attach`, and the expected lines come from
`check_lesson_scripts` on the same tree, so the stage is compared with the check it
wraps.
"""

import contextlib
import io
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

PLUGIN_ROOT = Path(__file__).resolve().parent.parent / "plugins" / "planwise"
sys.path.insert(0, str(PLUGIN_ROOT / "scripts"))

import doctor_cli
import doctor_lesson_scripts_stage as stage
import init_project as ip
import lesson_scripts
from config_loader import load_config

BANNER = "planwise doctor — lesson scripts"
HANDLER = PLUGIN_ROOT / "handlers" / "doctor-Part-3-TokenSaverAndBookkeepingReadGates.md"


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))
    return path


def _doctor_cfg(root: Path):
    return ip.InitConfig(project_name="Fixture", project_root=root, plugin_root=PLUGIN_ROOT)


def _config(root: Path, *, lessons_dir: str | None = "LessonsLearned") -> Path:
    declared = "" if lessons_dir is None else f"  lessons_dir: {lessons_dir}\n"
    return _write(
        root / "planwise" / "config.yaml",
        f'plugin_version: "{_doctor_cfg(root).plugin_version}"\n'
        f"project:\n  name: fixture\n  planwise_root: planwise\n{declared}",
    )


def _project(root: Path, *, drift: bool = False) -> Path:
    """A project with one lesson that keeps one script. `drift` deletes the script."""
    config = _config(root)
    (root / "planwise" / "Backlog").mkdir()
    lessons = Path(load_config(config_path=config)["_lessons_dir"])
    _write(lessons / "LL-001-probe.md", "---\nid: LL-001\nstatus: open\n---\n\n# Probe\n")
    source = _write(root / "probe.py", "print('probe')\n")
    with contextlib.redirect_stdout(io.StringIO()):
        argv = ["--config", str(config), "--lesson", "LL-001", "--attach", str(source)]
        assert lesson_scripts.main(argv) == 0
    if drift:
        (lessons / "Scripts" / "LL-001" / "probe.py").unlink()
    return root


def _stage_lines(root: Path, capsys) -> list[str]:
    stage.run_lesson_scripts_stage(
        SimpleNamespace(project_root=root, planwise_root="planwise", plugin_root=PLUGIN_ROOT)
    )
    return capsys.readouterr().out.splitlines()


def _doctor(root: Path) -> tuple[int, str]:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        status = doctor_cli._run_doctor(_doctor_cfg(root))
    return status, buf.getvalue()


def test_a_clean_tree_prints_the_clean_summary_line(tmp_path, capsys):
    root = _project(tmp_path)
    assert _stage_lines(root, capsys) == ["Lesson scripts: 1 folders, 1 files, clean."]


def test_a_drifted_tree_prints_its_drift_line_and_the_summary_line(tmp_path, capsys):
    root = _project(tmp_path, drift=True)
    drift, summary = _stage_lines(root, capsys)
    assert drift.startswith("DRIFT missing-file: LL-001 lists Scripts/LL-001/probe.py")
    assert summary == "Lesson scripts: 1 folders, 0 files, 1 drift line(s)."


@pytest.mark.parametrize("drift", [False, True], ids=["clean", "drifted"])
def test_the_printed_lines_equal_what_the_check_returns(tmp_path, capsys, drift):
    root = _project(tmp_path, drift=drift)
    lines, _count = lesson_scripts.check_lesson_scripts(load_config(config_path=root / "planwise" / "config.yaml"))
    assert _stage_lines(root, capsys) == lines


def test_an_unreadable_lesson_and_a_misnamed_folder_are_printed(tmp_path, capsys):
    root = _project(tmp_path)
    lessons = root / "planwise" / "LessonsLearned"
    lesson = lessons / "LL-001-probe.md"
    lesson.write_bytes(b"\xef\xbb\xbf" + lesson.read_bytes())
    _write(lessons / "Scripts" / "LL-2" / "a.py", "print()\n")
    unreadable, misnamed, summary = _stage_lines(root, capsys)
    assert unreadable.startswith("UNREADABLE: LL-001-probe.md: ")
    assert misnamed.startswith("DRIFT bad-folder: Scripts/LL-2: ")
    assert summary.endswith("2 drift line(s).")


def test_run_doctor_returns_the_same_value_and_prints_the_stage_after_estimate_drift(tmp_path):
    bad_status, bad_out = _doctor(_project(tmp_path / "bad", drift=True))
    good_status, good_out = _doctor(_project(tmp_path / "good"))
    assert bad_out.index("planwise doctor — estimate drift") < bad_out.index(BANNER)
    assert "DRIFT missing-file: " in bad_out.split(BANNER)[1]
    assert "clean." in good_out.split(BANNER)[1]
    assert bad_status == good_status == 0


def test_a_raising_stage_prints_one_line_and_keeps_the_return_value(tmp_path, monkeypatch):
    root = _project(tmp_path)
    clean_status, _ = _doctor(root)

    def boom(_cfg):
        raise RuntimeError("boom")

    monkeypatch.setattr(stage, "run_lesson_scripts_stage", boom)
    status, out = _doctor(root)
    assert status == clean_status
    assert out.split(BANNER)[1].strip() == "Lesson scripts: the check failed: boom"


@pytest.mark.parametrize("lessons_dir", [None, "LessonsLearned"], ids=["undeclared", "missing-on-disk"])
def test_a_project_with_no_lessons_folder_prints_one_line(tmp_path, capsys, lessons_dir):
    _config(tmp_path, lessons_dir=lessons_dir)
    assert _stage_lines(tmp_path, capsys) == ["No lessons folder; no lesson script to check."]


def test_a_project_with_no_config_prints_one_line(tmp_path, capsys):
    (line,) = _stage_lines(tmp_path, capsys)
    assert line.endswith("no lesson script to check.")


def test_the_stage_writes_no_file(tmp_path, capsys):
    root = _project(tmp_path, drift=True)

    def snapshot():
        return {p: p.read_bytes() if p.is_file() else None for p in root.rglob("*")}

    before = snapshot()
    _stage_lines(root, capsys)
    assert snapshot() == before


def test_the_handler_holds_the_heading_once_and_names_the_printed_banner(tmp_path):
    _status, out = _doctor(_project(tmp_path))
    assert BANNER in out.splitlines()
    text = HANDLER.read_text(encoding="utf-8")
    assert text.count("### Stage 29: Lesson Scripts") == 1
    section = text.split("### Stage 29: Lesson Scripts")[1].split("\n---")[0]
    assert f"banner: {BANNER}" in section
    for cause in ("a listed file that is missing", "a file the lesson does not list",
                  "an entry outside the lesson's own folder", "a folder with no lesson",
                  "a linked or misnamed folder", "two lesson files with one id",
                  "a lesson that cannot be read",
                  "a folder whose lesson has landed, was superseded or was discarded"):
        assert cause in section
