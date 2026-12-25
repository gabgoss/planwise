"""Tests for ``lint_gate_notes``: the grammar of a gate note's control and stated
pre-edit count, the control runner and the ``--controls`` command line.

The note lines are the shapes gate authors write, with ids and plan names
replaced by placeholders.
"""

import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import lint_gate_grep_tool as grep_tool
import lint_gate_notes as notes

SCRIPT = SCRIPTS_DIR / "lint_gate_notes.py"
FIXTURE = (
    Path(__file__).resolve().parent / "fixtures" / "verification_gates"
    / "anchored_heading_ok" / "VGL-FIX-OK2-01-01-Sonnet-WellFormedShapes.md"
)


def _execute(command_text, base):
    """Run a ``Grep`` gate in-process, the way the linter's executor does."""
    params, refusal = grep_tool.parse_grep_call(shlex.split(command_text))
    if params is None:
        return {"executed": False, "reason": refusal}
    result, refusal = grep_tool.run_grep_call(params, cwd=base)
    return result if result is not None else {"executed": False, "reason": refusal}


def _measure(command_text, result):
    params, _ = grep_tool.parse_grep_call(shlex.split(command_text))
    return grep_tool.measured_value(params, result["stdout"])


class _Recorder:
    """An ``execute`` callable that keeps each command text and answers 1."""

    def __init__(self, value=1):
        self.commands = []
        self.value = value

    def __call__(self, command_text, base):
        self.commands.append(command_text)
        return {"executed": True, "stdout": f"{self.value}\n", "returncode": 0}

    def measure(self, command_text, result):
        return int(result["stdout"])


class TestStatedPreEdit(unittest.TestCase):
    """Each spelling of a stated pre-edit count, and the numbers that are none."""

    def test_each_spelling_reads_its_count(self):
        cases = [
            ("# expect: 1 (pre-edit 0)", 0, "pre-edit"),
            ("# expect: 2 (0 before step 3; the appended sentence holds the note once)", 0,
             "parenthesised before"),
            ("# expect: 1 (criterion 1; 0 before the edit)", 0, "before the edit"),
            ("# expect: 0; 2 before: lines 45 and 212", 2, "before colon"),
            ("-> 1 occurrence, in one file only (before: 1, in the other)", 1, "before label"),
            ("# which needs at least 1 hit in each file (0 today)", 0, "today"),
            ("# the 5 files here now match (today: 4 of 12 match overall)", 4, "today label"),
            ("# baseline 0; expect at least 2 (the two sections)", 0, "baseline"),
            ("# expect: the catalog rows; the highest is 137 on 2026-11-20", 137, "on date"),
        ]
        for note, value, spelling in cases:
            with self.subTest(spelling=spelling):
                self.assertEqual(notes.stated_pre_edit(note), (value, spelling))

    def test_the_token_takes_a_colon_a_note_or_a_date(self):
        for note in (
            "# expect: 1 (pre-edit: 3)",
            "# pre-edit (the tree at filing): 3",
            "# expect: 1 (pre-edit 2026-12-20: 3)",
        ):
            with self.subTest(note=note):
                self.assertEqual(notes.stated_pre_edit(note), (3, "pre-edit"))

    def test_an_empty_word_reads_zero(self):
        for note in (
            "# pre-edit: No files found",
            "# pre-edit: No matches found",
            "# pre-edit: nothing",
            "# expect: 1 (empty before the edit)",
            "# prints No matches today",
        ):
            with self.subTest(note=note):
                self.assertEqual(notes.stated_pre_edit(note)[0], 0)

    def test_a_date_or_a_line_number_reads_no_value(self):
        for note in (
            "# measured 2026-12-23 before the edit",
            "# 2026-12-20 before",
            "# expect: 1 (2026-12-20 before: the run failed)",
            "# line 41 today",
            "# lines 64 and 66 on 2026-11-20",
            "# build 2.1.358 today",
            "# BB-12 before the fix",
            "# the non-empty before and after control",
            "# 22,731 tokens before",
            "# exit 0 on 2026-12-20",
            "# exit code 2 before the edit",
            "# step 3 before the edit",
            "# criteria 1 and 2 today",
            "# at least 5 before the edit",
        ):
            with self.subTest(note=note):
                self.assertEqual(notes.stated_pre_edit(note), (None, None))

    def test_a_thousands_separator_is_not_read_as_a_count(self):
        self.assertEqual(notes.stated_pre_edit("# 22,731 today"), (None, None))

    def test_a_deferral_is_no_value(self):
        for note in ("# pre-edit: measured at execution", "# pre-edit TBD"):
            with self.subTest(note=note):
                self.assertEqual(notes.stated_pre_edit(note), (None, "deferral"))

    def test_the_control_clause_is_not_a_pre_edit_reading(self):
        for note in (
            "# expect: 0 (control: 1 today, line 3)",
            "# expect: no matches (control: 3 before the edit, measured 2026-12-20)",
            "# expect: 1 (positive control: both read 0 before the edit)",
            "# expect: 0; control (sample 'class Foo {}'): 1",
            "# control (scratch copy with the line): 1 → expect 1",
            "# control: Grep pattern='0 before:' path='a' -> 1",
        ):
            with self.subTest(note=note):
                self.assertEqual(notes.stated_pre_edit(note), (None, None))

    def test_a_reading_beside_a_control_clause_is_kept(self):
        for note, value in (
            ("# expect: 1 (pre-edit 0; control: the pattern reads 1 before the edit)", 0),
            ("# pre-edit: 2; control (scratch copy, rows/ populated): 6", 2),
            ("# control: 3, pre-edit: 2", 2),
            ("# control (sample 'a)b'): 1; 4 before the edit", 4),
        ):
            with self.subTest(note=note):
                self.assertEqual(notes.stated_pre_edit(note)[0], value)

    def test_count_like_unread(self):
        self.assertTrue(notes.count_like_unread("# 12 heading lines, saved as the baseline"))
        self.assertTrue(notes.count_like_unread("# currently the file holds 3 rows"))
        for note in (
            "# pre-edit: 3",
            "# pre-edit: TBD, 3 files",
            "# measured 2026-12-23 before the edit",
            "# expect: 0 (control: 3 rows measured)",
            "# expect: 1 row in the table",
        ):
            with self.subTest(note=note):
                self.assertFalse(notes.count_like_unread(note))


