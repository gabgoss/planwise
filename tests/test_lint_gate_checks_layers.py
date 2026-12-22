"""Tests for the layer-comparison lint checks in ``lint_gate_checks_layers``.

Check 54 gets one known-bad fixture that must produce a finding naming it (the
mutation control) and the same fixture repaired, which must produce none for it (the
positive control). The fixtures are built in temporary directories.

Checks 72 to 74 size a single-task brief for the turn cap. Each has a known-bad arm built
from real task lines, a repaired arm and a silent arm, on one-task temporary plans.

Checks 57 and 58 read three layers of a rendered plan, so their fixture is a two-sprint
plan that ``scaffold_plan.render_all`` renders, the real producer of all three layers.
Each case copies that tree, changes one cell, and lints the copy. Checks 59 and 60 use the
same fixture, and the cross-session cases of Check 60 add a second session to sprint one.
"""

import copy
import re
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from io import StringIO
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import lint_gate_checks_layers as layers_module
import lint_verification_gates as lint_module
import scaffold_plan
from lint_verification_gates import lint_plan

HEADER = "| Priority | File | KiB | ~Tokens | Purpose |\n|---|---|---:|---:|---|\n"


def _task(rows=(), steps="1. Read `docs/x.md`.\n", output="`out/result.md`"):
    table = HEADER + "".join(f"{row}\n" for row in rows) if rows else ""
    return (
        "# Task: Fixture\n\n"
        f"**Output:** {output}\n\n"
        "## Objective\n\nDo the work.\n\n"
        f"## Required Context\n\n{table}\n"
        f"## Execution Steps\n\n{steps}\n"
    )


def _row(cell, purpose="purpose"):
    return f"| 1 | {cell} | 1.0 | ~0.3K | {purpose} |"


def _lint(text, name="TASK-01-Fixture.md"):
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / name).write_text(text, encoding="utf-8", newline="\n")
        with redirect_stderr(StringIO()):
            return [f for f in lint_plan(Path(tmp), execute=False) if f["check"] == 54]


class TestCheck54StepReadsWithoutRow(unittest.TestCase):
    def test_bad_read_with_no_required_context_row(self):
        findings = _lint(_task([_row("`other/y.md` — whole")]))
        self.assertEqual([(f["check"], f["severity"]) for f in findings], [(54, "WARNING")])
        self.assertIn("docs/x.md", findings[0]["message"])

    def test_bad_read_with_no_required_context_table(self):
        self.assertEqual(len(_lint(_task())), 1)

    def test_good_task_with_no_required_context_heading_is_skipped(self):
        text = _task().replace("## Required Context", "## Background", 1)
        self.assertEqual(_lint(text), [])

    def test_good_row_present(self):
        self.assertEqual(_lint(_task([_row("`docs/x.md` — whole")])), [])

    def test_good_row_names_a_longer_path_that_ends_with_the_read(self):
        self.assertEqual(_lint(_task([_row("`repo/docs/x.md` — whole")])), [])

    def test_bad_row_names_only_a_substring_of_the_file_name(self):
        self.assertEqual(len(_lint(_task([_row("`docs/xx.md` — whole")]))), 1)

    def test_good_row_with_a_heading_qualifier(self):
        self.assertEqual(_lint(_task([_row("`docs/x.md#Summary` — one section")])), [])

    def test_good_command_row_whose_scope_names_the_path(self):
        row = _row("Grep `pattern='Check'` `path='docs/x.md'`", "command corpus")
        self.assertEqual(_lint(_task([row])), [])

    def test_good_row_names_a_folder_that_holds_the_read(self):
        self.assertEqual(_lint(_task([_row("`docs/` — every file")])), [])

    def test_good_output_path_is_exempt(self):
        text = _task(steps="1. Write `out/result.md`.\n")
        self.assertEqual(_lint(text), [])

    def test_good_placeholder_path_is_exempt(self):
        self.assertEqual(_lint(_task(steps="1. Read `{plan_path}/docs/x.md`.\n")), [])

    def test_good_glob_path_is_exempt(self):
        self.assertEqual(_lint(_task(steps="1. Read `docs/*.md`.\n")), [])

    def test_good_bare_folder_span_is_ignored(self):
        self.assertEqual(_lint(_task(steps="1. Move the file to `Archive/` when done.\n")), [])

    def test_good_non_path_span_is_ignored(self):
        self.assertEqual(_lint(_task(steps="1. Run `git status` and note e.g. `v1.2`.\n")), [])

    def test_bad_path_argument_of_a_tool_call(self):
        steps = "1. Run `Grep pattern='abc' path='docs/z.md'`.\n"
        findings = _lint(_task(steps=steps))
        self.assertEqual(len(findings), 1)
        self.assertIn("docs/z.md", findings[0]["message"])

    def test_good_wrong_line_is_skipped(self):
        self.assertEqual(_lint(_task(steps="1. WRONG: read `docs/x.md` by hand.\n")), [])

    def test_good_base_marker_line_is_skipped(self):
        steps = "1. Read `docs/x.md` for `ES_S01_BASE`.\n"
        self.assertEqual(_lint(_task(steps=steps)), [])

    def test_fenced_read_is_not_seen(self):
        steps = "1. Run:\n```\nRead `docs/x.md`\n```\n"
        self.assertEqual(_lint(_task(steps=steps)), [])

    def test_one_finding_per_path(self):
        steps = "1. Read `docs/x.md`.\n2. Read `docs/x.md` again.\n"
        self.assertEqual(len(_lint(_task(steps=steps))), 1)

    def test_two_paths_give_two_findings(self):
        steps = "1. Read `docs/x.md` and `docs/y.md`.\n"
        self.assertEqual(len(_lint(_task(steps=steps))), 2)

    def test_a_file_that_is_not_a_task_is_not_read(self):
        text = _task().replace("# Task: Fixture", "# Notes: Fixture", 1)
        self.assertEqual(_lint(text), [])


PARSE_REL = "Sprint-01-LedgerCore/Session-01-ReadPath/Outputs/QZX-parse.md"
SPRINT_ONE = "Sprint-01-LedgerCore"
SPRINT_TWO = "Sprint-02-LedgerExtras"
SPRINT_ONE_PLAN = f"{SPRINT_ONE}/QZX-S01-Sprint-Plan.md"
SPRINT_TWO_PLAN = f"{SPRINT_TWO}/QZX-S02-Sprint-Plan.md"
ORCHESTRATION_ONE = f"{SPRINT_ONE}/Session-01-ReadPath/QZX-S01-01-Orchestration.md"
TASK_ONE_TWO = f"{SPRINT_ONE}/Session-01-ReadPath/QZX-S01-01-02-Opus-IndexRows.md"
TASK_TWO_ONE = f"{SPRINT_TWO}/Session-01-Extras/QZX-S02-01-01-Sonnet-UseParse.md"
# The cells below are the producer's own rendering of task 2's dependency on task 1.
INDEX_ROW = "| 2 | IndexRows: Step 2 of the ledger | Opus | ~22K | 01 |"
USE_ROW_CELL = "| ~21K | cross-sprint: QZX-S01-01-01 |"
REFS_LINE = f"**Cross-Sprint Refs:** ['{PARSE_REL}']\n"


def _fixture_task(number, name, agent, deps, outputs, rc_path="src/orchard/ledger.py", **extra):
    task = {
        "number": number, "name": name, "title": f"Step {number} of the ledger", "agent": agent,
        "estimate_k": 20 + number, "depends_on": deps, "outputs": outputs,
        "required_context": [{"priority": 1, "path": rc_path, "kib": 4.0, "tokens_k": 1.5, "purpose": "the module"}],
    }
    task.update(extra)
    return task


def _plan_spec():
    """Invented sample vocabulary: two sprints, one session each. Sprint two's one task reads a
    file that sprint one's first task produces, so it carries a ``cross-sprint:`` dependency
    and a ``Cross-Sprint Refs`` field."""
    return {
        "plan_name": "OrchardLedger", "abbrev": "QZX", "created": "2030-01-15", "ordering": "Sprint one then two",
        "sprints": [
            {"number": 1, "name": "LedgerCore", "purpose": "Build the core", "sessions": [
                {"number": 1, "name": "ReadPath", "objective": "Read the ledger", "mode": "DELEGATED",
                 "prerequisite": "None (first session)",
                 "tasks": [_fixture_task(1, "ParseRows", "Sonnet", [], ["src/orchard/parse.py", "Outputs/QZX-parse.md"]),
                           _fixture_task(2, "IndexRows", "Opus", [1], ["src/orchard/index.py"])]}]},
            {"number": 2, "name": "LedgerExtras", "purpose": "Extend the core", "sessions": [
                {"number": 1, "name": "Extras", "objective": "Use the parser", "mode": "DELEGATED",
                 "prerequisite": "Sprint one",
                 "tasks": [_fixture_task(1, "UseParse", "Sonnet", ["cross-sprint: QZX-S01-01-01"], ["src/orchard/use.py"],
                                         rc_path=PARSE_REL, cross_sprint_refs=[PARSE_REL])]}]},
        ],
    }


