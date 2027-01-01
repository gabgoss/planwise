#!/usr/bin/env python3
"""Tests for the measured-value check (66), the paste-ready check (67) and the
``MUST be N`` / ``expect: N`` expectation spellings in the gate linter.

Every fixture is a real task file in the shape ``_write_task`` in
``test_lint_verification_gates.py`` writes: a ``## Verification Commands``
section holding a ``[!verify]`` callout whose ``**Before:**`` / ``**After:**``
labels each claim one fenced block. Table and column names are invented.
"""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import lint_verification_gates as lint_module
from lint_verification_gates import (
    LintContext,
    _check67_gate_rejects_paste_ready_block,
    _parse_expectation,
    extract_commands,
    lint_plan,
)

CLASS1_GATE = (
    "grep -vE '^\\s*--' db/orders.sql | grep -cE '^\\s*ALTER TABLE app\\.orders ADD '   # MUST be 0"
)
COLUMNS = ("col_a", "col_b", "col_c", "col_d", "col_e")
TWO_LINE_GUARDS = [
    line
    for name in COLUMNS
    for line in (
        f"IF COL_LENGTH('app.orders','{name}') IS NULL",
        f"    ALTER TABLE app.orders ADD {name} INT NULL;",
    )
]
ONE_LINE_GUARDS = [
    f"IF COL_LENGTH('app.orders','{name}') IS NULL ALTER TABLE app.orders ADD {name} INT NULL;"
    for name in COLUMNS
]
# A real tracking-table row shape, copied from templates/master-plan.md.
TRACKING_HEADER = (
    "## Session Completion Tracking\n\n"
    "| Sprint | Session | Status | Summary File | Completed |\n"
    "|--------|---------|--------|--------------|-----------|\n"
)


def _fence(block_lines, label=None):
    """The ``_write_task`` blockquote shape for one labelled fenced block."""
    head = f"> **{label}:** *(runner)*\n" if label else ""
    body = "".join(f"> {line}\n" for line in block_lines)
    return head + "> ```bash\n" + body + "> ```\n"


def _task_text(before=(), after=(), preamble=""):
    text = "# Task: Fixture\n\n" + preamble
    text += "## Verification Commands\n\n> [!verify] Before / After Commands\n"
    if before:
        text += _fence(before, "Before")
    if after:
        text += _fence(after, "After")
    return text


def _paste_ready(target, block_lines, lang="sql"):
    return (
        "## Execution Steps\n\n"
        f"<!-- paste-ready: {target} -->\n\n"
        f"```{lang}\n" + "".join(f"{line}\n" for line in block_lines) + "```\n\n"
    )


def _write(plan_root, text, name="TASK-01-Fixture.md", crlf=False):
    path = Path(plan_root) / name
    path.parent.mkdir(parents=True, exist_ok=True)
    data = text.replace("\n", "\r\n") if crlf else text
    path.write_bytes(data.encode("utf-8"))
    return path


def _of(findings, check):
    return [f for f in findings if f["check"] == check]


TASK_TEMPLATE = SCRIPTS.parent / "templates" / "task-file.md"


def _header(task_id, depends, output):
    """The task template's header lines, each slot filled and each comment kept."""
    lines = TASK_TEMPLATE.read_text(encoding="utf-8").splitlines()
    filled = []
    for name, value in (("Task ID", task_id), ("Depends On", depends), ("Output", output)):
        label = f"**{name}:**"
        template = next(line for line in lines if line.startswith(label))
        comment = template[template.index("<!--"):] if "<!--" in template else ""
        filled.append(f"{label} {value}  {comment}".rstrip())
    return "\n".join(filled) + "\n\n"


class TestParseExpectation(unittest.TestCase):
    def test_new_spellings(self):
        cases = {
            "# MUST be 0": (None, 0),
            "# MUST be >= 2": (">=", 2),
            "# expect: 3 hits": (None, 3),
            "# expect: >= 1": (">=", 1),
        }
        for note, (comparator, value) in cases.items():
            with self.subTest(note=note):
                parsed = _parse_expectation(note)
                self.assertIsNotNone(parsed, note)
                self.assertEqual((parsed.comparator, parsed.value), (comparator, value))

    def test_old_spellings_unchanged(self):
        cases = {
            "# expect 0": (None, 0),
            "# expect >=1": (">=", 1),
            "# pre-edit: 3 → expect 4": (None, 4),
            "# >=2": (">=", 2),
            "# 5": (None, 5),
            "# expect ≤ 7": ("<=", 7),
        }
        for note, (comparator, value) in cases.items():
            with self.subTest(note=note):
                parsed = _parse_expectation(note)
                self.assertEqual((parsed.comparator, parsed.value), (comparator, value))

    def test_prose_stays_unparsed(self):
        for note in ("# owner: runner", "# the value must be measured", "# expected none"):
            with self.subTest(note=note):
                self.assertIsNone(_parse_expectation(note))


