#!/usr/bin/env python3
"""Tests for scripts/discovery_repairs.py.

Each test builds a small Meta folder. Its Recovery file holds the gate section that
handlers/plan-discovery.md gives, and tests/test_discovery_part_tasks.py finds it there.
The commands run in process. Only the command-line tests start the script.

Run with:  python -m pytest tests/test_discovery_repairs.py -q
"""

import contextlib
import errno
import io
import itertools
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
TESTS = Path(__file__).resolve().parent
SCRIPTS = TESTS.parent / "plugins" / "planwise" / "scripts"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(TESTS))

import discovery_repairs as repairs
import release_review

# The module, not its classes: an imported TestCase would run here a second time.
import test_discovery_part_tasks as handler_tests
from simulated_error import simulated_errors

READ_A, READ_B = "PN-S01-01-01", "PN-S01-02-01"  # two sessions of the first sprint
FACTS, DESIGN, SECOND, CLOSING = "PN-S02-01-01", "PN-S02-01-02", "PN-S02-01-03", "PN-S02-01-04"
DEPENDS = {
    READ_A: "None",
    READ_B: f"cross-session: {READ_A}",
    FACTS: f"cross-sprint: {READ_A}, cross-sprint: {READ_B}",
    DESIGN: "01 (the facts)",
    SECOND: f"02, cross-sprint: {READ_B}",
    CLOSING: f"01-03, cross-sprint: {READ_A}, cross-sprint: {READ_B}",
}
PRODUCERS = {  # the same dependencies, by hand
    READ_A: set(), READ_B: {READ_A}, FACTS: {READ_A, READ_B}, DESIGN: {FACTS}, SECOND: {DESIGN, READ_B},
    CLOSING: {FACTS, DESIGN, SECOND, READ_A, READ_B},
}
# The same plan with SECOND beside FACTS and DESIGN, so two tasks can have work at one time.
BESIDE = {**PRODUCERS, SECOND: {READ_B}}
HEADER = "| # | Task | Kind | Repair | State |\n|---|------|------|--------|-------|\n"
BELOW = "\n## Key Findings\n\nA line below the section, with two spaces.  \n"
HARD_TEXT = (
    "  Jar | lid \\| \\\\| `a | b` \\\r\n\r\n```python\nprint('|')  # &#10; &#38; &amp; <br>\n```\n"
    "````\n~~~\n## A heading \u2014 caf\u00e9 \u65e5\u672c\u8a9e \U0001f3fa\u2028\x0c\x85end\t"
)


def gate_section():
    """The Recovery section as the handler gives it."""
    body = handler_tests.gate_body("The Recovery body")
    assert body.count(HEADER) == 1
    return f"## User-Action Gate\n\n{body}"


def session_of(task_id):
    return task_id.rpartition("-")[0]


def steps_section(session):
    """The step table of the real Recovery template, with a COMPLETE row for each task of the session."""
    template = handler_tests.section(handler_tests.TEMPLATES / "recovery.md", "## Step Completion Status")
    header, separator, row = [line for line in template.splitlines() if line.startswith("|")][:3]
    assert row.startswith("| 1 | {Task 1} | {Agent} | PENDING |"), row
    row = row.replace("{Task 1}", "Work").replace("{Agent}", "Opus").replace("PENDING", "COMPLETE")
    rows = [row.replace("| 1 |", f"| {int(task_id[-2:])} |") for task_id in DEPENDS if session_of(task_id) == session]
    return "\n".join(["## Step Completion Status", "", header, separator, *rows, "", ""])


class MetaFolder:
    """A Meta folder on disk, and the commands of the script on it."""

    def __init__(self, root, newline="\n", below=BELOW):
        self.root = Path(root) / "Meta-PN"
        for task_id, depends in DEPENDS.items():
            self.write_task(task_id, depends)
        # A task output carries the id of its task and is no task file.
        self.write(f"{self.folder(READ_A)}/Outputs/{READ_A}-Jars.md", f"**Task ID:** {CLOSING}\n")
        for task_id in (READ_A, READ_B):
            path = self.recovery_path(task_id).relative_to(self.root)
            self.write(path, f"# Another session\n\n{steps_section(session_of(task_id))}")
        self.recovery = self.recovery_path(CLOSING)
        self.newline = newline
        self.set_recovery(f"# Recovery\n\n{steps_section(session_of(CLOSING))}```\n{HEADER}```\n\n{gate_section()}{below}")

    @staticmethod
    def folder(task_id):
        _, sprint, session, _ = task_id.split("-")
        return f"Sprint-{sprint[1:]}-X/Session-{session}-Y"

    def task_path(self, task_id):
        return self.root / self.folder(task_id) / f"{task_id}-Opus-Work.md"

    def recovery_path(self, task_id):
        return self.root / self.folder(task_id) / f"{session_of(task_id)}-Recovery.md"

    def set_status(self, task_id, status):
        """The Status cell of the step row of a task."""
        path = self.recovery_path(task_id)
        text, count = re.subn(rf"^(\| {int(task_id[-2:])} \| Work \| Opus \|)[^|\r\n]*\|", rf"\1 {status} |",
                              path.read_bytes().decode(), flags=re.MULTILINE)
        assert count == 1, (count, task_id)
        path.write_bytes(text.encode())

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
        return path

    def write_task(self, task_id, depends):
        self.write(self.task_path(task_id).relative_to(self.root),
                   f"# Task\n\n**Task ID:** {task_id}\n**Depends On:** {depends}\n\n---\n")

    def set_recovery(self, text):
        self.recovery.write_bytes(text.replace("\n", self.newline).encode())

    def swap(self, old, new):
        text = self.recovery.read_bytes().decode()
        assert text.count(old) == 1, (text.count(old), old)
        self.recovery.write_bytes(text.replace(old, new).encode())

    def ratify(self):
        self.swap("| approaches | OPEN |", "| approaches | RATIFIED |")

    def set_rows(self, *rows):
        """Rows as (task, kind, state) or (task, kind, state, text), numbered from 1."""
        lines = [
            f"| {n} | {task} | {kind} | {repairs.encode_cell(text[0] if text else f'text {n}')} | {state} |{self.newline}"
            for n, (task, kind, state, *text) in enumerate(rows, 1)
        ]
        # The fence above the section quotes the header too, so the last one is the table.
        text = self.recovery.read_bytes().decode()
        head, header, below = text.rpartition(HEADER.replace("\n", self.newline))
        self.recovery.write_bytes("".join([head, header, *lines, below]).encode())

    def run(self, *argv, stdin=None):
        """(exit code, stdout, stderr) of one command."""
        out, err = io.StringIO(), io.StringIO()
        source = types.SimpleNamespace(buffer=stdin if isinstance(stdin, io.BytesIO) else io.BytesIO(stdin or b""))
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), mock.patch.object(sys, "stdin", source):
            try:
                code = repairs.main(["--meta-dir", str(self.root), "--closing", CLOSING, *argv])
            except SystemExit as exc:
                code = exc.code
        return code, out.getvalue(), err.getvalue()

    def ok(self, *argv, stdin=None):
        code, out, err = self.run(*argv, stdin=stdin)
        assert code == 0, (code, argv, out, err)
        return out

    def add(self, task, text, *flags):
        return int(self.ok("add", "--task", task, *flags, "--text-file", "-", stdin=text.encode()))

    def finish(self, task, status, *flags, left=None, changed=None):
        argv = ["finish", "--task", task, "--status", status, *flags]
        for flag, text in (("--left-file", left), ("--changed-file", changed)):
            if text is not None:
                path = self.root.parent / f"{flag[2:]}.txt"
                path.write_bytes(text.encode())
                argv += [flag, str(path)]
        return self.run(*argv)

    def rows(self):
        return repairs.parse_table(self.recovery, self.recovery.read_bytes()).rows

    def states(self):
        return [row.state for row in self.rows()]

    def snapshot(self):
        return {path: path.read_bytes() for path in self.root.rglob("*") if path.is_file()}


class RepairCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="discovery_repairs_"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.count = 0

    def meta(self, *rows, **options):
        self.count += 1
        meta = MetaFolder(self.tmp / str(self.count), **options)
        if rows:
            meta.set_rows(*rows)
        return meta

    def assert_refused(self, meta, words, *argv, stdin=None):
        before = meta.snapshot()
        code, out, err = meta.run(*argv, stdin=stdin)
        self.assertEqual((code, out), (2, ""), err)
        self.assertIn(words, err)
        self.assertEqual(meta.snapshot(), before)


def fenced_texts(block):
    """The text of each fence of a prompt block, read as CommonMark reads a fence."""
    texts, opener, held = [], "", []
    for line in block.split("\n"):
        if not opener and (match := re.fullmatch(r"(`{3,})text", line)):
            opener, held = match.group(1), []
        elif opener and re.fullmatch(opener + "`*", line):
            texts.append("\n".join(held))
            opener = ""
        elif opener:
            held.append(line)
    assert not opener, "a fence of the block never closes"
    return texts


