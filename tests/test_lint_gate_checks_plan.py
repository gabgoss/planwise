"""Tests for the plan-level lint checks in ``lint_gate_checks_plan``.

Each check gets a known-bad plan tree that must produce a finding naming its
check number, and a positive plan tree that must produce none for it. Every
tree is built under ``tmp_path``, so no fixture under
``tests/fixtures/verification_gates`` changes. Sprint and session folder
names are generated from a number, the shape a plan scaffold writes.
"""

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import lint_gate_checks_plan as plan_module
import lint_verification_gates as lint_module
from lint_verification_gates import lint_plan
from scaffold_render import extract_body


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as handle:
        handle.write(text)
    return path


def _sprint(number: int, name: str) -> str:
    return f"Sprint-{number:02d}-{name}"


def _session(number: int, name: str) -> str:
    return f"Session-{number:02d}-{name}"


def _found(plan_root: Path, check: int) -> list:
    return [
        (f["check"], f["severity"], f["file"], f["line"])
        for f in lint_plan(plan_root, execute=False)
        if f["check"] == check
    ]


def _task(title: str, output: str, after_lines=(), body: str = "") -> str:
    fence = "".join(f"> {line}\n" for line in after_lines)
    text = f"# Task: {title}\n\n**Output:** {output}\n\n{body}"
    if after_lines:
        text += (
            "## Verification Commands\n\n"
            "> [!verify] Before / After Commands\n"
            "> **After:** *(runner)*\n"
            "> ```bash\n" + fence + "> ```\n"
        )
    return text


# ---------------------------------------------------------------------------
# Check 26 -- anchor branch count
# ---------------------------------------------------------------------------

_ANCHOR_HEAD = (
    "# Sprint Signoff\n\n## Mechanical Anchor Checks\n\n"
    "| # | Exit Criterion | Mechanical Anchor | Branches | Result |\n"
    "|---|---|---|---|---|\n"
)


def test_check26_fires_when_listed_outcomes_carry_no_count(tmp_path):
    _write(tmp_path / "Sprint-Signoff.md", _ANCHOR_HEAD + (
        "| 6 | drift resolved | PASS when the report records `repoint`, `route`, or "
        "`CLOSED-NO-ACTION` | n/a | {PASS / FAIL} |\n"
    ))
    assert _found(tmp_path, 26) == [(26, "WARNING", "Sprint-Signoff.md", 7)]


def test_check26_fires_when_stated_count_differs(tmp_path):
    _write(tmp_path / "Sprint-Signoff.md", _ANCHOR_HEAD + (
        "| 6 | drift resolved | PASS when the report records `repoint` or `route` "
        "(3 branches) | n/a | {PASS / FAIL} |\n"
    ))
    assert _found(tmp_path, 26) == [(26, "WARNING", "Sprint-Signoff.md", 7)]


def test_check26_silent_when_count_matches_listed_outcomes(tmp_path):
    _write(tmp_path / "Sprint-Signoff.md", _ANCHOR_HEAD + (
        "| 6 | drift resolved | PASS when the report records `repoint`, `route`, or "
        "`CLOSED-NO-ACTION` (3 branches -- matches task step 4) | 3/3 | {PASS / FAIL} |\n"
        "| 7 | drift resolved | the report records `repoint` or `route` | 2/2 | {PASS / FAIL} |\n"
        "| 8 | headings | each section is named under `## A` or `## B` | 1/1 | {PASS / FAIL} |\n"
    ))
    assert _found(tmp_path, 26) == []


# ---------------------------------------------------------------------------
# Check 27 -- anchor path outside the declared cwd
# ---------------------------------------------------------------------------


def _cwd_tree(tmp_path: Path, anchor: str, declared: str = "repo/") -> Path:
    _write(tmp_path / "repo" / "scripts" / "tool.py", "")
    plan = tmp_path / "plan"
    _write(plan / "Sprint-Signoff.md", (
        "# Sprint Signoff\n\n## Mechanical Anchor Checks\n\n"
        f"Run all anchors from `{declared}`.\n\n"
        "| # | Criterion | Mechanical Anchor | Result |\n"
        "|---|---|---|---|\n"
        f"| 2 | report exists | {anchor} | PASS / FAIL |\n"
    ))
    return plan


def test_check27_fires_on_a_plan_relative_path_under_a_repo_cwd(tmp_path):
    plan = _cwd_tree(tmp_path, "`test -f Outputs/Report.md`")
    assert _found(plan, 27) == [(27, "WARNING", "Sprint-Signoff.md", 9)]


def test_check27_silent_when_paths_resolve_from_the_declared_cwd(tmp_path):
    plan = _cwd_tree(tmp_path, "`test -f scripts/tool.py`; `test -f scripts/new_tool.py`")
    assert _found(plan, 27) == []


def test_check27_uncertain_when_the_declared_cwd_does_not_resolve(tmp_path):
    plan = _cwd_tree(tmp_path, "`test -f Outputs/Report.md`", declared="{repo}/")
    assert _found(plan, 27) == [(27, "UNCERTAIN", "Sprint-Signoff.md", 5)]


def test_check27_resolves_a_git_C_pathspec_from_the_C_directory(tmp_path):
    _write(tmp_path / "repo" / "sub" / "lib" / "b.py", "")
    plan = _cwd_tree(tmp_path, "`git -C sub diff -- lib/b.py`")
    assert _found(plan, 27) == []


def test_check27_fires_on_a_git_C_pathspec_missing_under_the_C_directory(tmp_path):
    # scripts/ exists at the cwd and not under sub/, so only the -C base can flag it.
    _write(tmp_path / "repo" / "sub" / "lib" / "b.py", "")
    plan = _cwd_tree(tmp_path, "`git -C sub diff -- scripts/tool.py`")
    assert _found(plan, 27) == [(27, "WARNING", "Sprint-Signoff.md", 9)]


# ---- Checks 26 and 27 on a table whose rows name their folder and their expected value


def _row_table(tmp_path: Path, *rows, lead: str = "") -> Path:
    """A Signoff whose first anchor row stands on line 7, or on line 9 below a `lead` sentence."""
    _write(tmp_path / "repo" / "scripts" / "tool.py", "")
    plan = tmp_path / "plan"
    _write(plan / "Sprint-Signoff.md", "# Sprint Signoff\n\n## Mechanical Anchor Checks\n\n" + lead + (
        "| # | Exit Criterion | Mechanical Anchor | Folder | Expect | Branches | Result |\n|---|---|---|---|---|---|---|\n"
    ) + "".join(f"| 1 | done | {row} | not run |\n" for row in rows))
    return plan


@pytest.mark.parametrize(("expect", "branches", "found"), [
    ("`repoint`, `route`, or `CLOSED`", "2/3", True), ("exit `0` or `1`", "1/1", True),
    ("the report reads `repoint` or `route`", "1/2", True), ("`repoint`, `route`, or `CLOSED`", "3/3", False),
    ("named under `## A` or `## B`", "1/1", False), ("≥ 1", "2/2", False)])
def test_check26_reads_the_outcomes_of_the_expect_cell(tmp_path, expect, branches, found):
    plan = _row_table(tmp_path, f"`type a.md` | `repo` | {expect} | {branches}")
    assert _found(plan, 26) == ([(26, "WARNING", "Sprint-Signoff.md", 7)] if found else [])


def test_check27_resolves_each_path_from_the_folder_of_its_row(tmp_path):
    (tmp_path / ".git").mkdir()
    plan = _row_table(tmp_path, "`test -f src/a.md` | `repo` | present | 1/1", "`test -f scripts/tool.py` | repo/ | present | 1/1",
                      "`test -f repo/scripts/tool.py` | `.` | present | 1/1", "`test -f scripts/tool.py` | `.` | present | 1/1")
    assert _found(plan, 27) == [(27, "WARNING", "Sprint-Signoff.md", line) for line in (7, 10)]


def test_check27_names_an_unknown_folder_once_and_only_beside_a_path(tmp_path):
    plan = _row_table(tmp_path, "`grep -c x {file}` | `{folder}` | 1 | 1/1", *["`test -f src/a.md` | `gone` | present | 1/1"] * 2)
    assert _found(plan, 27) == [(27, "UNCERTAIN", "Sprint-Signoff.md", 8)]


def test_check27_reads_the_sentence_for_a_row_with_no_folder(tmp_path):
    rows = ("`test -f src/a.md` | - | present | 1/1", "`test -f repo/scripts/tool.py` | `../` | present | 1/1")
    assert _found(_row_table(tmp_path, *rows), 27) == []
    plan = _row_table(tmp_path, *rows, lead="Run all anchors from `repo/`.\n\n")
    assert _found(plan, 27) == [(27, "WARNING", "Sprint-Signoff.md", 9)]


def _anchor_table(tmp_path, header, *rows):
    _write(tmp_path / "repo" / "scripts" / "tool.py", "")
    plan = tmp_path / "plan"
    names = [name.strip() for name in header.split("|")]
    _write(plan / "Sprint-Signoff.md", "# Sprint Signoff\n\n## Mechanical Anchor Checks\n\n"
           f"| {header} |\n{'|---' * len(names)}|\n" + "".join(f"| {row} |\n" for row in rows))
    return plan


@pytest.mark.parametrize("header", [
    "Mechanical Anchor (run from `repo/`, not the plan folder)", "Mechanical Anchor (cwd: `repo/`)"])
def test_check27_takes_no_anchor_column_for_the_folder(tmp_path, header):
    plan = _anchor_table(tmp_path, header, "`test -f src/a.md`", "`test -f scripts/tool.py`")
    assert _found(plan, 27) == [(27, "WARNING", "Sprint-Signoff.md", 7)]


@pytest.mark.parametrize(("name", "reads"), [
    ("Folder", True), ("`folder`", True), ("**FOLDER**", True), ("Folders", False), ("Sub-folder", False), ("Folder note", False)])
def test_check27_reads_only_a_column_with_the_header_folder(tmp_path, name, reads):
    plan = _anchor_table(tmp_path, f"Mechanical Anchor (cwd: `repo/`) | {name}", "`test -f repo/scripts/tool.py` | `../`", "`test -f src/a.md` | `../`")
    assert _found(plan, 27) == [(27, "WARNING", "Sprint-Signoff.md", line) for line in ((8,) if reads else (7, 8))]


@pytest.mark.parametrize(("name", "found"), [("Expect", True), ("`EXPECT`", True), ("Expect note", False), ("What we expected", False)])
def test_check26_reads_only_a_column_with_the_header_expect(tmp_path, name, found):
    plan = _anchor_table(tmp_path, f"Mechanical Anchor | {name}", "`type a.md` | `repoint`, `route`, or `CLOSED`")
    assert _found(plan, 26) == ([(26, "WARNING", "Sprint-Signoff.md", 7)] if found else [])


# ---------------------------------------------------------------------------
# Check 28 -- a file count over a sibling task's Output
# ---------------------------------------------------------------------------

_COUNT_GATE = "git -C repo diff --name-only $ABC_S01_BASE -- src/a.py src/b.py | wc -l   # 2"


def test_check28_fires_when_a_sibling_writes_a_counted_file(tmp_path):
    session = tmp_path / _session(1, "Work")
    _write(session / "ABC-01-01-Task.md", _task("A", "`src/a.py`, `src/b.py`", [_COUNT_GATE]))
    _write(session / "ABC-01-02-Task.md", _task("B", "`repo/src/b.py` (the helper only)"))
    found = _found(tmp_path, 28)
    assert [(c, s) for c, s, _, _ in found] == [(28, "ERROR")]
    assert found[0][2].endswith("ABC-01-01-Task.md")


def test_check28_silent_for_other_sessions_inequalities_and_excludes(tmp_path):
    first = tmp_path / _session(1, "Work")
    second = tmp_path / _session(2, "Later")
    _write(first / "ABC-01-01-Task.md", _task("A", "`src/a.py`, `src/b.py`", [
        _COUNT_GATE,
        "git -C repo diff --name-only $ABC_S01_BASE -- src/a.py src/c.py | wc -l   # >= 1",
        "git -C repo diff --name-only $ABC_S01_BASE -- src ':(exclude)src/d.py' | wc -l   # 2",
    ]))
    _write(first / "ABC-01-02-Task.md", _task("D", "`src/d.py`"))
    _write(second / "ABC-02-01-Task.md", _task("B", "`src/b.py`, `src/c.py`"))
    assert _found(tmp_path, 28) == []


