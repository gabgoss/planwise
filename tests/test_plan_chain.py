"""Tests for scripts/plan_chain.py, the state writer of an unattended plan chain.

Each test builds a throwaway project in a temp folder: a config.yaml, and a
plan registered by the real `plan_build.py register` child, whose stub Master
Plan is then replaced by a READY_TO_EXECUTE plan with two Orchestration files
(the shape `build` leaves). The tests drive `plan_chain.main()` with an
injected argv, as tests/test_auto_run.py drives `auto_run.main()`, and read
every state change back from the chain file on disk.

The hand-off cases run a real `auto_run.py --init` child. `HOME`, `USERPROFILE`
and `Path.home()` point at a temp folder, so no test reads a real settings file.

Run with:  python -m pytest tests/test_plan_chain.py -q
"""

import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from collections.abc import Callable, Iterator
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import auto_run
import plan_chain
import plan_decisions
import plan_dependencies
import scaffold_plan
from simulated_error import simulated_errors

CONFIG_YAML = """project:
  name: "PlanChainFixtureProject"
  planwise_root: planwise
  plans_dir: Plans
  backlog_dir: Backlog
context:
  plan_auto_run: {run}
  skip_review: {skip}
  token_saver_session_checkpoint:
    window: 150000
"""

TABLE_HEAD = (
    "## Session Completion Tracking\n\n"
    "| Sprint | Session | Status | Summary File | Completed |\n"
    "|--------|---------|--------|--------------|-----------|\n"
)
NOT_STARTED = "⏳ NOT STARTED"
DONE = "✅ COMPLETE"
MARKER_RE = re.compile(
    r"^PLANWISE PLAN CHAIN: run=(?P<run>\S+) seq=(?P<seq>\d+) stage=(?P<stage>[a-z]+) state=(?P<state>\S+)$"
)
# The literals that stop a chain with no --parked. The fifth one, `parked-gates`, needs the flag.
# A session BLOCKED or PARTIAL after one re-dispatch, and a refused hand-off, both stop with `other`.
DESIGN_STOP_LITERALS = ("build-failed", "critical-question", "review-needs-user", "other")
# The child's lines when the user settings lack the deny key, copied from a real auto_run.py --init run.
DENY_KEY_WARNING_RE = re.compile(r"^WARNING: \S+settings\.json does not set permissions\.denyInsteadOfPrompting to true")
PROMPTS_DENIED_NOTE_RE = re.compile(
    r"^NOTE: \S+settings\.json does not set the deny-prompts key, and the handler reports no plan-mode tools\.")


def _run_main(argv: list[str]) -> tuple[int, list[str], dict]:
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = plan_chain.main(argv)
    text = out.getvalue().strip().splitlines()
    return code, text[:-1], json.loads(text[-1])


class _ChainBase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="plan_chain_test_"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.home = self.tmp / "home"
        self.home.mkdir()
        env = mock.patch.dict(os.environ, {"HOME": str(self.home), "USERPROFILE": str(self.home)})
        env.start()
        self.addCleanup(env.stop)
        home = mock.patch.object(Path, "home", return_value=self.home)
        home.start()
        self.addCleanup(home.stop)
        self.root = self.tmp / "project"
        self.planwise_dir = self.root / "planwise"
        self.plans_dir = self.planwise_dir / "Plans"
        self.chains_dir = self.plans_dir / "Plan-Chains"
        self.runs_dir = self.plans_dir / "Plan-Runs"
        self.plan_dir = self.plans_dir / "Demo"
        (self.planwise_dir / "Backlog").mkdir(parents=True)
        self.plans_dir.mkdir()
        self.config_path = self.planwise_dir / "config.yaml"
        self.configure(run=True, skip=False)
        self.register()
        self.master_path = self.plan_dir / "DEM-Master-Plan.md"
        self.design_path = self.plan_dir / "DEM-Design-Document.md"
        self.manifest_path = self.plans_dir / "Plan-Build" / "Demo" / "DEM-build-manifest.json"
        self.write_master("READY_TO_EXECUTE", (NOT_STARTED, NOT_STARTED))
        for session in (1, 2):
            folder = self.plan_dir / "Sprint-01-Phase1" / f"Session-{session:02d}-Work{session}"
            folder.mkdir(parents=True)
            (folder / f"DEM-S01-{session:02d}-Orchestration.md").write_text(
                "# Orchestration\n\n**Status:** NOT_STARTED\n", encoding="utf-8")

    # Tree ------------------------------------------------------------------

    def configure(self, run: bool, skip: bool) -> None:
        self.config_path.write_text(
            CONFIG_YAML.format(run=str(run).lower(), skip=str(skip).lower()), encoding="utf-8")

    def register(self) -> None:
        design = self.tmp / "design.md"
        design.write_text("# Demo design\n\nBuild the demo.\n", encoding="utf-8")
        done = self.register_plan("Demo", "DEM", design, "20990101-000000")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def register_plan(self, name: str, abbrev: str, source: Path, chain: str, plan_mode: bool = False,
                      config: Path | None = None) -> subprocess.CompletedProcess:
        """Run the real `plan_build.py register` child, and return its result."""
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8")
        return subprocess.run(
            [sys.executable, "-B", str(SCRIPTS / "plan_build.py"), "register", "--plan-name", name,
             "--abbrev", abbrev, "--design", str(source), "--chain", chain,
             "--config", str(config or self.config_path), "--skip-index",
             *(["--plan-mode-file"] if plan_mode else [])],
            capture_output=True, text=True, encoding="utf-8", env=env, check=False)

    def register_design_file(self, name: str, abbrev: str) -> tuple[Path, Path]:
        """Register a plan from a design file as is, as a `design-file` chain does; return its Master Plan and Design Document."""
        source = self.tmp / f"{name}-design.md"
        source.write_text(f"# {name} design\n\nBuild the {name}.\n", encoding="utf-8")
        done = self.register_plan(name, abbrev, source, "20990101-000000")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        return (self.plans_dir / name / f"{abbrev}-Master-Plan.md",
                self.plans_dir / name / f"{abbrev}-Design-Document.md")

    def register_for_chain(self, name: str, abbrev: str, run: str) -> tuple[Path, Path]:
        """Register a plan from a plan-mode file whose chain line names `run`; return its Master Plan and Design Document."""
        source = self.tmp / f"{name}-plan-mode.md"
        source.write_text(f"> /planwise plan continues when this session leaves plan mode. Chain: {run}\n\n"
                          f"# {name} design\n", encoding="utf-8")
        done = self.register_plan(name, abbrev, source, run, plan_mode=True)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        return (self.plans_dir / name / f"{abbrev}-Master-Plan.md",
                self.plans_dir / name / f"{abbrev}-Design-Document.md")

    def write_master(self, status: str, rows: tuple[str, str]) -> None:
        body = f"# Demo - Master Plan\n\n**Status:** {status}\n\n" + TABLE_HEAD + "".join(
            f"| Sprint-01 | Session-{n:02d}-Work{n} | {state} | - | - |\n" for n, state in enumerate(rows, 1))
        self.master_path.write_text(body, encoding="utf-8")

    # Calls -----------------------------------------------------------------

    def call(self, *argv: str) -> tuple[int, list[str], dict]:
        return _run_main(["--config", str(self.config_path), *argv])

    def init(self) -> str:
        code, _, payload = self.call("--init", "--input", "prompt", "--mode", "unattended")
        self.assertEqual(code, 0, payload)
        return payload["run"]

    def state(self, run: str) -> dict:
        return json.loads((self.chains_dir / f"{run}.json").read_text(encoding="utf-8"))

    def boundary(self, run: str, stage: str, *extra: str) -> tuple[int, list[str], dict]:
        return self.call("--boundary", "--run", run, "--stage", stage, *extra)

    def to_author(self) -> str:
        run = self.init()
        code, _, payload = self.boundary(run, "design", "--plan", str(self.master_path),
                                         "--design", str(self.design_path))
        self.assertEqual(code, 0, payload)
        return run

    def last_sprint(self, run: str, lint_exit: str = "0") -> tuple[int, list[str], dict]:
        return self.boundary(run, "author", "--sprint", "1", "--last-sprint", "--lint-exit", lint_exit)

    def to_review(self) -> str:
        run = self.to_author()
        code, _, payload = self.last_sprint(run)
        self.assertEqual(code, 0, payload)
        self.assertEqual(self.state(run)["stage"], "review")
        return run

    def assert_marker(self, line: str, run: str, stage: str) -> None:
        match = MARKER_RE.match(line)
        self.assertIsNotNone(match, line)
        self.assertEqual(match["run"], run)
        self.assertEqual(match["stage"], stage)
        self.assertEqual(match["state"], str((self.chains_dir / f"{run}.json").resolve()).replace("\\", "/"))
        self.assertEqual(int(match["seq"]), len(self.state(run)["history"]))

    def assert_handed_off(self, run: str, lines: list[str]) -> None:
        state = self.state(run)
        self.assertEqual(state["stage"], "done")
        self.assertTrue(lines[-1].startswith("PLANWISE AUTO RUN: run="), lines)
        runs = [p.stem for p in self.runs_dir.iterdir()]
        self.assertEqual(len(runs), 1)
        self.assertEqual(state["handoff"]["run"], runs[0])
        self.assertEqual(state["handoff"]["marker"], lines[-1])


class TestConstants(unittest.TestCase):
    def test_marker_format_names_run_seq_stage_and_state(self):
        self.assertTrue(plan_chain.MARKER_FORMAT.startswith("PLANWISE PLAN CHAIN: run="))
        for field in ("{seq}", "{stage}", "{state}"):
            self.assertIn(field, plan_chain.MARKER_FORMAT)

    def test_resume_constants_name_the_plan_and_review_forms(self):
        self.assertIn("plan --auto-resume", plan_chain.RESUME_COMMAND)
        self.assertIn("review --chain", plan_chain.REVIEW_RESUME_COMMAND)

    def test_stages_and_folder_name(self):
        self.assertEqual(plan_chain.STAGES, ("design", "author", "review", "fix", "close", "done", "stopped"))
        self.assertEqual(plan_chain.CHAINS_DIRNAME, "Plan-Chains")


class TestInit(_ChainBase):
    def test_init_writes_one_state_file_and_ends_on_the_marker(self):
        code, lines, payload = self.call("--init", "--input", "prompt", "--mode", "unattended")
        self.assertEqual(code, 0, payload)
        self.assertEqual([p.name for p in self.chains_dir.iterdir()], [f"{payload['run']}.json"])
        self.assert_marker(lines[-1], payload["run"], "design")
        self.assertEqual(payload["stage"], "design")
        state = self.state(payload["run"])
        self.assertEqual((state["mode"], state["input"]), ("unattended", "prompt"))
        self.assertEqual(state["chain"], {"run": True, "review": True})

    def test_init_gate_is_tokens_with_the_configured_window(self):
        run = self.init()
        self.assertEqual(self.state(run)["gate"], {"kind": "tokens", "limit": 150000})

    def test_init_chain_record_follows_the_two_keys(self):
        self.configure(run=False, skip=True)
        run = self.init()
        self.assertEqual(self.state(run)["chain"], {"run": False, "review": False})

    def test_init_warns_of_a_missing_workflow_rule_before_the_launch(self):
        def warned(mode: str) -> bool:
            code, lines, payload = self.call("--init", "--input", "prompt", "--mode", mode)
            self.assertEqual(code, 0, payload)
            self.assertEqual([ln for ln in lines if ln.startswith("WARNING: ")], payload["warnings"])
            self.assert_marker(lines[-1], payload["run"], "design")
            return payload["warnings"] == [auto_run.WORKFLOW_RULE_WARNING]

        self.assertTrue(warned("unattended"))
        self.assertFalse(warned("attended"), "a person can answer the prompt")
        settings = self.config_path.parent.parent / ".claude" / "settings.json"
        settings.parent.mkdir(exist_ok=True)
        settings.write_text(json.dumps({"permissions": {"allow": [auto_run.WORKFLOW_ALLOW_RULE]}}), encoding="utf-8")
        before = settings.read_bytes()
        self.assertFalse(warned("unattended"))
        self.assertEqual(settings.read_bytes(), before)
        settings.unlink()
        text = self.config_path.read_text(encoding="utf-8")
        self.assertEqual(text.count("context:\n"), 1)
        self.config_path.write_text(text.replace("context:\n", "context:\n  plan_authoring: delegated\n"), encoding="utf-8")
        self.assertFalse(warned("unattended"), "no workflow launches in this authoring mode")

    def test_init_records_the_session_that_owns_the_chain(self):
        for value, want in (("ea56bc2c-25a8-41c2-9c38-bb33b8c8ef4b",) * 2, ("", None)):
            with self.subTest(value=value), mock.patch.dict(os.environ, {"CLAUDE_CODE_SESSION_ID": value}):
                self.assertEqual(self.state(self.init())["session"], want)

    def test_a_state_file_without_the_session_key_still_loads(self):
        run = self.init()
        state = self.state(run)
        del state["session"]
        (self.chains_dir / f"{run}.json").write_text(json.dumps(state), encoding="utf-8")
        code, _, payload = self.call("--status", "--run", run)
        self.assertEqual(code, 0, payload)

    def test_init_without_input_or_mode_is_a_usage_refusal(self):
        code, _, payload = self.call("--init", "--mode", "attended")
        self.assertEqual(code, 1, payload)
        self.assertFalse(self.chains_dir.exists())

    def test_no_action_or_two_actions_is_refused(self):
        for argv in ((), ("--init", "--status")):
            with self.subTest(argv=argv):
                code, _, payload = self.call(*argv)
                self.assertEqual(code, 1, payload)
                self.assertIn("exactly one", payload["error"])


class TestTransitions(_ChainBase):
    def test_design_boundary_records_the_plan_and_the_design(self):
        run = self.init()
        code, lines, payload = self.boundary(run, "design", "--plan", str(self.master_path),
                                             "--design", str(self.design_path))
        self.assertEqual(code, 0, payload)
        state = self.state(run)
        self.assertEqual(state["plan"], "planwise/Plans/Demo/DEM-Master-Plan.md")
        self.assertEqual(state["design"], "planwise/Plans/Demo/DEM-Design-Document.md")
        self.assertEqual(state["stage"], "author")
        self.assertEqual(state["gate"], {"kind": "tokens", "limit": 150000})
        self.assert_marker(lines[-1], run, "author")

    def test_author_boundary_before_the_last_sprint_stays_author(self):
        run = self.to_author()
        code, lines, payload = self.boundary(run, "author", "--sprint", "1")
        self.assertEqual(code, 0, payload)
        state = self.state(run)
        self.assertEqual(state["stage"], "author")
        self.assertEqual(state["gate"]["kind"], "tokens")
        self.assertIn("1", state["sprints"])
        self.assert_marker(lines[-1], run, "author")

    def test_last_sprint_with_the_chain_off_goes_to_close(self):
        self.configure(run=False, skip=False)
        run = self.to_author()
        code, lines, payload = self.last_sprint(run)
        self.assertEqual(code, 0, payload)
        state = self.state(run)
        self.assertEqual((state["stage"], state["gate"]["kind"]), ("close", "always"))
        self.assert_marker(lines[-1], run, "close")

    def test_last_sprint_with_review_on_goes_to_review(self):
        run = self.to_author()
        code, lines, payload = self.last_sprint(run)
        self.assertEqual(code, 0, payload)
        state = self.state(run)
        self.assertEqual((state["stage"], state["gate"]["kind"]), ("review", "always"))
        self.assertTrue(state["sprints"]["1"]["last"])
        self.assert_marker(lines[-1], run, "review")
        self.assertEqual(payload["resume"], plan_chain.REVIEW_RESUME_COMMAND.format(run=run))

    def test_last_sprint_with_review_off_hands_off_to_a_real_auto_run(self):
        self.configure(run=True, skip=True)
        run = self.to_author()
        code, lines, payload = self.last_sprint(run)
        self.assertEqual(code, 0, payload)
        self.assert_handed_off(run, lines)

    def test_review_clean_hands_off(self):
        run = self.to_review()
        code, lines, payload = self.boundary(run, "review", "--verdict", "clean")
        self.assertEqual(code, 0, payload)
        self.assert_handed_off(run, lines)
        self.assertEqual(self.state(run)["review"]["verdict"], "clean")

    def test_a_refused_save_after_a_hand_off_still_ends_on_the_auto_run_marker(self):
        run = self.to_review()
        sim = self.enterContext(simulated_errors())
        with mock.patch.object(os, "replace", side_effect=sim.side_effect(PermissionError("held"))), \
                mock.patch("atomic_replace.time.sleep"):
            code, lines, payload = self.boundary(run, "review", "--verdict", "clean")  # the child run is a process
        self.assertEqual(code, 1, payload)
        auto = payload["handoff"]
        self.assertEqual(lines[-1], auto["marker"])
        self.assertIn(f"Auto run {auto['run']} is started", payload["error"])
        self.assertTrue((self.runs_dir / f"{auto['run']}.json").is_file())
        self.assertEqual(self.state(run)["stage"], "review")

    def test_review_with_findings_goes_to_fix_with_an_always_gate(self):
        run = self.to_review()
        code, lines, payload = self.boundary(run, "review", "--verdict", "findings")
        self.assertEqual(code, 0, payload)
        state = self.state(run)
        self.assertEqual((state["stage"], state["gate"]["kind"]), ("fix", "always"))
        self.assert_marker(lines[-1], run, "fix")
        self.assertEqual(payload["resume"], plan_chain.RESUME_COMMAND.format(run=run))

    def test_review_needing_the_user_stops(self):
        run = self.to_review()
        code, lines, payload = self.boundary(run, "review", "--verdict", "needs-user")
        self.assertEqual(code, 1, payload)
        state = self.state(run)
        self.assertEqual((state["stage"], state["stop"]["reason"]), ("stopped", "review-needs-user"))
        self.assert_marker(lines[-1], run, "stopped")

    def test_fix_hands_off_and_the_review_records_the_fix(self):
        run = self.to_review()
        self.boundary(run, "review", "--verdict", "findings")
        code, lines, payload = self.boundary(run, "fix")
        self.assertEqual(code, 0, payload)
        self.assert_handed_off(run, lines)
        self.assertIsNotNone(self.state(run)["review"]["fix"])

    def test_close_ends_done_with_no_marker_line(self):
        self.configure(run=False, skip=False)
        run = self.to_author()
        self.last_sprint(run)
        code, lines, payload = self.boundary(run, "close")
        self.assertEqual(code, 0, payload)
        self.assertEqual(self.state(run)["stage"], "done")
        self.assertFalse([line for line in lines if line.startswith("PLANWISE ")], lines)

    def test_a_stage_that_differs_from_the_state_is_refused_with_unchanged_bytes(self):
        run = self.to_author()
        before = (self.chains_dir / f"{run}.json").read_bytes()
        code, _, payload = self.boundary(run, "review", "--verdict", "clean")
        self.assertEqual(code, 1, payload)
        self.assertEqual((self.chains_dir / f"{run}.json").read_bytes(), before)


