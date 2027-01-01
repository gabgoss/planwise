#!/usr/bin/env python3
"""Unit tests for check_prior_sprint_outputs.py, the closeout guard against
silently mutating a COMPLETE prior sprint's Outputs/ artifact.

Each test builds an isolated temp git repo with a synthetic planwise tree: a
Master Plan carrying a `## Session Completion Tracking` table naming a
COMPLETE session, and that session's own `Outputs/` directory. The guard is
invoked through its real CLI entry point (main() with an injected argv), so
the actual argument parsing, git-status parsing, and exit-code paths run.

Covers the behavior matrix:
  * a tracked modification inside a COMPLETE session's Outputs/ blocks, names
    the owning sprint/session, and exits 1;
  * an untracked addition in the same folder is allowed and exits 0;
  * `--current-session` excludes that session's own Outputs/ from the guard;
  * a repo with no git available (or the dir isn't a repo) never fails
    closed -- it reports "guard inactive" on the coverage line and exits 0;
  * a Master Plan with no parseable tracking table is reported as an
    uncovered plan (never silently inferred) and still exits 0;
  * a rename OUT of a COMPLETE Outputs/ dir blocks as a deletion -- the old
    path is one of the two NUL-separated fields a rename entry emits;
  * the REALISTIC deployment shape -- a git repo rooted ABOVE plans_dir (e.g.
    `{repo_root}/planwise/Plans/...`) -- is detected correctly and the
    reported path resolves to the real on-disk file. `git status --porcelain`
    always reports paths relative to the repository ROOT, never to the
    subprocess cwd; the script resolves them via `_git_context`'s
    `git rev-parse --show-toplevel` rather than assuming plans_dir is the
    root. TestNestedRepoRoot below is the regression guard for that fix.
  * a plan is read as one group, its Master Plan with its
    `-Master-Plan-Part-N-{Topic}.md` siblings: COMPLETE rows that moved to a
    Part file are still checked and block, and a plan whose files hold no
    table between them counts once as uncovered;
  * the tracking table is looked for only up to the next level-1 or level-2
    heading, so a heading left over a pointer line reads as "no table" and
    never takes a later section's table, while a table under a `###`
    subheading is still found. A `#` or `|` line inside a fenced code block
    is neither a heading nor the table;
  * a file whose tracking table starts but does not parse (no separator
    row) is named on the coverage line, even when another file of the same
    plan holds a table;
  * only a row whose status starts with COMPLETE protects its Outputs/. A
    `PARTIAL (2 of 3 tasks COMPLETE)` or `INCOMPLETE` row does not, and the
    coverage line names each unprotected row that holds the word COMPLETE.

Tests that need git are skipped when git is not on PATH.

Run with:  python -m pytest tests/test_check_prior_sprint_outputs.py -q
"""

import contextlib
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

# Allow imports whether pytest is launched from the repo root or scripts/.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import check_prior_sprint_outputs
from temp_tree import remove_tree

CONFIG_YAML_FIXTURE = """project:
  name: "CheckPriorSprintOutputsFixtureProject"
  backlog_dir: "Backlog"
  plans_dir: "Plans"
  index_files:
    backlog: "00-Index-Backlog.md"
"""


def _write_master_plan(
    plans_dir: Path,
    plan_dir_name: str,
    abbrev: str,
    sprint: str,
    session: str,
    status: str,
    summary_rel_path: str,
) -> Path:
    plan_dir = plans_dir / plan_dir_name
    plan_dir.mkdir(parents=True, exist_ok=True)
    content = (
        "# Master Plan\n\n"
        "## Session Completion Tracking\n\n"
        "| Sprint | Session | Status | Summary File |\n"
        "|--------|---------|--------|---------------|\n"
        f"| {sprint} | {session} | {status} | [Summary]({summary_rel_path}) |\n"
    )
    path = plan_dir / f"{abbrev}-Master-Plan.md"
    path.write_text(content, encoding="utf-8")
    return path


