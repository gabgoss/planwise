#!/usr/bin/env python3
"""Tests for the part tasks and the two gates of handlers/plan-discovery.md.

The handler tells a plan author which lint command each task kind runs. The
tests take those commands from the handler, fill the placeholders as the plan
author and the run do, and start the script. The clean Meta folder and its two
parts come from tests/test_lint_context_part.py, which owns their text.

Run with:  python -m pytest tests/test_discovery_part_tasks.py -q
"""

import re
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

TESTS = Path(__file__).resolve().parent
PLUGIN_ROOT = TESTS.parent / "plugins" / "planwise"
sys.path.insert(0, str(PLUGIN_ROOT / "scripts"))
sys.path.insert(0, str(TESTS))

# The modules, not their classes: an imported TestCase would run here a second time.
import discovery_repairs as repairs
import dispatch_preflight as preflight
import lint_verification_gates as plan_lint
import test_dispatch_preflight as preflight_tests
import test_lint_context_part as part_tests
import test_plan_build as build_tests

HANDLER = PLUGIN_ROOT / "handlers" / "plan-discovery.md"
ROUTER = PLUGIN_ROOT / "handlers" / "plan.md"
REFINE = PLUGIN_ROOT / "handlers" / "backlog-Part-4-Refine.md"
TEMPLATES = PLUGIN_ROOT / "templates"

COMMAND = 'python -B "{plugin_root}/scripts/lint_context_part.py" --config "{planwise_root}/config.yaml" '
FACTS, DESIGN, DESIGN_FOLDER, RATIFIED_FOLDER = COMMANDS = (
    COMMAND + '--stage facts "{part}"',
    COMMAND + '--stage design "{part}"',
    COMMAND + '--stage design --meta-dir "{meta_dir}"',
    COMMAND + '--stage ratified --meta-dir "{meta_dir}"',
)


def read(path):
    return path.read_text(encoding="utf-8")


def step(number):
    """The text of one Discovery step of the handler, its heading included."""
    match = re.search(rf"^## Discovery Step {number}: .*?(?=^## |\Z)", read(HANDLER), re.DOTALL | re.MULTILINE)
    if match is None:
        raise AssertionError(f"no Discovery Step {number}")
    return match.group(0)


def bullet(text, opening):
    """The one bullet that starts with `opening`, with the deeper bullets below it."""
    lines = text.splitlines()
    starts = [n for n, line in enumerate(lines) if line.lstrip().startswith(f"- {opening}")]
    if len(starts) != 1:
        raise AssertionError(f"{len(starts)} bullets, not 1: {opening!r}")
    first = starts[0]
    indent = len(lines[first]) - len(lines[first].lstrip())
    end = first + 1
    while end < len(lines) and lines[end].startswith(" " * (indent + 1)):
        end += 1
    return "\n".join(lines[first:end])


def handler_commands():
    """Each line of the first fence of Step 5."""
    return re.search(r"^```\n(.*?)^```$", step(5), re.DOTALL | re.MULTILINE).group(1).splitlines()


def task_rows():
    """The rows of the table of the task kinds: task name to its cells by column name."""
    lines = [line for line in step(5).splitlines() if line.startswith("|")]
    header, _, *rows = [[cell.strip() for cell in line.strip("|").split("|")] for line in lines]
    return {row[0]: dict(zip(header, row, strict=True)) for row in rows}


class HandlerCase(unittest.TestCase):
    def assert_holds(self, text, literals):
        for literal in literals:
            with self.subTest(literal=literal):
                self.assertIn(literal, text)


