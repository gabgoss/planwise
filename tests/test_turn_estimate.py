"""Tests for scripts/turn_estimate.py.

Every estimate line here is built from the real line of templates/task-file.md, with its
comment cut and numbers put in its markers. The task bodies use invented sample vocabulary.
"""

import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
PLUGIN = Path(__file__).resolve().parent.parent / "plugins" / "planwise"
SCRIPTS = PLUGIN / "scripts"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import scaffold_plan as sp
import turn_estimate as te
from test_plan_build import make_spec

_TEMPLATE = (PLUGIN / "templates" / "task-file.md").read_text(encoding="utf-8")
_TEMPLATE_LINE = re.search(r"^\*\*Turn estimate:\*\*[^\r\n]*", _TEMPLATE, re.MULTILINE).group(0)
_BARE_LINE = _TEMPLATE_LINE.split("<!--")[0].rstrip()


def new_line(extra, dispatches: object = 1):
    """The template's own estimate line with its two markers filled."""
    return _BARE_LINE.replace("{turn extra calls}", str(extra)).replace("{turn dispatches}", str(dispatches))


def legacy_line(total, tail=""):
    """The older free form: the template line with 'about' in place of 'derived count + about'."""
    line = _BARE_LINE.replace("derived count + about {turn extra calls}", f"about {total}")
    return line.split(" tool calls")[0] + " tool calls" + tail


def task(estimate=None, outputs=("src/orchard/parse.py",), rows=1, commands=("python -B check.py",)):
    lines = ["# Task: Sonnet-ParseRows", "", "**Agent:** Sonnet", "**Estimated Tokens:** ~20K"]
    if estimate is not None:
        lines.append(estimate)
    lines.append("**Output:** " + ", ".join(f"`{p}`" for p in outputs))
    lines += ["", "## Required Context", "", "| Priority | File | Purpose |", "|---|---|---|"]
    lines += [f"| {n} | `src/orchard/ledger{n}.py` | the module |" for n in range(1, rows + 1)]
    lines += ["", "## Verification Commands", "", "> [!verify] After", "> ```"]
    lines += [f"> {command}" for command in commands]
    lines += ["> ```", "", "## Success Criteria", "", "- [ ] done"]
    return lines


