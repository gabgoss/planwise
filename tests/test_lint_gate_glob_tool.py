"""Tests for the in-process decision of a native Glob tool-call gate.

Covers ``parse_glob_call``, ``run_glob_call`` and ``measured_value`` directly,
and the linter end to end for a plan whose only gates are ``Glob`` lines. Every
tree is built under a temporary directory outside the shipped plugin tree.
"""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

from lint_verification_gates import (
    ALLOWED_EXECUTABLES,
    ExtractedCommand,
    _lint,
    coverage_line,
    execute_command,
    resolve_argv,
)


def _tree(case):
    tmp = tempfile.TemporaryDirectory()
    case.addCleanup(tmp.cleanup)
    return Path(tmp.name)


def _put(root, *relatives, text="x\n"):
    for relative in relatives:
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")


class _Glob(unittest.TestCase):
    def setUp(self):
        self.root = _tree(self)
        _put(self.root, ".hidden/h.py", ".git/g.py", "vis/v.py", "ign.py")
        _put(self.root, ".gitignore", text="ign.py\n")

    def _run(self, *arguments):
        import lint_gate_glob_tool as glob_tool

        params, refusal = glob_tool.parse_glob_call(["Glob", *arguments])
        if params is None:
            return None, refusal
        return glob_tool.run_glob_call(params, cwd=self.root)

    def _names(self, pattern, path=None):
        result, refusal = self._run(f"pattern={pattern}", f"path={path or self.root.as_posix()}")
        self.assertIsNone(refusal)
        return sorted(Path(line).name for line in result["stdout"].splitlines())


class TestListing(_Glob):
    def test_hidden_git_and_ignored_files_are_listed(self):
        every = ["g.py", "h.py", "ign.py", "v.py"]
        self.assertEqual(self._names("**/*.py"), every)
        self.assertEqual(self._names("*.py"), every)

    def test_a_recursive_folder_pattern_matches_under_the_path(self):
        self.assertEqual(self._names("**/vis/*.py"), ["v.py"])

    def test_a_brace_group_matches_each_alternative(self):
        self.assertEqual(self._names("**/{vis,.hidden}/*.py"), ["h.py", "v.py"])

    def test_a_relative_path_resolves_against_the_working_directory(self):
        self.assertEqual(self._names("*.py", path="vis"), ["v.py"])

    def test_the_lines_are_posix_paths_and_a_miss_returns_one(self):
        hit, _ = self._run("pattern=v.py", f"path={self.root.as_posix()}")
        self.assertEqual(hit["returncode"], 0)
        self.assertEqual(hit["stdout"], (self.root / "vis" / "v.py").as_posix() + "\n")
        miss, _ = self._run("pattern=*.rs", f"path={self.root.as_posix()}")
        self.assertEqual((miss["executed"], miss["returncode"], miss["stdout"]), (True, 1, ""))

    def test_the_result_counts_every_file_it_walked(self):
        result, _ = self._run("pattern=*.rs", f"path={self.root.as_posix()}")
        walked = sum(len(names) for _root, _dirs, names in os.walk(self.root))
        self.assertEqual((result["searched"], walked), (5, 5))
        (self.root / "empty").mkdir()
        result, _ = self._run("pattern=*", "path=empty")
        self.assertEqual(result["searched"], 0)

    def test_the_value_is_the_line_count(self):
        import lint_gate_glob_tool as glob_tool

        self.assertEqual(glob_tool.measured_value({"pattern": "*"}, "a\nb\n"), 2)
        self.assertEqual(glob_tool.measured_value({"pattern": "*"}, ""), 0)
        self.assertIsNone(glob_tool.measured_value(None, "a\n"))