class _RenderedPlan(unittest.TestCase):
    """Base for the cases that lint a copy of the rendered two-sprint plan with one cell changed."""

    @classmethod
    def setUpClass(cls):
        spec = _plan_spec()
        assert scaffold_plan.lint_spec(spec, scaffold_plan.DEFAULT_TEMPLATES) == []
        cls._tmp = tempfile.TemporaryDirectory()
        cls.template = Path(cls._tmp.name) / "plan"
        files, _rec = scaffold_plan.render_all(spec, scaffold_plan.DEFAULT_TEMPLATES)
        scaffold_plan.write_tree(files, cls.template)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def lint(self, check, *edits):
        """Findings of ``check`` on a copy of the plan after each ``(file, old, new)`` edit.
        Each ``old`` must occur exactly once, so an edit that missed its cell fails loudly."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "plan"
            shutil.copytree(self.template, root)
            for rel, old, new in edits:
                path = root / rel
                text = path.read_text(encoding="utf-8")
                self.assertEqual(text.count(old), 1, f"{rel} holds {old!r} {text.count(old)} times")
                path.write_text(text.replace(old, new), encoding="utf-8", newline="\n")
            with redirect_stderr(StringIO()):
                return [f for f in lint_plan(root, execute=False) if f["check"] == check]


class TestCheck57DependsOnLayersDisagree(_RenderedPlan):
    def test_good_all_layers_agree(self):
        self.assertEqual(self.lint(57), [])

    def test_bad_one_sprint_plan_cell_differs(self):
        findings = self.lint(57, (SPRINT_ONE_PLAN, INDEX_ROW, INDEX_ROW.replace("| 01 |", "| - |")))
        self.assertEqual([(f["check"], f["severity"]) for f in findings], [(57, "ERROR")])
        self.assertEqual(findings[0]["file"], TASK_ONE_TWO)
        self.assertIn("QZX-S01-01-02", findings[0]["message"])
        self.assertIn("the Sprint Plan Session Details: -", findings[0]["message"])

    def test_bad_one_orchestration_cell_differs(self):
        findings = self.lint(57, (ORCHESTRATION_ONE, INDEX_ROW, INDEX_ROW.replace("| 01 |", "| 03 |")))
        self.assertEqual([(f["check"], f["severity"]) for f in findings], [(57, "ERROR")])
        self.assertIn("the Orchestration Session Task List: 3", findings[0]["message"])

    def test_bad_the_task_header_differs(self):
        findings = self.lint(57, (TASK_ONE_TWO, "**Depends On:** 01\n", "**Depends On:** -\n"))
        self.assertEqual([(f["check"], f["severity"]) for f in findings], [(57, "ERROR")])
        self.assertIn("the task header: -", findings[0]["message"])

    def test_bad_a_cross_sprint_entry_dropped_from_the_sprint_plan(self):
        findings = self.lint(57, (SPRINT_TWO_PLAN, USE_ROW_CELL, "| ~21K | - |"))
        self.assertEqual([(f["check"], f["severity"]) for f in findings], [(57, "ERROR")])
        self.assertEqual(findings[0]["file"], TASK_TWO_ONE)

    def test_bad_the_prefix_differs(self):
        edit = (SPRINT_TWO_PLAN, USE_ROW_CELL, "| ~21K | cross-session: QZX-S01-01-01 |")
        self.assertEqual(len(self.lint(57, edit)), 1)

    def test_good_leading_zero_equals_bare_number(self):
        self.assertEqual(self.lint(57, (SPRINT_ONE_PLAN, INDEX_ROW, INDEX_ROW.replace("| 01 |", "| 1 |"))), [])

    def test_good_a_missing_layer_is_skipped(self):
        renamed = (SPRINT_ONE_PLAN, "## Session Details", "## Session Notes")
        self.assertEqual(self.lint(57, renamed), [])

    def test_bad_the_remaining_layers_still_compare_when_one_is_missing(self):
        renamed = (SPRINT_ONE_PLAN, "## Session Details", "## Session Notes")
        orchestration = (ORCHESTRATION_ONE, INDEX_ROW, INDEX_ROW.replace("| 01 |", "| - |"))
        self.assertEqual(len(self.lint(57, renamed, orchestration)), 1)


class TestCheck58CrossSprintReadWithoutRefsField(_RenderedPlan):
    def test_good_field_present(self):
        self.assertEqual(self.lint(58), [])

    def test_bad_field_missing(self):
        findings = self.lint(58, (TASK_TWO_ONE, REFS_LINE, ""))
        self.assertEqual([(f["check"], f["severity"]) for f in findings], [(58, "WARNING")])
        self.assertEqual(findings[0]["file"], TASK_TWO_ONE)
        self.assertIn(PARSE_REL, findings[0]["message"])

    def test_good_a_row_under_the_tasks_own_sprint_needs_no_field(self):
        own = f"{SPRINT_TWO}/Session-01-Extras/Outputs/QZX-use.md"
        edits = ((TASK_TWO_ONE, REFS_LINE, ""), (TASK_TWO_ONE, f"| 1 | `{PARSE_REL}` |", f"| 1 | `{own}` |"))
        self.assertEqual(self.lint(58, *edits), [])


TASK_ONE_ONE = f"{SPRINT_ONE}/Session-01-ReadPath/QZX-S01-01-01-Sonnet-ParseRows.md"
# The producer's own rendering of task 2's Output line and its Write-Set row in sprint one.
INDEX_OUTPUT = "**Output:** `src/orchard/index.py`\n"
INDEX_WRITE_ROW = "| `src/orchard/index.py` | QZX-S01-01-02 |"
EXPECTED_PLACEHOLDER = "<!-- FILL: {What the subagent should produce - be specific about format and content} -->"
WRITE_SET_PROSE = "This declaration feeds the Master Plan's"
ALIAS_LEGEND = "`S` = `src/orchard/`\n\n"
# The producer's own rendering of the two layer rows in the Orchestration write-target table.
PARSE_MEMBER_ROW = "| L1 | {1} | `src/orchard/parse.py`, `Outputs/QZX-parse.md` |"
INDEX_MEMBER_ROW = "| L2 | {2} | `src/orchard/index.py` |"
EXTRA_MEMBER_ROW = "| L2 | {2} | `src/orchard/index.py`, `src/orchard/extra.py` |"
MEMBER_HEADER = "| Layer | Members | Member write-targets |"
EXTRA_OUTPUT = "**Output:** `src/orchard/index.py`, and `src/orchard/extra.py`\n"
NARROW_OUTPUT = "**Output:** `src/orchard/index.py` section 4 rows 1-2 only\n"
# The wider text of the fence the rule audit rendered: a section sign, a comma-joined list, a dependent pair.
FENCE_WIDE = "§4 rows 1 to 3, dependent pair, L159, L172-173, §1.17.6"
NO_WRITE_SET = (SPRINT_ONE_PLAN, "## Write-Set <!-- REQUIRED -->", "## Edited Files <!-- REQUIRED -->")


def _hook_row(path, task="QZX-S01-01-02"):
    return f"{INDEX_WRITE_ROW}\n| `{path}` | {task} |"


class TestCheck59WriteSetOutputExpectedOutputAgree(_RenderedPlan):
    def only(self, *edits):
        return self.lint(59, *edits)

    def test_good_the_rendered_plan_agrees(self):
        self.assertEqual(self.only(), [])

    def test_bad_a_write_set_path_missing_from_the_output_line(self):
        # The GWP shape: the Write-Set gives a hook file to the task, and its Output line names only the report.
        edits = ((SPRINT_ONE_PLAN, INDEX_WRITE_ROW, _hook_row(".claude/hooks/create.py")),)
        findings = self.only(*edits)
        self.assertEqual([(f["check"], f["severity"], f["file"]) for f in findings], [(59, "ERROR", TASK_ONE_TWO)])
        self.assertIn("'.claude/hooks/create.py'", findings[0]["message"])
        self.assertIn("QZX-S01-01-02", findings[0]["message"])
        self.assertEqual(findings[0]["line"], 7)

    def test_bad_the_output_line_names_only_the_report(self):
        edits = ((TASK_ONE_TWO, INDEX_OUTPUT, "**Output:** `Outputs/QZX-index.md`\n"),)
        findings = self.only(*edits)
        self.assertEqual([(f["severity"], f["file"]) for f in findings], [("ERROR", TASK_ONE_TWO)])
        self.assertIn("'src/orchard/index.py'", findings[0]["message"])

    def test_bad_two_tasks_write_one_file_and_neither_output_line_names_it(self):
        rows = f"{INDEX_WRITE_ROW}\n| `.claude/settings.json` | QZX-S01-01-01 |\n| `.claude/settings.json` | QZX-S01-01-02 |"
        findings = self.only((SPRINT_ONE_PLAN, INDEX_WRITE_ROW, rows))
        self.assertEqual(sorted(f["file"] for f in findings), sorted([TASK_ONE_ONE, TASK_ONE_TWO]))
        self.assertEqual({f["severity"] for f in findings}, {"ERROR"})

    def test_good_a_row_for_another_task_is_not_read_as_this_tasks(self):
        edits = ((SPRINT_ONE_PLAN, INDEX_WRITE_ROW, _hook_row("src/orchard/other.py", "QZX-S01-01-01")),)
        findings = self.only(*edits)
        self.assertEqual([f["file"] for f in findings], [TASK_ONE_ONE])

    def test_good_the_output_line_names_the_path_with_a_longer_prefix(self):
        long_output = "**Output:** `repo/src/orchard/index.py`\n"
        self.assertEqual(self.only((TASK_ONE_TWO, INDEX_OUTPUT, long_output)), [])

    def test_good_a_write_set_folder_holds_the_output_file(self):
        edits = ((SPRINT_ONE_PLAN, INDEX_WRITE_ROW, "| `src/orchard/` | QZX-S01-01-02 |"),)
        self.assertEqual(self.only(*edits), [])

    def test_good_an_output_folder_holds_the_write_set_file(self):
        self.assertEqual(self.only((TASK_ONE_TWO, INDEX_OUTPUT, "**Output:** `src/orchard/`\n")), [])

    def test_good_a_write_set_glob_is_not_compared(self):
        edits = ((SPRINT_ONE_PLAN, INDEX_WRITE_ROW, _hook_row("src/orchard/*.py")),)
        self.assertEqual(self.only(*edits), [])

    def test_good_an_alias_the_legend_expands_is_covered(self):
        edits = (
            (SPRINT_ONE_PLAN, WRITE_SET_PROSE, f"{ALIAS_LEGEND}{WRITE_SET_PROSE}"),
            (SPRINT_ONE_PLAN, INDEX_WRITE_ROW, "| `S/index.py` | QZX-S01-01-02 |"),
        )
        self.assertEqual(self.only(*edits), [])

    def test_bad_an_alias_the_legend_expands_names_the_full_path(self):
        edits = (
            (SPRINT_ONE_PLAN, WRITE_SET_PROSE, f"{ALIAS_LEGEND}{WRITE_SET_PROSE}"),
            (SPRINT_ONE_PLAN, INDEX_WRITE_ROW, "| `S/index.py` | QZX-S01-01-02 |"),
            (TASK_ONE_TWO, INDEX_OUTPUT, "**Output:** `Outputs/QZX-index.md`\n"),
        )
        findings = self.only(*edits)
        self.assertEqual(len(findings), 1)
        self.assertIn("'src/orchard/index.py'", findings[0]["message"])

    def test_good_a_task_with_no_output_line_is_skipped(self):
        edits = ((SPRINT_ONE_PLAN, INDEX_WRITE_ROW, _hook_row(".claude/hooks/create.py")),
                 (TASK_ONE_TWO, INDEX_OUTPUT, ""))
        self.assertEqual(self.only(*edits), [])

    def test_good_a_sprint_plan_with_no_write_set_is_skipped(self):
        # The Orchestration cell names the added path too, so only the Write-Set skip is under test.
        edits = ((SPRINT_ONE_PLAN, "## Write-Set <!-- REQUIRED -->", "## Edited Files <!-- REQUIRED -->"),
                 (TASK_ONE_TWO, INDEX_OUTPUT, EXTRA_OUTPUT),
                 (ORCHESTRATION_ONE, INDEX_MEMBER_ROW, EXTRA_MEMBER_ROW))
        self.assertEqual(self.only(*edits), [])

    def test_bad_an_output_path_no_write_set_row_covers(self):
        # The Orchestration cell names the added path too, so only the Write-Set branch fires.
        edits = ((TASK_ONE_TWO, INDEX_OUTPUT, EXTRA_OUTPUT),
                 (ORCHESTRATION_ONE, INDEX_MEMBER_ROW, EXTRA_MEMBER_ROW))
        findings = self.only(*edits)
        self.assertEqual([(f["severity"], f["file"]) for f in findings], [("WARNING", TASK_ONE_TWO)])
        self.assertIn("'src/orchard/extra.py'", findings[0]["message"])
        self.assertIn("Write-Set row", findings[0]["message"])

    def test_good_the_same_output_path_on_all_three_surfaces(self):
        edits = ((TASK_ONE_TWO, INDEX_OUTPUT, EXTRA_OUTPUT),
                 (SPRINT_ONE_PLAN, INDEX_WRITE_ROW, _hook_row("src/orchard/extra.py")),
                 (ORCHESTRATION_ONE, INDEX_MEMBER_ROW, EXTRA_MEMBER_ROW))
        self.assertEqual(self.only(*edits), [])

    def test_good_an_output_path_inside_an_outputs_folder_needs_no_row(self):
        edit = (TASK_ONE_TWO, INDEX_OUTPUT, "**Output:** `src/orchard/index.py`, and `Outputs/QZX-index.md`\n")
        self.assertEqual(self.only(edit), [])

    def test_bad_an_orchestration_member_path_missing_from_the_output_line(self):
        findings = self.only((ORCHESTRATION_ONE, INDEX_MEMBER_ROW, EXTRA_MEMBER_ROW))
        self.assertEqual([(f["check"], f["severity"], f["file"]) for f in findings], [(59, "ERROR", TASK_ONE_TWO)])
        self.assertIn("'src/orchard/extra.py'", findings[0]["message"])
        self.assertIn('"Member write-targets"', findings[0]["message"])
        self.assertEqual(findings[0]["line"], 7)

    def test_bad_a_two_member_cell_gives_each_part_to_its_member(self):
        two = "| L1 | {1, 2} | `src/orchard/parse.py`, `Outputs/QZX-parse.md` / `src/orchard/extra.py` |"
        findings = self.only((ORCHESTRATION_ONE, PARSE_MEMBER_ROW, two))
        self.assertEqual([(f["severity"], f["file"]) for f in findings], [("ERROR", TASK_ONE_TWO)])
        self.assertIn("'src/orchard/extra.py'", findings[0]["message"])

    def test_bad_an_output_path_missing_from_the_orchestration_member_cell(self):
        edits = ((TASK_ONE_TWO, INDEX_OUTPUT, EXTRA_OUTPUT),
                 (SPRINT_ONE_PLAN, INDEX_WRITE_ROW, _hook_row("src/orchard/extra.py")))
        findings = self.only(*edits)
        self.assertEqual([(f["check"], f["severity"], f["file"]) for f in findings], [(59, "WARNING", TASK_ONE_TWO)])
        self.assertIn("'src/orchard/extra.py'", findings[0]["message"])
        self.assertIn('"Member write-targets"', findings[0]["message"])

    def test_good_a_member_cell_whose_part_count_differs_from_its_member_count_is_skipped(self):
        split = "| L2 | {2} | `src/orchard/index.py` / `src/orchard/extra.py` |"
        self.assertEqual(self.only((ORCHESTRATION_ONE, INDEX_MEMBER_ROW, split)), [])

    def test_good_an_orchestration_with_no_member_write_targets_column_is_skipped(self):
        edits = ((ORCHESTRATION_ONE, MEMBER_HEADER, "| Layer | Members | Targets |"),
                 (ORCHESTRATION_ONE, INDEX_MEMBER_ROW, EXTRA_MEMBER_ROW))
        self.assertEqual(self.only(*edits), [])

    def test_good_a_member_alias_the_orchestration_legend_expands_is_covered(self):
        edits = ((ORCHESTRATION_ONE, MEMBER_HEADER, f"{ALIAS_LEGEND}{MEMBER_HEADER}"),
                 (ORCHESTRATION_ONE, INDEX_MEMBER_ROW, "| L2 | {2} | `S/index.py` |"))
        self.assertEqual(self.only(*edits), [])

    def test_bad_a_member_alias_the_orchestration_legend_expands_names_the_full_path(self):
        edits = ((ORCHESTRATION_ONE, MEMBER_HEADER, f"{ALIAS_LEGEND}{MEMBER_HEADER}"),
                 (ORCHESTRATION_ONE, INDEX_MEMBER_ROW, "| L2 | {2} | `S/index.py`, `S/extra.py` |"))
        findings = self.only(*edits)
        self.assertEqual([(f["severity"], f["file"]) for f in findings], [("ERROR", TASK_ONE_TWO)])
        self.assertIn("'src/orchard/extra.py'", findings[0]["message"])

    def test_good_a_code_span_that_is_no_path_stays_inside_the_qualifier(self):
        scoped = "(the `ROWS` table only)"
        edits = ((TASK_ONE_TWO, INDEX_OUTPUT, f"**Output:** `src/orchard/index.py` {scoped}\n"),
                 (SPRINT_ONE_PLAN, INDEX_WRITE_ROW, f"| `src/orchard/index.py` {scoped} | QZX-S01-01-02 |"),
                 (ORCHESTRATION_ONE, INDEX_MEMBER_ROW, f"| L2 | {{2}} | `src/orchard/index.py` {scoped} |"))
        self.assertEqual(self.only(*edits), [])

    def test_bad_the_output_qualifier_differs_from_the_write_set_row(self):
        edits = ((TASK_ONE_TWO, INDEX_OUTPUT, NARROW_OUTPUT),
                 (SPRINT_ONE_PLAN, INDEX_WRITE_ROW, "| `src/orchard/index.py` section 4 rows 1 to 3 | QZX-S01-01-02 |"))
        findings = self.only(*edits)
        self.assertEqual([(f["check"], f["severity"], f["file"]) for f in findings], [(59, "WARNING", TASK_ONE_TWO)])
        self.assertIn("'src/orchard/index.py'", findings[0]["message"])
        self.assertIn("section 4 rows 1-2 only", findings[0]["message"])
        self.assertIn("section 4 rows 1 to 3", findings[0]["message"])

    def test_bad_the_output_qualifier_differs_from_the_orchestration_member_cell(self):
        edits = ((TASK_ONE_TWO, INDEX_OUTPUT, NARROW_OUTPUT),
                 (ORCHESTRATION_ONE, INDEX_MEMBER_ROW, "| L2 | {2} | `src/orchard/index.py` section 4 rows 1 to 3 |"))
        findings = self.only(*edits)
        self.assertEqual([(f["severity"], f["file"]) for f in findings], [("WARNING", TASK_ONE_TWO)])
        self.assertIn('"Member write-targets"', findings[0]["message"])
        self.assertIn("section 4 rows 1 to 3", findings[0]["message"])

    def test_bad_the_fence_shape_narrows_only_the_output_line(self):
        edits = ((TASK_ONE_TWO, INDEX_OUTPUT, "**Output:** `src/orchard/index.py` §4 rows 1-2 only\n"),
                 (SPRINT_ONE_PLAN, INDEX_WRITE_ROW, f"| `src/orchard/index.py` {FENCE_WIDE} | QZX-S01-01-02 |"),
                 (ORCHESTRATION_ONE, INDEX_MEMBER_ROW, f"| L2 | {{2}} | `src/orchard/index.py` {FENCE_WIDE} |"))
        findings = self.only(*edits)
        self.assertEqual([(f["check"], f["severity"], f["file"]) for f in findings], [(59, "WARNING", TASK_ONE_TWO)])
        msg = findings[0]["message"]
        self.assertIn("the Output line: '§4 rows 1-2 only'", msg)
        self.assertIn("the Sprint Plan Write-Set: '§4 rows 1 to 3, dependent pair, l159, l172-173, §1.17.6'", msg)
        self.assertIn("\"Member write-targets\" cell: '§4 rows 1 to 3, dependent pair, l159, l172-173, §1.17.6'", msg)

    def test_good_equal_qualifiers_after_case_and_space_folding(self):
        edits = ((TASK_ONE_TWO, INDEX_OUTPUT, "**Output:** `src/orchard/index.py` Section 4  rows 1-2 ONLY\n"),
                 (SPRINT_ONE_PLAN, INDEX_WRITE_ROW, "| `src/orchard/index.py` section 4 rows 1-2 only | QZX-S01-01-02 |"))
        self.assertEqual(self.only(*edits), [])

    # Decision, not an oversight: an attached text that only one surface states stays unreported.
    # A warn on that form would have fired 577 times in 381 task files over 97 live plans
    # (Output line 389, Write-Set 106, Member cell 82), measured 2026-12-08.
    # A narrowing written only on the Output line, with bare plan surfaces, stays unreported too.
    def test_good_a_qualifier_on_one_surface_only_is_not_compared(self):
        self.assertEqual(self.only((TASK_ONE_TWO, INDEX_OUTPUT, NARROW_OUTPUT)), [])

    def test_good_the_word_that_joins_two_output_paths_is_no_qualifier(self):
        joined = "**Output:** `src/orchard/index.py` (section 4), and `Outputs/QZX-index.md`\n"
        edits = ((TASK_ONE_TWO, INDEX_OUTPUT, joined),
                 (SPRINT_ONE_PLAN, INDEX_WRITE_ROW, "| `src/orchard/index.py` section 4 | QZX-S01-01-02 |"))
        self.assertEqual(self.only(*edits), [])

    def test_bad_an_output_line_with_no_code_span_is_one_finding_for_the_orchestration_cell(self):
        # The task-file template shows the Output placeholder without backticks.
        edits = (NO_WRITE_SET, (TASK_ONE_TWO, INDEX_OUTPUT, "**Output:** src/orchard/index.py\n"))
        findings = self.only(*edits)
        self.assertEqual([(f["check"], f["severity"], f["file"]) for f in findings], [(59, "ERROR", TASK_ONE_TWO)])
        self.assertIn("outside a code span", findings[0]["message"])

    def test_bad_a_bare_output_path_gives_one_finding_and_keeps_the_write_set(self):
        findings = self.only((TASK_ONE_TWO, INDEX_OUTPUT, "**Output:** src/orchard/index.py\n"))
        self.assertEqual([(f["check"], f["severity"], f["file"]) for f in findings], [(59, "ERROR", TASK_ONE_TWO)])
        self.assertIn("outside a code span", findings[0]["message"])

    def test_bad_two_bare_output_paths_give_one_finding(self):
        edits = ((TASK_ONE_TWO, INDEX_OUTPUT, "**Output:** src/orchard/index.py, and src/orchard/extra.py\n"),
                 (SPRINT_ONE_PLAN, INDEX_WRITE_ROW, _hook_row("src/orchard/extra.py")),
                 (ORCHESTRATION_ONE, INDEX_MEMBER_ROW, EXTRA_MEMBER_ROW))
        findings = self.only(*edits)
        self.assertEqual([(f["check"], f["severity"], f["file"]) for f in findings], [(59, "ERROR", TASK_ONE_TWO)])
        self.assertIn("'src/orchard/extra.py'", findings[0]["message"])
        self.assertIn("'src/orchard/index.py'", findings[0]["message"])

    def test_good_prose_beside_a_code_span_path_is_not_a_bare_path(self):
        # A slash-joined word pair, a dotted id and an abbreviation look like paths to a loose reader.
        prose = "**Output:** `src/orchard/index.py` (read/write, §1.1, e.g. the parser and/or 027.A1)\n"
        self.assertEqual(self.only((TASK_ONE_TWO, INDEX_OUTPUT, prose)), [])

    def test_bad_a_bare_folder_path_is_read_as_a_bare_path(self):
        edit = (TASK_ONE_TWO, INDEX_OUTPUT, "**Output:** `src/orchard/index.py` and src/orchard/extras/\n")
        errors = [f for f in self.only(edit) if f["severity"] == "ERROR"]
        self.assertEqual([f["file"] for f in errors], [TASK_ONE_TWO])
        self.assertIn("'src/orchard/extras/'", errors[0]["message"])

    def test_bad_an_output_line_with_no_path_reports_the_member_cell_path(self):
        edits = (NO_WRITE_SET, (TASK_ONE_TWO, INDEX_OUTPUT, "**Output:** the index module\n"))
        findings = self.only(*edits)
        self.assertEqual([(f["check"], f["severity"], f["file"]) for f in findings], [(59, "ERROR", TASK_ONE_TWO)])
        self.assertIn('"Member write-targets"', findings[0]["message"])

    def test_good_a_member_alias_the_sprint_plan_legend_expands_is_covered(self):
        edits = ((SPRINT_ONE_PLAN, WRITE_SET_PROSE, f"{ALIAS_LEGEND}{WRITE_SET_PROSE}"),
                 (SPRINT_ONE_PLAN, INDEX_WRITE_ROW, "| `S/index.py` | QZX-S01-01-02 |"),
                 (ORCHESTRATION_ONE, INDEX_MEMBER_ROW, "| L2 | {2} | `S/index.py` |"))
        self.assertEqual(self.only(*edits), [])

    def test_good_a_member_alias_that_no_legend_defines_is_not_compared(self):
        row = "| L2 | {2} | `src/orchard/index.py`, `O/QZX-index.md` |"
        self.assertEqual(self.only((ORCHESTRATION_ONE, INDEX_MEMBER_ROW, row)), [])

    def test_good_a_shortened_member_span_is_not_compared(self):
        row = "| L2 | {2} | `src/orchard/index.py`, `…/orchard/extra.py`, `src/orchard/more-...`, `.json`, `-control-2/` |"
        self.assertEqual(self.only((ORCHESTRATION_ONE, INDEX_MEMBER_ROW, row)), [])

    def test_good_a_cell_with_a_shortened_span_gives_no_missing_path_warning(self):
        # The shortened span may be the path the Output line names, so the cell is not read as lacking it.
        row = "| L2 | {2} | `…/orchard/index.py`, `src/orchard/extra.py` |"
        edits = ((TASK_ONE_TWO, INDEX_OUTPUT, EXTRA_OUTPUT),
                 (SPRINT_ONE_PLAN, INDEX_WRITE_ROW, _hook_row("src/orchard/extra.py")),
                 (ORCHESTRATION_ONE, INDEX_MEMBER_ROW, row))
        self.assertEqual(self.only(*edits), [])

    def test_good_a_member_path_written_relative_to_the_session_folder_is_covered(self):
        row = "| L2 | {2} | `../../index.py` |"
        self.assertEqual(self.only((ORCHESTRATION_ONE, INDEX_MEMBER_ROW, row)), [])

    def test_bad_text_after_a_bracket_is_kept_when_no_path_follows(self):
        edits = ((TASK_ONE_TWO, INDEX_OUTPUT, "**Output:** `src/orchard/index.py` (EDIT) section 4 rows 1-2 only\n"),
                 (SPRINT_ONE_PLAN, INDEX_WRITE_ROW, "| `src/orchard/index.py` (EDIT) | QZX-S01-01-02 |"))
        findings = self.only(*edits)
        self.assertEqual([(f["severity"], f["file"]) for f in findings], [("WARNING", TASK_ONE_TWO)])
        self.assertIn("section 4 rows 1-2 only", findings[0]["message"])

    def test_good_text_after_a_comma_leads_in_the_next_path(self):
        led = "**Output:** `src/orchard/index.py` section 4, plus the report `Outputs/QZX-index.md`\n"
        edits = ((TASK_ONE_TWO, INDEX_OUTPUT, led),
                 (SPRINT_ONE_PLAN, INDEX_WRITE_ROW, "| `src/orchard/index.py` section 4 | QZX-S01-01-02 |"))
        self.assertEqual(self.only(*edits), [])

    def test_good_a_leading_hyphen_is_no_part_of_the_text(self):
        edits = ((TASK_ONE_TWO, INDEX_OUTPUT, "**Output:** `src/orchard/index.py` - section 4\n"),
                 (SPRINT_ONE_PLAN, INDEX_WRITE_ROW, "| `src/orchard/index.py` section 4 | QZX-S01-01-02 |"))
        self.assertEqual(self.only(*edits), [])

    def test_good_two_texts_on_one_surface_only_are_not_compared(self):
        rows = ("| `src/orchard/index.py` section 1 | QZX-S01-01-02 |\n"
                "| `src/orchard/index.py` section 2 | QZX-S01-01-02 |")
        self.assertEqual(self.only((SPRINT_ONE_PLAN, INDEX_WRITE_ROW, rows)), [])

    def test_bad_every_occurrence_of_an_output_path_is_compared(self):
        twice = "**Output:** `src/orchard/index.py` rows 1-2, and `src/orchard/index.py` rows 9-10\n"
        edits = ((TASK_ONE_TWO, INDEX_OUTPUT, twice),
                 (SPRINT_ONE_PLAN, INDEX_WRITE_ROW, "| `src/orchard/index.py` rows 1-2 | QZX-S01-01-02 |"))
        findings = self.only(*edits)
        self.assertEqual([(f["severity"], f["file"]) for f in findings], [("WARNING", TASK_ONE_TWO)])
        self.assertIn("rows 9-10", findings[0]["message"])

    def test_bad_an_expected_output_path_neither_output_nor_required_context_names(self):
        edit = (TASK_ONE_TWO, EXPECTED_PLACEHOLDER, "Write `docs/notes.md` and `src/orchard/index.py`.")
        findings = self.only(edit)
        self.assertEqual([(f["severity"], f["file"]) for f in findings], [("WARNING", TASK_ONE_TWO)])
        self.assertIn("'docs/notes.md'", findings[0]["message"])

    def test_bad_an_expected_output_path_after_a_text_disagreement_is_still_read(self):
        # The text-disagreement branch builds a list of surface texts for the same task. The
        # Expected Output branch that follows it must still read the task's Output paths.
        edits = ((TASK_ONE_TWO, INDEX_OUTPUT, NARROW_OUTPUT),
                 (SPRINT_ONE_PLAN, INDEX_WRITE_ROW, "| `src/orchard/index.py` section 4 rows 1 to 3 | QZX-S01-01-02 |"),
                 (TASK_ONE_TWO, EXPECTED_PLACEHOLDER, "Write `docs/notes.md`."))
        findings = self.only(*edits)
        self.assertEqual([f["severity"] for f in findings], ["WARNING", "WARNING"])
        self.assertTrue(any("'docs/notes.md'" in f["message"] for f in findings))
        self.assertTrue(any("differs across this task's write surfaces" in f["message"] for f in findings))

    def test_good_an_expected_output_path_a_required_context_row_names(self):
        edit = (TASK_ONE_TWO, EXPECTED_PLACEHOLDER, "Match the shape of `src/orchard/ledger.py`.")
        self.assertEqual(self.only(edit), [])

    def test_good_an_expected_output_path_inside_a_fence_is_not_read(self):
        edit = (TASK_ONE_TWO, EXPECTED_PLACEHOLDER, "```text\nWrite `docs/notes.md`.\n```")
        self.assertEqual(self.only(edit), [])

    def test_good_an_expected_output_line_that_negates_is_skipped(self):
        edit = (TASK_ONE_TWO, EXPECTED_PLACEHOLDER, "Never write `docs/notes.md`.")
        self.assertEqual(self.only(edit), [])

    def test_good_an_expected_output_path_inside_a_multi_line_comment_is_not_read(self):
        edit = (TASK_ONE_TWO, EXPECTED_PLACEHOLDER, "<!-- guidance that names\n`docs/notes.md`\nacross lines -->")
        self.assertEqual(self.only(edit), [])

    def test_bad_an_expected_output_path_after_a_closed_comment_on_the_same_line_is_read(self):
        edit = (TASK_ONE_TWO, EXPECTED_PLACEHOLDER, "<!-- note --> Write `docs/notes.md`.")
        self.assertEqual([f["file"] for f in self.only(edit)], [TASK_ONE_TWO])

    def test_good_a_path_under_an_expected_output_sub_heading_is_not_read(self):
        sub_heading = "### References Moved That May Now Be False (Required when the task moves or splits text)\n"
        edit = (TASK_ONE_TWO, sub_heading, f"{sub_heading}\nWrite `docs/notes.md`.\n")
        self.assertEqual(self.only(edit), [])


TEXT_OUTPUT = "**Output:** `src/orchard/index.py (rows 1-2 only)`\n"
TEXT_WRITE_ROW = "| `src/orchard/index.py (rows 1-2 only)` | QZX-S01-01-02 |"
TEXT_MEMBER_ROW = "| L2 | {2} | `src/orchard/index.py (rows 1-2 only)` |"


class TestCheck59OnASpecOutputWithText(_RenderedPlan):
    """Task 2's spec output carries text, and the plan writer puts that text inside the code span."""

    @classmethod
    def setUpClass(cls):
        spec = copy.deepcopy(_plan_spec())
        spec["sprints"][0]["sessions"][0]["tasks"][1]["outputs"] = ["src/orchard/index.py (rows 1-2 only)"]
        assert scaffold_plan.lint_spec(spec, scaffold_plan.DEFAULT_TEMPLATES) == []
        cls._tmp = tempfile.TemporaryDirectory()
        cls.template = Path(cls._tmp.name) / "plan"
        files, _rec = scaffold_plan.render_all(spec, scaffold_plan.DEFAULT_TEMPLATES)
        scaffold_plan.write_tree(files, cls.template)

    def test_good_the_rendered_plan_agrees(self):
        self.assertEqual(self.lint(59), [])

    def test_bad_the_output_text_differs_inside_the_code_span(self):
        findings = self.lint(59, (TASK_ONE_TWO, TEXT_OUTPUT, "**Output:** `src/orchard/index.py (rows 1 only)`\n"))
        self.assertEqual([(f["severity"], f["file"]) for f in findings], [("WARNING", TASK_ONE_TWO)])
        self.assertIn("'rows 1 only'", findings[0]["message"])
        self.assertIn("'rows 1-2 only'", findings[0]["message"])

    def test_bad_the_write_set_text_differs_inside_the_code_span(self):
        edit = (SPRINT_ONE_PLAN, TEXT_WRITE_ROW, TEXT_WRITE_ROW.replace("rows 1-2 only", "rows 1 to 3"))
        findings = self.lint(59, edit)
        self.assertEqual([(f["severity"], f["file"]) for f in findings], [("WARNING", TASK_ONE_TWO)])
        self.assertIn("the Sprint Plan Write-Set: 'rows 1 to 3'", findings[0]["message"])

    def test_bad_a_member_path_with_text_missing_from_the_output_line(self):
        row = "| L2 | {2} | `src/orchard/index.py (rows 1-2 only)`, `src/orchard/extra.py (all rows)` |"
        findings = self.lint(59, (ORCHESTRATION_ONE, TEXT_MEMBER_ROW, row))
        self.assertEqual([(f["severity"], f["file"]) for f in findings], [("ERROR", TASK_ONE_TWO)])
        self.assertIn("'src/orchard/extra.py'", findings[0]["message"])

    def test_good_both_readers_return_the_path_of_a_span_with_text(self):
        task = (self.template / TASK_ONE_TWO).read_text(encoding="utf-8")
        self.assertEqual(layers_module.output_paths(task), {"src/orchard/index.py"})
        plan = (self.template / SPRINT_ONE_PLAN).read_text(encoding="utf-8").splitlines()
        rows = layers_module._write_set_rows(plan)
        self.assertEqual([path for _index, path, tasks in rows if "QZX-S01-01-02" in tasks], ["src/orchard/index.py"])

    def test_bad_a_write_set_path_with_text_missing_from_the_output_line(self):
        edit = (SPRINT_ONE_PLAN, TEXT_WRITE_ROW, TEXT_WRITE_ROW.replace("index.py", "other.py"))
        errors = [f for f in self.lint(59, edit) if f["severity"] == "ERROR"]
        self.assertEqual([f["file"] for f in errors], [TASK_ONE_TWO])
        self.assertIn("'src/orchard/other.py'", errors[0]["message"])


