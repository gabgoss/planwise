"""Tests for review_findings.py, which settles confirmed /code-review findings."""

from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import review_findings as rf
import score_backlog

SCRIPT = SCRIPTS_DIR / "review_findings.py"


def steps(number: int, count: int) -> str:
    """Return `count` step lines of one finding."""
    return "".join(f"{number}. src/file_{i}.py -- guard the empty case\n" for i in range(count))


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def write(self, text: str, encoding: str = "utf-8") -> Path:
        path = self.tmp / "findings.txt"
        path.write_bytes(text.encode(encoding))
        return path

    def settle(self, text: str, encoding: str = "utf-8") -> dict:
        """Run main() and return the parsed JSON line."""
        code, out, err = self.run_main([str(self.write(text, encoding))])
        self.assertEqual(code, 0, err)
        return json.loads(out.splitlines()[-1])

    def refuse(self, text: str) -> str:
        """Run main() on a file it must refuse and return its error text."""
        code, out, err = self.run_main([str(self.write(text))])
        self.assertEqual(code, 2, out)
        self.assertEqual(out, "")
        return err

    def run_main(self, argv: list[str]) -> tuple[int, str, str]:
        out = io.TextIOWrapper(io.BytesIO(), encoding="utf-8", newline="")
        err = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = rf.main(argv)
        out.flush()
        return code, out.buffer.getvalue().decode("utf-8"), err.getvalue()


class TestDispositions(Base):
    def test_findings_within_the_cap_are_fixed(self):
        result = self.settle(steps(1, 3) + steps(2, 2))
        self.assertEqual(result["clear_steps"], 5)
        self.assertEqual(result["fix"], [1, 2])
        self.assertEqual(result["file"], [])

    def test_findings_over_the_cap_are_filed(self):
        result = self.settle(steps(1, 3) + steps(2, 3))
        self.assertEqual(result["clear_steps"], 6)
        self.assertEqual(result["fix"], [])
        self.assertEqual(result["file"], [1, 2])

    def test_each_step_line_of_one_finding_counts(self):
        result = self.settle(steps(1, 6))
        self.assertEqual(result["findings"], 1)
        self.assertEqual(result["file"], [1])

    def test_an_unclear_finding_is_designed_and_the_others_keep_theirs(self):
        result = self.settle(steps(1, 2) + "2. unclear -- the cause is not known\n")
        self.assertEqual(result["design"], [2])
        self.assertEqual(result["fix"], [1])

    def test_one_unclear_line_outweighs_the_steps_of_its_finding(self):
        text = steps(1, 5) + steps(2, 2) + "2. unclear -- the second half is open\n"
        result = self.settle(text)
        self.assertEqual(result["design"], [2])
        self.assertEqual(result["clear_steps"], 5)
        self.assertEqual(result["fix"], [1])

    def test_a_refuted_finding_counts_no_step(self):
        result = self.settle(steps(1, 5) + "2. refuted -- the guard is already there\n")
        self.assertEqual(result["findings"], 2)
        self.assertEqual(result["refuted"], [2])
        self.assertEqual(result["clear_steps"], 5)
        self.assertEqual(result["fix"], [1])

    def test_blank_and_comment_lines_are_skipped(self):
        result = self.settle("# review of one item\n\n   \n" + steps(3, 1))
        self.assertEqual(result["findings"], 1)
        self.assertEqual(result["fix"], [3])

    def test_a_windows_file_with_a_byte_order_mark_parses(self):
        result = self.settle("1. src/a.py -- guard it\r\n2. unclear -- why\r\n", "utf-8-sig")
        self.assertEqual(result["fix"], [1])
        self.assertEqual(result["design"], [2])

    def test_an_empty_file_has_no_finding(self):
        result = self.settle("")
        self.assertEqual(result["findings"], 0)
        self.assertEqual(result["fix"], [])

    def test_the_cap_follows_the_router_constant(self):
        with mock.patch.object(score_backlog, "ROUTE_B_MAX_STEPS", 2):
            result = self.settle(steps(1, 3))
        self.assertEqual(result["cap"], 2)
        self.assertEqual(result["file"], [1])


class TestOutput(Base):
    def test_the_lines_are_in_order_and_end_in_lf(self):
        text = steps(2, 1) + steps(1, 1) + "3. refuted -- no\n"
        code, out, _ = self.run_main([str(self.write(text))])
        self.assertEqual(code, 0)
        self.assertNotIn("\r", out)
        self.assertEqual(
            out.splitlines()[:-1],
            [
                "cap: 5",
                "findings: 3",
                "clear_steps: 2",
                "fix: 1, 2",
                "file: none",
                "design: none",
                "refuted: 3",
                "max_reviews: 3",
                "review_again: no",
            ],
        )
        self.assertEqual(
            list(json.loads(out.splitlines()[-1])),
            [
                "cap",
                "findings",
                "clear_steps",
                "fix",
                "file",
                "design",
                "refuted",
                "max_reviews",
                "review_again",
            ],
        )