class TestCheck67PasteReady(unittest.TestCase):
    def _lint(self, text, execute=True, crlf=False):
        with tempfile.TemporaryDirectory() as tmp:
            _write(tmp, text, crlf=crlf)
            return lint_plan(Path(tmp), execute=execute)

    def test_class1_two_line_guard_is_error_counting_five(self):
        found = _of(self._lint(_task_text(after=[CLASS1_GATE], preamble=_paste_ready(
            "db/orders.sql", TWO_LINE_GUARDS))), 67)
        self.assertEqual([f["severity"] for f in found], ["ERROR"], found)
        self.assertIn("counts 5", found[0]["message"])

    def test_class1_one_line_guard_gives_no_finding(self):
        found = _of(self._lint(_task_text(after=[CLASS1_GATE], preamble=_paste_ready(
            "db/orders.sql", ONE_LINE_GUARDS))), 67)
        self.assertEqual(found, [])

    def test_crlf_task_file_still_errors(self):
        found = _of(self._lint(_task_text(after=[CLASS1_GATE], preamble=_paste_ready(
            "db/orders.sql", TWO_LINE_GUARDS)), crlf=True), 67)
        self.assertEqual([f["severity"] for f in found], ["ERROR"], found)
        self.assertIn("counts 5", found[0]["message"])

    def test_suffix_path_pairs(self):
        gate = CLASS1_GATE.replace("db/orders.sql", "src/db/orders.sql")
        found = _of(self._lint(_task_text(after=[gate], preamble=_paste_ready(
            "db/orders.sql", TWO_LINE_GUARDS))), 67)
        self.assertEqual([f["severity"] for f in found], ["ERROR"])

    def test_partial_segment_does_not_pair(self):
        gate = CLASS1_GATE.replace("db/orders.sql", "xdb/orders.sql")
        found = _of(self._lint(_task_text(after=[gate], preamble=_paste_ready(
            "db/orders.sql", TWO_LINE_GUARDS))), 67)
        self.assertEqual(found, [])

    def test_awk_stage_is_uncertain(self):
        # No braces in the awk program: a {...} span marks a template placeholder,
        # and the linter skips a placeholder gate before any check reads it.
        gate = "grep -c 'ALTER' db/orders.sql | awk 'NR==1'   # MUST be 0"
        found = _of(self._lint(_task_text(after=[gate], preamble=_paste_ready(
            "db/orders.sql", TWO_LINE_GUARDS))), 67)
        self.assertEqual([f["severity"] for f in found], ["UNCERTAIN"], found)
        self.assertIn("awk", found[0]["message"])

    def test_unsimulated_flag_is_uncertain(self):
        gate = "grep -cw 'ADD' db/orders.sql   # MUST be 0"
        found = _of(self._lint(_task_text(after=[gate], preamble=_paste_ready(
            "db/orders.sql", TWO_LINE_GUARDS))), 67)
        self.assertEqual([f["severity"] for f in found], ["UNCERTAIN"], found)

    def test_prose_note_and_rg_stage_give_no_finding(self):
        # No parseable expectation, or an rg first stage: nothing to decide, no noise.
        for gate in ("grep -c 'ADD' db/orders.sql   # owner: runner",
                     "grep -n '^ALTER' db/orders.sql   # shows the headings",
                     "grep -c 'ADD' db/orders.sql   # expect: pass",
                     "rg -c 'ADD' db/orders.sql   # MUST be 0"):
            with self.subTest(gate=gate):
                found = _of(self._lint(_task_text(after=[gate], preamble=_paste_ready(
                    "db/orders.sql", TWO_LINE_GUARDS))), 67)
                self.assertEqual(found, [])

    def test_posix_bracket_classes_are_translated(self):
        import warnings

        lines = ["- a", "  - b", "- c"]
        for flag in ("-c", "-cE"):
            with self.subTest(flag=flag), warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter("always")
                result = lint_module._simulate_grep_pipeline(
                    [["grep", flag, "^[[:space:]]*- ", "f.md"]], lines)
                self.assertEqual(result, (3, None))
                self.assertEqual([w for w in caught if issubclass(w.category, FutureWarning)], [])
        count, reason = lint_module._simulate_grep_pipeline(
            [["grep", "-c", "^[[:xdigit:]]", "f.md"]], lines)
        self.assertIsNone(count)
        self.assertIn("xdigit", reason)

    def test_class_outside_a_bracket_and_equivalence_classes_are_uncertain(self):
        lines = ["- a", "  - b", "- c"]
        for pattern in ("[:space:]x", "[[=a=]]", "[[.a.]]"):
            with self.subTest(pattern=pattern):
                count, reason = lint_module._simulate_grep_pipeline(
                    [["grep", "-c", pattern, "f.md"]], lines)
                self.assertIsNone(count, reason)
                self.assertTrue(reason)

    def test_quoted_fence_ends_with_its_callout(self):
        alter = [f"ALTER TABLE app.orders ADD {name} INT NULL;" for name in COLUMNS]
        preamble = (
            "## Execution Steps\n\n> <!-- paste-ready: db/orders.sql -->\n>\n> ```sql\n"
            + "".join(f"> {line}\n" for line in alter[:2])
            + "\nProse that names " + alter[2] + "\n```\n\n"
        )
        gate = "grep -c 'ALTER' db/orders.sql   # MUST be <= 2"
        found = _of(self._lint(_task_text(after=[gate], preamble=preamble)), 67)
        self.assertEqual(found, [])

    def test_gate_counting_wrong_labels_is_paired(self):
        block = ["> WRONG — one", "> WRONG — two"]
        gate = "grep -c '^> WRONG' references/x.md   # expect 1"
        found = _of(self._lint(_task_text(after=[gate], preamble=_paste_ready("references/x.md", block))), 67)
        self.assertEqual([f["severity"] for f in found], ["ERROR"], found)
        self.assertIn("counts 2", found[0]["message"])

    def test_plugin_root_target_pairs(self):
        gate = "grep -c 'ADD' {plugin_root}/references/x.md   # MUST be 0"
        found = _of(self._lint(_task_text(after=[gate], preamble=_paste_ready(
            "{plugin_root}/references/x.md", TWO_LINE_GUARDS))), 67)
        self.assertEqual([f["severity"] for f in found], ["ERROR"], found)

    def test_blockquoted_marker_and_fence_are_read(self):
        body = "".join(f"> {line}\n" for line in TWO_LINE_GUARDS)
        preamble = ("## Execution Steps\n\n> <!-- paste-ready: db/orders.sql -->\n>\n"
                    "> ```sql\n" + body + "> ```\n\n")
        found = _of(self._lint(_task_text(after=[CLASS1_GATE], preamble=preamble)), 67)
        self.assertEqual([f["severity"] for f in found], ["ERROR"], found)

    def test_blockquoted_fence_suppresses_its_markers(self):
        preamble = (
            "## Execution Steps\n\n> ```text\n> <!-- paste-ready: db/orders.sql -->\n> ```\n\n"
            "```sql\n" + "".join(f"{line}\n" for line in TWO_LINE_GUARDS) + "```\n\n"
        )
        found = _of(self._lint(_task_text(after=[CLASS1_GATE], preamble=preamble)), 67)
        self.assertEqual(found, [])

    def test_closing_fence_takes_no_info_string(self):
        alter = [f"ALTER TABLE app.orders ADD {name} INT NULL;" for name in COLUMNS]
        preamble = (
            "## Execution Steps\n\n<!-- paste-ready: db/orders.sql -->\n\n```sql\n"
            + "".join(f"{line}\n" for line in alter[:2]) + "```text\n"
            + "".join(f"{line}\n" for line in alter[2:]) + "```\n\n"
        )
        gate = "grep -c 'ALTER' db/orders.sql   # MUST be <= 3"
        found = _of(self._lint(_task_text(after=[gate], preamble=preamble)), 67)
        self.assertEqual([f["severity"] for f in found], ["ERROR"], found)
        self.assertIn("counts 5", found[0]["message"])

    def test_pre_edit_plus_block_is_warning(self):
        block = ["ALTER TABLE app.orders ADD col_a INT NULL;", "ALTER TABLE app.orders ADD col_b INT NULL;"]
        gate = "grep -c 'ADD' db/orders.sql   # pre-edit: 4 → expect <= 5"
        found = _of(self._lint(_task_text(after=[gate], preamble=_paste_ready("db/orders.sql", block))), 67)
        self.assertEqual([f["severity"] for f in found], ["WARNING"], found)
        self.assertIn("gives 6", found[0]["message"])

    def test_before_gate_is_not_paired(self):
        found = _of(self._lint(_task_text(before=[CLASS1_GATE], preamble=_paste_ready(
            "db/orders.sql", TWO_LINE_GUARDS))), 67)
        self.assertEqual(found, [])

    def test_marker_without_block_is_warning_at_marker_line(self):
        preamble = "## Execution Steps\n\n<!-- paste-ready: db/orders.sql -->\n\nProse, no block.\n\n"
        found = _of(self._lint(_task_text(after=[CLASS1_GATE], preamble=preamble)), 67)
        self.assertEqual([(f["severity"], f["line"]) for f in found], [("WARNING", 5)], found)

    def test_marker_inside_fence_is_ignored(self):
        preamble = (
            "## Execution Steps\n\n```text\n<!-- paste-ready: db/orders.sql -->\n```\n\n"
            "```sql\n" + "".join(f"{line}\n" for line in TWO_LINE_GUARDS) + "```\n\n"
        )
        found = _of(self._lint(_task_text(after=[CLASS1_GATE], preamble=preamble)), 67)
        self.assertEqual(found, [])

    def test_marker_in_inline_code_span_is_ignored(self):
        preamble = (
            "## Execution Steps\n\nWrite `<!-- paste-ready: db/orders.sql -->` above the block.\n\n"
            "```sql\n" + "".join(f"{line}\n" for line in TWO_LINE_GUARDS) + "```\n\n"
        )
        found = _of(self._lint(_task_text(after=[CLASS1_GATE], preamble=preamble)), 67)
        self.assertEqual(found, [])

    def test_marker_mid_sentence_is_ignored(self):
        preamble = (
            "## Execution Steps\n\nPut <!-- paste-ready: db/orders.sql --> before the block.\n\n"
            "```sql\n" + "".join(f"{line}\n" for line in TWO_LINE_GUARDS) + "```\n\n"
        )
        found = _of(self._lint(_task_text(after=[CLASS1_GATE], preamble=preamble)), 67)
        self.assertEqual(found, [])

    def test_gate_in_another_task_file_is_not_paired(self):
        with tempfile.TemporaryDirectory() as tmp:
            _write(tmp, "# Task: Block\n\n" + _paste_ready("db/orders.sql", TWO_LINE_GUARDS))
            _write(tmp, _task_text(after=[CLASS1_GATE]), name="TASK-02-Fixture.md")
            found = _of(lint_plan(Path(tmp)), 67)
        self.assertEqual(found, [])

    def test_non_integer_pre_edit_skips_the_additive_warning(self):
        # A whole-file write marks its gate "pre-edit: replaced", so no sum applies.
        block = ["ALTER TABLE app.orders ADD col_a INT NULL;", "ALTER TABLE app.orders ADD col_b INT NULL;"]
        gate = "grep -c 'ADD' db/orders.sql   # pre-edit: replaced → expect <= 5"
        found = _of(self._lint(_task_text(after=[gate], preamble=_paste_ready("db/orders.sql", block))), 67)
        self.assertEqual(found, [])

    def test_indented_fence_in_numbered_step_strips_indentation(self):
        body = "".join(f"   ALTER TABLE app.orders ADD {name} INT NULL;\n" for name in COLUMNS)
        preamble = (
            "## Execution Steps\n\n1. Append the columns.\n\n"
            "   <!-- paste-ready: db/orders.sql -->\n\n   ```sql\n" + body + "   ```\n\n"
        )
        gate = "grep -c '^ALTER TABLE app' db/orders.sql   # MUST be 0"
        found = _of(self._lint(_task_text(after=[gate], preamble=preamble)), 67)
        self.assertEqual([f["severity"] for f in found], ["ERROR"], found)
        self.assertIn("counts 5", found[0]["message"])

    def test_display_only_and_wrong_lines_are_not_paired(self):
        for gate in ("grep -n 'ADD' db/orders.sql",
                     "grep -c 'ADD' db/orders.sql   # WRONG: MUST be 0"):
            with self.subTest(gate=gate):
                found = _of(self._lint(_task_text(after=[gate], preamble=_paste_ready(
                    "db/orders.sql", TWO_LINE_GUARDS))), 67)
                self.assertEqual(found, [])

    def test_no_execute_keeps_check67(self):
        found = _of(self._lint(_task_text(after=[CLASS1_GATE], preamble=_paste_ready(
            "db/orders.sql", TWO_LINE_GUARDS)), execute=False), 67)
        self.assertEqual([f["severity"] for f in found], ["ERROR"])

    def test_check67_spawns_nothing(self):
        def boom(*args, **kwargs):
            raise AssertionError("Check 67 spawned a process")

        with tempfile.TemporaryDirectory() as tmp:
            _write(tmp, _task_text(after=[CLASS1_GATE], preamble=_paste_ready(
                "db/orders.sql", TWO_LINE_GUARDS)))
            context = LintContext(plan_root=Path(tmp), execute=True, commands=extract_commands(Path(tmp)))
            with patch.object(subprocess, "run", boom), patch.object(subprocess, "Popen", boom):
                found = _check67_gate_rejects_paste_ready_block(context)
        self.assertEqual([f["severity"] for f in found], ["ERROR"])