def _sibling_count_findings(tmp_path: Path, pathspec: str, sibling_output: str) -> list:
    """One session: task A counts ``pathspec`` (no ``-C``, so both sides are
    relative to the same root); task B's Output is ``sibling_output``."""
    session = tmp_path / _session(1, "Work")
    gate = f"git diff --name-only $ABC_S01_BASE -- {pathspec} | wc -l   # 1"
    _write(session / "ABC-01-01-Task.md", _task("A", "`Outputs/A.md`", [gate]))
    _write(session / "ABC-01-02-Task.md", _task("B", f"`{sibling_output}`"))
    return [(c, s) for c, s, _, _ in _found(tmp_path, 28)]


def test_check28_short_directory_pathspec_does_not_match_a_middle_segment(tmp_path):
    assert _sibling_count_findings(tmp_path, "tests", "plugins/x/tests/foo.py") == []


def test_check28_bare_file_pathspec_does_not_match_a_path_suffix(tmp_path):
    assert _sibling_count_findings(tmp_path, "a.py", "other/dir/a.py") == []


def test_check28_directory_pathspec_covers_a_file_under_it(tmp_path):
    assert _sibling_count_findings(tmp_path, "plugins/x/tests", "plugins/x/tests/foo.py") == [(28, "ERROR")]


def test_check28_identical_path_matches(tmp_path):
    assert _sibling_count_findings(tmp_path, "plugins/x/tests/foo.py", "plugins/x/tests/foo.py") == [(28, "ERROR")]


def test_check28_reads_a_directory_operand_written_without_a_double_dash(tmp_path):
    session = tmp_path / _session(1, "Work")
    gate = "git -C repo diff --name-only src/ | wc -l   # 1"
    _write(session / "ABC-01-01-Task.md", _task("A", "`Outputs/A.md`", [gate]))
    _write(session / "ABC-01-02-Task.md", _task("B", "`src/a.py`"))
    assert [(c, s) for c, s, _, _ in _found(tmp_path, 28)] == [(28, "ERROR")]


def test_check28_reads_the_whole_tree_dot_operand(tmp_path, subtests):
    for name, gate, sibling in (
        ("bare", "git diff --name-only . | wc -l   # 1", "`src/a.py`"),
        ("scoped", "git diff --name-only $ABC_S01_BASE -- . | wc -l   # 1", "`src/a.py`"),
        ("git_C", "git -C repo diff --name-only . | wc -l   # 1", "`repo/src/a.py`"),
        ("git_C_dot_slash", "git -C repo diff --name-only ./ | wc -l   # 1", "`repo/src/a.py`"),
    ):
        with subtests.test(name=name):
            with_dot = tmp_path / name / _session(1, "Work")
            _write(with_dot / "ABC-01-01-Task.md", _task("A", "`Outputs/A.md`", [gate]))
            _write(with_dot / "ABC-01-02-Task.md", _task("B", sibling))
            assert [(c, s) for c, s, _, _ in _found(tmp_path / name, 28)] == [(28, "ERROR")]


def test_check28_git_C_dot_does_not_cover_an_output_outside_the_repo(tmp_path):
    session = tmp_path / _session(1, "Work")
    gate = "git -C cloned-repos/planwise diff --name-only . | wc -l   # 1"
    _write(session / "ABC-01-01-Task.md", _task("A", "`Outputs/A.md`", [gate]))
    _write(session / "ABC-01-02-Task.md", _task("B", "`Outputs/B.md`"))
    assert _found(tmp_path, 28) == []


# A frozen copy of a session-sweep gate as existing plans hold it. It follows no live rule text.
_BATTERY_3B = [
    (
        "#    3b. SESSION SWEEP "
        "(a closing task that legitimately owns the whole session's diff):"
    ),
    (
        "git -C cloned-repos/planwise diff --name-only plugins/planwise/ | wc -l"
        "                       # MUST equal the SESSION's edited-file count"
    ),
]


def test_check28_skips_the_identifier_battery_form_3b_in_the_last_task(tmp_path, subtests):
    for name, gates in {
        "as written": _BATTERY_3B,
        "label above only": [_BATTERY_3B[0], "git -C cloned-repos/planwise diff --name-only plugins/planwise/ | wc -l   # 3"],
    }.items():
        with subtests.test(name=name):
            session = tmp_path / name.replace(" ", "_") / _session(1, "Work")
            _write(session / "ABC-01-01-Task.md", _task("01", "`plugins/planwise/handlers/x.md`"))
            _write(session / "ABC-01-02-Task.md", _task("02", "`Outputs/Sweep.md`", gates))
            assert _found(tmp_path / name.replace(" ", "_"), 28) == []


_UNION_PATHS = "src/a.py src/b.py src/c.py src/d.py"


def _union_gate(note: str) -> str:
    return (
        "{ git diff --name-only $ABC_S01_BASE -- " + _UNION_PATHS + "; "
        "git ls-files --others --exclude-standard -- " + _UNION_PATHS + "; } | sort -u | wc -l   # " + note
    )


def test_check28_reads_the_union_form_and_fires_on_a_sibling_owned_path(tmp_path):
    session = tmp_path / _session(1, "Work")
    _write(session / "ABC-01-01-Task.md", _task("A", "`src/a.py`", [_union_gate("4")]))
    _write(session / "ABC-01-02-Task.md", _task("B", "`src/b.py`"))
    found = _found(tmp_path, 28)
    assert [(c, s) for c, s, _, _ in found] == [(28, "ERROR")]
    assert found[0][2].endswith("ABC-01-01-Task.md")


_SWEEP_GATE = "git diff --name-only $ABC_S01_BASE -- src | wc -l   # session sweep: MUST equal 2"


def _sweep_session(tmp_path: Path, gate_task: str) -> None:
    """One session of three tasks: 01 writes src/a.py, 02 writes src/b.py and
    03 writes the sweep record. ``gate_task`` ("01" or "03") carries the
    repo-wide count marked with the ``session sweep`` note. The folder also
    holds a Recovery file, which sorts after every task file by name and is
    not a task, so "last" must be read over task files only."""
    session = tmp_path / _session(1, "Work")
    outputs = {"01": "`src/a.py`", "02": "`src/b.py`", "03": "`Outputs/Sweep.md`"}
    for number, output in outputs.items():
        gates = [_SWEEP_GATE] if number == gate_task else []
        _write(session / f"ABC-01-{number}-Task.md", _task(number, output, gates))
    _write(session / "ABC-01-Recovery.md", "# Recovery: ABC Session 01\n\n**Status:** IN_PROGRESS\n")


def test_check28_skips_a_session_sweep_gate_in_the_last_task(tmp_path):
    _sweep_session(tmp_path, "03")
    assert _found(tmp_path, 28) == []


def test_check28_fires_on_a_session_sweep_note_outside_the_last_task(tmp_path):
    _sweep_session(tmp_path, "01")
    found = [f for f in lint_plan(tmp_path, execute=False) if f["check"] == 28]
    assert [(f["check"], f["severity"]) for f in found] == [(28, "ERROR")]
    assert found[0]["file"].endswith("ABC-01-01-Task.md")
    assert "last task file of the session folder" in found[0]["message"]


def test_check28_reads_the_sweep_note_as_a_phrase_not_two_words(tmp_path):
    # "session" and "sweep" apart are not the note, so the last task still fires.
    session = tmp_path / _session(1, "Work")
    gate = "git diff --name-only $ABC_S01_BASE -- src | wc -l   # this session's sweep: 2"
    _write(session / "ABC-01-01-Task.md", _task("01", "`src/a.py`"))
    _write(session / "ABC-01-02-Task.md", _task("02", "`Outputs/Sweep.md`", [gate]))
    assert [(c, s) for c, s, _, _ in _found(tmp_path, 28)] == [(28, "ERROR")]


# ---------------------------------------------------------------------------
# Check 55 -- a count expectation above the pathspecs it counts
# ---------------------------------------------------------------------------


def _count_expect_findings(tmp_path: Path, gate: str) -> list:
    session = tmp_path / _session(1, "Work")
    _write(session / "ABC-01-01-Task.md", _task("A", "`src/a.py`", [gate]))
    return [(c, s) for c, s, _, _ in _found(tmp_path, 55)]


def test_check55_fires_on_the_union_gate_that_expects_more_than_its_four_paths(tmp_path):
    assert _count_expect_findings(tmp_path, _union_gate("expect 5")) == [(55, "ERROR")]


def test_check55_fires_on_the_plain_name_only_form(tmp_path):
    gate = "git diff --name-only $ABC_S01_BASE -- src/a.py src/b.py | wc -l   # MUST equal 3"
    assert _count_expect_findings(tmp_path, gate) == [(55, "ERROR")]


def test_check55_silent_when_the_expectation_equals_the_path_count(tmp_path):
    assert _count_expect_findings(tmp_path, _union_gate("expect 4")) == []


def test_check55_silent_when_a_pathspec_has_no_computable_bound(tmp_path):
    for spec in ("src", "src/", "'src/*.py' src/a.py", "<ABC_FILES> src/a.py", ".", "src/a.py ':(exclude)src/b.py' src"):
        gate = f"git diff --name-only $ABC_S01_BASE -- {spec} | wc -l   # expect 9"
        assert _count_expect_findings(tmp_path, gate) == [], spec


def test_check55_silent_for_an_inequality_and_a_note_with_no_count(tmp_path):
    for note in (">= 9", "at least 9", "all changed files"):
        gate = f"git diff --name-only $ABC_S01_BASE -- src/a.py | wc -l   # {note}"
        assert _count_expect_findings(tmp_path, gate) == [], note


def test_check55_counts_a_repeated_path_once(tmp_path):
    gate = "git diff --name-only $ABC_S01_BASE -- src/a.py src/a.py | wc -l   # expect 2"
    assert _count_expect_findings(tmp_path, gate) == [(55, "ERROR")]


def test_check55_silent_on_a_directory_operand_without_a_double_dash(tmp_path):
    for operand in ("src/", "."):
        gate = f"git diff --name-only {operand} | wc -l   # expect 9"
        assert _count_expect_findings(tmp_path, gate) == [], operand


# ---------------------------------------------------------------------------
# Check 29 -- the sprint base is pinned
# ---------------------------------------------------------------------------

_SCOPED_GATE = "git -C repo diff --name-only <ABC_S01_SESSION_BASE> -- src/a.py | wc -l   # 1"


def _sprint_tree(tmp_path: Path, pin_in_orchestration: bool, recovery: str = "") -> Path:
    session = tmp_path / _sprint(1, "Demo") / _session(1, "Work")
    orchestration = "# Session Orchestration\n\n"
    if pin_in_orchestration:
        orchestration += (
            "```bash\n"
            "git -C repo status --porcelain -- src          # MUST be empty\n"
            "git -C repo rev-parse HEAD                     # -> ABC_S01_SESSION_BASE\n"
            "```\n"
        )
    _write(session / "ABC-S01-01-Orchestration.md", orchestration)
    _write(session / "ABC-S01-01-01-Preflight.md", _task(
        "Preflight", "`Outputs/ABC-S01-01-01-Preflight.md`",
        body=("Record `ABC_S01_BASE` behind the clean-scope check.\n\n```bash\n"
              "git -C repo status --porcelain -- src\n```\n\n") if pin_in_orchestration else "",
    ))
    _write(session / "ABC-S01-01-02-Edit.md", _task(
        "Edit", "`repo/src/a.py`, `Outputs/ABC-S01-01-02-Edit.md`", [_SCOPED_GATE],
        body="Sprint gate: `git -C repo diff $ABC_S01_BASE -- src`\n\n",
    ))
    if recovery:
        _write(session / "ABC-S01-01-Recovery.md", recovery)
    return tmp_path


