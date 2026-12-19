"""Tests for the own-set lint check in ``lint_gate_checks_ownset``.

The plan tree is the same in every test: one task owns ``plugins/x/a.py`` and holds the
gate, a task of the same session writes ``plugins/x/peer.py``, and a task of a later
session writes ``plugins/x/later.py``. Every tree is built under ``tmp_path``.
"""

import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import lint_gate_checks_ownset as ownset_module
import lint_verification_gates as lint_module

DIFF = "git diff --stat $BASE -- "
STATUS = "git status --porcelain -- "


def _findings(root: Path, gate: str, note: str = "# expect empty", own: str = "`plugins/x/a.py`",
              peer: bool = True, later: bool = True) -> list:
    """The own-set findings as ``(severity, message)``."""
    def write(session: str, name: str, output: str, body: str = "") -> None:
        path = root / session / f"{name}.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"# Task: {name}\n\n**Output:** {output}\n\n{body}", encoding="utf-8", newline="\n")

    block = f"## Verification Commands\n\n> **After:** *(runner)*\n> ```bash\n> {gate}   {note}\n> ```\n"
    write("Session-01-Work", "ABC-01-01", own, block)
    if peer:
        write("Session-01-Work", "ABC-01-02", "`plugins/x/peer.py`")
    if later:
        write("Session-02-Later", "ABC-02-01", "`plugins/x/later.py`")
    return [(f["severity"], f["message"]) for f in lint_module.lint_plan(root, execute=False) if f["check"] == 79]


@pytest.mark.parametrize("command", [DIFF, STATUS])
def test_folder_gate_names_the_task_the_path_and_the_writer(tmp_path, command):
    [(severity, message)] = _findings(tmp_path, command + "plugins/x/", later=False)
    assert severity == "WARNING"
    assert "task ABC-01-01 asserts on 'plugins/x/' (also written by ABC-01-02)" in message


@pytest.mark.parametrize("command", [DIFF, STATUS])
def test_folder_gate_fires_when_the_other_writer_is_in_a_later_session(tmp_path, command):
    [(severity, message)] = _findings(tmp_path, command + "plugins/x/", peer=False)
    assert severity == "WARNING"
    assert "(also written by ABC-02-01)" in message


@pytest.mark.parametrize("gate", [
    "ruff check plugins/x", "python -m ruff check plugins/x", "ruff check", "eslint --ext .ts plugins/x",
])
def test_linter_folder_fires(tmp_path, gate):
    assert [severity for severity, _ in _findings(tmp_path, gate, "# expect: All checks passed!")] == ["WARNING"]


@pytest.mark.parametrize("gate", [
    DIFF + "plugins/x/a.py", STATUS + "plugins/x/a.py", "ruff check plugins/x/a.py 2>&1",
    "ruff check --select RUF100 plugins/x/a.py",
])
def test_gate_on_the_own_file_is_silent(tmp_path, gate):
    assert _findings(tmp_path, gate) == []


def test_folder_that_the_output_line_names_is_silent(tmp_path):
    assert _findings(tmp_path, DIFF + "plugins/x/", own="`plugins/x/`") == []


def test_folder_that_only_this_task_writes_is_never_above_warning(tmp_path):
    [(severity, message)] = _findings(tmp_path, DIFF + "plugins/x/", peer=False, later=False)
    assert severity == "WARNING"
    assert "also written by" not in message


@pytest.mark.parametrize("note", [
    "", "# printed, never asserted: shows peer state to the reviewer", "# the dirty set to stage (recorded)",
])
def test_printed_reading_is_silent(tmp_path, note):
    assert _findings(tmp_path, DIFF + "plugins/x/", note) == []


RESOLVED = ["{root}/plugins/x", "$P/x", "<abs>/x", "<the repo>/plugins/x", "-C plugins x", "-C <repo> x"]


def _resolved_gate(root: Path, form: str, tail: str) -> str:
    """A status gate whose path is written in ``form``, with ``tail`` after the folder."""
    folder = form.replace("{root}", root.as_posix())
    if folder.startswith("-C "):
        _, repo_dir, path = folder.split()
        return f"git -C {repo_dir} status --porcelain -- {path}{tail}"
    prefix = "P=plugins; " if "$P" in folder else ""
    return f"{prefix}{STATUS}{folder}{tail}"


@pytest.mark.parametrize("form", RESOLVED)
def test_absolute_and_placeholder_folder_is_resolved_then_compared(tmp_path, form):
    [(severity, message)] = _findings(tmp_path, _resolved_gate(tmp_path, form, "/"))
    assert severity == "WARNING"
    assert "(also written by ABC-01-02, ABC-02-01)" in message


@pytest.mark.parametrize("form", RESOLVED)
def test_absolute_and_placeholder_own_file_is_silent(tmp_path, form):
    assert _findings(tmp_path, _resolved_gate(tmp_path, form, "/a.py")) == []


def test_glob_names_the_writers_it_matches(tmp_path):
    [(severity, message)] = _findings(tmp_path, DIFF + "plugins/x/p*.py")
    assert severity == "WARNING"
    assert "(also written by ABC-01-02)" in message


def test_slot_that_names_no_path_is_uncertain(tmp_path):
    [(severity, message)] = _findings(tmp_path, STATUS + "<the declared paths>")
    assert severity == "UNCERTAIN"
    assert "names no path" in message


def test_output_line_with_no_readable_path_is_uncertain(tmp_path):
    [(severity, message)] = _findings(tmp_path, STATUS + "plugins/x/", own="the module")
    assert severity == "UNCERTAIN"
    assert "Output line names no path" in message


def test_allowed_set_listing_is_silent(tmp_path):
    gate = "{ git diff --name-only $BASE -- plugins; git ls-files --others -- plugins; } | sort -u | grep -vE '^plugins/x/'"
    assert _findings(tmp_path, gate) == []
    assert _findings(tmp_path, "git diff --name-only $BASE -- plugins | grep -vE '^plugins/x/a'") == []


def test_each_check_is_registered_once():
    for check in ownset_module.CHECKS:
        assert lint_module.CHECK_REGISTRY.count(check) == 1, check.__name__