TASK_ONE_ONE_READ = "| 1 | `src/orchard/ledger.py` | 4.0 | ~1.5K | READ | the module |"
PRODUCED_READ = "| 1 | `src/orchard/parse.py` | 4.0 | ~1.5K | READ | the module |"
PARSE_OUTPUT = "**Output:** `src/orchard/parse.py`, and `Outputs/QZX-parse.md`\n"
# Task 1.1 declares the folder that holds ledger.py, and keeps the report that sprint two reads.
FOLDER_OUTPUT = "**Output:** `src/orchard/`, and `Outputs/QZX-parse.md`\n"
INDEX_DEPENDS = "**Depends On:** 01\n"
SPRINT_TWO_DEPENDS = "**Depends On:** cross-sprint: QZX-S01-01-01\n"
TASK_REUSE = f"{SPRINT_ONE}/Session-02-Reuse/QZX-S01-02-01-Sonnet-ReuseParse.md"
REUSE_DEPENDS = "**Depends On:** cross-session: QZX-S01-01-01\n"


def _only_file(findings, rel):
    return [f for f in findings if f["file"] == rel]


class TestCheck60DependsOnMirrorsProducers(_RenderedPlan):
    def reader_of_task_one(self, *edits):
        """Task 1.2 reads task 1.1's parse.py, so its Depends On `01` is a real mirror."""
        return self.lint(60, (TASK_ONE_TWO, TASK_ONE_ONE_READ, PRODUCED_READ), *edits)

    def test_good_a_same_session_read_with_the_task_number_mirrored(self):
        self.assertEqual(self.reader_of_task_one(), [])

    def test_bad_a_same_session_producer_not_listed(self):
        findings = self.reader_of_task_one((TASK_ONE_TWO, INDEX_DEPENDS, "**Depends On:** -\n"))
        self.assertEqual([(f["check"], f["severity"], f["file"]) for f in findings], [(60, "ERROR", TASK_ONE_TWO)])
        self.assertIn("'src/orchard/parse.py'", findings[0]["message"])
        self.assertIn("has no '01' entry", findings[0]["message"])
        self.assertEqual(findings[0]["line"], 6)

    def test_good_a_leading_zero_and_a_bare_number_are_the_same_task(self):
        self.assertEqual(self.reader_of_task_one((TASK_ONE_TWO, INDEX_DEPENDS, "**Depends On:** 1\n")), [])

    def test_bad_the_producer_is_named_with_a_cross_session_prefix_in_its_own_session(self):
        edit = (TASK_ONE_TWO, INDEX_DEPENDS, "**Depends On:** cross-session: QZX-S01-01-01\n")
        findings = self.reader_of_task_one(edit)
        self.assertEqual([f["severity"] for f in findings], ["ERROR"])
        self.assertIn("names it as 'cross-session: QZX-S01-01-01'", findings[0]["message"])

    def test_the_rendered_plan_warns_once_on_the_entry_whose_task_writes_nothing_it_reads(self):
        findings = self.lint(60)
        self.assertEqual([(f["severity"], f["file"]) for f in findings], [("WARNING", TASK_ONE_TWO)])
        self.assertIn("lists '01' in Depends On", findings[0]["message"])
        self.assertIn("QZX-S01-01-01", findings[0]["message"])

    def test_bad_a_cross_sprint_producer_not_listed_though_cross_sprint_refs_names_the_file(self):
        findings = self.lint(60, (TASK_TWO_ONE, SPRINT_TWO_DEPENDS, "**Depends On:** -\n"))
        errors = _only_file([f for f in findings if f["severity"] == "ERROR"], TASK_TWO_ONE)
        self.assertEqual(len(errors), 1)
        self.assertIn("has no 'cross-sprint: QZX-S01-01-01' entry", errors[0]["message"])
        self.assertIn(PARSE_REL, errors[0]["message"])

    def test_good_a_cross_sprint_producer_listed_with_its_prefix(self):
        self.assertEqual(_only_file(self.lint(60), TASK_TWO_ONE), [])

    def test_bad_a_cross_sprint_producer_listed_with_the_wrong_prefix(self):
        edit = (TASK_TWO_ONE, SPRINT_TWO_DEPENDS, "**Depends On:** cross-session: QZX-S01-01-01\n")
        errors = _only_file([f for f in self.lint(60, edit) if f["severity"] == "ERROR"], TASK_TWO_ONE)
        self.assertEqual(len(errors), 1)
        self.assertIn("names it as 'cross-session: QZX-S01-01-01'", errors[0]["message"])
        self.assertIn("'cross-sprint: QZX-S01-01-01'", errors[0]["message"])

    def test_warning_a_cross_sprint_entry_whose_task_writes_nothing_the_task_reads(self):
        edit = (TASK_TWO_ONE, f"| 1 | `{PARSE_REL}` |", "| 1 | `src/orchard/ledger.py` |")
        findings = _only_file(self.lint(60, edit), TASK_TWO_ONE)
        self.assertEqual([f["severity"] for f in findings], ["WARNING"])
        self.assertIn("'cross-sprint: QZX-S01-01-01'", findings[0]["message"])

    def test_good_a_producer_folder_on_the_output_line_holds_the_read(self):
        edits = (
            (TASK_ONE_ONE, PARSE_OUTPUT, FOLDER_OUTPUT),
            (TASK_ONE_TWO, TASK_ONE_ONE_READ, "| 1 | `src/orchard/ledger.py` | 4.0 | ~1.5K | READ | the module |"),
        )
        self.assertEqual(self.lint(60, *edits), [])

    def test_bad_a_producer_folder_on_the_output_line_holds_the_read_and_is_not_listed(self):
        edits = (
            (TASK_ONE_ONE, PARSE_OUTPUT, FOLDER_OUTPUT),
            (TASK_ONE_TWO, INDEX_DEPENDS, "**Depends On:** -\n"),
            (TASK_ONE_TWO, TASK_ONE_ONE_READ, "| 1 | `src/orchard/ledger.py` | 4.0 | ~1.5K | READ | the module |"),
        )
        self.assertEqual([f["severity"] for f in self.lint(60, *edits)], ["ERROR"])

    def test_good_a_bare_file_name_is_never_matched(self):
        edits = (
            (TASK_ONE_TWO, INDEX_DEPENDS, "**Depends On:** -\n"),
            (TASK_ONE_TWO, TASK_ONE_ONE_READ, "| 1 | `parse.py` | 4.0 | ~1.5K | READ | the module |"),
        )
        self.assertEqual(self.lint(60, *edits), [])

    def test_good_a_later_task_is_not_a_producer(self):
        edit = (TASK_ONE_ONE, TASK_ONE_ONE_READ, "| 1 | `src/orchard/index.py` | 4.0 | ~1.5K | READ | the module |")
        self.assertEqual(_only_file(self.lint(60, edit), TASK_ONE_ONE), [])

    def test_good_an_outputs_path_is_read_under_its_own_session_folder(self):
        # Task 2.1 reads a same-named report in another session. The producer's `Outputs/QZX-parse.md`
        # is session-relative, so the read does not meet it, and the dependency is not required.
        other = f"{SPRINT_ONE}/Session-09-Other/Outputs/QZX-parse.md"
        edits = (
            (TASK_TWO_ONE, f"| 1 | `{PARSE_REL}` |", f"| 1 | `{other}` |"),
            (TASK_TWO_ONE, SPRINT_TWO_DEPENDS, "**Depends On:** -\n"),
        )
        self.assertEqual(_only_file(self.lint(60, *edits), TASK_TWO_ONE), [])

    def test_good_a_task_with_no_depends_on_header_is_skipped(self):
        edits = (
            (TASK_ONE_TWO, TASK_ONE_ONE_READ, PRODUCED_READ),
            (TASK_ONE_TWO, INDEX_DEPENDS, ""),
        )
        self.assertEqual(self.lint(60, *edits), [])


