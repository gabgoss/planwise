"""Tests for the dispatch-rule lint checks in ``lint_gate_checks_dispatch``.

Each check gets one known-bad fixture that must produce a finding naming it, and
the same fixture repaired, which must produce none for it. The fixtures are built
in temporary directories.
"""

import subprocess
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import lint_gate_checks_dispatch as dispatch_module
import lint_verification_gates as lint_module
import token_saver_writeback as writeback_module
from lint_verification_gates import lint_plan
from temp_tree import stop_config_walk


def _task(objective="Do the work.", steps="1. Read the file.", output="`out/result.md`",
          context_rows=(), extra=""):
    rows = "".join(f"{row}\n" for row in context_rows)
    table = (
        "| Priority | File | KiB | Purpose |\n|---|---|---:|---|\n" + rows if context_rows else ""
    )
    return (
        "# Task: Fixture\n\n"
        f"**Output:** {output}\n\n"
        f"## Objective\n\n{objective}\n\n"
        f"## Required Context\n\n{table}\n"
        f"## Execution Steps\n\n{steps}\n\n"
        f"{extra}"
    )


def _lint(check, text, name="TASK-01-Fixture.md", newline="\n"):
    with tempfile.TemporaryDirectory() as tmp:
        stop_config_walk(tmp)
        (Path(tmp) / name).write_text(text, encoding="utf-8", newline=newline)
        return [f for f in lint_plan(Path(tmp), execute=False) if f["check"] == check]


class TestCheck42PremisePhrase(unittest.TestCase):
    def test_bad_premise_in_objective(self):
        findings = _lint(42, _task(objective="You will probably find the cause is the cache."))
        self.assertEqual([(f["check"], f["severity"]) for f in findings], [(42, "WARNING")])

    def test_bad_premise_in_step(self):
        findings = _lint(42, _task(steps="1. Be willing to conclude the count is wrong."))
        self.assertEqual(len(findings), 1)

    def test_good_repaired_as_context(self):
        self.assertEqual(_lint(42, _task(objective="The cache holds 12 files, measured today.")), [])

    def test_good_phrase_in_code_span(self):
        self.assertEqual(_lint(42, _task(steps="1. Flag any sentence with `probably find`.")), [])

    def test_good_phrase_outside_brief_sections(self):
        self.assertEqual(_lint(42, _task(extra="## Notes for Agent\n\nYou will probably find it.\n")), [])

    def test_bad_premise_in_orchestration_spawn_prompt(self):
        text = "# Orchestration\n\n```\nBe willing to conclude the cache is stale.\n```\n"
        findings = _lint(42, text, name="XX-S01-01-Orchestration.md")
        self.assertEqual(len(findings), 1)


class TestCheck43WriteOutsideOutput(unittest.TestCase):
    BAD = "1. Stamp the duplicate in `register/Part-1b.md` as absorbed."

    def test_bad_stamp_to_path_not_in_output(self):
        findings = _lint(43, _task(steps=self.BAD))
        self.assertEqual([(f["check"], f["severity"]) for f in findings], [(43, "WARNING")])

    def test_good_path_added_to_output(self):
        self.assertEqual(_lint(43, _task(steps=self.BAD, output="`out/result.md`, `register/Part-1b.md`")), [])

    def test_bad_name_is_only_a_substring_of_a_declared_path(self):
        steps = "1. Amend `Core.md` with the result."
        findings = _lint(43, _task(steps=steps, output="`Outputs/RFH-S04-01-02-EiLintCore.md`"))
        self.assertEqual(len(findings), 1)

    def test_good_declared_path_among_several(self):
        steps = "1. Amend `Core.md` with the result."
        self.assertEqual(_lint(43, _task(steps=steps, output="`a/Other.md`, `b/Core.md`")), [])

    def test_good_declared_path_followed_by_punctuation(self):
        steps = "1. Amend `b/Core.md`."
        self.assertEqual(_lint(43, _task(steps=steps, output="`b/Core.md`; `a/Other.md`")), [])

    def test_good_step_without_write_verb(self):
        self.assertEqual(_lint(43, _task(steps="1. Read `register/Part-1b.md`.")), [])

    def test_good_negated_step(self):
        self.assertEqual(_lint(43, _task(steps="1. Do not amend `register/Part-1b.md`.")), [])

    def test_good_no_output_field(self):
        text = _task(steps=self.BAD).replace("**Output:** `out/result.md`\n\n", "")
        self.assertEqual(_lint(43, text), [])


