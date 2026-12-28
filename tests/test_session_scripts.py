#!/usr/bin/env python3
"""Tests for scripts/session_scripts.py, the read-only enumerator of session scripts.

Run from the project root:
    python -B -m pytest -q -c cloned-repos/planwise/pytest.ini cloned-repos/planwise/tests/test_session_scripts.py
"""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from simulated_error import locked_folder

sys.dont_write_bytecode = True
SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"
SCRIPT = SCRIPTS_DIR / "session_scripts.py"

ENTRY = "import argparse\n"
JSON_KEYS = {"scanned", "missing", "not_a_repo", "ignored", "auto_capture", "scripts"}
ROW_KEYS = {
    "path", "root", "lines", "bytes", "mtime", "first_line", "flags", "reusable_shaped", "attached",
}


class _TreeBase(unittest.TestCase):
    def setUp(self):
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.tmp = Path(holder.name).resolve()
        self.scratch = self.tmp / "scratch"
        self.scratch.mkdir()

    def write(self, path, content=ENTRY):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))
        return path

    def link(self, link, target):
        """A link to a folder: a junction on Windows, a symbolic link elsewhere."""
        link.parent.mkdir(parents=True, exist_ok=True)
        if os.name == "nt":
            import _winapi

            _winapi.CreateJunction(str(target), str(link))
            self.addCleanup(os.rmdir, link)
        else:
            link.symlink_to(target, target_is_directory=True)
        return link

    def run_cli(self, *args, script=SCRIPT, limit=60, **env):
        environment = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", **env)
        return subprocess.run(
            [sys.executable, "-B", str(script), *map(str, args)],
            cwd=self.tmp,
            env=environment,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=limit,
            check=False,
        )

    def run_json(self, *args, code=0, **env):
        result = self.run_cli(*args, "--json", **env)
        self.assertEqual(result.returncode, code, result.stderr)
        return json.loads(result.stdout)

    def paths(self, *args, **kwargs):
        return [row["path"] for row in self.run_json(*args, **kwargs)["scripts"]]

    def describe(self, name, content):
        """The one row of a scratch folder that holds only this file."""
        self.write(self.scratch / name, content)
        (row,) = self.run_json("--scratchpad", self.scratch)["scripts"]
        return row

    def flags_of(self, suffix, samples):
        """{sample: flags} from one run over a folder that holds one file for each sample."""
        folder = Path(tempfile.mkdtemp(dir=self.tmp))
        for number, sample in enumerate(samples):
            self.write(folder / f"{number:03d}{suffix}", sample)
        rows = self.run_json("--scratchpad", folder, "--ext", suffix)["scripts"]
        self.assertEqual(len(rows), len(samples))
        return {sample: row["flags"] for sample, row in zip(samples, rows, strict=True)}


class _RepoBase(_TreeBase):
    def setUp(self):
        super().setUp()
        self.repo = self.tmp / "repo"
        self.init_repo(self.repo)
        self.write(self.repo / "committed.py")
        self.write(self.repo / "Report.py", "# renamed by one test\n")
        self.git(self.repo, "add", "committed.py", "Report.py")
        self.git(
            self.repo, "-c", "user.name=t", "-c", "user.email=t@example.invalid",
            "-c", "commit.gpgsign=false", "commit", "-q", "--no-verify", "-m", "seed",
        )
        self.write(self.repo / "untracked.py")

    def git(self, folder, *args):
        subprocess.run(["git", "-C", str(folder), *args], check=True, capture_output=True, timeout=60)

    def init_repo(self, folder):
        folder.mkdir(parents=True)
        self.git(folder, "init", "-q")


class _ConfigBase(_TreeBase):
    def config(self, *lessons_lines):
        """A planwise tree whose `lessons:` block holds these lines."""
        self.lessons = self.tmp / "planwise" / "LessonsLearned"
        body = ["project:", "  name: demo", "  lessons_dir: LessonsLearned", "lessons:"]
        body += [f"  {line}" for line in lessons_lines]
        return self.write(self.tmp / "planwise" / "config.yaml", "\n".join(body) + "\n")

    def dirs_line(self, *entries):
        return "script_dirs: [" + ", ".join(f"'{entry}'" for entry in entries) + "]"


