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
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import auto_run
import backlog_loop
import backlog_questions
import config_loader
import plan_build
from item_frontmatter import read_item_frontmatter
from item_shape import compute_item_shape
from simulated_error import simulated_errors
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
        """The review names what an open item will do. No fix of that item failed."""
        import release_review

        row = release_review._Row(["3", "need", "MISSING", "-", "-", "a gap"], 3)
        text = "\n".join(release_review._candidate_lines([row], ["", "", "need"], release_review._Places({}, {}), 8, S1))
        label = text.split("- label: ")[1].splitlines()[0]
        for name, expected in ((label, 0), ("the-release-review-gap", 1)):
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

    def test_assume_answers_only_the_blocks_that_name_a_letter(self):
        run, item = self.prepare("  auto_run_questions: assume\n", questions=("A. keep", "no letter here"))
        code, _lines, payload = self.boundary(run)
        self.assertEqual(code, 0, payload)
        self.assertEqual(payload["assumed"], {"003": ["Q1"]})
        self.assertIn("003", payload["not_assumed"])
        text = item.read_text(encoding="utf-8")
        self.assertEqual(len([line for line in text.splitlines() if line.startswith("Answer: ")]), 1, text)
        self.assertEqual(compute_item_shape(read_item_frontmatter(item))["open_questions"], "unanswered")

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
                dirty = auto_run.new_dirty_paths(loaded, {"git_baseline": {}})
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
        dirty = auto_run.new_dirty_paths(config, state)
        skipped = auto_run.cap_edit_path(config, state, self.p.runs_dir / "run.json", dirty)
        return [rel for rel in dirty if rel != skipped]

    def test_a_changed_cap_in_a_checkout_that_does_not_hold_the_run_is_listed(self):
        self.p.write_config(LAND_KEY_OFF)
        self.p.git_commit_all()
        config = config_loader.load_config(config_path=self.p.config_path)
        state = {"git_baseline": auto_run.dirty_baseline(config), "config_baseline": auto_run.config_digest(config)}
        self.p.write_config(LAND_KEY_OFF + "  auto_run_max_sessions: 30\n")
        dirty = auto_run.new_dirty_paths(config, state)
        self.assertEqual(dirty, ["planwise/config.yaml"])
        elsewhere = self.tmp / "main" / "planwise" / "Plans" / "Plan-Runs" / "run.json"
        self.assertIsNone(auto_run.cap_edit_path(config, state, elsewhere, dirty))
        self.assertEqual(self.listed(config, state), [])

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


# What the handler text asks for when a boundary follows one that stopped behind its counters:
# {(the first outcome, the next one): (sessions_closed, incomplete, whether the run stops as INCOMPLETE twice)}.
# A COMPLETE close counts once, a changed outcome takes the first count back, and a checkpoint counts nothing.
BEHIND_A_STOP = {
    ("COMPLETE", "COMPLETE"): (1, 0, False), ("COMPLETE", "INCOMPLETE"): (0, 1, False), ("COMPLETE", "CHECKPOINT"): (1, 0, False),
    ("INCOMPLETE", "COMPLETE"): (1, 0, False), ("INCOMPLETE", "INCOMPLETE"): (0, 2, True), ("INCOMPLETE", "CHECKPOINT"): (0, 1, False),
}
# A failed loop start allows the retry itself, so the same outcome counts nothing more, with and without --enter.
BEHIND_A_LOOP_START = {**BEHIND_A_STOP, ("INCOMPLETE", "INCOMPLETE"): (0, 1, False)}
# A stop before the counters leaves the first close uncounted, and a checkpoint stops nowhere.
UNCOUNTED = {"COMPLETE": (1, 0, False), "INCOMPLETE": (0, 1, False), "CHECKPOINT": (0, 0, False)}


