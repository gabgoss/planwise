#!/usr/bin/env python3
"""Cases for `lint_report.py`: the coverage line of a plan with no gate, and the report that `--out` writes in parts.

Most cases run `lint_verification_gates.py` in a child process, so they read what a caller reads. The others hand
made findings to the functions, for a message or a size that no small plan produces.
"""

import os
import re
import subprocess
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import unquote

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import lint_report
import lint_verification_gates as linter
from read_limits import (
    READ_LINE_CAP,
    READ_TOKEN_WARN,
    estimate_file_tokens,
    estimate_tokens,
)
from simulated_error import simulated_errors

GATE = "grep -c 'X' target.md   # expect 2"
REFUSED = "curl -s x   # expect: 1"
SLOT = "grep -c x <scratchpad>/notes.md   # expect 1"
NO_GATE = "Coverage: NOT CHECKED -- the plan holds no gate"
LINK = re.compile(r"\]\(([^)\s]+)\)")


def make_plan(root, fence_lines, name="TASK-01-Fixture.md"):
    root.mkdir(parents=True, exist_ok=True)
    (root / "target.md").write_bytes(b"X\n")
    body = "".join(f"> {line}\n" for line in fence_lines)
    text = (
        "# Task: Fixture\n\n## Verification Commands\n\n> [!verify] Before / After Commands\n"
        f"> **After:** *(runner)*\n> ```bash\n{body}> ```\n"
    )
    (root / name).write_bytes(text.encode("utf-8"))
    return root


def run(root, *extra):
    """Return the exit code, the lines of stdout and the text of stderr of one run of the linter."""
    done = subprocess.run(
        [sys.executable, "-B", linter.__file__, str(root), *map(str, extra)],
        capture_output=True, check=False, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
    )
    return done.returncode, done.stdout.decode("utf-8").splitlines(), done.stderr.decode("utf-8", "replace")


def linked(index):
    """The files that the index links, in its order."""
    return [index.parent / unquote(url) for url in LINK.findall(index.read_text(encoding="utf-8"))]


def body_of(part):
    """The text inside the one fence of a part."""
    lines = part.read_bytes().decode("utf-8").split("\n")
    opens = next(n for n, line in enumerate(lines) if line.startswith("```"))
    mark = re.match("`+", lines[opens])[0]
    closes = lines.index(mark, opens + 1)
    assert not any(lines[closes + 1:]), lines[closes + 1:]
    return "\n".join(lines[opens + 1:closes])


def finding(check=9, severity="WARNING", message="m", command="c", line=1):
    return {"check": check, "severity": severity, "file": "f.md", "line": line, "command": command, "message": message}


def context_of(*commands, execute=True):
    return SimpleNamespace(execute=execute, commands=list(commands), plan_root=Path("."), markdown_files=list)


