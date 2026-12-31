"""Tests for scripts/tree_pin.py: stamp a scratch repo, change it, compare.

Every repository and stamp file lives under `tempfile.mkdtemp()` and is
removed in `tearDown`; nothing is written under the plugin repo.
"""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from temp_tree import remove_tree

SCRIPT = Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts" / "tree_pin.py"


def _git(repo, *args):
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


class PinCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="tree_pin_test_"))
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        _git(self.repo, "init", "-q", "-b", "main")
        _git(self.repo, "config", "user.email", "t@example.com")
        _git(self.repo, "config", "user.name", "t")
        _git(self.repo, "config", "core.autocrlf", "false")
        (self.repo / "sub").mkdir()
        (self.repo / "sub" / "a.txt").write_text("a\n", encoding="utf-8")
        (self.repo / "other.txt").write_text("o\n", encoding="utf-8")
        _git(self.repo, "add", ".")
        _git(self.repo, "commit", "-q", "-m", "init")
        self.out = self.tmp / "pins" / "stamp.json"

    def tearDown(self):
        remove_tree(self.tmp)

    def run_pin(self, *args):
        proc = subprocess.run([sys.executable, "-B", str(SCRIPT), *args],
                              capture_output=True, check=False)
        return proc.returncode, proc.stdout.decode("utf-8")


class TreePinTests(PinCase):
    def stamp(self, *subtrees):
        extra = [arg for sub in subtrees for arg in ("--subtree", sub)]
        code, out = self.run_pin("stamp", "--repo", str(self.repo), *extra, "--out", str(self.out))
        self.assertEqual(code, 0, out)
        return out

    def compare(self):
        return self.run_pin("compare", str(self.out), "--repo", str(self.repo))

    def test_unchanged_tree_compares_equal(self):
        self.stamp("sub")
        code, out = self.compare()
        self.assertEqual(code, 0, out)
        self.assertTrue(out.startswith("stamps equal: head "))
        self.assertNotIn("\r", out)

    def test_stamp_file_records_head_branch_and_status(self):
        self.stamp("sub")
        data = json.loads(self.out.read_text(encoding="utf-8"))
        self.assertEqual(data["branch"], "main")
        self.assertEqual(len(data["head"]), 40)
        self.assertEqual(data["subtrees"], ["sub"])
        self.assertEqual(data["status"], {"sub": ""})

    def test_new_commit_differs_and_exits_1(self):
        self.stamp()
        (self.repo / "other.txt").write_text("changed\n", encoding="utf-8")
        _git(self.repo, "commit", "-q", "-am", "second")
        code, out = self.compare()
        self.assertEqual(code, 1, out)
        self.assertIn("differs: head: ", out)
        self.assertIn("stamps differ: 1 field(s); redo the read", out)

    def test_untracked_file_in_subtree_differs_and_exits_1(self):
        self.stamp("sub")
        (self.repo / "sub" / "new.txt").write_text("n\n", encoding="utf-8")
        code, out = self.compare()
        self.assertEqual(code, 1, out)
        self.assertIn("differs: status sub: + ?? sub/new.txt", out)

    def test_change_outside_the_subtree_is_not_a_difference(self):
        self.stamp("sub")
        (self.repo / "loose.txt").write_text("x\n", encoding="utf-8")
        code, out = self.compare()
        self.assertEqual(code, 0, out)

    def test_branch_switch_differs(self):
        self.stamp()
        _git(self.repo, "checkout", "-q", "-b", "side")
        code, out = self.compare()
        self.assertEqual(code, 1, out)
        self.assertIn("differs: branch: main -> side", out)

    def test_already_dirty_paths_edited_again_differ(self):
        # The porcelain line stays ` M sub/a.txt` and `?? sub/new.txt` across the
        # window; only the recorded content hash can see the second edit.
        (self.repo / "sub" / "a.txt").write_text("first edit\n", encoding="utf-8")
        (self.repo / "sub" / "new.txt").write_text("n1\n", encoding="utf-8")
        self.stamp("sub")
        (self.repo / "sub" / "a.txt").write_text("second edit\n", encoding="utf-8")
        (self.repo / "sub" / "new.txt").write_text("n2\n", encoding="utf-8")
        code, out = self.compare()
        self.assertEqual(code, 1, out)
        self.assertIn("differs: content sub: sub/a.txt", out)
        self.assertIn("differs: content sub: sub/new.txt", out)
        self.assertNotIn("differs: status", out)

    def test_file_inside_an_untracked_directory_is_hashed(self):
        (self.repo / "sub" / "fresh").mkdir()
        (self.repo / "sub" / "fresh" / "f.txt").write_text("1\n", encoding="utf-8")
        self.stamp("sub")
        (self.repo / "sub" / "fresh" / "f.txt").write_text("2\n", encoding="utf-8")
        code, out = self.compare()
        self.assertEqual(code, 1, out)
        self.assertIn("differs: content sub: sub/fresh/f.txt", out)

    def test_dirty_path_left_alone_still_compares_equal(self):
        (self.repo / "sub" / "a.txt").write_text("edit\n", encoding="utf-8")
        self.stamp("sub")
        code, out = self.compare()
        self.assertEqual(code, 0, out)

    def test_out_inside_the_repo_is_refused(self):
        inside = self.repo / "stamp.json"
        code, out = self.run_pin("stamp", "--repo", str(self.repo), "--out", str(inside))
        self.assertEqual(code, 2)
        self.assertIn("inside the stamped repository", out)
        self.assertFalse(inside.exists())

    def test_unreadable_stamp_file_exits_2(self):
        code, out = self.run_pin("compare", str(self.tmp / "missing.json"), "--repo", str(self.repo))
        self.assertEqual(code, 2)
        self.assertIn("error: cannot read stamp file", out)


