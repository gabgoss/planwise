"""Tests for scripts/resolve_next_session.py and the run closeout text it feeds.

The resolver ends a `/planwise run` session with a copy-ready command for the
next session, resolved from the Master Plan tracking table across sprint
boundaries. The text pins hold run.md Step 4.6 and the summary template to
the same contract.
"""

import contextlib
import io
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
PLUGIN_ROOT = REPO_ROOT / "plugins" / "planwise"
SCRIPT = PLUGIN_ROOT / "scripts" / "resolve_next_session.py"
sys.path.insert(0, str(PLUGIN_ROOT / "scripts"))

import resolve_next_session
from resolve_next_session import first_open_session, is_complete, resolve
from simulated_error import simulated_errors

TABLE_HEAD = (
    "## Session Completion Tracking\n\n"
    "| Sprint | Session | Status | Summary File | Completed |\n"
    "|--------|---------|--------|--------------|-----------|\n"
)


class _PlanTree:
    """A throwaway project: <root>/planwise/Plans/Demo/ with a Master Plan."""

    def __init__(self, root: Path):
        self.root = root
        self.plan_dir = root / "planwise" / "Plans" / "Demo"
        self.plan_dir.mkdir(parents=True)

    def master(self, rows: list[tuple[str, str, str]] | None) -> None:
        body = "# DEM Master Plan\n\n**Status:** IN_PROGRESS\n\n"
        if rows is not None:
            body += TABLE_HEAD + "".join(
                f"| {sprint} | {session} | {status} | - | - |\n"
                for sprint, session, status in rows
            )
        (self.plan_dir / "DEM-Master-Plan.md").write_text(body, encoding="utf-8")

    def orch(self, sprint: int, session: int, status: str = "NOT_STARTED") -> Path:
        folder = (
            self.plan_dir
            / f"Sprint-{sprint:02d}-Phase{sprint}"
            / f"Session-{session:02d}-Work{session}"
        )
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"DEM-S{sprint:02d}-{session:02d}-Orchestration.md"
        path.write_text(f"# Orchestration\n\n**Status:** {status}\n", encoding="utf-8")
        return path

    def rel(self, path: Path) -> str:
        return path.resolve().relative_to(self.root.resolve()).as_posix()


class ResolveNextSessionTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tree = _PlanTree(Path(self._tmp.name))

    def tearDown(self):
        self._tmp.cleanup()

    def _resolve(self, orchestration: Path) -> list[str]:
        return resolve(orchestration.resolve(), self.tree.root)

    def test_mid_sprint_next(self):
        self.tree.master([
            ("Sprint-01", "Session-01-Work1", "🔄 IN PROGRESS"),
            ("Sprint-01", "Session-02-Work2", "⏳ NOT STARTED"),
        ])
        current = self.tree.orch(1, 1)
        nxt = self.tree.orch(1, 2)
        self.assertEqual(
            self._resolve(current),
            [f"NEXT: /planwise:planwise run @{self.tree.rel(nxt)}"],
        )

    def test_cross_sprint_boundary(self):
        self.tree.master([
            ("Sprint-01", "Session-01-Work1", "✅ COMPLETE"),
            ("Sprint-01", "Session-02-Work2", "🔄 IN PROGRESS"),
            ("Sprint-02", "Session-01-Work1", "⏳ NOT STARTED"),
        ])
        self.tree.orch(1, 1, "COMPLETE")
        current = self.tree.orch(1, 2)
        nxt = self.tree.orch(2, 1)
        lines = self._resolve(current)
        self.assertEqual(lines, [f"NEXT: /planwise:planwise run @{self.tree.rel(nxt)}"])
        self.assertIn("Sprint-02-Phase2/Session-01-Work1/DEM-S02-01", lines[0])

    def test_skips_later_rows_already_complete(self):
        self.tree.master([
            ("Sprint-01", "Session-01-Work1", "🔄 IN PROGRESS"),
            ("Sprint-01", "Session-02-Work2", "✅ COMPLETE (superseded)"),
            ("Sprint-02", "Session-01-Work1", "⏳ NOT STARTED"),
        ])
        current = self.tree.orch(1, 1)
        self.tree.orch(1, 2, "COMPLETE")
        nxt = self.tree.orch(2, 1)
        self.assertEqual(
            self._resolve(current),
            [f"NEXT: /planwise:planwise run @{self.tree.rel(nxt)}"],
        )

    def test_is_complete_reads_the_first_word(self):
        for status, expected in (
            ("PARTIAL (2 of 3 tasks COMPLETE)", False),
            ("🔄 IN PROGRESS, task 01 COMPLETE", False),
            ("IN_PROGRESS, all sprints COMPLETE", False),
            ("INCOMPLETE", False),
            ("NOT COMPLETE", False),
            ("", False),
            ("✅ COMPLETE (2030-01-15)", True),
            ("**COMPLETE**", True),
            ("Completed 2030-01-15", True),
            ("COMPLETE, zero incomplete", True),
            ("COMPLETE (tasks 1-2), task 3 INCOMPLETE", True),
            ("COMPLETE_PENDING_REVIEW", False),
            ("100% COMPLETE", False),
        ):
            with self.subTest(status=status):
                self.assertIs(is_complete(status), expected)

    def test_partial_row_is_the_first_open_session(self):
        self.tree.master([
            ("Sprint-01", "Session-01-Work1", "✅ COMPLETE"),
            ("Sprint-01", "Session-02-Work2", "PARTIAL (2 of 3 tasks COMPLETE)"),
            ("Sprint-02", "Session-01-Work1", "⏳ NOT STARTED"),
        ])
        self.tree.orch(1, 1, "COMPLETE")
        partial = self.tree.orch(1, 2)
        self.tree.orch(2, 1)
        lines = first_open_session(self.tree.plan_dir / "DEM-Master-Plan.md", self.tree.root)
        self.assertEqual(lines, [
            f"NEXT: /planwise:planwise run @{self.tree.rel(partial)}",
            "Counts as open: Sprint-01 Session-02-Work2 (PARTIAL (2 of 3 tasks COMPLETE))",
        ])

    def test_an_open_session_that_mentions_complete_is_named(self):
        odd = "DONE, all tasks COMPLETE, zero incomplete"
        for table in (True, False):
            with self.subTest(table=table):
                self.tree.master([
                    ("Sprint-01", "Session-01", odd),
                    ("Sprint-01", "Session-02", "🔄 IN PROGRESS"),
                    ("Sprint-02", "Session-01", "⏳ NOT STARTED, incomplete"),
                ] if table else None)
                first = self.tree.orch(1, 1, odd)
                closing = self.tree.orch(1, 2)
                last = self.tree.orch(2, 1, "NOT COMPLETE")
                named = f"Counts as open: Sprint-01 Session-01 ({odd})"
                opened = first_open_session(self.tree.plan_dir / "DEM-Master-Plan.md", self.tree.root)
                self.assertEqual(opened[:2], [f"NEXT: /planwise:planwise run @{self.tree.rel(first)}", named])
                lines = self._resolve(closing)
                self.assertEqual(lines[:3], [
                    f"NEXT: /planwise:planwise run @{self.tree.rel(last)}",
                    "Unfinished earlier: Sprint-01 Session-01",
                    named,
                ])
                self.assertEqual(len(lines), 3 if table else 4)

    def test_all_complete_gives_none(self):
        self.tree.master([
            ("Sprint-01", "Session-01-Work1", "✅ COMPLETE"),
            ("Sprint-02", "Session-01-Work1", "🔄 IN PROGRESS"),
        ])
        self.tree.orch(1, 1, "COMPLETE")
        current = self.tree.orch(2, 1)
        self.assertEqual(self._resolve(current), ["NEXT: none"])

    def test_next_row_unscaffolded(self):
        self.tree.master([
            ("Sprint-01", "Session-01-Work1", "🔄 IN PROGRESS"),
            ("Sprint-02", "Session-01-Later", "⏳ NOT STARTED"),
        ])
        current = self.tree.orch(1, 1)
        self.assertEqual(
            self._resolve(current),
            ["NEXT_UNSCAFFOLDED: Sprint-02 Session-01-Later"],
        )

    def test_abbrev_session_cell_shape(self):
        # Some tracking tables name the session as "{Abbrev}-S{XX}-{YY} {Name}".
        self.tree.master([
            ("Sprint-01", "DEM-S01-01 Work1", "🔄 IN PROGRESS"),
            ("Sprint-02", "DEM-S02-01 Work1", "⏳ NOT STARTED"),
        ])
        current = self.tree.orch(1, 1)
        nxt = self.tree.orch(2, 1)
        self.assertEqual(
            self._resolve(current),
            [f"NEXT: /planwise:planwise run @{self.tree.rel(nxt)}"],
        )

    def test_no_table_falls_back_to_file_order(self):
        self.tree.master(None)
        current = self.tree.orch(1, 2, "IN_PROGRESS")
        self.tree.orch(1, 1, "COMPLETE")
        self.tree.orch(2, 1, "COMPLETE")
        nxt = self.tree.orch(2, 2)
        lines = self._resolve(current)
        self.assertEqual(lines[0], f"NEXT: /planwise:planwise run @{self.tree.rel(nxt)}")
        self.assertEqual(len(lines), 2)
        self.assertTrue(lines[1].startswith("Coverage: no Session Completion Tracking table"))

    def test_no_table_last_session_gives_none(self):
        self.tree.master(None)
        self.tree.orch(1, 1, "COMPLETE")
        current = self.tree.orch(1, 2, "IN_PROGRESS")
        lines = self._resolve(current)
        self.assertEqual(lines[0], "NEXT: none")
        self.assertTrue(lines[1].startswith("Coverage:"))

    # Sessions 05 to 07 were added later and run while 01 to 04 were still open.
    EARLIER_OPEN_ROWS = (
        ("Sprint-01", "Session-01-Work1", "🔄 IN PROGRESS"),
        ("Sprint-01", "Session-02-Work2", "⏳ NOT STARTED"),
        ("Sprint-01", "Session-03-Work3", "⏳ NOT STARTED"),
        ("Sprint-01", "Session-04-Work4", "⏳ NOT STARTED"),
        ("Sprint-01", "Session-05-Work5", "✅ COMPLETE"),
        ("Sprint-01", "Session-06-Work6", "✅ COMPLETE"),
        ("Sprint-01", "Session-07-Work7", "🔄 IN PROGRESS"),
    )
    EARLIER_OPEN_LINE = (
        "Unfinished earlier: Sprint-01 Session-01-Work1; Sprint-01 Session-02-Work2; "
        "Sprint-01 Session-03-Work3; Sprint-01 Session-04-Work4"
    )

    def test_earlier_unfinished_rows_are_named_after_next(self):
        self.tree.master([*self.EARLIER_OPEN_ROWS,
                          ("Sprint-02", "Session-01-Work1", "⏳ NOT STARTED")])
        current = self.tree.orch(1, 7)
        nxt = self.tree.orch(2, 1)
        self.assertEqual(
            self._resolve(current),
            [f"NEXT: /planwise:planwise run @{self.tree.rel(nxt)}", self.EARLIER_OPEN_LINE],
        )

    def test_earlier_unfinished_rows_are_named_when_next_is_none(self):
        self.tree.master(list(self.EARLIER_OPEN_ROWS))
        current = self.tree.orch(1, 7)
        self.assertEqual(self._resolve(current), ["NEXT: none", self.EARLIER_OPEN_LINE])

    def test_closing_row_missing_from_table_still_names_earlier_rows(self):
        self.tree.master(list(self.EARLIER_OPEN_ROWS[:-1]))
        current = self.tree.orch(1, 7)
        self.assertEqual(self._resolve(current), ["NEXT: none", self.EARLIER_OPEN_LINE])

    def test_earlier_unfinished_rows_are_named_when_next_is_unscaffolded(self):
        self.tree.master([*self.EARLIER_OPEN_ROWS,
                          ("Sprint-02", "Session-01-Later", "⏳ NOT STARTED")])
        current = self.tree.orch(1, 7)
        self.assertEqual(
            self._resolve(current),
            ["NEXT_UNSCAFFOLDED: Sprint-02 Session-01-Later", self.EARLIER_OPEN_LINE],
        )

    def test_no_table_names_earlier_unfinished_session_before_coverage(self):
        self.tree.master(None)
        self.tree.orch(1, 1, "IN_PROGRESS")
        current = self.tree.orch(1, 2, "IN_PROGRESS")
        lines = self._resolve(current)
        self.assertEqual(lines[0], "NEXT: none")
        self.assertEqual(lines[1], "Unfinished earlier: Sprint-01 Session-01")
        self.assertTrue(lines[2].startswith("Coverage:"))

    def _first_open(self, **kwargs) -> list[str]:
        master = self.tree.plan_dir / "DEM-Master-Plan.md"
        return first_open_session(master, self.tree.root, **kwargs)

    def test_first_open_returns_first_session_not_complete(self):
        self.tree.master([
            ("Sprint-01", "Session-01-Work1", "✅ COMPLETE"),
            ("Sprint-01", "Session-02-Work2", "🔄 IN PROGRESS"),
            ("Sprint-02", "Session-01-Work1", "⏳ NOT STARTED"),
        ])
        self.tree.orch(1, 1, "COMPLETE")
        open_orch = self.tree.orch(1, 2)
        self.tree.orch(2, 1)
        self.assertEqual(
            self._first_open(),
            [f"NEXT: /planwise:planwise run @{self.tree.rel(open_orch)}"],
        )

    def test_first_open_unscaffolded_form(self):
        self.tree.master([
            ("Sprint-01", "Session-01-Work1", "✅ COMPLETE"),
            ("Sprint-01", "Session-02-Later", "⏳ NOT STARTED"),
        ])
        self.tree.orch(1, 1, "COMPLETE")
        self.assertEqual(
            self._first_open(), ["NEXT_UNSCAFFOLDED: Sprint-01 Session-02-Later"]
        )

    def test_first_open_finished_plan_gives_none(self):
        self.tree.master([
            ("Sprint-01", "Session-01-Work1", "✅ COMPLETE"),
            ("Sprint-02", "Session-01-Work1", "✅ COMPLETE (superseded)"),
        ])
        self.tree.orch(1, 1, "COMPLETE")
        self.tree.orch(2, 1, "COMPLETE")
        self.assertEqual(self._first_open(), ["NEXT: none"])

    def test_first_open_without_table_reads_orchestration_status(self):
        self.tree.master(None)
        self.tree.orch(1, 1, "COMPLETE")
        open_orch = self.tree.orch(1, 2, "IN_PROGRESS")
        lines = self._first_open()
        self.assertEqual(lines[0], f"NEXT: /planwise:planwise run @{self.tree.rel(open_orch)}")
        self.assertTrue(lines[1].startswith("Coverage: no Session Completion Tracking table"))

    # A held session is open, and the caller asks to pass over it.
    ODD_STATUS = "DONE, all tasks COMPLETE"

    def test_held_session_is_passed_over_with_a_table(self):
        self.tree.master([
            ("Sprint-01", "Session-01-Work1", "✅ COMPLETE"),
            ("Sprint-01", "Session-02-Work2", "🔄 IN PROGRESS"),
            ("Sprint-02", "Session-01-Work1", "⏳ NOT STARTED"),
        ])
        self.tree.orch(1, 1, "COMPLETE")
        self.tree.orch(1, 2)
        free = self.tree.orch(2, 1)
        self.assertEqual(
            self._first_open(held={(1, 2)}),
            [f"NEXT: /planwise:planwise run @{self.tree.rel(free)}"],
        )

    def test_held_session_is_passed_over_without_a_table(self):
        self.tree.master(None)
        self.tree.orch(1, 1, "IN_PROGRESS")
        free = self.tree.orch(1, 2)
        lines = self._first_open(held={(1, 1)})
        self.assertEqual(lines[0], f"NEXT: /planwise:planwise run @{self.tree.rel(free)}")
        self.assertEqual(len(lines), 2)
        self.assertTrue(lines[1].startswith("Coverage: no Session Completion Tracking table"))

    def test_held_plan_with_a_table_names_every_open_row(self):
        odd_note = f"Counts as open: Sprint-01 Session-02-Work2 ({self.ODD_STATUS})"
        for status, notes in (("🔄 IN PROGRESS", []), (self.ODD_STATUS, [odd_note])):
            with self.subTest(status=status):
                # A session can hold two tracking rows. Each open row is named.
                self.tree.master([
                    ("Sprint-01", "Session-01-Work1", "✅ COMPLETE"),
                    ("Sprint-01", "Session-02-Work2", status),
                    ("Sprint-02", "Session-01-Work1", "⏳ NOT STARTED"),
                    ("Sprint-01", "Session-02-Rework", "⏳ NOT STARTED"),
                ])
                self.tree.orch(1, 2)
                self.tree.orch(2, 1)
                self.assertEqual(self._first_open(held={(1, 2), (2, 1)}), [
                    (
                        "NEXT_HELD: Sprint-01 Session-02-Work2; Sprint-02 Session-01-Work1; "
                        "Sprint-01 Session-02-Rework"
                    ),
                    *notes,
                ])

    def test_held_plan_without_a_table_names_every_open_session(self):
        odd_note = f"Counts as open: Sprint-01 Session-02 ({self.ODD_STATUS})"
        for status, notes in (("IN_PROGRESS", []), (self.ODD_STATUS, [odd_note])):
            with self.subTest(status=status):
                self.tree.master(None)
                self.tree.orch(1, 1, "COMPLETE")
                self.tree.orch(1, 2, status)
                self.tree.orch(2, 1)
                lines = self._first_open(held={(1, 2), (2, 1)})
                self.assertEqual(
                    lines[:-1], ["NEXT_HELD: Sprint-01 Session-02; Sprint-02 Session-01", *notes]
                )
                self.assertTrue(lines[-1].startswith("Coverage: no Session Completion Tracking table"))

    def test_held_empty_set_changes_nothing(self):
        done = "✅ COMPLETE"
        todo = "⏳ NOT STARTED"
        first = self.tree.orch(1, 1)
        for name, rows, status, outcome in (
            ("open table", [("Sprint-01", "Session-01", todo)], todo, "NEXT: /"),
            ("finished table", [("Sprint-01", "Session-01", done)], done, "NEXT: none"),
            ("unscaffolded table", [("Sprint-03", "Session-01", todo)], todo, "NEXT_UNSCAFFOLDED:"),
            ("open files", None, "NOT_STARTED", "NEXT: /"),
            ("finished files", None, "COMPLETE", "NEXT: none"),
        ):
            with self.subTest(name=name):
                self.tree.master(rows)
                first.write_text(f"**Status:** {status}\n", encoding="utf-8")
                plain = self._first_open()
                self.assertTrue(plain[0].startswith(outcome), plain)
                self.assertEqual(self._first_open(held=frozenset()), plain)

    def test_held_complete_session_in_the_set_changes_nothing(self):
        self.tree.orch(1, 1, "COMPLETE")
        self.tree.orch(1, 2)
        for rows in (
            [("Sprint-01", "Session-01", "✅ COMPLETE"), ("Sprint-01", "Session-02", "⏳ NOT STARTED")],
            None,
        ):
            with self.subTest(table=rows is not None):
                self.tree.master(rows)
                # (9, 9) names no session of the plan.
                self.assertEqual(self._first_open(held={(1, 1), (9, 9)}), self._first_open())

    def test_held_finished_plan_still_gives_none(self):
        self.tree.orch(1, 1, "COMPLETE")
        for rows in ([("Sprint-01", "Session-01", "✅ COMPLETE")], None):
            with self.subTest(table=rows is not None):
                self.tree.master(rows)
                self.assertEqual(self._first_open(held={(1, 1)})[0], "NEXT: none")

    def test_held_session_with_no_folder_is_passed_over_and_named(self):
        self.tree.master([
            ("Sprint-01", "Session-01-Later", "⏳ NOT STARTED"),
            ("Sprint-02", "Session-01-Later", "⏳ NOT STARTED"),
        ])
        self.assertEqual(
            self._first_open(held={(1, 1)}), ["NEXT_UNSCAFFOLDED: Sprint-02 Session-01-Later"]
        )
        self.assertEqual(
            self._first_open(held={(1, 1), (2, 1)}),
            ["NEXT_HELD: Sprint-01 Session-01-Later; Sprint-02 Session-01-Later"],
        )

    def test_held_is_keyword_only(self):
        self.tree.master(None)
        with self.assertRaises(TypeError):
            first_open_session(self.tree.plan_dir / "DEM-Master-Plan.md", self.tree.root, frozenset())

    def test_cli_prints_outcome_and_exits_zero(self):
        (self.tree.root / "planwise" / "config.yaml").write_text(
            "project:\n  planwise_root: planwise\n  plans_dir: Plans\n", encoding="utf-8"
        )
        self.tree.master([
            ("Sprint-01", "Session-01-Work1", "🔄 IN PROGRESS"),
            ("Sprint-02", "Session-01-Work1", "⏳ NOT STARTED"),
        ])
        current = self.tree.orch(1, 1)
        nxt = self.tree.orch(2, 1)
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8")
        result = subprocess.run(
            [
                sys.executable, "-B", str(SCRIPT),
                "--config", str(self.tree.root / "planwise" / "config.yaml"),
                "--orchestration", str(current),
            ],
            capture_output=True, text=True, encoding="utf-8", env=env, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            result.stdout.strip(),
            f"NEXT: /planwise:planwise run @{self.tree.rel(nxt)}",
        )