def _run_main(argv_tail: list[str]) -> tuple[str, str, object]:
    """Invoke check_prior_sprint_outputs.main() with an injected argv.

    Returns (stdout, stderr, exit_code). main() always calls sys.exit(0 or 1).
    """
    saved_argv = sys.argv
    sys.argv = ["check_prior_sprint_outputs"] + argv_tail
    out, err = io.StringIO(), io.StringIO()
    exit_code = None
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                check_prior_sprint_outputs.main()
            except SystemExit as e:
                exit_code = e.code
    finally:
        sys.argv = saved_argv
    return out.getvalue(), err.getvalue(), exit_code


class _GitFixtureBase(unittest.TestCase):
    """A temp git repo with a `planwise/Plans` tree inside it.

    The repo root is pinned to plans_dir itself (not self.tmp), which keeps
    these fixtures focused on the guard's matching/blocking DECISION logic
    (blocking codes, coverage line, exit codes, rename handling,
    --current-session exclusion) in isolation. `_git_context` now resolves
    `git status --porcelain` paths against the real repo root (via
    `git rev-parse --show-toplevel`), not against plans_dir, so this
    repo-root == plans_dir layout is just the simplest case that contract
    supports -- it is no longer required for correctness. The REALISTIC
    deployment shape -- a repo rooted ABOVE plans_dir -- is covered
    separately by `_NestedGitFixtureBase` / `TestNestedRepoRoot` below,
    which is the regression guard for the path-base fix.
    """

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="check_prior_sprint_test_"))
        self.addCleanup(remove_tree, self.tmp)

        self.planwise_dir = self.tmp / "planwise"
        self.plans_dir = self.planwise_dir / "Plans"
        self.plans_dir.mkdir(parents=True, exist_ok=True)
        self.config_path = self.planwise_dir / "config.yaml"
        self.config_path.write_text(CONFIG_YAML_FIXTURE, encoding="utf-8")

        self._git("init")
        self._git("config", "user.email", "test@example.com")
        self._git("config", "user.name", "Test Runner")

    def _git(self, *args, check: bool = True) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["git", *args], cwd=str(self.plans_dir), capture_output=True, check=check,
        )

    def _commit_all(self, message: str = "snapshot") -> None:
        self._git("add", "-A")
        self._git("commit", "-m", message)

    def write_master_plan(self, plan_dir_name, abbrev, sprint, session, status, summary_rel_path) -> Path:
        return _write_master_plan(
            self.plans_dir, plan_dir_name, abbrev, sprint, session, status, summary_rel_path
        )


@unittest.skipIf(shutil.which("git") is None, "git not on PATH")
class TestTrackedModificationBlocks(_GitFixtureBase):
    def test_tracked_modification_blocks_names_owner_and_exits_1(self):
        outputs_dir = (
            self.plans_dir / "Widgets" / "Exec-TP" / "Sprint-01-Core" / "Session-01-Build" / "Outputs"
        )
        outputs_dir.mkdir(parents=True, exist_ok=True)
        # Filename carries a space -- the guard's git-status parsing must
        # split on NUL, not whitespace.
        summary_file = outputs_dir / "Session 01 Summary.md"
        summary_file.write_text("Original summary content.\n", encoding="utf-8")

        self.write_master_plan(
            "Widgets", "TP", "Sprint-01-Core", "Session-01-Build", "✅ COMPLETE",
            "Exec-TP/Sprint-01-Core/Session-01-Build/Outputs/Session 01 Summary.md",
        )
        self._commit_all()

        # Mutate the tracked artifact of record after the sprint closed.
        summary_file.write_text("Silently overwritten.\n", encoding="utf-8")

        out, _err, code = _run_main(["--config", str(self.config_path)])

        self.assertEqual(code, 1)
        self.assertIn("BLOCKING", out)
        self.assertIn("TP Sprint-01-Core Session-01-Build", out)
        self.assertIn(
            "Coverage: 1 COMPLETE session Outputs/ dirs checked; "
            "0 plan(s) had no parseable tracking table.",
            out,
        )


