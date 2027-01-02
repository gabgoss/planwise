#!/usr/bin/env python3
"""Tests for scripts/closeout_session.py, the guarded writer for `/planwise run` Phase 4.

Every fixture file is built from the shipped template of the file it stands for
(recovery, orchestration, sprint plan, Master Plan), so the writer is tested
against the shapes the producers emit and not against shapes invented here.
The Master Plan is written CRLF.
"""

import contextlib
import io
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import closeout_session
import plan_build
import resolve_next_session
import scaffold_plan
from check_prior_sprint_outputs import resolve_complete_outputs_dirs
from closeout_session import main
from markdown_parser import split_row_cells
from test_plan_build import make_spec
from test_plan_fields import Sample
from test_plan_fields import _git as git
from test_render_rows import render_2
from test_spawn_prompt import (  # noqa: F401  -- pytest takes the fixtures `built` and `run` from here
    built_fixture,
    run_fixture,
)

TEMPLATES = Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "templates"
TODAY = "2026-11-23"
SESSION = "ALP-S01-01"

CONFIG_YAML_FIXTURE = (
    b"project:\n"
    b'  name: "CloseoutFixtureProject"\n'
    b'  plans_dir: "Plans"\n'
    b"plan_statuses:\n"
    b"- NOT_STARTED\n"
    b"- IN_PROGRESS\n"
    b"- BLOCKED\n"
    b"- NEEDS_FIXES\n"
    b"- COMPLETE\n"
)

FLAG_TABLE_HEAD = (
    "|--------|-------------|---------------------|-------------|---------------------|\n"
    "| - | - | - | - | - |"
)


def template_body(name: str) -> str:
    """The fenced markdown block of a shipped template, as LF text."""
    text = (TEMPLATES / name).read_text(encoding="utf-8").replace("\r\n", "\n")
    start = text.index("```markdown\n") + len("```markdown\n")
    return text[start : text.rindex("\n```")] + "\n"


def strip_section(text: str, heading: str) -> str:
    """Remove one `## heading` section, through the line before the next `## ` heading."""
    pattern = re.compile(rf"^## {re.escape(heading)}[^\n]*\n.*?(?=^## )", re.MULTILINE | re.DOTALL)
    stripped, count = pattern.subn("", text, count=1)
    assert count == 1, heading
    return stripped


def fill(text: str, sprint: str, session: str = "01") -> str:
    return (
        text.replace("{ABBREV}", "ALP").replace("{Abbrev}", "ALP").replace("{XX}", sprint).replace("{YY}", session)
    )


def flag_row(number: int, source: str, consumer: str, observation: str = "Keep the order.") -> str:
    return f"| {number} | {source} | {consumer} | {observation} | Route it first. |"


class CloseoutFixture(unittest.TestCase):
    """An isolated planwise tree holding one plan that is built from the shipped templates."""

    flags = (
        flag_row(1, "ALP-S01-01-02", "ALP-S01-02-01"),
        flag_row(2, "ALP-S01-01-03", "ALP-S02-01"),
        flag_row(3, "ALP-S01-01-01", "follow-up plan Beta"),
    )
    keep_carried_forward = False

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.planwise = self.root / "planwise"
        self.plans = self.planwise / "Plans"
        self.config = self.planwise / "config.yaml"
        self.planwise.mkdir()
        self.config.write_bytes(CONFIG_YAML_FIXTURE)
        self.build_plan()

    def build_plan(self):
        plan = self.plans / "Alpha"
        self.sprint1 = plan / "Sprint-01-Build"
        self.sprint2 = plan / "Sprint-02-Later"
        self.session1 = self.sprint1 / "Session-01-Core"
        self.session2 = self.sprint1 / "Session-02-Next"
        for folder in (self.session1, self.session2, self.sprint2):
            folder.mkdir(parents=True)

        master = fill(template_body("master-plan.md"), "01")
        master = master.replace(
            "| Sprint-01 | Session-01-{Name} | ⏳ NOT STARTED | - | - |",
            "| Sprint-01 | Session-01-Core | ⏳ NOT STARTED | - | - |\n| Sprint-01 | Session-02-Next | ⏳ NOT STARTED | - | - |",
        )
        if not self.keep_carried_forward:
            master = strip_section(master, "Carried-Forward Coordination Flags")
        self.master = plan / "ALP-Master-Plan.md"
        self.write_crlf(self.master, master)

        sprint = template_body("sprint-plan.md")
        sprint1_text = fill(sprint, "01")
        sprint2_text = fill(sprint, "02")
        if not self.keep_carried_forward:
            sprint1_text = strip_section(sprint1_text, "Carried-Forward Coordination Flags")
            sprint2_text = strip_section(sprint2_text, "Carried-Forward Coordination Flags")
        self.sprint_plan1 = self.sprint1 / "ALP-S01-Sprint-Plan.md"
        self.sprint_plan2 = self.sprint2 / "ALP-S02-Sprint-Plan.md"
        self.sprint_plan1.write_text(sprint1_text, encoding="utf-8", newline="\n")
        self.sprint_plan2.write_text(sprint2_text, encoding="utf-8", newline="\n")

        orchestration = template_body("orchestration.md")
        self.orch1 = self.session1 / "ALP-S01-01-Orchestration.md"
        self.orch2 = self.session2 / "ALP-S01-02-Orchestration.md"
        for path, session in ((self.orch1, "01"), (self.orch2, "02")):
            text = strip_section(fill(orchestration, "01", session), "Pre-Known Cross-Task Coordination Flags")
            path.write_text(text, encoding="utf-8", newline="\n")

        self.recovery = self.session1 / "ALP-S01-01-Recovery.md"
        self.write_recovery(self.flags)

    def write_crlf(self, path: Path, text: str):
        path.write_bytes(text.replace("\n", "\r\n").encode("utf-8"))

    def write_recovery(self, rows):
        text = fill(template_body("recovery.md"), "01")
        self.assertIn(FLAG_TABLE_HEAD, text)
        head = FLAG_TABLE_HEAD.split("\n")[0]
        text = text.replace(FLAG_TABLE_HEAD, head + "\n" + "\n".join(rows), 1)
        self.recovery.write_text(text, encoding="utf-8", newline="\n")

    def snapshot(self) -> dict[Path, bytes]:
        return {p: p.read_bytes() for p in sorted(self.plans.rglob("*")) if p.is_file()}

    def run_main(self, *args: str):
        return self.run_argv("--session", SESSION, *args)

    def run_argv(self, *args: str):
        """One run that names no session itself, so a case can pass `--orchestration` instead."""
        argv = ["closeout_session.py", "--config", str(self.config), "--date", TODAY, *args]
        old_argv = sys.argv
        sys.argv = argv
        out = io.StringIO()
        try:
            with contextlib.redirect_stdout(out):
                code = main()
        finally:
            sys.argv = old_argv
        return code, out.getvalue()

    def apply(self, *args: str):
        return self.run_main("--apply", "--sprint-status", "IN_PROGRESS", "--master-status", "IN_PROGRESS", *args)

    def text(self, path: Path) -> str:
        return path.read_bytes().decode("utf-8").replace("\r\n", "\n")

    def status(self, path: Path, label: str = "Status") -> str:
        match = re.search(rf"^\*\*{label}:\*\*[ \t]*(\S+)", self.text(path), re.MULTILINE)
        self.assertIsNotNone(match, f"{path.name} has no {label} line")
        return match.group(1)


