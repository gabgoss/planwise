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
from types import SimpleNamespace
from unittest import mock

import pytest

SCRIPTS = Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import lint_gate_checks_layers as layers_module
import lint_verification_gates as lint_module
import plan_build
import scaffold_depends
import scaffold_plan
from lint_verification_gates import lint_plan
from temp_tree import stop_config_walk
from test_turn_estimate import legacy_line, new_line, task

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


class TestCheck54NotesAndPinnedBlocks(unittest.TestCase):
    """A Notes for Agent line that tells the runner to read a file, and a pinned block that
    nothing the dispatch can reach holds."""

    BLOCK_STEP = "1. Follow the Orchestration pinned block named `census sweep`.\n"
    LISTED = (_row("`docs/listed.md` — whole"),)

    def _findings(self, steps="1. Do the work.\n", notes="", rows=LISTED, others=(), output="`out/result.md`"):
        """Check 54 findings for one task written beside ``others`` (name, text) in a temp folder."""
        text = _task(list(rows), steps=steps, output=output)
        if notes:
            text += f"## Notes for Agent\n\n{notes}\n"
        with tempfile.TemporaryDirectory() as tmp:
            stop_config_walk(tmp)
            for name, body in (("TASK-01-Fixture.md", text), *others):
                path = Path(tmp) / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(body, encoding="utf-8", newline="\n")
            with redirect_stderr(StringIO()):
                return [f for f in lint_plan(Path(tmp), execute=False) if f["check"] == 54]

    def _named(self, **kwargs):
        return sorted(f["message"].split("'")[1] for f in self._findings(**kwargs))

    def test_bad_notes_reads(self):
        notes = "Force-read `.claude/rules/notes-rule.md` § 2 and read `docs/notes-unlisted.md` first."
        findings = self._findings(notes=notes)
        self.assertEqual([(f["check"], f["severity"]) for f in findings], [(54, "WARNING")] * 2)
        for finding in findings:
            self.assertTrue(finding["message"].startswith("This Notes for Agent line tells the runner to read "))
            self.assertIn("Reviewer Check 123", finding["message"])
        self.assertEqual(
            sorted(f["message"].split("'")[1] for f in findings),
            [".claude/rules/notes-rule.md", "docs/notes-unlisted.md"],
        )

    def test_bad_every_span_joined_to_one_read_verb(self):
        notes = "Read `docs/a.md`, `docs/b.md` and `docs/c.md` first."
        self.assertEqual(self._named(notes=notes), ["docs/a.md", "docs/b.md", "docs/c.md"])

    def test_good_notes_line_with_no_read_verb(self):
        self.assertEqual(self._findings(notes="See `docs/a.md` for background."), [])

    def test_good_negated_notes_lines(self):
        for notes in ("Don't read `docs/a.md`.", "Never read `docs/a.md`.", "Read `docs/a.md` at `ES_S01_BASE`."):
            with self.subTest(notes=notes):
                self.assertEqual(self._findings(notes=notes), [])

    def test_good_covered_and_output_notes_reads(self):
        for notes in ("Read `docs/listed.md` first.", "Read `out/result.md` back after the write."):
            with self.subTest(notes=notes):
                self.assertEqual(self._findings(notes=notes), [])

    def test_good_fenced_notes_read(self):
        self.assertEqual(self._findings(notes="```\nread `docs/a.md`\n```"), [])

    def test_one_finding_for_a_path_a_step_and_the_notes_both_read(self):
        findings = self._findings(steps="1. Read `docs/a.md`.\n", notes="Read `docs/a.md` first.")
        self.assertEqual(len(findings), 1)
        self.assertTrue(findings[0]["message"].startswith("This Execution Step names "))

    def test_bad_pinned_block_with_no_orchestration(self):
        findings = self._findings(steps=self.BLOCK_STEP)
        self.assertEqual([(f["check"], f["severity"]) for f in findings], [(54, "WARNING")])
        for part in ("'census sweep'", "`Pinned blocks:`", "agent-orchestration-delegated.md section 1.6.1"):
            self.assertIn(part, findings[0]["message"])

    def test_bad_pinned_block_named_before_the_words(self):
        self.assertEqual(self._named(notes="Paste the `census sweep` pinned block."), ["census sweep"])

    def test_bad_pinned_block_the_orchestration_does_not_name(self):
        others = [("QZX-S01-01-Orchestration.md", "Pinned blocks: other block\n")]
        self.assertEqual(len(self._findings(steps=self.BLOCK_STEP, others=others)), 1)

    def test_bad_orchestration_of_another_folder(self):
        others = [("Session-02-B/QZX-S01-02-Orchestration.md", "Pinned blocks: census sweep\n")]
        self.assertEqual(len(self._findings(steps=self.BLOCK_STEP, others=others)), 1)

    def test_good_pinned_block_the_orchestration_names(self):
        others = [("QZX-S01-01-Orchestration.md", "Pinned blocks: Census sweep = one pattern\n")]
        self.assertEqual(self._findings(steps=self.BLOCK_STEP, others=others), [])

    def test_good_row_that_names_an_orchestration(self):
        rows = [_row("`QZX-S01-01-Orchestration.md` — one section")]
        self.assertEqual(self._findings(steps=self.BLOCK_STEP, rows=rows), [])

    def test_good_row_whose_file_holds_the_block(self):
        rows = [_row("`Master-Plan.md` — one section")]
        others = [("Master-Plan.md", "### census sweep\n")]
        self.assertEqual(self._findings(steps=self.BLOCK_STEP, rows=rows, others=others), [])

    def test_bad_row_whose_file_does_not_hold_the_block(self):
        rows = [_row("`Master-Plan.md` — one section")]
        others = [("Master-Plan.md", "### other\n")]
        self.assertEqual(len(self._findings(steps=self.BLOCK_STEP, rows=rows, others=others)), 1)

    def test_bad_self_row_does_not_hold_the_block(self):
        rows = [_row("`TASK-01-Fixture.md` — whole")]
        self.assertEqual(len(self._findings(steps=self.BLOCK_STEP, rows=rows)), 1)

    def test_bad_one_finding_per_block(self):
        notes = "Paste the `census sweep` pinned block."
        self.assertEqual(len(self._findings(steps=self.BLOCK_STEP, notes=notes)), 1)

    def test_bad_bold_markers_hide_nothing(self):
        for notes in ("**Read** `docs/a.md` first.", "Force-read **`docs/a.md`** first."):
            with self.subTest(notes=notes):
                self.assertEqual(self._named(notes=notes), ["docs/a.md"])
        self.assertEqual(self._named(notes="The **pinned block** `census` applies."), ["census"])

    def test_good_a_star_inside_a_code_span_stays(self):
        self.assertEqual(self._findings(notes="Grep `docs/a*.md` for the heading."), [])

    def test_bad_row_that_is_no_session_orchestration(self):
        for name in ("agent-orchestration-delegated.md", "templates/orchestration.md"):
            with self.subTest(name=name):
                rows = [_row(f"`{name}` — one section")]
                others = [(name, "### other\n")]
                self.assertEqual(len(self._findings(steps=self.BLOCK_STEP, rows=rows, others=others)), 1)

    def test_bad_a_file_name_before_the_words_is_not_the_block(self):
        notes = "Follow the `QZX-S01-01-Orchestration.md` pinned block named `census sweep`."
        self.assertEqual(self._named(notes=notes), ["census sweep"])
        self.assertEqual(self._findings(notes="Follow the `docs/x.json` pinned block."), [])

    def test_bad_block_beside_a_skip_word_that_does_not_negate_it(self):
        for notes in (
            "Run the pinned block `census` against `ES_S01_BASE`.",
            "Run the pinned block `census`; do not edit sources.",
            "Don't edit sources. Run the pinned block `census`.",
        ):
            with self.subTest(notes=notes):
                self.assertEqual(self._named(notes=notes), ["census"])

    def test_good_negated_pinned_block(self):
        for notes in (
            "Don't run the pinned block `census`.",
            "Never paste the `census` pinned block.",
            "WRONG: run the pinned block `census`.",
        ):
            with self.subTest(notes=notes):
                self.assertEqual(self._findings(notes=notes), [])

    def test_good_notes_lines_that_ask_for_no_read(self):
        for notes in (
            "Grep for `config.yaml` across the handlers.",
            "There is no need to read `docs/a.md`.",
            "The runner need not read `docs/a.md`.",
            "<!-- read `docs/a.md` -->",
            "<!--\nread `docs/a.md`\n-->",
        ):
            with self.subTest(notes=notes):
                self.assertEqual(self._findings(notes=notes), [])

    def test_bad_grep_for_a_term_in_a_named_file(self):
        self.assertEqual(self._named(notes="Grep for the heading in `docs/a.md`."), ["docs/a.md"])

    def test_bad_plural_and_colon_forms_of_a_pinned_block(self):
        for notes in ("Run the pinned blocks `a one` and `b two`.", "Run the `a one` and `b two` pinned blocks."):
            with self.subTest(notes=notes):
                self.assertEqual(self._named(notes=notes), ["a one", "b two"])
        self.assertEqual(self._named(notes="Run the pinned block: `a one`."), ["a one"])

    def test_good_the_spawn_prompt_label_is_no_block(self):
        self.assertEqual(self._findings(notes="Paste it on the `Pinned blocks:` line of `out/result.md`."), [])

    def test_bad_block_name_only_inside_a_longer_word(self):
        others = [("QZX-S01-01-Orchestration.md", "The censuses run first. See census-sweep.\n")]
        self.assertEqual(self._named(notes="Run the pinned block `census`.", others=others), ["census"])

    def test_bad_read_beside_a_skip_word_that_does_not_negate_it(self):
        for notes in (
            "Read `docs/a.md` first. Do not edit it.",
            "Read `docs/a.md`; there is no need to change it.",
            "Read `docs/a.md`, never edit it.",
            "If the output does not exist, read `docs/a.md`.",
        ):
            with self.subTest(notes=notes):
                self.assertEqual(self._named(notes=notes), ["docs/a.md"])

    def test_bad_block_after_a_negation_about_something_else(self):
        for notes in (
            "If the output file does not exist, run the pinned block `census`.",
            "Do not edit sources, then run the pinned block `census`.",
            "Don't edit sources -- run the pinned block `census`.",
        ):
            with self.subTest(notes=notes):
                self.assertEqual(self._named(notes=notes), ["census"])

    def test_bad_a_comment_marker_inside_a_code_span_hides_nothing(self):
        steps = "1. Grep `docs/listed.md` for `<!--` markers.\n2. Run the pinned block `census`.\n"
        self.assertEqual(self._named(steps=steps), ["census"])
        self.assertEqual(self._named(notes="Grep `docs/listed.md` for `<!--`.\n\nRead `docs/a.md`."), ["docs/a.md"])

    def test_bad_name_before_the_words_and_a_colon_after(self):
        notes = "Run the `census` pinned block: `grep -c x f` must print 0."
        self.assertEqual(self._named(notes=notes), ["census"])

    def test_good_a_span_the_line_does_not_ask_the_runner_to_read(self):
        for notes in (
            "The output is read by `docs/closeout.py`.",
            "Grep for a `config.yaml` reference in the handlers.",
            "Load the module and run `docs/probe.py`.",
        ):
            with self.subTest(notes=notes):
                self.assertEqual(self._findings(notes=notes), [])

    def test_bad_a_noun_that_looks_like_a_run_verb(self):
        self.assertEqual(self._named(notes="Read the test run output `docs/out.txt`."), ["docs/out.txt"])

    def test_bad_orchestration_row_whose_file_does_not_hold_the_block(self):
        rows = [_row("`Other/QZX-S02-01-01-Orchestration.md` — one section")]
        others = [("Other/QZX-S02-01-01-Orchestration.md", "Pinned blocks: other\n")]
        self.assertEqual(len(self._findings(steps=self.BLOCK_STEP, rows=rows, others=others)), 1)

    def test_good_row_with_a_root_placeholder_holds_the_block(self):
        rows = [_row("`{project_root}/Master-Plan.md` — one section")]
        others = [("Master-Plan.md", "### census sweep\n")]
        self.assertEqual(self._findings(steps=self.BLOCK_STEP, rows=rows, others=others), [])

    def test_bad_negation_before_a_colon_or_but(self):
        for notes, named in (
            ("Do not guess the schema: read `docs/a.md`.", "docs/a.md"),
            ("Do not retype it: paste the `census` pinned block.", "census"),
            ("Do not edit sources but run the pinned block `census`.", "census"),
        ):
            with self.subTest(notes=notes):
                self.assertEqual(self._named(notes=notes), [named])

    def test_bad_section_qualifiers_hide_no_read(self):
        for notes in (
            "Read § 2 of `docs/a.md` first.",
            "Read Step 3.2 of `docs/a.md`.",
            "Read the template's header in `docs/a.md`.",
        ):
            with self.subTest(notes=notes):
                self.assertEqual(self._named(notes=notes), ["docs/a.md"])
        notes = "Read `docs/a.md` § 2 and `docs/b.md` § 3."
        self.assertEqual(self._named(notes=notes), ["docs/a.md", "docs/b.md"])

    def test_good_further_negations(self):
        for notes in (
            "You should not read `docs/a.md`.",
            "You shouldn't read `docs/a.md`.",
            "The runner cannot read `docs/a.md`.",
            "You can't read `docs/a.md`.",
        ):
            with self.subTest(notes=notes):
                self.assertEqual(self._findings(notes=notes), [])

    def test_bad_further_forms_that_name_a_block(self):
        for notes in ("Run the pinned `census` block.", "Run the pinned block (`census`)."):
            with self.subTest(notes=notes):
                self.assertEqual(self._named(notes=notes), ["census"])
        self.assertEqual(self._findings(notes="Keep the pinned block (`docs/x.md` lines 3-9) as it is."), [])

    def test_bad_probe_task(self):
        steps = (
            "1. Read `docs/step-unlisted.md` before editing.\n"
            "2. Force-read the rule at `.claude/rules/step-rule.md` § 3 before editing.\n"
            "3. Follow the Orchestration pinned block named `census sweep`.\n"
            "4. Apply Master Plan lines 40-60 to the output.\n"
        )
        notes = "Force-read `.claude/rules/notes-rule.md` § 2 and read `docs/notes-unlisted.md` first."
        self.assertEqual(len(self._findings(steps=steps, notes=notes)), 5)