def test_check29_fires_when_no_task_pins_and_no_recovery_records(tmp_path):
    plan = _sprint_tree(tmp_path, pin_in_orchestration=False, recovery="# Recovery\n\nnothing yet\n")
    found = _found(plan, 29)
    assert sorted((c, s) for c, s, _, _ in found) == [(29, "ERROR"), (29, "ERROR")]
    assert all(f[2].endswith("ABC-S01-01-02-Edit.md") for f in found)


def test_check29_silent_when_pinned_behind_a_status_gate(tmp_path):
    plan = _sprint_tree(tmp_path, pin_in_orchestration=True)
    assert _found(plan, 29) == []


def test_check29_silent_when_recovery_records_the_values(tmp_path):
    plan = _sprint_tree(tmp_path, pin_in_orchestration=False, recovery=(
        "# Recovery\n\n- `ABC_S01_BASE` = `0123456789abcdef0123456789abcdef01234567`\n"
        "- `ABC_S01_SESSION_BASE` = `89abcde`\n"
    ))
    assert _found(plan, 29) == []


def _check29_messages(plan: Path) -> list:
    return [f["message"] for f in lint_plan(plan, execute=False) if f["check"] == 29]


def test_check29_fix_text_types_the_sha(tmp_path):
    plan = _sprint_tree(tmp_path / "with-dir", pin_in_orchestration=False)
    messages = _check29_messages(plan)
    assert len(messages) == 2, messages
    for message in messages:
        assert 'Run "git -C repo rev-parse HEAD"' in message
        assert "=<the printed SHA>" in message
        assert "$(" not in message

    bare = _sprint_tree(tmp_path / "no-dir", pin_in_orchestration=False)
    task = next(bare.rglob("*-Edit.md"))
    _write(task, task.read_text(encoding="utf-8").replace("git -C repo ", "git "))
    messages = _check29_messages(bare)
    assert len(messages) == 2, messages
    for message in messages:
        assert 'Run "git rev-parse HEAD"' in message


@pytest.mark.parametrize(
    ("line", "git_dir"),
    [
        ("Sprint gate: `git -C repo diff $ABC_S01_BASE -- src`", "repo"),
        ("Compare the git diff with `git -C repo diff $ABC_S01_BASE`", "repo"),
        ("git -C <repo> diff --stat $ABC_S01_BASE -- a.py   # one file", "<repo>"),
        ("git -C a -C b diff $ABC_S01_BASE", "a/b"),
        ('git -C "my repo" diff $ABC_S01_BASE', "'my repo'"),
        ('git -C "$ROOT/my repo" diff $ABC_S01_BASE', '"$ROOT/my repo"'),
        (r"git -C C:\work\repo diff $ABC_S01_BASE", "C:/work/repo"),
        ("git -C x diff $XYZ_BASE && git -C y diff $ABC_S01_BASE", "y"),
        ("{ git -C repo diff $ABC_S01_BASE; } | wc -l", "repo"),
        ("git diff $ABC_S01_BASE", None),
        ("- Fixes note #3: `git -C repo diff $ABC_S01_BASE -- a.py` is empty", "repo"),
    ],
)
def test_check29_reads_the_git_dir_of_the_diff_command(line, git_dir):
    assert plan_module._diff_git_dir(line, "ABC_S01_BASE") == git_dir


@pytest.mark.parametrize(
    ("command", "git_dir"),
    [
        ("git -C other diff --name-only $BASE_X; git -C repo diff $BASE -- a", "repo"),
        ("git diff $BASE -- a", None),
        ("git -C a -C b diff $BASE -- a", "a/b"),
        ('git -C "my repo" diff "$BASE" -- a', "'my repo'"),
        ('git -C "$ROOT/my repo" diff "$BASE" -- a', '"$ROOT/my repo"'),
        (r"git -C C:\work\repo diff $BASE -- a", "C:/work/repo"),
        ("git -C <repo> diff --stat $BASE -- a", "<repo>"),
    ],
)
def test_check29_reads_the_git_dir_of_a_slot_diff(command, git_dir):
    assert [found[-1] for found in plan_module._slot_diffs([f"`{command}`"])] == [git_dir]


_ORCHESTRATION_TEMPLATE = SCRIPTS.parent / "templates" / "orchestration.md"


def _template_session(tmp_path: Path, *gates: str, criterion: str = "") -> Path:
    """One session whose Orchestration is the shipped template's body, as the
    plan builder reads it, with its name tokens filled, and one task that runs
    ``gates``."""
    text = extract_body(str(_ORCHESTRATION_TEMPLATE))
    for token, value in (("{Abbrev}", "ABC"), ("{XX}", "01"), ("{YY}", "01")):
        text = text.replace(token, value)
    handover = [line for line in text.splitlines() if line.startswith("Base commit:")]
    assert len(handover) == 1, handover
    assert "ABC_S01_BASE=" in handover[0]
    session = tmp_path / _sprint(1, "Demo") / _session(1, "Work")
    _write(session / "ABC-S01-01-Orchestration.md", text)
    _write(session / "ABC-S01-01-01-Edit.md", _task(
        "Edit", "`repo/src/a.py`", gates,
        body=f"## Success Criteria\n\n- [ ] {criterion}\n\n" if criterion else "",
    ))
    return tmp_path


def test_check29_silent_on_the_template_base_line_when_no_gate_runs_git_diff(tmp_path):
    plan = _template_session(
        tmp_path, "python -m pytest -q   # 1 passed", criterion="No gate runs `git diff`.",
    )
    assert _found(plan, 29) == []


@pytest.mark.parametrize("base", ["<base-sha>", "$BASE", "{base_sha}"])
def test_check29_fires_on_a_base_slot_that_the_template_line_names(tmp_path, base):
    plan = _template_session(tmp_path, f"git -C repo diff {base} -- src/a.py | grep -c x   # 1")
    found = _found(plan, 29)
    assert [(c, s) for c, s, _, _ in found] == [(29, "ERROR")]
    assert found[0][2].endswith("ABC-S01-01-01-Edit.md")
    message = _check29_messages(plan)[0]
    assert "diffs against ABC_S01_BASE" in message
    assert 'Run "git -C repo rev-parse HEAD"' in message


def test_check29_reads_a_base_slot_in_success_criteria(tmp_path):
    plan = _template_session(
        tmp_path, criterion="`git -C repo diff <base-sha> -- src/a.py` prints one hunk.",
    )
    found = _found(plan, 29)
    assert len(found) == 1, found
    assert found[0][2].endswith("ABC-S01-01-01-Edit.md")


def test_check29_silent_on_a_base_slot_that_recovery_records(tmp_path):
    plan = _template_session(tmp_path, "git -C repo diff <base-sha> -- src/a.py | grep -c x   # 1")
    _write(
        plan / _sprint(1, "Demo") / _session(1, "Work") / "ABC-S01-01-Recovery.md",
        "# Recovery\n\n- `ABC_S01_BASE` = `89abcde`\n",
    )
    assert _found(plan, 29) == []


def test_check29_template_line_names_no_base_for_another_diff(tmp_path, subtests):
    gates = (
        "git diff --no-index <base-sha> b.txt",
        "git -C repo diff HEAD -- src/a.py",
        "git -C repo diff 0123456789abcdef -- src/a.py",
        "git -C repo diff $ABC_SERIES_BASE -- src/a.py",
    )
    for number, gate in enumerate(gates):
        with subtests.test(gate=gate):
            assert _found(_template_session(tmp_path / str(number), gate), 29) == []


_SLOT_DIFF = "git -C repo diff <base-sha> -- src/a.py"


def test_check29_closes_a_fence_at_its_own_quote_level():
    lines = [
        "```markdown", "> ```bash", f"> {_SLOT_DIFF}", "> ```", _SLOT_DIFF, "```",
        "> ```bash", f"> {_SLOT_DIFF} \\", f"Prose, then `{_SLOT_DIFF}`.",
        "```bash", "git status \\", "```", "```bash", _SLOT_DIFF, "```",
    ]
    assert [number for number, *_ in plan_module._slot_diffs(lines)] == [8, 9, 14]
    assert plan_module._slot_diffs(plan_module._lines(_ORCHESTRATION_TEMPLATE)) == []


@pytest.mark.parametrize("gate", [
    f'test -z "$({_SLOT_DIFF})"',
    "! git -C repo diff --quiet <base-sha> -- src/a.py",
    f"{_SLOT_DIFF} | grep -c 20261229   # 1",
    f"git -C other diff HEAD -- x && {_SLOT_DIFF}",
    "{ git -C repo diff --name-only <base-sha> -- src/a.py; git -C repo ls-files -o -- src/a.py; } | sort -u | wc -l",
    "git -C repo diff <base-sha>..HEAD -- src/a.py",
    "BASE=<sha>; git -C repo diff $BASE -- src/a.py",
    "BASE=$(git -C repo rev-parse HEAD); git -C repo diff $BASE -- src/a.py",
    "git -C repo diff <base-sha> -- <repo>/src/a.py {plugin_root}/b.py",
    f"{_SLOT_DIFF}   # never empty",
    "git -C repo diff <base sha> -- src/a.py",
    "git -C repo diff <sprint base>...HEAD -- src/a.py",
    "git -C repo diff <base-commit-sha> -- src/a.py",
    "git -C repo diff --name-only <Base commit value> HEAD -- src/a.py",
    'git -C repo diff "${BASE:?unset}" -- src/a.py',
    f"{_SLOT_DIFF} | grep -c '^+.* # noqa'",
    f"{_SLOT_DIFF} | grep -c 'WRONG'",
    "git -C repo diff --name-only <base-sha> | wc -l",
    "git -C repo diff <base-sha> src/a.py",
])
def test_check29_reads_a_slot_diff_in_every_command_form(tmp_path, gate, subtests):
    for place, plan in (
        ("gate", _template_session(tmp_path / "gate", gate)),
        ("criterion", _template_session(tmp_path / "criterion", criterion=f"`{gate}` holds.")),
    ):
        with subtests.test(place=place):
            messages = _check29_messages(plan)
            assert len(messages) == 1, messages
            assert "diffs against ABC_S01_BASE" in messages[0]
            assert 'Run "git -C repo rev-parse HEAD"' in messages[0]


def test_check29_joins_a_slot_diff_split_over_two_lines(tmp_path):
    plan = _template_session(tmp_path, "git -C repo diff \\", "  <base-sha> -- src/a.py")
    assert len(_found(plan, 29)) == 1


@pytest.mark.parametrize("name", ["ABC-S01-01-01-Edit.md", "ABC-S01-01-Orchestration.md", "ABC-S01-Signoff.md"])
@pytest.mark.parametrize("step", [
    f"1. Run `{_SLOT_DIFF}`.\n",
    f"- Files the task never touched: `{_SLOT_DIFF}` is empty.\n",
    f"```bash\n{_SLOT_DIFF}\n```\n",
    f"```console\n$ {_SLOT_DIFF}\n```\n",
])
def test_check29_reads_a_slot_diff_in_every_plan_file(tmp_path, name, step):
    plan = _template_session(tmp_path)
    sprint = plan / _sprint(1, "Demo")
    path = sprint / name if "Signoff" in name else sprint / _session(1, "Work") / name
    text = path.read_text(encoding="utf-8") if path.exists() else "# Sprint Signoff\n"
    _write(path, f"{text}\n## Execution Steps\n\n{step}")
    found = _found(plan, 29)
    assert len(found) == 1, found
    assert found[0][2].endswith(name)