class TestRefusals(_Glob):
    def _refusal(self, *arguments):
        result, refusal = self._run(*arguments)
        self.assertIsNone(result, arguments)
        return refusal

    def test_a_pattern_whose_anchor_depends_on_the_build_is_refused(self):
        path = f"path={self.root.as_posix()}"
        for pattern in ("vis/*.py", "*/v.py", "{vis,x}/v.py", ".hidden/h.py", "/vis/v.py", "vis/**"):
            with self.subTest(pattern=pattern):
                self.assertIn("anchor", self._refusal(f"pattern={pattern}", path))

    def test_a_recursive_pattern_that_names_the_path_itself_is_refused(self):
        under = (self.root / "vis").as_posix()
        self.assertIn("anchor", self._refusal("pattern=**/vis/*.py", f"path={under}"))

    def test_a_call_with_no_path_is_refused(self):
        self.assertIn("no path", self._refusal("pattern=**/*.py"))

    def test_more_than_100_matches_is_refused_and_100_is_not(self):
        _put(self.root, *[f"many/f{number}.txt" for number in range(100)])
        self.assertEqual(len(self._names("*.txt")), 100)
        _put(self.root, "many/one-more.txt")
        self.assertIn("100", self._refusal("pattern=*.txt", f"path={self.root.as_posix()}"))

    def test_no_limit_lists_every_file_and_another_limit_moves_the_bound(self):
        import lint_gate_glob_tool as glob_tool

        _put(self.root, *[f"many/f{number}.txt" for number in range(340)])
        params, _ = glob_tool.parse_glob_call(["Glob", "pattern=*.txt", f"path={self.root.as_posix()}"])
        result, refusal = glob_tool.run_glob_call(params, cwd=self.root, limit=None)
        self.assertIsNone(refusal)
        self.assertEqual(glob_tool.measured_value(params, result["stdout"]), 340)
        self.assertIsNone(glob_tool.run_glob_call(params, cwd=self.root, limit=340)[1])
        self.assertIn("339", glob_tool.run_glob_call(params, cwd=self.root, limit=339)[1])

    def test_a_path_that_names_the_working_folder_is_refused(self):
        for path in (".", "./", "..", "../vis"):
            with self.subTest(path=path):
                self.assertIn("session folder", self._refusal("pattern=*.py", f"path={path}"))

    def test_a_segment_with_many_wildcards_is_refused(self):
        path = f"path={self.root.as_posix()}"
        for pattern in ("*a*a*a*a*b", "**/x/**/y/**/z/**/*.py"):
            with self.subTest(pattern=pattern):
                self.assertIn("wildcards", self._refusal(f"pattern={pattern}", path))
        self.assertEqual(self._names("**/*i*n*.py"), ["ign.py"])

    def test_a_symbolic_link_that_matches_is_refused(self):
        import lint_gate_glob_tool as glob_tool

        real = glob_tool.is_link
        with patch.object(glob_tool, "is_link", lambda p: Path(p).name == "v.py" or real(p)):
            self.assertIn("symbolic link", self._refusal("pattern=*.py", f"path={self.root.as_posix()}"))
            self.assertEqual(self._names("*.gitignore*"), [".gitignore"])

    def test_a_linked_folder_is_not_entered(self):
        outside = _tree(self)
        _put(outside, "far.py")
        link = self.root / "linked"
        if sys.platform == "win32":
            import _winapi

            _winapi.CreateJunction(str(outside), str(link))
        else:
            os.symlink(outside, link, target_is_directory=True)
        self.addCleanup(os.rmdir if sys.platform == "win32" else os.unlink, link)
        self.assertEqual(self._names("*.py"), ["g.py", "h.py", "ign.py", "v.py"])

    def test_an_unknown_parameter_is_refused_by_name(self):
        self.assertIn("'head_limit'", self._refusal("pattern=*.py", "head_limit=1"))

    def test_a_malformed_call_is_refused(self):
        path = f"path={self.root.as_posix()}"
        for arguments in (
            ("pattern=*.py", "src"),
            (path,),
            ("pattern=*.py", "pattern=*.md", path),
            ("pattern=!*.py", path),
            ("pattern=vis\\v.py", path),
            ("pattern=*.{py", path),
            ("pattern=**/a**/x.py", path),
            ("pattern=**/[!a]*/x.py", path),
        ):
            with self.subTest(arguments=arguments):
                self.assertTrue(self._refusal(*arguments))

    def test_a_path_that_is_not_a_directory_is_refused(self):
        file_path = (self.root / "ign.py").as_posix()
        self.assertIn("not a directory", self._refusal("pattern=*.py", f"path={file_path}"))
        self.assertIn("does not exist", self._refusal("pattern=*.py", "path=absent-folder"))

    def test_a_walk_past_its_time_is_refused(self):
        import lint_gate_glob_tool as glob_tool

        params, _ = glob_tool.parse_glob_call(["Glob", "pattern=*.py", f"path={self.root.as_posix()}"])
        result, refusal = glob_tool.run_glob_call(params, timeout=-1)
        self.assertIsNone(result)
        self.assertIn("did not finish", refusal)

    def test_an_unreadable_directory_is_refused_rather_than_skipped(self):
        def walk(top, onerror=None, **_kwargs):
            onerror(PermissionError(13, "denied"))
            return iter(())

        with patch("os.walk", walk):
            self.assertIn("could not be read", self._refusal("pattern=*.py", f"path={self.root.as_posix()}"))