class TestCheck44FigureWithoutDateAndSource(unittest.TestCase):
    BARE = "| 1 | `a/b.py` — 620 lines | 27.3 | the sibling shape |"
    STAMPED = "| 1 | `a/b.py` — 620 lines, measured 2026-11-07 by `measure_files.py` | 27.3 | the sibling shape |"

    def test_bad_figure_with_no_date_or_source(self):
        findings = _lint(44, _task(context_rows=[self.BARE]))
        self.assertEqual([(f["check"], f["severity"]) for f in findings], [(44, "WARNING")])

    def test_bad_figure_with_date_and_no_source(self):
        row = "| 1 | `a/b.py` — 620 lines, measured 2026-11-07 | 27.3 | the sibling shape |"
        self.assertEqual(len(_lint(44, _task(context_rows=[row]))), 1)

    def test_good_figure_with_date_and_source(self):
        self.assertEqual(_lint(44, _task(context_rows=[self.STAMPED])), [])

    def test_good_row_without_a_figure(self):
        row = "| 1 | `a/b.py` | whole | the sibling shape |"
        self.assertEqual(_lint(44, _task(context_rows=[row])), [])

    def test_bad_number_under_a_size_header(self):
        row = "| 1 | `a/b.py` | 27.3 | the sibling shape |"
        self.assertEqual(len(_lint(44, _task(context_rows=[row]))), 1)

    PROJECTED = "| 1 | `Outputs/RFH-01-Core.md` — projected ceiling | 15.0 | the reader shape |"

    def test_good_projected_ceiling_row_does_not_fire(self):
        self.assertEqual(_lint(44, _task(context_rows=[self.PROJECTED])), [])

    def test_bad_same_row_without_projected_still_fires(self):
        row = self.PROJECTED.replace(" — projected ceiling", "")
        self.assertEqual(len(_lint(44, _task(context_rows=[row]))), 1)

    def test_bad_projected_inside_a_path_does_not_exempt_the_row(self):
        row = "| 1 | `Outputs/projected-sizes.md` — 620 lines | 27.3 | the sibling shape |"
        self.assertEqual(len(_lint(44, _task(context_rows=[row]))), 1)

    def test_bad_measured_row_beside_a_projected_row_still_fires(self):
        findings = _lint(44, _task(context_rows=[self.PROJECTED, self.BARE]))
        self.assertEqual(len(findings), 1)

    # The footer, the Dry-run record and the estimate flag. These run in a project tree, so a
    # File cell resolves or does not. `src/a.py` exists there and `src/gone.py` does not.
    ROW = "| 1 | `src/a.py` | 1.0 | ~1.0K | READ | the shape |"
    GONE = "| 1 | `src/gone.py` | 1.0 | ~1.0K | READ | the shape |"
    HAND_FOOTER = "**Measured:** 2026-01-02 by `measure_files.py` · Sonnet · 2.6 B/tok"
    FOOTER = "**Measured:** 2026-01-02 by token_saver.py --scan --write-estimates · Sonnet · 2.6 B/tok"
    COMMAND = "| 1 | Grep F1 over src/ — 3 lines / 90 bytes returned | 0.1 | ~0.1K | READ | the hits |"
    DRY_RUN = "<!-- Dry-run 2026-01-02: F1 over src/ → 3 matched lines / 90 bytes -->"

    def _tree(self, tmp, rows, after=(), status=None, write_back=False, config="planwise"):
        """The Check 44 messages for one task file in a small project tree."""
        root = Path(tmp)
        (root / ".git").mkdir()
        (root / config).mkdir()
        (root / config / "config.yaml").write_text("project:\n  name: t\n", encoding="utf-8")
        (root / "src").mkdir()
        (root / "src" / "a.py").write_text("x = 1\n", encoding="utf-8")
        plan = root / config / "Plans" / "P"
        session = plan / "Sprint-01-A" / "Session-01-B"
        session.mkdir(parents=True)
        table = "| Priority | File | KiB | ~Tokens | Role | Purpose |\n|---|---|---:|---:|---|---|\n"
        body = "".join(f"{row}\n" for row in rows) + "".join(f"\n{line}\n" for line in after)
        task = session / "P-S01-01-01-Sonnet-Fixture.md"
        task.write_text(
            "# Task: Fixture\n\n**Agent:** Sonnet\n**Estimated Tokens:** ~1K\n\n"
            f"## Required Context\n\n{table}{body}\n## Execution Steps\n\n1. Read it.\n",
            encoding="utf-8",
        )
        if status is not None:
            (plan / "P-Master-Plan.md").write_text(
                "# Master Plan\n\n## Session Completion Tracking\n\n"
                "| Sprint | Session | Status | Summary File | Completed |\n"
                "|--------|---------|--------|--------------|-----------|\n"
                f"| Sprint-01 | Session-01-B | {status} | - | - |\n",
                encoding="utf-8",
            )
        if write_back:
            writeback_module.write_estimates([task], plan, root, today=date(2026, 1, 2))
            self.assertIn("**Measured:** 2026-01-02 by ", task.read_text(encoding="utf-8"))
        return [f["message"] for f in lint_plan(plan, execute=False) if f["check"] == 44]

    def _findings(self, rows, **kwargs):
        with tempfile.TemporaryDirectory() as tmp:
            return self._tree(tmp, rows, **kwargs)

    def test_good_footer_the_write_back_wrote_dates_the_row(self):
        self.assertEqual(self._findings([self.ROW], write_back=True), [])

    def test_good_hand_footer_and_script_footer_date_the_row(self):
        for footer in (self.HAND_FOOTER, self.FOOTER):
            with self.subTest(footer=footer):
                self.assertEqual(self._findings([self.ROW], after=[footer]), [])

    def test_bad_row_with_no_footer_or_an_undated_footer(self):
        undated = "**Measured:** by token_saver.py --scan --write-estimates"
        for after in ((), (undated,)):
            with self.subTest(after=after):
                self.assertEqual(len(self._findings([self.ROW], after=after)), 1)

    def test_bad_footer_does_not_date_a_row_the_write_back_leaves(self):
        qualified = "| 1 | `src/a.py` (the first block) | 1.0 | ~1.0K | READ | the shape |"
        for row in (qualified, self.COMMAND):
            with self.subTest(row=row):
                self.assertEqual(len(self._findings([row], after=[self.FOOTER])), 1)

    def test_bad_unmarked_missing_file_in_a_session_not_started(self):
        stamped = "| 1 | `src/gone.py` — 9 lines, measured 2026-01-02 by `wc -l` | 1.0 | ~1.0K | READ | x |"
        for status in (None, "⏳ NOT STARTED"):
            for row, after in ((self.GONE, (self.FOOTER,)), (self.GONE, ()), (stamped, ())):
                with self.subTest(status=status, row=row, after=after):
                    found = self._findings([row], after=after, status=status)
                    self.assertEqual(len(found), 1, found)
                    self.assertIn("(plan-time estimate)", found[0])
                    self.assertIn("does not exist", found[0])

    def test_good_a_cell_that_names_no_one_file_draws_no_missing_report(self):
        for cell in ("`https://example.com/docs/page.md`", "`state/observe-<ts>.json`",
                     "`…/Outputs/Map.md`", "`src/*.py`", "`{the report}`"):
            row = f"| 1 | {cell} | whole | ~1.0K | READ | the shape |"
            with self.subTest(cell=cell):
                self.assertEqual(self._findings([row]), [])

    def test_good_text_after_the_path_of_a_file_that_exists(self):
        row = "| 1 | `src/a.py` (the first block) | whole | ~1.0K | READ | the shape |"
        self.assertEqual(self._findings([row]), [])

    def test_bad_missing_file_under_a_footer_in_a_begun_session(self):
        found = self._findings([self.GONE], after=[self.FOOTER], status="🔄 IN PROGRESS")
        self.assertEqual(len(found), 1, found)
        self.assertNotIn("does not exist", found[0])

    def test_bad_estimate_flag_over_a_file_that_exists(self):
        flagged = self.ROW.replace("| READ |", "| READ (plan-time estimate) |")
        legacy = "| 1 | `src/a.py` — projected ceiling | 15.0 | ~5.0K | READ | the shape |"
        for row in (flagged, legacy):
            with self.subTest(row=row):
                found = self._findings([row], after=[self.FOOTER])
                self.assertEqual(len(found), 1, found)
                self.assertIn("Drop the flag", found[0])
                self.assertEqual(self._findings([row], status="✅ COMPLETE"), [])

    def test_good_estimate_flag_over_a_missing_file(self):
        flagged = self.GONE.replace("| READ |", "| READ (plan-time estimate) |")
        self.assertEqual(self._findings([flagged]), [])

    def test_bad_est_is_no_estimate_marker(self):
        row = self.ROW.replace("the shape", "est. 40 lines")
        self.assertEqual(len(self._findings([row])), 1)

    def test_bad_command_row_without_its_dry_run_record(self):
        other = self.DRY_RUN.replace("F1 over src/", "F2 over src/")
        for after in ((), (other,), (self.FOOTER,)):
            with self.subTest(after=after):
                self.assertEqual(len(self._findings([self.COMMAND], after=after)), 1)

    def test_good_command_row_with_its_dry_run_record(self):
        script = "| 1 | `python -B tooling/x.py` — 4 lines returned | 0.1 | ~0.1K | READ | the report |"
        for row, record in ((self.COMMAND, self.DRY_RUN),
                            (script, "Dry-run 2026-01-02: `python -B tooling/x.py` → 4 lines")):
            with self.subTest(row=row):
                self.assertEqual(self._findings([row], after=[record]), [])

    def test_good_root_comes_from_the_config_in_a_folder_of_any_name(self):
        self.assertEqual(self._findings([self.ROW], after=[self.FOOTER], config="pm"), [])
        found = self._findings([self.GONE], after=[self.FOOTER], config="pm")
        self.assertEqual(len(found), 1, found)
        self.assertIn("does not exist", found[0])

    def test_good_no_missing_claim_when_no_folder_names_a_root(self):
        row = "| 1 | `src/gone.py` | whole | ~1.0K | READ | the shape |"
        self.assertEqual(_lint(44, _task(context_rows=[row])), [])