class TestReviewStop(Base):
    def config(self, text: str) -> Path:
        path = self.tmp / "config.yaml"
        path.write_bytes(text.encode("utf-8"))
        return path

    def run_with(self, findings: str, *options: str) -> tuple[int, dict, str]:
        """Run main() on `findings` with extra options and return code, JSON and stderr."""
        code, out, err = self.run_main([str(self.write(findings)), *options])
        return code, json.loads(out.splitlines()[-1]) if code == 0 else {}, err

    def test_max_reviews_prints_a_set_value(self):
        config = self.config("review_tier:\n  max_reviews: 5\n")
        code, result, err = self.run_with(steps(1, 1), "--config", str(config), "--round", "4")
        self.assertEqual(code, 0, err)
        self.assertEqual(result["max_reviews"], 5)
        self.assertEqual(result["review_again"], "yes")

    def test_max_reviews_defaults_to_three_when_absent(self):
        cases = {
            "no --config": None,
            "no review_tier block": "project:\n  name: demo\n",
            "block with no key": "review_tier:\n  code_globs: []\n",
            "empty value": "review_tier:\n  max_reviews:\n",
        }
        for name, text in cases.items():
            with self.subTest(case=name):
                options = [] if text is None else ["--config", str(self.config(text))]
                code, result, err = self.run_with(steps(1, 1), *options)
                self.assertEqual(code, 0, err)
                self.assertEqual(result["max_reviews"], 3)
                self.assertEqual(err, "")

    def test_max_reviews_invalid_value_reads_three_and_warns(self):
        for value in ('"five"', "true", "0", "-1", "2.5", ".inf"):
            with self.subTest(value=value):
                config = self.config(f"review_tier:\n  max_reviews: {value}\n")
                code, result, err = self.run_with(steps(1, 1), "--config", str(config))
                self.assertEqual(code, 0, err)
                self.assertEqual(result["max_reviews"], 3)
                self.assertTrue(err.startswith("Warning: review_tier.max_reviews"), err)
                self.assertEqual(len(err.splitlines()), 1)

    def test_review_again_stops_at_the_cap(self):
        for number, expected in (("1", "yes"), ("2", "yes"), ("3", "no"), ("4", "no")):
            with self.subTest(round=number):
                code, result, err = self.run_with(steps(1, 1), "--round", number)
                self.assertEqual(code, 0, err)
                self.assertEqual(result["review_again"], expected)

    def test_review_again_stops_when_no_finding_is_fixed(self):
        cases = {
            "empty": "",
            "refuted only": "1. refuted -- no\n",
            "unclear only": "1. unclear -- why\n",
            "filed only": steps(1, 6),
        }
        for name, text in cases.items():
            with self.subTest(case=name):
                code, result, err = self.run_with(text, "--round", "1")
                self.assertEqual(code, 0, err)
                self.assertEqual(result["review_again"], "no")

    def test_review_again_is_no_without_round(self):
        code, result, err = self.run_with(steps(1, 1))
        self.assertEqual(code, 0, err)
        self.assertEqual(result["review_again"], "no")

    def test_a_round_below_one_is_a_usage_error(self):
        for number in ("0", "-2", "two"):
            with self.subTest(round=number):
                err = io.StringIO()
                argv = [str(self.write(steps(1, 1))), f"--round={number}"]
                with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as raised:
                    rf.main(argv)
                self.assertEqual(raised.exception.code, 2)
                self.assertIn("a whole number of 1 or more", err.getvalue())

    def test_a_config_that_cannot_be_read_is_refused(self):
        cases = {
            "missing": self.tmp / "absent.yaml",
            "a folder": self.tmp,
            "not yaml": self.config("review_tier: [unclosed\n"),
        }
        for name, path in cases.items():
            with self.subTest(case=name):
                code, out, err = self.run_main([str(self.write(steps(1, 1))), "--config", str(path)])
                self.assertEqual(code, 2, out)
                self.assertEqual(out, "")
                self.assertTrue(err.startswith("Error:"), err)


