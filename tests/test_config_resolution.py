#!/usr/bin/env python3
"""config.yaml resolution must never read a foreign project's config.

`find_config_upward()` walks the ancestors of the invocation directory and
each ancestor's immediate children, and stops at the checkout root (the first
directory that holds a `.git` file or folder). From a directory with no planwise config
(a temp dir, a fresh checkout) that chain crosses directories the project
does not own, and any `config.yaml` an unrelated tool left there used to be
resolved and read as this project's — a plausible plans table for the wrong
project, with no warning. These tests pin the documented gate: a) direct,
b) one level down, a planwise marker on every accepted candidate, and a
fail-loud exit when nothing qualifies.

Run with:  python -m unittest tests/test_config_resolution.py
"""

import contextlib
import io
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import config_loader
from simulated_error import locked_folder, simulated_errors
from temp_tree import remove_tree

PLANWISE_CONFIG = (
    "project:\n"
    "  name: Fixture\n"
    "  planwise_root: planwise\n"
    "  plans_dir: Plans\n"
    "  backlog_dir: Backlog\n"
    "  lessons_dir: LessonsLearned\n"
)
FOREIGN_CONFIG = "tool: something-else\nverbose: true\n"


class _ResolutionFixture(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="cfg_resolution_"))
        self.addCleanup(remove_tree, self.tmp)

    def write(self, rel: str, text: str) -> Path:
        path = self.tmp / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path