def _lint_project(text, files):
    """Check 54 findings for one task inside a project that holds a planwise config and ``files``."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        session = root / "planwise" / "Plans" / "P" / "Session-01-A"
        for rel in ("planwise/config.yaml", *files):
            path = root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("project:\n  name: fixture\n", encoding="utf-8", newline="\n")
        session.mkdir(parents=True, exist_ok=True)
        (session / "TASK-01-Fixture.md").write_text(text, encoding="utf-8", newline="\n")
        with redirect_stderr(StringIO()):
            return [f for f in lint_plan(root / "planwise" / "Plans" / "P", execute=False) if f["check"] == 54]


class TestCheck54SkippedForms(unittest.TestCase):
    """Three forms name no file the task reads: a bare extension, a script a run verb names,
    and another spelling of a file the task already lists."""

    OUT = "planwise/Plans/P/Out/x.md"

    def _named(self, steps, rows=()):
        return sorted(f["message"].split("'")[1] for f in _lint(_task(list(rows), steps=steps)))

    def test_good_a_name_made_only_of_extensions(self):
        steps = ("1. Count each `.md` file, each `.d.ts` file and `handlers/.md`.\n"
                 "2. Escape the name as `SKILL\\.md`.\n"
                 "3. List them with `Glob path='docs/.json'`.\n")
        self.assertEqual(self._named(steps), [])

    def test_bad_a_dot_file_whose_name_is_no_extension(self):
        self.assertEqual(self._named("1. Read `.mcp.json` and `.claude.json`.\n"), [".claude.json", ".mcp.json"])

    def test_bad_real_reads_still_fire(self):
        steps = "1. Read `handlers/run.md` and `.claude/settings.json`.\n"
        self.assertEqual(self._named(steps), [".claude/settings.json", "handlers/run.md"])

    def test_good_a_script_that_a_run_verb_names(self):
        steps = ("1. Run `selftest.py`.\n"
                 "2. **Run** the gate `tools/check.sh`.\n"
                 "3. Then re-run `build.ps1`.\n"
                 "4. Execute a `probe.js` pass.\n"
                 "5. Invoke the script `tools/x.ts`.\n"
                 "6. Rerun both plus `tests/test_c.py`, and call each extra `probe.sh`.\n"
                 "7. The harness runs `tools/y.py`.\n")
        self.assertEqual(self._named(steps), [])

    def test_bad_a_list_of_files_after_an_earlier_run(self):
        steps = "1. Run the tests in `tests/test_a.py`, `tests/test_b.py`.\n"
        self.assertEqual(self._named(steps), ["tests/test_a.py", "tests/test_b.py"])

    def test_bad_only_the_script_right_after_the_verb_is_skipped(self):
        self.assertEqual(self._named("1. Run `a.py` and check `b.py`.\n"), ["b.py"])

    def test_bad_a_file_that_is_no_script_after_a_run_verb(self):
        self.assertEqual(self._named("1. Run `docs/plan.md`.\n"), ["docs/plan.md"])

    def test_bad_a_script_a_run_verb_reads_through_a_preposition(self):
        self.assertEqual(self._named("1. Run on `data.py`.\n"), ["data.py"])

    def test_good_a_run_verb_after_a_clause_start(self):
        steps = ("1. Next run `a.py`.\n"
                 "2. First run `b.py`.\n"
                 "3. When done, run `c.py`.\n"
                 "4. Implement it and run `d.py`.\n"
                 "- [ ] Run `e.py`.\n"
                 "> Finally run `f.py`.\n"
                 "5. Make the gate able to call `g.py` (run `h.py`).\n"
                 "6. Step two: rerun `i.py` | run `j.py`\n"
                 "7. The hook calls `k.py`, and it launches `l.py`.\n")
        self.assertEqual(self._named(steps), [])

    def test_bad_a_run_verb_used_as_a_noun(self):
        steps = ("1. Read the log of the last run `a.py`.\n"
                 "2. Open the dry-run `b.py`.\n"
                 "3. Compare after the second run `c.py`.\n"
                 "4. Find the call site `d.py`.\n"
                 "5. Fix the next run `e.py`.\n"
                 "6. Read the CI run `f.py`.\n"
                 "7. All runs `g.py` recorded.\n"
                 "8. Trace the git calls `h.py` makes.\n"
                 "9. Read the earlier runs `i.py` produced.\n"
                 "10. List its calls `j.py` makes.\n"
                 "11. Call sites `k.py`: update each one.\n"
                 "12. Read the helper and call sites `l.py`.\n")
        self.assertEqual(self._named(steps), [f"{letter}.py" for letter in "abcdefghijkl"])

    def test_bad_a_word_after_the_run_verb_that_reads_the_script(self):
        steps = ("1. Run through `a.py`.\n"
                 "2. Call into `b.py`.\n"
                 "3. Run read `c.py`.\n"
                 "4. Run diff `d.py`.\n"
                 "5. Run, then: run and `e.py`.\n")
        self.assertEqual(self._named(steps), [f"{letter}.py" for letter in "abcde"])

    def test_bad_a_script_read_before_it_is_run(self):
        steps = "1. Read `selftest.py`, then run `selftest.py`.\n"
        self.assertEqual(self._named(steps), ["selftest.py"])

    def test_good_a_relative_read_of_a_listed_file(self):
        text = _task([_row(f"`{self.OUT}`")], steps="1. Read `../Out/x.md`.\n")
        self.assertEqual(_lint_project(text, [self.OUT]), [])

    def test_good_a_project_relative_read_of_a_file_listed_from_the_task_folder(self):
        text = _task([_row("`../Out/x.md`")], steps=f"1. Read `{self.OUT}`.\n")
        self.assertEqual(_lint_project(text, [self.OUT]), [])

    def test_good_a_relative_read_of_an_output_not_written_yet(self):
        text = _task(steps="1. Read `../Out/x.md`.\n", output=f"`{self.OUT}`")
        self.assertEqual(_lint_project(text, []), [])

    def test_bad_an_unwritten_output_spelled_in_another_letter_case(self):
        text = _task(steps="1. Read `../Out/X.md`.\n", output=f"`{self.OUT}`")
        self.assertEqual(len(_lint_project(text, [])), 1)

    def test_bad_an_unwritten_name_under_a_folder_of_another_letter_case(self):
        listed = "planwise/Plans/P/Out/new.md"
        text = _task([_row(f"`{listed}`")], steps="1. Read `../OUT/new.md`.\n")
        self.assertEqual(len(_lint_project(text, [self.OUT])), 1)

    def test_good_a_relative_read_of_the_output_file(self):
        text = _task(steps="1. Read `../Out/x.md`.\n", output=f"`{self.OUT}`")
        self.assertEqual(_lint_project(text, [self.OUT]), [])

    def test_bad_a_spelling_in_another_letter_case(self):
        text = _task([_row(f"`{self.OUT}`")], steps="1. Read `../OUT/x.md`.\n")
        self.assertEqual(len(_lint_project(text, [self.OUT])), 1)

    def test_bad_another_folder_beside_the_listed_file(self):
        listed = "planwise/Plans/P/Outputs/x.md"
        text = _task([_row(f"`{listed}`")], steps="1. Read `../OUT/x.md`.\n")
        self.assertEqual(len(_lint_project(text, [listed, self.OUT])), 1)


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
REFS_LINE = f"**Cross-Sprint Refs:** `{PARSE_REL}`\n"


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
    file that sprint one's first task produces, so it carries a ``cross-sprint:`` dependency.
    The build derives its ``Cross-Sprint Refs`` field from that read."""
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
                                         rc_path=PARSE_REL)]}]},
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
        # An empty project root: the role of each READ row then does not depend on the working directory.
        files, _rec = scaffold_plan.render_all(spec, scaffold_plan.DEFAULT_TEMPLATES, project_root=cls._tmp.name)
        scaffold_plan.write_tree(files, cls.template)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def lint(self, check, *edits, files=(), appends=()):
        """Findings of ``check`` on a copy of the plan after each ``(file, old, new)`` edit
        and each ``(file, text)`` append. Each ``old`` must occur exactly once, so an edit that
        missed its cell fails loudly."""
        with tempfile.TemporaryDirectory() as tmp:
            root = stop_config_walk(tmp) / "plan"
            shutil.copytree(self.template, root)
            for rel in files:
                (root / rel).parent.mkdir(parents=True, exist_ok=True)
                (root / rel).write_text("x\n", encoding="utf-8", newline="\n")
            for rel, old, new in edits:
                path = root / rel
                text = path.read_text(encoding="utf-8")
                self.assertEqual(text.count(old), 1, f"{rel} holds {old!r} {text.count(old)} times")
                path.write_text(text.replace(old, new), encoding="utf-8", newline="\n")
            for rel, added in appends:
                path = root / rel
                path.write_text(path.read_text(encoding="utf-8") + added, encoding="utf-8", newline="\n")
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

    def field(self, value):
        """Findings with the field's value replaced."""
        return self.lint(58, (TASK_TWO_ONE, REFS_LINE, f"**Cross-Sprint Refs:** {value}\n"))

    def read_from(self, path):
        """Findings with the field dropped and the one read row pointed at ``path``."""
        return self.lint(58, (TASK_TWO_ONE, REFS_LINE, ""),
                         (TASK_TWO_ONE, f"| 1 | `{PARSE_REL}` |", f"| 1 | `{path}` |"))

    def one_warning(self, findings):
        self.assertEqual([(f["check"], f["severity"]) for f in findings], [(58, "WARNING")])

    def test_bad_a_none_value_lists_no_path(self):
        findings = self.field("None")
        self.one_warning(findings)
        self.assertIn("does not list it", findings[0]["message"])

    def test_bad_a_task_id_value_lists_no_path(self):
        self.one_warning(self.field("QZX-S01-01-01"))

    def test_good_a_bare_path_value_lists_the_path(self):
        self.assertEqual(self.field(PARSE_REL), [])

    def test_good_another_plans_sprint_folder_from_the_project_root(self):
        self.assertEqual(self.read_from(f"planwise/Plans/PearLedger/{PARSE_REL}"), [])

    def test_good_another_plans_sprint_folder_by_name(self):
        self.assertEqual(self.read_from(f"Meta-QZX/{PARSE_REL}"), [])

    def test_good_a_relative_path_that_leaves_the_plan(self):
        self.assertEqual(self.read_from(f"../../../PearLedger/{PARSE_REL}"), [])

    def test_bad_a_relative_path_inside_the_plan(self):
        self.one_warning(self.read_from(f"../../{PARSE_REL}"))

    def test_bad_a_path_that_names_the_plan_folder(self):
        self.one_warning(self.read_from(f"plan/{PARSE_REL}"))

    def test_bad_a_path_inside_a_command_row(self):
        self.one_warning(self.read_from(f"grep -n rows '{PARSE_REL}'"))

    def read_and_listed(self, path, value):
        """Findings with the one read row pointed at ``path`` and the field's value replaced."""
        return self.lint(58, (TASK_TWO_ONE, REFS_LINE, f"**Cross-Sprint Refs:** {value}\n"),
                         (TASK_TWO_ONE, f"| 1 | `{PARSE_REL}` |", f"| 1 | `{path}` |"))

    def test_good_a_field_that_spells_the_file_from_the_task_folder(self):
        self.assertEqual(self.read_and_listed(f"plan/{PARSE_REL}", f"`../../{PARSE_REL}` (the parser)"), [])

    def test_good_a_shorter_path_outside_a_code_span(self):
        self.assertEqual(self.read_and_listed(f"plan/{PARSE_REL}", f"{PARSE_REL}, from task 01."), [])

    def test_bad_a_field_that_lists_another_file(self):
        self.one_warning(self.field("`src/orchard/parse.py` and Sprint-01-LedgerCore/Sprint-Signoff.md"))

    def test_good_a_full_stop_after_a_code_span(self):
        self.assertEqual(self.read_and_listed(f"plan/{PARSE_REL}", f"See `../../{PARSE_REL}`."), [])

    def test_good_a_markdown_link_lists_its_target(self):
        self.assertEqual(self.read_and_listed(f"plan/{PARSE_REL}", f"[the parser](../../{PARSE_REL})"), [])

    def test_bad_another_plans_file_of_the_same_name_in_the_field(self):
        self.one_warning(self.field(f"`../../../PearLedger/{PARSE_REL}`"))

    def test_good_a_shorter_spelling_with_no_sprint_folder(self):
        for value in ("`Outputs/QZX-parse.md` (task QZX-S01-01-01)", "`QZX-parse.md`"):
            with self.subTest(value=value):
                self.assertEqual(self.field(value), [])

    def test_bad_a_shorter_path_that_names_another_file(self):
        self.one_warning(self.field("`Outputs/QZX-index.md`, `x-QZX-parse.md`"))

    def test_bad_a_none_value_lists_nothing_after_it(self):
        self.one_warning(self.field(f"None, {PARSE_REL} is local"))

    def test_bad_a_path_inside_a_comment_is_not_listed(self):
        self.one_warning(self.field(f"<!-- {PARSE_REL} -->"))

    def test_good_list_lines_under_the_field(self):
        self.assertEqual(self.field(f"\n\n- the parser:\n  `{PARSE_REL}`\n- `src/orchard/parse.py`"), [])

    def test_bad_the_next_field_ends_the_value(self):
        self.one_warning(self.field(f"\n**Note:** x\n- `{PARSE_REL}`"))

    def test_good_a_closing_slash_on_either_side(self):
        folder = PARSE_REL.rsplit("/", 1)[0]
        self.assertEqual(self.read_and_listed(f"{folder}/", f"`{folder}`"), [])
        self.assertEqual(self.read_and_listed(folder, f"`{folder}/`"), [])

    def test_a_space_in_the_folder_names_of_the_own_tree_keeps_one_path(self):
        tree = "/srv/My Projects/app/plan"
        task_dir = f"{tree}/Sprint-02-B/Session-01-C"
        path = f"{tree}/Sprint-01-A/out.md"
        for cell in (f"`{path}`", f"`cat '{path}'`", f"Grep `path='{path}'`"):
            with self.subTest(cell=cell):
                reads = layers_module.cross_sprint_reads("02", [[cell]], own_tree=tree, task_dir=task_dir)
                self.assertEqual(reads, [(0, path, "01")])
                self.assertTrue(layers_module._lists_path(f" `{path}`", path, own_tree=tree, task_dir=task_dir))

    def test_a_command_word_drops_its_leading_name(self):
        tree = "/srv/app/plan"
        for cell in ("`tool --out=plan/Sprint-01-A/out.md`", "`OUT='plan/Sprint-01-A/out.md' tool`"):
            with self.subTest(cell=cell):
                reads = layers_module.cross_sprint_reads(
                    "02", [[cell]], own_tree=tree, task_dir=f"{tree}/Sprint-02-B/Session-01-C")
                self.assertEqual(reads, [(0, "plan/Sprint-01-A/out.md", "01")])


    def test_a_root_alias_names_this_plans_own_tree(self):
        for alias in ("{project_root}/plan", "{plan_path}"):
            with self.subTest(alias=alias):
                self.assertEqual(self.read_and_listed(f"plan/{PARSE_REL}", f"`{alias}/{PARSE_REL}`"), [])
        tree = "/srv/app/planwise/Plans/P"
        read = f"{tree}/{PARSE_REL}"
        listed = f"`{{planwise_root}}/Plans/P/{PARSE_REL}`"
        self.assertTrue(layers_module._lists_path(listed, read, own_tree=tree, task_dir=f"{tree}/Sprint-02-B/S"))
        self.one_warning(self.field(f"`{{planwise_root}}/Plans/PearLedger/{PARSE_REL}`"))

    def test_a_file_named_like_a_sprint_is_no_sprint_folder(self):
        read = "Sprint-01-A/Outputs/Sprint-01-retro.md"
        self.assertTrue(layers_module._lists_path("`Sprint-01-retro.md`", read))
        self.assertEqual(layers_module.cross_sprint_reads("02", [["`docs/Sprint-01-retro.md`"]]), [])

    def test_a_quoted_spaced_path_behind_a_name_stays_one_path(self):
        tree = "/srv/My Projects/app/plan"
        path = f"{tree}/Sprint-01-A/out.md"
        for cell in (f"`tool --out='{path}'`", f'`tool --out="{path}"`'):
            with self.subTest(cell=cell):
                reads = layers_module.cross_sprint_reads(
                    "02", [[cell]], own_tree=tree, task_dir=f"{tree}/Sprint-02-B/S")
                self.assertEqual(reads, [(0, path, "01")])

    def test_bad_a_row_behind_a_plan_alias_is_still_a_read(self):
        for alias in ("{plan_path}", "{project_root}/plan"):
            with self.subTest(alias=alias):
                self.one_warning(self.read_from(f"{alias}/{PARSE_REL}"))

    def test_good_a_listed_file_with_a_space_in_its_name(self):
        path = f"{SPRINT_ONE}/Session-01-ReadPath/Outputs/Design Notes.md"
        self.assertEqual(self.read_and_listed(path, f"`{path}`"), [])

    def test_a_command_that_starts_with_a_relative_script_is_split(self):
        tree = "/srv/app/plan"
        reads = layers_module.cross_sprint_reads(
            "02", [["`../../run.py ../../Sprint-01-A/out.md`"]], own_tree=tree,
            task_dir=f"{tree}/Sprint-02-B/Session-01-C")
        self.assertEqual(reads, [(0, "../../Sprint-01-A/out.md", "01")])

    def test_good_a_listed_path_before_a_dash_or_between_underscores(self):
        for value in (f"{PARSE_REL}\u2014the parser", f"{PARSE_REL}\u2013task 01", f"_{PARSE_REL}_"):
            with self.subTest(value=ascii(value)):
                self.assertEqual(self.field(value), [])

    def reads(self, *cells):
        """The cross-sprint paths of one row, for a task of sprint two."""
        tree = "/srv/app/plan"
        found = layers_module.cross_sprint_reads(
            "02", [list(cells)], own_tree=tree, task_dir=f"{tree}/Sprint-02-B/Session-01-C")
        return [path for _row, path, _sprint in found]

    def test_a_path_with_spaces_below_the_sprint_folder_stays_whole(self):
        for path in ("Sprint-01-A/Outputs/Design Notes.md", "Sprint-01-A/Session-01-X/My Folder/out.md",
                     "Sprint-01-A/Outputs/Run Log.jsonl", "Sprint-01-A/My Reports/"):
            for cell in (f"`{path}`", f"`python x.py '{path}'`", f'`Grep path="{path}"`'):
                with self.subTest(cell=cell):
                    self.assertEqual(self.reads(cell), [path])

    def test_a_command_of_two_words_is_still_split(self):
        for cell in ("`Sprint-01-A/run.py Sprint-01-A/out.md`", "`cat Sprint-01-A/out.md`",
                     "`grep -n 'two words' Sprint-01-A/out.md`", "`python x.py '' Sprint-01-A/out.md`",
                     "`bin/check Sprint-01-A/out.md`", "`../bin/check docs/a.md Sprint-01-A/out.md`"):
            with self.subTest(cell=cell):
                self.assertEqual(self.reads(cell)[-1], "Sprint-01-A/out.md")

    def test_a_folder_before_a_pattern_is_still_read(self):
        self.assertEqual(self.reads("`Sprint-01-A/Outputs/ *.md`"), ["Sprint-01-A/Outputs/"])

    def test_one_file_spelled_with_and_without_an_alias_is_one_read(self):
        cells = ("`{plan_path}/Sprint-01-A/out.md`", "`Sprint-01-A/out.md`")
        self.assertEqual(self.reads(*cells), ["{plan_path}/Sprint-01-A/out.md"])

    def test_good_the_whole_path_beside_other_text_is_listed(self):
        for value in (f"_see {PARSE_REL}_", f"{PARSE_REL}'s schema", f"{PARSE_REL}!"):
            with self.subTest(value=value):
                self.assertEqual(self.field(value), [])

    def test_bad_a_longer_name_that_starts_like_the_path_is_not_it(self):
        for value in (f"see {PARSE_REL}.bak!", f"see {PARSE_REL}x!", f"see other/{PARSE_REL}'s"):
            with self.subTest(value=value):
                self.one_warning(self.field(value))