class TestLintCommands(HandlerCase):
    def setUp(self):
        folder = part_tests.TestMetaFolder("test_meta_clean_folder")
        self.addCleanup(folder.doCleanups)
        folder.setUp()
        self.folder = folder
        self.config = folder.root / "planwise" / "config.yaml"
        folder.write(self.config, "project:\n  name: Pantry\n")

    def run_command(self, command, part):
        """(exit code, output) of one command line of the handler, run as a process."""
        values = {
            "{plugin_root}": PLUGIN_ROOT, "{planwise_root}": self.config.parent,
            "{meta_dir}": self.folder.meta, "{part}": part,
        }
        program, *argv = shlex.split(command)
        self.assertEqual(program, "python")
        for name, value in values.items():
            argv = [arg.replace(name, value.as_posix()) for arg in argv]
        self.assertNotRegex(" ".join(argv), r"\{[a-z_]+\}")
        run = subprocess.run(
            [sys.executable, *argv], capture_output=True, text=True, encoding="utf-8", timeout=120, check=False)
        return run.returncode, run.stdout + run.stderr

    def test_fence_holds_the_four_commands(self):
        self.assertEqual(handler_commands(), list(COMMANDS))

    def test_each_command_exits_0_on_the_clean_folder(self):
        commands = handler_commands()
        self.assertEqual(len(commands), 4)
        for command in commands:
            parts = (self.folder.sprint, self.folder.reference) if "{part}" in command else (self.folder.sprint,)
            for part in parts:
                with self.subTest(command=command, part=part.name):
                    code, output = self.run_command(command, part)
                    self.assertEqual(code, 0, output)
                    self.assertIn("; 0 findings; ", output)
                    if "{meta_dir}" in command:
                        self.assertIn("coverage: 8 of 8 sections have a home", output)

    def test_an_open_question_fails_the_ratified_command_alone(self):
        text = part_tests.with_questions(self.folder.sprint_text, part_tests.QUESTION_1)
        self.folder.write(self.folder.sprint, text)
        codes = [self.run_command(command, self.folder.sprint)[0] for command in handler_commands()]
        self.assertEqual(codes, [0, 0, 0, 1])

    def test_the_scaffold_command_refuses_a_folder_that_is_not_ratified(self):
        commands = re.findall(r"`(python -B [^`\n]*lint_context_part\.py[^`\n]*)`", ratification_check())
        self.assertEqual(commands, [RATIFIED_FOLDER])
        code, output = self.run_command(commands[0], self.folder.sprint)
        self.assertEqual(code, 0, output)
        text = part_tests.with_questions(self.folder.sprint_text, part_tests.QUESTION_1)
        self.folder.write(self.folder.sprint, text)
        code, output = self.run_command(commands[0], self.folder.sprint)
        self.assertEqual(code, 1, output)

    def test_a_reading_before_the_change_stands_beside_the_expected_result(self):
        rule = bullet(step(5), "Each command of a Verification fence ran once")
        self.assert_holds(rule, (
            "One comment line below it holds that reading with its date, and the output after the work item is done",
            "The plan lint drops a second line",
            "A value that must not change reads",
            "A command whose subject does not exist yet reads",
        ))
        changed, kept, absent = forms = re.findall(r"`(# pre-edit: [^`]+)`", rule)
        self.assertEqual([self.plan_lint_reading(form) for form in forms], [(0, 3, None), (3, 3, 3), (None, 3, None)])
        self.assertIn("file absent", absent)
        self.assertEqual(self.plan_lint_reading("# pre-edit: 0 (2026-12-01)\n# expect: 3"), (0, None, None))
        self.assertNotIn("its real output is the expectation", step(5))
        self.assertNotIn("quotes the output", bullet(step(5), "Each command has its own result"))
        for first, second in ((changed, kept), (kept, absent)):
            text = part_tests.swap(self.folder.sprint_text, "# expect: 3 jars\n", f"{first}\n")
            self.folder.write(self.folder.sprint, part_tests.swap(text, "# expect: saved\n", f"{second}\n"))
            with self.subTest(first=first, second=second):
                code, output = self.run_command(DESIGN, self.folder.sprint)
                self.assertEqual(code, 0, output)
                self.assertIn("; 0 findings; ", output)

    def check_2(self, command, comment):
        """The Check 2 messages of the plan lint for one After gate, with its comment below it."""
        root = self.folder.root / "gates"
        task = root / "ABC-S01-01-01-Sonnet-Save.md"
        self.folder.write(root / "jars.txt", "jar\njar\n")
        self.folder.write(task, f"## Verification Commands\n\n**After:**\n```\n{command}\n{comment}\n```\n")
        return [found["message"] for found in plan_lint.lint_plan(root) if found["check"] == 2]

    def test_an_empty_reading_holds_a_control(self):
        rule = bullet(step(5), "Each command of a Verification fence ran once")
        self.assertIn("An empty reading also holds a control", rule)
        changed, _, absent = re.findall(r"`(# pre-edit: [^`]+)`", rule)
        search = "grep -c 'save jar' src/jars.py"
        for form in (changed, absent):
            with self.subTest(form=form):
                self.assertEqual(self.check_2(search, form), [])
                # The control of this test: the same form with its control cut.
                bare = re.sub(r"; control .*?(?= → )", "", form)
                self.assertNotEqual(bare, form)
                (message,) = self.check_2(search, bare)
                self.assertIn("it records no control run", message)
        (call,) = re.findall(r"``(control: `\{command\}` -> \{n\})``", rule)
        call = call.replace("{command}", "grep -c jar jars.txt").replace("{n}", "2")
        form = re.sub(r"control \(.*?\): 1", lambda _: call, changed)
        self.assertIn(call, form)
        self.assertEqual(self.check_2("python -m pantry save", form), [])
        self.assertEqual(self.plan_lint_reading(form), (0, 3, None))
        self.folder.write(
            self.folder.sprint, part_tests.swap(self.folder.sprint_text, "# expect: 3 jars\n", f"{form}\n"))
        code, output = self.run_command(DESIGN, self.folder.sprint)
        self.assertEqual(code, 0, output)

    def test_a_destructive_paid_or_user_only_command_is_a_user_run_line(self):
        rule = bullet(step(5), "Each command of a Verification fence ran once")
        self.assert_holds(rule, (
            "except a `user-run` one",
            "A command that changes live state, costs money or needs the user never runs in Discovery",
        ))
        (form,) = re.findall(r"`(# user-run: [^`]+)`", rule)
        line = form.replace("{command}", "python -m pantry wipe").replace("{result}", "5 jars left")
        self.assertNotIn("{", line)
        fence = re.search(r"#### Verification\n\n```[a-z]*\n(.*?)```", self.folder.sprint_text, re.DOTALL).group(1)
        for text, wanted in ((f"{line}\n", 0), ("# user-run:\n", 1)):
            with self.subTest(text=text):
                self.folder.write(self.folder.sprint, self.folder.sprint_text.replace(fence, text, 1))
                code, output = self.run_command(DESIGN, self.folder.sprint)
                self.assertEqual(code, wanted, output)

    def test_the_orchestration_body_holds_both_gate_commands(self):
        commands = re.findall(r"`(python -B [^`\n]+)`", gate_body("The Orchestration body"))
        self.assertEqual(commands, [DESIGN_FOLDER, RATIFIED_FOLDER])
        for command in commands:
            with self.subTest(command=command):
                code, output = self.run_command(command, self.folder.sprint)
                self.assertEqual(code, 0, output)

    def plan_lint_reading(self, comment):
        """(pre-edit value, expected value, invariant value) that the plan lint reads from a comment under a command."""
        task = self.folder.root / "task.md"
        self.folder.write(
            task, f"## Verification Commands\n\n**After:**\n```\npython -m pantry save\n{comment}\n```\n")
        (command,) = plan_lint.extract_file_commands(task, self.folder.root)
        note = plan_lint._note_for(command)
        expected = plan_lint._parse_expectation(note)
        return plan_lint._stated_pre_edit(note), expected and expected.value, plan_lint._stated_invariant(note)

    def add_overflow(self, source, own, number):
        """A part file with an overflow number, in the shape of the part `source`."""
        path = source.with_name(source.name.replace(f"-Part-{own}-", f"-Part-{number}-"))
        self.assertNotEqual(path, source)
        text = part_tests.swap(source.read_text(encoding="utf-8"), f"Context Part {own}:", f"Context Part {number}:")
        self.folder.write(path, text)
        return path

    def test_an_overflow_number_leaves_no_finding_used_or_not(self):
        size = bullet(step(2), "**Size.**")
        self.assertIn("Part k owns k+N, k+2N, k+3N and so on", size)
        series = re.search(r"With parts 1 and 2, Part 1 owns ([\d, ]+) and Part 2 owns ([\d, ]+)\.", size)
        self.assertIsNotNone(series)
        first, second = (numbers.split(", ") for numbers in series.groups())
        self.assertEqual((first, second), (["3", "5", "7"], ["4", "6", "8"]))
        parts = ((self.folder.sprint, 1, first, FACTS), (self.folder.reference, 2, second, DESIGN))
        for source, own, numbers, command in parts:
            paths = []
            for number in numbers[:2]:  # a second split of the same part takes the next number of its series
                paths.append(self.add_overflow(source, own, number))
                with self.subTest(used=number):
                    for line in (command, DESIGN_FOLDER, RATIFIED_FOLDER):
                        code, output = self.run_command(line, paths[-1])
                        self.assertEqual(code, 0, output)
                        self.assertIn("; 0 findings; ", output)
                    self.assertIn(f"checked {2 + len(paths)} parts", output)
            for path in paths:
                path.unlink()
        # The control: a part that depends on the unused number is a finding.
        path = self.add_overflow(self.folder.reference, 2, second[0])
        text = re.sub(r"(\*\*Depends On Parts:\*\*) .*", rf"\1 {first[0]}", path.read_text(encoding="utf-8"))
        self.folder.write(path, text)
        code, output = self.run_command(DESIGN_FOLDER, path)
        self.assertEqual(code, 1, output)
        self.assertIn(f"depends on Part {first[0]}, and no part file carries it", output)

    def add_moved_item(self):
        """The overflow part of Part 1, whose one work item came from there with its id W04."""
        path = self.add_overflow(self.folder.sprint, 1, 3)
        text = part_tests.cut(path.read_text(encoding="utf-8"), "### W02: ", "---\n\n## Decisions")
        text, rows = re.subn(r"^\| 02 \|.*\n", "", text, flags=re.MULTILINE)
        self.assertEqual(rows, 1)
        self.folder.write(path, text.replace("W01", "W04"))
        return path

    def test_a_moved_item_keeps_its_id(self):
        path = self.add_moved_item()
        self.assertEqual(set(re.findall(r"W[0-9]{2}", path.read_text(encoding="utf-8"))), {"W04"})
        for command in (DESIGN, DESIGN_FOLDER, RATIFIED_FOLDER):
            with self.subTest(command=command):
                code, output = self.run_command(command, path)
                self.assertEqual(code, 0, output)
                self.assertIn("; 0 findings; ", output)
        self.assert_holds(bullet(step(5), "What moves keeps its id or its name"), (
            "so a row and a Question cell still find it",
            "A new id is one that no file of the part holds, so an overflow file may start at `W04`",
        ))
        self.assertIn("The task finishes both", bullet(
            step(5), "An id or a name in two files of the part is an unfinished move, and `Split from` is an unfinished split"))

    def test_a_split_has_a_write_order_and_the_lint_passes_each_state(self):
        rule = bullet(step(5), "Write the second half first, in the overflow part")
        order = ("name its origin, such as `Split from W02.`", "Then trim the first half, which keeps its id",
                 "Then remove that sentence")
        self.assert_holds(rule, order)
        self.assertEqual(sorted(order, key=rule.index), list(order))
        self.assertIn("for `Split from`", bullet(step(5), "Before it returns, it searches the part"))
        origin = re.search(r"such as `([^`]+)`", rule).group(1).replace("W02", "W01")
        overflow = self.add_moved_item()
        done = overflow.read_text(encoding="utf-8")
        whole = self.folder.sprint_text
        started = part_tests.swap(done, "No loader exists.", f"{origin} No loader exists.")
        trimmed = part_tests.swap(whole, "The ledger format stands", "The format stands")
        for name, first, second in (("untrimmed", whole, started), ("trimmed", trimmed, started), ("done", trimmed, done)):
            facts = part_tests.facts_only(second)
            for stage, command, text in (("facts", FACTS, facts), ("design", DESIGN, second), ("folder", DESIGN_FOLDER, second)):
                with self.subTest(state=name, stage=stage):
                    self.folder.write(self.folder.sprint, first)
                    self.folder.write(overflow, text)
                    code, output = self.run_command(command, overflow)
                    self.assertEqual(code, 0, output)
                    self.assertIn("; 0 findings; ", output)

    def test_a_question_of_a_split_item_names_its_halves(self):
        rule = bullet(step(5), "After a split, each question block names each half that it concerns")
        self.assert_holds(rule, (
            ("In a consolidation or design run with no `## Repairs` section, no question row names the block yet,"
             " so its heading takes the ids"),
            "In any other run, the heading stays, and the `Recommendation:` line names them",
        ))
        self.assertIn("into the Resolution of each item that the block names", bullet(step(5), "It finishes one answer"))
        heading = re.search(r"`### (Q1\. W02, W04: )\{question\}`", rule).group(1).replace("W02, W04", "W01, W02")
        both = part_tests.swap(part_tests.QUESTION_1, "Q1. W01: ", heading)
        named = part_tests.swap(part_tests.QUESTION_1, "Labels hold accents", "It concerns W01 and W02")
        for block, shown in ((both, f"{heading}Which encoding?"), (named, "Q1. W01: Which encoding?")):
            with self.subTest(shown=shown):
                self.folder.write(self.folder.sprint, part_tests.with_questions(self.folder.sprint_text, block))
                code, output = self.run_command(DESIGN, self.folder.sprint)
                self.assertEqual(code, 0, output)
                self.assertRegex(output, rf"(?m)^OPEN .*{re.escape(shown)}")

    def test_the_last_search_finds_a_figure_that_was_not_measured(self):
        # The lint passes the word that a spawn prompt orders, so only the search of the task finds it.
        size = "| `pantry/load.py` | CREATE | 4.0 / ~1.5K tok |"
        self.folder.write(self.folder.sprint, part_tests.swap(
            self.folder.sprint_text, size, "| `pantry/load.py` | CREATE | unmeasured (not run yet) |"))
        code, output = self.run_command(DESIGN, self.folder.sprint)
        self.assertEqual(code, 0, output)
        self.assertIn("it searches the part for `TBD`, for `unmeasured (`, for `Split from` and for template text in braces",
                      bullet(step(5), "Before it returns, it searches the part"))

    def test_a_question_block_keeps_its_heading_when_it_moves(self):
        rule = bullet(step(5).partition("**A part over the limit:**")[2], "A question block moves with its item")
        self.assert_holds(rule, (
            "and keeps its heading as written",
            "A new block takes a `Q` number that no file of the part holds",
        ))
        self.assertNotIn("names a new item id", step(5))
        # The moved item keeps its id, so the heading of the block still names it.
        heading = "Q1. W04: Which encoding?"
        block = part_tests.swap(part_tests.QUESTION_1, "Q1. W01: Which encoding?", heading)
        path = self.add_moved_item()
        self.assertIn("### W04: ", path.read_text(encoding="utf-8"))
        folded = path.read_text(encoding="utf-8")
        self.folder.write(path, part_tests.with_questions(folded, block))
        for command in (DESIGN, DESIGN_FOLDER):
            code, output = self.run_command(command, path)
            self.assertEqual(code, 0, output)
            self.assertRegex(output, rf"(?m)^OPEN .*{re.escape(heading)}")
        code, output = self.run_command(RATIFIED_FOLDER, path)
        self.assertEqual(code, 1, output)
        self.assertIn(f"an open question: {heading}", output)
        self.assertIn("; 1 findings; ", output)
        self.folder.write(path, folded)  # the answer is folded, and the block is gone
        code, output = self.run_command(RATIFIED_FOLDER, path)
        self.assertEqual(code, 0, output)

    def test_a_finding_against_a_task_output_goes_to_a_task_that_can_repair_it(self):
        (first_step,) = re.findall(r"^1\. [^\r\n]*$", gate_body("The Orchestration body"), re.MULTILINE)
        self.assert_holds(first_step, (
            "Add a row for each finding without an open one", "run the rows until `status` exits 0",
            "After a finding or a repair, run the command again",
        ))
        self.assertNotIn("no row that can run", first_step)
        self.assertNotIn("goes to", first_step)
        before, after, always = repair_rules()[1:4]
        self.assert_holds(before, (
            "While the approaches gate reads `OPEN`",
            "the design task whose Output line names the part, or to the consolidation task of a `reference` part",
            "`has no home in a part` goes to the consolidation task whose Expected Output names that task output",
        ))
        self.assertIn("After it, a finding goes to the closing task", after)
        self.assert_holds(always, (
            "At any time", "an open code fence or a wrong folder of a task output goes to the reading task that wrote the file",
            "with `--place` after `add`",
            "the text names the old and the new path, and the write list of the prompt holds both",
        ))
        self.assertIn("which covers both paths of a wrong folder", repair_rules()[4])
        self.assertIn("A run over `place` rows alone takes no `--left-file` and needs no change report", repair_rules()[0])
        self.assertNotIn("the task output it names", "".join(repair_rules()))
        # The words of the step are the words of the lint: without the reference part, a section has no home.
        text = re.sub(r"(\*\*Depends On Parts:\*\*) .*", r"\1 none", self.folder.sprint_text)
        self.folder.write(self.folder.sprint, text)
        self.folder.reference.unlink()
        code, output = self.run_command(DESIGN_FOLDER, self.folder.sprint)
        self.assertEqual(code, 1, output)
        self.assertRegex(output, r"-META-[^\n]* coverage: [^\n]* has no home in a part")

    def test_a_consolidation_task_that_runs_again_keeps_the_design(self):
        self.assert_holds(bullet(step(5), "Before it writes, it reads each file"), (
            "Such a file is a draft, and the task goes over the whole of it with all its rules",
            "It keeps what is right, an earlier design",
            "it writes what is missing and repairs what is wrong",
        ))
        self.assertIn("It writes no design field, and it never empties a filled one",
                      bullet(step(5), "It writes the first pass of the template"))
        self.assertNotIn("leaves the design fields out", step(5))
        self.assertNotIn("interrupted run", step(5))
        self.assertIn("against its rows, its part, the parts it depends on and every `reference` part",
                      bullet(step(5), "It checks each item against"))
        self.assertIn("the last two rules of a consolidation task bind it too", step(5))
        shared = step(5).partition("**The rules of a design task:**")[0].rstrip().splitlines()[-2:]
        self.assertTrue(shared[0].startswith("- It writes no HTML comment into a part"), shared[0])
        self.assertTrue(shared[1].startswith("- Before it returns, it searches the part for `TBD`"), shared[1])
        # A new item without design fields beside designed ones: the facts pass, and the design task has work.
        source = re.search(r"^\*\*Source:\*\* [^\r\n]*$", self.folder.sprint_text, re.MULTILINE).group(0)
        item = (f"### W09: Count the jars\n\n{source}\n\n#### Summary\n\nA count.\n\n#### Problem\n\nNo count exists.\n\n"
                "#### Acceptance Criteria\n\n- [ ] The count reads 3\n\n")
        text = part_tests.swap(self.folder.sprint_text, "---\n\n## Decisions\n", f"{item}---\n\n## Decisions\n")
        self.folder.write(self.folder.sprint, text)
        code, output = self.run_command(FACTS, self.folder.sprint)
        self.assertEqual(code, 0, output)
        code, output = self.run_command(DESIGN, self.folder.sprint)
        self.assertEqual(code, 1, output)
        self.assertIn("W09", output)


