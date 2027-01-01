#!/usr/bin/env python3
"""Regression tests: `Plan-Decisions/` is invisible to every plans reader.

An unattended run keeps one decision ledger per plan under
`{plans_dir}/Plan-Decisions/`. The folder sits beside the plan folders, so a
reader that treats each child of the plans folder as a plan could list it as a
plan with no Master Plan. No guard code protects the folder. These tests pin
that every plans reader gives the same answer before and after a real ledger
lands there, so a future reader that walks the folder fails loudly.

The ledger is written by `plan_decisions.py park`, the folder's only writer.

One test per reader:
  - resolve_next_session.first_open_session
  - generate_plans_index.py --dry-run --json
  - list_plans.py
  - reconcile_plans.py
  - auto_run.py --status
  - plan_chain.py --status

Run with:  python -m pytest tests/test_plan_decisions_dir_invisible.py -q
"""

import json
import sys
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"
sys.path.insert(0, str(SCRIPTS))

from resolve_next_session import first_open_session
from test_plan_runs_dir_invisible import CONFIG_YAML_FIXTURE, _PlanRunsFixtureBase

DECISIONS_CONFIG = CONFIG_YAML_FIXTURE + "context:\n  auto_run_decisions: recommend\n"

RECORD = {"question": "Buy the paid quota?", "gate_class": "money", "blocks": []}


class TestPlanDecisionsDirInvisible(_PlanRunsFixtureBase):
    def setUp(self):
        super().setUp()
        self.config_path.write_text(DECISIONS_CONFIG, encoding="utf-8")
        self.decisions_dir = self.plans_dir / "Plan-Decisions"

    def plant_decisions_dir(self) -> None:
        """Write a real ledger with the folder's only writer."""
        record = self.tmp / "record.json"
        record.write_text(json.dumps(RECORD), encoding="utf-8")
        done = self.script("plan_decisions.py", "park", "--plan", "Demo", "--record-file", str(record))
        self.assertTrue(done.startswith("exit 0"), done)
        self.assertTrue((self.decisions_dir / "Demo.json").is_file(), done)

    def _assert_cli_unchanged(self, name: str, *argv: str) -> str:
        before = self.script(name, *argv)
        self.assertTrue(before.startswith("exit 0"), before)
        self.plant_decisions_dir()
        after = self.script(name, *argv)
        self.assertEqual(after, before)
        self.assertNotIn("Plan-Decisions", after)
        return after

    def test_first_open_session_ignores_decisions_dir(self):
        before = first_open_session(self.master_path, self.root)
        self.assertEqual(len(before), 1)
        self.assertIn("DEM-S01-02-Orchestration.md", before[0])
        self.plant_decisions_dir()
        self.assertEqual(first_open_session(self.master_path, self.root), before)

    def test_generate_plans_index_ignores_decisions_dir(self):
        self.assertIn("DEM", self._assert_cli_unchanged("generate_plans_index.py", "--dry-run", "--json"))

    def test_list_plans_ignores_decisions_dir(self):
        self.assertIn("DEM", self._assert_cli_unchanged("list_plans.py"))

    def test_reconcile_plans_ignores_decisions_dir(self):
        self._assert_cli_unchanged("reconcile_plans.py")

    def test_auto_run_status_ignores_decisions_dir(self):
        self.assertNotIn("Demo.json", self._assert_cli_unchanged("auto_run.py", "--status"))

    def test_plan_chain_status_ignores_decisions_dir(self):
        self.assertNotIn("Demo.json", self._assert_cli_unchanged("plan_chain.py", "--status"))


if __name__ == "__main__":
    unittest.main()