class TestAdd(RepairCase):
    def test_a_row_takes_the_next_number_and_the_kind_of_its_flag(self):
        meta = self.meta((FACTS, "repair", "DONE"), (FACTS, "repair", "OPEN"))
        meta.swap(f"| 2 | {FACTS} |", f"| 7 | {FACTS} |")
        self.assertEqual(meta.add(DESIGN, "the lid is wrong"), 8)
        self.assertEqual(meta.add(READ_A, "an open fence", "--place"), 9)
        self.assertEqual([row[:5] for row in meta.rows()[2:]], [
            (8, DESIGN, "repair", "the lid is wrong", "OPEN"), (9, READ_A, "place", "an open fence", "OPEN")])

    def test_the_first_row_of_the_empty_table_has_the_number_1(self):
        meta = self.meta()
        self.assertEqual(meta.rows(), [])
        self.assertEqual(meta.add(DESIGN, "one"), 1)

    def test_a_text_file_and_stdin_give_the_same_row_without_the_final_line_break(self):
        meta = self.meta()
        path = meta.root.parent / "text.md"
        path.write_bytes("caf\u00e9\r\nlid\r\n".encode())
        meta.ok("add", "--task", DESIGN, "--text-file", str(path))
        meta.ok("add", "--task", DESIGN, "--text-file", "-", stdin=path.read_bytes())
        self.assertEqual([row.text for row in meta.rows()], ["caf\u00e9\r\nlid"] * 2)


class TestCell(RepairCase):
    def test_a_hard_text_comes_back_unchanged_from_start(self):
        meta = self.meta()
        meta.add(DESIGN, HARD_TEXT)
        meta.add(DESIGN, "a second row")
        (first, _) = meta.rows()
        self.assertEqual(first.text, HARD_TEXT)
        self.assertEqual(len(meta.recovery.read_text(encoding="utf-8").splitlines()),
                         len(self.meta().recovery.read_text(encoding="utf-8").splitlines()) + 2)
        self.assertEqual(fenced_texts(meta.ok("start", "--task", DESIGN)), [HARD_TEXT, "a second row"])

    def test_random_texts_come_back_from_one_line(self):
        pieces = ["|", "\\", "`", "&#", "&#10;", "38;", "&", "\n", "\r", "\r\n", " ", "\t", "\xa0", "\u2028", "x", "\u00e9", "<br>"]
        source = random.Random(5)
        for _ in range(3000):
            text = "".join(source.choices(pieces, k=source.randint(1, 9)))
            if text.strip():
                line = f"| 1 | {repairs.encode_cell(text)} | OPEN |"
                self.assertEqual(len(line.splitlines()), 1, repr(text))
                cells = repairs.split_row_cells(line)
                self.assertEqual((len(cells), repairs.decode_cell(cells[1])), (3, text), repr(text))

    def test_a_reference_that_a_person_typed_stays_as_typed(self):
        self.assertEqual(repairs.decode_cell("a &#8212; b &#99999999; c &amp;"), "a &#8212; b &#99999999; c &amp;")


START_CASES = [
    # (what the rows are, rows as (kind, state), states after, mode)
    ("open rows", [("repair", "OPEN"), ("report", "OPEN")], ["RUNNING"] * 2, "whole"),
    ("only left rows", [("repair", "LEFT"), ("left", "LEFT")], ["RUNNING, rest checked"] * 2, "rest"),
    ("a new row beside left work", [("left", "LEFT"), ("report", "OPEN")], ["RUNNING"] * 2, "whole"),
    ("a cut-off row", [("repair", "CUT OFF"), ("report", "OPEN")], ["RUNNING, cut off"] * 2, "cut"),
    ("a run that never returned", [("repair", "RUNNING"), ("repair", "OPEN")], ["RUNNING, cut off"] * 2, "cut"),
    ("a short run that never returned", [("left", "RUNNING, rest checked")], ["RUNNING, cut off"], "cut"),
    ("a second cut-off", [("left", "RUNNING, cut off"), ("repair", "LEFT")], ["RUNNING, cut off"] * 2, "cut"),
    ("a done row stays", [("repair", "DONE"), ("left", "LEFT")], ["DONE", "RUNNING, rest checked"], "rest"),
    ("only a place", [("place", "OPEN")], ["RUNNING"], "place"),
    ("a place that never returned", [("place", "RUNNING")], ["RUNNING"], "place"),
    ("an open place beside left work", [("place", "OPEN"), ("left", "LEFT")], ["RUNNING", "RUNNING, rest checked"], "rest"),
    ("a cut-off place beside an open row", [("place", "RUNNING"), ("repair", "OPEN")], ["RUNNING"] * 2, "whole"),
]
FINISH_CASES = [
    # (what the case is, rows as (kind, state), arguments, states after, without a report row)
    ("COMPLETE", [("repair", "RUNNING"), ("left", "RUNNING")], ["COMPLETE"], ["DONE"] * 2),
    ("COMPLETE leaves a row that came later", [("repair", "RUNNING"), ("repair", "OPEN")], ["COMPLETE"], ["DONE", "OPEN"]),
    ("COMPLETE with --done", [("repair", "RUNNING")] * 3, ["COMPLETE", "--done", "1,3"], ["DONE", "OPEN", "DONE"]),
    ("COMPLETE with an empty --done", [("repair", "RUNNING")], ["COMPLETE", "--done", ""], ["OPEN"]),
    ("PARTIAL", [("repair", "RUNNING"), ("report", "RUNNING")], ["PARTIAL", "--done", "2"], ["LEFT", "DONE", "LEFT"]),
    ("PARTIAL replaces the older left row", [("repair", "RUNNING, cut off"), ("left", "RUNNING, cut off")],
     ["PARTIAL"], ["LEFT", "DONE", "LEFT"]),
    ("PARTIAL of a first run", [], ["PARTIAL"], ["LEFT"]),
    ("PARTIAL leaves a row that came later", [("repair", "OPEN"), ("place", "RUNNING"), ("repair", "RUNNING")],
     ["PARTIAL"], ["OPEN", "LEFT", "LEFT", "LEFT"]),
    ("PARTIAL over places alone", [("place", "RUNNING"), ("place", "RUNNING"), ("repair", "OPEN")],
     ["PARTIAL", "--done", "1"], ["DONE", "LEFT", "OPEN"]),
    ("BLOCKED", [("repair", "RUNNING"), ("left", "RUNNING, rest checked"), ("repair", "RUNNING, cut off")],
     ["BLOCKED"], ["OPEN", "OPEN", "CUT OFF"]),
]
MODE_WORDS = {
    "whole": "go over the whole of your files with all the rules of your task file",
    "rest": "take the rest of your files as checked",
    "cut": "The last run never returned",
    "place": "repair that place and change nothing else in the file",
}


class TestStates(RepairCase):
    def test_start(self):
        for name, rows, after, mode in START_CASES:
            with self.subTest(case=name):
                meta = self.meta(*[(DESIGN, *row) for row in rows], (SECOND, "repair", "OPEN"))
                before = meta.rows()
                block = meta.ok("start", "--task", DESIGN)
                self.assertEqual(meta.states(), [*after, "OPEN"])
                self.assertEqual([row._replace(state="") for row in meta.rows()], [row._replace(state="") for row in before])
                self.assertIn(MODE_WORDS[mode], block)
                self.assertEqual(fenced_texts(block), [row.text for row in before if row.task == DESIGN and row.is_open])

    def test_finish(self):
        for name, rows, argv, after in FINISH_CASES:
            with self.subTest(case=name):
                meta = self.meta(*[(DESIGN, *row) for row in rows])
                before = meta.recovery.read_text(encoding="utf-8")
                in_flight = any(s != "OPEN" and k != "place" for k, s in rows)
                partial = argv[0] == "PARTIAL" and (in_flight or not rows)  # places alone name no left work
                code, _, err = meta.finish(DESIGN, *argv, left="the lids" if partial else None,
                                           changed="W01 changed" if in_flight else None)
                self.assertEqual(code, 0, err)
                found = [row for row in meta.rows() if row.kind != "report" or row.number <= len(rows)]
                self.assertEqual([row.state for row in found], after)
                cells = [line.rpartition("| ")[0] for line in before.splitlines() if "| text " in line]
                kept = meta.recovery.read_text(encoding="utf-8")
                self.assertEqual([cell for cell in cells if cell not in kept], [])
                if partial:
                    self.assertEqual(found[-1][1:4], (DESIGN, "left", "the lids"))

    def test_a_partial_run_over_places_alone_leaves_its_open_rows_and_no_other(self):
        meta = self.meta((READ_A, "place", "OPEN", "the fence"), (READ_A, "place", "OPEN", "the folder"))
        self.assertIn("name the number of each row that is finished", meta.ok("start", "--task", READ_A))
        self.assert_refused(meta, "the open rows hold the work", "finish", "--task", READ_A, "--status", "PARTIAL",
                            "--done", "1", "--left-file", __file__)
        code, out, err = meta.finish(READ_A, "PARTIAL", "--done", "1")
        self.assertEqual((code, out), (0, "row 1: DONE\nrow 2: LEFT\n"), err)
        self.assertEqual([row[1:5] for row in meta.rows()],
                         [(READ_A, "place", "the fence", "DONE"), (READ_A, "place", "the folder", "LEFT")])
        # The next run is still a run over one place, so its return gives no dependent a row.
        block = meta.ok("start", "--task", READ_A)
        self.assertEqual(fenced_texts(block), ["the folder"])
        self.assertNotIn(MODE_WORDS["whole"], block)
        self.assertNotIn(MODE_WORDS["rest"], block)
        self.assertEqual(meta.finish(READ_A, "COMPLETE")[0], 0)
        self.assertEqual(meta.states(), ["DONE", "DONE"])

    def test_a_first_run_that_returns_complete_writes_nothing(self):
        meta = self.meta((DESIGN, "repair", "OPEN"))
        before = meta.snapshot()
        code, out, _ = meta.finish(DESIGN, "COMPLETE")
        self.assertEqual((code, meta.snapshot()), (0, before))
        self.assertIn("nothing is written", out)

    def test_start_without_an_open_row_writes_nothing(self):
        meta = self.meta((DESIGN, "repair", "DONE"))
        before = meta.snapshot()
        self.assertIn("nothing is written", meta.ok("start", "--task", DESIGN))
        self.assertEqual(meta.snapshot(), before)


