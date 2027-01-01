#!/usr/bin/env python3
"""Direct unit tests for config_loader's `get_feedback_config()` accessor.

`config_loader.get_feedback_config` extracts the `feedback:` config block
consumed by `/planwise feedback`. It mirrors `get_upgrade_config` exactly --
same absent/null/malformed-block handling, same `_as_bool_flag` coercion --
so the pattern pinned here mirrors `TestUpgradeConfigFoundation` in
tests/test_rule_descope_migration.py.

Run with:  python -m pytest tests/test_config_loader_feedback.py -q
"""

import contextlib
import io
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from typing import ClassVar
from unittest import mock

# Allow imports whether pytest is launched from the repo root or scripts/.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import init_project as ip


class TestFeedbackConfigFoundation(unittest.TestCase):
    """Foundation invariants for the `feedback:` config surface.

    Plain TestCase on purpose: these are pure constant/function assertions
    that need none of a temp project tree.
    """

    _DEFAULTS: ClassVar[dict[str, object]] = {
        "enabled": False,
        "repo": "gabgoss/planwise",
        "include_environment": True,
        "drafts": "notify",
    }

    def test_get_feedback_config_defaults_on_absent_block(self):
        import config_loader as cl

        self.assertEqual(
            cl.get_feedback_config({}),
            self._DEFAULTS,
            "get_feedback_config({}) must return the conservative defaults",
        )

    def test_get_feedback_config_defaults_on_non_dict_block(self):
        import config_loader as cl

        self.assertEqual(
            cl.get_feedback_config({"feedback": "not-a-dict"}),
            self._DEFAULTS,
            "A non-dict feedback: block must also fall back to defaults",
        )

    def test_get_feedback_config_string_booleans_not_truthy_coerced(self):
        import config_loader as cl

        result = cl.get_feedback_config(
            {"feedback": {"enabled": "false", "include_environment": "false"}}
        )
        self.assertFalse(
            result["enabled"],
            'a quoted "false" must mean False, not bool-truthy True',
        )
        self.assertFalse(result["include_environment"])
        result = cl.get_feedback_config({"feedback": {"enabled": "true"}})
        self.assertTrue(result["enabled"])

    def test_get_feedback_config_non_string_repo_falls_back_to_default(self):
        import config_loader as cl

        result = cl.get_feedback_config({"feedback": {"repo": None}})
        self.assertEqual(
            result["repo"],
            "gabgoss/planwise",
            "a non-string repo must fall back to the literal default",
        )
        result = cl.get_feedback_config({"feedback": {"repo": "   "}})
        self.assertEqual(
            result["repo"],
            "gabgoss/planwise",
            "a blank repo must fall back to the literal default",
        )

    def test_get_feedback_config_strips_whitespace_from_repo(self):
        import config_loader as cl

        result = cl.get_feedback_config({"feedback": {"repo": "  myorg/fork  "}})
        self.assertEqual(
            result["repo"],
            "myorg/fork",
            "a repo value must be returned stripped of leading/trailing "
            "whitespace, not verbatim",
        )

    def test_get_feedback_config_rejects_malformed_repo_shape(self):
        import config_loader as cl

        for bad_repo in ("owner/name --web", "-flag", "no-slash"):
            with self.subTest(bad_repo=bad_repo):
                result = cl.get_feedback_config({"feedback": {"repo": bad_repo}})
                self.assertEqual(
                    result["repo"],
                    "gabgoss/planwise",
                    f"a repo value not shaped like owner/name ({bad_repo!r}) "
                    "must fall back to the documented default",
                )

    def test_get_feedback_config_honors_user_supplied_values(self):
        import config_loader as cl

        result = cl.get_feedback_config(
            {
                "feedback": {
                    "enabled": True,
                    "repo": "myorg/fork",
                    "include_environment": False,
                    "drafts": "quiet",
                }
            }
        )
        self.assertEqual(
            result,
            {
                "enabled": True,
                "repo": "myorg/fork",
                "include_environment": False,
                "drafts": "quiet",
            },
            "a fully-populated feedback: block must be honored, not defaulted",
        )

    def test_get_feedback_config_drafts_coercion(self):
        import config_loader as cl

        cases = (("OFF", "off"), ("  Quiet ", "quiet"), ("maybe", "notify"), (7, "notify"), (None, "notify"))
        for raw, expected in cases:
            with self.subTest(raw=raw):
                result = cl.get_feedback_config({"feedback": {"drafts": raw}})
                self.assertEqual(result["drafts"], expected)

    def test_get_feedback_config_drafts_yaml_boolean_values(self):
        import config_loader as cl

        for raw, expected in ((False, "off"), (True, "notify")):
            with self.subTest(raw=raw):
                result = cl.get_feedback_config({"feedback": {"drafts": raw}})
                self.assertEqual(result["drafts"], expected)

    @unittest.skipUnless(ip.HAS_YAML, "requires PyYAML to parse the config text")
    def test_get_feedback_config_drafts_unquoted_yaml_off_is_off(self):
        import config_loader as cl
        import yaml

        parsed = yaml.safe_load("feedback:\n  drafts: off\n")
        result = cl.get_feedback_config(parsed)
        self.assertEqual(
            result["drafts"],
            "off",
            "an unquoted `drafts: off` parses as boolean False and must still mean off",
        )

    def test_get_feedback_config_drafts_absent_key_is_notify(self):
        import config_loader as cl

        result = cl.get_feedback_config({"feedback": {"enabled": True}})
        self.assertEqual(result["drafts"], "notify")

    def test_feedback_in_migratable_top_level_keys(self):
        self.assertIn(
            "feedback",
            ip.MIGRATABLE_TOP_LEVEL_KEYS,
            "MIGRATABLE_TOP_LEVEL_KEYS must include 'feedback' so --migrate "
            "backfills the block into existing configs",
        )

    @unittest.skipUnless(ip.HAS_YAML, "requires PyYAML to parse the template")
    def test_template_feedback_defaults_match_loader_defaults(self):
        """The shipped config.yaml.template's feedback: block must agree with
        get_feedback_config()'s own defaults, so the two cannot drift apart.

        One key differs on purpose: the loader reads an absent `enabled` key as
        False, and the template writes True, so a new project posts by default
        while an older config without the key stays off."""
        import yaml

        template_path = (
            Path(ip.__file__).resolve().parent.parent / "config.yaml.template"
        )
        data = yaml.safe_load(template_path.read_text(encoding="utf-8"))
        self.assertIs(data["feedback"]["enabled"], True)
        self.assertEqual(data["feedback"]["repo"], "gabgoss/planwise")
        self.assertIs(data["feedback"]["include_environment"], True)
        import config_loader as cl

        self.assertEqual(
            data["feedback"]["drafts"],
            cl.get_feedback_config({})["drafts"],
            "the template's drafts value must equal the loader default",
        )