class TestHelp(CloseoutFixture):
    def test_help_names_the_flags_and_says_a_dry_run_writes_nothing(self):
        out = io.StringIO()
        old_argv = sys.argv
        sys.argv = ["closeout_session.py", "--help"]
        try:
            with contextlib.redirect_stdout(out), self.assertRaises(SystemExit) as raised:
                main()
        finally:
            sys.argv = old_argv
        self.assertEqual(raised.exception.code, 0)
        text = " ".join(out.getvalue().split())
        for flag in ("--config", "--session", "--orchestration PATH", "--apply"):
            self.assertIn(flag, text)
        self.assertIn("writes nothing", text)


class TestDryRun(CloseoutFixture):
    def test_dry_run_leaves_every_fixture_byte_unchanged(self):
        before = self.snapshot()
        code, out = self.run_main("--sprint-status", "IN_PROGRESS", "--master-status", "IN_PROGRESS")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.snapshot(), before)
        self.assertIn("would change", out)
        self.assertNotIn("changed: 0", out)


class TestApply(CloseoutFixture):
    def test_apply_writes_every_surface(self):
        code, out = self.apply()
        self.assertEqual(code, 0, out)
        self.assertEqual(self.status(self.recovery, "Session Status"), "COMPLETE")
        self.assertEqual(self.status(self.orch1), "COMPLETE")
        self.assertEqual(self.status(self.sprint_plan1), "IN_PROGRESS")
        self.assertEqual(self.status(self.master), "IN_PROGRESS")

        master = self.text(self.master)
        self.assertIn(
            f"| Sprint-01 | Session-01-Core | ✅ COMPLETE | `Sprint-01-Build/Session-01-Core/Outputs/{SESSION}-Summary.md` | {TODAY} |",
            master,
        )
        self.assertIn("| Sprint-01 | Session-02-Next | ⏳ NOT STARTED | - | - |", master)

    def test_a_flag_for_a_scaffolded_session_lands_in_its_orchestration_file(self):
        self.apply()
        text = self.text(self.orch2)
        self.assertIn("## Pre-Known Cross-Task Coordination Flags", text)
        self.assertEqual(text.count(f"### From {SESSION} — recorded {TODAY}"), 1)
        self.assertIn("| 1 | ALP-S01-01-02 | ALP-S01-02-01 | Keep the order. | Route it first. | pending |", text)
        self.assertNotIn("ALP-S01-01-03", text)
        self.assertNotIn("follow-up plan Beta", text)

    def test_a_flag_for_an_unscaffolded_session_lands_in_its_sprint_plan(self):
        self.apply()
        text = self.text(self.sprint_plan2)
        self.assertIn("## Carried-Forward Coordination Flags", text)
        self.assertIn("| 2 | ALP-S01-01-03 | ALP-S02-01 | Keep the order. | Route it first. |", text)

    def test_a_flag_for_a_follow_up_plan_lands_in_the_master_plan(self):
        self.apply()
        text = self.text(self.master)
        self.assertIn("## Carried-Forward Coordination Flags", text)
        self.assertIn("| 3 | ALP-S01-01-01 | follow-up plan Beta | Keep the order. | Route it first. |", text)

    def test_the_report_names_each_flags_destination(self):
        _, out = self.apply()
        self.assertIn("flag 1 -> ", out)
        self.assertIn("ALP-S01-02-Orchestration.md", out)
        self.assertIn("ALP-S02-Sprint-Plan.md", out)
        self.assertIn("ALP-Master-Plan.md", out)

    def test_the_tracking_row_is_one_the_prior_outputs_guard_reads(self):
        complete_dirs, uncovered = resolve_complete_outputs_dirs(self.plans)
        self.assertEqual((len(complete_dirs), uncovered), (0, 0))
        self.apply()
        complete_dirs, uncovered = resolve_complete_outputs_dirs(self.plans)
        self.assertEqual(uncovered, 0)
        self.assertEqual(list(complete_dirs), [(self.session1 / "Outputs").resolve()])


class TestMetaPlan(CloseoutFixture):
    """A Meta plan names its Master Plan and sprint plans with META. Its session files keep the plain id.

    The fixture is the Alpha plan above, moved under `Plans/Meta-ALP/`. Each file's path and text go
    through `plan_build.meta_tree`, the producer of the Meta names, and its line endings are kept.
    """

    def build_plan(self):
        super().build_plan()
        old, new = self.plans / "Alpha", self.plans / "Meta-ALP"

        def meta_file(path: Path, text: str = "") -> tuple[Path, str]:
            rel = path.relative_to(old).as_posix()
            tree = plan_build.meta_tree({rel: text}, "ALP")
            tree.pop("Outputs/.gitkeep")
            self.assertEqual(len(tree), 1, tree)
            (renamed, rewritten), = tree.items()
            return new / renamed, rewritten

        files = sorted(p for p in old.rglob("*") if p.is_file())
        for path in files:
            target, rewritten = meta_file(path, path.read_bytes().decode("utf-8"))
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(rewritten.encode("utf-8"))
        shutil.rmtree(old)
        for attribute in ("master", "sprint_plan1", "sprint_plan2", "recovery", "orch1", "orch2"):
            setattr(self, attribute, meta_file(getattr(self, attribute))[0])
        for attribute in ("sprint1", "sprint2", "session1", "session2"):
            setattr(self, attribute, new / getattr(self, attribute).relative_to(old))

    def test_the_fixture_carries_the_producers_meta_names(self):
        self.assertEqual(self.master.name, "ALP-META-Master-Plan.md")
        self.assertEqual(self.sprint_plan1.name, "ALP-META-S01-Sprint-Plan.md")
        self.assertEqual(self.sprint_plan2.name, "ALP-META-S02-Sprint-Plan.md")
        self.assertEqual(self.recovery.name, "ALP-S01-01-Recovery.md")
        self.assertTrue(all(p.is_file() for p in (self.master, self.sprint_plan1, self.sprint_plan2, self.recovery)))
        moved = "\n".join(self.text(p) for p in (self.master, self.sprint_plan1, self.orch1))
        self.assertIn("ALP-META-Master-Plan.md", self.text(self.orch1))
        self.assertNotIn("ALP-Master-Plan", moved)
        self.assertNotRegex(moved, r"ALP-S\d{2}-Sprint-Plan")

    def test_sprint_status_reaches_the_meta_sprint_plan(self):
        code, out = self.apply()
        self.assertEqual(code, 0, out)
        self.assertEqual(self.status(self.sprint_plan1), "IN_PROGRESS")
        self.assertEqual(self.status(self.master), "IN_PROGRESS")

    def test_a_flag_for_an_unscaffolded_session_lands_in_the_meta_sprint_plan(self):
        code, out = self.apply()
        self.assertEqual(code, 0, out)
        text = self.text(self.sprint_plan2)
        self.assertIn("## Carried-Forward Coordination Flags", text)
        self.assertIn("| 2 | ALP-S01-01-03 | ALP-S02-01 | Keep the order. | Route it first. |", text)

    def test_a_plain_and_a_meta_sprint_plan_for_one_sprint_are_refused_with_nothing_written(self):
        twin = self.sprint_plan2.with_name("ALP-S02-Sprint-Plan.md")
        twin.write_bytes(self.sprint_plan2.read_bytes())
        before = self.snapshot()
        code, out = self.apply()
        self.assertEqual(code, 1, out)
        self.assertIn("2 files named ALP-S02-Sprint-Plan.md or ALP-META-S02-Sprint-Plan.md -- resolve by hand", out)
        self.assertEqual(self.snapshot(), before)


