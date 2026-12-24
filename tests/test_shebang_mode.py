"""Shebang Python files carry the executable bit, and the pre-commit hook sets it.

Ruff's EXE001 fails a Python file that starts with `#!` but is not
executable. Ruff cannot read the bit on Windows, so the rule passes locally
and fails only on the Linux CI runner. A Windows clone also runs with
core.filemode=false, so git stores every new file as 100644.

Two guards close the gap. `.githooks/pre-commit` marks each staged shebang
file executable. This test reads the git index on any platform and fails on
a shebang file stored as 100644. The hook cases run it in a scratch repo
under `tempfile.mkdtemp()`, removed in `tearDown`.

The hook also runs the shipped-tree walk, `tests/test_shipped_tree_clean.py`,
on the working tree, and refuses the commit when the walk fails or cannot
run. CI checks out tracked files only, so it never sees an ignored cache.
The walk cases copy the real walk test into the scratch repo and run the hook
with `PRECOMMIT_PYTHON` set to this interpreter.
"""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from temp_tree import remove_tree

REPO = Path(__file__).resolve().parent.parent
HOOK = REPO / ".githooks" / "pre-commit"


def _git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True).stdout


def _index_modes(repo):
    """Map each tracked path to its index mode."""
    modes = {}
    for entry in _git(repo, "ls-files", "-s", "-z").decode("utf-8").split("\0"):
        if entry:
            meta, path = entry.split("\t", 1)
            modes[path] = meta.split()[0]
    return modes


class ShebangModeTests(unittest.TestCase):
    def test_every_tracked_shebang_python_file_is_executable(self):
        checked = 0
        bad = []
        for path, mode in _index_modes(REPO).items():
            if not path.endswith(".py"):
                continue
            with open(REPO / path, "rb") as handle:
                if handle.read(2) != b"#!":
                    continue
            checked += 1
            if mode != "100755":
                bad.append(path)
        self.assertGreater(checked, 0, "no shebang file found: the index read saw nothing")
        self.assertEqual(
            bad, [],
            "shebang files stored as 100644; fix with: git update-index --chmod=+x -- <path>, "
            "or enable the hook once: git config core.hooksPath .githooks",
        )

    def test_the_hook_itself_is_executable(self):
        self.assertEqual(_index_modes(REPO).get(".githooks/pre-commit"), "100755")

    def test_the_hook_checks_out_with_lf_endings(self):
        attrs = _git(REPO, "check-attr", "eol", "--", ".githooks/pre-commit").decode("utf-8")
        self.assertTrue(attrs.strip().endswith("eol: lf"), attrs)
        self.assertNotIn(b"\r\n", HOOK.read_bytes())


class PreCommitHookTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="shebang_hook_test_"))
        self.repo = self.tmp / "repo"
        (self.repo / ".githooks").mkdir(parents=True)
        hook = self.repo / ".githooks" / "pre-commit"
        shutil.copyfile(HOOK, hook)
        os.chmod(hook, 0o755)  # git on Linux and macOS ignores a hook that is not executable on disk
        (self.repo / "tools").mkdir()
        shutil.copyfile(REPO / "tools" / "check_removed_literal_pins.py",
                        self.repo / "tools" / "check_removed_literal_pins.py")  # the hook runs it
        _git(self.repo, "init", "-q", "-b", "main")
        for key, value in (("user.email", "t@example.com"), ("user.name", "t"),
                           ("core.autocrlf", "false"), ("core.filemode", "false"),
                           ("core.hooksPath", ".githooks")):
            _git(self.repo, "config", key, value)
        _git(self.repo, "add", ".githooks/pre-commit")
        _git(self.repo, "update-index", "--chmod=+x", ".githooks/pre-commit")
        _git(self.repo, "commit", "-q", "--no-verify", "-m", "hook")

    def tearDown(self):
        remove_tree(self.tmp)

    def write(self, name, text):
        (self.repo / name).write_bytes(text.encode("utf-8"))

    def committed_mode(self, path):
        return _git(self.repo, "ls-tree", "HEAD", "--", path).decode("utf-8").split()[0]

    def test_a_new_shebang_file_commits_as_executable(self):
        self.write("tool.py", "#!/usr/bin/env python3\nprint(1)\n")
        self.write("plain.py", "x = 1\n")
        _git(self.repo, "add", "tool.py", "plain.py")
        _git(self.repo, "commit", "-q", "-m", "add")
        self.assertEqual(self.committed_mode("tool.py"), "100755")
        self.assertEqual(self.committed_mode("plain.py"), "100644")

    def test_a_pathspec_commit_also_gets_the_bit(self):
        self.write("tool.py", "#!/usr/bin/env python3\n")
        _git(self.repo, "add", "tool.py")
        _git(self.repo, "commit", "-q", "-m", "add", "--", "tool.py")
        self.assertEqual(self.committed_mode("tool.py"), "100755")

    def test_a_space_in_the_name_is_handled(self):
        self.write("my tool.py", "#!/usr/bin/env python3\n")
        _git(self.repo, "add", "my tool.py")
        _git(self.repo, "commit", "-q", "-m", "add")
        self.assertEqual(self.committed_mode("my tool.py"), "100755")

    def commit_result(self, override=True, **env_extra):
        """Commit through the hook without check=True, so a refusal is a result."""
        env = dict(os.environ, PRECOMMIT_PYTHON=sys.executable)
        if not override:
            env.pop("PRECOMMIT_PYTHON")
        env.pop("SHIPPED_TREE_ROOT", None)  # an ambient value must not repoint the walk
        env.pop("PYTHONDONTWRITEBYTECODE", None)  # so only the hook's own -B keeps bytecode out
        env.update(env_extra)
        return subprocess.run(["git", "-C", str(self.repo), "commit", "-q", "-m", "add"],
                              env=env, capture_output=True, text=True, check=False)

    def seed_tree(self, *extra):
        """Copy the real walk test in, write a shipped script plus each extra path, stage the script."""
        (self.repo / "tests").mkdir()
        shutil.copyfile(REPO / "tests" / "test_shipped_tree_clean.py",
                        self.repo / "tests" / "test_shipped_tree_clean.py")
        for rel in ("plugins/planwise/scripts/run.py", *extra):
            target = self.repo / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"x = 1\n")
        _git(self.repo, "add", "plugins/planwise/scripts/run.py")

    def commit_count(self):
        return _git(self.repo, "rev-list", "--count", "HEAD").decode("utf-8").strip()

    def stub_python(self, body, name="stub-python"):
        """A sh script that stands in for the interpreter."""
        stub = self.tmp / "stubs" / name
        stub.parent.mkdir(exist_ok=True)
        stub.write_bytes(b"#!/bin/sh\n" + body.encode("utf-8"))
        os.chmod(stub, 0o755)
        return stub

    def test_a_pycache_in_the_shipped_tree_refuses_the_commit(self):
        self.seed_tree("plugins/planwise/scripts/__pycache__/run.cpython-314.pyc")
        result = self.commit_result()
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("pre-commit: the shipped tree", result.stdout + result.stderr)
        self.assertEqual(self.commit_count(), "1")

    def test_a_clean_shipped_tree_commits(self):
        self.seed_tree()
        result = self.commit_result()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.commit_count(), "2")
        # The walk leaves no pytest cache (-p no:cacheprovider) and no bytecode (-B) behind.
        self.assertFalse((self.repo / ".pytest_cache").exists())
        self.assertFalse((self.repo / "tests" / "__pycache__").exists())

    def test_an_ambient_shipped_tree_root_cannot_repoint_the_walk(self):
        clean = self.tmp / "clean-tree"
        clean.mkdir()
        (clean / "run.py").write_bytes(b"x = 1\n")
        self.seed_tree("plugins/planwise/scripts/__pycache__/run.cpython-314.pyc")
        result = self.commit_result(SHIPPED_TREE_ROOT=str(clean))
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.commit_count(), "1")

    def test_the_walk_does_not_load_the_test_conftest(self):
        # tests/conftest.py imports shipped scripts and PyYAML; a broken one must not block a commit.
        self.seed_tree("tests/conftest.py")
        (self.repo / "tests" / "conftest.py").write_bytes(b'raise ImportError("conftest must not load")\n')
        result = self.commit_result()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.commit_count(), "2")

    def test_a_python3_without_pytest_on_path_is_skipped(self):
        real = Path(sys.executable).as_posix()
        self.stub_python('case "$*" in *pytest*) exit 1;; esac\n' f'exec "{real}" "$@"\n', name="python3")
        self.stub_python(f'exec "{real}" "$@"\n', name="python")
        self.seed_tree()
        path = str(self.tmp / "stubs") + os.pathsep + os.environ["PATH"]
        result = self.commit_result(override=False, PATH=path)  # the hook searches PATH
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.commit_count(), "2")

    def test_a_walk_that_cannot_run_refuses_the_commit(self):
        # Passes the interpreter probe and runs the removed-literal check, but `-m pytest` fails.
        stub = self.stub_python(
            'case "$*" in *"-m pytest"*) echo "No module named pytest" >&2; exit 1;; esac\n'
            f'exec "{Path(sys.executable).as_posix()}" "$@"\n'
        )
        self.seed_tree()
        result = self.commit_result(PRECOMMIT_PYTHON=str(stub))
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("pre-commit: the shipped tree", result.stdout + result.stderr)
        self.assertEqual(self.commit_count(), "1")

    def test_a_broken_precommit_python_refuses_the_commit(self):
        stub = self.stub_python("exit 9\n")
        self.seed_tree()
        result = self.commit_result(PRECOMMIT_PYTHON=str(stub))
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("PRECOMMIT_PYTHON", result.stdout + result.stderr)
        self.assertEqual(self.commit_count(), "1")


if __name__ == "__main__":
    unittest.main()