class TestLastSprintChecks(_ChainBase):
    def assert_build_failed(self, run: str, code: int, lines: list[str], fact: str) -> None:
        self.assertEqual(code, 1)
        state = self.state(run)
        self.assertEqual((state["stage"], state["stop"]["reason"]), ("stopped", "build-failed"))
        self.assertIn(fact, state["stop"]["detail"])
        self.assert_marker(lines[-1], run, "stopped")
        self.assertFalse(self.runs_dir.exists())

    def test_a_missing_build_manifest_stops_build_failed(self):
        run = self.to_author()
        self.manifest_path.unlink()
        code, lines, _ = self.last_sprint(run)
        self.assert_build_failed(run, code, lines, "manifest")

    def test_a_status_other_than_ready_stops_build_failed(self):
        run = self.to_author()
        self.write_master("PLANNING", (NOT_STARTED, NOT_STARTED))
        code, lines, _ = self.last_sprint(run)
        self.assert_build_failed(run, code, lines, "READY_TO_EXECUTE")

    def test_no_open_first_session_stops_build_failed(self):
        run = self.to_author()
        self.write_master("READY_TO_EXECUTE", (DONE, DONE))
        code, lines, _ = self.last_sprint(run)
        self.assert_build_failed(run, code, lines, "first session")

    def test_a_non_zero_lint_exit_stops_build_failed(self):
        run = self.to_author()
        code, lines, _ = self.last_sprint(run, lint_exit="1")
        self.assert_build_failed(run, code, lines, "lint")


class TestStops(_ChainBase):
    def test_each_stop_literal_is_recorded_and_a_second_stop_is_refused(self):
        for literal in DESIGN_STOP_LITERALS:
            with self.subTest(literal=literal):
                run = self.init()
                code, lines, payload = self.call("--stop", "--run", run, "--reason", literal, "--detail", "why")
                self.assertEqual(code, 0, payload)
                state = self.state(run)
                self.assertEqual((state["stage"], state["stop"]["reason"]), ("stopped", literal))
                self.assertEqual(state["stop"]["from"], "design")
                self.assert_marker(lines[-1], run, "stopped")
                before = (self.chains_dir / f"{run}.json").read_bytes()
                code, _, payload = self.call("--stop", "--run", run, "--reason", literal, "--detail", "again")
                self.assertEqual(code, 1, payload)
                self.assertEqual((self.chains_dir / f"{run}.json").read_bytes(), before)

    def test_the_hand_off_stops_when_the_child_refuses(self):
        self.configure(run=True, skip=True)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            planted = auto_run.main(["--config", str(self.config_path), "--init", "--plan", str(self.master_path)])
        self.assertEqual(planted, 0, out.getvalue())
        run = self.to_author()
        code, lines, payload = self.last_sprint(run)
        self.assertEqual(code, 1, payload)
        state = self.state(run)
        self.assertEqual((state["stage"], state["stop"]["reason"]), ("stopped", "other"))
        self.assertEqual(payload["stop"], "other")
        self.assertIn("open-run-exists", state["stop"]["detail"])
        self.assertIsNone(state["handoff"])
        self.assert_marker(lines[-1], run, "stopped")
        self.assertEqual(len(list(self.runs_dir.iterdir())), 1)

    def test_stop_reason_accepts_the_five_literals_only(self):
        self.assertEqual(set(plan_chain.STOP_REASONS),
                         {"build-failed", "critical-question", "review-needs-user", "other", "parked-gates"})
        # The set equality above pins the fold. A reason outside the set is a usage refusal with unchanged bytes.
        for literal in ("blocked", "hand-off"):
            with self.subTest(literal=literal):
                run = self.init()
                before = (self.chains_dir / f"{run}.json").read_bytes()
                code, _, payload = self.call("--stop", "--run", run, "--reason", literal, "--detail", "x")
                self.assertEqual(code, 1, payload)
                self.assertEqual((self.chains_dir / f"{run}.json").read_bytes(), before)

    def test_a_blocked_session_stops_with_other_and_its_cause_in_the_detail(self):
        run = self.to_author()
        cause = "session S1 BLOCKED after one re-dispatch"
        code, lines, payload = self.call("--stop", "--run", run, "--reason", "other", "--detail", cause)
        self.assertEqual(code, 0, payload)
        state = self.state(run)
        self.assertEqual((state["stage"], state["stop"]["reason"], state["stop"]["detail"]),
                         ("stopped", "other", cause))
        self.assert_marker(lines[-1], run, "stopped")


class TestResume(_ChainBase):
    """`--resume` moves a stopped chain back to the stage it stopped from."""

    def path_of(self, run: str) -> Path:
        return self.chains_dir / f"{run}.json"

    def test_a_stop_records_the_stage_it_stopped_from(self):
        run = self.to_author()
        self.call("--stop", "--run", run, "--reason", "critical-question", "--detail", "scope?")
        self.assertEqual(self.state(run)["stop"]["from"], "author")

    def test_resume_returns_a_stopped_chain_to_its_stage_and_prints_the_marker(self):
        run = self.to_author()
        self.call("--stop", "--run", run, "--reason", "critical-question", "--detail", "scope?")
        code, lines, payload = self.call("--resume", "--run", run)
        self.assertEqual(code, 0, payload)
        state = self.state(run)
        self.assertEqual(state["stage"], "author")
        self.assertIsNone(state["stop"])
        self.assertEqual(state["gate"]["kind"], "tokens")
        self.assertEqual(state["history"][-1]["event"], "resume")
        self.assert_marker(lines[-1], run, "author")
        self.assertEqual(payload["resume"], f"/planwise plan --auto-resume {run}")

    def test_resume_after_a_needs_user_review_returns_to_review(self):
        run = self.to_review()
        code, _, payload = self.boundary(run, "review", "--verdict", "needs-user", "--detail", "ask")
        self.assertEqual(code, 1, payload)
        code, lines, payload = self.call("--resume", "--run", run)
        self.assertEqual(code, 0, payload)
        self.assertEqual(self.state(run)["stage"], "review")
        self.assert_marker(lines[-1], run, "review")
        self.assertEqual(payload["resume"], f"/planwise review --chain {run}")

    def test_resume_refuses_a_done_chain_and_a_live_chain(self):
        run = self.to_author()
        before = self.path_of(run).read_bytes()
        code, _, payload = self.call("--resume", "--run", run)
        self.assertEqual(code, 1, payload)
        self.assertEqual(self.path_of(run).read_bytes(), before)
        self.configure(run=False, skip=False)
        closed = self.to_author()
        self.assertEqual(self.last_sprint(closed)[0], 0)
        self.assertEqual(self.boundary(closed, "close")[0], 0)
        before = self.path_of(closed).read_bytes()
        code, _, payload = self.call("--resume", "--run", closed)
        self.assertEqual(code, 1, payload)
        self.assertIn("done", payload["error"])
        self.assertEqual(self.path_of(closed).read_bytes(), before)


class TestStopWithoutConfig(_ChainBase):
    """A stop records with no readable config when `--run` is the state file path."""

    def stop_argv(self, run: str) -> list[str]:
        path = str(self.chains_dir / f"{run}.json")
        return ["--stop", "--run", path, "--reason", "other", "--detail", "no config"]

    def test_stop_with_a_missing_config_and_a_state_path_records_the_stop(self):
        run = self.init()
        missing = self.tmp / "absent" / "config.yaml"
        code, lines, payload = _run_main(["--config", str(missing), *self.stop_argv(run)])
        self.assertEqual(code, 0, payload)
        self.assertEqual(self.state(run)["stage"], "stopped")
        self.assert_marker(lines[-1], run, "stopped")

    def test_needs_user_verdict_with_a_malformed_config_records_the_stop(self):
        run = self.to_review()
        self.config_path.write_text("project: [unclosed\n  : :\n", encoding="utf-8")
        path = str(self.chains_dir / f"{run}.json")
        code, lines, payload = _run_main(["--config", str(self.config_path), "--boundary", "--run", path,
                                          "--stage", "review", "--verdict", "needs-user", "--detail", "x"])
        self.assertEqual(code, 1, payload)
        self.assertEqual(self.state(run)["stop"]["reason"], "review-needs-user")
        self.assert_marker(lines[-1], run, "stopped")

    def test_a_malformed_config_on_another_action_prints_one_error_line(self):
        self.init()
        self.config_path.write_text("project: [unclosed\n  : :\n", encoding="utf-8")
        code, lines, payload = _run_main(["--config", str(self.config_path), "--status"])
        self.assertEqual(code, 1, payload)
        self.assertEqual(len(lines), 1, lines)
        self.assertIn("config", payload["error"])

    def test_a_stem_run_with_no_config_refuses_with_one_line(self):
        run = self.init()
        missing = self.tmp / "absent" / "config.yaml"
        code, lines, payload = _run_main(["--config", str(missing), "--stop", "--run", run,
                                          "--reason", "other", "--detail", "x"])
        self.assertEqual(code, 1, payload)
        self.assertEqual(len(lines), 1, lines)
        self.assertEqual(self.state(run)["stage"], "design")


class TestReviewFixes(_ChainBase):
    def test_a_decorated_ready_status_passes_the_last_sprint_check(self):
        for status in ("READY_TO_EXECUTE <!-- reviewed -->", "✅ READY_TO_EXECUTE", "READY_TO_EXECUTE (2026-12-10)"):
            with self.subTest(status=status):
                run = self.to_author()
                self.write_master(status, (NOT_STARTED, NOT_STARTED))
                code, _, payload = self.last_sprint(run)
                self.assertEqual(code, 0, payload)
                self.assertEqual(self.state(run)["stage"], "review")
                self.assertIsNone(self.state(run)["stop"])

    def hand_off_lines(self, *extra: str) -> list[str]:
        self.configure(run=True, skip=True)
        run = self.to_author()
        code, lines, payload = self.boundary(run, "author", "--sprint", "1", "--last-sprint", "--lint-exit", "0",
                                             *extra)
        self.assertEqual(code, 0, payload)
        self.assert_handed_off(run, lines)
        return lines

    def test_a_hand_off_without_the_switch_relays_the_child_warning(self):
        lines = self.hand_off_lines()
        self.assertTrue([line for line in lines if DENY_KEY_WARNING_RE.match(line)], lines)
        self.assertFalse([line for line in lines if PROMPTS_DENIED_NOTE_RE.match(line)], lines)

    def test_a_hand_off_with_prompts_denied_relays_the_child_note(self):
        lines = self.hand_off_lines("--prompts-denied")
        self.assertTrue([line for line in lines if PROMPTS_DENIED_NOTE_RE.match(line)], lines)
        self.assertFalse([line for line in lines if DENY_KEY_WARNING_RE.match(line)], lines)

    def test_prompts_denied_on_a_boundary_that_does_not_hand_off_is_ignored(self):
        run = self.to_author()
        code, _, payload = self.boundary(run, "author", "--sprint", "1", "--prompts-denied")
        self.assertEqual(code, 0, payload)
        self.assertEqual(self.state(run)["stage"], "author")
        self.assertFalse(self.runs_dir.exists())

    def test_a_malformed_record_is_the_state_file_exit_before_any_write(self):
        edits = {
            "chain run not boolean": lambda data: data["chain"].update(run="yes"),
            "chain without review": lambda data: data["chain"].pop("review"),
            "review without fix": lambda data: data.update(review={"verdict": "findings", "at": "x"}),
            "unknown mode": lambda data: data.update(mode="sometimes"),
            "unknown input": lambda data: data.update(input="telepathy"),
        }
        for label, edit in edits.items():
            with self.subTest(label=label):
                run = self.init()
                path = self.chains_dir / f"{run}.json"
                data = json.loads(path.read_text(encoding="utf-8"))
                edit(data)
                path.write_text(json.dumps(data), encoding="utf-8")
                before = path.read_bytes()
                code, _, payload = self.call("--stop", "--run", run, "--reason", "other", "--detail", "x")
                self.assertEqual(code, 2, payload)
                self.assertEqual(path.read_bytes(), before)

    def test_a_failed_first_save_leaves_no_run_file(self):
        sim = self.enterContext(simulated_errors())
        with mock.patch.object(plan_chain, "save_state", side_effect=sim.side_effect(OSError("disk full"))):
            code, _, payload = self.call("--init", "--input", "prompt", "--mode", "unattended")
        self.assertEqual(code, 1, payload)
        self.assertIn("disk full", payload["error"])
        self.assertEqual(list(self.chains_dir.iterdir()), [])
        code, lines, payload = self.call("--status")
        self.assertEqual((code, payload["chains"]), (0, []))
        self.assertFalse([line for line in lines if "unreadable" in line], lines)

    def test_an_interrupted_first_save_leaves_no_run_file(self):
        with mock.patch.object(plan_chain, "save_state", side_effect=KeyboardInterrupt), \
                self.assertRaises(KeyboardInterrupt):
            self.call("--init", "--input", "prompt", "--mode", "unattended")
        self.assertEqual(list(self.chains_dir.iterdir()), [])

    def test_a_state_file_that_is_not_utf_8_exits_2(self):
        run = self.init()
        (self.chains_dir / f"{run}.json").write_bytes(b"\xff\xfe")
        code, _, payload = self.call("--stop", "--run", run, "--reason", "other", "--detail", "x")
        self.assertEqual(code, 2, payload)
        self.assertIn("unreadable", payload["error"])

    def test_a_refused_removal_keeps_the_save_error(self):
        sim = self.enterContext(simulated_errors())
        held = sim.side_effect(PermissionError("held"))
        with mock.patch.object(os, "replace", side_effect=held), mock.patch.object(os, "remove", side_effect=held), \
                mock.patch("atomic_replace.time.sleep"):
            code, _, payload = self.call("--init", "--input", "prompt", "--mode", "unattended")
        self.assertEqual(code, 1, payload)
        self.assertIn("could not write the chain state file", payload["error"])

    def test_a_refused_later_save_is_an_error_line_and_keeps_the_file(self):
        run = self.init()
        path = self.chains_dir / f"{run}.json"
        before = path.read_bytes()
        sim = self.enterContext(simulated_errors())
        with mock.patch.object(os, "replace", side_effect=sim.side_effect(PermissionError("held"))), \
                mock.patch("atomic_replace.time.sleep"):
            code, _, payload = self.call("--stop", "--run", run, "--reason", "other", "--detail", "x")
        self.assertEqual(code, 1, payload)
        self.assertIn("held", payload["error"])
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual([p.name for p in self.chains_dir.iterdir()], [path.name])


class TestStateFile(_ChainBase):
    def corrupt(self, run: str, edit) -> bytes:
        path = self.chains_dir / f"{run}.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        edit(data)
        path.write_text(json.dumps(data), encoding="utf-8")
        return path.read_bytes()

    def test_a_wrong_schema_version_is_the_state_file_exit(self):
        run = self.init()
        before = self.corrupt(run, lambda data: data.update(schema_version=99))
        code, _, payload = self.call("--stop", "--run", run, "--reason", "critical-question", "--detail", "x")
        self.assertEqual(code, 2, payload)
        self.assertEqual((self.chains_dir / f"{run}.json").read_bytes(), before)

    def test_a_missing_key_is_the_state_file_exit(self):
        run = self.init()
        before = self.corrupt(run, lambda data: data.pop("gate"))
        code, _, payload = self.boundary(run, "design", "--plan", str(self.master_path),
                                         "--design", str(self.design_path))
        self.assertEqual(code, 2, payload)
        self.assertIn("gate", payload["error"])
        self.assertEqual((self.chains_dir / f"{run}.json").read_bytes(), before)

    def test_a_missing_state_file_is_the_state_file_exit(self):
        code, _, payload = self.call("--status", "--run", "19990101-000000")
        self.assertEqual(code, 2, payload)


class TestStatus(_ChainBase):
    def snapshot(self) -> dict:
        return {p.name: p.read_bytes() for p in self.chains_dir.iterdir()}

    def test_status_lists_every_chain_and_writes_nothing(self):
        first, second = self.init(), self.init()
        before = self.snapshot()
        code, lines, payload = self.call("--status")
        self.assertEqual(code, 0, payload)
        self.assertEqual(sorted(chain["run"] for chain in payload["chains"]), sorted([first, second]))
        self.assertEqual(len(lines), 2)
        self.assertEqual(self.snapshot(), before)
        self.assertFalse([line for line in lines if line.startswith("PLANWISE ")])

    def test_status_of_one_chain_prints_its_record(self):
        run = self.init()
        code, lines, payload = self.call("--status", "--run", run)
        self.assertEqual(code, 0, payload)
        self.assertEqual(payload["record"]["stage"], "design")
        self.assertFalse([line for line in lines if line.startswith("PLANWISE ")])

    def test_status_with_no_chain_folder(self):
        code, lines, payload = self.call("--status")
        self.assertEqual((code, payload["chains"]), (0, []))
        self.assertEqual(lines, ["No plan chains."])


class TestRecordedPlanName(_ChainBase):
    """--init records the plan name and abbreviation, and --status says whether `register` already ran."""

    def init_named(self, name: str, abbrev: str) -> str:
        code, _, payload = self.call("--init", "--input", "prompt", "--mode", "unattended",
                                     "--plan-name", name, "--abbrev", abbrev)
        self.assertEqual(code, 0, payload)
        return payload["run"]

    def test_init_records_the_plan_name_and_abbreviation(self):
        run = self.init_named("Orchard", "ORC")
        state = self.state(run)
        self.assertEqual((state["plan_name"], state["abbrev"]), ("Orchard", "ORC"))
        self.assertIsNone(state["plan"], "the design boundary still sets the Master Plan path")

    def test_status_reports_a_registration_that_already_ran(self):
        run = self.init_named("Orchard", "ORC")
        self.register_for_chain("Orchard", "ORC", run)
        code, lines, payload = self.call("--status", "--run", run)
        self.assertEqual(code, 0, payload)
        self.assertIs(payload["registered"], True)
        self.assertIn("registration: done, plan planwise/Plans/Orchard/ORC-Master-Plan.md, "
                      "design planwise/Plans/Orchard/ORC-Design-Document.md", lines)

    def test_status_reports_a_registration_not_yet_run(self):
        run = self.init_named("Orchard", "ORC")
        code, lines, payload = self.call("--status", "--run", run)
        self.assertEqual(code, 0, payload)
        self.assertIs(payload["registered"], False)
        self.assertIn("registration: not run", lines)

    def test_a_chain_without_the_two_inputs_records_null_and_reads_unknown(self):
        run = self.init()
        state = self.state(run)
        self.assertEqual((state["plan_name"], state["abbrev"]), (None, None))
        code, lines, payload = self.call("--status", "--run", run)
        self.assertEqual(code, 0, payload)
        self.assertIsNone(payload["registered"])
        self.assertIn("registration: unknown, the chain records no plan name", lines)

    def test_a_registered_chain_passes_the_design_boundary_without_a_second_register(self):
        run = self.init_named("Orchard", "ORC")
        master, design = self.register_design_file("Orchard", "ORC")
        code, _, payload = self.boundary(run, "design", "--plan", str(master), "--design", str(design))
        self.assertEqual(code, 0, payload)
        self.assertEqual(self.state(run)["stage"], "author")

    def test_a_state_file_with_a_non_string_plan_name_is_the_state_file_exit(self):
        run = self.init_named("Orchard", "ORC")
        path = self.chains_dir / f"{run}.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["plan_name"] = 7
        path.write_text(json.dumps(data), encoding="utf-8")
        code, _, payload = self.call("--status", "--run", run)
        self.assertEqual(code, 2, payload)
        self.assertTrue(payload["error"].startswith("state file key plan_name must be a string or null: "), payload)