class TestClosedDefects(RepairCase):
    def test_a_row_that_start_puts_in_flight_is_no_cut_off_run(self):
        meta = self.meta((DESIGN, "repair", "OPEN"))
        block = meta.ok("start", "--task", DESIGN)
        self.assertNotIn("never returned", block)
        self.assertEqual(meta.states(), ["RUNNING"])

    def test_a_row_that_a_partial_run_never_reached_keeps_its_full_text(self):
        meta = self.meta((DESIGN, "repair", "OPEN", HARD_TEXT), (DESIGN, "repair", "OPEN"))
        meta.ok("start", "--task", DESIGN)
        code, _, err = meta.finish(DESIGN, "PARTIAL", "--done", "2", left="unchecked: W02", changed="W01")
        self.assertEqual(code, 0, err)
        self.assertEqual((meta.rows()[0].text, meta.rows()[0].state), (HARD_TEXT, "LEFT"))
        self.assertEqual(fenced_texts(meta.ok("start", "--task", DESIGN)), [HARD_TEXT, "unchecked: W02"])

    def test_a_blocked_return_after_a_cut_off_run_still_gives_cut_off(self):
        meta = self.meta((DESIGN, "repair", "OPEN"))
        meta.ok("start", "--task", DESIGN)
        for _ in range(2):
            self.assertIn("never returned", meta.ok("start", "--task", DESIGN))
            self.assertEqual(meta.finish(DESIGN, "BLOCKED")[0], 0)
        self.assertEqual(meta.states(), ["CUT OFF"])


class TestPromptBlock(RepairCase):
    def test_the_words_of_each_kind_of_run(self):
        status = "name the number of each row that is finished"
        listed_files = "wins over an instruction to read every listed file"
        place = "Read no source for it"
        nothing = "write `nothing changed` in your status block"
        every_item = "name every work item, decision, convention and section of your files"
        cases = [
            ("open", [("repair", "OPEN")], [status, nothing], [listed_files, place, every_item, "never returned"]),
            ("left", [("left", "LEFT")], [status, nothing, listed_files, "returned PARTIAL."], [place, every_item, MODE_WORDS["whole"]]),
            ("cut off", [("repair", "CUT OFF")], [status, every_item, MODE_WORDS["whole"]], [listed_files, place, nothing]),
            ("place", [("place", "OPEN")], [place, status, "No change report is due for row 1", "remove the old file"],
             [nothing, "all that is left", listed_files, every_item, MODE_WORDS["whole"]]),
            ("both", [("place", "OPEN"), ("repair", "OPEN")],
             [status, nothing, "For row 1, repair that place", "Do the work of row 2,", MODE_WORDS["whole"]], [listed_files, every_item]),
        ]
        for name, rows, held, absent in cases:
            with self.subTest(case=name):
                block = self.meta(*[(DESIGN, *row) for row in rows]).ok("start", "--task", DESIGN)
                self.assertTrue(block.startswith("## Repairs\n"))
                self.assertIn(f"Row 1, kind `{rows[0][0]}`:", block)
                self.assertEqual([words for words in held if words not in block], [])
                self.assertEqual([words for words in absent if words in block], [])

    def test_the_closing_task_gets_no_mode_sentence(self):
        for state in ("OPEN", "LEFT", "CUT OFF"):
            with self.subTest(state=state):
                meta = self.meta((CLOSING, "repair", state))
                meta.ratify()
                block = meta.ok("start", "--task", CLOSING)
                self.assertIn("- Do the work of row 1.\n", block)
                for words in ("whole of your files", "as checked", "never returned", "section of your files", "nothing changed"):
                    self.assertNotIn(words, block)
                self.assertIn("name the number of each row that is finished", block)


class TestChangeReports(RepairCase):
    def reports(self, task, status="COMPLETE", kind="repair", **options):
        meta = self.meta((task, kind, "RUNNING"))
        code, out, err = meta.finish(task, status, changed="W01 \u2014 moved", **options)
        self.assertEqual(code, 0, err)
        return [row for row in meta.rows() if row.kind == "report"], out

    def test_each_direct_dependent_but_the_closing_task_gets_one_row(self):
        for task, dependents in ((READ_A, [READ_B, FACTS]), (READ_B, [FACTS, SECOND]), (FACTS, [DESIGN]), (SECOND, [])):
            with self.subTest(task=task):
                rows, out = self.reports(task)
                self.assertEqual([(row.task, row.state) for row in rows], [(name, "OPEN") for name in dependents])
                for row in rows:
                    self.assertIn(task, row.text)
                    self.assertTrue(row.text.endswith("\n\nW01 \u2014 moved"))
                    self.assertIn(f"kind `report`, for {row.task}", out)
                self.assertEqual("adds no row" in out, not dependents)

    def test_a_partial_and_a_blocked_return_add_the_rows_too(self):
        self.assertEqual(len(self.reports(READ_A, "PARTIAL", left="W02")[0]), 2)
        self.assertEqual(len(self.reports(READ_A, "BLOCKED")[0]), 2)

    def test_a_run_that_changed_nothing_adds_no_report_row(self):
        for status, state, after in (("COMPLETE", "RUNNING", ["DONE"]), ("BLOCKED", "RUNNING", ["OPEN"]),
                                     ("PARTIAL", "RUNNING, rest checked", ["LEFT", "LEFT"])):
            with self.subTest(status=status):
                meta = self.meta((READ_A, "repair", state))
                code, out, err = meta.finish(READ_A, status, "--unchanged", left="W02" if status == "PARTIAL" else None)
                self.assertEqual(code, 0, err)
                self.assertIn("no dependent got a row", out)
                self.assertEqual(meta.states(), after)
                self.assertNotIn("report", [row.kind for row in meta.rows()])

    def test_a_blocked_return_needs_a_report_too(self):
        meta = self.meta((READ_A, "repair", "RUNNING"))
        self.assert_refused(meta, "a BLOCKED return with rows needs --changed-file", "finish", "--task", READ_A, "--status", "BLOCKED")
        self.assertEqual(meta.finish(READ_A, "BLOCKED", changed="W01")[0], 0)
        self.assertEqual([row[1:3] + row[4:5] for row in meta.rows()],
                         [(READ_A, "repair", "OPEN"), (READ_B, "report", "OPEN"), (FACTS, "report", "OPEN")])

    def test_a_blocked_return_after_a_cut_off_run_needs_no_report(self):
        meta = self.meta((READ_A, "repair", "CUT OFF"))
        meta.ok("start", "--task", READ_A)
        self.assertEqual(meta.finish(READ_A, "BLOCKED")[0], 0)
        self.assertEqual(meta.states(), ["CUT OFF"])

    def test_unchanged_is_refused_after_a_cut_off_run(self):
        for status in ("COMPLETE", "PARTIAL", "BLOCKED"):
            with self.subTest(status=status):
                meta = self.meta((READ_A, "repair", "CUT OFF"))
                meta.ok("start", "--task", READ_A)
                left = ["--left-file", __file__] if status == "PARTIAL" else []
                self.assert_refused(meta, "--changed-file is needed",
                                    "finish", "--task", READ_A, "--status", status, "--unchanged", *left)

    def test_a_place_and_the_closing_task_add_no_row(self):
        for task, kind, why in ((READ_A, "place", "only `place` rows"), (CLOSING, "repair", "it is the closing task")):
            with self.subTest(task=task):
                rows, out = self.reports(task, kind=kind)
                self.assertEqual(rows, [])
                self.assertIn(why, out)

    def test_a_return_of_a_place_or_of_the_closing_task_needs_no_report(self):
        for task, kind in ((READ_A, "place"), (CLOSING, "repair")):
            with self.subTest(task=task):
                self.assertEqual(self.meta((task, kind, "RUNNING")).finish(task, "COMPLETE")[0], 0)