class DerivedTermsTest(unittest.TestCase):
    def test_a_title_that_names_a_section_is_not_that_section(self):
        for title in ("Verification Commands", "Required Context"):
            with self.subTest(title=title):
                lines = task()
                lines[0] = f"# Task: Lint the {title} section"
                self.assertEqual(te.derived_terms(lines), (1, 1, 1))

    def test_each_term_and_its_skip_rules(self):
        cases = {
            "output spans": (task(outputs=("a.py", "b.md")), (2, 1, 1)),
            "a flag span is skipped": (task(outputs=("a.py", "--check")), (1, 1, 1)),
            "three context rows": (task(rows=3), (1, 3, 1)),
            "no context rows": (task(rows=0), (1, 0, 1)),
            "comment and blank lines": (
                task(commands=("# owner: runner", "", "<!-- NEEDS-COMMAND -->", "python -B check.py")),
                (1, 1, 1),
            ),
            "a quote held open counts once": (
                task(commands=('python -c "', "import sys", "print(sys.argv)", '"', "ruff check x.py")),
                (1, 1, 2),
            ),
            "a backslash continues": (
                task(commands=("python -m pytest -q \\", "  tests/test_parse.py \\", "  -rf", "ruff check x.py")),
                (1, 1, 2),
            ),
            "an apostrophe in a trailing comment opens no quote": (
                task(commands=("python -B a.py   # the file's size", "python -B b.py")),
                (1, 1, 2),
            ),
            "a hash inside quotes is not a comment": (
                task(commands=("grep -c '# x' a.md", "python -B b.py")),
                (1, 1, 2),
            ),
            "a heredoc is one command": (
                task(commands=("python - <<'PY'", "print('the file\'s name')", "ruff check inside", "PY",
                               "ruff check x.py")),
                (1, 1, 2),
            ),
            "a here-string and a shift open no heredoc": (
                task(commands=('grep -c x <<<"abc"', "echo $((1<<2))", "ruff check x.py")),
                (1, 1, 3),
            ),
            "a pipe or an && at the end continues": (
                task(commands=("git log --oneline |", "  grep fix &&", "  wc -l", "ruff check x.py")),
                (1, 1, 2),
            ),
            "an unfilled placeholder is no command": (
                task(commands=("{cmd_after_1}   # e.g., a lint command", "ruff check x.py")),
                (1, 1, 1),
            ),
            "a symbol and a flag in code spans are no path": (
                task(outputs=("src/orchard/parse.py", "parse_rows", "--check", "src/orchard/parse.py")),
                (1, 1, 1),
            ),
        }
        for name, (lines, expected) in cases.items():
            with self.subTest(name=name):
                self.assertEqual(te.derived_terms(lines), expected)

    def test_an_example_callout_and_a_paste_ready_block_hold_no_command(self):
        extra = ["", "> [!constraint] Every command names its owner", "> ```", "> ruff check src/app.py", "> ```",
                 "", "> [!verify] After", "> <!-- paste-ready: src/orchard/parse.py -->", "> ```",
                 "> def parse():", "> ```"]
        lines = task()
        at = lines.index("## Success Criteria")
        self.assertEqual(te.derived_terms(lines[:at] + extra + [""] + lines[at:]), (1, 1, 1))

    def test_a_rendered_task_counts_only_its_own_commands(self):
        files = sp.render_all(make_spec(), sp.DEFAULT_TEMPLATES)[0]
        text = next(body for rel, body in files.items() if Path(rel).name.startswith("QZX-S01-01-01-"))
        # the template's own WRONG/CORRECT and practice examples stand under Verification Commands
        self.assertEqual(te.derived_terms(text.splitlines()), (2, 2, 0))  # the second row is the self row
        filled = re.sub(r"^(> )\{cmd_(before|after)_[0-9]\}[^\r\n]*", r"\1ruff check src/orchard/parse.py",
                        text, flags=re.MULTILINE)
        self.assertEqual(te.derived_terms(filled.splitlines()), (2, 2, 5))

    def test_a_fenced_output_line_and_a_second_table_are_not_counted(self):
        lines = ["```", "**Output:** `x.py`, `y.py`", "```"] + task()
        lines += ["## Notes", "", "| a | b |", "|---|---|", "| 1 | 2 |"]
        self.assertEqual(te.derived_terms(lines), (1, 1, 1))