class TestIdempotent(CloseoutFixture):
    def test_a_second_apply_reports_zero_changes_and_leaves_identical_bytes(self):
        self.apply()
        after_first = self.snapshot()
        code, out = self.apply()
        self.assertEqual(code, 0, out)
        self.assertEqual(self.snapshot(), after_first)
        self.assertIn("changed: 0", out)

    def test_a_later_flag_adds_only_its_own_row_to_the_existing_block(self):
        self.apply()
        self.write_recovery((*self.flags, flag_row(4, "ALP-S01-01-02", "ALP-S01-02-02", "A second hand-off.")))
        code, out = self.apply()
        self.assertEqual(code, 0, out)
        text = self.text(self.orch2)
        self.assertEqual(text.count(f"### From {SESSION} — recorded"), 1)
        self.assertEqual(len(re.findall(r"^\| \d+ \| ALP-S01-01-02 \|", text, re.MULTILINE)), 2)
        self.assertIn("| 4 | ALP-S01-01-02 | ALP-S01-02-02 | A second hand-off. | Route it first. | pending |", text)


class TestLineEndings(CloseoutFixture):
    def test_the_crlf_master_plan_reads_zero_bare_lf_after_apply(self):
        self.apply()
        data = self.master.read_bytes()
        crlf = data.count(b"\r\n")
        self.assertGreater(crlf, 0)
        self.assertEqual(data.count(b"\n") - crlf, 0)

    def test_an_lf_file_stays_lf(self):
        self.apply()
        self.assertEqual(self.orch2.read_bytes().count(b"\r"), 0)


class TestRefusals(CloseoutFixture):
    def assert_refused_and_untouched(self, *args: str):
        before = self.snapshot()
        code, out = self.run_main("--apply", *args)
        self.assertEqual(code, 1, out)
        self.assertEqual(self.snapshot(), before, "a refused run must write nothing")
        return out

    def test_a_status_outside_the_vocabulary_exits_nonzero_with_nothing_written(self):
        out = self.assert_refused_and_untouched("--sprint-status", "DONE")
        self.assertIn("plan_statuses", out)

    def test_a_master_status_outside_the_vocabulary_is_refused_too(self):
        self.assert_refused_and_untouched("--master-status", "FINISHED")

    def test_an_unmatched_tracking_row_exits_1_with_nothing_written(self):
        text = self.text(self.master).replace("| Sprint-01 | Session-01-Core |", "| Sprint-09 | Session-01-Core |")
        self.write_crlf(self.master, text)
        out = self.assert_refused_and_untouched()
        self.assertIn("no Session Completion Tracking row", out)

    def test_an_unresolvable_downstream_consumer_exits_1_with_nothing_written(self):
        self.write_recovery((*self.flags, flag_row(4, "ALP-S01-01-02", "somebody")))
        out = self.assert_refused_and_untouched()
        self.assertIn("somebody", out)

    def test_a_consumer_session_with_no_orchestration_and_no_sprint_plan_is_refused(self):
        self.write_recovery((flag_row(1, "ALP-S01-01-02", "ALP-S07-01"),))
        self.assert_refused_and_untouched()

    def test_a_sprint_consumer_whose_sessions_are_scaffolded_is_refused(self):
        self.write_recovery((flag_row(1, "ALP-S01-01-02", "ALP-S01"),))
        out = self.assert_refused_and_untouched()
        self.assertIn("name the session", out)

    def test_a_duplicate_flag_id_is_refused(self):
        self.write_recovery((*self.flags, flag_row(2, "ALP-S01-01-03", "ALP-S02-01")))
        out = self.assert_refused_and_untouched()
        self.assertIn("duplicate", out)

    def test_an_older_list_shaped_block_for_the_same_session_is_refused_not_duplicated(self):
        older = (
            "## Pre-Known Cross-Task Coordination Flags\n\n"
            f"### From {SESSION} (Core) — recorded 2026-10-13\n\n"
            "1. **A hand-written entry.** Consumers: ALP-S01-02-01.\n\n---\n\n"
        )
        text = self.text(self.orch2).replace("## Post-Session Checklist", older + "## Post-Session Checklist", 1)
        self.orch2.write_text(text, encoding="utf-8", newline="\n")
        out = self.assert_refused_and_untouched()
        self.assertIn("no table to append to", out)

    def test_a_missing_recovery_file_is_refused(self):
        self.recovery.unlink()
        code, out = self.run_main("--apply")
        self.assertEqual(code, 1, out)
        self.assertIn("ALP-S01-01-Recovery.md", out)


class TestNoFlags(CloseoutFixture):
    flags = ()

    def test_the_empty_template_flag_table_leaves_every_flag_file_alone(self):
        text = fill(template_body("recovery.md"), "01")
        self.recovery.write_text(text, encoding="utf-8", newline="\n")
        before = self.snapshot()
        code, out = self.apply()
        self.assertEqual(code, 0, out)
        after = self.snapshot()
        for path in (self.orch2, self.sprint_plan2):
            self.assertEqual(after[path], before[path])
        self.assertNotIn("Carried-Forward", self.text(self.master))


class TestExistingSectionIsKept(CloseoutFixture):
    keep_carried_forward = True

    def test_a_block_is_added_beside_the_template_example_block(self):
        code, out = self.apply()
        self.assertEqual(code, 0, out)
        text = self.text(self.sprint_plan2)
        self.assertEqual(text.count("## Carried-Forward Coordination Flags"), 1)
        self.assertIn("### From {source-session-id} — recorded {date}", text)
        self.assertEqual(text.count(f"### From {SESSION} — recorded {TODAY}"), 1)
        again, out = self.apply()
        self.assertEqual((again, self.text(self.sprint_plan2)), (0, text), out)