def _section(text: str, heading: str) -> str:
    """Return the body of one `### ` section, up to the next `##`-level heading."""
    start = text.index(heading)
    rest = text[start + len(heading):]
    end = re.search(r"^#{2,3} ", rest, re.MULTILINE)
    return rest[: end.start()] if end else rest


class CloseoutTextPins(unittest.TestCase):
    def setUp(self):
        self.run_md = (PLUGIN_ROOT / "handlers" / "run.md").read_text(encoding="utf-8")

    def test_step_4_6_ends_with_fenced_run_command(self):
        body = _section(self.run_md, "### Step 4.6: Output Completion")
        self.assertRegex(body, r"```\s*\n\s*/planwise:planwise run @\{path\}\s*\n\s*```")
        self.assertIn("Plan status:", body)
        self.assertIn("\nUnfinished earlier: {", body)
        self.assertNotIn('"Sprint complete"', body)

    def test_step_4_1_calls_the_resolver(self):
        body = _section(self.run_md, "### Step 4.1: Generate Session Summary")
        self.assertIn("scripts/resolve_next_session.py", body)
        self.assertIn("--orchestration", body)
        self.assertIn("Unfinished earlier:", body)
        self.assertNotIn("Sprint plan dependencies", body)

    def test_summary_template_carries_next_run(self):
        text = (PLUGIN_ROOT / "templates" / "summary-template.md").read_text(encoding="utf-8")
        section = text[text.index("## Next Session"):]
        self.assertIn("**Next run:**", section)
        self.assertIn("**Unfinished earlier:**", section)
        self.assertNotIn("plan sessions all complete", section)
        self.assertNotIn("Session-{YY+1}", text)