class TestTaskKinds(HandlerCase):
    def test_each_kind_has_its_stage(self):
        rows = task_rows()
        stages = {task: re.findall(r"--stage ([a-z]+)", row["Lint command"]) for task, row in rows.items()}
        self.assertEqual(stages, {
            "consolidation": ["facts", "design"], "design": ["design"], "closing": ["ratified"],
        })
        self.assertIn("`--stage facts` for a sprint part, `--stage design` for a reference part",
                      rows["consolidation"]["Lint command"])
        self.assertEqual([task for task, row in rows.items() if "--meta-dir" in " ".join(row.values())], ["closing"])

    def test_a_plan_has_exactly_one_closing_task(self):
        self.assertEqual(task_rows()["closing"]["How many"], "exactly one")
        self.assertIn("The plan has exactly one closing task", step(6))
        texts = {path.name: read(path).lower() for path in (HANDLER, SCAFFOLD)}
        for name, text in texts.items():
            self.assertIn("the closing task", text)
            for gone in ("last closing task", "earlier closing task", "split closing task", "closing tasks"):
                with self.subTest(name=name, gone=gone):
                    # `design and closing tasks` names the kinds of the last sprint, not several closing tasks.
                    self.assertNotIn(gone, text.replace("design and closing tasks", ""))

    def test_the_closing_task_alone_runs_a_folder_command_and_placeholders(self):
        self.assertIn("No task but the closing task runs a folder command", step(6))
        self.assert_holds(step(5), (
            "No task but the closing task runs a folder command",
            "The plan author replaces {planwise_root}, {meta_dir} and {part}",
        ))

    def test_what_each_kind_depends_on(self):
        self.assertEqual({task: row["Depends on"] for task, row in task_rows().items()}, {
            "consolidation": ("the reading tasks whose outputs the part uses. For a `reference` part,"
                              " also the consolidation task of each part that Step 2 item 5 names for it"),
            "design": ("the consolidation task of its part, the consolidation task and the design task of each sprint"
                       " part that Step 2 item 5 names for it, and the consolidation task of each reference part"),
            "closing": "every reading task, every consolidation task and every design task",
        })
        self.assertIn(
            ("Each consolidation, design and closing task depends on the tasks that the table `The task kinds` of"
             " Step 5 names for it, in the form that Step 5 gives"), step(6))
        self.assertIn("takes the `cross-session:` or `cross-sprint:` form, with the full Task ID", step(5))
        self.assertIn("**The task kinds:**", step(5))
        self.assertIn("These dependencies hold no circle", bullet(step(2), "**Dependencies.**"))

    def test_the_input_of_the_closing_task_does_not_grow_with_the_parts(self):
        self.assert_holds(bullet(step(5), "It works by a search"), (
            "it reads no part in full",
            "An execution step tells it to search every part file on disk, overflow files included",
            "for the headings, the `**Depends On Parts:**` lines and the open questions",
            "it opens only the sections that an answer, a repair or a lint finding names",
            "and the items and parts that depend on them",
        ))
        # A runner reads each listed file in full, so a part that it searches stands behind a folder row.
        self.assertIn("Read every file listed in the Required Context table — fully",
                      read(PLUGIN_ROOT / "agents" / "task-runner.md"))
        self.assertIn("one row for a folder, because a runner reads each listed file in full",
                      bullet(step(5), "A scoped read is"))
        tasks = planned_tasks()
        rows = planned_reads(tasks[-1], tasks)
        self.assertEqual([row for row in rows if "-Part-" in row or "-META-S" in row], [])
        self.assertEqual(len([row for row in rows if row.endswith("/Outputs/")]), 2)

    def test_a_task_without_room_returns_partial_and_names_what_is_left(self):
        # A session without the `Repairs` table holds no gate body, so the task itself asks for the next prompt.
        self.assert_holds(bullet(every_kind_rules(), "When a task runs out of room"), (
            "it returns PARTIAL, and names all that is left, unread sources and unchecked items included",
            "It asks that the next prompt name this work, say that the rest is checked, and say which listed files to open",
            "A prompt that says so limits the run in the same way",
        ))

    def test_the_question_block_goes_last(self):
        rule = bullet(step(5), "It finishes one answer at a time")
        order = ("It folds the answer into the Resolution of each item that the block names, or into a Decisions row",
                 "It corrects the other sections of that item, and each item and part that depends on it",
                 "Then it removes the question block, as the last edit of that answer")
        self.assert_holds(rule, (*order, "A block that is gone marks a finished answer, and no run checks it again",
                                 "A question with no answer keeps its block"))
        places = [rule.index(words) for words in order]
        self.assertEqual(places, sorted(places))
        for gone in ("does not fold it twice", "already holds an answer", "finds already changed"):
            with self.subTest(gone=gone):
                self.assertNotIn(gone, step(5))

    def test_the_closing_task_has_two_sources_of_work(self):
        self.assert_holds(bullet(step(5), "Its work is each question block"), (
            "whose question row in the Recovery file holds an answer, and each row of its prompt",
            "A `## Repairs` section adds to the question blocks and replaces none",
            "The Question cell names the part, its overflow files included, and the heading of the block",
        ))
        self.assertIn("it checks the item and all that depends on it, and finishes what is missing",
                      bullet(step(5), "For a row, it checks the item and all"))

    def test_the_closing_task_adds_a_fact_only_under_the_rules_that_check_facts(self):
        lead = only_line(step(5), "**The rules of the closing task:**")
        self.assert_holds(lead, (
            ("It also carries the consolidation rules on the live re-check and its disposition, the `file:line`,"
             " the counts, the claims of absence and the false premises"),
            "These bind each finding, decision and work item that it adds",
        ))
        # Each rule that the sentence names is a rule of the consolidation task.
        rules = step(5).partition("**The rules of a consolidation task:**")[2].partition("**The rules of a design")[0]
        for opening in ("It re-checks each finding against the live tree", "It re-locates each `file:line`",
                        "It counts again each count", "A claim that something is absent", "A false premise of a source"):
            with self.subTest(opening=opening):
                self.assertTrue(bullet(rules, opening))
        path = "`references/verify-discovery-consolidation.md`"
        for kind in ("Consolidation", "Closing"):
            with self.subTest(kind=kind):
                self.assertIn(path, bullet(step(5), f"{kind}: the template"))
        self.assertTrue((PLUGIN_ROOT / path.strip("`")).is_file())

    def test_output_line_of_each_kind(self):
        text = step(5).partition("**The Output line of each task:**")[2].partition("**The Required Context")[0]
        self.assert_holds(text, (
            "A consolidation task and a design task name their part and its overflow series",
            "The closing task names every part and every overflow series",
        ))
        self.assertIn(
            "The Output line of each of those tasks follows `The Output line of each task` of Step 5", step(6))
        self.assertNotIn("its own part alone", read(HANDLER))

    def test_an_overflow_series_is_a_write_permission_and_no_expected_file(self):
        text = step(5).partition("**The Output line of each task:**")[2].partition("**The Required Context")[0]
        self.assert_holds(bullet(text, "The Expected Output of each of these tasks"), (
            "an overflow file exists only after a split", "an absent one is correct",
            "the orchestrator leaves an absent one out of the output check",
        ))
        self.assertIn("its Expected Output says that an absent overflow file is correct", step(6))
        fence = re.search(r"^  ```\n(.*?)^  ```$", text, re.DOTALL | re.MULTILINE)
        self.assertIsNotNone(fence)
        own = fence.group(1).replace("{Abbrev}", "PN").replace("{Topic}", "Jars")
        peer = own.replace("-Part-1-", "-Part-2-").replace("-Part-3-", "-Part-4-").replace("5, 7", "6, 8")
        with tempfile.TemporaryDirectory() as root:
            tasks, parts = [], []
            for name, entries in (("own", own), ("peer", peer)):
                entries = [line.strip().replace("{meta_dir}", root.replace("\\", "/")) for line in entries.splitlines()]
                parts.append([Path(entry.split(None, 1)[0]) for entry in entries])
                tasks.append(Path(root) / f"{name}.md")
                tasks[-1].write_text(
                    f"# Task\n\n**Output:** {', and '.join(f'`{entry}`' for entry in entries)}\n\n"
                    "**Context subtotal:** ~1K (reads) + ~0.1K (output) = ~1.1K\n", encoding="utf-8")

            def run(script, *argv):
                done = subprocess.run(
                    [sys.executable, "-B", str(PLUGIN_ROOT / "scripts" / script), *map(str, argv)],
                    capture_output=True, text=True, encoding="utf-8", timeout=120, check=False)
                return done.returncode, done.stdout + done.stderr

            overlap = ("dispatch_preflight.py", "overlap", "--candidate", tasks[0], "--running")
            code, output = run(*overlap, tasks[1])
            self.assertEqual(code, 0, output)
            self.assertIn("candidate output paths: 2", output)
            part, absent = parts[0]
            # The control: the first path of the series does count as a write.
            clash = Path(root) / "clash.md"
            clash.write_text(f"# Task\n\n**Output:** `{absent.as_posix()}`\n", encoding="utf-8")
            code, output = run(*overlap, clash)
            self.assertEqual(code, 1, output)
            part.parent.mkdir(parents=True)
            part.write_text("jar line\n" * 30, encoding="utf-8")
            check = ("check_expected_output.py", "--task", tasks[0], "--output", part)
            self.assertEqual(run(*check)[0], 0)
            self.assertEqual(run(*check, absent)[0], 2)

    def test_the_closing_task_repairs_any_part_and_follows_its_own_changes(self):
        self.assertIn("that a repair or a finding of the folder command names",
                      bullet(step(5), "It repairs any part"))
        self.assert_holds(bullet(step(5), "It follows its own changes"), (
            "in every part that depends on them", "Each `sprint` part depends on each `reference` part",
            ("For a finding of the folder command, it corrects each dependent item and part first,"
             " and the place that the finding names last"),
        ))

    def test_a_closing_task_leaves_a_task_output_and_an_open_question_alone(self):
        self.assert_holds(bullet(step(5), "An open code fence or a wrong folder"), (
            "is not its work", "a new open question waits for the user",
            "It reports both, and returns COMPLETE when no other finding is left",
        ))

    def test_every_task_kind_carries_the_repair_rule(self):
        self.assert_holds(bullet(every_kind_rules(), "Before it writes, it reads each file"), (
            "Such a file is a draft, and the task goes over the whole of it with all its rules",
            "It keeps what is right, an earlier design and the headings of a task output included",
            "it writes what is missing and repairs what is wrong",
            "A reading task goes over its sources again too",
        ))
        self.assertIn("and the rules of every task kind in Step 5", bullet(step(4), "Each reading task reads"))
        self.assertIn("Each task carries every rule that Steps 4 and 5 give its kind", step(6))

    def test_nothing_is_done_because_it_is_there(self):
        rules = every_kind_rules()
        self.assertIn("Before it writes", rules)
        for gone in ("is done", "does not check or count it again"):
            with self.subTest(gone=gone):
                self.assertNotIn(gone, rules)

    def test_both_sides_know_the_section_that_the_script_prints(self):
        rule = bullet(every_kind_rules(), "A `## Repairs` section of the prompt says")
        self.assert_holds(rule, (
            "what the run covers, which files it opens and what its status block names",
            "It wins over the rules of the task file and over the order to read every listed file",
        ))
        row = repairs.Row(1, "PN-S02-01-02", repairs.REPAIR, "the lid is wrong", repairs.OPEN, 0)
        block = repairs.prompt_block([row], repairs.choose_mode([row]), False)
        self.assertEqual(block.splitlines()[0], re.search(r"`([^`]+)`", rule).group(1))
        # The one phrase of the runner that the orchestrator acts on.
        self.assertIn("`nothing changed`", block)
        self.assertIn("When it says `nothing changed`, use `--unchanged` instead", repair_rules()[0])

    def test_the_handler_holds_no_bookkeeping_of_the_script(self):
        text = read(HANDLER)
        self.assertIn("| # | Task | Kind | Repair | State |", text)
        for gone in ("`rest checked`", "`cut off`", "`RUNNING`", "`DONE`", "| # | Task | Repair | State |", "left:",
                     "A change report goes to"):
            with self.subTest(gone=gone):
                self.assertNotIn(gone, text)

    def test_a_task_that_runs_again_reads_its_own_part_first(self):
        rule = bullet(step(5), "No row names an overflow path")
        self.assert_holds(rule, (
            "a reading task's own output or a consolidation task's own part",
            "The folder row covers such a file",
        ))
        first = next(line for line in every_kind_rules().splitlines() if line.startswith("- "))
        self.assert_holds(first, (
            "Before it writes, it reads each file of its own Output line that exists",
            "The closing task searches its files instead, and its own rules name its work",
        ))
        tasks = planned_tasks()
        for task in tasks:
            if task.kind == "consolidation":
                with self.subTest(part=task.part):
                    self.assertNotIn(series_entries(task.part)[0], planned_reads(task, tasks))

    def test_a_reference_part_that_depends_on_another_one_waits_for_it(self):
        tasks = planned_tasks()
        cell = task_rows()["consolidation"]["Depends on"]
        found = {task.part: [other.part for other in planned_dependencies(task, tasks, cell)
                             if other.kind == "consolidation"] for task in tasks if task.kind == "consolidation"}
        # Part 2 is a sprint part that depends on Part 1, and its consolidation task waits for no other part.
        self.assertEqual(found, {1: [], 2: [], 3: [], 4: [3]})

    def test_required_context_of_each_kind(self):
        text = step(5).partition("**The Required Context of each task:**")[2].partition("**A part over the limit:**")[0]
        rows = {kind: bullet(text, f"{kind}:") for kind in ("Consolidation", "Design", "Closing")}
        wanted = {
            "Consolidation": ("the template", "the reading outputs that its part covers", "the source roots"),
            "Design": ("the template", "its part", "the parts it depends on", "every `reference` part", "the source roots"),
            "Closing": ("the template", "every part", "the Recovery file", "the source roots", "as scoped reads",
                        "the `Outputs/` folder of each reading session"),
        }
        for kind, literals in wanted.items():
            self.assert_holds(rows[kind], literals)
        self.assertIn("For a `reference` part, also the parts it depends on", rows["Consolidation"])
        self.assert_holds(bullet(text, "A scoped read is"), (
            "An execution step says what it opens there",
            "In a source root, that is only the files that a finding or a Files Touched row names",
        ))
        self.assertIn(
            ("The Required Context of each task, a reading task included, holds the rows that Step 5 names,"
             " and no row names an overflow path"), step(6))

    def test_no_required_context_row_names_an_overflow_path(self):
        text = step(5).partition("**The Required Context of each task:**")[2].partition("**A part over the limit:**")[0]
        self.assert_holds(bullet(text, "No row names an overflow path"), (
            "a runner stops at a missing Required Context file",
            "The folder row covers such a file",
        ))
        rule = bullet(text, "Each reading, consolidation and design task has one folder row")
        self.assertIn("has one folder row, a scoped read", rule)
        (folder,) = re.findall(r"the folder `([^`]+)` for the other two", rule)
        self.assertIn(("The runner opens there only the files of its own Output line that exist and, for a consolidation"
                       " or design task, an overflow file of a listed part that exists"), rule)
        with tempfile.TemporaryDirectory() as root:
            plan = Path(root) / "Pantry"
            parts = plan / folder.replace("{Abbrev}", "PN")
            parts.mkdir(parents=True)
            names = [f"PN-Consolidated-Context-Part-{number}-Jars.md" for number in (1, 3)]
            (parts / names[0]).write_text("# Part 1\n", encoding="utf-8")
            task = plan / "Meta-PN" / "Sprint-02-Parts" / "Session-01-Design" / "PN-S02-01-02-Opus-Design.md"
            task.parent.mkdir(parents=True)
            # The folder row, then the control: a row for the overflow path, which is not on disk.
            for row, wanted, line in (("", 0, "resolved: "), (names[1], 1, "unresolved: ")):
                with self.subTest(row=row):
                    rows = "".join(f"| 1 | `../../Outputs/{name}` | READ |\n" for name in (names[0], row))
                    task.write_text(
                        f"# Task\n\n## Required Context\n\n| Priority | File | Role |\n|---|---|---|\n{rows}",
                        encoding="utf-8")
                    run = subprocess.run(
                        [sys.executable, "-B", str(PLUGIN_ROOT / "scripts" / "dispatch_preflight.py"), "upstream",
                         "--candidate", str(task), "--plan-root", str(plan)],
                        capture_output=True, text=True, encoding="utf-8", timeout=120, check=False)
                    self.assertEqual(run.returncode, wanted, run.stdout + run.stderr)
                    self.assertTrue(run.stdout.splitlines()[-1].startswith(line), run.stdout)

    def test_a_part_over_the_limit_has_a_repair(self):
        text = step(5).partition("**A part over the limit:**")[2].partition("**The rules of a consolidation task:**")[0]
        self.assert_holds(text, (
            "the same task moves whole work items into the overflow part",
            "whole decisions and conventions of a `reference` part",
            "That file takes the next unused number of the series",
            "runs its lint command on each file of the part, and it repeats the move until each file passes",
            "A work item that is over the limit by itself becomes two items, as the template splits an item",
            "its own header and dependencies", "its own Sessions table",
            "An overflow `sprint` part is one more sprint",
            "the design task of the original part designs each one",
            "the closing task folds the answers of each one",
            "Every task that writes a part carries this rule",
        ))
        self.assertIn("Split a larger item into two items", read(TEMPLATES / "consolidated-context-part.md"))
        self.assert_holds(bullet(step(4), "Headings:"), (
            "Each overflow series has one row", "That row stays as written",
        ))
        self.assertIn("Each overflow number is reserved once, after the last expected number", step(6))

    def test_a_false_premise_gets_no_heading_of_its_own(self):
        self.assert_holds(bullet(step(5), "A false premise of a source"), (
            "with no heading of its own", "`references/verify-discovery-consolidation.md`",
        ))

    def test_the_sources_line_names_what_the_lint_accepts(self):
        """The rule names task outputs only, and the lint refuses a live file on that line."""
        rule = bullet(step(5), "The Purpose says what the sprint delivers")
        self.assert_holds(rule, (
            "The Sources line lists every task output that the part cites, and no other file",
            "A live file stands in the text of the finding that it proves",
        ))
        self.assertNotIn("every file that the part cites", rule)
        case = part_tests.TestMetaFolder("test_meta_clean_folder")
        self.addCleanup(case.doCleanups)
        case.setUp()
        line = next(line for line in case.sprint_text.splitlines() if line.startswith("**Sources:** "))
        self.assertEqual(case.run_lint("--stage", "facts", case.sprint)[0], 0)
        case.write(case.sprint, part_tests.swap(case.sprint_text, f"{line}\n", f"{line}, `ledger-notes.md`\n"))
        code, lines, err = case.run_lint("--stage", "facts", case.sprint)
        self.assertEqual(code, 1, err)
        self.assertIn("no task output of Meta-FXP is named ledger-notes.md", "\n".join(lines))

    def test_neither_reference_asks_for_a_heading(self):
        for name in ("verify-cross-repo-fix-discipline.md", "verify-discovery-consolidation.md"):
            with self.subTest(name=name):
                text = discipline(name)
                self.assertNotIn("remise correction:", text)
                self.assertNotRegex(text, r"with an? [^.\r\n]*heading")
                self.assert_holds(text, (
                    "Decisions table", "no heading of its own", "what the source says, what the check shows and how it was checked"))
        # A runner that reads the short file alone can check a citation and a premise.
        self.assert_holds(discipline("verify-discovery-consolidation.md"), (
            "searches the live file for the cited symbol or phrase", "lists the members of the shipped package",
            "[verify-cross-repo-fix-discipline.md](verify-cross-repo-fix-discipline.md)"))

    def test_the_example_of_a_false_premise_passes_the_part_lint(self):
        """The CORRECT example of the reference in a part: the citation in a Problem, the correction in a Decisions row."""
        text = discipline("verify-cross-repo-fix-discipline.md")
        example = re.search(r"^> CORRECT .*?^> ```markdown\n(.*?)^> ```$", text, re.DOTALL | re.MULTILINE).group(1)
        example = re.sub(r"^> ?", "", example, flags=re.MULTILINE).replace("2026-MM-DD", "2026-12-01")
        values = {"{SdkFactory}": "LidFactory", "{ExternalSdk}": "Lids", "{pinned-version}": "1.2",
                  "{output-file.md}": part_tests.OUTPUT_NAME, "{section heading}": "Shelf Census"}
        for name, value in values.items():
            example = example.replace(name, value)
        self.assertNotIn("{", example)
        citation, _, table = example.partition("\n\n")
        header, separator, *rows = table.strip().splitlines()
        case = part_tests.PartCase()
        self.addCleanup(case.doCleanups)
        case.setUp()
        head = "| ID | Decision | Rationale | Source |\n|----|----------|-----------|--------|\n"
        self.assertEqual(f"{header}\n{separator}\n", head)
        (row,) = rows
        part = part_tests.swap(part_tests.SPRINT_PART, "No writer exists.\n", f"No writer exists.\n\n{citation}\n")
        part = part_tests.swap(part, "| P2 | Sort by shelf |", f"{row.replace('| P1 |', '| P3 |')}\n| P2 | Sort by shelf |")
        for stage in ("facts", "design", "ratified"):
            with self.subTest(stage=stage):
                case.assert_clean(part, "--stage", stage)
        # The control: the same correction under a heading of its own.
        for level in ("##", "####"):
            with self.subTest(level=level):
                headed = part_tests.swap(part, f"{citation}\n", f"{citation}\n\n{level} Task-brief premise correction\n\nIt is false.\n")
                self.assertEqual(case.lint_text(headed, "--stage", "facts")[0], 1)

    def test_acceptance_criteria_and_self_contained_items(self):
        self.assert_holds(step(5), (
            "It checks the Summary and the Acceptance Criteria against the chosen approach",
            ("it rewrites the Summary, the Resolution, the Files Touched table, the Verification fence"
             " and the Acceptance Criteria"),
            "No path under the Meta folder",
        ))


