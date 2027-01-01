"""Tests for scripts/left_out_checks.py: the checks that a session with a fields copy leaves out, the head line that counts
them, the line of the build gate `dependencies`, and the readers of a bracket expression and of a group in braces.

A real build writes the plan once. Each case copies its folder and changes a field, a generated line or a text.
"""

import re
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import left_out_checks as loc
import lint_verification_gates as lvg
import plan_build as pb
from test_render_rows import make_meta
from test_typed_build import Plan, late_session
from test_typed_surfaces import COPY, ORCHESTRATION, SESSION, SPRINT, TASK, Case, _build

SESSION_2 = "Sprint-01-LedgerCore/Session-02-WriteReport"
COPY_2 = f"{SESSION_2}/QZX-S01-02-Fields.json"
TASK_2 = f"{SESSION}/QZX-S01-01-02-Opus-IndexRows.md"
REPORT = f"{SESSION_2}/QZX-S01-02-01-Sonnet-ReportRows.md"
LINE = "Left out: {} checks for {} sessions with typed fields."
SIZE = len(loc.LEFT_OUT)


@pytest.fixture(scope="module")
def built_plan(tmp_path_factory):
    return _build(tmp_path_factory.mktemp("left-out"))


@pytest.fixture
def plan(built_plan, tmp_path):
    shutil.copytree(built_plan / "planwise", tmp_path / "orchard" / "planwise")
    shutil.copytree(built_plan / "docs", tmp_path / "orchard" / "docs")
    return Case(tmp_path / "orchard")


def files_of(plan, check):
    return {finding["file"] for finding in lvg.lint_plan(plan.root, execute=False) if finding["check"] == check}


def cli(plan, *extra):
    done = subprocess.run([sys.executable, "-B", lvg.__file__, str(plan.root), "--no-execute", *extra],
                          capture_output=True, encoding="utf-8", check=False)
    return done.returncode, done.stdout.splitlines(), done.stderr


def drop(plan, *copies):
    for rel in copies:
        (plan.root / rel).unlink()


def lint_lines(tmp_path, command):
    """The findings and the gates of a task file of version 1 whose one gate is `command`."""
    (tmp_path / "target.md").write_text("foo(bar\n", encoding="utf-8")
    (tmp_path / "TASK-01.md").write_text(
        f"# Task: Fixture\n\n## Verification Commands\n\n**After:**\n```bash\n{command}   # pre-edit: 0 -> expect 1\n```\n", encoding="utf-8")
    findings, context = lvg._lint(tmp_path, True)
    return findings, context


# ---------------------------------------------------------------- the table

def test_each_number_of_the_table_is_a_registered_check():
    registered = {int(re.match(r"_check(\d+)_", check.__name__)[1]) for check in lvg.CHECK_REGISTRY}
    assert set(loc.LEFT_OUT) <= registered
    assert {32, 35, 42, 43, 44, 54, 56, 60} <= set(loc.LEFT_OUT) and 59 not in loc.LEFT_OUT


def test_each_check_names_a_field_that_a_task_can_hold():
    import scaffold_plan as sp
    known = {key for keys in sp.SCHEMA[2].values() for key in keys}
    for number, field in loc.LEFT_OUT.items():
        assert re.fullmatch(r"[a-z_]+(?:\[\])?(?:\.[a-z_]+(?:\[\])?)*", field), number
        assert set(field.replace("[]", "").split(".")) <= known, number


# ---------------------------------------------------------------- the filter

def test_a_generated_row_draws_no_check_44(plan):
    assert files_of(plan, 44) == files_of(plan, 60) == set()
    drop(plan, COPY, COPY_2)
    assert files_of(plan, 44) == {TASK, TASK_2, REPORT} and files_of(plan, 60) == {TASK_2}


def test_a_task_without_a_size_gate_draws_no_check_32(plan):
    lines = plan.read(TASK).split("\n")
    plan.write(TASK, "\n".join(line for line in lines if not re.search("measure_files|wc -[clmw]", line)))
    assert files_of(plan, 32) == set()
    drop(plan, COPY)
    assert files_of(plan, 32) == {TASK}


def test_only_the_session_without_a_copy_draws_the_hit(plan):
    drop(plan, COPY_2)
    assert files_of(plan, 44) == {REPORT}


def test_a_broken_copy_is_no_copy(plan):
    plan.write(COPY, "{")
    assert files_of(plan, 44) == {TASK, TASK_2}
    assert COPY in files_of(plan, 59)


@pytest.mark.parametrize("file, stays", [
    (TASK, False), (f"./{TASK}", False), (TASK.replace("/", "\\"), False), (f"{SESSION}/Outputs/x.md", False), (COPY, False),
    (SPRINT, True), ("QZX-Master-Plan.md", True), ("", True), (None, True), ("../else.md", True), (f"{SESSION}-Two/a.md", True)])
