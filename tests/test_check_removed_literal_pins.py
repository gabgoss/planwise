"""tools/check_removed_literal_pins.py: a removed literal that a test still asserts.

The plugin's pre-commit hook runs the check with `--staged`. It reads the
staged diff, takes each string literal on a removed line of a shipped script
and each backticked span on a removed line of a shipped markdown file, drops
any that still exists in the staged shipped tree, and refuses the commit when
a test module the commit does not touch still holds one.

Every arm builds a scratch git repo under `tempfile.mkdtemp()`, copies the
script into its `tools/` folder, and removes the repo in `tearDown`. The
script finds its repo from its own path, so each copy checks its own repo.
"""

import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from temp_tree import remove_tree

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / "tools" / "check_removed_literal_pins.py"
HOOK = REPO / ".githooks" / "pre-commit"

REFUSAL = "refused: the item has no Resolution section"

X_PY = '''import argparse

REFUSAL = "refused: the item has no Resolution section"
HINT = "The index is stale. Run the writer to fix it."
FLAG_NAME = "--backlog-reconcile"


def main(n):
    parser = argparse.ArgumentParser()
    parser.add_argument("--backlog-reconcile", action="store_true")
    print(f"wrote {n} rows to the index file")
    return parser
'''

R_MD = """# Reference

Run `planwise doctor --verbose` to list them.
Keep `short` spans out.
"""

TEST_X = '''def test_refusal():
    assert "refused: the item has no Resolution section"


def test_hint():
    assert "Run the writer to fix it."


def test_flag():
    assert "--backlog-reconcile"


def test_fstring():
    assert "rows to the index file"


def test_doctor():
    assert "planwise doctor --verbose"


def test_short():
    assert "short"
'''

KEEP_LINE = "KEEP: dict[tuple[str, str], str] = {"


def _git(repo, *args, check=True):
    return subprocess.run(["git", "-C", str(repo), *args], check=check, capture_output=True, text=True)


def _sh():
    """The sh that git runs hooks with: on PATH, or beside Git for Windows' git."""
    found = shutil.which("sh")
    if found:
        return found
    git = shutil.which("git")
    assert git, "git is not on PATH"
    for rel in ("bin/sh.exe", "usr/bin/sh.exe"):
        candidate = Path(git).resolve().parents[1] / rel
        if candidate.is_file():
            return str(candidate)
    raise AssertionError("no sh found to run the hook")