@unittest.skipIf(shutil.which("git") is None, "git not on PATH")
class TestEscapedPipeInTrackingRowDoesNotShiftColumns(_GitFixtureBase):
    """A Session cell may legitimately carry an escaped pipe (e.g. a shell
    pipeline named inline). A naive `.split("|")` would shift every column
    after it one position right, so the Status cell would never read
    COMPLETE and the guard would silently stop protecting this row."""

    def test_escaped_pipe_in_session_cell_still_matches_and_blocks(self):
        outputs_dir = (
            self.plans_dir / "Widgets" / "Exec-TP" / "Sprint-01-Core"
            / "Session-01-Build" / "Outputs"
        )
        outputs_dir.mkdir(parents=True, exist_ok=True)
        summary_file = outputs_dir / "summary.md"
        summary_file.write_text("Original summary content.\n", encoding="utf-8")

        plan_dir = self.plans_dir / "Widgets"
        plan_dir.mkdir(parents=True, exist_ok=True)
        content = (
            "# Master Plan\n\n"
            "## Session Completion Tracking\n\n"
            "| Sprint | Session | Status | Summary File |\n"
            "|--------|---------|--------|---------------|\n"
            r"| Sprint-01-Core | Uses \| in a shell pipeline | ✅ COMPLETE "
            r"| [Summary](Exec-TP/Sprint-01-Core/Session-01-Build/Outputs/summary.md) |"
            "\n"
        )
        (plan_dir / "TP-Master-Plan.md").write_text(content, encoding="utf-8")
        self._commit_all()

        summary_file.write_text("Silently overwritten.\n", encoding="utf-8")

        out, _err, code = _run_main(["--config", str(self.config_path)])

        self.assertEqual(code, 1)
        self.assertIn("BLOCKING", out)


@unittest.skipIf(shutil.which("git") is None, "git not on PATH")
class TestUntrackedAddIsAllowed(_GitFixtureBase):
    def test_untracked_file_in_outputs_is_allowed_and_exits_0(self):
        outputs_dir = (
            self.plans_dir / "Widgets" / "Exec-TP" / "Sprint-01-Core" / "Session-01-Build" / "Outputs"
        )
        outputs_dir.mkdir(parents=True, exist_ok=True)
        (outputs_dir / "existing.md").write_text("existing\n", encoding="utf-8")

        self.write_master_plan(
            "Widgets", "TP", "Sprint-01-Core", "Session-01-Build", "✅ COMPLETE",
            "Exec-TP/Sprint-01-Core/Session-01-Build/Outputs/existing.md",
        )
        self._commit_all()

        # A brand-new file, never staged -- untracked.
        (outputs_dir / "new-note.md").write_text("new\n", encoding="utf-8")

        out, _err, code = _run_main(["--config", str(self.config_path)])

        self.assertEqual(code, 0)
        self.assertNotIn("BLOCKING", out)


@unittest.skipIf(shutil.which("git") is None, "git not on PATH")
class TestCurrentSessionExclusion(_GitFixtureBase):
    def test_current_sessions_own_outputs_is_excluded(self):
        outputs_dir = (
            self.plans_dir / "Widgets" / "Exec-TP" / "Sprint-01-Core" / "Session-01-Build" / "Outputs"
        )
        outputs_dir.mkdir(parents=True, exist_ok=True)
        summary = outputs_dir / "summary.md"
        summary.write_text("v1\n", encoding="utf-8")

        self.write_master_plan(
            "Widgets", "TP", "Sprint-01-Core", "Session-01-Build", "✅ COMPLETE",
            "Exec-TP/Sprint-01-Core/Session-01-Build/Outputs/summary.md",
        )
        self._commit_all()

        summary.write_text("v2 -- modified by the session currently closing out\n", encoding="utf-8")

        session_dir = self.plans_dir / "Widgets" / "Exec-TP" / "Sprint-01-Core" / "Session-01-Build"
        out, _err, code = _run_main(
            ["--config", str(self.config_path), "--current-session", str(session_dir)]
        )

        self.assertEqual(code, 0)
        self.assertNotIn("BLOCKING", out)


