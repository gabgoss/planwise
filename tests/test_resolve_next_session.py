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
from resolve_next_session import first_open_session, resolve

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

    def _first_open(self) -> list[str]:
        master = self.tree.plan_dir / "DEM-Master-Plan.md"
        return first_open_session(master, self.tree.root)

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

    def test_a_plan_without_one_resolves_as_before(self):
        code, out = self.run_main()
        self.assertEqual(code, 0)
        self.assertIn("Session-02-Zebra", out)


if __name__ == "__main__":
    unittest.main()