# flag -> (file name, content that raises this flag alone)
# suffixes, texts that take arguments, near misses
ARGUMENT_CASES = (
    (
        (".py", ".pyw"),
        [
            *(f"import {name}\n" for name in (
                "argparse", "optparse", "getopt", "click", "typer", "docopt", "fire",
            )),
            "from argparse import ArgumentParser\n",
            "from click.testing import CliRunner\n",
            "import os, argparse as ap\n",
            "import os as o, \\\n    typer\n",
            "try: import fire\nexcept ImportError: pass\n",
            "if x:\n    import docopt\n",
            "importlib.import_module('click')\n",
            "print(sys.argv)\n",
            "from sys import argv\n",
            "from sys import exit, argv as a\r\n",
            "from sys import (\n    exit,\n    argv,\n)\n",
        ],
        [
            "import clicker\n", "import click_helpers\n", "from my.click import x\n", "from ui import click\n",
            "from .click import x\n", "double_click()\n", "from sys import exit\nargv = 1\n", "sys.argvs\n",
            "IMPORT ARGPARSE\n", "process.argv\n", "$1 $args\n", "param (\n",
        ],
    ),
    (
        (".ps1", ".psm1"),
        [
            "param (\n", "Param (\n", "PARAM(\n", "# note\r\n\r\nparam (\r\n", "  param(\n", "echo $args\n",
            "echo $Args[0]\n",
        ],
        ["$param (\n", "# param (\n", "parameter (\n", "$argsList\n", "$1\n", "sys.argv\n"],
    ),
    (
        (".sh", ".bash", ".zsh"),
        [
            "f=$1\n", 'echo "$9"\n', "echo $@\n", "echo $*\n", "echo $#\n", "echo ${1}\n", "echo ${2:-x}\n",
            "echo ${@:2}\n", "echo ${*}\n", "echo ${#}\n", "echo ${10}\n", "while getopts ab o; do\n",
            "getopt -o a\n", "awk '{print $1}' f\n",
        ],
        [
            "echo ${#name}\n", "echo ${#name[@]}\n", "echo ${name[@]}\n", "echo $0 $? $$\n", "echo $name1\n",
            "getopt_long\n", "mygetopts\n", "GETOPTS\n", "$args\n", "sys.argv\n", "param (\n",
        ],
    ),
    (
        (".js", ".mjs", ".cjs", ".jsx", ".ts", ".mts", ".cts", ".tsx"),
        ["process.argv.slice(2)\n", "util.parseArgs({})\n", "Deno.args\n", "Bun.argv\n"],
        [
            "process.argv0\n", "process.env\n", "parseArgsFrom()\n", "Deno.argsList\n", "bun.argv\n", "sys.argv\n",
            "s.replace(r, '$1')\n", "param (\n",
        ],
    ),
)

FLAG_CASES = {
    "abs-path": ("a.sh", "cat /tmp/x\n"),
    "session-id": ("b.sh", "echo 01234567-89ab-cdef-0123-456789abcdef\n"),
    "bookkeeping-id": ("c.sh", "echo LL-001\n"),
    "argparse": ("d.py", ENTRY),
    "main-guard": ("e.py", 'if __name__ == "__main__":\n    pass\n'),
}


class TestFlags(_TreeBase):
    def test_each_fixture_raises_only_its_own_flag(self):
        for name, content in FLAG_CASES.values():
            self.write(self.scratch / name, content)
        rows = self.run_json("--scratchpad", self.scratch)["scripts"]
        self.assertEqual(
            {row["path"]: row["flags"] for row in rows},
            {f"scratch/{name}": [flag] for flag, (name, _) in FLAG_CASES.items()},
        )

    def test_every_form_of_each_pattern(self):
        forms = {
            "abs-path": ["C:\\x", "d:/x", "/Users/x", "/home/x"],
            "bookkeeping-id": ["BB-1", "BLI-1"],
            "main-guard": ["if __name__ == '__main__'"],
        }
        for flag, samples in forms.items():
            for sample in samples:
                with self.subTest(flag=flag, sample=sample):
                    self.assertEqual(self.describe("one.sh", sample + "\n")["flags"], [flag])

    def test_a_param_block_below_the_first_line_of_a_ps1_counts(self):
        row = self.describe("tool.ps1", "# Say hello\r\n\r\nparam (\r\n  [string]$Name\r\n)\r\n")
        self.assertEqual(row["flags"], ["argparse"])

    def test_the_argument_forms_of_each_language(self):
        for suffixes, forms, near_misses in ARGUMENT_CASES:
            for suffix in suffixes:
                with self.subTest(suffix=suffix):
                    self.assertEqual(self.flags_of(suffix, forms), {form: ["argparse"] for form in forms})
                    self.assertEqual(self.flags_of(suffix, near_misses), {text: [] for text in near_misses})

    def test_another_suffix_uses_every_set(self):
        forms = ["import argparse\n", "Param (\n", "echo $1\n", "process.argv\n"]
        self.assertEqual(self.flags_of(".rb", forms), {form: ["argparse"] for form in forms})
        near_misses = ["import clicker\n", "${#name}\n", "PROCESS.ARGV\n", "IMPORT ARGPARSE\n"]
        self.assertEqual(self.flags_of(".rb", near_misses), {text: [] for text in near_misses})

    def test_a_format_code_or_a_label_is_no_absolute_path(self):
        labels = [
            'print("row %d:\\n" % 1)\n', "print('%s:/x')\n", 'print("x:\\n")\n', 'print("a:\\n\\n")\n',
            "print(`b:\\t`)\n", "c:\\r\\n\r\n", "d:\\0",
        ]
        self.assertEqual(self.flags_of(".sh", labels), {text: [] for text in labels})
        paths = [
            "C:\\Users\n", "c:/x\n", '"C:\\\\Users"\n', '"C:\\new\\file"\n', '"C:\\temp"\n', "D:\\T\n", '"D:\\N"\n',
            '"C:\\"\n', '"a:\\nnext"\n', "%d /home/x\n",
        ]
        self.assertEqual(self.flags_of(".sh", paths), {text: ["abs-path"] for text in paths})

    def test_reusable_shaped_needs_an_entry_flag(self):
        self.assertTrue(self.describe("x.py", ENTRY)["reusable_shaped"])
        self.assertFalse(self.describe("x.py", "print(1)\n")["reusable_shaped"])

    def test_each_blocking_flag_clears_reusable_shaped(self):
        for flag in ("abs-path", "session-id", "bookkeeping-id"):
            with self.subTest(flag=flag):
                row = self.describe("x.py", ENTRY + FLAG_CASES[flag][1])
                self.assertEqual(set(row["flags"]), {"argparse", flag})
                self.assertFalse(row["reusable_shaped"])