@unittest.skipIf(shutil.which("git") is None, "git not on PATH")
class TestRenameOutOfOutputsBlocksAsDeletion(_GitFixtureBase):
    def test_rename_out_of_a_complete_outputs_dir_blocks(self):
        outputs_dir = (
            self.plans_dir / "Widgets" / "Exec-TP" / "Sprint-01-Core" / "Session-01-Build" / "Outputs"
        )
        outputs_dir.mkdir(parents=True, exist_ok=True)
        original = outputs_dir / "summary.md"
        original.write_text("The artifact of record.\n", encoding="utf-8")

        self.write_master_plan(
            "Widgets", "TP", "Sprint-01-Core", "Session-01-Build", "✅ COMPLETE",
            "Exec-TP/Sprint-01-Core/Session-01-Build/Outputs/summary.md",
        )
        self._commit_all()

        # Rename the tracked artifact OUT of Outputs/ -- must block exactly
        # like a deletion. Stage it so git reports a rename (R) rather than a
        # delete+untracked-add pair.
        moved = self.plans_dir / "Widgets" / "summary-moved.md"
        original.rename(moved)
        self._git("add", "-A")

        out, _err, code = _run_main(["--config", str(self.config_path)])

        self.assertEqual(code, 1)
        self.assertIn("BLOCKING", out)
        self.assertIn("TP Sprint-01-Core Session-01-Build", out)


@unittest.skipIf(shutil.which("git") is None, "git not on PATH")
class TestNoParseableTrackingTable(_GitFixtureBase):
    def test_plan_without_a_tracking_table_is_reported_uncovered_not_inferred(self):
        plan_dir = self.plans_dir / "Untracked-Plan"
        plan_dir.mkdir(parents=True, exist_ok=True)
        (plan_dir / "TP2-Master-Plan.md").write_text(
            "# Master Plan\n\nNo Session Completion Tracking section here.\n",
            encoding="utf-8",
        )

        out, _err, code = _run_main(["--config", str(self.config_path)])

        self.assertEqual(code, 0)
        self.assertIn(
            "Coverage: 0 COMPLETE session Outputs/ dirs checked; "
            "1 plan(s) had no parseable tracking table.",
            out,
        )


# The Master Plan template's tracking header, five columns.
_TRACKING_HEADER = (
    "| Sprint | Session | Status | Summary File | Completed |\n"
    "|--------|---------|--------|--------------|-----------|\n"
)
_POINTER_LINE = "Rows of closed sprints are in the Part 2 file.\n"


