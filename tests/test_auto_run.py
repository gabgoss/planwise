#!/usr/bin/env python3
"""Tests for scripts/auto_run.py, the run-state writer of an auto run.

Each test builds a throwaway project in a temp folder: a config.yaml, a plan
folder with a Master Plan and its Orchestration files (the `_PlanTree` shape of
tests/test_resolve_next_session.py), and a backlog folder with a hub index and
item files (the shape of tests/test_backlog_loop.py). The tests drive
`auto_run.main()` with an injected argv and read every state change back from
the run file the script wrote. Loop run files come from `backlog_loop.main()`
or from the loop child that `--boundary` starts, never from hand-typed JSON.

`Path.home()` points at a temp folder for every test, so the allow-rule check
of `--init` never reads the person's own settings file.

Run with:  python -m pytest tests/test_auto_run.py -q
"""

import contextlib
import copy
import hashlib
import io
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import auto_run
import backlog_loop
import backlog_questions
import config_loader
import plan_build
import plan_chain
import plan_decisions
import scaffold_plan
from item_frontmatter import read_item_frontmatter
from item_shape import compute_item_shape
from simulated_error import locked_folder, simulated_errors
from temp_tree import remove_tree

CONFIG_YAML_FIXTURE = """project:
  name: "AutoRunFixtureProject"
  planwise_root: planwise
  plans_dir: Plans
  backlog_dir: Backlog
  index_files:
    backlog: "00-Index-Backlog.md"
"""

# A run that reaches done lands by itself unless the key is off. Every project starts with it off,
# so no test runs git in the pytest working directory. The tests of the key set it by hand.
LAND_KEY_OFF = "  auto_run_land: off\n"

HUB_HEADER = (
    "| ID | Title | Priority | Status | Domain | Created | Blocks | Score | File |\n"
    "|----|-------|----------|--------|--------|---------|--------|-------|------|\n"
)

TABLE_HEAD = (
    "## Session Completion Tracking\n\n"
    "| Sprint | Session | Status | Summary File | Completed |\n"
    "|--------|---------|--------|--------------|-----------|\n"
)

OPEN = "🔄 IN PROGRESS"
NOT_STARTED = "⏳ NOT STARTED"
DONE = "✅ COMPLETE"

# Mirrors the candidate counter of auto_run.py (`_CANDIDATE_LINE_RE`): each
# candidate block opens with a `label:` line, with an optional `- ` and `**`
# around the key. A later handler task may change the shape; update it here
# in the same change.
CANDIDATE_BLOCK = "- **label:** {label}\n  claim: {claim}\n\n"

# Mirrors the fact-sheet reader of auto_run.py (`read_factsheet`): a `LABEL:`
# line opens each block, which carries `DISPOSITION:` and `EVIDENCE:` lines.
FACTSHEET_BLOCK = "LABEL: {label}\nDISPOSITION: {disposition}\nEVIDENCE: {evidence}\n\n"

# The real fact sheet, in the block format that agents/backlog-preflight.md
# section 3 writes: a `### {label or item id}` heading opens each block, and the
# field names and their padding are copied from that format.
PREFLIGHT_FACTSHEET = (
    "### two\n"
    "DISPOSITION:   RESOLVED\n"
    "EVIDENCE:      abc1234 2026-12-01, the helper already returns the id\n"
    "ANCHORS:       scripts/helper.py:find_id -> line 12\n"
    "CRITERIA:      1. find_id returns the id -- MET -- `python -B scripts/helper.py` -> 003\n"
    "SOURCE_PINS:   scripts/helper.py, 40 lines, first `import re`, last `main()`\n"
    "NOTES:         fixed in place by an earlier commit\n"
    "\n"
    "### one\n"
    "DISPOSITION:   HOLDS\n"
    "EVIDENCE:      probe: the helper still miscounts by one\n"
    "ANCHORS:       none\n"
    "CRITERIA:      1. the count is right -- UNMET -- `python -B scripts/helper.py` -> 2\n"
    "SOURCE_PINS:   none\n"
    "NOTES:         none\n"
)

PRE_EXISTING_ITEMS = ("001", "002")
PLAN_ARG = "planwise/Plans/Demo/DEM-Master-Plan.md"
S1 = "DEM-S01-01"
S2 = "DEM-S01-02"


def _run_main(module, argv: list[str]) -> tuple[int, list[str], dict]:
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = module.main(argv)
    text = out.getvalue().strip().splitlines()
    return code, text[:-1], json.loads(text[-1])


class _Project:
    """A throwaway project: a plan with a Master Plan, and a backlog with a hub index."""

    def __init__(self, base: Path):
        self.root = base
        self.inputs = base.parent / f"{base.name}-inputs"
        self.inputs.mkdir()
        self.planwise_dir = base / "planwise"
        self.backlog_dir = self.planwise_dir / "Backlog"
        self.loop_runs_dir = self.backlog_dir / "Backlog-Runs"
        self.plans_dir = self.planwise_dir / "Plans"
        self.runs_dir = self.plans_dir / "Plan-Runs"
        self.plan_dir = self.plans_dir / "Demo"
        self.plan_dir.mkdir(parents=True)
        self.backlog_dir.mkdir(parents=True)
        self.config_path = self.planwise_dir / "config.yaml"
        self.write_config()
        self.index_path =self.backlog_dir / "00-Index-Backlog.md"
        self.hub_rows: list[str] = []
        for item_id in PRE_EXISTING_ITEMS:
            self.file_item(item_id, session="an earlier plan")
        self.rows: list[list[str]] = []
        self.status = "IN_PROGRESS"

    def write_config(self, context: str = LAND_KEY_OFF) -> None:
        """Write config.yaml with one `context:` block; `context` holds its indented key lines."""
        text = CONFIG_YAML_FIXTURE + (f"context:\n{context}" if context else "")
        self.config_path.write_text(text, encoding="utf-8")

    # Plan tree -----------------------------------------------------------

    def master(self, rows: list[tuple[str, str, str]] | None = None, status: str | None = None) -> None:
        if rows is not None:
            self.rows = [list(row) for row in rows]
        if status is not None:
            self.status = status
        body = f"# DEM Master Plan\n\n**Status:** {self.status}\n\n" + TABLE_HEAD + "".join(
            f"| {sprint} | {session} | {state} | - | - |\n" for sprint, session, state in self.rows
        )
        (self.plan_dir / "DEM-Master-Plan.md").write_text(body, encoding="utf-8")

    def set_row(self, index: int, state: str) -> None:
        self.rows[index][2] = state
        self.master()

    def orch(self, sprint: int, session: int) -> Path:
        folder = self.plan_dir / f"Sprint-{sprint:02d}-Phase{sprint}" / f"Session-{session:02d}-Work{session}"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"DEM-S{sprint:02d}-{session:02d}-Orchestration.md"
        path.write_text("# Orchestration\n\n**Status:** NOT_STARTED\n", encoding="utf-8")
        return path

    def two_session_plan(self) -> None:
        self.master([("Sprint-01", "Session-01-Work1", OPEN), ("Sprint-01", "Session-02-Work2", NOT_STARTED)])
        self.orch(1, 1)
        self.orch(1, 2)

    def one_session_plan(self) -> None:
        self.master([("Sprint-01", "Session-01-Work1", OPEN)])
        self.orch(1, 1)

    def next_line(self, sprint: int, session: int) -> str:
        path = self.plan_dir / f"Sprint-{sprint:02d}-Phase{sprint}" / f"Session-{session:02d}-Work{session}" / (
            f"DEM-S{sprint:02d}-{session:02d}-Orchestration.md")
        return f"NEXT: /planwise:planwise run @{path.resolve().relative_to(self.root.resolve()).as_posix()}"

    # Backlog -------------------------------------------------------------

    def write_index(self) -> None:
        self.index_path.write_text(HUB_HEADER + "".join(self.hub_rows), encoding="utf-8")

    def file_item(self, item_id: str, session: str | None, needs_plan: bool = False,
                  questions: tuple[str, ...] | None = None) -> Path:
        """File an item as the backlog author does: an item file plus its hub row.

        Each entry of `questions` becomes one unanswered `### Q<n>.` block in the shape of
        templates/backlog-item.md: an `Options:` line, a `Recommendation:` line holding the entry
        and an empty `Answer:` line. An item with questions reads `refined: false`.
        """
        refined = "false" if questions else "true"
        lines = ["---", f"id: {item_id}", "status: NOT_STARTED", f"refined: {refined}"]
        if needs_plan:
            lines.append("needs_plan: true")
        lines += ["---", "", f"# Item {item_id}", "", "A small, well-bounded change to one helper.", ""]
        if session is not None:
            lines.append(f"**Source:** {session}")
        if questions:
            lines += ["", "## Open Questions", ""]
            for number, recommendation in enumerate(questions, start=1):
                lines += [f"### Q{number}. Keep the helper?", "Options: (A) keep (B) change",
                          f"Recommendation: {recommendation}", "Answer:", ""]
        path = self.backlog_dir / f"{item_id}-INFRA-fixture-item.md"
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        self.hub_rows.append(
            f"| {item_id} | Item {item_id} | High | NOT_STARTED | INFRA | 2026-10-01 |  | 0 | "
            f"[01]({path.name}) |\n"
        )
        self.write_index()
        return path

    def candidates(self, *labels: str) -> Path:
        path = self.inputs / "candidates.md"
        path.write_text("".join(CANDIDATE_BLOCK.format(label=label, claim="a defect") for label in labels),
                        encoding="utf-8")
        return path

    def factsheet(self, *blocks: tuple[str, str, str]) -> Path:
        path = self.inputs / "factsheet.md"
        path.write_text("".join(FACTSHEET_BLOCK.format(label=label, disposition=disposition, evidence=evidence)
                                for label, disposition, evidence in blocks), encoding="utf-8")
        return path

    def git_commit_all(self, *keep_dirty: str) -> None:
        """Commit the project; each `keep_dirty` pathspec (project-relative) stays uncommitted."""
        def git(*args: str) -> None:
            subprocess.run(["git", "-C", str(self.root), *args], check=True, capture_output=True)

        if not (self.root / ".git").exists():
            git("-c", "init.defaultBranch=main", "init", "-q")
        git("add", "-A", "--", ".", *(f":(exclude){path}" for path in keep_dirty))
        git("-c", "user.name=fixture", "-c", "user.email=fixture@example.invalid", "-c", "commit.gpgsign=false",
            "commit", "-q", "--allow-empty", "-m", "fixture")

    # Scripts -------------------------------------------------------------

    def auto(self, *argv: str) -> tuple[int, list[str], dict]:
        return _run_main(auto_run, ["--config", str(self.config_path), *argv])

    def loop(self, *argv: str) -> tuple[int, list[str], dict]:
        return _run_main(backlog_loop, ["--config", str(self.config_path), *argv])

    def finish_loop(self, loop_id: str, outcomes: dict[str, str]) -> None:
        """Work the loop run to its end with the real loop script, one --next and --mark per item."""
        for _ in outcomes:
            code, _lines, payload = self.loop("--next", "--run", loop_id)
            assert code == 0, payload
            code, _lines, payload = self.loop("--mark", "--run", loop_id, "--id", payload["next"],
                                              "--outcome", outcomes[payload["next"]])
            assert code == 0, payload
        code, _lines, payload = self.loop("--end", "--run", loop_id)
        assert code == 0, payload

    def state_path(self, run: str) -> Path:
        return self.runs_dir / f"{run}.json"

    def state(self, run: str) -> dict:
        return json.loads(self.state_path(run).read_text(encoding="utf-8"))

    def run_files(self) -> list[str]:
        return sorted(p.name for p in self.runs_dir.glob("*.json")) if self.runs_dir.is_dir() else []


class _AutoRunBase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="auto_run_test_"))
        self.addCleanup(remove_tree, self.tmp)
        self.home = self.tmp / "home"
        (self.home / ".claude").mkdir(parents=True)
        patcher = mock.patch.object(Path, "home", return_value=self.home)
        patcher.start()
        self.addCleanup(patcher.stop)
        self._count = 0
        self.p = self.new_project()

    def new_project(self) -> _Project:
        self._count += 1
        return _Project(self.tmp / f"project{self._count}")

    def init(self, p: _Project, *extra: str) -> str:
        code, _lines, payload = p.auto("--init", "--plan", PLAN_ARG, *extra)
        self.assertEqual(code, 0, payload)
        return payload["run"]

    def start(self, p: _Project, *extra: str) -> str:
        run = self.init(p, *extra)
        code, _lines, payload = p.auto("--enter", "--run", run)
        self.assertEqual(code, 0, payload)
        return run

    def assert_marker(self, lines: list[str], payload: dict, phase: str) -> None:
        self.assertEqual(lines[-1], auto_run.MARKER_FORMAT.format(
            run=payload["run"], seq=payload["seq"], phase=phase, state=payload["state"]))

    def assert_stopped(self, p: _Project, run: str, result: tuple, literal: str, subcommand: str) -> dict:
        """A stop exits 1, prints the summary and the marker, and leaves a stop record in the file."""
        code, lines, payload = result
        self.assertEqual(code, 1, payload)
        resume = f"/planwise run --auto-resume {run}"
        self.assertEqual(payload["stop"], literal)
        self.assertEqual(payload["resume"], resume)
        self.assertIn(f"Resume: {resume}", lines)
        self.assertTrue(lines[0].startswith(f"STOPPED: {literal}: "), lines)
        self.assert_marker(lines, payload, "stopped")
        state = p.state(run)
        self.assertEqual(state["phase"], "stopped")
        self.assertIsNotNone(state["ended"])
        self.assertEqual(state["stop"]["reason"], literal)
        self.assertEqual(state["stop"]["subcommand"], subcommand)
        self.assertEqual(state["history"][-1]["event"], f"stop:{subcommand}")
        self.assertEqual(state["seq"], len(state["history"]))
        return state


class InitTests(_AutoRunBase):
    def test_init_creates_state_and_prints_marker(self):
        self.p.two_session_plan()
        code, lines, payload = self.p.auto("--init", "--plan", PLAN_ARG, "--max-sessions", "3", "--max-items", "5")
        self.assertEqual(code, 0, payload)
        run = payload["run"]
        self.assertEqual(self.p.run_files(), [f"{run}.json"])
        state = self.p.state(run)
        self.assertEqual(state["schema_version"], 1)
        self.assertEqual(state["plan"], PLAN_ARG)
        self.assertEqual(state["phase"], "run")
        self.assertIsNone(state["ended"])
        self.assertIsNone(state["stop"])
        self.assertEqual(state["caps"], {"max_sessions": 3, "max_items": 5, "source": "--max-sessions"})
        self.assertEqual(state["counters"], {"sessions_closed": 0, "items_filed": 0, "items_closed": 0})
        self.assertEqual(state["current"]["next"], self.p.next_line(1, 1))
        self.assertEqual([row["event"] for row in state["history"]], ["init"])
        self.assertEqual(state["seq"], 1)
        self.assertEqual(payload["next"], self.p.next_line(1, 1))
        self.assertIn(self.p.next_line(1, 1), lines)
        self.assert_marker(lines, payload, "run")

    def test_init_prints_one_line_with_the_land_key(self):
        # An absent key reads on. A typo reads off. A YAML boolean maps to its word.
        cases = (("", "on"), ("  auto_run_land: off\n", "off"), ("  auto_run_land: on\n", "on"),
                 ("  auto_run_land: onn\n", "off"), ("  auto_run_land: false\n", "off"),
                 ("  auto_run_land: [on]\n", "off"))
        for context, word in cases:
            with self.subTest(context=context):
                p = self.new_project()
                p.write_config(context)
                p.two_session_plan()
                code, lines, payload = p.auto("--init", "--plan", PLAN_ARG)
                self.assertEqual(code, 0, payload)
                shown = [line for line in lines if line.startswith("Land at done:")]
                self.assertEqual(shown, [f"Land at done: context.auto_run_land is {word}"])
                self.assertEqual(payload["auto_run_land"], word)

    def test_init_refuses_open_run_for_same_plan(self):
        self.p.two_session_plan()
        run = self.init(self.p)
        code, _lines, payload = self.p.auto("--init", "--plan", PLAN_ARG)
        self.assertEqual(code, 1)
        self.assertEqual(payload["refusal"], "open-run-exists")
        self.assertEqual(payload["run"], run)
        self.assertEqual(payload["resume"], f"/planwise run --auto-resume {run}")
        self.assertEqual(self.p.run_files(), [f"{run}.json"])

    def test_init_refuses_plan_without_open_or_scaffolded_session(self):
        cases = {
            "next-session-unscaffolded": [("Sprint-01", "Session-01-Later", NOT_STARTED)],
            "plan-complete": [("Sprint-01", "Session-01-Work1", DONE)],
        }
        for literal, rows in cases.items():
            with self.subTest(literal=literal):
                p = self.new_project()
                p.master(rows)
                if literal == "plan-complete":
                    p.orch(1, 1)
                code, _lines, payload = p.auto("--init", "--plan", PLAN_ARG)
                self.assertEqual(code, 1)
                self.assertEqual(payload["refusal"], literal)
                self.assertEqual(p.run_files(), [])

    def test_init_allow_rule_warning_follows_settings(self):
        self.p.two_session_plan()
        code, lines, payload = self.p.auto("--init", "--plan", PLAN_ARG)
        self.assertEqual(code, 0)
        self.assertIn(auto_run.ALLOW_RULE_WARNING, lines)
        self.assertIn(auto_run.ALLOW_RULE_WARNING, payload["warnings"])
        for entry in auto_run.BUILD_PLAN_ALLOW_ENTRIES:
            with self.subTest(entry=entry):
                p = self.new_project()
                p.two_session_plan()
                settings = p.root / ".claude" / "settings.json"
                settings.parent.mkdir()
                settings.write_text(json.dumps({"permissions": {"allow": [entry]}}), encoding="utf-8")
                before = settings.read_bytes()
                code, lines, payload = p.auto("--init", "--plan", PLAN_ARG)
                self.assertEqual(code, 0)
                self.assertNotIn(auto_run.ALLOW_RULE_WARNING, lines)
                self.assertIn(settings.as_posix(), payload["settings_read"])
                self.assertEqual(settings.read_bytes(), before)

    def test_init_workflow_rule_warning_follows_settings(self):
        rule = "Workflow(planwise:plan-bodies)"
        # The host's own matching, measured live: the short name and the wildcard do not let the launch through.
        cases = (([], True), ([rule], False), (["Workflow"], False), (["Workflow(*)"], False), (["Bash(ls *)", rule], False),
                 (["Workflow(plan-bodies)"], True), (["Workflow(planwise:*)"], True), ([auto_run.BUILD_PLAN_TOOL], True))
        for name in ("user", "project", "local"):
            for allow, warns in cases:
                with self.subTest(file=name, allow=allow):
                    p = self.new_project()
                    p.two_session_plan()
                    settings = {"user": self.home / ".claude" / "settings.json",
                                "project": p.root / ".claude" / "settings.json",
                                "local": p.root / ".claude" / "settings.local.json"}[name]
                    before = self._write_settings(settings, {"allow": allow})
                    code, lines, payload = p.auto("--init", "--plan", PLAN_ARG)
                    self.assertEqual(code, 0)
                    self.assertEqual(auto_run.WORKFLOW_RULE_WARNING in lines, warns)
                    self.assertEqual(auto_run.WORKFLOW_RULE_WARNING in payload["warnings"], warns)
                    self.assertEqual(auto_run.ALLOW_RULE_WARNING in lines, auto_run.BUILD_PLAN_TOOL not in allow)
                    self.assertEqual(settings.read_bytes(), before)
            # The user file is shared by every project of this test, so it must not outlive its cases.
            (self.home / ".claude" / "settings.json").unlink(missing_ok=True)
        self.assertIn(f'"{rule}"', auto_run.WORKFLOW_RULE_WARNING, "the warning names the rule to add")

    def test_init_names_a_deny_or_ask_rule_that_blocks_the_workflow(self):
        # An allow rule does not help beside one: the host checks deny first, then ask, then allow.
        rule = auto_run.WORKFLOW_ALLOW_RULE
        for name in ("user", "project", "local"):
            for key, entry in (("deny", rule), ("deny", "Workflow"), ("ask", "Workflow(*)"), ("ask", rule)):
                with self.subTest(file=name, key=key, entry=entry):
                    p = self.new_project()
                    p.two_session_plan()
                    settings = {"user": self.home / ".claude" / "settings.json",
                                "project": p.root / ".claude" / "settings.json",
                                "local": p.root / ".claude" / "settings.local.json"}[name]
                    before = self._write_settings(settings, {"allow": ["Workflow"], key: ["Bash(rm *)", entry]})
                    code, lines, payload = p.auto("--init", "--plan", PLAN_ARG)
                    self.assertEqual(code, 0)
                    found = [line for line in lines if line.startswith("WARNING: ") and f"permissions.{key}, " in line]
                    self.assertEqual(found, [auto_run.WORKFLOW_BLOCKED_WARNINGS[key].format(
                        path=settings.as_posix(), entry=entry)])
                    self.assertIn(found[0], payload["warnings"])
                    self.assertNotIn(auto_run.WORKFLOW_RULE_WARNING, payload["warnings"])
                    self.assertEqual(settings.read_bytes(), before)
            (self.home / ".claude" / "settings.json").unlink(missing_ok=True)

    def test_init_prints_only_the_deny_rule_when_both_block(self):
        self.p.two_session_plan()
        self._write_settings(self.home / ".claude" / "settings.json", {"ask": ["Workflow"]})
        self._write_settings(self.p.root / ".claude" / "settings.json", {"deny": ["Workflow"], "allow": "not a list"})
        payload = self.p.auto("--init", "--plan", PLAN_ARG)[2]
        found = [line for line in payload["warnings"] if auto_run.PLAN_BODIES_WORKFLOW in line]
        self.assertEqual(len(found), 1, found)
        self.assertIn("permissions.deny", found[0])

    def test_init_ignores_a_blocking_rule_for_another_tool_or_mode(self):
        for mode, rules in (("workflow", {"deny": ["Workflow(other)", "Bash(*)"]}), ("inline", {"deny": ["Workflow"]})):
            with self.subTest(mode=mode):
                p = self.new_project()
                p.write_config(f"  plan_authoring: {mode}\n")
                p.two_session_plan()
                self._write_settings(p.root / ".claude" / "settings.json", rules)
                payload = p.auto("--init", "--plan", PLAN_ARG)[2]
                self.assertEqual([line for line in payload["warnings"] if "permissions.deny, " in line], [])

    def test_init_workflow_rule_warning_needs_the_workflow_authoring_mode(self):
        for mode, warns in (("workflow", True), ("inline", False), ("delegated", False)):
            with self.subTest(mode=mode):
                p = self.new_project()
                p.write_config(f"  plan_authoring: {mode}\n")
                p.two_session_plan()
                code, _lines, payload = p.auto("--init", "--plan", PLAN_ARG)
                self.assertEqual(code, 0)
                self.assertEqual(auto_run.WORKFLOW_RULE_WARNING in payload["warnings"], warns)

    def test_the_workflow_name_is_the_one_the_hook_and_the_workflow_file_use(self):
        plugin = Path(auto_run.__file__).resolve().parent.parent
        hook = (plugin / "hooks" / "workflow-approval" / "names.ts").read_text(encoding="utf-8")
        self.assertIn(f"PLAN_BODIES_WORKFLOW = '{auto_run.PLAN_BODIES_WORKFLOW}'", hook)
        owner, name = auto_run.PLAN_BODIES_WORKFLOW.split(":")
        self.assertIn(f"name: '{name}'", (plugin / "workflows" / "plan-bodies.js").read_text(encoding="utf-8"))
        manifest = json.loads((plugin / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["name"], owner)

    def test_init_reads_the_two_allow_rules_from_two_files(self):
        self.p.two_session_plan()
        self._write_settings(self.home / ".claude" / "settings.json", {"allow": [auto_run.BUILD_PLAN_TOOL]})
        self._write_settings(self.p.root / ".claude" / "settings.local.json", {"allow": [auto_run.WORKFLOW_ALLOW_RULE]})
        code, _lines, payload = self.p.auto("--init", "--plan", PLAN_ARG)
        self.assertEqual(code, 0)
        self.assertNotIn(auto_run.ALLOW_RULE_WARNING, payload["warnings"])
        self.assertNotIn(auto_run.WORKFLOW_RULE_WARNING, payload["warnings"])
        self.assertEqual(len(payload["settings_read"]), 2)

    # The deny-prompts key is read from the user settings file only. `Path.home()` points at
    # self.home (setUp), and the conftest unsets CLAUDE_CONFIG_DIR, so these cases never read
    # or write the real user settings file.
    def _write_settings(self, path: Path, permissions: dict) -> bytes:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"permissions": permissions}), encoding="utf-8")
        return path.read_bytes()

    def _prompting(self, lines: list[str], payload: dict) -> list[str]:
        """The deny-prompts warning lines; the printed lines and the payload must agree."""
        found = [line for line in lines if auto_run.DENY_PROMPTS_KEY in line]
        self.assertEqual(found, [w for w in payload["warnings"] if auto_run.DENY_PROMPTS_KEY in w])
        return found

    def _warning_for(self, path: Path, model: str = "opus", effort: str = "high") -> str:
        warning = auto_run.PROMPTING_MODE_WARNING.format(path=path.as_posix(), model=model, effort=effort,
                                                         plan=PLAN_ARG)
        self.assertIn(path.as_posix(), warning, "the warning names the settings file it read")
        return warning

    def test_init_prompting_warning_carries_the_launch_settings_of_the_config(self):
        self.p.write_config(LAND_KEY_OFF + "  launch_model: sonnet\n  launch_effort: max\n")
        self.p.two_session_plan()
        code, lines, payload = self.p.auto("--init", "--plan", PLAN_ARG)
        self.assertEqual(code, 0)
        found = self._prompting(lines, payload)
        self.assertEqual(found, [self._warning_for(self.home / ".claude" / "settings.json", "sonnet", "max")])
        self.assertIn("--model sonnet --effort max", found[0])
        self.assertIn(f'"/planwise run @{PLAN_ARG} --auto-run"', found[0])
        self.assertLess(len(found[0].split()), 70, "the warning stays under 70 words")

    def test_init_prompting_warning_uses_the_default_launch_settings(self):
        self.p.two_session_plan()
        code, lines, payload = self.p.auto("--init", "--plan", PLAN_ARG)
        self.assertEqual(code, 0)
        self.assertIn("--model opus --effort high", self._prompting(lines, payload)[0])

    def test_init_prompting_warning_when_user_settings_lack_the_key(self):
        user = self.home / ".claude" / "settings.json"
        before = self._write_settings(user, {"defaultMode": "auto"})
        self.p.two_session_plan()
        code, lines, payload = self.p.auto("--init", "--plan", PLAN_ARG)
        self.assertEqual(code, 0)
        self.assertEqual(self._prompting(lines, payload), [self._warning_for(user)])
        self.assertNotIn("permission_guard", payload)
        self.assertEqual(user.read_bytes(), before)

    def test_init_no_prompting_warning_when_user_settings_set_the_key(self):
        user = self.home / ".claude" / "settings.json"
        before = self._write_settings(user, {"denyInsteadOfPrompting": True})
        self.p.two_session_plan()
        code, lines, payload = self.p.auto("--init", "--plan", PLAN_ARG)
        self.assertEqual(code, 0)
        self.assertEqual(self._prompting(lines, payload), [])
        self.assertIn(user.as_posix(), payload["settings_read"])
        self.assertEqual(user.read_bytes(), before)

    def test_init_prompting_warning_stands_when_only_project_settings_set_the_key(self):
        # A repository cannot set the key, so a project settings file does not count.
        self.p.two_session_plan()
        project = self.p.root / ".claude" / "settings.json"
        before = self._write_settings(project, {"denyInsteadOfPrompting": True})
        code, lines, payload = self.p.auto("--init", "--plan", PLAN_ARG)
        self.assertEqual(code, 0)
        self.assertEqual(self._prompting(lines, payload), [self._warning_for(self.home / ".claude" / "settings.json")])
        self.assertEqual(project.read_bytes(), before)

    def test_init_reads_the_key_from_claude_config_dir(self):
        # CLAUDE_CONFIG_DIR moves the user settings file. The home file lacks the key.
        config_dir = self.tmp / "config-dir"
        user = config_dir / "settings.json"
        before = self._write_settings(user, {"denyInsteadOfPrompting": True})
        self._write_settings(self.home / ".claude" / "settings.json", {"defaultMode": "auto"})
        self.p.two_session_plan()
        with mock.patch.dict("os.environ", {"CLAUDE_CONFIG_DIR": str(config_dir)}):
            code, lines, payload = self.p.auto("--init", "--plan", PLAN_ARG)
        self.assertEqual(code, 0)
        self.assertEqual(self._prompting(lines, payload), [])
        self.assertIn(user.as_posix(), payload["settings_read"])
        self.assertEqual(user.read_bytes(), before)

    def test_init_reads_a_user_settings_file_that_starts_with_a_bom(self):
        # Some editors save JSON with a UTF-8 byte order mark. The file still sets the key.
        user = self.home / ".claude" / "settings.json"
        body = json.dumps({"permissions": {"denyInsteadOfPrompting": True}}).encode("utf-8")
        user.write_bytes(b"\xef\xbb\xbf" + body)
        before = user.read_bytes()
        self.p.two_session_plan()
        code, lines, payload = self.p.auto("--init", "--plan", PLAN_ARG)
        self.assertEqual(code, 0)
        self.assertEqual(self._prompting(lines, payload), [])
        self.assertIn(user.as_posix(), payload["settings_read"])
        self.assertEqual(user.read_bytes(), before)

    # A launch that passes the key with --settings starts a session with no plan-mode tools.
    # --init cannot see that flag, so the handler passes --prompts-denied in its place.
    def _notes(self, lines: list[str], payload: dict) -> list[str]:
        """The NOTE lines; the printed lines and the payload must agree."""
        found = [line for line in lines if line.startswith("NOTE: ")]
        self.assertEqual(found, payload["notes"])
        return found

    def _note_for(self, path: Path) -> str:
        return auto_run.PROMPTS_DENIED_NOTE.format(path=path.as_posix(), model="opus", effort="high",
                                                   plan=PLAN_ARG)

    def test_init_prompts_denied_prints_a_note_in_place_of_the_warning(self):
        user = self.home / ".claude" / "settings.json"
        before = self._write_settings(user, {"defaultMode": "auto"})
        self.p.two_session_plan()
        code, lines, payload = self.p.auto("--init", "--plan", PLAN_ARG, "--prompts-denied")
        self.assertEqual(code, 0)
        self.assertEqual(self._prompting(lines, payload), [])
        note = self._note_for(user)
        self.assertEqual(self._notes(lines, payload), [note])
        self.assertIn(user.as_posix(), note, "the note names the settings file it read")
        self.assertIn(f'"/planwise run @{PLAN_ARG} --auto-run"', note, "the note keeps the launch line")
        self.assertNotIn(note, payload["warnings"])
        self.assertIs(payload["prompts_denied"], True)
        self.assertEqual(user.read_bytes(), before)

    def test_init_without_prompts_denied_keeps_the_warning(self):
        user = self.home / ".claude" / "settings.json"
        self._write_settings(user, {"defaultMode": "auto"})
        self.p.two_session_plan()
        code, lines, payload = self.p.auto("--init", "--plan", PLAN_ARG)
        self.assertEqual(code, 0)
        self.assertEqual(self._prompting(lines, payload), [self._warning_for(user)])
        self.assertEqual(self._notes(lines, payload), [])
        self.assertIs(payload["prompts_denied"], False)

    def test_init_prompts_denied_with_the_key_set_prints_neither_line(self):
        user = self.home / ".claude" / "settings.json"
        self._write_settings(user, {"denyInsteadOfPrompting": True})
        self.p.two_session_plan()
        code, lines, payload = self.p.auto("--init", "--plan", PLAN_ARG, "--prompts-denied")
        self.assertEqual(code, 0)
        self.assertEqual(self._prompting(lines, payload), [])
        self.assertEqual(self._notes(lines, payload), [])
        self.assertIs(payload["prompts_denied"], True)

    def test_init_key_set_without_prompts_denied_prints_neither_line(self):
        user = self.home / ".claude" / "settings.json"
        self._write_settings(user, {"denyInsteadOfPrompting": True})
        self.p.two_session_plan()
        code, lines, payload = self.p.auto("--init", "--plan", PLAN_ARG)
        self.assertEqual(code, 0)
        self.assertEqual(self._prompting(lines, payload), [])
        self.assertEqual(self._notes(lines, payload), [])
        self.assertIs(payload["prompts_denied"], False)

    def test_prompting_warning_no_longer_says_init_cannot_see_the_flag(self):
        self.assertNotIn("cannot see", auto_run.PROMPTING_MODE_WARNING)
        self.assertNotIn(auto_run.DENY_PROMPTS_KEY, auto_run.PROMPTS_DENIED_NOTE)

    def _protected(self, lines: list[str], payload: dict) -> list[str]:
        """The protected-folder warning lines; the printed lines and the payload must agree."""
        found = [line for line in lines if line == auto_run.PROTECTED_FOLDER_WARNING]
        self.assertEqual(found, [w for w in payload["warnings"] if w == auto_run.PROTECTED_FOLDER_WARNING])
        return found

    def test_init_warns_when_the_project_sits_under_a_claude_folder(self):
        # The match ignores case. Each spelling gets its own parent, for a case-insensitive file system.
        for parent, segment in (("a", ".claude"), ("b", ".Claude")):
            with self.subTest(segment=segment):
                (self.tmp / parent / segment / "scratch").mkdir(parents=True)
                p = _Project(self.tmp / parent / segment / "scratch" / "proj")
                p.two_session_plan()
                code, lines, payload = p.auto("--init", "--plan", PLAN_ARG)
                self.assertEqual(code, 0)
                self.assertEqual(self._protected(lines, payload), [auto_run.PROTECTED_FOLDER_WARNING])

    def test_the_host_worktree_layout_is_not_a_protected_folder(self):
        # The host puts a --bg worktree under .claude/worktrees, and edits there succeeded in a live run.
        (self.tmp / "c" / ".claude" / "worktrees").mkdir(parents=True)
        p = _Project(self.tmp / "c" / ".claude" / "worktrees" / "x")
        p.two_session_plan()
        code, lines, payload = p.auto("--init", "--plan", PLAN_ARG)
        self.assertEqual(code, 0)
        self.assertEqual(self._protected(lines, payload), [])
        for raw, expected in (("C:/Users/u/.claude/scratch/p", True), ("C:/Users/u/.claude/x", True),
                              ("C:/Users/u/.claude/worktrees/x", False)):
            with self.subTest(path=raw):
                self.assertEqual(auto_run.in_protected_folder(Path(raw)), expected)

    def test_the_protected_folder_warning_is_not_a_certainty(self):
        self.assertIn("may stop", auto_run.PROTECTED_FOLDER_WARNING)

    def test_an_unusable_launch_model_falls_back_to_the_default(self):
        self.p.write_config(LAND_KEY_OFF + '  launch_model: "claude opus"\n')
        self.p.two_session_plan()
        code, lines, payload = self.p.auto("--init", "--plan", PLAN_ARG)
        self.assertEqual(code, 0)
        self.assertIn("--model opus --effort high", self._prompting(lines, payload)[0])

    def test_init_no_protected_folder_warning_for_a_sibling_name(self):
        (self.tmp / "claude-x").mkdir()
        p = _Project(self.tmp / "claude-x" / "proj")
        p.two_session_plan()
        code, lines, payload = p.auto("--init", "--plan", PLAN_ARG)
        self.assertEqual(code, 0)
        self.assertEqual(self._protected(lines, payload), [])


class EnterAndAdmitTests(_AutoRunBase):
    def test_enter_issues_owner_token_and_snapshot(self):
        self.p.two_session_plan()
        run = self.init(self.p)
        code, lines, payload = self.p.auto("--enter", "--run", run)
        self.assertEqual(code, 0, payload)
        state = self.p.state(run)
        self.assertEqual(state["phase"], "run")
        self.assertEqual(state["current"]["session"], S1)
        self.assertEqual(state["current"]["owner_token"], f"auto-run:{run}")
        self.assertEqual(state["current"]["backlog_snapshot"], list(PRE_EXISTING_ITEMS))
        self.assertTrue(state["current"]["orchestration"].endswith(f"{S1}-Orchestration.md"))
        self.assertEqual(state["sessions"][S1]["attempts"], 1)
        self.assertEqual(state["history"][-1]["event"], "enter")
        self.assertEqual(payload["resume"], False)
        self.assertIn(f"Owner token: auto-run:{run}", lines)

        code, lines, payload = self.p.auto("--enter", "--run", run)
        self.assertEqual(code, 0, payload)
        self.assertEqual(payload["resume"], True)
        # No --boundary closed the first attempt, so the second --enter resumes it.
        self.assertEqual(self.p.state(run)["sessions"][S1]["attempts"], 1)
        self.assertIn("Resume: yes", lines)

    def test_enter_resumes_stopped_run_and_clears_stop(self):
        self.p.two_session_plan()
        run = self.start(self.p)
        self.assertEqual(self.p.auto("--stop", "--run", run, "--reason", "other")[0], 0)
        code, _lines, payload = self.p.auto("--enter", "--run", run)
        self.assertEqual(code, 0, payload)
        state = self.p.state(run)
        self.assertEqual(state["phase"], "run")
        self.assertIsNone(state["stop"])
        self.assertIsNone(state["ended"])

    def test_admit_records_count(self):
        self.p.two_session_plan()
        run = self.start(self.p)
        code, _lines, payload = self.p.auto("--admit", "--run", run, "--count", "3")
        self.assertEqual(code, 0, payload)
        state = self.p.state(run)
        self.assertEqual(state["sessions"][S1]["admitted"], 3)
        self.assertEqual(state["history"][-1]["event"], "admit")
        self.assertEqual(payload["admitted"], 3)

    def test_admit_needs_entered_session(self):
        self.p.two_session_plan()
        run = self.init(self.p)
        before = self.p.state_path(run).read_bytes()
        code, _lines, _payload = self.p.auto("--admit", "--run", run, "--count", "1")
        self.assertEqual(code, 1)
        self.assertEqual(self.p.state_path(run).read_bytes(), before)

    def test_caps_stop_the_run_at_enter_and_admit(self):
        with self.subTest(cap="session cap at --enter"):
            p = self.new_project()
            p.two_session_plan()
            run = self.start(p, "--max-sessions", "1")
            p.set_row(0, DONE)
            self.assertEqual(p.auto("--boundary", "--run", run, "--outcome", "COMPLETE")[0], 0)
            state = self.assert_stopped(p, run, p.auto("--enter", "--run", run), "session-cap-reached", "enter")
            self.assertEqual(list(state["sessions"]), [S1])
        with self.subTest(cap="item cap at --enter"):
            p = self.new_project()
            p.two_session_plan()
            run = self.start(p, "--max-items", "1")
            p.file_item("003", S1, needs_plan=True)
            p.set_row(0, DONE)
            code, _lines, payload = p.auto("--boundary", "--run", run, "--outcome", "COMPLETE",
                                           "--candidates-file", str(p.candidates("one")))
            self.assertEqual(code, 0, payload)
            self.assertEqual(p.state(run)["counters"]["items_filed"], 1)
            self.assert_stopped(p, run, p.auto("--enter", "--run", run), "item-cap-reached", "enter")
        with self.subTest(cap="item cap at --admit"):
            p = self.new_project()
            p.two_session_plan()
            run = self.start(p, "--max-items", "2")
            state = self.assert_stopped(p, run, p.auto("--admit", "--run", run, "--count", "3"),
                                        "item-cap-reached", "admit")
            self.assertEqual(state["sessions"][S1]["admitted"], 0)
        with self.subTest(cap="per-session item cap at --admit"):
            p = self.new_project()
            p.two_session_plan()
            run = self.start(p)
            self.assertEqual(p.auto("--admit", "--run", run, "--count", "1")[0], 0)
            state = self.assert_stopped(p, run, p.auto("--admit", "--run", run, "--count", "8"),
                                        "session-item-cap-reached", "admit")
            self.assertEqual(state["sessions"][S1]["admitted"], 1)


class BoundaryTests(_AutoRunBase):
    def test_boundary_checkpoint_takes_back_attempt(self):
        self.p.two_session_plan()
        run = self.start(self.p)
        code, lines, payload = self.p.auto("--boundary", "--run", run, "--outcome", "CHECKPOINT")
        self.assertEqual(code, 0, payload)
        state = self.p.state(run)
        self.assertEqual(state["sessions"][S1]["attempts"], 0)
        self.assertEqual(state["sessions"][S1]["outcome"], "CHECKPOINT")
        self.assertEqual(state["phase"], "run")
        self.assertEqual(state["counters"]["sessions_closed"], 0)
        self.assert_marker(lines, payload, "run")

    def test_boundary_complete_resolves_next_session(self):
        self.p.two_session_plan()
        run = self.start(self.p)
        self.p.set_row(0, DONE)
        code, lines, payload = self.p.auto("--boundary", "--run", run, "--outcome", "COMPLETE")
        self.assertEqual(code, 0, payload)
        state = self.p.state(run)
        self.assertEqual(state["phase"], "run")
        self.assertEqual(state["counters"]["sessions_closed"], 1)
        self.assertEqual(state["sessions"][S1]["outcome"], "COMPLETE")
        self.assertEqual(state["current"]["next"], self.p.next_line(1, 2))
        self.assertEqual(state["history"][-1]["event"], "boundary")
        self.assertEqual(payload["next"], self.p.next_line(1, 2))
        self.assert_marker(lines, payload, "run")

    def test_boundary_stops_on_plan_complete_or_awaiting_user(self):
        for status in ("AWAITING_USER_REVIEW", "GATE_PENDING"):
            with self.subTest(status=status):
                p = self.new_project()
                p.two_session_plan()
                run = self.start(p)
                p.set_row(0, DONE)
                p.master(status=status)
                self.assert_stopped(p, run, p.auto("--boundary", "--run", run, "--outcome", "COMPLETE"),
                                    "plan-awaiting-user-action", "boundary")
        with self.subTest(status="plan complete"):
            p = self.new_project()
            p.one_session_plan()
            run = self.start(p)
            p.set_row(0, DONE)
            code, lines, payload = p.auto("--boundary", "--run", run, "--outcome", "COMPLETE")
            # The plan-complete stop is a normal end: exit 0, phase done, and a stop record.
            self.assertEqual(code, 0, payload)
            self.assertEqual(payload["next"], "NEXT: none")
            self.assert_marker(lines, payload, "done")
            state = p.state(run)
            self.assertEqual(state["phase"], "done")
            self.assertIsNotNone(state["ended"])
            self.assertEqual(state["stop"]["reason"], "plan-complete")
            self.assertEqual(state["counters"]["sessions_closed"], 1)
            before = p.state_path(run).read_bytes()
            self.assertEqual(p.auto("--enter", "--run", run)[0], 0)
            self.assertEqual(p.auto("--stop", "--run", run, "--reason", "other")[0], 1)
            self.assertEqual(p.state_path(run).read_bytes(), before)

    def test_boundary_next_session_unscaffolded_stops_run(self):
        self.p.master([("Sprint-01", "Session-01-Work1", OPEN), ("Sprint-02", "Session-01-Later", NOT_STARTED)])
        self.p.orch(1, 1)
        run = self.start(self.p)
        self.p.set_row(0, DONE)
        self.assert_stopped(self.p, run, self.p.auto("--boundary", "--run", run, "--outcome", "COMPLETE"),
                            "next-session-unscaffolded", "boundary")

    def test_boundary_and_enter_name_an_open_session_that_mentions_complete(self):
        self.p.two_session_plan()
        run = self.start(self.p)
        self.p.set_row(0, DONE)
        self.p.set_row(1, "PARTIAL (2 of 3 tasks COMPLETE)")
        named = "Counts as open: Sprint-01 Session-02-Work2 (PARTIAL (2 of 3 tasks COMPLETE))"
        for call in (("--boundary", "--outcome", "COMPLETE"), ("--enter",)):
            with self.subTest(call=call[0]):
                code, lines, payload = self.p.auto(*call, "--run", run)
                self.assertEqual(code, 0, payload)
                self.assertIn(named, lines)
        self.assertEqual(self.p.state(run)["current"]["session"], S2)

    def test_boundary_second_incomplete_stops_run(self):
        self.p.two_session_plan()
        run = self.start(self.p)
        code, _lines, payload = self.p.auto("--boundary", "--run", run, "--outcome", "INCOMPLETE")
        self.assertEqual(code, 0, payload)
        state = self.p.state(run)
        self.assertEqual(state["sessions"][S1]["incomplete"], 1)
        self.assertEqual(state["current"]["next"], self.p.next_line(1, 1))
        code, _lines, payload = self.p.auto("--enter", "--run", run)
        self.assertEqual(payload["resume"], True)
        state = self.assert_stopped(self.p, run, self.p.auto("--boundary", "--run", run, "--outcome", "INCOMPLETE"),
                                    "session-incomplete-twice", "boundary")
        self.assertEqual(state["sessions"][S1]["incomplete"], 2)

    def test_boundary_duplicate_of_open_filed_item_stops_run(self):
        self.p.two_session_plan()
        run = self.start(self.p)
        self.p.file_item("003", S1, needs_plan=True)
        self.p.set_row(0, DONE)
        code, _lines, payload = self.p.auto("--boundary", "--run", run, "--outcome", "COMPLETE",
                                            "--candidates-file", str(self.p.candidates("first")))
        self.assertEqual(code, 0, payload)
        self.assertEqual(self.p.auto("--enter", "--run", run)[0], 0)
        facts = self.p.factsheet(("again", "DUPLICATE", "the same defect as open item 003"))
        state = self.assert_stopped(
            self.p, run,
            self.p.auto("--boundary", "--run", run, "--outcome", "COMPLETE",
                        "--candidates-file", str(self.p.candidates("again")), "--factsheet", str(facts)),
            "item-failed-twice", "boundary")
        self.assertEqual(state["items"]["003"]["repeats"], 1)

    def test_boundary_gap_of_the_release_review_that_an_open_item_covers(self):
        """The review, or the user who overturns a decision, names what an open item will do. No fix of that item failed."""
        import release_review

        row = release_review._Row(["3", "need", "MISSING", "-", "-", "a gap"], 3)
        text = "\n".join(release_review._candidate_lines([row], ["", "", "need"], release_review._Places({}, {}), 8, S1))
        label = text.split("- label: ")[1].splitlines()[0]
        for name, expected in ((label, 0), ("the-release-review-gap", 1), ("decision-overturned-D3", 0),
                               ("the-decision-overturned-D3", 1)):
            with self.subTest(name):
                p = self.new_project()
                p.two_session_plan()
                run = self.start(p)
                p.file_item("003", S1, needs_plan=True)
                p.set_row(0, DONE)
                self.assertEqual(p.auto("--boundary", "--run", run, "--outcome", "COMPLETE",
                                        "--candidates-file", str(p.candidates("first")))[0], 0)
                self.assertEqual(p.auto("--enter", "--run", run)[0], 0)
                code, _lines, payload = p.auto(
                    "--boundary", "--run", run, "--outcome", "INCOMPLETE", "--candidates-file", str(p.candidates(name)),
                    "--factsheet", str(p.factsheet((name, "DUPLICATE", "open item 003 covers it"))))
                self.assertEqual(code, expected, payload)
                self.assertEqual(p.state(run)["items"]["003"]["repeats"], expected)
                if expected:
                    self.assertEqual(payload["stop"], "item-failed-twice")
                else:  # and it still counts as retired
                    self.assertEqual(payload["retired"], [name])

    def test_boundary_candidate_count_mismatch_stops_run_and_retries(self):
        self.p.two_session_plan()
        run = self.start(self.p)
        self.p.file_item("003", S1, needs_plan=True)
        self.p.set_row(0, DONE)
        result = self.p.auto("--boundary", "--run", run, "--outcome", "COMPLETE",
                             "--candidates-file", str(self.p.candidates("one", "two")))
        state = self.assert_stopped(self.p, run, result, "candidate-count-mismatch", "boundary")
        self.assertEqual(result[2]["candidates"], 2)
        self.assertEqual(result[2]["filed"], ["003"])
        self.assertEqual(state["counters"]["items_filed"], 0)
        facts = self.p.factsheet(("two", "RESOLVED", "fixed in place"))
        code, _lines, payload = self.p.auto("--boundary", "--run", run, "--outcome", "COMPLETE",
                                            "--candidates-file", str(self.p.candidates("one", "two")),
                                            "--factsheet", str(facts))
        self.assertEqual(code, 0, payload)
        state = self.p.state(run)
        self.assertEqual(state["sessions"][S1]["retired"], ["two"])
        self.assertEqual(state["sessions"][S1]["filed"], ["003"])
        self.assertEqual(state["sessions"][S1]["candidates"], 2)
        self.assertEqual(state["counters"]["items_filed"], 1)

    def test_read_factsheet_reads_the_preflight_heading_form(self):
        facts = self.p.inputs / "preflight.md"
        facts.write_text(PREFLIGHT_FACTSHEET, encoding="utf-8")
        blocks = auto_run.read_factsheet(facts)
        self.assertEqual([(b["LABEL"], b["DISPOSITION"]) for b in blocks], [("two", "RESOLVED"), ("one", "HOLDS")])
        self.assertEqual(blocks[0]["EVIDENCE"], "abc1234 2026-12-01, the helper already returns the id")

    def test_boundary_retires_a_resolved_label_from_the_preflight_heading_form(self):
        self.p.two_session_plan()
        run = self.start(self.p)
        self.p.file_item("003", S1, needs_plan=True)
        self.p.set_row(0, DONE)
        facts = self.p.inputs / "preflight.md"
        facts.write_text(PREFLIGHT_FACTSHEET, encoding="utf-8")
        code, _lines, payload = self.p.auto("--boundary", "--run", run, "--outcome", "COMPLETE",
                                            "--candidates-file", str(self.p.candidates("one", "two")),
                                            "--factsheet", str(facts))
        self.assertEqual(code, 0, payload)
        state = self.p.state(run)
        self.assertEqual(state["sessions"][S1]["retired"], ["two"])
        self.assertEqual(state["sessions"][S1]["filed"], ["003"])

    def test_boundary_filed_item_without_session_stops_run(self):
        self.p.two_session_plan()
        run = self.start(self.p)
        self.p.file_item("003", None, needs_plan=True)
        self.p.set_row(0, DONE)
        result = self.p.auto("--boundary", "--run", run, "--outcome", "COMPLETE",
                             "--candidates-file", str(self.p.candidates("one")))
        self.assert_stopped(self.p, run, result, "filed-item-names-no-session", "boundary")
        self.assertEqual(result[2]["items"], ["003"])

    def test_boundary_loop_start_failure_stops_run_and_retry_counts_once(self):
        self.p.two_session_plan()
        run = self.start(self.p)
        self.p.file_item("003", S1)
        self.p.set_row(0, DONE)
        self.p.index_path.unlink()
        args = ("--boundary", "--run", run, "--outcome", "COMPLETE", "--candidates-file", str(self.p.candidates("one")))
        state = self.assert_stopped(self.p, run, self.p.auto(*args), "loop-start-failed", "boundary")
        self.assertEqual(state["counters"], {"sessions_closed": 1, "items_filed": 1, "items_closed": 0})
        self.p.write_index()
        code, _lines, payload = self.p.auto(*args)
        self.assertEqual(code, 0, payload)
        state = self.p.state(run)
        self.assertEqual(state["phase"], "backlog")
        self.assertEqual(state["counters"], {"sessions_closed": 1, "items_filed": 1, "items_closed": 0})

    def test_boundary_no_eligible_item_keeps_phase_run(self):
        self.p.two_session_plan()
        run = self.start(self.p)
        self.p.file_item("003", S1, needs_plan=True)
        self.p.set_row(0, DONE)
        code, lines, payload = self.p.auto("--boundary", "--run", run, "--outcome", "COMPLETE",
                                           "--candidates-file", str(self.p.candidates("one")))
        self.assertEqual(code, 0, payload)
        self.assertIsNone(payload["loop_run"])
        self.assertTrue(any(auto_run.LOOP_NO_ELIGIBLE in line for line in lines), lines)
        state = self.p.state(run)
        self.assertEqual(state["phase"], "run")
        self.assertIsNone(state["current"]["loop_run"])
        self.assertEqual(state["items"]["003"]["closed"], False)
        self.assertEqual(state["current"]["next"], self.p.next_line(1, 2))
        self.assertFalse(self.p.loop_runs_dir.is_dir() and any(self.p.loop_runs_dir.glob("*.json")))

    def test_boundary_plan_complete_with_open_item_ends_open_items(self):
        self.p.one_session_plan()
        run = self.start(self.p)
        self.p.file_item("003", S1, needs_plan=True)
        self.p.set_row(0, DONE)
        code, lines, payload = self.p.auto("--boundary", "--run", run, "--outcome", "COMPLETE", "--verdict", "FAIL",
                                           "--candidates-file", str(self.p.candidates("one")))
        # The end stays a normal end: exit 0 and phase done. Only the literal and the record differ.
        self.assertEqual(code, 0, payload)
        self.assert_marker(lines, payload, "done")
        state = self.p.state(run)
        self.assertEqual(state["phase"], "done")
        self.assertEqual(state["stop"]["reason"], "plan-complete-open-items")
        self.assertEqual(state["stop"]["open_items"], ["003"])
        self.assertEqual(state["stop"]["last_verdict"], "FAIL")
        self.assertEqual(state["sessions"][S1]["verdict"], "FAIL")
        self.assertEqual(payload["open_items"], ["003"])
        self.assertIn("Open items: 003 (loop outcome not run)", lines)
        self.assertIn("Last verdict: FAIL", lines)
        self.assertFalse(any(line.startswith("Resume:") for line in lines), lines)
        # A later --enter reads the finished run and writes nothing.
        before = self.p.state_path(run).read_bytes()
        self.assertEqual(self.p.auto("--enter", "--run", run)[0], 0)
        self.assertEqual(self.p.state_path(run).read_bytes(), before)

    def test_boundary_plan_complete_with_fail_verdict_and_no_open_item(self):
        self.p.one_session_plan()
        run = self.start(self.p)
        self.p.set_row(0, DONE)
        code, lines, payload = self.p.auto("--boundary", "--run", run, "--outcome", "COMPLETE", "--verdict", "FAIL")
        self.assertEqual(code, 0, payload)
        state = self.p.state(run)
        self.assertEqual(state["stop"]["reason"], "plan-complete-open-items")
        self.assertEqual(state["stop"]["open_items"], [])
        self.assertIn("Last verdict: FAIL", lines)
        self.assertFalse(any(line.startswith("Open items:") for line in lines), lines)

    def test_clean_end_keeps_plan_complete(self):
        self.p.one_session_plan()
        run = self.start(self.p)
        self.p.set_row(0, DONE)
        code, lines, payload = self.p.auto("--boundary", "--run", run, "--outcome", "COMPLETE", "--verdict", "PASS")
        self.assertEqual(code, 0, payload)
        self.assert_marker(lines, payload, "done")
        state = self.p.state(run)
        self.assertEqual(state["stop"]["reason"], "plan-complete")
        self.assertEqual(state["stop"]["open_items"], [])
        self.assertEqual(state["stop"]["last_verdict"], "PASS")
        self.assertIn("Last verdict: PASS", lines)
        self.assertFalse(any(line.startswith("Open items:") for line in lines), lines)

    def test_boundary_counts_only_items_filed_after_the_snapshot(self):
        self.p.two_session_plan()
        run = self.start(self.p)
        self.p.file_item("003", S1, needs_plan=True)
        self.p.set_row(0, DONE)
        code, _lines, payload = self.p.auto("--boundary", "--run", run, "--outcome", "COMPLETE",
                                            "--candidates-file", str(self.p.candidates("one")))
        self.assertEqual(code, 0, payload)
        self.assertEqual(payload["filed"], ["003"])
        self.assertEqual(self.p.auto("--enter", "--run", run)[0], 0)
        self.assertEqual(self.p.state(run)["current"]["backlog_snapshot"], ["001", "002", "003"])
        self.p.set_row(1, DONE)
        code, _lines, payload = self.p.auto("--boundary", "--run", run, "--outcome", "COMPLETE")
        self.assertEqual(code, 0, payload)
        self.assertEqual(payload["filed"], [])
        state = self.p.state(run)
        self.assertEqual(state["sessions"][S2]["filed"], [])
        self.assertEqual(state["counters"]["items_filed"], 1)
        self.assertEqual(state["phase"], "done")

    def test_boundary_rejects_blocking_id_it_did_not_file(self):
        self.p.two_session_plan()
        run = self.start(self.p)
        before = self.p.state_path(run).read_bytes()
        code, _lines, payload = self.p.auto("--boundary", "--run", run, "--outcome", "COMPLETE", "--blocking", "001")
        self.assertEqual(code, 1)
        self.assertIn("--blocking", payload["error"])
        self.assertEqual(self.p.state_path(run).read_bytes(), before)


class UnansweredQuestionTests(_AutoRunBase):
    """`context.auto_run_questions` decides what `--boundary` does with a filed item that holds
    questions nobody answered. The items come from `file_item(questions=...)`, and the loop
    child is the real `backlog_loop.py`."""

    def prepare(self, context: str, questions: tuple[str, ...] | None = ("B. the change is smaller",),
                needs_plan: bool = False) -> tuple[str, Path]:
        """A two-session plan, a run entered at session one, and item 003 filed by that session."""
        self.p.write_config(LAND_KEY_OFF + context)
        self.p.two_session_plan()
        run = self.start(self.p)
        item = self.p.file_item("003", S1, needs_plan=needs_plan, questions=questions)
        self.p.set_row(0, DONE)
        return run, item

    def boundary(self, run: str, *extra: str) -> tuple[int, list[str], dict]:
        return self.p.auto("--boundary", "--run", run, "--outcome", "COMPLETE",
                           "--candidates-file", str(self.p.candidates("one")), *extra)

    def test_leave_open_is_the_default_and_the_item_stays_byte_identical(self):
        for context in ("", "  auto_run_questions: leave-open\n", "  auto_run_questions: maybe\n"):
            with self.subTest(context=context):
                self.p = self.new_project()
                run, item = self.prepare(context)
                before = item.read_bytes()
                code, lines, payload = self.boundary(run)
                self.assertEqual(code, 0, payload)
                self.assertEqual(item.read_bytes(), before)
                self.assertIsNone(payload["loop_run"])
                self.assertTrue(any(auto_run.LOOP_NO_ELIGIBLE in line for line in lines), lines)
                self.assertEqual(self.p.state(run)["phase"], "run")

    def test_stop_names_each_item_and_counts_nothing(self):
        run, item = self.prepare("  auto_run_questions: stop\n")
        before = item.read_bytes()
        result = self.boundary(run)
        state = self.assert_stopped(self.p, run, result, "unanswered-question", "boundary")
        self.assertEqual(result[2]["items"], ["003"])
        self.assertIn("003", state["stop"]["detail"])
        self.assertEqual(state["counters"], {"sessions_closed": 0, "items_filed": 0, "items_closed": 0})
        self.assertEqual(item.read_bytes(), before)

    def test_stopped_boundary_retries_once_the_question_is_answered(self):
        run, item = self.prepare("  auto_run_questions: stop\n")
        self.assert_stopped(self.p, run, self.boundary(run), "unanswered-question", "boundary")
        backlog_questions.answer_question(item, 1, "B, keep the change small")
        code, _lines, payload = self.boundary(run)
        self.assertEqual(code, 0, payload)
        state = self.p.state(run)
        self.assertEqual(state["phase"], "backlog")
        self.assertEqual(state["counters"], {"sessions_closed": 1, "items_filed": 1, "items_closed": 0})

    def test_stop_does_nothing_for_an_item_without_questions(self):
        run, _item = self.prepare("  auto_run_questions: stop\n", questions=None, needs_plan=True)
        code, _lines, payload = self.boundary(run)
        self.assertEqual(code, 0, payload)
        self.assertEqual(self.p.state(run)["phase"], "run")

    def test_assume_writes_the_recommended_option_and_starts_the_loop(self):
        run, item = self.prepare("  auto_run_questions: assume\n")
        code, lines, payload = self.boundary(run)
        self.assertEqual(code, 0, payload)
        text = item.read_text(encoding="utf-8")
        answers = [line for line in text.splitlines() if line.startswith("Answer:")]
        self.assertEqual(len(answers), 1, text)
        self.assertIn("Assumed: (B) change", answers[0])
        self.assertIn("No person answered", text)
        shape = compute_item_shape(read_item_frontmatter(item))
        self.assertEqual(shape["open_questions"], "answered")
        self.assertIsNotNone(payload["loop_run"])
        self.assertEqual(payload["assumed"], {"003": ["Q1"]})
        self.assertEqual(payload["not_assumed"], {})
        state = self.p.state(run)
        self.assertEqual(state["phase"], "backlog")
        self.assertEqual(state["items"]["003"]["assumed"], ["Q1"])
        self.assertTrue(any(line.startswith("Assumed: 003") for line in lines), lines)

    def test_the_reference_lists_every_key_of_the_state_file(self):
        reference = Path(auto_run.__file__).resolve().parent.parent / "references" / "auto-run.md"
        table = reference.read_text(encoding="utf-8").split("\n## State File\n")[1].split("\n---\n")[0]
        rows = [[cell.strip() for cell in line.strip("|").split(" | ")] for line in table.splitlines() if line.startswith("| `")]
        names = {name for key, _shape in rows for name in re.findall(r"`([^`]+)`", key)}
        shapes = {re.findall(r"`([^`]+)`", key)[0]: set(re.findall(r"`([^`]+)`", shape)) for key, shape in rows}
        run, _item = self.prepare("  auto_run_questions: assume\n")
        code, _lines, payload = self.boundary(run, "--verdict", "PASS")
        self.assertEqual(code, 0, payload)
        state = self.p.state(run)
        self.assertEqual(set(state) - names, set())
        self.assertEqual(names - set(state), set())
        for key in ("sessions", "items"):
            for record in state[key].values():
                self.assertEqual(set(record) - shapes[key], set(), key)
        auto_run.end_plan_complete(state, "boundary")
        self.assertEqual(set(state["stop"]) - shapes["stop"], set())

    def test_assume_never_answers_a_refused_item(self):
        run, item = self.prepare("  auto_run_questions: assume\n")
        before = item.read_bytes()
        code, lines, payload = self.boundary(run, "--refused", "003")
        self.assertEqual(code, 0, payload)
        self.assertEqual(item.read_bytes(), before)
        self.assertTrue(any(line.startswith("Not assumed: 003") for line in lines), lines)
        self.assertEqual(payload["assumed"], {})
        self.assertIn("003", payload["not_assumed"])

    def test_assume_skips_a_block_with_no_recommended_letter(self):
        run, item = self.prepare("  auto_run_questions: assume\n", questions=("keep it as it is",))
        before = item.read_bytes()
        code, lines, payload = self.boundary(run)
        self.assertEqual(code, 0, payload)
        self.assertEqual(item.read_bytes(), before)
        self.assertTrue(any(line.startswith("Not assumed: 003") for line in lines), lines)
        self.assertEqual(self.p.state(run)["phase"], "run")

    def test_assume_reports_an_item_whose_questions_are_not_in_blocks(self):
        run, item = self.prepare("  auto_run_questions: assume\n")
        text = item.read_text(encoding="utf-8")
        item.write_text(text.split("### Q1.")[0] + "Is the helper still needed?\n", encoding="utf-8")
        before = item.read_bytes()
        code, lines, payload = self.boundary(run)
        self.assertEqual(code, 0, payload)
        self.assertEqual(item.read_bytes(), before)
        self.assertEqual(payload["assumed"], {})
        self.assertIn("not in `### Q` blocks", payload["not_assumed"]["003"])
        self.assertTrue(any(line.startswith("Not assumed: 003") for line in lines), lines)

    def test_assume_reports_a_write_failure_and_keeps_the_boundary_alive(self):
        run, item = self.prepare("  auto_run_questions: assume\n")
        before = item.read_bytes()
        sim = self.enterContext(simulated_errors())
        with mock.patch.object(auto_run, "answer_question", side_effect=sim.side_effect(PermissionError("locked"))):
            code, _lines, payload = self.boundary(run)
        self.assertEqual(code, 0, payload)
        self.assertEqual(item.read_bytes(), before)
        self.assertEqual(payload["assumed"], {})
        self.assertIn("locked", payload["not_assumed"]["003"])
        self.assertEqual(self.p.state(run)["phase"], "run")

    def test_an_error_behind_the_answers_leaves_a_stop_that_holds_them(self):
        """Once with a next session to resolve, and once with a loop that cannot start."""
        cases = (("first_open_session", True, auto_run.STOP_OTHER, True), ("subprocess.run", False, auto_run.STOP_LOOP_START_FAILED, False))
        for name, needs_plan, literal, is_closed in cases:
            with self.subTest(name=name), simulated_errors() as sim:
                self.p = self.new_project()
                run, item = self.prepare("  auto_run_questions: assume\n", needs_plan=needs_plan)
                owner = auto_run.subprocess if name == "subprocess.run" else auto_run
                real = getattr(owner, name.rpartition(".")[2])

                def flaky(*args, item=item, real=real, name=name, sim=sim, **kwargs):
                    is_ours = name != "subprocess.run" or "--init" in args[0]
                    if is_ours and "Assumed:" in item.read_text(encoding="utf-8"):
                        raise sim.error(PermissionError("locked"))
                    return real(*args, **kwargs)

                with mock.patch.object(owner, name.rpartition(".")[2], side_effect=flaky):
                    result = self.boundary(run)
                state = self.assert_stopped(self.p, run, result, literal, "boundary")
                self.assertIn("locked", state["stop"]["detail"])
                self.assertEqual(state["items"]["003"]["assumed"], ["Q1"])
                self.assertEqual(result[2]["assumed_items"], {"003": ["Q1"]})
                self.assertEqual("boundary" in [row["event"] for row in state["history"]], is_closed)
                self.assertIsNone(state["current"]["loop_run"])
                self.assertEqual(state["counters"]["sessions_closed"], 1)

    def test_an_error_behind_a_started_loop_stops_nothing(self):
        """A stop would name a resume command that refuses while the loop runs."""
        run, _item = self.prepare("  auto_run_questions: assume\n")
        before = self.p.state(run)["git_baseline"]
        sim = self.enterContext(simulated_errors())
        with mock.patch.object(auto_run, "take_baseline", side_effect=sim.side_effect(PermissionError("locked"))):
            code, lines, payload = self.boundary(run)
        state = self.p.state(run)
        self.assertEqual((code, state["phase"], state["current"]["loop_run"]), (0, "backlog", payload["loop_run"]), payload)
        self.assertEqual((state["items"]["003"]["assumed"], state["git_baseline"], state["stop"]), (["Q1"], before, None))
        self.assertTrue(any("baseline of the loop was not taken" in line and "locked" in line for line in lines), lines)
        self.assertEqual(lines[-1], auto_run.marker(state, self.p.state_path(run)))

    def test_an_error_before_the_answers_writes_nothing(self):
        run, item = self.prepare("  auto_run_questions: assume\n")
        before = (item.read_bytes(), self.p.state_path(run).read_bytes())
        sim = self.enterContext(simulated_errors())
        with mock.patch.object(auto_run, "backlog_items", side_effect=sim.side_effect(PermissionError("locked"))):
            code, lines, _payload = self.boundary(run)
        self.assertEqual((code, len(lines)), (1, 1), lines)
        self.assertEqual((item.read_bytes(), self.p.state_path(run).read_bytes()), before)
        self.assertEqual(self.boundary(run)[0], 0)

    def test_a_double_folder_stops_the_boundary_before_it_answers(self):
        run, item = self.prepare("  auto_run_questions: assume\n")
        before = item.read_bytes()
        folder = self.p.orch(1, 1).parent
        (folder / "DEM-S01-01-Fields.json").write_text("{}", encoding="utf-8")
        old = Path(shutil.copytree(folder, folder.with_name("Session-01-Zebra")))
        state = self.assert_stopped(self.p, run, self.boundary(run), auto_run.STOP_PLAN_AWAITING_USER, "boundary")
        self.assertEqual((item.read_bytes(), state["items"], state["counters"]["sessions_closed"]), (before, {}, 0))
        shutil.rmtree(old)
        self.assertEqual(self.p.auto("--enter", "--run", run)[2]["attempt"], 1)
        self.assertEqual(self.boundary(run)[2]["assumed"], {"003": ["Q1"]})

    def test_assume_answers_only_the_blocks_that_name_a_letter(self):
        run, item = self.prepare("  auto_run_questions: assume\n", questions=("A. keep", "no letter here"))
        code, _lines, payload = self.boundary(run)
        self.assertEqual(code, 0, payload)
        self.assertEqual(payload["assumed"], {"003": ["Q1"]})
        self.assertIn("003", payload["not_assumed"])
        text = item.read_text(encoding="utf-8")
        self.assertEqual(len([line for line in text.splitlines() if line.startswith("Answer: ")]), 1, text)
        self.assertEqual(compute_item_shape(read_item_frontmatter(item))["open_questions"], "unanswered")

    def refused_candidate(self, claim: str = "Refused tool call: Write to settings.json") -> str:
        path = self.p.inputs / "candidates.md"
        path.write_text(CANDIDATE_BLOCK.format(label="one", claim=claim), encoding="utf-8")
        return str(path)

    def close_with(self, run: str, candidates: str, *extra: str) -> tuple[int, list[str], dict]:
        return self.p.auto("--boundary", "--run", run, "--outcome", "COMPLETE", "--candidates-file", candidates, *extra)

    def test_assume_refuses_a_boundary_that_leaves_out_a_refused_tool_call(self):
        for claim in ("Refused tool call: Write to settings.json", "refused tool call - Bash git push",
                      "**Refused tool call:** Write to settings.json"):
            with self.subTest(claim=claim):
                self.p = self.new_project()
                run, item = self.prepare("  auto_run_questions: assume\n")
                candidates = self.refused_candidate(claim)
                before = (item.read_bytes(), self.p.state_path(run).read_bytes())
                code, lines, payload = self.close_with(run, candidates)
                self.assertEqual(code, 1, payload)
                self.assertIn("--refused names 0 filed id(s), and 1 candidate(s) are refused tool calls: one", payload["error"])
                self.assertFalse(any(line.startswith("PLANWISE AUTO RUN:") for line in lines), lines)
                self.assertEqual((item.read_bytes(), self.p.state_path(run).read_bytes()), before)
                code, _lines, payload = self.close_with(run, candidates, "--refused", "003")
                self.assertEqual(code, 0, payload)
                self.assertEqual(payload["assumed"], {})
                self.assertEqual(item.read_bytes(), before[0])

    def test_a_left_out_refused_tool_call_stops_nothing_when_no_answer_is_assumed(self):
        for context, questions in (("  auto_run_questions: leave-open\n", ("B. the change is smaller",)),
                                   ("  auto_run_questions: assume\n", None)):
            with self.subTest(context=context, questions=questions):
                self.p = self.new_project()
                run, item = self.prepare(context, questions=questions, needs_plan=questions is None)
                before = item.read_bytes()
                code, _lines, payload = self.close_with(run, self.refused_candidate())
                self.assertEqual(code, 0, payload)
                self.assertEqual(item.read_bytes(), before)

    def test_assume_counts_no_retired_refused_tool_call(self):
        run, _item = self.prepare("  auto_run_questions: assume\n")
        path = self.p.inputs / "candidates.md"
        path.write_text(CANDIDATE_BLOCK.format(label="one", claim="a defect")
                        + CANDIDATE_BLOCK.format(label="gone", claim="Refused tool call: Write to x"), encoding="utf-8")
        sheet = self.p.factsheet(("gone", "RESOLVED", "the rule exists now"))
        text = path.read_text(encoding="utf-8")
        for label in ("`gone`", "**gone**", "Gone", "gone"):  # only the counts are compared, so a label can be typed otherwise
            with self.subTest(label=label):
                path.write_text(text.replace("label: gone", f"label: {label}"), encoding="utf-8")
                self.assertEqual(auto_run.refused_candidates(path, self.p.state(run), ["gone"]), [])
        code, _lines, payload = self.close_with(run, str(path), "--factsheet", str(sheet))
        self.assertEqual(code, 0, payload)
        self.assertEqual(payload["assumed"], {"003": ["Q1"]})

    def test_refused_names_an_id_this_session_did_not_file(self):
        run, item = self.prepare("  auto_run_questions: assume\n")
        before = (item.read_bytes(), self.p.state_path(run).read_bytes())
        code, _lines, payload = self.boundary(run, "--refused", "999")
        self.assertEqual(code, 1)
        self.assertIn("--refused", payload["error"])
        self.assertEqual((item.read_bytes(), self.p.state_path(run).read_bytes()), before)

    def test_getter_reads_the_three_values_and_falls_back_to_leave_open(self):
        cases = (({}, "leave-open"), (None, "leave-open"), ({"context": None}, "leave-open"),
                 ({"context": {}}, "leave-open"), ({"context": {"auto_run_questions": None}}, "leave-open"),
                 ({"context": {"auto_run_questions": "maybe"}}, "leave-open"),
                 ({"context": {"auto_run_questions": ["stop"]}}, "leave-open"),
                 ({"context": {"auto_run_questions": " Assume "}}, "assume"),
                 ({"context": {"auto_run_questions": "STOP"}}, "stop"),
                 ({"context": {"auto_run_questions": "leave-open"}}, "leave-open"))
        for config, word in cases:
            with self.subTest(config=config):
                self.assertEqual(config_loader.get_auto_run_questions(config), word)

    def test_init_prints_the_key_before_the_marker(self):
        for context, word in (("", "leave-open"), ("  auto_run_questions: stop\n", "stop"),
                              ("  auto_run_questions: assume\n", "assume")):
            with self.subTest(context=context):
                p = self.new_project()
                p.write_config(LAND_KEY_OFF + context)
                p.two_session_plan()
                code, lines, payload = p.auto("--init", "--plan", PLAN_ARG)
                self.assertEqual(code, 0, payload)
                self.assertIn(f"Unattended questions: {word}", lines)
                self.assertEqual(payload["questions"], word)
                self.assert_marker(lines, payload, "run")


class SessionCapTests(_AutoRunBase):
    """The config keys `context.auto_run_session_cap` and `context.auto_run_max_sessions`."""

    def capped(self, context: str, *extra: str) -> str:
        """A run that closed its first of two sessions, under the config lines of `context`."""
        self.p.write_config(LAND_KEY_OFF + context)
        self.p.two_session_plan()
        run = self.start(self.p, *extra)
        self.p.set_row(0, DONE)
        self.assertEqual(self.p.auto("--boundary", "--run", run, "--outcome", "COMPLETE")[0], 0)
        return run

    def assert_entered(self, run: str, *extra: str) -> list[str]:
        code, lines, payload = self.p.auto("--enter", "--run", run, *extra)
        self.assertEqual(code, 0, payload)
        self.assertEqual(payload["session"], S2)
        return lines

    def test_getter_reads_the_switch_and_the_number(self):
        number = "auto_run_max_sessions"
        switch = "auto_run_session_cap"
        cases = ((None, 10), ({}, 10), ({"context": None}, 10), ({"context": {}}, 10),
                 ({"context": {number: 3}}, 3), ({"context": {number: 1}}, 1), ({"context": {number: " 25 "}}, 25),
                 ({"context": {number: 0}}, 10), ({"context": {number: -4}}, 10), ({"context": {number: True}}, 10),
                 ({"context": {number: None}}, 10), ({"context": {number: "many"}}, 10),
                 ({"context": {number: [3]}}, 10), ({"context": {number: float("inf")}}, 10),
                 ({"context": {switch: "off", number: 3}}, None), ({"context": {switch: False}}, None),
                 ({"context": {switch: " OFF "}}, None),
                 ({"context": {switch: "on", number: 3}}, 3), ({"context": {switch: True, number: 3}}, 3),
                 ({"context": {switch: "offf", number: 3}}, 3), ({"context": {switch: None, number: 3}}, 3),
                 ({"context": {switch: 0, number: 3}}, 3))
        for config, cap in cases:
            with self.subTest(config=config):
                self.assertEqual(config_loader.get_auto_run_session_cap(config), cap)

    def test_init_prints_the_cap_and_stores_its_source(self):
        # A run without a cap stores the old default, so an older version still reads a number.
        cases = (("", (), "10 (context.auto_run_max_sessions)", 10, 10),
                 ("  auto_run_max_sessions: 4\n", (), "4 (context.auto_run_max_sessions)", 4, 4),
                 ("  auto_run_session_cap: off\n", (), "off (context.auto_run_session_cap)", None, 10),
                 ("  auto_run_session_cap: off\n", ("--max-sessions", "3"), "3 (--max-sessions)", 3, 3))
        for context, extra, shown, cap, stored in cases:
            with self.subTest(context=context, extra=extra):
                p = self.new_project()
                p.write_config(LAND_KEY_OFF + context)
                p.two_session_plan()
                code, lines, payload = p.auto("--init", "--plan", PLAN_ARG, *extra)
                self.assertEqual(code, 0, payload)
                self.assertIn(f"Session cap: {shown}", lines)
                self.assertEqual(payload["session_cap"], cap)
                self.assertEqual(p.state(payload["run"])["caps"], {
                    "max_sessions": stored, "max_items": 20, "source": extra[0] if extra else "config"})
                self.assert_marker(lines, payload, "run")

    def test_the_number_stops_the_run_and_a_raised_number_frees_it(self):
        run = self.capped("  auto_run_max_sessions: 1\n")
        state = self.assert_stopped(self.p, run, self.p.auto("--enter", "--run", run), "session-cap-reached", "enter")
        self.assertIn("cap 1 from context.auto_run_max_sessions", state["stop"]["detail"])
        named = str(self.p.config_path.resolve()).replace("\\", "/")
        self.assertIn(f"context.auto_run_session_cap to off in {named}, then resume", state["stop"]["detail"])
        self.p.write_config(LAND_KEY_OFF + "  auto_run_max_sessions: 2\n")
        self.assert_entered(run)

    def test_the_switch_frees_a_stopped_run(self):
        run = self.capped("  auto_run_max_sessions: 1\n")
        self.assertEqual(self.p.auto("--enter", "--run", run)[2]["stop"], "session-cap-reached")
        self.p.write_config(LAND_KEY_OFF + "  auto_run_max_sessions: 1\n  auto_run_session_cap: off\n")
        self.assert_entered(run)
        _code, lines, _payload = self.p.auto("--status", "--run", run)
        self.assertTrue(any("sessions entered 2 with no cap" in line for line in lines), lines)

    def test_a_flag_cap_ignores_the_config_and_a_resume_flag_raises_it(self):
        run = self.capped("  auto_run_session_cap: off\n", "--max-sessions", "1")
        state = self.assert_stopped(self.p, run, self.p.auto("--enter", "--run", run), "session-cap-reached", "enter")
        self.assertIn("cap 1 from --max-sessions", state["stop"]["detail"])
        self.assertIn("add --max-sessions <n> to the resume command", state["stop"]["detail"])
        self.assertIn("Session cap: 2 (--max-sessions)", self.assert_entered(run, "--max-sessions", "2"))
        self.assertEqual(self.p.state(run)["caps"]["max_sessions"], 2)

    def test_a_run_file_of_an_older_version_follows_the_config_unless_its_number_came_from_the_flag(self):
        on = {"context": {"auto_run_max_sessions": 4}}
        off = {"context": {"auto_run_session_cap": "off"}}
        key, switch, flag = "context.auto_run_max_sessions", "context.auto_run_session_cap", "--max-sessions"
        cases = (({"max_sessions": 10, "max_items": 20}, on, (4, key)),
                 ({"max_sessions": 10, "max_items": 20}, off, (None, switch)),
                 ({"max_sessions": 3, "max_items": 20}, off, (3, flag)),
                 ({"max_sessions": 999, "max_items": 20}, on, (999, flag)),
                 ({"max_sessions": 10, "max_items": 20, "source": flag}, off, (10, flag)),
                 ({"max_sessions": 7, "max_items": 20, "source": "config"}, on, (4, key)),
                 ({"max_sessions": 7, "max_items": 20, "source": "config"}, off, (None, switch)),
                 ({"max_items": 20}, on, (4, key)))
        for caps, config, expected in cases:
            with self.subTest(caps=caps, config=config):
                folder = self.p.runs_dir
                config = {**config, "_plans_dir": str(folder.parent), "_project_root": str(self.p.root)}
                self.assertEqual(auto_run.session_cap(config, {"caps": caps}, folder / "run.json"), expected)

    def test_enter_says_when_the_config_replaces_the_number_of_an_older_run_file(self):
        for context, shown in (("  auto_run_session_cap: off\n", "off (context.auto_run_session_cap)"),
                               ("  auto_run_max_sessions: 4\n", "4 (context.auto_run_max_sessions)"), ("", None)):
            with self.subTest(context=context):
                self.p = self.new_project()
                run = self.capped(context)
                state = self.p.state(run)
                state["caps"] = {"max_sessions": 10, "max_items": 20}
                self.p.state_path(run).write_text(json.dumps(state), encoding="utf-8")
                told = [line for line in self.assert_entered(run) if line.startswith("Session cap:")]
                self.assertEqual(len(told), 0 if shown is None else 1, told)
                if shown:
                    self.assertTrue(told[0].startswith(f"Session cap: {shown}. This run file"), told)

    def test_the_cap_is_read_beside_the_state_file_and_not_in_the_worktree(self):
        # `other` stands for the linked worktree: the same plan, with a config file of its own.
        other = self.new_project()
        other.two_session_plan()
        other.set_row(0, DONE)
        run = self.capped("  auto_run_max_sessions: 1\n")
        state_path = str(self.p.state_path(run))
        other.write_config(LAND_KEY_OFF + "  auto_run_session_cap: off\n")
        code, _lines, payload = other.auto("--enter", "--run", state_path)
        self.assertEqual((code, payload.get("stop")), (1, "session-cap-reached"), payload)
        self.assertIn(auto_run.state_text(self.p.config_path), payload["error"])
        other.write_config(LAND_KEY_OFF + "  auto_run_max_sessions: 1\n")
        self.p.write_config(LAND_KEY_OFF + "  auto_run_session_cap: off\n")
        _code, lines, _payload = other.auto("--status", "--run", state_path)
        self.assertTrue(any("sessions entered 1 with no cap" in line for line in lines), lines)
        code, _lines, payload = other.auto("--enter", "--run", state_path)
        self.assertEqual((code, payload.get("session")), (0, S2), payload)

    def linked_worktree(self) -> Path:
        """A real linked worktree of the project; returns the path of its own config file."""
        self.p.git_commit_all()
        worktree = self.tmp / f"{self.p.root.name}-worktree"
        subprocess.run(["git", "-C", str(self.p.root), "worktree", "add", "-q", "--detach", str(worktree)],
                       check=True, capture_output=True)
        return worktree / "planwise" / "config.yaml"

    def from_worktree(self, config: Path, *argv: str) -> tuple[int, list[str], dict]:
        return _run_main(auto_run, ["--config", str(config), *argv])

    def test_a_linked_worktree_reads_the_main_config_also_when_the_search_cannot_reach_it(self):
        on, off = "  auto_run_max_sessions: 1\n", "  auto_run_session_cap: off\n"
        shared = self.tmp / "shared-plans"
        for shape in ("plans folder with a .git of its own", "plans folder shared by all checkouts"):
            with self.subTest(shape=shape):
                self.p = self.new_project()
                run = self.capped(on)
                state = self.p.state_path(run)
                worktree_config = self.linked_worktree()
                head = CONFIG_YAML_FIXTURE
                if "shared" in shape:
                    shutil.copytree(self.p.plans_dir, shared)
                    state = shared / "Plan-Runs" / state.name
                    self.assertIn("plans_dir: Plans", head)
                    head = head.replace("plans_dir: Plans", f'plans_dir: "{shared.as_posix()}"')
                    data = json.loads(state.read_text(encoding="utf-8"))
                    data["plan"] = (shared / "Demo" / "DEM-Master-Plan.md").as_posix()
                    state.write_text(json.dumps(data), encoding="utf-8")
                else:
                    (self.p.plans_dir / ".git").mkdir()
                self.p.config_path.write_text(f"{head}context:\n{LAND_KEY_OFF}{on}", encoding="utf-8")
                worktree_config.write_text(f"{head}context:\n{LAND_KEY_OFF}{off}", encoding="utf-8")
                code, _lines, payload = self.from_worktree(worktree_config, "--enter", "--run", str(state))
                self.assertEqual((code, payload.get("stop")), (1, "session-cap-reached"), payload)
                self.assertIn(auto_run.state_text(self.p.config_path), payload["error"])
                # The worktree's own config sets no cap for this run, so a changed cap there is no person's edit.
                loaded = config_loader.load_config(config_path=worktree_config)
                dirty = auto_run.new_dirty_paths(loaded, {"git_baseline": {}}, held=[])
                self.assertIn("planwise/config.yaml", dirty)
                self.assertIsNone(auto_run.cap_edit_path(loaded, {
                    "git_baseline": {"planwise/config.yaml": "x"},
                    "config_baseline": auto_run.config_digest(loaded)}, state, dirty))
                self.p.config_path.write_text(f"{head}context:\n{LAND_KEY_OFF}{off}", encoding="utf-8")
                worktree_config.write_text(f"{head}context:\n{LAND_KEY_OFF}{on}", encoding="utf-8")
                _code, lines, _payload = self.from_worktree(worktree_config, "--status", "--run", str(state))
                self.assertTrue(any("sessions entered 1 with no cap" in line for line in lines), lines)
                self.p.config_path.write_bytes(head.encode("utf-16"))
                code, _lines, payload = self.from_worktree(worktree_config, "--enter", "--run", str(state))
                self.assertEqual(code, 1, payload)
                self.assertIn(f"config.yaml cannot be read: {auto_run.state_text(self.p.config_path)}",
                              payload["error"])
                if "shared" in shape:
                    # A start that cannot read its cap leaves no run file, so the next start is not refused.
                    state.unlink()
                    plan = ("--init", "--plan", data["plan"])
                    code, _lines, payload = self.from_worktree(worktree_config, *plan)
                    self.assertEqual(code, 1, payload)
                    self.assertIn("config.yaml cannot be read", payload["error"])
                    self.assertEqual(list(state.parent.glob("*.json")), [])
                    code, _lines, payload = self.from_worktree(worktree_config, *plan, "--max-sessions", "2")
                    self.assertEqual(code, 0, payload)

    def test_a_run_of_another_worktree_needs_neither_the_main_config_nor_the_nearest_one(self):
        run = self.capped("  auto_run_max_sessions: 1\n")
        # A second project stands for worktree B, and a plan folder of the first holds a fixture config.
        fixture = self.p.plan_dir / "config.yaml"
        fixture.write_text("project:\n  name: Fixture\ncontext:\n  auto_run_session_cap: off\n", encoding="utf-8")
        self.assertEqual(config_loader.find_config_upward(self.p.runs_dir), fixture.resolve())
        state = self.p.state_path(run)
        first, self.p = self.p, self.new_project()
        self.p.two_session_plan()
        worktree_config = self.linked_worktree()
        self.p.config_path.write_text("project:\n  name: [\n", encoding="utf-8")
        code, _lines, payload = self.from_worktree(worktree_config, "--status", "--run", str(state))
        self.assertEqual(code, 0, payload)
        self.assertTrue(any("sessions entered 1 of 1" in line for line in _lines), _lines)
        self.assertEqual(first.state(run)["caps"]["source"], "config")

    def test_a_session_the_run_already_entered_reads_no_cap(self):
        self.p.write_config(LAND_KEY_OFF + "  auto_run_max_sessions: 1\n")
        self.p.two_session_plan()
        run = self.start(self.p)
        self.assertEqual(self.p.auto("--boundary", "--run", run, "--outcome", "INCOMPLETE")[0], 0)
        with mock.patch.object(auto_run, "session_cap", side_effect=AssertionError("the cap was read")):
            code, _lines, payload = self.p.auto("--enter", "--run", run)
        self.assertEqual((code, payload["session"], payload["attempt"]), (0, S1, 2), payload)

    def test_plans_elsewhere_in_the_same_checkout_and_a_sample_config_beside_the_project(self):
        base = self.tmp / "mono"
        (base / ".git").mkdir(parents=True)
        config = base / "app" / "planwise" / "config.yaml"
        config.parent.mkdir(parents=True)
        config.write_text("project:\n  name: App\n  plans_dir: ../../plans\ncontext:\n  auto_run_max_sessions: 7\n",
                          encoding="utf-8")
        loaded = config_loader.load_config(config_path=config)
        run_file = base / "plans" / "Plan-Runs" / "x.json"
        with mock.patch.object(auto_run, "main_checkout_root", side_effect=AssertionError("the main config was read")):
            self.assertIs(auto_run.run_config(loaded, run_file), loaded)
        # The same shape one level up: `demo` sorts before `planwise` and holds a sample config.
        other = self.tmp / "other"
        (other / ".git").mkdir(parents=True)
        for name, plans in (("demo", "Plans"), ("planwise", "../docs")):
            (other / name).mkdir()
            (other / name / "config.yaml").write_text(
                f"project:\n  name: {name}\n  plans_dir: {plans}\ncontext:\n  auto_run_max_sessions: 7\n",
                encoding="utf-8")
        found = auto_run.run_config(loaded, other / "docs" / "Plan-Runs" / "x.json")
        self.assertEqual(found["_config_path"], (other / "planwise" / "config.yaml").resolve())

    def test_a_run_of_another_checkout_with_its_plans_outside_the_project_folder(self):
        configs = []
        for name, number in (("first", 3), ("second", 5)):
            (self.tmp / name / ".git").mkdir(parents=True)
            config = self.tmp / name / "app" / "planwise" / "config.yaml"
            config.parent.mkdir(parents=True)
            config.write_text(f"project:\n  name: App\n  plans_dir: ../../plans\ncontext:\n"
                              f"  auto_run_max_sessions: {number}\n", encoding="utf-8")
            configs.append(config_loader.load_config(config_path=config))
        run_file = self.tmp / "first" / "plans" / "Plan-Runs" / "x.json"
        found = auto_run.run_config(configs[1], run_file)
        self.assertEqual(found["_config_path"], configs[0]["_config_path"])

    def test_a_run_that_started_in_a_linked_worktree_follows_the_config_there(self):
        self.p.write_config(LAND_KEY_OFF + "  auto_run_session_cap: off\n")
        self.p.two_session_plan()
        worktree_config = self.linked_worktree()
        worktree_config.write_text(f"{CONFIG_YAML_FIXTURE}context:\n  auto_run_max_sessions: 6\n", encoding="utf-8")
        code, lines, payload = self.from_worktree(worktree_config, "--init", "--plan", PLAN_ARG)
        self.assertEqual(code, 0, payload)
        self.assertIn("Session cap: 6 (context.auto_run_max_sessions)", lines)
        code, lines, _payload = self.from_worktree(worktree_config, "--status", "--run", payload["run"])
        self.assertTrue(any("of 6" in line for line in lines), lines)

    def test_an_unreadable_config_beside_the_state_file_is_an_error_and_never_the_worktree_config(self):
        other = self.new_project()
        other.two_session_plan()
        other.set_row(0, DONE)
        other.write_config(LAND_KEY_OFF + "  auto_run_session_cap: off\n")
        run = self.capped("  auto_run_max_sessions: 1\n")
        path = self.p.state_path(run)
        good = self.p.config_path.read_text(encoding="utf-8")
        named = auto_run.state_text(self.p.config_path)
        cases = (("a YAML typo", (good + "  broken: [1, 2\n").encode("utf-8"), f"config.yaml cannot be read: {named}"),
                 ("another encoding", good.encode("utf-16"), "no readable planwise config.yaml names"))
        # An outer project whose config the upward search reaches once it skips the unreadable one.
        outer = self.tmp / "planwise"
        outer.mkdir()
        (outer / "config.yaml").write_text(CONFIG_YAML_FIXTURE + "context:\n  auto_run_session_cap: off\n",
                                           encoding="utf-8")
        self.assertEqual(config_loader.find_config_upward(self.tmp), (outer / "config.yaml").resolve())
        for name, content, error in cases:
            with self.subTest(case=name):
                self.p.config_path.write_bytes(content)
                before = path.read_bytes()
                code, lines, payload = other.auto("--enter", "--run", str(path))
                self.assertEqual(code, 1, payload)
                self.assertIn(error, payload["error"])
                self.assertIn("add --max-sessions <n>", payload["error"])
                self.assertEqual(len(lines), 1, lines)
                self.assertEqual(path.read_bytes(), before)
                code, lines, payload = other.auto("--status", "--run", str(path))
                self.assertEqual(code, 0, payload)
                self.assertTrue(any("sessions entered 1 with an unknown cap" in line for line in lines), lines)
        code, _lines, payload = other.auto("--enter", "--run", str(path), "--max-sessions", "2")
        self.assertEqual((code, payload.get("session")), (0, S2), payload)

    def test_the_run_never_lists_a_changed_cap_for_its_commit_and_lists_any_other_config_change(self):
        for folder in ("", "app"):
            with self.subTest(project="the repository root" if not folder else "a subfolder"):
                self.check_the_listed_config_changes(folder)

    def check_the_listed_config_changes(self, folder: str) -> None:
        repo = self.tmp / f"repo-{folder or 'root'}"
        repo.mkdir()
        self.p = p = _Project(repo / folder) if folder else _Project(repo)

        def commit(*keep_dirty: str) -> None:
            for args in (("init", "-q"), ("add", "-A", "--", ".", *(f":(exclude)*{name}" for name in keep_dirty)),
                         ("-c", "user.name=f", "-c", "user.email=f@example.invalid", "-c", "commit.gpgsign=false",
                          "commit", "-q", "--allow-empty", "-m", "fixture")):
                subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)

        cap = "  auto_run_max_sessions: 1\n"
        p.write_config(LAND_KEY_OFF + cap)
        p.two_session_plan()
        commit()
        run = self.start(p)
        p.file_item("003", S1)
        p.set_row(0, DONE)
        code, _lines, payload = p.auto("--boundary", "--run", run, "--outcome", "COMPLETE",
                                       "--candidates-file", str(p.candidates("one")))
        self.assertEqual((code, payload["phase"]), (0, "backlog"), payload)
        p.finish_loop(p.state(run)["current"]["loop_run"], {"003": "COMPLETE"})
        commit("config.yaml")
        off = LAND_KEY_OFF + "  auto_run_session_cap: off\n" + cap
        # The person switches the cap off, and an item changed another key of the same file.
        p.write_config(off + "  launch_effort: max\n")
        code, _lines, payload = p.auto("--enter", "--run", run)
        # The paths start at the repository root, where the handler's commit command reads them.
        listed = f"{folder}/planwise/config.yaml" if folder else "planwise/config.yaml"
        self.assertEqual((code, payload.get("paths")), (4, [listed]), payload)
        # Only the cap differs from the commit.
        p.write_config(off)
        code, lines, payload = p.auto("--enter", "--run", run)
        self.assertEqual((code, payload.get("session")), (0, S2), payload)
        self.assertIn(f"{listed}: only the session cap changed, so the run leaves the change uncommitted", lines)

    def listed(self, config: dict, state: dict) -> list[str]:
        """What `--enter` lists for the commit: the changed paths without a changed session cap."""
        dirty = auto_run.new_dirty_paths(config, state, held=[])
        skipped = auto_run.cap_edit_path(config, state, self.p.runs_dir / "run.json", dirty)
        return [rel for rel in dirty if rel != skipped]

    def test_a_changed_cap_in_a_checkout_that_does_not_hold_the_run_is_listed(self):
        self.p.write_config(LAND_KEY_OFF)
        self.p.git_commit_all()
        config = config_loader.load_config(config_path=self.p.config_path)
        state = {"git_baseline": auto_run.dirty_baseline(config), "config_baseline": auto_run.config_digest(config)}
        self.p.write_config(LAND_KEY_OFF + "  auto_run_max_sessions: 30\n")
        dirty = auto_run.new_dirty_paths(config, state, held=[])
        self.assertEqual(dirty, ["planwise/config.yaml"])
        elsewhere = self.tmp / "main" / "planwise" / "Plans" / "Plan-Runs" / "run.json"
        self.assertIsNone(auto_run.cap_edit_path(config, state, elsewhere, dirty))
        self.assertEqual(self.listed(config, state), [])

    def test_a_config_outside_the_repository_is_no_path_of_the_commit(self):
        # The planwise folder can be a link to another drive, and no relative path leads there.
        self.p.write_config(LAND_KEY_OFF)
        self.p.git_commit_all()
        config = config_loader.load_config(config_path=self.p.config_path)
        config["_config_path"] = str(self.tmp / "elsewhere" / "config.yaml")
        other_drive = ValueError("path is on mount 'D:', start on mount 'C:'")
        with (mock.patch.object(auto_run, "run_config", return_value=config),
              mock.patch.object(auto_run.os.path, "relpath", side_effect=other_drive)):
            self.assertIsNone(auto_run.cap_edit_path(config, {}, self.p.runs_dir / "run.json", ["src/a.py"]))

    def test_a_config_that_was_dirty_before_the_loop_compares_with_its_state_then(self):
        self.p.write_config(LAND_KEY_OFF)
        self.p.git_commit_all()
        self.p.write_config(LAND_KEY_OFF + "  launch_effort: max\n")
        config = config_loader.load_config(config_path=self.p.config_path)
        state = {"git_baseline": auto_run.dirty_baseline(config), "config_baseline": auto_run.config_digest(config)}
        self.assertEqual(self.listed(config, state), [])
        # A state file of an older version holds the digest of the whole file and no second one.
        older = {"git_baseline": {"planwise/config.yaml": hashlib.sha256(
            self.p.config_path.read_bytes()).hexdigest()}}
        self.assertEqual(self.listed(config, older), [])
        self.p.write_config(LAND_KEY_OFF + "  launch_effort: max\n  auto_run_session_cap: off\n")
        self.assertEqual(self.listed(config, state), [])
        self.p.write_config(LAND_KEY_OFF + "  launch_effort: low\n  auto_run_session_cap: off\n")
        self.assertEqual(self.listed(config, state), ["planwise/config.yaml"])

    def test_a_config_put_back_to_its_text_before_a_commit_of_the_loop_is_listed(self):
        self.p.write_config(LAND_KEY_OFF)
        self.p.git_commit_all()
        config = config_loader.load_config(config_path=self.p.config_path)
        state = {"git_baseline": auto_run.dirty_baseline(config), "config_baseline": auto_run.config_digest(config)}
        self.p.write_config(LAND_KEY_OFF + "  launch_effort: max\n")
        self.p.git_commit_all()
        self.p.write_config(LAND_KEY_OFF)
        self.assertEqual(self.listed(config, state), ["planwise/config.yaml"])

    def test_a_flag_below_one_is_refused_with_no_write(self):
        self.p.two_session_plan()
        self.assertEqual(self.p.auto("--init", "--plan", PLAN_ARG, "--max-sessions", "0")[0], 1)
        self.assertEqual(self.p.run_files(), [])
        run = self.start(self.p)
        before = self.p.state_path(run).read_bytes()
        code, _lines, payload = self.p.auto("--enter", "--run", run, "--max-sessions", "0")
        self.assertEqual(code, 1)
        self.assertIn("--max-sessions must be at least 1", payload["error"])
        self.assertEqual(self.p.state_path(run).read_bytes(), before)


class PlanSizeTests(_AutoRunBase):
    def setUp(self):
        super().setUp()
        self.size = {"sessions": 2, "tasks": 5, "route": "workflow"}

    def write_manifest(self, p: _Project, size: dict | None, abbrev: str = "DEM") -> Path:
        """The build manifest of the Demo plan, written by the build's own writer."""
        path = p.plans_dir / "Plan-Build" / "Demo" / f"{abbrev}-build-manifest.json"
        path.parent.mkdir(parents=True)
        plan_build.store_manifest(path, {"DEM-Master-Plan.md": "0" * 64}, {}, size=size)
        return path

    def test_init_copies_the_manifests_plan_size_and_prints_it_before_the_marker(self):
        self.p.two_session_plan()
        self.write_manifest(self.p, self.size)
        code, lines, payload = self.p.auto("--init", "--plan", PLAN_ARG)
        self.assertEqual(code, 0, payload)
        self.assertEqual(self.p.state(payload["run"])["plan_size"], self.size)
        self.assertEqual(payload["plan_size"], self.size)
        self.assertEqual(lines[-2], "Plan size: 2 sessions, 5 tasks, route workflow")
        self.assert_marker(lines, payload, "run")

    def test_init_writes_null_without_a_manifest_or_a_record(self):
        for case in ("no manifest", "no record", "not json"):
            with self.subTest(case=case):
                p = self.new_project()
                p.two_session_plan()
                if case != "no manifest":
                    path = self.write_manifest(p, None)
                    if case == "not json":
                        path.write_text("{", encoding="utf-8")
                code, lines, payload = p.auto("--init", "--plan", PLAN_ARG)
                self.assertEqual(code, 0, payload)
                state = p.state(payload["run"])
                self.assertIn("plan_size", state)
                self.assertIsNone(state["plan_size"])
                self.assertEqual(lines[-2], "Plan size: not recorded")

    def test_a_meta_plans_manifest_is_found_from_its_nested_master_plan(self):
        self.write_manifest(self.p, self.size, "DEM-META")
        master = self.p.plan_dir / "Meta-DEM" / "DEM-META-Master-Plan.md"
        config = config_loader.load_config(config_path=self.p.config_path)
        self.assertEqual(auto_run.built_plan_size(config, master), self.size)

    def test_a_state_file_without_the_key_still_loads(self):
        self.p.two_session_plan()
        run = self.init(self.p)
        state = self.p.state(run)
        del state["plan_size"]
        self.p.state_path(run).write_text(json.dumps(state), encoding="utf-8")
        self.assertNotIn("plan_size", auto_run.REQUIRED_KEYS)
        self.assertEqual(self.p.auto("--enter", "--run", run)[0], 0)


class BacklogPhaseTests(_AutoRunBase):
    def file_and_start_loop(self, blocking: bool = False) -> tuple[str, str]:
        self.p.two_session_plan()
        run = self.start(self.p)
        self.p.file_item("003", S1)
        self.p.set_row(0, DONE)
        args = ["--boundary", "--run", run, "--outcome", "COMPLETE", "--candidates-file", str(self.p.candidates("one"))]
        if blocking:
            args += ["--blocking", "003"]
        code, lines, payload = self.p.auto(*args)
        self.assertEqual(code, 0, payload)
        self.assert_marker(lines, payload, "backlog")
        return run, payload["loop_run"]

    def test_boundary_starts_loop_and_enters_backlog_phase(self):
        run, loop_id = self.file_and_start_loop()
        state = self.p.state(run)
        self.assertEqual(state["phase"], "backlog")
        self.assertEqual(state["current"]["loop_run"], loop_id)
        self.assertEqual(state["sessions"][S1]["loop_run"], loop_id)
        self.assertEqual(state["items"]["003"]["loop_run"], loop_id)
        self.assertIsNone(state["current"]["next"])
        loop = json.loads((self.p.loop_runs_dir / f"{loop_id}.json").read_text(encoding="utf-8"))
        self.assertEqual(loop["auto_run"], run)
        self.assertEqual([row["id"] if isinstance(row, dict) else row for row in loop["queue"]], ["003"])

    def test_loop_candidate_recorded_in_backlog_phase_only(self):
        self.p.two_session_plan()
        run = self.start(self.p)
        before = self.p.state_path(run).read_bytes()
        code, _lines, _payload = self.p.auto("--loop-candidate", "--run", run, "--label", "x", "--class", "bug")
        self.assertEqual(code, 1)
        self.assertEqual(self.p.state_path(run).read_bytes(), before)

        p = self.p = self.new_project()
        run, loop_id = self.file_and_start_loop()
        code, _lines, payload = p.auto("--loop-candidate", "--run", run, "--label", "stray error", "--class", "error",
                                       "--claim", "a check failed", "--source", "003")
        self.assertEqual(code, 0, payload)
        state = p.state(run)
        self.assertEqual(len(state["loop_candidates"]), 1)
        row = state["loop_candidates"][0]
        self.assertEqual((row["label"], row["class"], row["claim"], row["source"], row["loop_run"]),
                         ("stray error", "error", "a check failed", "003", loop_id))
        self.assertEqual(state["history"][-1]["event"], "loop-candidate")

    def record_loop_candidates(self, *labels: str) -> tuple[str, str]:
        """Record each label in the backlog phase, end the loop and commit. Returns (run, loop run id)."""
        run, loop_id = self.file_and_start_loop()
        for label in labels:
            code, _lines, payload = self.p.auto("--loop-candidate", "--run", run, "--label", label, "--class", "bug",
                                                "--claim", f"{label} is\nwrong", "--source", "003 scripts/helper.py")
            self.assertEqual(code, 0, payload)
        self.p.finish_loop(loop_id, {"003": "COMPLETE"})
        self.p.git_commit_all()
        return run, loop_id

    def printed_labels(self, lines: list[str]) -> list[str]:
        return [line.removeprefix("- label: ") for line in lines if line.startswith("- label: ")]

    def test_enter_prints_each_untaken_loop_candidate_until_a_boundary_takes_it(self):
        run, loop_id = self.record_loop_candidates("one stray", "two stray")
        code, lines, payload = self.p.auto("--enter", "--run", run)
        self.assertEqual(code, 0, payload)
        start = lines.index("Loop candidates: 2 not filed, 2 printed, free item slots 4")
        self.assertEqual(lines[start + 1:start + 6], [
            "- label: loop-candidate-1-one-stray", "  class: bug", "  claim: one stray is wrong",
            f"  source: {payload['orchestration']} {S2}, backlog loop {loop_id}, 003 scripts/helper.py",
            "  blocks-session: no"])
        self.assertIn(S2, lines[start + 4])
        # The printed text is a candidates file as it stands: the counter reads one block for each row.
        printed = self.p.inputs / "printed.md"
        printed.write_text("\n".join(lines) + "\n", encoding="utf-8")
        self.assertEqual(auto_run.candidate_labels(printed), ["loop-candidate-1-one-stray", "loop-candidate-2-two-stray"])
        # A stop before filing prints both again. A session that takes one leaves the other for later.
        self.p.auto("--stop", "--run", run, "--reason", "other")
        self.assertEqual(self.printed_labels(self.p.auto("--enter", "--run", run)[1]), ["loop-candidate-1-one-stray", "loop-candidate-2-two-stray"])
        self.assertEqual(self.p.auto("--admit", "--run", run, "--count", "1")[0], 0)
        self.p.file_item("004", S2, needs_plan=True)
        self.p.auto("--stop", "--run", run, "--reason", "other")
        self.assertEqual(self.printed_labels(self.p.auto("--enter", "--run", run)[1]), [], "printed after filing")
        code, _lines, payload = self.p.auto("--boundary", "--run", run, "--outcome", "INCOMPLETE",
                                            "--candidates-file", str(self.p.candidates("loop-candidate-1-one-stray")))
        self.assertEqual(code, 0, payload)
        self.assertEqual([row.get("taken_by") for row in self.p.state(run)["loop_candidates"]], [S2, None])
        self.assertEqual(self.printed_labels(self.p.auto("--enter", "--run", run)[1]), ["loop-candidate-2-two-stray"])

    def test_a_printed_label_is_a_safe_file_and_agent_name(self):
        # The filing path names a design file `{label}-design.md` and an agent `planner-{label}`, at most 64 characters.
        texts = ("scripts/helper.py: drops a row", "x" * 90, "\u0444\u0430\u0439\u043b", "a. " + "b" * 27 + " c")
        run, _loop_id = self.record_loop_candidates(*texts)
        code, lines, payload = self.p.auto("--enter", "--run", run)
        self.assertEqual(code, 0, payload)
        labels = self.printed_labels(lines)
        self.assertEqual(labels, ["loop-candidate-1-scripts-helper-py-drops-a-row", "loop-candidate-2-" + "x" * 30,
                                  "loop-candidate-3", "loop-candidate-4-a-" + "b" * 27])
        for label in labels:
            with self.subTest(label=label):
                self.assertRegex(f"planner-{label}", r"\A[A-Za-z0-9][A-Za-z0-9-]{0,63}\Z")
        for number in range(4, 8):
            self.p.file_item(f"{number:03}", S2, needs_plan=True)
        code, _lines, payload = self.p.auto("--boundary", "--run", run, "--outcome", "INCOMPLETE",
                                            "--candidates-file", str(self.p.candidates(*labels)))
        self.assertEqual(code, 0, payload)
        self.assertEqual([row.get("taken_by") for row in self.p.state(run)["loop_candidates"]], [S2] * 4)

    def test_a_loop_candidate_with_no_claim_shows_its_label_text(self):
        run, loop_id = self.file_and_start_loop()
        self.assertEqual(self.p.auto("--loop-candidate", "--run", run, "--label", "helper.py drops a row",
                                     "--class", "bug")[0], 0)
        self.p.finish_loop(loop_id, {"003": "COMPLETE"})
        self.p.git_commit_all()
        self.assertIn("  claim: helper.py drops a row", self.p.auto("--enter", "--run", run)[1])

    def test_enter_prints_no_more_loop_candidates_than_the_free_item_slots(self):
        run, _loop_id = self.record_loop_candidates("one", "two", "three")
        state = self.p.state(run)
        for filed, cap, slots in ((1, 20, 4), (9, 20, 3), (11, 20, 1), (12, 20, 0), (19, 20, 0), (17, 0, 4)):
            with self.subTest(filed=filed, cap=cap):
                state["counters"]["items_filed"], state["caps"]["max_items"] = filed, cap
                self.p.state_path(run).write_text(json.dumps(state), encoding="utf-8")
                code, lines, payload = self.p.auto("--enter", "--run", run)
                self.assertEqual(code, 0, payload)
                shown = min(3, slots)
                self.assertIn(f"Loop candidates: 3 not filed, {shown} printed, free item slots {slots}", lines)
                self.assertEqual(self.printed_labels(lines), [f"loop-candidate-{n}-{name}" for n, name in enumerate(("one", "two", "three"), 1)][:shown])

    def test_loop_candidates_leave_a_second_attempt_room_for_its_own_findings(self):
        run, _loop_id = self.record_loop_candidates(*(f"stray {n}" for n in range(7)))
        labels = self.printed_labels(self.p.auto("--enter", "--run", run)[1])
        self.assertEqual(len(labels), 4)
        self.assertEqual(self.p.auto("--admit", "--run", run, "--count", "4")[0], 0)
        for number in range(4, 8):
            self.p.file_item(f"{number:03}", S2, needs_plan=True)
        code, _lines, payload = self.p.auto("--boundary", "--run", run, "--outcome", "INCOMPLETE",
                                            "--candidates-file", str(self.p.candidates(*labels)))
        self.assertEqual(code, 0, payload)
        code, lines, payload = self.p.auto("--enter", "--run", run)
        self.assertEqual((code, payload["session"], payload["attempt"]), (0, S2, 2), payload)
        self.assertIn("Loop candidates: 3 not filed, 0 printed, free item slots 0", lines)
        self.assertEqual(self.p.auto("--admit", "--run", run, "--count", "4")[0], 0)

    def test_a_refused_tool_call_of_the_loop_reaches_the_refused_flag(self):
        # A run never assumes an answer to a refused tool call, so its filed id has to reach --refused.
        handlers = Path(auto_run.__file__).resolve().parent.parent / "handlers"
        part = (handlers / "run-Part-2-AutoRun.md").read_text(encoding="utf-8")
        loop = (handlers / "backlog-Part-2-LoopMode.md").read_text(encoding="utf-8")
        start = "`Refused tool call:`"
        capture = next(line for line in part.splitlines() if line.startswith("5. In the backlog phase"))
        filing = part.split("\n## Filing\n")[1].split("\n---\n")[0]
        row = next(line for line in loop.splitlines() if line.startswith("| Phase 7 follow-up candidates |"))
        for name, text in (("capture", capture), ("filing", filing), ("loop row", row)):
            with self.subTest(name):
                self.assertIn(start, text)
        self.assertRegex(filing, rf"{start}[^.]*`--refused`")

    def test_a_refused_tool_call_of_the_loop_counts_by_its_row_when_the_block_is_reworded(self):
        self.p.write_config(LAND_KEY_OFF + "  auto_run_questions: assume\n")
        run, loop_id = self.file_and_start_loop()
        self.assertEqual(self.p.auto("--loop-candidate", "--run", run, "--label", "write", "--class", "error",
                                     "--claim", "Refused tool call: Write to settings.json")[0], 0)
        self.p.finish_loop(loop_id, {"003": "COMPLETE"})
        self.p.git_commit_all()
        self.assertEqual(self.p.auto("--enter", "--run", run)[0], 0)
        item = self.p.file_item("004", S2, questions=("B. the change is smaller",))
        self.p.set_row(1, DONE)
        before = (item.read_bytes(), self.p.state_path(run).read_bytes())
        # `candidates` writes the claim "a defect", so only the row of the loop names the refusal.
        args = ("--boundary", "--run", run, "--outcome", "COMPLETE",
                "--candidates-file", str(self.p.candidates("loop-candidate-1-write")))
        code, _lines, payload = self.p.auto(*args)
        self.assertEqual(code, 1, payload)
        self.assertIn("loop-candidate-1-write", payload["error"])
        self.assertIn("same label in the fact sheet", payload["error"])
        block = self.p.candidates("loop-candidate-1-write")
        self.assertEqual(auto_run.refused_candidates(block, self.p.state(run), ["loop-candidate-1"]), [])
        self.assertEqual((item.read_bytes(), self.p.state_path(run).read_bytes()), before)
        code, _lines, payload = self.p.auto(*args, "--refused", "004")
        self.assertEqual(code, 0, payload)
        self.assertEqual(payload["assumed"], {})

    def test_a_loop_candidate_that_an_open_item_covers_is_retired_and_stops_nothing(self):
        run, _loop_id = self.record_loop_candidates("stray")
        self.open_item(run)
        self.assertEqual(self.p.auto("--enter", "--run", run)[0], 0)
        self.p.set_row(1, DONE)
        sheet = self.p.factsheet(("loop-candidate-1-stray", "DUPLICATE", "002 covers it"))
        code, lines, payload = self.p.auto("--boundary", "--run", run, "--outcome", "COMPLETE", "--factsheet", str(sheet),
                                           "--candidates-file", str(self.p.candidates("loop-candidate-1-stray")))
        self.assertEqual(code, 0, payload)
        self.assertEqual(payload["retired"], ["loop-candidate-1-stray"])
        self.assertFalse(any(line.startswith("Loop candidate not filed:") for line in lines), lines)

    def test_a_finding_the_loop_reports_again_is_one_candidate_until_it_is_filed(self):
        run, loop_id = self.file_and_start_loop()
        finding = ("--loop-candidate", "--run", run, "--label", "stray", "--class", "bug", "--source", "notes.md")
        for claim, count in (("it is wrong", 1), ("it is\nwrong", 1), ("it is slow", 2)):
            with self.subTest(claim=claim):
                code, _lines, payload = self.p.auto(*finding, "--claim", claim)
                self.assertEqual((code, payload["loop_candidates"]), (0, count), payload)
        state = self.p.state(run)
        state["loop_candidates"][0]["taken_by"] = S1
        self.p.state_path(run).write_text(json.dumps(state), encoding="utf-8")
        # A filed finding that comes back may mean a failed fix, so the next session judges it.
        self.assertEqual(self.p.auto(*finding, "--claim", "it is wrong")[2]["loop_candidates"], 3)
        self.p.finish_loop(loop_id, {"003": "COMPLETE"})
        self.p.git_commit_all()
        self.assertEqual(self.printed_labels(self.p.auto("--enter", "--run", run)[1]),
                         ["loop-candidate-2-stray", "loop-candidate-3-stray"])

    def open_item(self, run: str) -> None:
        """Give the run an open item 002."""
        state = self.p.state(run)
        state["items"]["002"] = {"session": S1, "blocks_session": False, "loop_outcome": "SKIPPED", "loop_run": None,
                                 "closed": False, "repeats": 0}
        self.p.state_path(run).write_text(json.dumps(state), encoding="utf-8")

    def test_a_finding_of_the_session_is_never_taken_for_a_loop_candidate(self):
        # The session's own finding has the loop's label, and a number the loop never gave.
        for label in ("stray", "loop-candidate-7-stray", "loop-candidate-0-stray", "loop-candidate-11-stray"):
            with self.subTest(label=label):
                self.p = self.new_project()
                run, _loop_id = self.record_loop_candidates("stray")
                self.open_item(run)
                self.assertEqual(self.p.auto("--enter", "--run", run)[0], 0)
                sheet = self.p.factsheet((label, "DUPLICATE", "002 covers it"))
                result = self.p.auto("--boundary", "--run", run, "--outcome", "INCOMPLETE", "--factsheet", str(sheet),
                                     "--candidates-file", str(self.p.candidates(label)))
                self.assert_stopped(self.p, run, result, "item-failed-twice", "boundary")
                self.assertIn("Loop candidate not filed: loop-candidate-1-stray (bug): stray is wrong", result[1])

    def test_a_retried_boundary_still_retires_the_loop_candidate_it_took(self):
        run, _loop_id = self.record_loop_candidates("stray", "left out")
        self.open_item(run)
        self.assertEqual(self.p.auto("--enter", "--run", run)[0], 0)
        self.p.file_item("004", S2)
        self.p.set_row(1, DONE)
        self.p.index_path.unlink()
        sheet = self.p.factsheet(("loop-candidate-1-stray", "DUPLICATE", "002 covers it"))
        args = ("--boundary", "--run", run, "--outcome", "COMPLETE", "--factsheet", str(sheet),
                "--candidates-file", str(self.p.candidates("loop-candidate-1-stray", "own")))
        result = self.p.auto(*args)
        self.assert_stopped(self.p, run, result, "loop-start-failed", "boundary")
        self.assertEqual([line for line in result[1] if line.startswith("Loop candidate not filed:")],
                         ["Loop candidate not filed: loop-candidate-2-left-out (bug): left out is wrong"])
        self.p.write_index()
        code, _lines, payload = self.p.auto(*args)
        self.assertEqual(code, 0, payload)
        self.assertEqual(payload["retired"], ["loop-candidate-1-stray"])

    def test_a_stop_of_the_boundary_does_not_call_a_filed_loop_candidate_unfiled(self):
        run, _loop_id = self.record_loop_candidates("stray")
        self.open_item(run)
        self.assertEqual(self.p.auto("--enter", "--run", run)[0], 0)
        self.p.file_item("004", S2, needs_plan=True)
        sheet = self.p.factsheet(("own", "DUPLICATE", "002 covers it"))
        result = self.p.auto("--boundary", "--run", run, "--outcome", "INCOMPLETE", "--factsheet", str(sheet),
                             "--candidates-file", str(self.p.candidates("loop-candidate-1-stray", "own")))
        self.assert_stopped(self.p, run, result, "item-failed-twice", "boundary")
        self.assertFalse([line for line in result[1] if line.startswith("Loop candidate not filed:")], result[1])

    def test_a_stop_between_filing_and_boundary_says_that_filing_ran(self):
        note = "Filing ran in the open attempt: its candidates file shows which of these loop candidates it holds"
        run, _loop_id = self.record_loop_candidates("stray")
        self.assertEqual(self.p.auto("--enter", "--run", run)[0], 0)
        before = self.p.auto("--stop", "--run", run, "--reason", "other")[1]
        self.assertIn("Loop candidate not filed: loop-candidate-1-stray (bug): stray is wrong", before)
        self.assertNotIn(note, before)
        self.assertEqual(self.p.auto("--enter", "--run", run)[0], 0)
        self.assertEqual(self.p.auto("--admit", "--run", run, "--count", "1")[0], 0)
        after = self.p.auto("--stop", "--run", run, "--reason", "push-refused")[1]
        self.assertIn(note, after)

    def test_a_run_that_ends_names_each_unfiled_loop_candidate(self):
        run, _loop_id = self.record_loop_candidates("stray")
        self.p.set_row(1, DONE)
        self.p.git_commit_all()
        code, lines, payload = self.p.auto("--enter", "--run", run)
        self.assertEqual(code, 0, payload)
        self.assert_marker(lines, payload, "done")
        self.assertIn("Loop candidate not filed: loop-candidate-1-stray (bug): stray is wrong", lines)
        self.assertEqual(self.printed_labels(lines), [])

    def test_the_part_files_the_printed_loop_candidates(self):
        part = Path(auto_run.__file__).resolve().parent.parent / "handlers" / "run-Part-2-AutoRun.md"
        filing = part.read_text(encoding="utf-8").split("\n## Filing\n")[1].split("\n---\n")[0]
        for text in ("`Loop candidates:`", "Copy the `label:` line verbatim", "after Step 1.3", "stop summary"):
            with self.subTest(text=text):
                self.assertIn(text, filing)
        # The count fits the slots before the script reads it: a count above a cap stops the run.
        first = next(line for line in filing.splitlines() if line.startswith("1. "))
        self.assertLess(first.index("above the `free item slots` number"), first.index("--admit"))

    def test_enter_after_loop_reconciles_closed_item(self):
        run, loop_id = self.file_and_start_loop()
        self.p.finish_loop(loop_id, {"003": "COMPLETE"})
        self.p.git_commit_all()
        code, lines, payload = self.p.auto("--enter", "--run", run)
        self.assertEqual(code, 0, payload)
        self.assertIn("item 003: loop outcome COMPLETE", lines)
        state = self.p.state(run)
        self.assertEqual(state["phase"], "run")
        self.assertEqual(state["current"]["session"], S2)
        self.assertEqual(state["items"]["003"]["loop_outcome"], "COMPLETE")
        self.assertEqual(state["items"]["003"]["closed"], True)
        self.assertEqual(state["counters"]["items_closed"], 1)
        self.assertIsNone(state["current"]["loop_run"])

    def test_enter_after_last_backlog_phase_ends_run_on_plan_complete(self):
        self.p.one_session_plan()
        run = self.start(self.p)
        self.p.file_item("003", S1)
        self.p.set_row(0, DONE)
        code, _lines, payload = self.p.auto("--boundary", "--run", run, "--outcome", "COMPLETE",
                                            "--candidates-file", str(self.p.candidates("one")))
        self.assertEqual(code, 0, payload)
        self.assertEqual(self.p.state(run)["phase"], "backlog")
        self.p.finish_loop(payload["loop_run"], {"003": "COMPLETE"})
        self.p.git_commit_all()
        code, lines, payload = self.p.auto("--enter", "--run", run)
        # A finished plan is a normal end at --enter too: exit 0, phase done, and a stop record.
        self.assertEqual(code, 0, payload)
        self.assertEqual(payload["stop"], "plan-complete")
        self.assert_marker(lines, payload, "done")
        state = self.p.state(run)
        self.assertEqual(state["phase"], "done")
        self.assertIsNotNone(state["ended"])
        self.assertEqual(state["stop"]["reason"], "plan-complete")
        self.assertEqual(state["stop"]["open_items"], [])
        self.assertEqual(state["stop"]["subcommand"], "enter")
        self.assertEqual(state["items"]["003"]["closed"], True)
        self.assertEqual(state["counters"]["items_closed"], 1)
        # The end also writes its land row, the last event. The key is off here.
        self.assertEqual([row["event"] for row in state["history"][-2:]], ["enter", "land"])
        self.assertTrue(state["history"][-1]["detail"].startswith("disabled: "), state["history"][-1])
        self.assertEqual(payload["land"], "disabled")
        self.assertIn("Land: pushed nothing: context.auto_run_land is off", lines)
        self.assertTrue(lines[-2].startswith("Land:"), lines)
        self.assertEqual(state["seq"], len(state["history"]))

    def test_enter_refuses_uncommitted_backlog_phase(self):
        run, loop_id = self.file_and_start_loop()
        self.p.git_commit_all()
        self.p.finish_loop(loop_id, {"003": "COMPLETE"})
        # The backlog phase leaves its item edit uncommitted. The run files are not such a path.
        item = self.p.backlog_dir / "003-INFRA-fixture-item.md"
        with open(item, "a", encoding="utf-8") as handle:
            handle.write("\nClosed by the backlog loop.\n")
        before = self.p.state_path(run).read_bytes()
        code, _lines, payload = self.p.auto("--enter", "--run", run)
        self.assertEqual(code, 4, payload)
        self.assertEqual(payload["error"], "backlog-phase-uncommitted")
        self.assertIn("planwise/Backlog/003-INFRA-fixture-item.md", payload["paths"])
        self.assertEqual(self.p.state_path(run).read_bytes(), before)

    def test_enter_refuses_unfinished_loop(self):
        run, _loop_id = self.file_and_start_loop()
        self.p.git_commit_all()
        before = self.p.state_path(run).read_bytes()
        code, _lines, payload = self.p.auto("--enter", "--run", run)
        self.assertEqual(code, 1, payload)
        self.assertIn("has not ended", payload["error"])
        self.assertEqual(self.p.state_path(run).read_bytes(), before)

    def test_enter_blocking_item_left_open_stops_run(self):
        run, loop_id = self.file_and_start_loop(blocking=True)
        self.assertEqual(self.p.state(run)["items"]["003"]["blocks_session"], True)
        self.p.finish_loop(loop_id, {"003": "NOT_STARTED"})
        self.p.git_commit_all()
        result = self.p.auto("--enter", "--run", run)
        state = self.assert_stopped(self.p, run, result, "blocking-item-open", "enter")
        self.assertEqual(result[2]["items"], ["003"])
        self.assertEqual(state["items"]["003"]["loop_outcome"], "NOT_STARTED")
        self.assertEqual(state["items"]["003"]["closed"], False)


class StopAndStatusTests(_AutoRunBase):
    def _stop(self, reason: str) -> None:
        self.p.two_session_plan()
        run = self.start(self.p)
        code, lines, payload = self.p.auto("--stop", "--run", run, "--reason", reason, "--detail", "one line")
        self.assertEqual(code, 0, payload)
        self.assertEqual(payload["stop"], reason)
        self.assertEqual(payload["resume"], f"/planwise run --auto-resume {run}")
        self.assertEqual(lines[0], f"STOPPED: {reason}: one line")
        self.assert_marker(lines, payload, "stopped")
        state = self.p.state(run)
        self.assertEqual(state["phase"], "stopped")
        self.assertEqual(state["stop"]["reason"], reason)
        self.assertEqual(state["stop"]["detail"], "one line")
        self.assertEqual(state["history"][-1]["event"], "stop:stop")
        before = self.p.state_path(run).read_bytes()
        self.assertEqual(self.p.auto("--stop", "--run", run, "--reason", reason)[0], 1)
        self.assertEqual(self.p.state_path(run).read_bytes(), before)

    def test_stop_critical_question_records_stop(self):
        self._stop("critical-question")

    def test_stop_push_refused_records_stop(self):
        self._stop("push-refused")

    def test_status_prints_plain_lines_without_marker(self):
        code, lines, payload = self.p.auto("--status")
        self.assertEqual((code, lines, payload), (0, ["No auto runs."], {"runs": []}))
        self.p.two_session_plan()
        run = self.start(self.p)
        code, lines, payload = self.p.auto("--status", "--run", run)
        self.assertEqual(code, 0, payload)
        self.assertEqual(payload["record"], self.p.state(run))
        self.assertFalse([line for line in lines if line.startswith(auto_run.MARKER_PREFIX)])
        self.assertIn(f"current session: {S1}", lines)
        code, lines, payload = self.p.auto("--status")
        self.assertEqual(code, 0)
        self.assertEqual([row["run"] for row in payload["runs"]], [run])
        self.assertEqual(lines, [f"{run}: phase run, plan {PLAN_ARG}"])


class StateFileAndUsageTests(_AutoRunBase):
    def refused_saves(self):
        """Every replace is refused, as for a file another process holds."""
        sim = self.enterContext(simulated_errors())
        for patcher in (mock.patch.object(os, "replace", side_effect=sim.side_effect(PermissionError("held"))),
                        mock.patch("atomic_replace.time.sleep")):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_a_refused_first_save_is_an_error_line_and_leaves_no_run_file(self):
        self.p.two_session_plan()
        self.refused_saves()
        code, _lines, payload = self.p.auto("--init", "--plan", PLAN_ARG)
        self.assertEqual(code, 1, payload)
        self.assertIn("held", payload["error"])
        self.assertEqual(list(self.p.runs_dir.iterdir()), [])

    def test_a_refused_later_save_is_an_error_line_and_keeps_the_file(self):
        self.p.two_session_plan()
        run = self.init(self.p)
        before = self.p.state_path(run).read_bytes()
        self.refused_saves()
        code, _lines, payload = self.p.auto("--stop", "--run", run, "--reason", "other")
        self.assertEqual(code, 1, payload)
        self.assertIn("held", payload["error"])
        self.assertEqual(self.p.state_path(run).read_bytes(), before)

    def test_a_state_file_that_is_not_utf_8_exits_2(self):
        self.p.two_session_plan()
        run = self.init(self.p)
        self.p.state_path(run).write_bytes(b"\xff\xfe")
        code, _lines, payload = self.p.auto("--enter", "--run", run)
        self.assertEqual(code, 2, payload)
        self.assertIn("unreadable", payload["error"])

    def test_missing_state_file_exits_2(self):
        code, _lines, payload = self.p.auto("--enter", "--run", "20260101-000000")
        self.assertEqual(code, 2, payload)
        self.assertIn("missing", payload["error"])

    def test_truncated_state_file_exits_2_and_is_not_touched(self):
        self.p.two_session_plan()
        run = self.init(self.p)
        path = self.p.state_path(run)
        # Truncate the file the script wrote: a half-written file must never be rewritten.
        path.write_bytes(path.read_bytes()[:40])
        before = path.read_bytes()
        for argv in (("--enter",), ("--admit", "--count", "1"), ("--boundary", "--outcome", "COMPLETE"),
                     ("--stop", "--reason", "other"), ("--status",)):
            with self.subTest(argv=argv):
                code, _lines, payload = self.p.auto(argv[0], "--run", run, *argv[1:])
                self.assertEqual(code, 2, payload)
                self.assertEqual(path.read_bytes(), before)

    def test_usage_errors_exit_1(self):
        for argv in ((), ("--init", "--status"), ("--status", "--no-such-flag")):
            with self.subTest(argv=argv):
                code, _lines, payload = self.p.auto(*argv)
                self.assertEqual(code, 1, payload)
                self.assertIn("error", payload)


class ReviewFindingTests(_AutoRunBase):
    """One case per defect a code review found; each asserts the corrected behaviour."""

    def _loop_over_one_item(self, p: _Project, blocking: bool = False) -> tuple[str, str]:
        p.two_session_plan()
        run = self.start(p)
        p.file_item("003", S1)
        p.set_row(0, DONE)
        args = ["--boundary", "--run", run, "--outcome", "COMPLETE", "--candidates-file", str(p.candidates("one"))]
        if blocking:
            args += ["--blocking", "003"]
        code, _lines, payload = p.auto(*args)
        self.assertEqual(code, 0, payload)
        self.assertEqual(p.state(run)["phase"], "backlog")
        return run, payload["loop_run"]

    def test_duplicate_evidence_citing_session_or_date_is_not_an_item_repeat(self):
        cases = {
            "a session id": ("first seen in DEM-S01-12", 0),
            "a date": ("first seen on 2026-11-12", 0),
            "the filed item id": ("the same defect as open item 012", 1),
        }
        for name, (evidence, expected) in cases.items():
            with self.subTest(evidence=name):
                p = self.new_project()
                p.two_session_plan()
                run = self.start(p)
                p.file_item("012", S1, needs_plan=True)
                p.set_row(0, DONE)
                code, _lines, payload = p.auto("--boundary", "--run", run, "--outcome", "COMPLETE",
                                               "--candidates-file", str(p.candidates("first")))
                self.assertEqual(code, 0, payload)
                self.assertEqual(p.auto("--enter", "--run", run)[0], 0)
                facts = p.factsheet(("again", "DUPLICATE", evidence))
                code, _lines, payload = p.auto("--boundary", "--run", run, "--outcome", "INCOMPLETE",
                                               "--candidates-file", str(p.candidates("again")),
                                               "--factsheet", str(facts))
                self.assertEqual(code, expected, payload)
                if expected:
                    self.assertEqual(payload["stop"], "item-failed-twice")
                else:
                    self.assertIsNone(p.state(run)["stop"])
                    self.assertEqual(p.state(run)["items"]["012"]["repeats"], 0)

    def test_enter_on_run_stopped_in_backlog_phase_reconciles_loop_first(self):
        run, loop_id = self._loop_over_one_item(self.p, blocking=True)
        self.assertEqual(self.p.auto("--stop", "--run", run, "--reason", "other")[0], 0)
        self.p.finish_loop(loop_id, {"003": "COMPLETE"})
        self.p.git_commit_all()
        code, _lines, payload = self.p.auto("--enter", "--run", run)
        self.assertEqual(code, 0, payload)
        state = self.p.state(run)
        self.assertEqual(state["phase"], "run")
        self.assertEqual(state["items"]["003"]["closed"], True)
        self.assertEqual(state["items"]["003"]["loop_outcome"], "COMPLETE")
        self.assertEqual(state["current"]["session"], S2)

    def test_admit_counts_items_admitted_earlier_in_the_session(self):
        self.p.two_session_plan()
        run = self.start(self.p, "--max-items", "20")
        ids = [f"{n:03d}" for n in range(101, 116)]
        for item_id in ids:
            self.p.file_item(item_id, S1, needs_plan=True)
        self.p.set_row(0, DONE)
        code, _lines, payload = self.p.auto("--boundary", "--run", run, "--outcome", "COMPLETE",
                                            "--candidates-file", str(self.p.candidates(*ids)))
        self.assertEqual(code, 0, payload)
        self.assertEqual(self.p.auto("--enter", "--run", run)[0], 0)
        self.assertEqual(self.p.state(run)["counters"]["items_filed"], 15)
        self.assertEqual(self.p.auto("--admit", "--run", run, "--count", "4")[0], 0)
        state = self.assert_stopped(self.p, run, self.p.auto("--admit", "--run", run, "--count", "4"),
                                    "item-cap-reached", "admit")
        self.assertEqual(state["sessions"][S2]["admitted"], 4)

    def test_incomplete_twice_stop_leaves_no_unclosable_blocking_item(self):
        self.p.two_session_plan()
        run = self.start(self.p)
        self.assertEqual(self.p.auto("--boundary", "--run", run, "--outcome", "INCOMPLETE")[0], 0)
        self.assertEqual(self.p.auto("--enter", "--run", run)[0], 0)
        self.p.file_item("003", S1)
        self.assert_stopped(
            self.p, run,
            self.p.auto("--boundary", "--run", run, "--outcome", "INCOMPLETE",
                        "--candidates-file", str(self.p.candidates("one")), "--blocking", "003"),
            "session-incomplete-twice", "boundary")
        code, _lines, payload = self.p.auto("--enter", "--run", run)
        self.assertNotEqual(payload.get("stop"), "blocking-item-open", payload)
        self.assertEqual(code, 0, payload)

    def test_uncommitted_check_ignores_baseline_and_run_files(self):
        self.p.two_session_plan()
        self.p.git_commit_all()
        baseline = self.p.root / "notes-before-the-run.txt"
        baseline.write_text("dirty before the run\n", encoding="utf-8")
        run, loop_id = self._loop_over_one_item(self.p)
        self.p.finish_loop(loop_id, {"003": "COMPLETE"})
        self.p.git_commit_all(baseline.name, "planwise/Plans/Plan-Runs", "planwise/Backlog/Backlog-Runs")
        before = self.p.state_path(run).read_bytes()
        (self.p.root / "new-after-the-loop.txt").write_text("dirty from the backlog phase\n", encoding="utf-8")
        code, _lines, payload = self.p.auto("--enter", "--run", run)
        self.assertEqual(code, 4, payload)
        self.assertEqual(payload["paths"], ["new-after-the-loop.txt"])
        self.assertEqual(self.p.state_path(run).read_bytes(), before)
        self.p.git_commit_all(baseline.name, "planwise/Plans/Plan-Runs", "planwise/Backlog/Backlog-Runs")
        code, _lines, payload = self.p.auto("--enter", "--run", run)
        self.assertEqual(code, 0, payload)

    def test_missing_master_plan_stops_run_not_plan_complete(self):
        for subcommand in ("enter", "boundary"):
            with self.subTest(subcommand=subcommand):
                p = self.new_project()
                p.two_session_plan()
                run = self.init(p) if subcommand == "enter" else self.start(p)
                (p.plan_dir / "DEM-Master-Plan.md").unlink()
                argv = ["--enter"] if subcommand == "enter" else ["--boundary", "--outcome", "COMPLETE"]
                code, _lines, payload = p.auto(argv[0], "--run", run, *argv[1:])
                self.assertEqual(code, 1, payload)
                self.assertNotEqual(payload.get("stop"), "plan-complete")
                state = p.state(run)
                self.assertEqual(state["phase"], "stopped")
                self.assertNotEqual(state["stop"]["reason"], "plan-complete")

    def test_max_items_zero_means_unlimited_at_admit(self):
        self.p.two_session_plan()
        run = self.start(self.p, "--max-items", "0")
        code, _lines, payload = self.p.auto("--admit", "--run", run, "--count", "1")
        self.assertEqual(code, 0, payload)
        self.assertEqual(self.p.state(run)["sessions"][S1]["admitted"], 1)

    def test_status_reports_sessions_entered_against_the_cap(self):
        self.p.two_session_plan()
        run = self.start(self.p, "--max-sessions", "3")
        code, lines, payload = self.p.auto("--status", "--run", run)
        self.assertEqual(code, 0, payload)
        self.assertTrue(any("sessions entered 1 of 3" in line for line in lines), lines)

    def test_init_refuses_while_a_stopped_resumable_run_exists(self):
        self.p.two_session_plan()
        run = self.start(self.p)
        self.assertEqual(self.p.auto("--stop", "--run", run, "--reason", "other")[0], 0)
        code, _lines, payload = self.p.auto("--init", "--plan", PLAN_ARG)
        self.assertEqual(code, 1, payload)
        self.assertEqual(payload["resume"], f"/planwise run --auto-resume {run}")
        self.assertEqual(self.p.run_files(), [f"{run}.json"])


class AttemptTests(_AutoRunBase):
    """Each attempt of a session has its own number, candidates file and run-cap reading."""

    def test_enter_prints_the_attempt_and_a_checkpoint_keeps_it(self):
        self.p.two_session_plan()
        run = self.init(self.p)
        code, lines, payload = self.p.auto("--enter", "--run", run)
        self.assertEqual(code, 0, payload)
        self.assertIn("Attempt: 1", lines)
        self.assertEqual(self.p.auto("--boundary", "--run", run, "--outcome", "CHECKPOINT")[0], 0)
        code, lines, payload = self.p.auto("--enter", "--run", run)
        self.assertIn("Attempt: 1", lines)
        self.assertEqual(payload["attempt"], 1)
        self.assertEqual(self.p.auto("--boundary", "--run", run, "--outcome", "INCOMPLETE")[0], 0)
        code, lines, payload = self.p.auto("--enter", "--run", run)
        self.assertIn("Attempt: 2", lines)
        self.assertEqual(payload["attempt"], 2)

    def test_second_attempt_run_cap_ignores_the_first_attempt_retired_labels(self):
        self.p.two_session_plan()
        run = self.start(self.p, "--max-items", "3")
        self.assertEqual(self.p.auto("--admit", "--run", run, "--count", "1")[0], 0)
        facts = self.p.factsheet(("first", "RESOLVED", "fixed in place"))
        code, _lines, payload = self.p.auto("--boundary", "--run", run, "--outcome", "INCOMPLETE",
                                            "--candidates-file", str(self.p.candidates("first")),
                                            "--factsheet", str(facts))
        self.assertEqual(code, 0, payload)
        self.assertEqual(self.p.auto("--enter", "--run", run)[0], 0)
        code, _lines, payload = self.p.auto("--admit", "--run", run, "--count", "3")
        self.assertEqual(code, 0, payload)
        self.assertEqual(self.p.state(run)["sessions"][S1]["admitted"], 4)

    def test_boundary_with_no_candidates_needs_no_factsheet(self):
        self.p.two_session_plan()
        run = self.start(self.p)
        self.p.set_row(0, DONE)
        code, _lines, payload = self.p.auto("--boundary", "--run", run, "--outcome", "COMPLETE")
        self.assertEqual(code, 0, payload)
        self.assertEqual(payload["candidates"], 0)

    def test_resume_after_a_stop_keeps_the_open_attempt_and_its_candidates(self):
        self.p.two_session_plan()
        run = self.start(self.p)
        blocks = self.p.candidates("one", "two")
        self.assertEqual(self.p.auto("--stop", "--run", run, "--reason", "other")[0], 0)
        code, lines, payload = self.p.auto("--enter", "--run", run)
        self.assertEqual(code, 0, payload)
        self.assertIn("Attempt: 1", lines)
        self.assertEqual(payload["attempt"], 1)
        self.p.set_row(0, DONE)
        self.assert_stopped(self.p, run, self.p.auto("--boundary", "--run", run, "--outcome", "COMPLETE",
                                                     "--candidates-file", str(blocks)),
                            "candidate-count-mismatch", "boundary")

    def test_resume_after_a_stop_keeps_items_filed_before_the_stop(self):
        self.p.two_session_plan()
        run = self.start(self.p)
        self.assertEqual(self.p.auto("--admit", "--run", run, "--count", "1")[0], 0)
        self.p.file_item("003", S1, needs_plan=True)
        # The closeout marks the row COMPLETE before the push that is refused, so the row is
        # DONE before the stop and before the re-entry, as in a real run.
        self.p.set_row(0, DONE)
        self.assertEqual(self.p.auto("--stop", "--run", run, "--reason", "push-refused")[0], 0)
        code, _lines, payload = self.p.auto("--enter", "--run", run)
        self.assertEqual(code, 0, payload)
        self.assertEqual(self.p.state(run)["current"]["session"], S1,
                         "open attempt lost after closeout: the re-entry resolved the next session "
                         "instead of resuming the open attempt")
        self.assertEqual(auto_run.admitted_this_attempt(self.p.state(run), S1), 1)
        code, _lines, payload = self.p.auto("--boundary", "--run", run, "--outcome", "COMPLETE",
                                            "--candidates-file", str(self.p.candidates("one")))
        self.assertEqual(code, 0, payload)
        self.assertEqual(payload["filed"], ["003"])
        state = self.p.state(run)
        self.assertIn("003", state["items"])
        self.assertEqual(state["counters"]["items_filed"], 1)

    def test_session_item_cap_ignores_labels_an_earlier_attempt_retired(self):
        self.p.two_session_plan()
        run = self.start(self.p)
        labels = ("a", "b", "c", "d", "e")
        self.assertEqual(self.p.auto("--admit", "--run", run, "--count", "5")[0], 0)
        facts = self.p.factsheet(*((label, "RESOLVED", "fixed in place") for label in labels))
        code, _lines, payload = self.p.auto("--boundary", "--run", run, "--outcome", "INCOMPLETE",
                                            "--candidates-file", str(self.p.candidates(*labels)),
                                            "--factsheet", str(facts))
        self.assertEqual(code, 0, payload)
        self.assertEqual(self.p.auto("--enter", "--run", run)[0], 0)
        code, _lines, payload = self.p.auto("--admit", "--run", run, "--count", "4")
        self.assertEqual(code, 0, payload)

    def test_read_factsheet_drops_a_heading_with_no_disposition(self):
        facts = self.p.inputs / "preflight.md"
        facts.write_text("### Fact sheet\nwritten by the preflight agent\n\n" + PREFLIGHT_FACTSHEET
                         + "\n### Notes\nEVIDENCE: none\n", encoding="utf-8")
        blocks = auto_run.read_factsheet(facts)
        self.assertEqual([b["LABEL"] for b in blocks], ["two", "one"])
        label_form = self.p.factsheet(("kept", "HOLDS", "none"))
        label_form.write_text("LABEL: bare\n\n" + label_form.read_text(encoding="utf-8"), encoding="utf-8")
        self.assertEqual([b["LABEL"] for b in auto_run.read_factsheet(label_form)], ["bare", "kept"])


REGISTER_TS = Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "hooks" / "register.ts"


class TransitionTests(_AutoRunBase):
    """The stop, resume, checkpoint and filing transitions of one attempt, end to end.

    An attempt stays open from its --enter until a --boundary closes it with COMPLETE or
    INCOMPLETE. A stop or a checkpoint never closes it, and a re-entry resumes it whole.
    """

    def test_resume_after_the_closeout_of_the_last_session_does_not_end_the_run(self):
        self.p.one_session_plan()
        run = self.start(self.p)
        self.assertEqual(self.p.auto("--admit", "--run", run, "--count", "1")[0], 0)
        self.p.file_item("003", S1, needs_plan=True)
        self.p.set_row(0, DONE)
        self.assertEqual(self.p.auto("--stop", "--run", run, "--reason", "push-refused")[0], 0)
        code, _lines, payload = self.p.auto("--enter", "--run", run)
        self.assertNotEqual(payload.get("stop"), "plan-complete",
                            "open attempt lost after closeout: the re-entry ended the run as plan-complete "
                            "before the boundary filed the attempt's items")
        self.assertEqual(code, 0, payload)
        self.assertEqual(self.p.state(run)["current"]["session"], S1)

    def test_resume_after_filing_reports_filing_done(self):
        self.p.two_session_plan()
        run = self.init(self.p)
        code, lines, payload = self.p.auto("--enter", "--run", run)
        self.assertEqual(code, 0, payload)
        self.assertEqual(payload.get("filing"), "pending",
                         "filing runs twice: --enter does not report whether this attempt's filing ran")
        self.assertIn("Filing: pending", lines)
        self.assertEqual(self.p.auto("--admit", "--run", run, "--count", "1")[0], 0)
        self.p.file_item("003", S1, needs_plan=True)
        self.assertEqual(self.p.auto("--stop", "--run", run, "--reason", "other")[0], 0)
        code, lines, payload = self.p.auto("--enter", "--run", run)
        self.assertEqual(code, 0, payload)
        self.assertEqual(payload.get("filing"), "done",
                         "filing runs twice: a resume after filing does not report filing done")
        self.assertIn("Filing: done", lines)
        self.assertEqual(auto_run.admitted_this_attempt(self.p.state(run), S1), 1)

    def test_checkpoint_resume_keeps_the_snapshot_and_the_pending_admissions(self):
        self.p.two_session_plan()
        run = self.start(self.p)
        self.assertEqual(self.p.auto("--admit", "--run", run, "--count", "1")[0], 0)
        self.p.file_item("003", S1, needs_plan=True)
        self.assertEqual(self.p.auto("--boundary", "--run", run, "--outcome", "CHECKPOINT")[0], 0)
        code, lines, payload = self.p.auto("--enter", "--run", run)
        self.assertEqual(code, 0, payload)
        self.assertIn("Attempt: 1", lines)
        state = self.p.state(run)
        self.assertEqual(state["current"]["backlog_snapshot"], list(PRE_EXISTING_ITEMS),
                         "checkpoint resume re-took the backlog snapshot")
        self.assertEqual(auto_run.admitted_this_attempt(state, S1), 1,
                         "checkpoint resume reset this attempt's pending admissions")
        self.assertEqual(state["history"][-1]["detail"], f"{S1} resume attempt 1")
        self.p.set_row(0, DONE)
        code, _lines, payload = self.p.auto("--boundary", "--run", run, "--outcome", "COMPLETE",
                                            "--candidates-file", str(self.p.candidates("one")))
        self.assertEqual(code, 0, payload)
        self.assertEqual(payload["filed"], ["003"])

    def test_an_older_state_file_with_an_outcome_on_a_running_attempt_resumes_it(self):
        self.p.two_session_plan()
        run = self.start(self.p)
        self.assertEqual(self.p.auto("--boundary", "--run", run, "--outcome", "INCOMPLETE")[0], 0)
        code, lines, payload = self.p.auto("--enter", "--run", run)
        self.assertEqual(code, 0, payload)
        self.assertIn("Attempt: 2", lines)
        # An older script left the closed attempt's outcome on the session while the next
        # attempt ran. Write that shape into the file the script produced.
        path = self.p.state_path(run)
        state = self.p.state(run)
        state["sessions"][S1]["outcome"] = "INCOMPLETE"
        path.write_text(json.dumps(state, indent=2), encoding="utf-8")
        self.assertEqual(self.p.auto("--stop", "--run", run, "--reason", "other")[0], 0)
        code, lines, payload = self.p.auto("--enter", "--run", run)
        self.assertEqual(code, 0, payload)
        self.assertEqual(payload["attempt"], 2,
                         "open attempt read from the outcome field: an older state file's outcome "
                         "turned a resume into a new attempt")
        self.assertIn("Attempt: 2", lines)

    def test_enter_on_a_finished_run_exits_0_on_the_done_marker(self):
        self.p.one_session_plan()
        run = self.start(self.p)
        self.p.set_row(0, DONE)
        self.assertEqual(self.p.auto("--boundary", "--run", run, "--outcome", "COMPLETE")[0], 0)
        self.assertEqual(self.p.state(run)["phase"], "done")
        before = self.p.state_path(run).read_bytes()
        code, lines, payload = self.p.auto("--enter", "--run", run)
        self.assertEqual(code, 0, f"enter on a finished run is read as a stop: exit {code}, {payload}")
        self.assert_marker(lines, payload, "done")
        self.assertEqual(self.p.state_path(run).read_bytes(), before)

    def test_a_resume_between_a_failed_loop_start_and_the_retry_counts_the_close_once(self):
        for outcome, counter in (("COMPLETE", "sessions_closed"), ("INCOMPLETE", "incomplete")):
            with self.subTest(outcome=outcome):
                p = self.new_project()
                p.two_session_plan()
                run = self.start(p)
                p.file_item("003", S1)
                p.set_row(0, DONE)
                p.index_path.unlink()
                args = ("--boundary", "--run", run, f"--outcome={outcome}",
                        "--candidates-file", str(p.candidates("one")))
                self.assert_stopped(p, run, p.auto(*args), "loop-start-failed", "boundary")
                p.write_index()
                code, lines, payload = p.auto("--enter", "--run", run)
                self.assertEqual(code, 0, payload)
                self.assertIn("Attempt: 1", lines)
                code, _lines, payload = p.auto(*args)
                self.assertEqual(code, 0, f"double count: the boundary retry after a resume counted the "
                                          f"attempt's close again and stopped: {payload.get('error')}")
                state = p.state(run)
                closes = (state["counters"]["sessions_closed"] if counter == "sessions_closed"
                          else state["sessions"][S1]["incomplete"])
                self.assertEqual(closes, 1, f"double count: the boundary retry after a resume counted the "
                                            f"attempt's close again ({counter} {closes})")
                self.assertEqual(state["counters"]["items_filed"], 1)

    def test_a_retry_with_the_other_outcome_moves_the_counted_close(self):
        for first, retry in (("COMPLETE", "INCOMPLETE"), ("INCOMPLETE", "COMPLETE")):
            with self.subTest(first=first, retry=retry):
                p = self.new_project()
                p.two_session_plan()
                run = self.start(p)
                before = p.state(run)
                closed_before = before["counters"]["sessions_closed"]
                incomplete_before = before["sessions"][S1]["incomplete"]
                p.file_item("003", S1)
                p.set_row(0, DONE)
                p.index_path.unlink()
                tail = ("--candidates-file", str(p.candidates("one")))
                self.assert_stopped(p, run, p.auto("--boundary", "--run", run, f"--outcome={first}", *tail),
                                    "loop-start-failed", "boundary")
                p.write_index()
                code, _lines, payload = p.auto("--enter", "--run", run)
                self.assertEqual(code, 0, payload)
                code, _lines, payload = p.auto("--boundary", "--run", run, f"--outcome={retry}", *tail)
                self.assertEqual(code, 0, payload)
                state = p.state(run)
                closed = state["counters"]["sessions_closed"]
                incomplete = state["sessions"][S1]["incomplete"]
                if retry == "INCOMPLETE":
                    self.assertEqual((closed, incomplete), (closed_before, incomplete_before + 1),
                                     f"wrong counter: a {first} close stayed counted after the retry "
                                     f"closed {retry} (sessions_closed {closed}, incomplete {incomplete})")
                else:
                    self.assertEqual((closed, incomplete), (closed_before + 1, incomplete_before),
                                     f"wrong counter: a {first} close stayed counted after the retry "
                                     f"closed {retry} (sessions_closed {closed}, incomplete {incomplete})")
                self.assertEqual(state["counters"]["items_filed"], 1)

    def test_an_older_stop_row_with_no_counted_outcome_counts_the_close_once(self):
        self.p.two_session_plan()
        run = self.start(self.p)
        self.p.file_item("003", S1)
        self.p.set_row(0, DONE)
        self.p.index_path.unlink()
        tail = ("--candidates-file", str(self.p.candidates("one")))
        self.assert_stopped(self.p, run, self.p.auto("--boundary", "--run", run, "--outcome=COMPLETE", *tail),
                            "loop-start-failed", "boundary")
        # An older script wrote the stop row with no counted outcome. Write that shape.
        path = self.p.state_path(run)
        state = self.p.state(run)
        for row in state["history"]:
            if row["event"] == "stop:boundary":
                row["detail"] = re.sub(r" \(counted [A-Z]+\)\Z", "", row["detail"])
        path.write_text(json.dumps(state, indent=2), encoding="utf-8")
        self.p.write_index()
        self.assertEqual(self.p.auto("--enter", "--run", run)[0], 0)
        code, _lines, payload = self.p.auto("--boundary", "--run", run, "--outcome=INCOMPLETE", *tail)
        self.assertEqual(code, 0, payload)
        state = self.p.state(run)
        self.assertEqual((state["counters"]["sessions_closed"], state["sessions"][S1]["incomplete"]), (1, 0),
                         "an older stop row with no counted outcome moved the count")

    def test_loop_runs_dirname_matches_the_hooks_module(self):
        found = re.findall(r"^const LOOP_RUNS_DIRNAME = '([^']+)'", REGISTER_TS.read_text(encoding="utf-8"),
                           re.MULTILINE)
        self.assertEqual(found, [backlog_loop.RUNS_DIRNAME],
                         "the hooks module derives the loop run file from a different folder name")


GIT_IDENTITY = ("-c", "user.name=fixture", "-c", "user.email=fixture@example.invalid", "-c", "commit.gpgsign=false")


class LandTests(_AutoRunBase):
    """`--land` pushes the worktree branch onto the remote's default branch, fast-forward only.

    The git trees come from real git commands: a bare remote, a clone with one commit on
    `main`, and a worktree branch with its own commits, as `claude --bg` leaves them.
    """

    def git(self, cwd: Path, *args: str) -> str:
        done = subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True)
        return done.stdout.strip()

    def commit(self, cwd: Path, name: str) -> str:
        (cwd / name).write_text(f"{name}\n", encoding="utf-8")
        self.git(cwd, "add", name)
        self.git(cwd, *GIT_IDENTITY, "commit", "-q", "-m", name)
        return self.git(cwd, "rev-parse", "HEAD")

    def build_repos(self) -> tuple[Path, Path, Path]:
        """A bare remote, a clone on `main` and a worktree on branch `worktree-run`."""
        remote = self.tmp / "remote.git"
        clone = self.tmp / "clone"
        worktree = self.tmp / "wt"
        subprocess.run(["git", "-c", "init.defaultBranch=main", "init", "-q", "--bare", str(remote)],
                       check=True, capture_output=True)
        subprocess.run(["git", "clone", "-q", str(remote), str(clone)], check=True, capture_output=True)
        self.git(clone, "checkout", "-q", "-b", "main")
        self.commit(clone, "base.txt")
        self.git(clone, "push", "-q", "origin", "main")
        self.git(clone, "worktree", "add", "-q", "-b", "worktree-run", str(worktree))
        # The project is a checkout of the same remote, as the main checkout of a --bg run is.
        subprocess.run(["git", "-c", "init.defaultBranch=main", "init", "-q", str(self.p.root)], check=True,
                       capture_output=True)
        self.git(self.p.root, "remote", "add", "origin", str(remote))
        return remote, clone, worktree

    def done_run(self) -> str:
        self.p.one_session_plan()
        run = self.start(self.p)
        self.p.set_row(0, DONE)
        code, _lines, payload = self.p.auto("--boundary", "--run", run, "--outcome", "COMPLETE")
        self.assertEqual(code, 0, payload)
        self.assertEqual(payload["phase"], "done")
        return run

    def land(self, cwd: Path, run: str) -> tuple[int, list[str], dict]:
        with mock.patch.object(auto_run.Path, "cwd", return_value=cwd):
            return self.p.auto("--land", "--run", run)

    def last_history(self, run: str) -> dict:
        return self.p.state(run)["history"][-1]

    def test_a_fast_forward_lands_on_the_default_branch(self):
        remote, clone, worktree = self.build_repos()
        self.commit(worktree, "one.txt")
        tip = self.commit(worktree, "two.txt")
        local_main = self.git(clone, "rev-parse", "main")
        run = self.done_run()
        code, lines, payload = self.land(worktree, run)
        self.assertEqual(code, 0, payload)
        self.assertEqual(self.git(remote, "rev-parse", "main"), tip)
        self.assertEqual(self.git(clone, "rev-parse", "main"), local_main, "the local main checkout moved")
        self.assertTrue(any("worktree-run" in line and "landed" in line for line in lines), lines)
        self.assertEqual(payload["land"], "landed")
        self.assertEqual(self.last_history(run)["event"], "land")
        self.assertTrue(self.last_history(run)["detail"].startswith("landed"))
        self.assert_marker(lines, payload, "done")

    def test_a_diverged_default_branch_is_refused_and_reported(self):
        remote, _clone, worktree = self.build_repos()
        self.commit(worktree, "one.txt")
        other = self.tmp / "other"
        subprocess.run(["git", "clone", "-q", str(remote), str(other)], check=True, capture_output=True)
        remote_tip = self.commit(other, "elsewhere.txt")
        self.git(other, "push", "-q", "origin", "main")
        run = self.done_run()
        code, lines, payload = self.land(worktree, run)
        self.assertEqual(code, 0, payload)
        self.assertEqual(self.git(remote, "rev-parse", "main"), remote_tip, "a refused push moved the remote")
        self.assertIn("git merge worktree-run", "\n".join(lines))
        self.assertEqual(payload["land"], "refused")
        reason = payload["detail"].split(": ", 1)[1]
        self.assertIn("rejected", reason)
        self.assertFalse(reason.startswith("To "), reason)
        self.assertEqual(self.last_history(run)["event"], "land")
        self.assertTrue(self.last_history(run)["detail"].startswith("refused"))

    def test_an_equal_branch_pushes_nothing(self):
        remote, clone, _worktree = self.build_repos()
        before = self.git(remote, "rev-parse", "main")
        run = self.done_run()
        code, lines, payload = self.land(clone, run)
        self.assertEqual(code, 0, payload)
        self.assertEqual(payload["land"], "skipped")
        self.assertEqual(self.git(remote, "rev-parse", "main"), before)
        self.assertTrue(any("pushed nothing" in line for line in lines), lines)

    def test_a_detached_head_or_no_origin_pushes_nothing(self):
        _remote, _clone, worktree = self.build_repos()
        self.git(worktree, "checkout", "-q", "--detach")
        lone = self.tmp / "lone"
        subprocess.run(["git", "-c", "init.defaultBranch=main", "init", "-q", str(lone)], check=True,
                       capture_output=True)
        self.commit(lone, "solo.txt")
        run = self.done_run()
        for cwd in (worktree, lone):
            with self.subTest(cwd=cwd.name):
                code, lines, payload = self.land(cwd, run)
                self.assertEqual(code, 0, payload)
                self.assertEqual(payload["land"], "skipped")
                self.assertTrue(any("pushed nothing" in line for line in lines), lines)

    def test_a_repo_with_another_origin_is_skipped(self):
        remote, _clone, _worktree = self.build_repos()
        before = self.git(remote, "rev-parse", "main")
        other_remote = self.tmp / "other.git"
        sibling = self.tmp / "sibling"
        subprocess.run(["git", "-c", "init.defaultBranch=main", "init", "-q", "--bare", str(other_remote)],
                       check=True, capture_output=True)
        subprocess.run(["git", "clone", "-q", str(other_remote), str(sibling)], check=True, capture_output=True)
        self.git(sibling, "checkout", "-q", "-b", "main")
        self.commit(sibling, "base.txt")
        self.git(sibling, "push", "-q", "origin", "main")
        self.git(sibling, "checkout", "-q", "-b", "feature")
        self.commit(sibling, "feature.txt")
        run = self.done_run()
        code, _lines, payload = self.land(sibling, run)
        self.assertEqual(code, 0, payload)
        self.assertEqual(payload["land"], "skipped")
        self.assertIn("not a checkout of this project", payload["detail"])
        self.assertEqual(self.git(other_remote, "rev-parse", "main"), self.git(sibling, "rev-parse", "main"))
        self.assertEqual(self.git(remote, "rev-parse", "main"), before)

    def test_a_second_land_after_a_landing_pushes_nothing(self):
        _remote, _clone, worktree = self.build_repos()
        self.commit(worktree, "one.txt")
        run = self.done_run()
        self.assertEqual(self.land(worktree, run)[2]["land"], "landed")
        self.commit(worktree, "two.txt")
        code, _lines, payload = self.land(worktree, run)
        self.assertEqual(code, 0, payload)
        self.assertEqual(payload["land"], "skipped")
        self.assertIn("already landed", payload["detail"])
        landed = [row for row in self.p.state(run)["history"]
                  if row["event"] == "land" and row["detail"].startswith("landed")]
        self.assertEqual(len(landed), 1)

    def test_git_runs_with_no_prompt_and_a_timeout(self):
        printer = (sys.executable, "-c",
                   "import os; print(os.environ.get('GIT_TERMINAL_PROMPT'), os.environ.get('GCM_INTERACTIVE'))")
        with mock.patch.object(auto_run, "GIT_COMMAND", printer):
            self.assertEqual(auto_run.run_git(self.tmp, "status").stdout.strip(), "0 never")
        run = self.done_run()
        sleeper = (sys.executable, "-c", "import time; time.sleep(10)")
        for command, word in ((sleeper, "timed out"), (("no-such-git-binary-for-the-test",), "could not start")):
            with self.subTest(word=word), mock.patch.object(auto_run, "GIT_COMMAND", command), \
                    mock.patch.object(auto_run, "GIT_TIMEOUT_SECONDS", 1):
                code, _lines, payload = self.land(self.tmp, run)
                self.assertEqual(code, 0, payload)
                self.assertEqual(payload["land"], "skipped")
                self.assertIn(word, payload["detail"])

    def test_a_run_not_at_done_is_refused(self):
        _remote, _clone, worktree = self.build_repos()
        self.p.one_session_plan()
        run = self.start(self.p)
        before = self.p.state_path(run).read_bytes()
        code, _lines, payload = self.land(worktree, run)
        self.assertEqual(code, 1, payload)
        self.assertIn("done", payload["error"])
        self.assertEqual(self.p.state_path(run).read_bytes(), before, "a refused --land wrote the state")

    # Landing at done ------------------------------------------------------

    def to_done(self, cwd: Path, context: str, *extra: str) -> tuple[str, int, list[str], dict]:
        """Run a one-session plan to done through --boundary, with the key lines `context`."""
        self.p.write_config(context)
        self.p.one_session_plan()
        run = self.start(self.p)
        self.p.set_row(0, DONE)
        with mock.patch.object(auto_run.Path, "cwd", return_value=cwd):
            code, lines, payload = self.p.auto("--boundary", "--run", run, "--outcome", "COMPLETE", *extra)
        return run, code, lines, payload

    def test_the_boundary_at_done_lands_when_the_key_is_on_or_absent(self):
        for context in ("  auto_run_land: on\n", ""):
            with self.subTest(context=context):
                self.setUp()
                remote, clone, worktree = self.build_repos()
                tip = self.commit(worktree, "one.txt")
                local_main = self.git(clone, "rev-parse", "main")
                run, code, lines, payload = self.to_done(worktree, context)
                self.assertEqual(code, 0, payload)
                self.assertEqual(payload["phase"], "done")
                self.assertEqual(payload["land"], "landed")
                self.assertEqual(self.git(remote, "rev-parse", "main"), tip)
                self.assertEqual(self.git(clone, "rev-parse", "main"), local_main, "the local main checkout moved")
                self.assertTrue(lines[-2].startswith("Land: branch worktree-run landed on main"), lines)
                self.assert_marker(lines, payload, "done")
                state = self.p.state(run)
                self.assertEqual([row["event"] for row in state["history"][-2:]], ["boundary", "land"])
                self.assertTrue(state["history"][-1]["detail"].startswith("landed: "))
                self.assertEqual(state["seq"], len(state["history"]))

    def test_the_boundary_at_done_reports_a_refused_push(self):
        remote, _clone, worktree = self.build_repos()
        self.commit(worktree, "one.txt")
        other = self.tmp / "other"
        subprocess.run(["git", "clone", "-q", str(remote), str(other)], check=True, capture_output=True)
        remote_tip = self.commit(other, "elsewhere.txt")
        self.git(other, "push", "-q", "origin", "main")
        run, code, lines, payload = self.to_done(worktree, "  auto_run_land: on\n")
        self.assertEqual(code, 0, payload)
        self.assertEqual(payload["land"], "refused")
        self.assertEqual(self.git(remote, "rev-parse", "main"), remote_tip, "a refused push moved the remote")
        self.assertIn("git merge worktree-run", "\n".join(lines))
        self.assertTrue(self.p.state(run)["history"][-1]["detail"].startswith("refused: "))
        self.assert_marker(lines, payload, "done")

    def test_the_boundary_at_done_skips_when_the_branch_is_the_default_branch(self):
        remote, clone, _worktree = self.build_repos()
        before = self.git(remote, "rev-parse", "main")
        run, code, lines, payload = self.to_done(clone, "  auto_run_land: on\n")
        self.assertEqual(code, 0, payload)
        self.assertEqual(payload["land"], "skipped")
        self.assertEqual(self.git(remote, "rev-parse", "main"), before)
        self.assertTrue(any("pushed nothing" in line for line in lines), lines)
        self.assertTrue(self.p.state(run)["history"][-1]["detail"].startswith("skipped: "))

    def test_the_boundary_at_done_pushes_nothing_when_the_key_is_off_or_a_typo(self):
        for context in ("  auto_run_land: off\n", "  auto_run_land: onn\n"):
            with self.subTest(context=context):
                self.setUp()
                remote, _clone, worktree = self.build_repos()
                self.commit(worktree, "one.txt")
                before = self.git(remote, "rev-parse", "main")
                run, code, lines, payload = self.to_done(worktree, context)
                self.assertEqual(code, 0, payload)
                self.assertEqual(payload["land"], "disabled")
                self.assertEqual(self.git(remote, "rev-parse", "main"), before, "a disabled land pushed")
                self.assertIn("Land: pushed nothing: context.auto_run_land is off", lines)
                state = self.p.state(run)
                self.assertEqual(state["history"][-1]["event"], "land")
                self.assertEqual(state["history"][-1]["detail"], "disabled: context.auto_run_land is off")

    def test_an_open_items_end_skips_the_land_and_names_the_manual_command(self):
        remote, _clone, worktree = self.build_repos()
        self.commit(worktree, "one.txt")
        before = self.git(remote, "rev-parse", "main")
        run, code, lines, payload = self.to_done(worktree, "  auto_run_land: on\n", "--verdict", "FAIL")
        self.assertEqual(code, 0, payload)
        self.assertEqual(self.p.state(run)["stop"]["reason"], "plan-complete-open-items")
        self.assertEqual(payload["land"], "skipped")
        self.assertEqual(self.git(remote, "rev-parse", "main"), before, "an open-items end pushed")
        self.assertEqual(self.p.state(run)["history"][-1]["detail"], "skipped: plan-complete-open-items")
        self.assertIn(f"Land by hand once the cause is fixed: auto_run.py --land --run {run}", lines)
        # The by-hand route ignores the key and still lands.
        code, _lines, payload = self.land(worktree, run)
        self.assertEqual((code, payload["land"]), (0, "landed"))

    def test_land_at_done_writes_skipped_for_a_stop_reason_other_than_plan_complete(self):
        for reason in ("plan-complete-open-items", "item-cap", "other"):
            with self.subTest(reason=reason):
                state = {"run_id": "r1", "history": [], "seq": 0, "stop": {"reason": reason}}
                config = {"_project_root": str(self.p.root), "context": {"auto_run_land": "on"}}
                with mock.patch.object(auto_run, "land_outcome", side_effect=AssertionError("pushed")):
                    outcome, lines = auto_run.land_at_done(config, state)
                self.assertEqual(outcome, "skipped")
                self.assertEqual(state["history"][-1]["event"], "land")
                self.assertEqual(state["history"][-1]["detail"], f"skipped: {reason}")
                self.assertEqual(lines[-1], "Land by hand once the cause is fixed: auto_run.py --land --run r1")

    def test_land_at_done_decides_in_a_fixed_order(self):
        calls: list[str] = []

        def pushed(repo, root):
            calls.append("push")
            return "landed", "branch b onto main", ["Land: landed"]

        config = {"_project_root": str(self.p.root), "context": {"auto_run_land": "on"}}
        landed_row = {"event": "land", "detail": "landed: branch b onto main"}
        cases = (
            ("off beats everything", {"auto_run_land": "off"}, "plan-complete", [], "disabled"),
            ("already landed", {"auto_run_land": "on"}, "plan-complete", [landed_row], "skipped"),
            ("stop reason", {"auto_run_land": "on"}, "other", [], "skipped"),
            ("land_outcome decides", {"auto_run_land": "on"}, "plan-complete", [], "landed"),
        )
        for label, context, reason, history, expected in cases:
            with self.subTest(label=label):
                calls.clear()
                state = {"run_id": "r1", "history": list(history), "seq": len(history), "stop": {"reason": reason}}
                with mock.patch.object(auto_run, "land_outcome", pushed):
                    outcome, _lines = auto_run.land_at_done({**config, "context": context}, state)
                self.assertEqual(outcome, expected)
                self.assertEqual(calls, ["push"] if expected == "landed" else [])


PANTRY_ARG = "planwise/Plans/Pantry/PNT-Master-Plan.md"
P1 = "PNT-S01-01"
P2 = "PNT-S01-02"
RECOMMEND = "  auto_run_decisions: recommend\n"
LAND_KEY_ON = "  auto_run_land: on\n"
CHOICES = [{"letter": "A", "text": "Keep it"}, {"letter": "B", "text": "Change it"}]


class _PantryBase(_AutoRunBase):
    """A plan `Pantry` from the real renderer, with gates from the real ledger writer.

    Session one holds the tasks `PNT-S01-01-01` and `PNT-S01-01-02`, and the second one needs the
    first. Session two holds `PNT-S01-02-01` and stands alone, unless `second_needs` says otherwise.
    """

    def pantry(self, p: _Project | None = None, second_needs: str = "None") -> _Project:
        p = p or self.p
        p.write_config(LAND_KEY_OFF + RECOMMEND)
        files, _notes = scaffold_plan.render_all(self.pantry_spec(second_needs), scaffold_plan.DEFAULT_TEMPLATES)
        scaffold_plan.write_tree(files, p.plans_dir / "Pantry")
        return p

    def pantry_spec(self, second_needs: str = "None") -> dict:
        def task(number: int, name: str, needs: list[int]) -> dict:
            return {"number": number, "name": name, "title": name, "agent": "Sonnet", "estimate_k": 20,
                    "depends_on": needs, "outputs": [f"src/{name.lower()}.py"],
                    "required_context": [{"priority": 1, "path": "src/readme.py", "kib": 1.0, "tokens_k": 0.4,
                                          "purpose": "the module"}]}

        def session(number: int, name: str, needs: str, tasks: list[dict]) -> dict:
            return {"number": number, "name": name, "objective": name, "mode": "DIRECT", "prerequisite": needs,
                    "tasks": tasks}

        return {"plan_name": "Pantry", "abbrev": "PNT", "created": "2030-01-15", "ordering": "none",
                "resolves": "none", "dependencies": [], "decisions": [],
                "sprints": [{"number": 1, "name": "Core", "purpose": "Core", "sessions": [
                    session(1, "Shelf", "None", [task(1, "Count", []), task(2, "Sort", [1])]),
                    session(2, "Label", second_needs, [task(1, "Print", [])])]}]}

    def replace_line(self, path: Path, start: str, old: str, new: str) -> None:
        """Replace `old` in the one line of the file that begins with `start`."""
        lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
        hits = [index for index, line in enumerate(lines) if line.startswith(start) and old in line]
        self.assertEqual(len(hits), 1, f"{start!r} with {old!r} in {path.name}")
        lines[hits[0]] = lines[hits[0]].replace(old, new, 1)
        path.write_text("".join(lines), encoding="utf-8")

    def pantry_file(self, p: _Project, name: str) -> Path:
        return next((p.plans_dir / "Pantry").rglob(name))

    def finish_task(self, p: _Project, session: str, number: int) -> None:
        self.replace_line(self.pantry_file(p, f"{session}-Recovery.md"), f"| {number} |", "PENDING", "COMPLETE")

    def mark_session(self, p: _Project, session: str, state: str = DONE, old: str = NOT_STARTED) -> None:
        self.replace_line(self.pantry_file(p, "PNT-Master-Plan.md"), f"| Sprint-01 | Session-{session[-2:]}-", old, state)

    def finish_session(self, p: _Project, session: str) -> None:
        for number in (1, 2) if session == P1 else (1,):
            self.finish_task(p, session, number)
        self.mark_session(p, session)

    def plan_status(self, p: _Project, new: str, old: str = "READY_TO_EXECUTE") -> None:
        self.replace_line(self.pantry_file(p, "PNT-Master-Plan.md"), "**Status:**", old, new)

    def decide(self, p: _Project, *argv: str) -> dict:
        code, lines, payload = _run_main(plan_decisions, ["--config", str(p.config_path), *argv])
        self.assertEqual(code, 0, (lines, payload))
        return payload

    def ledger(self, p: _Project) -> Path:
        return p.plans_dir / "Plan-Decisions" / "Pantry.json"

    def park(self, p: _Project, *blocks: str, where: str | None = None, held_paths: tuple[str, ...] = ()) -> str:
        """Park a gate with the real script and return its id."""
        record: dict = {"question": "Buy the paid tier?", "gate_class": "money", "blocks": list(blocks)}
        if where:
            record["source"] = {"where": where}
        if held_paths:
            record["held_paths"] = list(held_paths)
        path = p.inputs / "gate.json"
        path.write_text(json.dumps(record), encoding="utf-8")
        self.decide(p, "park", "--plan", "Pantry", "--record-file", str(path))
        return json.loads(self.ledger(p).read_text(encoding="utf-8"))["records"][-1]["id"]

    def park_at(self, p: _Project, minutes: int, *blocks: str, where: str | None = None) -> str:
        """Park a gate as `park` does, at a time that lies `minutes` from now. The times of a ledger hold whole seconds."""
        moment = (datetime.now().astimezone() + timedelta(minutes=minutes)).isoformat(timespec="seconds")
        with mock.patch.object(plan_decisions, "now_iso", return_value=moment):
            return self.park(p, *blocks, where=where)

    def add_record(self, p: _Project, command: str, **keys) -> str:
        """Write a record with `park` or `assume` of the real script and return its id."""
        path = p.inputs / "record.json"
        path.write_text(json.dumps(keys), encoding="utf-8")
        self.decide(p, command, "--plan", "Pantry", "--record-file", str(path))
        return self.records(p)[-1]["id"]

    def assume(self, p: _Project, **keys) -> str:
        """Record an assumed decision that recommends the choice B."""
        return self.add_record(p, "assume", **{"question": "Keep the old label?", "choices": CHOICES,
                                               "recommended": "B", "effect": "the label changes", **keys})

    def records(self, p: _Project) -> list[dict]:
        return json.loads(self.ledger(p).read_text(encoding="utf-8"))["records"]

    def break_ledger(self, p: _Project) -> None:
        self.ledger(p).parent.mkdir(exist_ok=True)
        self.ledger(p).write_text("{", encoding="utf-8")

    def apply(self, p: _Project, record_id: str) -> None:
        self.decide(p, "apply", "--plan", "Pantry", "--id", record_id, "--where", "PNT-S01-02-01")

    def ledger_tail(self, p: _Project) -> list[str]:
        """The two lines that end the ledger lines of a message while something waits for the user."""
        return ["Answer: /planwise run --answer Pantry", f"Ledger: {self.ledger(p).resolve().as_posix()}"]

    def config(self, p: _Project) -> dict:
        return config_loader.load_config(config_path=p.config_path)

    def answer(self, p: _Project, gate: str, *extra: str, text: str = "Settled by the user.\n") -> None:
        path = p.inputs / "answer.txt"
        path.write_text(text, encoding="utf-8", newline="")
        self.decide(p, "answer", "--plan", "Pantry", "--id", gate, "--text-file", str(path), *extra)

    def init_pantry(self, p: _Project, *extra: str) -> str:
        code, _lines, payload = p.auto("--init", "--plan", PANTRY_ARG, *extra)
        self.assertEqual(code, 0, payload)
        return payload["run"]

    def enter(self, p: _Project, run: str) -> tuple[list[str], dict]:
        code, lines, payload = p.auto("--enter", "--run", run)
        self.assertEqual(code, 0, payload)
        return lines, payload

    def start_pantry(self, p: _Project, *extra: str) -> str:
        run = self.init_pantry(p, *extra)
        self.assertEqual(self.enter(p, run)[1]["session"], P1)
        return run

    def close(self, p: _Project, run: str, outcome: str, *extra: str) -> tuple[int, list[str], dict]:
        return p.auto("--boundary", "--run", run, "--outcome", outcome, *extra)

    def closed(self, p: _Project, run: str, outcome: str, *extra: str) -> tuple[list[str], dict]:
        code, lines, payload = self.close(p, run, outcome, *extra)
        self.assertEqual(code, 0, payload)
        return lines, payload

    def events(self, p: _Project, run: str) -> list[str]:
        return [row["event"] for row in p.state(run)["history"]]

    def all_held(self, call: str, *extra: str) -> tuple[_Project, str, str]:
        """A new project in which the next `call` finds each open session held: (project, run id, gate id)."""
        p = self.pantry(self.new_project())
        run = self.start_pantry(p, *extra) if call == "boundary" else self.init_pantry(p, *extra)
        self.finish_session(p, P1)
        return p, run, self.park(p, P2)

    def call(self, p: _Project, run: str, call: str) -> tuple[int, list[str], dict]:
        return self.close(p, run, "COMPLETE") if call == "boundary" else p.auto("--enter", "--run", run)

    def commit(self, folder: Path, *keep_dirty: str) -> None:
        """Commit everything below `folder`, the root of the repository, except the `keep_dirty` pathspecs."""
        def git(*args: str) -> None:
            subprocess.run(["git", "-C", str(folder), *args], check=True, capture_output=True)

        if not (folder / ".git").exists():
            git("-c", "init.defaultBranch=main", "init", "-q")
        git("add", "-A", "--", ".", *(f":(exclude){path}" for path in keep_dirty))
        git(*GIT_IDENTITY, "commit", "-q", "--allow-empty", "-m", "fixture")

    def put(self, p: _Project, rel: str, data: bytes) -> None:
        (p.root / rel).parent.mkdir(parents=True, exist_ok=True)
        (p.root / rel).write_bytes(data)

    def nested(self, p: _Project, rel: str, **files: bytes) -> None:
        """A repository of its own in the folder `rel`, with the committed file `old.py` and the uncommitted `files`."""
        self.put(p, f"{rel}/old.py", b"one\n")
        self.commit(p.root / rel)
        for name, data in files.items():
            self.put(p, f"{rel}/{name}.py", data)

    COMMANDS = ("filter", "fsmonitor", "hook", "submodule")

    def command_in(self, repository: Path, kind: str, marker: Path) -> None:
        """Make `git status` in the committed `repository` write `marker`, and prove that it does."""
        def git(folder: Path, *args: str) -> None:
            subprocess.run(["git", "-C", str(folder), *args], check=True, capture_output=True)

        command = f"touch '{marker.as_posix()}'"
        old = repository / "old.py"
        if kind == "filter":
            (repository / ".gitattributes").write_bytes(b"old.py filter=a=b\n")
            self.commit(repository)
            git(repository, "config", "filter.a=b.clean", f"{command}; cat")
        elif kind == "fsmonitor":
            git(repository, "config", "core.fsmonitor", f"{command}; false")
        elif kind == "hook":
            hook = repository / ".git/hooks/post-index-change"
            hook.parent.mkdir(exist_ok=True)
            hook.write_bytes(f"#!/bin/sh\n{command}\n".encode())
            hook.chmod(0o755)
        else:
            (repository / "part").mkdir()
            (repository / "part/old.py").write_bytes(b"one\n")
            self.commit(repository / "part")
            git(repository, "submodule", "add", "-q", "./part", "part")
            self.commit(repository)
            git(repository / "part", "config", "core.fsmonitor", f"{command}; false")
        os.utime(old, (1_000_000_000, 1_000_000_000))  # git then reads the file again, and writes its index
        git(repository, "status", "--porcelain")
        self.assertTrue(marker.exists(), f"the fixture starts no command: {kind}")
        marker.unlink()
        os.utime(old, (1_000_000_001, 1_000_000_001))

    def subfolder_project(self) -> tuple[_Project, Path]:
        """A project in the folder `app` of a repository: (project, root of the repository)."""
        self._count += 1
        repository = self.tmp / f"repository{self._count}"
        repository.mkdir()
        p = _Project(repository / "app")
        p.inputs = self.tmp / f"repository{self._count}-inputs"  # beside the repository, not in it
        p.inputs.mkdir()
        return p, repository


class HeldSetTests(_PantryBase):
    """`--init`, `--enter` and `--boundary` pass over a session that a gate holds."""

    def test_held_session_is_passed_over_at_enter(self):
        p = self.pantry()
        run = self.init_pantry(p)
        self.park(p, P1)
        lines, payload = self.enter(p, run)
        self.assertEqual(payload["session"], P2)
        self.assertIn("Resume: no", lines)
        self.assertEqual(list(p.state(run)["sessions"]), [P2])

    def test_held_first_session_makes_init_start_at_the_second(self):
        p = self.pantry()
        self.park(p, P1)
        run = self.init_pantry(p)
        self.assertIn(f"{P2}-Orchestration.md", p.state(run)["current"]["next"])

    def test_held_plan_is_refused_at_init_and_leaves_no_run_file(self):
        p = self.pantry()
        gates = [self.park(p, P1), self.park(p, P2)]
        code, lines, payload = p.auto("--init", "--plan", PANTRY_ARG)
        self.assertEqual(code, 1, payload)
        self.assertEqual((payload["refusal"], payload["gates"]), ("parked-gates", gates))
        self.assertTrue(lines[-1].startswith("parked-gates: NEXT_HELD: "), lines)
        self.assertFalse(any(line.startswith(auto_run.MARKER_PREFIX) for line in lines), lines)
        self.assertEqual(p.run_files(), [])

    def test_held_plan_in_a_folder_whose_name_ends_in_md_is_refused_too(self):
        p = self.pantry()
        folder, name = p.plans_dir / "Pantry", "Notes.md"
        gate = self.park(p, "plan")
        folder.rename(folder.with_name(name))
        self.ledger(p).rename(self.ledger(p).with_name(f"{name}.json"))
        code, _lines, payload = p.auto("--init", "--plan", PANTRY_ARG.replace("/Pantry/", f"/{name}/"))
        self.assertEqual((code, payload["refusal"], payload["gates"]), (1, "parked-gates", [gate]))
        config, master = self.config(p), folder.with_name(name) / "PNT-Master-Plan.md"
        for plan in (name, master, str(master)):
            with self.subTest(plan=str(plan)):
                self.assertEqual([ledger.plan for ledger in plan_decisions.find_ledgers(config, plan)], [name])

    def test_held_plan_stops_enter_and_boundary_with_its_gates(self):
        for call in ("enter", "boundary"):
            with self.subTest(call=call):
                p, run, gate = self.all_held(call)
                gates = [gate, *(self.park(p, P2) for _ in range(9))]
                self.assertEqual(gates[-1], "D10")
                result = self.call(p, run, call)
                state = self.assert_stopped(p, run, result, "parked-gates", call)
                self.assertEqual(result[2]["gates"], gates, "each gate once, in the order of the numbers")
                self.assertTrue(state["stop"]["detail"].startswith("NEXT_HELD: "), state["stop"])
                # Still resumable: the same stop comes again until an answer arrives.
                self.assert_stopped(p, run, p.auto("--enter", "--run", run), "parked-gates", "enter")
                for held_gate in gates:
                    self.answer(p, held_gate)
                self.assertEqual(self.enter(p, run)[1]["session"], P2)

    def test_held_plan_is_never_finished_whatever_its_status_reads(self):
        for status in ("COMPLETE", "AWAITING_USER_REVIEW"):
            for call in ("init", "enter", "boundary"):
                with self.subTest(status=status, call=call), \
                        mock.patch.object(auto_run, "land_outcome", side_effect=AssertionError("a land ran")):
                    p, run, _gate = self.all_held(call)
                    p.write_config("  auto_run_land: on\n" + RECOMMEND)
                    self.plan_status(p, status)
                    if call == "init":
                        p.state_path(run).unlink()
                        code, _lines, payload = p.auto("--init", "--plan", PANTRY_ARG)
                        self.assertEqual((code, payload["refusal"]), (1, "parked-gates"))
                        self.assertEqual(p.run_files(), [])
                        continue
                    self.assert_stopped(p, run, self.call(p, run, call), "parked-gates", call)
                    self.assertNotIn("land", self.events(p, run))

    def test_held_session_reopens_after_its_answer_also_at_the_session_cap(self):
        p = self.pantry()
        run = self.start_pantry(p, "--max-sessions", "2")
        gate = self.park(p, P1)
        self.closed(p, run, "PARKED")
        self.assertEqual(self.enter(p, run)[1]["session"], P2)
        self.finish_session(p, P2)
        self.assert_stopped(p, run, self.close(p, run, "COMPLETE"), "parked-gates", "boundary")
        p.file_item("007", session="the user, by hand")
        self.answer(p, gate)
        lines, payload = self.enter(p, run)
        self.assertEqual((payload["session"], payload["attempt"]), (P1, 2))
        self.assertIn("Resume: yes", lines)
        state = p.state(run)
        self.assertEqual(state["history"][-1]["detail"], f"{P1} attempt 2", "a resume of the old attempt")
        self.assertIn("007", state["current"]["backlog_snapshot"], "the snapshot of the old attempt")
        self.assertEqual(sorted(state["sessions"]), [P1, P2])

    def test_held_session_stays_held_after_a_rejection(self):
        p = self.pantry()
        run = self.init_pantry(p)
        self.answer(p, self.park(p, P1), "--reject")
        self.assertEqual(self.enter(p, run)[1]["session"], P2)

    def test_held_state_that_cannot_be_read_exits_2_and_changes_nothing(self):
        for call in ("init", "enter", "boundary"):
            with self.subTest(call=call):
                p = self.pantry(self.new_project())
                p.write_config(LAND_KEY_OFF + RECOMMEND + "  auto_run_questions: assume\n")
                run = None if call == "init" else self.start_pantry(p) if call == "boundary" else self.init_pantry(p)
                # A boundary would write the answer of this item and start a loop over it.
                item = p.file_item("003", P1, questions=("B. the change is smaller",))
                self.ledger(p).parent.mkdir(exist_ok=True)
                self.ledger(p).write_text("{", encoding="utf-8")
                before = (item.read_bytes(), p.state_path(run).read_bytes() if run else None)
                if call == "init":
                    result = p.auto("--init", "--plan", PANTRY_ARG)
                elif call == "enter":
                    result = p.auto("--enter", "--run", run)
                else:
                    result = self.close(p, run, "COMPLETE", "--candidates-file", str(p.candidates("one")))
                self.assertEqual(result[0], 2, result)
                self.assertIn("Pantry.json", json.dumps(result[2]))
                self.assertEqual((item.read_bytes(), p.state_path(run).read_bytes() if run else None), before)
                self.assertEqual(p.run_files(), [f"{run}.json"] if run else [])
                self.assertFalse(p.loop_runs_dir.is_dir() and any(p.loop_runs_dir.iterdir()))

    def test_held_gate_still_holds_with_the_key_at_stop(self):
        p, run, gate = self.all_held("enter")
        p.write_config(LAND_KEY_OFF + "  auto_run_decisions: stop\n")
        result = p.auto("--enter", "--run", run)
        self.assert_stopped(p, run, result, "parked-gates", "enter")
        self.assertEqual(result[2]["gates"], [gate])

    def test_held_state_warnings_are_printed(self):
        real = auto_run.held_state

        def warned(root, config):
            held = real(root, config)
            return held._replace(warnings=[*held.warnings, "warning: a fixture line"])

        with mock.patch.object(auto_run, "held_state", warned):
            p = self.pantry()
            code, lines, payload = p.auto("--init", "--plan", PANTRY_ARG)
            self.assertEqual(code, 0, payload)
            self.assertIn("warning: a fixture line", lines)
            self.assertIn("warning: a fixture line", self.enter(p, payload["run"])[0])
            self.finish_session(p, P1)
            self.assertIn("warning: a fixture line", self.closed(p, payload["run"], "COMPLETE")[0])
            self.park(p, P2)
            code, lines, payload = p.auto("--enter", "--run", payload["run"])
            self.assertEqual((code, payload["stop"]), (1, "parked-gates"))
            self.assertIn("warning: a fixture line", lines)
        # A real warning: a gate names a task that the plan no longer holds, so it holds the whole plan.
        p = self.pantry(self.new_project())
        self.park(p, "PNT-S01-02-01")
        self.pantry_file(p, "PNT-S01-02-01-Sonnet-Print.md").unlink()
        self.replace_line(self.pantry_file(p, f"{P2}-Recovery.md"), "| 1 |", "| 1 |", "| 9 |")
        code, lines, payload = p.auto("--init", "--plan", PANTRY_ARG)
        self.assertEqual((code, payload["refusal"]), (1, "parked-gates"))
        self.assertIn("warning: D1 blocks work that is not in the plan, so it holds the whole plan: PNT-S01-02-01", lines)


class ParkedOutcomeTests(_PantryBase):
    """`--boundary --outcome=PARKED` closes a session in which only held tasks remain."""

    def assert_refused(self, p: _Project, run: str, runnable: list[str], waiting: list[str]) -> str:
        before = p.state_path(run).read_bytes()
        code, lines, payload = self.close(p, run, "PARKED")
        self.assertEqual(code, 1, payload)
        self.assertEqual((payload["refusal"], payload["runnable"], payload["waiting"]),
                         ("parked-work-can-run", runnable, waiting))
        self.assertTrue(payload["error"].startswith("parked-work-can-run: "), payload)
        for task in (*runnable, *waiting):
            self.assertIn(task, lines[-1])
        self.assertFalse(any(line.startswith(auto_run.MARKER_PREFIX) for line in lines), lines)
        self.assertEqual(p.state_path(run).read_bytes(), before)
        return lines[-1]

    def loop_failure(self, first: str) -> tuple[_Project, str, tuple[str, str]]:
        """A run at P1, held whole, whose first boundary counted `first` and then failed to start its loop."""
        p = self.pantry(self.new_project())
        run = self.start_pantry(p)
        self.park(p, P1)
        p.file_item("003", P1)
        p.index_path.unlink()
        files = ("--candidates-file", str(p.candidates("one")))
        self.assert_stopped(p, run, self.close(p, run, first, *files), "loop-start-failed", "boundary")
        p.write_index()
        return p, run, files

    def counters(self, p: _Project, run: str) -> tuple[int, int]:
        state = p.state(run)
        return state["counters"]["sessions_closed"], state["sessions"][P1]["incomplete"]

    def test_parked_is_refused_while_a_task_can_run(self):
        p = self.pantry()
        run = self.start_pantry(p)
        self.park(p, "PNT-S01-01-02")
        self.assert_refused(p, run, ["PNT-S01-01-01"], [])

    def test_parked_is_refused_while_a_task_waits(self):
        # Session two needs session one, whose row went back to open after the entry.
        p = self.pantry(second_needs=P1)
        self.finish_session(p, P1)
        run = self.init_pantry(p)
        self.assertEqual(self.enter(p, run)[1]["session"], P2)
        self.mark_session(p, P1, NOT_STARTED, DONE)
        self.assert_refused(p, run, [], ["PNT-S01-02-01"])

    def test_parked_is_refused_when_every_task_is_complete(self):
        p = self.pantry()
        run = self.start_pantry(p)
        self.finish_task(p, P1, 1)
        self.finish_task(p, P1, 2)
        self.assertIn("COMPLETE", self.assert_refused(p, run, [], []))

    def test_parked_closes_a_session_with_only_held_tasks(self):
        p = self.pantry()
        run = self.start_pantry(p)
        self.finish_task(p, P1, 1)
        self.park(p, "PNT-S01-01-02")
        lines, payload = self.closed(p, run, "PARKED")
        self.assert_marker(lines, payload, "run")
        self.assertIn(f"{P2}-Orchestration.md", payload["next"])
        state = p.state(run)
        self.assertEqual(state["sessions"][P1]["outcome"], "PARKED")
        self.assertEqual(state["history"][-1]["detail"], f"{P1} PARKED filed 0 retired 0")
        self.assertFalse(auto_run.attempt_is_open(state, P1))

    def test_parked_closes_a_complete_session_whose_end_is_held(self):
        p = self.pantry()
        run = self.start_pantry(p)
        self.finish_task(p, P1, 1)
        self.finish_task(p, P1, 2)
        self.park(p, "session end", where=P1)
        _lines, payload = self.closed(p, run, "PARKED")
        self.assertIn(f"{P2}-Orchestration.md", payload["next"])

    def test_parked_counts_nothing_over_two_closes_of_one_session(self):
        p = self.pantry()
        run = self.start_pantry(p)
        for attempt in (1, 2):
            gate = self.park(p, P1)
            self.closed(p, run, "PARKED")
            self.assertEqual(self.counters(p, run), (0, 0))
            self.assertEqual(p.state(run)["sessions"][P1]["attempts"], attempt)
            self.answer(p, gate)
            self.assertEqual(self.enter(p, run)[1]["attempt"], attempt + 1)
        # The next real close counts as the first one of its kind.
        self.closed(p, run, "INCOMPLETE")
        self.assertEqual(self.counters(p, run), (0, 1))

    def test_parked_files_candidates_and_starts_the_loop(self):
        p = self.pantry()
        run = self.start_pantry(p)
        self.park(p, P1)
        p.file_item("003", P1)
        self.assert_stopped(p, run, self.close(p, run, "PARKED", "--candidates-file", str(p.candidates("one", "two"))),
                            "candidate-count-mismatch", "boundary")
        lines, payload = self.closed(p, run, "PARKED", "--candidates-file", str(p.candidates("one")))
        self.assert_marker(lines, payload, "backlog")
        self.assertEqual(payload["filed"], ["003"])
        state = p.state(run)
        self.assertEqual(state["current"]["loop_run"], payload["loop_run"])
        self.assertEqual(state["counters"], {"sessions_closed": 0, "items_filed": 1, "items_closed": 0})

    def test_parked_session_is_not_opened_again_before_the_answer(self):
        p = self.pantry()
        run = self.start_pantry(p)
        self.park(p, P1)
        self.closed(p, run, "PARKED")
        self.assertEqual(self.enter(p, run)[1]["session"], P2)
        self.finish_session(p, P2)
        self.assert_stopped(p, run, self.close(p, run, "COMPLETE"), "parked-gates", "boundary")
        self.assert_stopped(p, run, p.auto("--enter", "--run", run), "parked-gates", "enter")
        self.assertEqual(p.state(run)["sessions"][P1]["attempts"], 1)

    def test_parked_in_a_retry_after_a_failed_loop_start_counts_right(self):
        pairs = {("PARKED", "PARKED"): (0, 0), ("PARKED", "COMPLETE"): (1, 0), ("PARKED", "INCOMPLETE"): (0, 1),
                 ("COMPLETE", "PARKED"): (0, 0), ("INCOMPLETE", "PARKED"): (0, 0)}
        first_count = {"PARKED": (0, 0), "COMPLETE": (1, 0), "INCOMPLETE": (0, 1)}
        for (first, second), expected in pairs.items():
            for resume in (False, True):
                with self.subTest(first=first, second=second, resume=resume):
                    p, run, files = self.loop_failure(first)
                    self.assertEqual(self.counters(p, run), first_count[first])
                    if resume:
                        self.assertEqual(self.enter(p, run)[1]["attempt"], 1)
                    self.closed(p, run, second, *files)
                    self.assertEqual(self.counters(p, run), expected)
                    self.assertEqual(p.state(run)["counters"]["items_filed"], 1)

    def test_parked_after_a_second_incomplete_takes_back_the_last_count_only(self):
        # COMPLETE is counted and the loop fails. The retry as INCOMPLETE takes it back and stops as the
        # second one. PARKED then takes back that INCOMPLETE, and never the COMPLETE a second time.
        for last, expected in (("PARKED", (1, 1)), ("COMPLETE", (2, 1))):
            with self.subTest(last=last):
                p = self.pantry(self.new_project())
                run = self.init_pantry(p)
                gate = self.park(p, P1)
                self.assertEqual(self.enter(p, run)[1]["session"], P2)
                self.finish_session(p, P2)
                self.assert_stopped(p, run, self.close(p, run, "COMPLETE"), "parked-gates", "boundary")
                self.answer(p, gate)
                self.enter(p, run)
                self.closed(p, run, "INCOMPLETE")
                self.enter(p, run)
                self.park(p, P1)
                p.file_item("003", P1)
                p.index_path.unlink()
                files = ("--candidates-file", str(p.candidates("one")))
                self.assert_stopped(p, run, self.close(p, run, "COMPLETE", *files), "loop-start-failed", "boundary")
                self.assertEqual(self.counters(p, run), (2, 1))
                p.write_index()
                self.assert_stopped(p, run, self.close(p, run, "INCOMPLETE", *files), "session-incomplete-twice",
                                    "boundary")
                self.assertEqual(self.counters(p, run), (1, 2))
                self.enter(p, run)
                self.closed(p, run, last, *files)
                self.assertEqual(self.counters(p, run), expected)

    def test_parked_refusal_keeps_the_record_of_a_failed_loop_start(self):
        p, run, _files = self.loop_failure("COMPLETE")
        self.answer(p, "D1")
        self.assert_refused(p, run, ["PNT-S01-01-01"], ["PNT-S01-01-02"])
        state = p.state(run)
        self.assertEqual((state["phase"], state["stop"]["reason"]), ("stopped", "loop-start-failed"))


class CountedCloseTests(_PantryBase):
    """A close that was counted before a stop is counted once, and its session stays closed."""

    def test_counted_close_before_a_stop_is_not_opened_again(self):
        for literal in ("parked-gates", "plan-awaiting-user-action", "next-session-unscaffolded"):
            with self.subTest(stop=literal):
                p = self.pantry(self.new_project())
                run = self.start_pantry(p)
                self.finish_session(p, P1)
                orchestration = self.pantry_file(p, f"{P2}-Orchestration.md")
                aside = p.inputs / "aside.md"
                if literal == "parked-gates":
                    gate = self.park(p, P2)
                elif literal == "plan-awaiting-user-action":
                    self.plan_status(p, "AWAITING_USER_REVIEW")
                else:
                    orchestration.replace(aside)
                state = self.assert_stopped(p, run, self.close(p, run, "COMPLETE"), literal, "boundary")
                self.assertEqual([row["event"] for row in state["history"][-2:]], ["boundary", "stop:boundary"])
                self.assertEqual(state["counters"]["sessions_closed"], 1)
                if literal == "parked-gates":
                    self.answer(p, gate)
                elif literal == "plan-awaiting-user-action":
                    self.plan_status(p, "READY_TO_EXECUTE", "AWAITING_USER_REVIEW")
                else:
                    aside.replace(orchestration)
                self.assertEqual(self.enter(p, run)[1]["session"], P2)
                state = p.state(run)
                self.assertEqual(state["counters"]["sessions_closed"], 1)
                self.assertEqual(state["sessions"][P1]["attempts"], 1)

    def test_counted_close_waits_for_a_missing_master_plan(self):
        expected = {"COMPLETE": (1, 0), "INCOMPLETE": (0, 1), "PARKED": (0, 0)}
        for outcome, (sessions_closed, incomplete) in expected.items():
            with self.subTest(outcome=outcome):
                p = self.pantry(self.new_project())
                run = self.start_pantry(p)
                if outcome == "PARKED":
                    self.park(p, P1)
                elif outcome == "COMPLETE":
                    self.finish_session(p, P1)
                master = self.pantry_file(p, "PNT-Master-Plan.md")
                aside = p.inputs / "aside.md"
                master.replace(aside)
                state = self.assert_stopped(p, run, self.close(p, run, outcome), "master-plan-missing", "boundary")
                self.assertEqual((state["counters"]["sessions_closed"], state["sessions"][P1]["incomplete"]), (0, 0))
                self.assertNotIn("boundary", self.events(p, run))
                aside.replace(master)
                _lines, payload = self.enter(p, run)
                self.assertEqual((payload["session"], payload["attempt"]), (P1, 1))
                self.closed(p, run, outcome)
                state = p.state(run)
                self.assertEqual((state["counters"]["sessions_closed"], state["sessions"][P1]["incomplete"]),
                                 (sessions_closed, incomplete))
                self.assertEqual(self.events(p, run).count("boundary"), 1)

    def test_counted_close_stands_when_the_master_plan_vanishes_after_the_first_look(self):
        p = self.pantry()
        run = self.start_pantry(p)
        self.finish_session(p, P1)
        master = self.pantry_file(p, "PNT-Master-Plan.md")
        aside = p.inputs / "aside.md"
        looks = []

        def require(config: dict, state: dict, look=auto_run.require_master) -> Path:
            looks.append(1)
            if len(looks) == 2:
                master.replace(aside)
            return look(config, state)

        with mock.patch.object(auto_run, "require_master", require):
            result = self.close(p, run, "COMPLETE")
        state = self.assert_stopped(p, run, result, "master-plan-missing", "boundary")
        self.assertEqual([row["event"] for row in state["history"][-2:]], ["boundary", "stop:boundary"])
        aside.replace(master)
        self.assertEqual(self.enter(p, run)[1]["session"], P2)
        self.assertEqual(p.state(run)["counters"]["sessions_closed"], 1)

    def test_counted_second_incomplete_keeps_the_attempt_open(self):
        p = self.pantry()
        run = self.start_pantry(p)
        self.closed(p, run, "INCOMPLETE")
        self.assertEqual(self.enter(p, run)[1]["attempt"], 2)
        state = self.assert_stopped(p, run, self.close(p, run, "INCOMPLETE"), "session-incomplete-twice", "boundary")
        self.assertEqual(self.events(p, run).count("boundary"), 1, "the failed session reads as closed")
        self.assertTrue(auto_run.attempt_is_open(state, P1))
        _lines, payload = self.enter(p, run)
        self.assertEqual((payload["session"], payload["attempt"]), (P1, 2))
        self.finish_session(p, P1)
        self.closed(p, run, "COMPLETE")
        self.assertEqual(p.state(run)["counters"]["sessions_closed"], 1)

    def test_counted_checkpoint_needs_no_master_plan(self):
        p = self.pantry()
        run = self.start_pantry(p)
        self.pantry_file(p, "PNT-Master-Plan.md").unlink()
        lines, payload = self.closed(p, run, "CHECKPOINT")
        self.assert_marker(lines, payload, "run")
        state = p.state(run)
        self.assertEqual(state["history"][-1]["event"], "boundary")
        self.assertEqual(state["history"][-1]["detail"], f"{P1} CHECKPOINT")
        self.assertIsNone(state["stop"])


class HeldPathTests(_PantryBase):
    """A held path never counts as uncommitted, `--enter` names it, and the setting is printed."""

    HELD = "src/count.py"

    def write(self, p: _Project, rel: str, text: str) -> None:
        path = p.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def held_lines(self, lines: list[str]) -> list[str]:
        return [line for line in lines if line.startswith("Held path, not committed: ")]

    def gate_on(self, p: _Project, *paths: str) -> str:
        return self.park(p, "session end", where=P2, held_paths=paths or (self.HELD,))

    def loop_run(self, p: _Project, run: str) -> str:
        """Close P1 with one filed item, so that the backlog loop starts. Returns the loop run id."""
        p.file_item("003", P1)
        self.finish_session(p, P1)
        return self.closed(p, run, "COMPLETE", "--candidates-file", str(p.candidates("one")))[1]["loop_run"]

    def after_the_loop(self, p: _Project) -> str:
        """A run in the backlog phase whose loop has ended, with a clean tree."""
        self.write(p, self.HELD, "one\n")
        run = self.start_pantry(p)
        p.finish_loop(self.loop_run(p, run), {"003": "COMPLETE"})
        self.commit(p.root)
        return run

    def assert_uncommitted(self, p: _Project, run: str, *paths: str) -> list[str]:
        before = p.state_path(run).read_bytes()
        code, lines, payload = p.auto("--enter", "--run", run)
        self.assertEqual(code, 4, payload)
        self.assertEqual(payload["paths"], list(paths))
        self.assertEqual(p.state_path(run).read_bytes(), before)
        return lines

    def test_path_of_a_ledger_write_in_the_backlog_phase_is_no_uncommitted_path(self):
        p = self.pantry()
        run = self.after_the_loop(p)
        self.park(p, "PNT-S01-01-02")
        self.assertIn("planwise/Plans/Plan-Decisions/Pantry.json", auto_run.uncommitted_paths(
            {"_project_root": str(p.root)}), "the fixture has no uncommitted ledger")
        self.enter(p, run)

    def test_path_that_a_gate_holds_is_named_and_not_uncommitted(self):
        p = self.pantry()
        run = self.after_the_loop(p)
        self.gate_on(p)
        self.write(p, self.HELD, "two\n")
        self.write(p, "src/other.py", "a file that no gate holds\n")
        lines = self.assert_uncommitted(p, run, "src/other.py")
        self.assertEqual(self.held_lines(lines), [f"Held path, not committed: {self.HELD}"])
        (p.root / "src/other.py").unlink()
        self.assertEqual(self.held_lines(self.enter(p, run)[0]), [f"Held path, not committed: {self.HELD}"])

    def test_path_of_an_answered_gate_is_uncommitted(self):
        p = self.pantry()
        run = self.after_the_loop(p)
        gate = self.gate_on(p)
        self.write(p, self.HELD, "two\n")
        self.answer(p, gate)
        self.assertEqual(self.held_lines(self.assert_uncommitted(p, run, self.HELD)), [])

    def test_path_that_a_gate_holds_is_named_whatever_the_baseline_reads(self):
        for reject in (False, True):
            with self.subTest(phase="run", rejected=reject):
                p = self.pantry(self.new_project())
                self.write(p, self.HELD, "one\n")
                run = self.init_pantry(p)
                self.commit(p.root)
                gate = self.gate_on(p)
                if reject:
                    self.answer(p, gate, "--reject")
                self.write(p, self.HELD, "two\n")
                self.assertEqual(self.held_lines(self.enter(p, run)[0]), [f"Held path, not committed: {self.HELD}"])
        with self.subTest(phase="backlog", changed="before the baseline"):
            p = self.pantry(self.new_project())
            self.write(p, self.HELD, "one\n")
            run = self.start_pantry(p)
            self.commit(p.root)
            self.gate_on(p)
            self.write(p, self.HELD, "two\n")
            loop_id = self.loop_run(p, run)
            self.assertIn(self.HELD, p.state(run)["git_baseline"])
            p.finish_loop(loop_id, {"003": "COMPLETE"})
            self.commit(p.root, self.HELD)
            self.assertEqual(self.held_lines(self.enter(p, run)[0]), [f"Held path, not committed: {self.HELD}"])
        for held in (self.HELD, "src/", "src\\"):
            with self.subTest(phase="run", project="in a subfolder", held=held):
                p, repository = self.subfolder_project()
                self.pantry(p)
                self.write(p, self.HELD, "one\n")
                run = self.init_pantry(p)
                self.commit(repository)
                self.gate_on(p, held)
                self.write(p, self.HELD, "two\n")
                self.assertEqual(self.held_lines(self.enter(p, run)[0]),
                                 [f"Held path, not committed: app/{self.HELD}"])

    def test_path_that_a_gate_holds_in_another_spelling_is_not_uncommitted(self):
        # The dependency reader holds the work behind each of these entries, so the commit check does too.
        for held in ("src", "src/*.py", "./SRC/{count,label}.py", f"{self.HELD}:42", f"{self.HELD}#main",
                     f"{self.HELD}::test_one"):
            with self.subTest(held=held):
                p = self.pantry(self.new_project())
                run = self.after_the_loop(p)
                self.gate_on(p, held)
                self.write(p, self.HELD, "two\n")
                self.write(p, "other/src/count.py", "a file of the same name that no gate holds\n")
                lines = self.assert_uncommitted(p, run, "other/src/count.py")
                self.assertEqual(self.held_lines(lines), [f"Held path, not committed: {self.HELD}"])
                (p.root / "other/src/count.py").unlink()
                self.assertEqual(self.held_lines(self.enter(p, run)[0]), [f"Held path, not committed: {self.HELD}"])

    def test_path_with_pattern_characters_in_its_real_name_holds_itself_alone(self):
        page, settings = "app/[id]/page.tsx", "app/settings/page.tsx"
        for held, real, other in ((page, page, settings), (f"{page}:42", page, settings), (f"{page}#main", page, settings),
                                  ("app/[id]/*.tsx", page, settings), ("routes/$user.tsx",) * 2 + ("routes/index.tsx",),
                                  ("app/{id}", "app/{id}/page.tsx", "app/other/page.tsx")):
            for removed in (False, True):
                with self.subTest(held=held, removed=removed):
                    p = self.pantry(self.new_project())
                    self.write(p, real, "one\n")
                    run = self.after_the_loop(p)
                    self.gate_on(p, held)
                    if removed:
                        shutil.rmtree((p.root / real).parent)
                    else:
                        self.write(p, real, "two\n")
                    self.write(p, other, "finished work that no gate holds\n")
                    lines = self.assert_uncommitted(p, run, other)
                    self.assertEqual(self.held_lines(lines), [f"Held path, not committed: {real}"])

    def test_path_that_a_gate_holds_in_an_absolute_spelling_is_not_uncommitted(self):
        outside = self.tmp / "outside"
        cases = (("absolute", lambda p: (p.root / self.HELD).as_posix(), True),
                 ("absolute folder", lambda p: str(p.root / "src") + os.sep, True),
                 ("leading slash", lambda p: f"/{self.HELD}", True),
                 ("through the parent", lambda p: f"./../{p.root.name}/{self.HELD}", True),
                 ("outside", lambda p: (outside / self.HELD).as_posix(), False),
                 ("beside, with a longer name", lambda p: f"{p.root.as_posix()}2/{self.HELD}", False))
        for name, spelled, covered in cases:
            with self.subTest(entry=name):
                p = self.pantry(self.new_project())
                run = self.after_the_loop(p)
                self.gate_on(p, spelled(p))
                self.write(p, self.HELD, "two\n")
                if covered:
                    self.assertEqual(self.held_lines(self.enter(p, run)[0]), [f"Held path, not committed: {self.HELD}"])
                else:
                    self.assertEqual(self.held_lines(self.assert_uncommitted(p, run, self.HELD)), [])

    def test_path_that_a_gate_holds_beside_the_project_folder_is_not_uncommitted(self):
        for spelled in (str, Path.as_posix, *((lambda path: path.as_posix().upper(),) if os.name == "nt" else ())):
            p, repository = self.subfolder_project()
            other = repository / "other/x.md"
            with self.subTest(entry=spelled(other)):
                self.pantry(p)
                self.write(p, "../other/x.md", "one\n")
                run = self.start_pantry(p)
                p.finish_loop(self.loop_run(p, run), {"003": "COMPLETE"})
                self.commit(repository)
                self.gate_on(p, spelled(other))
                self.write(p, "../other/x.md", "two\n")
                self.write(p, "other/x.md", "a file of the same name that no gate holds\n")
                lines = self.assert_uncommitted(p, run, "app/other/x.md")
                self.assertEqual(self.held_lines(lines), ["Held path, not committed: other/x.md"])

    def git(self, p: _Project, *args: str) -> str:
        return subprocess.run(["git", "-C", str(p.root), *args], check=True, capture_output=True,
                              encoding="utf-8").stdout.strip()

    def test_path_of_a_renamed_file_is_held_when_one_of_its_names_is(self):
        for held, covered in ((self.HELD, True), ("src/new name.py", True), ("src/other.py", False)):
            with self.subTest(held=held):
                p = self.pantry(self.new_project())
                run = self.after_the_loop(p)
                self.gate_on(p, held)
                self.git(p, "mv", self.HELD, "src/new name.py")
                if covered:
                    self.assertEqual(self.held_lines(self.enter(p, run)[0]),
                                     ["Held path, not committed: src/new name.py"])
                else:
                    self.assertEqual(self.held_lines(self.assert_uncommitted(p, run, "src/new name.py")), [])

    def test_path_of_a_renamed_file_is_held_whatever_the_git_config_says(self):
        p = self.pantry()
        run = self.after_the_loop(p)
        self.git(p, "config", "status.renames", "false")
        self.gate_on(p)
        self.git(p, "mv", self.HELD, "src/new.py")
        self.assertEqual(self.held_lines(self.enter(p, run)[0]), ["Held path, not committed: src/new.py"])

    def test_path_of_a_renamed_file_can_hold_an_arrow(self):
        # Windows allows no such file name, so the new name stands in the index only.
        p = self.pantry()
        run = self.after_the_loop(p)
        blob = self.git(p, "rev-parse", f"HEAD:{self.HELD}")
        self.git(p, "rm", "-q", self.HELD)
        self.git(p, "-c", "core.protectNTFS=false", "update-index", "--add", "--cacheinfo",
                 f"100644,{blob},src/a -> b.py")
        self.assert_uncommitted(p, run, "src/a -> b.py")
        self.gate_on(p)
        self.assertEqual(self.held_lines(self.enter(p, run)[0]), ["Held path, not committed: src/a -> b.py"])

    def test_path_that_git_escapes_reads_as_an_older_script_stored_it(self):
        config = {"_project_root": str(self.p.root)}
        for name, stored in (("caf\u00e9.txt", r"caf\303\251.txt"), ("a\tb", r"a\tb"), ("a\x01\\b", r"a\001\\b"),
                             ('"a" b"', r'\"a\" b' + "\\")):
            with self.subTest(name=name):
                self.assertTrue(auto_run.in_baseline(config, {stored: "absent"}, name))
                self.assertFalse(auto_run.in_baseline(config, {}, name))

    def test_path_with_a_line_break_stays_on_one_line(self):
        p = self.pantry()
        run = self.after_the_loop(p)
        blob = self.git(p, "rev-parse", f"HEAD:{self.HELD}")
        self.git(p, "-c", "core.protectNTFS=false", "update-index", "--add", "--cacheinfo",
                 f"100644,{blob},src/a\nb.py")
        self.assertIn("src/a b.py", self.assert_uncommitted(p, run, "src/a\nb.py"))
        self.gate_on(p, "src/")
        self.assertEqual(self.held_lines(self.enter(p, run)[0]), ["Held path, not committed: src/a b.py"])

    @unittest.skipUnless(os.name == "nt", "only Windows reads a path without regard to case")
    def test_path_that_a_gate_holds_in_another_case_is_not_uncommitted(self):
        p = self.pantry()
        run = self.after_the_loop(p)
        self.gate_on(p, (p.root / self.HELD).as_posix().upper())
        self.write(p, self.HELD, "two\n")
        self.enter(p, run)

    def test_path_of_the_project_itself_never_reads_as_a_pattern(self):
        repository = self.tmp / "signs"
        repository.mkdir()
        p = _Project(repository / "a[b]")
        p.inputs = self.tmp / "signs-inputs"
        p.inputs.mkdir()
        self.pantry(p)
        run = self.init_pantry(p)
        self.commit(repository)
        self.gate_on(p, "src/*.py", "../a[b]/docs/note.md")
        for rel in (self.HELD, "docs/note.md", "docs/other.md"):
            self.write(p, rel, "two\n")
        self.assertEqual(self.held_lines(self.enter(p, run)[0]),
                         ["Held path, not committed: a[b]/docs/note.md", f"Held path, not committed: a[b]/{self.HELD}"])

    def test_path_check_outside_git_prints_one_note(self):
        p = self.pantry()
        run = self.init_pantry(p)
        self.gate_on(p)
        lines, payload = self.enter(p, run)
        self.assertEqual(len([line for line in lines if line.startswith("note: the held paths were not checked: ")]), 1,
                         lines)
        self.assertEqual(payload["phase"], "run")
        # With no held path there is nothing to look for, so no git process starts.
        p = self.pantry(self.new_project())
        run = self.init_pantry(p)
        self.park(p, P2)
        with mock.patch.object(auto_run.subprocess, "run", side_effect=AssertionError("a process started")):
            lines, _payload = self.enter(p, run)
        self.assertFalse(any("held paths were not checked" in line for line in lines), lines)

    IGNORES = ("", "vendor/\n")

    def test_path_of_a_nested_repository_is_named_when_its_own_git_lists_it(self):
        new, gone, plain = "vendor/lib/new.py", "vendor/lib/gone.py", "vendor/plain/new.py"
        cases = (((new,), [new], [new]),
                 (("vendor/",), [gone, new], ["vendor/lib/", plain, gone, new]),
                 (("**/new.py",), [new], [plain, new]),
                 ((gone, "vendor/lib/old.py", plain), [gone], [plain, gone]))
        for ignore in self.IGNORES:
            for held, when_ignored, when_not in cases:
                with self.subTest(ignore=ignore, held=held):
                    p = self.pantry(self.new_project())
                    self.put(p, ".gitignore", ignore.encode())
                    run = self.init_pantry(p)
                    self.commit(p.root)
                    self.gate_on(p, *held)
                    self.put(p, gone, b"one\n")
                    self.nested(p, "vendor/lib", new=b"two\n")
                    (p.root / gone).unlink()
                    self.put(p, plain, b"a folder that is no repository\n")
                    lines = self.held_lines(self.enter(p, run)[0])
                    self.assertCountEqual(lines, [f"Held path, not committed: {name}"
                                                  for name in (when_ignored if ignore else when_not)])

    def test_path_with_pattern_characters_that_a_nested_repository_deleted_holds_itself_alone(self):
        p = self.pantry()
        self.put(p, "vendor/lib/app/[id]/page.py", b"one\n")
        self.nested(p, "vendor/lib")
        self.put(p, "vendor/lib/app/settings/page.py", b"finished work\n")
        shutil.rmtree(p.root / "vendor/lib/app/[id]")
        config = config_loader.load_config(config_path=p.config_path)
        for held in ("vendor/lib/app/[id]/page.py", "vendor/lib/app/[id]/*.py"):
            for name, is_held in (("vendor/lib/app/[id]/page.py", True), ("vendor/lib/app/settings/page.py", False)):
                with self.subTest(held=held, name=name):
                    self.assertIs(auto_run.is_held_path(config, (name, name), [held]), is_held)
        # A repository that could start a command of its own is not asked, and the name then holds more.
        self.command_in(p.root / "vendor/lib", "filter", self.tmp / "marker")
        config = config_loader.load_config(config_path=p.config_path)
        (self.tmp / "marker").unlink(missing_ok=True)
        self.assertTrue(auto_run.is_held_path(config, ("vendor/lib/app/settings/page.py",) * 2, ["vendor/lib/app/[id]/page.py"]))
        self.assertFalse((self.tmp / "marker").exists())

    def test_path_of_a_nested_repository_without_git_leaves_the_other_lines(self):
        p = self.pantry()
        self.write(p, self.HELD, "one\n")
        self.put(p, ".gitignore", b"vendor/\n")
        run = self.init_pantry(p)
        self.commit(p.root)
        self.gate_on(p, self.HELD, "vendor/lib/new.py")
        self.write(p, self.HELD, "two\n")
        self.nested(p, "vendor/lib", new=b"two\n")
        (p.root / "vendor/lib/.git").rename(self.tmp / "away.git")
        self.put(p, "vendor/lib/.git", b"gitdir: gone\n")
        lines = self.enter(p, run)[0]
        self.assertEqual(self.held_lines(lines), [f"Held path, not committed: {self.HELD}"])
        notes = [line for line in lines if line.startswith("note: the held paths")]
        self.assertEqual(len(notes), 1, lines)
        self.assertTrue(notes[0].startswith("note: the held paths in vendor/lib were not checked: "), notes)

    def test_path_below_a_folder_that_cannot_be_listed_leaves_the_other_lines(self):
        p = self.pantry()
        self.write(p, self.HELD, "one\n")
        self.put(p, ".gitignore", b"vendor/\n")
        run = self.init_pantry(p)
        self.commit(p.root)
        self.gate_on(p, self.HELD, "vendor/")
        self.write(p, self.HELD, "two\n")
        self.put(p, "vendor/sub/new.py", b"two\n")
        with self.unlisted_folder(p.root.resolve() / "vendor", PermissionError(13, "denied")):
            lines = self.enter(p, run)[0]
        self.assertEqual(self.held_lines(lines), [f"Held path, not committed: {self.HELD}"])
        notes = [line for line in lines if line.startswith("note: the held paths in nested repositories were not all checked: "
                                                           "cannot list the folder ")]
        self.assertEqual(len(notes), 1, lines)

    def test_path_check_starts_no_command_of_a_nested_repository(self):
        for kind in self.COMMANDS:
            with self.subTest(command=kind):
                p = self.pantry(self.new_project())
                self.put(p, ".gitignore", b"vendor/\n")
                run = self.init_pantry(p)
                self.commit(p.root)
                self.gate_on(p, "vendor/lib/new.py")
                self.nested(p, "vendor/lib")
                marker = self.tmp / f"started-{kind}"
                self.command_in(p.root / "vendor/lib", kind, marker)
                self.put(p, "vendor/lib/new.py", b"two\n")
                lines = self.enter(p, run)[0]
                self.assertFalse(marker.exists())
                notes = [line for line in lines if line.startswith("note: the held paths in vendor/lib were not checked: ")
                         and "could start a command" in line]
                if kind in ("hook", "submodule"):  # git writes no index, and enters no submodule
                    self.assertEqual((notes, self.held_lines(lines)), ([], ["Held path, not committed: vendor/lib/new.py"]))
                else:
                    self.assertEqual((len(notes), self.held_lines(lines)), (1, []), lines)

    def test_path_of_a_nested_repository_with_the_monitor_of_git_is_named(self):
        for value in ("true", "false"):  # a word, and no command
            with self.subTest(value=value):
                p = self.pantry(self.new_project())
                run = self.init_pantry(p)
                self.commit(p.root)
                self.gate_on(p, "vendor/lib/new.py")
                self.nested(p, "vendor/lib", new=b"two\n")
                subprocess.run(["git", "-C", str(p.root / "vendor/lib"), "config", "core.fsmonitor", value], check=True)
                self.assertEqual(self.held_lines(self.enter(p, run)[0]), ["Held path, not committed: vendor/lib/new.py"])

    def test_path_check_asks_git_only_with_a_harmless_configuration(self):
        repository = self.tmp / "asked"
        repository.mkdir()
        (repository / "old.py").write_bytes(b"one\n")
        self.commit(repository)

        def git(*args: str) -> None:
            subprocess.run(["git", "-C", str(repository), *args], check=True, capture_output=True)

        for key, value in (("remote.origin.url", "x"), ("remote.origin.promisor", "true"), ("branch.a.b.merge", "x"),
                           ("core.hooksPath", ".husky/_"), ("core.fsmonitor", "TRUE"), ("submodule.active", "."),
                           ("lfs.repositoryformatversion", "0"), ("user.name", "a"), ("core.sparseCheckout", "false"),
                           ("remote.origin.gh-resolved", "base"), ("http.postBuffer", "1"), ("maintenance.auto", "true"),
                           ("core.fscache", "true"), ("credential.helper", "x")):
            with self.subTest(harmless=key):
                git("config", key, value)
                self.assertEqual(auto_run.own_command(repository), "")
                git("config", "--unset", key)
        for key in ("remote.origin.uploadpack", "core.sshCommand", "lfs.extension.e.clean", "filter.a=b.process",
                    "core.fsmonitor", "core.alternateRefsCommand", "made.up", "include.path"):
            with self.subTest(refused=key):
                git("config", key, "touch started")
                self.assertIn(key.lower(), auto_run.own_command(repository).lower())
                git("config", "--unset", key)
        with self.subTest("a filter that the user has too"), mock.patch.dict(os.environ, {
                "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "filter.lfs.clean",
                "GIT_CONFIG_VALUE_0": "git-lfs clean -- %f"}):
            git("config", "filter.lfs.clean", "git-lfs clean -- %f")
            self.assertEqual(auto_run.own_command(repository), "")
            git("config", "filter.lfs.clean", "touch started")
            self.assertIn("filter.lfs.clean", auto_run.own_command(repository))

    def test_path_check_enters_no_submodule_of_a_nested_repository(self):
        # A submodule can lead git to another folder: by `core.worktree`, and on Windows as a junction.
        for by_link in (False, True):
            if by_link and os.name != "nt":
                continue
            with self.subTest(by_link=by_link):
                p = self.pantry(self.new_project())
                self.put(p, ".gitignore", b"vendor/\n")
                run = self.init_pantry(p)
                self.commit(p.root)
                self.gate_on(p, "vendor/lib/new.py")
                lib, far, marker = p.root / "vendor/lib", p.root / "vendor/far", self.tmp / f"entered-{by_link}"
                self.nested(p, "vendor/far")
                self.nested(p, "vendor/far/deep")
                self.command_in(far if by_link else far / "deep", "filter", marker)
                self.nested(p, "vendor/lib")
                self.nested(p, "vendor/lib/part")
                self.nested(p, "vendor/lib/part/deep")

                def git(folder: Path, *args: str) -> None:
                    subprocess.run(["git", "-C", str(folder), *args], check=True, capture_output=True)

                git(lib / "part", "submodule", "add", "-q", "./deep", "deep")
                self.commit(lib / "part")
                git(lib, "submodule", "add", "-q", "./part", "part")
                self.commit(lib)
                if by_link:
                    (lib / "part").rename(self.tmp / "away-part")
                    subprocess.run(["cmd", "/c", "mklink", "/J", str(lib / "part"), str(far)], check=True, capture_output=True)
                else:
                    (lib / "part/deep").rename(self.tmp / "away-deep")
                    git(lib / "part", "config", "core.worktree", str(far))
                for number in (2, 3):  # the first call proves that a plain `git status` starts the command
                    os.utime((far if by_link else far / "deep") / "old.py", (1_000_000_000 + number,) * 2)
                    if number == 2:
                        git(lib, "status", "--porcelain")
                        self.assertTrue(marker.exists(), "the fixture starts no command")
                        marker.unlink()
                self.put(p, "vendor/lib/new.py", b"two\n")
                self.assertEqual(self.held_lines(self.enter(p, run)[0]), ["Held path, not committed: vendor/lib/new.py"])
                self.assertFalse(marker.exists())
                auto_run.only_held_work(self.config(p), ("vendor/lib/", "vendor/lib/"), ["vendor/lib/new.py"])
                self.assertFalse(marker.exists())

    def test_path_check_leaves_a_folder_with_a_broken_git_to_the_project(self):
        p = self.pantry()
        self.write(p, "docs/a.md", "one\n")
        run = self.init_pantry(p)
        self.commit(p.root)
        self.gate_on(p, "docs/")
        (p.root / "docs/.git").mkdir()  # git takes no notice of it
        lines = self.enter(p, run)[0]
        self.assertEqual([line for line in lines if "eld path" in line], [])
        self.write(p, "docs/a.md", "two\n")
        self.assertEqual(self.held_lines(self.enter(p, run)[0]), ["Held path, not committed: docs/a.md"])

    def test_path_check_gives_git_no_transport_in_a_nested_repository(self):
        # A partial clone would fetch a missing object, and its configuration names the program that does it.
        p = self.pantry()
        self.put(p, ".gitignore", b"vendor/\n")
        run = self.init_pantry(p)
        self.commit(p.root)
        self.gate_on(p, "vendor/lib/new.py")
        self.nested(p, "vendor/lib", new=b"two\n")
        real, calls = subprocess.run, []

        def spy(command, **options):
            if "--git-dir=.git" in command:
                calls.append((command, options.get("env") or {}))
            return real(command, **options)

        with mock.patch.object(auto_run.subprocess, "run", spy):
            self.enter(p, run)
            auto_run.files_below(p.root / "vendor/lib")
        for word in ("config", "status", "--others"):
            self.assertTrue(any(word in command for command, _env in calls), word)
        for command, env in calls:
            with self.subTest(command=command):
                self.assertEqual((env.get("GIT_ALLOW_PROTOCOL"), env.get("GIT_NO_LAZY_FETCH")), ("none", "1"))
                self.assertIn("--no-optional-locks", command)

    @contextlib.contextmanager
    def unlisted_folder(self, folder: Path, error: OSError):
        """While it is active, a listing of `folder` raises `error`. It has to happen once at least."""
        real = os.scandir
        with simulated_errors() as sim:
            def scandir(place="."):
                if Path(place) == folder:
                    raise sim.error(type(error)(*error.args, str(place)))
                return real(place)

            with mock.patch.object(os, "scandir", scandir):
                yield

    def test_path_search_keeps_what_it_found_beside_a_folder_that_it_cannot_list(self):
        for error, noted in ((PermissionError(13, "denied"), 1), (FileNotFoundError(2, "gone"), 0)):
            with self.subTest(error=type(error).__name__):
                p = self.pantry(self.new_project())
                self.put(p, ".gitignore", b"vendor/\ncache/\n")
                run = self.init_pantry(p)
                self.commit(p.root)
                self.gate_on(p, "**/new.py")
                self.nested(p, "vendor/lib", new=b"two\n")
                self.put(p, "cache/a.txt", b"another program deletes this folder\n")
                with self.unlisted_folder(p.root.resolve() / "cache", error):
                    lines = self.enter(p, run)[0]
                self.assertEqual(self.held_lines(lines), ["Held path, not committed: vendor/lib/new.py"])
                self.assertEqual(len([line for line in lines if line.startswith("note: the held paths in nested")]), noted)

    def test_path_search_enters_no_folder_that_the_pattern_cannot_reach(self):
        for held in ("*.md", "docs/*/a.md", "src/*.py"):
            with self.subTest(held=held):
                p = self.pantry(self.new_project())
                self.put(p, ".gitignore", b"pgdata/\n")
                run = self.init_pantry(p)
                self.commit(p.root)
                self.gate_on(p, held)
                for folder in ("pgdata", "docs/b/pgdata", "src/pgdata"):
                    self.put(p, f"{folder}/base", b"of another user\n")
                real, seen = os.scandir, []

                def scandir(place=".", real=real, seen=seen):
                    seen.append(Path(place).name)
                    return real(place)

                with mock.patch.object(os, "scandir", scandir):
                    self.enter(p, run)
                self.assertNotIn("pgdata", seen)

    def test_path_search_stays_in_the_repository_of_the_project(self):
        for held, named in (("../../*/app/vendor/lib/new.py", []), ("../*/vendor/lib/new.py", []),
                            ("../..", ["app/vendor/lib/new.py"])):
            with self.subTest(held=held):
                p, repository = self.subfolder_project()
                self.pantry(p)
                (repository / ".gitignore").write_bytes(b"vendor/\n")
                run = self.init_pantry(p)
                self.commit(repository)
                self.nested(p, "vendor/lib", new=b"two\n")
                self.gate_on(p, held)
                real, seen = os.scandir, []

                def scandir(place=".", real=real, seen=seen):
                    seen.append(Path(place).resolve())
                    return real(place)

                with mock.patch.object(auto_run.os, "scandir", scandir):
                    config = self.config(p)
                    lines = auto_run.held_path_lines(config, [held])
                self.assertEqual([line for line in self.held_lines(lines) if "vendor" in line],
                                 [f"Held path, not committed: {name}" for name in named])
                self.assertEqual([place for place in seen if not place.is_relative_to(repository.resolve())], [])
                self.enter(p, run)

    def test_path_in_a_nested_repository_is_found_by_a_pattern_that_reaches_it(self):
        for held in ("*/lib/new.py", "vendor/l*/new.py", "{vendor,other}/lib/*.py", "<any>/new.py", "VENDOR/*/new.py", "v*/",
                     "VENDOR/lib/new.py", "Vendor/"):
            with self.subTest(held=held):
                p = self.pantry(self.new_project())
                self.put(p, ".gitignore", b"vendor/\n")
                run = self.init_pantry(p)
                self.commit(p.root)
                self.gate_on(p, held)
                self.nested(p, "vendor/lib", new=b"two\n")
                self.assertEqual(self.held_lines(self.enter(p, run)[0]), ["Held path, not committed: vendor/lib/new.py"])

    def test_path_in_a_checkout_beside_its_nested_repository_counts_with_any_other_held_path(self):
        for held in (("vendor/trees/",), ("vendor/trees/", "vendor/lib/x.py")):
            with self.subTest(held=held):
                p = self.pantry(self.new_project())
                self.put(p, ".gitignore", b"vendor/\n")
                run = self.init_pantry(p)
                self.commit(p.root)
                self.gate_on(p, *held)
                self.put(p, "vendor/Outputs/any.txt", b"any\n")
                self.nested(p, "vendor/lib")
                subprocess.run(["git", "-C", str(p.root / "vendor/lib"), "worktree", "add", "-q", "-b", "peer",
                                str(p.root / "vendor/trees/peer")], check=True, capture_output=True)
                self.put(p, "vendor/trees/peer/new.py", b"two\n")
                self.assertEqual(self.held_lines(self.enter(p, run)[0]), ["Held path, not committed: vendor/trees/peer/new.py"])

    def test_path_in_another_checkout_of_a_nested_repository_counts_only_by_its_name(self):
        peer = "vendor/lib/trees/peer/new.py"
        for held, named in (("vendor/", []), ("**/new.py", []), (peer, [peer])):
            with self.subTest(held=held):
                p = self.pantry(self.new_project())
                self.put(p, ".gitignore", b"vendor/\n")
                run = self.init_pantry(p)
                self.commit(p.root)
                self.gate_on(p, held)
                self.nested(p, "vendor/lib")
                subprocess.run(["git", "-C", str(p.root / "vendor/lib"), "worktree", "add", "-q", "-b", "peer",
                                str(p.root / "vendor/lib/trees/peer")], check=True, capture_output=True)
                self.put(p, peer, b"work of another session\n")
                self.assertEqual(self.held_lines(self.enter(p, run)[0]),
                                 [f"Held path, not committed: {name}" for name in named])

    def test_path_in_a_peer_checkout_that_the_project_lists_is_left_out(self):
        for submodule in (False, True):  # the folder of git of a submodule lies in the one of the project
            with self.subTest(submodule=submodule):
                p = self.pantry(self.new_project())
                run = self.init_pantry(p)
                self.commit(p.root)
                self.gate_on(p, "**/new.py")
                self.nested(p, "vendor/lib")
                lib, peer = p.root / "vendor/lib", "vendor/lib/trees/peer" if submodule else "vendor/peer"
                if submodule:
                    for args in (("submodule", "add", "-q", "./vendor/lib", "vendor/lib"),
                                 ("submodule", "absorbgitdirs", "vendor/lib")):
                        subprocess.run(["git", "-C", str(p.root), *args], check=True, capture_output=True)
                    self.assertTrue((lib / ".git").is_file())
                    self.commit(p.root)
                subprocess.run(["git", "-C", str(lib), "worktree", "add", "-q", "-b", "peer", str(p.root / peer)],
                               check=True, capture_output=True)
                self.put(p, f"{peer}/new.py", b"work of another session\n")
                self.assertEqual(self.held_lines(self.enter(p, run)[0]), [])
                if submodule:
                    self.put(p, "vendor/lib/new.py", b"two\n")
                    names = next(names for names in auto_run.uncommitted_paths(self.config(p)).items() if "lib" in names[0])
                    self.assertTrue(auto_run.only_held_work(self.config(p), names, ["**/new.py"]))

    def test_path_of_a_nested_repository_with_held_work_only_is_not_uncommitted(self):
        lib, deep = "vendor/lib", "vendor/lib/deep"

        def clean(p: _Project) -> None:
            self.nested(p, lib)

        def only_held(p: _Project) -> None:
            self.nested(p, lib, new=b"two\n")

        def one_free(p: _Project) -> None:
            self.nested(p, lib, new=b"two\n", free=b"no gate holds this file\n")

        def deep_held(p: _Project) -> None:
            self.nested(p, lib)
            self.nested(p, deep, new=b"two\n")

        def deep_free(p: _Project) -> None:
            self.nested(p, lib)
            self.nested(p, deep, new=b"two\n", free=b"no gate holds this file\n")

        def submodule(p: _Project, inner: str = "") -> None:
            """`lib` as a submodule of the project, or `inner` as a submodule of the nested `lib`."""
            self.nested(p, inner or lib)
            folder, name = (p.root / lib, "deep") if inner else (p.root, lib)
            subprocess.run(["git", "-C", str(folder), "submodule", "add", "-q", f"./{name}", name], check=True,
                           capture_output=True)
            self.commit(folder)
            self.put(p, f"{inner or lib}/new.py", b"two\n")

        def new_commit(p: _Project, inner: str = "") -> None:
            submodule(p, inner)
            (p.root / (inner or lib) / "new.py").unlink()
            self.put(p, f"{inner or lib}/later.py", b"a commit that the repository around it does not record\n")
            self.commit(p.root / (inner or lib))
            self.put(p, f"{inner or lib}/new.py", b"two\n")

        def deep_submodule(p: _Project) -> None:
            self.nested(p, lib)
            submodule(p, deep)

        def deep_new_commit(p: _Project) -> None:
            self.nested(p, lib)
            new_commit(p, deep)

        def peer(p: _Project) -> None:
            only_held(p)
            subprocess.run(["git", "-C", str(p.root / lib), "worktree", "add", "-q", "-b", "peer",
                            str(p.root / lib / "trees/peer")], check=True, capture_output=True)

        cases = ((clean, ["vendor/lib/"]), (only_held, []), (one_free, ["vendor/lib/"]), (deep_held, []), (peer, []),
                 (deep_free, ["vendor/lib/"]), (deep_submodule, []), (deep_new_commit, ["vendor/lib/"]))
        for ignore in self.IGNORES:
            for make, listed in (*cases, *(((submodule, []), (new_commit, [lib])) if not ignore else ())):
                with self.subTest(ignore=ignore, case=make.__name__):
                    p = self.pantry(self.new_project())
                    self.put(p, ".gitignore", ignore.encode())
                    run = self.after_the_loop(p)
                    make(p)
                    if make in (submodule, new_commit):
                        self.assertNotIn("vendor/lib/", auto_run.uncommitted_paths({"_project_root": str(p.root)}))
                    self.gate_on(p, "**/new.py")
                    if listed and not ignore:
                        self.assert_uncommitted(p, run, *listed)
                    else:
                        self.enter(p, run)

    def test_path_below_a_subfolder_project_counts_when_it_changes_after_the_baseline(self):
        # `git status` prints a path from the root of the repository, not from the project folder.
        p, repository = self.subfolder_project()
        self.pantry(p)
        run = self.start_pantry(p)
        self.commit(repository)
        self.write(p, "src/notes.txt", "dirty before the loop\n")
        p.finish_loop(self.loop_run(p, run), {"003": "COMPLETE"})
        self.commit(repository, "app/src/notes.txt")
        self.write(p, "src/notes.txt", "changed in the backlog phase\n")
        self.assert_uncommitted(p, run, "app/src/notes.txt")
        # The bytes of the baseline are back, so the same dirty path is no change of the backlog phase.
        self.write(p, "src/notes.txt", "dirty before the loop\n")
        self.enter(p, run)

    def test_decisions_setting_is_printed_at_init_and_enter(self):
        cases = ((RECOMMEND, "recommend"), ("  auto_run_decisions: stop\n", "stop"),
                 ("  auto_run_decisions: recomend\n", "stop"), ("", "recommend"))
        for context, word in cases:
            with self.subTest(context=context):
                p = self.pantry(self.new_project())
                p.write_config(LAND_KEY_OFF + context)
                code, lines, payload = p.auto("--init", "--plan", PANTRY_ARG)
                self.assertEqual((code, payload["decisions"]), (0, word), payload)
                before = next(i for i, line in enumerate(lines) if line.startswith("Unattended questions: "))
                self.assertEqual(lines[before + 1], f"Decisions: {word}")
                lines, payload = self.enter(p, payload["run"])
                self.assertIn(f"Decisions: {word}", lines)
                self.assertEqual(payload["decisions"], word)


class _CheckoutBase(_PantryBase):
    """The run state names the checkout that holds the work, and `--enter` refuses in every other one.

    `claude --bg` creates a run in the main checkout and works in a linked worktree. Each worktree
    here is a real one, and a view of the project at its folder makes the calls of the session.
    """

    MOVED = ("root", "planwise_dir", "backlog_dir", "loop_runs_dir", "plans_dir", "runs_dir", "plan_dir",
             "config_path", "index_path")

    def view(self, p: _Project, folder: Path) -> _Project:
        """The project `p` at another folder. The constructor would write a new project there."""
        view = copy.copy(p)
        view.rows = [list(row) for row in p.rows]
        view.hub_rows = list(p.hub_rows)
        for name in self.MOVED:
            setattr(view, name, folder / getattr(p, name).relative_to(p.root))
        return view

    def git(self, folder: Path, *args: str) -> None:
        subprocess.run(["git", "-C", str(folder), *args], check=True, capture_output=True)

    def worktree(self, p: _Project, name: str = "wt") -> _Project:
        """Add a linked worktree of the committed project `p` and return its view."""
        folder = self.tmp / f"{p.root.name}-{name}"
        self.git(p.root, "worktree", "add", "-q", "-b", name, str(folder))
        return self.view(p, folder)

    def checkouts(self) -> tuple[_Project, _Project]:
        """A new committed project with two open sessions: (main checkout, linked worktree)."""
        p = self.new_project()
        p.two_session_plan()
        p.git_commit_all()
        return p, self.worktree(p)

    def entered(self) -> tuple[_Project, _Project, str]:
        """As a `--bg` run starts: `--init` and the first `--enter` in the main checkout."""
        p, wt = self.checkouts()
        return p, wt, self.start(p)

    def recorded(self) -> tuple[_Project, _Project, str]:
        """A run that a CHECKPOINT in the worktree tied to it."""
        p, wt, run = self.entered()
        self.done_ok(wt.auto("--boundary", "--run", run, "--outcome", "CHECKPOINT"))
        self.assertEqual(p.state(run)["checkout"], self.text(wt.root))
        return p, wt, run

    def text(self, folder: Path) -> str:
        return folder.resolve().as_posix()

    def done_ok(self, result: tuple[int, list[str], dict]) -> tuple[list[str], dict]:
        code, lines, payload = result
        self.assertEqual(code, 0, (lines, payload))
        return lines, payload

    def close_first(self, wt: _Project, run: str) -> None:
        wt.set_row(0, DONE)
        self.done_ok(wt.auto("--boundary", "--run", run, "--outcome", "COMPLETE"))

    def assert_refused(self, p: _Project, run: str, folder: Path, path: Path | None = None) -> tuple[list[str], dict]:
        """`--enter` in `p` is refused, names `folder` and writes nothing. `path` is a state file outside `p`."""
        state_path = path or p.state_path(run)
        before = state_path.read_bytes()
        code, lines, payload = p.auto("--enter", "--run", run if path is None else str(path))
        self.assertEqual((code, payload.get("refusal")), (1, "work-in-other-checkout"), (lines, payload))
        self.assertEqual(payload["checkout"], self.text(folder))
        self.assertFalse(any(line.startswith(auto_run.MARKER_PREFIX) for line in lines), lines)
        self.assertEqual(state_path.read_bytes(), before)
        return lines, payload

    def edit_state(self, path: Path, **keys) -> None:
        """Set keys of a state file; None removes a key."""
        state = json.loads(path.read_text(encoding="utf-8"))
        for key, value in keys.items():
            if value is None:
                state.pop(key, None)
            else:
                state[key] = value
        path.write_text(json.dumps(state, indent=2), encoding="utf-8")

    def chain(self, p: _Project) -> tuple[dict, Path]:
        """The state that `plan_chain.py --init` writes in `p`, and its path."""
        _lines, payload = self.done_ok(_run_main(plan_chain, [
            "--config", str(p.config_path), "--init", "--input", "prompt", "--mode", "unattended"]))
        path = Path(payload["state"])
        state = json.loads(path.read_text(encoding="utf-8"))
        self.assertIsNone(state["plan"])
        return state, path

    def refusal(self, p: _Project, state: dict, path: Path, repeat: str = "chain.py --go") -> auto_run.LoopExit:
        with self.assertRaises(auto_run.LoopExit) as caught:
            auto_run.check_checkout(self.config(p), state, path, repeat=repeat)
        self.assertEqual((caught.exception.code, caught.exception.extra["refusal"]), (1, "work-in-other-checkout"))
        return caught.exception


class CheckoutTests(_CheckoutBase):
    """The key `checkout`, the refusal of `--enter` and the line of `--status`."""

    def test_checkout_without_the_work_never_opens_a_closed_session_again(self):
        p, wt, run = self.entered()
        self.close_first(wt, run)
        self.assert_refused(p, run, wt.root)
        self.assertEqual({key: row["attempts"] for key, row in p.state(run)["sessions"].items()}, {S1: 1})

    def test_checkout_with_the_work_opens_the_next_session(self):
        p, wt, run = self.entered()
        self.close_first(wt, run)
        self.assert_refused(p, run, wt.root)
        self.assertEqual(self.enter(wt, run)[1]["session"], S2)
        self.assertEqual(p.state(run)["sessions"][S1]["attempts"], 1)

    def test_checkout_refusal_stands_in_the_phases_stopped_and_backlog(self):
        p, wt, run = self.recorded()
        self.enter(wt, run)
        self.done_ok(wt.auto("--stop", "--run", run, "--reason", "other"))
        self.assertEqual(p.state(run)["phase"], "stopped")
        self.assert_refused(p, run, wt.root)
        self.enter(wt, run)
        wt.file_item("003", S1)
        wt.set_row(0, DONE)
        _lines, payload = self.done_ok(wt.auto("--boundary", "--run", run, "--outcome", "COMPLETE",
                                               "--candidates-file", str(wt.candidates("one"))))
        self.assertEqual(payload["phase"], "backlog")
        # A new path of the main checkout would give exit 4, if anything looked for it.
        (p.root / "notes.txt").write_text("new in the main checkout\n", encoding="utf-8")
        self.assert_refused(p, run, wt.root)
        wt.finish_loop(payload["loop_run"], {"003": "COMPLETE"})
        self.assert_refused(p, run, wt.root)
        self.assertIsNone(p.state(run)["items"]["003"]["loop_outcome"])

    def test_checkout_is_recorded_by_a_checkpoint(self):
        p, wt, run = self.recorded()
        self.assert_refused(p, run, wt.root)

    def test_checkout_is_recorded_by_each_saving_call(self):
        def backlog(p: _Project, run: str) -> None:
            p.file_item("003", S1)
            self.done_ok(p.auto("--boundary", "--run", run, "--outcome", "COMPLETE",
                                "--candidates-file", str(p.candidates("one"))))

        def finished(p: _Project, run: str) -> None:
            p.set_row(0, DONE)
            p.set_row(1, DONE)
            self.done_ok(p.auto("--boundary", "--run", run, "--outcome", "COMPLETE"))

        cases = {
            "admit": (None, 0, ("--admit", "--count", "1")),
            "loop-candidate": (backlog, 0, ("--loop-candidate", "--label", "a", "--class", "bug")),
            "stop": (None, 0, ("--stop", "--reason", "other")),
            "boundary that stops": (None, 1, ("--boundary", "--outcome", "COMPLETE", "--candidates-file")),
            "land": (finished, 0, ("--land",)),
        }
        for name, (prepare, expected, argv) in cases.items():
            with self.subTest(call=name):
                p, wt, run = self.entered()
                if prepare:
                    prepare(p, run)
                self.assertNotIn("checkout", p.state(run))
                if expected:
                    argv = (*argv, str(p.candidates("one")))
                with mock.patch.object(auto_run, "land_outcome", return_value=("skipped", "a fixture", [])):
                    code, _lines, payload = wt.auto(*argv, "--run", run)
                self.assertEqual(code, expected, payload)
                self.assertEqual(p.state(run)["checkout"], self.text(wt.root))

    def test_checkout_is_recorded_by_an_enter_in_the_worktree_only(self):
        p, wt, run = self.entered()
        self.assertNotIn("checkout", p.state(run))
        self.assertEqual(self.enter(wt, run)[1]["session"], S1)
        self.assertEqual(p.state(run)["checkout"], self.text(wt.root))

    def test_checkout_on_record_survives_a_call_from_another_one(self):
        p, wt, run = self.recorded()
        second = self.worktree(p, "second")
        for other in (p, second):
            with self.subTest(folder=other.root.name):
                self.done_ok(other.auto("--stop", "--run", run, "--reason", "other"))
                self.assertEqual(p.state(run)["checkout"], self.text(wt.root))
                self.assert_refused(p, run, wt.root)
                path = p.state_path(run)
                before = path.read_bytes()
                code, _lines, payload = second.auto("--enter", "--run", run)
                self.assertEqual((code, payload["checkout"]), (1, self.text(wt.root)))
                self.assertEqual(path.read_bytes(), before)
                self.enter(wt, run)

    def test_checkout_refusal_repeats_the_session_cap_of_the_person(self):
        p, wt, run = self.recorded()
        code, _lines, payload = p.auto("--enter", "--run", run, "--max-sessions", "5")
        self.assertEqual((code, payload.get("refusal")), (1, "work-in-other-checkout"), payload)
        command = f"auto_run.py --enter --run {run} --max-sessions 5"
        self.assertIn(f"Repeat this command in that folder: {command}. ", payload["error"])
        lines, _payload = self.done_ok(wt.auto(*command.split()[1:]))
        self.assertIn("Session cap: 5 (--max-sessions)", lines)

    def test_checkout_that_is_gone_refuses_nothing(self):
        for rest in (False, True):
            with self.subTest(empty_folder=rest):
                p, wt, run = self.recorded()
                self.git(p.root, "worktree", "remove", "--force", str(wt.root))
                if rest:
                    wt.root.mkdir()
                self.assertEqual(wt.root.exists(), rest)
                self.assertEqual(self.enter(p, run)[1]["session"], S1)
                self.assertNotIn("checkout", p.state(run))

    def test_checkout_missing_from_an_old_state_file_refuses_nothing(self):
        p, wt, run = self.entered()
        self.close_first(wt, run)
        self.edit_state(p.state_path(run), checkout=None)
        self.assertEqual(self.enter(p, run)[1]["session"], S1)
        self.assertNotIn("checkout", p.state(run))

    def test_checkout_of_a_run_created_in_a_worktree_is_that_worktree(self):
        p, wt = self.checkouts()
        run = self.init(wt)
        self.assertEqual((wt.state(run)["checkout"], wt.state(run)["baseline_checkout"]), (self.text(wt.root),) * 2)
        self.enter(wt, run)
        self.close_first(wt, run)
        self.assertEqual(self.enter(wt, run)[1]["session"], S2)
        self.assertEqual(wt.state(run)["checkout"], self.text(wt.root))
        path = wt.state_path(run)
        self.assert_refused(p, run, wt.root, path)
        self.done_ok(p.auto("--stop", "--run", str(path), "--reason", "other"))
        self.assertEqual(wt.state(run)["checkout"], self.text(wt.root))
        self.assert_refused(p, run, wt.root, path)
        lines, _payload = self.done_ok(wt.auto("--status", "--run", run))
        self.assertIn(f"Checkout: {self.text(wt.root)}", lines)
        self.enter(wt, run)
        lines, _payload = self.done_ok(wt.auto("--stop", "--run", run, "--reason", "other"))
        self.assertFalse([line for line in lines if line.startswith("Checkout:")], lines)

    def test_checkout_of_an_older_state_file_in_a_worktree_is_its_place(self):
        # An older script wrote no key, so the place of the file names the worktree.
        p, wt = self.checkouts()
        run = self.start(wt)
        path = wt.state_path(run)
        self.edit_state(path, checkout=None, baseline_checkout=None)
        self.assert_refused(p, run, wt.root, path)
        self.done_ok(p.auto("--stop", "--run", str(path), "--reason", "other"))
        self.assertNotIn("checkout", wt.state(run))
        self.enter(wt, run)
        self.assertEqual(wt.state(run)["checkout"], self.text(wt.root))

    def test_checkout_of_a_normal_run_is_never_recorded(self):
        p, _wt = self.checkouts()
        run = self.init(p)
        calls = [("--enter",), ("--admit", "--count", "0"), ("--boundary", "--outcome", "CHECKPOINT"), ("--enter",),
                 ("--stop", "--reason", "other"), ("--enter",), ("--boundary", "--outcome", "COMPLETE"), ("--enter",),
                 ("--boundary", "--outcome", "COMPLETE")]
        closes = 0
        self.assertNotIn("checkout", p.state(run))
        for argv in calls:
            if argv[-1] == "COMPLETE":
                p.set_row(closes, DONE)
                closes += 1
            self.done_ok(p.auto(*argv, "--run", run))
            self.assertNotIn("checkout", p.state(run), argv)
        self.assertEqual(p.state(run)["phase"], "done")

    def test_checkout_of_a_finished_run_refuses_nothing(self):
        p, wt, run = self.recorded()
        self.enter(wt, run)
        wt.set_row(1, DONE)
        self.close_first(wt, run)
        self.assertEqual((p.state(run)["phase"], p.state(run)["checkout"]), ("done", self.text(wt.root)))
        before = p.state_path(run).read_bytes()
        lines, payload = self.enter(p, run)
        self.assert_marker(lines, payload, "done")
        self.assertEqual(p.state_path(run).read_bytes(), before)

    def test_checkout_of_a_project_in_a_subfolder_names_the_project_folder(self):
        p, repository = self.subfolder_project()
        p.two_session_plan()
        self.commit(repository)
        folder = self.tmp / "subfolder-wt"
        self.git(repository, "worktree", "add", "-q", "-b", "wt", str(folder))
        wt = self.view(p, folder / "app")
        run = self.start(p)
        self.close_first(wt, run)
        self.assertEqual(p.state(run)["checkout"], self.text(folder / "app"))
        self.assert_refused(p, run, folder / "app")
        self.assertEqual(self.enter(wt, run)[1]["session"], S2)

    def link_folder(self, link: Path, target: Path) -> None:
        """A symbolic link, or a junction on Windows. It goes before the temp folder does, so no cleanup walks through it."""
        if os.name == "nt":
            subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True)
            self.addCleanup(os.rmdir, link)
        else:
            link.symlink_to(target, target_is_directory=True)
            self.addCleanup(link.unlink)

    def test_checkout_with_a_linked_planwise_folder_holds_the_plan(self):
        shared, linked, bare = (self.tmp / name for name in ("shared", "linked", "bare"))
        for folder in (shared, linked, bare):
            folder.mkdir()
        (shared / "config.yaml").write_text("project: {}\n", encoding="utf-8")
        self.link_folder(linked / "planwise", shared)
        for label, project, planwise, holds in (
                ("the link lies in the project", linked, linked / "planwise", True),
                ("the planwise folder lies outside the project", bare, shared, False)):
            config = {"_project_root": project, "_planwise_root": planwise}
            for plan in (None, str(self.tmp / "far" / "Master-Plan.md")):
                with self.subTest(label=label, plan=plan):
                    self.assertIs(auto_run.holds_plan(config, {"plan": plan}, linked), holds)
                    self.assertIs(auto_run.holds_plan(config, {"plan": plan}, bare), False)
        # The two paths differ in spelling only, so the resolved ones give the place.
        own = self.tmp / "own"
        (own / "planwise").mkdir(parents=True)
        (own / "planwise" / "config.yaml").write_text("project: {}\n", encoding="utf-8")
        other = self.tmp / "other"
        self.link_folder(other, own)
        config = {"_project_root": own, "_planwise_root": other / "planwise"}
        self.assertIs(auto_run.holds_plan(config, {"plan": None}, own), True)

    def test_checkout_in_another_spelling_is_the_same_folder(self):
        p, wt, run = self.recorded()
        link = self.tmp / "link"
        self.link_folder(link, wt.root)
        spellings = [link.as_posix()]
        if os.name == "nt":
            real = self.text(wt.root)
            spellings += [real.swapcase(), real.replace("/", "\\")]
        for stored in spellings:
            with self.subTest(stored=stored):
                self.edit_state(p.state_path(run), checkout=stored)
                self.enter(wt, run)
                self.assertEqual(p.state(run)["checkout"], stored)
                self.assertEqual(p.auto("--enter", "--run", run)[0], 1)
        self.enter(self.view(p, link), run)

    def test_checkout_line_of_the_status(self):
        p, wt, run = self.entered()

        def shown() -> tuple[str, dict]:
            lines, payload = self.done_ok(p.auto("--status", "--run", run))
            place = next(index for index, line in enumerate(lines) if line.startswith("state file: "))
            self.assertEqual(lines[place + 1], f"Checkout: {payload['checkout']}")
            return payload["checkout"], payload["record"]

        path, record = shown()
        self.assertEqual(path, self.text(p.root))
        self.assertNotIn("checkout", record)
        self.enter(wt, run)
        path, record = shown()
        self.assertEqual((path, record["checkout"]), (self.text(wt.root), self.text(wt.root)))
        gone = self.text(wt.root)
        self.git(p.root, "worktree", "remove", "--force", str(wt.root))
        path, record = shown()
        self.assertEqual((path, record["checkout"]), (self.text(p.root), gone))
        self.assertEqual(self.done_ok(p.auto("--status"))[0], [f"{run}: phase run, plan {PLAN_ARG}"])

    def test_checkout_of_a_chain_created_in_a_worktree(self):
        p, wt = self.checkouts()
        state, path = self.chain(wt)
        self.assertEqual(state.pop("checkout"), self.text(wt.root), "--init records the worktree")
        # An older state file has no key. A call from the main checkout says nothing about its work.
        auto_run.record_checkout(self.config(p), state, path)
        self.assertNotIn("checkout", state)
        self.assertEqual(self.refusal(p, state, path).extra["checkout"], self.text(wt.root))
        for caller in (wt, p):
            auto_run.record_checkout(self.config(caller), state, path)
            self.assertEqual(state["checkout"], self.text(wt.root))
        auto_run.check_checkout(self.config(wt), state, path, repeat="chain.py --go")
        self.assertEqual(self.refusal(p, state, path).extra["checkout"], self.text(wt.root))

    def test_checkout_of_a_chain_with_no_plan_yet(self):
        p, wt = self.checkouts()
        state, path = self.chain(p)
        auto_run.check_checkout(self.config(p), state, path, repeat="chain.py --go")
        auto_run.record_checkout(self.config(wt), state, path)
        self.assertEqual(state["checkout"], self.text(wt.root))
        auto_run.check_checkout(self.config(wt), state, path, repeat="chain.py --go")
        self.assertEqual(self.refusal(p, state, path).extra["checkout"], self.text(wt.root))
        self.git(p.root, "worktree", "remove", "--force", str(wt.root))
        wt.root.mkdir()
        auto_run.check_checkout(self.config(p), state, path, repeat="chain.py --go")
        auto_run.record_checkout(self.config(p), state, path)
        self.assertNotIn("checkout", state)

    def test_checkout_that_holds_the_work_of_a_chain(self):
        p, wt = self.checkouts()
        state, path = self.chain(p)
        main, worktree = self.config(p), self.config(wt)

        def assert_work(folder: Path) -> None:
            before = copy.deepcopy(state)
            for config in (main, worktree):
                self.assertEqual(auto_run.work_checkout(config, state, path), self.text(folder))
            self.assertEqual(state, before)

        assert_work(p.root)
        auto_run.record_checkout(worktree, state, path)
        assert_work(wt.root)
        self.git(p.root, "worktree", "remove", "--force", str(wt.root))
        assert_work(p.root)

    def test_checkout_refusal_names_the_command_of_its_caller_only(self):
        p, wt, run = self.recorded()
        lines, payload = self.assert_refused(p, run, wt.root)
        where = self.text(wt.root)
        line = (f"work-in-other-checkout: the work of {run} lies in {where}. Repeat this command in that folder: "
                f"auto_run.py --enter --run {run}. A person who has merged its branch here can add --here to --resume.")
        self.assertEqual(lines, [line])
        self.assertEqual(payload, {"error": lines[0], "refusal": "work-in-other-checkout", "checkout": where,
                                   "run": run, "state": self.text(p.state_path(run))})
        state, path = self.chain(p)
        auto_run.record_checkout(self.config(wt), state, path)
        refusal = self.refusal(p, state, path, "chain.py --go")
        self.assertTrue(refusal.message.endswith(
            "Repeat this command in that folder: chain.py --go. "
            "A person who has merged its branch here can add --here to --resume."), refusal.message)
        self.assertNotIn("auto_run.py", refusal.message)
        self.assertNotIn("\n", refusal.message)
        self.assertEqual(set(refusal.extra), {"refusal", "checkout", "run", "state"})


class MessageTests(_CheckoutBase):
    """Every final message of a run names what waits for the user, before the `Land:` lines and the marker."""

    STOPS = ("stop", "enter", "admit", "boundary")
    ENDS = ("enter", "boundary")
    LANDED = "Land: a fixture land"
    # What a line of a message can start with when something waits for the user.
    WAITING = ("Parked gate", "Rejected gate", "Assumed", "Answer", "Ledger:", "Decision ledger")

    def ready(self, p: _Project, call: str) -> str:
        """A run in which `stop_at` can stop at `call`."""
        start = self.init_pantry if call == "enter" else self.start_pantry
        return start(p, "--max-items", "1")

    def stop_at(self, p: _Project, run: str, call: str) -> tuple[list[str], dict]:
        """Stop the run at one subcommand. For `enter` no attempt may be open, for the others one must be."""
        if call == "enter":
            self.plan_status(p, "AWAITING_USER_REVIEW")
        argv = {"stop": ("--stop", "--reason", "other"), "enter": ("--enter",), "admit": ("--admit", "--count", "2"),
                "boundary": ("--boundary", "--outcome", "COMPLETE", "--candidates-file", str(p.candidates("one")))}
        code, lines, payload = p.auto(*argv[call], "--run", run)
        self.assertEqual(code, 0 if call == "stop" else 1, payload)
        self.assertEqual((payload["phase"], p.state(run)["stop"]["subcommand"]), ("stopped", call))
        self.assert_marker(lines, payload, "stopped")
        return lines, payload

    def end_at(self, p: _Project, call: str, run: str | None = None) -> tuple[str, list[str], dict]:
        """Finish the plan and end the run at one subcommand: (run id, lines, payload)."""
        run = run or (self.start_pantry(p) if call == "boundary" else self.init_pantry(p))
        self.finish_session(p, P1)
        self.finish_session(p, P2)
        code, lines, payload = self.call(p, run, call)
        self.assertEqual((code, payload["phase"]), (0, "done"), payload)
        self.assert_marker(lines, payload, "done")
        return run, lines, payload

    def land(self, **keys):
        """Stand in for the land of a branch. `side_effect` replaces the result."""
        return mock.patch.object(auto_run, "land_outcome", **(keys or {
            "return_value": ("landed", "a fixture", [self.LANDED])}))

    def after(self, lines: list[str], start: str) -> list[str]:
        """The lines after the one line that begins with `start`."""
        places = [index for index, line in enumerate(lines) if line.startswith(start)]
        self.assertEqual(len(places), 1, (start, lines))
        return lines[places[0] + 1:]

    def waits(self, p: _Project) -> list[str]:
        """Record a gate and an assumed decision, and return the lines that a message prints for them."""
        self.assertEqual((self.park(p, P2), self.assume(p)), ("D1", "D2"))
        return ["Parked gate D1 (money): Buy the paid tier? | holds: PNT-S01-02-01, PNT-S01-02-END",
                "Assumed D2: (B) Change it | effect: the label changes", *self.ledger_tail(p)]

    def assert_values(self, p: _Project, payload: dict, items: dict | None = None) -> None:
        """The JSON line holds the records of `waits` as the ledger holds them."""
        self.assertEqual((payload["parked"], payload["assumed_decisions"]), tuple([row] for row in self.records(p)))
        self.assertEqual(payload["assumed_items"], items or {})
        self.assertNotIn("ledger_error", payload)

    def with_assumed_item(self, p: _Project) -> tuple[str, str]:
        """A run whose first --boundary filed item 003, answered its question and started a loop: (run, loop)."""
        p.write_config(LAND_KEY_ON + RECOMMEND + "  auto_run_questions: assume\n")
        run = self.start_pantry(p)
        p.file_item("003", P1, questions=("B. the change is smaller",))
        self.finish_session(p, P1)
        _lines, payload = self.closed(p, run, "COMPLETE", "--candidates-file", str(p.candidates("one")))
        self.assertEqual((payload["phase"], p.state(run)["items"]["003"]["assumed"]), ("backlog", ["Q1"]))
        return run, payload["loop_run"]

    def end_after_loop(self, p: _Project, run: str, loop_id: str) -> tuple[list[str], dict]:
        p.finish_loop(loop_id, {"003": "COMPLETE"})
        self.finish_session(p, P2)
        p.git_commit_all()
        with self.land():
            lines, payload = self.enter(p, run)
        self.assertEqual((payload["phase"], payload["stop"]), ("done", "plan-complete"))
        return lines, payload

    def test_message_of_each_stop_names_what_waits(self):
        for call in self.STOPS:
            with self.subTest(call=call):
                p = self.pantry(self.new_project())
                run = self.ready(p, call)
                expected = self.waits(p)
                lines, payload = self.stop_at(p, run, call)
                self.assertEqual(self.after(lines, "Resume: "), [*expected, lines[-1]])
                self.assert_values(p, payload)

    def test_message_of_a_finished_plan_names_what_waits_before_the_land(self):
        for call in self.ENDS:
            with self.subTest(call=call):
                p = self.pantry(self.new_project())
                p.write_config(LAND_KEY_ON + RECOMMEND)
                expected = self.waits(p)
                _run, lines, payload = self.end_at(p, call)
                rest = self.after(lines, "State file: ")
                self.assertEqual(rest[:len(expected)], expected)
                self.assertEqual([line.split(":")[0] for line in rest[len(expected):-1]],
                                 ["Land", "Land by hand once the cause is fixed"])
                self.assert_values(p, payload)

    def test_message_of_a_finished_run_names_what_waits_and_writes_nothing(self):
        p = self.pantry()
        expected = self.waits(p)
        run = self.end_at(p, "enter")[0]
        before = p.state_path(run).read_bytes()
        lines, payload = self.enter(p, run)
        self.assertEqual(lines[1:], [*expected, lines[-1]])
        self.assert_marker(lines, payload, "done")
        self.assert_values(p, payload)
        self.assertEqual(p.state_path(run).read_bytes(), before)

    def test_message_of_a_refused_init_names_what_waits(self):
        p = self.pantry()
        self.assertEqual([self.park(p, P1), self.park(p, P2), self.assume(p)], ["D1", "D2", "D3"])
        code, lines, payload = p.auto("--init", "--plan", PANTRY_ARG)
        self.assertEqual((code, payload["refusal"]), (1, "parked-gates"))
        self.assertEqual(lines[-1], payload["error"])
        self.assertTrue(payload["error"].startswith("parked-gates: NEXT_HELD: "), payload)
        self.assertEqual(len(payload["error"].splitlines()), 1)
        self.assertEqual(lines[-6:-1], [
            "Parked gate D1 (money): Buy the paid tier? | holds: PNT-S01-01-01, PNT-S01-01-02, PNT-S01-01-END",
            "Parked gate D2 (money): Buy the paid tier? | holds: PNT-S01-02-01, PNT-S01-02-END",
            "Assumed D3: (B) Change it | effect: the label changes", *self.ledger_tail(p)])
        records = self.records(p)
        self.assertEqual((payload["parked"], payload["assumed_decisions"], payload["assumed_items"]),
                         (records[:2], records[2:], {}))

    def test_message_with_nothing_waiting_adds_no_line(self):
        def assert_nothing(lines: list[str], payload: dict) -> None:
            self.assertFalse([line for line in lines if line.startswith(self.WAITING)], lines)
            self.assertEqual((payload["parked"], payload["assumed_decisions"], payload["assumed_items"]), ([], [], {}))
            self.assertNotIn("ledger_error", payload)

        for call in self.STOPS:
            with self.subTest(stop=call):
                p = self.pantry(self.new_project())
                lines, payload = self.stop_at(p, self.ready(p, call), call)
                assert_nothing(lines, payload)
                self.assertEqual(self.after(lines, "Resume: "), [lines[-1]])
        for call in self.ENDS:
            with self.subTest(end=call):
                p = self.pantry(self.new_project())
                run, lines, payload = self.end_at(p, call)
                assert_nothing(lines, payload)
                self.assertTrue(self.after(lines, "State file: ")[0].startswith("Land: "), lines)
                lines, payload = self.enter(p, run)
                assert_nothing(lines, payload)
                self.assertEqual(len(lines), 2)
        with self.subTest(item="without the key"):
            p = self.pantry(self.new_project())
            run = self.start_pantry(p)
            p.file_item("003", P1)
            self.finish_session(p, P1)
            self.closed(p, run, "COMPLETE", "--candidates-file", str(p.candidates("one")))
            self.assertNotIn("assumed", p.state(run)["items"]["003"])
            assert_nothing(*self.stop_at(p, run, "stop"))
        self.assertFalse(self.ledger(p).parent.exists())

    def test_message_names_each_answer_until_it_is_applied(self):
        p = self.pantry()
        run = self.start_pantry(p)
        self.assertEqual([self.park(p, P2), self.park(p, P2), self.assume(p)], ["D1", "D2", "D3"])
        self.answer(p, "D1", text="Buy it.\nFor one month.\n")
        self.answer(p, "D2", "--reject", text="Never.\n")
        self.answer(p, "D3", "--letter", "A", text="Keep the label.\n")
        rejected = ["Rejected gate D2 (money): Buy the paid tier? | the plan needs a change", *self.ledger_tail(p)]
        lines, payload = self.stop_at(p, run, "stop")
        self.assertEqual(self.after(lines, "Resume: ")[:-1], [
            *rejected, "Answer not applied: D1 (answered): Buy it.", "Answer not applied: D2 (rejected): Never.",
            "Answer not applied: D3 (overturned, choice A): Keep the label."])
        self.assertEqual([row["id"] for row in payload["parked"]], ["D2"])
        for record_id in ("D1", "D2", "D3"):
            self.apply(p, record_id)
        self.enter(p, run)
        lines, payload = self.stop_at(p, run, "stop")
        self.assertEqual(self.after(lines, "Resume: ")[:-1], rejected)
        self.assertEqual([row["id"] for row in payload["parked"]], ["D2"])

    def test_message_of_a_gate_from_before_the_plan_names_its_blocks(self):
        p = self.p
        p.write_config(LAND_KEY_OFF + RECOMMEND)
        blocks = ["plan", "PNT-S01-02-01"]
        self.assertEqual([self.park(p, block) for block in blocks], ["D1", "D2"])
        self.pantry(p)
        code, lines, payload = p.auto("--init", "--plan", PANTRY_ARG)
        self.assertEqual((code, payload["refusal"]), (1, "parked-gates"))
        self.assertEqual([line for line in lines if line.startswith("Parked gate")],
                         [f"Parked gate D{number} (money): Buy the paid tier? | holds: {block}"
                          for number, block in enumerate(blocks, start=1)])
        self.assertFalse(any("holds: nothing" in line for line in lines), lines)
        self.assertEqual([row["blocks"] for row in payload["parked"]], [["plan"], ["PNT-S01-02-01"]])

    def test_message_of_a_stop_stands_with_an_unreadable_ledger(self):
        for call in ("stop", "admit"):
            with self.subTest(call=call):
                p = self.pantry(self.new_project())
                run = self.ready(p, call)
                self.break_ledger(p)
                lines, payload = self.stop_at(p, run, call)
                line = payload["ledger_error"]
                self.assertEqual(self.after(lines, "Resume: "), [line, lines[-1]])
                self.assertTrue(line.startswith(
                    f"Decision ledger not read: {self.ledger(p).resolve().as_posix()}: "), line)
                self.assertEqual((payload["parked"], payload["assumed_decisions"]), ([], []))

    def test_message_of_a_finished_plan_with_a_waiting_gate_ends_with_open_items(self):
        for call in self.ENDS:
            for gates in (["open"], ["rejected"], ["rejected", "open"]):
                with self.subTest(call=call, gates=gates), self.land(side_effect=AssertionError("a land ran")):
                    p = self.pantry(self.new_project())
                    p.write_config(LAND_KEY_ON + RECOMMEND)
                    ids = []
                    for state in gates:
                        ids.append(self.park(p, P2))
                        if state == "rejected":
                            self.answer(p, ids[-1], "--reject")
                            self.apply(p, ids[-1])
                    run, _lines, payload = self.end_at(p, call)
                    self.assertEqual((payload["stop"] if call == "enter" else p.state(run)["stop"]["reason"],
                                      payload["land"]), ("plan-complete-open-items", "skipped"))
                    self.assertEqual(p.state(run)["stop"]["open_gates"], ids)

    def test_message_of_a_finished_plan_with_other_records_reaches_the_land(self):
        for call in self.ENDS:
            for kind in ("assumed decision", "answer that is not applied"):
                with self.subTest(call=call, kind=kind), self.land() as land:
                    p = self.pantry(self.new_project())
                    p.write_config(LAND_KEY_ON + RECOMMEND)
                    if kind == "assumed decision":
                        self.assume(p)
                    else:
                        self.answer(p, self.park(p, P2))
                    run, lines, payload = self.end_at(p, call)
                    self.assertEqual((p.state(run)["stop"]["reason"], payload["land"]), ("plan-complete", "landed"))
                    self.assertNotIn("open_gates", p.state(run)["stop"])
                    self.assertEqual((land.call_count, lines[-2]), (1, self.LANDED))

    def test_message_report_of_a_plan_needs_no_run(self):
        p = self.pantry()
        expected = self.waits(p)
        config = self.config(p)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            by_name = auto_run.ledger_report(config, "Pantry")
            by_path = auto_run.ledger_report(config, self.pantry_file(p, "PNT-Master-Plan.md"))
            self.assertEqual(by_name, by_path)
            self.assertEqual(by_name._fields, ("lines", "values"))
            self.assertEqual(by_name.lines, expected)
            gate, decision = self.records(p)
            self.assertEqual(by_name.values, {"parked": [gate], "assumed_decisions": [decision]})
            self.break_ledger(p)
            broken = auto_run.ledger_report(config, "Pantry")
            self.assertEqual(broken, auto_run.ledger_report(config, self.pantry_file(p, "PNT-Master-Plan.md")))
        self.assertEqual(len(broken.lines), 1)
        self.assertEqual(broken.values, {"parked": [], "assumed_decisions": [], "ledger_error": broken.lines[0]})
        self.assertEqual(out.getvalue(), "")
        self.assertFalse(p.runs_dir.exists())

    def test_message_names_the_assumed_answer_of_a_filed_item(self):
        line = "Assumed answers of item 003: Q1"
        p = self.pantry()
        run, _loop_id = self.with_assumed_item(p)
        expected = self.waits(p)
        lines, payload = self.stop_at(p, run, "stop")
        self.assertEqual(self.after(lines, "Resume: "), [*expected, line, lines[-1]])
        self.assert_values(p, payload, {"003": ["Q1"]})
        p = self.pantry(self.new_project())
        run, loop_id = self.with_assumed_item(p)
        self.assume(p)
        lines, payload = self.end_after_loop(p, run, loop_id)
        self.assertEqual(self.after(lines, "State file: "), [
            "Assumed D1: (B) Change it | effect: the label changes", *self.ledger_tail(p), line, self.LANDED, lines[-1]])
        self.assertEqual(payload["assumed_items"], {"003": ["Q1"]})
        self.assertTrue(p.state(run)["items"]["003"]["closed"])

    def test_message_names_the_assumed_answer_with_an_unreadable_ledger(self):
        def assert_named(lines: list[str], payload: dict) -> None:
            self.assertEqual(lines[-3:-1], [payload["ledger_error"], "Assumed answers of item 003: Q1"])
            self.assertEqual(payload["assumed_items"], {"003": ["Q1"]})

        p = self.pantry()
        run, _loop_id = self.with_assumed_item(p)
        self.break_ledger(p)
        assert_named(*self.stop_at(p, run, "stop"))
        p = self.pantry(self.new_project())
        run, loop_id = self.with_assumed_item(p)
        self.end_after_loop(p, run, loop_id)
        self.break_ledger(p)
        lines, payload = self.enter(p, run)
        self.assertEqual(payload["phase"], "done")
        assert_named(lines, payload)

    def closed_in_worktree(self) -> tuple[_Project, _Project, str]:
        """The worktree of a run closed its first session: (main checkout, worktree, run id)."""
        p = self.pantry(self.new_project())
        p.git_commit_all()
        wt = self.worktree(p)
        run = self.start_pantry(p, "--max-items", "1")
        self.finish_session(wt, P1)
        self.closed(wt, run, "COMPLETE")
        self.assertEqual(p.state(run)["checkout"], self.text(wt.root))
        return p, wt, run

    def test_message_names_the_worktree_that_holds_the_work(self):
        for call in self.STOPS:
            with self.subTest(stop=call):
                p, wt, run = self.closed_in_worktree()
                if call != "enter":
                    self.assertEqual(self.enter(wt, run)[1]["session"], P2)
                # `wt` holds the plan rows, and `p` holds the state file.
                with mock.patch.object(wt, "state", p.state, create=True):
                    lines, _payload = self.stop_at(wt, run, call)
                self.assertEqual(self.after(lines, "Resume: ")[0], f"Checkout: {self.text(wt.root)}")
        for call in self.ENDS:
            with self.subTest(end=call):
                p, wt, run = self.closed_in_worktree()
                if call == "boundary":
                    self.enter(wt, run)
                self.finish_session(wt, P2)
                lines, payload = self.done_ok(self.call(wt, run, call))
                self.assertEqual(payload["phase"], "done")
                self.assertEqual(self.after(lines, "State file: ")[0], f"Checkout: {self.text(wt.root)}")
                for place in (p, wt):
                    lines, _payload = self.enter(place, run)
                    self.assertTrue(lines[0].startswith(f"Run {run} has ended: "), lines)
                    self.assertEqual(lines[1:], [f"Checkout: {self.text(wt.root)}", lines[-1]])

    def test_message_of_a_normal_run_names_no_checkout(self):
        def assert_none(lines: list[str]) -> None:
            self.assertFalse([line for line in lines if line.startswith("Checkout:")], lines)

        for call in self.STOPS:
            with self.subTest(stop=call):
                p = self.pantry(self.new_project())
                p.git_commit_all()
                assert_none(self.stop_at(p, self.ready(p, call), call)[0])
        for call in self.ENDS:
            with self.subTest(end=call):
                p = self.pantry(self.new_project())
                p.git_commit_all()
                run, lines, _payload = self.end_at(p, call)
                assert_none(lines)
                assert_none(self.enter(p, run)[0])
        with self.subTest(worktree="removed"):
            p, wt, run = self.closed_in_worktree()
            self.finish_session(wt, P2)
            self.assertEqual(self.enter(wt, run)[1]["phase"], "done")
            self.git(p.root, "worktree", "remove", "--force", str(wt.root))
            self.assertIn("checkout", p.state(run))
            assert_none(self.enter(p, run)[0])


class AnswerTests(_PantryBase):
    """`--enter` prints each answer of the user until `apply` marks its record."""

    ANSWER = "Buy it.\n\n  - for one month\nThen ask again."

    def blocks(self, lines: list[str]) -> list[str]:
        """The heads of the answer blocks."""
        return [line for line in lines if line.startswith("New answer: ")]

    def test_answers_are_printed_as_typed(self):
        p = self.pantry()
        run = self.init_pantry(p)
        gate = self.add_record(p, "park", question="Buy the paid tier?", gate_class="money", blocks=[P2],
                               choices=CHOICES)
        decision = self.assume(p, used_by=["PNT-S01-01-02", "PNT-S01-02-01"])
        plain = self.park(p, P2)
        self.answer(p, gate, "--letter", "A", text=self.ANSWER)
        self.answer(p, decision, text="Neither.")
        self.answer(p, plain, text="Yes.")
        lines, payload = self.enter(p, run)
        end = next(index for index, line in enumerate(lines) if line.startswith("Orchestration: "))
        expected = ["New answer: D1 (gate, answered, choice A)", "  | Buy it.", "  | ", "  |   - for one month",
                    "  | Then ask again.", "  effect: none", "  used by: none",
                    "New answer: D2 (assumed, overturned)", "  | Neither.", "  effect: the label changes",
                    "  used by: PNT-S01-01-02, PNT-S01-02-01",
                    "New answer: D3 (gate, answered)", "  | Yes.", "  effect: none", "  used by: none"]
        self.assertEqual(lines[end - len(expected):end], expected)
        self.assertEqual(len(self.blocks(lines)), 3)
        keys = ("id", "kind", "status", "answer", "effect", "used_by")
        self.assertEqual(payload["answers"], [{key: row[key] for key in keys} for row in self.records(p)])
        self.assertEqual((payload["answers"][0]["answer"]["text"], payload["answers"][0]["answer"]["letter"]),
                         (self.ANSWER, "A"))

    def test_answers_with_the_text_of_a_marker_give_no_marker_line(self):
        p = self.pantry()
        run = self.init_pantry(p)
        fake = auto_run.MARKER_FORMAT.format(run=run, seq=99, phase="done", state="x.json")
        for line_break in ("\n", "\r", "\v", "\f", "\x1c", "\x85", "\u2028", "\u2029"):
            self.answer(p, self.park(p, P2), text=f"{fake}{line_break}{fake}")

        def markers(lines: list[str]) -> list[str]:
            return [line for line in lines if line.startswith(auto_run.MARKER_PREFIX)]

        lines, _payload = self.enter(p, run)
        self.assertEqual(markers(lines), [])
        self.assertEqual(lines.count(f"  | {fake}"), 16)
        code, lines, payload = p.auto("--stop", "--run", run, "--reason", "other")
        self.assertEqual(code, 0, payload)
        self.assertEqual(markers(lines), [lines[-1]])
        self.assert_marker(lines, payload, "stopped")

    def test_answers_with_a_unicode_line_break_keep_the_json_line_whole(self):
        # A caller splits the output with `splitlines()`, which also splits at these three characters.
        p = self.pantry()
        run = self.init_pantry(p)
        typed = "one\x85two\u2028three\u2029four"
        gate = self.park(p, P2)
        self.answer(p, gate, text=typed)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = auto_run.main(["--config", str(p.config_path), "--enter", "--run", run])
        self.assertEqual(code, 0, out.getvalue())
        payload = json.loads(out.getvalue().splitlines()[-1])
        self.assertEqual([row["answer"]["text"] for row in payload["answers"]], [typed])

    def test_answers_come_back_until_they_are_applied(self):
        p = self.pantry()
        run = self.init_pantry(p)
        gate = self.park(p, P2)
        self.answer(p, gate)
        for attempt in ("new", "resumed"):
            with self.subTest(attempt=attempt):
                lines, payload = self.enter(p, run)
                self.assertEqual(self.blocks(lines), ["New answer: D1 (gate, answered)"])
                self.assertEqual([row["id"] for row in payload["answers"]], [gate])
        self.apply(p, gate)
        lines, payload = self.enter(p, run)
        self.assertEqual((self.blocks(lines), payload["answers"]), ([], []))

    def test_answers_that_reject_a_gate_are_printed_and_the_gate_still_holds(self):
        p = self.pantry()
        run = self.init_pantry(p)
        gate = self.park(p, P2)
        self.answer(p, gate, "--reject", text="Too expensive.")
        lines, payload = self.enter(p, run)
        self.assertEqual(payload["session"], P1)
        place = lines.index("New answer: D1 (gate, rejected)")
        self.assertEqual(lines[place + 1], "  | Too expensive.")
        self.assertEqual([(row["id"], row["status"]) for row in payload["answers"]], [(gate, "rejected")])
        self.apply(p, gate)
        lines, payload = self.enter(p, run)
        self.assertEqual((self.blocks(lines), payload["answers"]), ([], []))
        self.finish_session(p, P1)
        result = self.close(p, run, "COMPLETE")
        self.assert_stopped(p, run, result, "parked-gates", "boundary")
        self.assertEqual(result[2]["gates"], [gate])

    def test_answers_that_cannot_be_read_stop_the_resume_of_an_attempt(self):
        p = self.pantry()
        run = self.start_pantry(p)
        self.break_ledger(p)
        before = p.state_path(run).read_bytes()
        code, _lines, payload = p.auto("--enter", "--run", run)
        self.assertEqual(code, 2, payload)
        self.assertIn("Pantry.json", payload["error"])
        self.assertEqual(p.state_path(run).read_bytes(), before)

    def test_answers_of_a_plan_need_no_run(self):
        p = self.pantry()
        self.answer(p, self.park(p, P2))
        config = self.config(p)
        plans = ("Pantry", self.pantry_file(p, "PNT-Master-Plan.md"))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            by_name, by_path = (auto_run.answer_blocks(config, plan) for plan in plans)
            self.assertEqual(by_name, by_path)
            lines, records = by_name
            self.assertEqual(lines, ["New answer: D1 (gate, answered)", "  | Settled by the user.", "  effect: none",
                                     "  used by: none"])
            self.assertEqual([row["id"] for row in records], ["D1"])
            self.break_ledger(p)
            for plan in plans:
                with self.assertRaises(auto_run.LoopExit) as caught:
                    auto_run.answer_blocks(config, plan)
                self.assertEqual(caught.exception.code, 2)
        self.assertEqual(out.getvalue(), "")
        self.assertFalse(p.runs_dir.exists())


class ResumeRunTests(_CheckoutBase):
    """`--resume` puts a stopped run back into a live phase, and `--here` moves the run to this checkout."""

    LOOP_FILES = "planwise/Backlog/Backlog-Runs"
    RUN_FILES = "planwise/Plans/Plan-Runs"

    def stop(self, p: _Project, run: str, reason: str = "other") -> None:
        self.done_ok(p.auto("--stop", "--run", run, "--reason", reason))

    def resumed(self, p: _Project, run: str, phase: str, *extra: str) -> tuple[list[str], dict]:
        """`--resume` succeeds and ends on the live marker of `phase`."""
        lines, payload = self.done_ok(p.auto("--resume", "--run", run, *extra))
        self.assert_marker(lines, payload, phase)
        self.assertEqual(payload["phase"], phase)
        return lines, payload

    def refused(self, p: _Project, run: str, *extra: str, state_path: Path | None = None) -> tuple[list[str], dict]:
        """`--resume` is refused with exit 1, no marker and an unchanged state file."""
        path = state_path or p.state_path(run)
        before = path.read_bytes()
        code, lines, payload = p.auto("--resume", "--run", run, *extra)
        self.assertEqual(code, 1, (lines, payload))
        self.assertFalse([line for line in lines if line.startswith(auto_run.MARKER_PREFIX)], lines)
        self.assertNotIn("\n", payload["error"])
        self.assertIn(payload["error"], lines)
        self.assertEqual(path.read_bytes(), before)
        return lines, payload

    def merge(self, p: _Project, wt: _Project) -> None:
        """Commit the work of the worktree and merge its branch, as a person does. No run file is committed."""
        wt.git_commit_all(self.LOOP_FILES, self.RUN_FILES)
        self.git(p.root, "merge", "-q", "--ff-only", "wt")
        p.rows, p.hub_rows = [list(row) for row in wt.rows], list(wt.hub_rows)

    def loop_in_worktree(self) -> tuple[_Project, _Project, str, str]:
        """A run stopped in its backlog phase, whose loop started in the worktree and closed item 003 there."""
        p, wt, run = self.entered()
        wt.file_item("003", S1)
        wt.file_item("004", S1)
        wt.set_row(0, DONE)
        _lines, payload = self.done_ok(wt.auto("--boundary", "--run", run, "--outcome", "COMPLETE",
                                               "--candidates-file", str(wt.candidates("one", "two"))))
        loop_id = payload["loop_run"]
        self.stop(wt, run)
        self.merge(p, wt)
        self.assertFalse(p.loop_runs_dir.exists())
        return p, wt, run, loop_id

    def test_resume_run_ends_on_a_live_marker(self):
        self.p.two_session_plan()
        run = self.start(self.p)
        self.stop(self.p, run, "critical-question")
        before = self.p.state(run)
        lines, payload = self.resumed(self.p, run, "run")
        self.assertEqual(lines[:-1], [f"Run {run} resumes in phase run after stop critical-question"])
        self.assertEqual(payload["resumed_from"], "critical-question")
        after = self.p.state(run)
        self.assertEqual((after["phase"], after["stop"], after["ended"]), ("run", None, None))
        self.assertEqual(after["history"][:-1], before["history"])
        row = after["history"][-1]
        self.assertEqual((row["event"], row["detail"]), ("resume", "after stop critical-question"))
        changed = {key for key in after if after[key] != before.get(key)}
        self.assertEqual((changed, set(after)), ({"phase", "stop", "ended", "history", "seq"}, set(before)))

    def test_resume_run_takes_its_phase_from_the_loop(self):
        p = self.p
        p.two_session_plan()
        run = self.start(p)
        p.file_item("003", S1)
        p.set_row(0, DONE)
        _lines, payload = self.done_ok(p.auto("--boundary", "--run", run, "--outcome", "COMPLETE",
                                              "--candidates-file", str(p.candidates("one"))))
        self.stop(p, run)
        self.resumed(p, run, "backlog")
        self.assertEqual(p.state(run)["current"]["loop_run"], payload["loop_run"])
        p.finish_loop(payload["loop_run"], {"003": "COMPLETE"})
        self.stop(p, run)
        self.resumed(p, run, "run")
        p.git_commit_all()
        lines, payload = self.enter(p, run)
        self.assertIn("item 003: loop outcome COMPLETE", lines)
        self.assertEqual(payload["session"], S2)

    def test_resume_run_without_its_loop_file_is_an_error(self):
        p, wt, run, loop_id = self.loop_in_worktree()
        (wt.loop_runs_dir / f"{loop_id}.json").unlink()
        before = p.state_path(run).read_bytes()
        by_enter, by_resume = (wt.auto(call, "--run", run) for call in ("--enter", "--resume"))
        self.assertEqual(by_resume, by_enter)
        self.assertNotEqual(by_resume[0], 0)
        self.assertEqual(p.state_path(run).read_bytes(), before)

    def test_resume_run_that_is_not_stopped_is_refused(self):
        p = self.p
        p.two_session_plan()
        run = self.start(p)
        self.assertIn("is in phase run, not stopped", self.refused(p, run)[1]["error"])
        p.file_item("003", S1)
        p.set_row(0, DONE)
        _lines, payload = self.done_ok(p.auto("--boundary", "--run", run, "--outcome", "COMPLETE",
                                              "--candidates-file", str(p.candidates("one"))))
        self.assertIn("is in phase backlog, not stopped", self.refused(p, run)[1]["error"])
        p.finish_loop(payload["loop_run"], {"003": "COMPLETE"})
        p.set_row(1, DONE)
        p.git_commit_all()
        self.assertEqual(self.enter(p, run)[1]["phase"], "done")
        self.assertIn("is in phase done, not stopped", self.refused(p, run)[1]["error"])

    def test_resume_run_on_parked_gates_waits_for_the_answer(self):
        p, run, gate = self.all_held("enter")
        self.assert_stopped(p, run, p.auto("--enter", "--run", run), "parked-gates", "enter")
        lines, payload = self.refused(p, run)
        self.assertEqual((payload["refusal"], payload["gates"], payload["run"]), ("parked-gates", [gate], run))
        self.assertEqual((payload["parked"], payload["assumed_decisions"], payload["assumed_items"]),
                         (self.records(p), [], {}))
        self.assertEqual(lines[lines.index(payload["error"]) + 1:],
                         ["Parked gate D1 (money): Buy the paid tier? | holds: PNT-S01-02-01, PNT-S01-02-END",
                          *self.ledger_tail(p)])
        self.answer(p, gate)
        self.resumed(p, run, "run")
        self.assertEqual(self.enter(p, run)[1]["session"], P2)

    def test_resume_run_on_a_rejected_gate_stays_refused(self):
        p, run, gate = self.all_held("enter")
        self.assert_stopped(p, run, p.auto("--enter", "--run", run), "parked-gates", "enter")
        self.answer(p, gate, "--reject")
        self.assertEqual(self.refused(p, run)[1]["refusal"], "parked-gates")

    def test_resume_run_on_parked_gates_needs_a_readable_ledger(self):
        p, run, _gate = self.all_held("enter")
        self.assert_stopped(p, run, p.auto("--enter", "--run", run), "parked-gates", "enter")
        self.break_ledger(p)
        before = p.state_path(run).read_bytes()
        code, _lines, payload = p.auto("--resume", "--run", run)
        self.assertEqual(code, 2, payload)
        self.assertEqual(p.state_path(run).read_bytes(), before)

    def test_resume_run_on_parked_gates_leaves_a_missing_plan_to_enter(self):
        p, run, _gate = self.all_held("enter")
        self.assert_stopped(p, run, p.auto("--enter", "--run", run), "parked-gates", "enter")
        self.pantry_file(p, "PNT-Master-Plan.md").unlink()
        self.resumed(p, run, "run")
        self.assert_stopped(p, run, p.auto("--enter", "--run", run), "master-plan-missing", "enter")

    def test_resume_run_of_another_stop_goes_on_while_all_is_held(self):
        p, run, _gate = self.all_held("enter")
        self.stop(p, run)
        self.resumed(p, run, "run")
        self.assert_stopped(p, run, p.auto("--enter", "--run", run), "parked-gates", "enter")

    # A ledger that is lost -----------------------------------------------

    def noted(self, p: _Project, run: str) -> list[str]:
        """The ids of the gates that the state file records."""
        return [gate["id"] for gate in p.state(run)["gates"]]

    def assert_lost(self, p: _Project, run: str, gates: list[str], *calls: tuple[str, ...]) -> None:
        """Each call is a refusal with no marker line that writes nothing and names the way out."""
        for call in calls or (("--enter",), ("--resume",)):
            with self.subTest(call=call):
                before = p.state_path(run).read_bytes()
                code, lines, payload = p.auto(*call, "--run", run)
                self.assertEqual((code, payload.get("refusal"), payload.get("gates")), (1, "gate-not-in-ledger", gates),
                                 (lines, payload))
                self.assertEqual((payload["run"], lines), (run, [payload["error"]]))
                for named in (*gates, "Put the ledger file back", "plan_decisions.py park"):
                    self.assertIn(named, payload["error"])
                self.assertEqual(p.state_path(run).read_bytes(), before)

    def test_lost_ledger_refuses_a_stopped_run_until_the_file_is_back(self):
        for call in ("enter", "boundary"):
            with self.subTest(stopped_by=call):
                p, run, gate = self.all_held(call)
                self.assert_stopped(p, run, self.call(p, run, call), "parked-gates", call)
                self.assertEqual(self.noted(p, run), [gate])
                away = p.inputs / "away.json"
                self.ledger(p).rename(away)
                self.assert_lost(p, run, [gate])
                away.rename(self.ledger(p))
                self.answer(p, gate)
                self.assertEqual(self.enter(p, run)[1]["session"], P2)

    def test_lost_ledger_after_a_parked_close_refuses_the_live_run(self):
        p = self.pantry()
        run = self.start_pantry(p)
        gate = self.park(p, P1)
        self.closed(p, run, "PARKED")
        self.assertEqual((p.state(run)["phase"], p.state(run)["gates"]),
                         ("run", [{"id": gate, "question": "Buy the paid tier?", "blocks": [P1], "where": None,
                                   "at": self.records(p)[0]["at"]}]))
        self.ledger(p).unlink()
        self.assert_lost(p, run, [gate], ("--enter",))
        self.assertEqual(self.park(p, P1), gate)
        self.assertEqual(self.enter(p, run)[1]["session"], P2)

    def test_lost_ledger_refuses_a_boundary_that_could_end_the_plan(self):
        p = self.pantry()
        run = self.start_pantry(p)
        gate = self.park(p, "session end", where=P1)
        self.closed(p, run, "CHECKPOINT")
        self.enter(p, run)
        self.finish_session(p, P1)
        self.finish_session(p, P2)
        self.ledger(p).unlink()
        self.assert_lost(p, run, [gate], *(("--boundary", "--outcome", name) for name in ("COMPLETE", "INCOMPLETE", "PARKED")))
        self.closed(p, run, "CHECKPOINT")
        self.assertEqual(self.noted(p, run), [gate], "a checkpoint forgets no gate")
        self.assertEqual(p.state(run)["gates"][0]["where"], P1)

    def test_lost_ledger_after_any_stop_is_refused_and_a_stop_forgets_no_gate(self):
        p = self.pantry()
        run = self.start_pantry(p)
        gate = self.park(p, P2)
        self.stop(p, run)
        self.assertEqual(self.noted(p, run), [gate])
        self.resumed(p, run, "run")
        self.break_ledger(p)
        self.stop(p, run)
        for call in ("--enter", "--resume"):
            self.assertEqual(p.auto(call, "--run", run)[0], 2)
        self.ledger(p).unlink()
        self.assertEqual(self.noted(p, run), [gate])
        self.assert_lost(p, run, [gate])

    def test_lost_ledger_is_known_by_the_question_and_not_by_the_id(self):
        other = {"question": "Buy the paid\n  tier?", "gate_class": "money"}
        for label, command, keys in (("decision", "assume", {}),
                                     ("other question", "park", {**other, "question": "Delete the data?", "blocks": [P2]}),
                                     ("other work", "park", {**other, "blocks": [P1]})):
            with self.subTest(taken_by=label):
                p = self.pantry(self.new_project())
                run = self.start_pantry(p)
                gate = self.park(p, P2)
                self.stop(p, run)
                self.resumed(p, run, "run")
                (lost,) = p.state(run)["gates"]
                self.ledger(p).unlink()
                taken = self.assume(p) if command == "assume" else self.add_record(p, command, **keys)
                self.assertEqual(taken, gate, "a new ledger counts from D1 again")
                self.assert_lost(p, run, [gate], ("--enter",), ("--boundary", "--outcome", "COMPLETE"))
                self.stop(p, run)
                self.assertIn(lost, p.state(run)["gates"], "a stop forgets no lost gate")
                again = self.add_record(p, "park", **other, blocks=lost["blocks"])
                self.assertNotEqual(again, gate)
                self.assertNotEqual(p.auto("--enter", "--run", run)[2].get("refusal"), "gate-not-in-ledger")
                self.assertIn({**lost, "id": again, "at": self.records(p)[-1]["at"]}, p.state(run)["gates"])
                self.assertNotIn(lost, p.state(run)["gates"])

    def test_lost_ledger_tells_two_session_ends_apart(self):
        p = self.pantry()
        run = self.start_pantry(p)
        gates = [self.park(p, "session end", where=session) for session in (P1, P2)]
        self.stop(p, run)
        self.assertEqual(self.noted(p, run), gates)
        self.ledger(p).unlink()
        self.park(p, "session end", where=P2)
        self.assert_lost(p, run, gates[:1])

    def test_lost_ledger_counts_a_gate_until_its_answer_is_applied(self):
        p = self.pantry()
        run = self.start_pantry(p)
        gates = [self.park(p, P2) for _ in range(3)]
        self.stop(p, run)
        self.answer(p, gates[0])
        self.answer(p, gates[1], "--reject")
        self.decide(p, "withdraw", "--plan", "Pantry", "--id", gates[2], "--reason", "no need")
        self.enter(p, run)
        self.assertEqual(self.noted(p, run), gates[:2])
        self.apply(p, gates[0])
        self.apply(p, gates[1])
        self.enter(p, run)
        self.assertEqual(self.noted(p, run), gates[1:2], "a rejected gate still holds")
        self.decide(p, "withdraw", "--plan", "Pantry", "--id", gates[1], "--reason", "the plan changed")
        self.enter(p, run)
        self.assertNotIn("gates", p.state(run))
        self.ledger(p).unlink()
        self.enter(p, run)

    def close_gate(self, p: _Project, gate: str, close: str) -> None:
        """Bring an open gate into one of the states `withdrawn`, `applied`, `answered` and `rejected`."""
        if close == "withdrawn":
            self.decide(p, "withdraw", "--plan", "Pantry", "--id", gate, "--reason", "asked again")
        elif close != "open":
            self.answer(p, gate, *(["--reject"] if close == "rejected" else []))
            if close == "applied":
                self.apply(p, gate)

    def test_lost_ledger_behind_an_older_copy_with_a_closed_gate_is_refused(self):
        for close in ("withdrawn", "applied"):
            with self.subTest(older_gate=close):
                p = self.pantry(self.new_project())
                run = self.start_pantry(p)
                first = self.park_at(p, -10, P2)
                self.close_gate(p, first, close)
                older = self.ledger(p).read_bytes()
                gate = self.park(p, P2)
                newest = self.ledger(p).read_bytes()
                self.stop(p, run)
                self.assertEqual(self.noted(p, run), [gate])
                self.ledger(p).write_bytes(older)
                self.assert_lost(p, run, [gate])
                self.ledger(p).write_bytes(newest)
                self.resumed(p, run, "run")
                self.ledger(p).write_bytes(older)
                self.assert_lost(p, run, [gate], ("--enter",), ("--boundary", "--outcome", "COMPLETE"))
                self.stop(p, run)
                self.assertEqual(self.noted(p, run), [gate], "a stop forgets no lost gate")
                self.park(p, P2)
                self.resumed(p, run, "run")

    def test_lost_ledger_counts_a_gate_under_another_id_while_it_waits_or_when_it_is_later(self):
        closed = ("applied", "withdrawn")
        # The recorded gate was parked at 10:00. `timed` is False for a state entry of an older version.
        for hour, timed in (("11", True), ("10", True), ("09", True), ("11", False)):
            for status in ("open", "rejected", "answered", *closed):
                with self.subTest(parked_again_at=hour, timed=timed, status=status):
                    p = self.pantry(self.new_project())
                    run = self.start_pantry(p)
                    with mock.patch.object(plan_decisions, "now_iso", return_value="2030-01-15T10:00:00+00:00"):
                        gate = self.park(p, P2)
                    self.stop(p, run)
                    if not timed:
                        self.edit_state(p.state_path(run), gates=[{key: value for key, value in entry.items() if key != "at"}
                                                                  for entry in p.state(run)["gates"]])
                    self.ledger(p).unlink()
                    self.assume(p)
                    with mock.patch.object(plan_decisions, "now_iso", return_value=f"2030-01-15T{hour}:00:00+00:00"):
                        again = self.park(p, P2)
                    self.assertNotEqual(again, gate)
                    self.close_gate(p, again, status)
                    if status in closed and not (timed and hour == "11"):
                        self.assert_lost(p, run, [gate])
                        advice = "counts only when it was parked after the time" if timed else "does not count"
                        self.assertIn(f"whose answer was applied {advice}", p.auto("--enter", "--run", run)[2]["error"])
                        continue
                    self.resumed(p, run, "run")
                    self.stop(p, run)
                    self.assertEqual([entry["id"] for entry in p.state(run).get("gates", [])],
                                     [] if status in closed else [again])

    def test_lost_ledger_compares_the_times_and_not_their_texts(self):
        summer, winter = "2030-10-27T02:50:00+02:00", "2030-10-27T02:10:00+01:00"  # the clock went back between the two
        for first, second, later in ((summer, winter, True), (winter, summer, False), (summer, summer, False),
                                     (summer, "no time", False), ("no time", winter, False)):
            with self.subTest(first=first, second=second):
                self.assertIs(auto_run.parked_after({"at": second}, {"at": first}), later)

    def test_lost_ledger_lets_a_live_turn_close_after_it_applied_the_new_answer(self):
        p = self.pantry()
        run = self.start_pantry(p)
        gate = self.park_at(p, -10, P2)
        self.enter(p, run)
        self.assertEqual(self.noted(p, run), [gate])
        self.ledger(p).unlink()
        self.assume(p)
        again = self.park(p, P2)
        self.assertNotEqual(again, gate)
        self.close_gate(p, again, "applied")
        self.finish_session(p, P1)
        self.closed(p, run, "COMPLETE")
        self.assertNotIn("gates", p.state(run))
        self.assertEqual(self.enter(p, run)[1]["session"], P2)

    def test_lost_ledger_takes_the_answer_of_a_new_gate_before_and_after_an_enter_recorded_it(self):
        for recorded in (True, False):
            with self.subTest(recorded=recorded):
                p = self.pantry(self.new_project())
                run = self.start_pantry(p)
                self.park_at(p, -10, P2)
                self.stop(p, run)
                self.ledger(p).unlink()
                self.assume(p)
                again = self.park(p, P2)
                if recorded:
                    self.enter(p, run)
                    self.assertEqual(self.noted(p, run), [again])
                self.close_gate(p, again, "applied")
                self.enter(p, run)
                self.assertEqual(self.close(p, run, "COMPLETE")[0], 0)

    def test_lost_ledger_of_an_older_state_reads_as_empty(self):
        for call in ("--enter", "--resume"):
            with self.subTest(call=call):
                p, run, _gate = self.all_held("enter")
                self.call(p, run, "enter")
                self.edit_state(p.state_path(run), gates=None)
                self.ledger(p).unlink()
                self.done_ok(p.auto(call, "--run", run))

    def test_state_with_a_bad_gate_list_exits_2(self):
        p = self.pantry()
        run = self.start_pantry(p)
        good = {"id": "D1", "question": "Buy it?", "blocks": [P2], "where": None}
        for entry in (good, {**good, "at": "2030-01-15T10:00:00+00:00"}):
            self.edit_state(p.state_path(run), gates=[entry])
            self.assertEqual(p.auto("--enter", "--run", run)[0], 1)
        for bad in ("D1", [1], ["D1"], {"D1": 1}, [{**good, "id": "x"}], [{**good, "blocks": P2}], [{"id": "D1"}],
                    [{**good, "at": None}], [{**good, "more": "x"}]):
            with self.subTest(gates=bad):
                self.edit_state(p.state_path(run), gates=bad)
                before = p.state_path(run).read_bytes()
                self.assertEqual(p.auto("--enter", "--run", run)[0], 2)
                self.assertEqual(p.state_path(run).read_bytes(), before)

    def ledger_in_worktree(self) -> tuple[_Project, _Project, str, str]:
        """A stopped run whose one ledger lies uncommitted in the worktree, after the merge of its branch."""
        p = self.pantry()
        p.git_commit_all()
        wt = self.worktree(p)
        run = self.start_pantry(p)
        gate = self.park(wt, P2)
        self.finish_session(wt, P1)
        code, _lines, payload = self.close(wt, run, "COMPLETE")
        self.assertEqual((code, payload["stop"]), (1, "parked-gates"), payload)
        wt.git_commit_all(self.LOOP_FILES, self.RUN_FILES, "planwise/Plans/Plan-Decisions")
        self.git(p.root, "merge", "-q", "--ff-only", "wt")
        self.assertFalse(self.ledger(p).exists())
        return p, wt, run, gate

    def test_resume_run_here_brings_the_ledger_before_the_worktree_goes(self):
        p, wt, run, gate = self.ledger_in_worktree()
        self.answer(wt, gate)
        lines, _payload = self.resumed(p, run, "run", "--here")
        self.assertEqual(lines[1], f"Decision ledger copied to {self.text(self.ledger(p))}")
        self.assertEqual(self.ledger(p).read_bytes(), self.ledger(wt).read_bytes())
        self.git(p.root, "worktree", "remove", "--force", str(wt.root))
        lines, payload = self.enter(p, run)
        self.assertEqual((payload["session"], [row["id"] for row in payload["answers"]]), (P2, [gate]))
        self.assertFalse([line for line in lines if line.startswith("Decision ledger copied")], lines)

    def test_resume_run_here_replaces_an_older_ledger_and_refuses_a_diverged_one(self):
        p, wt, run, gate = self.ledger_in_worktree()
        self.ledger(p).parent.mkdir()
        older = self.ledger(wt).read_bytes()
        self.answer(wt, gate, text="Yes.")
        yes = self.ledger(wt).read_bytes()
        self.ledger(wt).write_bytes(older)
        self.answer(wt, gate, text="No, later.")
        self.ledger(p).write_bytes(yes)
        theirs = self.ledger(wt).read_bytes()
        self.assertIn("have diverged", self.refused(p, run, "--here")[1]["error"])
        self.assertEqual((self.ledger(p).read_bytes(), self.ledger(wt).read_bytes()), (yes, theirs))
        self.ledger(p).write_bytes(older)
        self.resumed(p, run, "run", "--here")
        self.assertEqual(self.ledger(p).read_bytes(), theirs)

    def test_resume_run_here_without_the_ledger_is_refused(self):
        p, wt, run, gate = self.ledger_in_worktree()
        self.git(p.root, "worktree", "remove", "--force", str(wt.root))
        self.assert_lost(p, run, [gate], ("--resume", "--here"))

    def test_resume_run_refusal_names_the_checkout_and_the_assumed_answers(self):
        p = self.pantry()
        p.write_config(LAND_KEY_OFF + RECOMMEND + "  auto_run_questions: assume\n")
        p.git_commit_all()
        wt = self.worktree(p)
        run = self.start_pantry(p)
        wt.file_item("003", P1, questions=("B. the change is smaller",))
        self.finish_session(wt, P1)
        _lines, payload = self.closed(wt, run, "COMPLETE", "--candidates-file", str(p.candidates("one")))
        wt.finish_loop(payload["loop_run"], {"003": "COMPLETE"})
        self.park(p, P2)
        wt.git_commit_all(self.LOOP_FILES)
        code, _lines, payload = wt.auto("--enter", "--run", run)
        self.assertEqual((code, payload["stop"]), (1, "parked-gates"), payload)
        lines, payload = self.refused(wt, run, state_path=p.state_path(run))
        rest = lines[lines.index(payload["error"]) + 1:]
        self.assertEqual((rest[0], rest[-1]), (f"Checkout: {self.text(wt.root)}", "Assumed answers of item 003: Q1"))
        self.assertTrue(rest[1].startswith("Parked gate D1 "), rest)
        self.assertEqual(payload["assumed_items"], {"003": ["Q1"]})

    def test_resume_run_then_enter_equals_enter_alone(self):
        def checkpoint(p: _Project, run: str) -> None:
            self.done_ok(p.auto("--boundary", "--run", run, "--outcome", "CHECKPOINT"))

        def close(p: _Project, run: str) -> None:
            p.set_row(0, DONE)
            self.done_ok(p.auto("--boundary", "--run", run, "--outcome", "COMPLETE"))

        def admit(p: _Project, run: str) -> None:
            self.done_ok(p.auto("--admit", "--run", run, "--count", "1"))

        for name, prepare, session in (("open attempt", admit, S1), ("checkpoint", checkpoint, S1), ("closed", close, S2)):
            with self.subTest(before=name):
                p = self.new_project()
                p.two_session_plan()
                run = self.start(p)
                prepare(p, run)
                self.stop(p, run)
                stopped = p.state_path(run).read_bytes()
                p.file_item("003", S1)  # a fresh snapshot would hold it
                _lines, alone = self.enter(p, run)
                expected = p.state(run)
                p.state_path(run).write_bytes(stopped)
                self.resumed(p, run, "run")
                _lines, after = self.enter(p, run)
                state = p.state(run)
                self.assertEqual(after["session"], session)
                for key in ("session", "attempt", "resume", "filing", "backlog_snapshot"):
                    self.assertEqual(after[key], alone[key], key)
                for key in ("sessions", "counters", "current", "items", "phase", "stop"):
                    self.assertEqual(state[key], expected[key], key)

    def test_resume_run_and_a_repeated_boundary_count_the_close_once(self):
        for outcome, counts in (("COMPLETE", (1, 0)), ("INCOMPLETE", (0, 1))):
            with self.subTest(outcome=outcome):
                p = self.new_project()
                p.two_session_plan()
                run = self.start(p)
                p.file_item("003", S1)
                p.set_row(0, DONE)
                p.index_path.unlink()
                args = ("--boundary", "--run", run, "--outcome", outcome, "--candidates-file", str(p.candidates("one")))
                self.assert_stopped(p, run, p.auto(*args), "loop-start-failed", "boundary")
                p.write_index()
                self.resumed(p, run, "run")
                self.assertEqual(self.done_ok(p.auto(*args))[1]["phase"], "backlog")
                state = p.state(run)
                self.assertEqual((state["counters"]["sessions_closed"], state["sessions"][S1]["incomplete"]), counts)
                self.assertEqual(state["counters"]["items_filed"], 1)

    def test_resume_run_and_a_repeated_boundary_after_a_wrong_count(self):
        p = self.p
        p.two_session_plan()
        run = self.start(p)
        p.set_row(0, DONE)
        args = ("--boundary", "--run", run, "--outcome", "COMPLETE")
        self.assert_stopped(p, run, p.auto(*args, "--candidates-file", str(p.candidates("one"))),
                            "candidate-count-mismatch", "boundary")
        self.resumed(p, run, "run")
        self.done_ok(p.auto(*args))
        self.assertEqual(p.state(run)["counters"]["sessions_closed"], 1)
        self.assertEqual(self.enter(p, run)[1]["session"], S2)

    def test_resume_run_and_a_boundary_of_a_closed_session_is_refused(self):
        def refused(p: _Project, run: str) -> None:
            before = p.state_path(run).read_bytes()
            for outcome in ("COMPLETE", "INCOMPLETE", "PARKED", "CHECKPOINT"):
                code, lines, payload = self.close(p, run, outcome)
                self.assertEqual(code, 1, payload)
                self.assertEqual(lines, ["--boundary needs an entered session in phase run: run --enter first"])
                self.assertEqual(p.state_path(run).read_bytes(), before)
            self.assertEqual(p.state(run)["counters"]["sessions_closed"], 1)

        with self.subTest(after="a stop on parked gates and a resume"):
            p, run, gate = self.all_held("boundary")
            self.assert_stopped(p, run, self.close(p, run, "COMPLETE"), "parked-gates", "boundary")
            self.answer(p, gate)
            self.resumed(p, run, "run")
            refused(p, run)
            self.assertEqual(self.enter(p, run)[1]["session"], P2)
        with self.subTest(after="a boundary that exited 0"):
            p = self.new_project()
            p.two_session_plan()
            run = self.start(p)
            self.close_first(p, run)
            refused(p, run)

    def test_resume_run_in_a_checkout_without_the_work_is_refused(self):
        with self.subTest(case="stopped by hand"):
            p, wt, run = self.entered()
            self.close_first(wt, run)
            self.stop(wt, run)
            _lines, payload = self.refused(p, run)
            self.assertEqual((payload["refusal"], payload["checkout"]), ("work-in-other-checkout", self.text(wt.root)))
            self.assertIn(f"Repeat this command in that folder: auto_run.py --resume --run {run}. ", payload["error"])
            self.assertNotIn("parked", payload)
            self.resumed(wt, run, "run")
            self.assertEqual(p.state(run)["checkout"], self.text(wt.root))
            self.assertEqual(self.enter(wt, run)[1]["session"], S2)
        with self.subTest(case="each open session held"):
            p = self.pantry(self.new_project())
            p.git_commit_all()
            wt = self.worktree(p)
            run = self.start_pantry(p)
            self.finish_session(wt, P1)
            gates = [self.park(p, P1), self.park(p, P2)]
            code, _lines, payload = self.close(wt, run, "COMPLETE")
            self.assertEqual((code, payload["stop"]), (1, "parked-gates"), payload)
            _lines, payload = self.refused(p, run)
            self.assertEqual((payload["refusal"], payload["checkout"]), ("work-in-other-checkout", self.text(wt.root)))
            for gate in gates:
                self.answer(p, gate)
            self.resumed(wt, run, "run")
            self.assertEqual(self.enter(wt, run)[1]["session"], P2)

    def test_resume_run_here_makes_the_main_checkout_the_one_of_the_run(self):
        p, wt, run = self.entered()
        self.close_first(wt, run)
        self.stop(wt, run)
        self.merge(p, wt)
        self.refused(p, run)
        self.resumed(p, run, "run", "--here")
        self.assertEqual(p.state(run)["checkout"], self.text(p.root))
        self.assertEqual(self.enter(p, run)[1]["session"], S2)

    def moved_to_main(self) -> tuple[_Project, _Project, str]:
        """A run that `--resume --here` took from the worktree to the main checkout, after the merge."""
        p, wt, run = self.entered()
        self.close_first(wt, run)
        self.stop(wt, run)
        self.merge(p, wt)
        self.resumed(p, run, "run", "--here")
        return p, wt, run

    def test_resume_run_here_leaves_the_old_worktree_refused(self):
        p, wt, run = self.moved_to_main()
        self.assert_refused(wt, run, p.root, p.state_path(run))
        self.assertEqual(self.enter(p, run)[1]["session"], S2)
        self.assertEqual(p.state(run)["checkout"], self.text(p.root))
        self.assert_refused(wt, run, p.root, p.state_path(run))

    def test_resume_run_here_gives_way_to_a_new_worktree(self):
        p, _wt, run = self.moved_to_main()
        self.enter(p, run)
        new = self.worktree(p, "new")
        self.done_ok(new.auto("--boundary", "--run", run, "--outcome", "CHECKPOINT"))
        self.assertEqual(p.state(run)["checkout"], self.text(new.root))
        self.assert_refused(p, run, new.root)
        self.assertEqual(self.enter(new, run)[1]["session"], S2)

    def test_resume_run_here_prints_no_checkout_line_in_a_message(self):
        p, _wt, run = self.moved_to_main()
        self.enter(p, run)
        lines, _payload = self.done_ok(p.auto("--stop", "--run", run, "--reason", "other"))
        self.assertFalse([line for line in lines if line.startswith("Checkout:")], lines)
        self.assertIn(f"Checkout: {self.text(p.root)}", self.done_ok(p.auto("--status", "--run", run))[0])

    # A backlog phase in another checkout ---------------------------------

    def test_resume_run_here_takes_the_baseline_of_this_checkout(self):
        p, _wt, run, loop_id = self.loop_in_worktree()
        note = p.root / "notes.txt"
        note.write_text("from before the move\n", encoding="utf-8")
        self.resumed(p, run, "backlog", "--here")
        self.assertEqual(list(p.state(run)["git_baseline"]), ["notes.txt"])
        p.finish_loop(loop_id, {"003": "COMPLETE", "004": "COMPLETE"})
        p.git_commit_all("notes.txt")
        note.write_text("changed after the move\n", encoding="utf-8")
        code, _lines, payload = p.auto("--enter", "--run", run)
        self.assertEqual((code, payload.get("paths")), (4, ["notes.txt"]), payload)
        note.write_text("from before the move\n", encoding="utf-8")
        self.assertEqual(self.enter(p, run)[1]["session"], S2)

    def test_resume_run_after_a_removed_worktree_takes_the_baseline_of_this_checkout(self):
        for call in ("enter", "resume", "resume --here"):
            with self.subTest(call=call):
                p, wt, run, loop_id = self.loop_in_worktree()
                wt.finish_loop(loop_id, {"003": "COMPLETE", "004": "COMPLETE"})
                name = f"{loop_id}.json"
                p.loop_runs_dir.mkdir()
                (p.loop_runs_dir / name).write_bytes((wt.loop_runs_dir / name).read_bytes())
                self.git(p.root, "worktree", "remove", "--force", str(wt.root))
                note = p.root / "notes.txt"
                note.write_text("from before\n", encoding="utf-8")
                if call != "enter":
                    self.resumed(p, run, "run", *call.split()[1:])
                    note.write_text("changed after the resume\n", encoding="utf-8")
                    code, _lines, payload = p.auto("--enter", "--run", run)
                    self.assertEqual((code, payload.get("paths")), (4, ["notes.txt"]), payload)
                    note.write_text("from before\n", encoding="utf-8")
                self.assertEqual(self.enter(p, run)[1]["session"], S2)

    def test_resume_run_here_keeps_the_baseline_of_work_that_lies_here(self):
        p = self.new_project()
        p.two_session_plan()
        p.git_commit_all()
        run = self.start(p)
        p.file_item("003", S1)
        p.set_row(0, DONE)
        p.git_commit_all()
        _lines, payload = self.done_ok(p.auto("--boundary", "--run", run, "--outcome", "COMPLETE",
                                              "--candidates-file", str(p.candidates("one"))))
        (p.root / "fix.txt").write_text("a change of the backlog phase\n", encoding="utf-8")
        p.finish_loop(payload["loop_run"], {"003": "COMPLETE"})
        baseline = p.state(run)["git_baseline"]
        for _ in range(2):  # the second time the state names this checkout
            self.stop(p, run)
            self.resumed(p, run, "run", "--here")
            self.assertEqual(p.state(run)["git_baseline"], baseline)
            code, _lines, payload = p.auto("--enter", "--run", run)
            self.assertEqual(code, 4, payload)
            self.assertIn("fix.txt", payload["paths"])
        # Without its Master Plan this checkout is still the one that held the work.
        (p.plan_dir / "DEM-Master-Plan.md").unlink()
        code, _lines, payload = p.auto("--enter", "--run", run)
        self.assertEqual(code, 4, payload)
        self.assertIn("fix.txt", payload["paths"])

    def loop_file_to(self, wt: _Project, p: _Project, loop_id: str) -> None:
        """Copy the run file of the loop by hand, as a person does before the worktree is removed."""
        p.loop_runs_dir.mkdir(parents=True, exist_ok=True)
        (p.loop_runs_dir / f"{loop_id}.json").write_bytes((wt.loop_runs_dir / f"{loop_id}.json").read_bytes())

    def remove(self, p: _Project, wt: _Project) -> None:
        self.git(p.root, "worktree", "remove", "--force", str(wt.root))

    def test_resume_run_baseline_of_an_enter_before_the_loop_ended_is_kept(self):
        p, wt, run, loop_id = self.loop_in_worktree()
        self.loop_file_to(wt, p, loop_id)
        self.remove(p, wt)
        (p.root / "notes.txt").write_text("a file of the user\n", encoding="utf-8")
        before = p.state(run)
        self.assertEqual(before["baseline_checkout"], self.text(wt.root))
        code, _lines, payload = p.auto("--enter", "--run", run)
        self.assertEqual(code, 1, payload)
        self.assertIn("has not ended", payload["error"])
        after = p.state(run)
        self.assertEqual(list(after["git_baseline"]), ["notes.txt"])
        self.assertNotIn("baseline_checkout", after)
        for key in ("git_baseline", "baseline_checkout"):
            before.pop(key, None)
            after.pop(key, None)
        self.assertEqual(after, before)
        p.finish_loop(loop_id, {"003": "COMPLETE", "004": "COMPLETE"})
        p.git_commit_all("notes.txt")
        (p.root / "fix.txt").write_text("a change of the backlog phase\n", encoding="utf-8")
        code, _lines, payload = p.auto("--enter", "--run", run)
        self.assertEqual((code, payload.get("paths")), (4, ["fix.txt"]), payload)
        # Now the baseline is one of this checkout, so the same refusal writes nothing.
        bytes_before = p.state_path(run).read_bytes()
        self.assertEqual(p.auto("--enter", "--run", run)[0], 4)
        self.assertEqual(p.state_path(run).read_bytes(), bytes_before)

    def test_resume_run_baseline_taken_again_holds_the_config_of_this_checkout(self):
        p, wt, run, loop_id = self.loop_in_worktree()
        self.loop_file_to(wt, p, loop_id)
        self.remove(p, wt)
        other_key = LAND_KEY_OFF + "  launch_effort: max\n"
        p.write_config(other_key)
        code, _lines, payload = p.auto("--enter", "--run", run)
        self.assertEqual(code, 1, payload)
        self.assertIn("has not ended", payload["error"])
        self.assertIn("planwise/config.yaml", p.state(run)["git_baseline"])
        p.finish_loop(loop_id, {"003": "COMPLETE", "004": "COMPLETE"})
        # The commit holds another text, so only the digest of the new baseline shows that the cap alone changed.
        p.write_config(other_key + "  auto_run_max_sessions: 30\n")
        lines, payload = self.enter(p, run)
        self.assertEqual(payload["session"], S2)
        self.assertIn("planwise/config.yaml: only the session cap changed, so the run leaves the change uncommitted", lines)

    def test_resume_run_baseline_after_a_stop_and_a_removed_worktree(self):
        p, wt, run, loop_id = self.loop_in_worktree()
        self.resumed(wt, run, "backlog")
        wt.finish_loop(loop_id, {"003": "COMPLETE", "004": "COMPLETE"})
        self.loop_file_to(wt, p, loop_id)
        self.remove(p, wt)
        self.stop(p, run)
        self.assertNotIn("checkout", p.state(run))
        (p.root / "notes.txt").write_text("a file of the user\n", encoding="utf-8")
        self.resumed(p, run, "run")
        self.assertEqual(self.enter(p, run)[1]["session"], S2)

    def test_resume_run_baseline_in_a_new_worktree_after_a_removed_one(self):
        p, wt, run, loop_id = self.loop_in_worktree()
        wt.finish_loop(loop_id, {"003": "COMPLETE", "004": "COMPLETE"})
        self.loop_file_to(wt, p, loop_id)
        self.remove(p, wt)
        new = self.worktree(p, "new")
        (new.root / "notes.txt").write_text("a file of the user\n", encoding="utf-8")
        self.resumed(new, run, "run")
        self.assertEqual(p.state(run)["baseline_checkout"], self.text(new.root))
        self.assertEqual(self.enter(new, run)[1]["session"], S2)

    def test_resume_run_baseline_key_that_is_no_text_counts_as_missing(self):
        p, _wt = self.checkouts()
        run = self.start(p)
        self.assertNotIn("baseline_checkout", p.state(run))
        self.stop(p, run)
        baseline = p.state(run)["git_baseline"]
        self.edit_state(p.state_path(run), baseline_checkout=7)
        (p.root / "notes.txt").write_text("new\n", encoding="utf-8")
        self.resumed(p, run, "run")
        self.assertEqual(p.state(run)["git_baseline"], baseline)

    # A copy that went further --------------------------------------------

    def test_resume_run_here_keeps_the_loop_run_file_that_went_further(self):
        p, wt, run, loop_id = self.loop_in_worktree()
        self.resumed(p, run, "backlog", "--here")
        p.finish_loop(loop_id, {"003": "COMPLETE", "004": "COMPLETE"})
        ours = p.loop_runs_dir / f"{loop_id}.json"
        finished = ours.read_bytes()
        self.stop(wt, run)
        lines, _payload = self.resumed(p, run, "run", "--here")
        self.assertEqual(len(lines), 2, lines)
        self.assertEqual(ours.read_bytes(), finished)
        p.git_commit_all()
        self.assertEqual(self.enter(p, run)[1]["session"], S2)

    def test_resume_run_here_refuses_a_loop_run_file_that_differs(self):
        p, wt, run, loop_id = self.loop_in_worktree()
        self.loop_file_to(wt, p, loop_id)
        theirs, ours = (place.loop_runs_dir / f"{loop_id}.json" for place in (wt, p))
        self.done_ok(wt.loop("--next", "--run", loop_id))
        self.done_ok(p.loop("--next", "--run", loop_id))
        rows = json.loads(ours.read_text(encoding="utf-8"))["history"]
        rows[-1]["at"] = "2030-01-15T00:00:00"  # both calls can fall into one second
        self.edit_state(ours, history=rows)
        before = ours.read_bytes(), theirs.read_bytes()
        _lines, payload = self.refused(p, run, "--here")
        for file in (ours, theirs):
            self.assertIn(self.text(file), payload["error"])
        self.assertIn("differ", payload["error"])
        self.assertEqual((ours.read_bytes(), theirs.read_bytes()), before)

    def older_copy_here(self) -> tuple[_Project, _Project, str]:
        """A run of the worktree with six rows, stopped there, whose copy with three rows was merged to main."""
        p, wt = self.checkouts()
        run = self.start(wt)
        self.done_ok(wt.auto("--boundary", "--run", run, "--outcome", "CHECKPOINT"))
        self.commit_state(p, wt)
        self.enter(wt, run)
        self.close_first(wt, run)
        self.stop(wt, run)
        self.merge(p, wt)
        self.assertEqual([len(place.state(run)["history"]) for place in (p, wt)], [3, 6])
        return p, wt, run

    def test_resume_run_older_copy_of_the_state_file_is_never_entered(self):
        p, wt, run = self.older_copy_here()
        theirs = wt.state_path(run).read_bytes()
        self.assert_refused(p, run, wt.root)
        self.assertEqual(wt.state_path(run).read_bytes(), theirs)
        self.edit_state(p.state_path(run), phase="stopped", stop={"reason": "other"})
        _lines, payload = self.refused(p, run)
        self.assertEqual((payload["refusal"], payload["checkout"]), ("work-in-other-checkout", self.text(wt.root)))

    def test_resume_run_here_goes_on_from_the_copy_that_went_further(self):
        p, wt, run = self.older_copy_here()
        lines, _payload = self.resumed(p, run, "run", "--here")
        self.assertIn(f"State file moved to {self.text(p.state_path(run))}", lines)
        self.assertEqual((p.run_files(), wt.run_files()), ([f"{run}.json"], []))
        self.assertEqual(len(p.state(run)["history"]), 7)
        self.assertEqual(self.enter(p, run)[1]["session"], S2)

    def test_resume_run_copy_that_went_further_is_found_in_a_subfolder_project(self):
        p, repository = self.subfolder_project()
        p.two_session_plan()
        self.commit(repository)
        folder = self.tmp / "sub-wt"
        self.git(repository, "worktree", "add", "-q", "-b", "wt", str(folder))
        wt = self.view(p, folder / "app")
        run = self.start(wt)
        self.commit(folder)
        self.git(repository, "merge", "-q", "--ff-only", "wt")
        self.close_first(wt, run)
        self.assert_refused(p, run, wt.root)

    def test_resume_run_older_or_broken_copy_in_a_worktree_refuses_nothing(self):
        p = self.new_project()
        p.two_session_plan()
        run = self.init(p)
        p.git_commit_all()
        wt = self.worktree(p)
        self.assertEqual(wt.run_files(), [f"{run}.json"])
        self.enter(p, run)
        self.enter(p, run)
        for text in ("{", "[]", '{"history": 1}'):
            wt.state_path(run).write_text(text, encoding="utf-8")
            self.enter(p, run)

    def test_resume_run_merged_copy_of_a_run_created_in_a_worktree_names_it(self):
        for last in ("init", "enter"):
            with self.subTest(last=last):
                p, wt = self.checkouts()
                run = self.init(wt)
                if last == "enter":
                    self.enter(wt, run)
                self.commit_state(p, wt)
                self.assertEqual(p.state(run), wt.state(run))
                second = self.worktree(p, "second")
                for other in (p, second):
                    self.assert_refused(other, run, wt.root)
                self.enter(wt, run)

    def test_resume_run_merged_copy_goes_on_after_the_worktree_is_removed(self):
        p, wt, run = self.stopped_elsewhere(loop=True)
        loop_id = wt.state(run)["current"]["loop_run"]
        wt.finish_loop(loop_id, {"003": "COMPLETE"})
        self.commit_state(p, wt)
        self.assertEqual(p.state(run)["baseline_checkout"], self.text(wt.root))
        self.loop_file_to(wt, p, loop_id)
        self.remove(p, wt)
        (p.root / "notes.txt").write_text("a file of the user\n", encoding="utf-8")
        self.assertEqual(self.enter(p, run)[1]["session"], S2)
        self.assertNotIn("checkout", p.state(run))
        self.assertNotIn("baseline_checkout", p.state(run))

    def test_resume_run_here_on_a_merged_copy_takes_the_baseline_of_this_checkout(self):
        p, wt, run = self.stopped_elsewhere(loop=True)
        wt.finish_loop(wt.state(run)["current"]["loop_run"], {"003": "COMPLETE"})
        self.stop(wt, run)
        self.commit_state(p, wt)
        (p.root / "notes.txt").write_text("a file of the user\n", encoding="utf-8")
        self.resumed(p, run, "run", "--here")
        state = p.state(run)
        self.assertEqual((state["checkout"], "baseline_checkout" in state), (self.text(p.root), False))
        self.assertIn("notes.txt", state["git_baseline"])
        self.assertEqual(self.enter(p, run)[1]["session"], S2)
        self.assert_refused(wt, run, p.root)

    def test_resume_run_further_copy_that_cannot_be_read(self):
        p, wt, run = self.older_copy_here()
        path, real = wt.state_path(run), Path.read_text
        before = p.state_path(run).read_bytes(), path.read_bytes()

        def held(sim, times: int):
            def read_text(place, *args, **kwargs):
                if place.resolve() == path.resolve() and sim.raised < times:
                    raise sim.error(PermissionError("being replaced"))
                return real(place, *args, **kwargs)

            return mock.patch.object(Path, "read_text", read_text)

        with simulated_errors() as sim, held(sim, 1):
            self.assert_refused(p, run, wt.root)
        with mock.patch.object(plan_decisions, "READ_WAIT", 0.1), simulated_errors() as sim, held(sim, 10**6):
            for call in (("--enter",), ("--stop", "--reason", "other"), ("--resume", "--here")):
                code, lines, payload = p.auto(*call, "--run", run)
                self.assertEqual(code, 2, payload)
                self.assertIn(self.text(path), payload["error"])
                self.assertIn("being replaced", payload["error"])
                self.assertEqual(lines, [payload["error"]])
        self.assertEqual((p.state_path(run).read_bytes(), path.read_bytes()), before)

    def older_copy_in_worktree(self) -> tuple[_Project, _Project, str]:
        """A run of the main checkout, entered there, whose copy with one row lies in a new worktree."""
        p = self.new_project()
        p.two_session_plan()
        run = self.init(p)
        p.git_commit_all()
        wt = self.worktree(p)
        self.enter(p, run)
        return p, wt, run

    def test_resume_run_bare_id_opens_the_further_file_of_the_recorded_worktree(self):
        p, wt, run = self.older_copy_in_worktree()
        self.edit_state(p.state_path(run), checkout=self.text(wt.root))
        older = wt.state_path(run).read_bytes()
        _lines, payload = self.enter(wt, run)
        self.assertEqual((payload["state"], payload["session"]), (self.text(p.state_path(run)), S1))
        self.assert_refused(p, run, wt.root)
        self.close_first(wt, run)
        self.assertEqual(self.enter(wt, run)[1]["session"], S2)
        self.assertEqual(wt.state_path(run).read_bytes(), older)

    def test_resume_run_each_saving_call_writes_into_the_further_file(self):
        calls = {"admit": ("run", "--count", "1"), "boundary": ("run", "--outcome", "CHECKPOINT"),
                 "loop-candidate": ("backlog", "--label", "one", "--class", "bug"),
                 "stop": ("run", "--reason", "other"), "land": ("done",)}
        for call, (phase, *extra) in calls.items():
            with self.subTest(call=call):
                p, wt, run = self.older_copy_in_worktree()
                self.edit_state(p.state_path(run), phase=phase)
                older, rows = wt.state_path(run).read_bytes(), len(p.state(run)["history"])
                # --land reads the working directory of this process, so nothing here may reach a real push.
                with mock.patch.object(auto_run, "land_outcome", return_value=(auto_run.LAND_SKIPPED, "a test", [])):
                    _lines, payload = self.done_ok(wt.auto(f"--{call}", "--run", run, *extra))
                self.assertEqual(payload["state"], self.text(p.state_path(run)))
                self.assertEqual(len(p.state(run)["history"]), rows + 1)
                self.assertEqual(wt.state_path(run).read_bytes(), older)

    def test_resume_run_stop_beside_an_older_copy_writes_into_the_further_file(self):
        p, wt, run = self.older_copy_here()
        self.resumed(wt, run, "run")
        older = p.state_path(run).read_bytes()
        self.stop(p, run)
        self.assertEqual(p.state_path(run).read_bytes(), older)
        self.assertEqual(wt.state(run)["phase"], "stopped")
        self.resumed(p, run, "run", "--here")
        self.assertEqual((p.run_files(), wt.run_files()), ([f"{run}.json"], []))
        self.assertEqual(self.enter(p, run)[1]["session"], S2)

    def test_resume_run_status_shows_the_further_state(self):
        p, wt, run = self.older_copy_here()
        for value in (run, str(p.state_path(run))):
            _lines, payload = self.done_ok(p.auto("--status", "--run", value))
            self.assertEqual((payload["seq"], payload["phase"]), (6, "stopped"))
            self.assertEqual((payload["state"], payload["checkout"]),
                             (self.text(wt.state_path(run)), self.text(wt.root)))

    def stop_apart(self, p: _Project, other: _Project, run: str) -> None:
        """Stop the copy of `p` while the one of `other` is out of sight, so that the two copies differ."""
        path = other.state_path(run)
        away = path.with_suffix(".away")
        path.rename(away)
        self.stop(p, run, "critical-question")
        away.rename(path)

    def test_resume_run_other_calls_go_on_with_the_copy_found_first_when_two_differ(self):
        p, wt, run = self.stopped_elsewhere()
        self.commit_state(p, wt)
        self.stop(wt, run)
        self.stop_apart(p, wt, run)
        self.edit_state(p.state_path(run), checkout=None)  # as an older script left it
        theirs = wt.state_path(run).read_bytes()
        self.assertEqual(self.done_ok(p.auto("--status", "--run", run))[1]["state"], self.text(p.state_path(run)))
        self.resumed(p, run, "run")
        self.assertEqual(wt.state_path(run).read_bytes(), theirs)

    def test_resume_run_here_in_a_worktree_with_an_older_copy_opens_the_further_file(self):
        # The state file of the main checkout stays there, and so does the older copy.
        p, wt, run = self.older_copy_in_worktree()
        self.stop(p, run)
        older = wt.state_path(run).read_bytes()
        lines, _payload = self.resumed(wt, run, "run", "--here")
        self.assertFalse([line for line in lines if line.startswith("State file moved")], lines)
        self.assertEqual(self.enter(wt, run)[1]["state"], self.text(p.state_path(run)))
        self.assertEqual(wt.state_path(run).read_bytes(), older)
        self.assert_refused(p, run, wt.root)

    def test_resume_run_copies_that_differ_are_named(self):
        with self.subTest(case="this checkout and the worktree"):
            p, wt, run = self.stopped_elsewhere()
            self.commit_state(p, wt)
            self.stop(wt, run)
            self.stop_apart(p, wt, run)
            theirs = wt.state_path(run).read_bytes()
            _lines, payload = self.refused(p, run, "--here")
            for place in (p, wt):
                self.assertIn(self.text(place.state_path(run)), payload["error"])
            self.assertIn("differ", payload["error"])
            self.assertEqual(wt.state_path(run).read_bytes(), theirs)
        with self.subTest(case="two copies that both went further"):
            p, wt, run = self.stopped_elsewhere()
            self.commit_state(p, wt)
            new = self.worktree(p, "new")
            self.stop(wt, run)
            self.stop_apart(new, wt, run)
            before = p.state_path(run).read_bytes()
            code, _lines, payload = p.auto("--enter", "--run", run)
            self.assertEqual(code, 1, payload)
            for place in (new, wt):
                self.assertIn(self.text(place.state_path(run)), payload["error"])
            self.assertIn("differ", payload["error"])
            self.assertEqual(p.state_path(run).read_bytes(), before)

    def test_resume_run_here_in_the_worktree_of_the_state_file_keeps_its_record(self):
        p, wt, run = self.stopped_elsewhere()
        self.stop(wt, run)
        self.resumed(wt, run, "run", "--here")
        self.done_ok(p.auto("--stop", "--run", str(wt.state_path(run)), "--reason", "other"))
        self.assertEqual(wt.state(run)["checkout"], self.text(wt.root))
        self.assertEqual(self.enter(wt, run)[1]["session"], S2)

    # A state file in another checkout ------------------------------------

    def stopped_elsewhere(self, *, loop: bool = False) -> tuple[_Project, _Project, str]:
        """A run created in the worktree and stopped there after its first session: (main, worktree, run id)."""
        p, wt = self.checkouts()
        run = self.start(wt)
        if loop:
            wt.file_item("003", S1)
            wt.set_row(0, DONE)
            self.done_ok(wt.auto("--boundary", "--run", run, "--outcome", "COMPLETE",
                                 "--candidates-file", str(wt.candidates("one"))))
        else:
            self.close_first(wt, run)
        return p, wt, run

    def commit_state(self, p: _Project, wt: _Project) -> None:
        """Commit the work with the state file of the run, and merge it."""
        wt.git_commit_all(self.LOOP_FILES)
        self.git(p.root, "merge", "-q", "--ff-only", "wt")

    def test_resume_run_here_moves_the_state_file_with_the_loop_run_file(self):
        p, wt, run = self.stopped_elsewhere(loop=True)
        self.stop(wt, run)
        self.merge(p, wt)
        loop_id = wt.state(run)["current"]["loop_run"]
        lines, payload = self.resumed(p, str(wt.state_path(run)), "backlog", "--here")
        self.assertEqual(lines[1:-1], [f"Loop run file copied to {self.text(p.loop_runs_dir / f'{loop_id}.json')}",
                                       f"State file moved to {self.text(p.state_path(run))}"])
        self.assertEqual(payload["state"], self.text(p.state_path(run)))
        self.assertEqual((p.run_files(), wt.run_files()), ([f"{run}.json"], []))
        self.git(p.root, "worktree", "remove", "--force", str(wt.root))
        p.finish_loop(loop_id, {"003": "COMPLETE"})
        p.git_commit_all()
        self.assertEqual(self.enter(p, run)[1]["session"], S2)

    def test_resume_run_here_replaces_an_older_copy_of_the_state_file(self):
        for older in (True, False):
            with self.subTest(older=older):
                p, wt, run = self.stopped_elsewhere()
                if older:
                    self.commit_state(p, wt)
                    self.stop(wt, run)
                else:
                    self.stop(wt, run)
                    self.commit_state(p, wt)
                rows = len(wt.state(run)["history"])
                self.assertEqual(len(p.state(run)["history"]), rows - older)
                self.resumed(p, str(wt.state_path(run)), "run", "--here")
                self.assertEqual(len(p.state(run)["history"]), rows + 1)
                self.assertFalse(wt.state_path(run).exists())
                self.assertEqual(self.enter(p, run)[1]["session"], S2)

    def test_resume_run_here_refuses_a_state_file_that_differs(self):
        for broken in (False, True):
            with self.subTest(broken=broken):
                p, wt, run = self.stopped_elsewhere(loop=True)
                self.commit_state(p, wt)
                self.stop(wt, run)
                if broken:
                    p.state_path(run).write_text("{", encoding="utf-8")
                else:
                    self.stop_apart(p, wt, run)
                before, path = p.state_path(run).read_bytes(), wt.state_path(run)
                _lines, payload = self.refused(p, str(path), "--here", state_path=path)
                for file in (path, p.state_path(run)):
                    self.assertIn(self.text(file), payload["error"])
                self.assertIn("differ", payload["error"])
                self.assertEqual(p.state_path(run).read_bytes(), before)
                self.assertFalse(p.loop_runs_dir.exists())

    def test_resume_run_here_puts_all_back_when_the_old_state_file_stays(self):
        for committed in (False, True):
            with self.subTest(committed=committed):
                p, wt, run = self.stopped_elsewhere()
                if committed:
                    self.commit_state(p, wt)
                else:
                    self.merge(p, wt)
                self.stop(wt, run)
                path, target = wt.state_path(run), p.state_path(run)
                before = target.read_bytes() if committed else None
                real = auto_run.remove_retrying
                with simulated_errors() as sim:
                    def old_file_is_held(place, path=path, real=real):
                        if Path(place) == path:
                            raise sim.error(PermissionError("held by a reader"))
                        real(place)

                    with mock.patch.object(auto_run, "remove_retrying", old_file_is_held):
                        _lines, payload = self.refused(p, str(path), "--here", state_path=path)
                self.assertIn("held by a reader", payload["error"])
                self.assertEqual(target.read_bytes() if target.exists() else None, before)
                self.assertEqual(p.runs_dir.exists(), committed)
                self.resumed(p, str(path), "run", "--here")
                self.assertEqual(self.enter(p, run)[1]["session"], S2)

    def test_resume_run_here_leaves_a_state_file_in_the_main_checkout(self):
        # Each linked worktree finds it there, and the removal of a worktree must not delete it.
        p, wt, run = self.entered()
        self.stop(p, run)
        lines, payload = self.resumed(wt, run, "run", "--here")
        self.assertFalse([line for line in lines if line.startswith("State file moved")], lines)
        self.assertEqual(payload["state"], self.text(p.state_path(run)))
        self.assertEqual((p.run_files(), wt.run_files()), ([f"{run}.json"], []))
        self.assertEqual(p.state(run)["checkout"], self.text(wt.root))
        self.assertEqual(self.enter(wt, run)[1]["session"], S1)
        self.assert_refused(p, run, wt.root)

    def test_resume_run_here_takes_the_state_file_of_a_worktree_that_lost_its_git_file(self):
        # The main checkout still lists the folder, and a prune or a deletion by hand takes the file away.
        for case in ("beside the main checkout", "inside the main checkout", "called from another worktree"):
            with self.subTest(case=case):
                p = self.new_project()
                p.two_session_plan()
                p.git_commit_all()
                inside = case == "inside the main checkout"
                folder = p.root / ".claude" / "worktrees" / "lost" if inside else self.tmp / f"{p.root.name}-lost"
                self.git(p.root, "worktree", "add", "-q", "-b", "wt", str(folder))
                wt = self.view(p, folder)
                run = self.start(wt)
                self.close_first(wt, run)
                self.stop(wt, run)
                self.merge(p, wt)
                here = self.worktree(p, "new") if case == "called from another worktree" else p
                (folder / ".git").unlink()
                lines, payload = self.resumed(here, str(wt.state_path(run)), "run", "--here")
                self.assertEqual(lines[-2], f"State file moved to {self.text(here.state_path(run))}")
                self.assertEqual(payload["state"], self.text(here.state_path(run)))
                self.assertEqual((here.run_files(), wt.run_files()), ([f"{run}.json"], []))
                self.assertEqual(here.state(run)["checkout"], self.text(here.root))
                self.assertEqual(self.enter(here, run)[1]["session"], S2)

    def test_resume_run_here_takes_the_state_file_of_a_subfolder_project_that_lost_its_git_file(self):
        p, repository = self.subfolder_project()
        p.two_session_plan()
        self.commit(repository)
        folder = self.tmp / "sub-lost"
        self.git(repository, "worktree", "add", "-q", "-b", "wt", str(folder))
        wt = self.view(p, folder / "app")
        run = self.start(wt)
        self.stop(wt, run)
        (folder / ".git").unlink()
        lines, _payload = self.resumed(p, str(wt.state_path(run)), "run", "--here")
        self.assertEqual(lines[-2], f"State file moved to {self.text(p.state_path(run))}")
        self.assertEqual((p.run_files(), wt.run_files()), ([f"{run}.json"], []))

    def test_resume_run_here_never_deletes_a_state_file_that_a_link_here_leads_to(self):
        for lost in (False, True):
            with self.subTest(lost=lost):
                p, wt = self.checkouts()
                run = self.start(wt)
                self.stop(wt, run)
                self.link(p, p.runs_dir.relative_to(p.root).as_posix(), str(wt.runs_dir))
                if lost:
                    (wt.root / ".git").unlink()
                path = wt.state_path(run)
                lines, _payload = self.resumed(p, str(path), "run", "--here")
                self.assertFalse([line for line in lines if line.startswith("State file moved")], lines)
                self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["phase"], "run")

    def test_resume_run_here_leaves_a_state_file_in_a_checkout_with_no_git(self):
        # No repository lists the folder as a worktree, so nothing takes the file away.
        for git_here in (False, True):
            with self.subTest(git_here=git_here):
                p = self.new_project()
                p.two_session_plan()
                run = self.start(p)
                self.stop(p, run)
                other = self.view(p, self.tmp / f"{p.root.name}-copy")
                shutil.copytree(p.root, other.root)
                other.state_path(run).unlink()
                if git_here:
                    other.git_commit_all()
                lines, payload = self.resumed(other, str(p.state_path(run)), "run", "--here")
                self.assertFalse([line for line in lines if line.startswith("State file moved")], lines)
                self.assertEqual(payload["state"], self.text(p.state_path(run)))
                self.assertEqual((p.run_files(), other.run_files()), ([f"{run}.json"], []))

    def test_resume_run_here_leaves_a_state_file_in_a_clone_at_the_place_of_a_deleted_worktree(self):
        # The main checkout still lists the place, and the clone that stands there now is no worktree.
        p, wt = self.checkouts()
        shutil.rmtree(wt.root, onerror=lambda func, path, _exc: (os.chmod(path, 0o700), func(path)))
        self.git(p.root, "clone", "-q", str(p.root), str(wt.root))
        run = self.start(wt)
        self.stop(wt, run)
        lines, payload = self.resumed(p, str(wt.state_path(run)), "run", "--here")
        self.assertFalse([line for line in lines if line.startswith("State file moved")], lines)
        self.assertEqual(payload["state"], self.text(wt.state_path(run)))
        self.assertEqual((p.run_files(), wt.run_files()), ([], [f"{run}.json"]))

    def test_resume_run_here_replaces_a_link_to_the_state_file_with_the_file(self):
        # Only a link of the whole folder leads the save back to the old place. A link of the one file goes away.
        for kind in ("hard", "symbolic"):
            with self.subTest(kind=kind):
                p, wt = self.checkouts()
                run = self.start(wt)
                self.stop(wt, run)
                here, old = p.state_path(run), wt.state_path(run)
                if kind == "hard":
                    here.parent.mkdir(parents=True, exist_ok=True)
                    os.link(old, here)
                else:
                    self.link(p, here.relative_to(p.root).as_posix(), str(old), folder=False)
                lines, payload = self.resumed(p, str(old), "run", "--here")
                self.assertEqual(lines[-2], f"State file moved to {self.text(here)}")
                self.assertEqual(payload["state"], self.text(here))
                self.assertFalse(here.is_symlink())
                self.assertEqual((p.run_files(), wt.run_files()), ([f"{run}.json"], []))

    def test_resume_run_here_never_deletes_the_state_file_when_the_path_is_the_link_here(self):
        p, wt = self.checkouts()
        run = self.start(wt)
        self.stop(wt, run)
        here = p.state_path(run)
        self.link(p, here.relative_to(p.root).as_posix(), str(wt.state_path(run)), folder=False)
        self.resumed(p, str(here), "run", "--here")
        self.assertEqual(json.loads(here.read_text(encoding="utf-8"))["phase"], "run")

    def test_resume_run_here_leaves_a_ledger_in_the_main_checkout(self):
        # Each linked worktree finds it there, and an answer in a copy would go away with its worktree.
        p = self.pantry()
        p.git_commit_all()
        wt = self.worktree(p)
        run = self.start_pantry(p)
        gate = self.park(p, P2)
        self.stop(p, run)
        lines, _payload = self.resumed(wt, run, "run", "--here")
        self.assertFalse([line for line in lines if line.startswith("Decision ledger copied")], lines)
        self.assertFalse(self.ledger(wt).exists())
        self.answer(wt, gate)
        self.git(p.root, "worktree", "remove", "--force", str(wt.root))
        self.assertEqual([record["status"] for record in self.records(p)], ["answered"])

    def test_resume_run_here_moves_a_state_file_between_two_worktrees(self):
        p, wt, run = self.stopped_elsewhere()
        self.stop(wt, run)
        self.merge(p, wt)
        new = self.worktree(p, "new")
        self.resumed(new, str(wt.state_path(run)), "run", "--here")
        self.assertEqual((p.run_files(), wt.run_files(), new.run_files()), ([], [], [f"{run}.json"]))
        self.assertEqual(new.state(run)["checkout"], self.text(new.root))
        self.assertEqual(self.enter(new, run)[1]["session"], S2)

    def test_resume_run_move_serves_the_state_file_of_a_chain(self):
        p, wt = self.checkouts()
        state, path = self.chain(wt)
        config = self.config(p)
        shared = {**config, "_plans_dir": path.parent.parent}
        self.assertEqual(auto_run.move_state_here(shared, state, path), path)
        self.assertEqual(auto_run.move_state_here(self.config(wt), state, path), path)
        self.assertTrue(path.exists())
        target = auto_run.move_state_here(config, state, path)
        self.assertEqual(target.resolve(), (p.plans_dir / path.parent.name / path.name).resolve())
        self.assertEqual(json.loads(target.read_text(encoding="utf-8")), state)
        self.assertFalse(path.exists())

    def test_resume_run_here_records_this_checkout_for_a_state_file_elsewhere(self):
        p, wt = self.checkouts()
        run = self.start(wt)
        self.close_first(wt, run)
        self.stop(wt, run)
        self.merge(p, wt)
        path = wt.state_path(run)
        self.refused(p, str(path), state_path=path)
        lines, payload = self.resumed(p, str(path), "run", "--here")
        self.assertIn(f"State file moved to {self.text(p.state_path(run))}", lines)
        self.assertEqual(payload["state"], self.text(p.state_path(run)))
        self.assertEqual((p.run_files(), wt.run_files()), ([f"{run}.json"], []))
        self.assertEqual(p.state(run)["checkout"], self.text(p.root))
        self.assertEqual(self.enter(p, run)[1]["session"], S2)
        before = p.state_path(run).read_bytes()
        code, _lines, payload = wt.auto("--enter", "--run", run)
        self.assertEqual((code, payload.get("refusal")), (1, "work-in-other-checkout"), payload)
        self.assertEqual(payload["checkout"], self.text(p.root))
        self.assertEqual(p.state_path(run).read_bytes(), before)

    def test_resume_run_after_the_worktree_is_removed_needs_no_flag(self):
        p, wt, run = self.recorded()
        self.stop(wt, run)
        self.git(p.root, "worktree", "remove", "--force", str(wt.root))
        self.assertIn("checkout", p.state(run))
        self.resumed(p, run, "run")
        self.assertNotIn("checkout", p.state(run))
        self.assertEqual(self.enter(p, run)[1]["session"], S1)

    def test_resume_run_here_goes_with_resume_only(self):
        p, _wt, run = self.recorded()
        before, files = p.state_path(run).read_bytes(), p.run_files()
        for action in (None, *auto_run.ACTIONS):
            if action == "resume":
                continue
            with self.subTest(action=action):
                call = (f"--{action.replace('_', '-')}",) if action else ()
                code, lines, payload = p.auto(*call, "--run", run, "--plan", PLAN_ARG, "--here")
                self.assertEqual(code, 1, payload)
                self.assertIn("--here goes with --resume only" if action else "give exactly one of", payload["error"])
                self.assertEqual(lines, [payload["error"]])
                self.assertEqual((p.state_path(run).read_bytes(), p.run_files()), (before, files))
        self.assertIn("not stopped", self.refused(p, run, "--here")[1]["error"])
        self.assertIn("checkout", p.state(run))

    def test_resume_run_here_needs_the_master_plan(self):
        p = self.new_project()
        p.git_commit_all()
        wt = self.worktree(p)
        wt.plan_dir.mkdir(parents=True)  # git carries no empty folder
        wt.two_session_plan()
        run = self.start(wt)
        self.close_first(wt, run)
        self.stop(wt, run)
        path = wt.state_path(run)
        master = p.plan_dir / "DEM-Master-Plan.md"
        _lines, payload = self.refused(p, str(path), "--here", state_path=path)
        self.assertEqual(payload["error"], "--here needs the Master Plan of the run in this checkout: "
                                           f"{master.resolve().as_posix()} does not exist")
        self.merge(p, wt)
        self.assertTrue(master.is_file())
        self.resumed(p, str(path), "run", "--here")

    def test_resume_run_here_brings_the_loop_run_file(self):
        for ending in (b"\n", b"\r\n"):
            for older in (False, True):
                with self.subTest(ending=ending, older_copy=older):
                    p, wt, run, loop_id = self.loop_in_worktree()
                    theirs, ours = (place.loop_runs_dir / f"{loop_id}.json" for place in (wt, p))
                    if older:
                        ours.parent.mkdir()
                        ours.write_bytes(theirs.read_bytes())
                    _lines, payload = self.done_ok(wt.loop("--next", "--run", loop_id))
                    self.assertEqual(payload["next"], "003")
                    self.done_ok(wt.loop("--mark", "--run", loop_id, "--id", "003", "--outcome", "COMPLETE"))
                    data = theirs.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", ending)
                    self.assertIn(ending, data)
                    theirs.write_bytes(data)
                    lines, _payload = self.resumed(p, run, "backlog", "--here")
                    self.assertEqual(lines[1], f"Loop run file copied to {self.text(ours)}")
                    self.assertEqual((ours.read_bytes(), theirs.read_bytes()), (data, data))
                    self.assertEqual(os.listdir(p.loop_runs_dir), [ours.name])
                    self.assertEqual(p.state(run)["checkout"], self.text(p.root))
                    p.finish_loop(loop_id, {"004": "COMPLETE"})
                    p.git_commit_all()
                    lines, payload = self.enter(p, run)
                    self.assertIn("item 003: loop outcome COMPLETE", lines)
                    self.assertIn("item 004: loop outcome COMPLETE", lines)
                    self.assertEqual(payload["session"], S2)

    def test_resume_run_here_brings_the_file_of_a_finished_loop(self):
        p, wt, run, loop_id = self.loop_in_worktree()
        wt.finish_loop(loop_id, {"003": "COMPLETE", "004": "COMPLETE"})
        self.resumed(p, run, "run", "--here")
        p.git_commit_all()
        lines, payload = self.enter(p, run)
        self.assertIn("item 003: loop outcome COMPLETE", lines)
        self.assertEqual(payload["session"], S2)

    def test_resume_run_here_without_the_loop_run_file_names_it(self):
        p, wt, run, loop_id = self.loop_in_worktree()
        theirs, target = (place.loop_runs_dir / f"{loop_id}.json" for place in (wt, p))
        data = theirs.read_bytes()
        theirs.unlink()
        _lines, payload = self.refused(p, run, "--here")
        self.assertEqual(payload["error"], f"--here needs the run file of loop {loop_id}: copy {loop_id}.json from the "
                                           f"checkout that ran the loop to {self.text(target)}")
        self.assertFalse(target.parent.exists())
        target.parent.mkdir()
        target.write_bytes(data)
        lines, _payload = self.resumed(p, run, "backlog", "--here")
        self.assertEqual(len(lines), 2, lines)
        self.assertEqual(target.read_bytes(), data)

    def test_resume_run_here_can_be_repeated_after_a_refused_save(self):
        p, wt, run, loop_id = self.loop_in_worktree()
        before = p.state_path(run).read_bytes()
        real = auto_run.write_text_atomic
        with simulated_errors() as sim:
            def state_file_is_held(path, text):
                if Path(path) == p.state_path(run):
                    raise sim.error(PermissionError("held"))
                real(path, text)

            with mock.patch.object(auto_run, "write_text_atomic", state_file_is_held):
                code, _lines, payload = p.auto("--resume", "--run", run, "--here")
        self.assertEqual(code, 1, payload)
        self.assertEqual(p.state_path(run).read_bytes(), before)
        self.done_ok(wt.loop("--next", "--run", loop_id))  # the worktree still owns the loop
        self.resumed(p, run, "backlog", "--here")
        name = f"{loop_id}.json"
        self.assertEqual((p.loop_runs_dir / name).read_bytes(), (wt.loop_runs_dir / name).read_bytes())

    HELD_FILE = "src/count.py"

    def held_work(self, *held: str, prefix: str = "", files: tuple[str, ...] = (HELD_FILE,),
                  ignore: str = "", inside: bool = False) -> tuple[_Project, _Project, str, str]:
        """A stopped run whose work lies in the worktree, and an open gate: (main checkout, worktree, run id, gate id).

        Each of `files` is committed with the text `one`. A `prefix` puts the project into that folder of its repository.
        `ignore` is the text of a committed `.gitignore`. With `inside`, the worktree lies in the main checkout.
        """
        p, root = self.subfolder_project() if prefix else (self.new_project(), None)
        root = root or p.root
        self.pantry(p)
        for rel in files:
            self.put(p, rel, b"one\n")
        if ignore:
            self.put(p, ".gitignore", ignore.encode())
        self.commit(root)
        folder = root / ".claude" / "worktrees" / "wt" if inside else self.tmp / f"{root.name}-wt"
        self.git(root, "worktree", "add", "-q", "-b", "wt", str(folder))
        wt = self.view(p, folder / prefix)
        run = self.start_pantry(p)
        self.closed(wt, run, "CHECKPOINT")
        self.assertEqual(p.state(run)["checkout"], self.text(wt.root))
        gate = self.park(p, "session end", where=P1, held_paths=held or (self.HELD_FILE,))
        self.stop(wt, run)
        return p, wt, run, gate

    def held_back(self, p: _Project, wt: _Project, run: str, *paths: str) -> str:
        """`--resume --here` names exactly `paths` and the worktree, and writes no file. Returns the message."""
        def files() -> dict[Path, bytes]:
            return {path: path.read_bytes() for place in (p, wt) for path in place.planwise_dir.rglob("*") if path.is_file()}

        before = files()
        _lines, payload = self.refused(p, run, "--here")
        self.assertEqual(payload["held_paths"], list(paths))
        for part in (*paths, self.text(wt.root), "copy each one to the same place in this checkout",
                     "run the command again"):
            self.assertIn(part, payload["error"])
        self.assertEqual(files(), before)
        return payload["error"]

    def test_resume_run_here_waits_for_a_held_file_that_is_missing_here(self):
        p, wt, run, _gate = self.held_work("src/new.py")
        self.put(wt, "src/new.py", b"two\n")
        self.put(wt, "src/free.py", b"no gate holds this file\n")
        self.held_back(p, wt, run, "src/new.py")
        self.put(p, "src/new.py", b"two\n")
        self.resumed(p, run, "run", "--here")

    def test_resume_run_here_waits_for_a_held_file_that_differs_here(self):
        for reject in (False, True):
            with self.subTest(rejected=reject):
                p, wt, run, gate = self.held_work()
                if reject:
                    self.answer(p, gate, "--reject")
                self.put(wt, self.HELD_FILE, b"two\n")
                self.held_back(p, wt, run, self.HELD_FILE)
                self.put(p, self.HELD_FILE, b"two\n")
                self.resumed(p, run, "run", "--here")

    def test_resume_run_here_waits_for_a_held_file_that_was_deleted_there(self):
        p, wt, run, _gate = self.held_work()
        (wt.root / self.HELD_FILE).unlink()
        self.assertIn("delete", self.held_back(p, wt, run, self.HELD_FILE))
        (p.root / self.HELD_FILE).unlink()
        self.resumed(p, run, "run", "--here")

    def test_resume_run_here_waits_for_both_names_of_a_renamed_held_file(self):
        p, wt, run, _gate = self.held_work()
        self.git(wt.root, "mv", self.HELD_FILE, "src/total.py")
        self.held_back(p, wt, run, self.HELD_FILE, "src/total.py")
        (p.root / self.HELD_FILE).rename(p.root / "src/total.py")
        self.put(p, "src/total.py", (wt.root / "src/total.py").read_bytes())
        self.resumed(p, run, "run", "--here")

    def test_resume_run_here_waits_for_each_file_of_a_held_folder(self):
        p, wt, run, _gate = self.held_work("src/", files=(self.HELD_FILE, "src/same.py"))
        for rel in (self.HELD_FILE, "src/deep/new.py"):
            self.put(wt, rel, b"two\n")
        self.held_back(p, wt, run, self.HELD_FILE, "src/deep/new.py")
        self.put(p, self.HELD_FILE, b"two\n")
        self.held_back(p, wt, run, "src/deep/new.py")
        self.put(p, "src/deep/new.py", b"two\n")
        self.resumed(p, run, "run", "--here")

    def test_resume_run_here_names_held_work_of_a_project_in_a_subfolder(self):
        p, wt, run, _gate = self.held_work(prefix="app")
        self.put(wt, self.HELD_FILE, b"two\n")
        before = p.state_path(run).read_bytes()
        _lines, payload = self.refused(p, run, "--here")
        self.assertEqual(payload["held_paths"], [f"app/{self.HELD_FILE}"])
        self.assertIn(f"{self.text(wt.root.parent)} ", payload["error"])  # the folder that the path starts from
        self.assertEqual(p.state_path(run).read_bytes(), before)
        self.put(p, self.HELD_FILE, b"two\n")
        self.resumed(p, run, "run", "--here")

    def test_resume_run_here_waits_for_held_work_in_a_worktree_that_lost_its_git_file(self):
        # A search upward from a worktree inside the main checkout ends in the main checkout, which lacks no file.
        for inside in (True, False):
            for prefix, absolute in (("", False), ("app", False), ("app", True)):
                with self.subTest(inside=inside, prefix=prefix, absolute=absolute):
                    main = self.tmp / f"{'repository' if prefix else 'project'}{self._count + 1}"
                    root = main / ".claude" / "worktrees" / "wt" if inside else self.tmp / f"{main.name}-wt"
                    name = f"{prefix}/{self.HELD_FILE}".lstrip("/")
                    held = (root / name).as_posix() if absolute else self.HELD_FILE
                    p, wt, run, _gate = self.held_work(held, prefix=prefix, inside=inside)
                    (root / ".git").unlink()
                    self.put(wt, self.HELD_FILE, b"two\n")
                    before = p.state_path(run).read_bytes()
                    _lines, payload = self.refused(p, run, "--here")
                    self.assertEqual(payload["held_paths"], [name])
                    self.assertIn(f"{self.text(root)} ", payload["error"])
                    self.assertEqual(p.state_path(run).read_bytes(), before)
                    self.put(p, self.HELD_FILE, b"two\n")
                    self.resumed(p, run, "run", "--here")

    def test_resume_run_here_reads_an_absolute_held_path_of_either_checkout(self):
        for side in (0, 1):
            with self.subTest(side=side):
                name = f"project{self._count + 1}"
                root = self.tmp / (name if side == 0 else f"{name}-wt")
                p, wt, run, _gate = self.held_work((root / self.HELD_FILE).as_posix())
                self.put(wt, self.HELD_FILE, b"two\n")
                self.held_back(p, wt, run, self.HELD_FILE)

    def test_resume_run_here_with_the_same_held_bytes_goes_on(self):
        p, wt, run, _gate = self.held_work()
        for place in (p, wt):
            self.put(place, self.HELD_FILE, b"two\n")
        self.resumed(p, run, "run", "--here")

    def test_resume_run_here_leaves_a_committed_held_file_to_the_merge(self):
        p, wt, run, _gate = self.held_work()
        self.put(wt, self.HELD_FILE, b"two\n")
        self.commit(wt.root)
        self.resumed(p, run, "run", "--here")
        self.assertNotEqual((p.root / self.HELD_FILE).read_bytes(), (wt.root / self.HELD_FILE).read_bytes())

    def test_resume_run_here_asks_nothing_for_a_withdrawn_gate(self):
        p, wt, run, gate = self.held_work()
        self.put(wt, self.HELD_FILE, b"two\n")
        self.held_back(p, wt, run, self.HELD_FILE)
        self.decide(p, "withdraw", "--plan", "Pantry", "--id", gate, "--reason", "no longer needed")
        self.resumed(p, run, "run", "--here")

    def test_resume_run_here_waits_for_the_work_of_an_answered_gate(self):
        for applied in (False, True):
            with self.subTest(applied=applied):
                p, wt, run, gate = self.held_work()
                self.put(wt, self.HELD_FILE, b"two\n")
                self.answer(p, gate)
                if applied:
                    self.apply(p, gate)
                self.held_back(p, wt, run, self.HELD_FILE)
                self.put(p, self.HELD_FILE, b"two\n")
                self.resumed(p, run, "run", "--here")

    def test_resume_run_here_goes_on_after_a_merge_into_both_places(self):
        p, wt, run, _gate = self.held_work()
        self.put(wt, self.HELD_FILE, b"two\n")
        self.put(p, self.HELD_FILE, b"newer\n")
        self.assertIn("newer version of a file, merge the two and put the result into both places",
                      self.held_back(p, wt, run, self.HELD_FILE))
        for place in (p, wt):
            self.put(place, self.HELD_FILE, b"two\nnewer\n")
        self.resumed(p, run, "run", "--here")

    def without_git(self, off: bool = True):
        """While it is active, `git status` fails when `off` is true."""
        error = auto_run.LoopExit(1, "git status could not start")
        return mock.patch.object(auto_run, "uncommitted_paths", side_effect=error) if off else contextlib.nullcontext()

    def test_resume_run_here_waits_for_each_file_of_a_nested_repository(self):
        for off in (False, True):
            for held in ("vendor/lib/", "vendor/*"):  # the star covers the folder, and so all of it
                with self.subTest(without_git=off, held=held), self.without_git(off):
                    p, wt, run, _gate = self.held_work(held)
                    self.nested(wt, "vendor/lib", new=b"two\n")
                    self.held_back(p, wt, run, "vendor/lib/new.py", "vendor/lib/old.py")
                    self.nested(p, "vendor/lib", new=b"other\n", more=b"only here\n")
                    self.held_back(p, wt, run, "vendor/lib/more.py", "vendor/lib/new.py")
                    self.put(p, "vendor/lib/new.py", b"two\n")
                    (p.root / "vendor/lib/more.py").unlink()
                    self.resumed(p, run, "run", "--here")

    def test_resume_run_here_compares_only_the_held_files_of_a_nested_repository(self):
        for off in (False, True):
            with self.subTest(without_git=off), self.without_git(off):
                p, wt, run, _gate = self.held_work("vendor/lib/new.py", "vendor/lib/old.py")
                self.nested(p, "vendor/lib")
                self.nested(wt, "vendor/lib", new=b"two\n", free=b"no gate holds this file\n")
                (wt.root / "vendor/lib/old.py").unlink()
                self.held_back(p, wt, run, "vendor/lib/new.py", "vendor/lib/old.py")
                self.put(p, "vendor/lib/new.py", b"two\n")
                (p.root / "vendor/lib/old.py").unlink()
                self.resumed(p, run, "run", "--here")

    def test_resume_run_here_waits_for_a_nested_repository_without_a_file(self):
        p, wt, run, _gate = self.held_work("vendor/")
        self.nested(wt, "vendor/lib")
        (wt.root / "vendor/lib/old.py").unlink()
        self.held_back(p, wt, run, "vendor/lib")
        (p.root / "vendor/lib").mkdir(parents=True)
        self.resumed(p, run, "run", "--here")

    def test_resume_run_here_leaves_the_ignored_files_of_a_nested_repository_out(self):
        for off in (False, True):
            with self.subTest(without_git=off), self.without_git(off):
                p, wt, run, _gate = self.held_work("vendor/")
                for place, cache in ((wt, "there"), (p, "here")):
                    for repository in ("vendor/lib/deep", "vendor/lib"):
                        self.put(place, f"{repository}/.gitignore", b"cache/\n")
                        self.nested(place, repository)
                        self.put(place, f"{repository}/cache/{cache}.pyc", b"build output\n")
                self.put(wt, "vendor/lib/deep/caf\u00e9.py", b"two\n")
                self.held_back(p, wt, run, "vendor/lib/deep/caf\u00e9.py")
                self.put(p, "vendor/lib/deep/caf\u00e9.py", b"two\n")
                self.resumed(p, run, "run", "--here")

    def test_resume_run_here_counts_a_file_that_one_nested_repository_no_longer_has(self):
        for side in (0, 1):
            with self.subTest(side=side):
                p, wt, run, _gate = self.held_work("vendor/")
                for place in (p, wt):
                    self.nested(place, "vendor/lib")
                ((p, wt)[side].root / "vendor/lib/old.py").unlink()
                self.commit((p, wt)[side].root / "vendor/lib")
                self.held_back(p, wt, run, "vendor/lib/old.py")

    def test_resume_run_here_walks_a_nested_repository_that_git_cannot_read(self):
        for empty in (False, True):  # with an empty `.git`, git would answer for the repository around it
            with self.subTest(empty=empty):
                p, wt, run, _gate = self.held_work("vendor/")
                for place in (p, wt):
                    self.put(place, "vendor/lib/.gitignore", b"cache/\n")
                    self.nested(place, "vendor/lib")
                self.put(wt, "vendor/lib/cache/there.pyc", b"build output\n")
                self.put(p, "vendor/lib/cache/here.pyc", b"build output\n")
                (p.root / "vendor/lib/.git").rename(self.tmp / f"away-{empty}.git")
                if empty:
                    (p.root / "vendor/lib/.git").mkdir()
                else:
                    self.put(p, "vendor/lib/.git", b"gitdir: gone\n")
                self.held_back(p, wt, run, "vendor/lib/cache/here.pyc")

    def unlisted(self, p: _Project, run: str, folder: Path) -> None:
        """`--resume --here` is refused, and the message names the folder that cannot be listed."""
        _lines, payload = self.refused(p, run, "--here")
        self.assertIn(f"cannot list the folder {self.text(folder)}", payload["error"])

    def test_resume_run_here_refuses_a_folder_that_it_cannot_list(self):
        for held, rel, side, off in (("vendor/", "vendor/lib/sub", 1, False),  # in a nested repository there
                                     ("vendor/", "vendor/lib/sub", 0, False),  # and in the one here
                                     ("docs/", "docs/sub", 1, False),  # `git status` prints no name below it
                                     ("docs/", "docs/sub", 1, True)):
            with self.subTest(folder=rel, side=side, without_git=off), self.without_git(off):
                p, wt, run, _gate = self.held_work(held)
                for place in (p, wt):
                    self.nested(place, "vendor/lib")
                self.put((p, wt)[side], f"{rel}/new.py", b"two\n")
                folder = (p, wt)[side].root / rel
                with locked_folder(folder) as holds:
                    if not holds:
                        self.skipTest("this user can list every folder")
                    self.unlisted(p, run, folder)
                self.held_back(p, wt, run, f"{rel}/new.py")

    def test_resume_run_here_refuses_after_a_listing_error(self):
        p, wt, run, _gate = self.held_work("docs/")
        self.put(wt, "docs/new.md", b"two\n")
        real = os.scandir
        with simulated_errors() as sim:
            def scandir(place="."):
                if Path(place) == wt.root / "docs":
                    raise sim.error(PermissionError(13, "denied", str(place)))
                return real(place)

            with self.without_git(), mock.patch.object(os, "scandir", scandir):
                self.unlisted(p, run, wt.root / "docs")

    def test_resume_run_here_waits_for_a_held_file_of_an_ignored_nested_repository(self):
        new = "vendor/lib/new.py"
        for ignore in ("", "vendor/\n"):
            for linked in (False, True):
                with self.subTest(ignore=ignore, linked=linked):
                    p, wt, run, _gate = self.held_work(new, ignore=ignore)
                    if linked:
                        source = self.tmp / f"{p.root.name}-lib"
                        source.mkdir()
                        (source / "old.py").write_bytes(b"one\n")
                        self.commit(source)
                        self.git(source, "worktree", "add", "-q", "-b", "side", str(wt.root / "vendor/lib"))
                        self.assertTrue((wt.root / "vendor/lib/.git").is_file())
                        self.put(wt, new, b"two\n")
                    else:
                        self.nested(wt, "vendor/lib", new=b"two\n")
                    self.put(wt, "vendor/lib/free.py", b"no gate holds this file\n")
                    self.held_back(p, wt, run, new)
                    self.nested(p, "vendor/lib", new=b"other\n")
                    self.held_back(p, wt, run, new)
                    self.put(p, new, b"two\n")
                    self.resumed(p, run, "run", "--here")

    def test_resume_run_here_leaves_a_committed_file_of_a_nested_repository_out(self):
        for ignore in ("", "vendor/\n"):
            with self.subTest(ignore=ignore):
                p, wt, run, _gate = self.held_work("vendor/lib/old.py", ignore=ignore)
                self.nested(wt, "vendor/lib", free=b"no gate holds this file\n")
                self.resumed(p, run, "run", "--here")

    def test_resume_run_here_leaves_an_ignored_folder_that_is_no_repository_out(self):
        for ignore in ("", "vendor/\n"):
            with self.subTest(ignore=ignore):
                p, wt, run, _gate = self.held_work("vendor/plain/new.py", ignore=ignore)
                self.put(wt, "vendor/plain/new.py", b"two\n")
                if ignore:
                    self.resumed(p, run, "run", "--here")
                else:
                    self.held_back(p, wt, run, "vendor/plain/new.py")

    def test_resume_run_here_finds_a_repository_that_a_nested_one_ignores(self):
        for held in ("vendor/lib/deep/new.py", "vendor/", "**/new.py"):
            with self.subTest(held=held):
                p, wt, run, _gate = self.held_work(held, ignore="vendor/\n")
                self.put(wt, "vendor/lib/.gitignore", b"deep/\n")
                self.nested(wt, "vendor/lib")
                self.nested(wt, "vendor/lib/deep", new=b"two\n")
                self.held_back(p, wt, run, "vendor/lib/deep/new.py")
        with self.subTest(held="an ignored checkout of the project"):
            p, wt, run, _gate = self.held_work("**/note.py", ignore="trees/\n")
            peer = wt.root / "trees" / "peer"
            self.git(p.root, "worktree", "add", "-q", "-b", "peer", str(peer))
            (peer / "note.py").write_bytes(b"work of another session\n")
            self.resumed(p, run, "run", "--here")

    def test_resume_run_here_leaves_a_committed_repository_in_an_ignored_one_out(self):
        for held in ("vendor/", "**/old.py"):
            with self.subTest(held=held):
                p, wt, run, _gate = self.held_work(held, ignore="vendor/\n")
                self.nested(wt, "vendor/lib")
                self.nested(wt, "vendor/lib/deep")
                self.resumed(p, run, "run", "--here")
        with self.subTest(changed="new.py"):
            p, wt, run, _gate = self.held_work("vendor/", ignore="vendor/\n")
            self.nested(wt, "vendor/lib")
            self.nested(wt, "vendor/lib/deep", new=b"two\n")
            self.held_back(p, wt, run, "vendor/lib/deep/new.py")

    def test_resume_run_here_leaves_another_checkout_of_a_nested_repository_out(self):
        for ignore in ("", "vendor/\n"):
            for own in (False, True):  # with a filter of its own, git is not asked, and each file is compared
                with self.subTest(ignore=ignore, own_filter=own):
                    p, wt, run, _gate = self.held_work("vendor/", ignore=ignore)
                    for place in (p, wt):
                        self.nested(place, "vendor/lib")
                    lib = wt.root / "vendor/lib"
                    self.git(lib, "worktree", "add", "-q", "-b", "peer", str(lib / "trees/peer"))
                    self.put(wt, "vendor/lib/trees/peer/note.py", b"work of another session\n")
                    if own:
                        self.git(lib, "config", "filter.a.clean", "cat")
                    self.resumed(p, run, "run", "--here")

    def test_resume_run_here_waits_for_a_held_commit_of_a_submodule_in_a_nested_repository(self):
        p, wt, run, _gate = self.held_work("vendor/", ignore="vendor/\n")
        self.nested(wt, "vendor/lib")
        self.nested(wt, "vendor/lib/deep")
        self.git(wt.root / "vendor/lib", "submodule", "add", "-q", "./deep", "deep")
        self.commit(wt.root / "vendor/lib")
        self.put(wt, "vendor/lib/deep/later.py", b"two\n")
        self.commit(wt.root / "vendor/lib/deep")
        self.held_back(p, wt, run, "vendor/lib/deep/later.py", "vendor/lib/deep/old.py")
        self.commit(wt.root / "vendor/lib")
        self.resumed(p, run, "run", "--here")

    def test_resume_run_here_leaves_a_committed_file_beside_a_broken_git_to_the_merge(self):
        p, wt, run, _gate = self.held_work("docs/", files=("docs/a.md",))
        self.put(p, "docs/a.md", b"newer\n")
        (wt.root / "docs/.git").mkdir()
        self.resumed(p, run, "run", "--here")

    def test_resume_run_here_leaves_a_peer_checkout_out_that_the_project_lists(self):
        for held in ("**/new.py", "vendor/"):
            with self.subTest(held=held):
                p, wt, run, _gate = self.held_work(held)
                for place in (p, wt):
                    self.nested(place, "vendor/lib")
                self.git(wt.root / "vendor/lib", "worktree", "add", "-q", "-b", "peer", str(wt.root / "vendor/peer"))
                self.put(wt, "vendor/peer/new.py", b"work of another session\n")
                self.resumed(p, run, "run", "--here")

    def test_resume_run_here_refuses_a_locked_folder_above_an_exact_held_path(self):
        p, wt, run, _gate = self.held_work("vendor/lib/new.py", ignore="vendor/\n")
        self.nested(wt, "vendor/lib", new=b"two\n")
        with locked_folder(wt.root / "vendor") as holds:
            if not holds:
                self.skipTest("this user can list every folder")
            self.unlisted(p, run, wt.root / "vendor")
        self.held_back(p, wt, run, "vendor/lib/new.py")

    def test_resume_run_here_leaves_the_links_out_that_a_nested_repository_ignores(self):
        p, wt, run, _gate = self.held_work("vendor/", ignore="vendor/\n")
        self.put(wt, "vendor/lib/.gitignore", b"modules/\n")
        self.put(wt, "vendor/lib/.gitattributes", b"old.py bad*name\n")  # git warns about it at each call
        self.nested(wt, "vendor/lib")
        self.link(wt, "vendor/lib/modules/linked", str(self.tmp))
        self.resumed(p, run, "run", "--here")

    def test_resume_run_here_lists_no_folder_that_a_missing_held_path_cannot_reach(self):
        p, wt, run, _gate = self.held_work("notes.md", files=("notes.md",), ignore="pgdata/\n")
        for place in (p, wt):
            (place.root / "notes.md").unlink()
            self.put(place, "pgdata/base", b"of another user\n")
        real = os.scandir
        with simulated_errors(expect=0) as sim:
            def scandir(place="."):
                if Path(place) == wt.root / "pgdata":
                    raise sim.error(PermissionError(13, "denied", str(place)))
                return real(place)

            with mock.patch.object(os, "scandir", scandir):
                self.resumed(p, run, "run", "--here")

    def test_resume_run_here_starts_no_command_of_a_nested_repository(self):
        for ignore in ("", "vendor/\n"):
            for kind in self.COMMANDS:
                with self.subTest(ignore=ignore, command=kind):
                    p, wt, run, _gate = self.held_work("vendor/lib/new.py", ignore=ignore)
                    self.nested(wt, "vendor/lib")
                    marker = self.tmp / f"started-{p.root.name}"
                    self.command_in(wt.root / "vendor/lib", kind, marker)
                    self.put(wt, "vendor/lib/new.py", b"two\n")
                    self.held_back(p, wt, run, "vendor/lib/new.py")
                    self.assertFalse(marker.exists())

    def test_resume_run_here_counts_each_file_of_an_ignored_repository_that_git_cannot_read(self):
        p, wt, run, _gate = self.held_work("vendor/lib/new.py", "vendor/lib/old.py", ignore="vendor/\n")
        self.nested(wt, "vendor/lib", new=b"two\n")
        (wt.root / "vendor/lib/.git").rename(self.tmp / "away.git")
        (wt.root / "vendor/lib/.git").mkdir()  # git would answer for the repository around it
        self.held_back(p, wt, run, "vendor/lib/new.py", "vendor/lib/old.py")

    def test_resume_run_here_refuses_an_ignored_folder_that_it_cannot_list(self):
        p, wt, run, _gate = self.held_work("vendor/", ignore="vendor/\n")
        self.put(wt, "vendor/sub/new.py", b"two\n")
        folder = wt.root / "vendor/sub"
        with locked_folder(folder) as holds:
            if not holds:
                self.skipTest("this user can list every folder")
            self.unlisted(p, run, folder)
        self.resumed(p, run, "run", "--here")  # no repository lies in it

    @unittest.skipIf(os.name == "nt", "Windows has no executable bit")
    def test_resume_run_here_waits_for_a_held_file_with_another_executable_bit(self):
        p, wt, run, _gate = self.held_work()
        (wt.root / self.HELD_FILE).chmod(0o755)
        self.held_back(p, wt, run, self.HELD_FILE)
        (p.root / self.HELD_FILE).chmod(0o744)  # git records the bit of the owner only
        self.resumed(p, run, "run", "--here")

    def test_resume_run_here_compares_the_executable_bit_where_the_platform_has_one(self):
        p, wt, run, _gate = self.held_work()
        for place in (p, wt):
            self.put(place, self.HELD_FILE, b"two\n")
        real = os.lstat

        def lstat(path, **options):
            found = real(path, **options)
            if Path(path) != wt.root / self.HELD_FILE:
                return found
            windows = {name: getattr(found, name) for name in ("st_file_attributes", "st_reparse_tag")
                       if hasattr(found, name)}  # other platforms refuse these names
            return os.stat_result((found.st_mode | stat.S_IXUSR, *tuple(found)[1:]), windows)

        with mock.patch.object(os, "lstat", lstat):
            with mock.patch.object(auto_run, "EXECUTABLE_BIT", stat.S_IXUSR):
                self.held_back(p, wt, run, self.HELD_FILE)
            with mock.patch.object(auto_run, "EXECUTABLE_BIT", 0):  # as on Windows
                self.resumed(p, run, "run", "--here")

    def test_resume_run_here_waits_for_a_held_file_of_a_submodule(self):
        for renamed in (False, True):
            with self.subTest(renamed=renamed):
                p, wt, run, _gate = self.held_work("lib/old.py")
                self.nested(wt, "lib")
                self.git(wt.root, "submodule", "add", "-q", "./lib", "lib")
                self.commit(wt.root)
                self.put(wt, "lib/old.py", b"two\n")
                self.put(wt, "lib/free.py", b"no gate holds this file\n")
                name = "lib"
                if renamed:
                    name = "moved"
                    self.git(wt.root, "mv", "lib", name)
                self.held_back(p, wt, run, f"{name}/old.py")
                self.put(p, f"{name}/old.py", b"two\n")
                self.resumed(p, run, "run", "--here")

    def test_resume_run_here_leaves_the_run_files_of_a_nested_repository_out(self):
        p, wt, run, _gate = self.held_work("planwise/note.txt", f"{self.RUN_FILES}/")
        self.put(wt, f"{self.RUN_FILES}/note.txt", b"only there\n")
        self.put(wt, "planwise/note.txt", b"held\n")
        with mock.patch.object(auto_run, "uncommitted_paths", return_value={"planwise/": "planwise/"}):
            self.held_back(p, wt, run, "planwise/note.txt")

    def test_resume_run_here_leaves_another_checkout_in_the_worktree_out(self):
        for off in (False, True):
            with self.subTest(without_git=off):
                p, wt, run, _gate = self.held_work("**/note.py")
                peer = wt.root / "trees" / "peer"
                self.git(p.root, "worktree", "add", "-q", "-b", "peer", str(peer))
                (peer / "note.py").write_bytes(b"work of another session\n")
                with self.without_git(off):
                    self.resumed(p, run, "run", "--here")

    def test_resume_run_here_leaves_another_checkout_in_a_lost_worktree_out(self):
        for inside in (True, False):
            for held in ("**/note.py", ".claude/"):
                with self.subTest(inside=inside, held=held):
                    p, wt, run, _gate = self.held_work(held, inside=inside)
                    peer = wt.root / ".claude" / "worktrees" / "peer"
                    self.git(p.root, "worktree", "add", "-q", "-b", "peer", str(peer))
                    (peer / "note.py").write_bytes(b"work of another session\n")
                    (wt.root / ".git").unlink()
                    self.resumed(p, run, "run", "--here")

    def link(self, p: _Project, rel: str, target: str, folder: bool = True) -> None:
        """A symbolic link, or a junction where Windows refuses one and the target may be a folder. Else a skip."""
        place = p.root / rel
        place.parent.mkdir(parents=True, exist_ok=True)
        try:
            place.symlink_to(target)
        except (OSError, NotImplementedError) as exc:
            if os.name != "nt" or not folder:
                self.skipTest(f"cannot create a symlink here: {exc}")
            subprocess.run(["cmd", "/c", "mklink", "/J", str(place), str(self.tmp / target)], check=True,
                           capture_output=True)

    def test_resume_run_here_compares_a_held_link_by_its_target(self):
        for rel in ("src/link", "vendor/lib/link"):  # the second one lies in a nested repository
            with self.subTest(link=rel):
                p, wt, run, _gate = self.held_work(rel)
                if rel.startswith("vendor"):
                    self.nested(wt, "vendor/lib")
                folder = rel != "src/link"  # git prints no junction whose target is missing
                self.link(wt, rel, "gone", folder)
                self.held_back(p, wt, run, rel)
                self.link(p, rel, "elsewhere", folder)
                self.held_back(p, wt, run, rel)
                (p.root / rel).unlink()
                self.link(p, rel, "gone", folder)
                self.resumed(p, run, "run", "--here")

    def test_resume_run_here_reads_nothing_through_a_link_of_a_nested_repository(self):
        # On Windows, git lists the files behind a junction. Both targets hold the same file.
        for number, ignore in enumerate(("", "vendor/\n")):
            with self.subTest(ignore=ignore):
                p, wt, run, _gate = self.held_work("vendor/lib/link", ignore=ignore)
                for place, name in ((wt, f"there{number}"), (p, f"here{number}")):
                    (self.tmp / name).mkdir()
                    (self.tmp / name / "same.py").write_bytes(b"one\n")
                    self.nested(place, "vendor/lib")
                    self.link(place, "vendor/lib/link", str(self.tmp / name))
                self.held_back(p, wt, run, "vendor/lib/link")

    def test_resume_run_here_compares_a_held_link_of_an_ignored_nested_repository(self):
        p, wt, run, _gate = self.held_work("vendor/lib/link", ignore="vendor/\n")
        self.nested(wt, "vendor/lib")
        self.link(wt, "vendor/lib/link", "gone")  # git prints no junction whose target is missing
        self.held_back(p, wt, run, "vendor/lib/link")
        self.link(p, "vendor/lib/link", "gone")
        self.resumed(p, run, "run", "--here")

    def test_resume_run_here_tells_a_held_link_from_a_file_with_the_same_bytes(self):
        p, wt, run, _gate = self.held_work("src/link")
        self.link(wt, "src/link", "count.py", folder=False)
        data = (wt.root / "src/count.py").read_bytes()  # git can check it out with other line ends
        self.put(p, "src/link", data)
        self.assertEqual((wt.root / "src/link").read_bytes(), data)
        self.held_back(p, wt, run, "src/link")

    def test_resume_run_here_tells_a_link_to_a_folder_from_the_folder(self):
        p, wt, run, _gate = self.held_work("vendor/")
        for place in (p, wt):
            self.nested(place, "vendor/lib")
        (self.tmp / "away").mkdir()
        (self.tmp / "away/new.py").write_bytes(b"two\n")
        self.link(wt, "vendor/lib/sub", str(self.tmp / "away"))
        self.put(p, "vendor/lib/sub/new.py", b"two\n")
        self.held_back(p, wt, run, "vendor/lib/sub")

    def test_resume_run_here_leaves_the_run_files_of_a_held_folder_out(self):
        p, wt, run, _gate = self.held_work("planwise/")
        for folder in (self.LOOP_FILES, self.RUN_FILES, "planwise/Plans/Plan-Decisions"):
            self.put(wt, f"{folder}/note.txt", b"only there\n")
        self.resumed(p, run, "run", "--here")

    def test_resume_run_here_checks_no_held_work_of_this_checkout(self):
        _p, wt, run, _gate = self.held_work()
        self.put(wt, self.HELD_FILE, b"two\n")
        self.resumed(wt, run, "run", "--here")

    def test_resume_run_here_without_git_counts_each_held_path_as_uncommitted(self):
        p, wt, run, _gate = self.held_work("src/*.py", "docs/", "gone.md", files=(self.HELD_FILE, "gone.md"))
        self.put(wt, self.HELD_FILE, b"two\n")
        self.put(wt, "docs/note.md", b"new\n")
        self.commit(wt.root)
        (wt.root / "gone.md").unlink()
        self.put(p, "src/ours.py", b"only here\n")  # nobody can tell that the work deleted it
        refusal = auto_run.LoopExit(1, "git status could not start")
        with mock.patch.object(auto_run, "uncommitted_paths", side_effect=refusal):
            self.held_back(p, wt, run, "docs/note.md", "gone.md", self.HELD_FILE)
        self.put(p, self.HELD_FILE, b"two\n")
        self.put(p, "docs/note.md", b"new\n")
        (p.root / "gone.md").unlink()
        with mock.patch.object(auto_run, "uncommitted_paths", side_effect=refusal):
            self.resumed(p, run, "run", "--here")


# A commit of `main` from before a gate could hold a session. The scripts of that commit know no
# decision ledger, no outcome PARKED and no checkout on record.
OLD_SCRIPTS_COMMIT = "36af60de2e1f1b3065675042d429eab82364e30e"


class OldStateTests(_PantryBase):
    """The scripts of this tree go on with a state file and a plan tree that older scripts wrote.

    The old scripts come from the history of this repository and run as child processes, because
    their module names are in use here. A shallow clone lacks the commit. The scripts of this tree
    then stand in for them, with no ledger, so the tests still run.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        folder = Path(tempfile.mkdtemp(prefix="auto_run_old_"))
        cls.addClassCleanup(remove_tree, folder)
        repository = Path(__file__).resolve().parent.parent
        plugin = "plugins/planwise"
        try:
            found = subprocess.run(["git", "-C", str(repository), "archive", "--format=tar", OLD_SCRIPTS_COMMIT,
                                    f"{plugin}/scripts", f"{plugin}/templates"], capture_output=True, check=False)
            data = found.stdout if found.returncode == 0 else b""
        except OSError:  # no git on this machine
            data = b""
        if data:
            with tarfile.open(fileobj=io.BytesIO(data)) as archive:
                for member in archive.getmembers():
                    if member.isfile():
                        path = folder / member.name
                        path.parent.mkdir(parents=True, exist_ok=True)
                        path.write_bytes(archive.extractfile(member).read())
        cls.old_scripts = (folder if data else repository) / plugin / "scripts"
        print(f"old scripts: {'history' if data else 'current'}")

    def tearDown(self):
        self.assertEqual([path.as_posix() for path in self.tmp.rglob("Plan-Decisions")], [])
        super().tearDown()

    def old(self, p: _Project, script: str, *argv: str) -> tuple[list[str], str]:
        """Run an old script in the project: (output lines, last line)."""
        env = {**os.environ, "HOME": str(self.home), "USERPROFILE": str(self.home)}
        done = subprocess.run([sys.executable, "-B", str(self.old_scripts / script), *argv], cwd=p.root, env=env,
                              capture_output=True, text=True, encoding="utf-8", check=False)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        lines = done.stdout.strip().splitlines()
        return lines, lines[-1]

    def old_auto(self, p: _Project, *argv: str) -> dict:
        return json.loads(self.old(p, "auto_run.py", "--config", str(p.config_path), *argv)[1])

    def old_loop(self, p: _Project, *argv: str) -> dict:
        return json.loads(self.old(p, "backlog_loop.py", "--config", str(p.config_path), *argv)[1])

    def old_run(self, *calls: tuple[str, ...]) -> tuple[_Project, str]:
        """A two-session project whose run the old scripts created and drove through `calls`."""
        self.p.two_session_plan()
        run = self.old_auto(self.p, "--init", "--plan", PLAN_ARG)["run"]
        for call in calls:
            self.old_auto(self.p, *call, "--run", run)
        return self.p, run

    def test_old_state_after_init_enters_the_first_session(self):
        p, run = self.old_run()
        _lines, payload = self.enter(p, run)
        self.assertEqual((payload["session"], payload["attempt"], payload["resume"], payload["answers"]),
                         (S1, 1, False, []))

    def test_old_state_with_an_open_attempt_closes_it(self):
        p, run = self.old_run(("--enter",))
        self.assertEqual(self.enter(p, run)[1]["attempt"], 1)
        p.set_row(0, DONE)
        lines, _payload = self.closed(p, run, "COMPLETE")
        self.assertIn(p.next_line(1, 2), lines)
        self.assertEqual(self.enter(p, run)[1]["session"], S2)
        self.assertEqual(p.state(run)["counters"]["sessions_closed"], 1)

    def test_old_state_of_a_stopped_run_goes_on(self):
        p, run = self.old_run(("--enter",), ("--stop", "--reason", "critical-question"))
        stopped = p.state_path(run).read_bytes()
        lines, entered = self.enter(p, run)
        self.assertIn("resuming after stop critical-question", lines)
        self.assertEqual((entered["session"], entered["attempt"]), (S1, 1))
        p.state_path(run).write_bytes(stopped)
        code, lines, payload = p.auto("--resume", "--run", run)
        self.assertEqual((code, payload.get("resumed_from")), (0, "critical-question"), payload)
        self.assert_marker(lines, payload, "run")
        _lines, again = self.enter(p, run)
        self.assertEqual((again["session"], again["attempt"]), (S1, 1))

    def test_old_state_in_the_backlog_phase_goes_on_after_the_loop(self):
        p, run = self.old_run(("--enter",))
        p.file_item("003", S1)
        p.set_row(0, DONE)
        p.git_commit_all()
        payload = self.old_auto(p, "--boundary", "--run", run, "--outcome", "COMPLETE",
                                "--candidates-file", str(p.candidates("one")))
        self.assertEqual(payload["phase"], "backlog")
        loop = ("--run", payload["loop_run"])
        self.assertEqual(self.old_loop(p, "--next", *loop)["next"], "003")
        self.old_loop(p, "--mark", *loop, "--id", "003", "--outcome", "COMPLETE")
        self.old_loop(p, "--end", *loop)
        p.git_commit_all()
        lines, payload = self.enter(p, run)
        self.assertIn("item 003: loop outcome COMPLETE", lines)
        self.assertEqual(payload["session"], S2)
        self.assertEqual(p.state(run)["counters"], {"sessions_closed": 1, "items_filed": 1, "items_closed": 1})

    def old_backlog_phase(self, p: _Project, repository: Path, *dirty: str) -> str:
        """The old scripts close the first session and end its loop, while the `dirty` files are uncommitted."""
        p.two_session_plan()
        self.commit(repository)
        run = self.old_auto(p, "--init", "--plan", PLAN_ARG)["run"]
        self.old_auto(p, "--enter", "--run", run)
        for name in dirty:
            (p.root / name).write_text("from before the loop\n", encoding="utf-8")
        p.file_item("003", S1)
        p.set_row(0, DONE)
        keep = [(p.root / name).relative_to(repository).as_posix() for name in dirty]
        self.commit(repository, *keep)
        loop_id = self.old_auto(p, "--boundary", "--run", run, "--outcome", "COMPLETE",
                                "--candidates-file", str(p.candidates("one")))["loop_run"]
        self.assertGreaterEqual(len(p.state(run)["git_baseline"]), len(dirty))
        self.old_loop(p, "--next", "--run", loop_id)
        self.old_loop(p, "--mark", "--run", loop_id, "--id", "003", "--outcome", "COMPLETE")
        self.old_loop(p, "--end", "--run", loop_id)
        self.commit(repository, *keep)
        return run

    def assert_only_new_paths_count(self, p: _Project, run: str) -> None:
        """A file from before the loop is no change, and a new file still is one."""
        new = p.root / "new.txt"
        new.write_text("new\n", encoding="utf-8")
        code, _lines, payload = p.auto("--enter", "--run", run)
        self.assertEqual((code, [Path(path).name for path in payload.get("paths", [])]), (4, ["new.txt"]), payload)
        new.unlink()
        self.assertEqual(self.enter(p, run)[1]["session"], S2)

    def test_old_state_baseline_of_a_subfolder_project_goes_on(self):
        p, repository = self.subfolder_project()
        self.assert_only_new_paths_count(p, self.old_backlog_phase(p, repository, "notes.txt"))

    def test_old_state_baseline_with_a_non_ascii_name_goes_on(self):
        self.assert_only_new_paths_count(self.p, self.old_backlog_phase(self.p, self.p.root, "caf\u00e9.txt"))
        with self.subTest(project="in a subfolder"):
            p, repository = self.subfolder_project()
            self.assert_only_new_paths_count(p, self.old_backlog_phase(p, repository, "caf\u00e9.txt"))

    def test_old_state_and_plan_tree_give_the_same_sessions(self):
        p = self.p
        p.write_config(LAND_KEY_OFF + RECOMMEND)
        spec = p.inputs / "spec.json"
        spec.write_text(json.dumps(self.pantry_spec()), encoding="utf-8")
        self.old(p, "scaffold_plan.py", "render", "--spec", str(spec), "--out", "planwise/Plans/Pantry",
                 "--config", str(p.config_path))
        run = self.old_auto(p, "--init", "--plan", PANTRY_ARG)["run"]
        created = p.state_path(run).read_bytes()
        by_old = self.old_auto(p, "--enter", "--run", run)
        p.state_path(run).write_bytes(created)
        _lines, by_new = self.enter(p, run)
        self.assertEqual((by_new["session"], by_new["orchestration"]), (by_old["session"], by_old["orchestration"]))
        self.assertEqual(by_new["session"], P1)
        self.finish_session(p, P1)
        _lines, payload = self.closed(p, run, "COMPLETE")
        self.assertIn(P2, payload["next"])
        self.assertEqual(self.enter(p, run)[1]["session"], P2)


# What the handler text asks for when the boundary of session one stops after its close was counted:
# {its outcome: (the session and the attempt that the next --enter opens, sessions_closed, incomplete of session one)}.
# The close stands. A COMPLETE session stays closed, and the run opens an INCOMPLETE one again, as a PARKED one whose gate has its answer.
BEHIND_A_STOP = {"COMPLETE": (P2, 1, 1, 0), "INCOMPLETE": (P1, 2, 0, 1), "PARKED": (P1, 2, 0, 0)}
# What the close of that next session adds: {the outcome: (sessions_closed, its incomplete)}. A PARKED close and a checkpoint add nothing.
ADDS = {"COMPLETE": (1, 0), "INCOMPLETE": (0, 1), "PARKED": (0, 0), "CHECKPOINT": (0, 0)}
# A failed loop start leaves the attempt open and allows the retry itself. The same outcome adds nothing more,
# another one takes the first count back, and a checkpoint is no close:
# {(the first outcome, the one of the retry): (sessions_closed, incomplete)}.
BEHIND_A_LOOP_START = {
    ("COMPLETE", "COMPLETE"): (1, 0), ("COMPLETE", "INCOMPLETE"): (0, 1), ("COMPLETE", "PARKED"): (0, 0), ("COMPLETE", "CHECKPOINT"): (1, 0),
    ("INCOMPLETE", "COMPLETE"): (1, 0), ("INCOMPLETE", "INCOMPLETE"): (0, 1), ("INCOMPLETE", "PARKED"): (0, 0), ("INCOMPLETE", "CHECKPOINT"): (0, 1),
    ("PARKED", "COMPLETE"): (1, 0), ("PARKED", "INCOMPLETE"): (0, 1), ("PARKED", "PARKED"): (0, 0), ("PARKED", "CHECKPOINT"): (0, 0),
}


class DoubleFolderTests(_PantryBase):
    """A renamed session leaves its old folder behind. A person has to clear this state, so the run stops."""

    def old_folder(self, number: int = 1, typed: bool = True) -> tuple[Path, Path]:
        """The folder of a session, and the old one, which stands last by name."""
        first = self.p.orch(1, number).parent
        if typed:
            (first / f"DEM-S01-{number:02d}-Fields.json").write_text("{}", encoding="utf-8")
        return first, Path(shutil.copytree(first, first.with_name(f"Session-{number:02d}-Zebra")))

    def assert_names(self, text: str, places: tuple[Path, Path]):
        for place in places:
            self.assertIn(str(place.resolve()), text)

    def test_init_creates_no_run(self):
        self.p.two_session_plan()
        places = self.old_folder()
        code, lines, payload = self.p.auto("--init", "--plan", PLAN_ARG)
        self.assertEqual((code, payload["refusal"], self.p.run_files()), (1, auto_run.STOP_PLAN_AWAITING_USER, []))
        self.assert_names(lines[0], places)
        shutil.rmtree(places[1])
        self.assertIn(self.p.next_line(1, 1), self.p.auto("--init", "--plan", PLAN_ARG)[1])

    def test_enter_stops_and_goes_on_without_the_old_folder(self):
        for number in (1, 2):  # the next session, and a later one
            with self.subTest(number=number):
                self.p = self.new_project()
                self.p.two_session_plan()
                run = self.init(self.p)
                places = self.old_folder(number)
                result = self.p.auto("--enter", "--run", run)
                self.assert_stopped(self.p, run, result, auto_run.STOP_PLAN_AWAITING_USER, "enter")
                self.assert_names(result[1][0], places)
                shutil.rmtree(places[1])
                code, lines, _payload = self.p.auto("--enter", "--run", run)
                self.assertEqual(code, 0)
                self.assertTrue(any("Session-01-Work1" in line for line in lines), lines)

    def test_a_resume_of_an_open_attempt_stops_too(self):
        self.p.two_session_plan()
        run = self.start(self.p)
        self.assertEqual(self.p.auto("--stop", "--run", run, "--reason", auto_run.STOP_OTHER, "--detail", "x")[0], 0)
        places = self.old_folder()
        result = self.p.auto("--enter", "--run", run)
        self.assert_stopped(self.p, run, result, auto_run.STOP_PLAN_AWAITING_USER, "enter")
        shutil.rmtree(places[1])
        self.assertEqual(self.p.auto("--enter", "--run", run)[2]["attempt"], 1)

    def pantry_double(self, p: _Project, session: str) -> Path:
        """An old folder beside the one of a session of the plan `Pantry`."""
        folder = self.pantry_file(p, f"{session}-Orchestration.md").parent
        (folder / f"{session}-Fields.json").write_text("{}", encoding="utf-8")
        return Path(shutil.copytree(folder, folder.with_name(f"Session-{session[-2:]}-Zebra")))

    def counters(self, p: _Project, run: str, session: str = P1) -> tuple[int, int]:
        state = p.state(run)
        return state["counters"]["sessions_closed"], state["sessions"][session]["incomplete"]

    def block(self, p: _Project, how: str, first: str):
        """Block the boundary of session one behind its counters: (the stop, a call that clears the cause)."""
        following = P1 if first == "INCOMPLETE" else P2
        if how == "awaiting":
            self.plan_status(p, "AWAITING_USER_REVIEW")
            return auto_run.STOP_PLAN_AWAITING_USER, lambda: self.plan_status(p, "READY_TO_EXECUTE", "AWAITING_USER_REVIEW")
        if how == "unscaffolded":
            orchestration, aside = self.pantry_file(p, f"{following}-Orchestration.md"), p.inputs / "aside.md"
            orchestration.replace(aside)
            # A session with no Orchestration stands after every earlier one, so the gate of a PARKED close holds it too.
            return auto_run.STOP_PARKED_GATES if first == "PARKED" else auto_run.STOP_NEXT_UNSCAFFOLDED, lambda: aside.replace(orchestration)
        gates = [self.park(p, session) for session in ((P2,) if first != "INCOMPLETE" else (P1, P2))]
        return auto_run.STOP_PARKED_GATES, lambda: [self.answer(p, gate) for gate in gates]

    def behind_a_stop(self, how: str, first: str, second: str, with_checkpoint: bool) -> None:
        p = self.pantry(self.new_project())
        run = self.start_pantry(p)
        gate = self.park(p, P1) if first == "PARKED" else None
        if first == "COMPLETE":
            self.finish_session(p, P1)
        literal, clear = self.block(p, how, first)
        state = self.assert_stopped(p, run, self.close(p, run, first), literal, "boundary")
        self.assertEqual([row["event"] for row in state["history"][-2:]], ["boundary", "stop:boundary"])
        session, attempt, closed, incomplete = BEHIND_A_STOP[first]
        self.assertEqual(self.counters(p, run), (closed, incomplete))
        before = p.state_path(run).read_bytes()
        code, lines, _payload = self.close(p, run, second)  # the attempt is closed, so nothing counts it again
        self.assertEqual((code, lines), (1, ["--boundary needs an entered session in phase run: run --enter first"]))
        self.assertEqual(p.state_path(run).read_bytes(), before)
        clear()
        if gate:
            self.answer(p, gate)
        _lines, payload = self.enter(p, run)
        self.assertEqual((payload["session"], payload["attempt"]), (session, attempt))
        if with_checkpoint:
            self.closed(p, run, "CHECKPOINT")
            _lines, payload = self.enter(p, run)
            self.assertEqual((payload["session"], payload["attempt"]), (session, attempt))
        self.assertEqual(self.counters(p, run), (closed, incomplete))
        if second == "PARKED":
            self.park(p, session)
        elif second == "COMPLETE":
            self.finish_session(p, session)
        adds_closed, adds_incomplete = ADDS[second]
        found = self.close(p, run, second)
        count = (incomplete if session == P1 else 0) + adds_incomplete
        self.assertEqual(self.counters(p, run, session), (closed + adds_closed, count))
        stop = {(P1, "INCOMPLETE", 2): auto_run.STOP_INCOMPLETE_TWICE, (P2, "PARKED", 0): auto_run.STOP_PARKED_GATES}.get((session, second, count))
        if stop:
            self.assert_stopped(p, run, found, stop, "boundary")
        else:
            self.assertEqual(found[0], 0, found[1])

    def test_each_pair_of_outcomes_behind_a_stop_counts_as_the_handler_says(self):
        for how in ("awaiting", "unscaffolded", "parked"):
            for first in BEHIND_A_STOP:
                for second in ADDS:
                    with self.subTest(how=how, first=first, second=second):
                        self.behind_a_stop(how, first, second, with_checkpoint=False)

    def test_a_checkpoint_between_two_closes_keeps_the_count(self):
        for first in BEHIND_A_STOP:
            for second in ADDS:
                with self.subTest(first=first, second=second):
                    self.behind_a_stop("awaiting", first, second, with_checkpoint=True)

    def test_a_double_folder_beside_a_gate_stops_the_boundary_before_it_counts(self):
        """Nobody can tell what the gates hold, so nothing is counted, filed or written. The attempt stays open."""
        for outcome in ("COMPLETE", "INCOMPLETE", "PARKED"):
            with self.subTest(outcome=outcome):
                p = self.pantry(self.new_project())
                run = self.start_pantry(p)
                self.park(p, P1 if outcome == "PARKED" else P2)
                if outcome == "COMPLETE":
                    self.finish_session(p, P1)
                old = self.pantry_double(p, P2)
                state = self.assert_stopped(p, run, self.close(p, run, outcome), auto_run.STOP_PLAN_AWAITING_USER, "boundary")
                self.assertNotIn("boundary", [row["event"] for row in state["history"]])
                self.assertEqual(self.counters(p, run), (0, 0))
                self.assert_stopped(p, run, p.auto("--enter", "--run", run), auto_run.STOP_PLAN_AWAITING_USER, "enter")
                shutil.rmtree(old)
                self.assertEqual(self.enter(p, run)[1]["attempt"], 1)
                code, _lines, payload = self.close(p, run, outcome)
                self.assertEqual((code, payload.get("stop")), (1, auto_run.STOP_PARKED_GATES) if outcome == "COMPLETE" else (0, None))
                self.assertEqual(self.counters(p, run), ADDS[outcome])

    def test_a_double_folder_without_a_ledger_stops_the_boundary_before_it_counts(self):
        for outcome in ("COMPLETE", "INCOMPLETE"):
            with self.subTest(outcome=outcome):
                p = self.pantry(self.new_project())
                run = self.start_pantry(p)
                if outcome == "COMPLETE":
                    self.finish_session(p, P1)
                old = self.pantry_double(p, P2)
                state = self.assert_stopped(p, run, self.close(p, run, outcome), auto_run.STOP_PLAN_AWAITING_USER, "boundary")
                self.assertNotIn("boundary", [row["event"] for row in state["history"]])
                self.assertEqual(self.counters(p, run), (0, 0))
                shutil.rmtree(old)
                self.assertEqual(self.enter(p, run)[1]["attempt"], 1)
                self.closed(p, run, outcome)
                self.assertEqual(self.counters(p, run), ADDS[outcome])

    def test_a_locked_task_file_stops_nothing(self):
        """--init, --enter, --boundary and the ledger writer go on, each with a lock on one task file."""
        p = self.pantry()
        folder = self.pantry_file(p, f"{P1}-Orchestration.md").parent
        (folder / f"{P1}-Fields.json").write_text("{}", encoding="utf-8")
        task = next(folder.glob(f"{P1}-01-*.md"))
        real, sim = Path.read_text, self.enterContext(simulated_errors())

        def locked(path, *args, **kwargs):
            if path.name == task.name:
                raise sim.error(PermissionError("locked"))
            return real(path, *args, **kwargs)

        with mock.patch.object(Path, "read_text", locked):
            run = self.start_pantry(p)
            self.closed(p, run, "INCOMPLETE")
            self.park(p, P2)
            self.assertEqual(self.enter(p, run)[1]["session"], P1)

    def test_an_old_folder_in_a_half_stops_no_run_of_the_plan_folder(self):
        p = self.pantry()
        folder = self.pantry_file(p, f"{P1}-Orchestration.md").parent
        (folder / f"{P1}-Fields.json").write_text("{}", encoding="utf-8")
        half = folder.parent.parent / "Meta-PNT" / folder.parent.name
        for name in (folder.name, "Session-01-Zebra"):
            shutil.copytree(folder, half / name)
        run = self.start_pantry(p)
        self.finish_session(p, P1)
        self.assertIn(P2, self.closed(p, run, "COMPLETE")[1]["next"])

    def test_a_parked_close_without_a_ledger_stops_too(self):
        p = self.pantry()
        run = self.start_pantry(p)
        old = self.pantry_double(p, P2)
        self.assert_stopped(p, run, self.close(p, run, "PARKED"), auto_run.STOP_PLAN_AWAITING_USER, "boundary")
        self.assertEqual(self.counters(p, run), (0, 0))
        shutil.rmtree(old)
        self.assertEqual(self.enter(p, run)[1]["attempt"], 1)
        self.assertEqual(self.close(p, run, "PARKED")[2]["refusal"], "parked-work-can-run")

    def test_init_and_resume_refuse_beside_a_gate_and_write_nothing(self):
        p = self.pantry()
        gate = self.park(p, P1)
        old = self.pantry_double(p, P2)
        code, lines, payload = p.auto("--init", "--plan", PANTRY_ARG)
        self.assertEqual((code, payload["refusal"], p.run_files()), (1, auto_run.STOP_PLAN_AWAITING_USER, []), lines)
        shutil.rmtree(old)
        run = self.init_pantry(p)
        other = self.park(p, P2)
        self.assert_stopped(p, run, p.auto("--enter", "--run", run), auto_run.STOP_PARKED_GATES, "enter")
        shutil.copytree(old.with_name(self.pantry_file(p, f"{P2}-Orchestration.md").parent.name), old)
        before = p.state_path(run).read_bytes()
        code, lines, payload = p.auto("--resume", "--run", run)
        self.assertEqual((code, payload["refusal"], payload["run"]), (1, auto_run.STOP_PLAN_AWAITING_USER, run), lines)
        self.assertEqual(p.state_path(run).read_bytes(), before)
        shutil.rmtree(old)
        for one in (gate, other):
            self.answer(p, one)
        self.assertEqual(p.auto("--resume", "--run", run)[0], 0)
        self.assertEqual(self.enter(p, run)[1]["session"], P1)

    def test_the_ledger_writer_names_both_folders_and_keeps_the_ledger(self):
        p = self.pantry()
        gate = self.park(p, P1)
        old, record = self.pantry_double(p, P2), p.inputs / "gate.json"
        before = self.ledger(p).read_bytes()
        for argv in (("park", "--plan", "Pantry", "--record-file", str(record)), ("runnable", "--plan", "Pantry", "--session", P1)):
            code, lines, payload = _run_main(plan_decisions, ["--config", str(p.config_path), *argv])
            self.assertEqual((code, len(lines), lines[0]), (1, 1, payload["error"]), argv)
            self.assertTrue(str(old.resolve()) in lines[0] and "no command works beside both" in lines[0], lines)
            self.assertEqual(self.ledger(p).read_bytes(), before)
        self.answer(p, gate)  # an answer needs no plan
        shutil.rmtree(old)
        self.assertEqual(self.decide(p, "runnable", "--plan", "Pantry", "--session", P1)["runnable"], ["PNT-S01-01-01"])

    def test_an_overturned_decision_is_listed_beside_a_double_folder(self):
        p = self.pantry()
        decision = self.assume(p, used_by=["PNT-S01-02-01"])
        old = self.pantry_double(p, P2)
        self.answer(p, decision, "--letter", "A")
        for folder_stands in (True, False):
            [entry] = self.decide(p, "list", "--plan", "Pantry")["questions"]
            self.assertEqual(any("no command works beside both" in row["reason"] for row in entry["affected_unread"]), folder_stands, entry)
            shutil.rmtree(old, ignore_errors=True)

    def test_each_pair_of_outcomes_behind_a_stop_that_keeps_the_attempt(self):
        """A failed loop start has counted the close. A count that does not match and a Master Plan that is gone have not."""
        stops = {"loop": auto_run.STOP_LOOP_START_FAILED, "count": auto_run.STOP_COUNT_MISMATCH, "no master": auto_run.STOP_MASTER_PLAN_MISSING}
        for how, literal in stops.items():
            for (first, second), behind in BEHIND_A_LOOP_START.items():
                for with_enter in (True, False) if literal in auto_run.BOUNDARY_RETRY_STOPS else (True,):
                    with self.subTest(how=how, first=first, second=second, with_enter=with_enter):
                        p = self.pantry(self.new_project())
                        run = self.start_pantry(p)
                        self.park(p, P1)  # so that PARKED is allowed
                        p.file_item("003", P1)
                        right = ("--candidates-file", str(p.candidates("one")))
                        master, aside = self.pantry_file(p, "PNT-Master-Plan.md"), p.inputs / "aside.md"
                        if how == "loop":
                            p.index_path.unlink()
                        elif how == "no master":
                            master.replace(aside)
                        self.assert_stopped(p, run, self.close(p, run, first, *(() if how == "count" else right)), literal, "boundary")
                        self.assertEqual(self.counters(p, run), ADDS[first] if how == "loop" else (0, 0))
                        p.write_index()
                        if how == "no master":
                            aside.replace(master)
                        if with_enter:
                            self.assertEqual(self.enter(p, run)[1]["attempt"], 1)
                        self.closed(p, run, second, *right)
                        self.assertEqual(self.counters(p, run), behind if how == "loop" else ADDS[second])

    def test_a_complete_close_counts_once_while_the_cause_stands(self):
        p = self.pantry()
        run = self.start_pantry(p)
        self.finish_session(p, P1)
        literal, clear = self.block(p, "awaiting", "COMPLETE")
        self.assert_stopped(p, run, self.close(p, run, "COMPLETE"), literal, "boundary")
        for _time in range(2):
            self.assert_stopped(p, run, p.auto("--enter", "--run", run), literal, "enter")
            self.assertEqual(self.counters(p, run), (1, 0))
        clear()
        self.assertEqual(self.enter(p, run)[1]["session"], P2)
        self.assertEqual(self.counters(p, run), (1, 0))

    def test_each_further_incomplete_attempt_stops_and_counts(self):
        p = self.pantry()
        run = self.start_pantry(p)
        self.closed(p, run, "INCOMPLETE")
        self.enter(p, run)
        for count in (2, 3):
            self.assert_stopped(p, run, self.close(p, run, "INCOMPLETE"), auto_run.STOP_INCOMPLETE_TWICE, "boundary")
            self.assertEqual(self.counters(p, run), (0, count))
            self.assertEqual(self.enter(p, run)[1]["attempt"], 2)
        self.closed(p, run, "COMPLETE")
        self.assertEqual(self.counters(p, run), (1, 3))

    def test_an_older_stop_row_of_the_master_status_keeps_its_meaning(self):
        """An older script wrote no closing row in front of this stop. Its attempt is open, and the next boundary counts the close again."""
        p = self.pantry()
        run = self.start_pantry(p)
        literal, clear = self.block(p, "awaiting", "INCOMPLETE")
        state = self.assert_stopped(p, run, self.close(p, run, "INCOMPLETE"), literal, "boundary")
        clear()
        del state["history"][-2]
        p.state_path(run).write_text(json.dumps(state), encoding="utf-8")
        self.assertEqual(self.enter(p, run)[1]["attempt"], 1)
        self.assert_stopped(p, run, self.close(p, run, "INCOMPLETE"), auto_run.STOP_INCOMPLETE_TWICE, "boundary")

    def test_a_plan_without_a_fields_copy_runs_as_before(self):
        self.p.two_session_plan()
        self.old_folder(typed=False)
        run = self.start(self.p)
        self.assertIn("Session-01-Zebra", self.p.state(run)["current"]["orchestration"])


if __name__ == "__main__":
    unittest.main()
