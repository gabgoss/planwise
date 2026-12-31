"""Tests for scripts/cross_repo_rules.py: when the rules `cross-repo-binding-source` and `cross-repo-step1-read` ask for their label and sentence.

The other cases of the four rules stand in test_lint_task_file_structure.py.
"""

import json
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import cross_repo_rules as rules
import lint_task_file_structure as lint

TARGET = "vendor/press/lib/größe.md"
OTHER = "vendor/press/lib/rows.md"
ASKED = [rules.RULE_CROSS_REPO_BINDING, rules.RULE_CROSS_REPO_STEP_ONE]
LABEL = "**BINDING SOURCE — full read required**"
FULL_READ = "1. Read the file in full before any fix reasoning."
TASK = """# Task

**Task ID:** QZX-S01-01-01
**Output:** {output}

## Required Context

| Priority | File | Purpose |
|---|---|---|
{rows}

## Execution Steps

{step}
2. Edit the `## Usage` section.
"""


@pytest.fixture
def session(tmp_path):
    """The session folder of a plan whose repository holds a second one at vendor/press."""
    root = tmp_path / "proj"
    for folder in (root / ".git", root / "vendor/press/.git", root / "vendor/press/lib", root / "plans/s1"):
        folder.mkdir(parents=True, exist_ok=True)
    for name in (TARGET, OTHER):
        (root / name).write_text("# File\n", encoding="utf-8")
    return root / "plans/s1"


def row(cell, purpose="the module this task edits", priority=1):
    return f"| {priority} | {cell} | {purpose} |"


def found(folder, *rows, output=f"`{TARGET}`", step="1. Read the notes.", newline="\n"):
    """The names of the rules that report the task, in their order."""
    path = folder / "QZX-S01-01-01-Sonnet-Fix.md"
    path.write_text(TASK.format(output=output, rows="\n".join(rows), step=step), encoding="utf-8", newline=newline)
    return [hit.rule for hit in lint.lint_text(path.read_bytes().decode("utf-8"), str(path))]


def fields(folder, text=None, version=2):
    data = {"plan": {"spec_version": version}, "sprint": {}, "session": {"number": 1, "tasks": []}}
    (folder / "QZX-S01-01-Fields.json").write_text(json.dumps(data) if text is None else text, encoding="utf-8")


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_a_row_that_names_the_whole_file_needs_no_label_and_no_sentence(session, newline):
    assert found(session, row(f"`{TARGET}`"), newline=newline) == []


@pytest.mark.parametrize("cell", [
    f"**`{TARGET}`**", TARGET, f"`./{TARGET}`", f"`../../{TARGET}`", "`" + TARGET.replace("/", "\\") + "`", f"[`{TARGET}`](../../{TARGET})",
    f"`{TARGET}`, `{OTHER}`", f"`{OTHER}`; `{TARGET}`", f"`{OTHER}`<br>`{TARGET}`", f"`{OTHER}` lines 1-5, `{TARGET}`", f"`{OTHER}`,`{TARGET}`",
    f"`{OTHER}`, and `{TARGET}`", f"`{TARGET}` <!-- measured -->"])
def test_each_spelling_of_a_whole_file_counts(session, cell):
    # The second row makes the file a target also where the first one holds no code span.
    assert found(session, row(cell), row(f"`{TARGET}` lines 1-9")) == []


@pytest.mark.parametrize("cell", [
    f"`{TARGET}` lines 1-9", f"`{TARGET}:10-20`", f"`{TARGET}#usage`", f"`{TARGET}` § Usage", f"`{TARGET}` the block `## Usage`", f"`{TARGET}`, lines 1-9",
    f"`{TARGET}` (the first half)", f"the head of `{TARGET}`", f"`{TARGET}` lines 1-9, `{OTHER}`", f"`{TARGET}` and its tests", f"[`{TARGET}`](../../{TARGET}#usage)"])
def test_a_row_that_names_a_part_is_still_reported(session, cell):
    assert found(session, row(cell)) == ASKED