def test_check29_silent_on_a_slot_diff_that_needs_no_pin(tmp_path, subtests):
    bodies = {
        "a series base": "1. Run `git -C repo diff <series-base-sha> -- src/a.py`.",
        "a file name": "1. Run `git -C repo diff HEAD DATABASE.md`.",
        "a base the file sets": "```bash\nBASE=5b53607\ngit -C repo diff $BASE -- src/a.py\n```",
        "a described gate": "- Write each gate as `git -C repo diff <base-sha> -- <paths>`.",
        "a described gate with a space": "- Write each gate as `git -C repo diff <base-sha> -- <write paths>`.",
        "a described gate in a table": "| `git -C repo diff <base-sha> -- <paths> \\| wc -l` | the count |",
        "a bold prohibition": "- **Do not** run `git diff $BASE -- src`.",
        "gate on": "- Do not gate on `git diff $BASE -- src`.",
        "instead of": "- Type the commit id instead of `git diff $BASE -- src`.",
        "a WRONG label": "- **WRONG:** `git diff $BASE -- src`.",
        "a comment": "```bash\npython -m pytest -q   # not git diff <base-sha> -- src\n```",
        "prose in a fence": "```\nEach later git diff against <base-sha> reads the pinned tree.\n```",
        "a mention": "A `git diff {base}` listing reads every commit after the base.",
        "never write": "- Never write `git diff $BASE -- src`.",
        "NEVER run": "- NEVER run `git diff $BASE -- src`.",
        "do not run": "- Do not run `git diff $BASE -- src`.",
        "a forbidden list": "- Never write `pytest src` or `git diff $BASE -- src`.",
        "console output": "```console\n$ make check\nhint: git diff <base-sha> -- a.py\n```",
        "an exemplar": f"WRONG -- it reads the whole folder:\n\n```bash\n{_SLOT_DIFF}\n```",
        "plain prose": "Each later git diff against <base-sha> reads the pinned tree.",
    }
    for number, (label, body) in enumerate(bodies.items()):
        plan = _template_session(tmp_path / str(number))
        task = next(plan.rglob("*-Edit.md"))
        _write(task, f"{task.read_text(encoding='utf-8')}\n## Execution Steps\n\n{body}\n")
        with subtests.test(label=label):
            assert _found(plan, 29) == []


def test_check29_does_not_read_a_slot_diff_in_an_execution_input(tmp_path):
    plan = _template_session(tmp_path)
    text = f"# Execution Input\n\nThe old gate was `{_SLOT_DIFF}`.\n"
    _write(plan / _sprint(1, "Demo") / "ABC-S01-Execution-Input.md", text)
    assert _found(plan, 29) == []
    _write(plan / _sprint(1, "Demo") / "ABC-S01-Sprint-Plan.md", text)
    assert len(_found(plan, 29)) == 1


@pytest.mark.parametrize("name", ["ABC-S01-01-03-Check.md", "ABC-S01-Sprint-Signoff.md"])
def test_check29_wants_a_handed_out_base_before_the_first_repo_edit(tmp_path, name):
    pin = "Record `ABC_S01_BASE` behind this check.\n\n```bash\ngit -C repo status --porcelain -- src\n```\n"
    for late in (True, False):
        plan = _template_session(tmp_path / str(late))
        session = plan / _sprint(1, "Demo") / _session(1, "Work")
        pinned = "ABC-S01-01-02-Pin.md" if late else "ABC-S01-01-00-Pin.md"
        _write(session / pinned, _task("Pin", "`Outputs/pin.md`", body=pin))
        gate = f"`{_SLOT_DIFF}` is empty.\n"
        if "Signoff" in name:
            _write(session.parent / name, f"# Sprint Signoff\n\n{gate}")
        else:
            _write(session / name, _task("Check", "`Outputs/check.md`", body=gate))
        assert len(_found(plan, 29)) == late


def test_check29_accepts_a_session_start_base_pinned_by_its_own_orchestration(tmp_path, subtests):
    plan = _template_session(tmp_path)
    sprint = plan / _sprint(1, "Demo")
    first = next(plan.rglob("*-Orchestration.md"))
    text = first.read_text(encoding="utf-8")
    pin = "\nRecord `{}` behind this check.\n\n```bash\ngit -C repo status --porcelain -- src\n```\n"
    _write(first, text + pin.format("ABC_S01_BASE"))
    second = sprint / _session(2, "Next") / "ABC-S01-02-Orchestration.md"
    text = text.replace("ABC_S01_BASE", "ABC_S01_02_BASE")
    for slot in ("<base-sha>", "$ABC_S01_02_BASE"):
        _write(second.parent / "ABC-S01-02-01-Edit.md", _task(
            "Edit", "`repo/src/b.py`", [f"git -C repo diff {slot} -- src/b.py"],
        ))
        for pinned in (True, False):
            _write(second, text + (pin.format("ABC_S01_02_BASE") if pinned else ""))
            with subtests.test(slot=slot, pinned=pinned):
                assert len(_found(plan, 29)) == (not pinned)


@pytest.mark.parametrize(("lead", "count"), [
    ("Expected output: all pass.", 1), ("Expected output:", 0), ("**Expected output**", 0),
    ("Expected output, one line for each command:", 0), ("CORRECT -- name the base", 0),
    ("Correct the import first, then run:", 1),
])
def test_check29_skips_only_a_fence_that_an_output_lead_introduces(tmp_path, lead, count):
    plan = _template_session(tmp_path)
    task = next(plan.rglob("*-Edit.md"))
    _write(task, f"{task.read_text(encoding='utf-8')}\n{lead}\n\n```bash\n{_SLOT_DIFF}\n```\n")
    assert len(_found(plan, 29)) == count


def test_check29_fires_when_a_later_session_pins_a_base_an_early_one_uses(tmp_path):
    source = _template_session(tmp_path / "source")
    text = next(source.rglob("*-Orchestration.md")).read_text(encoding="utf-8")
    sprint = tmp_path / "plan" / _sprint(1, "Demo")
    _write(sprint / _session(1, "Direct") / "ABC-S01-01-Orchestration.md", "# Session Orchestration\n")
    _write(sprint / _session(1, "Direct") / "ABC-S01-01-01-Edit.md", _task(
        "Edit", "`repo/src/a.py`", ["git -C repo diff $ABC_S01_BASE -- src/a.py"],
    ))
    _write(sprint / _session(2, "Late") / "ABC-S01-02-Orchestration.md", text + (
        "\nRecord `ABC_S01_BASE` behind this check.\n\n```bash\ngit -C repo status --porcelain -- src\n```\n"
    ))
    assert len(_found(tmp_path / "plan", 29)) == 1


@pytest.mark.parametrize("first_line", ["", "Base commit:  ABC_SERIES_BASE=<sha>\n"])
def test_check29_does_not_bind_a_slot_to_the_base_of_a_later_session(tmp_path, first_line):
    source = _template_session(tmp_path / "source")
    text = next(source.rglob("*-Orchestration.md")).read_text(encoding="utf-8").replace("ABC_S01_BASE", "ABC_S01_02_BASE")
    pin = "\nRecord `{}` behind this check.\n\n```bash\ngit -C repo status --porcelain -- src\n```\n"
    sprint = tmp_path / "plan" / _sprint(1, "Demo")
    own = "" if first_line else pin.format("ABC_S01_01_BASE")
    _write(sprint / _session(1, "Direct") / "ABC-S01-01-Orchestration.md", f"# Session Orchestration\n{first_line}{own}")
    _write(sprint / _session(1, "Direct") / "ABC-S01-01-01-Edit.md", _task("Edit", "`repo/src/a.py`", [_SLOT_DIFF]))
    _write(sprint / _session(2, "Next") / "ABC-S01-02-Orchestration.md", text + pin.format("ABC_S01_02_BASE"))
    assert _found(tmp_path / "plan", 29) == []


def test_check29_fires_on_a_late_pin_of_a_base_the_signoff_names(tmp_path):
    source = _template_session(tmp_path / "source")
    text = next(source.rglob("*-Orchestration.md")).read_text(encoding="utf-8")
    sprint = tmp_path / "plan" / _sprint(1, "Demo")
    _write(sprint / _session(1, "First") / "ABC-S01-01-01-Edit.md", _task("Edit", "`repo/src/a.py`"))
    _write(sprint / _session(2, "Late") / "ABC-S01-02-Orchestration.md", text + (
        "\nRecord `ABC_S01_BASE` behind this check.\n\n```bash\ngit -C repo status --porcelain -- src\n```\n"
    ))
    _write(sprint / "ABC-S01-Sprint-Signoff.md", "# Sprint Signoff\n\n- `git -C repo diff $ABC_S01_BASE -- src/a.py`\n")
    assert len(_found(tmp_path / "plan", 29)) == 1


def test_check29_reads_a_slot_in_a_session_that_hands_out_no_base(tmp_path):
    plan = _template_session(tmp_path)
    _write(plan / _sprint(1, "Demo") / _session(2, "Direct") / "ABC-S01-02-01-Edit.md", _task(
        "Edit", "`repo/src/a.py`", [_SLOT_DIFF],
    ))
    found = _found(plan, 29)
    assert len(found) == 1, found
    assert found[0][2].endswith("ABC-S01-02-01-Edit.md")


@pytest.mark.parametrize("path", ["{run:py_path}", "<write paths>"])
def test_check29_reads_a_fenced_gate_whose_path_is_filled_later(tmp_path, path):
    plan = _template_session(tmp_path, f"git -C <repo> diff <base-sha> -- {path}")
    assert len(_found(plan, 29)) == 1


def _two_base_session(tmp_path: Path, *gates: str) -> dict:
    """The Check 29 message of each base, for a session that hands out two."""
    plan = _template_session(tmp_path, *gates)
    orchestration = next(plan.rglob("*-Orchestration.md"))
    text = orchestration.read_text(encoding="utf-8")
    _write(orchestration, text.replace("Base commit:", "Base commit:  ABC_OTHER_BASE=<sha>\nBase commit:", 1))
    messages = {re.search(r"diffs against (\w+)", m).group(1): m for m in _check29_messages(plan)}
    assert sorted(messages) == ["ABC_OTHER_BASE", "ABC_S01_BASE"]
    return messages


def test_check29_matches_a_slot_to_its_base_by_name(tmp_path):
    messages = _two_base_session(
        tmp_path, "git -C repo diff <s01-base-sha> -- src/a.py", "git -C other diff <other-base-sha> -- b",
    )
    assert 'Run "git -C repo rev-parse HEAD"' in messages["ABC_S01_BASE"]
    assert 'Run "git -C other rev-parse HEAD"' in messages["ABC_OTHER_BASE"]


def test_check29_names_no_repo_for_a_slot_that_fits_two_bases(tmp_path):
    messages = _two_base_session(tmp_path, _SLOT_DIFF, "git -C other diff <other-base-sha> -- b")
    assert 'Run "git -C <the repo of this base> rev-parse HEAD"' in messages["ABC_S01_BASE"]
    assert 'Run "git -C other rev-parse HEAD"' in messages["ABC_OTHER_BASE"]


def test_check29_reads_a_slot_that_spells_out_one_base_as_that_base(tmp_path):
    plan = _template_session(tmp_path, "git -C repo diff <abc-s01-base-sha> -- src/a.py")
    orchestration = next(plan.rglob("*-Orchestration.md"))
    text = orchestration.read_text(encoding="utf-8")
    _write(orchestration, text.replace("Base commit:", "Base commit:  ABC_S01_OTHER_BASE=<sha>\nBase commit:", 1))
    messages = _check29_messages(plan)
    assert len(messages) == 1, messages
    assert "diffs against ABC_S01_BASE" in messages[0]
    assert 'Run "git -C repo rev-parse HEAD"' in messages[0]


def test_check29_fires_on_a_late_pin_in_a_flat_sprint_folder(tmp_path):
    session = next(_template_session(tmp_path / "source", _SLOT_DIFF).rglob("*-Orchestration.md")).parent
    sprint = tmp_path / "plan" / _sprint(1, "Demo")
    for path in session.iterdir():
        _write(sprint / path.name, path.read_text(encoding="utf-8"))
    _write(sprint / "ABC-S01-01-03-Late.md", _task(
        "Late", "`Outputs/late.md`",
        body="Record `ABC_S01_BASE` behind this check.\n\n```bash\ngit -C repo status --porcelain -- src\n```\n",
    ))
    assert len(_found(tmp_path / "plan", 29)) == 1