class TestCheck60CrossSession(_RenderedPlan):
    """Sprint one gets a second session whose one task reads session one's report."""

    @classmethod
    def setUpClass(cls):
        spec = copy.deepcopy(_plan_spec())
        spec["sprints"][0]["sessions"].append({
            "number": 2, "name": "Reuse", "objective": "Reuse the parser", "mode": "DELEGATED",
            "prerequisite": "Session one",
            "tasks": [_fixture_task(1, "ReuseParse", "Sonnet", ["cross-session: QZX-S01-01-01"],
                                    ["src/orchard/reuse.py"], rc_path=PARSE_REL)],
        })
        assert scaffold_plan.lint_spec(spec, scaffold_plan.DEFAULT_TEMPLATES) == []
        cls._tmp = tempfile.TemporaryDirectory()
        cls.template = Path(cls._tmp.name) / "plan"
        files, _rec = scaffold_plan.render_all(spec, scaffold_plan.DEFAULT_TEMPLATES)
        scaffold_plan.write_tree(files, cls.template)

    def test_good_an_earlier_session_producer_listed_with_its_prefix(self):
        self.assertEqual(_only_file(self.lint(60), TASK_REUSE), [])

    def test_bad_an_earlier_session_producer_not_listed(self):
        findings = _only_file(self.lint(60, (TASK_REUSE, REUSE_DEPENDS, "**Depends On:** -\n")), TASK_REUSE)
        self.assertEqual([f["severity"] for f in findings], ["ERROR"])
        self.assertIn("has no 'cross-session: QZX-S01-01-01' entry", findings[0]["message"])

    def test_bad_an_earlier_session_producer_listed_with_the_cross_sprint_prefix(self):
        edit = (TASK_REUSE, REUSE_DEPENDS, "**Depends On:** cross-sprint: QZX-S01-01-01\n")
        findings = _only_file(self.lint(60, edit), TASK_REUSE)
        self.assertEqual([f["severity"] for f in findings], ["ERROR"])
        self.assertIn("names it as 'cross-sprint: QZX-S01-01-01'", findings[0]["message"])

    def test_bad_an_earlier_session_producer_listed_as_a_bare_number(self):
        findings = _only_file(self.lint(60, (TASK_REUSE, REUSE_DEPENDS, "**Depends On:** 01\n")), TASK_REUSE)
        self.assertEqual([f["severity"] for f in findings], ["ERROR"])
        self.assertIn("has no 'cross-session: QZX-S01-01-01' entry", findings[0]["message"])


