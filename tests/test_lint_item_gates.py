"""Tests for ``lint_item_gates``: it runs a backlog item's or a design file's gates
on the unedited tree and reports a gate that cannot do its work.

Each test builds a project under a temporary folder, with a ``planwise/config.yaml``
made from the shipped config template.
"""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PLUGIN = Path(__file__).resolve().parent.parent / "plugins" / "planwise"
SCRIPTS_DIR = PLUGIN / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import lint_item_gates as items

SCRIPT = SCRIPTS_DIR / "lint_item_gates.py"

_VALUES = {
    "plugin-root": PLUGIN.as_posix(), "plugin-version": "1.0.0", "project-name": "sample",
    "install-scope": "project", "planwise-root": "planwise", "plans-dir": "Plans",
    "backlog-dir": "Backlog", "lessons-dir": "LessonsLearned", "feedback-dir": "Feedback",
    "plan-tier": "standard", "context-window": "200000", "token-saver": "false",
}

SOURCE = "top/parent/A/A.cs"
PLAIN = "top/parent/plain.txt"
EMPTY_SET = "Grep pattern='Foo' path='top' glob='{A,B}/*.cs' output_mode='count'"
COUNT = f"Grep pattern='Foo' path='{SOURCE}' output_mode='count'"
ABSENT = f"Grep pattern='Foo' path='{PLAIN}' output_mode='count'"


def _item(gates, resolution="1. Edit the file.", files=(), blocks="[]", item_id=12, status="NOT_STARTED"):
    rows = "".join(f"| `{path}` | {role} | ~1K tok (estimate) |\n" for path, role in files)
    table = f"\n## Files Touched\n\n| Path | Role | Size |\n|------|------|------|\n{rows}" if rows else ""
    body = "".join(gate + "\n" for gate in gates)
    return (
        f'---\nid: {item_id}\ntitle: "Sample"\npriority: Medium\nstatus: {status}\nabbrev: BUG\n'
        f"created: 2026-01-02\nblocks: {blocks}\nrefined: true\n---\n\n"
        f"# BB-{item_id:03d}-01-BUG-Sample: sample\n\n## Resolution\n\n{resolution}\n\n"
        f"## Verification\n\n```\n{body}```\n{table}"
    )


class _Project(unittest.TestCase):
    def setUp(self):
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.root = Path(holder.name).resolve()
        text = (PLUGIN / "config.yaml.template").read_text(encoding="utf-8")
        for name, value in _VALUES.items():
            text = text.replace(f"{{{name}}}", value)
        self.config = self.write("planwise/config.yaml", text)
        (self.root / "planwise" / "Backlog" / "Archive").mkdir(parents=True)
        for name in ("A", "B"):
            self.write(f"top/parent/{name}/{name}.cs", "class Foo {}\n")
        self.write(PLAIN, "nothing here\n")
        self.write("tools/x.py", "")

    def write(self, relative, text):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
        return path

    def report(self, *gates, blockers=(), **item):
        body = _item(gates, **item)
        path = self.write("planwise/Backlog/BB-012-01-BUG-Sample.md", body)
        return items.item_gate_report(body, self.root, path, blockers=blockers)

    def readings(self, *gates, **item):
        return [finding["reading"] for finding in self.report(*gates, **item)[0]]


