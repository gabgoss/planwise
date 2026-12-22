#!/usr/bin/env python3
"""Check 2 reads three kinds of gate: After-block gates, exit-criterion gates and
Success Criteria rows. Each kind needs a ``pre-edit:`` annotation beside its
expectation, and a deferral such as ``TBD`` does not count as one.

The first nine cases, (a) to (i), pin the scope: four fire one WARNING each and
five stay silent. The cases after them pin the boundaries that a review of the
first version found: a ``# pre-edit:`` line between rows, a sibling heading, a
comment with no expectation, a fence of another shape, a template slot, a prose
span, a report heading and a native call under Exit Criteria.

The last group, ``TestCheck2AbsenceControl``, pins the control run. An absence
gate whose pre-edit reading is already empty needs a ``control:`` value beside
``pre-edit:``, and a control of 0 does not count. The first eight cases, ``ab``
to ``ai``, copy the layout of real After-block rows. The cases after them cover
the other two kinds of gate and the boundaries. A presence gate whose pre-edit
reading is empty needs a control too, because 0 is also what a pattern that
can never match reads. Its control is a run on a scratch copy of the target
with the intended line added. ``invariant:`` exempts a presence gate, and an
expectation that 0 satisfies, such as ``expect <=2``, is no presence gate.

Every plan is built in a temp dir that holds ``target.txt`` with the text
``foo``. The linter runs with ``execute=False``, so Check 2 reads text only.

Run with:  python -m pytest -q -c cloned-repos/planwise/pytest.ini cloned-repos/planwise/tests/test_lint_check2_scope.py
"""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

from lint_verification_gates import extract_commands, lint_plan

GREP_CALL = "`Grep  pattern='foo'  path='target.txt'  output_mode='count'`"
GLOB_CALL = "`Glob  pattern='**/*.txt'  path='.'`"


def _exit_criterion_plan(*fence_lines):
    """A task file with one fenced gate block under ``## Exit Criteria``."""
    return (
        "# Task: Fixture\n\n"
        "## Exit Criteria\n\n"
        "```bash\n" + "".join(f"{line}\n" for line in fence_lines) + "```\n"
    )


def _rows_plan(heading, *rows):
    """A task file with bullet rows under one heading line."""
    heading_line = heading if heading.startswith("#") else f"## {heading}"
    return "# Task: Fixture\n\n" + f"{heading_line}\n\n" + "".join(f"- {row}\n" for row in rows)


def _check2_findings(text):
    """Lint one task file and keep the Check 2 findings."""
    with tempfile.TemporaryDirectory() as tmp:
        plan_root = Path(tmp)
        (plan_root / "target.txt").write_text("foo\n", encoding="utf-8")
        (plan_root / "TASK-01-Fixture.md").write_text(text, encoding="utf-8")
        findings = lint_plan(plan_root, execute=False)
    return [f for f in findings if f["check"] == 2]


