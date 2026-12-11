#!/usr/bin/env python3
"""Regression tests: `Plan-Runs/` is invisible to every plans reader.

An auto run keeps one JSON state file per run under `{plans_dir}/Plan-Runs/`.
The folder sits beside the plan folders, so a reader that treats each child
of the plans folder as a plan could list it as a plan with no Master Plan.
No guard code protects the folder. These tests pin that every plans reader
gives the same answer before and after a real run file lands there, so a
future reader that walks the folder fails loudly.

The run file is written by `auto_run.py --init`, the folder's only writer.

One test per reader:
  - resolve_next_session.first_open_session
  - generate_plans_index.py --dry-run --json
  - list_plans.py
  - reconcile_plans.py

Run with:  python -m pytest tests/test_plan_runs_dir_invisible.py -q
"""

import contextlib
import io
import json
import os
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
from resolve_next_session import first_open_session

CONFIG_YAML_FIXTURE = """project:
  name: "PlanRunsInvisibleFixtureProject"
  planwise_root: planwise
  plans_dir: Plans
  backlog_dir: Backlog
"""

MASTER = (
    "# DEM Master Plan\n\n**Status:** IN_PROGRESS\n\n"
    "## Session Completion Tracking\n\n"
    "| Sprint | Session | Status | Summary File | Completed |\n"
    "|--------|---------|--------|--------------|-----------|\n"
    "| Sprint-01 | Session-01-Work1 | ✅ COMPLETE | - | - |\n"
    "| Sprint-01 | Session-02-Work2 | 🔄 IN PROGRESS | - | - |\n"
)


class _PlanRunsFixtureBase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="plan_runs_invisible_test_"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.root = self.tmp / "project"
        self.planwise_dir = self.root / "planwise"
        self.plans_dir = self.planwise_dir / "Plans"
        self.runs_dir = self.plans_dir / "Plan-Runs"
        self.plan_dir = self.plans_dir / "Demo"
        self.plan_dir.mkdir(parents=True)
        (self.planwise_dir / "Backlog").mkdir()
        self.config_path = self.planwise_dir / "config.yaml"
        self.config_path.write_text(CONFIG_YAML_FIXTURE, encoding="utf-8")
        self.master_path = self.plan_dir / "DEM-Master-Plan.md"
        self.master_path.write_text(MASTER, encoding="utf-8")
        for session, status in ((1, "COMPLETE"), (2, "IN_PROGRESS")):
            folder = self.plan_dir / "Sprint-01-Phase1" / f"Session-{session:02d}-Work{session}"
            folder.mkdir(parents=True)
            (folder / f"DEM-S01-{session:02d}-Orchestration.md").write_text(
                f"# Orchestration\n\n**Status:** {status}\n", encoding="utf-8"
            )
        self.script("generate_plans_index.py", "--write")

    def script(self, name: str, *argv: str) -> str:
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8")
        done = subprocess.run(
            [sys.executable, "-B", str(SCRIPTS / name), "--config", str(self.config_path), *argv],
            capture_output=True, text=True, encoding="utf-8", env=env, check=False,
        )
        return f"exit {done.returncode}\n{done.stdout}\n{done.stderr}"

    def plant_runs_dir(self) -> None:
        """Write a real run file with the folder's only writer."""
        home = self.tmp / "home"
        home.mkdir()
        out = io.StringIO()
        with mock.patch.object(Path, "home", return_value=home), contextlib.redirect_stdout(out):
            code = auto_run.main(["--config", str(self.config_path), "--init",
                                  "--plan", "planwise/Plans/Demo/DEM-Master-Plan.md"])
        payload = json.loads(out.getvalue().strip().splitlines()[-1])
        self.assertEqual(code, 0, payload)
        self.assertEqual([p.name for p in self.runs_dir.iterdir()], [f"{payload['run']}.json"])


class TestPlanRunsDirInvisible(_PlanRunsFixtureBase):
    def test_first_open_session_ignores_runs_dir(self):
        before = first_open_session(self.master_path, self.root)
        self.assertEqual(len(before), 1)
        self.assertIn("DEM-S01-02-Orchestration.md", before[0])
        self.plant_runs_dir()
        self.assertEqual(first_open_session(self.master_path, self.root), before)

    def _assert_cli_unchanged(self, name: str, *argv: str) -> None:
        before = self.script(name, *argv)
        self.assertIn("DEM", before)
        self.plant_runs_dir()
        after = self.script(name, *argv)
        self.assertEqual(after, before)
        self.assertNotIn("Plan-Runs", after)

    def test_generate_plans_index_ignores_runs_dir(self):
        self._assert_cli_unchanged("generate_plans_index.py", "--dry-run", "--json")

    def test_list_plans_ignores_runs_dir(self):
        self._assert_cli_unchanged("list_plans.py")

    def test_reconcile_plans_ignores_runs_dir(self):
        before = self.script("reconcile_plans.py")
        self.assertTrue(before.startswith("exit 0"), before)
        self.plant_runs_dir()
        after = self.script("reconcile_plans.py")
        self.assertEqual(after, before)
        self.assertNotIn("Plan-Runs", after)


class TestPlanChainsDirInvisible(_PlanRunsFixtureBase):
    """`Plan-Chains/` holds one chain state file per plan chain, beside the plan folders.

    The chain file is written by `plan_chain.py --init`, the folder's only writer.
    """

    def plant_chains_dir(self) -> str:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = plan_chain.main(["--config", str(self.config_path), "--init",
                                    "--input", "prompt", "--mode", "unattended"])
        payload = json.loads(out.getvalue().strip().splitlines()[-1])
        self.assertEqual(code, 0, payload)
        self.assertEqual([p.name for p in self.chains_dir.iterdir()], [f"{payload['run']}.json"])
        return payload["run"]

    def setUp(self):
        super().setUp()
        self.chains_dir = self.plans_dir / "Plan-Chains"

    def test_first_open_session_ignores_chains_dir(self):
        before = first_open_session(self.master_path, self.root)
        self.assertEqual(len(before), 1)
        self.plant_chains_dir()
        self.assertEqual(first_open_session(self.master_path, self.root), before)

    def _assert_cli_unchanged(self, name: str, *argv: str) -> None:
        before = self.script(name, *argv)
        self.assertTrue(before.startswith("exit 0"), before)
        self.plant_chains_dir()
        after = self.script(name, *argv)
        self.assertEqual(after, before)
        self.assertNotIn("Plan-Chains", after)

    def test_generate_plans_index_ignores_chains_dir(self):
        self._assert_cli_unchanged("generate_plans_index.py", "--dry-run", "--json")

    def test_list_plans_ignores_chains_dir(self):
        self._assert_cli_unchanged("list_plans.py")

    def test_reconcile_plans_ignores_chains_dir(self):
        self._assert_cli_unchanged("reconcile_plans.py")

    def test_auto_run_status_names_no_chain(self):
        def status() -> str:
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = auto_run.main(["--config", str(self.config_path), "--status"])
            self.assertEqual(code, 0, out.getvalue())
            return out.getvalue()

        before = status()
        run = self.plant_chains_dir()
        after = status()
        self.assertEqual(after, before)
        self.assertNotIn(run, after)
        self.assertNotIn("Plan-Chains", after)


if __name__ == "__main__":
    unittest.main()