class TestLinterRoute(_Glob):
    def _command(self, text):
        return ExtractedCommand(
            file="t.md", path=self.root / "t.md", line=1, block="After",
            command=text, comment="# expect 1",
        )

    def test_a_refusal_is_uncertain(self):
        result = execute_command(self._command("Glob pattern='vis/*.py' path='vis'"), plan_root=self.root)
        self.assertEqual((result["executed"], result["disposition"]), (False, "UNCERTAIN"))

    def test_a_glob_call_starts_no_subprocess_and_leaves_the_allowlist_alone(self):
        with patch("subprocess.run", side_effect=AssertionError("spawned")):
            result = execute_command(self._command("Glob pattern=**/v.py path=vis"), plan_root=self.root)
        self.assertTrue(result["executed"], result.get("reason"))
        self.assertNotIn("Glob", ALLOWED_EXECUTABLES)

    def test_an_unterminated_quote_in_a_native_call_is_still_refused(self):
        argv, refusal = resolve_argv("Glob pattern='*.py path=.")
        self.assertIsNone(argv)
        self.assertIn("unterminated", refusal)

    def test_only_a_native_call_may_carry_unquoted_metacharacters(self):
        for text in ("Grep pattern=a|b path=.", "Glob pattern=**/*.py path=."):
            with self.subTest(text=text):
                self.assertIsNotNone(resolve_argv(text)[0])
        for text in ("grep a|b x.py", "Globber *.py", "ls *.py"):
            with self.subTest(text=text):
                self.assertIsNone(resolve_argv(text)[0])

    def test_an_unquoted_backslash_beside_a_metacharacter_stays_refused(self):
        # Tokenising would drop the backslash, so the matcher would search for
        # a different pattern from the one the tool receives.
        argv, refusal = resolve_argv(r"Grep pattern=\[x\]|y path=.")
        self.assertIsNone(argv)
        self.assertIn("metacharacters", refusal)


class TestLinterEndToEnd(unittest.TestCase):
    def test_quoted_and_unquoted_glob_gates_are_both_checked(self):
        plan_root = _tree(self)
        _put(plan_root, "src/a.py", "src/deep/b.py")
        _put(
            plan_root,
            "TASK-01-Glob.md",
            text=(
                "# Task: Glob\n\n## Verification Commands\n\n**After:**\n```bash\n"
                "Glob pattern='**/*.py' path='src'   # expect 2\n"
                "Glob pattern=**/*.py path=src   # expect 2\n"
                "```\n"
            ),
        )
        findings, context = _lint(plan_root, True)
        self.assertEqual(coverage_line(context), "Coverage: checked 2 of 2 gates; 0 refused.")
        vacuous = [f["message"] for f in findings if f["check"] == 1]
        self.assertEqual(len(vacuous), 2)
        self.assertIn("measurement is 2", vacuous[0])


if __name__ == "__main__":
    unittest.main()
