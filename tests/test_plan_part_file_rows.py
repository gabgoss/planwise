#!/usr/bin/env python3
"""Tests that the Session Completion Tracking readers see rows in a Master Plan's Part files.

A long Master Plan moves the tracking rows of its closed sprints to a
`{Abbrev}-Master-Plan-Part-N-{Topic}.md` sibling. The readers in
`resolve_next_session`, `token_saver_scan` and `lint_verification_gates` read
the plan as one group: the Part files in Part-number order, then the main
file. The single-file selectors still pick only the main file, so a Part file
is never taken for a second Master Plan.

The main file comes from the shipped `master-plan.md` template (CRLF), through
the closeout fixture, and the Part file follows the real split name.
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import check_prior_sprint_outputs
import lint_verification_gates
import resolve_next_session
import token_saver_scan
from test_closeout_session import CloseoutFixture, fill, template_body

HEADER = (
    "| Sprint | Session | Status | Summary File | Completed |\n"
    "|--------|---------|--------|--------------|-----------|\n"
)
TEMPLATE_ROWS = (
    "| Sprint-01 | Session-01-Core | ⏳ NOT STARTED | - | - |\n"
    "| Sprint-01 | Session-02-Next | ⏳ NOT STARTED | - | - |\n"
)
POINTER = "Rows of closed sprints are in the Part 2 file.\n"
PART_NAME = "ALP-Master-Plan-Part-2-HistoryAndReferences.md"
DONE = "✅ COMPLETE"
RUNNING = "🔄 IN PROGRESS"
WAITING = "⏳ NOT STARTED"


def row(sprint: str, session: str, status: str) -> str:
    return f"| {sprint} | {session} | {status} | - | - |\n"


def part_text(rows: str) -> str:
    return (
        "# Alpha Master Plan — Part 2: History and References\n\n"
        "## Session Completion Tracking\n\n" + HEADER + rows
    )


class _SplitPlanFixture(CloseoutFixture):
    """The closeout plan with a second sprint, whose closed rows sit in a Part file."""

    part_rows = ""
    main_section = ""

    def build_plan(self):
        super().build_plan()
        orchestration = template_body("orchestration.md")
        self.session3 = self.sprint2 / "Session-01-Start"
        self.session4 = self.sprint2 / "Session-02-More"
        self.orch3 = self.session3 / "ALP-S02-01-Orchestration.md"
        self.orch4 = self.session4 / "ALP-S02-02-Orchestration.md"
        for path, session in ((self.orch3, "01"), (self.orch4, "02")):
            path.parent.mkdir(parents=True)
            path.write_text(fill(orchestration, "02", session), encoding="utf-8", newline="\n")

        text = self.text(self.master)
        self.assertIn(HEADER + TEMPLATE_ROWS, text)
        self.write_crlf(self.master, text.replace(HEADER + TEMPLATE_ROWS, self.main_section, 1))
        self.part = self.master.with_name(PART_NAME)
        self.write_crlf(self.part, part_text(self.part_rows))


class _FixtureA(_SplitPlanFixture):
    """Part: S01-01 COMPLETE, S01-02 IN PROGRESS. Main: pointer over S02-01 and S02-02."""

    part_rows = row("Sprint-01", "Session-01-Core", DONE) + row("Sprint-01", "Session-02-Next", RUNNING)
    main_section = (
        POINTER + "\n" + HEADER
        + row("Sprint-02", "Session-01-Start", WAITING) + row("Sprint-02", "Session-02-More", WAITING)
    )


class _FixtureB(_SplitPlanFixture):
    """Part: S01-01 COMPLETE, S01-02 NOT STARTED. Main: the pointer line only."""

    part_rows = row("Sprint-01", "Session-01-Core", DONE) + row("Sprint-01", "Session-02-Next", WAITING)
    main_section = POINTER


class _FixtureBrokenMain(_SplitPlanFixture):
    """Part: Sprint-01 all COMPLETE. Main: a table that lost its separator row."""

    part_rows = row("Sprint-01", "Session-01-Core", DONE) + row("Sprint-01", "Session-02-Next", DONE)
    main_section = (
        HEADER.split("\n")[0] + "\n"
        + row("Sprint-02", "Session-01-Start", WAITING) + row("Sprint-02", "Session-02-More", WAITING)
    )


class _FixtureDuplicate(_SplitPlanFixture):
    """Sprint-01 rows copied to the Part and left in main: the main copy is current."""

    part_rows = row("Sprint-01", "Session-01-Core", DONE) + row("Sprint-01", "Session-02-Next", RUNNING)
    main_section = (
        HEADER
        + row("Sprint-01", "Session-01-Core", RUNNING) + row("Sprint-01", "Session-02-Next", RUNNING)
        + row("Sprint-02", "Session-01-Start", WAITING) + row("Sprint-02", "Session-02-More", WAITING)
    )


class TestBrokenMainTable(_FixtureBrokenMain):
    def test_a_broken_table_in_the_group_reads_as_no_rows(self):
        files = check_prior_sprint_outputs.plan_group_files(self.master)
        self.assertEqual(files, [self.part, self.master])
        self.assertIsNone(check_prior_sprint_outputs.read_plan_tracking_rows(files))

    def test_resolve_falls_back_to_the_disk_scan_when_the_main_table_is_broken(self):
        lines = resolve_next_session.resolve(self.orch2, self.root)
        self.assertTrue(lines[0].endswith("ALP-S02-01-Orchestration.md"), lines)
        self.assertTrue(lines[-1].startswith("Coverage: no Session Completion Tracking table"), lines)


class TestDuplicateRows(_FixtureDuplicate):
    def test_resolve_takes_the_main_copy_of_a_duplicated_row(self):
        lines = resolve_next_session.resolve(self.orch2, self.root)
        self.assertTrue(lines[0].endswith("ALP-S02-01-Orchestration.md"), lines)

    def test_complete_sessions_takes_the_main_copy_of_a_duplicated_row(self):
        self.assertEqual(token_saver_scan.complete_sessions(self.master), set())


class TestResolveReadsPartRows(_FixtureA):
    def test_resolve_reads_an_unfinished_row_in_a_part_file(self):
        lines = resolve_next_session.resolve(self.orch3, self.root)
        self.assertTrue(lines[0].endswith("ALP-S02-02-Orchestration.md"), lines)
        self.assertIn("Unfinished earlier: Sprint-01 Session-02-Next", lines)


class TestFirstOpenSessionReadsPartRows(_FixtureB):
    def test_first_open_session_reads_rows_from_a_part_file(self):
        lines = resolve_next_session.first_open_session(self.master, self.root)
        self.assertEqual(
            lines,
            ["NEXT: /planwise:planwise run @planwise/Plans/Alpha/Sprint-01-Build/Session-02-Next/ALP-S01-02-Orchestration.md"],
        )
        self.assertFalse(any(line.startswith("Coverage:") for line in lines), lines)


class TestTokenSaverReadsPartRows(_FixtureA):
    def test_complete_sessions_reads_a_part_file(self):
        self.assertEqual(token_saver_scan.complete_sessions(self.master), {(1, 1)})


class TestLintReaderReadsPartRows(_FixtureA):
    def test_session_state_reader_reads_a_part_file(self):
        may_compare = lint_verification_gates._session_state_reader()
        self.assertFalse(may_compare(self.session1 / "ALP-S01-01-01-Task.md"))
        self.assertTrue(may_compare(self.session3 / "ALP-S02-01-01-Task.md"))


class TestPlanGroupOrder(CloseoutFixture):
    def test_part_files_order_by_part_number_then_main(self):
        part2 = self.master.with_name("ALP-Master-Plan-Part-2-History.md")
        part10 = self.master.with_name("ALP-Master-Plan-Part-10-Archive.md")
        for path in (part2, part10):
            self.write_crlf(path, part_text(""))
        plan_group_files = check_prior_sprint_outputs.plan_group_files
        self.assertEqual(plan_group_files(self.master), [part2, part10, self.master])


class TestFindMasterPlanBesideAPart(_FixtureA):
    def test_find_master_plan_returns_the_main_file_beside_a_part(self):
        self.assertEqual(resolve_next_session.find_master_plan(self.orch1), self.master)


class TestCloseoutBesideAPartFile(CloseoutFixture):
    def build_plan(self):
        super().build_plan()
        self.part = self.master.with_name(PART_NAME)
        self.write_crlf(self.part, "# Alpha Master Plan — Part 2: History and References\n\n## Decisions\n\n- None.\n")

    def test_closeout_writes_the_main_file_and_leaves_the_part_file(self):
        before = self.part.read_bytes()
        code, out = self.apply()
        self.assertEqual(code, 0, out)
        self.assertNotIn("REFUSED", out)
        self.assertRegex(self.text(self.master), r"\| Sprint-01 \| Session-01-Core \| ✅ COMPLETE \|")
        self.assertEqual(self.part.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