WRONG_AFTER = [
    "grep -c 'X' notes.md   # owner: runner. pre-edit: 3 → invariant: 2",
    "grep -c 'X' notes.md   # pre-edit: 1 → expect 4",
]
RIGHT_AFTER = [
    "grep -c 'X' notes.md   # owner: runner. pre-edit: 3 → invariant: 3",
    "grep -c 'X' notes.md   # pre-edit: 3 → expect 4",
]
WRONG_BEFORE = ["grep -c 'X' notes.md   # expect: 7"]
RIGHT_BEFORE = ["grep -c 'X' notes.md   # expect: 3"]


class TestCheck66MeasuredValues(unittest.TestCase):
    def _plan(self, tmp, text, task_name="TASK-01-Fixture.md", row_status=None):
        root = Path(tmp)
        task = _write(root, text, name=task_name)
        (task.parent / "notes.md").write_bytes(b"X\nX\nX\n")
        (root / "notes.md").write_bytes(b"X\nX\nX\n")
        if row_status is not None:
            (root / "TST-Master-Plan.md").write_text(
                "# Master Plan\n\n" + TRACKING_HEADER
                + f"| Sprint-01 | Session-01-Beta | {row_status} | - | - |\n",
                encoding="utf-8",
            )
        return root

    def test_three_wrong_values_fire(self):
        with tempfile.TemporaryDirectory() as tmp:
            found = _of(lint_plan(self._plan(tmp, _task_text(WRONG_BEFORE, WRONG_AFTER))), 66)
        self.assertEqual([f["severity"] for f in found], ["ERROR"] * 3, found)
        messages = " | ".join(f["message"] for f in found)
        for stated in ("'invariant: 2'", "'pre-edit: 1'", "the expectation '7'"):
            self.assertIn(stated, messages)

    def test_three_correct_values_are_silent(self):
        with tempfile.TemporaryDirectory() as tmp:
            found = _of(lint_plan(self._plan(tmp, _task_text(RIGHT_BEFORE, RIGHT_AFTER))), 66)
        self.assertEqual(found, [])

    def test_before_baseline_stays_with_check7(self):
        with tempfile.TemporaryDirectory() as tmp:
            findings = lint_plan(self._plan(tmp, _task_text(["grep -c 'X' notes.md   # baseline: 7"])))
        self.assertEqual(_of(findings, 66), [])
        self.assertEqual(len(_of(findings, 7)), 1)

    def test_check7_takes_the_producer_and_session_guards(self):
        task_name = "Sprint-01-Alpha/Session-01-Beta/TST-S01-01-02-Fixture.md"
        for depends, status, expected in (("01", "⏳ NOT STARTED", ["WARNING"]),
                                          ("none", "⏳ NOT STARTED", ["ERROR"]),
                                          ("none", "🔄 IN PROGRESS", [])):
            text = _task_text(["grep -c 'X' notes.md   # baseline: 7"], preamble=f"**Depends On:** {depends}\n\n")
            with self.subTest(depends=depends, status=status), tempfile.TemporaryDirectory() as tmp:
                root = self._plan(tmp, text, task_name=task_name, row_status=status)
                self.assertEqual([f["severity"] for f in _of(lint_plan(root), 7)], expected)

    def test_check7_reads_the_whole_baseline_number(self):
        # notes.md holds 3 matches, so "1,204" is wrong as a whole number and "2.5" is no integer.
        for baseline, expected in (("1,204", 1), ("2.5", 0), ("3", 0)):
            gate = f"grep -c 'X' notes.md   # baseline: {baseline}"
            with self.subTest(baseline=baseline), tempfile.TemporaryDirectory() as tmp:
                found = _of(lint_plan(self._plan(tmp, _task_text([gate]))), 7)
                self.assertEqual(len(found), expected, found)
                if found:
                    self.assertIn("baseline of 1204,", found[0]["message"])

    def test_complete_session_is_silent_and_not_started_fires(self):
        task_name = "Sprint-01-Alpha/Session-01-Beta/TST-S01-01-01-Fixture.md"
        text = _task_text(WRONG_BEFORE, WRONG_AFTER)
        for status, expected in (("✅ COMPLETE", 0), ("⏳ NOT STARTED", 3)):
            with self.subTest(status=status), tempfile.TemporaryDirectory() as tmp:
                root = self._plan(tmp, text, task_name=task_name, row_status=status)
                found = _of(lint_plan(root), 66)
                self.assertEqual(len(found), expected, found)

    def test_non_integer_annotation_is_silent(self):
        after = ["grep -c 'X' notes.md   # pre-edit: no file → expect 4",
                 "grep -c 'X' notes.md   # pre-edit: 2.5 → invariant: the same three lines"]
        with tempfile.TemporaryDirectory() as tmp:
            found = _of(lint_plan(self._plan(tmp, _task_text(after=after))), 66)
        self.assertEqual(found, [])

    def test_refused_command_is_silent_and_keeps_refusal(self):
        with tempfile.TemporaryDirectory() as tmp:
            findings = lint_plan(self._plan(tmp, _task_text(after=["cat notes.md   # pre-edit: 9 → expect 1"])))
        self.assertEqual(_of(findings, 66), [])
        refusals = [f for f in findings if f["check"] is None]
        self.assertEqual([f["severity"] for f in refusals], ["UNCERTAIN"])

    def test_no_execute_silences_check66(self):
        with tempfile.TemporaryDirectory() as tmp:
            found = _of(lint_plan(self._plan(tmp, _task_text(WRONG_BEFORE, WRONG_AFTER)), execute=False), 66)
        self.assertEqual(found, [])

    def test_backslash_pattern_is_compared_on_every_platform(self):
        # A shell reads 3 for both patterns, and the stated 9 contradicts that.
        # The gate fires on the real platform, and with the Windows branch
        # forced on. Forcing the branch off on a Windows runner would only
        # reproduce the defect, so that arm is not asserted.
        for pattern in ("X\\|Y", "^\\(X\\|Y\\)$"):
            gate = f"grep -c '{pattern}' notes.md   # pre-edit: 9 → expect 4"
            for windows in (lint_module._on_windows(), True):
                with self.subTest(pattern=pattern, windows=windows), \
                        tempfile.TemporaryDirectory() as tmp, \
                        patch.object(lint_module, "_on_windows", return_value=windows):
                    found = _of(lint_plan(self._plan(tmp, _task_text(after=[gate]))), 66)
                    self.assertEqual(len(found), 1, found)
                    self.assertIn("measures 3", found[0]["message"])

    def test_right_value_with_a_backslash_pattern_is_silent(self):
        # The executor reads 3, as a shell does. Before the executor ran MSYS
        # tools with noglob, a Windows run read 0 here and reported an ERROR.
        gate = "grep -c '^\\(X\\|Y\\)$' notes.md   # pre-edit: 3 → expect 4"
        with tempfile.TemporaryDirectory() as tmp:
            found = _of(lint_plan(self._plan(tmp, _task_text(after=[gate]))), 66)
        self.assertEqual(found, [])

    def test_session_status_decides_the_comparison(self):
        # Only a NOT STARTED session holds the pre-task tree, so only it compares.
        task_name = "Sprint-01-Alpha/Session-01-Beta/TST-S01-01-01-Fixture.md"
        text = _task_text(WRONG_BEFORE, WRONG_AFTER)
        for status, expected in (("🔄 IN PROGRESS", 0), ("🚫 BLOCKED", 0), ("⏳ NOT STARTED", 3)):
            with self.subTest(status=status), tempfile.TemporaryDirectory() as tmp:
                root = self._plan(tmp, text, task_name=task_name, row_status=status)
                self.assertEqual(len(_of(lint_plan(root), 66)), expected)

    def test_any_producer_lowers_every_kind_to_warning(self):
        # A producer may edit the target before this task runs, so every stated
        # value may project its edits. No producer keeps ERROR.
        task_name = "Sprint-01-Alpha/Session-01-Beta/TST-S01-01-02-Fixture.md"
        invariant_gate = ["grep -c 'X' notes.md   # owner: runner. pre-edit: 3 → invariant: 2"]
        cases = (
            ("01", WRONG_BEFORE, [], ["WARNING"]),
            ("cross-sprint: TST-S00-01-04", [], invariant_gate, ["WARNING"]),
            ("01 (writes notes.md)", WRONG_BEFORE, WRONG_AFTER, ["WARNING"] * 3),
            ("cross-session: TST-S01-02-01", WRONG_BEFORE, WRONG_AFTER, ["WARNING"] * 3),
            ("none", WRONG_BEFORE, WRONG_AFTER, ["ERROR"] * 3),
            ("-", WRONG_BEFORE, WRONG_AFTER, ["ERROR"] * 3),
            # Real no-producer forms with extra words keep ERROR.
            ("none (first dispatch of the session)", WRONG_BEFORE, WRONG_AFTER, ["ERROR"] * 3),
            ("- (reads `Outputs/x.md`, which the plan already holds)", WRONG_BEFORE, WRONG_AFTER,
             ["ERROR"] * 3),
            ("- <!-- a task number such as 01, or cross-sprint: TST-S00-01-04 -->", WRONG_BEFORE,
             WRONG_AFTER, ["ERROR"] * 3),
            # A separator inside a parenthesis does not split the entry.
            ("- (parallel-safe; batch member alongside 01, 02, 04)", WRONG_BEFORE, WRONG_AFTER,
             ["ERROR"] * 3),
            ("- (reads x, 01 output)", WRONG_BEFORE, WRONG_AFTER, ["ERROR"] * 3),
            ("01, 02 (writes Y)", WRONG_BEFORE, [], ["WARNING"]),
            ("01 (writes X)", WRONG_BEFORE, [], ["WARNING"]),
            ("cross-sprint: BGD-S01-01-04", WRONG_BEFORE, [], ["WARNING"]),
        )
        for depends, before, after, expected in cases:
            text = _task_text(before, after, preamble=f"**Depends On:** {depends}\n\n")
            with self.subTest(depends=depends), tempfile.TemporaryDirectory() as tmp:
                root = self._plan(tmp, text, task_name=task_name, row_status="⏳ NOT STARTED")
                found = _of(lint_plan(root), 66)
                self.assertEqual(sorted(f["severity"] for f in found), expected, found)

    SESSION = "Sprint-01-Alpha/Session-02-Gamma/"

    def _severities(self, depends, producers, gates=None, extra=None, task_output="`Outputs/report.md`"):
        """Check 66 severities for task 03 of session S01-02. ``producers`` maps
        a task id to its ``(depends, output)`` pair."""
        gates = gates or ["grep -c 'X' notes.md   # pre-edit: 9 → expect 4"]
        with tempfile.TemporaryDirectory() as tmp:
            text = _task_text(after=gates, preamble=_header("TST-S01-02-03", depends, task_output))
            root = self._plan(tmp, text, task_name=f"{self.SESSION}TST-S01-02-03-Sonnet-Reader.md")
            for task_id, (needs, output) in producers.items():
                sprint_session = self.SESSION if task_id.startswith("TST-S01-02-") else (
                    "Sprint-01-Alpha/Session-01-Beta/")
                _write(root, "# Task: Producer\n\n" + _header(task_id, needs, output),
                       name=f"{sprint_session}{task_id}-Sonnet-Writer.md")
            for name, content in (extra or {}).items():
                _write(root, content, name=name)
            return sorted(f["severity"] for f in _of(lint_plan(root), 66))

    def test_only_a_producer_that_writes_the_target_lowers_to_warning(self):
        cases = {
            "`notes.md`": ["WARNING"],
            "`other.md`": ["ERROR"],
            "`Outputs/TST-report.md`": ["ERROR"],
            "none": ["ERROR"],
            # A bare name reads as a file at a root, not as a suffix of the target.
            "`otes.md`": ["ERROR"],
            "`other.md`, `notes.md`": ["WARNING"],
            "`{project_root}/notes.md`": ["WARNING"],
        }
        for output, expected in cases.items():
            with self.subTest(output=output):
                self.assertEqual(self._severities("01", {"TST-S01-02-01": ("-", output)}), expected)

    def test_the_producer_in_a_saved_plan_is_found_with_and_without_its_master_plan(self):
        """A path into a saved plan reads that plan, also where the plan around it has a task of the same number."""
        gate = ["grep -c 'X' notes.md   # pre-edit: 9 → expect 4"]
        for has_master in (True, False):
            for output, expected in (("`notes.md`", ["WARNING"]), ("`other.md`", ["ERROR"])):
                with self.subTest(has_master=has_master, output=output), tempfile.TemporaryDirectory() as tmp:
                    outer = Path(tmp)
                    _write(outer, "# Master Plan\n", name="TST-Master-Plan.md")
                    _write(outer, "# Task: Other\n\n" + _header("TST-S01-02-01", "-", "`other.md`" if "notes" in output else "`notes.md`"),
                           name=f"{self.SESSION}TST-S01-02-01-Sonnet-Writer.md")
                    saved = outer / self.SESSION / "Outputs" / "saved"
                    self._plan(saved, _task_text(after=gate, preamble=_header("TST-S01-02-03", "01, cross-session: TST-S01-01-01", "`Outputs/report.md`")),
                               task_name=f"{self.SESSION}TST-S01-02-03-Sonnet-Reader.md")
                    _write(saved, "# Task: Producer\n\n" + _header("TST-S01-02-01", "-", output), name=f"{self.SESSION}TST-S01-02-01-Sonnet-Writer.md")
                    _write(saved, "# Task: Early\n\n" + _header("TST-S01-01-01", "-", "`other.md`"), name="Sprint-01-Alpha/Session-01-Beta/TST-S01-01-01-Sonnet-Early.md")
                    if has_master:
                        _write(saved, "# Master Plan\n", name="TST-Master-Plan.md")
                    self.assertEqual([f["severity"] for f in _of(lint_plan(saved), 66)], expected)
                    self.assertEqual(_of(lint_plan(outer), 66), [])

    def test_a_comment_on_the_output_line_writes_nothing(self):
        producers = {"TST-S01-02-01": ("-", "`other.md`  <!-- not `notes.md` -->")}
        self.assertEqual(self._severities("01", producers), ["ERROR"])

    def test_a_chain_reaches_the_writer(self):
        producers = {
            "TST-S01-02-02": ("01", "`other.md`"),
            "TST-S01-02-01": ("cross-session: TST-S01-01-01", "`Outputs/mid.md`"),
            "TST-S01-01-01": ("-", "`notes.md`"),
        }
        self.assertEqual(self._severities("02", producers), ["WARNING"])
        producers["TST-S01-01-01"] = ("-", "`other.md`")
        self.assertEqual(self._severities("02", producers), ["ERROR"])

    def test_an_unresolved_entry_up_the_chain_is_a_warning(self):
        producers = {"TST-S01-02-01": ("cross-sprint: TST-S00-01-04", "`other.md`")}
        self.assertEqual(self._severities("01", producers), ["WARNING"])
        for depends in ("04", "cross-session: TST-S01-01"):
            with self.subTest(depends=depends):
                self.assertEqual(self._severities(depends, {}), ["WARNING"])

    def test_a_dependency_cycle_ends(self):
        producers = {
            "TST-S01-02-01": ("02", "`other.md`"),
            "TST-S01-02-02": ("01", "`other.md`"),
        }
        self.assertEqual(self._severities("01", producers), ["ERROR"])

    def test_each_read_shape_is_matched_against_the_output(self):
        producers = {"TST-S01-02-01": ("-", "`data/items.md`")}
        extra = {"data/items.md": "X\n", "data/pattern.txt": "X\n"}
        gates = (
            "grep -c -e 'X' data/items.md",
            "grep -rc 'X' data",
            "grep -c -f data/items.md notes.md",
            "wc -l data/items.md",
            "ls data",
            "Grep pattern='X' path='data/items.md' output_mode='count'",
            "Glob pattern='*.md' path='data'",
        )
        for gate in gates:
            with self.subTest(gate=gate):
                found = self._severities(
                    "01", producers, gates=[f"{gate}   # pre-edit: 9 → expect 4"], extra=extra)
                self.assertEqual(found, ["WARNING"])
        # A file the producer does not write, beside the one it does.
        gate = "grep -c 'X' data/pattern.txt   # pre-edit: 9 → expect 4"
        self.assertEqual(self._severities("01", producers, gates=[gate], extra=extra), ["ERROR"])

    def test_output_path_spellings(self):
        gate = ["grep -c 'X' pkg/scripts/tool.py   # pre-edit: 9 → expect 4"]
        extra = {"pkg/scripts/tool.py": "X\n"}
        for output in ("`scripts/tool.py`", "`pkg/`", "`pkg/scripts/`"):
            with self.subTest(output=output):
                producers = {"TST-S01-02-01": ("-", output)}
                self.assertEqual(self._severities("01", producers, gates=gate, extra=extra), ["WARNING"])
        # An ``Outputs/`` path belongs to the producer's session folder.
        report = f"{self.SESSION}Outputs/census.md"
        gate = [f"grep -c 'X' {report}   # pre-edit: 9 → expect 4"]
        producers = {"TST-S01-02-01": ("-", "`Outputs/census.md`")}
        self.assertEqual(
            self._severities("01", producers, gates=gate, extra={report: "X\n"}), ["WARNING"])

    def test_a_folder_or_wildcard_output_covers_what_it_holds(self):
        gate = ["grep -c 'X' pkg/scripts/tool.py   # pre-edit: 9 → expect 4"]
        extra = {"pkg/scripts/tool.py": "X\n"}
        cases = {
            "`pkg/scripts`": ["WARNING"],
            "`pkg/scripts/*.py`": ["WARNING"],
            "`pkg/**/{name}.py`": ["WARNING"],
            "`scripts/*.py`": ["WARNING"],
            # A folder that only says where the bare name goes.
            "`pkg/scripts/`, `tool.py`": ["WARNING"],
            "`pkg/scripts/*.md`": ["ERROR"],
            "`pkg/other/`, `tool.py`": ["ERROR"],
        }
        for output, expected in cases.items():
            with self.subTest(output=output):
                producers = {"TST-S01-02-01": ("-", output)}
                self.assertEqual(self._severities("01", producers, gates=gate, extra=extra), expected)

    def test_a_folder_read_counts_only_the_names_its_filter_takes(self):
        extra = {"data/items.md": "X\n"}
        cases = (
            ("Glob pattern='*.md' path='data'", "`data/new.txt`", ["ERROR"]),
            ("Glob pattern='*.md' path='data'", "`data/new.md`", ["WARNING"]),
            ("Grep pattern='X' path='data' glob='*.md' output_mode='count'", "`data/new.txt`", ["ERROR"]),
            ("grep -rc --include='*.md' 'X' data", "`data/new.txt`", ["ERROR"]),
            ("grep -rc --include='*.md' 'X' data", "`data/new.md`", ["WARNING"]),
        )
        for gate, output, expected in cases:
            with self.subTest(gate=gate, output=output):
                producers = {"TST-S01-02-01": ("-", output)}
                found = self._severities(
                    "01", producers, gates=[f"{gate}   # pre-edit: 9 → expect 4"], extra=extra)
                self.assertEqual(found, expected)

    def test_prose_after_a_task_number_still_resolves(self):
        for depends in ("01: adds the schema", "01 - schema work", "Task 01 — schema"):
            with self.subTest(depends=depends):
                producers = {"TST-S01-02-01": ("-", "`other.md`")}
                self.assertEqual(self._severities(depends, producers), ["ERROR"])
                producers = {"TST-S01-02-01": ("-", "`notes.md`")}
                self.assertEqual(self._severities(depends, producers), ["WARNING"])

    def test_no_backslash_still_fires_on_windows(self):
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(lint_module, "_on_windows", return_value=True):
            found = _of(lint_plan(self._plan(tmp, _task_text(WRONG_BEFORE, WRONG_AFTER))), 66)
        self.assertEqual(len(found), 3, found)

    def test_thousands_separator_reads_whole_number(self):
        self.assertEqual(lint_module._stated_pre_edit("# pre-edit: 89,787 bytes"), 89787)
        self.assertIsNone(lint_module._stated_pre_edit("# pre-edit: 2.5"))
        self.assertIsNone(lint_module._stated_invariant("# invariant: the same three lines"))


