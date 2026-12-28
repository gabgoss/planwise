#!/usr/bin/env python3
"""The `lessons:` block is declared, defaulted and migratable.

The block holds the settings of session-script capture. These tests pin three
surfaces to each other: the loader accessor (`config_loader.get_lessons_config`
and its default constants), the shipped `config.yaml.template` block, and
`config_gen.MIGRATABLE_TOP_LEVEL_KEYS`, which decides whether `--migrate` copies
the block into an existing project's config.

Each test builds a temp tree and none reads or mutates the live project's config.

Run with:  python -m pytest tests/test_lessons_block_config.py -q
"""

import contextlib
import io
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import config_gen
import config_loader
import init_project as ip

try:
    import yaml

    HAS_YAML = True
except ImportError:  # pragma: no cover - the suite needs PyYAML
    HAS_YAML = False

PLUGIN = Path(__file__).resolve().parent.parent / "plugins" / "planwise"
TEMPLATE = PLUGIN / "config.yaml.template"

EXPECTED_EXTENSIONS = [".py", ".ps1", ".sh", ".ts", ".js", ".mjs", ".cjs"]
EXPECTED_DEFAULT = {
    "auto_capture_scripts": True,
    "script_extensions": EXPECTED_EXTENSIONS,
    "script_dirs": [],
}

CONFIG_WITHOUT_THE_BLOCK = """# A project config written before the lessons block existed.
project:
  name: "Sample"
  planwise_root: "planwise"
  plans_dir: "Plans"

lesson_statuses:
  - documented
  - promoted
"""

CONFIG_WITH_A_CUSTOM_BLOCK = """# A project config that customised its script capture.
project:
  name: "Sample"
  planwise_root: "planwise"
  plans_dir: "Plans"

# Our own settings -- keep this comment.
lessons:
  auto_capture_scripts: false
  script_dirs:
    - tools/scratch
"""


def parsed_block(text: str) -> dict:
    block = config_gen.extract_top_level_block(text, "lessons")
    if block is None:
        return {}
    return yaml.safe_load(block)["lessons"]


class TestTemplateDeclaresTheBlock(unittest.TestCase):
    def setUp(self):
        if not HAS_YAML:
            self.skipTest("PyYAML required to parse the block")
        self.template_text = TEMPLATE.read_text(encoding="utf-8")

    def test_template_block_holds_the_three_default_values(self):
        self.assertEqual(parsed_block(self.template_text), EXPECTED_DEFAULT)

    def test_template_places_the_block_between_check_kinds_and_plan_statuses(self):
        text = self.template_text
        self.assertLess(text.index("\nlesson_check_kinds:"), text.index("\nlessons:"))
        self.assertLess(text.index("\nlessons:"), text.index("\nplan_statuses:"))

    def test_template_key_appears_once_at_the_top_level(self):
        self.assertEqual(len(re.findall(r"^lessons:", self.template_text, re.MULTILINE)), 1)

    def test_extractor_fires_on_a_known_bad_template(self):
        """Direction dry-run: the same extractor must see a missing value."""
        self.assertIn("    - .ps1\n", self.template_text)
        mutated = self.template_text.replace("    - .ps1\n", "", 1)
        self.assertNotEqual(parsed_block(mutated), EXPECTED_DEFAULT)
        self.assertEqual(len(parsed_block(mutated)["script_extensions"]), 6)