class TestEncoding(_TreeBase):
    SCRIPT_TEXT = "# Caf\u00e9\r\nparam([string]$N)\r\n"

    def test_a_byte_order_mark_selects_the_encoding(self):
        for mark, encoding in (
            (b"\xef\xbb\xbf", "utf-8"), (b"\xff\xfe", "utf-16-le"), (b"\xfe\xff", "utf-16-be"), (b"", "utf-8"),
        ):
            with self.subTest(encoding=encoding, mark=mark):
                row = self.describe("a.ps1", mark + self.SCRIPT_TEXT.encode(encoding))
                self.assertEqual(
                    (row["first_line"], row["flags"], row["reusable_shaped"], row["lines"]),
                    ("# Caf\u00e9", ["argparse"], True, 2),
                )

    def test_a_mark_before_a_param_block_does_not_hide_it(self):
        self.assertEqual(self.describe("a.ps1", b"\xef\xbb\xbfparam([string]$N)\n")["flags"], ["argparse"])

    def test_a_file_in_no_known_encoding_is_named_and_keeps_its_row(self):
        contents = (
            self.SCRIPT_TEXT.encode("utf-16-le"), b"\xff\xfe\0\0" + self.SCRIPT_TEXT.encode("utf-32-le"),
            b"import argparse\n\0",
        )
        for content in contents:
            with self.subTest(content=content[:8]):
                path = self.write(self.scratch / "a.py", content)
                result = self.run_cli("--scratchpad", self.scratch, "--json")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(f"UNREADABLE: {path} (no known text encoding)\n", result.stderr)
                (row,) = json.loads(result.stdout)["scripts"]
                self.assertEqual((row["first_line"], row["flags"], row["bytes"]), ("", [], len(content)))


class TestLinks(_TreeBase):
    def test_a_link_out_of_the_folder_is_named_and_not_entered(self):
        self.write(self.tmp / "outside" / "in.py")
        self.write(self.scratch / "a.py")
        link = self.link(self.scratch / "deep" / "j", self.tmp / "outside")
        result = self.run_cli("--scratchpad", self.scratch)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"LINK NOT FOLLOWED: {link}\n", result.stderr)
        self.assertNotIn("in.py", result.stdout)
        self.assertIn("scratch/a.py", result.stdout)

    def test_links_back_up_do_not_hang_the_walk(self):
        self.write(self.scratch / "a.py")
        self.link(self.scratch / "one", self.scratch)
        self.link(self.scratch / "two", self.scratch)
        try:
            result = self.run_cli("--scratchpad", self.scratch, limit=20)
        except subprocess.TimeoutExpired:
            self.fail("the walk did not end in 20 s")
        self.assertEqual(result.stderr.count("LINK NOT FOLLOWED: "), 2, result.stderr)
        self.assertIn("Session scripts: 1 candidates", result.stdout)

    def test_a_link_to_a_file_is_listed(self):
        target = self.write(self.tmp / "outside" / "in.py")
        try:
            (self.scratch / "l.py").symlink_to(target)
        except OSError:  # Windows without the right to make a symbolic link
            return
        self.assertEqual(self.paths("--scratchpad", self.scratch), ["scratch/l.py"])


class TestPathPrefix(_TreeBase):
    def test_two_folders_of_one_name_get_parent_folders_until_they_differ(self):
        for parent in ("one/a", "two/a", "three/b"):
            self.write(self.tmp / parent / "pad" / "x.py")
        self.write(self.scratch / "x.py")
        roots = [self.tmp / parent / "pad" for parent in ("one/a", "two/a", "three/b")]
        self.assertEqual(
            self.paths("--scratchpad", *roots, self.scratch),
            ["one/a/pad/x.py", "two/a/pad/x.py", "b/pad/x.py", "scratch/x.py"],
        )
        self.assertEqual(self.paths("--scratchpad", roots[0], roots[0]), ["pad/x.py"])

    def test_a_longer_prefix_does_not_meet_a_subfolder_of_another_root(self):
        self.write(self.tmp / "p" / "a" / "x" / "y.py")
        self.write(self.tmp / "q" / "b" / "x" / "y.py")
        self.write(self.tmp / "r" / "a" / "x" / "y.py")
        paths = self.paths("--scratchpad", self.tmp / "p" / "a" / "x", self.tmp / "q" / "b" / "x", self.tmp / "r" / "a")
        self.assertEqual(paths, ["p/a/x/y.py", "b/x/y.py", "r/a/x/y.py"])


