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


def _block(*lines: str) -> str:
    """A Verification Commands section with one fenced block holding ``lines``."""
    body = "".join(f"> {line}\n" for line in lines)
    return f"## Verification Commands\n\n> **After:** *(runner)*\n> ```bash\n{body}> ```\n"


def _findings(root: Path, gate: str, note: str = "# expect empty", own: str = "`plugins/x/a.py`",
              peer: bool = True, later: bool = True, criteria: str = "", check: int = 79,
              control: str = "", peer_control: str = "") -> list:
    """The findings of ``check`` as ``(severity, message)``. With ``criteria`` the task
    holds that Success Criteria line and no Verification block. ``control`` is a second
    line of the gate's fence, and ``peer_control`` a line of the peer task's fence."""
    def write(session: str, name: str, output: str, body: str = "") -> None:
        path = root / session / f"{name}.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"# Task: {name}\n\n**Output:** {output}\n\n{body}", encoding="utf-8", newline="\n")

    block = _block(f"{gate}   {note}", *([control] if control else []))
    if criteria:
        block = f"## Success Criteria\n\n{criteria}\n"
    write("Session-01-Work", "ABC-01-01", own, block)
    if peer:
        write("Session-01-Work", "ABC-01-02", "`plugins/x/peer.py`", _block(peer_control) if peer_control else "")
    if later:
        write("Session-02-Later", "ABC-02-01", "`plugins/x/later.py`")
    return [(f["severity"], f["message"]) for f in lint_module.lint_plan(root, execute=False) if f["check"] == check]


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


@pytest.mark.parametrize("note", [
    "# asserted empty: a peer commit fails the task",
    '# before: 2 peer lines. After the peer commits: 0 -> "changed"',
])
def test_the_wrong_notes_of_the_rule_are_asserted(tmp_path, note):
    assert [severity for severity, _ in _findings(tmp_path, DIFF + "plugins/x/", note)] == ["WARNING"]


def test_success_criteria_span_on_the_folder_fires(tmp_path):
    criteria = f"- [ ] `{DIFF}plugins/x/` prints nothing"
    [(severity, message)] = _findings(tmp_path, "", criteria=criteria)
    assert severity == "WARNING"
    assert "task ABC-01-01 asserts on 'plugins/x/'" in message


@pytest.mark.parametrize("criteria", [
    f"- [ ] `{DIFF}plugins/x/` printed, never asserted",
    f"- [ ] `{DIFF}plugins/x/` printed for the reviewer",
    f"- [ ] `{DIFF}plugins/x/a.py` prints nothing",
    "- [ ] `ruff check` reports no finding on the edited file",
    "- [ ] `mypy` passes",
])
def test_printed_own_or_prose_success_criteria_span_is_silent(tmp_path, criteria):
    assert _findings(tmp_path, "", criteria=criteria) == []


def test_success_criteria_span_that_printed_a_reading_is_asserted(tmp_path):
    criteria = f"- [ ] `{DIFF}plugins/x/` printed nothing"
    assert [severity for severity, _ in _findings(tmp_path, "", criteria=criteria)] == ["WARNING"]


def _item(verification: str, criteria: str = "- [ ] the fix lands") -> str:
    """A backlog item body with one Verification fence and one Acceptance Criteria line."""
    return (
        "# BB-0001-01-PROC-Sample: sample\n\n## Acceptance Criteria\n\n"
        f"{criteria}\n\n## Verification\n\n```\n{verification}\n```\n\n## Open Questions\n\nNone.\n"
    )


def _item_findings(root: Path, body: str, rows: list, check: int = 79) -> list:
    item = root / "BB-0001-01-PROC-Sample.md"
    return [(f["severity"], f["message"]) for f in ownset_module.item_findings(body, rows, root, item)
            if f["check"] == check]


@pytest.mark.parametrize("verification", [
    f"{DIFF}plugins/x/\n# expect: empty",
    f"{DIFF}plugins/x/   # expect empty",
])
def test_item_verification_gate_on_the_folder_fires(tmp_path, verification):
    [(severity, message)] = _item_findings(tmp_path, _item(verification), ["plugins/x/a.py"])
    assert severity == "WARNING"
    assert "'plugins/x/'" in message


def test_item_gate_on_a_folder_the_table_names_is_silent(tmp_path):
    assert _item_findings(tmp_path, _item(f"{DIFF}plugins/x/\n# expect: empty"), ["plugins/x/"]) == []


def test_item_printed_gate_is_silent(tmp_path):
    assert _item_findings(tmp_path, _item(f"{DIFF}plugins/x/\n# printed, never asserted"), ["plugins/x/a.py"]) == []


def test_item_acceptance_criteria_prose_mention_of_a_linter_is_silent(tmp_path):
    body = _item("python -m pytest -q tests/test_a.py\n# expect: every test passes",
                 criteria="- [ ] `ruff check` reports no finding on the edited file")
    assert _item_findings(tmp_path, body, ["plugins/x/a.py"]) == []


def test_item_acceptance_criteria_span_on_the_folder_fires(tmp_path):
    body = _item("python -m pytest -q tests/test_a.py\n# expect: every test passes",
                 criteria=f"- [ ] `{DIFF}plugins/x/` prints nothing")
    assert [severity for severity, _ in _item_findings(tmp_path, body, ["plugins/x/a.py"])] == ["WARNING"]


EMPTY = "# empty before and after"
CONTROL = f"{STATUS}plugins/x/a.py plugins/x/known.py   # control: prints only plugins/x/known.py"