class TestCheck2FiresOnEachGateKind(unittest.TestCase):
    """Cases (a) to (d), then (k) to (m): one WARNING per gate."""

    def _assert_one_warning(self, findings, expected_text):
        self.assertEqual([f["severity"] for f in findings], ["WARNING"], findings)
        self.assertIn(expected_text, findings[0]["message"])

    def test_a_exit_criterion_gate_without_a_pre_edit_value(self):
        findings = _check2_findings(_exit_criterion_plan("grep -c 'foo' target.txt   # expect 2"))
        self._assert_one_warning(findings, "exit-criterion")

    def test_b_success_criteria_grep_call_without_a_pre_edit_value(self):
        findings = _check2_findings(_rows_plan("Success Criteria", f"{GREP_CALL} -> expect 1"))
        self._assert_one_warning(findings, "Success Criteria row")

    def test_c_success_criteria_row_that_defers_its_pre_edit_value(self):
        findings = _check2_findings(
            _rows_plan("Success Criteria", f"{GREP_CALL} -> expect 1, pre-edit: TBD")
        )
        self._assert_one_warning(findings, "defers its pre-edit")

    def test_d_success_criteria_shell_command_span_without_a_pre_edit_value(self):
        findings = _check2_findings(
            _rows_plan("Success Criteria", "`grep -c foo target.txt` -> expect 1")
        )
        self._assert_one_warning(findings, "Success Criteria row")

    def test_k_success_criteria_glob_call_without_a_pre_edit_value(self):
        findings = _check2_findings(_rows_plan("Success Criteria", f"{GLOB_CALL} -> expect 1"))
        self._assert_one_warning(findings, "Success Criteria row")

    def test_l_a_pre_edit_line_between_rows_does_not_hide_the_later_rows(self):
        # A `# pre-edit: 0` line looks like a level-1 heading. It must not
        # close the section, or rows two and three are never read.
        text = (
            "# Task: Fixture\n\n"
            "## Success Criteria\n\n"
            f"- {GREP_CALL} -> expect 1\n"
            "  # pre-edit: 0; control (scratch copy with the line): 1\n"
            f"- {GREP_CALL} -> expect 2\n"
            f"- {GREP_CALL} -> expect 3\n"
        )
        findings = _check2_findings(text)
        self.assertEqual(len(findings), 2, findings)
        self.assertEqual(sorted(f["line"] for f in findings), [7, 8])

    def test_u_a_pre_edit_line_after_a_blank_line_is_a_comment_not_a_heading(self):
        # The line is not directly below a row, so no row consumes it. It must
        # still not close the section.
        text = (
            "# Task: Fixture\n\n"
            "## Success Criteria\n\n"
            f"- {GREP_CALL} -> expect 1\n\n"
            "# pre-edit: 0\n"
            f"- {GREP_CALL} -> expect 2\n"
        )
        findings = _check2_findings(text)
        self.assertEqual(sorted(f["line"] for f in findings), [5, 8], findings)

    def test_m_a_placeholder_outside_the_call_does_not_hide_the_row(self):
        # The text `<=2 ... total >` matches the template-slot pattern, but it
        # is prose beside the call, not a slot inside it.
        findings = _check2_findings(
            _rows_plan(
                "Success Criteria",
                "`grep -c foo target.txt` -> expect 1, with count <=2 and total > 1",
            )
        )
        self._assert_one_warning(findings, "Success Criteria row")

    def test_w_prose_after_an_unspanned_native_call_is_not_part_of_the_call(self):
        # `{sprint}` sits in the prose after the call, not in the call.
        row = "Grep  pattern='foo'  path='target.txt'  output_mode='count' -> expect 1 (one per {sprint} file)"
        findings = _check2_findings(_rows_plan("Success Criteria", row))
        self._assert_one_warning(findings, "Success Criteria row")
        self.assertEqual(
            findings[0]["command"], "Grep  pattern='foo'  path='target.txt'  output_mode='count'"
        )

    def test_y_a_comment_after_a_blank_line_keeps_the_section_open(self):
        text = (
            "# Task: Fixture\n\n"
            "## Success Criteria\n\n"
            f"- {GREP_CALL} -> expect 1\n\n"
            "# expect 2\n"
            f"- {GREP_CALL} -> expect 2\n"
        )
        findings = _check2_findings(text)
        self.assertEqual(sorted(f["line"] for f in findings), [5, 8], findings)

    def test_z_heading_spellings_that_open_the_section(self):
        for heading in (
            "## Success Criteria (measured)",
            "## Success Criteria:",
            "## 7. Success Criteria <!-- REQUIRED -->",
            "### Success Criteria",
        ):
            with self.subTest(heading=heading):
                findings = _check2_findings(
                    _rows_plan(heading, f"{GREP_CALL} -> expect 1")
                )
                self._assert_one_warning(findings, "Success Criteria row")

    def test_aa_unfenced_exit_criteria_keep_the_section_open_past_a_pre_edit_line(self):
        text = (
            "# Task: Fixture\n\n"
            "## Exit Criteria\n\n"
            "grep -c foo target.txt   # expect 2\n"
            "# pre-edit: 0; control (scratch copy with the line): 1\n"
            "grep -c foo target.txt   # expect 3\n"
        )
        findings = _check2_findings(text)
        self.assertEqual([f["line"] for f in findings], [7], findings)

    def test_s_exit_criterion_native_grep_call_without_a_pre_edit_value(self):
        findings = _check2_findings(
            _exit_criterion_plan("Grep  pattern='foo'  path='target.txt'  output_mode='count'  # expect 1")
        )
        self._assert_one_warning(findings, "exit-criterion")


