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
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import auto_run
import plan_chain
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

    def test_stop_reason_accepts_the_four_literals_only(self):
        self.assertEqual(set(plan_chain.STOP_REASONS),
                         {"build-failed", "critical-question", "review-needs-user", "other"})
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


if __name__ == "__main__":
    unittest.main()