class TestCrossSprintRefsDerived(_RenderedPlan):
    """The build writes the field from the rows, through the predicate Check 58 reads."""

    INDEX_REL = f"{SPRINT_ONE}/Session-01-ReadPath/Outputs/QZX-index.md"

    @staticmethod
    def row(path):
        return {"priority": 1, "path": path, "kib": 4.0, "tokens_k": 1.5, "purpose": "the module"}

    @staticmethod
    def spec(rows=None, refs=None):
        """The fixture spec, with sprint two's task given ``rows`` and ``refs``."""
        spec = _plan_spec()
        task = spec["sprints"][1]["sessions"][0]["tasks"][0]
        if rows is not None:
            task["required_context"] = rows
        if refs is not None:
            task["cross_sprint_refs"] = refs
        return spec

    def refs_lines(self, rows=None, refs=None, rel=TASK_TWO_ONE, **render):
        with tempfile.TemporaryDirectory() as tmp:
            files, _rec = scaffold_plan.render_all(
                self.spec(rows, refs), scaffold_plan.DEFAULT_TEMPLATES, project_root=tmp, **render)
        return [line for line in files[rel].split("\n") if line.startswith("**Cross-Sprint Refs:**")]

    def lint_errors(self, rows=None, refs=None):
        return scaffold_plan.lint_spec(self.spec(rows, refs), scaffold_plan.DEFAULT_TEMPLATES)

    def line(self, *paths):
        return ["**Cross-Sprint Refs:** " + ", ".join(f"`{path}`" for path in paths)]

    def test_the_line_is_written_once(self):
        self.assertEqual(self.refs_lines(), self.line(PARSE_REL))

    def test_a_task_with_no_cross_sprint_row_has_no_line(self):
        self.assertEqual(self.refs_lines(rel=TASK_ONE_TWO), [])

    def test_two_paths_render_in_row_order(self):
        rows = [self.row(self.INDEX_REL), self.row(PARSE_REL)]
        self.assertEqual(self.refs_lines(rows), self.line(self.INDEX_REL, PARSE_REL))

    def test_a_command_row_names_its_script(self):
        script = f"{SPRINT_ONE}/Session-01-ReadPath/Outputs/QZX-list.py"
        row = {"priority": 1, "kind": "command", "command": f"python {script} --all", "lines": "12",
               "bytes": "300", "kib": 0.3, "tokens_k": 0.1, "purpose": "the rows"}
        self.assertEqual(self.refs_lines([row]), self.line(script))

    def test_the_key_adds_an_off_folder_file_after_the_derived_path(self):
        part = "docs/QZX-context-Part-2.md"
        rows = [self.row(part), self.row(PARSE_REL)]
        self.assertEqual(self.lint_errors(rows, [part]), [])
        self.assertEqual(self.refs_lines(rows, [part]), self.line(PARSE_REL, part))

    def test_lint_refuses_an_entry_under_a_sprint_folder(self):
        errors = self.lint_errors(refs=[PARSE_REL])
        self.assertEqual(len(errors), 1, errors)
        self.assertIn("sits under a Sprint-NN folder", errors[0])

    def test_lint_refuses_an_entry_no_row_names(self):
        errors = self.lint_errors(refs=["QZX-S01-01-01"])
        self.assertEqual(len(errors), 1, errors)
        self.assertIn("no required_context row names", errors[0])

    def test_lint_refuses_a_string_value(self):
        errors = self.lint_errors(refs="None")
        self.assertEqual(len(errors), 1, errors)
        self.assertIn("a list of Required Context paths", errors[0])

    def test_the_plan_folder_decides_which_tree_is_this_plans(self):
        other = f"planwise/Plans/PearLedger/{self.INDEX_REL}"
        own = f"planwise/Plans/OrchardLedger/{self.INDEX_REL}"
        rows = [self.row(PARSE_REL), self.row(other), self.row(own)]
        with tempfile.TemporaryDirectory() as tmp:
            plan_dir = Path(tmp) / "planwise" / "Plans" / "OrchardLedger"
            self.assertEqual(self.refs_lines(rows, plan_dir=plan_dir), self.line(PARSE_REL, own))

    def test_lint_accepts_an_entry_spelled_as_its_row(self):
        for path in ("docs/Design Notes/QZX-part.md", "docs/QZX-part.md:10-40", "docs/QZX-part.md#Scope",
                     "docs/Sprint-01-retro.md"):
            with self.subTest(path=path):
                self.assertEqual(self.lint_errors([self.row(path)], [path]), [])

    def test_lint_accepts_an_empty_list(self):
        self.assertEqual(self.lint_errors(refs=[]), [])

    def test_a_row_path_behind_a_plan_alias_is_derived(self):
        path = f"{{plan_path}}/{PARSE_REL}"
        self.assertEqual(self.refs_lines([self.row(path)]), self.line(path))

    def test_a_file_name_with_a_space_is_written_whole(self):
        path = f"{SPRINT_ONE}/Session-01-ReadPath/Outputs/Design Notes.md"
        self.assertEqual(self.refs_lines([self.row(path)]), self.line(path))

    def test_the_sprint_folder_root_of_a_build(self):
        root = plan_build.sprint_folder_root
        meta = {"abbrev": "QZX", "meta": True}
        self.assertEqual(root(SimpleNamespace(out="build/Orchard"), _plan_spec()), Path("build/Orchard"))
        self.assertEqual(root(SimpleNamespace(out="build/Orchard"), meta), Path("build/Orchard/Meta-QZX"))
        self.assertEqual(root(SimpleNamespace(out="build/Meta-QZX"), meta), Path("build/Meta-QZX"))
        self.assertIsNone(root(SimpleNamespace(), meta))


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
        self.assertEqual(findings[0]["line"], 10)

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
        self.assertEqual(findings[0]["line"], 10)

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
        self.assertIn("outside a code span. The declared output set", findings[0]["message"])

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

    def test_good_an_expected_output_extension_or_run_script(self):
        edit = (TASK_ONE_TWO, EXPECTED_PLACEHOLDER, "Run `selftest.py`. It writes one `.json` record.")
        self.assertEqual(self.only(edit), [])

    def test_good_an_expected_output_spells_a_listed_file_another_way(self):
        notes = f"{SPRINT_ONE}/notes.md"
        edits = ((TASK_ONE_TWO, "`src/orchard/ledger.py`", "`../notes.md`"),
                 (TASK_ONE_TWO, EXPECTED_PLACEHOLDER, f"Match the shape of `{notes}`."))
        findings = self.lint(59, *edits, files=[notes])
        self.assertEqual([f for f in findings if "Expected Output line" in f["message"]], [])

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
        sub_heading = "### References Moved That May Now Be False (Required when the task moves or splits text) <!-- REQUIRED when: changes has move -->\n"
        edit = (TASK_ONE_TWO, sub_heading, f"{sub_heading}\nWrite `docs/notes.md`.\n")
        self.assertEqual(self.only(edit), [])