class TestParseControl(unittest.TestCase):
    def test_an_override_takes_any_of_the_three_parameters(self):
        control = notes.parse_control(
            "# pre-edit: 0; control (pattern='^ \"a\": ' path='src' glob='*.py'): 2"
        )
        self.assertEqual(control.form, "override")
        self.assertEqual(
            control.params, {"pattern": '^ "a": ', "path": "src", "glob": "*.py"}
        )
        self.assertEqual((control.value, control.at_least), (2, False))

    def test_a_double_quoted_parameter_unquotes_as_a_shell_does(self):
        control = notes.parse_control('# control (pattern="it\'s \\"a\\""): 1')
        self.assertEqual(control.params, {"pattern": 'it\'s "a"'})

    def test_a_backticked_call(self):
        control = notes.parse_control("# control: `grep -c 'a b' x.md` -> at least 2")
        self.assertEqual(control.form, "call")
        self.assertEqual(control.command, "grep -c 'a b' x.md")
        self.assertEqual((control.value, control.at_least), (2, True))

    def test_a_double_backticked_call_may_hold_a_backtick(self):
        control = notes.parse_control("# control: ``Grep pattern='`x`' path='a'`` → 1")
        self.assertEqual(control.command, "Grep pattern='`x`' path='a'")

    def test_an_unquoted_native_call(self):
        control = notes.parse_control(
            "# expect: 0 (control: Grep pattern='_a repo' path='s' -i=true -> at least 1, same shape)"
        )
        self.assertEqual(control.form, "call")
        self.assertEqual(control.command, "Grep pattern='_a repo' path='s' -i=true")
        self.assertEqual((control.value, control.at_least), (1, True))

    def test_a_sample_with_and_without_a_file(self):
        control = notes.parse_control("# control (sample 'class Foo {}'): 1")
        self.assertEqual((control.form, control.sample, control.target), ("sample", "class Foo {}", None))
        control = notes.parse_control("# control (sample 'it's done' in 'a/b.md'): 1 or more")
        self.assertEqual((control.sample, control.target), ("it's done", "a/b.md"))
        self.assertEqual((control.value, control.at_least), (1, True))

    def test_any_other_control_is_bare(self):
        for note, value in (
            ("# control (scratch copy with the line): 1", 1),
            ("# control: 3 on the unedited file", 3),
            ("# (positive control: 1 on the pre-edit file)", 1),
            ("# Control (scratch copy (CRLF), rows/ populated): at least 6", 6),
        ):
            with self.subTest(note=note):
                control = notes.parse_control(note)
                self.assertEqual((control.form, control.value), ("bare", value))

    def test_a_runnable_form_wins_over_an_earlier_bare_one(self):
        control = notes.parse_control("# control: 1 at HEAD; control (path='a'): 2")
        self.assertEqual(control.form, "override")

    def test_a_note_with_no_control(self):
        for note in (
            "# expect: 1 (pre-edit 0)",
            "# the pattern is its own control",
            "# control: the same pattern on the file -> at least 1",
        ):
            with self.subTest(note=note):
                self.assertIsNone(notes.parse_control(note))


