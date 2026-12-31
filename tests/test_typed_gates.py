"""Tests for scripts/typed_gates.py: the records of the typed checks, what the linter runs of them, and the readers of a generated comment.

A real build writes the plan once. Each case copies its folder and changes a field, a generated line or a text.
"""

import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import lint_gate_checks_commands as gate_commands
import lint_gate_checks_ownset as ownset
import lint_verification_gates as lvg
import typed_gates
from plan_checks import run_checks
from test_render_rows import make_meta
from test_typed_surfaces import COPY, SESSION, TASK, Case, _build

SESSION_2 = "Sprint-01-LedgerCore/Session-02-WriteReport"
REPORT = f"{SESSION_2}/QZX-S01-02-01-Sonnet-ReportRows.md"
COUNT = "grep -c '^## Row Format' docs/parse-notes.md"


@pytest.fixture(scope="module")
def built_plan(tmp_path_factory):
    return _build(tmp_path_factory.mktemp("gates"))


@pytest.fixture
def plan(built_plan, tmp_path):
    shutil.copytree(built_plan / "planwise", tmp_path / "orchard" / "planwise")
    shutil.copytree(built_plan / "docs", tmp_path / "orchard" / "docs")
    return Case(tmp_path / "orchard")


def gates(plan, rel=TASK):
    return [command for command in lvg.extract_commands(plan.root) if command.file == rel]


def change(plan, **more):
    """Change the check C2.1 of the first task in the copy."""
    plan.fields(lambda task: task["criteria"][1]["checks"][0].update(more))


def second(plan):
    found = [gate for gate in gates(plan) if gate.check_id == "C2.1"]
    assert len(found) == 1
    return found[0]


def number_of(plan, rel, start, last=False):
    hits = [n for n, line in enumerate(plan.read(rel).split("\n"), 1) if line.startswith(start)]
    return hits[-1 if last else 0]


# ---------------------------------------------------------------- one record per typed check

def test_two_typed_checks_and_a_setup_command_give_two_gates(plan):
    plan.fields(lambda task: task["steps"][0].update(runs=[{"command": "git status --short", "expect": ["exit 0"]}]))
    plan.step("- **Runs:** `git status --short` → expect exit 0")
    found = gates(plan)
    assert [(gate.check_id, gate.command, gate.block, gate.is_gate) for gate in found] == [
        ("C1.1", "python -m pytest tests/test_parse.py", "After", True), ("C2.1", COUNT, "After", True)]
    assert [(gate.kind, gate.expect, gate.folder, gate.shell) for gate in found] == [("work", ("exit 0",), ".", "bash"), ("work", ("= 1",), ".", "bash")]


def test_a_record_stands_at_its_comment_in_the_after_block(plan):
    gate = second(plan)
    line = plan.read(TASK).split("\n")[gate.line - 1]
    assert line == f"> {gate.comment}" and "→ expect == 1;" in line and gate.line == number_of(plan, TASK, "> # C2.1 · ", last=True)
    assert lvg._parse_expectation(gate.comment).value == 1


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_a_missing_comment_gives_the_line_of_the_section(plan, newline):
    text = plan.read(TASK).replace("# C2.1 · ", "# C2.10 · ").replace("\n", newline)
    plan.write(TASK, text)
    gate = second(plan)
    assert gate.line == number_of(plan, TASK, "## Verification Commands") and gate.is_gate
    assert lvg._parse_expectation(gate.comment).value == 1 and "\r" not in gate.comment


def test_a_file_without_the_section_still_gives_each_record(plan):
    text = plan.read(TASK)
    start = text.index("## Verification Commands")
    plan.write(TASK, text[:start] + text[text.index("## Success Criteria"):])
    assert [(gate.check_id, gate.line, gate.is_gate) for gate in gates(plan)] == [("C1.1", 1, True), ("C2.1", 1, True)]


def test_a_check_with_a_method_gives_no_record(plan):
    assert gates(plan, f"{SESSION}/QZX-S01-01-02-Opus-IndexRows.md") == []
    plan.fields(lambda task: task.update(criteria=[]))
    assert gates(plan) == []


def test_a_check_on_a_claim_runs_the_command_of_the_claim(plan):
    def settle(task):
        check = task["criteria"][1]["checks"][0]
        del check["command"]
        check["expect"] = ["{claim:K1}"]
    plan.fields(settle)
    assert second(plan).command == "grep -rlc ledger src"


def test_a_check_takes_its_own_folder_and_shell_and_else_those_of_the_task(plan):
    plan.fields(lambda task: task.update(folder="src", shell="pwsh"))
    change(plan, folder="docs", shell="bash")
    assert [(gate.folder, gate.shell) for gate in gates(plan)] == [("src", "pwsh"), ("docs", "bash")]


def test_a_check_without_an_id_has_the_one_that_the_build_prints(plan):
    plan.fields(lambda task: task["criteria"][1]["checks"][0].pop("id"))
    assert second(plan).line == number_of(plan, TASK, "> # C2.1 · ", last=True)