class TestDeclaredBase(unittest.TestCase):
    """A gate runs from its block's declared working directory, and every check
    that reads the gate's target reads it from that same folder."""

    TASK = "planwise/Plans/P/Exec-P/Sprint-01-A/Session-01-B/TST-S01-01-01-Fixture.md"
    COUNT_GATE = (
        'grep -cE "public (string|int|long) (Level|RetentionDays)\\b" src/config.cs'
        "   # pre-edit: 0 → expect 6"
    )

    def _lint(self, tmp, gates, declared: str | None = ".", output=None, line_end=b"\n", tail=""):
        repo = Path(tmp)
        (repo / ".git").mkdir()
        (repo / "src").mkdir()
        (repo / "docs").mkdir()
        (repo / "src" / "config.cs").write_bytes(b"public int Level { get; set; }" + line_end)
        (repo / "docs" / "guide.md").write_bytes(b"Guide\n")
        preamble = f"**Output:** {output}\n\n" if output else ""
        text = _task_text(after=gates, preamble=preamble)
        if declared is not None:
            field = f"## Verification Commands\n\n**Working directory:** `{declared}`\n\n"
            text = text.replace("## Verification Commands\n\n", field)
        _write(repo / "planwise" / "Plans" / "P", text + tail, name=self.TASK.split("/P/", 1)[1])
        return lint_plan(repo / "planwise" / "Plans" / "P")

    def test_repo_relative_gate_runs_from_the_repository_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            found = _of(self._lint(tmp, [self.COUNT_GATE]), 66)
        self.assertEqual([f["severity"] for f in found], ["ERROR"], found)
        self.assertIn("measures 1", found[0]["message"])

    def test_named_folder_is_the_base(self):
        with tempfile.TemporaryDirectory() as tmp:
            gate = "grep -c 'Level' config.cs   # pre-edit: 0 → expect 2"
            found = _of(self._lint(tmp, [gate], declared="src"), 66)
        self.assertEqual(len(found), 1, found)
        self.assertIn("measures 1", found[0]["message"])

    def test_no_field_keeps_the_plan_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            found = _of(self._lint(tmp, [self.COUNT_GATE], declared=None), 66)
        self.assertEqual(found, [])

    def test_unresolved_base_keeps_the_plan_root(self):
        # The plan root is two folders above the repository's src/ file.
        for declared in ("no/such/folder", "{dir}"):
            with self.subTest(declared=declared), tempfile.TemporaryDirectory() as tmp:
                gate = "grep -c 'public' ../../../src/config.cs   # pre-edit: 0 → expect 2"
                found = _of(self._lint(tmp, [gate], declared=declared), 66)
                self.assertEqual(len(found), 1, found)

    def test_target_check_reads_the_file_the_gate_reads(self):
        # Check 9 reports ERROR only when it can read the CRLF target. ``-U`` keeps the
        # carriage return for Git Bash grep too, so the check applies on every host.
        with tempfile.TemporaryDirectory() as tmp:
            gate = "grep -cU '}$' src/config.cs   # expect 1"
            found = _of(self._lint(tmp, [gate], line_end=b"\r\n"), 9)
        self.assertEqual([f["severity"] for f in found], ["ERROR"], found)

    def test_sweep_over_a_folder_without_the_new_files_is_silent(self):
        with tempfile.TemporaryDirectory() as tmp:
            gate = "grep -rn 'Level' docs/   # expect 0"
            found = _of(self._lint(tmp, [gate], output="`src/new.cs` (new)"), 4)
        self.assertEqual(found, [])

    def test_sweep_over_a_folder_above_the_task_does_not_read_a_repo_path_as_its_own(self):
        with tempfile.TemporaryDirectory() as tmp:
            gate = "grep -rn 'Level' planwise/   # expect 0"
            found = _of(self._lint(tmp, [gate], output="`src/new.cs` (new)"), 4)
        self.assertEqual(found, [])

    def test_sweep_over_a_folder_holding_the_tasks_outputs_fires(self):
        with tempfile.TemporaryDirectory() as tmp:
            gate = "grep -rn 'Level' planwise/   # expect 0"
            found = _of(self._lint(tmp, [gate], output="`Outputs/report.md` (new)"), 4)
        self.assertEqual(len(found), 1, found)

    def test_plugin_root_output_is_read_as_the_gate_target_is(self):
        with tempfile.TemporaryDirectory() as tmp:
            gate = "grep -rn 'Level' {plugin_root}/references/   # expect 0"
            found = _of(self._lint(tmp, [gate], output="`{plugin_root}/references/new.md` (new)"), 4)
        self.assertEqual(len(found), 1, found)

    def test_output_folder_that_holds_the_target_fires(self):
        with tempfile.TemporaryDirectory() as tmp:
            gate = "grep -rn 'Guide' docs/   # expect 0"
            found = _of(self._lint(tmp, [gate], output="`docs/` (new)"), 4)
        self.assertEqual(len(found), 1, found)

    def test_unresolved_folder_is_reported_without_a_path_to_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            gate = "grep -c 'public' config.cs   # expect 1"
            found = _of(self._lint(tmp, [gate], declared="srcc"), 34)
        self.assertEqual([f["severity"] for f in found], ["UNCERTAIN"], found)

    def test_each_section_runs_from_its_own_folder(self):
        second = (
            "\n## Verification Commands\n\n**Working directory:** `docs`\n\n"
            "> [!verify] Before / After Commands\n"
            + _fence(["grep -c 'Guide' guide.md   # pre-edit: 0 → expect 2"], "After")
        )
        with tempfile.TemporaryDirectory() as tmp:
            first = "grep -c 'Level' config.cs   # pre-edit: 0 → expect 2"
            found = _of(self._lint(tmp, [first], declared="src", tail=second), 66)
        self.assertEqual(len(found), 2, found)

    def test_sweep_over_the_new_files_fires(self):
        for target in ("src/", "."):
            with self.subTest(target=target), tempfile.TemporaryDirectory() as tmp:
                gate = f"grep -rn 'Level' {target}   # expect 0"
                found = _of(self._lint(tmp, [gate], output="`src/new.cs` (new)"), 4)
                self.assertEqual([f["severity"] for f in found], ["ERROR"], found)