def _turn_cap(check, text):
    """The findings of one turn-cap check over a one-task plan."""
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / "TASK-01-Fixture.md").write_text(text, encoding="utf-8", newline="\n")
        with redirect_stderr(StringIO()):
            return [f for f in lint_plan(Path(tmp), execute=False) if f["check"] == check]


def _brief(steps="1. Do the work.\n", output="**Output:** `out/result.md`", subtotal="", verification=""):
    return (
        f"# Task: Fixture\n\n{output}\n\n"
        f"## Required Context\n\n{subtotal}\n\n"
        f"## Execution Steps\n\n{steps}\n"
        f"## Verification Commands\n\n{verification}\n"
    )


# The lines below are copied from real task files, so each pattern meets its real shape.
UNPRICED_SUBTOTAL = (
    "**Context subtotal:** ~76.3K (reads — the sum of the ~Tokens column) + ~14K (output: the Steps 4-8c "
    "wiring, the other two edits, an optional fallback part, the Output) + ~22K (working: heading location "
    "across `plan*.md`, the per-file size checks) = **~112K total**"
)
PRICED_SUBTOTAL = (
    "**Context subtotal:** ~76K (reads) + ~14K (output) + ~22K (working) + ~42K (proof runs: 4 command smokes "
    "x ~4K, 3 test runs x ~4K, battery ~8K, projections ~6K) = **~154K total**"
)
PROOF_STEP = (
    "   - (a) It stays in place, below the script path, in the part that holds Steps 4-8c. Choose this when "
    "the projection keeps that part OK with room for later edits.\n"
)
MANY_DELIVERABLES = (
    "**Output:** `P/scripts/score_backlog.py` (`compute_route_signals`), `P/scripts/scoped_rules.py` "
    "(a section-strip helper and `scoped_rules_block`), `P/handlers/backlog.md` (one table row, one sentence, "
    "one cut), `tests/test_score_backlog.py`, `tests/test_scoped_rules.py`, `tests/test_context_floor.py` "
    "(re-pin), `Outputs/ROUTES-before.txt`, `Outputs/ROUTES-after.txt`"
)
SUITE_FENCE = "> ```bash\n> python -B cloned-repos/planwise/tools/suite.py\n> ```\n"
TERM_STEP = (
    "2a. **Conservation re-run.** For each task Output's `## Conservation Terms`, count every listed term "
    "over the edited file with the native `Grep` (`output_mode='count'`) and record the count.\n"
)


