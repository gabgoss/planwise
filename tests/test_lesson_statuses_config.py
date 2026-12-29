#!/usr/bin/env python3
"""The lesson status vocabulary is declared once, in config, and the surfaces
that restate it cannot drift from it.

`config.yaml.template` carries `lesson_statuses:` (declarative — see its own
comment block); `references/lessons-schema.md`'s Status Definitions table
defines what each value means; and flip_lesson_status.py validates a flip
against its own VALID tuple. These tests are the cross-surface equality that
keeps the three in agreement — the state-detecting gate the config key
promises.

`TestUpgradeAddsMissingStatus` covers the one additive merge into an existing
list: `config_gen.migrate_config` adds each shipped value the list lacks.

Run with:  python -m unittest tests/test_lesson_statuses_config.py
"""

import contextlib
import io
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import artifact_upgrade
import config_gen
import flip_lesson_status
import init_project
import lessons_index_schema
from simulated_error import simulated_errors

PLUGIN = Path(__file__).resolve().parent.parent / "plugins" / "planwise"
TEMPLATE = PLUGIN / "config.yaml.template"
SCHEMA_REF = PLUGIN / "references" / "lessons-schema.md"

DECLARED = ["documented", "promoted", "applied", "rule", "orphaned", "superseded", "discarded"]


def template_lesson_statuses(text: str) -> list[str]:
    block = config_gen.extract_top_level_block(text, "lesson_statuses")
    if block is None:
        return []
    return re.findall(r"^\s*-\s*([A-Za-z_]+)\s*$", block, re.MULTILINE)


def schema_status_table(text: str) -> list[str]:
    # The reference has no `---` dividers between sections, unlike the
    # retired seed's `## Status Definitions` block — bound the section at
    # the next `## ` heading instead.
    section = text.split("## Status Definitions", 1)[1].split("\n## ", 1)[0]
    return re.findall(r"^\|\s*`([A-Za-z_]+)`\s*\|", section, re.MULTILINE)


class TestLessonStatusVocabulary(unittest.TestCase):
    def setUp(self):
        self.template_text = TEMPLATE.read_text(encoding="utf-8")
        self.schema_text = SCHEMA_REF.read_text(encoding="utf-8")

    def test_template_declares_the_vocabulary(self):
        self.assertEqual(template_lesson_statuses(self.template_text), DECLARED)

    def test_template_places_lesson_statuses_beside_statuses(self):
        text = self.template_text
        self.assertLess(text.index("\nstatuses:"), text.index("\nlesson_statuses:"))
        self.assertLess(text.index("\nlesson_statuses:"), text.index("\nbuild_commands:"))

    def test_schema_table_and_template_agree(self):
        """references/lessons-schema.md's Status Definitions table defines
        each value's meaning and defers to config for the list; the two
        sets must be equal."""
        self.assertEqual(set(schema_status_table(self.schema_text)), set(DECLARED))

    def test_flip_script_accepts_only_declared_values(self):
        self.assertEqual(
            set(flip_lesson_status.VALID),
            set(DECLARED),
            f"flip_lesson_status.VALID must equal config's declared set exactly "
            f"(extra: {set(flip_lesson_status.VALID) - set(DECLARED)}; "
            f"missing: {set(DECLARED) - set(flip_lesson_status.VALID)})",
        )

    def test_default_fallback_equals_the_declared_set(self):
        """A config with no `lesson_statuses:` key falls back to this set, so a
        value it lacks makes the index generator refuse a valid lesson."""
        self.assertEqual(set(lessons_index_schema._DEFAULT_LESSON_STATUSES), set(DECLARED))

    def test_key_is_migrated_into_existing_configs(self):
        self.assertIn("lesson_statuses", config_gen.MIGRATABLE_TOP_LEVEL_KEYS)
        block = config_gen.extract_top_level_block(self.template_text, "lesson_statuses")
        self.assertIsNotNone(block)
        self.assertIn("lesson_statuses:", block)
        self.assertIn("DECLARATIVE", block, "the decision must travel with the key")

    def test_parser_fires_on_a_known_bad_template(self):
        """Direction dry-run: the same extractor must see a missing value."""
        mutated = self.template_text.replace(f"  - {DECLARED[-1]}\n", "", 1)
        self.assertEqual(template_lesson_statuses(mutated), DECLARED[:-1])


OLD = DECLARED[:5]  # the list a project got before `superseded` and `discarded` shipped
NEW = DECLARED[5:]
NEW_NAMES = [f"lesson_statuses.{value}" for value in NEW]