@unittest.skipIf(shutil.which("git") is None, "git not on PATH")
class TestTrackingRowsInPartFile(_GitFixtureBase):
    """A Master Plan split into parts keeps the closed sprints' tracking
    rows in a `-Master-Plan-Part-N-{Topic}.md` sibling. The guard reads the
    plan as one group, so those rows are still protected."""

    def test_complete_rows_in_a_part_file_are_checked_and_block(self):
        plan_dir = self.plans_dir / "Widgets"
        session_paths = (
            "Exec-TP/Sprint-01-Core/Session-01-Build",
            "Exec-TP/Sprint-01-Core/Session-02-Wire",
        )
        for rel in session_paths:
            outputs_dir = plan_dir / rel / "Outputs"
            outputs_dir.mkdir(parents=True, exist_ok=True)
            (outputs_dir / "summary.md").write_text("Original summary.\n", encoding="utf-8")

        (plan_dir / "TP-Master-Plan.md").write_text(
            "# Master Plan\n\n## Session Completion Tracking\n\n" + _POINTER_LINE,
            encoding="utf-8",
        )
        (plan_dir / "TP-Master-Plan-Part-2-HistoryAndReferences.md").write_text(
            "# Master Plan, Part 2\n\n## Session Completion Tracking\n\n"
            + _TRACKING_HEADER
            + f"| Sprint-01-Core | Session-01-Build | ✅ COMPLETE | [Summary]({session_paths[0]}/Outputs/summary.md) | 2026-01-02 |\n"
            + f"| Sprint-01-Core | Session-02-Wire | ✅ COMPLETE | [Summary]({session_paths[1]}/Outputs/summary.md) | 2026-01-03 |\n",
            encoding="utf-8",
        )
        self._commit_all()

        (plan_dir / session_paths[0] / "Outputs" / "summary.md").write_text(
            "Silently overwritten.\n", encoding="utf-8"
        )

        out, _err, code = _run_main(["--config", str(self.config_path)])

        self.assertEqual(code, 1)
        self.assertIn("BLOCKING", out)
        self.assertIn("TP Sprint-01-Core Session-01-Build", out)
        self.assertIn(
            "Coverage: 2 COMPLETE session Outputs/ dirs checked; "
            "0 plan(s) had no parseable tracking table.",
            out,
        )

    def test_plan_with_no_table_in_any_file_counts_once(self):
        plan_dir = self.plans_dir / "Widgets"
        plan_dir.mkdir(parents=True, exist_ok=True)
        (plan_dir / "TP-Master-Plan.md").write_text(
            "# Master Plan\n\nNo tracking section here.\n", encoding="utf-8"
        )
        (plan_dir / "TP-Master-Plan-Part-2-HistoryAndReferences.md").write_text(
            "# Master Plan, Part 2\n\nNo tracking section here either.\n", encoding="utf-8"
        )

        out, _err, code = _run_main(["--config", str(self.config_path)])

        self.assertEqual(code, 0)
        self.assertIn(
            "Coverage: 0 COMPLETE session Outputs/ dirs checked; "
            "1 plan(s) had no parseable tracking table.",
            out,
        )


_POINTER_THEN_RISK_REGISTER = (
    "# Master Plan\n\n"
    "## Session Completion Tracking\n\n"
    + _POINTER_LINE
    + "\n## Risk Register\n\n"
    "| Risk | Likelihood | Impact |\n"
    "|------|------------|--------|\n"
    "| Scope creep | Medium | High |\n"
    "| Late review | Low | Medium |\n"
    "| Tool drift | Low | Low |\n"
)


@unittest.skipIf(shutil.which("git") is None, "git not on PATH")
class TestHeadingOverPointerLine(_GitFixtureBase):
    """A tracking heading left over a pointer line holds no table. The
    parser stops at the next section heading, so it never takes a later
    section's table as the tracking table."""

    def test_heading_over_a_pointer_line_reports_no_table(self):
        plan_dir = self.plans_dir / "Widgets"
        plan_dir.mkdir(parents=True, exist_ok=True)
        (plan_dir / "TP-Master-Plan.md").write_text(_POINTER_THEN_RISK_REGISTER, encoding="utf-8")

        out, _err, code = _run_main(["--config", str(self.config_path)])

        self.assertEqual(code, 0)
        self.assertIn(
            "Coverage: 0 COMPLETE session Outputs/ dirs checked; "
            "1 plan(s) had no parseable tracking table.",
            out,
        )

    def test_parser_stops_at_the_next_section_heading(self):
        self.assertIsNone(
            check_prior_sprint_outputs._parse_tracking_table(_POINTER_THEN_RISK_REGISTER)
        )
        under_subheading = _POINTER_THEN_RISK_REGISTER.replace("## Risk Register", "### Notes")
        rows = check_prior_sprint_outputs._parse_tracking_table(under_subheading)
        self.assertIsNotNone(rows)
        self.assertEqual([cells[0] for cells in rows], ["Scope creep", "Late review", "Tool drift"])


_TRACKING_ROW_01 = (
    "| Sprint-01-Core | Session-01-Build | ✅ COMPLETE "
    "| [Summary](Exec-TP/Sprint-01-Core/Session-01-Build/Outputs/summary.md) | 2026-01-02 |\n"
)