TEXT_OUTPUT = "**Output:** `src/orchard/index.py (rows 1-2 only)`\n"
TEXT_WRITE_ROW = "| `src/orchard/index.py (rows 1-2 only)` | QZX-S01-01-02 |"
TEXT_MEMBER_ROW = "| L2 | {2} | `src/orchard/index.py (rows 1-2 only)` |"


TASK_TWO_OUTPUT = "**Output:** `Outputs/QZX-use.md`\n"
MIXED_TWO_OUTPUT = "**Output:** `Outputs/QZX-use.md`, and `src/orchard/use.py`\n"
# The producer's own rendering of sprint two's one layer row in the Orchestration write-target table.
USE_MEMBER_ROW = "| L1 | {1} | `Outputs/QZX-use.md` |"
MIXED_USE_MEMBER_ROW = "| L1 | {1} | `Outputs/QZX-use.md`, `src/orchard/use.py` |"


class TestCheck59NoneOnlyWriteSet(_RenderedPlan):
    """Sprint two's one task writes only under ``Outputs/``, so the plan writer leaves its
    Write-Set table with the single ``none`` row."""

    @classmethod
    def setUpClass(cls):
        spec = copy.deepcopy(_plan_spec())
        spec["sprints"][1]["sessions"][0]["tasks"][0]["outputs"] = ["Outputs/QZX-use.md"]
        assert scaffold_plan.lint_spec(spec, scaffold_plan.DEFAULT_TEMPLATES) == []
        cls._tmp = tempfile.TemporaryDirectory()
        cls.template = Path(cls._tmp.name) / "plan"
        files, _rec = scaffold_plan.render_all(spec, scaffold_plan.DEFAULT_TEMPLATES)
        scaffold_plan.write_tree(files, cls.template)

    def test_good_a_none_only_write_set_with_outputs_only(self):
        plan = (self.template / SPRINT_TWO_PLAN).read_text(encoding="utf-8").splitlines()
        self.assertEqual(layers_module._write_set_rows(plan), [])
        self.assertEqual(self.lint(59), [])

    def test_bad_a_none_only_write_set_beside_a_written_file(self):
        # The Orchestration cell names the added path too, so only the Write-Set branch fires.
        orchestration = f"{SPRINT_TWO}/Session-01-Extras/QZX-S02-01-Orchestration.md"
        edits = ((TASK_TWO_ONE, TASK_TWO_OUTPUT, MIXED_TWO_OUTPUT),
                 (orchestration, USE_MEMBER_ROW, MIXED_USE_MEMBER_ROW))
        findings = self.lint(59, *edits)
        self.assertEqual([(f["severity"], f["file"]) for f in findings], [("WARNING", TASK_TWO_ONE)])
        self.assertIn("'src/orchard/use.py'", findings[0]["message"])
        self.assertIn("Write-Set row", findings[0]["message"])

    def test_good_check_81_reads_no_write_set_from_a_none_only_table(self):
        cache: dict = {}
        self.assertEqual(layers_module._sprint_plan_in(self.template / SPRINT_TWO, cache)[0], [])