class TestStaleAwaitingNoteDropped(CloseoutFixture):
    """A Status line left at `IN_PROGRESS — awaiting {user action}` must not read `COMPLETE — awaiting ...`
    after the writer sets COMPLETE. The writer drops the note and names it in its report."""

    NOTE = "— awaiting the matrix sheet"

    def put_awaiting_note(self, path: Path, label: str = "Status"):
        text = path.read_bytes().decode("utf-8")
        newline = "\r\n" if "\r\n" in text else "\n"
        line = f"**{label}:** IN_PROGRESS {self.NOTE}"
        text, count = re.subn(rf"^\*\*{label}:\*\*[^\r\n]*", line, text, count=1, flags=re.MULTILINE)
        self.assertEqual(count, 1, f"{path.name} has no {label} line")
        path.write_bytes(text.replace("\r\n", "\n").replace("\n", newline).encode("utf-8"))

    def test_the_orchestration_status_drops_the_note_and_the_report_names_it(self):
        self.put_awaiting_note(self.orch1)

        code, out = self.apply()

        self.assertEqual(code, 0, out)
        text = self.text(self.orch1)
        self.assertIn("**Status:** COMPLETE\n", text)
        self.assertNotIn("awaiting the matrix sheet", text)
        self.assertIn(f"dropped stale note: '{self.NOTE}'", out)

    def test_the_recovery_session_status_drops_the_note_too(self):
        self.put_awaiting_note(self.recovery, "Session Status")

        code, out = self.apply()

        self.assertEqual(code, 0, out)
        text = self.text(self.recovery)
        self.assertIn("**Session Status:** COMPLETE\n", text)
        self.assertNotIn("awaiting the matrix sheet", text)
        self.assertIn(f"dropped stale note: '{self.NOTE}'", out)

    def test_a_sprint_plan_moved_to_complete_drops_the_note(self):
        self.put_awaiting_note(self.sprint_plan1)

        code, out = self.run_main("--apply", "--sprint-status", "COMPLETE")

        self.assertEqual(code, 0, out)
        text = self.text(self.sprint_plan1)
        self.assertIn("**Status:** COMPLETE\n", text)
        self.assertNotIn("awaiting the matrix sheet", text)
        self.assertIn(f"dropped stale note: '{self.NOTE}'", out)

    def test_a_master_status_that_does_not_move_keeps_its_note(self):
        self.put_awaiting_note(self.master)

        code, out = self.apply()

        self.assertEqual(code, 0, out)
        self.assertIn(f"**Status:** IN_PROGRESS {self.NOTE}\n", self.text(self.master))
        self.assertIn("ALP-Master-Plan.md Status: unchanged", out)

    def test_a_crlf_master_keeps_its_note_when_the_target_is_not_complete(self):
        self.put_awaiting_note(self.master)

        code, out = self.run_main("--apply", "--master-status", "BLOCKED")

        self.assertEqual(code, 0, out)
        raw = self.master.read_bytes()
        self.assertIn(f"**Status:** BLOCKED {self.NOTE}\r\n".encode(), raw)
        self.assertEqual(raw.count(b"\n"), raw.count(b"\r\n"))

    def test_a_crlf_master_drops_the_note_and_keeps_its_line_endings(self):
        self.put_awaiting_note(self.master)

        code, out = self.run_main("--apply", "--master-status", "COMPLETE")

        self.assertEqual(code, 0, out)
        raw = self.master.read_bytes()
        self.assertIn(b"**Status:** COMPLETE\r\n", raw)
        self.assertNotIn(b"awaiting the matrix sheet", raw)
        self.assertEqual(raw.count(b"\n"), raw.count(b"\r\n"))


class TestPlanBuildStagingIgnored(CloseoutFixture):
    """The plan builder leaves tracked copies under `Plans/Plan-Build/`. They are never plan files."""

    def stage(self) -> dict[Path, bytes]:
        staging = self.plans / "Plan-Build" / "Alpha-S01" / "staging"
        shutil.copytree(self.session1, staging / self.session1.name)
        shutil.copy2(self.orch2, staging / self.orch2.name)
        shutil.copy2(self.sprint_plan2, staging / self.sprint_plan2.name)
        # A staged session of a sprint that the plan has not scaffolded yet.
        shutil.copy2(self.orch2, staging / "ALP-S02-01-Orchestration.md")
        return {p: p.read_bytes() for p in sorted(staging.rglob("*")) if p.is_file()}

    def test_staging_copies_are_neither_read_nor_written(self):
        staged = self.stage()
        code, out = self.apply()
        self.assertEqual(code, 0, out)
        self.assertIn("| 1 | ALP-S01-01-02 |", self.text(self.orch2))
        self.assertIn("| 2 | ALP-S01-01-03 |", self.text(self.sprint_plan2))
        self.assertEqual({p: p.read_bytes() for p in staged}, staged)