class TestGates(HandlerCase):
    def test_step_4_says_what_each_gate_blocks_and_accepts(self):
        self.assert_holds(bullet(step(4), "User-Action Gate:"), ("blocks the closing task", "blocks session end"))
        approaches, ratification = gate_body("The Orchestration body").splitlines()[2:4]
        self.assert_holds(approaches, (
            "| approaches |", "the path of each part", "the `OPEN` lines",
            "the coverage line with its count of whole-file deferrals",
        ))
        self.assert_holds(ratification, ("| ratification |", "`session end`", "`ratify`", "`reject`"))

    def test_the_orchestration_body_holds_the_steps_of_both_gates(self):
        body = gate_body("The Orchestration body")
        numbers = [int(number) for number in re.findall(r"^([0-9]+)\. ", body, re.MULTILINE)]
        self.assertEqual(numbers, list(range(1, 9)))
        self.assert_holds(body, (
            "It must exit 0. Add a row for each finding without an open one",
            "It must exit 0. Treat each finding as in step 1",
            "Ask the user first to approve or change the approaches, so a run with no open question still asks",
            "Each open question of a part is one more question, with its options and its recommendation",
            "Write each answer into the Recovery file, one question row each",
            "Claude never answers a gate for the user",
            "A gate with an unanswered question stays `OPEN`",
        ))
        self.assertIn("The Orchestration holds the numbered steps of both gates", step(6))

    def test_step_4_states_of_a_gate(self):
        self.assert_holds(step(4), (
            "The Recovery file holds one OPEN row for each gate from the start",
            "A change is an answer",
            "`add` the user's reason as a row for the closing task",
        ))

    def test_a_reject_leaves_the_ratification_gate_open(self):
        body = gate_body("The Orchestration body")
        self.assertIn("| steps 6 to 8 |", body.splitlines()[3])
        gate = body[body.index("\n6. "):]
        self.assert_holds(gate, (
            "It never reads `REJECTED`",
            "The gate stays `OPEN`",
            "`add` the user's reason as a row for the closing task, and then write the reason beside the answer",
            "each round has its own question row",
            "On `reject`, run that row",
            "When `status` exits 0, go back to step 5 and ask the gate again",
        ))
        for gone in ("the gate row reads `REJECTED`", "the session stops", "set the row to OPEN"):
            with self.subTest(gone=gone):
                self.assertNotIn(gone, gate)

    def test_ratify_is_asked_in_every_round(self):
        self.assert_holds(only_line(gate_body("The Orchestration body"), "6. "), (
            "While this gate reads `OPEN`, ask for `ratify` or `reject` in every round",
            "An answer of an earlier round does not count, and each round has its own question row",
        ))

    def test_ratify_ends_the_procedure_and_each_reject_step_says_so(self):
        body = gate_body("The Orchestration body")
        steps = dict(re.findall(r"^([0-9]+)\. ([^\r\n]*)$", body, re.MULTILINE))
        self.assertIn("On `ratify`, write the answer. The gate reads `RATIFIED`, and this procedure ends here.", steps["6"])
        for number in ("7", "8"):
            with self.subTest(step=number):
                self.assertTrue(steps[number].startswith("On `reject`, "), steps[number])
        self.assertTrue(
            steps["5"].startswith("When the closing task reads COMPLETE and `status` exits 0, "), steps["5"])

    def test_the_orchestration_body_says_where_to_start_after_a_clear(self):
        body = gate_body("The Orchestration body")
        line = only_line(body, "After a `/clear`")
        self.assert_holds(line, (
            "first look in `Repairs` for an answer that no question row holds",
            "Write its question row, and do not ask that question again",
            "Then run, in dependency order, each task of the session that does not read COMPLETE",
            "and each row that can run, except the closing task while the approaches gate reads `OPEN`",
            "Then go to step 1 when the approaches gate reads `OPEN`",
            "Ask a question of step 3 only when it has no answer yet. Step 6 always asks",
            "Go to step 5 when it reads `RATIFIED`",
            "When the ratification gate reads `RATIFIED` too, this procedure has ended",
        ))
        self.assertNotIn("ask only the questions", line)
        # A dispatched task reads IN_PROGRESS, so no condition of the procedure may test for `pending`.
        self.assertIn("5. Mark task IN_PROGRESS in recovery file", read(PLUGIN_ROOT / "handlers" / "run.md"))
        self.assertNotIn("pending", line)
        self.assertNotRegex(body, r"(?:is|are|reads?) `?(?:pending|PENDING)")

    def test_the_repairs_table_is_the_only_record_of_a_repair(self):
        lead, _, _, _, override = repair_rules()
        self.assert_holds(lead, (
            "the only record of the work that a task still owes",
            "Only this script writes it",
            ("Before any dispatch, add one for each finding, each answer that needs work and each reject reason."
             " Its full text goes into a scratch file, or to stdin with `-` as FILE. Never quote it in the command"),
            "comes once for each run of a task of this plan, a first run included, directly before its dispatch",
            "only when no run of that task is in flight",
            "Paste the printed block into the prompt as it stands",
            "When the task has no open row, the prompt gets no block",
            "For the closing task, `start` exits 2 while a task that it depends on has an open row: run that row first",
            "directly after every return",
            "A first run with no rows takes it only for `PARTIAL`, with no change report",
            "the change report, which is every item that the status block names, for `BLOCKED` too",
            ("Exit 1 means that a row needs work. Run the task of the first row that can run. When none can run, run"
             " each task that the first waiting row names. Then ask again"),
            "Exit 0 means that no row is open, or that the approaches gate alone holds each one back",
            "After a `/clear`, a row in flight is a run that was cut off, and `start` handles it",
            "Run one command at a time. Exit 2 means that nothing changed",
            "never edit the table by hand",
            "The task of a row may sit in another session, and a COMPLETE task keeps its status row",
        ))
        self.assertIn("another COMPLETE session first needs the user's yes", override)
        body = gate_body("The Orchestration body")
        self.assertLess(body.index("**Repairs:**"), body.index("\n1. "))
        self.assertIn("ends with the empty `Repairs` table", step(6))

    def test_a_refused_spawn_takes_no_second_start(self):
        rule = bullet(repair_rules()[0], "`start --task ID`")
        self.assert_holds(rule, (
            "When the spawn itself is refused, no run began, so the repaired prompt keeps the same block and takes no second `start`",
        ))
        # A second `start` reads the rows as a run that was cut off, so no sentence may ask for one before each try.
        self.assertNotRegex(gate_body("The Orchestration body"), r"`start[^\r\n.]*every dispatch")

    def test_no_step_tests_the_state_of_a_row(self):
        # `status` answers that question. A test for `OPEN` alone would let a row in flight slip through.
        self.assertNotRegex(gate_body("The Orchestration body"), r"no row reads `OPEN`|(?:each|the|its|an?) `OPEN` rows?\b")

    def test_an_answer_that_needs_a_row_is_added_before_its_question_row(self):
        rule = only_line(gate_body("The Orchestration body"), "**An answer that needs a row**")
        order = ("First `add` the row for the closing task", "Then write the question row")
        self.assert_holds(rule, (
            *order, "is a change, an answer after the approaches gate or a `reject`",
            "its text names the gate, the question, the person and the date, and gives the answer in full",
        ))
        self.assertLess(*map(rule.index, order))

    def test_a_row_that_cannot_run_stops_the_procedure(self):
        self.assert_holds(repair_rules()[0], (
            ("When a row cannot run, because its task or a task that it waits for returned BLOCKED, or a yes of the user is missing,"
             " this procedure stops: ask no gate, and tell the user what waits"),
        ))

    def test_an_unfinished_first_run_is_not_cut_short(self):
        self.assertNotIn("status row of the task reads", repair_rules()[0])
        for gone in ("whole task", "says `repair`", "says that this is a repair"):
            with self.subTest(gone=gone):
                self.assertNotIn(gone, read(HANDLER))
        # An unfinished first run is not cut short: the one rule asks for the rest of the work, rows or none.
        rule = bullet(every_kind_rules(), "Before it writes, it reads each file")
        self.assertIn("it writes what is missing", rule)
        self.assertNotIn("COMPLETE", rule)

    def test_a_change_of_an_approach_is_a_row_for_the_closing_task(self):
        body = gate_body("The Orchestration body")
        self.assertIn("A change is an answer that needs a row", only_line(body, "4. "))
        self.assertIn("is a change", only_line(body, "**An answer that needs a row**"))

    def test_the_question_cell_names_the_place_of_the_question(self):
        self.assertIn("Its Question cell names the question's place", only_line(gate_body("The Orchestration body"), "4. "))
        self.assertIn(
            ("For a question of a part, the Question cell holds the part number and the heading of the question block"
             " as written. That number stands for the part with all its overflow files, which the Master Plan lists"),
            only_line(gate_body("The Recovery body"), "One row per question."))

    def test_a_deferral_is_no_answer(self):
        answers = only_line(gate_body("The Orchestration body"), "4. ")
        self.assert_holds(answers, (
            ("A deferral, or no reply at all, is no answer: its question row reads `DEFERRED` or `no answer`"
             " until an answer replaces it, and the gate in its Gate cell stays `OPEN`"),
            "When such a question row is left, tell the user what waits, and stop there",
            ("When every question of the approaches gate has an answer, repeat step 1 until its command and `status`"
             " both exit 0. Then that gate reads `RATIFIED`"),
        ))
        template = read(TEMPLATES / "recovery.md")
        self.assertIn("`DEFERRED` and `no answer` are not answers", template)

    def test_the_bodies_keep_the_answer_rules_of_the_templates(self):
        orchestration, recovery = gate_body("The Orchestration body"), gate_body("The Recovery body")
        self.assertIn("in the user's own words", only_line(orchestration, "4. "))
        self.assertIn("never records a recommendation as the user's answer",
                      only_line(orchestration, "Claude never answers a gate"))
        self.assert_holds(only_line(recovery, "One row per question."), (
            "every row of one prompt before any dispatch",
            "Answered By names the person, never the agent, and reads `n/a` for `no answer`",
            "Rationale reads `none given` when the user gave no reason",
        ))
        rows = [line for line in recovery.splitlines() if "| OPEN |" in line]
        self.assertEqual(len(rows), 2)
        for row in rows:
            with self.subTest(row=row):
                self.assertTrue(row.endswith("| see the question rows below |"))

    def test_an_open_question_after_the_approaches_gate_goes_to_the_user(self):
        self.assert_holds(repair_rules()[2], (
            "An open question belongs to the ratification gate, and gets no row before its answer",
            "Ask the user that question alone, as in steps 2 to 4, with `ratification` in its Gate cell",
            "The approaches gate keeps `RATIFIED`",
        ))

    def test_no_step_of_the_gates_marks_a_task_as_pending(self):
        body = gate_body("The Orchestration body")
        self.assertIn("COMPLETE", body)
        for gone in ("pending", "in its prompt", "with the report in the prompt", "goes back to"):
            with self.subTest(gone=gone):
                self.assertNotIn(gone, body)

    def test_the_override_row_has_the_form_that_the_run_handler_reads(self):
        """No script reads the row, so its form is the form of handlers/run.md Step 4.0."""
        heading, example = "### Prior-Sprint Outputs Override", repair_rules()[4]
        run = section(PLUGIN_ROOT / "handlers" / "run.md", heading)
        header, _, form = [line for line in run.splitlines() if line.startswith("|")]
        self.assertIn(f"`{heading}`", example)
        self.assertIn(f"`{header}`", example)
        (row,) = re.findall(r"such as `(\|[^`]+\|)`", example)
        cells, wanted = ([cell.strip() for cell in line.strip("|").split("|")] for line in (row, form))
        self.assertEqual(len(cells), len(wanted))
        shapes = {"{path}": ".+", "{Abbrev} S{XX}-{YY}": r"[A-Z]+ S\d\d-\d\d",
                  "M (+{ins} -{del})": r"M \(\+\d+ -\d+\)", "user": "user"}
        self.assertEqual(wanted[:4], list(shapes))
        for cell, shape in zip(cells, shapes.values(), strict=False):
            with self.subTest(cell=cell):
                self.assertRegex(cell, rf"\A{shape}\Z")

    def test_the_orchestrator_reads_the_open_questions_of_a_part(self):
        self.assert_holds(bullet(step(4), "Context Boundary:"), (
            "beside it: the orchestrator reads the `## Open Questions` section of each part",
            "no other section of it",
        ))
        self.assert_holds(gate_body("The Orchestration body"), (
            "Read the `## Open Questions` section of each part, and no other section of it",
            "with its options and its recommendation",
        ))

    def test_step_6_names_both_gates_and_measures_no_part(self):
        text = step(6)
        self.assert_holds(text, ("approaches gate", "ratification gate"))
        rows = [line for line in text.splitlines() if line.startswith("[ ] ")]
        self.assertGreater(len(rows), 10)
        self.assertEqual([row for row in rows if "measure_files.py" in row], [])