class TestCheck59OnASpecOutputWithText(_RenderedPlan):
    """Task 2's spec output carries text, and the plan writer puts that text inside the code span."""

    @classmethod
    def setUpClass(cls):
        spec = copy.deepcopy(_plan_spec())
        spec["sprints"][0]["sessions"][0]["tasks"][1]["outputs"] = ["src/orchard/index.py (rows 1-2 only)"]
        assert scaffold_plan.lint_spec(spec, scaffold_plan.DEFAULT_TEMPLATES) == []
        cls._tmp = tempfile.TemporaryDirectory()
        cls.template = Path(cls._tmp.name) / "plan"
        # An empty project root: the role of each READ row then does not depend on the working directory.
        files, _rec = scaffold_plan.render_all(spec, scaffold_plan.DEFAULT_TEMPLATES, project_root=cls._tmp.name)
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


TASK_ONE_ONE_READ = "| 1 | `src/orchard/ledger.py` | 4.0 | ~1.5K | READ (plan-time estimate) | the module |"
PRODUCED_READ = "| 1 | `src/orchard/parse.py` | 4.0 | ~1.5K | READ (plan-time estimate) | the module |"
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
        self.assertEqual(findings[0]["line"], 9)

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
            (TASK_ONE_TWO, TASK_ONE_ONE_READ, "| 1 | `src/orchard/ledger.py` | 4.0 | ~1.5K | READ (plan-time estimate) | the module |"),
        )
        self.assertEqual(self.lint(60, *edits), [])

    def test_bad_a_producer_folder_on_the_output_line_holds_the_read_and_is_not_listed(self):
        edits = (
            (TASK_ONE_ONE, PARSE_OUTPUT, FOLDER_OUTPUT),
            (TASK_ONE_TWO, INDEX_DEPENDS, "**Depends On:** -\n"),
            (TASK_ONE_TWO, TASK_ONE_ONE_READ, "| 1 | `src/orchard/ledger.py` | 4.0 | ~1.5K | READ (plan-time estimate) | the module |"),
        )
        self.assertEqual([f["severity"] for f in self.lint(60, *edits)], ["ERROR"])

    def test_good_a_bare_file_name_is_never_matched(self):
        edits = (
            (TASK_ONE_TWO, INDEX_DEPENDS, "**Depends On:** -\n"),
            (TASK_ONE_TWO, TASK_ONE_ONE_READ, "| 1 | `parse.py` | 4.0 | ~1.5K | READ (plan-time estimate) | the module |"),
        )
        self.assertEqual(self.lint(60, *edits), [])

    def test_good_a_later_task_is_not_a_producer(self):
        edit = (TASK_ONE_ONE, TASK_ONE_ONE_READ, "| 1 | `src/orchard/index.py` | 4.0 | ~1.5K | READ (plan-time estimate) | the module |")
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
        # An empty project root: the role of each READ row then does not depend on the working directory.
        files, _rec = scaffold_plan.render_all(spec, scaffold_plan.DEFAULT_TEMPLATES, project_root=cls._tmp.name)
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


# --- Check 60: root-level files, register pairs and the entries that draw no warning ---
MASTER_PLAN = "QZX-Master-Plan.md"
NO_DEPENDS = "**Depends On:** -\n"
INDEX_OUTPUT = "**Output:** `src/orchard/index.py`\n"
STEPS_HEADING = "## Execution Steps <!-- REQUIRED -->\n"
CONSUMES_SEPARATOR = "|------|----------|----------------|--------------|------------------|----------------|\n"


@pytest.fixture(scope="module")
def rendered():
    """The rendered two-sprint plan, for the cases that are plain functions."""
    class Plan(_RenderedPlan):
        def runTest(self):
            pass

    Plan.setUpClass()
    yield Plan()
    Plan.tearDownClass()


def _read_row(path):
    return f"| 1 | `{path}` | 4.0 | ~1.5K | READ (plan-time estimate) | the module |"


def _of_task(findings, rel):
    return [(f["severity"], f["file"]) for f in findings if f["file"] == rel]


def _consumes_row(producer, consumer):
    """One ``## Consumes`` row under the header the sprint-plan template renders."""
    row = f"| `ParsedRows` | parsed rows | {producer} | `git log -1` | a count of at least 1 | {consumer} |\n"
    return SPRINT_TWO_PLAN, CONSUMES_SEPARATOR, CONSUMES_SEPARATOR + row


def _contract_keys(producer, consumer):
    """A ``## Contract Keys`` section under the header rows of the master-plan template."""
    lines = (Path(scaffold_plan.DEFAULT_TEMPLATES) / "master-plan.md").read_text(encoding="utf-8").split("\n")
    at = next(i for i, line in enumerate(lines) if line.startswith("## Contract Keys"))
    head = next(i for i in range(at, len(lines)) if lines[i].startswith("|"))
    row = f"| `parse_rows` | function | `def parse_rows(` | assumption | {producer} | {consumer} |\n"
    return MASTER_PLAN, "\n## Contract Keys\n\n" + "\n".join(lines[head:head + 2]) + "\n" + row


def test_check60_root_level_file_producer_is_required(rendered):
    producer = (TASK_ONE_ONE, PARSE_OUTPUT, "**Output:** `src/orchard/parse.py`, `CLAUDE.md`, and `Outputs/QZX-parse.md`\n")
    for read in ("CLAUDE.md", "./CLAUDE.md"):
        same_session = ((TASK_ONE_TWO, INDEX_DEPENDS, NO_DEPENDS), (TASK_ONE_TWO, TASK_ONE_ONE_READ, _read_row(read)))
        cross_sprint = ((TASK_TWO_ONE, SPRINT_TWO_DEPENDS, NO_DEPENDS),
                        (TASK_TWO_ONE, f"| 1 | `{PARSE_REL}` |", f"| 1 | `{read}` |"))
        for reader, edits in ((TASK_ONE_TWO, same_session), (TASK_TWO_ONE, cross_sprint)):
            findings = rendered.lint(60, producer, *edits)
            assert _of_task(findings, reader) == [("ERROR", reader)], (read, reader, findings)
            assert "'CLAUDE.md'" in _only_file(findings, reader)[0]["message"]


def test_check60_bare_name_never_meets_a_longer_path(rendered):
    for written, read in (("docs/README.md", "README.md"), ("README.md", "docs/README.md")):
        findings = rendered.lint(
            60,
            (TASK_ONE_ONE, PARSE_OUTPUT, f"**Output:** `{written}`\n"),
            (TASK_ONE_TWO, INDEX_DEPENDS, NO_DEPENDS),
            (TASK_ONE_TWO, TASK_ONE_ONE_READ, _read_row(read)),
        )
        assert _of_task(findings, TASK_ONE_TWO) == [], (written, read, findings)