def test_check29_accepts_a_pin_in_a_session_before_the_signoff_slot(tmp_path):
    plan = _template_session(tmp_path)
    task = next(plan.rglob("*-Edit.md"))
    _write(task, task.read_text(encoding="utf-8").replace("repo/src/a.py", "Outputs/a.md") + (
        "\nRecord `ABC_S01_BASE` behind this check.\n\n```bash\ngit -C repo status --porcelain -- src\n```\n"
    ))
    _write(plan / _sprint(1, "Demo") / "ABC-S01-Signoff.md", f"# Sprint Signoff\n\n- `{_SLOT_DIFF}` is empty.\n")
    assert _found(plan, 29) == []


# ---------------------------------------------------------------------------
# Check 34 -- a Verification Commands path outside the working directory
# ---------------------------------------------------------------------------

_SESSION_REL = "Sprint-01-Demo/Session-01-Work"


def _vc_plan(repo: Path, commands, field=None) -> Path:
    """A repo (``.git``, ``src/a.py``, ``plans/Master-Plan.md``) holding a plan
    whose one task carries ``commands`` in its Verification Commands block.
    Returns the plan root. ``field`` is the declared working directory."""
    (repo / ".git").mkdir(parents=True)
    _write(repo / "src" / "a.py", "")
    _write(repo / "plans" / "Master-Plan.md", "# Plan\n")
    plan = repo / "plans" / "Demo"
    session = plan / _sprint(1, "Demo") / _session(1, "Work")
    (session / "Outputs").mkdir(parents=True)
    head = f"**Working directory:** `{field}`\n\n" if field else ""
    body = "".join(f"> {command}\n" for command in commands)
    _write(session / "DEM-01-01-Task.md", (
        "# Task: Gate\n\n**Output:** `Outputs/Report.md`\n\n## Verification Commands\n\n" + head
        + "> [!verify] Before / After Commands\n> **After:** *(runner)*\n> ```bash\n" + body + "> ```\n"
    ))
    return plan


_TASK_REL = f"{_SESSION_REL}/DEM-01-01-Task.md"


def test_check34_fires_on_a_block_mixing_repo_root_and_session_paths(tmp_path):
    plan = _vc_plan(tmp_path, ["python src/a.py   # lint", "test -f Outputs/Report.md   # exists"])
    assert _found(plan, 34) == [(34, "WARNING", _TASK_REL, 11)]


def test_check34_silent_when_a_block_keeps_to_one_base(tmp_path):
    repo_only = _vc_plan(tmp_path / "a", ["python src/a.py", "test -f src/a.py"])
    session_only = _vc_plan(tmp_path / "b", ["test -f Outputs/Report.md", "test -f ../x.md"])
    declared = _vc_plan(tmp_path / "c", ["python src/a.py"], field=".")
    assert _found(repo_only, 34) == []
    assert _found(session_only, 34) == []
    assert _found(declared, 34) == []


def test_check34_fires_when_the_repo_root_base_meets_a_session_relative_path(tmp_path):
    plan = _vc_plan(tmp_path, ["test -f Outputs/Report.md"], field=".")
    assert _found(plan, 34) == [(34, "WARNING", _TASK_REL, 12)]


def test_check34_fires_on_a_path_one_level_short_of_the_declared_base(tmp_path):
    plan = _vc_plan(tmp_path, ["test -f ../../Master-Plan.md"], field=f"plans/Demo/{_SESSION_REL}")
    assert _found(plan, 34) == [(34, "WARNING", _TASK_REL, 12)]


def test_check34_silent_on_the_correct_depth_from_the_declared_base(tmp_path):
    plan = _vc_plan(tmp_path, ["test -f ../../../Master-Plan.md"], field=f"plans/Demo/{_SESSION_REL}")
    assert _found(plan, 34) == []


def test_check34_uncertain_when_the_declared_base_is_a_placeholder(tmp_path):
    plan = _vc_plan(tmp_path, ["test -f Outputs/Report.md"], field="{repo}")
    assert _found(plan, 34) == [(34, "UNCERTAIN", _TASK_REL, 7)]


def _git_c_plan(repo: Path, commands, field: "str | None" = ".") -> Path:
    """``_vc_plan`` plus a ``sub/lib/b.py`` under the repo root. The repo root holds
    ``src/`` and the ``sub`` folder holds ``lib/``, so a pathspec read from the wrong
    base resolves for one and not the other."""
    plan = _vc_plan(repo, commands, field=field)
    _write(repo / "sub" / "lib" / "b.py", "")
    _write(repo / "sub" / "lib" / "deep" / "c.py", "")
    return plan


def test_check34_resolves_a_git_C_pathspec_from_the_C_directory(tmp_path):
    plan = _git_c_plan(tmp_path, [
        "git -C sub diff -- lib/b.py",
        "git -C sub diff --name-only -- lib/b.py | wc -l   # 1",
    ])
    assert _found(plan, 34) == []


def test_check34_fires_on_a_git_C_pathspec_missing_under_the_C_directory(tmp_path):
    # src/ exists at the repo root and not under sub/, so only the -C base can flag it.
    plan = _git_c_plan(tmp_path, ["git -C sub diff -- src/b.py"])
    assert _found(plan, 34) == [(34, "WARNING", _TASK_REL, 12)]


def test_check34_still_checks_a_path_beside_a_git_C_stage(tmp_path):
    plan = _git_c_plan(tmp_path, ["git -C sub diff -- lib/b.py", "test -f Outputs/Report.md"])
    assert _found(plan, 34) == [(34, "WARNING", _TASK_REL, 13)]


def test_check34_skips_a_placeholder_git_C_directory(tmp_path):
    plan = _git_c_plan(tmp_path, ["git -C $REPO diff -- nope/b.py"])
    assert _found(plan, 34) == []


def test_check34_mixed_base_test_ignores_a_git_C_pathspec(tmp_path):
    # With no declared directory, src/b.py would read as a repo-root path beside Outputs/.
    plan = _git_c_plan(tmp_path, ["git -C sub diff -- src/b.py", "test -f Outputs/Report.md"], field=None)
    assert _found(plan, 34) == []


def test_check34_joins_repeated_git_C_directories_in_order(tmp_path):
    # git reads -C sub -C lib as sub/lib, so deep/c.py resolves. The last -C alone would not.
    plan = _git_c_plan(tmp_path, ["git -C sub -C lib diff -- deep/c.py"])
    assert _found(plan, 34) == []


def test_check34_reads_a_git_C_pathspec_inside_a_brace_group(tmp_path):
    ok = _git_c_plan(tmp_path / "ok", ["{ git -C sub diff -- lib/b.py; } | wc -l   # 1"])
    bad = _git_c_plan(tmp_path / "bad", ["{ git -C sub diff -- src/b.py; } | wc -l   # 1"])
    assert _found(ok, 34) == []
    assert _found(bad, 34) == [(34, "WARNING", _TASK_REL, 12)]


def test_check34_still_checks_a_git_C_operand_written_as_a_path(tmp_path):
    # An operand that ends in a slash was a checked path before pathspecs took the -C base.
    plan = _git_c_plan(tmp_path, ["git -C nodir/ diff --stat"])
    assert _found(plan, 34) == [(34, "WARNING", _TASK_REL, 12)]


def test_check34_skips_a_git_C_directory_it_cannot_resolve(tmp_path):
    for operand in ("~/repos/x", "/abs/repo"):
        plan = _git_c_plan(tmp_path / operand.strip("/~").replace("/", "_"), [f"git -C {operand} diff -- nope/b.py"])
        assert _found(plan, 34) == [], operand


def test_check34_hint_joins_the_git_C_directory_to_the_other_base(tmp_path):
    plan = _git_c_plan(tmp_path, ["git -C sub diff -- src/b.py"])
    messages = [f["message"] for f in lint_plan(plan, execute=False) if f["check"] == 34]
    assert len(messages) == 1 and "resolves from" not in messages[0], messages
    _write(plan / "sub" / "src" / "b.py", "")   # now the plan root holds sub/src/b.py
    messages = [f["message"] for f in lint_plan(plan, execute=False) if f["check"] == 34]
    assert len(messages) == 1 and "It resolves from '.' instead" in messages[0], messages


# ---------------------------------------------------------------------------
# Check 82 -- a Verification Commands battery of only change-shaped gates
# ---------------------------------------------------------------------------

# Steps 3a, 4 and 5 of the identifier battery: every gate reads a diff.
_DIFF_BATTERY = [
    "git -C cloned-repos/planwise diff --name-only -- plugins/planwise/README.md | wc -l   # MUST equal 1",
    r"git -C cloned-repos/planwise diff plugins/planwise/ | grep -E '^\+' | grep -E '(LL-[0-9]|BB-[0-9])'",
    r"git -C cloned-repos/planwise diff plugins/planwise/ | grep -E '^\+' | grep -E 'Sprint-[0-9]|Session-[0-9]'",
]
_STATE_ROW = "Grep  pattern='LL-[0-9]'  path='plugins/planwise/README.md'  output_mode='count'"


def _battery_findings(tmp_path: Path, commands, after: str = "") -> list:
    """Check 82 findings for a ``_vc_plan`` task whose fence holds ``commands``.
    ``after`` is appended to the task file below the fence."""
    plan = _vc_plan(tmp_path, commands)
    if after:
        task = plan / _TASK_REL
        task.write_text(task.read_text(encoding="utf-8") + after, encoding="utf-8", newline="")
    return [f for f in lint_plan(plan, execute=False) if f["check"] == 82]


def test_check82_fires_once_on_a_battery_of_only_diff_gates(tmp_path):
    findings = _battery_findings(tmp_path, _DIFF_BATTERY)
    assert [(f["severity"], f["file"], f["line"]) for f in findings] == [("ERROR", _TASK_REL, 10)]
    assert findings[0]["command"].startswith("git -C cloned-repos/planwise diff --name-only")
    message = findings[0]["message"]
    assert "gate-change-vs-state-detecting.md" in message
    assert "no state property is at risk" in message


def test_check82_neutral_setup_lines_do_not_silence_it(tmp_path):
    setup = [
        "git -C cloned-repos/planwise add -N plugins/planwise/README.md",
        "git -C cloned-repos/planwise rev-parse HEAD",
        "git -C cloned-repos/planwise status --porcelain plugins/planwise/",
        "",
        "# 4-5. The predicate. Both MUST be empty.",
    ]
    findings = _battery_findings(tmp_path, setup + _DIFF_BATTERY)
    assert [(f["severity"], f["line"]) for f in findings] == [("ERROR", 15)]


def test_check82_counts_every_git_diff_form_as_change_shaped(tmp_path, subtests):
    for name, commands in {
        "stat": ["git -C cloned-repos/planwise diff --stat -- plugins/planwise/README.md"],
        "quiet": ["git diff --quiet -- src/a.py"],
        "removed lines": [r"git diff -- src/a.py | grep -c '^-'"],
        "continued pipe": ["git diff -- src/a.py \\", r"  | grep '^\+' | grep -c 'TODO'"],
        "trailing pipe": ["git diff -- src/a.py |", r"  grep -c '^\+'"],
        "trailing and": ["git diff --quiet -- src/a.py &&", "  echo clean"],
        "env prefix": [r"MSYS_NO_PATHCONV=1 git diff -- src/a.py | grep -c '^\+'"],
        "xargs": ["xargs -a list.txt git diff --numstat --"],
        "loop": ["for f in src/a.py src/b.py; do git diff -- $f; done"],
        "powershell": [r"(git -C repo diff -- src/a.py) | Where-Object { $_ -match '^\+' }"],
        "commit patch": [r"git show HEAD -- src/a.py | grep '^\+'"],
        "log patch": ["git log -p -- src/a.py | grep -c TODO"],
    }.items():
        with subtests.test(name=name):
            findings = _battery_findings(tmp_path / name.replace(" ", "_"), commands)
            assert [(f["severity"], f["line"]) for f in findings] == [("ERROR", 10)]


