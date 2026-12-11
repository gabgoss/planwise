#!/usr/bin/env python3
"""Tests for the two config keys that turn on the unattended plan chain.

`context.plan_auto_run` and `context.skip_review` both default to false. These
tests pin:

  * `get_plan_chain_config` returns exactly `plan_auto_run`, `skip_review` and
    `gate_limit`, and reads a value that is not a YAML boolean as false;
  * `gate_limit` is the `window` of `token_saver_session_checkpoint`, so the
    chain and the run handler share one limit;
  * `--migrate` adds both keys to a config that lacks them and keeps a value
    the person set;
  * doctor reports a key that holds a value that is not a boolean;
  * the shipped template holds both keys with the value false.

Run with:  python -m pytest tests/test_plan_chain_config.py -q
"""

import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import config_loader
import init_project as ip

try:
    import yaml
except ImportError:  # pragma: no cover - PyYAML ships with the dev environment
    yaml = None

SHIPPED_TEMPLATE = Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "config.yaml.template"
KEYS = ("plan_auto_run", "skip_review")


def _load(text: str) -> dict:
    return yaml.safe_load(text) or {}


@unittest.skipIf(yaml is None, "PyYAML required")
class AccessorTests(unittest.TestCase):
    def test_absent_keys_read_false_false_and_the_default_limit(self):
        for text in ("project:\n  name: X\n", "context:\n  plan_tier: pro\n", "context: 5\n", "context:\n"):
            with self.subTest(text=text):
                self.assertEqual(
                    config_loader.get_plan_chain_config(_load(text)),
                    {"plan_auto_run": False, "skip_review": False, "gate_limit": 400000},
                )

    def test_the_return_keys_are_exactly_three(self):
        self.assertEqual(set(config_loader.get_plan_chain_config({})), {"plan_auto_run", "skip_review", "gate_limit"})

    def test_a_boolean_reads_as_written(self):
        for key in KEYS:
            for value in ("true", "false"):
                with self.subTest(key=key, value=value):
                    got = config_loader.get_plan_chain_config(_load(f"context:\n  {key}: {value}\n"))
                    self.assertIs(got[key], value == "true")
                    other = next(k for k in KEYS if k != key)
                    self.assertIs(got[other], False)

    def test_a_value_that_is_not_a_boolean_reads_false(self):
        for key in KEYS:
            for literal in ('"yes"', '"true"', "1", "0", "null", "7"):
                with self.subTest(key=key, literal=literal):
                    got = config_loader.get_plan_chain_config(_load(f"context:\n  {key}: {literal}\n"))
                    self.assertIs(got[key], False)

    def test_the_limit_is_the_checkpoint_window(self):
        text = "context:\n  token_saver_session_checkpoint: {window: 150000, turns: 194}\n"
        self.assertEqual(config_loader.get_plan_chain_config(_load(text))["gate_limit"], 150000)


@unittest.skipIf(yaml is None, "PyYAML required")
class _Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="plan_chain_config_"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.project_root = self.tmp / "project"
        self.plugin_root = self.tmp / "plugin"
        (self.project_root / "planwise").mkdir(parents=True)
        self.plugin_root.mkdir()
        shutil.copyfile(SHIPPED_TEMPLATE, self.plugin_root / "config.yaml.template")
        self.cfg = ip.InitConfig(project_name="ChainFixture", project_root=self.project_root,
                                 plugin_root=self.plugin_root)

    def config_path(self) -> Path:
        return self.project_root / "planwise" / "config.yaml"

    def context(self) -> dict:
        return _load(self.config_path().read_text(encoding="utf-8")).get("context") or {}