class TestTheFourReadings(_Project):
    def test_an_empty_set_that_expects_nothing_gives_two(self):
        self.assertEqual(self.readings(EMPTY_SET + "   # expect: 0"), ["a", "c"])

    def test_a_grep_stage_whose_globs_admit_nothing(self):
        self.assertEqual(self.readings("grep -rc Foo --include='{A,B}/*.cs' top"), ["a"])
        self.assertEqual(self.readings("grep -rc Foo --include='*.ts' top | wc -l"), ["a"])

    def test_a_refused_grep_call_over_an_empty_set(self):
        self.assertEqual(self.readings(EMPTY_SET + " -o=true"), ["a"])

    def test_a_path_that_does_not_exist(self):
        for gate in (
            "Grep pattern='Foo' path='src/gone.py' output_mode='count'",
            "grep -c Foo src/gone.py   # expect: 1",
            "grep -c Foo src/gone.py | wc -l",
            "Glob pattern='*.py' path='src/gone'",
            "python -B tools/missing.py",
            "python -B tools/x.py --config cfg/gone.yaml",
            "python -m pytest -q tests/gone.py::TestA",
            "ruff check src/gone.py",
            "node ~/no-such-folder-here/x.js",
        ):
            with self.subTest(gate=gate):
                self.assertEqual(self.readings(gate), ["b"])

    def test_a_path_the_item_writes_is_no_finding(self):
        files = [("tools/missing.py", "CREATE")]
        self.assertEqual(self.readings("python -B tools/missing.py", files=files), [])
        resolution = "1. `tools/missing.py` -- CREATE."
        self.assertEqual(self.readings("python -B tools/missing.py", resolution=resolution), [])
        under = [("made/new.py", "CREATE")]
        self.assertEqual(self.readings("python -m ruff check made", files=under), [])

    def test_a_read_row_writes_nothing(self):
        files = [("tools/missing.py", "READ")]
        self.assertEqual(self.readings("python -B tools/missing.py", files=files), ["b"])

    def test_a_fenced_heading_hides_no_path_the_item_writes(self):
        gate = "python -B tools/missing.py"
        step = "`tools/missing.py` -- CREATE."
        shown = "1. Show the table:\n\n```\n## Files Touched\n```\n"
        cases = {
            "a row of the real table": ({"resolution": shown, "files": [("tools/missing.py", "CREATE")]}, []),
            "a later numbered step": ({"resolution": f"{shown}\n2. {step}"}, []),
            "a numbered step inside a fence": ({"resolution": f"1. Show a step:\n\n```\n2. {step}\n```"}, ["b"]),
            "a step after a fence that closes at a smaller indent": (
                {"resolution": f"1. Show it:\n\n      ```\n      code\n   ```\n2. {step}"}, []),
            "a step after a fence on the marker's line": (
                {"resolution": f"1. ```\n   code\n   ```\n2. {step}"}, []),
            "a step after a fence that never closes": (
                {"resolution": f"1. Show it:\n\n      ```\n2. {step}"}, []),
            "a table row below a fence that never closes": (
                {"resolution": "1. Show it:\n\n```", "files": [("tools/missing.py", "CREATE")]}, []),
        }
        for name, (item, expected) in cases.items():
            with self.subTest(name):
                self.assertEqual(self.readings(gate, **item), expected)

    def test_a_word_that_is_no_path_is_not_looked_for(self):
        for gate in (
            "python -B tools/x.py --diff origin/main --range HEAD~1..HEAD",
            "python -B tools/x.py --out out/report.json -o out/r.txt --write out/w.md",
            "python -B tools/x.py --output=out/report.json https://example.invalid/a.md",
            "python -c 'import a; a.run(\"b/c.py\")'",
            "python -m os.path",
            "python -B tools/x.py --extra 'Sprint-[0-9]|Session/x'",
            "python -B tools/x.py {plugin_root}/scripts/no_such.py",
            "python -B tools/x.py --design no/such.md   # expect: exit 2",
            "cd top && python -B x.py",
        ):
            with self.subTest(gate=gate):
                self.assertEqual(self.readings(gate), [])

    def test_a_contradicted_pre_edit_count(self):
        for note in ("# expect: 0 (pre-edit: 3)", "# expect: 0 (3 before the edit)"):
            with self.subTest(note=note):
                [finding] = self.report(f"{COUNT}   {note}")[0]
                self.assertEqual((finding["reading"], finding["severity"]), ("d", "WARNING"))
                self.assertIn("3", finding["message"])
                self.assertIn("1", finding["message"])