def test_two_tasks_with_one_check_give_a_record_each(plan):
    text = plan.read(COPY).replace('"method": "Read the new part"', f'"command": "{COUNT}"')
    plan.write(COPY, text)
    assert [gate.command for gate in lvg.extract_commands(plan.root)].count(COUNT) == 2


def test_an_owner_other_than_the_runner_keeps_its_gate(plan):
    change(plan, owner="orchestrator")
    plan.write(TASK, plan.read(TASK).replace("# C2.1 · runner", "# C2.1 · orchestrator"))
    assert "orchestrator" in second(plan).comment


def test_a_fact_stands_with_its_value_and_an_open_slot_makes_a_placeholder(plan):
    change(plan, command="grep -c x {fact:notes}")
    copy = plan.read(COPY).replace('"facts": [', '"facts": [{"id": "notes", "kind": "path", "value": "docs/orchard-guide.md"}, ', 1)
    plan.write(COPY, copy)
    assert second(plan).command == "grep -c x docs/orchard-guide.md" and not second(plan).is_placeholder
    change(plan, command="git diff {base} -- docs")
    assert second(plan).is_placeholder


def test_a_path_of_the_session_reads_as_the_task_file_prints_it(plan):
    (gate,) = gates(plan, REPORT)
    assert f"> {gate.command}\n" in plan.read(REPORT) and gate.is_placeholder


@pytest.mark.parametrize("wrong", [
    {"command": 5}, {"command": "  "}, {"command": ["ls"]}, {"expect": 7}, {"expect": None}, {"folder": 3}, {"shell": []}, {"id": 4}, {"fails_on": ["x"]},
    {"command": "grep -c x {fact:nowhere}"}, {"expect": ["{claim:K9}"]}])
def test_a_field_of_a_wrong_type_ends_in_no_traceback(plan, wrong):
    change(plan, **wrong)
    assert "C1.1" in [gate.check_id for gate in gates(plan)]
    lvg.lint_plan(plan.root)


def test_a_broken_name_of_the_session_is_told_and_not_run(plan):
    copy = plan.read(COPY).replace('"name": "LedgerCore"', '"name": 5').replace("docs/parse-notes.md\"", "Outputs/x.md\"")
    plan.write(COPY, copy)
    assert len(gates(plan)) == 2
    lvg.lint_plan(plan.root)


# ---------------------------------------------------------------- what else is read

def test_each_other_section_of_a_typed_file_is_read_as_before(plan):
    plan.write(TASK, plan.read(TASK) + "\n## Exit Criteria\n\n- `grep -c Row docs/orchard-guide.md`\n")
    assert [gate.command for gate in gates(plan) if not gate.check_id] == ["grep -c Row docs/orchard-guide.md"]


def test_a_session_without_a_copy_is_read_as_text_beside_one_with_a_copy(plan):
    (plan.root / SESSION_2 / "QZX-S01-02-Fields.json").unlink()
    assert gates(plan, REPORT) == lvg.extract_file_commands(plan.root / REPORT, plan.root) != []
    assert [gate.check_id for gate in gates(plan)] == ["C1.1", "C2.1"]


def test_a_copy_that_cannot_be_used_leaves_the_text(plan):
    plan.write(COPY, "{")
    assert gates(plan) == lvg.extract_file_commands(plan.root / TASK, plan.root) != []


def test_the_context_of_the_lint_reads_the_copy_once(plan):
    _findings, context = lvg._lint(plan.root, execute=False)
    assert [gate.check_id for gate in context.commands if gate.file == TASK] == ["C1.1", "C2.1"]
    assert plan.root / SESSION in vars(context)["_fields_copies"]


def test_check_2_skips_a_typed_check_and_a_row_of_the_success_criteria(plan):
    plan.swap(TASK, "- [ ] C1 (must): ", f"- [ ] `{COUNT}` → expect 1\n- [ ] C1 (must): ")

    def found():
        return [finding for finding in lvg.lint_plan(plan.root, execute=False) if finding["check"] == 2 and finding["file"] == TASK]

    assert found() == []
    (plan.root / COPY).unlink()
    assert {finding["command"] for finding in found()} >= {COUNT}


# ---------------------------------------------------------------- the run

def test_the_linter_runs_a_check_in_its_folder_and_never_a_setup_command(plan, monkeypatch):
    calls, real = [], lvg.run_command
    monkeypatch.setattr(lvg, "run_command", lambda argv, **more: calls.append((argv, Path(more["cwd"]))) or real(argv, **more))
    plan.fields(lambda task: task["steps"][0].update(runs=[{"command": "git status --short"}]))
    change(plan, command="grep -c Ledger orchard-guide.md", folder="docs")
    _findings, context = lvg._lint(plan.root, execute=True)
    result = next(gate for gate in context.commands if gate.check_id == "C2.1").result
    assert result["executed"] and int(result["stdout"]) >= 1
    assert (["grep", "-c", "Ledger", "orchard-guide.md"], plan.project / "docs") in calls
    assert not [argv for argv, _cwd in calls if argv[0] == "git"]


def test_a_check_without_a_folder_runs_from_the_project_root(plan):
    change(plan, command="ls docs/orchard-guide.md")
    _findings, context = lvg._lint(plan.root, execute=True)
    gate = next(gate for gate in context.commands if gate.check_id == "C2.1")
    assert gate.result["executed"] and gate.result["returncode"] == 0 and context.base_of(gate) == plan.project