class MigrateTests(_Base):
    def _real_config_without_the_keys(self) -> str:
        """A config text rendered by the real generator, with the two key lines removed."""
        ip.generate_config(self.cfg)
        text = self.config_path().read_text(encoding="utf-8")
        kept = [line for line in text.splitlines(keepends=True)
                if line.strip() not in ("plan_auto_run: false", "skip_review: false")]
        return "".join(kept)

    def test_migrate_adds_both_keys_once_and_changes_no_other_line(self):
        before = self._real_config_without_the_keys()
        self.config_path().write_text(before, encoding="utf-8")
        ip.migrate_config(self.cfg)
        after = self.config_path().read_text(encoding="utf-8")
        self.assertEqual(self.context().get("plan_auto_run"), False)
        self.assertEqual(self.context().get("skip_review"), False)
        for key in KEYS:
            lines_with_key = [line for line in after.splitlines() if line.startswith(f"  {key}:")]
            self.assertEqual(lines_with_key, [f"  {key}: false"])
        before_lines = before.splitlines()
        after_lines = after.splitlines()
        added = [line for line in after_lines if line not in before_lines]
        self.assertEqual(sorted(line.strip() for line in added),
                         ["plan_auto_run: false", "skip_review: false"])
        self.assertEqual([line for line in before_lines if line not in after_lines], [])

    def test_migrate_keeps_a_value_the_person_set_byte_identical(self):
        self.config_path().write_text(
            "project:\n  name: Mig\ncontext:\n  plan_tier: pro\n  plan_auto_run: true\n", encoding="utf-8")
        ip.migrate_config(self.cfg)
        text = self.config_path().read_text(encoding="utf-8")
        self.assertIn("  plan_auto_run: true\n", text)
        self.assertEqual(text.count("plan_auto_run:"), 1)
        self.assertEqual(self.context().get("plan_auto_run"), True)
        self.assertEqual(self.context().get("skip_review"), False)


class DoctorTests(_Base):
    def _check(self, context_lines: str) -> dict:
        self.config_path().write_text(
            "project:\n  planwise_root: planwise\n  plans_dir: Plans\n  backlog_dir: Backlog\n"
            "  feedback_dir: Feedback\ncontext:\n" + context_lines, encoding="utf-8")
        check = ip._doctor_config_parse_check(self.cfg)
        self.assertIsNotNone(check)
        self.assertEqual(check["state"], "ok", "a bad chain value is an advisory, not a failure")
        return check

    def test_a_quoted_value_is_reported(self):
        for key in KEYS:
            with self.subTest(key=key):
                check = self._check(f'  {key}: "yes"\n')
                self.assertEqual(check["bad_chain_keys"], [key])
                self.assertIn(f"context.{key}", check["report"])

    def test_a_number_or_null_is_reported(self):
        check = self._check("  plan_auto_run: 1\n  skip_review: null\n")
        self.assertEqual(check["bad_chain_keys"], ["plan_auto_run", "skip_review"])

    def test_absent_or_boolean_keys_report_nothing(self):
        for lines in ("  plan_tier: pro\n", "  plan_auto_run: true\n  skip_review: false\n",
                      "  plan_auto_run: on\n  skip_review: off\n"):
            with self.subTest(lines=lines):
                check = self._check(lines)
                self.assertEqual(check["bad_chain_keys"], [])
                self.assertNotIn("plan_auto_run", check["report"])
                self.assertNotIn("skip_review", check["report"])


@unittest.skipIf(yaml is None, "PyYAML required")
class TemplateTests(unittest.TestCase):
    def test_the_shipped_template_holds_both_keys_with_false(self):
        text = SHIPPED_TEMPLATE.read_text(encoding="utf-8")
        for key in KEYS:
            with self.subTest(key=key):
                self.assertEqual(text.count(f"\n  {key}: false"), 1)

    def test_both_keys_are_migratable_context_subkeys(self):
        import config_gen
        subkeys = dict(config_gen.MIGRATABLE_CONTEXT_SUBKEYS)
        for key in KEYS:
            self.assertEqual(subkeys.get(key), "false")


if __name__ == "__main__":
    unittest.main()