class TestCheck2StaysSilent(unittest.TestCase):
    """Cases (e) to (j), then (n) to (r) and (t): zero findings."""

    def test_e_exit_criterion_gate_with_a_pre_edit_comment_line_below(self):
        findings = _check2_findings(
            _exit_criterion_plan(
                "grep -c 'foo' target.txt   # expect 2",
                "# pre-edit (2026-12-12): 0; control (scratch copy with the line): 1",
            )
        )
        self.assertEqual(findings, [])

    def test_f_success_criteria_row_with_a_pre_edit_value(self):
        findings = _check2_findings(
            _rows_plan(
                "Success Criteria",
                f"{GREP_CALL} -> expect 1, pre-edit (2026-12-12): 0; control (scratch copy with the line): 1",
            )
        )
        self.assertEqual(findings, [])

    def test_g_success_criteria_row_that_is_a_wrong_counter_example(self):
        findings = _check2_findings(
            _rows_plan("Success Criteria", f"WRONG: {GREP_CALL} -> expect 1")
        )
        self.assertEqual(findings, [])

    def test_h_success_criteria_row_with_a_placeholder_path(self):
        row = "`Grep  pattern='foo'  path='{target}'  output_mode='count'` -> expect 1"
        findings = _check2_findings(_rows_plan("Success Criteria", row))
        self.assertEqual(findings, [])

    def test_i_execution_steps_row_is_never_read(self):
        findings = _check2_findings(_rows_plan("Execution Steps", f"{GREP_CALL} -> expect 1"))
        self.assertEqual(findings, [])

    def test_j_variable_comparison_span_is_not_a_command(self):
        # The span has command shape, but it compares a variable (measured on
        # real plans: `unaccounted == 0`, `n_sprints >= 2`). No command, no gate.
        findings = _check2_findings(
            _rows_plan("Success Criteria", "`n_sprints >= 2` makes the review step required, >=2")
        )
        self.assertEqual(findings, [])

    def test_n_sibling_execution_steps_heading_closes_a_level_three_section(self):
        text = (
            "# Task: Fixture\n\n"
            "### Success Criteria\n\n"
            "- the work is done\n\n"
            "### Execution Steps\n\n"
            f"- {GREP_CALL} -> expect 1\n"
        )
        self.assertEqual(_check2_findings(text), [])

    def test_o_exit_criterion_comment_that_states_no_expectation(self):
        for comment in ("# prints the count", "# Expected output: 2"):
            with self.subTest(comment=comment):
                findings = _check2_findings(
                    _exit_criterion_plan(f"grep -c 'foo' target.txt   {comment}")
                )
                self.assertEqual(findings, [])
        # A prose comment line below the command is not an annotation either.
        findings = _check2_findings(
            _exit_criterion_plan("grep -c 'foo' target.txt", "# prints the count")
        )
        self.assertEqual(findings, [])

    def test_p_rows_inside_a_tilde_or_long_backtick_fence_are_not_read(self):
        for opener in ("~~~", "````"):
            with self.subTest(fence=opener):
                text = (
                    "# Task: Fixture\n\n"
                    "## Success Criteria\n\n"
                    f"{opener}\n"
                    f"- {GREP_CALL} -> expect 1\n"
                    "```\n"
                    f"- {GREP_CALL} -> expect 2\n"
                    f"{opener}\n"
                )
                self.assertEqual(_check2_findings(text), [])

    def test_q_prose_span_is_not_a_command(self):
        for span in ("all tests pass", "see notes.md", "the file a/b holds x=1"):
            with self.subTest(span=span):
                findings = _check2_findings(
                    _rows_plan("Success Criteria", f"`{span}` and expect 3")
                )
                self.assertEqual(findings, [])

    def test_x_a_level_one_heading_after_a_row_ends_the_section(self):
        # The heading text mentions an expectation, but it is a title, not a
        # pre-edit comment, so the rows under it are not Success Criteria rows.
        text = (
            "# Task: Fixture\n\n"
            "## Success Criteria\n\n"
            "- the work is done\n"
            "# Appendix: expect 3 files\n"
            f"- {GREP_CALL} -> expect 1\n"
        )
        self.assertEqual(_check2_findings(text), [])

    def test_r_report_heading_is_not_a_success_criteria_section(self):
        findings = _check2_findings(
            _rows_plan("Success Criteria Status", f"{GREP_CALL} -> expect 2 (measured)")
        )
        self.assertEqual(findings, [])

    def test_v_a_prose_comment_line_does_not_turn_an_exit_command_into_a_gate(self):
        with tempfile.TemporaryDirectory() as tmp:
            plan_root = Path(tmp)
            (plan_root / "TASK-01-Fixture.md").write_text(
                _exit_criterion_plan("grep -c 'foo' target.txt", "# prints the count"),
                encoding="utf-8",
            )
            commands = extract_commands(plan_root)
        self.assertEqual([c.is_gate for c in commands], [False])

    def test_t_exit_criterion_native_call_with_a_pre_edit_line_below(self):
        findings = _check2_findings(
            _exit_criterion_plan(
                "Grep  pattern='foo'  path='target.txt'  output_mode='count'  # expect 1",
                "# pre-edit: 0; control (scratch copy with the line): 1",
            )
        )
        self.assertEqual(findings, [])