def gate_body(opening):
    """The first fence of Step 4 below the line that starts with `opening`. A longer fence may hold another one."""
    match = re.search(rf"^{re.escape(opening)}[^\n]*\n\n(`{{3,}})\n(.*?)^\1$", step(4), re.DOTALL | re.MULTILINE)
    assert match, f"no fence below {opening!r}"
    return match.group(2)


def repair_rules():
    """The rule of the `Repairs` table in the Orchestration body: the text on the script, then where a row goes, by bullet."""
    text = gate_body("The Orchestration body").partition("**Repairs:** ")[2].partition("\n**An answer that needs a row**")[0]
    lead, _, rest = text.partition("\n\n**Where a row goes:**\n\n")
    bullets = rest.strip().splitlines()
    assert len(bullets) == 4 and all(line.startswith("- ") for line in bullets), bullets
    return [lead, *bullets]


def filled(text, closing, meta_dir, planwise_root="."):
    """`text` of the Orchestration body as a plan author writes it: only `{plugin_root}` stays."""
    assert "{closing task id}" in text or "{meta_dir}" in text, text
    for name, value in (("{closing task id}", closing), ("{meta_dir}", meta_dir), ("{planwise_root}", planwise_root)):
        text = text.replace(name, value)
    return text


def every_kind_rules():
    """The rules that Step 5 gives every task kind."""
    rules = step(5).partition("**The rules of every task kind**, the reading task included:")[2]
    return rules.partition("**The rules of a consolidation task:**")[0]


def gate_tables(text, heading="## User-Action Gate"):
    """Each table of the section `heading`: its header cells and its rows."""
    section_text = re.search(rf"^{re.escape(heading)}.*?(?=^## |\Z)", text, re.DOTALL | re.MULTILINE).group(0)
    tables = []
    for table in re.findall(r"(?:^\|[^\n]*\n)+", section_text, re.MULTILINE):
        header, _, *rows = [[cell.strip() for cell in line.strip("|").split("|")] for line in table.splitlines()]
        tables.append((header, rows))
    return tables


def gate_rows(text, heading="## User-Action Gate"):
    """The rows of the first table of the section `heading`: one dict of cells for each."""
    section_text = re.search(rf"^{re.escape(heading)}.*?(?=^## |\Z)", text, re.DOTALL | re.MULTILINE).group(0)
    table = re.search(r"(?:^\|[^\n]*\n)+", section_text, re.MULTILINE).group(0)
    header, _, *rows = [[cell.strip() for cell in line.strip("|").split("|")] for line in table.splitlines()]
    return [dict(zip(header, row, strict=True)) for row in rows]


def gated_session(tmp_path, capsys):
    """Build a gated session: its closing task id, the filled gate body, its Recovery file and its Orchestration."""
    heading, recovery_doc = "## User-Action Gate", "S01-01-RECOVERY"
    assert f"<!-- section: {heading} -->" in step(4)
    closing = f"{build_tests.META}-S01-01-02"
    procedure = filled(gate_body("The Orchestration body"), closing, "planwise/Plans/Pantry/Meta-PN", "planwise")
    bodies_of = {
        build_tests.ORCH_DOC: procedure,
        recovery_doc: gate_body("The Recovery body"),
    }
    spec = build_tests.meta_spec()
    spec["sprints"][0]["sessions"][0]["optional_sections"] = ["User-Action Gate"]
    index = build_tests.index_of(tmp_path, spec)
    skip = set().union(*(build_tests.under(index, doc, heading) for doc in bodies_of))
    assert {doc for doc, _ in skip} == set(bodies_of)
    bodies = build_tests.bodies_set(index, skip=skip)
    for doc, text in bodies_of.items():
        bodies = build_tests.add_keys(bodies, doc, f"<!-- section: {heading} -->\n\n{text}")
    build = build_tests.meta_build(tmp_path, capsys, spec, bodies)
    code, out = build_tests.full_run(build)
    assert code == 0, out
    recovery = read(next(build.root.rglob("*-S01-01-Recovery.md")))
    orchestration = read(next(build.root.rglob("*-S01-01-Orchestration.md")))
    return closing, procedure, recovery, orchestration


def test_the_gate_bodies_build_one_open_row_for_each_gate(tmp_path, capsys):
    closing, procedure, recovery, orchestration = gated_session(tmp_path, capsys)
    assert [(row["Gate"], row["Status"]) for row in gate_rows(recovery)] == [
        ("approaches", "OPEN"), ("ratification", "OPEN")]
    assert "{run:gate" not in recovery
    assert "| Gate | Question | Answer | Answered By | Date | Rationale |" in recovery
    assert [(header, len(rows)) for header, rows in gate_tables(recovery)] == [
        (["Gate", "Status", "Date Asked", "Answer"], 2),
        (["Gate", "Question", "Answer", "Answered By", "Date", "Rationale"], 0),
        (["#", "Task", "Kind", "Repair", "State"], 0),
    ]
    lead, *rules = repair_rules()
    lead = filled(lead, closing, "planwise/Plans/Pantry/Meta-PN")
    assert [rule for rule in (lead, *rules) if rule not in orchestration] == []
    assert [(row["Gate"], row["Blocks Task"]) for row in gate_rows(orchestration)] == [
        ("approaches", closing), ("ratification", "`session end`")]
    steps = [line for line in procedure.splitlines() if re.match(r"[0-9]+\. ", line)]
    assert len(steps) == 8
    assert [line for line in steps if line not in orchestration.splitlines()] == []
    assert read(TEMPLATES / "recovery.md").count("| Gate | Status | Date Asked | Answer |") == 1
    header = "| Gate | Blocks Task | Hands the User | Allowed Answers | After the Answer | No Answer |"
    assert header in read(TEMPLATES / "orchestration.md") and header in orchestration