class TestRefusals(Base):
    def test_a_line_with_no_separator_is_refused(self):
        self.assertIn("line 1", self.refuse("1. src/a.py guard the case\n"))

    def test_a_line_with_no_number_is_refused(self):
        self.assertIn("line 2", self.refuse(steps(1, 1) + "src/a.py -- guard it\n"))

    def test_a_verdict_word_with_more_text_is_not_read_as_a_path(self):
        for word in ("unclear", "Refuted"):
            with self.subTest(word=word):
                self.assertIn("line 1", self.refuse(f"1. {word} whether it holds -- check it\n"))

    def test_a_step_that_names_no_file_is_refused(self):
        for subject in ("design", "refute", "**unclear**", "the loader", "unsure", "the read/write path"):
            with self.subTest(subject=subject):
                self.assertIn("does not name one file", self.refuse(f"1. {subject} -- check it\n"))

    def test_a_line_that_names_several_files_is_refused(self):
        subjects = (
            "a.py, b.py",
            "a.py & b.py",
            "`a.py`, `b.md:4`",
            "src/a.py and src/b.py",
            "src/a.py + src/b.py",
            "src/a.py src/b.py",
            "src/a.py -> src/b.py",
            "src/a.py, tests/Makefile",
            "src/a.py,src/b.py",
            "src/a.py:4 and src/a.py:9",
        )
        for subject in subjects:
            with self.subTest(subject=subject):
                self.assertIn("does not name one file", self.refuse(f"1. {subject} -- rename\n"))

    def test_not_applicable_is_not_read_as_a_path(self):
        for subject in ("n/a", "N/A", "n/a.", "n/a;", "(n/a)", "[n/a]", "**n/a**", '"n/a"', "'n/a'", "<n/a>", "{n/a}", "n/a!"):
            with self.subTest(subject=subject):
                self.assertIn("does not name one file", self.refuse(f"1. {subject} -- already handled\n"))

    def test_a_glob_or_a_folder_is_refused(self):
        for subject in ("src/*.py", "*.py", "**/*.md", "src/a?.py", "tests/", "src\\", "`docs/*.md`", "tests/:4"):
            with self.subTest(subject=subject):
                self.assertIn("does not name one file", self.refuse(f"1. {subject} -- update\n"))

    def test_the_refusal_names_every_character_backticks_allow(self):
        self.assertIn("a space, a comma or a semicolon", self.refuse("1. docs/a,b.md -- fix\n"))

    def test_a_quoted_path_that_starts_with_a_verdict_word_is_a_step(self):
        for subject in ("`unclear cases/notes.md`", "`refuted claims.md`"):
            with self.subTest(subject=subject):
                self.assertEqual(self.settle(f"1. {subject} -- fix\n")["fix"], [1])

    def test_a_verdict_word_in_backticks_is_still_a_verdict(self):
        self.assertEqual(self.settle("1. `unclear` -- why\n")["design"], [1])

    def test_each_form_of_a_file_name_is_a_step(self):
        subjects = (
            "a.py",
            "src/a.py:12",
            "a.py:12:5",
            "a.py:4,9",
            "a.py:4-9",
            "`src\\a.py`",
            "./Makefile",
            ".gitignore",
            "+page.svelte",
            "app/[id]/page.tsx",
            "`docs/my notes.md`",
            "`docs/black and white.md`:4-6",
            "`docs/a, b notes.md`",
        )
        for subject in subjects:
            with self.subTest(subject=subject):
                self.assertEqual(self.settle(f"1. {subject} -- check it\n")["fix"], [1])

    def test_the_verdict_word_is_read_in_any_case(self):
        result = self.settle("1. Unclear -- why\n2. REFUTED -- no\n")
        self.assertEqual(result["design"], [1])
        self.assertEqual(result["refuted"], [2])

    def test_a_refuted_number_with_a_step_is_refused(self):
        self.assertIn("finding 1", self.refuse(steps(1, 1) + "1. refuted -- no\n"))

    def test_a_refuted_number_that_is_also_unclear_is_refused(self):
        self.assertIn("finding 1", self.refuse("1. unclear -- why\n1. refuted -- no\n"))

    def test_a_missing_file_is_refused(self):
        code, _, err = self.run_main([str(self.tmp / "absent.txt")])
        self.assertEqual(code, 2)
        self.assertIn("absent.txt", err)

    def test_a_file_that_is_not_utf8_is_refused(self):
        path = self.tmp / "findings.txt"
        path.write_bytes(b"1. src/a.py -- caf\xe9\n")
        code, _, err = self.run_main([str(path)])
        self.assertEqual(code, 2, err)


class TestCommandLine(Base):
    def test_the_script_runs_and_leaves_no_bytecode(self):
        env = {k: v for k, v in os.environ.items() if k != "PYTHONDONTWRITEBYTECODE"}
        env["PYTHONPYCACHEPREFIX"] = str(self.tmp / "cache")
        proc = subprocess.run(
            [sys.executable, str(SCRIPT), str(self.write(steps(1, 1)))],
            capture_output=True,
            env=env,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn(b"fix: 1\n", proc.stdout)
        self.assertEqual(list((self.tmp / "cache").rglob("score_backlog*.pyc")), [])


if __name__ == "__main__":
    unittest.main()
