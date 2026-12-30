"""The CI versions live in one place, and every reader takes them from there.

.python-version, .node-version and tools/requirements-test.txt hold the versions. CI reads them
through setup-python, setup-node and pip, `tools/suite.py --linux` builds its image from them, and a
local suite run names any difference. These tests fail when a reader keeps a copy of its own.
"""

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tools"))

import suite

CI = (REPO / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
DOCKERFILE = (REPO / "tools" / "linux" / "Dockerfile").read_text(encoding="utf-8")


def test_the_pins_parse_to_exact_versions():
    pins = suite.ci_versions()
    assert re.fullmatch(r"3\.\d+\.\d+", pins["python"]), pins["python"]
    assert re.fullmatch(r"\d+\.\d+\.\d+", pins["node"]), pins["node"]
    assert re.fullmatch(r"\d\d\.\d\d", pins["ubuntu"] or ""), pins["ubuntu"]
    assert set(pins["packages"]) == {"pytest", "pytest-xdist", "pyyaml"}
    assert all(re.fullmatch(r"\d+(\.\d+)+", v) for v in pins["packages"].values()), pins["packages"]


def _steps():
    yaml = pytest.importorskip("yaml")
    jobs = yaml.safe_load(CI)["jobs"]
    return [(name, step) for name, job in jobs.items() for step in job["steps"]]


def test_ci_reads_the_pin_files_and_holds_no_version_of_its_own():
    setups = {"actions/setup-python": ("python-version-file", ".python-version"),
              "actions/setup-node": ("node-version-file", ".node-version")}
    seen = set()
    for job, step in _steps():
        action = step.get("uses", "").split("@")[0]
        if action in setups:
            key, value = setups[action]
            assert step.get("with") == {key: value}, f"{job}: {step}"
            seen.add(action)
        # The lint job installs ruff at the version ruff.toml requires, so that pin stays there.
        if "pip install" in step.get("run", "") and "ruff==" not in step["run"]:
            assert step["run"].strip() == "python -m pip install -r tools/requirements-test.txt", f"{job}: {step['run']}"
    assert seen == set(setups)
    assert not re.search(r"python-version:|node-version:|pytest==|pytest-xdist==|pyyaml==", CI)


def test_the_check_names_branch_protection_requires_stay():
    assert "name: Tests (${{ matrix.os }})" in CI
    assert "- os: ubuntu-latest" in CI and "- os: windows-latest" in CI


def test_ci_keeps_the_result_of_every_test_by_name():
    step = CI[CI.index("- name: Upload the suite results"):].split("\n      - ", 1)[0]
    assert "if: always()" in step
    assert "name: suite-results-${{ matrix.os }}" in step and "path: suite-results/" in step


def test_the_dockerfile_takes_every_version_as_a_build_argument():
    for arg in ("UBUNTU", "PYTHON_VERSION", "NODE_VERSION"):
        assert f"ARG {arg}\n" in DOCKERFILE, arg
    assert "requirements-test.txt" in DOCKERFILE
    assert not re.search(r"ARG \w+=|\b3\.1\d\.\d+\b|\b22\.\d+\.\d+\b|==\d", DOCKERFILE)
    assert "useradd -m -u 1001 runner" in DOCKERFILE and "USER runner" in DOCKERFILE


def test_a_pin_file_change_runs_the_whole_suite():
    for name in (".python-version", ".node-version", "tools/requirements-test.txt", "tools/linux/Dockerfile"):
        assert name in suite.HARNESS, name


def test_version_drift_names_each_difference_and_nothing_else():
    pins = {"python": "3.13.17", "node": "22.24.0", "ubuntu": "26.04", "packages": {"pytest": "9.0.2", "pyyaml": "6.0.3"}}
    versions = {"pytest": "9.0.2", "pyyaml": "6.0.1"}
    drift = suite.version_drift(pins, python="3.13.7", node="22.24.0", package_version=versions.__getitem__)
    assert drift == ["python 3.13.7 (CI 3.13.17)", "pyyaml 6.0.1 (CI 6.0.3)"]
    same = suite.version_drift(pins, python="3.13.17", node="22.24.0", package_version={"pytest": "9.0.2", "pyyaml": "6.0.3"}.__getitem__)
    assert same == []


def test_a_short_temp_path_is_given_on_windows_and_nowhere_else(tmp_path):
    env = suite.short_temp_env({"TEMP": str(tmp_path)}, base=tmp_path)
    if os.name == "nt":
        assert "~" in env["TEMP"] and env["TEMP"] == env["TMP"], env
        assert Path(env["TEMP"]).resolve() == (tmp_path / "planwise-suite-temp").resolve()
        # A run's root goes beside the temp folder, so the stand-in must not add a folder level.
        assert Path(env["TEMP"]).resolve().parent == tmp_path.resolve()
    else:
        assert env == {"TEMP": str(tmp_path)}


def test_a_temp_path_that_is_already_short_is_kept():
    env = {"TEMP": r"C:\Users\RUNNER~1\AppData\Local\Temp"}
    assert suite.short_temp_env(env) is env


def test_named_files_are_the_selection(capsys):
    assert suite.main(["--tests", "tests/test_ci_versions.py", "tests/test_compare_results.py", "--list"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out == ["2 test file(s) (named files)", "  tests/test_ci_versions.py", "  tests/test_compare_results.py"]


def test_a_named_file_that_does_not_exist_is_refused(capsys):
    assert suite.main(["--tests", "tests/test_no_such_file.py", "--list"]) == 2
    assert "no such test file: tests/test_no_such_file.py" in capsys.readouterr().out


@pytest.fixture
def git_repo(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()

    def git(*args):
        return subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t",
                               "-c", "commit.gpgsign=false", *args], capture_output=True, check=True, text=True).stdout

    git("init", "-q")
    (repo / "kept.txt").write_text("one\n", encoding="utf-8")
    (repo / ".gitignore").write_text("ignored.txt\n", encoding="utf-8")
    git("add", "-A")
    git("commit", "-q", "-m", "init")
    monkeypatch.setattr(suite, "REPO", repo)
    return repo, git


def test_the_snapshot_holds_the_working_tree_and_changes_no_index(git_repo, tmp_path):
    repo, git = git_repo
    (repo / "kept.txt").write_text("two\n", encoding="utf-8")
    (repo / "new.txt").write_text("new\n", encoding="utf-8")
    (repo / "ignored.txt").write_text("not shipped\n", encoding="utf-8")
    status_before = git("status", "--porcelain")
    scratch = tmp_path / "scratch"
    scratch.mkdir()

    head, commit = suite.snapshot_commit(scratch)

    assert git("rev-parse", "HEAD").strip() == head
    assert git("rev-parse", f"{commit}^").strip() == head
    assert sorted(git("ls-tree", "--name-only", commit).split()) == [".gitignore", "kept.txt", "new.txt"]
    assert git("show", f"{commit}:kept.txt") == "two\n"
    assert git("status", "--porcelain") == status_before  # the index and the tree are as they were