class _Tree(unittest.TestCase):
    def setUp(self):
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.base = Path(holder.name)

    def write(self, name, data):
        path = self.base / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))
        return path

    def run_note(self, gate, note, execute=_execute, measure=_measure):
        return notes.run_control(gate, notes.parse_control(note), self.base, execute, measure)


class TestRunControlOverAGrepCall(_Tree):
    def test_an_override_reads_its_stated_value(self):
        self.write("src/a.cs", "class Foo {}\nclass Foo {}\n")
        value, reason = self.run_note(
            "Grep pattern='Bar' path='src/a.cs' output_mode='count'", "# control (pattern='Foo'): 2"
        )
        self.assertEqual((value, reason), (2, None))

    def test_an_override_adds_a_parameter_the_gate_does_not_name(self):
        self.write("src/a.cs", "Foo\n")
        self.write("src/b.md", "Foo\n")
        value, _ = self.run_note(
            "Grep pattern='Foo' output_mode='count'", "# control (path='src' glob='*.cs'): 1"
        )
        self.assertEqual(value, 1)

    def test_a_call_runs_as_written(self):
        self.write("a.txt", "x\n" * 9)
        value, _ = self.run_note(
            "Grep pattern='y' path='a.txt' output_mode='count'",
            "# control: Grep pattern='x' path='a.txt' output_mode='count' -> 13",
        )
        self.assertEqual(value, 9)

    def test_a_refused_run_gives_its_reason(self):
        value, reason = self.run_note(
            "Grep pattern='y' path='a.txt'", "# control: Grep pattern='x' path='gone.txt' -> 1"
        )
        self.assertIsNone(value)
        self.assertIn("gone.txt", reason)

    def test_a_bare_control_is_not_runnable(self):
        self.assertEqual(
            self.run_note("Grep pattern='y'", "# control (scratch copy): 1"),
            (None, "the control is not runnable"),
        )


    def test_an_unquoted_pipe_in_a_native_call_is_part_of_its_word(self):
        recorder = _Recorder()
        self.run_note(
            "Grep pattern=a|b path=x.md -i=true", "# control (pattern='New'): 1",
            recorder, recorder.measure,
        )
        self.assertEqual(recorder.commands, ["Grep pattern=New path=x.md -i=true"])


