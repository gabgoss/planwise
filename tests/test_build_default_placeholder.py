"""The retired `build_commands.default` placeholder.

The shipped template once set `build_commands.default` to a no-op echo command.
Every reader then ran or rendered that echo as if it were the project's test
command. The template now ships an empty value, which means "not configured",
and the upgrade step rewrites a config that still holds the exact old
placeholder to that empty value. These tests pin both halves.
"""

import contextlib
import io
import json
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import artifact_upgrade
import config_gen
import init_project as ip

try:
    import yaml

    HAS_YAML = True
except ImportError:  # pragma: no cover - the suite needs PyYAML
    HAS_YAML = False

PLUGIN_ROOT = Path(ip.__file__).resolve().parent.parent
TEMPLATE = PLUGIN_ROOT / "config.yaml.template"

# The value older templates shipped. Tests live outside the shipped tree, so
# this copy does not count against the single shipped copy in scripts/constants.py.
OLD_PLACEHOLDER = "echo 'Configure build_commands in config.yaml'"
OLD_LINE = b"  default: \"echo 'Configure build_commands in config.yaml'\""
DEFAULT_LINE = re.compile(rb"(?m)^  default:[^\r\n]*")


def _default_line_span(data: bytes) -> "tuple[int, int]":
    """The byte span of the `default:` line inside the `build_commands:` block."""
    block = data.index(b"\nbuild_commands:")
    match = DEFAULT_LINE.search(data, block)
    assert match is not None, "no default: line under build_commands"
    return match.start(), match.end()


def _with_default_line(data: bytes, line: bytes) -> bytes:
    start, end = _default_line_span(data)
    return data[:start] + line + data[end:]


def _comment_count(data: bytes) -> int:
    return len(re.findall(rb"(?m)^[ \t]*#", data))


@unittest.skipUnless(HAS_YAML, "PyYAML required")
class TestShippedTemplate(unittest.TestCase):
    def setUp(self):
        self.text = TEMPLATE.read_text(encoding="utf-8")

    def test_default_parses_as_an_empty_string(self):
        data = yaml.safe_load(self.text)
        self.assertEqual(data["build_commands"]["default"], "")

    def test_a_comment_above_default_names_the_build_command_and_the_empty_skip(self):
        lines = self.text.splitlines()
        block = lines.index("build_commands:")
        default = next(i for i in range(block + 1, len(lines)) if lines[i].startswith("  default:"))
        comment = lines[default - 1].strip()
        self.assertTrue(comment.startswith("#"), comment)
        self.assertIn("The build command run after changes", comment)
        self.assertIn("Empty means not configured, and the build step is skipped", comment)

    def test_the_template_no_longer_holds_the_old_placeholder(self):
        self.assertNotIn(OLD_PLACEHOLDER, self.text)