def test_the_override_row_covers_the_finding_of_the_prior_sprint_guard(tmp_path, capsys):
    """The guard of the run handler lists the repaired file, and the row of the handler covers that finding."""
    _, _, recovery, _ = gated_session(tmp_path, capsys)
    root = tmp_path / "project"
    plan = root / "planwise" / "Plans" / "Pantry" / "Meta-PN"
    sessions = [plan / "Sprint-01-Reading" / "Session-01-Sources", plan / "Sprint-02-Parts" / "Session-01-Design"]
    output = sessions[0] / "Outputs" / "PN-META-S01-01-01-Jars.md"
    files = {
        root / "planwise" / "config.yaml": "project:\n  name: Pantry\n",
        output: "## Jars\n\n```\njar\n",
        sessions[0] / "Outputs" / "PN-S01-01-Summary.md": "# Summary\n",
        sessions[1] / "PN-S02-01-Recovery.md": recovery,
        plan / "PN-META-Master-Plan.md": (
            "# Plan\n\n## Session Completion Tracking\n\n| Sprint | Session | Status | Summary File |\n|---|---|---|---|\n"
            "| S01 | 01 | COMPLETE | `Sprint-01-Reading/Session-01-Sources/Outputs/PN-S01-01-Summary.md` |\n"
            "| S02 | 01 | IN_PROGRESS | - |\n"),
    }
    for path, text in files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")

    def git(*argv):
        subprocess.run(["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@example.com",
                        "-c", "core.autocrlf=false", "-c", "commit.gpgsign=false", *argv],
                       check=True, capture_output=True, timeout=120)

    def guard():
        run = subprocess.run(
            [sys.executable, "-B", str(PLUGIN_ROOT / "scripts" / "check_prior_sprint_outputs.py"),
             "--config", str(root / "planwise" / "config.yaml"), "--current-session", str(sessions[1])],
            cwd=root, capture_output=True, text=True, encoding="utf-8", timeout=120, check=False)
        return run.returncode, run.stdout + run.stderr

    git("init", "-q")
    git("add", "-A")
    git("commit", "-q", "-m", "base")
    code, report = guard()
    assert code == 0, report
    assert "1 COMPLETE session Outputs/ dirs checked" in report
    with output.open("a", encoding="utf-8", newline="\n") as stream:
        stream.write("```\n")
    code, report = guard()
    assert code == 1, report
    (path,) = re.findall(r"path: +(.+)", report)
    change = " ".join(re.search(r"change: +(\w+) +(\([^)]+\))", report).groups())

    # The row of the handler, with the values of this repair, at the end of the gate section that the build wrote.
    rule = repair_rules()[4]
    (heading,), (header,) = re.findall(r"`(### [^`]+)`", rule), re.findall(r"in the table `([^`]+)`", rule)
    row = re.search(r"such as `([^`]+)`", rule).group(1)
    assert change in row  # the same form as the guard prints
    row = part_tests.swap(row, "the path", path.strip())
    recovery_file = sessions[1] / "PN-S02-01-Recovery.md"
    anchor = "| # | Task | Kind | Repair | State |\n|---|------|------|--------|-------|\n"
    text = part_tests.swap(recovery, anchor, f"{anchor}\n{heading}\n\n{header}\n|---|---|---|---|---|\n{row}\n")
    recovery_file.write_text(text, encoding="utf-8")
    tables = gate_tables(read(recovery_file))
    assert [len(rows) for _, rows in tables] == [2, 0, 0, 1]
    covered = {cells[0] for cells in tables[3][1]}
    assert covered == {found.strip() for found in re.findall(r"path: +(.+)", guard()[1])}


# The plan of TestWholePlan: each part with its kind, its topic and the parts it depends on.
PLAN_PARTS = {1: ("sprint", "Jars", ()), 2: ("sprint", "Lids", (1,)),
              3: ("reference", "Rules", ()), 4: ("reference", "Names", (3,))}
PLAN_META = f"{'/'.join(build_tests.PLAN_DIR)}/Meta-{build_tests.META}"
READING_OUTPUTS = f"{PLAN_META}/Sprint-01-Reading/Session-01-Sources/Outputs/"
READING_SPRINT, PARTS_SPRINT = 1, 2


class PlannedTask:
    def __init__(self, sprint, number, kind, part=None, reads=()):
        self.sprint, self.number, self.kind, self.part = sprint, number, kind, part
        self.covers = reads  # a reading task: the parts whose sources it reads
        self.doc = f"S{sprint:02d}-01-{number:02d}"
        self.id = f"{build_tests.META}-{self.doc}"
        self.name = f"{kind.capitalize()}{PLAN_PARTS[part][1] if part else 'Sources' if reads else 'Parts'}"

    def reading_outputs(self):
        return {part: f"{READING_OUTPUTS}{self.id.replace('-S', '-META-S')}-{PLAN_PARTS[part][1]}.md"
                for part in self.covers}


def planned_tasks():
    """Two reading tasks, then what the `How many` cells of the task kinds ask for."""
    assert task_rows()["closing"]["How many"] == "exactly one"
    tasks = [PlannedTask(READING_SPRINT, 1, "reading", reads=(1,)),
             PlannedTask(READING_SPRINT, 2, "reading", reads=(2, 3, 4))]
    kinds = [("consolidation", part) for part in PLAN_PARTS]
    kinds += [("design", part) for part, (kind, _, _) in PLAN_PARTS.items() if kind == "sprint"]
    kinds.append(("closing", None))
    for number, (kind, part) in enumerate(kinds, 1):
        tasks.append(PlannedTask(PARTS_SPRINT, number, kind, part))
    return tasks


def planned_dependencies(task, tasks, cell):
    """The tasks that `cell`, the `Depends on` cell of the kind of `task`, names for it."""
    def of(kind, parts=PLAN_PARTS):
        return [other for other in tasks if other.kind == kind and (other.part in parts or other.part is None)]

    needs = PLAN_PARTS[task.part][2] if task.part else ()
    references = [part for part, (kind, _, _) in PLAN_PARTS.items() if kind == "reference"]
    meanings = {
        "the reading tasks whose outputs the part uses": [r for r in of("reading") if task.part in r.covers],
        "For a `reference` part, also the consolidation task of each part that Step 2 item 5 names for it":
            of("consolidation", needs) if task.part in references else [],
        "the consolidation task of its part": of("consolidation", [task.part]),
        "the consolidation task and the design task of each sprint part that Step 2 item 5 names for it":
            of("consolidation", needs) + of("design", needs),
        "the consolidation task of each reference part": of("consolidation", references),
        "every reading task": of("reading"),
        "every consolidation task": of("consolidation"),
        "every design task": of("design"),
    }
    named = {other.id: other for words, others in meanings.items() if words in cell for other in others}
    return [other for other in tasks if other.id in named]


def series_entries(part):
    """The two Output entries of one part: the fence of the handler, filled for the parts of this plan."""
    text = step(5).partition("**The Output line of each task:**")[2]
    own, rest = re.search(r"^  ```\n(.*?)\n  ```$", text, re.DOTALL | re.MULTILINE).group(1).splitlines()
    count = len(PLAN_PARTS)
    rest = part_tests.swap(rest, "-Part-3-", f"-Part-{part + count}-")
    rest = part_tests.swap(rest, "5, 7", f"{part + 2 * count}, {part + 3 * count}")
    rest = part_tests.swap(rest, "steps of 2", f"steps of {count}")
    values = {"-Part-1-": f"-Part-{part}-", "{meta_dir}": PLAN_META, "{Abbrev}": build_tests.META,
              "{Topic}": PLAN_PARTS[part][1]}
    entries = [own.strip(), rest.strip()]
    for name, value in values.items():
        entries = [entry.replace(name, value) for entry in entries]
    return entries


def planned_outputs(task):
    if task.kind == "reading":
        return list(task.reading_outputs().values())
    return [entry for part in ((task.part,) if task.part else PLAN_PARTS) for entry in series_entries(part)]


def planned_reads(task, tasks):
    """The Required Context paths of a task: each phrase of its Step 5 bullet, with the paths that it means."""
    text = step(5).partition("**The Required Context of each task:**")[2].partition("**A part over the limit:**")[0]
    own_folder = bullet(text, "Each reading, consolidation and design task has one folder row")
    if task.kind == "reading":
        assert "the `Outputs/` folder of its session for a reading task" in own_folder
        return ["src/orchard/ledger.py", READING_OUTPUTS]
    rule = bullet(text, f"{task.kind.capitalize()}:")
    if task.kind != "closing":
        rule += own_folder
    parts = {part: series_entries(part)[0] for part in PLAN_PARTS}
    outputs = {part: path for other in tasks for part, path in other.reading_outputs().items()}
    kind, _, needs = PLAN_PARTS[task.part] if task.part else ("", "", ())
    if (task.kind, kind) == ("consolidation", "sprint"):
        needs = ()
    folder = [f"{PLAN_META}/Outputs/"]
    references = [parts[part] for part, (other, _, _) in PLAN_PARTS.items() if other == "reference"]
    meanings = {
        "consolidation": {
            "`references/verify-discovery-consolidation.md`":
                ["{plugin_root}/references/verify-discovery-consolidation.md"],
            "the reading outputs that its part covers": [outputs.get(task.part)],
            "For a `reference` part, also the parts it depends on": [parts[part] for part in needs],
            "the folder `Meta-{Abbrev}/Outputs/` for the other two": folder,
        },
        "design": {
            "its part": [parts.get(task.part)],
            "the parts it depends on": [parts[part] for part in needs],
            "every `reference` part": references,
            "the folder `Meta-{Abbrev}/Outputs/` for the other two": folder,
        },
        "closing": {
            "`references/verify-discovery-consolidation.md`":
                ["{plugin_root}/references/verify-discovery-consolidation.md"],
            "the Recovery file": [f"{PLAN_META}/Sprint-02-Parts/Session-01-Design/{build_tests.META}-S02-01-Recovery.md"],
            "as scoped reads, the folder `Meta-{Abbrev}/Outputs/` with every part": folder,
            "the `Outputs/` folder of each reading session": [READING_OUTPUTS],
        },
    }[task.kind]
    meanings = {"the template": ["{plugin_root}/templates/consolidated-context-part.md"], **meanings,
                "the source roots": ["src/orchard/"]}
    assert [words for words in meanings if words not in rule] == []
    return list(dict.fromkeys(path for paths in meanings.values() for path in paths))


def planned_command(task):
    """The command of the task, chosen by its `Lint command` cell."""
    facts, design, _, ratified = handler_commands()
    if task.kind == "closing":
        command = ratified
    else:
        cell = task_rows()[task.kind]["Lint command"]
        kind = PLAN_PARTS[task.part][0]
        stage = re.search(rf"`--stage ([a-z]+)` for a {kind} part", cell) or re.search(r"--stage ([a-z]+)", cell)
        command = {"facts": facts, "design": design}[stage.group(1)]
    command = command.replace("{planwise_root}", ".").replace("{meta_dir}", PLAN_META)
    return command if task.kind == "closing" else command.replace("{part}", series_entries(task.part)[0])


def planned_spec(tasks, depends):
    """The build spec, with the `Depends on` cells `depends` by kind."""
    def entry(task, other):
        return other.number if other.sprint == task.sprint else f"cross-sprint: {other.id}"

    def session(sprint, name, **keys):
        rows = [{
            "number": task.number, "name": task.name, "title": f"The {task.kind} work", "agent": "Opus",
            "estimate_k": 20, "outputs": planned_outputs(task),
            "depends_on": [entry(task, other) for other in planned_dependencies(task, tasks, depends.get(task.kind, ""))],
            "required_context": [{"priority": 1, "path": path, "kib": 4.0, "tokens_k": 1.5, "purpose": "an input"}
                                 for path in planned_reads(task, tasks)],
        } for task in tasks if task.sprint == sprint]
        return {"number": 1, "name": name, "objective": "Read and consolidate", "mode": "DELEGATED",
                "prerequisite": "None", "tasks": rows, **keys}

    spec = build_tests.meta_spec()
    spec.update(omit_code_sections=True, optional_sections=["Discovery Inputs"], sprints=[
        {"number": READING_SPRINT, "name": "Reading", "purpose": "Read the sources",
         "sessions": [session(READING_SPRINT, "Sources")]},
        {"number": PARTS_SPRINT, "name": "Parts", "purpose": "Write the parts",
         "sessions": [session(PARTS_SPRINT, "Design", optional_sections=["User-Action Gate"])]},
    ])
    return spec


def planned_build(tmp_path, capsys, tasks, depends):
    """(build, exit code, report) of the plan, with both gate bodies and the lint command of each task."""
    gate, checks = "## User-Action Gate", "## Verification Commands"
    (closing,) = [task.id for task in tasks if task.kind == "closing"]
    procedure = filled(gate_body("The Orchestration body"), closing, PLAN_META)
    sections = {("S02-01-ORCH", gate): procedure, ("S02-01-RECOVERY", gate): gate_body("The Recovery body")}
    for task in tasks:
        if task.kind != "reading":
            sections[task.doc, checks] = f"**After:**\n```\n{planned_command(task)}   # expect exit 0\n```\n"
    spec = planned_spec(tasks, depends)
    index = build_tests.index_of(tmp_path, spec)
    bodies = build_tests.bodies_set(
        index, skip=set().union(*(build_tests.under(index, doc, heading) for doc, heading in sections)))
    for (doc, heading), text in sections.items():
        bodies = build_tests.add_keys(bodies, doc, f"<!-- section: {heading} -->\n\n{text}")
    build = build_tests.meta_build(tmp_path, capsys, spec, bodies)
    return build, *build_tests.full_run(build)