def test_check82_silent_with_one_state_detecting_gate(tmp_path, subtests):
    for name, extra in {
        "grep row": _STATE_ROW,
        "test row": "test -f src/a.py",
        "pytest row": "python -m pytest -q tests/test_a.py",
        "blob read": "git show HEAD:src/a.py | grep -c 'TODO'",
        "file pair": "git diff --no-index expected.txt actual.txt",
        "grep row naming a diff": "Grep  pattern='git diff'  path='src/a.py'  output_mode='count'",
    }.items():
        with subtests.test(name=name):
            findings = _battery_findings(tmp_path / name.replace(" ", "_"), _DIFF_BATTERY + [extra])
            assert findings == []


def test_check82_reads_a_two_file_comparison_alone_as_state(tmp_path):
    assert _battery_findings(tmp_path, ["git diff --no-index expected.txt actual.txt"]) == []


def test_check82_output_exemplar_and_placeholder_lines_do_not_silence_it(tmp_path, subtests):
    for name, commands, after in (
        ("expected output", _DIFF_BATTERY, "\nExpected output:\n\n```\n0\n```\n"),
        ("text fence", _DIFF_BATTERY, "\n```text\n1 file changed\n```\n"),
        ("exemplar", _DIFF_BATTERY, "\n> WRONG -- the gate counts a fixed number:\n> ```\n> wc -l Outputs/x.md\n> ```\n"),
        ("placeholders", ["{cmd_after_1}    # e.g., {lint-cmd} on the files", "<!-- NEEDS-COMMAND -->"]
         + _DIFF_BATTERY, ""),
    ):
        with subtests.test(name=name):
            findings = _battery_findings(tmp_path / name.replace(" ", "_"), commands, after=after)
            assert len(findings) == 1
            assert findings[0]["command"].startswith("git -C cloned-repos/planwise diff --name-only")


def test_check82_silent_with_the_waiver_words_in_the_section_prose(tmp_path, subtests):
    for name, after in {
        "plain": "\nNo state property is at risk: the task only moves text.\n",
        "callout": "\n> no state property is at risk here, because the file is new\n",
    }.items():
        with subtests.test(name=name):
            assert _battery_findings(tmp_path / name, _DIFF_BATTERY, after=after) == []


def test_check82_waiver_words_count_only_outside_a_fence_and_inside_the_section(tmp_path):
    in_fence = _battery_findings(tmp_path / "fence", _DIFF_BATTERY + ["# no state property is at risk"])
    other_section = _battery_findings(
        tmp_path / "notes", _DIFF_BATTERY, after="\n## Notes\n\nNo state property is at risk.\n",
    )
    assert [f["line"] for f in in_fence] == [10]
    assert [f["line"] for f in other_section] == [10]


def test_check82_setup_echo_and_result_lines_do_not_silence_it(tmp_path, subtests):
    for name, extra in {
        "base assignment": "BASE=$(git -C cloned-repos/planwise rev-parse HEAD)",
        "quoted base assignment": 'BASE="$(git -C cloned-repos/planwise rev-parse HEAD)"',
        "export": "export LC_ALL=C",
        "echo": "echo === gate ===",
        "set": "set -e",
        "env-prefixed status": "MSYS_NO_PATHCONV=1 git -C cloned-repos/planwise status --porcelain",
        "env-prefixed rev-parse": "MSYS_NO_PATHCONV=1 git -C cloned-repos/planwise rev-parse HEAD",
        "result line": "Expected: empty",
    }.items():
        with subtests.test(name=name):
            findings = _battery_findings(tmp_path / name.replace(" ", "_"), [extra] + _DIFF_BATTERY)
            assert [(f["severity"], f["line"]) for f in findings] == [("ERROR", 11)]


def test_check82_reads_a_diff_inside_a_substitution_or_a_shell_string(tmp_path, subtests):
    for name, command in {
        "quoted substitution": r"""test -z "$(git -C repo diff -- plugins/x.md | grep '^+' | grep -E 'LL-[0-9]')" """,
        "bash -c": """bash -c 'git diff -- src/a.py | grep -c TODO'""",
        "backticks": "test -z `git diff -- src/a.py`",
    }.items():
        with subtests.test(name=name):
            findings = _battery_findings(tmp_path / name.replace(" ", "_"), [command])
            assert [(f["severity"], f["line"]) for f in findings] == [("ERROR", 10)]


def test_check82_counts_other_patch_printing_git_commands_as_change_shaped(tmp_path, subtests):
    for name, command in {
        "stash show": "git stash show -p stash@{0} | grep -c '^+'",
        "range-diff": "git range-diff A...B",
        "format-patch": "git format-patch --stdout -1 HEAD | grep -c '^+'",
    }.items():
        with subtests.test(name=name):
            findings = _battery_findings(tmp_path / name.replace(" ", "_"), [command])
            assert [(f["severity"], f["line"]) for f in findings] == [("ERROR", 10)]


def test_check82_reads_a_state_row_in_a_table_or_a_non_shell_fence(tmp_path, subtests):
    for name, after in {
        "table row": f"\n| After | `{_STATE_ROW}` | 1 |\n",
        "text fence": f"\n```text\n{_STATE_ROW}\n```\n",
        "python fence": "\n```python\nimport pathlib\nprint(pathlib.Path('src/a.py').read_text().count('TODO'))\n```\n",
        "console fence": "\n```console\n$ grep -c TODO src/a.py\n0\n```\n",
    }.items():
        with subtests.test(name=name):
            assert _battery_findings(tmp_path / name.replace(" ", "_"), _DIFF_BATTERY, after=after) == []


def test_check82_expected_output_lead_is_anchored_and_ends_with_its_fence(tmp_path, subtests):
    for name, after, expected in (
        (
            "command fence after an output fence",
            f"\nExpected output: 0.\n\n```\n0\n```\n```bash\n{_STATE_ROW}\n```\n",
            [],
        ),
        (
            "the words mid-sentence",
            "",
            None,
        ),
    ):
        with subtests.test(name=name):
            if expected is not None:
                assert _battery_findings(tmp_path / "after_output", _DIFF_BATTERY, after=after) == expected
                continue
            plan = _vc_plan(tmp_path / "mid_sentence", _DIFF_BATTERY)
            task = plan / _TASK_REL
            text = task.read_text(encoding="utf-8")
            fence_at = text.index("```")
            task.write_text(
                text[:fence_at] + "Run this; the expected output is 0:\n\n" + text[fence_at:],
                encoding="utf-8", newline="",
            )
            findings = [f for f in lint_plan(plan, execute=False) if f["check"] == 82]
            assert [f["severity"] for f in findings] == ["ERROR"]


def test_check82_silent_without_a_section_or_without_a_gate(tmp_path):
    no_section = tmp_path / "none"
    session = no_section / _sprint(1, "Demo") / _session(1, "Work")
    fence = "".join(f"{line}\n" for line in _DIFF_BATTERY)
    _write(session / "DEM-01-01-Task.md", (
        "# Task: Gate\n\n**Output:** `Outputs/Report.md`\n\n## Steps\n\n```bash\n" + fence + "```\n"
    ))
    comments_only = _battery_findings(tmp_path / "comments", ["# run the battery", "# nothing else"])
    assert _found(no_section, 82) == []
    assert comments_only == []


# ---------------------------------------------------------------------------
# Check 56 -- a plan-level id a task names with no definition it can read
# ---------------------------------------------------------------------------

_MASTER = (
    "# ABC Master Plan\n\n"
    "### Hypotheses\n\n"
    "| # | Hypothesis | Confirmed By | Status |\n"
    "|---|------------|--------------|--------|\n"
    "| H4 | the cache is stale | task 01 | OPEN |\n\n"
    "## Decisions (Locked)\n\n"
    "| ID | Decision | Rationale |\n"
    "|----|----------|-----------|\n"
    "| D2 | keep the old index | cheaper |\n\n"
    "## Gates\n\n"
    "| Gate | Trigger |\n"
    "|------|---------|\n"
    "| G1 | on merge |\n"
)
_ID_STEP = "1. Confirm hypothesis H4 and apply decision D2 to the new index.\n"
_RC_NO_MASTER = (
    "## Required Context\n\n| # | File | Purpose |\n|---|------|---------|\n"
    "| 1 | `src/a.py` | the module |\n\n"
)
_RC_WITH_MASTER = _RC_NO_MASTER + "| 2 | `ABC-Master-Plan.md` | Decisions and Hypotheses |\n\n"


def _id_findings(tmp_path: Path, task_body: str, master: str = _MASTER) -> list:
    if master:
        _write(tmp_path / "ABC-Master-Plan.md", master)
    task = _write(
        tmp_path / _sprint(1, "Demo") / _session(1, "Work") / "ABC-01-01-Task.md",
        "# Task: A\n\n**Output:** `src/a.py`\n\n" + task_body,
    )
    assert task.exists()
    return [f for f in lint_plan(tmp_path, execute=False) if f["check"] == 56]


def test_check56_fires_on_each_id_defined_only_in_the_master_plan(tmp_path):
    findings = _id_findings(tmp_path, _RC_NO_MASTER + "## Execution Steps\n\n" + _ID_STEP)
    assert [(f["severity"], f["line"]) for f in findings] == [("WARNING", 13), ("WARNING", 13)]
    assert [f["message"].split()[6].rstrip(",") for f in findings] == ["H4", "D2"]


def test_check56_reports_one_finding_per_id_at_the_first_mention(tmp_path):
    body = _RC_NO_MASTER + "## Execution Steps\n\n" + _ID_STEP + "2. Re-check H4 once more.\n"
    assert len(_id_findings(tmp_path, body)) == 2


def test_check56_silent_when_the_definitions_are_inlined_in_the_task(tmp_path):
    inlined = (
        "| H4 | the cache is stale | task 01 | OPEN |\n"
        "D2: keep the old index\n\n"
    )
    assert _id_findings(tmp_path, _RC_NO_MASTER + "## Execution Steps\n\n" + inlined + _ID_STEP) == []


def test_check56_silent_when_required_context_lists_the_master_plan(tmp_path):
    assert _id_findings(tmp_path, _RC_WITH_MASTER + "## Execution Steps\n\n" + _ID_STEP) == []


def test_check56_silent_when_the_id_is_in_no_master_plan_table(tmp_path):
    body = _RC_NO_MASTER + "## Execution Steps\n\n1. Apply G1 and H9 to the index.\n"
    assert _id_findings(tmp_path, body) == []


def test_check56_silent_when_no_master_plan_exists(tmp_path):
    assert _id_findings(tmp_path, _RC_NO_MASTER + "## Execution Steps\n\n" + _ID_STEP, master="") == []


def test_check56_ignores_a_mention_inside_a_fenced_block(tmp_path):
    body = _RC_NO_MASTER + "## Execution Steps\n\n```text\n" + _ID_STEP + "```\n"
    assert _id_findings(tmp_path, body) == []


def test_check56_ignores_a_path_that_embeds_the_id(tmp_path):
    body = _RC_NO_MASTER + "## Execution Steps\n\n1. Read `docs/H4.md` and the D2-notes file.\n"
    assert _id_findings(tmp_path, body) == []


_PREMISES = (
    "| # | Premise | Wording |\n|---|---|---|\n"
    "| P7 | carry | the lab holds clear |\n| P8 | cost | the cost is low |\n"
)
_PREMISE_STEP = "## Execution Steps\n\n1. Record a verdict for P7 and P8.\n"


def test_check56_fires_on_an_id_defined_only_in_a_design_file(tmp_path):
    _write(tmp_path / "ABC-Design.md", "# ABC Design\n\n" + _PREMISES)
    findings = _id_findings(tmp_path, _RC_NO_MASTER + _PREMISE_STEP, master="# ABC Master Plan\n")
    assert [f["severity"] for f in findings] == ["WARNING", "WARNING"]
    assert [f["message"].split()[6].rstrip(",") for f in findings] == ["P7", "P8"]
    assert all("ABC-Design.md" in f["message"] for f in findings)