def test_check60_register_pair_missing_is_error(rendered):
    dropped = (TASK_ONE_TWO, INDEX_DEPENDS, NO_DEPENDS)
    keys = rendered.lint(60, dropped, appends=[_contract_keys("QZX-S01-01-01", "QZX-S01-01-02")])
    assert _of_task(keys, TASK_ONE_TWO) == [("ERROR", TASK_ONE_TWO)], keys
    message = _only_file(keys, TASK_ONE_TWO)[0]["message"]
    assert "Contract Keys row" in message and "has no '01' entry" in message, message

    # The reader names no path in Required Context, neither a read nor its own self row, and
    # the pair still checks it. A task with no reads draws no WARNING.
    no_reads = (
        (TASK_TWO_ONE, f"| 1 | `{PARSE_REL}` |", "| 1 | the parsed rows |"),
        (TASK_TWO_ONE, f"| 2 | `{TASK_TWO_ONE.rsplit('/', 1)[1]}` |", "| 2 | this task file |"),
    )
    consumes = rendered.lint(60, *no_reads, _consumes_row("QZX-S01-01-02", "QZX-S02-01-01"))
    assert _of_task(consumes, TASK_TWO_ONE) == [("ERROR", TASK_TWO_ONE)], consumes
    message = _only_file(consumes, TASK_TWO_ONE)[0]["message"]
    assert "Consumes row" in message and "has no 'cross-sprint: QZX-S01-01-02' entry" in message, message

    wrong = (TASK_TWO_ONE, SPRINT_TWO_DEPENDS, "**Depends On:** cross-session: QZX-S01-01-01\n")
    findings = rendered.lint(60, *no_reads, wrong, _consumes_row("QZX-S01-01-01", "QZX-S02-01-01"))
    assert _of_task(findings, TASK_TWO_ONE) == [("ERROR", TASK_TWO_ONE)], findings
    assert "names it as 'cross-session: QZX-S01-01-01'" in _only_file(findings, TASK_TWO_ONE)[0]["message"]


def test_check60_a_range_in_a_register_cell_is_an_error(rendered):
    keys, consumes = "QZX-S01-01-02, 03", "QZX-S01-01-01 to QZX-S01-01-02"
    cut = rendered.lint(60, appends=[_contract_keys("QZX-S01-01-01", keys)])
    assert _of_task(cut, MASTER_PLAN) == [("ERROR", MASTER_PLAN)], cut
    [finding] = _only_file(cut, MASTER_PLAN)
    assert finding["message"].startswith("The Contract Keys row ") and repr(keys) in finding["message"], finding
    assert finding["command"].startswith("| `parse_rows` |") and finding["line"] > 1, finding

    cut = rendered.lint(60, _consumes_row(consumes, "QZX-S02-01-01"))
    assert _of_task(cut, SPRINT_TWO_PLAN) == [("ERROR", SPRINT_TWO_PLAN)], cut
    assert repr(consumes) in _only_file(cut, SPRINT_TWO_PLAN)[0]["message"], cut

    whole = rendered.lint(60, _consumes_row("QZX-S01-01-01, QZX-S01-01-02", "QZX-S02-01-01"),
                          appends=[_contract_keys("QZX-S01-01-01", "QZX-S01-01-02, QZX-S02-01-01")])
    assert _of_task(whole, MASTER_PLAN) == _of_task(whole, SPRINT_TWO_PLAN) == [], whole


def test_check60_a_range_of_another_plan_is_no_finding(rendered):
    foreign = "ABQZX-S01-01-01, 02"
    for cells in ((foreign, "QZX-S02-01-01"), ("QZX-S01-01-01", foreign)):
        findings = rendered.lint(60, _consumes_row(*cells), appends=[_contract_keys(*cells)])
        assert _of_task(findings, MASTER_PLAN) == _of_task(findings, SPRINT_TWO_PLAN) == [], (cells, findings)


def _plan_document(rendered, rel, old="", new=""):
    """The text of one rendered plan document, with its one ``old`` replaced by ``new``."""
    text = (rendered.template / rel).read_text(encoding="utf-8")
    assert not old or text.count(old) == 1, (rel, old)
    return text.replace(old, new) if old else text + new


def test_check60_a_plan_document_below_outputs_is_not_read(rendered):
    cut = "QZX-S01-01-01, 02"
    sprint = _plan_document(rendered, *_consumes_row(cut, "QZX-S02-01-01"))
    master = _plan_document(rendered, MASTER_PLAN, new=_contract_keys(cut, "QZX-S02-01-01")[1])
    pair = _plan_document(rendered, *_consumes_row("QZX-S01-01-02", "QZX-S02-01-01"))
    name, before = SPRINT_TWO_PLAN.rsplit("/", 1)[1], rendered.lint(60)

    def lint_copy(rel, text):
        return rendered.lint(60, files=(rel,), appends=[(rel, text)])

    for folder in ("Outputs", f"{TASK_TWO_ONE.rsplit('/', 1)[0]}/Outputs/before"):
        for rel, text in ((f"{folder}/{name}", sprint), (f"{folder}/{MASTER_PLAN}", master), (f"{folder}/{name}", pair)):
            assert lint_copy(rel, text) == before, rel
    # The control: outside an Outputs/ folder each copy is read.
    for rel, text, found_in in ((f"Copies/{name}", sprint, None), (f"Copies/{MASTER_PLAN}", master, None),
                                (f"Copies/{name}", pair, TASK_TWO_ONE)):
        found_in = found_in or rel
        assert ("ERROR", found_in) in _of_task(lint_copy(rel, text), found_in), rel


def test_check60_a_range_in_a_meta_sprint_plan_is_an_error(rendered):
    rel = SPRINT_TWO_PLAN.replace("QZX-S02-", "QZX-META-S02-")
    text = _plan_document(rendered, *_consumes_row("QZX-S01-01-01, 02", "QZX-S02-01-01"))
    assert _of_task(rendered.lint(60, files=(rel,), appends=[(rel, text)]), rel) == [("ERROR", rel)]


@pytest.mark.parametrize("name", ["S02", "Sprint-02", "QZX-S02-Extras", "qzx-S02", "META-QZX-S02"])
def test_check60_a_file_name_without_the_plan_abbreviation_hides_no_range(rendered, name):
    rel = f"Copies/{name}-Sprint-Plan.md"  # its own folder: some file systems read `qzx-S02` as `QZX-S02`
    text = _plan_document(rendered, *_consumes_row("QZX-S01-01-01, 02", "QZX-S02-01-01"))
    assert _of_task(rendered.lint(60, files=(rel,), appends=[(rel, text)]), rel) == [("ERROR", rel)]


def test_check60_the_task_files_decide_which_ids_are_the_plans_own(rendered):
    rel, cut = "Copies/ABQZX-S02-Sprint-Plan.md", "QZX-S01-01-01, 02"
    path, separator, row = _consumes_row(cut, "QZX-S02-01-01")
    text = _plan_document(rendered, path, separator, row + _consumes_row("ABQZX-S01-01-01", "ABQZX-S02-01-01")[2].split("\n")[1] + "\n")
    prose = (MASTER_PLAN, "\nIt supersedes ABQZX-S01-01-01.\n")
    assert _of_task(rendered.lint(60, files=(rel,), appends=[(rel, text), prose]), rel) == [("ERROR", rel)]

    # Two plans under one root: neither document hides a range of the other plan's ids.
    task = TASK_ONE_ONE.replace("QZX", "ABQZX")
    body = (task, _plan_document(rendered, TASK_ONE_ONE).replace("QZX", "ABQZX"))
    assert _of_task(rendered.lint(60, files=(rel, task), appends=[(rel, text), body]), rel) == [("ERROR", rel)]
    other = _consumes_row("ABQZX-S01-01-01, 02", "QZX-S02-01-01")
    for files, appends, count in (((), (), 0), ((task,), (body,), 1)):
        assert len(_of_task(rendered.lint(60, other, files=files, appends=appends), SPRINT_TWO_PLAN)) == count

    # A document of another plan, with no task file of that plan, still reports a range of its own ids.
    text = _plan_document(rendered, *other)
    assert _of_task(rendered.lint(60, files=(rel,), appends=[(rel, text)]), rel) == [("ERROR", rel)]


@pytest.mark.parametrize(("name", "cells", "count"), [
    ("QZX-S02", ("ABQZX-S01-01-01, 02", "QZX-S02-01-01"), 0), ("QZX-S02", ("QZX-S01-01-01, 02", "QZX-S02-01-01"), 1),
    ("ABQZX-S02", ("QZX-S01-01-01, 02", "QZX-S02-01-01"), 1)])
def test_check60_with_no_task_file_the_register_ids_decide(tmp_path, name, cells, count):
    row = _consumes_row(*cells)[2].split("\n")[1]
    head = "| Name | Artifact | Producing Task | Read Command | Consumer Asserts | Consuming Task |"
    text = f"# Sprint\n\nIt supersedes ABQZX-S01-01-01.\n\n## Consumes\n\n{head}\n|---|---|---|---|---|---|\n{row}\n"
    root = stop_config_walk(tmp_path) / "plan"
    root.mkdir()
    (root / f"{name}-Sprint-Plan.md").write_text(text, encoding="utf-8", newline="\n")
    with redirect_stderr(StringIO()):
        assert len([f for f in lint_plan(root, execute=False) if f["check"] == 60]) == count


def test_check60_register_backed_entry_draws_no_warning(rendered):
    other_read = (TASK_TWO_ONE, f"| 1 | `{PARSE_REL}` |", "| 1 | `src/orchard/ledger.py` |")
    assert _of_task(rendered.lint(60, other_read), TASK_TWO_ONE) == [("WARNING", TASK_TWO_ONE)]
    backed = rendered.lint(60, other_read, _consumes_row("QZX-S01-01-01", "QZX-S02-01-01"))
    assert _of_task(backed, TASK_TWO_ONE) == [], backed

    assert _of_task(rendered.lint(60), TASK_ONE_TWO) == [("WARNING", TASK_ONE_TWO)]
    backed = rendered.lint(60, appends=[_contract_keys("QZX-S01-01-01", "QZX-S01-01-02")])
    assert _of_task(backed, TASK_ONE_TWO) == [], backed