@unittest.skipIf(shutil.which("git") is None, "git not on PATH")
class TestOnlyACompleteRowIsProtected(_GitFixtureBase):
    def test_only_a_complete_row_protects_its_outputs(self):
        statuses = {
            "Session-01-Build": "PARTIAL (2 of 3 tasks COMPLETE)",
            "Session-02-Check": "INCOMPLETE",
            "Session-03-Close": "✅ COMPLETE",
            "Session-04-Ship": "DONE, all tasks COMPLETE, zero incomplete",
        }
        sprint = "Exec-TP/Sprint-01-Core"
        rows = "".join(
            f"| Sprint-01-Core | {session} | {status} | [Summary]({sprint}/{session}/Outputs/Summary.md) |\n"
            for session, status in statuses.items()
        )
        plan_dir = self.plans_dir / "Widgets"
        plan_dir.mkdir()
        (plan_dir / "TP-Master-Plan.md").write_text(
            "# Master Plan\n\n## Session Completion Tracking\n\n"
            "| Sprint | Session | Status | Summary File |\n"
            "|--------|---------|--------|---------------|\n" + rows,
            encoding="utf-8",
        )
        complete_dirs, uncovered = check_prior_sprint_outputs.resolve_complete_outputs_dirs(self.plans_dir)
        self.assertEqual(uncovered, 0)
        self.assertEqual(
            list(complete_dirs), [(plan_dir / sprint / "Session-03-Close" / "Outputs").resolve()]
        )

        rows = [
            f"TP Sprint-01-Core {session} ({statuses[session]})"
            for session in ("Session-01-Build", "Session-04-Ship")
        ]
        out, _err, code = _run_main(["--config", str(self.config_path)])
        self.assertEqual(code, 0)
        self.assertIn(
            "2 row(s) hold the word COMPLETE but do not start with it, "
            f"so they count as open and are not protected: {', '.join(rows)}.",
            out,
        )
        json_out, _err, _code = _run_main(["--config", str(self.config_path), "--json"])
        self.assertEqual(json.loads(json_out)["coverage"]["rows_that_only_mention_complete"], rows)


class TestFencedBlockUnderTrackingHeading(unittest.TestCase):
    """Only a real level-1 or level-2 heading ends the search for the
    table. A `#` line inside a fenced code block, or in an indented code
    line, is not a heading, and a `|` line inside a fence is not the
    table."""

    def test_comment_line_in_a_fence_does_not_end_the_search(self):
        text = (
            "# Master Plan\n\n## Session Completion Tracking\n\n"
            "Regenerate the rows with:\n\n"
            "```bash\n# regenerate the index\npython regen.py\n```\n\n"
            "    # an indented code line\n\n"
            + _TRACKING_HEADER
            + _TRACKING_ROW_01
        )
        rows = check_prior_sprint_outputs._parse_tracking_table(text)
        self.assertIsNotNone(rows)
        self.assertEqual([cells[1] for cells in rows], ["Session-01-Build"])

    def test_pipe_line_in_a_fence_is_not_the_table(self):
        text = (
            "# Master Plan\n\n## Session Completion Tracking\n\n"
            "~~~text\n| an example row, not the table |\n~~~\n\n"
            + _TRACKING_HEADER
            + _TRACKING_ROW_01
        )
        rows = check_prior_sprint_outputs._parse_tracking_table(text)
        self.assertIsNotNone(rows)
        self.assertEqual([cells[1] for cells in rows], ["Session-01-Build"])