class TestFindConfigUpward(_ResolutionFixture):
    def test_no_config_anywhere_returns_none(self):
        start = self.tmp / "work" / "deeper"
        start.mkdir(parents=True)
        self.assertIsNone(config_loader.find_config_upward(start, stop_at=self.tmp))

    def test_foreign_config_in_the_chain_is_skipped(self):
        """The defect: a config.yaml with no planwise marker sits on an
        ancestor. It must be skipped, not resolved."""
        self.write("config.yaml", FOREIGN_CONFIG)
        self.write("sibling-tool/config.yaml", FOREIGN_CONFIG)
        start = self.tmp / "work" / "deeper"
        start.mkdir(parents=True)
        self.assertIsNone(config_loader.find_config_upward(start, stop_at=self.tmp))

    def test_an_unreadable_folder_in_the_chain_is_passed_over(self):
        """A folder this user may not enter, such as /root beside an ancestor, holds a planwise config
        that sorts first. The walk passes it over and finds the readable one.

        The lock is real: mode 0 on POSIX, an ACL deny entry on Windows. The platforms refuse at
        different calls. Linux refuses the stat, so `os.path.isfile` reads False. Windows answers the
        stat and refuses the read, so `_is_planwise_config` meets the PermissionError. A root user
        ignores the mode, so there the read error is simulated.
        """
        expected = self.write("planwise/config.yaml", PLANWISE_CONFIG)
        self.write("locked/config.yaml", PLANWISE_CONFIG)  # "locked" sorts before "planwise"
        start = self.tmp / "src"
        start.mkdir()
        locked = self.tmp / "locked"
        with locked_folder(locked) as real:
            if real:
                found = config_loader.find_config_upward(start, stop_at=self.tmp)
            else:
                found = self._find_with_unreadable(start, "locked", "read_text")
        self.assertEqual(found, expected)

    def _find_with_unreadable(self, start, folder, method):
        """find_config_upward with `Path.<method>` refused for each file in `folder`, counted."""
        real = getattr(Path, method)

        def guarded(path, *args, **kwargs):
            if path.parent.name == folder:
                raise sim.error(PermissionError(13, "Permission denied", str(path)))
            return real(path, *args, **kwargs)

        with simulated_errors() as sim, mock.patch.object(Path, method, guarded):
            return config_loader.find_config_upward(start, stop_at=self.tmp)

    def test_a_config_this_user_may_not_read_is_passed_over(self):
        expected = self.write("planwise/config.yaml", PLANWISE_CONFIG)
        self.write("a/config.yaml", PLANWISE_CONFIG)  # "a" sorts first
        self.assertEqual(self._find_with_unreadable(self.tmp, "a", "read_text"), expected)

    def test_an_existence_check_that_raises_is_passed_over(self):
        """Before Python 3.14, `Path.is_file` raises for a file in a folder this user may not enter."""
        expected = self.write("planwise/config.yaml", PLANWISE_CONFIG)
        self.write("a/config.yaml", PLANWISE_CONFIG)
        self.assertEqual(self._find_with_unreadable(self.tmp, "a", "is_file"), expected)

    def test_a_folder_that_cannot_be_listed_is_passed_over(self):
        """The start folder cannot be listed. The walk goes on to its parent, where the config is."""
        expected = self.write("planwise/config.yaml", PLANWISE_CONFIG)
        start = self.tmp / "src"
        start.mkdir()
        real = config_loader.os.scandir

        def guarded(path, *args, **kwargs):
            if Path(path) == start.resolve():
                raise sim.error(PermissionError(13, "Permission denied", str(path)))
            return real(path, *args, **kwargs)

        with simulated_errors() as sim, mock.patch.object(config_loader.os, "scandir", guarded):
            self.assertEqual(config_loader.find_config_upward(start, stop_at=self.tmp), expected)

    def test_planwise_config_one_level_down_is_found(self):
        expected = self.write("planwise/config.yaml", PLANWISE_CONFIG)
        found = config_loader.find_config_upward(self.tmp, stop_at=self.tmp)
        self.assertEqual(found, expected)

    def test_planwise_config_in_an_ancestor_is_found(self):
        """The documented upward search survives: invoking from a
        subdirectory of the project still resolves the project's config."""
        expected = self.write("planwise/config.yaml", PLANWISE_CONFIG)
        start = self.tmp / "src" / "pkg"
        start.mkdir(parents=True)
        self.assertEqual(config_loader.find_config_upward(start, stop_at=self.tmp), expected)

    def test_planwise_config_wins_over_a_foreign_sibling(self):
        self.write("other-tool/config.yaml", FOREIGN_CONFIG)
        expected = self.write("planwise/config.yaml", PLANWISE_CONFIG)
        self.assertEqual(config_loader.find_config_upward(self.tmp, stop_at=self.tmp), expected)

    def test_first_sibling_by_name_wins_whatever_order_the_disk_lists(self):
        for name in ("zeta", "alpha", "mid"):
            self.write(f"{name}/config.yaml", PLANWISE_CONFIG)
        found = config_loader.find_config_upward(self.tmp, stop_at=self.tmp)
        self.assertEqual(found, self.tmp.resolve() / "alpha" / "config.yaml")

    def test_dot_folder_and_a_folder_named_config_yaml_are_no_candidates(self):
        self.write(".hidden/config.yaml", PLANWISE_CONFIG)
        (self.tmp / "tool" / "config.yaml").mkdir(parents=True)
        self.write("plain-file", "x\n")
        self.assertIsNone(config_loader.find_config_upward(self.tmp, stop_at=self.tmp))

    def test_a_crowded_parent_costs_one_file_test_per_entry(self):
        """A parent such as the system temp folder can hold tens of thousands of entries."""
        for number in range(40):
            (self.tmp / f"crowd-{number}").mkdir()
        real = os.path.isfile
        with mock.patch.object(config_loader.os.path, "isfile", side_effect=real) as isfile, \
             mock.patch.object(Path, "is_dir", side_effect=AssertionError("a folder test per entry")):
            self.assertIsNone(config_loader.find_config_upward(self.tmp, stop_at=self.tmp))
        crowd = [call for call in isfile.call_args_list if "crowd-" in str(call.args[0])]
        self.assertEqual(len(crowd), 40)

    def test_marker_accepts_bom_and_trailing_comment(self):
        bom = self.write("a/config.yaml", "﻿project:  # the project block\n  name: X\n")
        self.assertTrue(config_loader._is_planwise_config(bom))

    def test_marker_rejects_nested_or_prose_project_key(self):
        nested = self.write("b/config.yaml", "settings:\n  project: nope\n")
        self.assertFalse(config_loader._is_planwise_config(nested))
        unreadable = self.tmp / "c" / "config.yaml"
        unreadable.parent.mkdir(parents=True)
        unreadable.write_bytes(b"\xff\xfe\x00not text")
        self.assertFalse(config_loader._is_planwise_config(unreadable))

    def test_marker_check_reads_a_config_it_may_not_open_as_foreign(self):
        """The read refusal is caught in `_is_planwise_config` itself, not only by its caller."""
        refused = self.write("d/config.yaml", PLANWISE_CONFIG)
        with simulated_errors() as sim, mock.patch.object(
            Path, "read_text", side_effect=sim.side_effect(PermissionError(13, "Permission denied"))
        ):
            self.assertFalse(config_loader._is_planwise_config(refused))