def test_check60_step_gate_entry_draws_no_warning(rendered):
    for named in ("Outputs/QZX-parse.md", "src/orchard/parse.py"):
        step = f"{STEPS_HEADING}\n0. Run `Grep` with `path='{named}'` for the marker line.\n"
        findings = rendered.lint(60, (TASK_ONE_TWO, STEPS_HEADING, step))
        assert _of_task(findings, TASK_ONE_TWO) == [], (named, findings)
    unrelated = f"{STEPS_HEADING}\n0. Run `Grep` with `path='src/orchard/other.py'` for the marker line.\n"
    findings = rendered.lint(60, (TASK_ONE_TWO, STEPS_HEADING, unrelated))
    assert _of_task(findings, TASK_ONE_TWO) == [("WARNING", TASK_ONE_TWO)], findings


def test_check60_shared_output_entry_draws_no_warning(rendered):
    shared = (TASK_ONE_TWO, INDEX_OUTPUT, "**Output:** `src/orchard/index.py`, `src/orchard/parse.py`\n")
    assert _of_task(rendered.lint(60, shared), TASK_ONE_TWO) == []


def test_check60_an_annotated_same_session_entry_names_its_task(rendered):
    # The build write-back accepts this entry for the pair, so the lint does too.
    annotated = (TASK_ONE_TWO, INDEX_DEPENDS, "**Depends On:** 01 (parser)\n")
    findings = rendered.lint(60, annotated, appends=[_contract_keys("QZX-S01-01-01", "QZX-S01-01-02")])
    assert _of_task(findings, TASK_ONE_TWO) == [], findings


def test_check60_a_step_that_runs_the_product_backs_the_entry(rendered):
    produced = (TASK_ONE_ONE, PARSE_OUTPUT, "**Output:** `tools/gen.py`\n")
    for step in ("Run `tools/gen.py`.", "Run `python -B tools/gen.py --all`.", "Run `gen --from=tools/gen.py`."):
        findings = rendered.lint(60, produced, (TASK_ONE_TWO, STEPS_HEADING, f"{STEPS_HEADING}\n0. {step}\n"))
        assert _of_task(findings, TASK_ONE_TWO) == [], (step, findings)


def _unlisted_reader(rendered, reader, depends, read_row, read, *edits):
    """Check 60 on ``reader`` with no Depends On entry and ``read`` as its Required Context file."""
    edits = (*edits, (reader, depends, NO_DEPENDS), (reader, read_row, f"| 1 | `{read}` |"))
    return _of_task(rendered.lint(60, *edits), reader)


def test_check60_an_outputs_read_is_the_readers_own_session(rendered):
    row = f"| 1 | `{PARSE_REL}` |"
    assert _unlisted_reader(rendered, TASK_TWO_ONE, SPRINT_TWO_DEPENDS, row, "Outputs/QZX-parse.md") == []


def test_check60_a_placeholder_or_parent_folder_read_is_resolved(rendered):
    row = f"| 1 | `{PARSE_REL}` |"
    read = "{project_root}/src/orchard/parse.py"
    found = _unlisted_reader(rendered, TASK_TWO_ONE, SPRINT_TWO_DEPENDS, row, read)
    assert found == [("ERROR", TASK_TWO_ONE)], found
    row = TASK_ONE_ONE_READ.split(" 4.0", 1)[0]
    read = "../Session-01-ReadPath/Outputs/QZX-parse.md"
    found = _unlisted_reader(rendered, TASK_ONE_TWO, INDEX_DEPENDS, row, read)
    assert found == [("ERROR", TASK_ONE_TWO)], found


def test_check60_a_list_output_and_a_root_folder_are_producers(rendered):
    row = TASK_ONE_ONE_READ.split(" 4.0", 1)[0]
    for output, read, expected in (
        ("**Output:**\n\n- `src/orchard/parse.py`\n", "src/orchard/parse.py", [("ERROR", TASK_ONE_TWO)]),
        ("**Output:** `tests/`\n", "tests/test_parse.py", [("ERROR", TASK_ONE_TWO)]),
        ("**Output:** `tests/`\n", "src/tests/test_parse.py", []),
    ):
        found = _unlisted_reader(rendered, TASK_ONE_TWO, INDEX_DEPENDS, row, read,
                                 (TASK_ONE_ONE, PARSE_OUTPUT, output))
        assert found == expected, (output, read, found)


def test_check60_a_plugin_root_read_names_no_product(rendered):
    row = f"| 1 | `{PARSE_REL}` |"
    read = "{plugin_root}/src/orchard/parse.py"
    assert _unlisted_reader(rendered, TASK_TWO_ONE, SPRINT_TWO_DEPENDS, row, read) == []


def test_check60_a_planwise_root_read_is_under_the_planwise_folder(rendered):
    row = TASK_ONE_ONE_READ.split(" 4.0", 1)[0]
    for output, expected in (("planwise/config.yaml", [("ERROR", TASK_ONE_TWO)]), ("config.yaml", [])):
        found = _unlisted_reader(rendered, TASK_ONE_TWO, INDEX_DEPENDS, row, "{planwise_root}/config.yaml",
                                 (TASK_ONE_ONE, PARSE_OUTPUT, f"**Output:** `{output}`\n"))
        assert found == expected, (output, found)


def _in_a_project(rendered, *edits):
    """Check 60 on the rendered plan, placed at ``planwise/Plans/OrchardLedger`` in a project."""
    with tempfile.TemporaryDirectory() as tmp:
        config = Path(tmp) / "planwise" / "config.yaml"
        root = Path(tmp) / "planwise" / "Plans" / "OrchardLedger"
        shutil.copytree(rendered.template, root)
        config.write_text("project:\n  name: fixture\n", encoding="utf-8", newline="\n")
        for rel, old, new in edits:
            text = (root / rel).read_text(encoding="utf-8")
            assert text.count(old) == 1, (rel, old)
            (root / rel).write_text(text.replace(old, new), encoding="utf-8", newline="\n")
        with redirect_stderr(StringIO()):
            return [f for f in lint_plan(root, execute=False) if f["check"] == 60]


def test_check60_a_parent_folder_read_that_leaves_the_plan_is_resolved(rendered):
    row = TASK_ONE_ONE_READ.split(" 4.0", 1)[0]
    master_in_plan = "planwise/Plans/OrchardLedger/QZX-Master-Plan.md"
    for output, read, expected in (
        ("CLAUDE.md", "../../../../../CLAUDE.md", [("ERROR", TASK_ONE_TWO)]),
        (master_in_plan, "../../QZX-Master-Plan.md", [("ERROR", TASK_ONE_TWO)]),
        ("QZX-Master-Plan.md", "../../QZX-Master-Plan.md", []),
    ):
        found = _in_a_project(
            rendered, (TASK_ONE_ONE, PARSE_OUTPUT, f"**Output:** `{output}`\n"),
            (TASK_ONE_TWO, INDEX_DEPENDS, NO_DEPENDS), (TASK_ONE_TWO, row, f"| 1 | `{read}` |"),
        )
        assert _of_task(found, TASK_ONE_TWO) == expected, (output, read, found)


def test_check60_an_annotated_entry_that_nothing_backs_draws_a_warning(rendered):
    for entry in ("01 (parser)", "task 01", "01. Task 03 runs after this task", "01 – parser"):
        findings = rendered.lint(60, (TASK_ONE_TWO, INDEX_DEPENDS, f"**Depends On:** {entry}\n"))
        assert _of_task(findings, TASK_ONE_TWO) == [("WARNING", TASK_ONE_TWO)], (entry, findings)
    # A number that a note's own comma list cuts off is no entry.
    note = (TASK_ONE_ONE, NO_DEPENDS, "**Depends On:** - (see tables 1, 2 and 4)\n")
    assert _of_task(rendered.lint(60, note), TASK_ONE_ONE) == []


def test_check60_a_bracketed_note_is_no_part_of_an_entry(rendered):
    cut_off = (TASK_ONE_TWO, INDEX_DEPENDS, "**Depends On:** - (uses rows 3, 1 and 4)\n")
    findings = rendered.lint(60, cut_off, appends=[_contract_keys("QZX-S01-01-01", "QZX-S01-01-02")])
    assert _of_task(findings, TASK_ONE_TWO) == [("ERROR", TASK_ONE_TWO)], findings
    noted = (TASK_TWO_ONE, SPRINT_TWO_DEPENDS, SPRINT_TWO_DEPENDS.rstrip("\n") + " (the parser)\n")
    assert _of_task(rendered.lint(60, noted), TASK_TWO_ONE) == []


def test_check60_the_write_back_reads_a_bracketed_note_the_same_way(rendered):
    files = {p.relative_to(rendered.template).as_posix(): p.read_text(encoding="utf-8")
             for p in rendered.template.rglob("*.md")}
    cell = "07 (uses rows 3, 1 and 4)"
    for rel, old in ((TASK_ONE_TWO, INDEX_DEPENDS), (ORCHESTRATION_ONE, INDEX_ROW), (SPRINT_ONE_PLAN, INDEX_ROW)):
        assert files[rel].count(old) == 1, (rel, old)
        new = f"**Depends On:** {cell}\n" if rel == TASK_ONE_TWO else INDEX_ROW.replace("| 01 |", f"| {cell} |")
        files[rel] = files[rel].replace(old, new)
    pairs = [("QZX-S01-01-01", "QZX-S01-01-02", "a register row")]
    findings = scaffold_depends.depends_writeback(files, "QZX", pairs=pairs)[2]
    assert len(findings) == 1 and "Depends On has no 01" in findings[0], findings


def test_check60_an_output_qualifier_or_a_locator_folder_is_read_as_the_file(rendered):
    row = TASK_ONE_ONE_READ.split(" 4.0", 1)[0]
    for output, read, expected in (
        ("**Output:** `src/orchard/parse.py#Rows`\n", "src/orchard/parse.py", [("ERROR", TASK_ONE_TWO)]),
        ("**Output:** `parse.py` and `test_parse.py` in `tests/`\n", "tests/test_other.py", []),
        # A deeper folder beside a bare name stays a product of its own.
        ("**Output:** `CLAUDE.md`, `src/orchard/gen/`\n", "src/orchard/gen/a.py", [("ERROR", TASK_ONE_TWO)]),
    ):
        found = _unlisted_reader(rendered, TASK_ONE_TWO, INDEX_DEPENDS, row, read,
                                 (TASK_ONE_ONE, PARSE_OUTPUT, output))
        assert found == expected, (output, read, found)