class TestRunControlSample(_Tree):
    def setUp(self):
        super().setUp()
        self.roots = []
        self.seen = {}

    def spy(self, command_text, base):
        """Record the run folder and the sample copy, then run the gate."""
        params = dict(token.split("=", 1) for token in shlex.split(command_text)[1:])
        target = Path(params["path"])
        self.roots.append(next(p for p in (target, *target.parents) if p.name.startswith(notes.RUN_PREFIX)))
        if target.is_file():
            self.seen[target.name] = target.read_bytes()
        return _execute(command_text, base)

    def assert_roots_gone(self):
        self.assertTrue(self.roots)
        for root in self.roots:
            self.assertFalse(root.exists(), root)

    def test_a_sample_over_an_absent_file_reads_one(self):
        value, reason = self.run_note(
            "Grep pattern='Foo' path='new/a.cs' output_mode='count'",
            "# control (sample 'class Foo {}'): 1", execute=self.spy,
        )
        self.assertEqual((value, reason), (1, None))
        self.assertEqual(self.seen["a.cs"], b"class Foo {}\n")
        self.assertFalse((self.base / "new").exists())
        self.assert_roots_gone()

    def test_a_sample_takes_the_copy_s_line_ending(self):
        source = self.write("a.cs", b"one\r\ntwo")
        value, _ = self.run_note(
            "Grep pattern='Foo' path='a.cs' output_mode='count'",
            "# control (sample 'class Foo {}'): 1", execute=self.spy,
        )
        self.assertEqual(value, 1)
        self.assertEqual(self.seen["a.cs"], b"one\r\ntwo\r\nclass Foo {}\r\n")
        self.assertEqual(source.read_bytes(), b"one\r\ntwo")
        self.assert_roots_gone()

    def test_the_run_folder_is_removed_when_the_run_raises(self):
        def fail(command_text, base):
            self.spy(command_text, base)
            raise RuntimeError("stop")

        with self.assertRaises(RuntimeError):
            self.run_note(
                "Grep pattern='Foo' path='a.cs'", "# control (sample 'Foo'): 1", execute=fail
            )
        self.assert_roots_gone()

    def test_a_folder_gate_keeps_its_glob_over_the_sample(self):
        self.write("src/kept.cs", "Foo\n")
        gate = "Grep pattern='Foo' path='src' glob='*.cs' output_mode='count'"
        for name, expected in (("src/sub/new.cs", 1), ("src/new.md", 0)):
            with self.subTest(name=name):
                value, reason = self.run_note(gate, f"# control (sample 'Foo' in '{name}'): 1")
                self.assertEqual((value, reason), (expected, None))

    def test_a_sample_may_name_another_file_than_a_file_gate(self):
        self.write("a.cs", "x\n")
        value, _ = self.run_note(
            "Grep pattern='Foo' path='a.cs' output_mode='count'", "# control (sample 'Foo' in 'b.cs'): 1"
        )
        self.assertEqual(value, 1)

    def test_a_target_that_cannot_be_rebased_gives_a_reason(self):
        self.write("src/a.cs", "x\n")
        absolute = (self.base / "src" / "a.cs").as_posix()
        cases = [
            ("Grep pattern='Foo' path='src'", "# control (sample 'Foo'): 1"),
            ("Grep pattern='Foo'", "# control (sample 'Foo'): 1"),
            ("Grep pattern='Foo' path='src'", "# control (sample 'Foo' in 'other/a.cs'): 1"),
            ("Grep pattern='Foo' path='a.cs'", "# control (sample 'Foo' in '../a.cs'): 1"),
            ("Grep pattern='Foo' path='a.cs'", "# control (sample 'Foo' in '/etc/a.cs'): 1"),
            ("Grep pattern='Foo' path='a.cs'", "# control (sample 'Foo' in '~/a.cs'): 1"),
            (f"Grep pattern='Foo' path='{absolute}'", "# control (sample 'Foo'): 1"),
            ("Glob pattern='*.cs' path='src'", "# control (sample 'Foo' in 'src/b.cs'): 1"),
            ("ruff check src", "# control (sample 'Foo' in 'src/a.cs'): 1"),
            ("grep -c Foo *.cs", "# control (sample 'Foo'): 1"),
            ("grep -c Foo a.cs", "# control (sample 'Foo' in '{a,b}.cs'): 1"),
        ]
        for gate, note in cases:
            with self.subTest(gate=gate, note=note):
                recorder = _Recorder()
                value, reason = self.run_note(gate, note, recorder, recorder.measure)
                self.assertIsNone(value)
                self.assertTrue(reason)
                self.assertEqual(recorder.commands, [])