class TestUpgradeAddsMissingStatus(unittest.TestCase):
    """An existing `lesson_statuses:` list gains each shipped value it lacks."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cfg = config_gen.InitConfig(
            project_name="Sample", project_root=Path(tmp.name), plugin_root=PLUGIN)
        self.config_path = Path(tmp.name) / "planwise" / "config.yaml"
        self.config_path.parent.mkdir()

    def _migrate(self, text: str) -> tuple[str, list[str]]:
        self.config_path.write_text(text, encoding="utf-8")
        _path, added, present = config_gen.migrate_config(self.cfg)
        self.assertIn("lesson_statuses", present)
        return self.config_path.read_text(encoding="utf-8"), added

    def _current_config(self) -> str:
        """A config that lacks no key: what the real generator writes."""
        status, _rel = config_gen.generate_config(self.cfg)
        self.assertEqual(status, config_gen.ConfigResult.CREATED)
        return self.config_path.read_text(encoding="utf-8")

    def test_indented_list_gains_the_values_and_nothing_else_changes(self):
        full = self._current_config()
        old = full.replace("".join(f"  - {value}\n" for value in NEW), "", 1)
        self.assertNotEqual(old, full)
        result, added = self._migrate(old)
        self.assertEqual(result, full)
        self.assertEqual(added, NEW_NAMES)

    def test_column_zero_list_gains_the_values_in_place(self):
        dumped = yaml.safe_dump({"lesson_statuses": OLD, "statuses": ["COMPLETE"]}, sort_keys=False)
        self.assertIn("\n- orphaned\nstatuses:", dumped)
        result, added = self._migrate(dumped)
        expected = dumped.replace("- orphaned\n", "- orphaned\n- superseded\n- discarded\n")
        self.assertTrue(result.startswith(expected), result[:300])
        self.assertEqual([name for name in added if "." in name and name.startswith("lesson")], NEW_NAMES)
        self.assertEqual(yaml.safe_load(result)["lesson_statuses"], DECLARED)

    def test_key_add_branch_reports_the_new_key_and_the_values(self):
        """A config that also lacks top-level keys takes the other write path."""
        _result, added = self._migrate("lesson_statuses:\n  - documented\n")
        self.assertIn("plan_statuses", added)
        self.assertEqual(added[-6:], [f"lesson_statuses.{value}" for value in DECLARED[1:]])

    def test_comments_and_blank_lines_stay_where_they_are(self):
        text = (
            "lesson_statuses:  # ours\n"
            "    # the open states\n"
            "    - documented  # new\n"
            "\n"
            "    - 'promoted'\n"
            "    - applied\n"
            "    - rule\n"
            "    - orphaned # last\n"
            "    # after the list\n"
            "\n"
            "# the backlog\n"
            "statuses:\n"
            "  - COMPLETE\n"
        )
        merged, added = config_gen.merge_lesson_statuses(text, DECLARED, yaml.safe_load(text)["lesson_statuses"])
        self.assertEqual(
            merged,
            text.replace("# last\n", "# last\n    - superseded\n    - discarded\n"),
        )
        self.assertEqual(added, NEW_NAMES)

    def test_second_run_is_byte_identical(self):
        self._migrate("lesson_statuses:\n- documented\n")
        once = self.config_path.read_bytes()
        _path, added, _present = config_gen.migrate_config(self.cfg)
        self.assertEqual(added, [])
        self.assertEqual(self.config_path.read_bytes(), once)

    def test_custom_value_stays(self):
        text = "lesson_statuses:\n  - documented\n  - parked\n"
        result, _added = self._migrate(text)
        self.assertTrue(result.startswith(text))
        self.assertEqual(
            yaml.safe_load(result)["lesson_statuses"], ["documented", "parked", *DECLARED[1:]])

    def test_list_without_a_final_newline_stays_valid(self):
        text = "lesson_statuses:\n  - documented"
        merged, _added = config_gen.merge_lesson_statuses(text, DECLARED, ["documented"])
        self.assertEqual(yaml.safe_load(merged)["lesson_statuses"], DECLARED)

    def test_list_the_merge_cannot_edit_is_unchanged(self):
        cases = {
            "absent key": "statuses:\n  - COMPLETE\n",
            "null list": "lesson_statuses:\nstatuses:\n  - COMPLETE\n",
            "empty inline list": "lesson_statuses: []\n",
            "inline list": "lesson_statuses: [documented, promoted]\n",
            "inline list on the next line": "lesson_statuses:\n  [documented, promoted]\n",
            "scalar": "lesson_statuses: documented\n",
            "anchored list": "lesson_statuses: &ls\n  - documented\n",
            "value over two lines": "lesson_statuses:\n  - documented\n  - >-\n    promoted\n",
            "item lines inside a value": 'lesson_statuses:\n  - "a\n  - b"\n',
        }
        for name, text in cases.items():
            with self.subTest(name):
                declared = yaml.safe_load(text).get("lesson_statuses")
                self.assertEqual(config_gen.merge_lesson_statuses(text, DECLARED, declared), (text, []))

    def test_migrate_keeps_an_empty_and_an_inline_list(self):
        for line in ("lesson_statuses: []\n", "lesson_statuses: [documented, promoted]\n"):
            with self.subTest(line):
                result, added = self._migrate(line)
                self.assertTrue(result.startswith(line))
                self.assertEqual([name for name in added if name.startswith("lesson_statuses")], [])

    def _upgrade_at_current_pin(self, statuses_block: str) -> tuple[str, str]:
        """Run the real upgrade entry on a config whose pin is current.

        Returns the config text after the run and the captured output."""
        version = config_gen.read_plugin_version(PLUGIN)
        self.cfg.plugin_version = version
        full = self._current_config()
        block = config_gen.extract_top_level_block(full, "lesson_statuses")
        listed = block[block.index("\nlesson_statuses:") + 1:]  # skip the comment that names the key
        self.config_path.write_text(full.replace(listed, statuses_block, 1), encoding="utf-8")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(artifact_upgrade._run_upgrade(self.cfg), 0)
        self.assertIn("Already up to date", out.getvalue())
        return self.config_path.read_text(encoding="utf-8"), out.getvalue()

    def test_upgrade_at_a_current_pin_adds_the_values(self):
        """The refusal text says to run the upgrade, so a run that has no
        version to move must still add the value."""
        result, out = self._upgrade_at_current_pin("lesson_statuses:\n  - documented\n  - promoted")
        self.assertEqual(yaml.safe_load(result)["lesson_statuses"], DECLARED)
        self.assertIn("Lesson statuses: added lesson_statuses.applied", out)

    def test_upgrade_names_the_values_an_inline_list_lacks(self):
        line = "lesson_statuses: [documented, promoted, applied, rule, orphaned]"
        result, out = self._upgrade_at_current_pin(line)
        self.assertIn(line + "\n", result)
        self.assertIn("lacks superseded, discarded", out)

    def test_a_config_that_cannot_be_written_warns_and_the_upgrade_goes_on(self):
        sim = self.enterContext(simulated_errors())
        self.enterContext(mock.patch.object(
            config_gen, "write_config_checked", side_effect=sim.side_effect(PermissionError("locked"))))
        result, out = self._upgrade_at_current_pin("lesson_statuses:\n  - documented")
        self.assertEqual(yaml.safe_load(result)["lesson_statuses"], ["documented"])
        self.assertIn("Lesson statuses: warning - no value was added to config.yaml (locked)", out)

    def test_a_migrate_or_version_upgrade_on_a_locked_config_fails_with_a_message(self):
        """Both must write the config, so they stop with exit 2 and never with a traceback."""
        full = self._current_config()
        old = full.replace("".join(f"  - {value}\n" for value in NEW), "", 1)
        old = re.sub(r'(?m)^plugin_version: [^\r\n]*', 'plugin_version: "0.0.1"', old)
        self.cfg.plugin_version = config_gen.read_plugin_version(PLUGIN)
        for run, message in (
            (init_project._run_migrate, "Migration failed: locked"),
            (artifact_upgrade._run_upgrade, "Upgrade failed during migrate phase: locked"),
        ):
            with self.subTest(message), simulated_errors() as sim:
                self.config_path.write_text(old, encoding="utf-8")
                err = io.StringIO()
                with mock.patch.object(
                    config_gen, "write_config_checked", side_effect=sim.side_effect(PermissionError("locked"))
                ), contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
                    self.assertEqual(run(self.cfg), 2)
                self.assertIn(message, err.getvalue())
                self.assertEqual(self.config_path.read_text(encoding="utf-8"), old)

    def test_upgrade_is_silent_on_a_complete_list(self):
        block = "lesson_statuses:\n" + "\n".join(f"  - {value}" for value in DECLARED)
        _result, out = self._upgrade_at_current_pin(block)
        self.assertNotIn("Lesson statuses:", out)

    def test_upgrade_names_every_value_an_empty_list_lacks(self):
        """The generator refuses every lesson on an empty list, so silence would mislead."""
        result, out = self._upgrade_at_current_pin("lesson_statuses: []")
        self.assertIn("lesson_statuses: []\n", result)
        self.assertIn(f"lacks {', '.join(DECLARED)}, and its", out)

    def test_backfill_is_silent_when_the_config_holds_no_list(self):
        for text in ("statuses:\n  - COMPLETE\n", "lesson_statuses:\n", "lesson_statuses: documented\n", ""):
            with self.subTest(text):
                self.config_path.write_text(text, encoding="utf-8")
                self.assertIsNone(config_gen.backfill_lesson_statuses(self.cfg, self.config_path))
                self.assertEqual(self.config_path.read_text(encoding="utf-8"), text)

    def test_migrate_output_names_the_values_an_inline_list_lacks(self):
        self.config_path.write_text("lesson_statuses: [documented, promoted, applied, rule]\n", encoding="utf-8")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(init_project._run_migrate(self.cfg), 0)
        self.assertIn("lacks orphaned, superseded, discarded", out.getvalue())

    def test_migrate_output_names_each_added_value(self):
        self.config_path.write_text("lesson_statuses:\n  - documented\n", encoding="utf-8")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(init_project._run_migrate(self.cfg), 0)
        self.assertIn("  + lesson_statuses.discarded\n", out.getvalue())


if __name__ == "__main__":
    unittest.main()