class TestScratchpad(_TreeBase):
    def test_a_timestamp_that_the_platform_cannot_convert_does_not_stop_the_list(self):
        self.write(self.scratch / "ok.py")
        for name, stamp in (("epoch.py", 0), ("before.py", -400 * 86400)):
            path = self.write(self.scratch / name)
            try:
                os.utime(path, (stamp, stamp))
            except OSError:  # the file system refuses the timestamp, so no script can carry it
                path.unlink()
        rows = {row["path"]: row["mtime"] for row in self.run_json("--scratchpad", self.scratch)["scripts"]}
        self.assertIn("scratch/ok.py", rows)
        self.assertIn("scratch/epoch.py", rows)
        for path, mtime in rows.items():
            with self.subTest(path=path):
                self.assertTrue(mtime is None or re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}", mtime), mtime)
        if None in rows.values():
            self.assertIn("| - | - |", self.run_cli("--scratchpad", self.scratch).stdout)

    def test_a_script_is_listed_and_a_text_file_is_not(self):
        self.write(self.scratch / "deep" / "Tool.PY")
        self.write(self.scratch / "notes.txt")
        self.assertEqual(self.paths("--scratchpad", self.scratch), ["scratch/deep/Tool.PY"])

    def test_an_absent_folder_exits_1_and_the_others_still_print(self):
        self.write(self.scratch / "a.py")
        gone = self.tmp / "gone"
        result = self.run_cli("--scratchpad", gone, "--scratchpad", self.scratch)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn(f"MISSING: {gone}\n", result.stdout)
        self.assertLess(result.stdout.index("MISSING:"), result.stdout.index("| # |"))
        self.assertIn("scratch/a.py", result.stdout)
        data = self.run_json("--scratchpad", gone, "--scratchpad", self.scratch, code=1)
        self.assertEqual((data["missing"], data["scanned"]), ([str(gone)], [str(self.scratch)]))

    def test_an_empty_folder_exits_0(self):
        result = self.run_cli("--scratchpad", self.scratch)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Session scripts: 0 candidates in 1 directories.", result.stdout)

    def test_ext_replaces_the_default_list(self):
        self.write(self.scratch / "a.ps1")
        self.write(self.scratch / "b.py")
        for value in (".ps1", "*.ps1", "PS1,"):
            with self.subTest(value=value):
                self.assertEqual(self.paths("--scratchpad", self.scratch, "--ext", value), ["scratch/a.ps1"])

    def test_an_ext_value_that_matches_no_file_exits_2(self):
        for value in (".test.js", ".py,*", "**/*.py", ","):
            with self.subTest(value=value):
                result = self.run_cli("--scratchpad", self.scratch, "--ext", value)
                self.assertEqual((result.returncode, result.stdout), (2, ""))

    def test_the_default_list_matches_the_config_default(self):
        code = (
            "import sys; sys.path.insert(0, sys.argv[1]); import config_loader, session_scripts as s; "
            "print(list(s.DEFAULT_EXTENSIONS) == config_loader.get_lessons_config({})['script_extensions'])"
        )
        result = subprocess.run(
            [sys.executable, "-B", "-c", code, str(SCRIPTS_DIR)],
            capture_output=True, text=True, timeout=60, check=False,
        )
        self.assertEqual(result.stdout.strip(), "True", result.stderr)

    def test_the_script_runs_without_config_loader_beside_it(self):
        alone = self.tmp / "alone" / SCRIPT.name
        alone.parent.mkdir()
        shutil.copyfile(SCRIPT, alone)
        self.write(self.scratch / "a.py")
        result = self.run_cli("--scratchpad", self.scratch, script=alone)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("scratch/a.py", result.stdout)
        self.assertNotIn("Auto capture", result.stdout)