class DoubleFolderTests(_AutoRunBase):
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

    def blocked_boundary(self, how: str):
        """(a call that blocks the next boundary behind its counters, one that clears it, the stop)."""
        later = self.p.orch(1, 2)
        old = later.parent.with_name("Session-02-Zebra")
        master = self.p.plan_dir / "DEM-Master-Plan.md"
        return {
            "double": (lambda: self.old_folder(2), lambda: shutil.rmtree(old), auto_run.STOP_PLAN_AWAITING_USER),
            "awaiting": (lambda: self.p.master(status="IN_PROGRESS \u2014 awaiting the user"), lambda: self.p.master(status="IN_PROGRESS"), auto_run.STOP_PLAN_AWAITING_USER),
            "unscaffolded": (lambda: (self.p.set_row(0, "\u2705 COMPLETE"), later.unlink()), lambda: self.p.orch(1, 2), auto_run.STOP_NEXT_UNSCAFFOLDED),
            "no master": (lambda: master.rename(master.with_suffix(".away")), lambda: master.with_suffix(".away").rename(master), auto_run.STOP_MASTER_PLAN_MISSING),
        }[how]

    def next_boundary(self, run: str, outcome: str, expected: tuple[int, int, bool], *extra: str):
        code, lines, payload = self.p.auto("--boundary", "--run", run, f"--outcome={outcome}", *extra)
        state = self.p.state(run)
        self.assertEqual((state["counters"]["sessions_closed"], state["sessions"][S1]["incomplete"], payload.get("stop") == auto_run.STOP_INCOMPLETE_TWICE), expected, lines)
        self.assertEqual(code, 1 if expected[2] else 0, lines)

    def test_each_pair_of_outcomes_behind_a_stop_counts_as_the_handler_says(self):
        for how in ("double", "awaiting", "unscaffolded", "no master"):
            for (first, second), expected in BEHIND_A_STOP.items():
                with self.subTest(how=how, first=first, second=second):
                    self.p = self.new_project()
                    self.p.two_session_plan()
                    run = self.start(self.p)
                    block, clear, literal = self.blocked_boundary(how)
                    block()
                    result = self.p.auto("--boundary", "--run", run, f"--outcome={first}")
                    self.assert_stopped(self.p, run, result, literal, "boundary")
                    self.assertTrue(result[2]["error"].endswith(f" (counted {first})"))
                    clear()
                    self.assertEqual(self.p.auto("--boundary", "--run", run, f"--outcome={second}")[1][0], "--boundary needs an entered session in phase run: run --enter first")
                    self.assertEqual(self.p.auto("--enter", "--run", run)[2]["attempt"], 1)
                    self.next_boundary(run, second, expected)

    def test_each_pair_of_outcomes_behind_a_failed_loop_start_or_an_uncounted_stop(self):
        for how, literal in (("loop", auto_run.STOP_LOOP_START_FAILED), ("count", auto_run.STOP_COUNT_MISMATCH)):
            for (first, second), behind in BEHIND_A_LOOP_START.items():
                for with_enter in (False, True):
                    with self.subTest(how=how, first=first, second=second, with_enter=with_enter):
                        self.p = p = self.new_project()
                        p.two_session_plan()
                        run = self.start(p)
                        p.file_item("003", S1)
                        right = ("--candidates-file", str(p.candidates("one")))
                        if how == "loop":
                            p.index_path.unlink()
                        self.assert_stopped(p, run, p.auto("--boundary", "--run", run, f"--outcome={first}", *(right if how == "loop" else ())), literal, "boundary")
                        p.write_index()
                        if with_enter:
                            self.assertEqual(p.auto("--enter", "--run", run)[0], 0)
                        self.next_boundary(run, second, behind if how == "loop" else UNCOUNTED[second], *right)

    def test_a_checkpoint_between_two_closes_keeps_the_count(self):
        """A checkpoint raises no stop, so the session goes on, and its next close counts as the one behind the stop."""
        for second in ("COMPLETE", "INCOMPLETE", "CHECKPOINT"):
            for first in (None, "COMPLETE", "INCOMPLETE"):
                with self.subTest(first=first, second=second):
                    self.p = self.new_project()
                    self.p.two_session_plan()
                    run = self.start(self.p)
                    if first:
                        block, clear, _literal = self.blocked_boundary("awaiting")
                        block()
                        self.assertEqual(self.p.auto("--boundary", "--run", run, f"--outcome={first}")[0], 1)
                        clear()
                        self.assertEqual(self.p.auto("--enter", "--run", run)[0], 0)
                    self.assertEqual(self.p.auto("--boundary", "--run", run, "--outcome=CHECKPOINT")[0], 0)
                    self.assertEqual(self.p.auto("--enter", "--run", run)[0], 0)
                    self.next_boundary(run, second, BEHIND_A_STOP[first, second] if first else UNCOUNTED[second])

    def test_a_complete_close_counts_once_behind_two_stops(self):
        self.p.two_session_plan()
        run = self.start(self.p)
        block, clear, _literal = self.blocked_boundary("awaiting")
        for _time in range(2):
            block()
            self.assertEqual(self.p.auto("--boundary", "--run", run, "--outcome=COMPLETE")[0], 1)
            clear()
            self.assertEqual(self.p.auto("--enter", "--run", run)[0], 0)
        self.next_boundary(run, "COMPLETE", (1, 0, False))

    def test_each_further_incomplete_attempt_stops_and_counts(self):
        self.p.two_session_plan()
        run = self.start(self.p)
        self.assertEqual(self.p.auto("--boundary", "--run", run, "--outcome=INCOMPLETE")[0], 0)
        self.assertEqual(self.p.auto("--enter", "--run", run)[0], 0)
        for count in (2, 3):
            self.next_boundary(run, "INCOMPLETE", (0, count, True))
            self.assertEqual(self.p.auto("--enter", "--run", run)[0], 0)
        self.next_boundary(run, "COMPLETE", (1, 2, False))

    def test_an_older_stop_row_of_the_master_status_keeps_its_meaning(self):
        """An older script named no outcome in this row, and the next boundary counted the close again."""
        self.p.two_session_plan()
        run = self.start(self.p)
        block, clear, _literal = self.blocked_boundary("awaiting")
        block()
        self.assertEqual(self.p.auto("--boundary", "--run", run, "--outcome=COMPLETE")[0], 1)
        clear()
        state = self.p.state(run)
        for row in state["history"]:
            row["detail"] = re.sub(r" \(counted [A-Z]+\)\Z", "", row["detail"])
        self.p.state_path(run).write_text(json.dumps(state), encoding="utf-8")
        self.assertEqual(self.p.auto("--enter", "--run", run)[0], 0)
        self.assertEqual(self.p.auto("--boundary", "--run", run, "--outcome=COMPLETE")[0], 0)
        self.assertEqual(self.p.state(run)["counters"]["sessions_closed"], 2)

    def test_a_plan_without_a_fields_copy_runs_as_before(self):
        self.p.two_session_plan()
        self.old_folder(typed=False)
        run = self.start(self.p)
        self.assertIn("Session-01-Zebra", self.p.state(run)["current"]["orchestration"])


if __name__ == "__main__":
    unittest.main()