class TestCheck72ProofRunsUnpriced(unittest.TestCase):
    def test_bad_proof_run_wording_with_an_unpriced_subtotal(self):
        findings = _turn_cap(72, _brief(steps="2. Size gate.\n" + PROOF_STEP, subtotal=UNPRICED_SUBTOTAL))
        self.assertEqual([f["severity"] for f in findings], ["WARNING"])
        self.assertIn("(a) It stays in place", findings[0]["command"])
        self.assertIn("agent-orchestration-delegated-Part-3-CrossCuttingDispatchDiscipline.md", findings[0]["message"])

    def test_bad_fires_once_at_the_first_trigger_line(self):
        steps = "1. Run each new command once.\n2. Compare the pair before and after.\n"
        findings = _turn_cap(72, _brief(steps=steps, subtotal=UNPRICED_SUBTOTAL))
        self.assertEqual([f["command"] for f in findings], ["1. Run each new command once."])

    def test_bad_no_subtotal_line_prices_nothing(self):
        self.assertEqual(len(_turn_cap(72, _brief(steps=PROOF_STEP))), 1)

    def test_good_priced_addend(self):
        self.assertEqual(_turn_cap(72, _brief(steps=PROOF_STEP, subtotal=PRICED_SUBTOTAL)), [])

    def test_good_fenced_trigger_is_silent(self):
        steps = "1. Copy the sample.\n```\nrun it once\n```\n"
        self.assertEqual(_turn_cap(72, _brief(steps=steps, subtotal=UNPRICED_SUBTOTAL)), [])

    def test_good_steps_with_no_proof_run_wording(self):
        self.assertEqual(_turn_cap(72, _brief(subtotal=UNPRICED_SUBTOTAL)), [])

    def test_good_priced_group_with_any_run_kind_and_a_range(self):
        for group in ("2 before/after runs x ~4K", "4 runs x ~3-5K", "2 `pytest` runs x ~4K", "12 command x ~1.5K"):
            with self.subTest(group=group):
                subtotal = f"**Context subtotal:** ~10K (reads) + ~8K (proof runs: {group}) = **~18K total**"
                self.assertEqual(_turn_cap(72, _brief(steps=PROOF_STEP, subtotal=subtotal)), [])

    def test_bad_an_unlabelled_addend_prices_no_proof_run(self):
        for addend in ("~88K (output: the ceiling, 4 Parts × 22K)", "~1K (proof runs: none)"):
            with self.subTest(addend=addend):
                subtotal = f"**Context subtotal:** ~10K (reads) + {addend} = **~98K total**"
                self.assertEqual(len(_turn_cap(72, _brief(steps=PROOF_STEP, subtotal=subtotal))), 1)

    def test_good_a_negated_proof_run_is_silent(self):
        steps = "1. No smoke run is needed.\n2. Never run it once more.\n"
        self.assertEqual(_turn_cap(72, _brief(steps=steps, subtotal=UNPRICED_SUBTOTAL)), [])

    def test_bad_a_later_prohibition_does_not_hide_the_run(self):
        steps = "1. Run the command once. Never edit its output.\n"
        self.assertEqual(len(_turn_cap(72, _brief(steps=steps, subtotal=UNPRICED_SUBTOTAL))), 1)