class TestStatus(RepairCase):
    @staticmethod
    def numbers(out):
        return [int(number) for number in re.findall(r"^row ([0-9]+) ", out, re.MULTILINE)]

    def test_a_producer_stands_before_its_dependents_and_then_the_number_counts(self):
        meta = self.meta((CLOSING, "repair", "OPEN"), (SECOND, "repair", "OPEN"), (DESIGN, "report", "LEFT"), (READ_B, "place", "OPEN"),
                         (DESIGN, "repair", "OPEN"), (READ_A, "repair", "DONE"), (READ_A, "repair", "CUT OFF"))
        code, out, _ = meta.run("status")
        self.assertEqual((code, self.numbers(out)), (1, [7, 4, 3, 5, 2, 1]))
        self.assertIn("open rows that can run: 1\nrow 7 ", out)
        self.assertIn("rows that wait for another task: 4\nrow 4 ", out)
        self.assertIn("rows that wait for the gate `approaches`: 1\nrow 1 ", out)
        meta.ratify()
        code, out, _ = meta.run("status")
        self.assertEqual((code, self.numbers(out)), (1, [7, 4, 3, 5, 2, 1]))
        self.assertIn("rows that wait for another task: 5\nrow 4 ", out)
        self.assertNotIn("wait for the gate", out)

    def test_a_row_waits_until_each_direct_producer_reads_complete(self):
        # The producer READ_A ran twice, and READ_B, the other producer of FACTS, never ran.
        meta = self.meta()
        for task in (READ_B, FACTS, DESIGN, SECOND, CLOSING):
            meta.set_status(task, "PENDING")
        self.assertEqual(meta.finish(READ_A, "PARTIAL", left="the lids")[0], 0)
        meta.ok("start", "--task", READ_A)
        self.assertEqual(meta.finish(READ_A, "COMPLETE", changed="W01")[0], 0)
        self.assertEqual([(row.task, row.state) for row in meta.rows()],
                         [(READ_A, "DONE"), (READ_B, "OPEN"), (FACTS, "OPEN")])
        code, out, err = meta.run("status")
        ready, heading, waiting = out.partition("rows that wait for another task: 1\n")
        self.assertEqual((code, self.numbers(ready)), (1, [2]), err)
        self.assertTrue(heading, out)
        self.assertTrue(waiting.startswith(f"row 3 | {FACTS} | report | OPEN | waits for {READ_B} (PENDING) | "), waiting)
        # The first run of READ_B takes its row and leaves the row of FACTS waiting until the status row changes.
        meta.ok("start", "--task", READ_B)
        self.assertEqual(meta.finish(READ_B, "COMPLETE", "--unchanged")[0], 0)
        code, out, _ = meta.run("status")
        self.assertEqual((code, self.numbers(out)), (1, [3]))
        meta.set_status(READ_B, "**COMPLETE** (2026-12-01)")
        code, out, _ = meta.run("status")
        self.assertEqual((code, self.numbers(out)), (1, [3]))
        self.assertNotIn("wait", out)

    def test_a_waiting_row_names_every_unfinished_producer_and_keeps_its_note(self):
        meta = self.meta((SECOND, "repair", "RUNNING"))
        meta.set_status(READ_B, "PARTIAL")
        meta.set_status(DESIGN, "")
        meta.set_status(FACTS, "PENDING")  # a producer of a producer, with no open row, holds nothing back
        code, out, _ = meta.run("status")
        self.assertEqual(code, 1)
        self.assertIn(f"| waits for {READ_B} (PARTIAL), {DESIGN} (no status) | text 1\n", out)
        self.assertNotIn(FACTS, out)
        self.assertIn("a run that began was cut off", out)

    def test_the_closing_task_waits_for_its_gate_and_then_for_its_producers(self):
        meta = self.meta((CLOSING, "repair", "OPEN"))
        meta.set_status(SECOND, "PENDING")
        code, out, _ = meta.run("status")
        self.assertEqual((code, "wait for the gate" in out, f"waits for {SECOND} (PENDING)" in out), (1, True, True))
        meta.ratify()
        code, out, _ = meta.run("status")
        self.assertEqual((code, "wait for the gate" in out, f"waits for {SECOND} (PENDING)" in out), (1, False, True))

    def test_a_row_waits_while_its_producer_owes_a_repair(self):
        # FACTS reads COMPLETE, and its repair waits for READ_B. So DESIGN would read a part that is about to change.
        meta = self.meta((DESIGN, "repair", "OPEN"), (FACTS, "repair", "OPEN"))
        meta.set_status(READ_B, "PENDING")
        code, out, _ = meta.run("status")
        self.assertEqual((code, self.numbers(out)), (1, [2, 1]), out)
        self.assertIn(f"row 2 | {FACTS} | repair | OPEN | waits for {READ_B} (PENDING) | text 2\n", out)
        self.assertIn(f"row 1 | {DESIGN} | repair | OPEN | waits for {FACTS} (open row) | text 1\n", out)
        # The first waiting row names a task, and its run frees the rows one after another.
        meta.set_status(READ_B, "COMPLETE")
        for task, number in ((FACTS, 2), (DESIGN, 1)):
            code, out, _ = meta.run("status")
            self.assertEqual((code, self.numbers(out.partition("rows that wait")[0])), (1, [number]), out)
            meta.ok("start", "--task", task)
            self.assertEqual(meta.finish(task, "COMPLETE", "--unchanged")[0], 0)
        self.assertEqual(meta.run("status")[0], 0)

    def test_a_row_waits_for_an_open_row_in_any_state_and_at_any_distance(self):
        for state in sorted(repairs.STATES):
            with self.subTest(state=state):
                meta = self.meta((READ_A, "place", state), (SECOND, "repair", "OPEN"))  # READ_A is no direct producer
                code, out, _ = meta.run("status")
                self.assertEqual(code, 1)
                self.assertEqual(f"| waits for {READ_A} (open row) |" in out, state != "DONE", out)

    def test_the_status_of_a_direct_producer_stands_before_its_open_row(self):
        meta = self.meta((READ_B, "repair", "OPEN"), (FACTS, "repair", "OPEN"))
        meta.set_status(READ_B, "PARTIAL")
        self.assertIn(f"| waits for {READ_B} (PARTIAL) | text 2\n", meta.run("status")[1])

    def test_rows_of_two_tasks_that_do_not_depend_on_each_other_can_both_run(self):
        meta = self.meta((SECOND, "repair", "OPEN"), (DESIGN, "repair", "OPEN"))
        meta.write_task(SECOND, f"cross-sprint: {READ_B}")
        code, out, _ = meta.run("status")
        self.assertEqual((code, sorted(self.numbers(out)), "wait" in out), (1, [1, 2], False), out)

    def test_start_refuses_the_closing_task_while_an_earlier_task_has_an_open_row(self):
        # The first run of the closing task has no row of its own, and it waits too.
        for own in ([], [(CLOSING, "repair", "OPEN")]):
            with self.subTest(own_rows=len(own)):
                meta = self.meta((READ_A, "place", "OPEN"), (DESIGN, "repair", "LEFT"), (READ_A, "place", "RUNNING"),
                                 (SECOND, "repair", "DONE"), *own)
                meta.ratify()
                self.assert_refused(meta, f"has an open row: {READ_A} (rows 1, 3); {DESIGN} (row 2)\n", "start", "--task", CLOSING)
                # A reading task can be repaired at any time, and so can every other task.
                meta.ok("start", "--task", DESIGN)
                self.assertEqual(meta.finish(DESIGN, "COMPLETE", "--unchanged")[0], 0)
                self.assert_refused(meta, f"{READ_A} (rows 1, 3)\n", "start", "--task", CLOSING)
                meta.ok("start", "--task", READ_A)
                self.assertEqual(meta.finish(READ_A, "COMPLETE")[0], 0)
                # The step status of a producer plays no part here.
                meta.set_status(SECOND, "PENDING")
                self.assertEqual("## Repairs" in meta.ok("start", "--task", CLOSING), bool(own))

    def test_a_producer_whose_status_cannot_be_read_is_refused_by_status_alone(self):
        def no_file(meta):
            meta.recovery_path(READ_B).unlink()

        def two_files(meta):
            meta.write("Copy/PN-S01-02-Recovery.md", "x")

        def no_row(meta):
            path = meta.recovery_path(READ_B)
            path.write_text(path.read_text(encoding="utf-8").replace("| 1 | Work |", "| 2 | Work |"), encoding="utf-8")

        for change, words in ((no_file, "0 files named PN-S01-02-Recovery.md"), (two_files, "2 files named PN-S01-02-Recovery.md"),
                              (no_row, f"has no row of {READ_B}")):
            with self.subTest(case=change.__name__):
                meta = self.meta((FACTS, "repair", "OPEN"))
                change(meta)
                self.assert_refused(meta, words, "status")
                self.assertEqual(meta.add(FACTS, "one more"), 2)
                meta.ok("start", "--task", FACTS)
                self.assertEqual(meta.finish(FACTS, "COMPLETE", "--unchanged")[0], 0)
                # The task has no open row now, so nobody reads its producers.
                self.assertEqual(meta.run("status")[0], 0)

    def test_exit_0_means_that_no_task_owes_work(self):
        design, closing = (DESIGN, "repair", "OPEN"), (CLOSING, "repair", "OPEN")
        cases = [
            # (what the case is, rows, status by task, the approaches gate is ratified, exit code)
            ("no row", [], {}, False, 0),
            ("a done row", [(DESIGN, "repair", "DONE")], {}, False, 0),
            ("a row that can run", [design], {}, False, 1),
            ("a row that waits for a blocked task", [design], {FACTS: "BLOCKED"}, False, 1),
            ("the same after the gate", [design], {FACTS: "BLOCKED"}, True, 1),
            ("the gate alone holds the row", [closing], {}, False, 0),
            ("the gate and a blocked task hold the row", [closing], {SECOND: "BLOCKED"}, False, 1),
            ("the gate holds one row of two", [closing, design], {FACTS: "BLOCKED"}, False, 1),
            ("the closing task can run", [closing], {}, True, 1),
            ("the closing task waits for a blocked task", [closing], {SECOND: "BLOCKED"}, True, 1),
        ]
        for name, rows, statuses, ratified, wanted in cases:
            with self.subTest(case=name):
                meta = self.meta(*rows)
                for task, status in statuses.items():
                    meta.set_status(task, status)
                if ratified:
                    meta.ratify()
                code, out, err = meta.run("status")
                self.assertEqual(code, wanted, out + err)
                for task in statuses:  # the output names the task that somebody must run
                    self.assertIn(f"{task} (BLOCKED)", out)

    def test_a_row_in_flight_says_what_it_means_with_no_run(self):
        code, out, _ = self.meta((DESIGN, "repair", "RUNNING, rest checked")).run("status")
        self.assertEqual(code, 1)
        (hint,) = [line for line in out.splitlines() if "in flight now" in line]
        for words in ("a run that began was cut off, so use `start`",
                      "when the spawn itself was refused, no run began, so dispatch with the block that `start` printed"):
            self.assertIn(words, hint)
        self.assertNotIn("cut off", self.meta((DESIGN, "repair", "OPEN")).run("status")[1])