GREP_ROW = "Grep  pattern='AskUserQuestion'  path='target.txt'  output_mode='count'"
GREP_NOTE = (
    "# pre-edit: 0 (measured 2026-10-07: the handler has no call site) "
    "→ expect 0, because the engine owns the one per-draft question."
)
GLOB_ROW = "Glob  pattern='**/rows/**'  path='results'"
WORKTREE_ROW = "git worktree list | grep -c 'golden'"
DIFF_ROW = "git diff $BASE -- CLAUDE.md | grep '^\\+' | grep -E 'cat'   # owner: runner"


def _after_plan(*fence_lines):
    """A task file with one After-block fence under Verification Commands."""
    body = "".join(f"> {line}\n" for line in fence_lines)
    return (
        "# Task: Fixture\n\n"
        "## Verification Commands\n\n"
        "> [!verify] Before / After Commands\n"
        "> **After:** *(runner)*\n"
        "> ```bash\n" + body + "> ```\n"
    )


class TestCheck2AbsenceControl(unittest.TestCase):
    """An absence gate whose pre-edit reading is already empty has never shown
    that it can see a match, so Check 2 asks for a ``control:`` run beside the
    ``pre-edit:`` value. Cases (j) to (q) of the item are named ``ab`` to ``ai``
    here because ``j`` to ``q`` name the boundary cases above. Each row is the
    real After-block layout of a gate in a closed plan, with its path and base
    variable made generic."""

    def _assert_one_warning(self, findings, expected_text):
        self.assertEqual([f["severity"] for f in findings], ["WARNING"], findings)
        self.assertIn(expected_text, findings[0]["message"])

    def test_ab_grep_absence_gate_with_an_empty_reading_and_no_control(self):
        findings = _check2_findings(_after_plan(GREP_ROW, GREP_NOTE))
        self._assert_one_warning(findings, "control")

    def test_ac_grep_absence_gate_with_a_control_that_found_a_match(self):
        note = GREP_NOTE + "; control (scratch copy with one call site): 1"
        self.assertEqual(_check2_findings(_after_plan(GREP_ROW, note)), [])

    def test_ad_grep_absence_gate_whose_control_saw_nothing(self):
        note = GREP_NOTE + "; control (scratch copy): 0"
        self._assert_one_warning(_check2_findings(_after_plan(GREP_ROW, note)), "saw nothing")

    def test_ae_grep_absence_gate_whose_pre_edit_reading_is_not_empty(self):
        note = GREP_NOTE.replace("pre-edit: 0", "pre-edit: 3")
        self.assertEqual(_check2_findings(_after_plan(GREP_ROW, note)), [])

    def test_af_glob_absence_gate_with_no_control(self):
        findings = _check2_findings(
            _after_plan(GLOB_ROW, "# pre-edit: No files found → expect No files found")
        )
        self._assert_one_warning(findings, "control")

    def test_ag_piped_single_command_absence_gate_with_no_control(self):
        findings = _check2_findings(
            _after_plan(WORKTREE_ROW, "# pre-edit: 0 → expect: 0 (removed)")
        )
        self._assert_one_warning(findings, "control")

    def test_ah_piped_single_command_with_a_control(self):
        note = "# pre-edit: 0 → expect: 0 (removed); control (a worktree named golden present): 1"
        self.assertEqual(_check2_findings(_after_plan(WORKTREE_ROW, note)), [])

    def test_ai_three_stage_pipeline_with_a_trailing_comment_and_a_worded_expectation(self):
        findings = _check2_findings(
            _after_plan(DIFF_ROW, "# pre-edit: empty → expect empty")
        )
        self._assert_one_warning(findings, "control")

    def test_aj_success_criteria_row_absence_gate_with_no_control(self):
        row = f"{GREP_CALL} -> expect 0, pre-edit: 0"
        findings = _check2_findings(_rows_plan("Success Criteria", row))
        self._assert_one_warning(findings, "Success Criteria row")
        self.assertIn("control", findings[0]["message"])

    def test_ak_success_criteria_row_absence_gate_with_a_control(self):
        row = f"{GREP_CALL} -> expect 0, pre-edit: 0; control (scratch copy, one hit): 1"
        self.assertEqual(_check2_findings(_rows_plan("Success Criteria", row)), [])

    def test_al_exit_criterion_absence_gate_with_no_control(self):
        findings = _check2_findings(
            _exit_criterion_plan("grep -c 'zzz' target.txt   # expect 0", "# pre-edit: 0")
        )
        self._assert_one_warning(findings, "exit-criterion gate")
        self.assertIn("control", findings[0]["message"])

    def test_am_exit_criterion_absence_gate_with_a_control(self):
        findings = _check2_findings(
            _exit_criterion_plan(
                "grep -c 'zzz' target.txt   # expect 0",
                "# pre-edit: 0; control (scratch copy with zzz): 1",
            )
        )
        self.assertEqual(findings, [])

    def test_an_presence_gate_with_an_empty_reading_needs_a_control(self):
        # `expect >=1` with a pre-edit of 0 fails before the edit, but 0 is
        # also what a pattern that can never match reads. The gate has never
        # shown that it can see the line it waits for, so it needs a control.
        row = "grep -c 'foo' target.txt   # pre-edit: 0 → expect >=1"
        self._assert_one_warning(_check2_findings(_after_plan(row)), "control")

    def test_ao_a_word_that_merely_ends_in_control_is_not_a_control_run(self):
        note = GREP_NOTE + "; no_control: 1"
        self._assert_one_warning(_check2_findings(_after_plan(GREP_ROW, note)), "control")

    def test_ap_a_worded_empty_expectation_on_a_row_reaches_the_control_check(self):
        row = f"{GREP_CALL} -> expect empty, pre-edit: empty"
        findings = _check2_findings(_rows_plan("Success Criteria", row))
        self._assert_one_warning(findings, "Success Criteria row")
        self.assertIn("control", findings[0]["message"])

    def test_aq_a_worded_empty_expectation_on_a_row_still_needs_a_pre_edit_value(self):
        findings = _check2_findings(
            _rows_plan("Success Criteria", f"{GREP_CALL} -> expect empty")
        )
        self._assert_one_warning(findings, "pre-edit")

    def test_ar_an_invariant_absence_gate_still_needs_its_control(self):
        # The invariant marker silences Check 1, which flags a vacuous gate. It
        # does not show that the gate can see a match, so Check 2 still asks.
        note = GREP_NOTE + " invariant: the guard stays empty"
        self._assert_one_warning(_check2_findings(_after_plan(GREP_ROW, note)), "control")

    def test_as_a_control_of_zero_on_a_pipeline_saw_nothing(self):
        note = "# pre-edit: 0 → expect: 0 (removed); control (a worktree named golden present): 0"
        self._assert_one_warning(_check2_findings(_after_plan(WORKTREE_ROW, note)), "saw nothing")

    def test_at_presence_gate_with_a_control_that_found_the_line(self):
        row = "grep -c 'foo' target.txt   # pre-edit: 0; control (scratch copy with the line): 1 → expect >=1"
        self.assertEqual(_check2_findings(_after_plan(row)), [])

    def test_au_presence_gate_whose_control_saw_nothing(self):
        row = "grep -c 'foo' target.txt   # pre-edit: 0; control (scratch copy with the line): 0 → expect >=1"
        self._assert_one_warning(_check2_findings(_after_plan(row)), "saw nothing")

    def test_av_presence_row_with_an_empty_reading_and_no_control(self):
        row = f"{GREP_CALL} -> expect 1, pre-edit: 0"
        findings = _check2_findings(_rows_plan("Success Criteria", row))
        self._assert_one_warning(findings, "Success Criteria row")
        self.assertIn("control", findings[0]["message"])

    def test_aw_an_invariant_presence_gate_needs_no_control(self):
        row = "grep -c 'foo' target.txt   # pre-edit: 0 → expect >=1 invariant: the line lands in step 3"
        self.assertEqual(_check2_findings(_after_plan(row)), [])

    def test_ax_an_expectation_that_zero_satisfies_is_no_presence_gate(self):
        row = "grep -c 'foo' target.txt   # pre-edit: 0 → expect <=2"
        self.assertEqual(_check2_findings(_after_plan(row)), [])

    def test_ay_presence_gate_whose_pre_edit_reading_is_not_empty(self):
        row = "grep -c 'foo' target.txt   # pre-edit: 1 → expect 2"
        self.assertEqual(_check2_findings(_after_plan(row)), [])

    def test_az_worded_presence_gates_with_an_empty_reading_need_a_control(self):
        # A worded expectation that is not an empty one waits for a match, as
        # `expect >=1` does, so its empty reading needs a control too.
        for note in (
            "# pre-edit: empty → expect non-empty",
            "# pre-edit: 0 → MUST print the line and nothing else",
            "# pre-edit: nothing → MUST NOT be empty",
        ):
            with self.subTest(note=note):
                row = f"grep 'foo' target.txt   {note}"
                self._assert_one_warning(_check2_findings(_after_plan(row)), "control")

    def test_ba_worded_presence_gate_with_a_control_that_found_the_line(self):
        row = "grep 'foo' target.txt   # pre-edit: empty; control (scratch copy with the line): 1 → expect non-empty"
        self.assertEqual(_check2_findings(_after_plan(row)), [])

    def test_bb_a_word_that_merely_ends_in_invariant_does_not_exempt_a_presence_gate(self):
        row = "grep -c 'foo' target.txt   # pre-edit: 0 → expect >=1; no_invariant: x"
        self._assert_one_warning(_check2_findings(_after_plan(row)), "control")


if __name__ == "__main__":
    unittest.main()