def _load_module():
    spec = importlib.util.spec_from_file_location("check_removed_literal_pins", SCRIPT)
    assert spec is not None and spec.loader is not None, SCRIPT
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ScratchRepo(unittest.TestCase):
    """A scratch repo with one script, one reference, one test module and the checker."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="removed_literal_pins_test_"))
        self.repo = self.tmp / "repo"
        (self.repo / "tools").mkdir(parents=True)
        shutil.copyfile(SCRIPT, self.repo / "tools" / SCRIPT.name)
        self.write("plugins/planwise/scripts/x.py", X_PY)
        self.write("plugins/planwise/references/r.md", R_MD)
        self.write("tests/test_x.py", TEST_X)
        _git(self.repo, "init", "-q", "-b", "main")
        for key, value in (("user.email", "t@example.com"), ("user.name", "t"),
                           ("core.autocrlf", "false")):
            _git(self.repo, "config", key, value)
        _git(self.repo, "add", "-A")
        _git(self.repo, "commit", "-q", "--no-verify", "-m", "base")

    def tearDown(self):
        remove_tree(self.tmp)

    def write(self, rel, text):
        path = self.repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))

    def replace(self, rel, old, new):
        text = (self.repo / rel).read_bytes().decode("utf-8")
        self.assertEqual(text.count(old), 1, f"{old!r} not once in {rel}")
        self.write(rel, text.replace(old, new))
        _git(self.repo, "add", rel)

    def commit_file(self, rel, text):
        self.write(rel, text)
        _git(self.repo, "add", rel)
        _git(self.repo, "commit", "-q", "--no-verify", "-m", f"add {rel}")

    def run_check(self):
        return subprocess.run(
            [sys.executable, "-B", str(self.repo / "tools" / SCRIPT.name), "--staged"],
            cwd=self.tmp, capture_output=True, text=True, encoding="utf-8", check=False,
        )


class FindingTests(ScratchRepo):
    def test_a_removed_pinned_refusal_exits_1_and_names_the_module(self):
        self.replace("plugins/planwise/scripts/x.py", f'"{REFUSAL}"', '"refused: no Resolution"')
        result = self.run_check()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("tests/test_x.py", result.stdout)
        self.assertIn(REFUSAL, result.stdout)
        self.assertIn("plugins/planwise/scripts/x.py", result.stdout)
        self.assertIn("KEEP", result.stdout)

    def test_the_same_removal_with_the_test_module_staged_exits_0(self):
        # The module still holds the literal, so only the touched-module rule passes it.
        self.replace("plugins/planwise/scripts/x.py", f'"{REFUSAL}"', '"refused: no Resolution"')
        self.replace("tests/test_x.py", "def test_short():", "# reviewed in this commit\ndef test_short():")
        result = self.run_check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_a_literal_that_survives_in_the_staged_tree_exits_0(self):
        self.replace("plugins/planwise/scripts/x.py", 'FLAG_NAME = "--backlog-reconcile"\n', "")
        result = self.run_check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_a_keep_entry_exits_0(self):
        script = self.repo / "tools" / SCRIPT.name
        text = script.read_bytes().decode("utf-8")
        self.assertEqual(text.count(KEEP_LINE), 1)
        entry = f'\n    ("tests/test_x.py", "{REFUSAL}"): "reviewed: the test pins a surviving surface",'
        script.write_bytes(text.replace(KEEP_LINE, KEEP_LINE + entry).encode("utf-8"))
        self.replace("plugins/planwise/scripts/x.py", f'"{REFUSAL}"', '"refused: no Resolution"')
        result = self.run_check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_a_removed_backticked_span_exits_1(self):
        self.replace("plugins/planwise/references/r.md", "Run `planwise doctor --verbose` to list them.\n", "")
        result = self.run_check()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("planwise doctor --verbose", result.stdout)
        self.assertIn("plugins/planwise/references/r.md", result.stdout)

    def test_a_span_under_eight_characters_is_no_candidate(self):
        self.replace("plugins/planwise/references/r.md", "Keep `short` spans out.\n", "")
        result = self.run_check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_one_sentence_of_a_two_sentence_literal_pinned_alone_exits_1(self):
        self.replace("plugins/planwise/scripts/x.py",
                     '"The index is stale. Run the writer to fix it."', '"The index is stale."')
        result = self.run_check()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("Run the writer to fix it.", result.stdout)

    def test_an_fstring_part_is_a_candidate(self):
        self.replace("plugins/planwise/scripts/x.py",
                     'f"wrote {n} rows to the index file"', 'f"wrote {n} rows"')
        result = self.run_check()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("rows to the index file", result.stdout)

    def test_a_deleted_script_exits_1(self):
        _git(self.repo, "rm", "-q", "plugins/planwise/scripts/x.py")
        result = self.run_check()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(REFUSAL, result.stdout)

    def test_a_renamed_script_keeps_every_literal_and_exits_0(self):
        _git(self.repo, "mv", "plugins/planwise/scripts/x.py", "plugins/planwise/scripts/z.py")
        result = self.run_check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_a_fixture_module_is_not_searched(self):
        self.write("tests/fixtures/data.py", f'TEXT = "{REFUSAL}"\n')
        _git(self.repo, "add", "tests/fixtures/data.py")
        _git(self.repo, "commit", "-q", "--no-verify", "-m", "fixture")
        self.replace("plugins/planwise/scripts/x.py", f'"{REFUSAL}"', '"refused: no Resolution"')
        self.replace("tests/test_x.py", f'"{REFUSAL}"', '"refused: no Resolution"')
        result = self.run_check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_nothing_staged_exits_0_with_one_note_line(self):
        result = self.run_check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(len(result.stdout.strip().splitlines()), 1, result.stdout)

    def test_a_candidate_with_no_test_module_in_the_index_exits_2(self):
        self.replace("plugins/planwise/scripts/x.py", f'"{REFUSAL}"', '"refused: no Resolution"')
        _git(self.repo, "rm", "-r", "-q", "--cached", "tests")
        result = self.run_check()
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)

    def test_an_unstaged_edit_to_the_module_does_not_hide_the_pin(self):
        # The commit records the index, so the index copy of the module is the one read.
        self.replace("plugins/planwise/scripts/x.py", f'"{REFUSAL}"', '"refused: no Resolution"')
        text = (self.repo / "tests/test_x.py").read_bytes().decode("utf-8")
        self.write("tests/test_x.py", text.replace(REFUSAL, "refused: no Resolution"))
        result = self.run_check()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("tests/test_x.py", result.stdout)

    def test_a_script_literal_quoted_only_in_markdown_does_not_survive(self):
        self.commit_file("plugins/planwise/references/quote.md", f"The script prints `{REFUSAL}`.\n")
        self.replace("plugins/planwise/scripts/x.py", f'"{REFUSAL}"', '"refused: no Resolution"')
        result = self.run_check()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(REFUSAL, result.stdout)

    def test_a_span_kept_only_as_a_script_constant_does_not_survive(self):
        self.replace("plugins/planwise/references/r.md", "Run `planwise doctor --verbose` to list them.\n", "")
        self.write("plugins/planwise/scripts/y.py", 'HINT = "planwise doctor --verbose"\n')
        _git(self.repo, "add", "plugins/planwise/scripts/y.py")
        result = self.run_check()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("planwise doctor --verbose", result.stdout)

    def test_an_unparseable_head_blob_falls_back_to_its_quoted_strings(self):
        self.commit_file("plugins/planwise/scripts/broken.py",
                         f'MESSAGE = "{REFUSAL}"\ndef broken(:\n')
        self.replace("plugins/planwise/scripts/x.py", f'"{REFUSAL}"', '"refused: no Resolution"')
        self.replace("plugins/planwise/scripts/broken.py", f'MESSAGE = "{REFUSAL}"\n', "")
        result = self.run_check()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("plugins/planwise/scripts/broken.py", result.stdout)
        self.assertIn("does not parse", result.stderr)

    def test_a_literal_moved_into_a_staged_file_that_does_not_parse_survives(self):
        self.replace("plugins/planwise/scripts/x.py", f'"{REFUSAL}"', '"refused: no Resolution"')
        self.write("plugins/planwise/scripts/helper.py", f'MESSAGE = "{REFUSAL}"\ndef broken(:\n')
        _git(self.repo, "add", "plugins/planwise/scripts/helper.py")
        result = self.run_check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("helper.py does not parse", result.stderr)

    def test_an_escaped_literal_kept_from_an_unparseable_head_blob_survives(self):
        self.commit_file("plugins/planwise/scripts/broken.py",
                         r'MSG = "Line one.\nRun the writer now."' + "\ndef broken(:\n")
        self.commit_file("tests/test_y.py", "def test_y():\n" + r'    assert "Line one.\nRun the writer now."' + "\n")
        self.replace("plugins/planwise/scripts/broken.py",
                     r'MSG = "Line one.\nRun the writer now."' + "\ndef broken(:\n",
                     r'MESSAGE = "Line one.\nRun the writer now."' + "\ndef fixed():\n    pass\n")
        result = self.run_check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("broken.py does not parse", result.stderr)

    def test_a_head_blob_with_a_bom_is_parsed(self):
        self.commit_file("plugins/planwise/scripts/bom.py", f'\ufeffMESSAGE = "{REFUSAL}"\n')
        self.replace("plugins/planwise/scripts/x.py", f'"{REFUSAL}"', '"refused: no Resolution"')
        self.replace("plugins/planwise/scripts/bom.py", f'MESSAGE = "{REFUSAL}"', 'MESSAGE = "gone"')
        result = self.run_check()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("plugins/planwise/scripts/bom.py", result.stdout)
        self.assertNotIn("does not parse", result.stderr)


class ModuleSearchTests(unittest.TestCase):
    def test_an_escaped_token_is_found_in_a_module_that_parses_and_one_that_does_not(self):
        module = _load_module()
        source = r'    assert "Line one.\nRun the writer now."' + "\n"
        token = "Line one.\nRun the writer now."
        self.assertTrue(module._Module("def test():\n" + source).holds(token))
        self.assertTrue(module._Module("def test(:\n" + source).holds(token))
        self.assertFalse(module._Module("def test(:\n    pass\n").holds(token))


class KeepListTests(unittest.TestCase):
    def test_no_live_keep_entry_is_stale(self):
        module = _load_module()
        self.assertEqual(module.stale_keep_entries(REPO, module.KEEP), [])

    def test_a_planted_stale_entry_is_reported(self):
        module = _load_module()
        live = ("tests/test_shebang_mode.py", "no shebang file found: the index read saw nothing")
        stale = ("tests/test_shebang_mode.py", "a literal that no test module holds")
        self.assertEqual(module.stale_keep_entries(REPO, {live: "control"}), [])
        self.assertEqual(module.stale_keep_entries(REPO, {live: "control", stale: "planted"}), [stale])


class HookTests(ScratchRepo):
    def setUp(self):
        super().setUp()
        hook = self.repo / ".githooks" / "pre-commit"
        hook.parent.mkdir()
        shutil.copyfile(HOOK, hook)
        os.chmod(hook, 0o755)  # git on Linux and macOS ignores a hook that is not executable on disk
        _git(self.repo, "config", "core.hooksPath", ".githooks")

    def run_hook(self, path_prefix=None):
        """Run the hook with sh straight from the repo root, as git does."""
        env = dict(os.environ)
        env.pop("PRECOMMIT_PYTHON", None)  # an override would skip the PATH search these cases test
        if path_prefix:
            env["PATH"] = str(path_prefix) + os.pathsep + env["PATH"]
        return subprocess.run([_sh(), ".githooks/pre-commit"], cwd=self.repo, env=env,
                              capture_output=True, text=True, check=False)

    def test_a_failed_chmod_in_the_shebang_loop_refuses_the_commit(self):
        self.write("tool.py", "#!/usr/bin/env python3\n")
        _git(self.repo, "add", "tool.py")
        lock = self.repo / ".git" / "index.lock"
        lock.write_bytes(b"")  # update-index cannot take the lock, so the loop fails
        try:
            result = self.run_hook()
        finally:
            lock.unlink()
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_a_broken_python3_first_on_path_is_skipped(self):
        fake = self.tmp / "fakebin"
        fake.mkdir()
        stub = fake / "python3"
        stub.write_bytes(b"#!/bin/sh\nexit 9\n")
        os.chmod(stub, 0o755)
        result = self.run_hook(path_prefix=fake)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("0 removed literal(s) checked", result.stdout)

    def test_the_hook_refuses_a_pinned_literal_removal(self):
        head = _git(self.repo, "rev-parse", "HEAD").stdout
        self.replace("plugins/planwise/scripts/x.py", f'"{REFUSAL}"', '"refused: no Resolution"')
        result = _git(self.repo, "commit", "-q", "-m", "drop the refusal", check=False)
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("tests/test_x.py", result.stdout + result.stderr)
        self.assertEqual(_git(self.repo, "rev-parse", "HEAD").stdout, head)

    def test_the_hook_passes_once_the_module_is_in_the_commit(self):
        head = _git(self.repo, "rev-parse", "HEAD").stdout
        self.replace("plugins/planwise/scripts/x.py", f'"{REFUSAL}"', '"refused: no Resolution"')
        self.replace("tests/test_x.py", f'"{REFUSAL}"', '"refused: no Resolution"')
        result = _git(self.repo, "commit", "-q", "-m", "drop the refusal", check=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotEqual(_git(self.repo, "rev-parse", "HEAD").stdout, head)


if __name__ == "__main__":
    unittest.main()