class TestGetLessonsConfig(unittest.TestCase):
    def capture(self, value) -> bool:
        return config_loader.get_lessons_config({"lessons": {"auto_capture_scripts": value}})[
            "auto_capture_scripts"
        ]

    def test_the_default_constants_match_the_template_values(self):
        self.assertIs(config_loader.DEFAULT_LESSONS_AUTO_CAPTURE_SCRIPTS, True)
        self.assertEqual(list(config_loader.DEFAULT_LESSONS_SCRIPT_EXTENSIONS), EXPECTED_EXTENSIONS)
        self.assertEqual(list(config_loader.DEFAULT_LESSONS_SCRIPT_DIRS), [])

    def test_an_absent_block_gets_the_defaults(self):
        self.assertEqual(config_loader.get_lessons_config({}), EXPECTED_DEFAULT)

    def test_an_empty_block_gets_the_defaults(self):
        for block in (None, {}):
            with self.subTest(block=block):
                self.assertEqual(config_loader.get_lessons_config({"lessons": block}), EXPECTED_DEFAULT)

    def test_a_block_that_is_no_mapping_turns_capture_off(self):
        for block in ("text", "", 7, ["a"], [], False):
            with self.subTest(block=block):
                self.assertEqual(
                    config_loader.get_lessons_config({"lessons": block}),
                    {**EXPECTED_DEFAULT, "auto_capture_scripts": False},
                )

    def test_a_config_that_is_no_mapping_gets_the_defaults(self):
        for config in (None, "text", 7, ["a"]):
            with self.subTest(config=config):
                self.assertEqual(config_loader.get_lessons_config(config), EXPECTED_DEFAULT)

    def test_a_yaml_false_reads_false(self):
        self.assertIs(self.capture(False), False)

    def test_a_yaml_true_or_an_empty_key_reads_true(self):
        for value in (True, None):
            with self.subTest(value=value):
                self.assertIs(self.capture(value), True)

    def test_a_value_that_is_no_boolean_reads_false(self):
        for value in ("false", "true", "", 0, 1, [], {}):
            with self.subTest(value=value):
                self.assertIs(self.capture(value), False)

    def test_a_list_replaces_the_default(self):
        result = config_loader.get_lessons_config(
            {"lessons": {"script_extensions": [".rb"], "script_dirs": ["tools/scratch"]}}
        )
        self.assertEqual(result["script_extensions"], [".rb"])
        self.assertEqual(result["script_dirs"], ["tools/scratch"])

    def test_a_value_that_is_no_list_reads_as_the_default(self):
        for value in (None, ".py", 7, {"a": 1}):
            with self.subTest(value=value):
                result = config_loader.get_lessons_config(
                    {"lessons": {"script_extensions": value, "script_dirs": value}}
                )
                self.assertEqual(result, EXPECTED_DEFAULT)

    def test_a_suffix_list_that_holds_no_string_reads_as_the_default(self):
        for value in ([], [None], [7, None]):
            with self.subTest(value=value):
                result = config_loader.get_lessons_config({"lessons": {"script_extensions": value}})
                self.assertEqual(result["script_extensions"], EXPECTED_EXTENSIONS)
        mixed = config_loader.get_lessons_config({"lessons": {"script_extensions": [7, ".rb"]}})
        self.assertEqual(mixed["script_extensions"], [7, ".rb"])

    def test_a_returned_list_does_not_reach_the_module_constants(self):
        result = config_loader.get_lessons_config({})
        result["script_extensions"].append("MUTATED")
        result["script_dirs"].append("MUTATED")
        self.assertEqual(config_loader.get_lessons_config({}), EXPECTED_DEFAULT)
        self.assertNotIn("MUTATED", config_loader.DEFAULT_LESSONS_SCRIPT_EXTENSIONS)
        self.assertNotIn("MUTATED", config_loader.DEFAULT_LESSONS_SCRIPT_DIRS)