@unittest.skipIf(shutil.which("git") is None, "git not on PATH")
class TestUnparsedTableInOneFileIsReported(_GitFixtureBase):
    """A plan whose main file parses still names a Part file whose tracking
    table starts but does not parse, so the lost rows are never read as a
    clean run."""

    def test_part_file_with_a_table_that_does_not_parse_is_named(self):
        plan_dir = self.plans_dir / "Widgets"
        plan_dir.mkdir(parents=True, exist_ok=True)
        (plan_dir / "TP-Master-Plan.md").write_text(
            "# Master Plan\n\n## Session Completion Tracking\n\n"
            + _TRACKING_HEADER
            + "| Sprint-02-More | Session-01-Next | ⏳ NOT STARTED | - | - |\n",
            encoding="utf-8",
        )
        (plan_dir / "TP-Master-Plan-Part-2-HistoryAndReferences.md").write_text(
            "# Master Plan, Part 2\n\n## Session Completion Tracking\n\n"
            "| Sprint | Session | Status | Summary File | Completed |\n"
            + _TRACKING_ROW_01,
            encoding="utf-8",
        )

        out, _err, code = _run_main(["--config", str(self.config_path)])

        self.assertEqual(code, 0)
        self.assertIn(
            "Coverage: 0 COMPLETE session Outputs/ dirs checked; "
            "0 plan(s) had no parseable tracking table; "
            "1 file(s) had a tracking table that did not parse: "
            "Widgets/TP-Master-Plan-Part-2-HistoryAndReferences.md.",
            out,
        )

        json_out, _err, _code = _run_main(["--config", str(self.config_path), "--json"])
        self.assertIn(
            "Widgets/TP-Master-Plan-Part-2-HistoryAndReferences.md",
            json.loads(json_out)["coverage"]["unparsed_table_files"],
        )


class _NestedGitFixtureBase(unittest.TestCase):
    """A temp git repo rooted ABOVE plans_dir -- the realistic deployment
    shape, where plans_dir sits nested under a project's real repo root
    (e.g. `{repo_root}/planwise/Plans/...`, with source code and other
    project files as siblings of `planwise/`). `git status --porcelain`
    reports paths relative to `self.repo_root`, not to `self.plans_dir` --
    this is the layout that was silently broken before `_git_context`
    resolved the actual root via `git rev-parse --show-toplevel` instead of
    assuming plans_dir was the root.
    """

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="check_prior_sprint_nested_test_"))
        self.addCleanup(remove_tree, self.tmp)

        self.repo_root = self.tmp  # git root sits ABOVE planwise_dir
        self.planwise_dir = self.tmp / "planwise"
        self.plans_dir = self.planwise_dir / "Plans"
        self.plans_dir.mkdir(parents=True, exist_ok=True)
        self.config_path = self.planwise_dir / "config.yaml"
        self.config_path.write_text(CONFIG_YAML_FIXTURE, encoding="utf-8")

        self._git("init")
        self._git("config", "user.email", "test@example.com")
        self._git("config", "user.name", "Test Runner")

    def _git(self, *args, check: bool = True) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["git", *args], cwd=str(self.repo_root), capture_output=True, check=check,
        )

    def _commit_all(self, message: str = "snapshot") -> None:
        self._git("add", "-A")
        self._git("commit", "-m", message)

    def write_master_plan(self, plan_dir_name, abbrev, sprint, session, status, summary_rel_path) -> Path:
        return _write_master_plan(
            self.plans_dir, plan_dir_name, abbrev, sprint, session, status, summary_rel_path
        )