class DigestTests(PinCase):
    """`digest`: the hash over the files below a path."""

    def digest(self, *paths, code=0):
        got, out = self.run_pin("digest", "--repo", str(self.repo), "--", *map(str, paths))
        self.assertEqual(got, code, out)
        return out

    def test_an_absent_path_prints_absent(self):
        self.assertEqual(self.digest("gone", "sub/gone.txt"), "absent gone\nabsent sub/gone.txt\n")

    def test_line_holds_hash_number_and_the_path_as_given(self):
        lines = self.digest("sub", "other.txt").splitlines()
        self.assertRegex(lines[0], r"^[0-9a-f]{64} files=1 sub$")
        self.assertRegex(lines[1], r"^[0-9a-f]{64} files=1 other\.txt$")

    def test_an_edit_that_somebody_committed_gives_another_hash(self):
        before = self.digest("sub", "other.txt").splitlines()
        (self.repo / "sub" / "a.txt").write_text("b\n", encoding="utf-8")
        edited = self.digest("sub", "other.txt").splitlines()
        _git(self.repo, "commit", "-q", "-am", "second")
        after = self.digest("sub", "other.txt").splitlines()
        self.assertNotEqual(before[0], after[0])
        self.assertEqual(edited, after)
        self.assertEqual(before[1], after[1])

    def test_a_commit_a_branch_and_the_index_alone_change_nothing(self):
        (self.repo / "sub" / "new.txt").write_text("n\n", encoding="utf-8")
        before = self.digest("sub")
        _git(self.repo, "add", ".")
        self.assertEqual(self.digest("sub"), before)
        _git(self.repo, "checkout", "-q", "-b", "side")
        _git(self.repo, "commit", "-q", "-m", "second")
        self.assertEqual(self.digest("sub"), before)

    def test_an_untracked_file_counts_and_an_ignored_one_does_not(self):
        before = self.digest("sub")
        (self.repo / "sub" / "deep").mkdir()
        (self.repo / "sub" / "deep" / "new.txt").write_text("n\n", encoding="utf-8")
        with_new = self.digest("sub")
        self.assertIn(" files=2 sub", with_new)
        self.assertNotEqual(with_new[:64], before[:64])
        (self.repo / ".git" / "info").mkdir(exist_ok=True)
        (self.repo / ".git" / "info" / "exclude").write_text("*.log\nbuild/\n", encoding="utf-8")
        (self.repo / "sub" / "x.log").write_text("1\n", encoding="utf-8")
        self.assertEqual(self.digest("sub"), with_new)

    def test_a_path_that_git_ignores_is_an_error(self):
        (self.repo / ".git" / "info").mkdir(exist_ok=True)
        (self.repo / ".git" / "info" / "exclude").write_text("*.log\nbuild/\n", encoding="utf-8")
        (self.repo / "x.log").write_text("1\n", encoding="utf-8")
        (self.repo / "build").mkdir()
        (self.repo / "build" / "out.txt").write_text("1\n", encoding="utf-8")
        for path in ("x.log", "build"):
            self.assertIn(f"error: git lists no file for {path}", self.digest(path, code=2))
        (self.repo / "logs").mkdir()
        self.assertIn(" files=0 logs", self.digest("logs"))
        (self.repo / "logs" / "x.log").write_text("1\n", encoding="utf-8")
        self.assertIn(" files=0 logs", self.digest("logs"))

    def test_a_deleted_and_a_renamed_file_change_the_hash(self):
        (self.repo / "sub" / "b.txt").write_text("b\n", encoding="utf-8")
        _git(self.repo, "add", ".")
        _git(self.repo, "commit", "-q", "-m", "b")
        before = self.digest("sub")
        (self.repo / "sub" / "b.txt").rename(self.repo / "sub" / "c.txt")
        renamed = self.digest("sub")
        self.assertIn(" files=2 sub", renamed)
        self.assertNotEqual(renamed, before)
        (self.repo / "sub" / "c.txt").unlink()
        self.assertIn(" files=1 sub", self.digest("sub"))
        self.assertEqual(self.digest("sub/b.txt"), "absent sub/b.txt\n")

    def test_line_end_settings_do_not_change_the_hash(self):
        (self.repo / "sub" / "w.txt").write_bytes(b"a\r\nb\r\n")
        found = set()
        for value in ("false", "true", "input"):
            _git(self.repo, "config", "core.autocrlf", value)
            found.add(self.digest("sub"))
        self.assertEqual(len(found), 1)

    def test_each_spelling_of_a_path_gives_one_hash(self):
        (self.repo / "my dir").mkdir()
        (self.repo / "my dir" / "\u017c [1].txt").write_text("z\n", encoding="utf-8")
        for path in ("my dir", "my dir/\u017c [1].txt"):
            other = path.replace("/", "\\")
            spelled = [path, f"./{path}", f"sub/../{path}", other, self.repo / path] + ([f"{path}/"] if "/" not in path else [])
            hashes = {line[:73] for line in self.digest(*spelled).splitlines()}
            self.assertEqual(len(hashes), 1, hashes)
            self.assertIn(" files=1", hashes.pop())

    def test_repo_can_be_a_folder_of_the_repository(self):
        code, out = self.run_pin("digest", "--repo", str(self.repo / "sub"), "--", "a.txt", "../other.txt")
        self.assertEqual(code, 0, out)
        want = self.digest("sub/a.txt", "other.txt").splitlines()
        self.assertEqual([line[:72] for line in out.splitlines()], [line[:72] for line in want])

    def test_a_repository_below_the_path_is_read_too(self):
        inner = self.repo / "vendor" / "lib"
        inner.mkdir(parents=True)
        _git(inner, "init", "-q")
        (inner / "x.txt").write_text("x\n", encoding="utf-8")
        (inner / "y.txt").write_text("y\n", encoding="utf-8")
        before = self.digest("vendor", "vendor/lib", "vendor/lib/x.txt").splitlines()
        self.assertEqual([line.split()[1] for line in before], ["files=2", "files=2", "files=1"])
        (inner / "x.txt").write_text("changed\n", encoding="utf-8")
        after = self.digest("vendor", "vendor/lib", "vendor/lib/x.txt").splitlines()
        for old, new in zip(before, after, strict=True):
            self.assertNotEqual(old, new)
        # The outer repository ignores the inner one, and the inner one still lists its files.
        (self.repo / ".gitignore").write_text("vendor/\n", encoding="utf-8")
        self.assertEqual(self.digest("vendor/lib").splitlines()[0], after[1])

    def test_an_ignored_repository_below_the_path_is_read_too(self):
        (self.repo / ".gitignore").write_text("sub/*\n!sub/a.txt\n", encoding="utf-8")
        for name in ("lib", "deep/lib"):
            inner = self.repo / "sub" / name
            inner.mkdir(parents=True)
            _git(inner, "init", "-q")
            (inner / "x.txt").write_text("x\n", encoding="utf-8")
        (self.repo / "sub" / "x.log").write_text("1\n", encoding="utf-8")
        before = self.digest("sub")
        self.assertIn(" files=3 sub", before)
        (self.repo / "sub" / "deep" / "lib" / "x.txt").write_text("changed\n", encoding="utf-8")
        self.assertNotEqual(self.digest("sub"), before)

    def test_a_path_inside_an_ignored_folder_takes_nothing_from_beside_it(self):
        (self.repo / ".gitignore").write_text("ign/\n", encoding="utf-8")
        for name in ("sub", "other/nested"):
            (self.repo / "ign" / name).mkdir(parents=True)
        (self.repo / "ign" / "sub" / "a.txt").write_text("1\n", encoding="utf-8")
        inner = self.repo / "ign" / "other" / "nested"
        _git(inner, "init", "-q")
        (inner / "b.txt").write_text("1\n", encoding="utf-8")
        for path in ("ign/sub", "ign/sub/a.txt"):
            self.assertIn(f"error: git lists no file for {path}", self.digest(path, code=2))
        self.assertIn(" files=1 ign/other", self.digest("ign/other"))
        self.assertIn(" files=1 ign", self.digest("ign"))

    def test_a_git_file_that_names_no_folder_makes_no_repository(self):
        (self.repo / ".gitignore").write_text("ign/\n", encoding="utf-8")
        (self.repo / "ign" / "fix").mkdir(parents=True)
        before = self.digest(".")
        (self.repo / "ign" / "fix" / ".git").write_text("broken\n", encoding="utf-8")
        self.assertEqual(self.digest("."), before)

    def test_an_ignored_worktree_of_the_same_repository_does_not_count(self):
        (self.repo / ".gitignore").write_text("sub/trees/\n", encoding="utf-8")
        before = self.digest("sub")
        _git(self.repo, "worktree", "add", "-q", "-b", "side", str(self.repo / "sub" / "trees" / "side"))
        self.assertEqual(self.digest("sub"), before)
        dead = self.repo / "sub" / "trees" / "dead"
        dead.mkdir()
        (dead / ".git").write_text(f"gitdir: {self.repo.parent.as_posix()}/gone/.git/worktrees/dead\n", encoding="utf-8")
        self.assertEqual(self.digest("sub"), before)

    def test_a_worktree_that_git_does_not_ignore_does_not_count_either(self):
        before = self.digest("sub")
        _git(self.repo, "worktree", "add", "-q", "-b", "side", str(self.repo / "sub" / "side"))
        (self.repo / "sub" / "side" / "new.txt").write_text("n\n", encoding="utf-8")
        self.assertEqual(self.digest("sub"), before)

    def test_a_link_counts_by_its_target_and_is_not_followed(self):
        link = self.repo / "sub" / "link.txt"
        try:
            link.symlink_to("a.txt")
        except OSError:
            self.skipTest("this user may not make a symlink")
        before = self.digest("sub", "sub/link.txt").splitlines()
        (self.repo / "sub" / "a.txt").write_text("b\n", encoding="utf-8")
        self.assertEqual(self.digest("sub/link.txt").splitlines()[0], before[1])
        link.unlink()
        link.symlink_to("gone.txt")
        self.assertNotEqual(self.digest("sub/link.txt").splitlines()[0], before[1])

    def test_a_path_outside_an_empty_path_and_no_repository_are_errors(self):
        self.assertIn("outside the repository", self.digest("../elsewhere", code=2))
        self.assertIn("outside the repository", self.digest(self.tmp / "elsewhere", code=2))
        self.assertIn("a path is empty", self.digest("", code=2))
        code, out = self.run_pin("digest", "--repo", str(self.tmp), "--", "repo")
        self.assertEqual(code, 2, out)
        self.assertEqual(self.run_pin("digest", "--repo", str(self.repo))[0], 2)

    def test_it_writes_no_file(self):
        before = sorted(p.name for p in self.tmp.rglob("*") if ".git" not in p.parts)
        self.digest("sub")
        self.assertEqual(sorted(p.name for p in self.tmp.rglob("*") if ".git" not in p.parts), before)


if __name__ == "__main__":
    unittest.main()