def test_a_hit_goes_by_the_folder_of_its_file(plan, file, stays):
    hit = {"check": 44, "severity": "WARNING", "file": file, "line": 1, "command": "", "message": ""}
    context = lvg.LintContext(plan_root=plan.root, execute=False)
    assert loc.leave_out(context, [hit]) == ([hit] if stays else [])
    other = [{**hit, "check": number} for number in (59, None, 7)]
    assert loc.leave_out(context, other) == other


def test_a_session_folder_as_the_root_of_the_lint(plan):
    found = lvg.lint_plan(plan.root / SESSION, execute=False)
    assert not [finding for finding in found if finding["check"] in loc.LEFT_OUT]


def test_the_functions_of_the_checks_still_find_the_hit(plan):
    from lint_gate_checks_dispatch import CHECKS
    check = next(check for check in CHECKS if check.__name__.startswith("_check44_"))
    assert {finding["file"] for finding in check(lvg.LintContext(plan_root=plan.root, execute=False))} == {TASK}


@pytest.mark.parametrize("number, command", [
    (3, "grep -c '(a|b)' docs/parse-notes.md"), (24, r"git diff | grep -v '^\+\+\+' | grep -c '^+'")])
def test_a_guess_about_a_pattern_is_left_out(plan, number, command):
    plan.fields(lambda task: task["criteria"][1]["checks"][0].update(command=command))
    assert files_of(plan, number) == set()
    row = "grep -c '^## Row Format' docs/parse-notes.md"
    plan.write(TASK, plan.read(TASK).replace(row, command))
    drop(plan, COPY)
    assert files_of(plan, number) == {TASK}


# ---------------------------------------------------------------- the head line

def test_the_head_line_is_the_fourth_and_counts_each_session(plan):
    _code, lines, _err = cli(plan)
    assert lines[0].startswith("Coverage:") and lines[2].startswith("Findings by check:")
    assert lines[3] == LINE.format(SIZE, 2)
    drop(plan, COPY_2)
    assert cli(plan)[1][3] == LINE.format(SIZE, 1)


def test_a_plan_of_version_1_prints_no_such_line(plan):
    drop(plan, COPY, COPY_2)
    assert not [line for line in cli(plan)[1] if line.startswith("Left out")]
    assert loc.left_out_line(SimpleNamespace()) == ""


def test_the_option_checks_counts_only_the_named_checks(plan):
    code, lines, _err = cli(plan, "--checks", "44")
    assert (code, lines[2:4]) == (0, ["No findings.", LINE.format(1, 2)])
    assert not [line for line in cli(plan, "--checks", "59")[1] if line.startswith("Left out")]
    drop(plan, COPY)
    code, lines, _err = cli(plan, "--checks", "44,59")
    assert code == 1 and lines[3] == LINE.format(1, 1) and "Check 44" in lines[2]


def test_the_line_stands_on_stdout_and_in_the_index_of_a_report_in_files(plan, tmp_path):
    index = tmp_path / "report.md"
    _code, lines, _err = cli(plan, "--out", str(index))
    assert lines[3:] == [LINE.format(SIZE, 2)]
    assert LINE.format(SIZE, 2) in index.read_text(encoding="utf-8").split("\n")


# ---------------------------------------------------------------- the gate `dependencies` of the build

def read_undeclared(plan):
    """The second task reads a file of the first one, and its header does not say so."""
    plan.swap(TASK_2, plan.line(TASK_2, "**Depends On:**"), "**Depends On:** None")
    row = plan.line(TASK_2, "| 1 | `")
    plan.swap(TASK_2, row, f"{row}\n| 2 | `src/orchard/parse.py` | 0.1 | ~0.1K | READ | the parser |")


def test_the_gate_says_left_out_when_each_session_has_a_copy(plan):
    read_undeclared(plan)
    status, figures, details = pb.gate_dependencies(plan.root)
    assert (status, details) == ("left_out", []) and re.fullmatch(r"error=0 warning=\d+ left_out=2", figures)


def test_the_gate_counts_the_sessions_when_only_some_have_a_copy(plan):
    read_undeclared(plan)
    drop(plan, COPY_2)
    assert pb.gate_dependencies(plan.root)[:2] == ("ok", "error=0 warning=0 left_out=1")
    shutil.copy2(plan.root / COPY, plan.root / COPY_2)  # a typed session 2 beside a session 1 without a copy
    drop(plan, COPY)
    status, figures, details = pb.gate_dependencies(plan.root)
    assert (status, figures.split()[0], figures.split()[-1]) == ("finding", "error=1", "left_out=1") and TASK_2 in details[0]


def test_the_gate_of_version_1_has_its_line_of_today(plan):
    drop(plan, COPY, COPY_2)
    assert pb.gate_dependencies(plan.root) == ("ok", "error=0 warning=1", [])
    read_undeclared(plan)
    status, figures, _details = pb.gate_dependencies(plan.root)
    assert status == "finding" and re.fullmatch(r"error=1 warning=\d+", figures)


