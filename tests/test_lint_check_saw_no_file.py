"""Tests for Check 88, the warning on a gate whose file set is empty."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

from lint_verification_gates import lint_plan

TASK = "Sprint-01-Alpha/Session-01-Beta/TASK-01-Fixture.md"
OTHER_TASK = "Sprint-01-Alpha/Session-01-Beta/TASK-02-Fixture.md"
TRACKING = (
    "# Master Plan\n\n## Session Completion Tracking\n\n"
    "| Sprint | Session | Status | Summary File | Completed |\n"
    "|--------|---------|--------|--------------|-----------|\n"
)
NOTE = "   # pre-edit: 0 → expect 0"
CONTROLLED = NOTE + "; control (pattern='Foo' path='top/parent'): 2"
NATIVE = "Grep pattern='Foo' path='top' glob='{A,B}/*.cs' output_mode='count'"


def _task(gates, output=None):
    text = "# Task: Fixture\n\n"
    if output is not None:
        text += f"**Output:** {output}\n\n"
    text += "## Verification Commands\n\n> [!verify] Before / After Commands\n"
    text += "> **After:** *(runner)*\n> ```bash\n"
    text += "".join(f"> {gate}\n" for gate in gates)
    return text + "> ```\n"


class TestCheck88(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "plan"
        for name in ("A", "B"):
            self._write(f"top/parent/{name}/{name}.cs", "class Foo {}\n")

    def _write(self, relative, text):
        target = self.root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")

    def _findings(self, *gates, output=None, execute=True):
        self._write(TASK, _task(gates))
        if output is not None:
            self._write(OTHER_TASK, _task([], output=output))
        return [f for f in lint_plan(self.root, execute=execute) if f["check"] == 88]

    def test_a_path_one_level_high_warns(self):
        found = self._findings(NATIVE + CONTROLLED)
        self.assertEqual([f["severity"] for f in found], ["WARNING"], found)
        self.assertIn("admit no file", found[0]["message"])

    def test_a_gate_that_reads_the_files_is_silent(self):
        for gate in (
            NATIVE.replace("path='top'", "path='top/parent'"),
            NATIVE.replace("glob='{A,B}", "glob='**/{A,B}"),
        ):
            with self.subTest(gate=gate):
                self.assertEqual(self._findings(gate + CONTROLLED), [])

    def test_a_refused_grep_call_still_warns(self):
        self.assertEqual(len(self._findings(NATIVE + " -o=true" + CONTROLLED)), 1)

    def test_a_shell_include_glob_with_a_slash_warns_and_says_so(self):
        found = self._findings("grep -rc Foo --include='{A,B}/*.cs' top" + NOTE)
        self.assertEqual(len(found), 1, found)
        self.assertIn("--include={A,B}/*.cs", found[0]["message"])

    def test_commands_that_read_files_or_are_no_grep_are_silent(self):
        for gate in (
            "grep -rc Foo --include='*.cs' top",
            "python x.py --exclude .claude/rules/",
            "cat top/parent/A/A.cs | grep -c Foo",
            "grep -c Foo",
            "grep -c Foo top/parent/{A,B}/*.cs",
            "grep -c 2>/dev/null Foo top/parent/A/A.cs",
        ):
            with self.subTest(gate=gate):
                self.assertEqual(self._findings(gate + NOTE), [])

    def test_a_pipe_or_a_redirected_input_does_not_hide_the_operand(self):
        for gate in (
            "grep -c Foo top/parent/A/A.cs|wc -l",
            "grep -c Foo - < top/parent/A/A.cs",
        ):
            with self.subTest(gate=gate):
                self.assertEqual(self._findings(gate + NOTE), [])
        self.assertEqual(len(self._findings("grep -c Foo top/absent.cs|wc -l" + NOTE)), 1)

    def test_an_operand_that_names_nothing_warns(self):
        self.assertEqual(len(self._findings("grep -c Foo top/absent.cs" + NOTE)), 1)

    def test_an_operand_that_stands_above_the_base_is_silent(self):
        self._write("../above/x.cs", "class Foo {}\n")
        self.assertEqual(self._findings("grep -c Foo above/x.cs" + NOTE), [])

    def test_a_subject_a_task_creates_is_exempt(self):
        for gate, output in (
            ("Grep pattern='Foo' path='top' glob='**/*.ts' output_mode='count'", "`top/parent/A/new.ts`"),
            ("grep -c Foo top/new.cs", "`top/new.cs`"),
            ("grep -rc Foo made", "`made/x.py`"),
            ("grep -rc Foo --include=*.ts top", "`top/parent/new.ts`"),
        ):
            with self.subTest(gate=gate):
                self.assertEqual(self._findings(gate + NOTE, output=output), [])
                (self.root / OTHER_TASK).unlink()
                self.assertEqual(len(self._findings(gate + NOTE)), 1)

    def test_an_operand_from_the_session_folder_is_read_there(self):
        session = str(Path(TASK).parent)
        gate = "grep -c Foo Outputs/report.txt"
        self.assertEqual(len(self._findings(gate + NOTE)), 1)
        # The task's own Output line names it, though the plan has not written it.
        self._write(TASK, _task([gate + NOTE], output="`Outputs/report.txt`"))
        self.assertEqual([f for f in lint_plan(self.root) if f["check"] == 88], [])
        # Once it is written, the gate reads it from the session folder.
        self._write(f"{session}/Outputs/report.txt", "Foo\n")
        self.assertEqual(self._findings(gate + NOTE), [])

    def test_an_output_the_glob_does_not_admit_gives_no_exemption(self):
        for gate, output in (
            ("Grep pattern='Foo' path='top' glob='**/*.ts' output_mode='count'", "`top/parent/A/new.py`"),
            ("grep -rc Foo --include=*.ts top", "`top/parent/new.py`"),
            ("grep -c Foo --include=*.ts top/parent/A/A.cs", "`top/parent/A/A.cs`"),
        ):
            with self.subTest(gate=gate):
                self.assertEqual(len(self._findings(gate + NOTE, output=output)), 1)

    def test_a_complete_session_is_not_judged(self):
        row = "| Sprint-01 | Session-01-Beta | {} | - | - |\n"
        self._write("TST-Master-Plan.md", TRACKING + row.format("✅ COMPLETE"))
        self.assertEqual(self._findings(NATIVE + CONTROLLED), [])
        self._write("TST-Master-Plan.md", TRACKING + row.format("⏳ NOT STARTED"))
        self.assertEqual(len(self._findings(NATIVE + CONTROLLED)), 1)

    def test_only_a_task_file_is_judged(self):
        self._write("Notes.md", _task([NATIVE + CONTROLLED]).replace("# Task:", "# Notes:"))
        self.assertEqual([f for f in lint_plan(self.root) if f["check"] == 88], [])

    def test_the_check_stands_down_when_execution_is_off(self):
        self.assertEqual(self._findings(NATIVE + CONTROLLED, execute=False), [])


if __name__ == "__main__":
    unittest.main()