class TestThirdReviewFixes(_ChainBase):
    """The registration reading, the recorded names and the design boundary, one case per defect."""

    init_named = TestRecordedPlanName.init_named

    def init_fails(self, *extra: str) -> tuple[list[str], dict]:
        code, lines, payload = self.call("--init", "--input", "prompt", "--mode", "unattended", *extra)
        self.assertEqual(code, 1, payload)
        self.assertEqual(len(lines), 1, lines)
        self.assertEqual(list(self.chains_dir.glob("*.json")) if self.chains_dir.is_dir() else [], [])
        return lines, payload

    def status(self, run: str) -> tuple[list[str], dict]:
        code, lines, payload = self.call("--status", "--run", run)
        self.assertEqual(code, 0, payload)
        return lines, payload

    def test_init_refuses_one_name_flag_without_the_other(self):
        for extra in (("--plan-name", "Demo"), ("--abbrev", "DEM")):
            with self.subTest(extra=extra):
                lines, _ = self.init_fails(*extra)
                self.assertIn("--plan-name and --abbrev", lines[0])

    def test_init_refuses_a_name_or_abbreviation_that_register_refuses(self):
        for name, abbrev in (("../Other", "DEM"), (str(self.tmp / "Abs"), "DEM"), ("Demo", "dem"), ("Plan-Runs", "DEM")):
            with self.subTest(name=name, abbrev=abbrev):
                lines, _ = self.init_fails("--plan-name", name, "--abbrev", abbrev)
                self.assertTrue(lines[0].startswith("REFUSED: "), lines)

    def test_registration_needs_the_design_document_and_the_manifest(self):
        run = self.init_named("Orchard", "ORC")
        self.register_design_file("Orchard", "ORC")
        manifest = self.plans_dir / "Plan-Build" / "Orchard" / "ORC-build-manifest.json"
        for missing in (self.plans_dir / "Orchard" / "ORC-Design-Document.md", manifest):
            with self.subTest(missing=missing.name):
                kept = missing.read_bytes()
                missing.unlink()
                self.addCleanup(missing.write_bytes, kept)
                lines, payload = self.status(run)
                self.assertIs(payload["registered"], False)
                self.assertTrue(any(line.startswith("registration: incomplete, ") and missing.name in line
                                    for line in lines), lines)
                missing.write_bytes(kept)

    def test_registration_of_another_chain_is_foreign(self):
        run = self.init_named("Orchard", "ORC")
        self.register_for_chain("Orchard", "ORC", "20990101-000000")
        lines, payload = self.status(run)
        self.assertIs(payload["registered"], False)
        self.assertTrue(any(l.startswith("registration: foreign, ") and "20990101-000000" in l for l in lines), lines)

    def test_the_status_paths_feed_the_design_boundary(self):
        run = self.init_named("Orchard", "ORC")
        self.register_for_chain("Orchard", "ORC", run)
        lines, _ = self.status(run)
        done = next(line for line in lines if line.startswith("registration: done, "))
        found = re.match(r"registration: done, plan (\S+), design (\S+)$", done)
        self.assertIsNotNone(found, done)
        code, _, payload = self.boundary(run, "design", "--plan", found[1], "--design", found[2])
        self.assertEqual(code, 0, payload)

    def test_the_design_boundary_refuses_a_plan_other_than_the_recorded_one(self):
        other = self.plans_dir / "Other"
        other.mkdir()
        (other / "OTH-Master-Plan.md").write_text("# Other - Master Plan\n\n**Status:** PLANNING\n", encoding="utf-8")
        run = self.init_named("Orchard", "ORC")
        code, _, payload = self.boundary(run, "design", "--plan", str(other / "OTH-Master-Plan.md"),
                                         "--design", str(self.design_path))
        self.assertEqual(code, 1, payload)
        self.assertIn("Orchard/ORC-Master-Plan.md", payload["error"])
        self.assertEqual(self.state(run)["stage"], "design")


class TestRegistrationOwnershipAndNameCaps(_ChainBase):
    """--init refuses a plan folder or manifest that already exists, so a later registration at the recorded
    name is this chain's. --init takes the project's name caps, and the design boundary checks --design."""

    init_named = TestRecordedPlanName.init_named
    status = TestThirdReviewFixes.status
    init_fails = TestThirdReviewFixes.init_fails

    def test_init_refuses_a_plan_folder_that_holds_files(self):
        lines, _ = self.init_fails("--plan-name", "Demo", "--abbrev", "DEM")
        self.assertTrue(lines[0].startswith("REFUSED: ") and "holds files" in lines[0], lines)

    def test_init_refuses_an_existing_manifest(self):
        self.register_design_file("Orchard", "ORC")
        shutil.rmtree(self.plans_dir / "Orchard")
        lines, _ = self.init_fails("--plan-name", "Orchard", "--abbrev", "ORC")
        self.assertTrue(lines[0].startswith("REFUSED: ") and "ORC-build-manifest.json already exists" in lines[0],
                        lines)

    def test_a_design_file_chain_stopped_after_register_reads_done_on_reentry(self):
        run = self.init_named("Orchard", "ORC")
        self.register_design_file("Orchard", "ORC")
        code, _, payload = self.call("--stop", "--run", run, "--reason", "other", "--detail", "the turn ended")
        self.assertEqual(code, 0, payload)
        code, _, payload = self.call("--resume", "--run", run)
        self.assertEqual(code, 0, payload)
        lines, payload = self.status(run)
        self.assertIs(payload["registered"], True)
        self.assertIn("registration: done, plan planwise/Plans/Orchard/ORC-Master-Plan.md, "
                      "design planwise/Plans/Orchard/ORC-Design-Document.md", lines)

    def test_init_without_config_applies_the_project_name_caps_that_register_applies(self):
        self.config_path.write_text(self.config_path.read_text(encoding="utf-8") + "plan_names:\n  path_max: 40\n",
                                    encoding="utf-8")
        source = self.tmp / "orchard-design.md"
        source.write_text("# Orchard design\n", encoding="utf-8")
        refused = self.register_plan("Orchard", "ORC", source, "20990101-000000")
        self.assertIn("path_max cap of 40", refused.stdout)
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8")
        done = subprocess.run(
            [sys.executable, "-B", str(SCRIPTS / "plan_chain.py"), "--init", "--input", "prompt", "--mode",
             "unattended", "--plan-name", "Orchard", "--abbrev", "ORC"],
            capture_output=True, text=True, encoding="utf-8", env=env, cwd=self.root, check=False)
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertIn("path_max cap of 40", done.stdout)
        self.assertEqual(list(self.chains_dir.glob("*.json")) if self.chains_dir.is_dir() else [], [])

    def test_the_design_boundary_refuses_a_design_other_than_the_recorded_one(self):
        run = self.init_named("Orchard", "ORC")
        master, design_path = self.register_design_file("Orchard", "ORC")
        other = self.plans_dir / "Other"
        other.mkdir()
        wrong_folder = other / "ORC-Design-Document.md"
        wrong_folder.write_bytes(design_path.read_bytes())
        wrong_name = master.parent / "OTH-Design-Document.md"
        wrong_name.write_bytes(design_path.read_bytes())
        for design in (wrong_folder, wrong_name):
            with self.subTest(design=design.as_posix()):
                code, _, payload = self.boundary(run, "design", "--plan", str(master), "--design", str(design))
                self.assertEqual(code, 1, payload)
                self.assertIn("Orchard/ORC-Design-Document.md", payload["error"])
                self.assertEqual(self.state(run)["stage"], "design")
                self.assertIsNone(self.state(run)["design"])


# A wrapper that runs the script with the yaml module made unimportable.
NO_YAML_WRAPPER = (
    "import runpy, sys; script, config = sys.argv[1], sys.argv[2]; sys.modules['yaml'] = None; "
    "sys.argv = [script, '--config', config, '--status']; runpy.run_path(script, run_name='__main__')"
)


class TestSecondReviewFixes(_ChainBase):
    """One case per script finding of the second code review."""

    def test_the_script_runs_without_pyyaml(self):
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8")
        done = subprocess.run(
            [sys.executable, "-B", "-c", NO_YAML_WRAPPER, str(SCRIPTS / "plan_chain.py"), str(self.config_path)],
            capture_output=True, text=True, encoding="utf-8", env=env, check=False)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(json.loads(done.stdout.strip().splitlines()[-1]), {"chains": []})

    def test_a_failed_last_sprint_stays_unrecorded_and_resume_runs_it_again(self):
        run = self.to_author()
        code, _, payload = self.last_sprint(run, lint_exit="1")
        self.assertEqual(code, 1, payload)
        self.assertNotIn("1", self.state(run)["sprints"])
        code, _, payload = self.call("--resume", "--run", run)
        self.assertEqual((code, self.state(run)["stage"]), (0, "author"), payload)
        code, _, payload = self.last_sprint(run)
        self.assertEqual(code, 0, payload)
        state = self.state(run)
        self.assertEqual(state["stage"], "review")
        self.assertTrue(state["sprints"]["1"]["last"])

    def test_a_failed_hand_off_leaves_the_last_sprint_unrecorded(self):
        self.configure(run=True, skip=True)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            planted = auto_run.main(["--config", str(self.config_path), "--init", "--plan", str(self.master_path)])
        self.assertEqual(planted, 0, out.getvalue())
        run = self.to_author()
        code, _, payload = self.last_sprint(run)
        self.assertEqual(code, 1, payload)
        self.assertEqual(self.state(run)["stop"]["reason"], "other")
        self.assertNotIn("1", self.state(run)["sprints"])

    def test_a_missing_config_names_the_config_not_an_exit_code(self):
        run = self.init()
        # With no --config and no config.yaml found, load_config prints to stderr and calls sys.exit(1).
        with mock.patch.object(plan_chain, "load_config", side_effect=SystemExit(1)):
            code, lines, payload = _run_main(["--status", "--run", run])
        self.assertEqual(code, 1, payload)
        self.assertEqual(len(lines), 1, lines)
        self.assertEqual(payload["error"], "the config did not load: config.yaml not found or not loadable")

    def test_a_stop_from_that_is_not_a_string_is_the_state_file_exit(self):
        for bad in (["author"], {"stage": "author"}, 3):
            with self.subTest(bad=bad):
                run = self.init()
                self.call("--stop", "--run", run, "--reason", "other", "--detail", "x")
                path = self.chains_dir / f"{run}.json"
                data = json.loads(path.read_text(encoding="utf-8"))
                data["stop"]["from"] = bad
                path.write_text(json.dumps(data), encoding="utf-8")
                before = path.read_bytes()
                code, lines, payload = self.call("--resume", "--run", run)
                self.assertEqual(code, 2, payload)
                self.assertEqual(len(lines), 1, lines)
                self.assertEqual(path.read_bytes(), before)


class TestDoubleFolder(_ChainBase):
    def test_the_last_sprint_stops_the_chain_and_goes_on_without_the_old_folder(self):
        run = self.to_author()
        folder = self.plan_dir / "Sprint-01-Phase1" / "Session-01-Work1"
        (folder / "DEM-S01-01-Fields.json").write_text("{}", encoding="utf-8")
        old = folder.with_name("Session-01-Zebra")
        shutil.copytree(folder, old)
        code, lines, payload = self.last_sprint(run)
        self.assertEqual((code, payload["stop"], len(payload["failures"])), (1, plan_chain.STOP_BUILD_FAILED, 1))
        self.assertIn("the first session does not resolve: session S01-01 has 2 folders", payload["failures"][0])
        self.assertTrue(str(folder) in payload["failures"][0] and str(old) in payload["failures"][0], payload)
        self.assertEqual(self.state(run)["stop"]["reason"], plan_chain.STOP_BUILD_FAILED)
        self.assertRegex(lines[-1], MARKER_RE)
        shutil.rmtree(old)
        self.assertEqual(plan_chain.last_sprint_failures(plan_chain.load_config(Path(plan_chain.__file__), config_path=self.config_path), self.state(run), 0), [])


SAMPLE_GATE = {"question": "Buy the paid tier?", "gate_class": "money"}
BROKEN_LEDGER = "this is no JSON"


class _GateBase(_ChainBase):
    """A project whose config lets a run park gates, with the real `plan_decisions.py` as the ledger writer.

    In the plan `Demo` the second session waits for the first one, so a gate on `DEM-S01-02` leaves the first
    session open, and a gate with the block `plan` holds every session.
    """

    decisions = "recommend"

    def configure(self, run: bool, skip: bool) -> None:
        super().configure(run, skip)
        text = self.config_path.read_text(encoding="utf-8")
        self.assertEqual(text.count("context:\n"), 1)
        self.config_path.write_text(
            text.replace("context:\n", f"context:\n  auto_run_decisions: {self.decisions}\n"), encoding="utf-8")

    # The ledger --------------------------------------------------------------

    def ledger_path(self, plan: str = "Demo") -> Path:
        return self.plans_dir / "Plan-Decisions" / f"{plan}.json"

    def decide(self, *argv: str) -> dict:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = plan_decisions.main(["--config", str(self.config_path), *argv])
        self.assertEqual(code, 0, out.getvalue())
        written = json.loads(out.getvalue().strip().splitlines()[-1])
        if argv[0] == "park":
            ledger = json.loads(Path(written["ledger"]).read_text(encoding="utf-8"))
            self.park_times = {**getattr(self, "park_times", {}), written["id"]: ledger["records"][-1]["at"]}
        return written

    def record(self, command: str, plan: str, record: dict) -> str:
        source = self.tmp / "record.json"
        source.write_text(json.dumps(record), encoding="utf-8")
        return self.decide(command, "--plan", plan, "--record-file", str(source))["id"]

    def park_at(self, hour: int, *blocks: str) -> str:
        """A gate that was parked at a full hour of one day in the past."""
        with mock.patch.object(plan_decisions, "now_iso", return_value=f"2025-01-15T{hour:02}:00:00+00:00"):
            return self.park(*blocks)

    def park(self, *blocks: str, plan: str = "Demo") -> str:
        return self.record("park", plan, {**SAMPLE_GATE, "blocks": list(blocks)})

    def entry(self, gate: str, *blocks: str) -> dict:
        """What a chain state records of the gate that `park` wrote last under this id."""
        return {"id": gate, "question": SAMPLE_GATE["question"], "blocks": sorted(blocks), "where": None,
                "at": self.park_times[gate]}

    def park_other(self, *blocks: str) -> str:
        """A gate with another question for the same work."""
        return self.record("park", "Demo", {**SAMPLE_GATE, "question": "Delete the data?", "blocks": list(blocks)})

    def assume(self, plan: str = "Demo") -> str:
        return self.record("assume", plan, {"question": "Which shelf order?", "recommended": "A",
                                            "choices": [{"letter": "A", "text": "By name"},
                                                        {"letter": "B", "text": "By date"}]})

    def answer(self, gate: str, *flags: str, text: str = "Yes, buy it.", plan: str = "Demo") -> None:
        source = self.tmp / "answer.txt"
        source.write_text(text, encoding="utf-8")
        self.decide("answer", "--plan", plan, "--id", gate, "--text-file", str(source), *flags)

    def withdraw(self, gate: str, plan: str = "Demo") -> None:
        self.decide("withdraw", "--plan", plan, "--id", gate, "--reason", "asked again")

    def park_unplaced(self) -> str:
        """Park a gate on a session that the plan never gets, while the plan folder does not exist yet."""
        aside = self.tmp / "Demo-aside"
        self.plan_dir.rename(aside)
        try:
            return self.park("DEM-S01-09")
        finally:
            aside.rename(self.plan_dir)

    def break_ledger(self, plan: str = "Demo") -> None:
        self.ledger_path(plan).parent.mkdir(exist_ok=True)
        self.ledger_path(plan).write_text(BROKEN_LEDGER, encoding="utf-8")

    def ledger_lines(self, plan: str = "Demo") -> list[str]:
        config = plan_chain.load_config(Path(plan_chain.__file__), config_path=self.config_path)
        lines = auto_run.ledger_report(config, plan).lines
        self.assertTrue(lines, "the case needs a ledger with something to print")
        return lines

    # The chain ---------------------------------------------------------------

    def path_of(self, run: str) -> Path:
        return self.chains_dir / f"{run}.json"

    def stop(self, run: str, reason: str, *extra: str) -> tuple[int, list[str], dict]:
        return self.call("--stop", "--run", run, "--reason", reason, *extra)

    def resume(self, run: str) -> tuple[int, list[str], dict]:
        return self.call("--resume", "--run", run)

    def status(self, run: str) -> tuple[int, list[str], dict]:
        return self.call("--status", "--run", run)

    def to_fix(self) -> str:
        run = self.to_review()
        code, _, payload = self.boundary(run, "review", "--verdict", "findings")
        self.assertEqual(code, 0, payload)
        return run

    def hand_off_from(self, stage: str) -> tuple[str, Callable[[], tuple[int, list[str], dict]]]:
        """A chain at `stage`, and the call of the boundary that hands it off."""
        self.configure(run=True, skip=stage == "author")
        if stage == "author":
            run = self.to_author()
            return run, lambda: self.last_sprint(run)
        if stage == "review":
            run = self.to_review()
            return run, lambda: self.boundary(run, "review", "--verdict", "clean")
        run = self.to_fix()
        return run, lambda: self.boundary(run, "fix")

    @contextlib.contextmanager
    def unchanged(self, run: str):
        before = self.path_of(run).read_bytes()
        yield
        self.assertEqual(self.path_of(run).read_bytes(), before)

    def assert_no_marker(self, lines: list[str]) -> None:
        self.assertEqual([line for line in lines if line.startswith("PLANWISE ")], [])

    def assert_no_run(self) -> None:
        self.assertEqual(list(self.runs_dir.iterdir()) if self.runs_dir.exists() else [], [])

    def assert_unreadable(self, call) -> None:
        """An unreadable ledger is exit 2 with its path and no marker."""
        code, lines, payload = call()
        self.assertEqual(code, 2, payload)
        self.assertIn(self.ledger_path().resolve().as_posix(), "\n".join(lines))
        self.assertEqual(payload["ledger_error"], payload["error"])
        self.assert_no_marker(lines)

    # A plan with independent sessions -----------------------------------------

    def write_pantry(self) -> tuple[str, str]:
        """Write the built plan `Pantry`, whose two sessions wait for nothing; return its --plan and --design."""
        def task(number: int, name: str, needs: list[int], output: str) -> dict:
            return {"number": number, "name": name, "title": name, "agent": "Sonnet", "estimate_k": 20,
                    "depends_on": needs, "outputs": [output],
                    "required_context": [{"priority": 1, "path": "src/readme.py", "kib": 1.0, "tokens_k": 0.4,
                                          "purpose": "the module"}]}

        def session(number: int, name: str, tasks: list[dict]) -> dict:
            return {"number": number, "name": name, "objective": name, "mode": "DIRECT", "prerequisite": "None",
                    "tasks": tasks}

        spec = {"plan_name": "Pantry", "abbrev": "PNT", "created": "2030-01-15", "ordering": "none",
                "resolves": "none", "dependencies": [], "decisions": [],
                "sprints": [{"number": 1, "name": "Core", "purpose": "Core", "sessions": [
                    session(1, "Shelf", [task(1, "Count", [], "src/count.py"), task(2, "Sort", [1], "src/sort.py")]),
                    session(2, "Label", [task(1, "Print", [], "src/print.py")])]}]}
        files, _ = scaffold_plan.render_all(spec, scaffold_plan.DEFAULT_TEMPLATES)
        folder = self.plans_dir / "Pantry"
        scaffold_plan.write_tree(files, folder)
        design = folder / "PNT-Design-Document.md"
        design.write_text("# Pantry design\n", encoding="utf-8")
        bodies = self.plans_dir / "Plan-Build" / "Pantry"
        bodies.mkdir(parents=True)
        (bodies / "PNT-build-manifest.json").write_text("{}\n", encoding="utf-8")
        return str(folder / "PNT-Master-Plan.md"), str(design)

    def init_pantry(self) -> str:
        """A chain that records the plan name before the plan folder exists."""
        code, _, payload = self.call("--init", "--input", "prompt", "--mode", "unattended", "--plan-name", "Pantry",
                                     "--abbrev", "PNT")
        self.assertEqual(code, 0, payload)
        return payload["run"]