def test_check56_fires_on_a_two_letter_id(tmp_path):
    master = "# ABC Master Plan\n\n" + _PREMISES.replace("P7", "PR7").replace("P8", "PR8")
    body = _RC_NO_MASTER + _PREMISE_STEP.replace("P7", "PR7").replace("P8", "PR8")
    findings = _id_findings(tmp_path, body, master=master)
    assert [f["message"].split()[6].rstrip(",") for f in findings] == ["PR7", "PR8"]


def test_check56_reads_a_sprint_level_design_file(tmp_path):
    _write(tmp_path / _sprint(1, "Demo") / "ABC-S01-Design.md", "# Sprint design\n\n" + _PREMISES.replace("| P8 | cost | the cost is low |\n", ""))
    findings = _id_findings(tmp_path, _RC_NO_MASTER + _PREMISE_STEP, master="# ABC Master Plan\n")
    assert [f["message"].split()[6].rstrip(",") for f in findings] == ["P7"]
    assert "ABC-S01-Design.md" in findings[0]["message"]


_ROOT_AND_SPRINT_MASTER = "# ABC Master Plan\n\n| # | Item |\n|---|------|\n| P7 | carry |\n| D2 | keep |\n"
_ROOT_AND_SPRINT_STEP = "## Execution Steps\n\n1. Record a verdict for P7 under D2.\n"


def _write_sprint_design(tmp_path: Path) -> None:
    _write(tmp_path / _sprint(1, "Demo") / "ABC-S01-Design.md", "# Sprint design\n\n| # | Premise |\n|---|---|\n| P7 | carry |\n")


def test_check56_reads_every_defining_file_up_to_the_plan_root_and_names_the_nearest(tmp_path):
    _write_sprint_design(tmp_path)
    findings = _id_findings(tmp_path, _RC_NO_MASTER + _ROOT_AND_SPRINT_STEP, master=_ROOT_AND_SPRINT_MASTER)
    assert [f["message"].split()[6].rstrip(",") for f in findings] == ["P7", "D2"]
    assert "ABC-S01-Design.md" in findings[0]["message"]
    assert "ABC-Master-Plan.md" in findings[1]["message"]


def test_check56_silent_when_required_context_lists_a_farther_file_that_defines_the_id(tmp_path):
    _write_sprint_design(tmp_path)
    assert _id_findings(tmp_path, _RC_WITH_MASTER + _ROOT_AND_SPRINT_STEP, master=_ROOT_AND_SPRINT_MASTER) == []


def test_check56_does_not_read_a_task_file_named_like_a_design_file(tmp_path):
    sibling = tmp_path / _sprint(1, "Demo") / _session(1, "Work") / "ABC-01-02-API-Design.md"
    _write(sibling, "# Task: B\n\n**Output:** `out/b.md`\n\n| # | Finding |\n|---|---|\n| F1 | slow |\n| F2 | stale |\n")
    body = _RC_NO_MASTER + "## Execution Steps\n\n1. Apply F1 to the index.\n"
    assert _id_findings(tmp_path, body, master="# ABC Master Plan\n") == []


def test_check56_does_not_read_a_review_log_named_with_a_design_prefix(tmp_path):
    _write(tmp_path / "ABC-Design-Review-Findings.md", "# Review\n\n| # | Finding |\n|---|---|\n| F1 | slow |\n| F2 | stale |\n")
    body = _RC_NO_MASTER + "## Execution Steps\n\n1. Apply F1 to the index.\n"
    assert _id_findings(tmp_path, body, master="# ABC Master Plan\n") == []


def test_check56_reads_each_design_file_shape_the_plans_use(tmp_path, subtests):
    for name in ("ABC-Design-Document.md", "ABC-Design-Spec.md", "ABC-Design-Reference.md", "ABC-Design-Part-2-Module.md"):
        with subtests.test(name=name):
            root = tmp_path / name.removesuffix(".md")
            _write(root / name, "# ABC Design\n\n" + _PREMISES)
            findings = _id_findings(root, _RC_NO_MASTER + _PREMISE_STEP, master="# ABC Master Plan\n")
            assert [f["message"].split()[6].rstrip(",") for f in findings] == ["P7", "P8"]


def test_check56_silent_when_required_context_lists_the_design_file(tmp_path):
    _write(tmp_path / "ABC-Design.md", "# ABC Design\n\n" + _PREMISES)
    rc = _RC_NO_MASTER + "| 2 | `ABC-Design.md` | Premises |\n\n"
    assert _id_findings(tmp_path, rc + _PREMISE_STEP, master="# ABC Master Plan\n") == []


def test_check56_silent_when_required_context_lists_the_design_part_that_defines_the_id(tmp_path):
    table = "| ID | Decision |\n|----|----------|\n| A9 | keep the cache |\n"
    _write(tmp_path / "ABC-Design.md", "# ABC Design\n\n" + table)
    _write(tmp_path / "ABC-Design-Part-2-Module.md", "# ABC Design part 2\n\n" + table)
    rc = _RC_NO_MASTER + "| 2 | `ABC-Design-Part-2-Module.md` | the module decisions |\n\n"
    body = rc + "## Execution Steps\n\n1. Apply A9 to the module.\n"
    assert _id_findings(tmp_path, body, master="# ABC Master Plan\n") == []


_ID_DEFINITIONS = "| ID | Meaning |\n|----|---------|\n| H4 | the cache is stale |\n| D2 | keep the old index |\n"


def test_check56_silent_when_a_listed_file_defines_the_ids(tmp_path, subtests):
    """A listed file of any name counts, in each shape a Required Context row
    takes: a code span, the template's bare path cell and a markdown link."""
    rows = {
        "execution input": ("ABC-Execution-Input.md", "| 2 | `ABC-Execution-Input.md` §2 | the decisions |\n\n"),
        "design folder": ("Design/ABC-Design.md", "| 2 | `Design/ABC-Design.md` | the design |\n\n"),
        "bare path cell": ("Design/ABC-Design.md", "| 2 | Design/ABC-Design.md | the design |\n\n"),
        "link": ("Design/ABC-Design.md", "| 2 | [the design](Design/ABC-Design.md) | the design |\n\n"),
        "bullet": ("Design/ABC-Design.md", "- `Design/ABC-Design.md`\n\n"),
    }
    for label, (name, row) in rows.items():
        with subtests.test(label=label):
            root = tmp_path / label.replace(" ", "-")
            _write(root / name, "# Decisions\n\n" + _ID_DEFINITIONS)
            assert _id_findings(root, _RC_NO_MASTER + row + "## Execution Steps\n\n" + _ID_STEP) == []


def test_check56_fires_when_the_listed_file_defines_nothing(tmp_path):
    _write(tmp_path / "ABC-Execution-Input.md", "# Execution Input\n\nH4 and D2 are settled elsewhere.\n")
    body = _RC_NO_MASTER + "| 2 | `ABC-Execution-Input.md` | notes |\n\n## Execution Steps\n\n" + _ID_STEP
    findings = _id_findings(tmp_path, body)
    assert [f["message"].split()[6].rstrip(",") for f in findings] == ["H4", "D2"]


def test_check56_reads_no_file_named_outside_required_context(tmp_path):
    _write(tmp_path / "ABC-Execution-Input.md", "# Execution Input\n\n" + _ID_DEFINITIONS)
    body = _RC_NO_MASTER + "## Execution Steps\n\nWrite `ABC-Execution-Input.md`.\n\n" + _ID_STEP
    assert len(_id_findings(tmp_path, body)) == 2


# ---------------------------------------------------------------------------
# Check 75 -- a requirement surface that no owning task's Output line writes
# ---------------------------------------------------------------------------

_TRACE_HEAD = (
    "# ABC Master Plan\n\n"
    "## Requirement Traceability\n\n"
    "| Req | Requirement | Surface | Owning Task | File |\n"
    "|-----|-------------|---------|-------------|------|\n"
)
_TRACE_REQUIREMENT = "The `report` command accepts `--as-table`"


def _trace_findings(
    tmp_path: Path, rows: list, output: str = "`cli/report.py`", master: str = "",
    task_name: str = "ABC-01-01-Task.md",
) -> list:
    """Check 75 findings for a plan whose one task file, named ``task_name``, writes ``output``."""
    _write(tmp_path / "ABC-Master-Plan.md", master or _TRACE_HEAD + "".join(row + "\n" for row in rows))
    _write(
        tmp_path / _sprint(1, "Demo") / _session(1, "Work") / task_name,
        _task("A", output),
    )
    return [f for f in lint_plan(tmp_path, execute=False) if f["check"] == 75]


def _trace_row(surface: str, owner: str = "ABC-01-01", file: str = "`cli/report.py`") -> str:
    return f"| R-1 | {_TRACE_REQUIREMENT} | {surface} | {owner} | {file} |"


def test_check75_fires_error_for_a_declared_file_off_the_owners_output_line(tmp_path):
    rows = [_trace_row("`report` command", file="`cli/other.py`"), _trace_row("`--as-table` flag")]
    findings = _trace_findings(tmp_path, rows)
    assert [(f["severity"], f["file"], f["line"]) for f in findings] == [("ERROR", "ABC-Master-Plan.md", 7)]
    assert "cli/other.py" in findings[0]["message"]


def test_check75_fires_error_for_an_owner_with_no_task_file(tmp_path):
    rows = [_trace_row("`report` command"), _trace_row("`--as-table` flag", owner="ABC-09-09")]
    findings = _trace_findings(tmp_path, rows)
    assert [(f["severity"], f["line"]) for f in findings] == [("ERROR", 8)]
    assert "ABC-09-09" in findings[0]["message"]


def test_check75_fires_warning_for_a_requirement_token_no_surface_names(tmp_path):
    findings = _trace_findings(tmp_path, [_trace_row("`report` command")])
    assert [(f["severity"], f["line"]) for f in findings] == [("WARNING", 7)]
    assert "--as-table" in findings[0]["message"]


def test_check75_silent_when_every_surface_maps_to_the_owners_output(tmp_path):
    rows = [_trace_row("`report` command"), _trace_row("`--as-table` flag")]
    assert _trace_findings(tmp_path, rows) == []


def test_check75_fires_error_for_an_empty_owner_or_file_cell(tmp_path):
    rows = [_trace_row("`report` command", owner=""), _trace_row("`--as-table` flag", file="")]
    findings = _trace_findings(tmp_path, rows)
    assert [(f["severity"], f["line"]) for f in findings] == [("ERROR", 7), ("ERROR", 8)]


def test_check75_accepts_a_file_under_an_output_directory(tmp_path):
    rows = [_trace_row("`report` command"), _trace_row("`--as-table` flag")]
    assert _trace_findings(tmp_path, rows, output="`cli/`") == []


def test_check75_continues_a_requirement_over_rows_with_an_empty_req_cell(tmp_path):
    rows = [_trace_row("`report` command"), "|     | | `--as-table` flag | ABC-01-01 | `cli/report.py` |"]
    assert _trace_findings(tmp_path, rows) == []


def test_check75_owner_match_respects_the_id_boundary(tmp_path):
    rows = [_trace_row("`report` command"), _trace_row("`--as-table` flag")]
    findings = _trace_findings(tmp_path, rows, task_name="ABC-01-010-Task.md")
    assert [(f["severity"], f["line"]) for f in findings] == [("ERROR", 7), ("ERROR", 8)]


def test_check75_token_match_is_word_bounded(tmp_path):
    row = "| R-2 | The `run` command accepts `--dry-run` | `--dry-run` flag | ABC-01-01 | `cli/report.py` |"
    findings = _trace_findings(tmp_path, [row])
    assert [(f["severity"], f["command"]) for f in findings] == [("WARNING", "run")]


def test_check75_ignores_a_spaced_code_span_in_a_requirement(tmp_path):
    row = "| R-3 | The `report` command prints `exit 0` | `report` command | ABC-01-01 | `cli/report.py` |"
    assert _trace_findings(tmp_path, [row]) == []


def test_check75_silent_when_the_master_plan_has_no_traceability_table(tmp_path):
    master = "# ABC Master Plan\n\n## Decisions\n\n| ID | Decision |\n|----|----------|\n| D2 | keep it |\n"
    assert _trace_findings(tmp_path, [], master=master) == []