class TestRefusals(RepairCase):
    def test_a_table_that_cannot_be_read(self):
        row = f"| 1 | {DESIGN} | repair | text 1 | OPEN |\n"
        cases = [
            ("no table", f"{HEADER}{row}", "no table here\n", "has no table"),
            ("two tables", f"{HEADER}{row}", f"{HEADER}{row}\n{HEADER}", "a second table"),
            ("no separator", f"{HEADER}{row}", f"{HEADER.splitlines()[0]}\n{row}", "no separator row"),
            ("a cell too many", row, row.replace("text 1", "a | b"), "6 cells"),
            ("a cell too few", row, row.replace("| repair ", ""), "4 cells"),
            ("a repeated number", row, row * 2, "the number 1 is repeated"),
            ("no number", row, row.replace("| 1 |", "| x |"), "no row number"),
            ("an unknown kind", row, row.replace("repair", "fix"), "unknown kind `fix`"),
            ("an unknown state", row, row.replace("OPEN", "PENDING"), "unknown state `PENDING`"),
            ("an unknown task", row, row.replace(DESIGN, "PN-S02-01-09"), "no task file of `PN-S02-01-09`"),
            ("an empty text", row, row.replace("text 1", ""), "has no text"),
            ("a row below a blank line", row, f"{row}\n{row}", "belongs to no table"),
            ("a row with no first pipe", row, f"{row}{row[2:]}", "does not start with a pipe"),
            ("two sections", BELOW, "\n## User-Action Gate\n", "2 sections"),
        ]
        for name, old, new, words in cases:
            with self.subTest(case=name):
                meta = self.meta((DESIGN, "repair", "OPEN"))
                head, found, below = meta.recovery.read_bytes().decode().rpartition(old)
                self.assertTrue(found)
                meta.recovery.write_bytes(f"{head}{new}{below}".encode())
                for argv in (["start", "--task", DESIGN], ["status"], ["add", "--task", DESIGN, "--text-file", "-"],
                             ["finish", "--task", DESIGN, "--status", "BLOCKED"]):
                    self.assert_refused(meta, words, *argv, stdin=b"text")

    def test_the_fault_of_a_row_names_its_file_and_line(self):
        meta = self.meta((DESIGN, "repair", "OPEN"), (DESIGN, "repair", "PENDING"))
        lines = meta.recovery.read_text(encoding="utf-8").splitlines()
        line = next(i for i, text in enumerate(lines, 1) if "PENDING" in text)
        self.assert_refused(meta, f"{meta.recovery}:{line}: ", "status")

    def test_a_folder_that_cannot_be_read(self):
        def no_recovery(meta):
            meta.recovery.unlink()

        def two_recoveries(meta):
            meta.write("Copy/PN-S02-01-Recovery.md", "x")

        def other_spelling(meta):
            meta.write("Copy/PN-S02-01-9-Opus-Other.md", "**Task ID:** PN-S02-01-09\n**Depends On:** 01\n")

        def other_name(meta):
            meta.write("Copy/PN-S02-01-09-Opus-Other.md", f"**Task ID:** {DESIGN}\n")

        def other_name_without_agent(meta):
            meta.write("Copy/PN-S02-01-09-Other.md", f"**Task ID:** {DESIGN}\n**Depends On:** 01\n")

        def no_depends_line(meta):
            path = meta.task_path(CLOSING)
            path.write_text(path.read_text(encoding="utf-8").replace("**Depends On:**", "**Needs:**"), encoding="utf-8")

        def bad_task_file_without_agent(meta):
            path = meta.write("Copy/PN-S02-01-02a-Work.md", "")
            path.write_bytes(b"**Task ID:** PN-S02-01-02a\n**Depends On:** 01\n\xff")

        def bad_bytes(meta):
            meta.recovery.write_bytes(meta.recovery.read_bytes() + b"\xff")

        def bad_task_file(meta):
            path = meta.task_path(DESIGN)
            path.write_bytes(path.read_bytes() + b"\xff")

        for change, words in ((no_recovery, "0 files named"), (two_recoveries, "2 files named"),
                              (other_spelling, "name two tasks"),
                              (other_name, "name two tasks"), (other_name_without_agent, "name two tasks"),
                              (no_depends_line, f"{CLOSING}-Opus-Work.md: the **Depends On:** line is missing"),
                              (bad_bytes, "not UTF-8"), (bad_task_file, f"{DESIGN}-Opus-Work.md: not UTF-8"),
                              (bad_task_file_without_agent, "PN-S02-01-02a-Work.md: not UTF-8")):
            with self.subTest(case=change.__name__):
                meta = self.meta((DESIGN, "repair", "OPEN"))
                change(meta)
                self.assert_refused(meta, words, "status")

    def test_a_task_output_in_a_wrong_folder_holds_no_command_back(self):
        # The `**Task ID:**` line names the real task, and the bytes that end the file are no UTF-8 text.
        text = f"**Task ID:** {READ_A}\n".encode()
        plain = {"text": text, "a bad byte": text + b"\xff"}
        copied = {**plain, "both header lines": text + b"**Depends On:** None\n"}
        for name, contents in (("PN-META-S01-01-01-Jars.md", copied), ("PN-META-S01-01-01-Sonnet-Jars.md", copied),
                               (f"{READ_A}-Jars.md", copied), (f"{READ_A}Jars.md", copied),
                               (f"{READ_A}bJars.md", copied), (f"{READ_A}-Sonnet-Jars.md", plain)):
            for content, data in contents.items():
                with self.subTest(name=name, content=content):
                    meta = self.meta()
                    stray = meta.write(f"{meta.folder(READ_A)}/{name}", "")
                    stray.write_bytes(data)
                    # An id with `META` is the name of an output, so only the other names need a note.
                    note = "" if "META" in name else self.note(stray)
                    for wanted, out_start, *argv in (
                        (0, "1\n", "add", "--task", READ_A, "--place", "--text-file", "-"),
                        (1, "open rows that can run: 1\n", "status"),
                        (0, "## Repairs\n", "start", "--task", READ_A),
                        (0, "row 1: DONE\n", "finish", "--task", READ_A, "--status", "COMPLETE"),
                        (0, "open rows that can run: 0\n", "status"),
                    ):
                        code, out, err = meta.run(*argv, stdin=b"move the file")
                        self.assertEqual((code, err), (wanted, note), argv)
                        self.assertTrue(out.startswith(out_start), out)
                        self.assertNotIn("note:", out)

    @staticmethod
    def note(path):
        return f"note: {path}: the name carries a task id, and the file is not read as a task file\n"

    def test_every_mix_of_files_that_name_one_step(self):
        own = "PN-S03-01-01"
        id_line, both_lines = f"**Task ID:** {own}\n", f"**Task ID:** {own}\n**Depends On:** None\n"
        classes = {  # the name and the text of a candidate
            "both": (f"{own}-Opus-{{}}.md", both_lines), "header": (f"{own}-{{}}.md", both_lines),
            "name": (f"{own}-Opus-{{}}.md", id_line), "neither": (f"{own}-{{}}.md", id_line),
        }
        mixes = [mix for size in (1, 2, 3) for mix in itertools.combinations_with_replacement(classes, size)]
        self.assertEqual(len(mixes), 34)
        for number, mix in enumerate(mixes):
            with self.subTest(mix=mix):
                root = self.tmp / f"mix-{number}"
                root.mkdir()
                files = []
                for place, kind in enumerate(mix):
                    name, text = classes[kind]
                    files.append(root / name.format(f"File{place}"))
                    files[-1].write_text(text, encoding="utf-8")
                complete, half = mix.count("both"), mix.count("header") + mix.count("name")
                if complete:
                    claims = [path for path, kind in zip(files, mix, strict=True) if kind == "both"]
                else:
                    claims = [path for path, kind in zip(files, mix, strict=True) if kind in ("header", "name")]
                err = io.StringIO()
                if complete >= 2 or (complete == 0 and half >= 2):
                    with contextlib.redirect_stderr(err), self.assertRaises(repairs.InputError) as caught:
                        repairs.find_tasks(root, sorted(files))
                    named = [path for path in files if str(path) in str(caught.exception)]
                    self.assertEqual(named, claims)
                    continue
                with contextlib.redirect_stderr(err):
                    tasks = repairs.find_tasks(root, sorted(files))
                wanted = claims if complete == 1 or half == 1 else []
                self.assertEqual([(task_id, task.path) for task_id, task in tasks.items()], [(own, path) for path in wanted])
                notes = [self.note(path) for path in files if path not in wanted]
                self.assertEqual(sorted(err.getvalue().splitlines(keepends=True)), sorted(notes))

    def test_a_broken_task_file_does_not_lose_to_an_older_copy(self):
        meta = self.meta((READ_A, "repair", "OPEN"))
        path = meta.task_path(READ_A)
        whole = path.read_text(encoding="utf-8")
        path.write_text(whole.replace("**Depends On:**", "**Needs:**"), encoding="utf-8")
        copy = meta.write(f"{meta.folder(READ_A)}/{READ_A}-notes.md", whole)
        for named in (path, copy):
            self.assert_refused(meta, str(named), "status")

    def test_a_skipped_file_with_the_id_of_a_missing_task_gets_a_note(self):
        meta = self.meta((READ_A, "repair", "OPEN"))
        path = meta.write("Copy/PN-S02-01-02a-Work.md", "**Task ID:** PN-S02-01-02a\n**Needs:** 01\n")
        code, _, err = meta.run("status")
        self.assertEqual((code, err), (1, self.note(path)))

    def test_a_saved_plan_below_outputs_changes_no_command(self):
        commands = [("status",), ("add", "--task", DESIGN, "--text-file", "-"), ("start", "--task", DESIGN),
                    ("finish", "--task", DESIGN, "--status", "COMPLETE", "--unchanged"), ("status",)]
        for place in ("saved", "."):
            with self.subTest(place=place):
                meta = self.meta((READ_A, "repair", "OPEN"))
                first = meta.recovery.read_bytes()
                before = [meta.run(*argv, stdin=b"the lid is wrong") for argv in commands]
                after_first = meta.recovery.read_bytes()
                self.assertEqual([code for code, _, _ in before[1:4]], [0, 0, 0], before)
                meta.recovery.write_bytes(first)
                saved = meta.root / meta.folder(CLOSING) / "Outputs" / place
                for name in {meta.folder(task_id) for task_id in DEPENDS}:
                    shutil.copytree(meta.root / name, saved / name, ignore=shutil.ignore_patterns("Outputs"))
                self.assertEqual([meta.run(*argv, stdin=b"the lid is wrong") for argv in commands], before)
                self.assertEqual(meta.recovery.read_bytes(), after_first)
                self.assertEqual((saved / meta.recovery.relative_to(meta.root)).read_bytes(), first)

    def test_two_spellings_of_one_step_are_two_files_for_it(self):
        for first, second in ((DESIGN, "PN-S02-01-2"), ("PN-S02-01-02a", "PN-S02-01-02A")):
            with self.subTest(second=second):
                meta = self.meta((READ_A, "repair", "OPEN"))
                meta.write_task(first, "01")
                other = meta.write(f"{meta.folder(second)}/{second}-Opus-X.md", f"**Task ID:** {second}\n**Depends On:** 01\n")
                for named in (meta.task_path(first), other):
                    self.assert_refused(meta, str(named), "status")

    def test_what_counts_as_the_header_and_as_the_name_form(self):
        own = "PN-S03-01-01a"
        line = f"**Task ID:** {own}\n"
        no_agent = (f"{own}-Work.md", f"{own}.md", f"{own}_Work.md", f"{own}-Jars-Opus-Work.md", f"{own}-Opusculum-Work.md")
        with_agent = tuple(f"{own}-{agent}-Work.md" for agent in ("Opus", "Sonnet", "Haiku"))
        for header, names, found in (
            (f"{line}**Depends On:** None\n", no_agent + with_agent, {own}),
            (f"{line}**Depends On:**", no_agent + with_agent, {own}),  # an empty value is a line too
            (line, with_agent, {own}),
            (line, no_agent, set()),
            ("**Depends On:** None\n", no_agent, set()),
            (f"## Notes\n\n{line}**Depends On:** None\n", no_agent, set()),  # below the header
        ):
            for name in names:
                with self.subTest(header=header, name=name):
                    meta = self.meta()
                    meta.write(f"Copy/{name}", header)
                    tasks = repairs.find_tasks(meta.root, repairs._markdown_files(meta.root))
                    self.assertEqual(set(tasks) - set(DEPENDS), found)

    def test_an_empty_dependency_of_a_file_without_an_agent_in_its_name_is_refused(self):
        meta = self.meta((READ_A, "repair", "OPEN"))
        meta.write("Copy/PN-S02-01-02a-Work.md", "**Task ID:** PN-S02-01-02a\n**Depends On:**")
        self.assert_refused(meta, "PN-S02-01-02a-Work.md: the **Depends On:** line is missing, empty", "status")

    def test_a_lettered_step_without_an_agent_in_its_name_stays_in_the_plan(self):
        lettered = "PN-S02-01-02a"
        meta = self.meta((FACTS, "repair", "RUNNING"))
        meta.write_task(SECOND, "02")
        meta.write_task(CLOSING, "01-03")
        meta.write(f"{meta.folder(lettered)}/{lettered}-Work.md", f"**Task ID:** {lettered}\n**Depends On:** 01\n")
        self.assertEqual(meta.finish(FACTS, "COMPLETE", changed="W01 moved")[0], 0)
        self.assertEqual([row.task for row in meta.rows() if row.kind == "report"], [DESIGN, lettered])
        # The range of the closing task covers the lettered step.
        meta.ratify()
        self.assert_refused(meta, f"{lettered} (row 3)", "start", "--task", CLOSING)

    def test_a_task_with_neither_the_header_nor_the_name_is_reported_as_missing(self):
        for rows, words in (([(DESIGN, "repair", "OPEN")], f"no task file of `{DESIGN}`"),
                            ([(FACTS, "repair", "OPEN")], "has no task file in the folder")):
            with self.subTest(words=words):
                meta = self.meta(*rows)
                meta.task_path(DESIGN).unlink()
                meta.write(f"{meta.folder(DESIGN)}/{DESIGN}-Work.md", f"**Task ID:** {DESIGN}\n")
                self.assert_refused(meta, words, "status")

    def test_a_dependency_that_cannot_be_read(self):
        cases = [
            ("no task in it", "the lids", "names no task"), ("a session only", "cross-session: PN-S01-01", "names no task"),
            ("no such task", "07", "no task file"), ("nothing", "", "missing, empty"), ("a list below", "\n- 01", "missing, empty"),
            ("a circle", "03", "form a circle"),
        ]
        for name, depends, words in cases:
            with self.subTest(case=name):
                meta = self.meta((READ_A, "repair", "RUNNING"))
                meta.write_task(FACTS, depends)
                self.assert_refused(meta, words, "status")
                if name != "a circle":
                    self.assert_refused(meta, str(meta.task_path(FACTS)), "finish", "--task", READ_A, "--status", "COMPLETE",
                                        "--changed-file", "-", stdin=b"W01")

    def test_a_dependency_on_a_task_of_another_plan_holds_nothing_back(self):
        meta = self.meta((READ_A, "repair", "OPEN"))
        meta.write_task(READ_A, "cross-sprint: ZZ-S01-01-01")
        self.assertEqual(meta.run("status")[0], 1)

    def test_an_argument_that_does_not_fit(self):
        finish = ["finish", "--task", DESIGN, "--status"]
        cases = [
            ("add: unknown task", ["add", "--task", "PN-S02-01-09", "--text-file", "-"], "no task file"),
            ("add: empty text", ["add", "--task", DESIGN, "--text-file", "-"], "the text is empty"),
            ("add: no such file", ["add", "--task", DESIGN, "--text-file", "no-such-file.md"], "no-such-file.md"),
            ("start: the gate is open", ["start", "--task", CLOSING], "waits"),
            ("PARTIAL without the rest", [*finish, "PARTIAL", "--changed-file", __file__], "needs --left-file"),
            ("PARTIAL without a report", [*finish, "PARTIAL", "--left-file", __file__], "needs --changed-file"),
            ("COMPLETE without a report", [*finish, "COMPLETE"], "needs --changed-file"),
            ("COMPLETE with a rest", [*finish, "COMPLETE", "--left-file", __file__], "takes no --left-file"),
            ("BLOCKED with done rows", [*finish, "BLOCKED", "--done", "1"], "--done takes no BLOCKED"),
            ("done: an open row", [*finish, "COMPLETE", "--done", "1,2", "--changed-file", __file__], "names 2"),
            ("done: a row of another task", [*finish, "COMPLETE", "--done", "3", "--changed-file", __file__], "names 3"),
            ("done: no number", [*finish, "COMPLETE", "--done", "one"], "no list of row numbers"),
            ("an empty report", [*finish, "COMPLETE", "--changed-file", "-"], "the text is empty"),
            ("both from stdin", [*finish, "PARTIAL", "--left-file", "-", "--changed-file", "-"], "only one text"),
            ("a report with no row in flight",
             ["finish", "--task", FACTS, "--status", "COMPLETE", "--changed-file", __file__], "would be lost"),
            ("no change with no row in flight", ["finish", "--task", FACTS, "--status", "COMPLETE", "--unchanged"], "is in flight"),
            ("a report and no change", [*finish, "COMPLETE", "--unchanged", "--changed-file", __file__], "not allowed with"),
            ("an unknown status", [*finish, "DONE"], "invalid choice"),
            ("a shortened flag", [*finish, "BLOCKED", "--change", __file__], "unrecognized arguments"),
        ]
        for name, argv, words in cases:
            with self.subTest(case=name):
                meta = self.meta((DESIGN, "repair", "RUNNING"), (DESIGN, "repair", "OPEN"), (SECOND, "repair", "RUNNING"))
                self.assert_refused(meta, words, *argv)

    def test_a_gate_that_cannot_be_read_holds_the_closing_task(self):
        for name, new, words in (("no row", "| other | OPEN |", "has no row"), ("a state", "| approaches | ASKED |", "ASKED")):
            with self.subTest(case=name):
                meta = self.meta((CLOSING, "repair", "OPEN"))
                meta.swap("| approaches | OPEN |", new)
                self.assert_refused(meta, words, "start", "--task", CLOSING)
                self.assert_refused(meta, words, "status")

    def test_a_closing_id_that_names_no_task(self):
        meta = self.meta()
        for closing in ("04", "PN-S02-01", "PN-S02-01-09"):
            with self.subTest(closing=closing), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(repairs.main(["--meta-dir", str(meta.root), "--closing", closing, "status"]), 2)

    def test_a_write_that_fails_changes_nothing(self):
        meta = self.meta((DESIGN, "repair", "OPEN"))
        sim = self.enterContext(simulated_errors())
        with mock.patch("atomic_replace.replace_retrying", side_effect=sim.side_effect(OSError("disk full"))):
            self.assert_refused(meta, "disk full", "start", "--task", DESIGN)
            # One line for the person, and no traceback, which would hold the same words.
            self.assertEqual(meta.run("start", "--task", DESIGN), (2, "", "error: disk full\n"))

    def test_a_file_that_changes_during_the_command_is_not_overwritten(self):
        meta = self.meta((DESIGN, "repair", "OPEN"))
        table = repairs.parse_table(meta.recovery, meta.recovery.read_bytes())
        meta.add(DESIGN, "a row of a second command")
        with self.assertRaises(repairs.InputError):
            repairs.save(table, {1: "DONE"}, [])
        self.assertEqual(meta.states(), ["OPEN", "OPEN"])

    def test_an_internal_error_never_reads_as_a_row_that_can_run(self):
        meta = self.meta()
        with mock.patch.object(repairs, "find_depths", side_effect=RuntimeError("a defect")):
            self.assert_refused(meta, "a defect", "status")