@pytest.mark.parametrize(("folder", "at"), [
    ("Outputs", f"{SESSION}/Outputs"), ("./docs/", None), ("docs\\", None), ("{fact:place}", None)])
def test_each_spelling_of_a_folder_is_reached(plan, folder, at):
    plan.write(COPY, plan.read(COPY).replace('"facts": [', '"facts": [{"id": "place", "kind": "path", "value": "docs"}, ', 1))
    change(plan, folder=folder)
    context = lvg.LintContext(plan_root=plan.root, execute=False)
    assert Path(context.base_of(second(plan))) == (plan.root / at if at else plan.project / "docs")


@pytest.mark.parametrize("command", [
    "ls docs\nls src", "ls docs | wc -l", "ls $HOME", "ls `pwd`", "grep -c x \\\n  docs/orchard-guide.md"])
def test_a_command_that_only_a_shell_can_read_is_one_record_and_is_not_run(plan, command):
    change(plan, command=command)
    findings, context = lvg._lint(plan.root, execute=True)
    (gate,) = [gate for gate in context.commands if gate.check_id == "C2.1"]
    assert gate.command == command
    if "\\\n" not in command:
        assert not gate.result["executed"] and [f for f in findings if f["severity"] == "UNCERTAIN" and f["command"] == command]


@pytest.mark.parametrize("command", ["grep -c TODO docs/a.md  # today\ngrep -c DONE docs/a.md", "ls docs\nls src  # both\nls lib"])
def test_a_comment_behind_one_line_of_a_command_keeps_the_later_lines(plan, command):
    change(plan, command=command)
    _findings, context = lvg._lint(plan.root, execute=True)
    (gate,) = [gate for gate in context.commands if gate.check_id == "C2.1"]
    assert gate.command == re.sub(r"  # \w+", "", command) and not gate.result["executed"]


def test_a_command_of_another_shell_is_not_run(plan):
    change(plan, command="ls docs", shell="pwsh")
    _findings, context = lvg._lint(plan.root, execute=True)
    gate = next(gate for gate in context.commands if gate.check_id == "C2.1")
    assert not gate.result["executed"] and "pwsh" in gate.result["reason"]


def test_the_command_line_ends_without_a_traceback(plan):
    done = subprocess.run([sys.executable, "-B", str(Path(lvg.__file__)), str(plan.root)], capture_output=True, text=True, encoding="utf-8", check=False)
    assert "Traceback" not in done.stderr and "Coverage: " in done.stdout


# ---------------------------------------------------------------- the readers of a comment

FRONT = "# C1.1 · runner · invariant: → expect "


@pytest.mark.parametrize("behind", ["when: empty", "exempt: no output", "reads: nothing", "record: 0 rows", "tool: grep >= 3", "fails on >= 4 columns", "base: the 0 state"])
def test_both_readers_stop_behind_the_expected_value(behind):
    for value, absence in (("exit 1", False), ("empty", True), ("== 0", True), (">= 2", False)):
        note = f"{FRONT}{value}; {behind}"
        assert gate_commands._is_absence_gate(note) == absence == ownset._is_absence_gate(note), note
        read = gate_commands._parse_expectation(note)
        assert (read.value if read else None) == {"== 0": 0, ">= 2": 2}.get(value), note


@pytest.mark.parametrize(("note", "value", "absence"), [
    ("# expect 0", 0, True), ("# pre-edit: 3 → expect no output", None, True), ("# expect >= 1; the old file is empty", 1, False), ("# expect: 2 rows, no more", 2, False),
    ("# MUST be empty; exit 1", None, True), ("# expect the list; empty", None, True), ("# owner: runner. expect 4; when done, 0", 4, False), ("7", 7, False)])
def test_a_comment_of_an_old_plan_reads_as_it_did(note, value, absence):
    read = gate_commands._parse_expectation(note)
    assert ((read.value if read else None), gate_commands._is_absence_gate(note)) == (value, absence)


def test_the_linter_offers_the_moved_names():
    assert lvg.ExtractedCommand is typed_gates.ExtractedCommand and lvg._looks_like_command is typed_gates.looks_like_command
    assert lvg._is_absence_gate is gate_commands._is_absence_gate and lvg._parse_expectation is gate_commands._parse_expectation


def test_a_meta_plan_gives_the_command_that_its_files_print(tmp_path):
    plan = Case(_build(tmp_path, make_meta))
    folder = next(plan.root.rglob("Sprint-01-*")).parent  # the root of a Meta plan
    found = [gate for gate in lvg.extract_commands(plan.root) if gate.check_id]
    assert sorted(gate.check_id for gate in found) == ["C1.1", "C1.1", "C2.1"]
    for gate in found:
        lines = plan.read(gate.file).split("\n")
        assert lines[gate.line - 2] == f"> {gate.command}" and lines[gate.line - 1] == f"> {gate.comment}"
    assert not [row for row in run_checks(folder, project_root=plan.project) if row["check"] == "loose-command"]
