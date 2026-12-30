#!/usr/bin/env python3
"""Tests for the config key that says how an unattended run treats its own questions.

`context.auto_run_decisions` is `recommend` or `stop`. These tests pin:

  * the accessor reads every value it does not know as `stop`;
  * the shipped template, the generator, the accessor and the README row name
    one default;
  * `--migrate` adds the key to a config that lacks it and keeps a value the
    person set;
  * doctor reports a value the loader does not know;
  * `assume` and `park` write only with `recommend`, and otherwise leave no
    ledger folder behind.

Run with:  python -m pytest tests/test_auto_run_decisions_key.py -q
"""

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import ClassVar

PLUGIN = Path(__file__).resolve().parent.parent / "plugins" / "planwise"
sys.path.insert(0, str(PLUGIN / "scripts"))

import config_gen
import config_loader
import init_project as ip

try:
    import yaml
except ImportError:  # pragma: no cover - PyYAML ships with the dev environment
    yaml = None

SHIPPED_TEMPLATE = PLUGIN / "config.yaml.template"
README = PLUGIN / "README.md"
KEY = "auto_run_decisions"


def _load(text: str) -> dict:
    return yaml.safe_load(text) or {}


@unittest.skipIf(yaml is None, "PyYAML required")
class AccessorTests(unittest.TestCase):
    def test_an_absent_key_or_block_reads_stop(self):
        for text in ("project:\n  name: X\n", "context:\n  plan_tier: pro\n", "context:\n", "context: 5\n"):
            with self.subTest(text=text):
                self.assertEqual(config_loader.get_auto_run_decisions(_load(text)), "stop")

    def test_a_known_word_reads_without_case_or_padding(self):
        for value, word in (("recommend", "recommend"), (" Recommend ", "recommend"),
                            ("stop", "stop"), ("STOP", "stop")):
            with self.subTest(value=value):
                self.assertEqual(config_loader.get_auto_run_decisions({"context": {KEY: value}}), word)

    def test_every_other_value_reads_stop(self):
        for value in ("reccomend", "", True, False, 1, None, ["recommend"]):
            with self.subTest(value=value):
                self.assertEqual(config_loader.get_auto_run_decisions({"context": {KEY: value}}), "stop")


@unittest.skipIf(yaml is None, "PyYAML required")
class OneDefaultTests(unittest.TestCase):
    def test_the_template_the_generator_the_accessor_and_the_readme_agree(self):
        default = config_loader.get_auto_run_decisions({})
        template = _load(SHIPPED_TEMPLATE.read_text(encoding="utf-8"))["context"][KEY]
        generator = dict(config_gen.MIGRATABLE_CONTEXT_SUBKEYS)[KEY]
        rows = [line for line in README.read_text(encoding="utf-8").splitlines()
                if line.startswith(f"| `context.{KEY}` |")]
        self.assertEqual(len(rows), 1)
        cell = rows[0].rstrip().rstrip("|").rsplit("|", 1)[1].strip()
        self.assertEqual([template, generator, cell], [default, default, f"`{default}`"])


@unittest.skipIf(yaml is None, "PyYAML required")
class _Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="decisions_key_"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.project_root = self.tmp / "project"
        self.plugin_root = self.tmp / "plugin"
        (self.project_root / "planwise").mkdir(parents=True)
        self.plugin_root.mkdir()
        shutil.copyfile(SHIPPED_TEMPLATE, self.plugin_root / "config.yaml.template")
        self.cfg = ip.InitConfig(project_name="DecisionsFixture", project_root=self.project_root,
                                 plugin_root=self.plugin_root)

    def config_path(self) -> Path:
        return self.project_root / "planwise" / "config.yaml"


class MigrateTests(_Base):
    def _generated_config(self) -> str:
        ip.generate_config(self.cfg)
        return self.config_path().read_text(encoding="utf-8")

    def test_migrate_adds_the_key_once_and_changes_no_other_line(self):
        before = "".join(line for line in self._generated_config().splitlines(keepends=True)
                         if line.strip() != f"{KEY}: stop")
        self.assertNotIn(f"  {KEY}:", before)
        self.config_path().write_text(before, encoding="utf-8")
        ip.migrate_config(self.cfg)
        after = self.config_path().read_text(encoding="utf-8")
        keyed = [line for line in after.splitlines() if line.startswith(f"  {KEY}:")]
        self.assertEqual(keyed, [f"  {KEY}: stop"])
        remaining = after.splitlines()
        remaining.remove(f"  {KEY}: stop")
        self.assertEqual(remaining, before.splitlines())

    def test_migrate_keeps_a_value_the_person_set(self):
        generated = self._generated_config()
        self.assertIn(f"  {KEY}: stop\n", generated)
        self.config_path().write_text(
            generated.replace(f"  {KEY}: stop\n", f"  {KEY}: recommend\n"), encoding="utf-8")
        ip.migrate_config(self.cfg)
        text = self.config_path().read_text(encoding="utf-8")
        self.assertEqual([line for line in text.splitlines() if line.startswith(f"  {KEY}:")],
                         [f"  {KEY}: recommend"])


