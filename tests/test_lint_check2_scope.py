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

``TestCheck2RunsTheControl`` pins the control's own run. A control has a
runnable form: a parameter override, a backticked call or a sample line. Check 2
runs it and warns on a bare one, on one that reads 0 and on one whose reading
differs from the stated value. A control the executor refuses is UNCERTAIN.

Every plan is built in a temp dir that holds ``target.txt`` with the text
``foo``. The linter runs with execution on, so each silent row also shows that
its control reads its value on that file.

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


def _check2_findings(text, execute=True):
    """Lint one task file and keep the Check 2 findings."""
    with tempfile.TemporaryDirectory() as tmp:
        plan_root = Path(tmp)
        (plan_root / "target.txt").write_text("foo\n", encoding="utf-8")
        (plan_root / "TASK-01-Fixture.md").write_text(text, encoding="utf-8")
        findings = lint_plan(plan_root, execute=execute)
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
            "  # pre-edit: 0; control (pattern='foo'): 1\n"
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
            "# pre-edit: 0; control (pattern='foo'): 1\n"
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
                "# pre-edit (2026-12-12): 0; control (pattern='foo'): 1",
            )
        )
        self.assertEqual(findings, [])

    def test_f_success_criteria_row_with_a_pre_edit_value(self):
        findings = _check2_findings(
            _rows_plan(
                "Success Criteria",
                f"{GREP_CALL} -> expect 1, pre-edit (2026-12-12): 0; control (pattern='foo'): 1",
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
                "# pre-edit: 0; control (pattern='foo'): 1",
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
        note = GREP_NOTE + "; control (sample 'AskUserQuestion'): 1"
        self.assertEqual(_check2_findings(_after_plan(GREP_ROW, note)), [])

    def test_ad_grep_absence_gate_whose_control_saw_nothing(self):
        note = GREP_NOTE + "; control (pattern='zzz'): 0"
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
        note = "# pre-edit: 0 → expect: 0 (removed); control: `grep -c foo target.txt` -> 1"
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
        row = f"{GREP_CALL} -> expect 0, pre-edit: 0; control (pattern='foo'): 1"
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
                "# pre-edit: 0; control (pattern='foo'): 1",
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
        note = "# pre-edit: 0 → expect: 0 (removed); control: `grep -c zzz target.txt` -> 0"
        self._assert_one_warning(_check2_findings(_after_plan(WORKTREE_ROW, note)), "saw nothing")

    def test_at_presence_gate_with_a_control_that_found_the_line(self):
        row = "grep -c 'foo' target.txt   # pre-edit: 0; control (pattern='foo'): 1 → expect >=1"
        self.assertEqual(_check2_findings(_after_plan(row)), [])

    def test_au_presence_gate_whose_control_saw_nothing(self):
        row = "grep -c 'foo' target.txt   # pre-edit: 0; control (pattern='zzz'): 0 → expect >=1"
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
        row = "grep 'foo' target.txt   # pre-edit: empty; control (pattern='foo'): 1 → expect non-empty"
        self.assertEqual(_check2_findings(_after_plan(row)), [])

    def test_bb_a_word_that_merely_ends_in_invariant_does_not_exempt_a_presence_gate(self):
        row = "grep -c 'foo' target.txt   # pre-edit: 0 → expect >=1; no_invariant: x"
        self._assert_one_warning(_check2_findings(_after_plan(row)), "control")


class TestCheck2AbsentTarget(unittest.TestCase):
    """A reading that records no match over a target that does not exist yet is
    empty, so a presence gate that reads it needs a control run on a scratch
    file. A test runner or a linter is exempt. A gate over an Output path that
    does not exist, in a session not yet started, counts as empty whatever its
    reading says."""

    _ROW = "grep -c '^def run' src/new.py"
    _HEADER = (
        "| Sprint | Session | Status | Est. Tokens | Actual Tokens |\n"
        "|--------|---------|--------|-------------|---------------|\n"
    )

    def _findings(self, note, *, command=None, output="src/new.py", target=True, status=None,
                  execute=True):
        text = (
            "# Task: Fixture\n\n"
            f"**Output:** `{output}`\n\n"
            "## Verification Commands\n\n"
            "> [!verify] Before / After Commands\n"
            "> **After:** *(runner)*\n"
            f"> ```bash\n> {command or self._ROW}   {note}\n> ```\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            plan_root = Path(tmp)
            (plan_root / "src").mkdir()
            if target:
                (plan_root / "src" / "new.py").write_text("x = 1\n", encoding="utf-8")
            folder = plan_root
            if status is not None:
                folder = plan_root / "Sprint-01-Alpha" / "Session-01-Beta"
                folder.mkdir(parents=True)
                (plan_root / "XX-Master-Plan.md").write_text(
                    "# Master Plan\n\n## Session Completion Tracking\n\n"
                    + self._HEADER
                    + f"| Sprint-01 | Session-01-Beta | {status} | - | - |\n",
                    encoding="utf-8",
                )
            (folder / "TASK-01-Fixture.md").write_text(text, encoding="utf-8")
            findings = lint_plan(plan_root, execute=execute)
        return [f for f in findings if f["check"] == 2]

    def _assert_one_warning(self, findings, expected_text):
        self.assertEqual([f["severity"] for f in findings], ["WARNING"], findings)
        self.assertIn(expected_text, findings[0]["message"])

    def test_an_absent_target_reading_needs_a_control(self):
        for reading in (
            "no such file",
            "No such file or directory",
            "no file",
            "no file (2026-11-28)",
            "file not found",
            "does not exist",
            "file does not exist",
            "absent",
            "absent (the task creates it)",
            "n/a",
            "n/a (new file)",
            "file absent (2026-11-28)",
            "module absent",
            "no hit (2026-12-06)",
            "prints nothing",
        ):
            with self.subTest(reading=reading):
                self._assert_one_warning(
                    self._findings(f"# pre-edit: {reading} → expect 1"), "control"
                )

    def test_rows_that_need_no_finding(self):
        for note in (
            "# pre-edit: no such file; control (sample 'def run():'): 1 → expect 1",
            "# pre-edit: n/a → expect 1 invariant: the line stays",
            "# pre-edit: n/a → expect exit=0, and record stdout",
            "# pre-edit: 2 absent rows → expect 3",
            "# pre-edit: absentee 3 → expect 4",
        ):
            with self.subTest(note=note):
                self.assertEqual(self._findings(note), [])

    def test_a_control_that_saw_nothing_and_two_deferrals(self):
        for note, expected in (
            ("# pre-edit: no such file; control (sample 'x = 2'): 0 → expect 1", "saw nothing"),
            ("# pre-edit: not measured at scaffold → expect 1", "defers its pre-edit"),
            ("# pre-edit: recorded at dispatch → expect 1", "defers its pre-edit"),
        ):
            with self.subTest(note=note):
                self._assert_one_warning(self._findings(note), expected)

    def test_a_gate_over_an_output_path_that_does_not_exist(self):
        for note in ("# pre-edit: 1 → expect 1", "# pre-edit: new → expect 1"):
            with self.subTest(note=note):
                self._assert_one_warning(
                    self._findings(note, target=False), "src/new.py does not exist"
                )

    def test_an_absent_output_with_a_control_or_another_output(self):
        note = "# pre-edit: 1; control (sample 'def run():'): 1 → expect 1"
        self.assertEqual(self._findings(note, target=False), [])
        self.assertEqual(
            self._findings("# pre-edit: 1 → expect 2", target=False, output="src/other.py"), []
        )

    def test_a_path_whose_root_is_unknown_is_not_called_absent(self):
        # No parent folder holds ``pkg``, so the path may be relative to a folder
        # the lint cannot see, such as a nested repository.
        row = "grep -c '^def run' pkg/new.py"
        self.assertEqual(
            self._findings("# pre-edit: 1 → expect 2", command=row, output="pkg/new.py"), []
        )

    def test_a_test_runner_or_linter_is_exempt(self):
        for command, note in (
            ("python -m pytest -q tests/test_new.py", "# pre-edit: module absent → expect 5 passed"),
            ("python -m ruff check src/new.py", "# pre-edit: n/a (new file) → expect All checks passed!"),
        ):
            with self.subTest(command=command):
                self.assertEqual(self._findings(note, command=command, target=False), [])

    def test_a_runner_gate_that_defers_still_warns(self):
        findings = self._findings(
            "# pre-edit: not measured → expect 5 passed",
            command="python -m pytest -q tests/test_new.py",
        )
        self._assert_one_warning(findings, "defers its pre-edit")

    def test_only_a_session_not_yet_started_runs_a_control(self):
        # After the work, the tree no longer reads what the control read.
        note = "# pre-edit: 0; control (pattern='zzz'): 1 → expect 1"
        self._assert_one_warning(self._findings(note, status="⬜ NOT STARTED"), "reads 0")
        for status in ("✅ COMPLETE", "IN PROGRESS"):
            with self.subTest(status=status):
                self.assertEqual(self._findings(note, status=status), [])
        # A control that records nothing runnable still warns after the work.
        bare = "# pre-edit: 0; control (scratch file): 1 → expect 1"
        self._assert_one_warning(self._findings(bare, status="✅ COMPLETE"), "not runnable")

    def test_a_plan_or_sprint_file_runs_a_control_only_before_its_sessions_start(self):
        row = (
            "# Plan\n\n## Success Criteria\n\n"
            "- `grep -c 'bar' target.txt` -> expect 1, pre-edit: 0; control (pattern='zzz'): 1\n"
        )
        cases = (
            ("XX-Master-Plan.md", ("NOT STARTED", "NOT STARTED"), 1),
            ("XX-Master-Plan.md", ("NOT STARTED", "COMPLETE"), 0),
            ("Sprint-01-Alpha/XX-Sprint-01-Sprint-Plan.md", ("NOT STARTED", "COMPLETE"), 1),
            ("Sprint-01-Alpha/XX-Sprint-01-Sprint-Plan.md", ("IN PROGRESS", "NOT STARTED"), 0),
        )
        for name, (first, second), expected in cases:
            with self.subTest(file=name, statuses=(first, second)), tempfile.TemporaryDirectory() as tmp:
                plan_root = Path(tmp)
                (plan_root / "target.txt").write_text("foo\n", encoding="utf-8")
                table = (
                    "\n## Session Completion Tracking\n\n" + self._HEADER
                    + f"| Sprint-01 | Session-01-Beta | {first} | - | - |\n"
                    + f"| Sprint-02 | Session-01-Gamma | {second} | - | - |\n"
                )
                master = plan_root / "XX-Master-Plan.md"
                master.write_text("# Master Plan\n" + table, encoding="utf-8")
                path = plan_root / name
                path.parent.mkdir(exist_ok=True)
                body = row if path != master else row + table
                path.write_text(body, encoding="utf-8")
                findings = [f for f in lint_plan(plan_root) if f["check"] == 2]
                self.assertEqual(len(findings), expected, findings)

    def test_only_a_session_not_yet_started_reads_the_tree(self):
        note = "# pre-edit: 1 → expect 2"
        self._assert_one_warning(
            self._findings(note, target=False, status="⬜ NOT STARTED"), "does not exist"
        )
        self.assertEqual(self._findings(note, target=False, status="✅ COMPLETE"), [])


class TestCheck2RunsTheControl(unittest.TestCase):
    """A control is run, so a stale or hand-typed value is found. Every gate here
    reads ``target.txt``, which holds the one line ``foo``, and waits for ``bar``."""

    _GATE = "grep -c 'bar' target.txt"
    _BARE = "control (scratch copy with the line): 1"
    _OVERRIDE_ZERO = "control (pattern='zzz'): 1"
    _CALL_STALE = "control: `grep -c foo target.txt` -> 2"
    _RUNNABLE = (
        "control (pattern='foo'): 1",
        "control: `grep -c foo target.txt` -> 1",
        "control: Grep pattern='foo' path='target.txt' output_mode='count' -> 1",
        "control (sample 'bar'): 1",
        "control: `grep -c foo target.txt` -> at least 1",
    )

    def _findings(self, control, *, gate=None, execute=True, reading="0"):
        row = f"{gate or self._GATE}   # pre-edit: {reading}; {control} → expect 1"
        return _check2_findings(_after_plan(row), execute=execute)

    def _assert_one(self, findings, severity, *expected):
        self.assertEqual([f["severity"] for f in findings], [severity], findings)
        for text in expected:
            self.assertIn(text, findings[0]["message"])

    def test_a_bare_control_is_a_warning_with_or_without_execution(self):
        for execute in (True, False):
            with self.subTest(execute=execute):
                self._assert_one(
                    self._findings(self._BARE, execute=execute), "WARNING", "not runnable"
                )

    def test_a_control_that_reads_zero_is_a_warning(self):
        self._assert_one(self._findings(self._OVERRIDE_ZERO), "WARNING", "reads 0")

    def test_a_control_that_reads_another_value_is_a_warning(self):
        self._assert_one(self._findings(self._CALL_STALE), "WARNING", "reads 1", "stated 2")

    def test_a_floor_the_run_does_not_reach_is_a_warning(self):
        control = "control: `grep -c foo target.txt` -> at least 2"
        self._assert_one(self._findings(control), "WARNING", "reads 1", "at least 2")

    def test_a_runnable_control_that_reads_its_value_is_silent(self):
        for control in self._RUNNABLE:
            with self.subTest(control=control):
                self.assertEqual(self._findings(control), [])

    def test_without_execution_a_runnable_control_is_accepted_unrun(self):
        for control in (*self._RUNNABLE, self._OVERRIDE_ZERO, self._CALL_STALE):
            with self.subTest(control=control):
                self.assertEqual(self._findings(control, execute=False), [])

    def test_a_sample_control_over_an_absent_target_is_silent(self):
        findings = self._findings(
            "control (sample 'bar'): 1", gate="grep -c 'bar' new.txt", reading="no such file"
        )
        self.assertEqual(findings, [])

    def test_a_control_the_executor_refuses_is_uncertain(self):
        for control, reason in (
            ("control: `sqlite3 rows.db 'select count(*) from rows'` -> 1", "sqlite3"),
            ("control: `grep -c foo absent.txt` -> 1", "absent.txt"),
            ("control: `ls absent.txt` -> 1", "absent.txt"),
            ("control: `grep -q foo target.txt` -> 1", "no number"),
        ):
            with self.subTest(control=control):
                findings = self._findings(control)
                self._assert_one(findings, "UNCERTAIN", "could not be read", reason)
                # The reason speaks of the control, not of the gate beside it.
                self.assertNotIn("this gate could not be checked", findings[0]["message"])

    def test_a_refused_control_keeps_its_stated_floor(self):
        control = "control: `grep -c foo absent.txt` -> at least 2"
        self._assert_one(self._findings(control), "UNCERTAIN", "reads at least 2")

    def test_a_call_control_reads_the_declared_variables(self):
        row = (
            "grep -c 'bar' \"$F\"   # pre-edit: 0; control: `grep -c foo \"$F\"` -> 1 → expect 1"
        )
        self.assertEqual(_check2_findings(_after_plan("F=target.txt", row)), [])

    def test_a_control_may_name_the_plugin_root(self):
        control = 'control: `ls "{plugin_root}/scripts/lint_gate_notes.py"` -> 1'
        self.assertEqual(self._findings(control), [])

    def test_a_success_criteria_row_runs_its_control_too(self):
        row = (
            "`Grep  pattern='bar'  path='target.txt'  output_mode='count'` -> expect 1, "
            "pre-edit: 0; control (pattern='zzz'): 1"
        )
        findings = _check2_findings(_rows_plan("Success Criteria", row))
        self._assert_one(findings, "WARNING", "Success Criteria row", "reads 0")

    def test_a_sample_control_reads_the_declared_variables(self):
        text = (
            "# Task: Fixture\n\n## Execution Steps\n\n```bash\nF=target.txt\n```\n\n"
            "## Success Criteria\n\n"
            "- `grep -c 'bar' \"$F\"` -> expect 1, pre-edit: 0; control (sample 'bar'): 1\n"
        )
        self.assertEqual(_check2_findings(text), [])

    def test_a_gate_that_needs_no_control_runs_none(self):
        # The pre-edit reading is not empty, so the recorded control is not read.
        self.assertEqual(self._findings(self._OVERRIDE_ZERO, reading="2"), [])


if __name__ == "__main__":
    unittest.main()