class TestParkedFlag(_GateBase):
    """`--parked` names gates of the ledger, and `--plan-name` finds the ledger of a chain with no plan."""

    def test_parked_clean_hands_off_and_records_the_gate(self):
        run = self.to_review()
        gate = self.park("DEM-S01-02")
        code, lines, payload = self.boundary(run, "review", "--verdict", "clean", "--parked", gate)
        self.assertEqual(code, 0, payload)
        self.assert_handed_off(run, lines)
        self.assertEqual(self.state(run)["review"]["parked"], [self.entry(gate, "DEM-S01-02")])

    def test_parked_findings_records_each_id_once_in_order(self):
        run = self.to_review()
        first, second = self.park("DEM-S01-02"), self.park("DEM-S01-01")
        code, _, payload = self.boundary(run, "review", "--verdict", "findings",
                                         "--parked", f" {second}, ,{first},{second}, ")
        self.assertEqual(code, 0, payload)
        state = self.state(run)
        self.assertEqual((state["stage"], state["review"]["parked"]),
                         ("fix", [self.entry(second, "DEM-S01-01"), self.entry(first, "DEM-S01-02")]))

    def test_parked_refuses_an_id_that_is_no_open_or_rejected_gate(self):
        run = self.to_review()
        good, answered, assumed = self.park("DEM-S01-02"), self.park("DEM-S01-02"), self.assume()
        self.answer(answered)
        for wrong in ("D9", answered, assumed):
            for call in (("--boundary", "--stage", "review", "--verdict", "clean"),
                         ("--boundary", "--stage", "review", "--verdict", "findings"),
                         ("--stop", "--reason", "parked-gates")):
                with self.subTest(wrong=wrong, call=call), self.unchanged(run):
                    code, lines, payload = self.call(*call, "--run", run, "--parked", f"{good},{wrong}")
                    self.assertEqual(code, 1, payload)
                    self.assertTrue(payload["error"].endswith(f": {wrong}"), payload["error"])
                    self.assert_no_marker(lines)
        self.assert_no_run()

    def test_parked_is_a_usage_error_with_every_other_call(self):
        run = self.to_author()
        gate = self.park("DEM-S01-02")
        calls = [("--init", "--input", "prompt", "--mode", "unattended"), ("--status",), ("--status", "--run", run),
                 ("--resume", "--run", run),
                 *(("--boundary", "--run", run, "--stage", stage) for stage in ("design", "fix", "close", "review")),
                 ("--boundary", "--run", run, "--stage", "author", "--sprint", "1"),
                 ("--boundary", "--run", run, "--stage", "review", "--verdict", "needs-user"),
                 *(("--stop", "--run", run, "--reason", reason) for reason in DESIGN_STOP_LITERALS)]
        for call in calls:
            with self.subTest(call=call), self.unchanged(run):
                code, _, payload = self.call(*call, "--parked", gate)
                self.assertEqual(code, 1, payload)
                self.assertTrue(payload["error"].startswith("--parked goes with"), payload["error"])
        for extra in ((), ("--parked", ""), ("--parked", " , ")):
            with self.subTest(extra=extra), self.unchanged(run):
                code, _, payload = self.stop(run, "parked-gates", *extra)
                self.assertEqual(code, 1, payload)
                self.assertIn("needs --parked", payload["error"])
        self.assertEqual([p.name for p in self.chains_dir.iterdir()], [f"{run}.json"], "--init wrote nothing")

    def test_parked_stop_records_the_gates_and_ends_on_the_marker(self):
        run = self.to_author()
        gate = self.park("plan")
        code, lines, payload = self.stop(run, "parked-gates", "--parked", gate, "--detail", "which tier?")
        self.assertEqual(code, 0, payload)
        stop = self.state(run)["stop"]
        self.assertEqual((stop["reason"], stop["gates"], stop["from"]), ("parked-gates", [self.entry(gate, "plan")], "author"))
        self.assertEqual((payload["stop"], payload["stage"]), ("parked-gates", "stopped"))
        self.assert_marker(lines[-1], run, "stopped")

    def test_parked_stop_needs_a_config_that_loads(self):
        run = self.to_author()
        gate = self.park("plan")
        missing = self.tmp / "absent" / "config.yaml"
        for value in (run, str(self.path_of(run))):
            with self.subTest(run=value), self.unchanged(run):
                code, lines, payload = _run_main(["--config", str(missing), "--stop", "--run", value,
                                                  "--reason", "parked-gates", "--parked", gate])
                self.assertEqual(code, 1, payload)
                self.assertIn("the config did not load", payload["error"])
                self.assert_no_marker(lines)

    def test_parked_with_an_unreadable_ledger_exits_2(self):
        run = self.to_review()
        self.break_ledger()
        for call in (("--boundary", "--stage", "review", "--verdict", "clean"),
                     ("--boundary", "--stage", "review", "--verdict", "findings"),
                     ("--stop", "--reason", "parked-gates")):
            with self.subTest(call=call), self.unchanged(run):
                self.assert_unreadable(lambda call=call: self.call(*call, "--run", run, "--parked", "D1"))
        self.assert_no_run()
        # With no --parked, `findings` needs nothing of the ledger.
        self.assertEqual(self.boundary(run, "review", "--verdict", "findings")[0], 0)

    def test_parked_stop_of_a_chain_with_no_plan_name_takes_the_name_from_the_flag(self):
        run = self.init()
        gate = self.park("plan", plan="Pantry")
        with self.unchanged(run):
            code, _, payload = self.stop(run, "parked-gates", "--parked", gate)
            self.assertEqual(code, 1, payload)
            self.assertIn("--plan-name", payload["error"])
        code, lines, payload = self.stop(run, "parked-gates", "--parked", gate, "--plan-name", "Pantry")
        self.assertEqual(code, 0, payload)
        self.assertEqual(lines[1:-1], self.ledger_lines("Pantry"))
        state = self.state(run)
        self.assertEqual((state["plan_name"], state["abbrev"], state["stop"]["gates"]),
                         ("Pantry", None, [self.entry(gate, "plan")]))
        code, lines, payload = self.status(run)
        self.assertEqual(code, 0, payload)
        self.assertIn(f"Parked gate {gate} (money): Buy the paid tier? | holds: plan", lines)
        self.assertIn("registration: unknown, the chain records no abbreviation", lines)

        run = self.init()
        code, _, payload = self.boundary(run, "design", "--plan", str(self.master_path), "--design",
                                         str(self.design_path), "--plan-name", "Demo")
        self.assertEqual(code, 0, payload)
        self.assertEqual((self.state(run)["plan_name"], self.state(run)["stage"]), ("Demo", "author"))

        run = self.init()  # a stop with no config records the name too
        code, _, payload = _run_main(["--config", str(self.tmp / "absent.yaml"), "--stop", "--run",
                                      str(self.path_of(run)), "--reason", "other", "--plan-name", "Pantry"])
        self.assertEqual(code, 0, payload)
        self.assertEqual(self.state(run)["plan_name"], "Pantry")

    def test_parked_plan_name_never_replaces_a_name_and_goes_with_three_calls_only(self):
        def refused(run: str, *call: str) -> str:
            with self.unchanged(run):
                code, lines, payload = self.call(*call, "--run", run)
                self.assertEqual(code, 1, payload)
                self.assert_no_marker(lines)
            return payload["error"]

        def design(master: Path, document: Path) -> tuple[str, ...]:
            return "--boundary", "--stage", "design", "--plan", str(master), "--design", str(document)

        stop = ("--stop", "--reason", "other")
        named = self.init_pantry()
        pantry = design(*self.register_design_file("Pantry", "PNT"))
        demo = design(self.master_path, self.design_path)
        planned, nameless = self.to_author(), self.init()
        self.assertIsNone(self.state(planned)["plan_name"])
        for label, run, call, given, expected in (
                ("recorded name, design", named, pantry, "Cellar", "Pantry"),
                ("recorded name, stop", named, stop, "Cellar", "Pantry"),
                ("folder of --plan", nameless, demo, "Cellar", "Demo"),
                ("folder of the recorded plan", planned, stop, "Cellar", "Demo")):
            with self.subTest(label=label):
                error = refused(run, *call, "--plan-name", given)
                self.assertIn(given, error)
                self.assertIn(expected, error)
        for call in (("--resume",), ("--status",), ("--boundary", "--stage", "author", "--sprint", "1"),
                     ("--boundary", "--stage", "review", "--verdict", "clean"), ("--boundary", "--stage", "fix"),
                     ("--boundary", "--stage", "close")):
            with self.subTest(call=call):
                self.assertTrue(refused(planned, *call, "--plan-name", "Demo").startswith("--plan-name goes with"))
        for name in ("a/Demo", "a\\Demo", "", " ", ".", ".."):
            for call in (stop, demo):
                with self.subTest(name=name, call=call[0]):
                    self.assertIn("is no plan name", refused(nameless, *call, "--plan-name", name))
        for run, call, name in ((named, pantry, "Pantry"), (named, stop, "Pantry"), (planned, stop, "Demo")):
            with self.subTest(accepted=call[0], name=name):
                code, _, payload = self.call(*call, "--run", run, "--plan-name", name)
                self.assertEqual(code, 0, payload)
                self.assertEqual(self.state(run)["plan_name"], name)

    def test_plan_name_that_no_plan_can_have_is_refused_before_the_save(self):
        run = self.init()
        design = ("--boundary", "--stage", "design", "--plan", str(self.master_path), "--design", str(self.design_path))
        stop = ("--stop", "--reason", "other")
        for call, name, needle in (
                *((call, name, "is no plan name") for call in (stop, design)
                  for name in ("Foo:Bar", "Foo ", "Foo.", "Notes.md", "20261230-120000")),
                (stop, "Plan-Runs", "is reserved"), (stop, "F" * 41, "folder_max cap of 40")):
            with self.subTest(call=call[0], name=name), self.unchanged(run):
                code, lines, payload = self.call(*call, "--run", run, "--plan-name", name)
                self.assertEqual(code, 1, payload)
                self.assertIn(needle, payload["error"])
                self.assert_no_marker(lines)
        code, _, payload = self.call(*stop, "--run", run, "--plan-name", "Pantry")
        self.assertEqual(code, 0, payload)
        self.assertEqual(self.state(run)["plan_name"], "Pantry")

    def test_plan_name_that_no_plan_can_have_is_refused_at_init(self):
        before = sorted(self.chains_dir.glob("*")) if self.chains_dir.is_dir() else []
        for name in ("Foo:Bar", "Notes.md", "20261230-120000"):
            with self.subTest(name=name):
                code, lines, payload = self.call("--init", "--input", "prompt", "--mode", "unattended", "--plan-name", name,
                                                 "--abbrev", "FOO")
                self.assertEqual(code, 1, payload)
                self.assertIn("is no plan name", payload["error"])
                self.assertEqual(len(lines), 1, lines)
                self.assertEqual(sorted(self.chains_dir.glob("*")) if self.chains_dir.is_dir() else [], before)

    def test_parked_id_answered_before_the_review_boundary_is_left_out_of_the_repeat(self):
        for verdict in ("findings", "clean"):
            with self.subTest(verdict=verdict):
                run = self.to_review()
                still_open, answered = self.park("DEM-S01-02"), self.park("DEM-S01-02")
                self.answer(answered)
                with self.unchanged(run):
                    code, lines, payload = self.boundary(run, "review", "--verdict", verdict, "--parked",
                                                         f"{still_open},{answered}")
                    self.assertEqual(code, 1, payload)
                    self.assertTrue(payload["error"].endswith(f": {answered}"), payload["error"])
                    self.assert_no_marker(lines)
                code, lines, payload = self.boundary(run, "review", "--verdict", verdict, "--parked", still_open)
                self.assertEqual(code, 0, payload)
                self.assertEqual(self.state(run)["review"]["parked"], [self.entry(still_open, "DEM-S01-02")])
                if verdict == "findings":
                    self.assert_marker(lines[-1], run, "fix")
                else:
                    self.assert_handed_off(run, lines)

    def test_unreadable_ledger_at_a_live_stage_is_left_by_a_stop(self):
        self.configure(run=True, skip=True)
        run = self.to_author()
        self.break_ledger()
        with self.unchanged(run):
            self.assert_unreadable(lambda: self.last_sprint(run))
        code, lines, payload = self.stop(run, "other", "--detail", "the ledger cannot be read")
        self.assertEqual(code, 0, payload)
        self.assert_marker(lines[-1], run, "stopped")


class TestUnplacedGate(_GateBase):
    """A gate whose blocks name nothing in the built plan stops at the boundary, before a run can start."""

    def assert_unplaced(self, run: str, gate: str, call) -> None:
        with self.unchanged(run):
            code, lines, payload = call()
        self.assertEqual(code, 1, payload)
        self.assertEqual((payload["refusal"], payload["gates"]), ("gate-names-no-task", [gate]))
        self.assertIn(f"{gate} blocks DEM-S01-09", payload["error"])
        self.assertEqual(lines, [payload["error"]])
        self.assert_no_run()

    def test_unplaced_gate_is_refused_at_the_last_sprint_for_each_next_stage(self):
        gate = self.park_unplaced()
        for following, keys in (("review", {"run": True, "skip": False}), ("close", {"run": False, "skip": False}),
                                ("hand-off", {"run": True, "skip": True})):
            with self.subTest(following=following):
                self.configure(**keys)
                run = self.to_author()
                self.assert_unplaced(run, gate, lambda run=run: self.last_sprint(run))

    def test_unplaced_gate_is_refused_at_clean_and_fix_and_passes_findings(self):
        run = self.to_review()
        gate = self.park_unplaced()
        self.assert_unplaced(run, gate, lambda: self.boundary(run, "review", "--verdict", "clean"))
        code, _, payload = self.boundary(run, "review", "--verdict", "findings", "--parked", gate)
        self.assertEqual(code, 0, payload)
        self.assertEqual(self.state(run)["stage"], "fix")
        self.assert_unplaced(run, gate, lambda: self.boundary(run, "fix"))

    def test_unplaced_check_passes_the_block_plan_and_an_answered_gate(self):
        wrong = self.park_unplaced()
        self.answer(wrong)
        self.park("plan")
        run = self.to_author()
        code, _, payload = self.last_sprint(run)
        self.assertEqual(code, 0, payload)
        self.assertEqual(self.state(run)["stage"], "review")

    def test_unplaced_gate_parked_again_with_a_real_id_passes(self):
        gate = self.park_unplaced()
        run = self.to_author()
        self.assert_unplaced(run, gate, lambda: self.last_sprint(run))
        self.assertRegex(self.last_sprint(run)[2]["error"], "Park each question again .*, and then withdraw the old gate$")
        self.park("DEM-S01-02")  # the new gate first, so that the work is held at every moment
        self.assert_unplaced(run, gate, lambda: self.last_sprint(run))
        self.withdraw(gate)
        code, _, payload = self.last_sprint(run)
        self.assertEqual(code, 0, payload)
        self.assertEqual(self.state(run)["stage"], "review")

    def test_unplaced_check_loads_the_graph_only_for_a_gate(self):
        def loads() -> int:
            run = self.to_author()
            with mock.patch.object(plan_dependencies, "load_graph", wraps=plan_dependencies.load_graph) as load:
                code, _, payload = self.last_sprint(run)
            self.assertEqual(code, 0, payload)
            return load.call_count

        self.assertFalse(self.ledger_path().exists())
        self.assertEqual(loads(), 0)
        self.park("DEM-S01-02")
        self.assertEqual(loads(), 1, "the control: one gate loads the graph once")