class TestCheck1SessionState(unittest.TestCase):
    """Check 1 reads the live tree as the pre-edit state, so it runs only in a
    session the Master Plan marks NOT STARTED or does not track."""

    TASK = "Sprint-01-Alpha/Session-01-Beta/TST-S01-01-01-Fixture.md"
    # notes.md holds three X lines, so this After gate already passes.
    VACUOUS = "grep -c 'X' notes.md   # expect 3"

    # The same plan shape the Check 66 cases build.
    _plan = TestCheck66MeasuredValues._plan

    def _check1(self, row_status):
        with tempfile.TemporaryDirectory() as tmp:
            text = _task_text(after=[self.VACUOUS])
            root = self._plan(tmp, text, task_name=self.TASK, row_status=row_status)
            return _of(lint_plan(root), 1)

    def test_begun_session_is_silent(self):
        for status in ("✅ COMPLETE", "🔄 IN PROGRESS", "🚫 BLOCKED"):
            with self.subTest(status=status):
                self.assertEqual(self._check1(status), [])

    def test_not_started_session_fires(self):
        found = self._check1("⏳ NOT STARTED")
        self.assertEqual([f["severity"] for f in found], ["ERROR"], found)

    def test_untracked_session_fires(self):
        # No Master Plan records a state, so the live tree is still compared.
        found = self._check1(None)
        self.assertEqual([f["severity"] for f in found], ["ERROR"], found)