@pytest.mark.parametrize("command", [DIFF, STATUS])
def test_empty_gate_without_control_warns(tmp_path, command):
    [(severity, message)] = _findings(tmp_path, command + "plugins/x/a.py", EMPTY, check=80)
    assert severity == "WARNING"
    assert "task ABC-01-01 asserts an empty reading on 'plugins/x/a.py'" in message


@pytest.mark.parametrize("command", [DIFF, STATUS])
def test_control_with_the_gate_paths_plus_one_is_silent(tmp_path, command):
    assert _findings(tmp_path, command + "plugins/x/a.py", EMPTY, check=80, control=CONTROL) == []


def test_control_missing_a_gate_path_warns(tmp_path):
    gate = f"{DIFF}plugins/x/a.py plugins/x/b.py"
    [(severity, message)] = _findings(tmp_path, gate, EMPTY, check=80, control=CONTROL)
    assert severity == "WARNING"
    assert "'plugins/x/a.py', 'plugins/x/b.py'" in message


def test_control_with_only_the_gate_paths_warns(tmp_path):
    control = f"{STATUS}plugins/x/a.py   # control"
    assert [s for s, _ in _findings(tmp_path, DIFF + "plugins/x/a.py", EMPTY, check=80, control=control)] == ["WARNING"]


def test_control_in_another_task_file_does_not_count(tmp_path):
    found = _findings(tmp_path, DIFF + "plugins/x/a.py", EMPTY, check=80, peer_control=CONTROL)
    assert [s for s, _ in found] == ["WARNING"]


def test_wider_gate_that_also_asserts_empty_is_no_control(tmp_path):
    # A wider command that expects an empty reading cannot show a known-dirty path.
    wider = f"{STATUS}plugins/x/a.py plugins/x/known.py   # expect: empty"
    found = _findings(tmp_path, DIFF + "plugins/x/a.py", EMPTY, check=80, control=wider)
    assert [s for s, _ in found] == ["WARNING", "WARNING"]


@pytest.mark.parametrize("note", ["# expect: 2 lines", "", "# printed, never asserted: empty"])
def test_non_empty_or_printed_reading_is_silent_for_check_80(tmp_path, note):
    assert _findings(tmp_path, DIFF + "plugins/x/a.py", note, check=80) == []


def test_pre_edit_reading_of_empty_is_not_the_expectation(tmp_path):
    # The template's annotation records the reading before the edit; the gate
    # expects the path after it.
    note = "# pre-edit: empty → expect plugins/x/a.py"
    assert _findings(tmp_path, DIFF + "plugins/x/a.py", note, check=80) == []


@pytest.mark.parametrize("note", ["# expect: non-empty", "# MUST print plugins/x/known.py and nothing else"])
def test_worded_control_counts(tmp_path, note):
    control = f"{STATUS}plugins/x/a.py plugins/x/known.py   {note}"
    assert _findings(tmp_path, DIFF + "plugins/x/a.py", EMPTY, check=80, control=control) == []


def test_absence_reader_skips_negated_and_qualified_empty_words():
    from lint_gate_checks_commands import _is_absence_gate

    for note in ("# expect: non-empty", "# expect: not empty", "# MUST print known.py and nothing else"):
        assert not _is_absence_gate(note), note
    for note in ("# expect: empty", "# MUST print nothing", "# expect 0"):
        assert _is_absence_gate(note), note


def test_gate_with_no_pathspec_is_silent_for_check_80(tmp_path):
    assert _findings(tmp_path, "git status --porcelain", "# empty", check=80) == []


def test_no_index_diff_is_silent_for_check_80(tmp_path):
    assert _findings(tmp_path, "git diff --no-index plugins/x/a.py plugins/x/b.py", EMPTY, check=80) == []


def test_item_empty_gate_without_control_warns(tmp_path):
    body = _item(f"{STATUS}plugins/x/a.py\n# expect: empty")
    [(severity, message)] = _item_findings(tmp_path, body, ["plugins/x/a.py"], check=80)
    assert severity == "WARNING"
    assert "item BB-0001-01-PROC-Sample asserts an empty reading on 'plugins/x/a.py'" in message


def test_item_empty_gate_with_its_control_is_silent(tmp_path):
    body = _item(f"{STATUS}plugins/x/a.py\n# expect: empty\n{CONTROL}")
    assert _item_findings(tmp_path, body, ["plugins/x/a.py"], check=80) == []


def test_item_control_continued_with_a_backslash_counts(tmp_path):
    body = _item(f"{STATUS}plugins/x/a.py\n# expect: empty\n{STATUS}plugins/x/a.py \\\n  plugins/x/known.py")
    assert _item_findings(tmp_path, body, ["plugins/x/a.py"], check=80) == []


def test_item_continued_gate_keeps_its_first_line_number(tmp_path):
    body = _item(f"{STATUS}plugins/x/a.py \\\n  plugins/x/b.py\n# expect: empty")
    [finding] = [f for f in ownset_module.item_findings(body, [], tmp_path, tmp_path / "BB-0001-01-PROC-Sample.md")
                 if f["check"] == 80]
    assert body.split("\n")[finding["line"] - 1].startswith(STATUS)
    assert "'plugins/x/a.py', 'plugins/x/b.py'" in finding["message"]


def test_each_check_is_registered_once():
    for check in ownset_module.CHECKS:
        assert lint_module.CHECK_REGISTRY.count(check) == 1, check.__name__