# ---------------------------------------------------------------------------
# Check 84 -- a lesson survivor of a cut task outside Required Context
# ---------------------------------------------------------------------------

# The shapes are copied from a live plan: an Execution Input in the sprint
# folder with "## Section N:" and "### N.M" headings, and a task row in the
# session folder that cites it as "`../<file>` §N (span ...)", with other
# section numbers in its Purpose cell.
_EI_NAME = "ABC-S01-Execution-Input.md"
_EI = (
    "# ABC Sprint 01 Execution Input\n\n"
    "## Section 1: Targets (Tasks 1)\n\n"
    "| File | Target |\n|---|---|\n| `references/a.md` | 9,000 |\n\n"
    "## Section 2: Lessons (Tasks 1)\n\n"
    "### 2.1 The lesson map\n\n"
    "| Narrative | Survivor |\n|---|---|\n"
    "| the incident narrative of part 3 | LL-123 |\n\n"
    "### 2.2 Shared ids\n\n"
    "LL-77 is shared with task 2.\n\n"
    "## Section 3: Other Tasks (Tasks 2)\n\n"
    "Part 4 keeps LL-456.\n"
)
_EI_ROW = "| 1 | `../ABC-S01-Execution-Input.md` §2.1 (span :9-14) | 6 | ~0.2K | the lesson map; see §3 for task 2 |"
_LESSON_ROW = "| 2 | `planwise/LessonsLearned/**/LL-123-*.md` (Grep only) | n/a (Grep) | ~0.5K | cite the survivor line for a cut |"
_CUT_NAME = "ABC-S01-01-01-Sonnet-CompressThing.md"


def _cut_findings(tmp_path: Path, rows: list, ei: str = _EI, name: str = _CUT_NAME) -> list:
    """Check 84 findings for one task file named ``name`` whose Required Context
    table holds ``rows``, beside one Execution Input in its sprint folder."""
    sprint = tmp_path / _sprint(1, "Demo")
    _write(sprint / _EI_NAME, ei)
    _write(
        sprint / _session(1, "Work") / name,
        "# Task: Compress a thing\n\n**Output:** `references/a.md`\n\n"
        "## Required Context\n\n"
        "| # | File | Lines | ~Tokens | Purpose |\n|---|------|-------|---------|---------|\n"
        + "".join(row + "\n" for row in rows)
        + "\n## Execution Steps\n\n1. Cut a claim only where a named survivor holds it.\n",
    )
    return [f for f in lint_plan(tmp_path, execute=False) if f["check"] == 84]


def _ids(findings: list) -> list:
    """The lesson id each finding names: the first ``LL-`` id in its message."""
    return [re.search(r"LL-[A-Z0-9]+", f["message"]).group(0) for f in findings]


def test_check84_fires_when_no_required_context_row_names_the_lesson(tmp_path):
    findings = _cut_findings(tmp_path, [_EI_ROW])
    assert [(f["severity"], f["line"]) for f in findings] == [("WARNING", 9)]
    assert findings[0]["file"].endswith(_CUT_NAME)
    assert "LL-123" in findings[0]["message"] and _EI_NAME in findings[0]["message"]
    assert "§9.A.23" in findings[0]["message"]


def test_check84_silent_when_a_grep_only_row_names_the_lesson_file(tmp_path):
    assert _cut_findings(tmp_path, [_EI_ROW, _LESSON_ROW]) == []


def test_check84_fires_when_the_lesson_row_does_not_say_grep_only(tmp_path):
    row = "| 2 | `planwise/LessonsLearned/**/LL-123-*.md` | 40 | ~1K | the survivor |"
    findings = _cut_findings(tmp_path, [_EI_ROW, row])
    assert [(f["severity"], f["line"]) for f in findings] == [("WARNING", 9)]
    assert "Grep only" in findings[0]["message"] and "LL-123" in findings[0]["message"]


def test_check84_accepts_grep_only_with_a_hyphen_in_any_case(tmp_path):
    row = "| 2 | `notes/lessons/LL-123-x.md` | n/a | ~0.5K | GREP-ONLY: the survivor line |"
    assert _cut_findings(tmp_path, [_EI_ROW, row]) == []


def test_check84_silent_for_a_task_that_is_not_a_cut(tmp_path):
    assert _cut_findings(tmp_path, [_EI_ROW], name="ABC-S01-01-01-Sonnet-TrimThing.md") == []


def test_check84_matches_the_cut_words_case_sensitively(tmp_path):
    assert _cut_findings(tmp_path, [_EI_ROW], name="ABC-S01-01-01-Sonnet-compressthing.md") == []
    assert len(_cut_findings(tmp_path, [_EI_ROW], name="ABC-S01-01-02-Opus-DedupeRows.md")) == 1


def test_check84_reads_only_the_section_the_row_names(tmp_path):
    row = "| 1 | `../ABC-S01-Execution-Input.md` §1 | 4 | ~0.1K | the targets; lessons are in §2 |"
    assert _cut_findings(tmp_path, [row]) == []


def test_check84_reads_the_template_section_word_form(tmp_path):
    # templates/execution-input.md cites a section as "`<file>` — Section N".
    assert _cut_findings(tmp_path, ["| 1 | `../ABC-S01-Execution-Input.md` — Section 1 | targets |"]) == []
    row = "| 1 | `../ABC-S01-Execution-Input.md` — Section 2.1 | the lesson map |"
    assert _ids(_cut_findings(tmp_path, [row])) == ["LL-123"]


def test_check84_reads_a_whole_section_and_its_subsections(tmp_path):
    row = "| 1 | `../ABC-S01-Execution-Input.md` §2 | 10 | ~0.3K | the lessons |"
    assert sorted(_ids(_cut_findings(tmp_path, [row]))) == ["LL-123", "LL-77"]


def test_check84_reads_the_whole_file_when_the_row_names_no_section(tmp_path):
    row = "| 1 | `../ABC-S01-Execution-Input.md` | 19 | ~0.5K | everything |"
    assert sorted(_ids(_cut_findings(tmp_path, [row]))) == ["LL-123", "LL-456", "LL-77"]


def test_check84_does_not_count_a_mention_outside_a_path_token(tmp_path):
    row = "| 2 | `references/a.md` | 40 | ~1K | the survivor is LL-123 (Grep only) |"
    assert len(_cut_findings(tmp_path, [_EI_ROW, row])) == 1


def test_check84_ignores_a_mention_inside_a_fenced_block(tmp_path):
    ei = _EI.replace("| the incident narrative of part 3 | LL-123 |\n", "```text\nnarrative -> LL-123\n```\n")
    assert _cut_findings(tmp_path, [_EI_ROW], ei=ei) == []


def test_check84_cannot_see_a_survivor_named_only_as_a_sibling_reference(tmp_path):
    # Pinned blind spot: a survivor with no lesson id shape gives no finding.
    ei = _EI.replace("| LL-123 |", "| `references/other.md` §3 |")
    assert _cut_findings(tmp_path, [_EI_ROW], ei=ei) == []


_DISPOSITION_EI = (
    "# ABC Sprint 01 Execution Input\n\n"
    "## Section 5: Disposition Table (All Tasks)\n\n"
    "| File | Disposition | Lessons |\n|---|---|---|\n"
    "| `references/a.md` | compress | LL-123 |\n"
    "| `references/b.md` | compress; merge into `references/a.md` | LL-456 |\n\n"
    "- compress: b.md | 5,000 | LL-789\n"
    "- the shared id LL-55 sheds its narrative last\n"
)


def test_check84_reads_only_the_table_rows_that_name_a_file_the_task_lists(tmp_path):
    # A shared table row that names only other tasks' files is not this task's map.
    row = "| 1 | `../ABC-S01-Execution-Input.md` §5 | 6 | ~0.2K | this file's disposition row |"
    target = "| 2 | `references/a.md` | 90 | ~4K | the file to compress |"
    # The list item about b.md is dropped too; a line that names no file is kept.
    assert _ids(_cut_findings(tmp_path, [row, target], ei=_DISPOSITION_EI)) == ["LL-123", "LL-55"]


def test_check84_reads_every_row_when_the_task_lists_none_of_their_files(tmp_path):
    row = "| 1 | `../ABC-S01-Execution-Input.md` §5 | 6 | ~0.2K | the disposition table |"
    found = sorted(_ids(_cut_findings(tmp_path, [row], ei=_DISPOSITION_EI)))
    assert found == ["LL-123", "LL-456", "LL-55", "LL-789"]


def test_check84_reports_one_finding_per_task_and_id(tmp_path):
    second = "| 1 | `../ABC-S01-Execution-Input.md` §2 | 10 | ~0.3K | the lessons again |"
    findings = _cut_findings(tmp_path, [_EI_ROW, second])
    assert sorted(_ids(findings)) == ["LL-123", "LL-77"]
    assert [f["line"] for f in findings if "LL-123" in f["message"]] == [9]


# ---------------------------------------------------------------------------
# Registration and contract
# ---------------------------------------------------------------------------


def test_each_plan_check_is_registered_once():
    for check in plan_module.CHECKS:
        assert lint_module.CHECK_REGISTRY.count(check) == 1, check.__name__
    numbers = [int(c.__name__.split("_")[1].removeprefix("check")) for c in plan_module.CHECKS]
    assert numbers == [26, 27, 28, 29, 34, 55, 56, 75, 82, 84]


def test_local_constants_and_finding_keys_match_the_linter():
    assert plan_module.SEVERITY_ERROR == lint_module.SEVERITY_ERROR
    assert plan_module.SEVERITY_WARNING == lint_module.SEVERITY_WARNING
    assert plan_module.SEVERITY_UNCERTAIN == lint_module.SEVERITY_UNCERTAIN
    fields = {"check": 26, "severity": "WARNING", "file": "f.md", "line": 3,
              "command": "cmd", "message": "msg"}
    assert plan_module._finding(**fields) == lint_module.make_finding(**fields)


def test_cli_run_as_script_reports_a_plan_check(tmp_path):
    _write(tmp_path / "Sprint-Signoff.md", _ANCHOR_HEAD + (
        "| 6 | drift resolved | PASS when the report records `repoint` or `route` | n/a | x |\n"
    ))
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    completed = subprocess.run(
        [sys.executable, "-B", str(SCRIPTS / "lint_verification_gates.py"), str(tmp_path), "--no-execute"],
        capture_output=True, text=True, encoding="utf-8", check=False, env=env,
    )
    assert completed.returncode == 1, completed.stderr
    assert "[WARNING] Check 26:" in completed.stdout


# ---------------------------------------------------------------------------
# The Master Plan template's traceability table matches what Check 75 reads
# ---------------------------------------------------------------------------

_MASTER_PLAN_TEMPLATE = SCRIPTS.parent / "templates" / "master-plan.md"
_TRACE_SECTION = "## Requirement Traceability"


def _template_trace_header_cells() -> list:
    """The cells of the first table row under the template's traceability heading for version 1."""
    lines = _MASTER_PLAN_TEMPLATE.read_text(encoding="utf-8").splitlines()
    starts = [i for i, line in enumerate(lines)
              if line.startswith(f"{_TRACE_SECTION} <!-- REQUIRED when: spec version is 1 -->")]
    assert len(starts) == 1, f"expected one {_TRACE_SECTION!r} heading, found {len(starts)}"
    for line in lines[starts[0] + 1:]:
        if line.startswith("## "):
            break
        if line.startswith("|"):
            return [cell.strip() for cell in line.strip().strip("|").split("|")]
    raise AssertionError(f"no table row under {_TRACE_SECTION!r}")


def test_template_traceability_header_equals_the_header_check75_reads():
    cells = _template_trace_header_cells()
    assert tuple(cell.strip("*_` ").lower() for cell in cells) == plan_module._TRACE_HEADER


def test_template_traceability_section_is_optional():
    heading = next(
        line for line in _MASTER_PLAN_TEMPLATE.read_text(encoding="utf-8").splitlines()
        if line.startswith(_TRACE_SECTION)
    )
    assert "<!-- OPTIONAL" in heading