class TestCheck45RemeasureWithoutClauses(unittest.TestCase):
    def test_bad_bare_remeasure(self):
        extra = "<!-- Register rows (projected) -- re-measure at dispatch. -->\n"
        findings = _lint(45, _task(extra=extra))
        self.assertEqual([(f["check"], f["severity"]) for f in findings], [(45, "WARNING")])

    def test_bad_threshold_without_action(self):
        extra = "Re-measure the pull count at dispatch if it is more than 10% off.\n"
        self.assertEqual(len(_lint(45, _task(extra=extra))), 1)

    def test_good_threshold_and_action(self):
        extra = "Re-measure the pull count at dispatch. If it is more than 10% off, re-roll the budget.\n"
        self.assertEqual(_lint(45, _task(extra=extra)), [])

    def test_good_code_span_mention(self):
        self.assertEqual(_lint(45, _task(extra="The phrase `re-measure at dispatch` is checked.\n")), [])

    def test_good_wrong_labelled_line(self):
        extra = "WRONG: re-measure at dispatch.\n"
        self.assertEqual(_lint(45, _task(extra=extra)), [])


REPORT_OUTPUT = "`Outputs/Report.md`"
EXPECTED_BAD = "## Expected Output\n\nThe report holds 5 sections.\n"
EXPECTED_GOOD = (
    "## Expected Output\n\nThe report holds 5 sections.\n\n"
    "**Required headings:**\n\n- `## Checks`\n- `## Controls Run`\n"
)