@unittest.skipIf(shutil.which("git") is None, "git not on PATH")
class TestNestedRepoRoot(_NestedGitFixtureBase):
    """Regression guard for the path-base fix: the guard must still detect a
    hazard when the git repo root is a real ancestor of plans_dir, not
    plans_dir itself. Assertion (1) in
    test_tracked_modification_is_detected_in_a_nested_repo is the one that
    fails against the pre-fix `plans_dir`-based resolution -- against that
    code, `_enclosing_outputs_dir` joins `plans_dir` with an already
    repo-root-relative path like "planwise/Plans/Widgets/.../summary.md",
    producing a nonexistent, doubled
    ".../planwise/Plans/planwise/Plans/Widgets/.../summary.md" that never
    matches any entry in `complete_dirs` -- so the finding is silently
    dropped and the guard exits 0 on a real hazard.
    """

    def test_tracked_modification_is_detected_in_a_nested_repo(self):
        outputs_dir = (
            self.plans_dir / "Widgets" / "Exec-TP" / "Sprint-01-Core" / "Session-01-Build" / "Outputs"
        )
        outputs_dir.mkdir(parents=True, exist_ok=True)
        summary_file = outputs_dir / "summary.md"
        summary_file.write_text("Original summary content.\n", encoding="utf-8")

        self.write_master_plan(
            "Widgets", "TP", "Sprint-01-Core", "Session-01-Build", "✅ COMPLETE",
            "Exec-TP/Sprint-01-Core/Session-01-Build/Outputs/summary.md",
        )
        self._commit_all()

        # Mutate the tracked artifact of record after the sprint closed.
        summary_file.write_text("Silently overwritten.\n", encoding="utf-8")

        out, _err, code = _run_main(["--config", str(self.config_path)])

        # (1) Detected -- this is the assertion that fails against the
        # pre-fix plans_dir-based path resolution; it is the point of this
        # test, not a restatement of the plans_dir-rooted tests above.
        self.assertEqual(code, 1)
        self.assertIn("BLOCKING", out)
        self.assertIn("TP Sprint-01-Core Session-01-Build", out)

        # (2) The reported path resolves to the real on-disk file -- not a
        # doubled ".../planwise/Plans/planwise/Plans/..." path.
        reported_path_line = next(
            line for line in out.splitlines() if line.strip().startswith("path:")
        )
        self.assertIn(str(summary_file.resolve()), reported_path_line)
        doubled_segment = str(Path("planwise") / "Plans" / "planwise" / "Plans")
        self.assertNotIn(doubled_segment, reported_path_line)

    def test_current_session_exclusion_in_a_nested_repo(self):
        outputs_dir = (
            self.plans_dir / "Widgets" / "Exec-TP" / "Sprint-01-Core" / "Session-01-Build" / "Outputs"
        )
        outputs_dir.mkdir(parents=True, exist_ok=True)
        summary = outputs_dir / "summary.md"
        summary.write_text("v1\n", encoding="utf-8")

        self.write_master_plan(
            "Widgets", "TP", "Sprint-01-Core", "Session-01-Build", "✅ COMPLETE",
            "Exec-TP/Sprint-01-Core/Session-01-Build/Outputs/summary.md",
        )
        self._commit_all()

        summary.write_text("v2 -- modified by the session currently closing out\n", encoding="utf-8")

        session_dir = self.plans_dir / "Widgets" / "Exec-TP" / "Sprint-01-Core" / "Session-01-Build"
        out, _err, code = _run_main(
            ["--config", str(self.config_path), "--current-session", str(session_dir)]
        )

        self.assertEqual(code, 0)
        self.assertNotIn("BLOCKING", out)


class TestNoGitRepo(unittest.TestCase):
    """Runs regardless of whether git is installed: a temp dir that was never
    `git init`-ed must never fail closed."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="check_prior_sprint_test_nogit_"))
        self.addCleanup(remove_tree, self.tmp)
        self.planwise_dir = self.tmp / "planwise"
        self.plans_dir = self.planwise_dir / "Plans"
        self.plans_dir.mkdir(parents=True, exist_ok=True)
        self.config_path = self.planwise_dir / "config.yaml"
        self.config_path.write_text(CONFIG_YAML_FIXTURE, encoding="utf-8")

    def test_no_git_repo_reports_guard_inactive_and_exits_0(self):
        _write_master_plan(
            self.plans_dir, "Widgets", "TP", "Sprint-01-Core", "Session-01-Build",
            "✅ COMPLETE", "Exec-TP/Sprint-01-Core/Session-01-Build/Outputs/summary.md",
        )

        out, _err, code = _run_main(["--config", str(self.config_path)])

        self.assertEqual(code, 0)
        self.assertIn("Not a git repository", out)
        self.assertIn(
            "Coverage: 1 COMPLETE session Outputs/ dirs checked; "
            "0 plan(s) had no parseable tracking table.",
            out,
        )


if __name__ == "__main__":
    unittest.main()