class TestControls(_Project):
    def test_a_gate_that_can_fail_is_silent(self):
        for gate in (
            f"{ABSENT}   # expect: 0; control (pattern='Foo' path='{SOURCE}'): 1",
            f"{ABSENT}   # expect: 0; control (sample 'class Foo {{}}'): 1",
            f"{ABSENT}   # expect: 0; control: `grep -c Foo {SOURCE}` -> 1",
            f"{ABSENT}   # invariant: 0",
            f"{COUNT}   # expect: 0 (pre-edit: 1)",
        ):
            with self.subTest(gate=gate):
                self.assertEqual(self.readings(gate), [])

    def test_a_presence_gate_over_a_file_the_item_creates_is_silent(self):
        gate = ("Grep pattern='Foo' path='top/new.cs' output_mode='count'"
                "   # expect: 1; control (sample 'class Foo {}'): 1")
        self.assertEqual(self.readings(gate, files=[("top/new.cs", "CREATE")]), [])

    def test_a_glob_that_will_admit_a_created_file_is_not_empty(self):
        gate = ("Grep pattern='Foo' path='top' glob='**/*.ts' output_mode='count'"
                "   # expect: 1; control (sample 'Foo' in 'top/new.ts'): 1")
        self.assertEqual(self.readings(gate, files=[("top/parent/new.ts", "CREATE")]), [])
        self.assertEqual(self.readings(gate), ["a"])

    def test_an_absence_gate_over_a_file_the_item_creates_needs_a_control(self):
        gate = "Grep pattern='Foo' path='top/new.cs' output_mode='count'   # expect: 0"
        self.assertEqual(self.readings(gate, files=[("top/new.cs", "CREATE")]), ["c"])

    def test_each_control_that_proves_nothing_is_named(self):
        for note, words in (
            ("# expect: 0", "no control"),
            ("# expect: 0; control (scratch copy): 1", "not runnable"),
            (f"# expect: 0; control: `grep -c Foo {SOURCE}` -> 2", "reads 1, not the stated 2"),
            ("# expect: 0; control (sample 'class Bar {}'): 1", "reads 0"),
            ("# expect: 0; control (path='gone.txt'): 1", "gone.txt"),
        ):
            with self.subTest(note=note):
                [finding] = self.report(f"{ABSENT}   {note}")[0]
                self.assertEqual((finding["reading"], finding["severity"]), ("c", "WARNING"))
                self.assertIn(words, finding["message"])


class TestGateForms(_Project):
    def test_the_arrow_form_and_the_native_tag_run(self):
        findings, coverage = self.report(f"`{COUNT}` (native Grep) -> 1")
        self.assertEqual(findings, [])
        self.assertEqual(coverage["ran"], 1)

    def test_the_coverage_counts_each_kind_of_gate(self):
        _, coverage = self.report(
            "python -B tools/x.py", "grep -c Foo <file>", COUNT, "git push", f"grep -c Foo {SOURCE} | wc -l"
        )
        self.assertEqual(
            coverage, {"gates": 5, "runnable": 3, "ran": 1, "refused": 2, "placeholders": 1}
        )

    def test_a_refusal_no_reading_explains_is_uncertain(self):
        for gate in ("git push", f"grep -c Foo {SOURCE} | wc -l"):
            with self.subTest(gate=gate):
                [finding] = self.report(gate)[0]
                self.assertEqual((finding["reading"], finding["severity"]), ("refused", "UNCERTAIN"))

    def test_an_escaped_brace_in_a_pattern_is_no_template_slot(self):
        self.write("top/parent/slot.md", "{plans_dir}\n")
        findings, coverage = self.report(
            "Grep pattern='\\{plans_dir\\}' path='top/parent/slot.md' output_mode='count'"
        )
        self.assertEqual((findings, coverage["ran"], coverage["placeholders"]), ([], 1, 0))

    def test_a_count_no_spelling_reads_is_information(self):
        [finding] = self.report(f"{COUNT}   # expect: 1, with 3 rows in the baseline")[0]
        self.assertEqual((finding["reading"], finding["severity"]), ("note", "INFO"))

    def test_a_finding_names_the_item_file_and_the_line(self):
        [finding] = self.report("python -B tools/missing.py")[0]
        path = self.root / "planwise/Backlog/BB-012-01-BUG-Sample.md"
        self.assertEqual(finding["file"], "planwise/Backlog/BB-012-01-BUG-Sample.md")
        self.assertEqual(path.read_text(encoding="utf-8").split("\n")[finding["line"] - 1], finding["command"])

    def test_a_path_an_open_blocker_writes_is_no_finding(self):
        blocker = self.write(
            "planwise/Backlog/BB-011-01-BUG-Blocker.md",
            _item([], resolution="1. `tools/made.py` -- CREATE.", blocks="[12]", item_id=11),
        )
        self.assertEqual(self.readings("python -B tools/made.py"), ["b"])
        self.assertEqual(self.readings("python -B tools/made.py", blockers=[blocker]), [])


DESIGN = f"""```
DESIGN:            REFINED
STEPS:             1. `tools/made.py` -- CREATE
VERIFICATION:      `{EMPTY_SET}` -> 0
                   `python -B tools/made.py` -> exit 0
                   `python -B tools/missing.py` -> ok
user-run: open it -> it starts
SUB_ITEMS:         One | (1) tools/later.py -- CREATE | 1 | `python -B tools/later.py` -> ok | -
```
"""