@unittest.skipUnless(HAS_YAML, "PyYAML required")
class TestRetireStep(unittest.TestCase):
    """The step built on a config the real producer wrote."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pw_build_default_"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        project_root = self.tmp / "project"
        (project_root / "planwise").mkdir(parents=True)
        cfg = ip.InitConfig(
            project_name="Fixture",
            project_root=project_root,
            plugin_root=PLUGIN_ROOT,
            plugin_version="0.0.0",
        )
        config_gen.generate_config(cfg)
        self.config_path = project_root / "planwise" / "config.yaml"
        self.generated = self.config_path.read_bytes()

    def set_default_line(self, line: "bytes | None") -> bytes:
        data = self.generated
        if line is None:
            start, end = _default_line_span(data)
            nl = data.index(b"\n", end) + 1
            data = data[:start] + data[nl:]
        else:
            data = _with_default_line(data, line)
        self.config_path.write_bytes(data)
        return data

    def test_the_constant_holds_the_old_value(self):
        self.assertEqual(artifact_upgrade.OLD_BUILD_DEFAULT_PLACEHOLDER, OLD_PLACEHOLDER)

    def test_the_exact_placeholder_becomes_empty_and_nothing_else_moves(self):
        before = self.set_default_line(OLD_LINE)

        changed = artifact_upgrade._retire_build_default_placeholder(self.config_path)

        after = self.config_path.read_bytes()
        self.assertTrue(changed)
        self.assertEqual(after, _with_default_line(before, b'  default: ""'))
        self.assertEqual(_comment_count(after), _comment_count(before))
        data = yaml.safe_load(after.decode("utf-8"))
        self.assertEqual(data["build_commands"]["default"], "")

    def test_a_second_run_writes_nothing(self):
        self.set_default_line(OLD_LINE)
        artifact_upgrade._retire_build_default_placeholder(self.config_path)
        after_first = self.config_path.read_bytes()

        changed = artifact_upgrade._retire_build_default_placeholder(self.config_path)

        self.assertFalse(changed)
        self.assertEqual(self.config_path.read_bytes(), after_first)

    def test_a_configured_value_is_left_alone(self):
        before = self.set_default_line(b'  default: "python -m pytest -q"')
        self.assertFalse(artifact_upgrade._retire_build_default_placeholder(self.config_path))
        self.assertEqual(self.config_path.read_bytes(), before)

    def test_an_empty_value_is_left_alone(self):
        before = self.set_default_line(b'  default: ""')
        self.assertFalse(artifact_upgrade._retire_build_default_placeholder(self.config_path))
        self.assertEqual(self.config_path.read_bytes(), before)

    def test_an_absent_key_is_left_alone(self):
        before = self.set_default_line(None)
        self.assertNotIn("default", yaml.safe_load(before.decode("utf-8"))["build_commands"])
        self.assertFalse(artifact_upgrade._retire_build_default_placeholder(self.config_path))
        self.assertEqual(self.config_path.read_bytes(), before)


@unittest.skipUnless(HAS_YAML, "PyYAML required")
class TestOnePlaceholderConstant(unittest.TestCase):
    """The old placeholder lives once, in constants.py, and both readers import it."""

    def test_constants_holds_the_one_copy(self):
        import constants

        self.assertEqual(constants.OLD_BUILD_DEFAULT_PLACEHOLDER, OLD_PLACEHOLDER)
        self.assertIs(artifact_upgrade.OLD_BUILD_DEFAULT_PLACEHOLDER, constants.OLD_BUILD_DEFAULT_PLACEHOLDER)
        # Every text file of the shipped tree counts: a script, the template, a handler or the README.
        hits = []
        for path in sorted(PLUGIN_ROOT.rglob("*")):
            if not path.is_file() or "__pycache__" in path.parts:
                continue
            try:
                text = path.read_bytes().decode("utf-8")
            except UnicodeDecodeError:
                continue
            if "Configure build_commands" in text:
                hits.append(path.relative_to(PLUGIN_ROOT).as_posix())
        self.assertEqual(hits, ["scripts/constants.py"])

    def test_render_reads_the_old_placeholder_as_not_configured(self):
        import scaffold_render

        self.assertIsNone(scaffold_render._suite_command({"build_commands": {"test": OLD_PLACEHOLDER}}))
        self.assertEqual(scaffold_render._suite_command({"build_commands": {"test": " make test "}}), "make test")
        # `default` is the build command, so the test command never falls back to it.
        self.assertIsNone(scaffold_render._suite_command({"build_commands": {"default": "make test"}}))


class TestUpgradeWiring(unittest.TestCase):
    """The step runs in the real upgrade path, beside the project backfill."""

    LIVE_VERSION = "1.1.0"
    OLD_VERSION = "1.0.0"

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pw_build_default_up_"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        project_root = self.tmp / "project"
        (project_root / "planwise").mkdir(parents=True)
        self.config_path = project_root / "planwise" / "config.yaml"
        self.plugin_root = self.tmp / "plugin-cache" / self.LIVE_VERSION
        (self.plugin_root / ".claude-plugin").mkdir(parents=True)
        (self.plugin_root / ".claude-plugin" / "plugin.json").write_text(
            json.dumps({"version": self.LIVE_VERSION}), encoding="utf-8"
        )
        shutil.copy(str(TEMPLATE), str(self.plugin_root / "config.yaml.template"))
        self.cfg = ip.InitConfig(
            project_name="Fixture",
            project_root=project_root,
            plugin_root=self.plugin_root,
            plugin_version=self.LIVE_VERSION,
        )
        patch = mock.patch.object(artifact_upgrade, "INSTALLED_RULES", [])
        patch.start()
        self.addCleanup(patch.stop)

    def write_config(self, build_block: str, version: str = OLD_VERSION) -> None:
        root = str(self.plugin_root).replace("\\", "/")
        self.config_path.write_text(
            f'plugin_root: "{root}"\n'
            f'plugin_version: "{version}"\n'
            "project:\n"
            '  name: "Fixture"\n'
            "  lessons_dir: LessonsLearned\n" + build_block,
            encoding="utf-8",
        )

    def run_upgrade(self) -> str:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = ip._run_upgrade(self.cfg)
        self.assertEqual(code, 0)
        return buf.getvalue()

    def test_a_real_upgrade_retires_the_placeholder_and_says_so_once(self):
        self.write_config(f'build_commands:\n  default: "{OLD_PLACEHOLDER}"\n')

        out = self.run_upgrade()

        data = yaml.safe_load(self.config_path.read_text(encoding="utf-8"))
        self.assertEqual(data["build_commands"]["default"], "")
        hits = [line for line in out.splitlines() if "build_commands.default" in line]
        self.assertEqual(len(hits), 1, out)

    def test_a_same_version_run_retires_the_placeholder_too(self):
        self.write_config(f'build_commands:\n  default: "{OLD_PLACEHOLDER}"\n', version=self.LIVE_VERSION)

        out = self.run_upgrade()

        data = yaml.safe_load(self.config_path.read_text(encoding="utf-8"))
        self.assertEqual(data["build_commands"]["default"], "")
        hits = [line for line in out.splitlines() if "build_commands.default" in line]
        self.assertEqual(len(hits), 1, out)

    def test_the_step_runs_after_the_project_backfill(self):
        self.write_config(f'build_commands:\n  default: "{OLD_PLACEHOLDER}"\n')
        order = []
        real_dirs = artifact_upgrade._apply_project_dirs
        real_retire = artifact_upgrade._retire_build_default_placeholder

        def dirs(*a, **k):
            order.append("project_dirs")
            return real_dirs(*a, **k)

        def retire(*a, **k):
            order.append("retire")
            return real_retire(*a, **k)

        with mock.patch.object(artifact_upgrade, "_apply_project_dirs", dirs), \
                mock.patch.object(artifact_upgrade, "_retire_build_default_placeholder", retire):
            self.run_upgrade()

        self.assertEqual(order, ["project_dirs", "retire"])

    def test_a_configured_command_survives_the_upgrade_silently(self):
        self.write_config('build_commands:\n  default: "python -m pytest -q"\n')

        out = self.run_upgrade()

        data = yaml.safe_load(self.config_path.read_text(encoding="utf-8"))
        self.assertEqual(data["build_commands"]["default"], "python -m pytest -q")
        self.assertNotIn("build_commands.default", out)


if __name__ == "__main__":
    unittest.main()