class DoctorTests(_Base):
    def _check(self, context_lines: str) -> dict:
        self.config_path().write_text(
            "project:\n  planwise_root: planwise\n  plans_dir: Plans\n  backlog_dir: Backlog\n"
            "  feedback_dir: Feedback\ncontext:\n" + context_lines, encoding="utf-8")
        check = ip._doctor_config_parse_check(self.cfg)
        self.assertIsNotNone(check)
        self.assertEqual(check["state"], "ok", "an unknown value is an advisory, not a failure")
        return check

    def test_an_unknown_value_is_reported_by_name(self):
        for literal in ("reccomend", "true", "null"):
            with self.subTest(literal=literal):
                check = self._check(f"  {KEY}: {literal}\n")
                self.assertEqual(check["bad_decision_keys"], [KEY])
                self.assertIn(f"context.{KEY}", check["report"])

    def test_an_absent_or_known_value_reports_nothing(self):
        for lines in ("  plan_tier: pro\n", f"  {KEY}: recommend\n", f'  {KEY}: " STOP "\n'):
            with self.subTest(lines=lines):
                check = self._check(lines)
                self.assertEqual(check["bad_decision_keys"], [])
                self.assertNotIn(KEY, check["report"])


class CommandTests(_Base):
    """`assume` and `park` of the real script, each run in its own process."""

    RECORDS: ClassVar[dict] = {
        "assume": {"question": "Which wood?", "recommended": "A", "reason": "It lasts.",
                   "choices": [{"letter": "A", "text": "Oak"}, {"letter": "B", "text": "Pine"}]},
        "park": {"question": "Buy the paid quota?", "gate_class": "money", "blocks": []},
    }

    def _run(self, command: str, context_lines: str) -> "subprocess.CompletedProcess[str]":
        self.config_path().write_text(
            "project:\n  planwise_root: planwise\n  plans_dir: Plans\n  backlog_dir: Backlog\n"
            "context:\n" + context_lines, encoding="utf-8")
        record = self.tmp / f"{command}.json"
        record.write_text(json.dumps(self.RECORDS[command]), encoding="utf-8")
        return subprocess.run(
            [sys.executable, "-B", str(PLUGIN / "scripts" / "plan_decisions.py"), "--config",
             str(self.config_path()), command, "--plan", "Demo", "--record-file", str(record)],
            cwd=self.project_root, capture_output=True, text=True, encoding="utf-8", check=False)

    def ledger_dir(self) -> Path:
        return self.project_root / "planwise" / "Plans" / "Plan-Decisions"

    def _refused(self, context_lines: str) -> "list[str]":
        """Both commands are refused and no ledger folder appears. Returns what each one printed."""
        printed = []
        for command in self.RECORDS:
            with self.subTest(command=command):
                done = self._run(command, context_lines)
                self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
                self.assertIn(f"context.{KEY}", done.stdout)
                self.assertFalse(self.ledger_dir().exists())
                printed.append(done.stdout)
        return printed

    def test_an_absent_key_refuses_both_commands(self):
        for output in self._refused("  plan_tier: pro\n"):
            self.assertNotIn("unknown", output)

    def test_stop_refuses_both_commands(self):
        for output in self._refused(f"  {KEY}: stop\n"):
            self.assertNotIn("unknown", output)

    def test_a_misspelled_value_refuses_both_commands_and_is_named(self):
        for output in self._refused(f"  {KEY}: reccomend\n"):
            self.assertIn("'reccomend'", output)

    def test_recommend_accepts_the_same_two_records(self):
        for command in self.RECORDS:
            done = self._run(command, f"  {KEY}: recommend\n")
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        ledger = json.loads((self.ledger_dir() / "Demo.json").read_text(encoding="utf-8"))
        self.assertEqual([record["kind"] for record in ledger["records"]], ["assumed", "gate"])


if __name__ == "__main__":
    unittest.main()