class EstimateLineTest(unittest.TestCase):
    def test_the_template_line_carries_both_markers(self):
        self.assertIn("derived count + about {turn extra calls} tool calls", _BARE_LINE)
        self.assertIn("in {turn dispatches} dispatch(es)", _BARE_LINE)

    def test_totals_by_source(self):
        derived = 1 * 2 + 1 + 1
        cases = {
            "new form": (new_line(12), derived + 12, "extra calls line"),
            "legacy above the derived count": (legacy_line(30), 30, "legacy total line"),
            "legacy below the derived count": (legacy_line(2), derived, "legacy total line"),
            "no line": (None, derived, "no estimate line"),
        }
        for name, (line, total, source) in cases.items():
            with self.subTest(name=name):
                result = te.estimate(task(estimate=line))
                self.assertEqual((result.total, result.source, result.derived), (total, source, derived))

    def test_dispatch_counts(self):
        for count, word in enumerate(("one", "two", "three", "four"), start=1):
            for form in (str(count), word):
                with self.subTest(form=form):
                    result = te.estimate(task(estimate=new_line(40, form)))
                    self.assertEqual(result.dispatches, count)
                    self.assertEqual(result.per_dispatch, -(-result.total // count))

    def test_a_legacy_line_with_no_dispatch_phrase_is_one_dispatch(self):
        result = te.estimate(task(estimate=legacy_line(60, ", past the turn limit")))
        self.assertEqual(result.dispatches, 1)

    def test_a_fenced_estimate_line_is_not_read(self):
        lines = task() + ["", "```", new_line(500), "```"]
        self.assertIsNone(te.read_line(lines))

    def test_a_header_line_that_reads_as_neither_form_is_unreadable(self):
        for body in ("~8", "about 8", "8-10", "<!-- FILL: {turn extra calls} -->"):
            with self.subTest(body=body):
                line = _BARE_LINE.replace("{turn extra calls}", body)
                result = te.estimate(task(estimate=line))
                self.assertEqual((result.source, result.total), ("unreadable estimate line", 4))

    def test_read_line_names_its_line_number(self):
        lines = task(estimate=new_line(7, 2))
        found = te.read_line(lines)
        self.assertEqual(found, te.EstimateLine(lines.index(new_line(7, 2)) + 1, "new", 7, 2))


class LimitTest(unittest.TestCase):
    def test_turn_limit_equals_the_agent_frontmatter(self):
        agent = (PLUGIN / "agents" / "task-runner.md").read_text(encoding="utf-8")
        declared = int(re.search(r"^maxTurns:\s*([0-9]+)", agent, re.MULTILINE).group(1))
        self.assertEqual(te.turn_limit(PLUGIN), declared)

    def test_turn_limit_is_none_without_the_agent_file(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertIsNone(te.turn_limit(Path(folder)))

    def test_the_run_handler_dispatches_the_measured_agent(self):
        handler = (PLUGIN / "handlers" / "run.md").read_text(encoding="utf-8")
        self.assertIn(f'subagent_type: "planwise:{te.DISPATCHED_AGENT}"', handler)

    def test_over_starts_above_eighty_percent(self):
        for total, dispatches, over in ((40, 1, False), (41, 1, True), (80, 2, False), (81, 2, True)):
            with self.subTest(total=total, dispatches=dispatches):
                result = te.Estimate(total, dispatches, -(-total // dispatches), 0, "no estimate line")
                self.assertEqual(te.over_limit(result, 50), over)


class CommandLineTest(unittest.TestCase):
    def _run(self, *paths):
        return subprocess.run(
            [sys.executable, "-B", str(SCRIPTS / "turn_estimate.py"), *map(str, paths)],
            capture_output=True, text=True, encoding="utf-8", check=False, timeout=60,
        )

    def test_exit_codes(self):
        with tempfile.TemporaryDirectory() as folder:
            small = Path(folder) / "small.md"
            small.write_text("\n".join(task(estimate=new_line(2))) + "\n", encoding="utf-8")
            bad = Path(folder) / "bad.md"
            bad.write_text("\n".join(task(estimate=new_line("about 2"))) + "\n", encoding="utf-8")
            big = Path(folder) / "big.md"
            big.write_text("\n".join(task(estimate=new_line(500))) + "\n", encoding="utf-8")
            for name, paths, code, ending in (
                ("every file OK", (small,), 0, ": OK"),
                ("any file over", (small, big), 1, ": OVER"),
                ("a file is unreadable", (Path(folder) / "absent.md", small), 2, ": OK"),
                ("an estimate line is unreadable", (bad, small), 2, ": OK"),
            ):
                with self.subTest(name=name):
                    result = self._run(*paths)
                    self.assertEqual(result.returncode, code, result.stdout + result.stderr)
                    self.assertTrue(result.stdout.rstrip().endswith(ending), result.stdout)

    def test_a_rejected_estimate_line_still_prints_the_limit_figure(self):
        """The run handler reads its write-by turn from the 80 percent figure."""
        limit = te.turn_limit(SCRIPTS.parent)
        with tempfile.TemporaryDirectory() as folder:
            bad = Path(folder) / "bad.md"
            bad.write_text("\n".join(task(estimate=new_line("about 2"))) + "\n", encoding="utf-8")
            result = self._run(bad)
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn(f"80 percent {4 * limit // 5}", result.stderr)


if __name__ == "__main__":
    unittest.main()