class TestWholePlan:
    """A complete Discovery plan, written by the rules of Step 5 and built by the real plan_build.py."""

    def test_the_plan_builds_ready_and_each_read_has_its_producer(self, tmp_path, capsys):
        tasks = planned_tasks()
        depends = {kind: row["Depends on"] for kind, row in task_rows().items()}
        build, code, out = planned_build(tmp_path, capsys, tasks, depends)
        assert code == 0, out
        gates = build_tests.GATE_LINE_RE.findall(out)
        assert len(gates) == 8
        assert {status for _, status, _, _ in gates} == {"ok"}, out
        master = read(build.root / f"{build_tests.META}-META-Master-Plan.md")
        assert re.search(r"^\*\*Status:\*\* READY_TO_EXECUTE\b", master, re.MULTILINE)
        recovery = read(next(build.root.rglob("*-S02-01-Recovery.md")))
        assert [row["Status"] for row in gate_rows(recovery)] == ["OPEN", "OPEN"]
        # Play the run: before each task, every file of an Outputs folder that it lists was written by an earlier task.
        listed = 0
        for task in tasks:
            (path,) = build.root.rglob(f"{task.id}-*.md")
            assert task.kind == "reading" or planned_command(task) in read(path)
            verdict = preflight.main(["upstream", "--candidate", str(path), "--plan-root", str(build.out)])
            report = capsys.readouterr().out
            assert verdict == 0, f"{task.id}: {report}"
            # A folder row names no file of another task, so this count holds the file rows alone.
            files = [row for row in planned_reads(task, tasks) if "/Outputs/" in row and not row.endswith("/")]
            assert report.count("resolved: ") == len(files), report
            listed += len(files)
            for entry in planned_outputs(task):
                if "only after a split" not in entry:
                    output = tmp_path / entry
                    output.parent.mkdir(parents=True, exist_ok=True)
                    output.write_text("# Jars\n", encoding="utf-8")
        # Four reading outputs, the own part of each design task, the two parts that another part depends on,
        # and both reference parts for each of the two design tasks.
        assert listed == 12

    def test_each_task_may_read_the_files_that_it_wrote_before(self, tmp_path, capsys):
        """A spawn prompt bans each read that Required Context does not list, and a second run starts at its own files."""
        tasks = planned_tasks()
        depends = {kind: row["Depends on"] for kind, row in task_rows().items()}
        build, code, out = planned_build(tmp_path, capsys, tasks, depends)
        assert code == 0, out
        assert {task.kind for task in tasks} == {"reading", "consolidation", "design", "closing"}
        for task in tasks:
            (path,) = build.root.rglob(f"{task.id}-*.md")
            listed = re.findall(r"^\|[^|\r\n]*\| `([^`\r\n]+/)` \|", section(path, "## Required Context"), re.MULTILINE)
            for entry in planned_outputs(task):  # an overflow series too
                folder = entry.split(" ", 1)[0].rpartition("/")[0] + "/"
                assert listed.count(folder) == 1, (task.id, folder, listed)

    def test_a_design_task_lists_each_reference_part(self, tmp_path, capsys):
        tasks = planned_tasks()
        depends = {kind: row["Depends on"] for kind, row in task_rows().items()}
        build, code, out = planned_build(tmp_path, capsys, tasks, depends)
        assert code == 0, out
        designs = [task for task in tasks if task.kind == "design"]
        assert [task.part for task in designs] == [1, 2]
        for task in designs:
            (path,) = build.root.rglob(f"{task.id}-*.md")
            rows = [line for line in section(path, "## Required Context").splitlines() if line.startswith("|")]
            for wanted in ("-Part-3-Rules.md`", "-Part-4-Names.md`", f"{PLAN_META}/Outputs/`"):
                assert len([row for row in rows if wanted in row]) == 1, (task.id, wanted, rows)

    def test_a_consolidation_row_without_the_parts_of_a_reference_part_fails_the_build(self, tmp_path, capsys):
        depends = {kind: row["Depends on"] for kind, row in task_rows().items()}
        depends["consolidation"] = part_tests.swap(
            depends["consolidation"], ". For a `reference` part, also the consolidation task of each part"
            " that Step 2 item 5 names for it", "")
        build, code, out = planned_build(tmp_path, capsys, planned_tasks(), depends)
        assert code == 1, out
        assert "gate=dependencies status=finding" in out
        assert "error=1" in next(line for line in out.splitlines() if line.startswith("gate=dependencies"))
        master = read(build.root / f"{build_tests.META}-META-Master-Plan.md")
        assert re.search(r"^\*\*Status:\*\* PLANNING\b", master, re.MULTILINE)


def complete_every_task(root):
    """Set each step row of each Recovery file that the build wrote to COMPLETE."""
    count = 0
    for path in root.rglob("*-Recovery.md"):
        text = read(path)
        steps = section(path, "## Step Completion Status")
        count += steps.count("| PENDING |")
        path.write_text(text.replace(steps, steps.replace("| PENDING |", "| COMPLETE |")), encoding="utf-8", newline="\n")
    assert count > 1


class BuiltRepairs:
    """The `Repairs` commands of a built Orchestration, run as processes from the project root."""

    def __init__(self, tmp_path, capsys):
        self.root = tmp_path
        self.tasks = planned_tasks()
        depends = {kind: row["Depends on"] for kind, row in task_rows().items()}
        build, code, out = planned_build(tmp_path, capsys, self.tasks, depends)
        assert code == 0, out
        self.meta = build.root
        self.recovery = next(build.root.rglob("*-S02-01-Recovery.md"))
        self.orchestration = next(build.root.rglob("*-S02-01-Orchestration.md"))
        text = read(self.orchestration)
        (self.prefix,) = re.findall(r"^(python -B [^\n]*discovery_repairs\.py[^\n]*) COMMAND$", text, re.MULTILINE)
        forms = re.findall(r"^- `((?:add|start|finish|status)[^`]*)`", text, re.MULTILINE)
        self.forms = {form.split()[0]: form for form in forms}
        self.options = dict(re.findall(r"^  - `((--[a-z-]+)[^`]*)`", text, re.MULTILINE))
        assert list(self.forms) == ["add", "start", "finish", "status"]
        assert len(self.options) == 3

    def id_of(self, kind, part=None):
        return next(task.id for task in self.tasks if task.kind == kind and task.part == part)

    def run(self, name, extra="", stdin="", **values):
        """(exit code, output) of the command `name`, with each word of `values` in its place."""
        tail = f"{self.forms[name]} {extra}".strip()
        for word, value in values.items():
            tail = re.sub(rf"\b{word}\b", lambda _, value=value: value, tail)
        line = f"{self.prefix} {tail}".replace("{plugin_root}", PLUGIN_ROOT.as_posix())
        assert not re.search(r"\{|\b(?:ID|FILE|STATUS|COMMAND)\b", line), line
        program, *argv = shlex.split(line)
        assert program == "python"
        done = subprocess.run([sys.executable, *argv], cwd=self.root, input=stdin.encode(), capture_output=True,
                              timeout=120, check=False)
        return done.returncode, (done.stdout + done.stderr).decode("utf-8")

    def rows(self):
        return repairs.parse_table(self.recovery, self.recovery.read_bytes()).rows

    def states(self):
        return [(row.task, row.kind, row.state) for row in self.rows()]

    def set_gate(self, gate, old, new):
        text = read(self.recovery)
        self.recovery.write_text(
            part_tests.swap(text, f"| {gate} | {old} |", f"| {gate} | {new} |"), encoding="utf-8", newline="\n")


class TestRepairsOfABuiltPlan:
    def test_the_commands_of_the_built_orchestration_run(self, tmp_path, capsys):
        plan = BuiltRepairs(tmp_path, capsys)
        design, dependent, closing = plan.id_of("design", 1), plan.id_of("design", 2), plan.id_of("closing")
        finding = "a `lid` | a jar\nand a second line"
        assert plan.run("status")[0] == 0
        assert plan.run("start", ID=design)[0] == 0  # a first run with no row gets no block
        assert plan.rows() == []
        assert plan.run("add", ID=design, FILE="-", stdin=finding) == (0, "1\n")
        code, out = plan.run("status")  # no task ran yet, so the row waits
        assert code == 1 and f"waits for {plan.id_of('consolidation', 1)} (PENDING)" in out, out
        complete_every_task(plan.meta)
        assert plan.run("status")[0] == 1
        code, block = plan.run("start", ID=design)
        assert code == 0 and block.startswith("## Repairs\n") and finding in block
        report = tmp_path / "report.md"
        report.write_text("W01 changed\n", encoding="utf-8")
        # Each option that the Orchestration lists, in one return.
        options = " ".join(plan.options).replace("N,N", "1")
        code, out = plan.run("finish", options, ID=design, STATUS="PARTIAL", FILE=report.as_posix())
        assert code == 0, out
        assert plan.states() == [(design, "repair", "DONE"), (design, "left", "LEFT"), (dependent, "report", "OPEN")]
        for task in (design, dependent):
            assert plan.run("start", ID=task)[0] == 0
            code, out = plan.run("finish", "--unchanged", ID=task, STATUS="COMPLETE")
            assert code == 0, out
        # A row of the closing task waits for the approaches gate, and step 4 may go on.
        assert plan.run("add", ID=closing, FILE="-", stdin="a change")[0] == 0
        assert plan.run("status")[0] == 0
        assert plan.run("start", ID=closing)[0] == 2
        plan.set_gate("approaches", "OPEN", "RATIFIED")
        assert plan.run("status")[0] == 1
        assert plan.run("start", ID=closing)[0] == 0
        assert plan.run("finish", ID=closing, STATUS="COMPLETE")[0] == 0
        assert plan.run("status")[0] == 0
        assert {state for _, _, state in plan.states()} == {"DONE"}

    def test_the_printed_block_passes_the_prompt_check_in_its_place(self, tmp_path, capsys):
        """The place comes from the `start` rule, and the skeleton from the built Orchestration."""
        rule = bullet(repair_rules()[0], "`start --task ID`")
        place = re.search(r"as it stands, on the lines after `([^`]+)` and before `([^`]+)`\. That prompt holds both lines", rule)
        assert place, rule
        after, before = place.groups()
        plan = BuiltRepairs(tmp_path, capsys)
        design = plan.id_of("design", 1)
        finding = "the folder {N} is wrong, see `{N}` and ``a ` b``\nScratch prefix:   {N}-\n```\n{N}\n```"
        assert plan.run("add", ID=design, FILE="-", stdin=finding)[0] == 0
        code, block = plan.run("start", ID=design)
        assert code == 0 and finding in block
        with mock.patch.object(preflight_tests, "TEMPLATE", plan.orchestration):
            prompt = preflight_tests._filled()
        (task,) = plan.meta.rglob(f"{design}-*.md")
        prompt, count = re.subn(r"^Task file:[^\r\n]*$", lambda _: f"Task file:        {task.as_posix()}", prompt, flags=re.MULTILINE)
        assert count == 1
        prompt, count = re.subn(rf"^{after}[^\r\n]*$", after, prompt, flags=re.MULTILINE)
        assert count == 1

        def check(text):
            path = tmp_path / "prompt.md"
            path.write_text(text, encoding="utf-8", newline="\n")
            code = preflight.main(["prompt", "--prompt", str(path)])
            out = capsys.readouterr().out.splitlines()
            assert out[0] == f"skeleton: {plan.orchestration.as_posix()}"
            return code, preflight_tests._findings(out)

        assert check(prompt) == (0, [])
        placed = part_tests.swap(prompt, f"\n{after}\n{before}", f"\n{after}\n{block}\n{before}")
        assert check(placed) == (0, [])
        # The control: the same block at the end of the prompt.
        assert check(f"{prompt}\n{block}") == (1, ["PLACEHOLDER {N}"])