class TestAFailureANoteExpects(_Project):
    GONE = "grep -c Foo top/parent/gone.txt"

    def test_a_word_about_no_match_hides_no_missing_path(self):
        for note in ("# expect: 0 (grep exit 1)", "# expect: 0 (the old name is not found)",
                     "# expect: exit code 1"):
            with self.subTest(note=note):
                self.assertIn("b", self.readings(f"{self.GONE}   {note}"))

    def test_a_search_note_that_names_the_missing_file_is_silent(self):
        for note in ("# expect: exit 2", "# expect: No such file or directory"):
            with self.subTest(note=note):
                self.assertNotIn("b", self.readings(f"{self.GONE}   {note}"))

    def test_a_search_note_that_says_the_path_itself_is_gone_is_silent(self):
        for note in ("# expect: top/parent/gone.txt does not exist", "# expect: `gone.txt` not found",
                     "# gone.txt is not found"):
            with self.subTest(note=note):
                self.assertNotIn("b", self.readings(f"{self.GONE}   {note}"))

    def test_words_about_another_name_or_the_searched_text_hide_no_missing_path(self):
        for note in ("# expect: 0; old_gone.txt does not exist", "# expect: 0 (the old path is not found)",
                     "# expect: 0, the file does not exist"):
            with self.subTest(note=note):
                self.assertIn("b", self.readings(f"{self.GONE}   {note}"))

    def test_a_program_may_report_a_missing_file_with_exit_1(self):
        self.assertEqual(self.readings("python -B tools/x.py no/such.md   # expect: exit 1"), [])


class TestGateTextForms(_Project):
    def test_a_fence_gate_with_an_arrow_character_runs_without_it(self):
        findings, coverage = self.report(f"grep -c Foo {SOURCE} \u2192 1")
        self.assertEqual((findings, coverage["ran"]), ([], 1))

    def test_a_control_that_names_the_plugin_root_runs(self):
        script = "{plugin_root}/scripts/lint_item_gates.py"
        for control in (
            f"control: `grep -c '^def item_gate_report' {script}` -> 1",
            f"control (pattern='def item_gate_report' path='{script}'): 1",
        ):
            with self.subTest(control=control):
                self.assertEqual(self.readings(f"{ABSENT}   # expect: 0; {control}"), [])

    def test_an_option_value_that_is_no_file_is_no_finding(self):
        for gate in (
            "python -B tools/x.py --reason 'read/write split'",
            "python -B tools/x.py --reason read/write",
        ):
            with self.subTest(gate=gate):
                self.assertEqual(self.readings(gate), [])

    def test_a_unittest_discover_pattern_is_no_missing_file(self):
        (self.root / "tests").mkdir()
        self.assertEqual(self.readings("python -m unittest discover -s tests -p 'test_*.py'"), [])

    def test_a_path_after_the_diff_flag_of_ruff_is_checked(self):
        self.assertEqual(self.readings("ruff format --diff plugin/scripts"), ["b"])
        self.assertEqual(self.readings("python -B tools/x.py --diff origin/main"), [])

    def test_an_option_value_that_names_a_missing_file_is_reported(self):
        for gate in (
            "python -B tools/x.py --config planwise/none.yaml",
            "python -B tools/x.py --dir top/none",
            "python -B tools/x.py --dir none/here/",
            # A long option that takes no value, or "--", before a mistyped path.
            "ruff check --no-cache plugin/scripts",
            "pytest -q -- testz/unit",
            'pytest -q "no such/unit dir"',
        ):
            with self.subTest(gate=gate):
                self.assertEqual(self.readings(gate), ["b"])


class TestDesignFile(_Project):
    def test_the_design_arm_reads_its_block(self):
        path = self.write("planwise/Backlog/Backlog-Runs/12-design.md", DESIGN)
        findings, coverage = items.design_gate_report(DESIGN, self.root, path)
        self.assertEqual([f["reading"] for f in findings], ["a", "c", "b"])
        self.assertEqual([f["line"] for f in findings], [4, 4, 6])
        self.assertEqual(coverage["gates"], 4)

    def test_a_line_with_no_readable_check_is_a_finding(self):
        # A line that opens with a command lost its check. A step told in prose did not.
        text = (
            f"VERIFICATION: `grep -c Foo` over {SOURCE} -> 1\n"
            f"              (criterion 2) `python -B tools/x.py` run from the root -> passes\n"
            "              Dry run on a scratch plan -> two findings\n"
        )
        path = self.write("planwise/Backlog/Backlog-Runs/13-design.md", text)
        findings, coverage = items.design_gate_report(text, self.root, path)
        self.assertEqual(
            [(f["reading"], f["severity"], f["line"]) for f in findings],
            [("form", "WARNING", 1), ("form", "WARNING", 2), ("form", "INFO", 3)],
        )
        self.assertEqual(coverage["gates"], 0)