class TestFeedbackDirDerivation(unittest.TestCase):
    """Direct unit tests for `config_loader.load_config()`'s `_feedback_dir`
    derivation -- the same unconditional-default shape as `_plans_dir` /
    `_backlog_dir` / `_lessons_dir`, added alongside those in the same block.

    Each test writes a minimal config.yaml to a temp `planwise/` directory and
    invokes `load_config()` with an explicit `--config` argument (mocked into
    `sys.argv`), the documented explicit-override path `load_config()` itself
    supports -- this bypasses the upward cwd/script-path search entirely.
    """

    def test_feedback_dir_defaults_to_Feedback_when_absent(self):
        import config_loader as cl

        with tempfile.TemporaryDirectory() as tmp:
            planwise_root = Path(tmp) / "planwise"
            planwise_root.mkdir()
            config_path = planwise_root / "config.yaml"
            config_path.write_text('project:\n  name: "TestProject"\n', encoding="utf-8")

            with mock.patch.object(sys, "argv", ["prog", "--config", str(config_path)]):
                config = cl.load_config()

            self.assertEqual(
                config["_feedback_dir"],
                planwise_root / "Feedback" / "Feedback-Drafts",
                "absent project.feedback_dir must derive to {planwise_root}/Feedback/Feedback-Drafts",
            )

    def test_feedback_dir_honors_explicit_value(self):
        import config_loader as cl

        with tempfile.TemporaryDirectory() as tmp:
            planwise_root = Path(tmp) / "planwise"
            planwise_root.mkdir()
            config_path = planwise_root / "config.yaml"
            config_path.write_text(
                'project:\n  name: "TestProject"\n  feedback_dir: custom-feedback\n',
                encoding="utf-8",
            )

            with mock.patch.object(sys, "argv", ["prog", "--config", str(config_path)]):
                config = cl.load_config()

            self.assertEqual(config["_feedback_dir"], planwise_root / "custom-feedback")

    def test_feedback_dir_honors_explicit_legacy_feedback_drafts_value(self):
        """Question 5's 'leave and re-point' disposition: an explicit
        project.feedback_dir already pointing at the legacy feedback-drafts/
        directory must be honored exactly like any other explicit value --
        this is the REQUIRED case per FDL-S01-01's Resolved Gated Branches."""
        import config_loader as cl

        with tempfile.TemporaryDirectory() as tmp:
            planwise_root = Path(tmp) / "planwise"
            planwise_root.mkdir()
            config_path = planwise_root / "config.yaml"
            config_path.write_text(
                'project:\n  name: "TestProject"\n  feedback_dir: feedback-drafts\n',
                encoding="utf-8",
            )

            with mock.patch.object(sys, "argv", ["prog", "--config", str(config_path)]):
                config = cl.load_config()

            self.assertEqual(config["_feedback_dir"], planwise_root / "feedback-drafts")