class DoubleFolderTests(unittest.TestCase):
    """Two folders of one number: nobody can say which one the next session is."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tree = _PlanTree(Path(tmp.name))
        self.tree.master([("Sprint-01", "Session-01-Work1", "IN PROGRESS"), ("Sprint-01", "Session-02-Work2", "NOT STARTED")])
        self.current, self.next = self.tree.orch(1, 1), self.tree.orch(1, 2)
        self.old = self.next.parent.with_name("Session-02-Zebra")
        shutil.copytree(self.next.parent, self.old)

    def run_main(self):
        argv = ["resolve_next_session.py", "--config", "unused", "--orchestration", str(self.current)]
        out = io.StringIO()
        with mock.patch.object(sys, "argv", argv), mock.patch.object(resolve_next_session, "load_config", return_value={"_project_root": self.tree.root}), \
                contextlib.redirect_stdout(out), self.assertRaises(SystemExit) as stop:
            resolve_next_session.main()
        return stop.exception.code, out.getvalue()

    def test_a_plan_with_a_fields_copy_gets_no_next_line(self):
        (self.current.parent / "DEM-S01-01-Fields.json").write_text("{}", encoding="utf-8")
        (self.next.parent / "DEM-S01-02-Fields.json").write_text("{}", encoding="utf-8")
        code, out = self.run_main()
        self.assertEqual(code, 2)
        self.assertTrue(out.startswith("REFUSED: session S01-02 has 2 folders") and "NEXT" not in out, out)
        self.assertTrue(str(self.old.resolve()) in out and str(self.next.parent.resolve()) in out, out)
        shutil.rmtree(self.old)
        code, out = self.run_main()
        self.assertEqual((code, out.strip()), (0, f"NEXT: /planwise:planwise run @{self.tree.rel(self.next)}"))

    def test_a_file_that_cannot_be_read_is_one_line(self):
        """A lock on a task file changes nothing. Without the Master Plan there is no answer."""
        shutil.rmtree(self.old)
        (self.current.parent / "DEM-S01-01-Fields.json").write_text("{}", encoding="utf-8")
        task = self.current.with_name("DEM-S01-01-01-Sonnet-Rows.md")
        task.write_text("**Agent:** Sonnet\n\n## Required Context\n", encoding="utf-8")
        real = Path.read_text
        for name, expected in ((task.name, 0), ("DEM-Master-Plan.md", 2)):
            with self.subTest(name=name), simulated_errors() as sim:
                def locked(path, *args, name=name, sim=sim, **kwargs):
                    if path.name == name:
                        raise sim.error(PermissionError(13, "locked", str(path)))
                    return real(path, *args, **kwargs)

                with mock.patch.object(Path, "read_text", locked):
                    code, out = self.run_main()
                self.assertEqual((code, len(out.splitlines())), (expected, 1), out)
                self.assertTrue(out.startswith("NEXT: ") if expected == 0 else out.startswith("REFUSED: ") and name in out, out)

    def test_a_plan_without_one_resolves_as_before(self):
        code, out = self.run_main()
        self.assertEqual(code, 0)
        self.assertIn("Session-02-Zebra", out)


if __name__ == "__main__":
    unittest.main()