class TestOutput(_TreeBase):
    def test_json_holds_the_documented_keys(self):
        self.write(self.scratch / "a.py", '"""\nCount things.\n"""\nimport argparse')
        data = self.run_json("--scratchpad", self.scratch)
        self.assertEqual(set(data), JSON_KEYS)
        self.assertIsNone(data["auto_capture"])
        (row,) = data["scripts"]
        self.assertEqual(set(row), ROW_KEYS)
        self.assertRegex(row.pop("mtime"), r"\A\d{4}-\d{2}-\d{2} \d{2}:\d{2}\Z")
        self.assertEqual(row, {
            "path": "scratch/a.py", "root": str(self.scratch), "lines": 4, "bytes": 37,
            "first_line": "Count things.", "flags": ["argparse"], "reusable_shaped": True, "attached": None,
        })

    def test_the_table_row(self):
        self.write(self.scratch / "a.sh", '#!/bin/sh\n# one | two\necho "$1"\n')
        lines = self.run_cli("--scratchpad", self.scratch).stdout.splitlines()
        self.assertEqual(
            lines[0],
            "| # | Path | Lines | Bytes | Modified | First line | Flags | Reusable-shaped | Attached |",
        )
        row = re.sub(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}", "WHEN", lines[2])
        self.assertEqual(row, r"| 1 | scratch/a.sh | 3 | 32 | WHEN | # one \| two | argparse | yes | - |")
        self.assertEqual(lines[3], "Session scripts: 1 candidates in 1 directories.")

    def test_line_counts(self):
        for content, expected in (("", 0), ("a", 1), ("a\n", 1), ("a\nb", 2), ("\n", 1)):
            with self.subTest(content=content):
                self.assertEqual(self.describe("a.sh", content)["lines"], expected)

    def test_first_line_sources(self):
        cases = (
            ("a.py", "#!/usr/bin/env python3\n# a comment\n'''Doc line.'''\n", "Doc line."),
            ("a.py", 'x = 1\n"""not a docstring"""\n# a comment\n', "# a comment"),
            ("a.py", '""""""\n', ""),
            ("a.py", "# " + "x" * 200 + "\n", "# " + "x" * 78),
            ("a.py", "\ufeff# after a mark\n", "# after a mark"),
        )
        for name, content, expected in cases:
            with self.subTest(content=content[:30]):
                self.assertEqual(self.describe(name, content)["first_line"], expected)

    def test_a_non_ascii_first_line_prints_on_a_narrow_console(self):
        self.write(self.scratch / "a.py", "# caf\u00e9 \u2192 \U0001f600\n")
        result = self.run_cli("--scratchpad", self.scratch, PYTHONIOENCODING="ascii", PYTHONUTF8="0")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("# caf? ? ?", result.stdout)
        raw = self.run_cli("--scratchpad", self.scratch, "--json").stdout
        self.assertTrue(raw.isascii())
        self.assertEqual(json.loads(raw)["scripts"][0]["first_line"], "# caf\u00e9 \u2192 \U0001f600")