class TestFeedbackDirCreationAndBackfill(unittest.TestCase):
    """Direct unit tests for init_project.py's `create_directories()` and the
    `--migrate` backfill helper `_backfill_feedback_dir()`."""

    def _make_cfg(self, project_root: Path, **overrides):
        plugin_root = Path(ip.__file__).resolve().parent.parent
        kwargs = {
            "project_name": "TestProject",
            "project_root": project_root,
            "plugin_root": plugin_root,
            "planwise_root": "planwise",
            "plans_dir": "Plans",
            "backlog_dir": "Backlog",
            "lessons_dir": "LessonsLearned",
            "feedback_dir": "Feedback/Feedback-Drafts",
            "install_scope": ip.InstallScope.PROJECT,
            "plan_tier": "pro",
            "plugin_version": "0.0.0",
            "token_saver": False,
        }
        kwargs.update(overrides)
        return ip.InitConfig(**kwargs)

    def test_create_directories_creates_feedback_dir_alongside_the_other_three(self):
        with tempfile.TemporaryDirectory() as tmp:
            project_root = Path(tmp)
            cfg = self._make_cfg(project_root)

            created = ip.create_directories(cfg)

            feedback_dir = project_root / "planwise" / "Feedback" / "Feedback-Drafts"
            self.assertTrue(feedback_dir.is_dir())
            self.assertIn(str(feedback_dir.relative_to(project_root)), created)

    @unittest.skipUnless(ip.HAS_YAML, "requires PyYAML to read the config")
    def test_create_directories_follows_the_directories_an_existing_config_names(self):
        """A re-init with the CLI defaults creates the configured directories,
        never a stray `Feedback`, `Plans`, `Backlog` or `LessonsLearned`."""
        with tempfile.TemporaryDirectory() as tmp:
            project_root = Path(tmp)
            planwise_dir = project_root / "planwise"
            planwise_dir.mkdir()
            (planwise_dir / "config.yaml").write_text(
                'project:\n  name: "TestProject"\n  plans_dir: MyPlans\n  backlog_dir: MyBacklog\n'
                '  lessons_dir: MyLessons\n  feedback_dir: "feedback-drafts"\n',
                encoding="utf-8",
            )
            ip.create_directories(self._make_cfg(project_root))

            for stray in ("Feedback", "Plans", "Backlog", "LessonsLearned"):
                self.assertFalse((planwise_dir / stray).exists(), stray)
            for configured in ("feedback-drafts", "MyPlans", "MyBacklog", "MyLessons"):
                self.assertTrue((planwise_dir / configured).is_dir(), configured)

    def test_create_directories_uses_the_cli_values_when_no_config_exists(self):
        with tempfile.TemporaryDirectory() as tmp:
            project_root = Path(tmp)
            ip.create_directories(self._make_cfg(project_root, feedback_dir="drafts", plans_dir="P"))
            self.assertTrue((project_root / "planwise" / "drafts").is_dir())
            self.assertTrue((project_root / "planwise" / "P").is_dir())

    def test_create_directories_returns_empty_when_every_directory_exists(self):
        with tempfile.TemporaryDirectory() as tmp:
            project_root = Path(tmp)
            cfg = self._make_cfg(project_root)
            self.assertEqual(len(ip.create_directories(cfg)), 6)
            self.assertEqual(ip.create_directories(cfg), [])
            for rel in ("planwise/Plans", "planwise/Plans/Plan-Build", "planwise/Backlog", "planwise/LessonsLearned",
                        "planwise/Feedback/Feedback-Drafts", ".claude/rules/planwise"):
                self.assertTrue((project_root / rel).is_dir(), rel)

    def test_create_directories_omits_a_pre_existing_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            project_root = Path(tmp)
            (project_root / "planwise" / "Plans").mkdir(parents=True)
            created = ip.create_directories(self._make_cfg(project_root))
            self.assertNotIn(str(Path("planwise/Plans")), created)
            expected = {str(Path(rel)) for rel in ("planwise/Plans/Plan-Build", "planwise/Backlog",
                                                   "planwise/LessonsLearned",
                                                   "planwise/Feedback/Feedback-Drafts", ".claude/rules/planwise")}
            self.assertEqual(set(created), expected)

    @unittest.skipUnless(ip.HAS_YAML, "requires PyYAML to parse/write the config")
    def test_backfill_feedback_dir_defaults_to_the_nested_drafts_folder_when_no_legacy_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            project_root = Path(tmp)
            planwise_dir = project_root / "planwise"
            planwise_dir.mkdir()
            config_path = planwise_dir / "config.yaml"
            config_path.write_text(
                'project:\n  name: "TestProject"\n  plans_dir: Plans\n'
                '  backlog_dir: Backlog\n  lessons_dir: LessonsLearned\n',
                encoding="utf-8",
            )
            cfg = self._make_cfg(project_root)

            notice = ip._backfill_feedback_dir(cfg, config_path)

            self.assertIsNone(notice, "no legacy directory present -- no notice expected")
            text = config_path.read_text(encoding="utf-8")
            self.assertIn('feedback_dir: "Feedback/Feedback-Drafts"', text)

    @unittest.skipUnless(ip.HAS_YAML, "requires PyYAML to parse/write the config")
    def test_backfill_feedback_dir_writes_the_new_default_beside_a_nonempty_legacy_dir(self):
        """The backfill only writes the key. `layout_migrate` moves the old drafts, so the
        legacy folder is no longer a reason to point the key at it."""
        with tempfile.TemporaryDirectory() as tmp:
            project_root = Path(tmp)
            planwise_dir = project_root / "planwise"
            planwise_dir.mkdir()
            legacy_dir = planwise_dir / "feedback-drafts"
            legacy_dir.mkdir()
            (legacy_dir / "draft.md").write_text("hi", encoding="utf-8")
            config_path = planwise_dir / "config.yaml"
            config_path.write_text(
                'project:\n  name: "TestProject"\n  plans_dir: Plans\n'
                '  backlog_dir: Backlog\n  lessons_dir: LessonsLearned\n',
                encoding="utf-8",
            )
            cfg = self._make_cfg(project_root)

            notice = ip._backfill_feedback_dir(cfg, config_path)

            self.assertIsNone(notice, "the backfill prints no re-point notice any more")
            text = config_path.read_text(encoding="utf-8")
            self.assertIn('feedback_dir: "Feedback/Feedback-Drafts"', text)
            # The backfill itself moves nothing: the legacy draft is untouched.
            self.assertTrue((legacy_dir / "draft.md").exists())
            self.assertEqual((legacy_dir / "draft.md").read_text(encoding="utf-8"), "hi")

    # -- config shapes with no `lessons_dir:` line (a supported opt-out) --------------

    # `project:` holds no `lessons_dir`, and another top-level block follows it.
    _NO_LESSONS_DIR = (
        'project:\n  name: "TestProject"\n  plans_dir: Plans\n'
        '  backlog_dir: Backlog\n'
        '\n# trailing comment\n'
        'context:\n  window: 200000\n'
    )

    def _backfill_fixture(self, tmp: str, config_text: str, legacy: bool):
        """Build planwise/config.yaml (and optionally a non-empty feedback-drafts/) under tmp."""
        project_root = Path(tmp)
        planwise_dir = project_root / "planwise"
        planwise_dir.mkdir()
        legacy_dir = planwise_dir / "feedback-drafts"
        if legacy:
            legacy_dir.mkdir()
            (legacy_dir / "draft.md").write_text("hi", encoding="utf-8")
        config_path = planwise_dir / "config.yaml"
        config_path.write_bytes(config_text.encode("utf-8"))
        return self._make_cfg(project_root), config_path, legacy_dir

    @unittest.skipUnless(ip.HAS_YAML, "requires PyYAML to parse/write the config")
    def test_backfill_without_lessons_dir_writes_the_new_default_beside_a_legacy_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg, config_path, legacy_dir = self._backfill_fixture(tmp, self._NO_LESSONS_DIR, True)

            notice = ip._backfill_feedback_dir(cfg, config_path)

            self.assertIsNone(notice)
            parsed = ip.yaml.safe_load(config_path.read_text(encoding="utf-8"))
            self.assertEqual(parsed["project"]["feedback_dir"], "Feedback/Feedback-Drafts")
            # The key landed inside project:, not after the following top-level block.
            self.assertEqual(parsed["context"], {"window": 200000})
            self.assertNotIn("feedback_dir", parsed["context"])
            # Never-moves guarantee.
            self.assertEqual((legacy_dir / "draft.md").read_text(encoding="utf-8"), "hi")

    @unittest.skipUnless(ip.HAS_YAML, "requires PyYAML to parse/write the config")
    def test_backfill_without_lessons_dir_defaults_to_the_nested_drafts_folder_without_legacy_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg, config_path, _legacy_dir = self._backfill_fixture(tmp, self._NO_LESSONS_DIR, False)

            notice = ip._backfill_feedback_dir(cfg, config_path)

            self.assertIsNone(notice)
            self.assertIn('  feedback_dir: "Feedback/Feedback-Drafts"\n', config_path.read_text(encoding="utf-8"))
            parsed = ip.yaml.safe_load(config_path.read_text(encoding="utf-8"))
            self.assertEqual(parsed["project"]["feedback_dir"], "Feedback/Feedback-Drafts")

    @unittest.skipUnless(ip.HAS_YAML, "requires PyYAML to parse/write the config")
    def test_backfill_leaves_config_with_existing_feedback_dir_byte_identical(self):
        shapes = {
            "with lessons_dir": (
                'project:\n  name: "T"\n  lessons_dir: LessonsLearned\n  feedback_dir: Custom\n'
            ),
            "without lessons_dir": 'project:\n  name: "T"\n  feedback_dir: "Custom"\n',
            "empty value": 'project:\n  name: "T"\n  feedback_dir: ""\n',
        }
        for label, config_text in shapes.items():
            for legacy in (True, False):
                with self.subTest(shape=label, legacy=legacy), tempfile.TemporaryDirectory() as tmp:
                    cfg, config_path, _ = self._backfill_fixture(tmp, config_text, legacy)
                    before = config_path.read_bytes()

                    notice = ip._backfill_feedback_dir(cfg, config_path)

                    self.assertIsNone(notice)
                    self.assertEqual(config_path.read_bytes(), before)

    @unittest.skipUnless(ip.HAS_YAML, "requires PyYAML to parse/write the config")
    def test_backfill_with_no_multiline_project_block_returns_none_and_writes_nothing(self):
        shapes = {
            "inline flow mapping": 'project: {name: T, plans_dir: Plans}\ncontext:\n  window: 1\n',
            "no project key": 'context:\n  window: 1\n',
        }
        for label, config_text in shapes.items():
            for legacy in (True, False):
                with self.subTest(shape=label, legacy=legacy), tempfile.TemporaryDirectory() as tmp:
                    cfg, config_path, _ = self._backfill_fixture(tmp, config_text, legacy)
                    before = config_path.read_bytes()

                    notice = ip._backfill_feedback_dir(cfg, config_path)

                    self.assertIsNone(notice, "no write happened, so no notice may be returned")
                    self.assertEqual(config_path.read_bytes(), before)