class TestCheck46ExpectedOutputWithoutLabels(unittest.TestCase):
    def test_bad_count_claim_without_label_list(self):
        findings = _lint(46, _task(output=REPORT_OUTPUT, extra=EXPECTED_BAD))
        self.assertEqual([(f["check"], f["severity"]) for f in findings], [(46, "WARNING")])
        self.assertIn("Expected Output", findings[0]["message"])

    def test_good_repaired_with_label_list(self):
        self.assertEqual(_lint(46, _task(output=REPORT_OUTPUT, extra=EXPECTED_GOOD)), [])

    def test_bad_crlf_variant(self):
        findings = _lint(46, _task(output=REPORT_OUTPUT, extra=EXPECTED_BAD), newline="\r\n")
        self.assertEqual(len(findings), 1)

    def test_good_crlf_repaired_variant(self):
        self.assertEqual(_lint(46, _task(output=REPORT_OUTPUT, extra=EXPECTED_GOOD), newline="\r\n"), [])

    def test_good_code_output_without_label_list_does_not_fire(self):
        output = "`scripts/tool.py`, `tests/test_tool.py`"
        self.assertEqual(_lint(46, _task(output=output, extra=EXPECTED_BAD)), [])

    def test_bad_downstream_consumer_without_label_list(self):
        extra = "## Expected Output\n\nThe table is consumed structurally by a downstream task.\n"
        self.assertEqual(len(_lint(46, _task(output=REPORT_OUTPUT, extra=extra))), 1)

    def test_good_no_count_or_consumer(self):
        extra = "## Expected Output\n\nA short report of what changed.\n"
        self.assertEqual(_lint(46, _task(output=REPORT_OUTPUT, extra=extra)), [])

    def test_bad_field_present_with_no_label(self):
        extra = EXPECTED_BAD + "\n**Required headings:**\n\nNone yet.\n"
        self.assertEqual(len(_lint(46, _task(output=REPORT_OUTPUT, extra=extra))), 1)

    def test_good_labels_on_the_field_line(self):
        extra = EXPECTED_BAD + "\n**Required headings:** `## Checks`, `## Controls Run`\n"
        self.assertEqual(_lint(46, _task(output=REPORT_OUTPUT, extra=extra)), [])

    def test_good_template_comment_is_not_a_consumer_claim(self):
        extra = (
            "## Expected Output\n\nA short report.\n\n"
            "<!-- Required when this task's output is consumed structurally by a named downstream task -->\n"
        )
        self.assertEqual(_lint(46, _task(output=REPORT_OUTPUT, extra=extra)), [])

    def test_good_multiline_comment_is_not_a_claim(self):
        extra = "## Expected Output\n\nA short report.\n\n<!-- The report holds 5 sections,\nconsumed by a downstream task. -->\n"
        self.assertEqual(_lint(46, _task(output=REPORT_OUTPUT, extra=extra)), [])

    def test_bad_claim_after_a_comment_still_fires(self):
        extra = "## Expected Output\n\n<!-- note -->\nThe report holds 5 sections.\n"
        self.assertEqual(len(_lint(46, _task(output=REPORT_OUTPUT, extra=extra))), 1)

    def test_bad_placeholder_labels_are_not_literal(self):
        extra = EXPECTED_BAD + "\n**Required headings:**\n\n- `{## Heading 1}`\n- `{## Heading 2}`\n"
        self.assertEqual(len(_lint(46, _task(output=REPORT_OUTPUT, extra=extra))), 1)

    def test_good_comment_between_field_and_bullets(self):
        extra = EXPECTED_BAD + "\n**Required headings:** <!-- one per line -->\n<!-- keep the order -->\n- `## Checks`\n"
        self.assertEqual(_lint(46, _task(output=REPORT_OUTPUT, extra=extra)), [])

    def test_good_lead_in_line_between_field_and_bullets(self):
        extra = EXPECTED_BAD + "\n**Required headings:**\n\nThe report carries these:\n\n- `## Checks`\n"
        self.assertEqual(_lint(46, _task(output=REPORT_OUTPUT, extra=extra)), [])

    def test_good_a_single_file_is_not_a_count_claim(self):
        extra = "## Expected Output\n\nWrite one report file.\n"
        self.assertEqual(_lint(46, _task(output=REPORT_OUTPUT, extra=extra)), [])

    def test_bad_two_files_is_a_count_claim(self):
        extra = "## Expected Output\n\nWrite two report files.\n"
        self.assertEqual(len(_lint(46, _task(output=REPORT_OUTPUT, extra=extra))), 1)