def _git(cwd: Path, *args: str) -> None:
    """Run one real git command in `cwd`, with an identity that needs no global config."""
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
    )


class TestWalkStopsAtTheCheckoutRoot(_ResolutionFixture):
    """The upward walk must not leave the checkout it started in.

    A linked worktree holds a `.git` FILE at its root. A walk that ignores it
    climbs out of the worktree and loads the main checkout's config, which the
    worktree does not own.
    """

    def test_dot_git_file_stops_the_walk_before_an_outer_config(self):
        """A `.git` file at an inner directory bounds the walk (no real git needed)."""
        self.write("outer/planwise/config.yaml", PLANWISE_CONFIG)
        self.write("outer/inner/.git", "gitdir: elsewhere\n")
        start = self.tmp / "outer" / "inner" / "src"
        start.mkdir(parents=True)
        self.assertIsNone(config_loader.find_config_upward(start))

    def test_dot_git_folder_stops_the_walk_before_an_outer_config(self):
        self.write("outer/planwise/config.yaml", PLANWISE_CONFIG)
        (self.tmp / "outer" / "inner" / ".git").mkdir(parents=True)
        start = self.tmp / "outer" / "inner" / "src"
        start.mkdir(parents=True)
        self.assertIsNone(config_loader.find_config_upward(start))

    def test_config_in_the_checkout_root_itself_is_still_found(self):
        """The root that holds `.git` is checked before the walk stops."""
        expected = self.write("repo/planwise/config.yaml", PLANWISE_CONFIG)
        (self.tmp / "repo" / ".git").mkdir()
        start = self.tmp / "repo" / "src" / "pkg"
        start.mkdir(parents=True)
        self.assertEqual(config_loader.find_config_upward(start), expected.resolve())


@unittest.skipUnless(shutil.which("git"), "git is not on PATH")
class TestLinkedWorktreeConfigResolution(_ResolutionFixture):
    """A real `git worktree add` fixture: the worktree has no planwise config
    and the main checkout, which holds an untracked one, sits above it."""

    def setUp(self):
        super().setUp()
        self.main = self.tmp / "main"
        self.main.mkdir()
        _git(self.main, "init")
        self.write("main/README.md", "fixture\n")
        _git(self.main, "add", "README.md")
        _git(self.main, "commit", "-m", "init")
        self.worktree = self.main / ".claude" / "worktrees" / "w1"
        _git(self.main, "worktree", "add", str(self.worktree), "-b", "w1")
        self.main_config = self.write("main/planwise/config.yaml", PLANWISE_CONFIG)
        self.assertTrue((self.worktree / ".git").is_file(), "a linked worktree holds a .git file")

    def test_worktree_without_a_config_never_reaches_the_main_checkout_config(self):
        self.assertIsNone(config_loader.find_config_upward(self.worktree))

    def test_worktree_subfolder_finds_the_worktree_own_config(self):
        expected = self.write("main/.claude/worktrees/w1/planwise/config.yaml", PLANWISE_CONFIG)
        start = self.worktree / "src" / "pkg"
        start.mkdir(parents=True)
        self.assertEqual(config_loader.find_config_upward(start), expected.resolve())

    def test_load_config_from_a_worktree_exits_instead_of_loading_the_main_config(self):
        scripts = self.worktree / "scripts"
        scripts.mkdir()
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.worktree)
        stderr = io.StringIO()
        with mock.patch.object(sys, "argv", ["script.py"]), \
             contextlib.redirect_stderr(stderr), \
             self.assertRaises(SystemExit) as ctx:
            config_loader.load_config(script_path=scripts / "x.py")
        self.assertEqual(ctx.exception.code, 1)
        self.assertIn("config.yaml not found", stderr.getvalue())


class TestLoadConfigFailsLoud(_ResolutionFixture):
    def test_no_resolvable_config_exits_nonzero_with_the_init_hint(self):
        """With nothing resolvable, load_config() must exit 1 and say so —
        never fall through to a config found by inference."""
        stderr = io.StringIO()
        with mock.patch.object(sys, "argv", ["script.py"]), \
             mock.patch.object(config_loader, "find_config_upward", return_value=None), \
             contextlib.redirect_stderr(stderr), \
             self.assertRaises(SystemExit) as ctx:
            config_loader.load_config(script_path=self.tmp / "scripts" / "x.py")
        self.assertEqual(ctx.exception.code, 1)
        self.assertIn("config.yaml not found", stderr.getvalue())
        self.assertIn("/planwise init", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