class TestLoadConfigNamesEachReplacedSetting(unittest.TestCase):
    def warnings(self, *block_lines):
        """The lines that load_config prints for a config that ends in these lines."""
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "planwise" / "config.yaml"
            path.parent.mkdir()
            path.write_text("\n".join(["project:", "  name: demo", *block_lines, ""]), encoding="utf-8")
            printed = io.StringIO()
            with contextlib.redirect_stderr(printed):
                config_loader.load_config(config_path=path)
        return printed.getvalue().splitlines()

    def test_each_replaced_list_has_one_line_with_its_key_and_value(self):
        for setting, shown in (
            ("script_dirs: s", "'s'"), ("script_dirs: {a: 1}", "{'a': 1}"), ("script_extensions: .py", "'.py'"),
            ("script_extensions: []", "[]"), ("script_extensions: [null]", "[None]"),
        ):
            with self.subTest(setting=setting):
                key = setting.partition(":")[0]
                self.assertEqual(self.warnings("lessons:", f"  {setting}"), [
                    f"Warning: lessons.{key} cannot be {shown}, so the default list applies. Correct it in config.yaml."
                ])
        self.assertEqual(len(self.warnings("lessons:", "  script_dirs: s", "  script_extensions: 7")), 2)

    def test_a_replaced_capture_setting_has_one_line(self):
        self.assertEqual(self.warnings("lessons:", '  auto_capture_scripts: "false"'), [
            "Warning: lessons.auto_capture_scripts cannot be 'false', so it reads as false. Correct it in config.yaml."
        ])
        self.assertEqual(self.warnings("lessons: [a]"), [
            "Warning: lessons cannot be ['a'], so auto_capture_scripts reads as false and the default lists apply. Correct it in config.yaml."
        ])

    def test_a_usable_an_empty_or_an_absent_setting_has_no_line(self):
        for lines in (
            (), ("lessons:",), ("lessons: {}",), ("lessons:", "  script_dirs:", "  script_extensions:"),
            ("lessons:", "  auto_capture_scripts:"), ("lessons:", "  auto_capture_scripts: false"),
            ("lessons:", "  script_dirs: []", "  script_extensions: [.py, 7]"),
        ):
            with self.subTest(lines=lines):
                self.assertEqual(self.warnings(*lines), [])


class TestLessonsBlockIsMigratable(unittest.TestCase):
    def setUp(self):
        if not HAS_YAML:
            self.skipTest("PyYAML required for the config merge")
        self.tmp = Path(tempfile.mkdtemp(prefix="pw_lessons_block_"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.project_root = self.tmp / "project"
        (self.project_root / "planwise").mkdir(parents=True)
        self.cfg = ip.InitConfig(
            project_name="Sample",
            project_root=self.project_root,
            plugin_root=PLUGIN,
        )
        self.config_path = self.project_root / "planwise" / "config.yaml"

    def _write(self, text: str) -> None:
        self.config_path.write_text(text, encoding="utf-8")

    def _read(self) -> str:
        return self.config_path.read_text(encoding="utf-8")

    def test_the_key_sits_directly_after_lesson_check_kinds(self):
        keys = config_gen.MIGRATABLE_TOP_LEVEL_KEYS
        self.assertIn("lessons", keys)
        self.assertEqual(keys.index("lessons"), keys.index("lesson_check_kinds") + 1)

    def test_a_config_without_the_block_gains_it_through_migrate(self):
        self._write(CONFIG_WITHOUT_THE_BLOCK)
        _path, added, _present = ip.migrate_config(self.cfg)
        self.assertIn("lessons", added)
        result = self._read()
        self.assertTrue(
            result.startswith(CONFIG_WITHOUT_THE_BLOCK),
            "the user's bytes survive and the block is appended",
        )
        self.assertEqual(yaml.safe_load(result)["lessons"], EXPECTED_DEFAULT)

    def test_a_custom_block_is_kept_byte_for_byte(self):
        self._write(CONFIG_WITH_A_CUSTOM_BLOCK)
        _path, added, present = ip.migrate_config(self.cfg)
        self.assertNotIn("lessons", added)
        self.assertIn("lessons", present)
        result = self._read()
        self.assertTrue(result.startswith(CONFIG_WITH_A_CUSTOM_BLOCK))
        self.assertEqual(
            len(re.findall(r"^lessons:", result, re.MULTILINE)),
            1,
            "the template block must not be appended beside it",
        )

    def test_a_second_migrate_changes_nothing(self):
        self._write(CONFIG_WITHOUT_THE_BLOCK)
        ip.migrate_config(self.cfg)
        once = self._read()
        _path, added, _present = ip.migrate_config(self.cfg)
        self.assertNotIn("lessons", added)
        self.assertEqual(self._read(), once)


if __name__ == "__main__":
    unittest.main()
