"""Tests for scripts/turn_estimate.py.

Every estimate line here is built from the real line of templates/task-file.md, with its
comment cut and numbers put in its markers. The task bodies use invented sample vocabulary.
"""

import copy
import json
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
from render_checks import check_row
from render_landed import _item, _look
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


FIELDS = {
    "number": 1,
    "outputs": [{"path": "src/orchard/parse.py", "action": "edit"}, {"path": "docs/notes.md", "action": "create"}],
    "steps": [
        {"text": "Read both.", "reads": [{"path": "docs/guide.md", "part": "## Rows"}, {"path": "src/orchard/parse.py"}]},
        {"text": "Run the test.", "runs": [{"command": "pytest tests/test_parse.py", "expect": ["exit 0"]}]}],
    "changes": [{"kind": "repair", "home": ["src/orchard/parse.py"], "step": 1}],
    "criteria": [{"text": "The parser reads a row.", "checks": [{"command": "pytest tests/test_parse.py", "expect": ["exit 0"], "fails_on": "today"}]}],
}


def fields(change=None):
    found = copy.deepcopy(FIELDS)
    if change:
        change(found)
    return found


class FieldsCountTest(unittest.TestCase):
    """The count of a task whose session has a fields copy: reads, edits, runs and checks."""

    def test_a_run_that_repeats_counts_each_time(self):
        def often(found):
            found["steps"][1]["runs"][0]["times"] = 12
        self.assertEqual(te.derived_terms(task(), fields()), (2, 2, 1, 2))
        self.assertEqual(te.derived_terms(task(), fields(often)), (2, 2, 12, 2))
        self.assertEqual(te.estimate(task(), fields(often)).total, 18)

    def test_each_term_and_its_near_misses(self):
        def step(**more):
            return lambda f: f["steps"].append({"text": "Go on.", **more})

        def check(**more):
            return lambda f: f["criteria"][0]["checks"].append({"command": "wc -l docs/notes.md", "fails_on": "today", **more})

        cases = {
            "another part of one file is a read": (step(reads=[{"path": "docs/guide.md", "part": "## Keys"}]), (3, 2, 1, 2)),
            "the same part again is no new read": (step(reads=[{"path": "docs/guide.md", "part": "## Rows"}]), (2, 2, 1, 2)),
            "a change in two files is two edits": (lambda f: f["changes"][0]["home"].append("docs/notes.md"), (2, 2, 1, 2)),
            "a moved file is one edit under either name": (lambda f: (f["outputs"][0].update(action="move", moved_from="src/old.py"), f["changes"][0].update(
                home=["src/old.py"])), (2, 2, 1, 2)),
            "each part of a split file is an edit": (lambda f: (f["outputs"][0].update(split=["load.py", "rows.py"]), f["changes"][0].update(
                home=["src/orchard/load.py", "rows.py"])), (2, 3, 1, 2)),
            "a file named twice is one edit": (lambda f: f["changes"][0].update(home=["src/orchard/parse.py", "parse.py"]), (2, 2, 1, 2)),
            "two changes in one file are two edits": (lambda f: f["changes"].append(dict(f["changes"][0])), (2, 3, 1, 2)),
            "a change without a known file is one edit": (lambda f: f["changes"].append({"kind": "design"}), (2, 3, 1, 2)),
            "a file that a command makes is no edit": (lambda f: f["outputs"][1].update(made_by="python make.py"), (2, 1, 1, 2)),
            "two runs": (step(runs=[{"command": "ls"}, {"command": "ls", "times": 3}]), (2, 2, 5, 2)),
            "a wrong number of times counts once": (step(runs=[{"command": "ls", "times": "12"}]), (2, 2, 2, 2)),
            "a check with repeats runs so often in both blocks": (check(repeats=5), (2, 2, 1, 12)),
            "a check of the orchestrator is no call of the runner": (check(owner="orchestrator"), (2, 2, 1, 2)),
            "a method is a call too": (check(command=None, method="Read the notes"), (2, 2, 1, 4)),
            "no lists": (lambda f: [f.pop(key) for key in ("steps", "criteria", "changes")], (0, 2, 0, 0)),
        }
        for name, (change, expected) in cases.items():
            with self.subTest(name=name):
                self.assertEqual(te.derived_terms(task(), fields(change)), expected)

    def test_a_check_of_a_paid_step_runs_in_no_block_before_the_work(self):
        def paid(found):
            found["steps"].append({"text": "Grade.", "checks": ["C2.1"]})
            found["effects"] = [{"step": 3, "kind": "paid"}]
            found["criteria"].append({"text": "The grade holds.", "checks": [{"command": "python grade.py", "repeats": 5, "fails_on": "today"}]})
        self.assertEqual(te.derived_terms(task(), fields(paid)), (2, 2, 1, 7))

    def test_the_dispatches_come_from_the_stops_and_the_typed_numbers_go(self):
        lines = task(estimate=new_line(40, 4))
        for stops, dispatches in (([], 1), ([1], 2), ([1, 2], 3), ([1, 1], 2), ([1, 3], 2)):
            with self.subTest(stops=stops):
                def split(found, stops=stops):
                    found["steps"].append({"text": "Report."})
                    found["stops"] = [{"after_step": n, "leaves": "The parser"} for n in stops]
                result = te.estimate(lines, fields(split))
                self.assertEqual((result.total, result.dispatches, result.source), (7, dispatches, "fields copy"))
                self.assertEqual(result.per_dispatch, -(-7 // dispatches))

    def test_the_report_prints_each_term(self):
        text, over = te.report_line(Path("a.md"), task(), 50, fields())
        self.assertIn("about 7 tool calls (2 reads + 2 edits + 1 runs + 2 checks, fields copy), 1 dispatch(es)", text)
        self.assertFalse(over)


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


class GeneratedCommandsTest(unittest.TestCase):
    """The commands that the build adds to a task file count beside its fields. The producers of the lines print the samples."""

    def lines(self, *before, steps=()):
        def row(name, **more):
            return check_row(name, "python -B check.py", ["= 1"], fails="today", **more)

        def block(rows, at):
            return ["> ```", *(f"> {line}" for made in rows if made[at] is not None for line in (made.command, made[at])), "> ```"]
        rows = [row("C1.1", kind="work"), row("K9.9"), row("line ends 1"), row("size 1", before=False), row("size 2", owner="orchestrator")]
        found = task(commands=())
        found[found.index("> ```"):found.index("## Success Criteria")] = [*block(rows, 1), *block(rows, 2), *before, ""]
        return [*found, "", "## Execution Steps", "", *steps, "", "## Notes for Agent", ""]

    def fields(self):
        found = fields()
        found["criteria"] = [{"checks": [{"id": "C1.1", "command": "python -B check.py", "fails_on": "today"},
                                         {"id": "K9.9", "command": "python -B check.py", "fails_on": "today"}]}]
        return found

    def test_a_generated_command_counts_in_each_block_and_a_typed_one_never_twice(self):
        fields_only = te.derived_terms([], self.fields())
        self.assertEqual(fields_only[3], 4)
        # `line ends 1` runs in both blocks and `size 1` behind the work. The orchestrator runs `size 2`.
        self.assertEqual(te.derived_terms(self.lines(), self.fields()), (*fields_only[:3], 7))
        self.assertEqual(te.estimate(self.lines(), self.fields()).total, sum(fields_only) + 3)
        self.assertEqual(te.report_line(Path("a.md"), self.lines(), 50, self.fields())[0].count("7 checks"), 1)

    def test_a_line_in_words_is_no_command(self):
        words = "> - size 3 \u00b7 runner \u00b7 invariant: Measure each file"
        self.assertEqual(te.derived_terms(self.lines(words, "> # Rows \u00b7 a note"), self.fields())[3], 7)

    def test_the_checks_before_step_1_count(self):
        items = [_item("Step 1 reads `docs/rows.md`", "test -e docs/rows.md", "the file is absent."), _look("Step 1 reads `docs/rows.md`", "QZX-S01-01-02", ["the rows"])]
        steps = ["Before step 1, run each check of this list from the project root in `bash`.", "", *items, "", "1. Go on.", "", "- see \u2192 expect 3"]
        self.assertEqual(te.derived_terms(self.lines(steps=steps), self.fields())[3], 8)
        self.assertEqual(te.derived_terms(self.lines(steps=steps[2:]), self.fields())[3], 7)

    def test_a_task_without_fields_counts_as_its_lines_say(self):
        outputs, rows, commands = te.derived_terms(self.lines())
        self.assertEqual((outputs, rows, commands), (1, 1, 9))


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

    def _session(self, folder, line, copy_text):
        path = Path(folder) / "QZX-S01-01-01-Sonnet-ParseRows.md"
        path.write_text("\n".join(task(estimate=line)) + "\n", encoding="utf-8")
        if copy_text is not None:
            (Path(folder) / "QZX-S01-01-Fields.json").write_text(copy_text, encoding="utf-8")
        return self._run(path)

    def test_the_command_finds_the_fields_copy_of_a_task_file(self):
        def often(found):
            found["steps"][1]["runs"][0]["times"] = 12
        plan = {"plan": {}, "sprint": {"number": 1}, "session": {"number": 1, "tasks": [fields(often), dict(fields(), number=2)]}}
        other = {**plan, "session": {"number": 1, "tasks": [dict(fields(), number=2)]}}
        for name, line, text, code, said in (
            ("a copy", new_line("about 2"), json.dumps(plan), 0, "about 18 tool calls (2 reads + 2 edits + 12 runs + 2 checks, fields copy)"),
            ("no copy", new_line(3), None, 0, "about 7 tool calls (2 + 1 + 1 derived, extra calls line)"),
            ("a copy without this task", new_line(3), json.dumps(other), 0, "about 7 tool calls (2 + 1 + 1 derived, extra calls line)"),
            ("a copy of another shape", new_line(3), "[]", 0, "about 7 tool calls (2 + 1 + 1 derived, extra calls line)"),
            ("a copy that is no JSON", new_line(3), "{", 2, "cannot read the fields copy"),
        ):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as folder:
                result = self._session(folder, line, text)
                self.assertEqual(result.returncode, code, result.stdout + result.stderr)
                self.assertIn(said, result.stdout + result.stderr)

    def test_a_fact_in_a_path_is_read_as_its_value(self):
        def cited(found, path="{fact:src}/parse.py"):
            found["outputs"] = [{"path": path, "action": "edit"}, {"path": "docs/rows.md", "action": "edit"}]
            found["changes"] = [{"home": ["src/orchard/parse.py"]}]
        plan = {"facts": [{"id": "src", "value": "src/orchard"}]}
        for name, change, edits in (
            ("the output that the change names", cited, 2),
            ("another file", lambda found: cited(found, "{fact:src}/rows.py"), 3),
            ("a fact that the plan does not hold", lambda found: cited(found, "{fact:other}/parse.py"), 3),
        ):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / "QZX-S01-01-01-Sonnet-ParseRows.md"
                (Path(folder) / "QZX-S01-01-Fields.json").write_text(
                    json.dumps({"plan": plan, "sprint": {"number": 1}, "session": {"number": 1, "tasks": [fields(change)]}}), encoding="utf-8")
                self.assertEqual(te.derived_terms(task(), te.fields_of(path))[1], edits)
                self.assertEqual(te.estimate(task(), te.fields_of(path)).total, sum(te.derived_terms(task(), te.fields_of(path))))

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