class TestRunControlOverAShellGrep(_Tree):
    def rebuilt(self, gate, note):
        recorder = _Recorder()
        value, reason = self.run_note(gate, note, recorder, recorder.measure)
        self.assertEqual((value, reason), (1, None), gate)
        return shlex.split(recorder.commands[0])

    def test_the_pattern_operand_is_replaced(self):
        note = "# control (pattern='New x'): 1"
        cases = [
            ("grep -c 'Old' a.md", ["grep", "-c", "New x", "a.md"]),
            ("grep -c -e 'Old' a.md", ["grep", "-c", "-e", "New x", "a.md"]),
            ("grep -ceOld a.md", ["grep", "-ceNew x", "a.md"]),
            ("grep --regexp=Old a.md", ["grep", "--regexp=New x", "a.md"]),
            ("grep -m 1 -- -Old a.md", ["grep", "-m", "1", "--", "New x", "a.md"]),
            ("grep '>' a.md", ["grep", "New x", "a.md"]),
        ]
        for gate, expected in cases:
            with self.subTest(gate=gate):
                self.assertEqual(self.rebuilt(gate, note), expected)

    def test_the_file_operands_are_replaced_by_one_path(self):
        note = "# control (path='b dir/b.md'): 1"
        cases = [
            ("grep -c Old a.md c.md", ["grep", "-c", "Old", "b dir/b.md"]),
            ("grep -rc Old", ["grep", "-rc", "Old", "b dir/b.md"]),
            ("grep -c -e Old a.md", ["grep", "-c", "-e", "Old", "b dir/b.md"]),
        ]
        for gate, expected in cases:
            with self.subTest(gate=gate):
                self.assertEqual(self.rebuilt(gate, note), expected)

    def test_redirects_and_later_stages_stay_as_written(self):
        recorder = _Recorder()
        self.run_note(
            "grep -r 2>/dev/null Old src > out.txt | wc -l",
            "# control (pattern='New' path='lib'): 1", recorder, recorder.measure,
        )
        self.assertEqual(recorder.commands, ["grep -r 2>/dev/null New lib > out.txt | wc -l"])

    def test_an_override_the_stage_cannot_take_gives_a_reason(self):
        cases = [
            ("grep -c Old a.md", "# control (glob='*.md'): 1"),
            ("grep -c -e a -e b a.md", "# control (pattern='c'): 1"),
            ("grep -c -f pats.txt a.md", "# control (pattern='c'): 1"),
            ("wc -l a.md", "# control (path='b.md'): 1"),
            ("grep 'open a.md", "# control (path='b.md'): 1"),
            ("Glob pattern='*.cs'", "# control (glob='*.md'): 1"),
        ]
        for gate, note in cases:
            with self.subTest(gate=gate):
                recorder = _Recorder()
                value, reason = self.run_note(gate, note, recorder, recorder.measure)
                self.assertIsNone(value)
                self.assertTrue(reason)
                self.assertEqual(recorder.commands, [])

    def test_a_sample_rebases_the_file_operand(self):
        self.write("a.md", "one\n")
        recorder = _Recorder()
        self.run_note("grep -c Foo a.md", "# control (sample 'Foo'): 1", recorder, recorder.measure)
        words = shlex.split(recorder.commands[0])
        self.assertEqual(words[:3], ["grep", "-c", "Foo"])
        self.assertIn(notes.RUN_PREFIX, words[3])
        self.assertTrue(words[3].endswith("/a.md"), words[3])