FLAG_HEAD = "| Flag # | Source Task | Consuming Task | Observation | Recommended Action | Routed |\n|---|---|---|---|---|---|\n"
STAMP = "✅ ROUTED 2026-11-08 into RFH-01-Task.md"


def _orchestration(routed, head=FLAG_HEAD):
    return (
        "# Orchestration\n\n## Pre-Known Cross-Task Coordination Flags\n\n"
        f"{head}| 1 | T1 | T2 | saw X | do Y | {routed} |\n\n## Next Section\n"
    )


class TestCheck47FlagRowWithoutStamp(unittest.TestCase):
    NAME = "XX-S01-01-Orchestration.md"

    def test_bad_pending_cell(self):
        findings = _lint(47, _orchestration("pending"), name=self.NAME)
        self.assertEqual([(f["check"], f["severity"]) for f in findings], [(47, "WARNING")])

    def test_bad_empty_cell(self):
        self.assertEqual(len(_lint(47, _orchestration(""), name=self.NAME)), 1)

    def test_bad_other_text(self):
        self.assertEqual(len(_lint(47, _orchestration("routed yesterday"), name=self.NAME)), 1)

    def test_good_repaired_with_stamp(self):
        self.assertEqual(_lint(47, _orchestration(STAMP), name=self.NAME), [])

    def test_good_stamp_with_trailing_text(self):
        cell = STAMP + " § Pre-Known Cross-Task Coordination Flags"
        self.assertEqual(_lint(47, _orchestration(cell), name=self.NAME), [])

    def test_bad_crlf_variant(self):
        self.assertEqual(len(_lint(47, _orchestration("pending"), name=self.NAME, newline="\r\n")), 1)

    def test_good_crlf_repaired_variant(self):
        self.assertEqual(_lint(47, _orchestration(STAMP), name=self.NAME, newline="\r\n"), [])

    def test_good_table_without_routed_column_is_absent_not_a_finding(self):
        head = "| Flag # | Source | Observation |\n|---|---|---|\n"
        text = (
            "# Orchestration\n\n## Pre-Known Cross-Task Coordination Flags\n\n"
            f"{head}| 1 | T1 | saw X |\n"
        )
        self.assertEqual(_lint(47, text, name=self.NAME), [])
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / self.NAME).write_text(text, encoding="utf-8", newline="\n")
            counts = dispatch_module.subject_counts(_context(Path(tmp)))
        self.assertEqual(counts["flag_tables"], 1)
        self.assertEqual(counts["flag_tables_without_routed_column"], 1)
        self.assertEqual(counts["flag_rows"], 0)

    def test_good_stamp_in_a_code_span(self):
        self.assertEqual(_lint(47, _orchestration(f"`{STAMP}`"), name=self.NAME), [])

    def test_good_stamp_with_variation_selector(self):
        cell = STAMP.replace("✅", "✅️")
        self.assertEqual(_lint(47, _orchestration(cell), name=self.NAME), [])

    def test_adjacent_tables_do_not_merge(self):
        text = (
            "# Orchestration\n\n## Pre-Known Cross-Task Coordination Flags\n\n"
            "### From A\n"
            "| Flag # | Routed |\n|---|---|\n"
            f"| 1 | {STAMP} |\n"
            "### From B\n"
            "| Flag # | Source | Routed |\n|---|---|---|\n"
            f"| 2 | T1 | {STAMP} |\n"
        )
        self.assertEqual(_lint(47, text, name=self.NAME), [])
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / self.NAME).write_text(text, encoding="utf-8", newline="\n")
            counts = dispatch_module.subject_counts(_context(Path(tmp)))
        self.assertEqual((counts["flag_tables"], counts["flag_rows"]), (2, 2))

    def test_good_none_row_is_skipped(self):
        text = _orchestration(STAMP).replace("| 1 | T1 |", "| none | T1 |").replace(STAMP, "")
        self.assertEqual(_lint(47, text, name=self.NAME), [])

    def test_good_table_outside_the_flag_section(self):
        text = _orchestration("pending").replace(
            "## Pre-Known Cross-Task Coordination Flags", "## Other Table"
        )
        self.assertEqual(_lint(47, text, name=self.NAME), [])


