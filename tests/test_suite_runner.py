"""tools/suite.py: the cached, machine-locked suite runner.

Every test here works on tmp trees. Most fake the pytest call. The long-target
tests run a real pytest over tiny planted files in tmp, never the real suite,
so this file costs a few seconds inside the suite it guards.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import ClassVar

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tools"))

import suite


def _entry(files=(), dirs=()):
    return {"files": set(files), "dirs": set(dirs)}


# ------------------------------------------------------------------ select

class TestSelect:
    TESTS = ("tests/test_a.py", "tests/test_b.py", "tests/test_c.py", "tests/test_new.py")
    DEPS: ClassVar[dict] = {
        "tests/test_a.py": _entry(files={"plugins/planwise/scripts/alpha.py"}),
        "tests/test_b.py": _entry(files={"plugins/planwise/references/one.md"}, dirs={"plugins/planwise/references"}),
        "tests/test_c.py": _entry(files={"plugins/planwise/scripts/gamma.py"}),
    }

    def test_a_file_dependency_selects_its_reader(self):
        assert suite.select(self.TESTS, self.DEPS, {"plugins/planwise/scripts/alpha.py"}, set()) == [
            "tests/test_a.py", "tests/test_new.py"]

    def test_an_unmapped_test_file_is_always_selected(self):
        assert suite.select(self.TESTS, self.DEPS, set(), set()) == ["tests/test_new.py"]

    def test_an_edited_test_file_selects_itself(self):
        assert "tests/test_c.py" in suite.select(self.TESTS, self.DEPS, {"tests/test_c.py"}, set())

    def test_an_added_file_selects_every_test_that_listed_its_folder(self):
        added = "plugins/planwise/references/two.md"
        assert suite.select(self.TESTS, self.DEPS, {added}, {added}) == ["tests/test_b.py", "tests/test_new.py"]

    def test_an_edit_in_a_listed_folder_does_not_select_a_listing_only_test(self):
        deps = {"tests/test_b.py": _entry(dirs={"plugins/planwise/references"})}
        assert suite.select(["tests/test_b.py"], deps, {"plugins/planwise/references/one.md"}, set()) == []

    # git reports the case the index holds (SKILL.md), and a test file or an older dependency
    # map may hold another spelling. On a file system that folds case the two must still meet.

    def test_a_mixed_case_edit_selects_a_folded_reader(self, monkeypatch):
        monkeypatch.setattr(suite, "FOLD_CASE", True, raising=False)
        deps = {"tests/test_s.py": _entry(files={"plugins/planwise/skills/planwise/skill.md"})}
        changed = {"plugins/planwise/skills/planwise/SKILL.md"}
        assert suite.select(["tests/test_s.py"], deps, changed, set()) == ["tests/test_s.py"]

    def test_a_mixed_case_add_selects_a_folded_folder_lister(self, monkeypatch):
        monkeypatch.setattr(suite, "FOLD_CASE", True, raising=False)
        deps = {"tests/test_s.py": _entry(dirs={"plugins/planwise/skills/planwise"})}
        added = "plugins/planwise/Skills/planwise/NEW.md"
        assert suite.select(["tests/test_s.py"], deps, {added}, {added}) == ["tests/test_s.py"]

    def test_a_case_sensitive_tree_keeps_exact_matching(self, monkeypatch):
        monkeypatch.setattr(suite, "FOLD_CASE", False, raising=False)
        deps = {"tests/test_s.py": _entry(files={"plugins/planwise/skills/planwise/skill.md"})}
        changed = {"plugins/planwise/skills/planwise/SKILL.md"}
        assert suite.select(["tests/test_s.py"], deps, changed, set()) == []


def test_rel_keeps_the_on_disk_case():
    # The dependency map records the case the caller used, so it matches the case git reports.
    import suite_deps

    assert suite_deps._rel(REPO / "plugins/planwise/skills/planwise/SKILL.md") == "plugins/planwise/skills/planwise/SKILL.md"


# ------------------------------------------------------- import closure

def test_a_changed_script_pulls_in_its_transitive_importers(tmp_path):
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    (scripts / "leaf.py").write_text("X = 1\n")
    (scripts / "middle.py").write_text("import leaf\n")
    (scripts / "top.py").write_text("from middle import thing\n")
    (scripts / "other.py").write_text("import os\n")
    expanded = suite.expand_with_importers({"s/leaf.py"}, scripts_dir=scripts, scripts_rel="s")
    assert expanded == {"s/leaf.py", "s/middle.py", "s/top.py"}


def test_merge_deps_unions_the_worker_parts(tmp_path):
    (tmp_path / "deps-gw0.json").write_text(json.dumps({"tests/test_a.py": {"files": ["x"], "dirs": []}}))
    (tmp_path / "deps-gw1.json").write_text(json.dumps({"tests/test_a.py": {"files": ["y"], "dirs": ["d"]}}))
    assert suite.merge_deps(tmp_path) == {"tests/test_a.py": {"files": {"x", "y"}, "dirs": {"d"}}}


# ------------------------------------------------------------- fingerprint

def _git(root, *args):
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)


@pytest.fixture
def tiny_repo(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    (repo / ".gitignore").write_text("ignored.txt\n")
    (repo / "a.py").write_text("A = 1\n")
    _git(repo, "add", "-A")
    monkeypatch.setattr(suite, "REPO", repo)
    monkeypatch.setattr(suite, "OUTER", None)
    return repo


@pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")
class TestFingerprint:
    def test_stable_when_nothing_changes(self, tiny_repo):
        assert suite.fingerprint() == suite.fingerprint()

    def test_a_tracked_edit_changes_it(self, tiny_repo):
        before = suite.fingerprint()
        (tiny_repo / "a.py").write_text("A = 2\n")
        assert suite.fingerprint() != before

    def test_an_untracked_file_changes_it(self, tiny_repo):
        before = suite.fingerprint()
        (tiny_repo / "b.py").write_text("")
        assert suite.fingerprint() != before

    def test_an_ignored_file_does_not(self, tiny_repo):
        before = suite.fingerprint()
        (tiny_repo / "ignored.txt").write_text("noise")
        assert suite.fingerprint() == before


# -------------------------------------------------------- cache and lock

@pytest.fixture
def fake_run(tmp_path, monkeypatch):
    """main() --full against a tmp cache, with pytest and the fingerprint faked."""
    monkeypatch.setattr(suite, "CACHE", tmp_path / "cache")
    monkeypatch.setattr(suite, "_test_files", lambda: ["tests/test_a.py"])
    state = {"fingerprints": [], "runs": 0}

    def fingerprint():
        return state["fingerprints"].pop(0) if state["fingerprints"] else "f" * 64

    def run_pytest(targets, workers, record_deps, label):
        state["runs"] += 1
        return {"returncode": 0, "summary": "1 passed in 0.01s", "failed": [], "duration_s": 0.0, "log": "x"}

    monkeypatch.setattr(suite, "fingerprint", fingerprint)
    monkeypatch.setattr(suite, "run_pytest", run_pytest)
    return state


def test_a_second_call_on_the_same_tree_reads_the_cache(fake_run, capsys):
    assert suite.main(["--full"]) == 0
    assert suite.main(["--full"]) == 0
    assert fake_run["runs"] == 1
    assert "cached result for this tree" in capsys.readouterr().out


def test_a_tree_edited_mid_run_is_not_stored(fake_run, capsys):
    fake_run["fingerprints"] = ["a" * 64, "b" * 64, "a" * 64, "a" * 64]
    suite.main(["--full"])
    assert "NOT stored" in capsys.readouterr().out
    suite.main(["--full"])
    assert fake_run["runs"] == 2


def test_no_cache_forces_a_run(fake_run):
    suite.main(["--full"])
    suite.main(["--full", "--no-cache"])
    assert fake_run["runs"] == 2


def test_a_held_lock_past_the_wait_budget_exits_busy(fake_run, tmp_path):
    holder = suite.MachineLock(tmp_path / "cache" / "run.lock")
    assert holder.try_acquire()
    try:
        assert suite.main(["--full", "--wait", "0"]) == suite.EXIT_BUSY
    finally:
        holder.release()
    assert fake_run["runs"] == 0


def test_the_default_wait_outlasts_the_longest_measured_run():
    # The one-process range of the missing-xdist notice holds the longest measured run.
    source = Path(suite.__file__).read_text(encoding="utf-8")
    longest = int(re.search(r"381-(\d+) s instead of", source).group(1))
    assert suite.DEFAULT_WAIT > longest


def test_a_waiter_reads_the_result_the_holder_stored(fake_run, tmp_path):
    holder = suite.MachineLock(tmp_path / "cache" / "run.lock")
    assert holder.try_acquire()
    out = {}
    waiter = threading.Thread(target=lambda: out.setdefault("code", suite.main(["--full", "--wait", "30"])))
    waiter.start()
    time.sleep(0.5)
    suite.store_result("f" * 64 + "-full", {
        "returncode": 1, "summary": "1 failed in 0.01s", "failed": ["tests/test_a.py::t"],
        "duration_s": 0.0, "log": "x"})
    holder.release()
    waiter.join(30)
    assert out["code"] == 1
    assert fake_run["runs"] == 0


def test_a_full_result_answers_a_changed_run_by_its_own_files(fake_run, monkeypatch):
    monkeypatch.setattr(suite, "plan_changed", lambda since: (["tests/test_b.py"], "1 changed path(s)"))
    suite.store_result("f" * 64 + "-full", {
        "returncode": 1, "summary": "1 failed in 0.01s", "failed": ["tests/test_a.py::t"],
        "unattributed": 0, "duration_s": 0.0, "log": "x"})
    assert suite.main([]) == 0
    assert fake_run["runs"] == 0


# ------------------------------------------------- failures the parser cannot name

# The real run_pytest, held before fake_run replaces suite.run_pytest on the module.
_REAL_RUN_PYTEST = suite.run_pytest

# Each planted file below is a real producer of one pytest 9 summary-line shape. The unittest
# subTest key holds spaces and ".py" on purpose, so a pattern that ends its id at the first
# space or the first ".py" fails here.
_SUBTEST_BREACH = '''\
import unittest


class Ratchet(unittest.TestCase):
    def test_loop(self):
        for key in ("a", "a b.py x"):
            with self.subTest(key=key):
                self.assertNotEqual(key, "a b.py x")
'''

# A parametrized id may hold spaces, " - " and "]". The failing message ends in "]" on purpose.
_PARAM_BREACH = '''\
import pytest


@pytest.mark.parametrize("state", ["NOT COMPLETE", "a - b", "x]y"])
def test_param(state):
    assert False, "bad [1]"
'''

# A subTest label is free text. These labels hold a file name followed by " - ", a closing
# bracket and parenthesis, both quote marks, and a node-id shape that names no real file.
_LABEL_BREACH = '''\
import unittest


class Labels(unittest.TestCase):
    def test_labels(self):
        for note in ("see b.py - x", "a) ] ' \\" tests/x.py::y z", "{n} [1] - tests/x.py"):
            with self.subTest(note=note):
                self.fail("breach")
'''

# The label holds a real test file followed by " - ", so two places in the line could start the id.
_AMBIGUOUS_LABEL = '''\
import unittest


class Amb(unittest.TestCase):
    def test_amb(self):
        with self.subTest(note=" tests/{name}.py - x"):
            self.fail("breach")
'''

# Captured output of a failing test: failure-shaped lines and a copy of the summary header.
_CAPTURED_OUTPUT = '''\
def test_prints():
    print("=" * 27 + " short test summary info " + "=" * 27)
    print("FAILED tests/test_cap.py::test_ghost - boom")
    print("ERROR tests/test_cap.py::test_ghost2")
    assert False, "prints"
'''

_EVERY_SHAPE = "import pytest\n" + _SUBTEST_BREACH + '''

class Labels(unittest.TestCase):
    def test_labels(self):
        for note in ("see b.py - x", "a) ] ' \\" tests/x.py::y z"):
            with self.subTest(note=note):
                self.fail("breach")


@pytest.mark.parametrize("state", ["NOT COMPLETE", "a - b", "x]y"])
def test_param(state):
    assert False, "bad [1]"


def test_fixture_breach(subtests):
    with subtests.test(msg="row", i=1):
        assert False, "row breach"


def test_plain():
    assert False, "plain"


@pytest.fixture
def broken():
    raise RuntimeError("setup")


def test_setup_error(broken):
    pass


def test_passes():
    pass
'''


@pytest.fixture
def probe_repo(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    (repo / "tests").mkdir(parents=True)
    (repo / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    monkeypatch.setattr(suite, "REPO", repo)
    monkeypatch.setattr(suite, "CACHE", tmp_path / "cache")
    return repo


def _real_run(repo, name, source):
    target = repo / "tests" / name
    target.write_text(source, encoding="utf-8")
    return _REAL_RUN_PYTEST([str(target)], workers=1, record_deps=False, label="probe")


def test_run_pytest_names_every_failed_subtest_from_a_real_pytest_run(probe_repo):
    result = _real_run(probe_repo, "test_shapes.py", _EVERY_SHAPE)
    log = Path(result["log"]).read_text(encoding="utf-8", errors="replace")
    assert result["returncode"] == 1, log
    assert {n.replace("\\", "/") for n in result["failed"]} == {
        "tests/test_shapes.py::Ratchet::test_loop",
        "tests/test_shapes.py::Labels::test_labels",
        "tests/test_shapes.py::test_param[NOT COMPLETE]",
        "tests/test_shapes.py::test_param[a - b]",
        "tests/test_shapes.py::test_param[x]y]",
        "tests/test_shapes.py::test_fixture_breach",
        "tests/test_shapes.py::test_plain",
        "tests/test_shapes.py::test_setup_error",
    }, log
    assert result["unattributed"] == 0, log


def _changed_run(fake_run, monkeypatch, result, target):
    """main() --changed over a stored full result: (exit code, pytest runs it started)."""
    suite.store_result("f" * 64 + "-full", result)
    monkeypatch.setattr(suite, "plan_changed", lambda since: ([target], "1 changed path(s)"))
    return suite.main([]), fake_run["runs"]


def test_a_parametrized_id_that_holds_spaces_is_named(fake_run, probe_repo, monkeypatch):
    result = _real_run(probe_repo, "test_param.py", _PARAM_BREACH)
    log = Path(result["log"]).read_text(encoding="utf-8", errors="replace")
    assert {n.replace("\\", "/") for n in result["failed"]} == {
        "tests/test_param.py::test_param[NOT COMPLETE]",
        "tests/test_param.py::test_param[a - b]",
        "tests/test_param.py::test_param[x]y]",
    }, log
    assert result["unattributed"] == 0, log
    assert _changed_run(fake_run, monkeypatch, result, "tests/test_param.py") == (1, 0)


def test_a_subtest_label_never_supplies_the_id(fake_run, probe_repo, monkeypatch):
    result = _real_run(probe_repo, "test_labels.py", _LABEL_BREACH)
    log = Path(result["log"]).read_text(encoding="utf-8", errors="replace")
    assert [n.replace("\\", "/") for n in result["failed"]] == ["tests/test_labels.py::Labels::test_labels"], log
    assert result["unattributed"] == 0, log
    assert _changed_run(fake_run, monkeypatch, result, "tests/test_labels.py") == (1, 0)


def test_a_label_that_could_start_the_id_is_counted_unattributed(fake_run, probe_repo, monkeypatch):
    # The label names a real test file followed by " - ", so the id could start at either place.
    # The line is counted, not guessed, and the stored result answers no subset.
    result = _real_run(probe_repo, "test_amb.py", _AMBIGUOUS_LABEL.format(name="test_amb"))
    log = Path(result["log"]).read_text(encoding="utf-8", errors="replace")
    assert result["returncode"] == 1, log
    assert result["failed"] == [], log
    assert result["unattributed"] == 1, log
    _code, runs = _changed_run(fake_run, monkeypatch, result, "tests/test_amb.py")
    assert runs == 1


def test_failure_shaped_captured_output_cancels_no_unnamed_failure(fake_run, probe_repo, monkeypatch):
    # The ambiguous subtest is one failure no line names. The failing test beside it prints
    # lines shaped like summary lines, after a copy of the summary header.
    source = _AMBIGUOUS_LABEL.format(name="test_cap") + "\n\n" + _CAPTURED_OUTPUT
    result = _real_run(probe_repo, "test_cap.py", source)
    log = Path(result["log"]).read_text(encoding="utf-8", errors="replace")
    assert "FAILED tests/test_cap.py::test_ghost - boom" in log
    assert [n.replace("\\", "/") for n in result["failed"]] == ["tests/test_cap.py::test_prints"], log
    assert result["unattributed"] == 1, log
    _code, runs = _changed_run(fake_run, monkeypatch, result, "tests/test_cap.py")
    assert runs == 1


@pytest.mark.parametrize(("line", "expected"), [
    ("FAILED tests/test_a.py::test_x[a b] - assert [1] == [2]", "tests/test_a.py::test_x[a b]"),
    ("FAILED tests/test_a.py::test_x[a b]", "tests/test_a.py::test_x[a b]"),
    ("ERROR tests/test_a.py - ImportError: no module", "tests/test_a.py"),
    ("FAILED tests/test_a.py::test_x unexpected tail", None),
    ("SUBFAILED(key='k') tests/test_a.py::test_x[a b] - msg", "tests/test_a.py::test_x[a b]"),
    ("SUBFAILED[row] (i=1) tests/test_a.py::test_x", "tests/test_a.py::test_x"),
    # The label repeats the id, so either start gives the same id.
    ("SUBFAILED(note=' tests/test_a.py::test_x - z') tests/test_a.py::test_x - e", "tests/test_a.py::test_x"),
    # The label holds another real file, so two ids could start the line.
    ("SUBFAILED(note=' tests/test_a.py - z') tests/test_a.py::test_x - e", None),
    ("SUBFAILED(note='b.py - z') tests/test_a.py::test_x - e", "tests/test_a.py::test_x"),
    ("SUBFAILED(key='k') b.py - e", None),
    ("PASSED tests/test_a.py::test_x", None),
])
def test_failed_id_reads_one_summary_line(probe_repo, line, expected):
    (probe_repo / "tests" / "test_a.py").write_text("", encoding="utf-8")
    assert suite._failed_id(line) == expected


@pytest.mark.parametrize("text", [
    "FAILED tests/test_a.py::test_x - assert 0\n1 failed in 0.10s\n",
    "1 failed in 0.10s\n",
    "boom\n",
])
def test_a_failing_run_with_no_summary_header_is_never_green(tmp_path, monkeypatch, text):
    # Lines of failure shape with no "short test summary info" header above them are not read
    # as a summary, and a failing run that names nothing keeps a non-zero count.
    monkeypatch.setattr(suite, "CACHE", tmp_path / "cache")

    def fake_subprocess_run(cmd, **kwargs):
        kwargs["stdout"].write(text.encode())
        return subprocess.CompletedProcess(cmd, 1)

    monkeypatch.setattr(suite.subprocess, "run", fake_subprocess_run)
    result = _REAL_RUN_PYTEST([str(tmp_path / "test_a.py")], workers=1, record_deps=False, label="probe")
    assert result["failed"] == []
    assert result["unattributed"] >= 1


def test_a_full_result_with_only_a_wrapped_breach_answers_a_changed_run_red(fake_run, probe_repo, monkeypatch):
    result = _real_run(probe_repo, "test_wrapped.py", _SUBTEST_BREACH + "\n\ndef test_passes():\n    pass\n")
    assert result["returncode"] == 1
    suite.store_result("f" * 64 + "-full", result)
    monkeypatch.setattr(suite, "plan_changed", lambda since: (["tests/test_wrapped.py"], "1 changed path(s)"))
    assert suite.main([]) == 1
    assert fake_run["runs"] == 0


def test_a_full_result_with_unattributed_failures_does_not_answer_a_changed_run(fake_run, monkeypatch):
    monkeypatch.setattr(suite, "plan_changed", lambda since: (["tests/test_b.py"], "1 changed path(s)"))
    suite.store_result("f" * 64 + "-full", {
        "returncode": 1, "summary": "1 failed in 0.01s", "failed": [], "unattributed": 1,
        "duration_s": 0.0, "log": "x"})
    assert suite.main([]) == 0
    assert fake_run["runs"] == 1


@pytest.mark.parametrize(("have_xdist", "expect_n"), [(True, True), (False, False)])
def test_workers_are_requested_only_when_xdist_is_installed(tmp_path, monkeypatch, have_xdist, expect_n):
    monkeypatch.setattr(suite, "CACHE", tmp_path / "cache")
    monkeypatch.setattr(suite, "_have_xdist", lambda: have_xdist)
    seen = {}

    def fake_subprocess_run(cmd, **kwargs):
        seen["cmd"] = cmd
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(suite.subprocess, "run", fake_subprocess_run)
    suite.run_pytest(["tests"], workers=4, record_deps=False, label="full")
    assert ("-n" in seen["cmd"]) is expect_n


# ------------------------------------------------------ long target lists

# Windows refuses a command line over 32,767 characters with WinError 206. Measured
# 2026-12-21: a default-mode run that selected 249 test files failed to start. The
# runner therefore writes the targets to a file and passes pytest one @<file> argument.


def test_targets_reach_pytest_through_an_argument_file(tmp_path, monkeypatch):
    monkeypatch.setattr(suite, "CACHE", tmp_path / "cache")
    targets = [str(tmp_path / "dir with space" / f"test_{i}.py") for i in range(3)]
    seen = {}

    def fake_subprocess_run(cmd, **kwargs):
        seen["cmd"] = cmd
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(suite.subprocess, "run", fake_subprocess_run)
    suite.run_pytest(targets, workers=1, record_deps=False, label="changed")
    assert not set(targets) & set(seen["cmd"])
    argfiles = [arg for arg in seen["cmd"] if arg.startswith("@")]
    assert len(argfiles) == 1
    data = Path(argfiles[0][1:]).read_bytes()
    assert b"\r" not in data
    assert data.decode(*suite._argfile_encoding()).split("\n") == [*targets, ""]


def _capture_cmd(monkeypatch):
    seen = {}

    def fake_subprocess_run(cmd, **kwargs):
        seen["cmd"] = cmd
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(suite.subprocess, "run", fake_subprocess_run)
    return seen


def test_argparse_reads_back_the_argument_file_the_runner_writes(tmp_path, monkeypatch):
    # Before Python 3.12 argparse reads an @file in the locale encoding, and from 3.12 in
    # the filesystem encoding. The runner writes in whichever this Python reads.
    import argparse

    monkeypatch.setattr(suite, "CACHE", tmp_path / "cache")
    targets = [str(tmp_path / "José" / "test_é.py"), str(tmp_path / "test_plain.py")]
    seen = _capture_cmd(monkeypatch)
    suite.run_pytest(targets, workers=1, record_deps=False, label="changed")
    parser = argparse.ArgumentParser(fromfile_prefix_chars="@")
    parser.add_argument("paths", nargs="*")
    assert parser.parse_args([a for a in seen["cmd"] if a.startswith("@")]).paths == targets


def test_the_argument_file_follows_the_chosen_encoding(tmp_path, monkeypatch):
    monkeypatch.setattr(suite, "CACHE", tmp_path / "cache")
    monkeypatch.setattr(suite, "_argfile_encoding", lambda: ("cp1252", "strict"))
    target = str(tmp_path / "José" / "test_a.py")
    assert not target.isascii()
    seen = _capture_cmd(monkeypatch)
    suite.run_pytest([target], workers=1, record_deps=False, label="changed")
    argfile = next(a for a in seen["cmd"] if a.startswith("@"))
    assert Path(argfile[1:]).read_bytes() == (target + "\n").encode("cp1252")


def test_only_a_target_the_encoding_cannot_spell_goes_on_the_command_line(tmp_path, monkeypatch):
    monkeypatch.setattr(suite, "CACHE", tmp_path / "cache")
    monkeypatch.setattr(suite, "_argfile_encoding", lambda: ("ascii", "strict"))
    plain, accented = str(tmp_path / "test_a.py"), str(tmp_path / "José" / "test_b.py")
    seen = _capture_cmd(monkeypatch)
    suite.run_pytest([plain, accented], workers=1, record_deps=False, label="changed")
    assert seen["cmd"][-1] == accented
    assert plain not in seen["cmd"]
    argfile = next(a for a in seen["cmd"] if a.startswith("@"))
    assert Path(argfile[1:]).read_bytes() == (plain + "\n").encode("ascii")


def test_a_lossy_error_handler_never_writes_a_wrong_path(monkeypatch):
    # With PYTHONLEGACYWINDOWSFSENCODING=1 the filesystem encoding is ('mbcs', 'replace'),
    # which turns an unspellable character into '?' with no error.
    monkeypatch.setattr(suite, "_argfile_encoding", lambda: ("ascii", "replace"))
    assert suite.split_targets(["/x/Łukasz/test_a.py", "/x/test_b.py"]) == (["/x/test_b.py"], ["/x/Łukasz/test_a.py"])


def test_a_target_under_the_repo_is_written_relative_to_it(tmp_path, monkeypatch):
    # pytest runs with cwd=REPO, so a relative line names the same file, is shorter, and
    # carries none of the characters of the folders above the repo.
    repo = tmp_path / "Øystein" / "repo"
    monkeypatch.setattr(suite, "REPO", repo)
    monkeypatch.setattr(suite, "_argfile_encoding", lambda: ("ascii", "strict"))
    inside, outside = str(repo / "tests" / "test_a.py"), str(tmp_path / "test_b.py")
    assert suite.split_targets([inside, outside]) == ([str(Path("tests") / "test_a.py"), outside], [])


@pytest.mark.parametrize("folder", ["@odd", "-odd"])
def test_a_target_that_starts_with_at_or_dash_gets_a_dot_prefix(tmp_path, monkeypatch, folder):
    # argparse reads a leading '@' as another argument file, in the file and on the command
    # line alike, and a leading '-' as an option.
    monkeypatch.setattr(suite, "REPO", tmp_path)
    expected = "." + os.sep + str(Path(folder) / "test_a.py")
    assert suite.split_targets([str(tmp_path / folder / "test_a.py")]) == ([expected], [])


@pytest.mark.parametrize("brk", ["\u2028", "\x85", "\x0c"])
def test_a_target_that_splitlines_would_split_stays_on_the_command_line(tmp_path, monkeypatch, brk):
    # argparse splits the file with str.splitlines(), which breaks on more than \n.
    monkeypatch.setattr(suite, "_argfile_encoding", lambda: ("utf-8", "strict"))
    odd = str(tmp_path / f"test_a{brk}b.py")
    assert suite.split_targets([odd]) == ([], [odd])


@pytest.mark.parametrize("inherited", [None, "0", "1"])
def test_the_child_and_its_workers_take_this_interpreters_utf8_mode(tmp_path, monkeypatch, inherited):
    # UTF-8 mode changes the encoding argparse reads the file with, before and after 3.12.
    # xdist workers re-read the file and start with no -X flag, so the mode travels in the env.
    monkeypatch.setattr(suite, "CACHE", tmp_path / "cache")
    if inherited is None:
        monkeypatch.delenv("PYTHONUTF8", raising=False)
    else:
        monkeypatch.setenv("PYTHONUTF8", inherited)
    seen = {}

    def fake_subprocess_run(cmd, **kwargs):
        seen["env"] = kwargs["env"]
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(suite.subprocess, "run", fake_subprocess_run)
    suite.run_pytest([str(tmp_path / "test_a.py")], workers=1, record_deps=False, label="changed")
    assert seen["env"]["PYTHONUTF8"] == str(sys.flags.utf8_mode)


def test_a_target_under_a_folder_named_with_an_at_sign_runs(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    (repo / "@odd").mkdir(parents=True)
    (repo / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    target = repo / "@odd" / "test_a.py"
    target.write_text("def test_a():\n    pass\n", encoding="utf-8")
    monkeypatch.setattr(suite, "REPO", repo)
    monkeypatch.setattr(suite, "CACHE", tmp_path / "cache")
    result = suite.run_pytest([str(target)], workers=1, record_deps=False, label="changed")
    assert result["returncode"] == 0, Path(result["log"]).read_text(encoding="utf-8", errors="replace")
    assert result["summary"].startswith("1 passed"), result["summary"]


def test_a_non_ascii_target_runs(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    (repo / "tests" / "José").mkdir(parents=True)
    (repo / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    target = repo / "tests" / "José" / "test_é.py"
    target.write_text("def test_a():\n    pass\n", encoding="utf-8")
    monkeypatch.setattr(suite, "REPO", repo)
    monkeypatch.setattr(suite, "CACHE", tmp_path / "cache")
    result = suite.run_pytest([str(target)], workers=1, record_deps=False, label="changed")
    assert result["returncode"] == 0, Path(result["log"]).read_text(encoding="utf-8", errors="replace")
    assert result["summary"].startswith("1 passed"), result["summary"]


@pytest.mark.parametrize(("version", "reads"), [("8.1.2", False), ("8.2.0", True), ("9.0.2", True), ("10.0.0rc1", True)])
def test_the_argument_file_needs_pytest_8_2(monkeypatch, version, reads):
    # pytest reads @<file> from 8.2 on. An older one would look for a file named @<path>.
    monkeypatch.setattr(pytest, "__version__", version)
    assert suite._pytest_reads_argfiles() is reads


def test_an_older_pytest_takes_the_targets_on_the_command_line(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(suite, "CACHE", tmp_path / "cache")
    monkeypatch.setattr(suite, "_pytest_reads_argfiles", lambda: False)
    targets = [str(tmp_path / "test_a.py"), str(tmp_path / "test_b.py")]
    seen = _capture_cmd(monkeypatch)
    suite.run_pytest(targets, workers=1, record_deps=False, label="changed")
    assert seen["cmd"][-2:] == targets
    assert not [a for a in seen["cmd"] if a.startswith("@")]
    assert "32,767" not in capsys.readouterr().out


def test_an_older_pytest_with_a_long_target_list_says_what_to_install(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(suite, "CACHE", tmp_path / "cache")
    monkeypatch.setattr(suite, "_pytest_reads_argfiles", lambda: False)
    monkeypatch.setattr(suite, "ARGV_NOTICE_CHARS", 10)
    _capture_cmd(monkeypatch)
    suite.run_pytest([str(tmp_path / "test_a.py")], workers=1, record_deps=False, label="changed")
    out = capsys.readouterr().out
    assert "32,767" in out and "pip install -U pytest" in out


def _plant_long_named_tests(root, count, name_len=40):
    # Many short names, not a few long ones: each path stays far below MAX_PATH (260),
    # so the test runs on a machine without Windows long paths, and the total still
    # passes the command-line limit.
    root.mkdir()
    paths = []
    for i in range(count):
        path = root / (f"test_{i:03d}_" + "n" * name_len + ".py")
        path.write_text("def test_a():\n    pass\n", encoding="utf-8")
        paths.append(str(path))
    return paths


@pytest.mark.parametrize("workers", [1, 2])
def test_a_target_list_past_the_windows_limit_runs(tmp_path, monkeypatch, workers):
    # The planted tests sit under a tmp repo with its own pytest.ini, as real targets sit
    # under this repo. Measured 2026-12-22: under xdist, files outside the ini's rootdir ran
    # 1 of 5, with or without an argument file.
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    monkeypatch.setattr(suite, "REPO", repo)
    monkeypatch.setattr(suite, "CACHE", tmp_path / "cache")
    targets = _plant_long_named_tests(repo / "tests", 400)
    assert sum(len(t) + 1 for t in targets) > 32767
    assert max(len(t) for t in targets) < 200
    result = suite.run_pytest(targets, workers=workers, record_deps=False, label="changed")
    assert result["returncode"] == 0, Path(result["log"]).read_text(encoding="utf-8", errors="replace")
    assert result["summary"].startswith("400 passed"), result["summary"]


def test_a_harness_change_escalates_to_the_full_suite(monkeypatch):
    monkeypatch.setattr(suite, "load_deps", dict)
    monkeypatch.setattr(suite, "changed_paths", lambda since: ({"tests/conftest.py"}, set()))
    targets, reason = suite.plan_changed("HEAD")
    assert targets is None and "tests/conftest.py" in reason


def test_no_map_escalates_to_the_full_suite(monkeypatch):
    monkeypatch.setattr(suite, "load_deps", lambda: None)
    assert suite.plan_changed("HEAD") == (None, "no dependency map yet")


@pytest.mark.parametrize(("cores", "workers"), [(None, 4), (2, 4), (4, 4), (12, 6), (32, 16), (128, 16)])
def test_the_default_worker_count_follows_the_cores(cores, workers):
    assert suite.default_workers(cores) == workers