class TestProjectRoot(_RepoBase):
    def test_only_the_untracked_file_of_this_repository_is_listed(self):
        nested = self.repo / "nested"
        self.init_repo(nested)
        self.write(nested / "inner.py")
        self.write(nested / "deep" / "inner.py")
        self.write(self.repo / "plain" / "other.py")
        self.write(self.repo / "notes.txt")
        self.assertEqual(
            self.paths("--project-root", self.repo), ["repo/plain/other.py", "repo/untracked.py"]
        )

    def test_a_nested_repository_that_git_cannot_open_is_left_out(self):
        # git lists the files behind a dangling `.git` link one by one.
        nested = self.repo / "nested"
        self.write(nested / ".git", "gitdir: ../gone\n")
        self.write(nested / "deep" / "inner.py")
        listed = subprocess.run(
            ["git", "-C", str(self.repo), "status", "--porcelain=v1", "--untracked-files=all"],
            capture_output=True, text=True, timeout=60, check=True,
        ).stdout
        self.assertIn("nested/deep/inner.py", listed)
        self.assertEqual(self.paths("--project-root", self.repo), ["repo/untracked.py"])

    def test_a_subfolder_resolves_against_the_toplevel(self):
        self.write(self.repo / "sub" / "inside.py")
        self.assertEqual(
            self.paths("--project-root", self.repo / "sub"), ["repo/sub/inside.py", "repo/untracked.py"]
        )

    def test_a_staged_rename_does_not_shift_the_entries(self):
        # The old name follows as a field of its own, and its R must not read as a status code.
        self.git(self.repo, "mv", "Report.py", "a_moved.py")
        self.assertEqual(self.paths("--project-root", self.repo), ["repo/untracked.py"])

    def test_a_newly_added_file_is_listed_and_a_deleted_one_is_named_nowhere(self):
        for name in ("staged.py", "intent.py", "gone.py"):
            self.write(self.repo / name)
        self.git(self.repo, "add", "staged.py", "gone.py")
        self.git(self.repo, "add", "-N", "intent.py")
        (self.repo / "gone.py").unlink()
        result = self.run_cli("--project-root", self.repo, "--json")
        self.assertEqual(
            [row["path"] for row in json.loads(result.stdout)["scripts"]],
            ["repo/intent.py", "repo/staged.py", "repo/untracked.py"],
        )
        self.assertNotIn("gone.py", result.stdout + result.stderr)
        self.assertEqual(result.stderr, "")

    def test_each_ignored_place_with_a_script_is_named_once(self):
        self.write(self.repo / ".gitignore", "pad/\n/one.py\n*.log\nnotes/\nnest/\n.gitignore\n")
        self.write(self.repo / "one.py")
        self.write(self.repo / "x.log")
        self.write(self.repo / "notes" / "n.txt")
        for name in ("a.py", "deep/b.py", "deep/c.py"):
            self.write(self.repo / "pad" / name)
        self.write(self.repo / "sub" / "pad" / "deep" / "d.py")
        self.init_repo(self.repo / "nest")
        self.write(self.repo / "nest" / "n.py")
        self.write(self.tmp / "outside" / "in.py")
        link = self.link(self.repo / "notes" / "j", self.tmp / "outside")
        expected = [str(self.repo / name) for name in ("nest", "one.py", "pad", "sub/pad")]
        # Two folders of one repository name each place once.
        result = self.run_cli("--project-root", self.repo, self.repo / "sub")
        self.assertEqual(result.returncode, 0, result.stderr)
        head = result.stdout[: result.stdout.index("| # |")].splitlines()
        self.assertEqual(head, [f"IGNORED: {place}" for place in expected])
        self.assertIn("Session scripts: 1 candidates", result.stdout)
        self.assertIn(f"LINK NOT FOLLOWED: {link}\n", result.stderr)
        data = self.run_json("--project-root", self.repo)
        self.assertEqual(data["ignored"], expected)
        self.assertEqual(self.run_json("--project-root", self.repo, "--ext", ".rb")["ignored"], [])

    def test_a_branch_name_inside_an_ignored_repository_is_no_script(self):
        self.write(self.repo / ".gitignore", "nest/\n")
        self.init_repo(self.repo / "nest")
        self.write(self.repo / "nest" / ".git" / "refs" / "heads" / "fix.py", "0\n")
        self.assertEqual(self.run_json("--project-root", self.repo)["ignored"], [])

    def test_a_folder_that_git_cannot_open_is_named(self):
        self.write(self.repo / "locked" / "hidden.py")
        with locked_folder(self.repo / "locked") as held:
            if not held:
                self.skipTest("no lock binds this user, so git warns about nothing")
            result = self.run_cli("--project-root", self.repo, LC_ALL="de_DE.UTF-8", LANGUAGE="de")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertRegex(result.stderr, r"(?m)^UNREADABLE: warning: could not open directory 'locked/'")
        self.assertIn("repo/untracked.py", result.stdout)

    def test_a_linked_folder_is_not_left_out_in_silence(self):
        self.write(self.tmp / "outside" / "in.py")
        link = self.link(self.repo / "lnk", self.tmp / "outside")
        result = self.run_cli("--project-root", self.repo)
        # git enters a junction and lists its files, and it names a symbolic link alone.
        self.assertTrue(
            "repo/lnk/in.py" in result.stdout or f"LINK NOT FOLLOWED: {link}\n" in result.stderr,
            result.stdout + result.stderr,
        )

    def test_a_new_file_that_resembles_a_deleted_one_is_listed(self):
        lines = [f"value_{number} = {number}\n" for number in range(20)]
        self.write(self.repo / "old.py", "".join(lines))
        self.git(self.repo, "add", "old.py")
        self.git(
            self.repo, "-c", "user.name=t", "-c", "user.email=t@example.invalid",
            "-c", "commit.gpgsign=false", "commit", "-q", "--no-verify", "-m", "more",
        )
        self.git(self.repo, "rm", "-q", "old.py")
        self.write(self.repo / "new.py", "".join([*lines[1:], "import argparse\n"]))
        self.git(self.repo, "add", "new.py")
        self.assertEqual(self.paths("--project-root", self.repo), ["repo/new.py", "repo/untracked.py"])

    def test_a_folder_outside_git_is_a_named_skip(self):
        plain = self.tmp / "plain"
        plain.mkdir()
        # The ceiling keeps git from finding a repository above the temporary folder.
        env = {"GIT_CEILING_DIRECTORIES": str(self.tmp)}
        result = self.run_cli("--project-root", plain, "--project-root", self.repo, **env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"NOT A GIT REPO: {plain}", result.stderr)
        self.assertNotIn("NOT A GIT REPO", result.stdout)
        self.assertIn("repo/untracked.py", result.stdout)
        data = self.run_json("--project-root", plain, **env)
        self.assertEqual((data["not_a_repo"], data["scanned"]), ([str(plain)], []))

    def test_a_script_that_both_routes_find_is_listed_once(self):
        self.write(self.repo / "tmp" / "both.py")
        self.assertEqual(
            self.paths("--scratchpad", self.repo / "tmp", "--project-root", self.repo),
            ["tmp/both.py", "repo/untracked.py"],
        )