class Folder(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.tmp = Path(scratch.name)
        self.plan = self.tmp / "plan"
        self.out = self.tmp / "Lint.md"

    def names(self, folder=None):
        return sorted(path.name for path in (folder or self.tmp).iterdir() if path.is_file())

    def write(self, findings, context=None, out=None):
        """Write a report of made findings, and return its index and its parts."""
        out = out or self.out
        self.assertEqual(lint_report.clear_report(out), "")
        lint_report.write_report(out, findings, context or context_of())
        return out, linked(out)


class TestNoGate(Folder):
    def test_a_plan_without_any_command_is_not_checked(self):
        self.plan.mkdir()
        for name in ("TASK-01-A.md", "TASK-02-B.md"):
            (self.plan / name).write_text("# Task: A\n\n## Objective\n\nRead it.\n", encoding="utf-8")
        code, lines, _ = run(self.plan)
        self.assertEqual((code, lines[0]), (4, NO_GATE))

    def test_an_empty_folder_is_not_checked(self):
        self.plan.mkdir()
        code, lines, _ = run(self.plan)
        self.assertEqual((code, lines[0], lines[2]), (4, NO_GATE, "No findings."))

    def test_placeholder_gates_only_reads_as_a_named_count(self):
        code, lines, _ = run(make_plan(self.plan, [SLOT]))
        self.assertEqual((code, lines[0]), (0, "Coverage: checked 0 of 0 gates; 0 refused; 1 placeholder gates not run."))

    def test_execution_off_keeps_its_line_and_its_code(self):
        self.plan.mkdir()
        code, lines, _ = run(self.plan, "--no-execute")
        self.assertEqual((code, lines[0]), (0, "Coverage: execution disabled; 0 gates not run."))

    def test_an_error_finding_in_a_plan_without_a_gate_exits_two(self):
        # Check 57 compares the dependencies of two files, so it needs no gate.
        self.plan.mkdir()
        (self.plan / "ABC-S01-01-02-Opus-Edit.md").write_text(
            "# Task: Edit\n\n**Task ID:** ABC-S01-01-02\n**Depends On:** 01\n", encoding="utf-8")
        (self.plan / "ABC-S01-01-Orchestration.md").write_text(
            "# Orchestration\n\n## Session Task List\n\n| # | Task | Est. Tokens | Depends On |\n"
            "|---|---|---|---|\n| 02 | Edit | ~5K | - |\n",
            encoding="utf-8")
        code, lines, _ = run(self.plan)
        self.assertIn("[ERROR]", "\n".join(lines))
        self.assertEqual((code, lines[0]), (2, NO_GATE))

    def test_a_plan_with_a_gate_that_ran_exits_as_before(self):
        code, lines, _ = run(make_plan(self.plan, [GATE]))
        self.assertEqual(lines[0], "Coverage: checked 1 of 1 gates; 0 refused.")
        self.assertNotEqual(code, 4)


class TestOutOption(Folder):
    def test_400_findings_stand_in_files_below_the_read_limit(self):
        filler = "a fairly long pattern that makes each finding cost some room in the report " * 2
        make_plan(self.plan, [f"curl -s x{n} '{filler}'   # expect: 1" for n in range(200)])
        plain_code, plain, _ = run(self.plan)
        total = sum(line.startswith("[") for line in plain[3:])
        self.assertGreaterEqual(total, 400)
        self.assertGreater(estimate_tokens(len("\n".join(plain).encode("utf-8"))), READ_TOKEN_WARN)

        code, lines, errors = run(self.plan, "--out", self.out)
        self.assertEqual((code, errors), (plain_code, ""))
        self.assertEqual(lines, plain[:3])
        parts = linked(self.out)
        self.assertGreater(len(parts), 1)
        self.assertEqual(self.names(), sorted(["Lint.md", *(part.name for part in parts)]))
        self.assertEqual([part.name for part in parts], [f"Lint-Part-{n}.md" for n in range(1, len(parts) + 1)])
        for path in (self.out, *parts):
            self.assertLess(estimate_file_tokens(str(path))[0], READ_TOKEN_WARN, path.name)
            self.assertNotIn(b"\r", path.read_bytes())

        joined = "\n".join(body_of(part) for part in parts).split("\n")
        self.assertEqual(Counter(joined), Counter(plain[3:]))
        self.assertEqual(sorted(zip(joined[::2], joined[1::2])), sorted(zip(plain[3::2], plain[4::2])))

    def test_the_index_holds_the_head_lines_the_counts_and_the_checks_of_each_part(self):
        make_plan(self.plan, [GATE, REFUSED])
        _, plain, _ = run(self.plan, "--no-execute")
        run(self.plan, "--no-execute", "--out", self.out)
        text = self.out.read_text(encoding="utf-8")
        for line in plain[:3]:
            self.assertEqual(text.split("\n").count(line), 1, line)
        self.assertIn("| Check 2 | 2 | WARNING 2 |", text)
        self.assertRegex(text, r"(?m)^\| \[Part 1\]\(Lint-Part-1\.md\) \| .*Check 2.* \|$")

    def test_a_run_without_the_option_writes_no_file_and_prints_every_finding(self):
        make_plan(self.plan, [GATE])
        before = self.names(self.plan)
        _, lines, _ = run(self.plan)
        self.assertTrue(any(line.startswith("[WARNING] Check 2:") for line in lines))
        self.assertEqual((self.names(self.plan), self.names()), (before, []))

    def test_checks_filters_the_report_and_its_exit_code(self):
        make_plan(self.plan, [GATE, REFUSED])
        code, lines, _ = run(self.plan, "--checks", "2", "--out", self.out)
        self.assertEqual((code, lines[2]), (1, "Findings by check: Check 2 WARNING 2"))
        text = "\n".join(body_of(part) for part in linked(self.out))
        self.assertIn("Check 2:", text)
        self.assertNotIn("Refusal", text)

    def test_a_folder_that_does_not_exist_is_made(self):
        out = self.tmp / "new" / "deep er" / "Lint é.md"
        code, _, errors = run(make_plan(self.plan, [GATE]), "--out", out)
        self.assertEqual((code, errors), (1, ""))
        self.assertEqual([part.name for part in linked(out)], ["Lint é-Part-1.md"])
        self.assertTrue(all(part.is_file() for part in linked(out)))

    def test_a_report_in_the_plan_folder_is_not_linted(self):
        # The gate line comes back in the report, and Check 8 reads a tool call on any line of a markdown file.
        make_plan(self.plan, [GATE])
        (self.plan / "notes.md").write_bytes(b"| a | `Grep pattern='x\\|y' path='notes.md'` |\n")
        first = run(self.plan)
        out = self.plan / "Lint.md"
        for extra in (("--out", str(out)), ("--out", str(out)), (), ("--out", str(self.plan / "Other.md")), ()):
            with self.subTest(extra=extra):
                code, lines, _ = run(self.plan, *extra)
                self.assertEqual((code, lines[:3]), (first[0], first[1][:3]))
        self.assertEqual(run(self.plan), first)

    def test_a_gate_over_the_plan_folder_does_not_read_the_older_report(self):
        make_plan(self.plan, ["grep -rn 'zzz' .   # pre-edit: 0 → expect empty"])
        (self.plan / "target.md").write_bytes(b"none\n")
        out = self.plan / "Lint.md"
        first = run(self.plan, "--out", out)
        self.assertEqual(run(self.plan, "--out", out), first)

    def test_a_refused_target_leaves_every_file_and_runs_no_lint(self):
        make_plan(self.plan, [GATE])
        person = self.tmp / "Notes.md"
        person.write_bytes(b"# Mine\n")
        numbered = self.tmp / "Lint-Part-3.md"
        numbered.write_bytes(b"# Mine too\n")
        for out in (person, self.tmp, f"{self.tmp / 'gone'}/", person / "Lint.md", self.out, ""):
            with self.subTest(out=str(out)):
                code, lines, errors = run(self.plan, "--out", out)
                self.assertEqual((code, lines), (2, []), errors)
                self.assertRegex(errors, r"^Error: ")
                self.assertNotIn("Traceback", errors)
        self.assertEqual(self.names(), ["Lint-Part-3.md", "Notes.md"])
        self.assertEqual((person.read_bytes(), numbered.read_bytes()), (b"# Mine\n", b"# Mine too\n"))

    def test_an_empty_file_is_a_free_target(self):
        self.out.write_bytes(b"")
        self.assertEqual(run(make_plan(self.plan, [GATE]), "--out", self.out)[0], 1)
        self.assertEqual(len(linked(self.out)), 1)

    def test_a_write_that_fails_exits_three(self):
        make_plan(self.plan, [GATE])
        argv = [linter.__file__, str(self.plan), "--out", str(self.out)]
        with simulated_errors() as sim, patch.object(lint_report, "write_report", side_effect=sim.side_effect(PermissionError("no"))), \
                patch.object(sys, "argv", argv), patch("sys.stdout"), patch("sys.stderr") as errors, \
                self.assertRaises(SystemExit) as raised:
            linter.main()
        self.assertEqual(raised.exception.code, 3)
        self.assertIn("cannot write the report", "".join(call.args[0] for call in errors.write.call_args_list))


class TestParts(Folder):
    def many(self, count):
        return [finding(line=n, message=f"finding {n} " + "words " * 100) for n in range(count)]

    def test_a_shorter_second_report_leaves_no_old_part_and_every_neighbour(self):
        _, parts = self.write(self.many(600))
        self.assertGreater(len(parts), 2)
        neighbours = {
            "Lint-Part-notes.md": b"mine", "Lint-Part-2-Notes.md": b"mine", "Lint-Part-2.txt": b"mine",
            "Lint2-Part-1.md": b"mine", "My-Lint-Part-1.md": b"mine",
        }
        for name, data in neighbours.items():
            (self.tmp / name).write_bytes(data)
        self.write(self.many(3))
        self.assertEqual(self.names(), sorted(["Lint.md", "Lint-Part-1.md", *neighbours]))
        self.assertEqual({name: (self.tmp / name).read_bytes() for name in neighbours}, neighbours)

    def test_two_indexes_whose_names_start_alike_keep_their_own_parts(self):
        other = self.tmp / "Lint-Part-1-Old.md"
        self.write(self.many(3), out=other)
        self.write(self.many(3))
        self.write([])
        self.assertEqual(self.names(), ["Lint-Part-1-Old-Part-1.md", "Lint-Part-1-Old.md", "Lint.md"])

    def test_a_part_of_another_index_is_no_free_target(self):
        self.write(self.many(3))
        self.assertIn("Lint-Part-1.md", lint_report.clear_report(self.tmp / "Lint-Part-1.md"))
        self.assertIn("Lint-Part-1.md", lint_report.clear_report(self.tmp / "Lint"))
        self.assertEqual(self.names(), ["Lint-Part-1.md", "Lint.md"])

    def test_a_name_without_the_md_ending(self):
        for name, part in (("report", "report-Part-1.md"), ("a.b.txt", "a.b.txt-Part-1.md"), ("R.MD", "R-Part-1.md")):
            with self.subTest(name=name):
                for _ in range(2):
                    _, parts = self.write(self.many(1), out=self.tmp / name)
                    self.assertEqual([path.name for path in parts], [part])
                    self.assertTrue(parts[0].is_file())

    def test_a_name_with_signs_of_a_pattern_or_a_link(self):
        out = self.tmp / "a [b] (c) #1+.md"
        for count in (300, 1):
            _, parts = self.write(self.many(count), out=out)
            self.assertTrue(all(path.is_file() for path in parts))
        self.assertEqual(self.names(), ["a [b] (c) #1+-Part-1.md", "a [b] (c) #1+.md"])

    def test_one_finding_above_the_limit_stands_alone_and_whole(self):
        big = finding(line=2, message="huge " * 20000)
        out, parts = self.write([finding(line=1), big, finding(line=3)])
        self.assertEqual(len(parts), 3)
        self.assertEqual(body_of(parts[1]), lint_report.finding_text(big))
        self.assertGreater(estimate_file_tokens(str(parts[1]))[0], READ_TOKEN_WARN)
        rows = [line for line in out.read_text(encoding="utf-8").split("\n") if line.startswith("| [Part")]
        self.assertEqual([("above the read limit" in row) for row in rows], [False, True, False])

    def test_a_message_with_any_sign_comes_back_whole(self):
        texts = ["a | b", "one\ntwo", "`x` and ```` four", "```\n## Check 1", "é ≥ 中 \U0001f600", "<!-- a -->", "a\r\nb"]
        made = [finding(message=text, command=text, line=n) for n, text in enumerate(texts)]
        _, parts = self.write(made)
        self.assertEqual(body_of(parts[0]), "\n".join(lint_report.finding_text(entry) for entry in made))

    def test_a_lone_surrogate_does_not_stop_the_report(self):
        _, parts = self.write([finding(message="bad \udce9 name")])
        self.assertIn(r"bad \udce9 name", body_of(parts[0]))

    def test_errors_come_first_then_the_check_then_the_order_of_the_run(self):
        made = [
            finding(None, "UNCERTAIN", line=1), finding(34, "WARNING", line=2), finding(9, "WARNING", line=9),
            finding(34, "ERROR", line=4), finding(9, "WARNING", line=5), finding(12, "ERROR", line=6),
        ]
        slot = SimpleNamespace(is_gate=True, is_placeholder=True, file="t.md", line=7, command="grep <x> y", result=None)
        _, parts = self.write(made, context_of(slot))
        lines = re.findall(r"(?m)^\[.*?md:(\d+)", body_of(parts[0]))
        self.assertEqual(lines, ["6", "4", "9", "5", "2", "1", "7"])
        self.assertTrue(body_of(parts[0]).endswith("[NOT RUN] Placeholder gate: t.md:7\n    grep <x> y"))

    def test_a_report_without_a_finding_is_the_index_alone(self):
        out, parts = self.write([])
        self.assertEqual((parts, self.names()), ([], ["Lint.md"]))
        self.assertIn("No findings.", out.read_text(encoding="utf-8").split("\n"))

    def test_a_report_with_placeholder_gates_alone_has_a_part(self):
        slot = SimpleNamespace(is_gate=True, is_placeholder=True, file="t.md", line=7, command="grep <x> y", result=None)
        out, parts = self.write([], context_of(slot))
        self.assertEqual([path.name for path in parts], ["Lint-Part-1.md"])
        self.assertIn("placeholder gates", out.read_text(encoding="utf-8"))

    def test_short_entries_stay_below_the_line_limit(self):
        _, parts = self.write([finding(line=n) for n in range(1500)])
        self.assertGreater(len(parts), 1)
        for part in parts:
            self.assertLess(part.read_bytes().count(b"\n"), READ_LINE_CAP)

    def test_rows_of_digits_cost_what_the_read_tool_counts(self):
        row = "| 1 | 22 | 333 | 4444 | 55555 | 666666 |"
        _, parts = self.write([finding(line=n, message="\n".join([row] * 40)) for n in range(120)])
        for part in parts:
            self.assertLess(estimate_file_tokens(str(part))[0], READ_TOKEN_WARN)


if __name__ == "__main__":
    unittest.main()