class TestCommandLine(_Project):
    def cli(self, *arguments):
        return subprocess.run(
            [sys.executable, "-B", str(SCRIPT), "--config", str(self.config), *arguments],
            capture_output=True, text=True, encoding="utf-8", timeout=120, check=False,
            cwd=str(self.root / "top"),
        )

    def test_an_item_with_a_finding_exits_one(self):
        self.write("planwise/Backlog/BB-012-01-BUG-Sample.md", _item(["python -B tools/missing.py"]))
        done = self.cli("--id", "12")
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        first, second = done.stdout.splitlines()
        self.assertIn("item gates: checked 0 of 0 runnable gates (1 in all); 0 refused; 0 placeholders; 1 findings", first)
        self.assertTrue(second.startswith("WARNING planwise/Backlog/BB-012-01-BUG-Sample.md:"), second)

    def test_a_clean_item_exits_zero(self):
        self.write("planwise/Backlog/BB-012-01-BUG-Sample.md", _item([COUNT + "   # expect: 1"]))
        done = self.cli("--id", "12")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("checked 1 of 1 runnable gates", done.stdout)
        self.assertRegex(done.stdout, r"(?m)^READS planwise/Backlog/BB-012-01-BUG-Sample\.md:\d+ 1 \[")

    def test_a_design_file_prints_what_each_gate_reads(self):
        design = self.write("handover/12-design.md", f"VERIFICATION: `{COUNT}` -> 1\n")
        done = self.cli("--design", str(design))
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn(f"READS handover/12-design.md:1 1 [{COUNT}]", done.stdout)

    def test_open_reads_every_open_item_and_its_blockers(self):
        self.write(
            "planwise/Backlog/BB-011-01-BUG-Blocker.md",
            _item([], resolution="1. `tools/made.py` -- CREATE.", blocks="[12]", item_id=11),
        )
        self.write("planwise/Backlog/BB-012-01-BUG-Sample.md", _item(["python -B tools/made.py"]))
        self.write(
            "planwise/Backlog/BB-013-01-BUG-Done.md",
            _item(["python -B tools/missing.py"], item_id=13, status="COMPLETE"),
        )
        index = subprocess.run(
            [sys.executable, "-B", str(SCRIPTS_DIR / "generate_backlog_index.py"),
             "--config", str(self.config), "--write"],
            capture_output=True, text=True, encoding="utf-8", timeout=120, check=False,
        )
        self.assertEqual(index.returncode, 0, index.stdout + index.stderr)
        done = self.cli("--open")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(len([l for l in done.stdout.splitlines() if "item gates:" in l]), 2, done.stdout)
        self.assertNotIn("READS ", done.stdout)

    def test_a_design_file_takes_its_item_s_blockers(self):
        self.write(
            "planwise/Backlog/BB-011-01-BUG-Blocker.md",
            _item([], resolution="1. `tools/made.py` -- CREATE.", blocks="[12]", item_id=11),
        )
        self.write("planwise/Backlog/BB-012-01-BUG-Sample.md", _item([]))
        subprocess.run(
            [sys.executable, "-B", str(SCRIPTS_DIR / "generate_backlog_index.py"),
             "--config", str(self.config), "--write"],
            capture_output=True, timeout=120, check=True,
        )
        design = self.write("handover/12-design.md", "VERIFICATION: `python -B tools/made.py` -> ok\n")
        done = self.cli("--design", str(design))
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_an_input_that_cannot_be_read_exits_two(self):
        for arguments in (("--design", "no-such-design.md"), ("--id", "99")):
            with self.subTest(arguments=arguments):
                done = self.cli(*arguments)
                self.assertEqual(done.returncode, 2, done.stdout + done.stderr)


if __name__ == "__main__":
    unittest.main()