class TestReinitDirectoryReport(unittest.TestCase):
    """`init_project.py` lists under `Directories created:` only what the run
    created; a re-init where every directory existed says so instead."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        for patcher in (
            mock.patch.object(Path, "home", return_value=self.root),
            mock.patch.dict(os.environ, {"HOME": str(self.root), "USERPROFILE": str(self.root)}),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def _run_init(self) -> str:
        argv = ["init_project.py", "--name", "TestProject", "--project-root", str(self.root)]
        with mock.patch.object(sys, "argv", argv), contextlib.redirect_stdout(io.StringIO()) as out:
            try:
                ip.main()
            except SystemExit as exc:
                self.assertIn(exc.code, (0, None))
        return out.getvalue()

    def test_reinit_reports_existing_directories_as_skipped(self):
        first = self._run_init()
        self.assertIn("Directories created:", first)
        for rel in ("planwise/Plans", "planwise/Backlog", "planwise/LessonsLearned",
                    "planwise/Feedback", ".claude/rules/planwise"):
            self.assertIn(f"  + {Path(rel)}", first)
        second = self._run_init()
        self.assertIn("Directories: already exist, skipped", second)
        self.assertNotIn("Directories created:", second)


def _left_over(text, literals=()):
    """Each {lowercase-hyphenated} text of a config. `{file}` passes in the lines from
    `plan_checks:` to the next key at the start of a line, and nowhere else."""
    found, inside = [], False
    for line in text.splitlines():
        if re.match(r"[A-Za-z_][\w-]*:", line):
            inside = line.startswith("plan_checks:")
        allowed = (*literals, "{file}") if inside else literals
        found += [token for token in re.findall(r"\{[a-z]+(?:-[a-z]+)*\}", line) if token not in allowed]
    return found


class TestGeneratedConfigNoUnsubstitutedPlaceholder(unittest.TestCase):
    """Regression test for the scope-expansion defect found and fixed
    2026-09-01: config.yaml.template's `feedback_dir: "{feedback-dir}"`
    placeholder was declared before config_gen.py rendered it anywhere, so a
    fresh /planwise init wrote the literal placeholder string into
    config.yaml while creating the real Feedback/ directory on disk -- config
    and disk disagreed, and _feedback_dir resolved to a nonexistent path. The
    full 557-test suite was green throughout, because nothing swept the
    generated file for unsubstituted placeholders. This sweeps the GENERAL
    {lowercase-hyphenated} form, not just feedback_dir, so the next templated
    key cannot reintroduce this defect class silently.
    """

    @unittest.skipUnless(ip.HAS_YAML, "requires PyYAML to render/parse the template")
    def test_generate_config_leaves_no_unsubstituted_placeholder(self):
        with tempfile.TemporaryDirectory() as tmp:
            project_root = Path(tmp)
            (project_root / "planwise").mkdir()
            plugin_root = Path(ip.__file__).resolve().parent.parent
            cfg = ip.InitConfig(
                project_name="TestProject",
                project_root=project_root,
                plugin_root=plugin_root,
                planwise_root="planwise",
                plans_dir="Plans",
                backlog_dir="Backlog",
                lessons_dir="LessonsLearned",
                feedback_dir="Feedback",
                install_scope=ip.InstallScope.PROJECT,
                plan_tier="pro",
                plugin_version="0.0.0",
                token_saver=False,
            )

            result, config_rel = ip.generate_config(cfg)

            self.assertEqual(result, ip.ConfigResult.CREATED)
            config_path = project_root / config_rel
            text = config_path.read_text(encoding="utf-8")

            # "{session}" and "{path}" are literal text in template comments, not
            # placeholders. Each is excepted by name, and only in comment lines.
            literals = ("{session}", "{path}")
            leftover = _left_over(text, literals)
            self.assertEqual(
                leftover, [],
                f"unsubstituted placeholder(s) remain in generated config.yaml: {leftover}",
            )
            block = re.search(r"^plan_checks:[^\r\n]*\n(?:#[^\r\n]*\n)+", text, re.MULTILINE)[0]
            self.assertIn("{file}", block)
            elsewhere = text.replace("\nrepos:", "\n# {file}\nrepos:", 1)
            self.assertEqual(_left_over(elsewhere, literals), ["{file}"])
            behind = text.replace("\nreview_tier:", "\nreview_tier: # {file}", 1)
            self.assertEqual(_left_over(behind, literals), ["{file}"])
            named = text.replace(block, block + "# {name}\n", 1)
            self.assertEqual(_left_over(named, literals), ["{name}"])
            for literal in (*literals, "{file}"):
                with self.subTest(literal=literal):
                    lines = [line for line in text.splitlines() if literal in line]
                    self.assertTrue(lines, f"no line of config.yaml holds {literal}")
                    self.assertEqual(
                        [line for line in lines if not line.lstrip().startswith("#")], [],
                        f"{literal} stands outside a comment line in generated config.yaml",
                    )
            self.assertIn('feedback_dir: "Feedback"', text)


if __name__ == "__main__":
    unittest.main()