def test_check60_a_step_heading_backs_the_entry(rendered):
    produced = (TASK_ONE_ONE, PARSE_OUTPUT, "**Output:** `tools/gen.py`\n")
    steps = f"{STEPS_HEADING}\n\n### Step 1: run `tools/gen.py`\n"
    findings = rendered.lint(60, produced, (TASK_ONE_TWO, STEPS_HEADING, steps))
    assert _of_task(findings, TASK_ONE_TWO) == [], findings


def test_check60_a_node_id_or_a_fenced_command_backs_the_entry(rendered):
    produced = (TASK_ONE_ONE, PARSE_OUTPUT, "**Output:** `tests/test_parse.py`\n")
    for step in ("Run `pytest tests/test_parse.py::TestA`.",
                 "Run:\n\n   ```bash\n   python -m pytest tests/test_parse.py::TestA -q\n   ```"):
        findings = rendered.lint(60, produced, (TASK_ONE_TWO, STEPS_HEADING, f"{STEPS_HEADING}\n0. {step}\n"))
        assert _of_task(findings, TASK_ONE_TWO) == [], (step, findings)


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


def _estimate_task(estimate=None, outputs=4, rows=4, commands=3):
    """A task file whose derived count is ``2 * outputs + rows + commands``, 15 by default."""
    return "\n".join(task(
        estimate=estimate,
        outputs=tuple(f"src/orchard/part{n}.py" for n in range(outputs)),
        rows=rows,
        commands=tuple(f"python -B check{n}.py" for n in range(commands)),
    )) + "\n"


class TestCheck90TurnEstimateOverTurnLimit(unittest.TestCase):
    """The estimate lines come from the template's own line. The limit is patched to 50, so the
    cases do not move when the agent file does."""

    def findings(self, *texts, limit: "int | None" = 50, orchestration=None, check=90):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(layers_module.turn_estimate, "turn_limit", return_value=limit):
            for number, text in enumerate(texts, start=1):
                (Path(tmp) / f"TASK-0{number}-Fixture.md").write_text(text, encoding="utf-8", newline="\n")
            if orchestration:
                (Path(tmp) / "ABC-S01-01-Orchestration.md").write_text(orchestration, encoding="utf-8", newline="\n")
            with redirect_stderr(StringIO()):
                return [f for f in lint_plan(Path(tmp), execute=False) if f["check"] == check]

    def test_the_count_per_dispatch_against_the_line(self):
        # 40 of 50 passes and 41 is reported.
        cases = {
            "extra 30 + derived 15": (_estimate_task(new_line(30)), "about 45 tool calls"),
            "extra 26 + derived 15, at 41": (_estimate_task(new_line(26)), "about 41 tool calls"),
            "extra 25 + derived 15, at 40": (_estimate_task(new_line(25)), None),
            "90 in 2 dispatches": (_estimate_task(new_line(75, 2)), "about 45 per dispatch"),
            "70 in 2 dispatches": (_estimate_task(new_line(55, 2)), None),
            "a legacy total below the derived count": (
                _estimate_task(legacy_line(20), outputs=15, rows=10, commands=5), "about 45 tool calls"),
            "no estimate line": (_estimate_task(outputs=15, rows=10, commands=5), "no estimate line"),
        }
        for name, (text, expected) in cases.items():
            with self.subTest(name=name):
                found = self.findings(text)
                if expected is None:
                    self.assertEqual(found, [])
                    continue
                self.assertEqual([(f["check"], f["severity"]) for f in found], [(90, "WARNING")])
                self.assertIn(expected, found[0]["message"])
                self.assertIn("above 80 percent of the 50-turn limit of task-runner (40 turns)", found[0]["message"])

    def test_the_finding_sits_at_the_estimate_line_or_the_output_line(self):
        cases = {
            "estimate line": (_estimate_task(new_line(30)), "**Turn estimate:**"),
            "output line": (_estimate_task(outputs=15, rows=10, commands=5), "**Output:**"),
        }
        for name, (text, start) in cases.items():
            with self.subTest(name=name):
                finding = self.findings(text)[0]
                self.assertTrue(text.split("\n")[finding["line"] - 1].startswith(start))

    def test_an_unreadable_line_is_reported_whatever_the_count(self):
        found = self.findings(_estimate_task(new_line("{turn extra calls}")))
        self.assertEqual([f["check"] for f in found], [90])
        self.assertIn("is not readable", found[0]["message"])

    def test_a_direct_session_is_skipped(self):
        text = _estimate_task(new_line(30))
        for mode, expected in (("DIRECT", 0), ("DELEGATED", 1)):
            with self.subTest(mode=mode):
                orchestration = f"# ABC-S01-01-Orchestration\n\n**Mode:** {mode}\n"
                self.assertEqual(len(self.findings(text, orchestration=orchestration)), expected)

    def test_a_task_that_runs_in_the_main_session_is_skipped(self):
        steps = "\n## Execution Steps\n\n1. Read the module.\n2. Dispatch one agent over the rows.\n"
        cases = {
            "a valid marker": ("**Runs In:** main session, because step 2 starts agents", 0),
            "a marker whose step names no agent": ("**Runs In:** main session, because step 1 starts agents", 1),
        }
        for name, (marker, expected) in cases.items():
            with self.subTest(name=name):
                text = _estimate_task(new_line(30) + "\n" + marker) + steps
                self.assertEqual(len(self.findings(text)), expected)

    def test_an_unreadable_limit_gives_one_finding_for_the_run(self):
        found = self.findings(_estimate_task(new_line(30)), _estimate_task(new_line(30)), limit=None)
        self.assertEqual([f["check"] for f in found], [90])
        self.assertIn("agents/task-runner.md", found[0]["message"])

    def test_the_check_73_message_reads_the_limit(self):
        text = _brief(output=MANY_DELIVERABLES, verification=SUITE_FENCE)
        for limit, expected in ((40, "does not fit a 40-turn cap"), (None, "does not fit the turn cap of task-runner")):
            with self.subTest(limit=limit):
                self.assertIn(expected, self.findings(text, limit=limit, check=73)[0]["message"])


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


# The cue sentence of a real blind labelling task, and the step that reads it.
BLIND_STEP = "1. Label each sampled row blind, then compare with the batch outputs.\n"


class TestCheck91BlindTaskDeclaration(_RenderedPlan):
    """The task files are rendered by the real builder, so the header and the Required Context table are its own."""

    STEPS = "## Execution Steps"

    def blind(self, *edits, field=None, context_row=None):
        """Findings of Check 91 on task two, with the cue step added, the field line and one more row on request."""
        task_file = TASK_ONE_TWO
        path = self.template / task_file
        text = path.read_text(encoding="utf-8")
        self.assertEqual(text.count(self.STEPS), 1)
        extra = [(task_file, self.STEPS, f"{self.STEPS}\n\n{BLIND_STEP}")]
        if field is not None:
            line = next(ln for ln in text.splitlines() if ln.startswith("**Depends On:**"))
            extra.append((task_file, line + "\n", f"{line}\n**Blind To:** {field}\n"))
        if context_row is not None:
            row = next(ln for ln in text.splitlines() if ln.startswith("|") and "src/orchard/" in ln)
            extra.append((task_file, row + "\n", f"{row}\n{context_row}\n"))
        return self.lint(91, *extra, *edits)

    def test_good_the_rendered_plan_is_silent(self):
        self.assertEqual(self.lint(91), [])

    def test_bad_the_cue_with_no_field(self):
        findings = self.blind()
        self.assertEqual([(f["check"], f["severity"], f["file"]) for f in findings], [(91, "WARNING", TASK_ONE_TWO)])
        self.assertIn("declares no **Blind To:** field", findings[0]["message"])
        self.assertIn("Label each sampled row blind", findings[0]["command"])

    def test_bad_a_quoted_or_wrapped_cue_is_reported_where_it_starts(self):
        cases = {
            "a blockquote": ("> Judge the ten rows blind.\n", "> Judge the ten rows blind."),
            "wrapped over two lines": ("Judge the ten rows before you\nread the report.\n",
                                       "Judge the ten rows before you"),
        }
        for name, (added, first) in cases.items():
            with self.subTest(name=name):
                findings = self.lint(91, (TASK_ONE_TWO, self.STEPS, f"{self.STEPS}\n\n{added}"))
                self.assertEqual([f["command"] for f in findings], [first])

    def test_good_the_field_and_no_recovery_row(self):
        self.assertEqual(self.blind(field="1"), [])

    def test_good_a_field_that_says_not_blind(self):
        for value in ("-", "none"):
            with self.subTest(value=value):
                self.assertEqual(self.blind(field=value), [])

    def test_bad_the_field_and_a_recovery_row(self):
        row = "| 2 | `QZX-S01-01-Recovery.md` | 2.0 | ~1K | READ | the census |"
        findings = self.blind(field="1", context_row=row)
        self.assertEqual([(f["check"], f["file"]) for f in findings], [(91, TASK_ONE_TWO)])
        self.assertIn("names a Recovery file", findings[0]["message"])
        self.assertIn("QZX-S01-01-Recovery.md", findings[0]["command"])

    def test_good_a_recovery_row_on_a_task_that_declares_nothing(self):
        row = "| 2 | `QZX-S01-01-Recovery.md` | 2.0 | ~1K | READ | the census |"
        self.assertEqual(self.lint(91, (TASK_ONE_TWO, *self._append_row(row))), [])

    def _append_row(self, added):
        text = (self.template / TASK_ONE_TWO).read_text(encoding="utf-8")
        row = next(ln for ln in text.splitlines() if ln.startswith("|") and "src/orchard/" in ln)
        return row + "\n", f"{row}\n{added}\n"


class TestRegistrationContract(unittest.TestCase):
    def test_every_check_is_registered_once(self):
        for check in layers_module.CHECKS:
            self.assertEqual(lint_module.CHECK_REGISTRY.count(check), 1, check.__name__)

    def test_check_numbers(self):
        names = [check.__name__.split("_")[1] for check in layers_module.CHECKS]
        self.assertEqual(
            names,
            ["check54", "check57", "check58", "check59", "check60", "check72", "check73", "check74", "check81", "check90",
             "check91"],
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