class TestCheck73DeliverablesPlusSuiteGate(unittest.TestCase):
    def test_bad_many_deliverables_with_a_fenced_suite_line(self):
        findings = _turn_cap(73, _brief(output=MANY_DELIVERABLES, verification=SUITE_FENCE))
        self.assertEqual([(f["severity"], f["line"]) for f in findings], [("WARNING", 3)])

    def test_bad_a_flag_span_does_not_hide_the_later_paths(self):
        output = "**Output:** `a.py` (adds `--dry-run`), `b.py`, `c.py`, `d.py`, `e.py`, `f.py`"
        self.assertEqual(len(_turn_cap(73, _brief(output=output, verification=SUITE_FENCE))), 1)

    def test_good_flag_spans_do_not_count(self):
        output = (
            "**Output:** `P/scripts/backlog_loop.py` (the pre-flight, `--dry-run`, `--mark --check`, the summary), "
            "`tests/test_backlog_loop_preflight.py` (new), `a.py`, `b.py`, `c.py`"
        )
        self.assertEqual(_turn_cap(73, _brief(output=output, verification=SUITE_FENCE)), [])

    def test_good_split_task_with_two_deliverables(self):
        output = "**Output:** `P/scripts/score_backlog.py`, `tests/test_score_backlog.py`"
        self.assertEqual(_turn_cap(73, _brief(output=output, verification=SUITE_FENCE)), [])

    def test_good_a_prohibition_or_a_comment_is_no_suite_gate(self):
        for verification in (
            "Never run `suite.py --full`; CI owns it.\n",
            "```\npytest tests/test_x.py   # never the whole suite per task\n```\n",
        ):
            with self.subTest(verification=verification):
                brief = _brief(output=MANY_DELIVERABLES, verification=verification)
                self.assertEqual(_turn_cap(73, brief), [])

    def test_bad_a_suite_command_with_a_comment_still_gates(self):
        verification = "```\npython -B tools/suite.py   # never --full\n```\n"
        self.assertEqual(len(_turn_cap(73, _brief(output=MANY_DELIVERABLES, verification=verification))), 1)

    def test_good_many_deliverables_with_no_suite_gate(self):
        output = (
            "**Output:** `P/handlers/backlog-Part-2-LoopMode.md`, `P/handlers/backlog.md`, "
            "`P/references/backlog-schema.md`, `P/templates/backlog-item.md`, `P/config.yaml.template`, "
            "`P/references/auto-mode-policy.md`, the test pins these edits move (`tests/test_context_floor.py`, "
            "`tests/test_shipped_markdown_budget.py`, `tests/test_section_citations.py`, "
            "`tests/test_backlog_loop_handler.py`, `tests/test_backlog_loop_decision.py`, only where a pin fails), "
            "`Outputs/ClauseRecord.md`"
        )
        self.assertEqual(_turn_cap(73, _brief(output=output)), [])


