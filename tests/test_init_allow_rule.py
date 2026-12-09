#!/usr/bin/env python3
"""Tests for the init allow rule: configure_settings() adds the plan build tool
to permissions.allow only when InitConfig.allow_build_plan is on.

Every case writes only inside a temp folder.
"""

import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
PLUGIN = Path(__file__).resolve().parent.parent / "plugins" / "planwise"
sys.path.insert(0, str(PLUGIN / "scripts"))

import init_project as ip

ENTRY = "mcp__planwise__build_plan"


class TestInitAllowRule(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="planwise_allow_test_"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.plugin_root = self.tmp / "cache" / "planwise-marketplace" / "planwise" / "1.0.3"
        self.plugin_root.mkdir(parents=True)
        self.project_root = self.tmp / "project"
        (self.project_root / ".claude").mkdir(parents=True)
        self.settings_path = self.project_root / ".claude" / "settings.json"

    def _cfg(self, allow: bool) -> ip.InitConfig:
        return ip.InitConfig(
            project_name="TestProject",
            project_root=self.project_root,
            plugin_root=self.plugin_root,
            install_scope=ip.InstallScope("project"),
            allow_build_plan=allow,
        )

    def _settings(self) -> dict:
        return json.loads(self.settings_path.read_text(encoding="utf-8"))

    def test_flag_off_writes_no_allow_key(self):
        ip.configure_settings(self._cfg(False))
        self.assertNotIn("allow", self._settings()["permissions"])

    def test_flag_on_writes_the_entry_once(self):
        ip.configure_settings(self._cfg(True))
        self.assertEqual(self._settings()["permissions"]["allow"], [ENTRY])

    def test_second_run_adds_no_duplicate(self):
        ip.configure_settings(self._cfg(True))
        _path, _dir, status = ip.configure_settings(self._cfg(True))
        self.assertEqual(self._settings()["permissions"]["allow"], [ENTRY])
        self.assertEqual(status, "unchanged")

    def test_existing_allow_entries_keep_their_order(self):
        existing = ["Bash(git status)", "Read(./docs/**)", "Bash(ls)"]
        self.settings_path.write_text(json.dumps({"permissions": {"allow": list(existing)}}), encoding="utf-8")
        ip.configure_settings(self._cfg(True))
        self.assertEqual(self._settings()["permissions"]["allow"], existing + [ENTRY])

    def test_existing_allow_list_untouched_with_flag_off(self):
        existing = ["Bash(git status)"]
        self.settings_path.write_text(json.dumps({"permissions": {"allow": list(existing)}}), encoding="utf-8")
        ip.configure_settings(self._cfg(False))
        self.assertEqual(self._settings()["permissions"]["allow"], existing)

    def test_non_list_allow_does_not_raise_and_stays_untouched(self):
        for bad in (None, "Bash(ls)", {"a": 1}):
            with self.subTest(allow=bad):
                self.settings_path.write_text(json.dumps({"permissions": {"allow": bad}}), encoding="utf-8")
                err = io.StringIO()
                with contextlib.redirect_stderr(err):
                    ip.configure_settings(self._cfg(True))
                self.assertEqual(self._settings()["permissions"]["allow"], bad)
                self.assertIn("allow", err.getvalue())

    def _main(self, *extra: str) -> str:
        """Run main() against the temp project. Home and the user-scope writer never reach a real file."""
        argv = ["init_project.py", "--name", "TestProject", "--project-root", str(self.project_root), *extra]
        out = io.StringIO()
        env = {"HOME": str(self.tmp), "USERPROFILE": str(self.tmp)}
        with (
            mock.patch.object(sys, "argv", argv),
            mock.patch.dict(os.environ, env),
            mock.patch.object(ip, "configure_thrifty_sonic", return_value=[]),
            contextlib.redirect_stdout(out),
            contextlib.suppress(SystemExit),
        ):
            ip.main()
        return out.getvalue()

    def test_cli_flag_writes_the_entry_once_through_main(self):
        self._main("--allow-build-plan")
        self._main("--allow-build-plan")
        self.assertEqual(self._settings()["permissions"]["allow"], [ENTRY])

    def test_banner_prints_added_only_on_the_adding_run(self):
        first = self._main("--allow-build-plan")
        second = self._main("--allow-build-plan")
        self.assertIn(f"+ allow: {ENTRY}", first)
        self.assertNotIn("+ allow:", second)
        self.assertIn(f"= allow: {ENTRY} (already present)", second)

    def test_non_list_allow_prints_the_skipped_line_not_already_present(self):
        self.settings_path.write_text(json.dumps({"permissions": {"allow": "Bash(ls)"}}), encoding="utf-8")
        out = self._main("--allow-build-plan")
        self.assertNotIn("already present", out)
        self.assertNotIn("+ allow:", out)
        self.assertIn(f"! allow: {ENTRY} not added (permissions.allow is not a list)", out)

    def test_omit_paragraph_names_the_allow_flag(self):
        text = (PLUGIN / "handlers" / "init.md").read_text(encoding="utf-8")
        omit = next(line for line in text.splitlines() if line.startswith("Omit the `--token-saver` flag"))
        self.assertIn("--allow-build-plan", omit)

    def test_fallback_handler_carries_the_allow_step(self):
        text = (PLUGIN / "handlers" / "init-fallback.md").read_text(encoding="utf-8")
        self.assertIn(ENTRY, text)
        self.assertIn("allow_build_plan", text)

    def test_init_handler_command_block_carries_the_flag(self):
        text = (PLUGIN / "handlers" / "init.md").read_text(encoding="utf-8")
        block = text.split('python "{plugin_root}/scripts/init_project.py" --name', 1)[1].split("```", 1)[0]
        self.assertIn("--allow-build-plan", block)


if __name__ == "__main__":
    unittest.main()