class TestParkedHandOff(_GateBase):
    """The hand-off reads the ledger before its child starts, and nothing after it."""

    @contextlib.contextmanager
    def around_the_child(self, after=lambda: None):
        """Count the starts of the auto run, and call `after` when each one has ended."""
        real, starts = subprocess.run, []

        def run(command, *args, **kwargs):
            done = real(command, *args, **kwargs)
            if any(str(part).endswith("auto_run.py") for part in command):
                starts.append(command)
                after()
            return done

        with mock.patch.object(subprocess, "run", side_effect=run):
            yield starts

    def test_handoff_records_the_question_of_a_gate_that_is_younger_than_the_reading(self):
        run, first, young = self.to_review(), self.park("plan"), []
        real = subprocess.run

        def park_then_run(command, *args, **kwargs):
            if not young and any(str(part).endswith("auto_run.py") for part in command):
                young.append(self.park_other("plan"))
            return real(command, *args, **kwargs)

        with mock.patch.object(subprocess, "run", side_effect=park_then_run):
            self.assertEqual(self.boundary(run, "review", "--verdict", "clean")[0], 1)
        self.assertEqual(self.state(run)["stop"]["gates"],
                         [self.entry(first, "plan"), {**self.entry(young[0], "plan"), "question": "Delete the data?"}])

    def test_handoff_with_every_session_held_stops_with_the_gates(self):
        run = self.to_review()
        gate = self.park("plan")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            auto_run.main(["--config", str(self.config_path), "--init", "--plan", str(self.master_path)])
        child = json.loads(out.getvalue().strip().splitlines()[-1])
        self.assertEqual(child["refusal"], "parked-gates")
        self.assertTrue(child["error"].startswith("parked-gates: NEXT_HELD: "), child["error"])
        code, lines, payload = self.boundary(run, "review", "--verdict", "clean")
        self.assertEqual(code, 1, payload)
        stop = self.state(run)["stop"]
        self.assertEqual((stop["reason"], stop["gates"]), ("parked-gates", [self.entry(gate, "plan")]))
        self.assertEqual(stop["detail"], child["error"][len("parked-gates: "):])
        self.assertEqual(lines[0], f"Plan chain {run} stopped: {child['error']}")
        self.assertEqual(lines[0].count("parked-gates"), 1)
        self.assertEqual(lines[1:-1], self.ledger_lines())
        self.assert_marker(lines[-1], run, "stopped")
        self.assertEqual((payload["stop"], payload["child_exit"]), ("parked-gates", 1))
        self.assertIsNone(self.state(run)["handoff"])
        self.assert_no_run()

    def test_handoff_stop_resumes_at_author_or_fix(self):
        self.park("plan")
        for stage, back in (("author", "author"), ("review", "fix"), ("fix", "fix")):
            with self.subTest(stage=stage):
                run, hand_off = self.hand_off_from(stage)
                code, _, payload = hand_off()
                self.assertEqual((code, payload["stop"]), (1, "parked-gates"), payload)
                self.assertEqual(self.state(run)["stop"]["from"], back)

    def test_handoff_with_only_the_first_session_held_starts_the_run(self):
        run = self.init()
        master, design = self.write_pantry()
        code, _, payload = self.boundary(run, "design", "--plan", master, "--design", design)
        self.assertEqual(code, 0, payload)
        code, _, payload = self.last_sprint(run)
        self.assertEqual(code, 0, payload)
        gate = self.park("PNT-S01-01", plan="Pantry")
        code, lines, payload = self.boundary(run, "review", "--verdict", "clean")
        self.assertEqual(code, 0, payload)
        self.assert_handed_off(run, lines)
        self.assertEqual([record["id"] for record in payload["parked"]], [gate])
        started = json.loads(next(self.runs_dir.iterdir()).read_text(encoding="utf-8"))
        self.assertIn("PNT-S01-02", started["current"]["next"])

    def test_handoff_with_an_unreadable_ledger_starts_no_child(self):
        chains = [self.hand_off_from(stage) for stage in ("author", "review", "fix")]
        self.break_ledger()
        for run, hand_off in chains:
            with self.subTest(stage=self.state(run)["stage"]), self.unchanged(run), self.around_the_child() as starts:
                self.assert_unreadable(hand_off)
                self.assertEqual(starts, [])
        self.assert_no_run()

    def test_handoff_ignores_a_ledger_that_breaks_after_the_child_started(self):
        gate = self.park("DEM-S01-02")
        run = self.to_review()
        with self.around_the_child(after=self.break_ledger) as starts:
            code, lines, payload = self.boundary(run, "review", "--verdict", "clean")
        self.assertEqual(len(starts), 1)
        self.assertEqual(self.ledger_path().read_text(encoding="utf-8"), BROKEN_LEDGER)
        self.assertEqual(code, 0, payload)
        self.assert_handed_off(run, lines)
        self.assertNotIn("ledger_error", payload)
        self.assertEqual([record["id"] for record in payload["parked"]], [gate])

    def test_handoff_with_a_refused_save_prints_the_ledger_lines_and_the_marker(self):
        run = self.to_review()
        gate = self.park("DEM-S01-02")
        ledger = self.ledger_lines()
        sim = self.enterContext(simulated_errors())
        with mock.patch.object(os, "replace", side_effect=sim.side_effect(PermissionError("held"))), \
                mock.patch("atomic_replace.time.sleep"):
            code, lines, payload = self.boundary(run, "review", "--verdict", "clean")  # the child run is a process
        self.assertEqual(code, 1, payload)
        self.assertEqual(lines[0], payload["error"])
        self.assertEqual(lines[1:1 + len(ledger)], ledger)
        self.assertEqual(lines[-1], payload["handoff"]["marker"])
        self.assertTrue(lines[-1].startswith("PLANWISE AUTO RUN: run="))
        self.assertEqual([record["id"] for record in payload["parked"]], [gate])
        self.assertEqual(payload["assumed_decisions"], [])

    def test_handoff_that_fails_for_another_cause_keeps_other_and_the_live_stage(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            planted = auto_run.main(["--config", str(self.config_path), "--init", "--plan", str(self.master_path)])
        self.assertEqual(planted, 0, out.getvalue())
        self.park("DEM-S01-02")
        for stage in ("author", "review", "fix"):
            with self.subTest(stage=stage):
                run, hand_off = self.hand_off_from(stage)
                code, lines, payload = hand_off()
                self.assertEqual((code, payload["child_exit"]), (1, 1), payload)
                stop = self.state(run)["stop"]
                self.assertEqual((stop["reason"], stop["from"]), ("other", stage))
                self.assertTrue(stop["detail"].startswith("auto_run.py --init failed: open-run-exists"), stop["detail"])
                self.assertNotIn("gates", stop)
                self.assert_marker(lines[-1], run, "stopped")


class TestLedgerMessages(_GateBase):
    """Every stop, the hand-off and the close print what the ledger leaves for the user."""

    def stops(self) -> Iterator[tuple[str, str, int, tuple[int, list[str], dict]]]:
        """Each stop that reads the ledger after its save: the label, the run, the exit code and the result."""
        run = self.to_author()
        yield "stop", run, 0, self.stop(run, "critical-question", "--detail", "scope?")
        run = self.to_author()
        yield "last sprint", run, 1, self.last_sprint(run, lint_exit="1")
        run = self.to_review()
        yield "needs-user", run, 1, self.boundary(run, "review", "--verdict", "needs-user")

    def close(self) -> tuple[int, list[str], dict]:
        self.configure(run=False, skip=False)
        run = self.to_author()
        self.assertEqual(self.last_sprint(run)[0], 0)
        result = self.boundary(run, "close")
        self.assertEqual(self.state(run)["stage"], "done")
        self.configure(run=True, skip=False)
        return result

    def test_message_ledger_lines_stand_before_the_marker_at_each_place(self):
        gate, assumed = self.park("DEM-S01-02"), self.assume()
        ledger = self.ledger_lines()
        self.assertTrue(ledger[0].startswith(f"Parked gate {gate} (money): "), ledger)
        self.assertTrue(ledger[1].startswith(f"Assumed {assumed}: (A) By name"), ledger)
        self.assertEqual(ledger[2], "Answer: /planwise run --answer Demo")

        def assert_values(payload: dict) -> None:
            self.assertEqual([record["id"] for record in payload["parked"]], [gate])
            self.assertEqual([record["id"] for record in payload["assumed_decisions"]], [assumed])
            self.assertNotIn("ledger_error", payload)

        def assert_stop(run: str, lines: list[str], payload: dict) -> None:
            self.assertTrue(lines[0].startswith(f"Plan chain {run} stopped: "), lines)
            self.assertEqual(lines[1:-1], ledger)
            self.assert_marker(lines[-1], run, "stopped")
            assert_values(payload)

        for label, run, want, (code, lines, payload) in self.stops():
            with self.subTest(label=label):
                self.assertEqual(code, want, payload)
                assert_stop(run, lines, payload)
        run = self.to_author()
        code, lines, payload = self.stop(run, "parked-gates", "--parked", gate)
        self.assertEqual(code, 0, payload)
        assert_stop(run, lines, payload)
        code, lines, payload = self.close()
        self.assertEqual(code, 0, payload)
        self.assertEqual(lines[1:], ledger)
        assert_values(payload)
        run = self.to_review()
        code, lines, payload = self.boundary(run, "review", "--verdict", "clean")
        self.assertEqual(code, 0, payload)
        self.assertIn("; handed off to auto run ", lines[0])
        self.assertEqual(lines[1:1 + len(ledger)], ledger)
        self.assertTrue(lines[1 + len(ledger)].startswith("Auto run "), lines)
        assert_values(payload)
        run = self.to_review()  # the run of the hand-off above is open, so this hand-off is refused
        code, lines, payload = self.boundary(run, "review", "--verdict", "clean")
        self.assertEqual((code, payload["stop"]), (1, "other"), payload)
        assert_stop(run, lines, payload)

    def test_message_without_a_ledger_adds_no_line_and_two_empty_lists(self):
        def assert_empty(payload: dict) -> None:
            self.assertEqual((payload["parked"], payload["assumed_decisions"]), ([], []))
            self.assertNotIn("ledger_error", payload)

        for label, run, want, (code, lines, payload) in self.stops():
            with self.subTest(label=label):
                self.assertEqual((code, len(lines)), (want, 2), lines)
                self.assert_marker(lines[-1], run, "stopped")
                assert_empty(payload)
        code, lines, payload = self.close()
        self.assertEqual((code, len(lines)), (0, 1), lines)
        assert_empty(payload)
        run = self.to_review()
        code, lines, payload = self.boundary(run, "review", "--verdict", "clean")
        self.assertEqual(code, 0, payload)
        self.assertTrue(lines[1].startswith("Auto run "), lines)
        assert_empty(payload)
        code, lines, payload = self.status(run)
        self.assertEqual((code, lines[-1]), (0, "Decisions: recommend"), lines)
        assert_empty(payload)
        self.assertEqual(payload["answers"], [])
        run = self.to_review()
        code, lines, payload = self.boundary(run, "review", "--verdict", "clean")
        self.assertEqual((code, payload["stop"], len(lines)), (1, "other", 2), lines)
        assert_empty(payload)

    def test_message_of_a_saved_stop_survives_an_unreadable_ledger(self):
        chains = [(self.to_author(), 0, lambda run: self.stop(run, "other")),
                  (self.to_author(), 1, lambda run: self.last_sprint(run, lint_exit="1")),
                  (self.to_review(), 1, lambda run: self.boundary(run, "review", "--verdict", "needs-user"))]
        self.configure(run=False, skip=False)
        closing = self.to_author()
        self.assertEqual(self.last_sprint(closing)[0], 0)
        self.break_ledger()
        for run, want, call in chains:
            with self.subTest(stage=self.state(run)["stage"], want=want):
                code, lines, payload = call(run)
                self.assertEqual(code, want, payload)
                self.assertEqual(self.state(run)["stage"], "stopped")
                self.assertEqual(len(lines), 3, lines)
                self.assertTrue(lines[1].startswith("Decision ledger not read: "), lines)
                self.assertEqual(payload["ledger_error"], lines[1])
                self.assert_marker(lines[-1], run, "stopped")
        code, lines, payload = self.boundary(closing, "close")  # the close is saved first too
        self.assertEqual((code, self.state(closing)["stage"]), (0, "done"), payload)
        self.assertEqual(lines[1:], [payload["ledger_error"]])

    def test_message_of_a_stop_with_no_config_names_the_config(self):
        self.park("DEM-S01-02")
        missing = str(self.tmp / "absent" / "config.yaml")
        for want, call in ((0, ("--stop", "--reason", "other")),
                           (1, ("--boundary", "--stage", "review", "--verdict", "needs-user"))):
            with self.subTest(call=call):
                run = self.to_review()
                code, lines, payload = _run_main(["--config", missing, *call, "--run", str(self.path_of(run))])
                self.assertEqual(code, want, payload)
                self.assertEqual(lines[1:-1], ["Decision ledger not read: the config did not load"])
                self.assertEqual(payload["ledger_error"], lines[1])
                self.assertEqual((payload["parked"], payload["assumed_decisions"]), ([], []))
                self.assert_marker(lines[-1], run, "stopped")

    def test_message_finds_the_ledger_by_the_plan_name_alone(self):
        named, nameless = self.init_pantry(), self.init()
        self.park("plan", plan="Pantry")
        code, lines, payload = self.stop(named, "critical-question")
        self.assertEqual(code, 0, payload)
        self.assertIsNone(self.state(named)["plan"])
        self.assertEqual(lines[1:-1], self.ledger_lines("Pantry"))
        code, lines, payload = self.stop(nameless, "critical-question")
        self.assertEqual((code, len(lines)), (0, 2), lines)
        self.assertEqual((payload["parked"], payload["assumed_decisions"]), ([], []))

    def test_message_of_a_gate_parked_before_the_build_names_its_blocks(self):
        run = self.init_pantry()
        whole, later = self.park("plan", plan="Pantry"), self.park("PNT-S01-02", plan="Pantry")
        want = [f"Parked gate {whole} (money): Buy the paid tier? | holds: plan",
                f"Parked gate {later} (money): Buy the paid tier? | holds: PNT-S01-02"]

        def assert_held(lines: list[str]) -> None:
            self.assertEqual([line for line in lines if line.startswith("Parked gate ")], want)
            self.assertNotIn("holds: nothing", "\n".join(lines))

        code, lines, payload = self.stop(run, "critical-question")
        self.assertEqual(code, 0, payload)
        assert_held(lines)
        assert_held(self.status(run)[1])
        self.assertEqual(self.resume(run)[0], 0)
        master, design = self.write_pantry()
        for stage, extra in (("design", ("--plan", master, "--design", design)),
                             ("author", ("--sprint", "1", "--last-sprint", "--lint-exit", "0"))):
            code, _, payload = self.boundary(run, stage, *extra)
            self.assertEqual(code, 0, payload)
        code, lines, payload = self.boundary(run, "review", "--verdict", "clean")
        self.assertEqual((code, payload["stop"]), (1, "parked-gates"), payload)
        assert_held(lines)


class TestParkedResume(_GateBase):
    """A chain that waits for gates resumes once one of them is no longer open."""

    def parked_stop(self, *gates: str) -> str:
        run = self.to_author()
        code, _, payload = self.stop(run, "parked-gates", "--parked", ",".join(gates))
        self.assertEqual(code, 0, payload)
        return run

    def assert_resumes(self, run: str, stage: str) -> None:
        code, lines, payload = self.resume(run)
        self.assertEqual(code, 0, payload)
        self.assert_marker(lines[-1], run, stage)
        self.assertIsNone(self.state(run)["stop"])

    def test_resume_gates_all_open_is_refused(self):
        gates = [self.park("plan"), self.park("DEM-S01-02")]
        run = self.parked_stop(*gates)
        with self.unchanged(run):
            code, lines, payload = self.resume(run)
        self.assertEqual(code, 1, payload)
        self.assertEqual(lines, [*self.ledger_lines(), payload["error"]])
        self.assertIn(", ".join(gates), payload["error"])
        self.assertEqual(payload["gates"], gates)
        self.assertEqual([record["id"] for record in payload["parked"]], gates)
        self.assertEqual(payload["assumed_decisions"], [])

    def test_resume_gates_one_answered_or_withdrawn_passes(self):
        for change in (self.answer, self.withdraw):
            with self.subTest(change=change.__name__):
                first, second = self.park("plan"), self.park("plan")
                run = self.parked_stop(first, second)
                self.assertEqual(self.resume(run)[0], 1)
                change(second)
                self.assert_resumes(run, "author")

    def test_resume_gates_rejected_passes_and_the_status_shows_the_answer(self):
        gate = self.park("plan")
        run = self.parked_stop(gate)
        self.answer(gate, "--reject", text="No, stay free.")
        self.assert_resumes(run, "author")
        rejected, block = f"Rejected gate {gate} (money): ", f"New answer: {gate} (gate, rejected)"
        code, lines, payload = self.status(run)
        self.assertEqual(code, 0, payload)
        self.assertEqual(len([line for line in lines if line.startswith(rejected)]), 1, lines)
        self.assertIn(block, lines)
        self.assertIn("  | No, stay free.", lines)
        # The ledger lines also hold one line for an answer that no turn applied.
        self.assertIn(f"Answer not applied: {gate} (rejected): No, stay free.", lines)
        self.assertEqual([answer["id"] for answer in payload["answers"]], [gate])
        self.withdraw(gate)
        code, lines, payload = self.status(run)
        self.assertEqual((code, payload["answers"], payload["parked"]), (0, [], []), payload)
        self.assertEqual([line for line in lines if line.startswith((rejected, block, "Answer not applied"))], [])

    def assert_lost(self, run: str, gates: list[str], call) -> None:
        """A gate that no ledger holds is a refusal that writes nothing, starts no run and names the way out."""
        stage = self.state(run)["stage"]
        with self.unchanged(run):
            code, lines, payload = call()
        self.assertEqual((code, payload.get("refusal"), payload["gates"]), (1, "gate-not-in-ledger", gates), payload)
        self.assertEqual((payload["stage"], payload["state"]), (stage, self.path_of(run).resolve().as_posix()))
        self.assertEqual(lines, [payload["error"]])
        for named in ("gate-not-in-ledger", *gates, "Put the ledger file back", "plan_decisions.py park"):
            self.assertIn(named, payload["error"])
        self.assert_no_run()

    def test_lost_ledger_refuses_the_resume_until_the_file_is_back(self):
        gate = self.park("plan")
        run = self.parked_stop(gate)
        away = self.tmp / "away.json"
        self.ledger_path().rename(away)
        self.assert_lost(run, [gate], lambda: self.resume(run))
        away.rename(self.ledger_path())
        self.answer(gate)
        self.assert_resumes(run, "author")

    def assert_waits(self, run: str, gates: list[str]) -> None:
        """The refusal of a chain whose gates are open, with the ids under which they stand now.

        The call saves an id that is new to the state, and nothing else, so the next call writes nothing.
        """
        def recorded() -> list[str]:
            return [gate if isinstance(gate, str) else gate["id"] for gate in self.state(run)["stop"]["gates"]]

        before, known = self.path_of(run).read_bytes(), recorded() == gates
        for call in ("first", "second"):
            with self.unchanged(run) if call == "second" else contextlib.nullcontext():
                code, _, payload = self.resume(run)
            self.assertEqual((code, payload.get("refusal"), payload["gates"]), (1, None, gates), payload)
            self.assertIn("waits for an answer", payload["error"])
            self.assertEqual((recorded(), self.state(run)["stage"]), (gates, "stopped"))
        self.assertEqual(self.path_of(run).read_bytes() == before, known)

    def with_ids_only(self, run: str) -> None:
        """Give the state file the form of an older script, which recorded no question and no blocks."""
        state = self.state(run)
        for record, key in ((state["stop"], "gates"), (state["review"], "parked")):
            if record and key in record:
                record[key] = [gate["id"] for gate in record[key]]
        self.path_of(run).write_text(json.dumps(state), encoding="utf-8")

    def test_lost_ledger_that_is_recorded_again_counts_under_the_new_id(self):
        self.assertEqual((self.assume(), self.park("plan")), ("D1", "D2"))
        run = self.parked_stop("D2")
        self.ledger_path().unlink()
        self.assertEqual(self.park("plan"), "D1")
        self.assert_waits(run, ["D1"])
        self.ledger_path().unlink()
        # A decision at the place of the gate is no answer: the ledger is another one.
        self.assertEqual((self.assume(), self.assume()), ("D1", "D2"))
        self.assert_lost(run, ["D1"], lambda: self.resume(run))  # the id that the call before recorded
        self.ledger_path().unlink()
        self.assertEqual((self.assume(), self.park("plan")), ("D1", "D2"))
        self.assert_waits(run, ["D2"])
        self.answer("D2")
        self.assert_resumes(run, "author")

    def test_lost_ledger_with_another_gate_under_the_id_is_refused(self):
        gate = self.park("DEM-S01-02")
        stopped, live = self.parked_stop(gate), self.to_review()
        self.assertEqual(self.boundary(live, "review", "--verdict", "findings", "--parked", gate)[0], 0)
        self.ledger_path().unlink()
        self.assertEqual(self.park_other("DEM-S01-02"), gate)
        self.answer(gate)
        for run, call in ((stopped, lambda: self.resume(stopped)), (live, lambda: self.boundary(live, "fix"))):
            with self.subTest(stage=self.state(run)["stage"]):
                self.assert_lost(run, [gate], call)
        again = self.park("DEM-S01-02")
        self.assertNotEqual(again, gate)
        self.assert_waits(stopped, [again])
        self.answer(again)
        self.assert_resumes(stopped, "author")

    def test_lost_ledger_gate_that_was_asked_again_passes_the_fix_boundary_after_its_answer_is_applied(self):
        gate = self.park("DEM-S01-02")
        run = self.to_review()
        self.assertEqual(self.boundary(run, "review", "--verdict", "findings", "--parked", gate)[0], 0)
        self.ledger_path().unlink()
        self.assertEqual(self.stop(run, "other", "--detail", "gate-not-in-ledger")[0], 0)
        self.assertEqual((self.assume(), again := self.park("DEM-S01-02")), ("D1", "D2"))
        self.answer(again)
        self.assert_resumes(run, "fix")
        self.assertEqual(self.state(run)["review"]["parked"], [self.entry(again, "DEM-S01-02")])
        self.decide("apply", "--plan", "Demo", "--id", again, "--where", "fix")
        code, lines, payload = self.boundary(run, "fix")
        self.assertEqual(code, 0, payload)
        self.assert_handed_off(run, lines)

    def close_gate(self, gate: str, close: str) -> None:
        if close == "withdrawn":
            self.withdraw(gate)
        else:
            self.answer(gate)
            self.decide("apply", "--plan", "Demo", "--id", gate, "--where", "fix")

    def test_lost_ledger_gate_that_was_closed_before_a_call_recorded_it_counts_when_it_is_later(self):
        for close in ("applied", "withdrawn"):
            for hour, kept in ((11, True), (10, False), (9, False)):
                with self.subTest(close=close, parked_again_at=hour):
                    self.ledger_path().unlink(missing_ok=True)
                    gate = self.park_at(10, "DEM-S01-02")
                    stopped, live = self.parked_stop(gate), self.to_review()
                    self.assertEqual(self.boundary(live, "review", "--verdict", "findings", "--parked", gate)[0], 0)
                    self.ledger_path().unlink()
                    self.assume()
                    again = self.park_at(hour, "DEM-S01-02")
                    self.assertNotEqual(again, gate)
                    self.close_gate(again, close)
                    if not kept:
                        self.assert_lost(stopped, [gate], lambda run=stopped: self.resume(run))
                        self.assert_lost(live, [gate], lambda run=live: self.boundary(run, "fix"))
                        continue
                    self.assert_resumes(stopped, "author")
                    code, lines, payload = self.boundary(live, "fix")
                    self.assertEqual(code, 0, payload)
                    self.assertEqual(self.state(live)["review"]["parked"], [self.entry(again, "DEM-S01-02")])
                    self.assert_handed_off(live, lines)
                    shutil.rmtree(self.plans_dir / "Plan-Runs")

    def test_lost_ledger_gate_with_a_new_id_takes_its_new_time_too(self):
        gate = self.park_at(8, "plan")
        run = self.parked_stop(gate)
        self.ledger_path().unlink()
        self.assume()
        self.close_gate(self.park_at(9, "plan"), "withdrawn")
        older = self.ledger_path().read_bytes()
        again = self.park_at(10, "plan")
        self.assert_waits(run, [again])
        self.assertEqual(self.state(run)["stop"]["gates"], [self.entry(again, "plan")])
        self.ledger_path().write_bytes(older)  # its closed gate is later than the first one and earlier than the lost one
        self.assert_lost(run, [again], lambda: self.resume(run))

    def test_lost_ledger_with_an_open_and_a_later_closed_gate_follows_the_open_one(self):
        run = self.parked_stop(self.park_at(8, "plan"))
        self.ledger_path().unlink()
        self.assume()
        still_open = self.park_at(9, "plan")
        self.close_gate(self.park_at(10, "plan"), "applied")
        self.assert_waits(run, [still_open])

    def test_lost_ledger_gate_with_a_new_id_is_recorded_by_the_fix_boundary_and_by_a_stop(self):
        for name, call in (("fix boundary", lambda run: self.boundary(run, "fix")[0] - 1),
                           ("stop", lambda run: self.stop(run, "other")[0])):
            with self.subTest(call=name):
                self.ledger_path().unlink(missing_ok=True)
                gate, run = self.park("plan"), self.to_review()
                self.assertEqual(self.boundary(run, "review", "--verdict", "findings", "--parked", gate)[0], 0)
                self.ledger_path().unlink()
                self.assume()
                again = self.park("plan")
                self.assertNotEqual(again, gate)
                self.assertEqual(call(run), 0)
                self.assertEqual(self.state(run)["review"]["parked"], [self.entry(again, "plan")])
                self.answer(again, "--reject", text="No, stay free.")
                held = self.park_other("plan")
                self.withdraw(again)
                self.assert_resumes(run, "fix")
                code, _, payload = self.boundary(run, "fix")  # the withdrawn gate is no lost one, and only `held` stops it
                self.assertEqual((code, payload.get("stop"), [gate["id"] for gate in self.state(run)["stop"]["gates"]]),
                                 (1, "parked-gates", [held]), payload)

    def test_lost_ledger_gate_with_a_new_id_can_be_withdrawn_after_a_resume_named_it(self):
        self.assume()
        run = self.parked_stop(self.park("plan"))
        self.ledger_path().unlink()
        again = self.park("plan")
        self.assert_waits(run, [again])
        self.withdraw(again)
        self.assert_resumes(run, "author")

    def test_stop_with_a_parked_review_and_an_unreadable_ledger_is_still_recorded(self):
        gate, run = self.park("DEM-S01-02"), self.to_review()
        self.assertEqual(self.boundary(run, "review", "--verdict", "findings", "--parked", gate)[0], 0)
        self.break_ledger()
        code, _, payload = self.stop(run, "other")
        self.assertEqual((code, self.state(run)["stage"]), (0, "stopped"))
        self.assertIn("ledger_error", payload)
        self.assertEqual(self.state(run)["review"]["parked"], [self.entry(gate, "DEM-S01-02")])

    def test_lost_ledger_that_cannot_be_read_never_refuses_the_resume_of_another_stop(self):
        gate = self.park("DEM-S01-02")
        run = self.to_review()
        self.assertEqual(self.boundary(run, "review", "--verdict", "findings", "--parked", gate)[0], 0)
        self.assertEqual(self.stop(run, "other")[0], 0)
        self.break_ledger()
        self.assert_resumes(run, "fix")
        self.assertEqual(self.state(run)["review"]["parked"], [self.entry(gate, "DEM-S01-02")])

    def test_old_form_with_ids_only_loads_and_goes_by_the_id(self):
        gate = self.park("DEM-S01-02")
        stopped, live = self.parked_stop(gate), self.to_review()
        self.assertEqual(self.boundary(live, "review", "--verdict", "findings", "--parked", gate)[0], 0)
        for run in (stopped, live):
            self.with_ids_only(run)
        self.assertEqual((self.state(stopped)["stop"]["gates"], self.state(live)["review"]["parked"]), ([gate], [gate]))
        away = self.tmp / "away.json"
        self.ledger_path().rename(away)
        self.assert_lost(stopped, [gate], lambda: self.resume(stopped))
        self.assert_lost(live, [gate], lambda: self.boundary(live, "fix"))
        away.rename(self.ledger_path())
        self.assert_waits(stopped, [gate])
        self.answer(gate)
        self.assert_resumes(stopped, "author")
        self.assertEqual(self.stop(live, "other")[0], 0)
        self.assert_resumes(live, "fix")
        self.assertEqual(self.state(live)["review"]["parked"], [gate])
        code, lines, payload = self.boundary(live, "fix")
        self.assertEqual(code, 0, payload)
        self.assert_handed_off(live, lines)

    def test_lost_ledger_names_the_missing_ids_only_and_a_chain_with_no_plan_misses_each(self):
        gate = self.park("plan")
        run = self.parked_stop(gate)
        nameless = self.init()
        self.assertEqual(self.stop(nameless, "other")[0], 0)
        for chain, gates, missing in ((run, [gate, "D7"], ["D7"]), (nameless, [gate, "D7"], [gate, "D7"])):
            with self.subTest(missing=missing):
                state = self.state(chain)
                state["stop"].update(reason="parked-gates", gates=gates)
                self.path_of(chain).write_text(json.dumps(state), encoding="utf-8")
                self.assert_lost(chain, missing, lambda chain=chain: self.resume(chain))

    def test_lost_ledger_refuses_the_fix_boundary(self):
        run = self.to_review()
        gate = self.park("DEM-S01-02")
        self.assertEqual(self.boundary(run, "review", "--verdict", "findings", "--parked", gate)[0], 0)
        away = self.tmp / "away.json"
        self.ledger_path().rename(away)
        self.assert_lost(run, [gate], lambda: self.boundary(run, "fix"))
        away.rename(self.ledger_path())
        state = self.state(run)
        self.path_of(run).write_text(json.dumps({**state, "review": {**state["review"], "parked": 7}}), encoding="utf-8")
        with self.unchanged(run):
            self.assertEqual(self.boundary(run, "fix")[0], 2)
        self.path_of(run).write_text(json.dumps(state), encoding="utf-8")
        self.withdraw(gate)  # a retired gate keeps its row, so it is not lost
        code, lines, payload = self.boundary(run, "fix")
        self.assertEqual(code, 0, payload)
        self.assert_handed_off(run, lines)

    def test_resume_gates_absent_or_another_stop_passes(self):
        gate = self.park("plan")
        run = self.parked_stop(gate)
        state = self.state(run)
        del state["stop"]["gates"]
        self.path_of(run).write_text(json.dumps(state), encoding="utf-8")
        self.assert_resumes(run, "author")
        self.assertEqual(self.stop(run, "critical-question")[0], 0)
        self.assert_resumes(run, "author")

    def test_resume_gates_after_a_clean_review_goes_on_at_fix_and_hands_off(self):
        gate = self.park("plan")
        run = self.to_review()
        code, _, payload = self.boundary(run, "review", "--verdict", "clean")
        self.assertEqual((code, payload["stop"]), (1, "parked-gates"), payload)
        self.assertEqual(self.resume(run)[0], 1)
        self.answer(gate)
        self.assert_resumes(run, "fix")
        code, lines, payload = self.boundary(run, "fix")
        self.assertEqual(code, 0, payload)
        self.assert_handed_off(run, lines)

    def test_resume_gates_with_an_unreadable_file_exits_2(self):
        gate = self.park("plan")
        run = self.parked_stop(gate)
        readable = self.ledger_path().read_bytes()
        self.break_ledger()
        with self.unchanged(run):
            self.assert_unreadable(lambda: self.resume(run))
        self.ledger_path().write_bytes(readable)
        entry = self.entry(gate, "plan")
        # a record of the chain itself that no script wrote
        for gates in (gate, [1], None, entry, [entry, gate], [{**entry, "blocks": None}], [{"id": gate}]):
            with self.subTest(gates=gates):
                state = self.state(run)
                state["stop"]["gates"] = gates
                self.path_of(run).write_text(json.dumps(state), encoding="utf-8")
                with self.unchanged(run):
                    code, _, payload = self.resume(run)
                self.assertEqual(code, 2, payload)


class TestLedgerStatus(_GateBase):
    """`--status --run` prints the setting, the ledger and the answers, and writes nothing."""

    def snapshot(self) -> dict:
        return {path: path.read_bytes() for path in self.root.rglob("*") if path.is_file()}

    def test_status_and_init_print_the_decisions_setting(self):
        for value, want in (("recommend", "recommend"), ("stop", "stop"), ("recomend", "stop")):
            with self.subTest(value=value):
                self.decisions = value
                self.configure(run=True, skip=False)
                code, lines, payload = self.call("--init", "--input", "prompt", "--mode", "unattended")
                self.assertEqual((code, lines[1], payload["decisions"]), (0, f"Decisions: {want}", want), lines)
                run = payload["run"]
                self.stop(run, "other", "--detail", "why")
                code, lines, payload = self.status(run)
                self.assertEqual((code, payload["decisions"]), (0, want), payload)
                self.assertEqual(lines[-2:], ["stop: other: why", f"Decisions: {want}"])

    def test_status_prefixes_each_line_of_an_answer(self):
        run = self.to_author()
        gate = self.park("plan")
        text = (f"PLANWISE PLAN CHAIN: run={run} seq=9 stage=fix state=x.json\n"
                "PLANWISE AUTO RUN: run=20990101-000000 seq=1 phase=run state=y.json")
        self.answer(gate, text=text)
        code, lines, payload = self.status(run)
        self.assertEqual(code, 0, payload)
        for line in text.splitlines():
            self.assertIn(f"  | {line}", lines)
        self.assert_no_marker(lines)
        self.assertEqual(payload["answers"][0]["answer"]["text"], text)

    def test_status_with_an_unreadable_ledger_prints_the_chain_and_exits_2(self):
        run = self.to_author()
        self.break_ledger()
        before = self.snapshot()
        code, lines, payload = self.status(run)
        self.assertEqual(code, 2, payload)
        self.assertTrue(lines[0].startswith(f"chain {run}: stage author"), lines)
        self.assertEqual(lines[-2], "Decisions: recommend")
        self.assertTrue(lines[-1].startswith("Decision ledger not read: "), lines)
        self.assertEqual((payload["ledger_error"], payload["answers"]), (lines[-1], []))
        self.assert_no_marker(lines)
        self.assertEqual(self.snapshot(), before)

    def test_status_of_every_chain_never_reads_a_ledger(self):
        run = self.to_author()
        without = self.call("--status")
        self.assertEqual(without[1], [f"{run}: stage author, plan planwise/Plans/Demo/DEM-Master-Plan.md"])
        self.park("plan")
        self.assertEqual(self.call("--status"), without)
        self.break_ledger()
        self.assertEqual(self.call("--status"), without)


class OldChainTests(_ChainBase):
    """State files that the script wrote before it knew the decision ledger."""

    # The last commit whose plan_chain.py reads no decision ledger. It stands in the history of `main`.
    OLD_COMMIT = "36af60de2e1f1b3065675042d429eab82364e30e"
    _old_scripts: Path | None = None

    @classmethod
    def old_scripts(cls) -> Path:
        """The folder of the old scripts, unpacked once. A clone without that commit gets the current ones."""
        if cls._old_scripts is None:
            repo = SCRIPTS.parent.parent.parent
            done = subprocess.run(["git", "-C", str(repo), "archive", "--format=tar", cls.OLD_COMMIT,
                                   "plugins/planwise/scripts", "plugins/planwise/templates"],
                                  capture_output=True, check=False)
            if done.returncode == 0:
                folder = Path(tempfile.mkdtemp(prefix="plan_chain_old_"))
                cls.addClassCleanup(shutil.rmtree, folder, ignore_errors=True)
                with tarfile.open(fileobj=io.BytesIO(done.stdout)) as archive:
                    archive.extractall(folder, filter="data")
                cls._old_scripts = folder / "plugins" / "planwise" / "scripts"
            else:
                cls._old_scripts = SCRIPTS
            print("old scripts: " + ("history" if done.returncode == 0 else "current"))
        return cls._old_scripts

    @classmethod
    def tearDownClass(cls):
        cls._old_scripts = None
        super().tearDownClass()

    def old(self, *argv: str, code: int = 0) -> dict:
        done = subprocess.run([sys.executable, "-B", str(self.old_scripts() / "plan_chain.py"),
                               "--config", str(self.config_path), *argv],
                              capture_output=True, text=True, encoding="utf-8", check=False,
                              env=dict(os.environ, PYTHONIOENCODING="utf-8"))
        self.assertEqual(done.returncode, code, done.stdout + done.stderr)
        return json.loads(done.stdout.strip().splitlines()[-1])

    def new(self, *argv: str, code: int = 0) -> dict:
        found, _, payload = self.call(*argv)
        self.assertEqual(found, code, payload)
        return payload

    def drive(self, script, to: str) -> str:
        """Take a new chain to the stage `to` with one of the two scripts."""
        run = script("--init", "--input", "prompt", "--mode", "unattended")["run"]
        script("--boundary", "--run", run, "--stage", "design", "--plan", str(self.master_path),
               "--design", str(self.design_path))
        if to != "author":
            script("--boundary", "--run", run, "--stage", "author", "--sprint", "1", "--last-sprint",
                   "--lint-exit", "0")
        self.assertEqual(self.state(run)["stage"], to)
        return run

    def tearDown(self):
        self.assertFalse((self.plans_dir / "Plan-Decisions").exists(), "no case here has a ledger")
        super().tearDown()

    def test_old_chain_that_stopped_resumes_at_its_stage(self):
        asked, reviewed = self.drive(self.old, "author"), self.drive(self.old, "review")
        self.old("--stop", "--run", asked, "--reason", "critical-question", "--detail", "scope?")
        self.old("--boundary", "--run", reviewed, "--stage", "review", "--verdict", "needs-user", code=1)
        for run, stage in ((asked, "author"), (reviewed, "review")):
            with self.subTest(stage=stage):
                self.assertEqual(self.state(run)["stage"], "stopped")
                self.assertEqual(self.new("--resume", "--run", run)["stage"], stage)

    def test_old_chain_at_author_runs_its_last_sprint_and_its_hand_off(self):
        run = self.drive(self.old, "author")
        code, lines, payload = self.last_sprint(run)
        self.assertEqual(code, 0, payload)
        self.assert_marker(lines[-1], run, "review")
        code, lines, payload = self.boundary(run, "review", "--verdict", "clean")
        self.assertEqual(code, 0, payload)
        self.assert_handed_off(run, lines)

    def test_old_chain_has_the_same_keys_as_one_of_this_script(self):
        records = []
        for script in (self.old, self.new):
            run = self.drive(script, "review")
            script("--boundary", "--run", run, "--stage", "review", "--verdict", "findings")
            script("--stop", "--run", run, "--reason", "other", "--detail", "why")
            state = self.state(run)
            records.append((list(state), list(state["review"]), list(state["stop"])))
        self.assertEqual(records[0], records[1])


class CheckoutTests(_GateBase):
    """A chain whose state file lies in the main checkout `self.root` and whose work lies in the linked worktree `self.tree`.

    `link` moves the built plan out of the main checkout before the first commit. Only the worktree gets it
    back, uncommitted, as a chain that entered its worktree writes it there.
    """

    PLAN = ("--plan", "planwise/Plans/Demo/DEM-Master-Plan.md", "--design",
            "planwise/Plans/Demo/DEM-Design-Document.md")
    LAST = ("--sprint", "1", "--last-sprint", "--lint-exit", "0")

    # The two checkouts --------------------------------------------------------

    def git(self, repo: Path, *argv: str) -> None:
        done = subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.com", "-c",
                               "commit.gpgsign=false", "-C", str(repo), *argv],
                              capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def link(self, repo: Path | None = None) -> None:
        """Commit the project without its plan, and add the linked worktree. `repo` is the root of the repository."""
        self.repo = repo or self.root
        self.aside = self.tmp / "aside"
        self.aside.mkdir()
        for name in ("Demo", "Plan-Build"):
            (self.plans_dir / name).rename(self.aside / name)
        for folder in (self.plans_dir, self.planwise_dir / "Backlog"):
            (folder / "keep.md").write_text("kept\n", encoding="utf-8")  # git keeps no empty folder
        self.git(self.repo, "init", "-q")
        self.git(self.repo, "add", "-A")
        self.git(self.repo, "commit", "-q", "-m", "start")
        self.worktree = self.tmp / "tree"
        self.git(self.repo, "worktree", "add", "-q", "-b", "work", str(self.worktree))
        self.tree = self.worktree / self.root.relative_to(self.repo)
        self.place_plan(self.tree)

    def place_plan(self, checkout: Path) -> None:
        """Put the built plan into a checkout. In the main one this stands for the merge of the branch."""
        for name in ("Demo", "Plan-Build"):
            shutil.copytree(self.aside / name, checkout / "planwise" / "Plans" / name)

    def remove_worktree(self) -> None:
        self.git(self.repo, "worktree", "remove", "--force", str(self.worktree))
        self.assertFalse(self.worktree.exists())

    # Calls ---------------------------------------------------------------------

    def at(self, checkout: Path, *argv: str) -> tuple[int, list[str], dict]:
        """A call with the config of one checkout, as a session in that checkout makes it."""
        return _run_main(["--config", str(checkout / "planwise" / "config.yaml"), *argv])

    def ok(self, checkout: Path, *argv: str) -> tuple[list[str], dict]:
        code, lines, payload = self.at(checkout, *argv)
        self.assertEqual(code, 0, payload)
        return lines, payload

    def start(self, checkout: Path) -> str:
        return self.ok(checkout, "--init", "--input", "prompt", "--mode", "unattended")[1]["run"]

    def end(self, checkout: Path, run: str, stage: str, *extra: str) -> str:
        """Pass one boundary, and return the next stage."""
        return self.ok(checkout, "--boundary", "--run", run, "--stage", stage, *extra)[1]["stage"]

    def halt(self, checkout: Path, run: str) -> None:
        self.ok(checkout, "--stop", "--run", run, "--reason", "other")

    def designed(self) -> str:
        """A chain that began in the main checkout and passed its design boundary in the worktree."""
        run = self.start(self.root)
        self.assertEqual(self.end(self.tree, run, "design", *self.PLAN), "author")
        return run

    @staticmethod
    def text(path: Path) -> str:
        return path.resolve().as_posix()

    def file_in(self, checkout: Path, run: str) -> Path:
        return checkout / "planwise" / "Plans" / "Plan-Chains" / f"{run}.json"

    def runs_in(self, checkout: Path) -> list[Path]:
        return sorted((checkout / "planwise" / "Plans" / "Plan-Runs").glob("*"))

    @staticmethod
    def read(path: Path) -> dict:
        return json.loads(path.read_text(encoding="utf-8"))

    def assert_refused(self, folder: Path, path: Path, checkout: Path, *argv: str) -> str:
        """The call in `checkout` is refused and names `folder`; the chain file `path` keeps its bytes. Return the line."""
        before = path.read_bytes()
        code, lines, payload = self.at(checkout, *argv)
        self.assertEqual((code, payload.get("refusal")), (1, "work-in-other-checkout"), payload)
        self.assertEqual((payload["checkout"], payload["state"]), (self.text(folder), self.text(path)))
        self.assertEqual(len(lines), 1, lines)
        self.assertIn(self.text(folder), lines[0])
        self.assert_no_marker(lines)
        self.assertEqual(path.read_bytes(), before)
        return lines[0]

    def assert_kept(self, path: Path, code: int, checkout: Path, *argv: str) -> dict:
        """The call ends with `code` and no marker, and the chain file `path` keeps its bytes."""
        before = path.read_bytes()
        found, lines, payload = self.at(checkout, *argv)
        self.assertEqual(found, code, payload)
        self.assert_no_marker(lines)
        self.assertEqual(path.read_bytes(), before)
        return payload

    # The refusal -----------------------------------------------------------------

    def test_checkout_resume_is_refused_where_the_plan_does_not_lie(self):
        self.link()
        run = self.designed()
        path = self.path_of(run)
        self.halt(self.tree, run)
        self.assert_refused(self.tree, path, self.root, "--resume", "--run", run)
        lines, _ = self.ok(self.tree, "--resume", "--run", run)
        self.assert_marker(lines[-1], run, "author")
        with mock.patch.object(self, "config_path", self.tree / "planwise" / "config.yaml"):
            gate = self.park("plan")
            self.ok(self.tree, "--stop", "--run", run, "--reason", "parked-gates", "--parked", gate)
            self.assert_refused(self.tree, path, self.root, "--resume", "--run", run)
            self.assertEqual(self.assert_kept(path, 1, self.tree, "--resume", "--run", run)["gates"], [gate])
            self.answer(gate)
        self.assertEqual(self.ok(self.tree, "--resume", "--run", run)[1]["stage"], "author")

    def test_checkout_is_recorded_by_the_first_saving_call_in_the_worktree(self):
        self.link()
        run = self.start(self.root)
        self.assertNotIn("checkout", self.state(run))
        self.end(self.tree, run, "design", *self.PLAN)
        self.assertEqual(self.state(run)["checkout"], self.text(self.tree))
        asked = self.start(self.root)
        self.halt(self.tree, asked)
        self.assertEqual((self.state(asked)["plan"], self.state(asked)["checkout"]), (None, self.text(self.tree)))
        self.assert_refused(self.tree, self.path_of(asked), self.root, "--resume", "--run", asked)

    def test_checkout_refuses_a_boundary_at_each_stage(self):
        self.link()
        run = self.start(self.root)
        self.halt(self.tree, run)
        self.ok(self.tree, "--resume", "--run", run)

        def refused(chain: str, stage: str, *extra: str) -> None:
            with self.subTest(stage=stage, extra=extra):
                self.assert_refused(self.tree, self.path_of(chain), self.root, "--boundary", "--run", chain,
                                    "--stage", stage, *extra)

        refused(run, "design", *self.PLAN)
        self.end(self.tree, run, "design", *self.PLAN)
        refused(run, "author", "--sprint", "1")
        refused(run, "author", *self.LAST)
        self.assertEqual(self.end(self.tree, run, "author", *self.LAST), "review")
        refused(run, "review", "--verdict", "clean")
        refused(run, "review", "--verdict", "findings")
        self.assertEqual(self.end(self.tree, run, "review", "--verdict", "findings"), "fix")
        refused(run, "fix")
        self.configure(run=False, skip=False)
        closing = self.designed()
        self.assertEqual(self.end(self.tree, closing, "author", *self.LAST), "close")
        refused(closing, "close")
        self.assertEqual((self.runs_in(self.root), self.runs_in(self.tree)), ([], []))

    def test_checkout_never_refuses_a_stop_and_the_stop_keeps_the_folder(self):
        self.link()
        config = ("--config", str(self.root / "planwise" / "config.yaml"))
        for name, code in (("stop", 0), ("needs-user", 1), ("no config", 0)):
            with self.subTest(call=name):
                run = self.designed()
                if name == "needs-user":
                    self.end(self.tree, run, "author", *self.LAST)
                argv = {"stop": (*config, "--stop", "--run", run, "--reason", "other"),
                        "needs-user": (*config, "--boundary", "--run", run, "--stage", "review", "--verdict",
                                       "needs-user"),
                        "no config": ("--config", str(self.tmp / "absent.yaml"), "--stop", "--run",
                                      str(self.path_of(run)), "--reason", "other")}[name]
                found, lines, payload = _run_main(list(argv))
                self.assertEqual(found, code, payload)
                self.assert_marker(lines[-1], run, "stopped")
                self.assertEqual(self.state(run)["checkout"], self.text(self.tree))

    def test_checkout_of_a_removed_worktree_counts_no_more(self):
        self.link()
        chains = {}
        for left in ("nothing", "an empty folder"):
            for plan in (True, False):
                run = chains[left, plan] = self.designed() if plan else self.start(self.root)
                self.halt(self.tree, run)
                self.assertEqual(self.state(run)["checkout"], self.text(self.tree))
        self.remove_worktree()
        for (left, plan), run in chains.items():
            with self.subTest(left=left, plan=plan):
                if left == "an empty folder":
                    self.worktree.mkdir(exist_ok=True)
                self.ok(self.root, "--resume", "--run", run)
                self.assertNotIn("checkout", self.state(run))

    def test_checkout_absent_from_an_older_state_file_refuses_nothing(self):
        self.link()
        run = self.designed()
        self.halt(self.tree, run)
        state = self.state(run)
        del state["checkout"]
        self.path_of(run).write_text(json.dumps(state), encoding="utf-8")
        self.ok(self.root, "--resume", "--run", run)
        self.assertNotIn("checkout", self.state(run))
        self.end(self.tree, run, "author", "--sprint", "1")
        self.assertEqual(self.state(run)["checkout"], self.text(self.tree))

    def test_checkout_of_a_chain_that_began_in_the_worktree(self):
        self.link()
        run = self.start(self.tree)
        path = self.file_in(self.tree, run)
        self.assertEqual(self.read(path)["checkout"], self.text(self.tree))
        self.end(self.tree, run, "design", *self.PLAN)
        self.halt(self.root, str(path))
        self.assertEqual(self.read(path)["checkout"], self.text(self.tree))
        self.assert_refused(self.tree, path, self.root, "--resume", "--run", str(path))
        self.assertEqual(self.ok(self.tree, "--resume", "--run", run)[1]["stage"], "author")
        self.assertFalse(self.path_of(run).exists())

    def link_folder(self, link: Path, target: Path) -> None:
        """A symbolic link, or a junction on Windows. It goes before the temp folder does, so no cleanup walks through it."""
        if os.name == "nt":
            subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True)
            self.addCleanup(os.rmdir, link)
        else:
            link.symlink_to(target, target_is_directory=True)
            self.addCleanup(link.unlink)

    def test_checkout_whose_planwise_folder_is_a_link_to_a_place_outside(self):
        shared = self.tmp / "shared"
        self.planwise_dir.rename(shared)
        (self.root / "readme.md").write_text("A project.\n", encoding="utf-8")
        self.git(self.root, "init", "-q")
        self.git(self.root, "add", "-A")
        self.git(self.root, "commit", "-q", "-m", "start")
        tree = self.tmp / "tree"
        self.git(self.root, "worktree", "add", "-q", "-b", "work", str(tree))
        self.link_folder(tree / "planwise", shared)

        def child(*argv: str) -> tuple[list[str], dict]:
            env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8")
            done = subprocess.run([sys.executable, "-B", str(SCRIPTS / "plan_chain.py"), *argv], cwd=tree, env=env,
                                  capture_output=True, text=True, encoding="utf-8", check=False)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            lines = done.stdout.strip().splitlines()
            return lines[:-1], json.loads(lines[-1])

        run = child("--init", "--input", "prompt", "--mode", "unattended")[1]["run"]
        path = shared / "Plans" / "Plan-Chains" / f"{run}.json"
        self.assertEqual(self.read(path)["checkout"], self.text(tree))
        self.assertIn(f"Checkout: {self.text(tree)}", child("--status", "--run", run)[0])
        lines, _ = child("--stop", "--run", run, "--reason", "other")
        self.assertEqual(MARKER_RE.match(lines[-1])["stage"], "stopped")
        self.assertEqual((self.read(path)["stage"], self.read(path)["stop"]["reason"]), ("stopped", "other"))

    def test_checkout_is_never_recorded_for_a_chain_of_the_main_checkout(self):
        self.link()
        self.place_plan(self.root)
        run = self.start(self.root)
        self.assertNotIn("checkout", self.state(run))
        for stage, extra, following in (("design", self.PLAN, "author"), ("author", self.LAST, "review"),
                                        ("review", ("--verdict", "findings"), "fix"), ("fix", (), "done")):
            self.assertEqual(self.end(self.root, run, stage, *extra), following)
            self.assertNotIn("checkout", self.state(run))
        self.assertNotIn("checkout", self.read(self.runs_in(self.root)[0]))

    # The flag --here ---------------------------------------------------------------

    def test_checkout_here_records_the_main_checkout_after_the_merge(self):
        self.link()
        for plan in (False, True):
            with self.subTest(plan=plan):
                run = self.designed() if plan else self.start(self.root)
                self.halt(self.tree, run)
                if plan:
                    self.place_plan(self.root)
                lines, payload = self.ok(self.root, "--resume", "--run", run, "--here")
                self.assertEqual(len(lines), 2, lines)  # the file stays, so no line says that it moved
                self.assertEqual(payload["state"], self.text(self.path_of(run)))
                self.assert_marker(lines[-1], run, "author" if plan else "design")
                self.assertEqual(self.state(run)["checkout"], self.text(self.root))
        self.halt(self.root, run)
        self.assert_refused(self.root, self.path_of(run), self.tree, "--resume", "--run", run)
        self.ok(self.root, "--resume", "--run", run)
        self.end(self.root, run, "author", "--sprint", "1")
        self.assertEqual(self.state(run)["checkout"], self.text(self.root))
        # A boundary cannot tell this worktree from a new one, so the work goes on there.
        self.end(self.tree, run, "author", "--sprint", "2")
        self.assertEqual(self.state(run)["checkout"], self.text(self.tree))

    def test_checkout_here_lets_the_work_go_on_in_a_new_worktree(self):
        self.link()
        run = self.designed()
        self.halt(self.tree, run)
        self.place_plan(self.root)
        self.ok(self.root, "--resume", "--run", run, "--here")
        self.remove_worktree()
        second = self.tmp / "second"
        self.git(self.repo, "worktree", "add", "-q", "-b", "more", str(second))
        self.place_plan(second)
        self.assertEqual(self.end(second, run, "author", "--sprint", "1"), "author")
        self.assertEqual(self.state(run)["checkout"], self.text(second))
        self.assert_refused(second, self.path_of(run), self.root, "--boundary", "--run", run, "--stage", "author",
                            "--sprint", "2")
        self.end(second, run, "author", "--sprint", "2")

    def test_checkout_boundary_of_a_state_file_in_a_worktree_with_no_key_is_refused_elsewhere(self):
        self.link()
        run = self.start(self.tree)
        path = self.file_in(self.tree, run)
        self.end(self.tree, run, "design", *self.PLAN)
        state = self.read(path)
        del state["checkout"]
        path.write_text(json.dumps(state), encoding="utf-8")
        self.assert_refused(self.tree, path, self.root, "--boundary", "--run", str(path), "--stage", "author", "--sprint", "1")

    # The ledger that --here brings ---------------------------------------------------

    def ledger_in(self, checkout: Path) -> Path:
        return checkout / "planwise" / "Plans" / "Plan-Decisions" / "Demo.json"

    def in_tree(self):
        """The ledger commands of the test run with the config of the worktree."""
        return mock.patch.object(self, "config_path", self.tree / "planwise" / "config.yaml")

    def test_checkout_here_copies_the_ledger_and_the_worktree_can_go(self):
        self.link()
        run = self.designed()
        with self.in_tree():
            waits, answered = self.park("plan"), self.park("DEM-S01-02")
        self.ok(self.tree, "--stop", "--run", run, "--reason", "parked-gates", "--parked", f"{waits},{answered}")
        self.place_plan(self.root)
        theirs, ours = self.ledger_in(self.tree), self.ledger_in(self.root)
        self.assertIn("waits for an answer", self.assert_kept(self.path_of(run), 1, self.root, "--resume", "--run", run,
                                                              "--here")["error"])
        self.assertFalse(ours.parent.exists(), "a refused resume copied the ledger")
        with self.in_tree():
            self.answer(answered)
        lines, _ = self.ok(self.root, "--resume", "--run", run, "--here")
        self.assertEqual(lines[1:-1], [f"Decision ledger copied to {self.text(ours)}"])
        self.assert_marker(lines[-1], run, "author")
        self.assertEqual(ours.read_bytes(), theirs.read_bytes())
        self.remove_worktree()
        lines, payload = self.ok(self.root, "--status", "--run", run)
        self.assertEqual([record["id"] for record in payload["parked"]], [waits])
        self.assertTrue(any(line.startswith(f"Parked gate {waits} ") for line in lines), lines)
        self.halt(self.root, run)  # the ledger lies here now, so a second --here copies nothing
        self.assertEqual(len(self.ok(self.root, "--resume", "--run", run, "--here")[0]), 2)

    def test_checkout_here_leaves_a_ledger_in_the_main_checkout(self):
        self.link()
        run = self.designed()
        self.place_plan(self.root)
        gate = self.park("plan")
        self.halt(self.tree, run)
        lines, _ = self.ok(self.tree, "--resume", "--run", run, "--here")
        self.assertEqual(len(lines), 2, lines)  # no line says that the ledger was copied
        self.assertFalse(self.ledger_in(self.tree).exists())
        with self.in_tree():
            self.answer(gate)
        self.remove_worktree()
        self.assertEqual([record["status"] for record in self.read(self.ledger_in(self.root))["records"]], ["answered"])

    def test_checkout_here_copies_no_ledger_when_the_call_is_refused(self):
        self.link()
        run = self.start(self.tree)
        self.end(self.tree, run, "design", *self.PLAN)
        self.halt(self.tree, run)
        with self.in_tree():
            self.park("plan")
        self.place_plan(self.root)
        old, new = self.file_in(self.tree, run), self.path_of(run)
        theirs, ours = self.ledger_in(self.tree), self.ledger_in(self.root)
        here = ("--resume", "--run", str(old), "--here")
        new.parent.mkdir(exist_ok=True)
        new.write_text("no state file", encoding="utf-8")  # the move of the state file would be refused
        self.assertIn(self.text(new), self.assert_kept(old, 1, self.root, *here)["error"])
        self.assertFalse(ours.exists())
        new.unlink()
        readable = theirs.read_bytes()
        theirs.write_text(BROKEN_LEDGER, encoding="utf-8")
        payload = self.assert_kept(old, 2, self.root, *here)
        self.assertEqual(payload["ledger_error"], payload["error"])
        self.assertIn(self.text(theirs), payload["error"])
        self.assertFalse(ours.exists())
        theirs.write_bytes(readable)
        # Each copy goes on from the same ledger by its own entry.
        with self.in_tree():
            self.assume()
        longer = theirs.read_bytes()
        theirs.write_bytes(readable)
        with self.in_tree():
            self.park("plan")
        ours.parent.mkdir(exist_ok=True)
        ours.write_bytes(longer)
        payload = self.assert_kept(old, 1, self.root, *here)
        for path in (theirs, ours):
            self.assertIn(self.text(path), payload["error"])
        self.assertEqual(ours.read_bytes(), longer)
        self.assertFalse(new.exists())
        ours.unlink()
        lines, _ = self.ok(self.root, *here)
        self.assertEqual(lines[1:-1], [f"Decision ledger copied to {self.text(ours)}", f"State file moved to {self.text(new)}"])

    def test_checkout_here_needs_the_master_plan(self):
        self.link()
        run = self.designed()
        self.halt(self.tree, run)
        payload = self.assert_kept(self.path_of(run), 1, self.root, "--resume", "--run", run, "--here")
        self.assertEqual(payload["error"], "--here needs the Master Plan of the chain in this checkout: "
                                           f"{self.text(self.master_path)} does not exist")

    def test_checkout_here_moves_the_state_file_out_of_a_worktree(self):
        self.link()
        run = self.start(self.tree)
        old, new = self.file_in(self.tree, run), self.path_of(run)
        self.end(self.tree, run, "design", *self.PLAN)
        self.halt(self.tree, run)
        self.place_plan(self.root)
        lines, payload = self.ok(self.root, "--resume", "--run", str(old), "--here")
        self.assertEqual(lines[-2], f"State file moved to {self.text(new)}")
        self.assert_marker(lines[-1], run, "author")
        self.assertEqual(payload["state"], self.text(new))
        self.assertFalse(old.exists())
        self.assertEqual(self.state(run)["checkout"], self.text(self.root))
        self.end(self.root, run, "author", "--sprint", "1")
        self.halt(self.root, run)
        self.assert_refused(self.root, new, self.tree, "--resume", "--run", run)
        self.ok(self.root, "--resume", "--run", run)
        self.end(self.tree, run, "author", "--sprint", "2")
        self.assertEqual(self.state(run)["checkout"], self.text(self.tree))
        self.assert_refused(self.tree, new, self.root, "--boundary", "--run", run, "--stage", "author", "--sprint", "3")

    def test_checkout_here_takes_the_state_file_of_a_worktree_that_lost_its_git_file(self):
        self.link()
        run = self.start(self.tree)
        old, new = self.file_in(self.tree, run), self.path_of(run)
        self.end(self.tree, run, "design", *self.PLAN)
        self.halt(self.tree, run)
        self.place_plan(self.root)
        (self.worktree / ".git").unlink()
        lines, payload = self.ok(self.root, "--resume", "--run", str(old), "--here")
        self.assertEqual(lines[-2], f"State file moved to {self.text(new)}")
        self.assert_marker(lines[-1], run, "author")
        self.assertEqual(payload["state"], self.text(new))
        self.assertFalse(old.exists())
        self.assertEqual(self.state(run)["checkout"], self.text(self.root))

    def test_checkout_here_goes_with_resume_only(self):
        self.link()
        run = self.designed()
        path = self.path_of(run)
        for argv in (("--boundary", "--run", run, "--stage", "author", "--sprint", "1"),
                     ("--stop", "--run", run, "--reason", "other"), ("--status", "--run", run), ("--status",),
                     ("--init", "--input", "prompt", "--mode", "unattended")):
            with self.subTest(argv=argv):
                payload = self.assert_kept(path, 1, self.tree, *argv, "--here")
                self.assertEqual(payload["error"], "--here goes with --resume only")
        self.assertIn("exactly one of", self.assert_kept(path, 1, self.tree, "--run", run, "--here")["error"])
        self.assertEqual(len(list(self.chains_dir.iterdir())), 1)
        self.place_plan(self.root)
        self.assertIn("not stopped", self.assert_kept(path, 1, self.root, "--resume", "--run", run, "--here")["error"])
        self.assertEqual(self.state(run)["checkout"], self.text(self.tree))

    # The hand-off ----------------------------------------------------------------

    def test_checkout_hand_off_starts_the_run_beside_the_work(self):
        self.link()
        run = self.designed()
        self.end(self.tree, run, "author", *self.LAST)
        lines, payload = self.ok(self.tree, "--boundary", "--run", run, "--stage", "review", "--verdict", "clean")
        self.assertTrue(lines[-1].startswith("PLANWISE AUTO RUN: run="), lines)
        self.assertEqual(self.runs_in(self.root), [])
        (path,) = self.runs_in(self.tree)
        self.assertEqual(path.stem, payload["handoff"]["run"])
        self.assertEqual(self.read(path)["checkout"], self.text(self.tree))

        def enter(checkout: Path) -> tuple[int, dict]:
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = auto_run.main(["--config", str(checkout / "planwise" / "config.yaml"), "--enter", "--run",
                                      str(path)])
            return code, json.loads(out.getvalue().strip().splitlines()[-1])

        code, refused = enter(self.root)
        self.assertEqual((code, refused.get("refusal"), refused.get("checkout")),
                         (1, "work-in-other-checkout", self.text(self.tree)), refused)
        self.assertEqual(refused["state"], self.text(path))
        code, entered = enter(self.tree)
        self.assertEqual(code, 0, entered)

    def test_checkout_of_a_project_in_a_subfolder_names_the_project_folder(self):
        self.link(repo=self.tmp)
        self.assertNotEqual(self.tree, self.worktree)
        run = self.designed()
        self.assertEqual(self.state(run)["checkout"], self.text(self.tree))
        self.halt(self.tree, run)
        self.assert_refused(self.tree, self.path_of(run), self.root, "--resume", "--run", run)
        self.ok(self.tree, "--resume", "--run", run)

    # The status and the state file ---------------------------------------------------

    def test_checkout_line_of_the_status(self):
        self.link()

        def snapshot() -> dict:
            return {path: path.read_bytes() for checkout in (self.root, self.tree) for path in checkout.rglob("*")
                    if path.is_file() and ".git" not in path.parts}

        def assert_line(checkout: Path, folder: Path, code: int = 0) -> None:
            before = snapshot()
            found, lines, payload = self.at(checkout, "--status", "--run", run)
            self.assertEqual(found, code, payload)
            place = lines.index(f"state file: {self.text(self.path_of(run))}")
            self.assertEqual(lines[place + 1], f"Checkout: {self.text(folder)}")
            self.assertEqual(payload["checkout"], self.text(folder))
            self.assertEqual(snapshot(), before)

        run = self.start(self.root)
        for checkout in (self.root, self.tree):
            assert_line(checkout, self.root)
        self.end(self.tree, run, "design", *self.PLAN)
        for checkout in (self.root, self.tree):
            assert_line(checkout, self.tree)
            self.assertEqual(self.ok(checkout, "--status")[0],
                             [f"{run}: stage author, plan planwise/Plans/Demo/DEM-Master-Plan.md"])
        ledger = self.tree / "planwise" / "Plans" / "Plan-Decisions" / "Demo.json"
        ledger.parent.mkdir()
        ledger.write_text(BROKEN_LEDGER, encoding="utf-8")
        assert_line(self.tree, self.tree, code=2)
        self.remove_worktree()
        assert_line(self.root, self.root)

    def test_checkout_of_another_type_is_the_state_file_exit(self):
        self.link()
        run = self.start(self.root)
        self.halt(self.root, run)
        path = self.path_of(run)
        state = self.state(run)
        path.write_text(json.dumps({**state, "checkout": 7}), encoding="utf-8")
        for argv in (("--status",), ("--resume",), ("--stop", "--reason", "other"), ("--boundary", "--stage", "design")):
            with self.subTest(argv=argv):
                self.assertIn("checkout", self.assert_kept(path, 2, self.root, *argv, "--run", run)["error"])
        path.write_text(json.dumps({**state, "checkout": None}), encoding="utf-8")
        self.ok(self.root, "--resume", "--run", run)
        self.assertNotIn("checkout", self.state(run))

    def test_checkout_refusal_names_the_chain_and_the_command_to_repeat(self):
        self.link()
        run = self.designed()
        path = self.path_of(run)
        boundary = self.assert_refused(self.tree, path, self.root, "--boundary", "--run", run, "--stage", "author",
                                       "--sprint", "1")
        self.halt(self.tree, run)
        resume = self.assert_refused(self.tree, path, self.root, "--resume", "--run", run)
        for line, command in ((boundary, f"plan_chain.py --boundary --run {run} --stage author, with the same flags"),
                              (resume, f"plan_chain.py --resume --run {run}")):
            self.assertIn(f"the work of {run} lies in", line)
            self.assertIn(f"in that folder: {command}.", line)
            self.assertNotIn("auto_run.py", line)

    # Copies of the state file ----------------------------------------------------------

    def test_checkout_of_the_furthest_copy_serves_every_call(self):
        self.link()
        for ahead, behind in ((self.tree, self.root), (self.root, self.tree)):
            with self.subTest(ahead=ahead.name):
                run = self.start(self.tree)
                further, older = self.file_in(ahead, run), self.file_in(behind, run)
                self.chains_dir.mkdir(exist_ok=True)
                shutil.copy2(self.file_in(self.tree, run), self.file_in(self.root, run))
                before = older.read_bytes()
                # The path form names the file to go on with while the two copies are still the same.
                self.end(self.tree, str(further), "design", *self.PLAN)
                self.assertEqual(older.read_bytes(), before)
                payload = self.ok(behind, "--status", "--run", run)[1]
                self.assertEqual((payload["state"], payload["stage"]), (self.text(further), "author"))
                step = ("--boundary", "--run", run, "--stage", "author", "--sprint", "1")
                if behind == self.root:  # the call finds the right file, and it stands in the wrong checkout
                    self.assert_refused(self.tree, further, behind, *step)
                else:
                    self.assertEqual(self.ok(behind, *step)[1]["state"], self.text(further))
                lines, _ = self.ok(behind, "--stop", "--run", run, "--reason", "other")
                self.assertTrue(lines[-1].endswith(f"stage=stopped state={self.text(further)}"), lines)
                self.assertEqual(self.read(further)["stage"], "stopped")
                if behind == self.root:
                    self.assert_refused(self.tree, further, behind, "--resume", "--run", run)
                else:
                    self.assertEqual(self.ok(behind, "--resume", "--run", run)[1]["state"], self.text(further))
                self.assertEqual(older.read_bytes(), before)

    def test_checkout_here_refuses_two_copies_that_differ(self):
        self.link()
        run = self.start(self.tree)
        self.halt(self.tree, run)
        theirs, ours = self.file_in(self.tree, run), self.path_of(run)
        state = self.read(theirs)
        self.chains_dir.mkdir(exist_ok=True)
        for path, detail in ((theirs, "one"), (ours, "two")):
            row = {"at": state["created"], "event": "note", "detail": detail}
            path.write_text(json.dumps({**state, "history": [*state["history"], row]}), encoding="utf-8")
        before = theirs.read_bytes()
        payload = self.assert_kept(ours, 1, self.root, "--resume", "--run", run, "--here")
        for path in (theirs, ours):
            self.assertIn(self.text(path), payload["error"])
        self.assertEqual(theirs.read_bytes(), before)
        # A folder at the place of the copy is a real error of the read on every platform.
        theirs.unlink()
        theirs.mkdir()
        payload = self.assert_kept(ours, 2, self.root, "--resume", "--run", run, "--here")
        self.assertIn(self.text(theirs), payload["error"])

    # Copies of the decision ledger -------------------------------------------------------

    def test_parked_id_that_two_ledger_copies_give_to_two_gates_names_the_one_of_this_checkout(self):
        self.link()
        run = self.designed()
        here, there = (checkout / "planwise" / "Plans" / "Plan-Decisions" / "Demo.json"
                       for checkout in (self.tree, self.root))
        with mock.patch.object(self, "config_path", self.tree / "planwise" / "config.yaml"):
            other = self.park_other("plan")
            there.parent.mkdir()
            here.rename(there)
            aside = there.with_suffix(".aside")
            there.rename(aside)
            gate = self.park("plan")
            self.assertEqual(gate, other)
            aside.rename(there)
            self.ok(self.tree, "--stop", "--run", run, "--reason", "parked-gates", "--parked", gate)
            self.assertEqual(self.state(run)["stop"]["gates"], [self.entry(gate, "plan")])
            there.unlink()  # a person keeps the copy of this checkout, as the refusal of an answer asks
            self.answer(gate)
            self.ok(self.tree, "--resume", "--run", run)

    def test_gate_that_two_ledger_copies_ask_again_takes_the_id_of_this_checkout(self):
        self.link()
        run = self.designed()
        here, there = (checkout / "planwise" / "Plans" / "Plan-Decisions" / "Demo.json"
                       for checkout in (self.tree, self.root))
        there.parent.mkdir()
        aside = there.with_suffix(".aside")
        with mock.patch.object(self, "config_path", self.tree / "planwise" / "config.yaml"):
            for _ in range(3):
                self.assume()
            lost = self.park("plan")
            self.ok(self.tree, "--stop", "--run", run, "--reason", "parked-gates", "--parked", lost)
            here.unlink()
            self.assume()
            self.park("plan")
            here.rename(aside)
            again = self.park("plan")
            aside.rename(there)
            code, _, payload = self.at(self.tree, "--resume", "--run", run)
            self.assertEqual((code, payload["gates"]), (1, [again]), payload)
            self.assertEqual(self.state(run)["stop"]["gates"], [self.entry(again, "plan")])

    def test_resume_gates_waits_while_two_ledger_copies_contradict(self):
        self.link()
        run = self.designed()
        path = self.path_of(run)
        here, there = (checkout / "planwise" / "Plans" / "Plan-Decisions" / "Demo.json"
                       for checkout in (self.tree, self.root))
        with mock.patch.object(self, "config_path", self.tree / "planwise" / "config.yaml"):
            gate = self.park("plan")
            self.ok(self.tree, "--stop", "--run", run, "--reason", "parked-gates", "--parked", gate)
            # Each copy goes on from the same ledger by its own entry, so neither one is an older state of the other.
            parked = here.read_bytes()
            self.answer(gate, "--reject", text="No, stay free.")
            rejected = here.read_bytes()
            here.write_bytes(parked)
            self.assume()
            still_open = here.read_bytes()
            there.parent.mkdir()
            for name, ours, theirs in (("open here", still_open, rejected), ("open there", rejected, still_open)):
                with self.subTest(copies=name):
                    here.write_bytes(ours)
                    there.write_bytes(theirs)
                    before = path.read_bytes()
                    code, lines, payload = self.at(self.tree, "--resume", "--run", run)
                    self.assertEqual((code, payload["gates"]), (1, [gate]), payload)
                    self.assertEqual(lines, [*self.ledger_lines(), payload["error"]])
                    for start in ("Parked gate", "Rejected gate"):
                        self.assertEqual(len([line for line in lines if line.startswith(f"{start} {gate} ")]), 1, lines)
                    self.assertEqual({record["status"] for record in payload["parked"]}, {"open", "rejected"})
                    self.assert_no_marker(lines)
                    self.assertEqual(path.read_bytes(), before)
            # With the gate rejected in both copies, the same call goes on.
            here.write_bytes(rejected)
            there.write_bytes(rejected)
            self.assertEqual(self.ok(self.tree, "--resume", "--run", run)[1]["stage"], "author")