def _lint_tree(check, files):
    """Write ``files`` (relative path -> text) under a temporary plan root and lint it."""
    with tempfile.TemporaryDirectory() as tmp:
        stop_config_walk(tmp)
        for rel, text in files.items():
            target = Path(tmp) / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8", newline="\n")
        return [f for f in lint_plan(Path(tmp), execute=False) if f["check"] == check]


# Known-bad and settings-read lines, copied verbatim from the plans that carried them.
MERGE_PIN_MERGE_STYLE = (
    "5. Merge it with a merge commit, so local `main` fast-forwards: "
    "`gh pr merge gwp/worktree-hooks --merge --delete-branch`, then `git pull --ff-only origin main`. "
    "A squash merge would leave local `main` diverged, so do not squash here."
)
MERGE_PIN_SQUASH_STYLE = (
    "- [ ] **Merge the PR** — run `gh pr checks <PR number> --repo gabgoss/planwise --watch`. "
    "When all four checks pass, mark the PR ready and squash-merge it with "
    "`gh pr merge <PR number> --repo gabgoss/planwise --squash --delete-branch`. "
    "On a red check, leave the PR open, record the failing check in Recovery, and stop"
)
SETTINGS_READ_ROW = (
    "| start | the Mid-Session Merge runs `gh pr merge --merge` | Orchestration § Mid-Session Merge "
    "Before Task 04, step 5 | the outer repo allows squash only (`allow_merge_commit` false) | "
    "`gh api repos/<owner>/planwise-development --jq "
    "'{merge:.allow_merge_commit,squash:.allow_squash_merge}'` | "
    "structural finding at CONFIRM: the pinned merge cannot run |"
)
MERGE_PIN_IN_RECORD = (
    "| The Mid-Session Merge pinned `gh pr merge --merge`; the outer repo allows squash only | B | "
    "Option A at CONFIRM: squash merge, tree-equality check, `git reset --soft origin/main` |"
)


class TestCheck76MergePinWithoutSettingsRead(unittest.TestCase):
    ORCH = "# Orchestration\n\n## Mid-Session Merge\n\n{line}\n"

    def _orch(self, *lines):
        return self.ORCH.format(line="\n".join(lines))

    def test_bad_merge_style_pin_in_orchestration(self):
        findings = _lint(76, self._orch(MERGE_PIN_MERGE_STYLE), name="XX-S01-01-Orchestration.md")
        self.assertEqual([(f["check"], f["severity"]) for f in findings], [(76, "WARNING")])
        self.assertEqual(findings[0]["line"], 5)

    def test_bad_squash_pin_in_orchestration(self):
        findings = _lint(76, self._orch(MERGE_PIN_SQUASH_STYLE), name="XX-S01-02-Orchestration.md")
        self.assertEqual(len(findings), 1)

    def test_bad_pin_in_a_task_file_with_no_settings_read(self):
        findings = _lint(76, _task(steps=f"1. {MERGE_PIN_SQUASH_STYLE}"))
        self.assertEqual(len(findings), 1)

    def test_good_same_file_with_the_settings_read(self):
        text = self._orch(MERGE_PIN_MERGE_STYLE, SETTINGS_READ_ROW)
        self.assertEqual(_lint(76, text, name="XX-S01-01-Orchestration.md"), [])

    def test_good_pin_under_outputs_is_a_record(self):
        files = {"Outputs/XX-S01-01-Orchestration.md": self._orch(MERGE_PIN_IN_RECORD)}
        self.assertEqual(_lint_tree(76, files), [])

    def test_good_summary_record_under_outputs(self):
        files = {"Outputs/XX-S01-01-Summary.md": f"# Summary\n\n{MERGE_PIN_IN_RECORD}\n"}
        self.assertEqual(_lint_tree(76, files), [])

    def test_good_recovery_file_is_not_read(self):
        files = {"XX-S01-01-Recovery.md": f"# Recovery\n\n{SETTINGS_READ_ROW}\n"}
        self.assertEqual(_lint_tree(76, files), [])

    def test_good_recovery_file_beside_a_bad_orchestration_stays_bad(self):
        files = {
            "XX-S01-01-Orchestration.md": self._orch(MERGE_PIN_MERGE_STYLE),
            "XX-S01-01-Recovery.md": f"# Recovery\n\n{SETTINGS_READ_ROW}\n",
        }
        self.assertEqual(len(_lint_tree(76, files)), 1)

    def test_good_wrong_labelled_line(self):
        text = self._orch(f"WRONG — {MERGE_PIN_MERGE_STYLE}")
        self.assertEqual(_lint(76, text, name="XX-S01-01-Orchestration.md"), [])

    def test_good_merge_without_a_style_flag(self):
        text = self._orch("Run `gh pr merge 12 --repo o/r --delete-branch` after the checks pass.")
        self.assertEqual(_lint(76, text, name="XX-S01-01-Orchestration.md"), [])

    def test_bad_pin_inside_a_fence_is_read(self):
        text = self._orch("```", MERGE_PIN_SQUASH_STYLE, "```")
        self.assertEqual(len(_lint(76, text, name="XX-S01-01-Orchestration.md")), 1)