class TestConfig(_ConfigBase):
    def test_script_dirs_auto_capture_and_attached(self):
        config = self.config("auto_capture_scripts: false", self.dirs_line(self.scratch.as_posix()))
        self.write(self.lessons / "LL-001-Kept.md", "lesson\n")
        kept = self.write(self.scratch / "kept.py", "import argparse  # a\n")
        self.write(self.scratch / "same_size.py", "import argparse  # b\n")
        stored = self.lessons / "Scripts" / "LL-001" / "renamed.py"
        self.write(stored, kept.read_bytes())
        result = self.run_cli("--config", config)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines()[0], "Auto capture: off")
        rows = {row["path"]: row["attached"] for row in self.run_json("--config", config)["scripts"]}
        self.assertEqual(rows, {"scratch/kept.py": "LL-001", "scratch/same_size.py": None})
        without = self.run_json("--scratchpad", self.scratch)["scripts"]
        self.assertEqual([row["attached"] for row in without], [None, None])

    def attached(self, config):
        return {row["path"]: row["attached"] for row in self.run_json("--config", config)["scripts"]}

    def test_attached_reads_crlf_as_lf(self):
        config = self.config(self.dirs_line(self.scratch.as_posix()))
        self.write(self.lessons / "LL-001-A.md", "lesson\n")
        self.write(self.lessons / "Scripts" / "LL-001" / "a.py", "import argparse\r\nx = 1\r\n")
        self.write(self.lessons / "Scripts" / "LL-001" / "b.py", "y = 1\ny = 2\n")
        self.write(self.scratch / "a.py", "import argparse\nx = 1\n")
        self.write(self.scratch / "b.py", "y = 1\r\ny = 2\n")
        self.write(self.scratch / "c.py", "import argparse\rx = 1\r")
        self.assertEqual(
            self.attached(config), {"scratch/a.py": "LL-001", "scratch/b.py": "LL-001", "scratch/c.py": None}
        )

    def test_attached_needs_a_lesson_file_with_that_id(self):
        config = self.config(self.dirs_line(self.scratch.as_posix()))
        for number, name in enumerate(("LL-003", "LL-004", "LL-5", "LL-006", "LL-007", "LL-008-old")):
            script = self.write(self.scratch / f"{number}.py", f"x = {number}\n")
            self.write(self.lessons / "Scripts" / name / "s.py", script.read_bytes())
        self.write(self.lessons / "Archive" / "LL-004-Archived.md", "lesson\n")
        self.write(self.lessons / "LL-005-Other-Width.md", "lesson\n")
        self.write(self.lessons / "LL-0061-Longer.md", "lesson\n")
        (self.lessons / "LL-007-Folder.md").mkdir()
        self.write(self.lessons / "LL-008-X.md", "lesson\n")
        self.assertEqual(self.attached(config), {
            "scratch/0.py": None, "scratch/1.py": "LL-004", "scratch/2.py": "LL-005",
            "scratch/3.py": None, "scratch/4.py": None, "scratch/5.py": None,
        })

    def test_the_walk_of_the_stored_scripts_follows_no_link(self):
        script = self.write(self.scratch / "a.py")
        self.write(self.tmp / "outside" / "LL-001" / "a.py", script.read_bytes())
        config = self.config(self.dirs_line(self.scratch.as_posix()))
        self.write(self.lessons / "LL-001-A.md", "lesson\n")
        self.write(self.lessons / "LL-002-B.md", "lesson\n")
        links = [
            self.link(self.lessons / "Scripts" / "LL-001", self.tmp / "outside" / "LL-001"),
            self.link(self.lessons / "Scripts" / "LL-002" / "deep", self.tmp / "outside" / "LL-001"),
        ]
        result = self.run_cli("--config", config, "--json")
        self.assertEqual([row["attached"] for row in json.loads(result.stdout)["scripts"]], [None])
        for link in links:
            self.assertIn(f"LINK NOT FOLLOWED: {link}\n", result.stderr)

    def test_a_suffix_may_carry_a_star_and_any_other_form_is_named(self):
        self.write(self.scratch / "a.py")
        self.write(self.scratch / "b.sh")
        folder = self.dirs_line(self.scratch.as_posix())
        result = self.run_cli("--config", self.config("script_extensions: ['*.py', '**/*.sh', 7, '']", folder))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("scratch/a.py", result.stdout)
        self.assertNotIn("scratch/b.sh", result.stdout)
        label = "NOT A SUFFIX in lessons.script_extensions: "
        self.assertEqual(
            [line for line in result.stderr.splitlines() if line.startswith(label)],
            [f"{label}**/*.sh", f"{label}7", f"{label}''"],
        )

    def test_a_list_without_a_usable_suffix_falls_back_to_the_default(self):
        self.write(self.scratch / "a.py")
        folder = self.dirs_line(self.scratch.as_posix())
        for value in ("[]", "[null]", "['*']", "['.']", "[7]"):
            with self.subTest(value=value):
                result = self.run_cli("--config", self.config(f"script_extensions: {value}", folder))
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("scratch/a.py", result.stdout)
                self.assertIn("lessons.script_extensions", result.stderr)

    def test_auto_capture_is_on_by_default(self):
        config = self.config("script_dirs: []")
        self.assertIn("Auto capture: on\n", self.run_cli("--config", config).stdout)
        self.assertIs(self.run_json("--config", config)["auto_capture"], True)

    def test_config_extensions_are_the_default_of_ext(self):
        config = self.config("script_extensions: ['.rb']", self.dirs_line(self.scratch.as_posix()))
        self.write(self.scratch / "a.rb")
        self.write(self.scratch / "b.py")
        self.assertEqual(self.paths("--config", config), ["scratch/a.rb"])
        self.assertEqual(self.paths("--config", config, "--ext", ".py"), ["scratch/b.py"])

    def test_a_relative_entry_starts_at_the_project_root(self):
        self.write(self.scratch / "a.py")
        config = self.config(self.dirs_line("scratch"))
        self.assertEqual(self.paths("--config", config), ["scratch/a.py"])

    def test_an_unreadable_config_is_refused(self):
        for name, content in (("absent.yaml", None), ("broken.yaml", "lessons: [\n")):
            with self.subTest(name=name):
                path = self.tmp / name
                if content is not None:
                    self.write(path, content)
                result = self.run_cli("--config", path, "--scratchpad", self.scratch)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("REFUSED: cannot read the config", result.stderr)
                self.assertNotIn("Traceback", result.stderr)