class TestDoubleFolderBesideAGate(_GateBase):
    def test_a_boundary_that_places_the_gates_records_a_stop(self):
        for stage, extra in (("review", ("--verdict", "clean")), ("fix", ()), ("author", ("--sprint", "1", "--last-sprint", "--lint-exit", "0"))):
            with self.subTest(stage=stage):
                run = self.to_author() if stage == "author" else self.to_review() if stage == "review" else self.to_fix()
                gate = self.park("DEM-S01-02")
                folder = self.plan_dir / "Sprint-01-Phase1" / "Session-02-Work2"
                (folder / "DEM-S01-02-Fields.json").write_text("{}", encoding="utf-8")
                old = Path(shutil.copytree(folder, folder.with_name("Session-02-Zebra")))
                code, lines, payload = self.boundary(run, stage, *extra)
                self.assertEqual(code, 1, payload)
                # At `author` the first session does not resolve, which the boundary checks before the gates.
                literal = plan_chain.STOP_BUILD_FAILED if stage == "author" else plan_chain.STOP_OTHER
                stop, state = self.state(run)["stop"], self.state(run)
                self.assertEqual((payload["stop"], stop["reason"], stop["from"], state["stage"]), (literal, literal, stage, "stopped"))
                self.assertTrue(str(folder) in stop["detail"] and str(old) in stop["detail"], stop)
                self.assertEqual(lines[-1], plan_chain.marker(state, self.path_of(run)))
                self.assertEqual(self.resume(run)[0], 0)
                shutil.rmtree(old)
                self.assertEqual(self.boundary(run, stage, *extra)[0], 0)
                self.withdraw(gate)
                shutil.rmtree(self.runs_dir, ignore_errors=True)  # an open run refuses the next hand-off


if __name__ == "__main__":
    unittest.main()