# The real annotate-a-regenerated-file step, and the two real lines that write `into` a file and do not annotate it.
ANNOTATE_STEP = (
    "8. **The after-dump.** Run `DUMP` into `OUT/ROUTES-after.txt`, then `diff` the two files. "
    "Annotate every changed row in the status block or in a short table under "
    "`OUT/ROUTES-after.txt`'s `ITEMS` line, as `{id}: refined (change 1)` or "
    "`{id}: open questions (change 2)`. A row with neither cause is a FAIL: HALT and report it. "
    "The four refined items 649, 216, 217 and 184 are expected at `route=B`."
)
BEFORE_DUMP_STEP = (
    "3. **Before.** Run `DUMP` into `OUT/ROUTES-before-fold.txt`. "
    "Take a binary CRLF/LF tally of every `FOLD_SET` file into the record."
)
AFTER_DUMP_STEP = (
    "6. **After.** Run `DUMP` into `OUT/ROUTES-after-fold.txt`. Compare the two dumps with `DIFF` "
    "(`python -B DIFF OUT/ROUTES-before-fold.txt OUT/ROUTES-after-fold.txt`). "
    "It must print `DIFF: PASS`, with `rest_changed 0` and `oq_other 0`."
)


class TestCheck77AnnotateRegeneratedOutput(unittest.TestCase):
    def test_bad_annotate_step_in_a_task_file(self):
        findings = _lint(77, _task(steps=ANNOTATE_STEP))
        self.assertEqual([(f["check"], f["severity"]) for f in findings], [(77, "WARNING")])

    def test_bad_redirect_form(self):
        step = "1. Run `DUMP` > `OUT/ROUTES-after.txt`, then annotate every changed row."
        self.assertEqual(len(_lint(77, _task(steps=step))), 1)

    def test_good_writes_into_a_file_with_no_annotate_verb(self):
        steps = f"{BEFORE_DUMP_STEP}\n{AFTER_DUMP_STEP}"
        self.assertEqual(_lint(77, _task(steps=steps)), [])

    def test_good_step_inside_a_fence(self):
        self.assertEqual(_lint(77, _task(steps=f"```\n{ANNOTATE_STEP}\n```")), [])

    def test_good_wrong_labelled_line(self):
        self.assertEqual(_lint(77, _task(steps=f"WRONG — {ANNOTATE_STEP}")), [])

    def test_good_notes_go_to_their_own_file(self):
        step = (
            "1. Run `DUMP` into `OUT/ROUTES-after.txt`, then write the notes for every "
            "changed row in `OUT/ROUTES-after-notes.md`."
        )
        self.assertEqual(_lint(77, _task(steps=step)), [])

    def test_good_orchestration_file_is_not_read(self):
        text = f"# Orchestration\n\n{ANNOTATE_STEP}\n"
        self.assertEqual(_lint(77, text, name="XX-S01-01-Orchestration.md"), [])

    def test_good_the_documented_correct_sentence(self):
        step = (
            "Run `DUMP` into `OUT/ROUTES-after.txt`, then annotate every changed row in a "
            "short table in `OUT/ROUTES-after-notes.md`."
        )
        self.assertEqual(_lint(77, _task(steps=step)), [])

    def test_bad_the_annotate_clause_names_the_written_file(self):
        step = "Run `DUMP` into `OUT/ROUTES-after.txt`, then annotate `OUT/ROUTES-after.txt` in place."
        self.assertEqual(len(_lint(77, _task(steps=step))), 1)

    def test_good_into_names_a_branch_and_not_a_file(self):
        step = "Fold `a` into `main`, then annotate the changelog."
        self.assertEqual(_lint(77, _task(steps=step)), [])

    def test_good_arrow_is_not_a_redirect(self):
        step = "Route -> notes.md, then annotate the table."
        self.assertEqual(_lint(77, _task(steps=step)), [])

    def test_good_task_file_under_outputs_is_a_record(self):
        files = {"Outputs/TASK-01-Fixture.md": _task(steps=ANNOTATE_STEP)}
        self.assertEqual(_lint_tree(77, files), [])

    def test_bad_the_same_task_outside_outputs_fires(self):
        files = {"TASK-01-Fixture.md": _task(steps=ANNOTATE_STEP)}
        self.assertEqual(len(_lint_tree(77, files)), 1)