class TestCheck74PerItemGateWithoutBudget(unittest.TestCase):
    def test_bad_per_item_native_gate(self):
        findings = _turn_cap(74, _brief(steps=TERM_STEP))
        self.assertEqual([f["severity"] for f in findings], ["WARNING"])
        self.assertIn("count every listed term", findings[0]["command"])

    def test_bad_each_trigger_line_is_reported(self):
        steps = TERM_STEP + "3. For each row, run the native Read over its file.\n"
        self.assertEqual(len(_turn_cap(74, _brief(steps=steps))), 2)

    def test_good_a_call_budget_line(self):
        steps = TERM_STEP + "   up to 20 terms: one native Grep each\n"
        self.assertEqual(_turn_cap(74, _brief(steps=steps)), [])

    def test_good_ordinary_budget_wordings(self):
        for budget in (
            "at most 30 calls", "up to 20 calls", "no more than 20 calls", "up to 20 `Grep` calls",
            "up to 20 items, one native call each", "up to 20 files: one Read each",
            "above 20: one reader over the file",
        ):
            with self.subTest(budget=budget):
                self.assertEqual(_turn_cap(74, _brief(steps=TERM_STEP + f"   {budget}\n")), [])

    def test_bad_an_unrelated_size_limit_is_no_call_budget(self):
        for line in ("Files above 256 KiB: Read with allow_large.", "A file of more than 300 lines is read in pages."):
            with self.subTest(line=line):
                self.assertEqual(len(_turn_cap(74, _brief(steps=TERM_STEP + f"3. {line}\n"))), 1)

    def test_bad_the_per_item_phrase_may_follow_the_tool(self):
        for step in (
            "1. Count every conservation term with the native `Grep`, one call per term.\n",
            "1. For every term, call the native Grep.\n",
        ):
            with self.subTest(step=step):
                self.assertEqual(len(_turn_cap(74, _brief(steps=step))), 1)

    def test_good_a_single_native_call(self):
        steps = "1. Count the heading with the native `Grep`.\n"
        self.assertEqual(_turn_cap(74, _brief(steps=steps)), [])

    def test_good_fenced_trigger_is_silent(self):
        steps = "1. Copy the sample.\n```\n" + TERM_STEP + "```\n"
        self.assertEqual(_turn_cap(74, _brief(steps=steps)), [])


class TestCheck73OnARenderedTaskFile(_RenderedPlan):
    def test_good_the_scaffolded_boilerplate_is_no_suite_gate(self):
        """The task template's own callouts name a whole-suite run, and every rendered task keeps them."""
        task = next(p for p in sorted(self.template.rglob("*.md")) if p.read_text(encoding="utf-8").startswith("# Task:"))
        text = task.read_text(encoding="utf-8")
        self.assertIn("whole-suite", text)
        text, replaced = re.subn(r"(?m)^\*\*Output:\*\*[^\n]*?(?=\r?$)", lambda _m: MANY_DELIVERABLES, text, count=1)
        self.assertEqual(replaced, 1)
        self.assertEqual(_turn_cap(73, text), [])


# The rendered task file's After fence opener. Each gate below is put on the line after it.
AFTER_FENCE = "> **After:**\n> ```\n"
DIRECTORY_GATE = "git -C repo diff --name-only 1a2b3c4 -- src/orchard/ | wc -l   # MUST equal 2"


class TestCheck81CountEqualityOverDirectoryBesideWriteSet(_RenderedPlan):
    """A closing equality over a directory in a sprint whose Sprint Plan names a Write-Set. The
    rendered Write-Set gives sprint one two files under ``src/orchard/`` and no folder row."""

    def gate(self, command, *edits):
        return self.lint(81, (TASK_ONE_TWO, AFTER_FENCE, f"{AFTER_FENCE}> {command}\n"), *edits)

    def test_good_the_rendered_plan_is_silent(self):
        self.assertEqual(self.lint(81), [])

    def test_bad_the_directory_after_a_double_dash(self):
        findings = self.gate(DIRECTORY_GATE)
        self.assertEqual([(f["check"], f["severity"], f["file"]) for f in findings], [(81, "ERROR", TASK_ONE_TWO)])
        self.assertIn("'src/orchard/'", findings[0]["message"])
        self.assertIn("2 Write-Set path(s)", findings[0]["message"])
        self.assertIn("gate-diff-baseline-pinning.md", findings[0]["message"])

    def test_bad_the_directory_as_an_operand_with_no_double_dash(self):
        findings = self.gate("git -C repo diff --name-only src/orchard/ | wc -l   # MUST equal 2")
        self.assertEqual([(f["check"], f["severity"]) for f in findings], [(81, "ERROR")])

    def test_bad_the_union_form_over_the_directory(self):
        union = (
            "{ git -C repo diff --name-only 1a2b3c4 -- src/orchard/; "
            "git -C repo ls-files --others --exclude-standard -- src/orchard/; } | sort -u | wc -l   # MUST equal 2"
        )
        self.assertEqual([(f["check"], f["severity"]) for f in self.gate(union)], [(81, "ERROR")])

    def test_bad_a_dot_a_glob_and_an_extensionless_segment(self):
        for spec in (".", "'src/orchard/*.py'", "src/orchard"):
            with self.subTest(spec=spec):
                gate = f"git -C repo diff --name-only 1a2b3c4 -- {spec} | wc -l   # MUST equal 2"
                self.assertEqual([(f["check"], f["severity"]) for f in self.gate(gate)], [(81, "ERROR")])

    def test_good_the_write_set_files_typed(self):
        typed = "git -C repo diff --name-only 1a2b3c4 -- src/orchard/parse.py src/orchard/index.py | wc -l   # MUST equal 2"
        self.assertEqual(self.gate(typed), [])

    def test_good_the_directory_listing_printed_with_no_count(self):
        printed = "git -C repo diff --name-only 1a2b3c4 -- src/orchard/   # printed: class each name against the Write-Set"
        self.assertEqual(self.gate(printed), [])

    def test_good_a_count_with_no_stated_number(self):
        self.assertEqual(self.gate("git -C repo diff --name-only 1a2b3c4 -- src/orchard/ | wc -l   # printed"), [])

    def test_good_an_inequality(self):
        self.assertEqual(self.gate(DIRECTORY_GATE.replace("MUST equal 2", "at least 2")), [])

    def test_good_a_placeholder_pathspec(self):
        placeholder = "git -C repo diff --name-only 1a2b3c4 -- <write-set paths> | wc -l   # MUST equal 2"
        self.assertEqual(self.gate(placeholder), [])

    def test_good_no_write_set_rows(self):
        self.assertEqual(self.gate(DIRECTORY_GATE, NO_WRITE_SET), [])

    def test_good_a_write_set_folder_row_holds_the_directory(self):
        self.assertEqual(self.gate(DIRECTORY_GATE, (SPRINT_ONE_PLAN, INDEX_WRITE_ROW, _hook_row("src/orchard/"))), [])

    def test_good_a_write_set_folder_row_written_from_the_outer_root(self):
        edit = (SPRINT_ONE_PLAN, INDEX_WRITE_ROW, _hook_row("repo/src/"))
        self.assertEqual(self.gate(DIRECTORY_GATE, edit), [])

    def test_good_an_extensionless_file_the_write_set_names(self):
        # The shared Write-Set reader drops a bare one-segment name, so Makefile tests the unfiltered span read.
        for name in ("Makefile", ".githooks/pre-commit"):
            with self.subTest(name=name):
                typed = f"git -C repo diff --name-only 1a2b3c4 -- src/orchard/parse.py src/orchard/index.py {name} | wc -l   # MUST equal 3"
                self.assertEqual(self.gate(typed, (SPRINT_ONE_PLAN, INDEX_WRITE_ROW, _hook_row(name))), [])

    def test_bad_an_extensionless_name_no_write_set_row_names(self):
        typed = "git -C repo diff --name-only 1a2b3c4 -- src/orchard/parse.py src/orchard/index.py Makefile | wc -l   # MUST equal 3"
        self.assertEqual([(f["check"], f["severity"]) for f in self.gate(typed)], [(81, "ERROR")])

    def test_good_a_folder_row_holds_a_directory_whose_name_has_a_dot(self):
        dotted = "git -C repo diff --name-only 1a2b3c4 -- .claude/ | wc -l   # MUST equal 2"
        self.assertEqual(self.gate(dotted, (SPRINT_ONE_PLAN, INDEX_WRITE_ROW, _hook_row(".claude/"))), [])

    def test_bad_a_directory_whose_name_has_a_dot_with_no_folder_row(self):
        dotted = "git -C repo diff --name-only 1a2b3c4 -- .claude/ | wc -l   # MUST equal 2"
        self.assertEqual([(f["check"], f["severity"]) for f in self.gate(dotted)], [(81, "ERROR")])

    def test_bad_a_write_set_folder_row_for_another_directory(self):
        edit = (SPRINT_ONE_PLAN, INDEX_WRITE_ROW, _hook_row("src/other/"))
        self.assertEqual([(f["check"], f["severity"]) for f in self.gate(DIRECTORY_GATE, edit)], [(81, "ERROR")])


class TestRegistrationContract(unittest.TestCase):
    def test_every_check_is_registered_once(self):
        for check in layers_module.CHECKS:
            self.assertEqual(lint_module.CHECK_REGISTRY.count(check), 1, check.__name__)

    def test_check_numbers(self):
        names = [check.__name__.split("_")[1] for check in layers_module.CHECKS]
        self.assertEqual(
            names,
            ["check54", "check57", "check58", "check59", "check60", "check72", "check73", "check74", "check81"],
        )

    def test_severity_constants_match_the_linter(self):
        self.assertEqual(layers_module.SEVERITY_WARNING, lint_module.SEVERITY_WARNING)
        self.assertEqual(layers_module.SEVERITY_ERROR, lint_module.SEVERITY_ERROR)

    def test_finding_keys_match_make_finding(self):
        fields = {"check": 1, "severity": "WARNING", "file": "f", "line": 1, "command": "c", "message": "m"}
        self.assertEqual(layers_module._finding(**fields), lint_module.make_finding(**fields))

    def test_module_imports_nothing_from_the_linter(self):
        source = (SCRIPTS / "lint_gate_checks_layers.py").read_text(encoding="utf-8")
        self.assertNotIn("import lint_verification_gates", source)
        self.assertNotIn("from lint_verification_gates", source)


if __name__ == "__main__":
    unittest.main()