class TestCommandLine(_Tree):
    def cli(self, *arguments):
        return subprocess.run(
            [sys.executable, "-B", str(SCRIPT), *arguments],
            capture_output=True, text=True, encoding="utf-8", timeout=60, check=False,
        )

    def task(self, *gates):
        body = "# Task\n\n## Verification Commands\n\n**After:**\n```bash\n"
        return self.write("task.md", body + "".join(gate + "\n" for gate in gates) + "```\n")

    def test_every_control_ok_exits_zero(self):
        self.write("a.txt", "Foo\n")
        task = self.task(
            "Grep pattern='Bar' path='a.txt' output_mode='count'   # control (pattern='Foo'): 1",
            "grep -c Bar a.txt",
            "# expect: 0; control: `grep -c Foo a.txt` -> at least 1",
        )
        done = self.cli("--controls", str(task), "--base", str(self.base))
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(
            done.stdout.splitlines(),
            [f"ok {task.as_posix()}:7 stated 1 read 1", f"ok {task.as_posix()}:8 stated 1 read 1"],
        )

    def test_each_other_status_exits_one(self):
        self.write("a.txt", "Foo\nFoo\n")
        task = self.task(
            "Grep pattern='Bar' path='a.txt' output_mode='count'   # control (pattern='Foo'): 1",
            "Grep pattern='Bar' path='a.txt' output_mode='count'   # control (pattern='Bar'): 1",
            "Grep pattern='Bar' path='a.txt' output_mode='count'   # control (scratch copy): 1",
            "Grep pattern='Bar' path='a.txt' output_mode='count'   # control (path='gone'): 1",
        )
        done = self.cli("--controls", str(task), "--base", str(self.base))
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        lines = done.stdout.splitlines()
        self.assertEqual(
            [line.split(" ", 1)[0] for line in lines], ["mismatch", "zero", "not", "refused"]
        )
        self.assertTrue(lines[0].endswith(":7 stated 1 read 2"), lines[0])
        self.assertTrue(lines[2].startswith("not runnable "), lines[2])

    def test_an_unreadable_file_exits_two(self):
        done = self.cli("--controls", str(self.base / "gone.md"))
        self.assertEqual(done.returncode, 2, done.stdout + done.stderr)

    def test_a_backlog_item_is_read_by_its_own_shape(self):
        self.write("planwise/config.yaml", "project:\n  planwise_root: planwise\n")
        item = self.write(
            "planwise/Backlog/BB-1-item.md",
            "# Item\n\n## Verification\n\n```\ngrep -c Bar a.txt\n"
            "# expect: 0; control: `grep -c Foo a.txt` -> 1\n```\n",
        )
        self.write("a.txt", "Foo\n")
        done = self.cli("--controls", str(item), "--base", str(self.base))
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(done.stdout.splitlines(), [f"ok {item.as_posix()}:6 stated 1 read 1"])

    def test_a_call_control_reads_the_declared_variables(self):
        self.write("a.txt", "Foo\n")
        task = self.task(
            "F=a.txt",
            'grep -c Bar "$F"   # expect: 0; control: `grep -c Foo "$F"` -> 1',
        )
        done = self.cli("--controls", str(task), "--base", str(self.base))
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(done.stdout.splitlines(), [f"ok {task.as_posix()}:8 stated 1 read 1"])

    def test_a_backlog_item_declares_no_variable_for_its_control(self):
        # The item-gate report substitutes none, so this command does the same.
        self.write("planwise/config.yaml", "project:\n  planwise_root: planwise\n")
        item = self.write(
            "planwise/Backlog/BB-2-item.md",
            "# Item\n\n## Verification\n\n```\nF=a.txt\ngrep -c Bar a.txt\n"
            "# expect: 0; control: `grep -c Foo \"$F\"` -> 1\n```\n",
        )
        self.write("a.txt", "Foo\n")
        done = self.cli("--controls", str(item), "--base", str(self.base))
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertIn("refused ", done.stdout)

    def test_a_bare_control_is_not_runnable(self):
        task = self.task("grep -c Foo a.txt   # pre-edit: 0; control (scratch copy): 1")
        done = self.cli("--controls", str(task), "--base", str(self.base))
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertEqual(done.stdout.splitlines(), [f"not runnable {task.as_posix()}:7 stated 1 read -"])

    def test_the_fixture_control_runs_and_reads_its_value(self):
        done = self.cli("--controls", str(FIXTURE), "--base", str(self.base))
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(len(done.stdout.splitlines()), 1)
        self.assertTrue(done.stdout.startswith("ok "), done.stdout)
        self.assertTrue(done.stdout.rstrip().endswith("stated 1 read 1"), done.stdout)

    def test_a_file_with_no_control_exits_one(self):
        task = self.task("grep -c Foo a.txt   # expect: 1")
        done = self.cli("--controls", str(task), "--base", str(self.base))
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertIn("no control found", done.stderr)