class TestOrchestrationOption(CloseoutFixture):
    """A Meta plan and its Exec plan share one abbreviation, so both hold a session `ALP-S01-01`."""

    def setUp(self):
        super().setUp()
        self.twin = self.plans / "AlphaExec"
        shutil.copytree(self.plans / "Alpha", self.twin)

    def test_the_bare_id_is_refused_and_the_refusal_names_the_option(self):
        before = self.snapshot()
        code, out = self.apply()
        self.assertEqual(code, 1, out)
        self.assertIn("pass --orchestration", out)
        self.assertEqual(self.snapshot(), before)

    def test_the_orchestration_file_scopes_every_write_to_its_plan(self):
        before = self.snapshot()
        code, out = self.run_argv("--orchestration", str(self.orch1), "--apply")
        self.assertEqual(code, 0, out)
        changed = [path for path, data in self.snapshot().items() if data != before[path]]
        self.assertTrue(changed)
        self.assertEqual([p for p in changed if not p.is_relative_to(self.plans / "Alpha")], [], out)
        self.assertIn("| 1 | ALP-S01-01-02 |", self.text(self.orch2))
        self.assertEqual(self.status(self.orch1), "COMPLETE")

    def test_a_session_this_plan_has_not_scaffolded_never_resolves_to_the_twin_plan(self):
        twin_session = self.twin / "Sprint-02-Later" / "Session-01-Core"
        twin_session.mkdir(parents=True)
        twin_orch = twin_session / "ALP-S02-01-Orchestration.md"
        shutil.copy2(self.orch2, twin_orch)
        before = twin_orch.read_bytes()
        code, out = self.run_argv("--orchestration", str(self.orch1), "--apply")
        self.assertEqual(code, 0, out)
        self.assertIn("| 2 | ALP-S01-01-03 | ALP-S02-01 |", self.text(self.sprint_plan2))
        self.assertEqual(twin_orch.read_bytes(), before)

    def test_a_path_from_the_project_root_is_accepted(self):
        relative = self.orch1.relative_to(self.root).as_posix()
        code, out = self.run_argv("--orchestration", relative, "--apply")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.status(self.orch1), "COMPLETE")

    def test_a_file_that_is_no_session_orchestration_of_the_plans_folder_is_refused(self):
        staging = self.plans / "Plan-Build" / "staging"
        shutil.copytree(self.session1, staging)
        outside = self.root / self.orch1.name
        shutil.copy2(self.orch1, outside)
        before = self.snapshot()
        for path, words in (
            (self.recovery, "is not a session orchestration file"),
            (self.session1 / "ALP-S01-09-Orchestration.md", "no orchestration file at"),
            (staging / self.orch1.name, "is not a plan file under"),
            (outside, "is not a plan file under"),
        ):
            with self.subTest(path=path.name):
                code, out = self.run_argv("--orchestration", str(path), "--apply")
                self.assertEqual(code, 1, out)
                self.assertIn(words, out)
        self.assertEqual(self.snapshot(), before)

    def test_the_two_ways_to_name_a_session_exclude_each_other(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as both:
            self.run_main("--orchestration", str(self.orch1))
        self.assertEqual(both.exception.code, 2)


class TestShortTrackingLabels(CloseoutFixture):
    """A tracking table whose cells read `S01` and `S01-01`, the form `resolve_next_session` also reads."""

    labels = ("S01", "S01-01", "S01-02")

    def build_plan(self):
        super().build_plan()
        sprint, first, second = self.labels
        master = self.text(self.master)
        master = master.replace("| Sprint-01 | Session-01-Core |", f"| {sprint} | {first} |")
        master = master.replace("| Sprint-01 | Session-02-Next |", f"| {sprint} | {second} |")
        self.write_crlf(self.master, master)

    def test_the_existing_row_is_completed_and_the_next_session_sees_it(self):
        code, out = self.apply()
        self.assertEqual(code, 0, out)
        rows = [line for line in self.text(self.master).split("\n") if f"| {self.labels[1]} |" in line]
        self.assertEqual(len(rows), 1, rows)
        self.assertIn("✅ COMPLETE", rows[0])
        lines = resolve_next_session.resolve(self.orch2, self.root)
        self.assertEqual([line for line in lines if line.startswith("Unfinished earlier:")], [], lines)


class TestSpacedTrackingLabels(TestShortTrackingLabels):
    """Hand-written cells read `Sprint 01` and `Session 01`. The writer and the reader both match them."""

    labels = ("Sprint 01", "Session 01", "Session 02")


class TestSprintOverviewCount(CloseoutFixture):
    def set_overview(self, sessions: str, status: str = "⏳ NOT STARTED", sprint: str = "01"):
        master = self.text(self.master)
        row = "| 01 | {SprintName} | {What this sprint delivers} | {count} | ⏳ NOT STARTED |"
        self.assertEqual(master.count(row), 1)
        new = f"| {sprint} | Build | Deliver it | {sessions} | {status} |"
        self.write_crlf(self.master, master.replace(row, new))

    def overview_row(self) -> str:
        return next(line for line in self.text(self.master).split("\n") if "| Build |" in line)

    def test_a_session_with_two_rows_counts_once(self):
        row = "| Sprint-01 | Session-02-Next | ⏳ NOT STARTED | - | - |"
        done = "| Sprint-01 | Session-02-Next | ✅ COMPLETE | - | - |"
        self.write_crlf(self.master, self.text(self.master).replace(row, f"{done}\n{done}"))
        self.set_overview("0 / 2")
        code, out = self.apply()
        self.assertEqual(code, 0, out)
        self.assertIn("| 2 / 2 |", self.overview_row())

    def test_a_count_is_never_lowered_and_the_report_says_why(self):
        self.set_overview("3 / 4")
        code, out = self.apply()
        self.assertEqual(code, 0, out)
        self.assertIn("| 3 / 4 |", self.overview_row())
        self.assertIn("kept 3 / 4: the tracking table shows 1 complete", out)

    def test_a_bold_sprint_cell_is_found(self):
        self.set_overview("0 / 2", sprint="**Sprint-01**")
        code, out = self.apply()
        self.assertEqual(code, 0, out)
        self.assertIn("| 1 / 2 |", self.overview_row())

    def test_a_counted_table_with_no_row_for_the_sprint_is_reported(self):
        self.set_overview("0 / 2", sprint="Build phase")
        code, out = self.apply()
        self.assertEqual(code, 0, out)
        self.assertIn("no row for Sprint-01 -- count not updated", out)

    def test_the_count_follows_the_complete_tracking_rows(self):
        self.set_overview("0 / 2 sessions", "⚠️ 0 / 3 gates")
        code, out = self.apply()
        self.assertEqual(code, 0, out)
        self.assertEqual(self.overview_row(), "| 01 | Build | Deliver it | 1 / 2 sessions | ⚠️ 0 / 3 gates |")
        again, out = self.apply()
        self.assertEqual(again, 0, out)
        self.assertIn("changed: 0 file(s)", out)

    def test_a_plain_total_is_left_alone(self):
        self.set_overview("2")
        code, out = self.apply()
        self.assertEqual(code, 0, out)
        self.assertEqual(self.overview_row(), "| 01 | Build | Deliver it | 2 | ⏳ NOT STARTED |")

    def test_more_complete_rows_than_the_total_is_refused_with_nothing_written(self):
        self.set_overview("0 / 0")
        before = self.snapshot()
        code, out = self.apply()
        self.assertEqual(code, 1, out)
        self.assertIn("exceed its total 0", out)
        self.assertEqual(self.snapshot(), before)


class TestFlagPathsRebased(CloseoutFixture):
    flags = (
        flag_row(1, "ALP-S01-01-02", "follow-up plan Beta", "see [the audit](../ALP-S01-Audit.md#gaps)."),
        flag_row(2, "ALP-S01-01-03", "follow-up plan Beta", "see ../Missing.md."),
        flag_row(3, "ALP-S01-01-01", "ALP-S01-02-01", "see `../ALP-S01-Audit.md`"),
        flag_row(4, "ALP-S01-01-01", "follow-up plan Beta", "see ../ALP-S01-Audit.md:12-20"),
    )

    def test_a_path_is_rebased_to_the_destination_folder(self):
        (self.sprint1 / "ALP-S01-Audit.md").write_text("audit\n", encoding="utf-8")
        code, out = self.apply()
        self.assertEqual(code, 0, out)
        master = self.text(self.master)
        self.assertIn("see [the audit](./Sprint-01-Build/ALP-S01-Audit.md#gaps).", master)
        self.assertIn("see ../Missing.md.", master)
        self.assertIn("see ./Sprint-01-Build/ALP-S01-Audit.md:12-20", master)
        # The sibling session folder sits at the same depth, so this path already resolves.
        self.assertIn("see `../ALP-S01-Audit.md`", self.text(self.orch2))
        self.assertIn(
            "flag 1: rebased ../ALP-S01-Audit.md#gaps -> ./Sprint-01-Build/ALP-S01-Audit.md#gaps", out
        )
        self.assertIn("flag 2: ../Missing.md does not resolve", out)
        self.assertNotIn("flag 3: rebased", out)
        again, out = self.apply()
        self.assertEqual(again, 0, out)
        self.assertIn("changed: 0 file(s)", out)


class TestAFlagIsOneRowWhateverFileExists(CloseoutFixture):
    """The file that a flag names can come and go between two runs of the close."""

    flags = (flag_row(1, "ALP-S01-01-02", "follow-up plan Beta", "see ../Missing.md and [b](../Other.md#x)."),
             flag_row(2, "ALP-S01-01-02", "ALP-S02-01", "run `./tool.sh \\| ../Missing.md:4`"))

    def rows(self):
        texts = [self.text(path) for path in (self.master, self.sprint_plan2)]
        return [line for text in texts for line in text.split("\n") if "ALP-S01-01-02" in line and "Missing.md" in line]

    def run_twice(self, change):
        code, out = self.apply()
        self.assertEqual((code, len(self.rows())), (0, 2), out)
        change()
        code, out = self.apply()
        self.assertEqual((code, len(self.rows())), (0, 2), "\n".join(self.rows()))

    def test_a_file_that_comes_later_adds_no_row(self):
        self.run_twice(lambda: (self.sprint1 / "Missing.md").write_text("x\n", encoding="utf-8"))
        self.assertIn("(as written in ", self.rows()[0])
        self.assertIn("../Missing.md", self.rows()[0])

    def test_a_file_that_goes_adds_no_row(self):
        path = self.sprint1 / "Missing.md"
        path.write_text("x\n", encoding="utf-8")
        self.run_twice(path.unlink)

    def without_lists(self):
        """The rows as a close of an older version wrote them."""
        import re
        for path in (self.master, self.sprint_plan2):
            path.write_text(re.sub(r" \(as written in [^)]*\)", "", self.text(path)), encoding="utf-8")

    def test_an_old_row_beside_a_new_one_is_told(self):
        self.apply()
        self.without_lists()
        code, out = self.apply()
        self.assertEqual((code, len(self.rows())), (0, 4), out)
        self.assertEqual(out.count("with the same words, whose path names no folder"), 2)
        again, out = self.apply()
        self.assertEqual((again, len(self.rows())), (0, 4))
        self.assertNotIn("with the same words", out)

    def test_two_flags_whose_rows_read_alike_both_stay(self):
        """One flag names the file of its own folder, which is absent. The row of the other one reads the same after the re-basing."""
        (self.sprint1 / "x.md").write_text("x\n", encoding="utf-8")
        there, _notes = closeout_session.rebase_paths("see ../Sprint-01-Build/x.md", self.sprint2, self.sprint1)
        self.assertEqual(there, "see ./x.md")
        here, _notes = closeout_session.rebase_paths("see ./x.md", self.sprint2, self.sprint1)
        self.assertFalse(here.same(there, generated=False))
        self.assertTrue(here.same(here, generated=False))
        self.assertTrue(here.same("see ./x.md", generated=True))
        self.assertFalse(here.same("see ./y.md", generated=True))
        self.assertFalse(there.same(here, generated=False))


class TestAnOldRowWithAPathThatNoRebasingWrites(TestAFlagIsOneRowWhateverFileExists):
    """The path goes a way around. So an old row without a list is still the row of this flag."""

    flags = (flag_row(1, "ALP-S01-01-02", "follow-up plan Beta", "see ./../Missing.md and [b](./x/../Other.md#x)."),
             flag_row(2, "ALP-S01-01-02", "ALP-S02-01", "run `./../Missing.md:4`"))

    def test_an_old_row_beside_a_new_one_is_told(self):
        self.apply()
        self.without_lists()
        code, out = self.apply()
        self.assertEqual((code, len(self.rows())), (0, 2), "\n".join([out, *self.rows()]))
        self.assertNotIn("with the same words", out)


class TestEachFormOfAFlagTextArrivesOnce(CloseoutFixture):
    """The words of a flag can look like the words that the close writes, and the files that they name come and go."""

    flags = ()

    def forms(self):
        own, other = self.session1.name, self.session2.name
        below, beside = f"./{self.sprint1.name}/{own}/x.md", f"../{self.sprint1.name}/{own}/x.md"
        return [
            "no path at all",
            "see ./x.md",
            "see ../x.md",
            "see ./x.md.",
            "./x.md",
            "see ./x.md and ./x.md",
            "see ./x.md and ../x.md, then ./x.md",
            "see ./x.md and ./y.md",
            "see ./x.md:4 and ./x.md#part",
            "see [x](./x.md#part).",
            "see `./x.md`",
            "see ./sub/",
            "see ./../x.md",
            "see ./sub/../x.md",
            "see ../../x.md",
            f"see {below}",
            f"see {beside}",
            f"see ./x.md (as written in {own}: ./x.md)",
            f"see {below} (as written in {own}: {below})",
            f"see {beside} (as written in {own}: {beside})",
            f"see ./x.md (as written in {own}: none)",
            f"see ./x.md (as written in {own}: ./x.md) (as written in {own}: ./x.md)",
            f"see ./x.md (as written in {other}: ./x.md)",
            f"see ./x.md (as written in {other}: ./x.md, ../y.md)",
            f"see ./x.md (as written in {other}: ./x.md) and more",
            f"see it (as written in {own}: ./x.md)",
            f"see it (as written in {own}: none)",
            f"see x.md (as written in {own}: x.md)",
            "(as written in",
            "see ./x.md (as written by Rowan)",
            "run `./x.md | ../x.md`",
            "run `a | b` on ./x.md | now",
            "a path with a mark ./x+y(1).md and \\d+ $1 {x}",
            "see ./x.md, ./x.md.bak; ./x",
        ]

    def files(self):
        """The files that the forms name, as they count from the closing session."""
        found = {Path(closeout_session.os.path.normpath(self.session1 / match.group(0).rstrip(".,;:").partition("#")[0].partition(":")[0]))
                 for form in self.forms() for match in closeout_session._RELATIVE_PATH_RE.finditer(form)}
        return sorted(found)

    def put(self, here):
        """Leave the files for whose number `here` is true, and no other one."""
        for k, path in enumerate(self.files()):
            is_folder = path.name == "sub"
            if here(k) and not path.exists():
                path.parent.mkdir(parents=True, exist_ok=True)
                path.mkdir() if is_folder else path.write_text("x\n", encoding="utf-8", newline="\n")
            elif not here(k) and path.exists():
                path.rmdir() if is_folder else path.unlink()

    def test_four_closes_give_one_row_for_each_form(self):
        forms = self.forms()
        self.assertGreaterEqual(len(forms), 25)
        for consumer, target in (("follow-up plan Beta", self.master), ("ALP-S02-01", self.sprint_plan2), ("ALP-S01-02-01", self.orch2)):
            self.write_recovery([flag_row(n, "ALP-S01-01-02", consumer, form.replace("|", "\\|")) for n, form in enumerate(forms, 1)])
            for start in (True, False):
                before = target.read_bytes()
                for close, here in enumerate((start, not start, not start, start), 1):
                    self.put(lambda _k, here=here: here)
                    code, out = self.apply()
                    self.assertEqual(code, 0, out)
                    rows = [split_row_cells(line)[0] for line in self.text(target).split("\n") if "| ALP-S01-01-02 |" in line]
                    self.assertEqual(rows, [str(n) for n in range(1, len(forms) + 1)], (consumer, start, close))
                    self.assertNotIn("with the same words", out)
                target.write_bytes(before)

    def test_two_different_flags_under_one_number_give_two_rows(self):
        """The number is the same, so only the words tell the flags apart. Two spellings of one path say the same, such as `./x.md` and `./sub/../x.md`."""
        def meaning(form):
            return closeout_session._RELATIVE_PATH_RE.sub(lambda m: closeout_session.os.path.normpath(m.group(0)).replace("\\", "/"), form)

        cells = {}
        for name, here in (("none", lambda _k: False), ("all", lambda _k: True), ("even", lambda k: k % 2 == 0), ("odd", lambda k: k % 2 == 1)):
            self.put(here)
            for target in (self.master, self.sprint_plan2, self.orch2):
                for form in self.forms():
                    cells.setdefault(target, []).append((form, closeout_session.rebase_paths(form, self.session1, target.parent)[0], name))
        for target, written in cells.items():
            for form, cell, state in written:
                for other, held, before in written:
                    if form == other or meaning(form) != meaning(other):
                        self.assertEqual(cell.same(str(held), generated=False), form == other, (target.name, form, state, other, before, str(held)))


class TestFlagBlockKeepsTheFileFooter(unittest.TestCase):
    """A rendered file ends with its footer. A flag section or row never lands below it."""

    FOOTER = "---\n\n**Next Step:** Execute Task 1\n"

    def setUp(self):
        files = scaffold_plan.render_all(make_spec(), TEMPLATES)[0]
        rel = next(key for key in files if key.endswith("-Orchestration.md"))
        patterns = scaffold_plan.template_heading_sets(TEMPLATES)["orchestration"][0]
        # the anchor heading is gone, as an orchestration built with `omit_sections` reads
        self.text = plan_build.omit_section(files[rel], "Post-Session Checklist", patterns)
        self.assertTrue(self.text.endswith(self.FOOTER), self.text[-200:])

    def add(self, text, source, number):
        heading, columns, before, intro = closeout_session._BLOCK_SHAPES["orchestration"]
        row = [str(number), "ALP-S01-01-02", "ALP-S01-02-01", "Keep the order.", "Route it first.", "pending"]
        return closeout_session.upsert_flag_block(
            text, heading, columns, source, TODAY, [row], before=before, intro=intro,
        )

    def test_a_new_section_lands_above_the_footer(self):
        out, added = self.add(self.text, SESSION, 1)
        self.assertEqual(added, 1)
        self.assertIn("## Pre-Known Cross-Task Coordination Flags", out)
        self.assertTrue(out.endswith("| pending |\n\n" + self.FOOTER), out[-300:])
        self.assertEqual(out.count("**Next Step:**"), 1)

    def test_a_later_block_of_the_last_section_lands_above_the_footer(self):
        first, _ = self.add(self.text, SESSION, 1)
        out, added = self.add(first, "ALP-S01-02", 2)
        self.assertEqual(added, 1)
        self.assertLess(out.index(f"### From {SESSION} "), out.index("### From ALP-S01-02 "))
        self.assertTrue(out.endswith("| pending |\n\n" + self.FOOTER), out[-300:])
        self.assertEqual(out.count("**Next Step:**"), 1)

    def test_a_row_already_there_leaves_the_text_unchanged(self):
        first, _ = self.add(self.text, SESSION, 1)
        self.assertEqual(self.add(first, SESSION, 1), (first, 0))

    def generated(self, number, observation, routed=f"\u2705 ROUTED {TODAY} into `ALP-S01-02-01-Opus-Rows.md`", **other):
        """The text with a generated block of the same source session, as the build writes it from the fields."""
        cells = {"source": "ALP-S01-01-02", "consumer": "ALP-S01-02-01", "action": "Route it first.", **other}
        columns = closeout_session._BLOCK_SHAPES["orchestration"][1]
        rows = [closeout_session._row_text([str(number), cells["source"], cells["consumer"], observation, cells["action"], routed])]
        block = "\n".join(["<!-- from: flags -->", f"### From {SESSION} \u2014 recorded {TODAY}", "", *closeout_session._table_lines(columns), *rows,
                           "<!-- /from: flags -->"])
        return self.text.replace(self.FOOTER, f"---\n\n## Pre-Known Cross-Task Coordination Flags\n\n{block}\n\n{self.FOOTER}")

    def test_a_row_goes_below_a_generated_block_of_the_same_session(self):
        text = self.generated(1, "The build wrote this.")
        first, added = self.add(text, SESSION, 1)  # the build counts its rows by itself, so one number can stand for two flags
        self.assertEqual(added, 1)
        end = text.index("<!-- /from: flags -->") + len("<!-- /from: flags -->")
        self.assertEqual(first[:end], text[:end])
        self.assertIn(f"### From {SESSION} ", first[end:])
        second, added = self.add(first, SESSION, 2)
        self.assertEqual((added, second[:end], second.count(f"### From {SESSION} ")), (1, text[:end], 2))
        self.assertTrue(second.endswith("| pending |\n\n" + self.FOOTER), second[-300:])
        self.assertEqual(self.add(second, SESSION, 2), (second, 0))

    def test_a_flag_that_the_generated_block_holds_already_is_not_added(self):
        text = self.generated(1, "Keep the order.")
        self.assertEqual(self.add(text, SESSION, 1), (text, 0))

    def test_a_generated_row_of_another_flag_with_the_same_number_and_words_is_no_delivery(self):
        for other in ({"source": "ALP-S01-02-01"}, {"consumer": "ALP-S01-02-02"}, {"action": "Use 41 and not the old count."}):
            with self.subTest(other=other):
                text = self.generated(1, "Keep the order.", **other)
                out, added = self.add(text, SESSION, 1)
                self.assertEqual(added, 1)
                self.assertIn("| Route it first. | pending |", out[out.index("<!-- /from: flags -->"):])

    def test_a_row_that_no_render_wrote_between_the_comments_is_no_delivery(self):
        """The next render drops such a row, so the flag gets a row of its own below the block."""
        text = self.generated(1, "Keep the order.", routed="pending")
        out, added = self.add(text, SESSION, 1)
        self.assertEqual(added, 1)
        self.assertEqual(out[out.index("<!-- /from: flags -->"):].count("| Keep the order. |"), 1)
        self.assertEqual(self.add(out, SESSION, 1), (out, 0))

    def test_a_flag_with_other_words_under_a_number_of_the_block_is_added(self):
        first, _ = self.add(self.text, SESSION, 1)
        text = first.replace("| Keep the order. |", "| The count is 40. |").replace("| pending |", "| routed by hand |")
        out, added = self.add(text, SESSION, 1)
        self.assertEqual((added, out.count("| The count is 40. |"), out.count("| Keep the order. |")), (1, 1, 1))
        self.assertEqual(self.add(out, SESSION, 1), (out, 0))

    def test_a_pipe_in_a_cell_does_not_hide_a_flag(self):
        heading, columns, before, intro = closeout_session._BLOCK_SHAPES["orchestration"]
        row = ["1", "ALP-S01-01-02", "ALP-S01-02-01", "Keep `a | b`.", "Route it.", "pending"]

        def add(text):
            return closeout_session.upsert_flag_block(text, heading, columns, SESSION, TODAY, [row], before=before, intro=intro)
        first, added = add(self.text)
        self.assertEqual((added, add(first)), (1, (first, 0)))

    def _without_footer_and_divided(self, before_block):
        """The flagged text with its footer gone and `before_block` written above the session's block."""
        first, _ = self.add(self.text, SESSION, 1)
        first = first.removesuffix(self.FOOTER)
        return first.replace(f"### From {SESSION}", before_block + f"\n### From {SESSION}", 1)

    def test_a_block_below_a_hand_written_separator_is_still_seen(self):
        text = self._without_footer_and_divided("---\n")
        self.assertEqual(self.add(text, SESSION, 1), (text, 0))

    def test_a_footer_with_the_colon_outside_the_bold_is_still_a_footer(self):
        footer = self.FOOTER.replace("**Next Step:**", "**Next Step**:")
        out, _ = self.add(self.text.replace(self.FOOTER, footer), SESSION, 1)
        self.assertTrue(out.endswith("| pending |\n\n" + footer), out[-300:])

    def test_a_note_below_a_hand_written_separator_is_not_a_footer(self):
        for note in ("* Note: keep this.", "**Note:** keep this."):
            with self.subTest(note=note):
                text = self.text.removesuffix(self.FOOTER) + f"---\n\n{note}\n"
                out, _ = self.add(text, SESSION, 1)
                self.assertLess(out.index(note), out.index("## Pre-Known"), out[-600:])

    def test_a_block_below_a_stranded_footer_is_still_seen(self):
        text = self._without_footer_and_divided(self.FOOTER)
        self.assertEqual(self.add(text, SESSION, 1), (text, 0))


def test_a_session_in_two_repositories_has_a_commit_row_for_each(tmp_path):
    sample = Sample(tmp_path)
    press = sample.root / "vendor" / "press"
    press.mkdir(parents=True)
    git(press, "init", "-q")
    sample.spec["sprints"][0]["sessions"][0]["tasks"][0]["outputs"].append({"path": "vendor/press/notes.md", "action": "create"})
    text = render_2(sample)[1]["Sprint-01-LedgerCore/Session-01-ReadPath/QZX-S01-01-Recovery.md"]
    lines, rows = closeout_session._section_table(text, "Session Commit Pin")
    assert [split_row_cells(line) for line in lines[rows[0]:rows[1]] if "---" not in line][-2:] == [
        ["the repository of this plan", "-", "not pushed", "-"], ["`vendor/press`", "-", "not pushed", "-"]]


# ---- two folders or two task files for one number

def second_place(run, kind):
    """(the place of the plan, the old one that a new name left beside it)."""
    session = run.task.parent
    first = {"sprint": session.parent, "session": session, "other session": next(session.parent.glob("Session-02-*")), "task": run.task}[kind]
    old = first.with_name(f"{first.name[:10]}-Zebra" if kind != "task" else first.name.replace("-Sonnet-", "-Haiku-"))
    shutil.copy2(first, old) if kind == "task" else shutil.copytree(first, old)
    return first, old


def close(run, *words):
    """(exit code, text) of a close-out of session 01."""
    config = run.root / "planwise" / "config.yaml"
    text = config.read_text(encoding="utf-8")
    if "plan_statuses" not in text:
        config.write_text("plan_statuses:\n- NOT_STARTED\n- IN_PROGRESS\n- COMPLETE\n" + text, encoding="utf-8")
    run.patch.setattr(sys, "argv", ["closeout_session.py", "--config", str(config), "--date", TODAY, *map(str, words)])
    run.capsys.readouterr()
    code = main()
    return code, run.capsys.readouterr().out


def plan_bytes(run):
    return {path: path.read_bytes() for path in run.plan.rglob("*") if path.is_file()}


@pytest.mark.parametrize("apply", [(), ("--apply",)])
@pytest.mark.parametrize("by_path", [False, True])
@pytest.mark.parametrize("kind", ["sprint", "session", "other session", "task"])
def test_a_close_beside_an_old_folder_or_task_file_writes_nothing(run, tmp_path, kind, by_path, apply):
    first, old = second_place(run, kind)
    places = [run.task.parent]
    if by_path and kind in ("sprint", "session"):
        places.append(old if kind == "session" else old / run.task.parent.name)
    before = plan_bytes(run)
    for place in places:
        words = ("--orchestration", place / "QZX-S01-01-Orchestration.md") if by_path else ("--session", "QZX-S01-01")
        code, out = close(run, *words, *apply)
        assert code == 1 and out.startswith("REFUSED: ") and str(first) in out and str(old) in out and "take it out of the plan folder" in out
        assert plan_bytes(run) == before
    old.rename(tmp_path / "taken")
    words = ("--orchestration", run.task.parent / "QZX-S01-01-Orchestration.md") if by_path else ("--session", "QZX-S01-01")
    code, out = close(run, *words, *apply)
    assert code == 0 and ("dry run: nothing written" in out) == (not apply), out
    assert "**Session Status:** COMPLETE" in run.recovery.read_text(encoding="utf-8") or not apply


def test_a_locked_task_file_closes_and_a_locked_folder_is_one_line(run, simulated):
    words = ("--orchestration", run.task.parent / "QZX-S01-01-Orchestration.md")
    real_text, real_list = Path.read_text, Path.iterdir

    def locked_text(path, *args, **kwargs):
        if path.name == run.task.name:
            raise simulated.error(PermissionError("locked"))
        return real_text(path, *args, **kwargs)

    def locked_list(path):
        if path.name == run.task.parent.name:
            raise simulated.error(PermissionError("locked"))
        return real_list(path)

    before = plan_bytes(run)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(Path, "read_text", locked_text)
        code, out = close(run, *words)
        assert code == 0 and "dry run: nothing written" in out, out
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(Path, "iterdir", locked_list)
        code, out = close(run, *words, "--apply")
    assert code == 1 and out.startswith("REFUSED: a folder could not be read: ") and plan_bytes(run) == before, out


@pytest.mark.parametrize("by_path", [False, True])
@pytest.mark.parametrize("kept", ["none", "another session"])
@pytest.mark.parametrize("number", [1, 2])
def test_two_folders_of_version_1_close_as_they_did_before_the_check(run, by_path, kept, number):
    """`kept` says which fields copy the plan still has. The session with the two folders has none."""
    import closeout_session as script
    folder = next(run.task.parent.parent.glob(f"Session-{number:02d}-*"))
    for path in [*(run.plan.rglob("*-Fields.json") if kept == "none" else folder.glob("*-Fields.json"))]:
        path.unlink()
    shutil.copytree(folder, folder.with_name(f"Session-{number:02d}-Zebra"))
    words = ("--orchestration", run.task.parent / "QZX-S01-01-Orchestration.md") if by_path else ("--session", "QZX-S01-01")
    before, seen = plan_bytes(run), []
    for check in (script.check_folders, lambda _plan_dir: None):
        run.patch.setattr(script, "check_folders", check)
        seen.append((*close(run, *words, "--apply"), plan_bytes(run)))
        for path, data in before.items():
            path.write_bytes(data)
    assert seen[0] == seen[1] and "has 2 folders" not in seen[0][1]
    assert (seen[0][0], "2 files named QZX-S01-01-Recovery.md" in seen[0][1]) == ((1, True) if number == 1 and not by_path else (0, False))


if __name__ == "__main__":
    unittest.main()