class TestSubjectCounts(unittest.TestCase):
    def test_counts_distinguish_empty_from_clean(self):
        with tempfile.TemporaryDirectory() as tmp:
            empty = dispatch_module.subject_counts(_context(Path(tmp)))
            self.assertEqual(empty["task_files"], 0)
            self.assertEqual(empty["brief_lines"], 0)
            (Path(tmp) / "TASK-01-Fixture.md").write_text(_task(), encoding="utf-8", newline="\n")
            context = _context(Path(tmp))
            counts = dispatch_module.subject_counts(context)
        self.assertEqual(counts["task_files"], 1)
        self.assertGreater(counts["brief_lines"], 0)


def _context(root):
    class _Context:
        plan_root = root

        def markdown_files(self):
            return sorted(p for p in root.rglob("*.md") if p.is_file())

    return _Context()


class TestRegistrationContract(unittest.TestCase):
    def test_every_check_is_registered_once(self):
        for check in dispatch_module.CHECKS:
            self.assertEqual(lint_module.CHECK_REGISTRY.count(check), 1, check.__name__)

    def test_check_numbers(self):
        names = [check.__name__.split("_")[1] for check in dispatch_module.CHECKS]
        self.assertEqual(
            names, ["check42", "check43", "check44", "check45", "check46", "check47", "check76", "check77"]
        )

    def test_severity_constant_matches_the_linter(self):
        self.assertEqual(dispatch_module.SEVERITY_WARNING, lint_module.SEVERITY_WARNING)

    def test_finding_keys_match_make_finding(self):
        fields = {"check": 1, "severity": "WARNING", "file": "f", "line": 1, "command": "c", "message": "m"}
        self.assertEqual(dispatch_module._finding(**fields), lint_module.make_finding(**fields))

    def test_module_imports_nothing_from_the_linter(self):
        source = (SCRIPTS / "lint_gate_checks_dispatch.py").read_text(encoding="utf-8")
        self.assertNotIn("lint_verification_gates", source.split('"""', 2)[2])

    def test_cli_run_as_script_reports_a_new_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "TASK-01-Fixture.md").write_text(
                _task(objective="You will probably find the cause."), encoding="utf-8", newline="\n"
            )
            completed = subprocess.run(
                [sys.executable, "-B", str(SCRIPTS / "lint_verification_gates.py"), tmp, "--no-execute"],
                capture_output=True, text=True, encoding="utf-8", check=False,
            )
        self.assertIn("Check 42:", completed.stdout, completed.stderr)
        self.assertIn("[WARNING] Check 42:", completed.stdout)

    def test_cli_reports_checks_46_and_47(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "TASK-01-Fixture.md").write_text(
                _task(output=REPORT_OUTPUT, extra=EXPECTED_BAD), encoding="utf-8", newline="\n"
            )
            (Path(tmp) / "XX-S01-01-Orchestration.md").write_text(
                _orchestration("pending"), encoding="utf-8", newline="\n"
            )
            completed = subprocess.run(
                [sys.executable, "-B", str(SCRIPTS / "lint_verification_gates.py"), tmp, "--no-execute"],
                capture_output=True, text=True, encoding="utf-8", check=False,
            )
        self.assertIn("[WARNING] Check 46:", completed.stdout, completed.stderr)
        self.assertIn("[WARNING] Check 47:", completed.stdout, completed.stderr)

    def test_cli_reports_checks_76_and_77(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "TASK-01-Fixture.md").write_text(
                _task(steps=ANNOTATE_STEP), encoding="utf-8", newline="\n"
            )
            (Path(tmp) / "XX-S01-01-Orchestration.md").write_text(
                f"# Orchestration\n\n{MERGE_PIN_SQUASH_STYLE}\n", encoding="utf-8", newline="\n"
            )
            completed = subprocess.run(
                [sys.executable, "-B", str(SCRIPTS / "lint_verification_gates.py"), tmp, "--no-execute"],
                capture_output=True, text=True, encoding="utf-8", check=False,
            )
        self.assertIn("[WARNING] Check 76:", completed.stdout, completed.stderr)
        self.assertIn("[WARNING] Check 77:", completed.stdout, completed.stderr)


if __name__ == "__main__":
    unittest.main()