class TestLock(RepairCase):
    """Two commands at the same time never lose a row, and nothing of the lock stays behind."""

    HOLDER = ("import sys, time; from pathlib import Path; sys.path.insert(0, sys.argv[1]); sys.dont_write_bytecode = True\n"
              "import discovery_repairs as repairs\n"
              "with repairs.locked(Path(sys.argv[2])):\n"
              "    print('held', flush=True)\n"
              "    time.sleep(120)\n")

    def spawn(self, *argv):
        child = subprocess.Popen(
            [sys.executable, "-B", *map(str, argv)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        for clean in (child.stdout.close, child.stdin.close, child.wait, child.kill):  # the last one runs first
            self.addCleanup(clean)
        return child

    @staticmethod
    def names(meta):
        return sorted(path.relative_to(meta.root).as_posix() for path in meta.root.rglob("*"))

    def test_adds_at_the_same_time_lose_no_row(self):
        meta = self.meta()
        names = self.names(meta)
        script = [SCRIPTS / "discovery_repairs.py", "--meta-dir", meta.root, "--closing", CLOSING]
        children = {f"finding {n}": self.spawn(*script, "add", "--task", DESIGN, "--text-file", "-") for n in range(8)}
        time.sleep(1)  # each process now waits for its text, so all of them go on at one moment
        for text, child in children.items():
            child.stdin.write(text.encode())
            child.stdin.close()
        printed = {}
        for text, child in children.items():
            out = child.stdout.read().decode()
            if child.wait(timeout=60) == 0:
                printed[text] = int(out)
            else:
                self.assertEqual(child.returncode, 2, out)
                self.assertIn("nothing was written", out)
        self.assertTrue(printed)
        self.assertEqual({row.text: row.number for row in meta.rows()}, printed)
        self.assertEqual(sorted(printed.values()), list(range(1, len(printed) + 1)))
        self.assertEqual(self.names(meta), names)

    def test_a_second_command_between_the_check_and_the_write_is_refused(self):
        meta = self.meta()
        real, second = repairs.write_text_atomic, []

        def write_after_a_second_command(path, text):
            with mock.patch.object(repairs, "write_text_atomic", real):
                second.append(meta.run("add", "--task", DESIGN, "--text-file", "-", stdin=b"second"))
            real(path, text)

        with mock.patch.object(repairs, "write_text_atomic", write_after_a_second_command), \
                mock.patch.object(repairs, "LOCK_WAIT", 0.2, create=True):
            self.assertEqual(meta.add(DESIGN, "first"), 1)
        ((code, out, err),) = second
        self.assertEqual((code, out, [row.text for row in meta.rows()]), (2, "", ["first"]), err)
        self.assertIn("another command works on", err)
        self.assertEqual(meta.add(DESIGN, "second"), 2)

    def test_a_living_owner_refuses_each_write_and_a_dead_one_blocks_nothing(self):
        meta = self.meta((DESIGN, "repair", "OPEN"), (SECOND, "repair", "RUNNING"))
        names, raw = self.names(meta), meta.recovery.read_bytes()
        child = self.spawn("-c", self.HOLDER, SCRIPTS, meta.recovery)
        self.assertEqual(child.stdout.readline().strip(), b"held")
        (lock,) = set(self.names(meta)) - set(names)
        self.assertFalse(lock.endswith(".md"), lock)
        with mock.patch.object(repairs, "LOCK_WAIT", 0.2):
            for argv in (["add", "--task", DESIGN, "--text-file", "-"], ["start", "--task", DESIGN],
                         ["finish", "--task", SECOND, "--status", "COMPLETE", "--unchanged"]):
                with self.subTest(command=argv[0]):
                    code, out, err = meta.run(*argv, stdin=b"text")
                    self.assertEqual((code, out), (2, ""), err)
                    self.assertRegex(err, "another command works on .* so nothing was written")
                    self.assertEqual(meta.recovery.read_bytes(), raw)
            self.assertEqual(meta.run("status")[0], 1)  # it reads only, so it waits for nobody
        child.kill()
        child.wait()
        self.assertIn(lock, self.names(meta))
        self.assertEqual(meta.add(DESIGN, "after the crash"), 3)
        self.assertEqual(self.names(meta), names)

    def test_a_slow_text_on_stdin_holds_no_other_command_back(self):
        meta, other = self.meta(), []

        class SlowPipe(io.BytesIO):
            def read(self, *size):
                other.append(meta.run("add", "--task", DESIGN, "--text-file", "-", stdin=b"quick"))
                return super().read(*size)

        code, out, err = meta.run("add", "--task", DESIGN, "--text-file", "-", stdin=SlowPipe(b"slow"))
        self.assertEqual((code, out, other), (0, "2\n", [(0, "1\n", "")]), err)
        self.assertEqual([row.text for row in meta.rows()], ["quick", "slow"])

    def test_a_refusal_of_the_system_that_passes_is_tried_again(self):
        meta, real = self.meta(), release_review._try_lock
        with simulated_errors(expect=1) as sim:
            def refuse_once(handle):
                if not sim.raised:
                    raise sim.error(PermissionError("in use"))
                return real(handle)

            with mock.patch.object(release_review, "_try_lock", refuse_once):
                self.assertEqual(meta.add(DESIGN, "one"), 1)
        with simulated_errors() as sim, mock.patch.object(repairs, "LOCK_WAIT", 0), \
                mock.patch.object(release_review, "_try_lock", side_effect=sim.side_effect(PermissionError("in use"))):
            self.assert_refused(meta, "could not lock", "start", "--task", DESIGN)

    def test_a_system_without_locks_still_writes_and_says_so(self):
        meta = self.meta()
        names = self.names(meta)
        with simulated_errors() as sim, mock.patch.object(
                release_review, "_try_lock", side_effect=sim.side_effect(OSError(errno.ENOLCK, "no locks"))):
            code, out, err = meta.run("add", "--task", DESIGN, "--text-file", "-", stdin=b"one")
        self.assertEqual((code, out), (0, "1\n"), err)
        self.assertIn("this system offers no lock", err)
        self.assertEqual(self.names(meta), names)


class TestBytes(RepairCase):
    def test_the_line_ending_and_every_line_outside_the_table_stay(self):
        for name, newline in (("LF", "\n"), ("CRLF", "\r\n")):
            for place, below in (("text below", BELOW), ("the table ends the file", ""), ("no last line break", None)):
                with self.subTest(newline=name, below=place):
                    meta = self.meta(newline=newline, below=below or "")
                    if below is None:
                        meta.recovery.write_bytes(meta.recovery.read_bytes().removesuffix(newline.encode()))
                    before = meta.recovery.read_bytes()
                    header = HEADER.splitlines()[1].encode()
                    at = before.rindex(header) + len(header)
                    meta.add(DESIGN, "one\r\ntwo")
                    meta.add(READ_A, "three")
                    meta.ok("start", "--task", DESIGN)
                    self.assertEqual(meta.finish(DESIGN, "PARTIAL", left="four", changed="five")[0], 0)
                    after = meta.recovery.read_bytes()
                    self.assertEqual(len(meta.rows()), 4)
                    self.assertTrue(after.startswith(before[:at]))
                    self.assertTrue(after.endswith(before[at:]))
                    self.assertEqual(after.count(b"\n"), before.count(b"\n") + 4)
                    self.assertEqual(after.count(b"\r"), after.count(b"\n") if newline == "\r\n" else 0)

    def test_a_state_change_keeps_every_other_byte_of_a_row_that_a_person_typed(self):
        meta = self.meta((DESIGN, "repair", "OPEN"))
        meta.swap(f"| 1 | {DESIGN} | repair | text 1 | OPEN |", f"|1|{DESIGN}  | repair|  a \\| b &#8212; `c`|OPEN")
        meta.ok("start", "--task", DESIGN)
        self.assertIn(f"|1|{DESIGN}  | repair|  a \\| b &#8212; `c`| RUNNING \n", meta.recovery.read_text(encoding="utf-8"))


class TestRandomSequences(RepairCase):
    """No text of a row disappears, no number returns, only `finish` closes a row, and `status` offers no early one."""

    TEXTS = ("a | b", "caf\u00e9 \\| `x`", "one\r\ntwo\n", "```\nfence\n```", "&#10; \\", "plain")

    def command(self, source, meta):
        """One random command. It may be one that the script refuses."""
        task = source.choice(list(DEPENDS))
        name = source.choice(["add", "start", "start", "finish", "finish", "status"])
        running = [row.task for row in meta.rows() if row.state.startswith("RUNNING")]
        if name == "finish" and running and source.random() < 0.7:
            task = source.choice(running)
        texts = [f"{source.choice(self.TEXTS)} {source.random()}" for _ in range(2)]
        if name == "add":
            flags = source.choice([[], ["--place"]])
            return name, task, texts[:1], meta.run("add", "--task", task, *flags, "--text-file", "-", stdin=texts[0].encode())
        if name == "finish":
            in_flight = [row.number for row in meta.rows() if row.task == task and row.state.startswith("RUNNING")]
            places = {row.kind for row in meta.rows() if row.number in in_flight} == {"place"}
            # A run over places alone is rare, and its PARTIAL return has a rule of its own.
            status = "PARTIAL" if places and source.random() < 0.6 else source.choice(["COMPLETE", "PARTIAL", "BLOCKED"])
            done = source.sample(in_flight, source.randint(0, len(in_flight)))
            flags = ["--done", ",".join(map(str, done))] if status != "BLOCKED" and source.random() < 0.6 else []
            left = texts[0] if status == "PARTIAL" and not (places and source.random() < 0.8) else None
            changed = texts[1] if in_flight and source.random() < 0.6 else None
            if changed is None and source.random() < 0.6:
                flags = [*flags, "--unchanged"]
            self.unchanged += "--unchanged" in flags
            return name, task, [left, changed], meta.finish(task, status, *flags, left=left, changed=changed)
        return name, task, [], meta.run(name, *(["--task", task] if name == "start" else []))

    @staticmethod
    def everything_before(task, producers):
        """The tasks that a walk back from `task` meets."""
        found, left = set(), [task]
        while left:
            left += (new := producers[left.pop()] - found)
            found |= new
        return found

    def check_status(self, meta, statuses, ratified, producers, where):
        """Each open row stands once in the output, and nothing earlier can change one that can run."""
        code, out, err = meta.run("status")
        ready = re.split(r"^rows that wait ", out, maxsplit=1, flags=re.MULTILINE)[0]
        offered, shown = (sorted(TestStatus.numbers(text)) for text in (ready, out))
        rows = [row for row in meta.rows() if row.state != "DONE"]
        self.assertEqual(shown, sorted(row.number for row in rows), where + err)
        owing = {row.task for row in rows}
        by_status = [row for row in rows if all(statuses[producer] == "COMPLETE" for producer in producers[row.task])
                     and (ratified or row.task != CLOSING)]
        wanted = [row.number for row in by_status if not self.everything_before(row.task, producers) & owing]
        # Only an answer at the gate is left when the closing task alone has rows and all its producers are done.
        gate_alone = not ratified and owing == {CLOSING} and all(
            statuses[producer] == "COMPLETE" for producer in producers[CLOSING])
        self.assertEqual((offered, code), (sorted(wanted), 1 if rows and not gate_alone else 0), where)
        self.gated += gate_alone
        self.stuck += code == 1 and not offered
        # The open rows of earlier tasks never hold back every row by themselves.
        if len(by_status) == len(rows) > 0:
            self.assertNotEqual(offered, [], where)
            self.free += 1
        self.waiting += len(offered) < len(shown)
        self.owed += len(wanted) < len(by_status)
        self.beside += len({row.task for row in rows if row.number in offered}) > 1
        # `start` of the closing task follows the same rule, and the statuses play no part in it.
        if ratified:
            raw = meta.recovery.read_bytes()
            code, out, err = meta.run("start", "--task", CLOSING)
            self.assertEqual(code, 2 if owing - {CLOSING} else 0, where + err)
            self.assertEqual("## Repairs" in out, owing == {CLOSING}, where)
            meta.recovery.write_bytes(raw)

    def test_random_command_sequences(self):
        source, self.unchanged, self.waiting, place_partials = random.Random(20), 0, 0, 0
        self.free = self.owed = self.beside = self.gated = self.stuck = 0
        seen, refused = {"add": 0, "start": 0, "finish": 0, "status": 0}, 0
        for sequence in range(24):
            meta = self.meta()
            if sequence % 2:
                meta.ratify()
            producers = BESIDE if sequence % 3 else PRODUCERS
            if sequence % 3:
                meta.write_task(SECOND, f"cross-sprint: {READ_B}")
            statuses = dict.fromkeys(DEPENDS, "COMPLETE")
            for step in range(30):
                # In half of the sequences every task keeps COMPLETE, so only the open rows can hold a row back.
                if sequence % 4 > 1 and source.random() < 0.4:
                    changed = source.choice(list(DEPENDS))
                    statuses[changed] = source.choice(["PENDING", "COMPLETE", "COMPLETE"])
                    meta.set_status(changed, statuses[changed])
                before, raw = {row.number: row for row in meta.rows()}, meta.recovery.read_bytes()
                name, task, texts, (code, out, err) = self.command(source, meta)
                rows = meta.rows()
                after, where = {row.number: row for row in rows}, f"sequence {sequence}, step {step}, {name} {task}: {out}{err}"
                self.assertEqual(len(after), len(rows), where)
                self.check_status(meta, statuses, sequence % 2, producers, where)
                if code == 2 or name == "status":
                    refused += code == 2
                    self.assertEqual(meta.recovery.read_bytes(), raw, where)
                    continue
                self.assertEqual(code, 0, where)
                seen[name] += 1
                for number, row in before.items():
                    self.assertEqual(after[number][:4], row[:4], where)
                    if after[number].state != row.state:
                        self.assertEqual(row.task, task, where)
                        self.assertNotEqual(row.state, "DONE", where)
                        if after[number].state == "DONE":
                            self.assertEqual((name, row.state.startswith("RUNNING")), ("finish", True), where)
                new = [row for number, row in after.items() if number not in before]
                self.assertEqual([row.number for row in new],
                                 list(range(max(before, default=0) + 1, max(before, default=0) + 1 + len(new))), where)
                self.assertNotIn("DONE", [row.state for row in new], where)
                left = [row.kind for number, row in before.items() if after[number].state == "LEFT" != row.state]
                if name == "finish" and left and texts[0] is None:
                    # A PARTIAL return with no left file: only places, and no new row holds their work.
                    self.assertEqual((set(left), new), ({"place"}, []), where)
                    place_partials += 1
                if name == "add" or texts[:1] != [None] and name == "finish":
                    self.assertIn(texts[0], [row.text for row in new], where)
                for row in new:
                    self.assertTrue(any(text and row.text.endswith(text) for text in texts), where)
        # The sequences reached every command, and refusals too.
        self.assertGreater(min(seen["add"], seen["start"], seen["finish"]), 40, seen)
        self.assertGreater(min(refused, self.unchanged, self.waiting, self.free, self.owed, self.beside), 20,
                           (refused, self.unchanged, self.waiting, self.free, self.owed, self.beside))
        self.assertGreater(place_partials, 3)
        self.assertGreater(min(self.gated, self.stuck), 3, (self.gated, self.stuck))


class TestCommandLine(RepairCase):
    """A real process, so the bytes of the pipes count."""

    def call(self, meta, *argv, stdin=b""):
        env = {**os.environ, "PYTHONIOENCODING": "cp1252", "PYTHONUTF8": "0"}
        return subprocess.run(
            [sys.executable, "-B", str(SCRIPTS / "discovery_repairs.py"), "--meta-dir", str(meta.root), "--closing", CLOSING, *argv],
            input=stdin, capture_output=True, env=env, timeout=60, check=False)

    def test_the_text_passes_the_pipes_unchanged(self):
        meta = self.meta()
        added = self.call(meta, "add", "--task", DESIGN, "--text-file", "-", stdin=HARD_TEXT.encode())
        self.assertEqual((added.returncode, added.stdout), (0, b"1\n"), added.stderr)
        started = self.call(meta, "start", "--task", DESIGN)
        self.assertEqual(started.returncode, 0, started.stderr)
        self.assertEqual(fenced_texts(started.stdout.decode("utf-8")), [HARD_TEXT])

    def test_a_refusal_goes_to_stderr_with_exit_2(self):
        result = self.call(self.meta(), "start", "--task", CLOSING)
        self.assertEqual((result.returncode, result.stdout), (2, b""))
        self.assertTrue(result.stderr.startswith(b"error: "), result.stderr)


def test_the_script_reads_a_plan_that_the_real_build_wrote(tmp_path, capsys):
    """The task files, their Depends On lines and the Recovery file come from plan_build.py."""
    tasks = handler_tests.planned_tasks()
    depends = {kind: row["Depends on"] for kind, row in handler_tests.task_rows().items()}
    build, code, out = handler_tests.planned_build(tmp_path, capsys, tasks, depends)
    assert code == 0, out
    (closing,) = (task.id for task in tasks if task.kind == "closing")
    (recovery,) = build.root.rglob("*-S02-01-Recovery.md")
    source = tmp_path / "report.md"
    source.write_text("the jars moved\n", encoding="utf-8")
    base = ["--meta-dir", str(build.root), "--closing", closing]
    reading = tasks[0]
    assert repairs.main([*base, "add", "--task", reading.id, "--text-file", str(source)]) == 0
    assert repairs.main([*base, "start", "--task", reading.id]) == 0
    assert repairs.main([*base, "finish", "--task", reading.id, "--status", "COMPLETE", "--changed-file", str(source)]) == 0
    wanted = [task.id for task in tasks
              if task.kind != "closing" and reading in handler_tests.planned_dependencies(task, tasks, depends.get(task.kind, ""))]
    rows = repairs.parse_table(recovery, recovery.read_bytes()).rows
    assert wanted and [row.task for row in rows if row.kind == "report"] == wanted
    # The build writes PENDING for each task, so each dependent waits until its producers read COMPLETE.
    capsys.readouterr()
    assert repairs.main([*base, "status"]) == 1
    assert f"waits for {reading.id} (PENDING)" in capsys.readouterr().out
    handler_tests.complete_every_task(build.root)
    assert repairs.main([*base, "status"]) == 1
    assert repairs.main([*base, "start", "--task", closing]) == 2


if __name__ == "__main__":
    unittest.main()