def test_a_part_row_with_the_label_and_the_sentence_passes(session):
    part = f"`{TARGET}` lines 1-9"
    assert found(session, row(part, LABEL), step=FULL_READ) == []
    assert found(session, row(part, LABEL)) == [rules.RULE_CROSS_REPO_STEP_ONE]
    assert found(session, row(part), step=FULL_READ) == [rules.RULE_CROSS_REPO_BINDING]


def test_only_the_file_column_can_name_the_whole_file(session):
    assert found(session, row("`plans/notes.md`", f"`{TARGET}`")) == ASKED
    assert found(session, row(f"`{TARGET}` lines 1-9", f"`{TARGET}`")) == ASKED


def test_a_row_of_the_second_table_counts(session):
    second = "\nThe files to edit:\n\n| File | Why |\n|---|---|\n| `{}` | edit |"
    assert found(session, row("`plans/notes.md`"), second.format(TARGET)) == []
    assert found(session, row("`plans/notes.md`"), second.format(TARGET).replace("File", "Surface")) == ASKED


def test_two_targets_are_judged_one_by_one(session):
    rows = (row(f"`{TARGET}`"), row(f"`{OTHER}` lines 1-9"))
    assert found(session, *rows, output=f"`{TARGET}`, `{OTHER}`") == ASKED
    path = session / "QZX-S01-01-01-Sonnet-Fix.md"
    hits = lint.lint_text(path.read_text(encoding="utf-8"), str(path))
    assert OTHER in hits[0].message and hits[0].line == path.read_text(encoding="utf-8").split("\n").index(rows[1]) + 1


def test_the_other_two_rules_still_report_a_whole_file(session):
    output = "`vendor/press/lib/rows.json`"
    assert found(session, row(output), output=output, step="1. Read the notes.\n1. Go on.\n3. Edit line 40.") == [
        rules.RULE_CROSS_REPO_PARSER, rules.RULE_CROSS_REPO_LINE_REF]


# --- a session with a fields copy ---

def test_a_removed_label_or_sentence_is_reported_where_the_build_wrote_it(session):
    fields(session)
    whole = f"`{TARGET}`"
    assert found(session, row(whole, LABEL), step=FULL_READ) == []
    assert found(session, row(whole), step=FULL_READ) == [rules.RULE_CROSS_REPO_BINDING]
    assert found(session, row(whole, LABEL)) == [rules.RULE_CROSS_REPO_STEP_ONE]
    beside = session.with_name("s2")
    beside.mkdir()
    assert found(beside, row(whole)) == [], "the session beside it has no copy"


@pytest.mark.parametrize("text", ["{", "[]", "{}", '{"plan": {"spec_version": 2}}', '{"plan": 1, "session": 2}', "\u00ff"])
def test_a_copy_that_cannot_be_read_still_marks_the_session(session, text):
    fields(session, text)
    assert found(session, row(f"`{TARGET}`")) == ASKED
    (session / "QZX-S01-01-Fields.json").write_bytes(b"\xff\xfe{")
    assert found(session, row(f"`{TARGET}`")) == ASKED


def test_a_copy_of_version_1_changes_nothing(session):
    fields(session, version=1)
    assert found(session, row(f"`{TARGET}`")) == []


# --- a file that no repository places ---

def test_the_warning_for_an_undecided_repository_follows_the_same_table():
    def undecided(cell):
        text = TASK.format(output=f"`{TARGET}`", rows=row(cell), step="1. Read the notes.")
        return [(hit.rule, hit.severity) for hit in lint.lint_text(text, "QZX-S01-01-01-Sonnet-Fix.md")]
    assert undecided(f"`{TARGET}`") == undecided(f"`./{TARGET}`") == []
    assert undecided(f"`{TARGET}` lines 1-9") == [(rules.RULE_CROSS_REPO_BINDING, lint.SEVERITY_WARNING)]


def test_the_linter_offers_the_names_that_its_callers_use():
    for name in ("_cross_repo_findings", "_resolve", "RULE_CROSS_REPO_BINDING", "RULE_CROSS_REPO_STEP_ONE", "RULE_CROSS_REPO_PARSER", "RULE_CROSS_REPO_LINE_REF"):
        assert getattr(lint, name) is getattr(rules, name)