class TestSession(_ConfigBase):
    def setUp(self):
        super().setUp()
        self.entry = f"{self.scratch.as_posix()}/{{session}}"
        self.yaml = self.config(self.dirs_line(self.entry))
        self.write(self.scratch / "one" / "mine.py")
        self.write(self.scratch / "two" / "theirs.py")

    def test_the_name_selects_one_subfolder(self):
        self.assertEqual(self.paths("--config", self.yaml, "--session", "one"), ["one/mine.py"])

    def test_without_a_name_the_entry_is_a_named_skip(self):
        self.write(self.tmp / "other" / "seen.py")
        result = self.run_cli("--config", self.yaml, "--scratchpad", self.tmp / "other")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"NO SESSION: {self.entry}\n", result.stdout)
        self.assertLess(result.stdout.index("NO SESSION:"), result.stdout.index("| # |"))
        self.assertIn("other/seen.py", result.stdout)
        self.assertNotIn("mine.py", result.stdout)
        self.assertNotIn("theirs.py", result.stdout)

    def test_a_name_outside_the_pattern_exits_2(self):
        for name in ("one/deep", "one\\deep", "..", ".one", "-one", "", "one\n", "a b"):
            with self.subTest(name=name):
                result = self.run_cli("--config", self.yaml, f"--session={name}")
                self.assertEqual(result.returncode, 2, result.stdout)
                self.assertEqual(result.stdout, "")


class TestReadsOnly(_RepoBase, _ConfigBase):
    def snapshot(self):
        return {
            path.relative_to(self.tmp).as_posix(): path.read_bytes() if path.is_file() else None
            for path in self.tmp.rglob("*")
        }

    def test_the_scanned_tree_is_the_same_before_and_after(self):
        config = self.config(self.dirs_line(self.scratch.as_posix()))
        script = self.write(self.scratch / "a.py")
        self.write(self.lessons / "LL-001-A.md", "lesson\n")
        self.write(self.lessons / "Scripts" / "LL-001" / "a.py")
        # A stale stat entry makes a plain `git status` rewrite the index.
        os.utime(self.repo / "committed.py", (1_000_000_000, 1_000_000_000))
        before = self.snapshot()
        self.assertIn(script.relative_to(self.tmp).as_posix(), before)
        self.assertIn("repo/.git/index", before)
        result = self.run_cli("--config", config, "--project-root", self.repo)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("LL-001", result.stdout)
        self.assertIn("repo/untracked.py", result.stdout)
        self.assertEqual(self.snapshot(), before)

    def test_no_file_monitor_starts_in_the_repository(self):
        hook = self.write(self.tmp / "monitor.sh", f"#!/bin/sh\n: > '{self.repo.as_posix()}/.git/monitor-ran'\n")
        hook.chmod(0o755)
        values = [hook.as_posix()]
        # The daemon exists on some platforms only. The hook form covers the setting on the others.
        options = subprocess.run(
            ["git", "version", "--build-options"], capture_output=True, text=True, timeout=60, check=True
        ).stdout
        has_daemon = "feature: fsmonitor--daemon" in options
        if has_daemon:
            values.append("true")
        daemon = ["git", "-C", str(self.repo), "fsmonitor--daemon"]
        for value in values:
            with self.subTest(value=value):
                self.git(self.repo, "config", "core.fsmonitor", value)
                before = self.snapshot()
                try:
                    result = self.run_cli("--project-root", self.repo)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertIn("repo/untracked.py", result.stdout)
                    if has_daemon:
                        watching = subprocess.run([*daemon, "status"], capture_output=True, timeout=60, check=False)
                        self.assertNotEqual(watching.returncode, 0, "a daemon watches the repository")
                    self.assertEqual(sorted(self.snapshot()), sorted(before))
                    self.assertEqual(self.snapshot(), before)
                finally:
                    if has_daemon:
                        subprocess.run([*daemon, "stop"], capture_output=True, timeout=60, check=False)


if __name__ == "__main__":
    unittest.main()