class TestExecutorArgvReachesTheTool(unittest.TestCase):
    """``run_command`` must hand grep the pattern a shell would hand it.

    On Windows the allowed tools other than git are MSYS programs. Started
    from an argument list, an MSYS program expands a glob against the working
    directory and drops the backslashes of an argument that holds a glob
    character. The three real-grep tests below read wrong values on Windows
    without ``noglob``: 0 for the bracket pattern, 0 for the star pattern and
    a count for the bare class. They pass on every platform with it.
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        (self.root / "log.txt").write_bytes(
            b"[ERROR] a\n[INFO] b\n[WARN] c\nstar*char\nstarchar\nplain\n")
        # Decoys: a glob pass would turn 'star*char' and '[:space:]' into these names.
        (self.root / "starXchar").write_bytes(b"decoy\n")
        (self.root / "a").write_bytes(b"decoy\n")

    def _grep(self, *argv):
        result = lint_module.run_command(["grep", *argv, "log.txt"], cwd=self.root)
        self.assertTrue(result["executed"], result)
        return result["returncode"], result["stdout"].strip(), result["stderr"].strip()

    def test_backslash_pattern_counts_what_a_shell_counts(self):
        self.assertEqual(self._grep("-cE", r"^\[(ERROR|INFO)\]")[:2], (0, "2"))
        self.assertEqual(self._grep("-c", r"\[")[:2], (0, "3"))

    def test_glob_shaped_pattern_is_not_expanded(self):
        # As a glob, 'star*char' names the decoy file. As a pattern it matches 'starchar'.
        self.assertEqual(self._grep("-c", "star*char")[:2], (0, "1"))

    def test_bare_class_reaches_grep_and_is_rejected(self):
        code, _out, err = self._grep("-c", "[:space:]")
        self.assertEqual(code, 2)
        self.assertIn("character class syntax", err)

    def _captured_env(self, windows, argv):
        seen = {}

        def fake_run(run_argv, **kwargs):
            seen.update(kwargs)
            return subprocess.CompletedProcess(run_argv, 0, "0\n", "")

        with patch.object(lint_module, "_on_windows", return_value=windows), \
                patch.object(lint_module.subprocess, "run", side_effect=fake_run):
            lint_module.run_command(argv, cwd=self.root)
        return seen

    def test_windows_branch_adds_noglob_and_keeps_an_existing_value(self):
        cases = ((None, "noglob"), ("winsymlinks:native", "winsymlinks:native noglob"), ("noglob", "noglob"))
        for existing, expected in cases:
            with self.subTest(existing=existing):
                env = {k: v for k, v in os.environ.items() if k != "MSYS"}
                if existing is not None:
                    env["MSYS"] = existing
                with patch.dict(os.environ, env, clear=True):
                    seen = self._captured_env(True, ["grep", "-c", "x", "log.txt"])
                self.assertEqual(seen["env"]["MSYS"], expected)

    def test_other_platforms_pass_no_environment(self):
        seen = self._captured_env(False, ["grep", "-c", "x", "log.txt"])
        self.assertIsNone(seen["env"])

    def test_git_does_not_take_the_msys_branch(self):
        with patch.object(lint_module, "_msys_noglob_env", side_effect=AssertionError("called")), \
                patch.object(lint_module, "_msys_argv_refusal", side_effect=AssertionError("called")):
            seen = self._captured_env(True, ["git", "-C", str(self.root), "status", "--porcelain"])
        self.assertIn("env", seen)

    def test_windows_branch_refuses_what_noglob_cannot_protect(self):
        for token in ("it's", '"key"', "@resp.txt"):
            with self.subTest(token=token), \
                    patch.object(lint_module, "_on_windows", return_value=True), \
                    patch.object(lint_module.subprocess, "run") as run:
                result = lint_module.run_command(["grep", "-c", token, "log.txt"], cwd=self.root)
                self.assertFalse(result["executed"])
                self.assertEqual(result["disposition"], "UNCERTAIN")
                self.assertIn(repr(token), result["reason"])
                run.assert_not_called()

    def test_other_platforms_run_a_quoted_argument(self):
        for token in ("it's", '"key"', "@resp.txt"):
            with self.subTest(token=token):
                seen = self._captured_env(False, ["grep", "-c", token, "log.txt"])
                self.assertIn("env", seen)


class TestGrepDigitEscape(unittest.TestCase):
    """grep has no digit class outside ``-P``: it reads ``\\d`` as the letter d."""

    LINES = ("disk full", "digits123here", "none", "end")

    def test_backslash_d_is_the_letter_without_perl(self):
        for extended in (False, True):
            with self.subTest(extended=extended):
                regex = lint_module._compile_grep_pattern(r"\d", extended)
                self.assertIsNotNone(regex.search("disk"))
                self.assertIsNone(regex.search("123"))
                upper = lint_module._compile_grep_pattern(r"\D", extended)
                self.assertIsNotNone(upper.search("D"))
                self.assertIsNone(upper.search("abc"))

    def test_perl_mode_keeps_the_digit_class(self):
        regex = lint_module._compile_grep_pattern(r"\d", False, perl=True)
        self.assertIsNotNone(regex.search("123"))
        self.assertIsNone(regex.search("disk"))

    def test_escaped_backslash_and_bracket_are_left_alone(self):
        rewrite = lint_module._grep_digit_escape_as_letter
        self.assertEqual(rewrite(r"a\\d"), r"a\\d")
        self.assertEqual(rewrite(r"[\d]x\d\D"), r"[\d]xdD")
        self.assertEqual(rewrite(r"\.\[\d"), r"\.\[d")

    def test_perl_flag_is_read_from_option_letters_only(self):
        self.assertTrue(lint_module._has_perl_flag(["grep", "-cP", "x", "f"]))
        self.assertTrue(lint_module._has_perl_flag(["grep", "--perl-regexp", "x", "f"]))
        self.assertFalse(lint_module._has_perl_flag(["grep", "-c", "-e", "P", "f"]))
        self.assertFalse(lint_module._has_perl_flag(["grep", "-c", "P", "f"]))

    def test_simulation_agrees_with_real_grep(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "f.txt").write_bytes(("\n".join(self.LINES) + "\n").encode("utf-8"))
            for flags in ("-c", "-cE"):
                with self.subTest(flags=flags):
                    simulated = lint_module._simulate_grep_pipeline(
                        [["grep", flags, r"\d", "f.txt"]], list(self.LINES))
                    real = lint_module.run_command(["grep", flags, r"\d", "f.txt"], cwd=tmp)
                    self.assertEqual(simulated, (3, None))
                    self.assertEqual(real["stdout"].strip(), "3", real)


class TestCliForm(unittest.TestCase):
    """The linter runs as ``__main__``: both checks must work from the CLI."""

    def _run(self, root, *flags):
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8")
        return subprocess.run(
            [sys.executable, "-B", str(SCRIPTS / "lint_verification_gates.py"), str(root), *flags],
            capture_output=True, env=env, check=False,
        )

    def test_cli_reports_both_checks(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(root, _task_text(WRONG_BEFORE, [CLASS1_GATE], preamble=_paste_ready(
                "db/orders.sql", TWO_LINE_GUARDS)))
            (root / "notes.md").write_bytes(b"X\nX\nX\n")
            result = self._run(root)
        stdout = result.stdout.decode("utf-8")
        self.assertIn("[ERROR] Check 66", stdout, result.stderr.decode("utf-8"))
        self.assertIn("[ERROR] Check 67", stdout)
        self.assertEqual(result.returncode, lint_module.EXIT_ERROR_PRESENT)

    def test_checks_filter_restricts_lines_counts_and_exit_code(self):
        # Check 66 is a WARNING here (its producer resolves to no task file) and
        # Check 67 is an ERROR. ``cat`` adds a refusal.
        text = _task_text(
            WRONG_BEFORE, [CLASS1_GATE, "cat notes.md   # expect 1"],
            preamble="**Depends On:** 01\n\n" + _paste_ready("db/orders.sql", TWO_LINE_GUARDS))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(root, text)
            (root / "notes.md").write_bytes(b"X\nX\nX\n")
            everything = self._run(root)
            only_66 = self._run(root, "--checks", "66")
            both = self._run(root, "--checks", "66,67")
            none = self._run(root, "--checks", "1")
        self.assertIn("Refusal", everything.stdout.decode("utf-8"))
        lines = only_66.stdout.decode("utf-8").splitlines()
        self.assertEqual(lines[2], "Findings by check: Check 66 WARNING 1", lines)
        self.assertEqual(
            [line.split(":")[0] for line in lines if line.startswith("[")], ["[WARNING] Check 66"])
        self.assertFalse([line for line in lines if "Refusal" in line or "Check 67" in line], lines)
        self.assertEqual(only_66.returncode, lint_module.EXIT_ADVISORY_ONLY)
        self.assertEqual(
            both.stdout.decode("utf-8").splitlines()[2],
            "Findings by check: Check 66 WARNING 1, Check 67 ERROR 1")
        self.assertEqual(both.returncode, lint_module.EXIT_ERROR_PRESENT)
        self.assertIn("No findings.", none.stdout.decode("utf-8"))
        self.assertEqual(none.returncode, lint_module.EXIT_NO_FINDINGS)

    def test_checks_filter_rejects_a_number_no_check_carries(self):
        for value in ("999", "66,x", ""):
            with self.subTest(value=value), tempfile.TemporaryDirectory() as tmp:
                result = self._run(Path(tmp), "--checks", value)
                self.assertEqual(result.returncode, 2)
                self.assertIn("comma-separated list of check numbers", result.stderr.decode("utf-8"))
                self.assertEqual(result.stdout, b"")

    def test_every_registered_check_names_its_number(self):
        for check in lint_module.CHECK_REGISTRY:
            with self.subTest(check=check.__name__):
                self.assertRegex(check.__name__, r"^_check[0-9]+_")


if __name__ == "__main__":
    unittest.main()