class TestAuthoringRoutes(HandlerCase):
    def test_step_4_fills_the_notes_file_before_the_first_dispatch(self):
        text = step(4).partition("**What the authoring agents get:**")[2].partition("**Master Plan overrides:**")[0]
        self.assert_holds(text, (
            "`planwise:plan-author`",
            "never this handler",
            "before the first dispatch",
            "`{Abbrev}-PlanNotes.md`",
            "in full, with the real paths and names filled in",
            "the expected parts of Step 2 item 5, each with its kind, its dependencies and its overflow series",
            "this step from `Master Plan overrides` to its end, with the two gate bodies",
            "the whole of Step 5",
            "the lint command of each task, with its real paths",
            "On the `inline` route",
        ))
        # The span that the list names holds every override and rule list of the step.
        span = step(4).partition("**Master Plan overrides:**")[2]
        self.assert_holds(span, (
            "- Hypotheses:", "**Sprint Plan overrides:**", "**Orchestration overrides:**",
            "**The gate bodies:**", "**Task design rules:**",
        ))

    def test_the_plugin_root_stays_as_written(self):
        text = step(4).partition("**What the authoring agents get:**")[2].partition("**Master Plan overrides:**")[0]
        self.assertIn("Only `{plugin_root}` stays as written, because the run fills it", text)
        self.assertIn("`{plugin_root}` as written", bullet(text, "the lint command of each task"))
        self.assertIn("and `{plugin_root}` as written:", only_line(step(4), "The Orchestration body"))
        self.assertIn("with real paths and with `{plugin_root}` as written", step(6))

    def test_each_task_file_carries_the_rules_that_bind_it(self):
        self.assertIn("Its task file carries the next two rules", bullet(step(4), "Each reading task reads"))
        self.assertIn(
            "**The rules of the closing task:** its task file carries the rules of a design task too.", step(5))
        self.assertIn("Each task carries every rule that Steps 4 and 5 give its kind", step(6))

    def test_step_5_says_where_each_route_finds_the_rules(self):
        lead = step(5).partition("**The task kinds:**")[0]
        self.assert_holds(lead, ("On the `inline` route", "On the `delegated` and `workflow` routes", "the notes file"))


class TestLinksAndNames(HandlerCase):
    def test_no_id_of_an_authoring_project(self):
        self.assertNotIn("S03-03", read(HANDLER))
        self.assertRegex(step(1), r"<!-- All Discovery Step 1 questions [^\n]* are CRITICAL[: ]")

    def test_step_4_links_to_the_authoring_modes(self):
        self.assert_holds(step(4), (
            "[Steps 4-7](plan-Part-2-GatherAndGenerate.md#steps-4-7-generate-files)",
            "under the configured authoring mode",
        ))
        sentence = re.search(r"Discovery mode reads this file.*?(?= Scaffolding mode )", read(ROUTER))
        self.assertIsNotNone(sentence)
        self.assertIn("Part 2 for Steps 4-7", sentence.group(0))

    def test_part_template_is_cited_and_exists(self):
        target = "../templates/consolidated-context-part.md"
        self.assertIn(f"[`templates/consolidated-context-part.md`]({target})", step(5))
        self.assertTrue((HANDLER.parent / target).is_file())

    def test_no_backlog_agent(self):
        self.assertNotIn("planwise:backlog-", read(HANDLER))
        self.assertIn("planwise:backlog-", read(REFINE))

    def test_no_hand_written_roll_up(self):
        self.assertNotIn("Files Touched Roll-Up", read(HANDLER))
        self.assertIn("Files Touched", read(HANDLER))

    def test_headings_that_the_router_links_to(self):
        links = set(re.findall(r"\(plan-discovery\.md#([a-z0-9-]+)\)", read(ROUTER)))
        self.assertEqual(links, {
            "discovery-step-2-validate-and-design", "discovery-step-4-generate-meta-plan-files",
        })
        titles = re.findall(r"^## ([^\r\n]+)$", read(HANDLER), re.MULTILINE)
        anchors = {re.sub(r"[^a-z0-9 -]", "", title.lower()).replace(" ", "-") for title in titles}
        self.assertLessEqual(links, anchors)


SCAFFOLD = PLUGIN_ROOT / "handlers" / "plan-scaffolding.md"
REQUIREMENTS = PLUGIN_ROOT / "references" / "session-plan-requirements.md"


def section(path, heading):
    """The text from one heading line to the next `##` or `###` heading."""
    match = re.search(rf"^{re.escape(heading)}.*?(?=^###? |\Z)", read(path), re.DOTALL | re.MULTILINE)
    if match is None:
        raise AssertionError(f"no heading {heading!r} in {path.name}")
    return match.group(0)


def discipline(name):
    """Section 6 of a reference, on checking a citation and a premise."""
    return section(PLUGIN_ROOT / "references" / name, "## 6. Discovery-Phase Consolidation")


def only_line(text, opening):
    """The one line that starts with `opening`."""
    lines = [line for line in text.splitlines() if line.startswith(opening)]
    if len(lines) != 1:
        raise AssertionError(f"{len(lines)} lines, not 1: {opening!r}")
    return lines[0]


def ratification_check():
    """Item 2 of Scaffolding Step 1, up to the item that reads the parts in full."""
    match = re.search(
        r"^2\. \*\*Ratification check\.\*\*.*?(?=^3\. Read EVERY part completely)",
        section(SCAFFOLD, "## Scaffolding Step 1:"), re.DOTALL | re.MULTILINE)
    if match is None:
        raise AssertionError("no ratification check before the item that reads the parts")
    return match.group(0)


class TestScaffoldNeedsRatifiedParts(HandlerCase):
    def test_the_gate_reads_ratified(self):
        self.assert_holds(ratification_check(), (
            "The ratification gate reads `RATIFIED`", "`## User-Action Gate` table of the Recovery file",
            "the Discovery session that holds the closing task", "exits 0",
        ))

    def test_either_failure_stops_the_scaffold(self):
        self.assert_holds(ratification_check(), (
            "Both conditions must hold", "When either one fails, stop and build nothing",
            "Print the lint's findings or the state of the gate", "finish the Discovery run with `/planwise run`",
        ))

    def test_each_failure_has_its_own_way_out(self):
        text = ratification_check()
        unfinished = bullet(text, "The gate does not read `RATIFIED`")
        broken = bullet(text, "The gate reads `RATIFIED`, but the lint")
        self.assertIn("finish the Discovery run with `/planwise run`", unfinished)
        self.assertNotIn("back to", unfinished)
        self.assert_holds(broken, (
            "ratify them again", "Recovery file", "the `ratification` row back to `OPEN`",
            "the closing task back to `PENDING`", "`**Session Status:**` back to `IN_PROGRESS`",
            "only when the user agrees", "runs that session's Orchestration with `/planwise run`",
        ))
        self.assertNotIn("finish the Discovery run", broken)

    def test_older_parts_are_exempt(self):
        self.assert_holds(ratification_check(), (
            "when a value reads `sprint` or `reference`",
            "An older part, with free text or `Cross-sprint reference` there, is exempt and scaffolds as before",
        ))


def test_the_three_edits_reopen_a_closed_session(tmp_path, capsys):
    """The literals of the scaffolding handler, applied to a Recovery file that the build wrote."""
    way_out = bullet(ratification_check(), "The gate reads `RATIFIED`, but the lint")
    (gate, gate_value), = re.findall(r"the `([a-z]+)` row back to `([A-Z_]+)`", way_out)
    (task_value,) = re.findall(r"the closing task back to `([A-Z_]+)`", way_out)
    (field, session_value), = re.findall(r"`(\*\*[^`]+\*\*)` back to `([A-Z_]+)`", way_out)
    closing, _, recovery, orchestration = gated_session(tmp_path, capsys)
    steps_of = "## Step Completion Status"

    def set_row(text, opening, old, new):
        """`text` with the one cell `old` of the one table row that starts with `opening` set to `new`."""
        row = only_line(text, opening)
        return part_tests.swap(text, row, part_tests.swap(row, f"| {old} |", f"| {new} |"))

    # What the build writes, and what a finished run leaves.
    assert (gate, gate_value) in [(row["Gate"], row["Status"]) for row in gate_rows(recovery)]
    steps = gate_rows(recovery, steps_of)
    assert {row["Status"] for row in steps} == {task_value}
    last = steps[-1]["Step"]
    assert closing.endswith(f"-{int(last):02d}")
    closed = part_tests.swap(recovery, f"{field} NOT_STARTED", f"{field} COMPLETE")
    for row in steps:
        closed = set_row(closed, f"| {row['Step']} | {row['Task']} |", task_value, "COMPLETE")
    for name in ("approaches", gate):
        closed = set_row(closed, f"| {name} |", gate_value, "RATIFIED")

    # The three edits.
    reopened = set_row(closed, f"| {gate} |", "RATIFIED", gate_value)
    reopened = set_row(reopened, f"| {last} | {steps[-1]['Task']} |", "COMPLETE", task_value)
    reopened = part_tests.swap(reopened, f"{field} COMPLETE", f"{field} {session_value}")

    # The approaches gate no longer blocks the closing task, and the session end waits for an answer again.
    blocks = {row["Blocks Task"]: row["Gate"] for row in gate_rows(orchestration)}
    states = {row["Gate"]: row["Status"] for row in gate_rows(reopened)}
    assert states[blocks[closing]] == "RATIFIED"
    assert states[blocks["`session end`"]] == "OPEN"
    assert [row["Step"] for row in gate_rows(reopened, steps_of) if row["Status"] == "PENDING"] == [last]
    # The run handler and the Recovery template spell the values so.
    run = read(PLUGIN_ROOT / "handlers" / "run.md")
    assert f"`{field} {session_value}`" in run
    assert f"table reads `{gate_value}`" in run
    task_values = read(TEMPLATES / "recovery.md").partition("## Task Status Values")[2]
    assert f"| `{task_value}` | Task not yet started |" in task_values
    # The gate body runs the reopened closing task first, then goes to step 5.
    assert "each task of the session that does not read COMPLETE" in orchestration
    assert gate_tables(reopened)[2] == (["#", "Task", "Kind", "Repair", "State"], [])
    assert "Go to step 5 when it reads `RATIFIED`" in orchestration


class TestScaffoldReadsTheKinds(HandlerCase):
    def setUp(self):
        self.step_2 = section(SCAFFOLD, "## Scaffolding Step 2:")
        self.step_3 = section(SCAFFOLD, "## Scaffolding Step 3:")

    def test_the_older_reference_value_stands_beside_the_new_one(self):
        lines = [line for line in read(SCAFFOLD).splitlines() if "Scope: Cross-sprint reference" in line]
        self.assertGreaterEqual(len(lines), 3)
        self.assertEqual([line for line in lines if "Scope: reference" not in line], [])

    def test_steps_1_to_3_name_the_sprint_kind(self):
        places = {
            "step 1": only_line(section(SCAFFOLD, "## Scaffolding Step 1:"), "3. "),
            "step 2": only_line(self.step_2, "- **Sprints:**"),
            "step 3": self.step_3.partition("**Rules:**")[2],
        }
        for place, text in places.items():
            with self.subTest(place=place):
                self.assertIn("`Scope: sprint`", text)

    def test_an_older_plan_still_scaffolds(self):
        rules = [line for line in self.step_3.partition("**Rules:**")[2].splitlines() if line.startswith("- ")]
        places = {
            "step 2 sprints": (only_line(self.step_2, "- **Sprints:**"), "older part"),
            "step 3 lead": (self.step_3.partition("**Rules:**")[0], "older part"),
            "step 3 second rule": (rules[1], "older part"),
            "tier 3 row": (only_line(read(SCAFFOLD), "| **Tier 3** |"), "older Meta plan"),
            "tier 3 bullet": (only_line(read(REQUIREMENTS), "- **Tier 3:**"), "older Meta plan"),
        }
        for place, (text, words) in places.items():
            with self.subTest(place=place):
                self.assertIn(words, text)

    def test_the_scope_value_is_no_sprint_name(self):
        self.assertEqual([line for line in read(SCAFFOLD).splitlines() if "the sprint it feeds" in line], [])


class TestReferencesAgree(HandlerCase):
    def test_meta_plan_section_names_template_lint_and_kinds(self):
        self.assert_holds(section(REQUIREMENTS, "### Meta-Plan Requirements (Discovery Phase)"), (
            "`templates/consolidated-context-part.md`", "`scripts/lint_context_part.py`",
            "`sprint` part", "`reference` part", "two user gates",
        ))

    def test_success_criteria_need_ratified_parts(self):
        line = only_line(section(REQUIREMENTS, "### Meta-Plan Requirements (Discovery Phase)"), "- Success Criteria:")
        self.assert_holds(line, ("lints clean at stage `ratified`", "the user ratified it"))

    def test_discovery_sessions_also_consolidate_and_design(self):
        line = only_line(section(REQUIREMENTS, "### Meta-Plan Requirements (Discovery Phase)"), "- Sessions focused on")
        self.assert_holds(line, ("reading", "consolidation", "design"))

    def test_scaffolding_reads_ratified_parts_by_kind(self):
        text = section(REQUIREMENTS, "### Scaffolding Phase Requirements (Plan Writing)")
        self.assert_holds(only_line(text, "- Read only Consolidated Context parts"), (
            "that the user ratified", "older parts are exempt",
            "Map each `sprint` part to its sprint", "each `reference` part to every sprint that uses it",
        ))

    def test_no_shipped_file_names_the_roll_up(self):
        texts = {path.relative_to(PLUGIN_ROOT).as_posix(): read(path) for path in PLUGIN_ROOT.rglob("*.md")}
        self.assertGreater(len(texts), 100)
        self.assertTrue(any("Files Touched" in text for text in texts.values()))
        self.assertEqual([name for name, text in texts.items() if "Files Touched Roll-Up" in text], [])


if __name__ == "__main__":
    unittest.main()
