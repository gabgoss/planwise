"""The suite's temp folders: a delete that removes a git repository, and one root per run."""

import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest
import temp_tree

REPO = Path(__file__).resolve().parent.parent


def _git_repo(path: Path) -> Path:
    path.mkdir()
    for args in (["init", "-q"], ["add", "f"], ["commit", "-q", "-m", "one"]):
        if args[0] == "add":
            (path / "f").write_text("x\n", encoding="utf-8")
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", *args],
                       cwd=path, check=True, capture_output=True)
    return path


@pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")
def test_remove_tree_deletes_a_git_repository(tmp_path):
    repo = _git_repo(tmp_path / "repo")
    read_only = [p for p in repo.rglob("*") if p.is_file() and not p.stat().st_mode & stat.S_IWRITE]
    assert read_only, "git wrote no read-only file, so this case proves nothing"
    if os.name == "nt":
        # The known-bad arm: the form the tests used before leaves the repository and says nothing.
        shutil.rmtree(repo, ignore_errors=True)
        assert repo.exists()
    temp_tree.remove_tree(repo)
    assert not repo.exists()


def test_remove_tree_accepts_a_missing_path(tmp_path):
    temp_tree.remove_tree(tmp_path / "never-made")


@pytest.fixture
def system_temp(tmp_path, monkeypatch):
    """A stand-in system temp folder, so that no case touches the real one or this run's root."""
    folder = tmp_path / "Local" / "Temp"
    folder.mkdir(parents=True)
    monkeypatch.setattr(tempfile, "tempdir", str(folder))
    return folder.resolve()


def test_a_run_gets_its_own_root_and_removes_it(system_temp):
    environ = {"TEMP": "old", "TMP": "old"}
    root = temp_tree.start_run(environ)
    # Beside a crowded temp folder on Windows, so the config walk never lists the crowd.
    assert root.parent == (system_temp.parent if os.name == "nt" else system_temp)
    assert environ["TEMP"] == environ["TMP"] == environ[temp_tree.RUN_ROOT_VAR] == str(root)
    assert Path(tempfile.mkdtemp()).parent == root
    temp_tree.end_run(root)
    assert not root.exists()


def test_a_child_uses_the_inherited_root_and_does_not_own_it(system_temp, tmp_path):
    inherited = tmp_path / "parent-root"
    inherited.mkdir()
    environ = {temp_tree.RUN_ROOT_VAR: str(inherited)}
    assert temp_tree.start_run(environ) is None
    assert tempfile.gettempdir() == str(inherited)
    temp_tree.end_run(None)
    assert inherited.exists()


def test_no_worker_sees_the_config_of_another_worker(system_temp, tmp_path):
    from config_loader import find_config_upward

    root = tmp_path / "run"
    root.mkdir()
    folders = []
    for worker in ("gw0", "gw1"):
        environ = {temp_tree.RUN_ROOT_VAR: str(root), temp_tree.WORKER_VAR: worker}
        assert temp_tree.start_run(environ) is None
        assert environ[temp_tree.RUN_ROOT_VAR] == str(root)  # a child of the worker joins the same run
        folders.append(Path(tempfile.mkdtemp()))
    (folders[0] / "config.yaml").write_text("project:\n  name: other\n", encoding="utf-8")
    assert find_config_upward(folders[1], stop_at=root) is None
    assert find_config_upward(Path(tempfile.mkdtemp(dir=folders[0].parent)), stop_at=root)  # the control: a sibling is read


def test_a_root_that_is_gone_is_replaced(system_temp, tmp_path):
    environ = {temp_tree.RUN_ROOT_VAR: str(tmp_path / "gone")}
    root = temp_tree.start_run(environ)
    assert root is not None and root.is_dir()


def test_only_a_dead_runs_root_is_swept(system_temp):
    base = system_temp.parent if os.name == "nt" else system_temp
    dead, live, other = (base / name for name in
                         (temp_tree.ROOT_PREFIX + "dead", temp_tree.ROOT_PREFIX + "live", "someone-elses"))
    old = time.time() - temp_tree.STALE_AFTER_S - 60
    for folder in (dead, live, other):
        folder.mkdir()
    for folder in (dead, other):
        os.utime(folder, (old, old))
    temp_tree.start_run({})
    assert (dead.exists(), live.exists(), other.exists()) == (False, True, True)


def test_a_real_pytest_run_leaves_nothing_behind(tmp_path):
    """The conftest wiring, end to end: a child pytest with no inherited root cleans up."""
    folder = tmp_path / "Local" / "Temp"
    folder.mkdir(parents=True)
    environ = {k: v for k, v in os.environ.items() if k != temp_tree.RUN_ROOT_VAR}
    environ.update(TEMP=str(folder), TMP=str(folder), TMPDIR=str(folder))
    run = subprocess.run(
        [sys.executable, "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider", "-c", str(REPO / "pytest.ini"),
         f"{Path(__file__).resolve()}::test_remove_tree_accepts_a_missing_path"],
        cwd=REPO, env=environ, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
    assert run.returncode == 0, run.stdout + run.stderr
    assert "1 passed" in run.stdout
    assert [p.name for p in (tmp_path / "Local").rglob("*")] == ["Temp"]