def test_an_error_outside_the_typed_sessions_is_still_a_finding(plan):
    hit = {"check": 60, "severity": "ERROR", "file": SPRINT, "line": 1, "command": "", "message": "m"}
    assert pb.gate_dependencies(plan.root, findings=[hit]) == ("finding", "error=1 warning=0 left_out=2", [f"{SPRINT}:1: Check 60 ERROR: m"])


def test_a_copy_that_cannot_be_used_counts_as_none(plan):
    plan.write(COPY_2, "[]")
    assert pb.gate_dependencies(plan.root)[1].endswith(" left_out=1")
    assert pb.gate_dependencies(plan.root)[0] == "ok"


def test_a_file_among_the_outputs_makes_no_session(plan):
    (plan.root / SESSION / "Outputs" / "Old-Orchestration.md").write_text(plan.read(ORCHESTRATION), encoding="utf-8")
    assert pb.gate_dependencies(plan.root)[0] == "left_out"


@pytest.mark.parametrize("change", [None, make_meta])
def test_a_build_of_version_2_prints_left_out_and_no_empty_ok(tmp_path, capsys, change):
    plan = Plan(tmp_path, capsys)
    if change:
        change(plan)
    plan.fill()
    _code, lines = plan.run("build")
    line = next(line for line in lines if line.startswith("gate=dependencies "))
    assert line.startswith("gate=dependencies status=left_out files=") and line.endswith(" left_out=2")


def test_a_build_of_an_old_plan_with_one_typed_session_keeps_ok(tmp_path, capsys):
    plan = Plan(tmp_path, capsys)
    late_session(plan)
    plan.fill({("S01-01-01", name) for name in "OW"})
    _code, lines = plan.run("build")
    line = next(line for line in lines if line.startswith("gate=dependencies "))
    assert " status=ok " in line and line.endswith(" left_out=1")


# ---------------------------------------------------------------- a bracket expression

@pytest.mark.parametrize("command, hit", [
    ("grep -c 'foo[(]bar' target.md", False),
    ("grep -c 'foo[()]bar' target.md", False),
    ("grep -c 'foo[^)]' target.md", False),
    ("grep -c '[])(]' target.md", False),
    ("grep -c '[^](]' target.md", False),
    ("grep -c '[[:punct:](]' target.md", False),
    ("grep -c '[[:space:]]' target.md", False),
    (r"grep -c 'foo[\(]bar' target.md", False),
    ("grep -Ec 'foo[(]bar' target.md", False),
    ("grep -c 'foo(bar' target.md", True),
    ("grep -c '[(]foo(bar)' target.md", True),
    (r"grep -c 'foo[a\](b' target.md", True),
    (r"grep -c 'foo\[(]' target.md", True),
    ("grep -c '[abc(' target.md", True),
    ("grep -c '[[:space:](' target.md", True),
    (r"grep -c '[(]\|bar' target.md", True),
])
def test_a_literal_bracket_in_a_basic_pattern_is_no_error(tmp_path, command, hit):
    findings, _context = lint_lines(tmp_path, command)
    assert bool([finding for finding in findings if finding["check"] == 3]) is hit


def test_a_broken_bracket_expression_ends_in_no_traceback(tmp_path):
    findings, context = lint_lines(tmp_path, "grep -c '[abc' target.md")
    assert not [finding for finding in findings if finding["check"] == 3] and len(context.commands) == 1


# ---------------------------------------------------------------- a group in braces

@pytest.mark.parametrize("command", [
    "{ grep -c x target.md; }",
    "{ grep -c '}' target.md; }",
    "{ grep -c x target.md; echo '}'; } > out.txt",
    "{ a; { grep -c \"}\" target.md; }; }",
    "{ cmd; }",
    "{ cmd1; cmd2; } > out.txt",
    "{ cmd & }",
])
def test_a_group_in_braces_is_refused_like_a_pipeline_and_is_no_slot(tmp_path, command):
    findings, context = lint_lines(tmp_path, command)
    (gate,) = context.commands
    assert not gate.is_placeholder and gate.result["executed"] is False
    assert [finding["message"] for finding in findings if finding["check"] is None and "metacharacters" in finding["message"]]
    assert lvg.gate_counts(context) == (1, 0) and lvg.placeholder_gates(context) == []


@pytest.mark.parametrize("command, slot", [
    ("cat {file}", True), ("grep -c x {file} target.md", True), ("{ grep -c '}' {file}; }", True), ("{ grep -c '{file}' a.md; }", True),
    ("{ grep -c '}' <path>; }", True), ("cat { file name } && { ls; }", True), ("cat {this one; that one;}", True), ("cat { path }", True),
    ("grep -c x ${VAR}", False), ("python -m pytest tests/test_{a,b}.py", False)])
def test_a_slot_stays_a_placeholder_and_shell_text_is_none(command, slot):
    assert lvg._holds_slot(command) is slot