class TestReadingsThatWereWrongOrSilent(_Tree):
    """Notes and controls that once read a wrong number, or none, with no report."""

    def test_a_count_after_a_control_clause_is_read(self):
        for note in (
            "# expect: 1 (control (sample 'x'): 1 # 3 before the edit)",
            "# control (sample 'x'): 1. 3 before the edit",
            "# control (sample 'x'): 1 (3 before the edit)",
            "# control (scratch copy): 1 # pre-edit: 3",
            "# control (pattern='Foo'): 2 (pre-edit: 3)",
            "# control: 2 on the unedited file. Before the edit: 3",
        ):
            with self.subTest(note=note):
                self.assertEqual(notes.stated_pre_edit(note)[0], 3)

    def test_a_number_that_counts_nothing_reads_no_value(self):
        for note in (
            "# the rule in §3 before the edit",
            "# §10.1 before the change",
            "# task 4 today",
            "# tasks 4 and 5 today",
            "# item 12 before the fix",
            "# phase 2 before the edit",
            "# build 7 today",
            "# 3/4 before the edit",
            "# 3 or more today",
            "# >= 1 before the edit",
            "# > 1 today",
            "# today nothing reruns the check",
            "# baseline empty lines are kept",
        ):
            with self.subTest(note=note):
                self.assertEqual(notes.stated_pre_edit(note), (None, None))

    def test_a_count_with_no_space_or_in_backticks_is_read(self):
        for note, value in (
            ("# pre-edit:3", 3),
            ("# pre-edit: `3`", 3),
            ("# pre-edit: `No matches found`", 0),
        ):
            with self.subTest(note=note):
                self.assertEqual(notes.stated_pre_edit(note)[0], value)

    def test_an_unread_pre_edit_token_is_reported(self):
        for note in ("# pre-edit: about 3 rows", "# pre-edit: 1,024"):
            with self.subTest(note=note):
                self.assertTrue(notes.count_like_unread(note))

    def test_a_control_value_is_read_whole_or_not_at_all(self):
        self.assertEqual(notes.parse_control("# control (scratch): 1,024").value, 1024)
        self.assertEqual(notes.parse_control("# control: `grep -c a b` -> 1,024").value, 1024)
        self.assertEqual(notes.parse_control("# control: 1, 200 lines").value, 1)
        self.assertIsNone(notes.parse_control("# control: 3rd row only"))

    def test_an_override_pattern_that_starts_with_a_dash_goes_behind_e(self):
        recorder = _Recorder()
        self.run_note(
            "grep -c Old a.md", "# control (pattern='-new'): 1", recorder, recorder.measure
        )
        self.assertEqual(shlex.split(recorder.commands[0]), ["grep", "-c", "-e", "-new", "a.md"])

    def test_a_sample_on_a_grep_that_does_not_recurse_reads_the_copy(self):
        self.write("a.md", "one\n")
        self.write("b.md", "one\n")
        for gate in ("grep -c Foo a.md b.md", "grep -c Foo"):
            with self.subTest(gate=gate):
                recorder = _Recorder()
                value, reason = self.run_note(
                    gate, "# control (sample 'Foo' in 'a.md'): 1", recorder, recorder.measure
                )
                self.assertEqual((value, reason), (1, None))
                words = shlex.split(recorder.commands[0])
                self.assertEqual(words[:3], ["grep", "-c", "Foo"])
                self.assertEqual(len(words), 4, words)
                self.assertTrue(words[3].endswith("/a.md"), words[3])

    def test_a_grep_that_exits_two_gives_no_value(self):
        def execute(command_text, base):
            return {"executed": True, "returncode": 2, "stdout": "0\n", "stderr": "grep: gone: No such file\n"}

        value, reason = self.run_note(
            "grep -c Foo a.md", "# control (path='gone'): 1", execute, lambda text, result: 0
        )
        self.assertIsNone(value)
        self.assertIn("No such file", reason)

    def test_shell_stages_split_at_an_attached_pipe(self):
        self.assertEqual(
            notes.shell_stages("grep -c 'a|b' x.cs|wc -l"), (["grep -c 'a|b' x.cs", "wc -l"], False)
        )
        self.assertEqual(notes.shell_stages("cd a && grep x f"), (["cd a", "grep x f"], True))
        self.assertIsNone(notes.shell_stages("grep 'open f"))


if __name__ == "__main__":
    unittest.main()
