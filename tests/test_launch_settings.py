#!/usr/bin/env python3
"""Tests for the launch settings of an unattended auto run.

`context.launch_model` and `context.launch_effort` name the model and the effort
level that the auto-run launch line passes to `claude --bg`. These tests pin:

  * a config rendered from the shipped template holds both keys with their defaults;
  * `migrate_config` adds both keys to an existing `context:` block and keeps a value
    the person set;
  * the loader returns the defaults when the keys are absent;
  * doctor reports an effort outside the five levels, and an empty model;
  * `context.release_review` reads `on` unless it says `off`, and migrate adds it.

Run with:  python -m pytest tests/test_launch_settings.py -q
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

# The CLI's effort levels, from `claude --help`.
EFFORT_LEVELS = ("low", "medium", "high", "xhigh", "max")


@unittest.skipIf(yaml is None, "PyYAML required")
class _Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="launch_settings_"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.project_root = self.tmp / "project"
        self.plugin_root = self.tmp / "plugin"
        (self.project_root / "planwise").mkdir(parents=True)
        self.plugin_root.mkdir()
        shutil.copyfile(SHIPPED_TEMPLATE, self.plugin_root / "config.yaml.template")
        self.cfg = ip.InitConfig(project_name="LaunchFixture", project_root=self.project_root,
                                 plugin_root=self.plugin_root)

    def config_path(self) -> Path:
        return self.project_root / "planwise" / "config.yaml"

    def context(self) -> dict:
        data = yaml.safe_load(self.config_path().read_text(encoding="utf-8")) or {}
        return data.get("context") or {}


class RenderedConfigTests(_Base):
    def test_a_rendered_config_holds_both_keys_with_their_defaults(self):
        result, _rel = ip.generate_config(self.cfg)
        self.assertEqual(result, ip.ConfigResult.CREATED)
        context = self.context()
        self.assertEqual(context.get("launch_model"), "opus")
        self.assertEqual(context.get("launch_effort"), "high")


class MigrateTests(_Base):
    def test_migrate_adds_both_keys_to_a_config_that_lacks_them(self):
        self.config_path().write_text(
            "project:\n  name: Mig\ncontext:\n  plan_tier: pro\n  context_window: 200000\n", encoding="utf-8")
        ip.migrate_config(self.cfg)
        context = self.context()
        self.assertEqual(context.get("launch_model"), "opus")
        self.assertEqual(context.get("launch_effort"), "high")
        # A bare `on` is a YAML boolean, so the getter, not the raw value, is what the script reads.
        self.assertIn("  auto_run_land: on\n", self.config_path().read_text(encoding="utf-8"))
        self.assertEqual(config_loader.get_auto_run_land({"context": context}), "on")
        self.assertIn("  auto_run_session_cap: on\n", self.config_path().read_text(encoding="utf-8"))
        self.assertEqual(context.get("auto_run_max_sessions"), 10)
        self.assertEqual(config_loader.get_auto_run_session_cap({"context": context}), 10)
        self.assertIn("  release_review: on\n", self.config_path().read_text(encoding="utf-8"))
        self.assertEqual(config_loader.get_release_review({"context": context}), "on")
        self.assertEqual(context.get("plan_tier"), "pro")

    def test_migrate_keeps_a_release_review_the_person_turned_off(self):
        self.config_path().write_text(
            "project:\n  name: Mig\ncontext:\n  plan_tier: pro\n  release_review: off\n", encoding="utf-8")
        ip.migrate_config(self.cfg)
        text = self.config_path().read_text(encoding="utf-8")
        self.assertEqual(text.count("  release_review: off\n"), 1)
        self.assertEqual(text.count("release_review:"), 1)
        self.assertEqual(config_loader.get_release_review({"context": self.context()}), "off")

    def test_migrate_keeps_a_value_the_person_set(self):
        self.config_path().write_text(
            "project:\n  name: Mig\ncontext:\n  plan_tier: pro\n  launch_model: sonnet\n  launch_effort: max\n",
            encoding="utf-8")
        ip.migrate_config(self.cfg)
        context = self.context()
        self.assertEqual(context.get("launch_model"), "sonnet")
        self.assertEqual(context.get("launch_effort"), "max")
        text = self.config_path().read_text(encoding="utf-8")
        self.assertEqual(text.count("launch_model:"), 1)
        self.assertEqual(text.count("launch_effort:"), 1)


class LoaderTests(unittest.TestCase):
    def test_the_loader_returns_the_defaults_when_the_keys_are_absent(self):
        for config in ({}, {"context": {}}, {"context": None}):
            with self.subTest(config=config):
                self.assertEqual(config_loader.get_launch_config(config),
                                 {"launch_model": "opus", "launch_effort": "high"})

    def test_the_loader_returns_a_set_value(self):
        config = {"context": {"launch_model": "sonnet", "launch_effort": "max"}}
        self.assertEqual(config_loader.get_launch_config(config),
                         {"launch_model": "sonnet", "launch_effort": "max"})

    def test_the_land_key_reads_on_when_absent_and_off_when_unreadable(self):
        cases = (({}, "on"), ({"context": {}}, "on"), ({"context": None}, "on"), ({"context": {"auto_run_land": "on"}}, "on"),
                 ({"context": {"auto_run_land": " Off "}}, "off"), ({"context": {"auto_run_land": True}}, "on"),
                 ({"context": {"auto_run_land": False}}, "off"), ({"context": {"auto_run_land": "onn"}}, "off"),
                 ({"context": {"auto_run_land": None}}, "off"), ({"context": {"auto_run_land": 1}}, "off"))
        for config, expected in cases:
            with self.subTest(config=config):
                self.assertEqual(config_loader.get_auto_run_land(config), expected)

    def test_the_release_review_key_reads_on_unless_it_is_off(self):
        cases = (({}, "on"), ({"context": {}}, "on"), ({"context": None}, "on"),
                 ({"context": {"release_review": "on"}}, "on"), ({"context": {"release_review": True}}, "on"),
                 ({"context": {"release_review": " Off "}}, "off"), ({"context": {"release_review": False}}, "off"),
                 ({"context": {"release_review": "offf"}}, "on"), ({"context": {"release_review": None}}, "on"),
                 ({"context": {"release_review": 0}}, "on"))
        for config, expected in cases:
            with self.subTest(config=config):
                self.assertEqual(config_loader.get_release_review(config), expected)

    def test_the_effort_levels_are_the_five_cli_levels(self):
        self.assertEqual(tuple(config_loader.LAUNCH_EFFORT_LEVELS), EFFORT_LEVELS)


class DoctorTests(_Base):
    def _check(self, context_lines: str) -> dict:
        self.config_path().write_text(
            "project:\n  planwise_root: planwise\n  plans_dir: Plans\n  backlog_dir: Backlog\n"
            "  feedback_dir: Feedback\ncontext:\n" + context_lines, encoding="utf-8")
        check = ip._doctor_config_parse_check(self.cfg)
        self.assertIsNotNone(check)
        self.assertEqual(check["state"], "ok", "a bad launch value is an advisory, not a failure")
        return check

    def test_doctor_reports_an_effort_outside_the_five_levels(self):
        check = self._check("  launch_model: opus\n  launch_effort: turbo\n")
        self.assertEqual(check["bad_launch_keys"], ["launch_effort"])
        self.assertIn("context.launch_effort", check["report"])
        for level in EFFORT_LEVELS:
            self.assertIn(level, check["report"])

    def test_doctor_reports_an_empty_model(self):
        check = self._check('  launch_model: ""\n  launch_effort: high\n')
        self.assertEqual(check["bad_launch_keys"], ["launch_model"])
        self.assertIn("context.launch_model", check["report"])

    def test_doctor_reports_a_model_name_with_a_space(self):
        check = self._check('  launch_model: "claude opus"\n  launch_effort: high\n')
        self.assertEqual(check["bad_launch_keys"], ["launch_model"])
        self.assertEqual(config_loader.get_launch_config({"context": {"launch_model": "claude opus"}})["launch_model"],
                         "opus")
        self.assertEqual(config_loader.get_launch_config({"context": {"launch_model": "claude-opus-4[1m]"}})
                         ["launch_model"], "claude-opus-4[1m]")

    def test_doctor_is_silent_on_good_or_absent_values(self):
        for lines in ("  launch_model: sonnet\n  launch_effort: xhigh\n", "  plan_tier: pro\n"):
            with self.subTest(lines=lines):
                check = self._check(lines)
                self.assertEqual(check["bad_launch_keys"], [])
                self.assertNotIn("launch_", check["report"])


if __name__ == "__main__":
    unittest.main()
