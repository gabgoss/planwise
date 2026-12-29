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
    "attached_changed",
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

    def rows_of(self, suffix, samples):
        """{sample: row} from one run over a folder that holds one file for each sample."""
        folder = Path(tempfile.mkdtemp(dir=self.tmp))
        for number, sample in enumerate(samples):
            self.write(folder / f"{number:03d}{suffix}", sample)
        rows = self.run_json("--scratchpad", folder, "--ext", suffix)["scripts"]
        self.assertEqual(len(rows), len(samples))
        return dict(zip(samples, rows, strict=True))

    def flags_of(self, suffix, samples):
        return {sample: row["flags"] for sample, row in self.rows_of(suffix, samples).items()}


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
    "secret": ("f.sh", "echo Bearer " + "a1" * 10 + "\n"),
    "argparse": ("d.py", ENTRY),
    "main-guard": ("e.py", 'if __name__ == "__main__":\n    pass\n'),
}

# Every sample value is built here, so this file holds no text that a secret scanner reports.
VALUE = "x7" * 4
LETTERS = "xy" * 4
PHRASE = "two words " + VALUE
KEY_LINE = "-----BEGIN {}PRIVATE " + "KEY-----"
TOKENS = (
    ("AK" + "IA", 16, "A1"), ("AS" + "IA", 16, "A1"),
    *((f"gh{letter}" + "_", 36, "a1") for letter in "pousr"),
    ("github" + "_pat_", 22, "a1"), ("gl" + "pat-", 20, "a1"), ("sk" + "-", 20, "a1"), ("AI" + "za", 35, "a1"),
    *((f"xox{letter}" + "-", 10, "a1") for letter in "abprs"),
    ("sk" + "_live_", 16, "a1"), ("sk" + "_test_", 16, "a1"), ("rk" + "_live_", 16, "a1"),
)
SECRET_WORDS = (
    "password", "passwd", "secret", "token", "api_key", "apikey", "access_key", "private_key", "credential",
    "passphrase", "pass", "pwd",
)
PLACEHOLDERS = (
    "$DB_VALUE1", "$env:DbValue1", "${DB_VALUE1}", "$(db_value1)", "{db_value1}", "<db-value1>", "%DB_VALUE1%",
)


def token(prefix, length, pair):
    return prefix + (pair * length)[:length]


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
        for flag in ("abs-path", "session-id", "bookkeeping-id", "secret"):
            with self.subTest(flag=flag):
                row = self.describe("x.py", ENTRY + FLAG_CASES[flag][1])
                self.assertEqual(set(row["flags"]), {"argparse", flag})
                self.assertFalse(row["reusable_shaped"])


class TestSecretFlag(_TreeBase):
    def check(self, suffix, secrets, others):
        self.assertEqual(self.flags_of(suffix, secrets), {text: ["secret"] for text in secrets})
        self.assertEqual(self.flags_of(suffix, others), {text: [] for text in others})

    def test_a_private_key(self):
        kinds = ("", "RSA ", "ENCRYPTED ", "OPENSSH ", "TWO WORDS ")
        self.check(
            ".py",
            [f"x = 1\n{KEY_LINE.format(kind)}\n" for kind in kinds],
            [KEY_LINE.replace("PRIVATE", "PUBLIC").format(""), KEY_LINE.format("rsa ")],
        )

    def test_a_known_token_prefix(self):
        secrets = [f"use {token(*parts)}\n" for parts in TOKENS]
        secrets.append("print('a\\n" + token("sk" + "-", 20, "a1") + "')\n")
        near_misses = [f"use {token(prefix, length - 1, pair)}\n" for prefix, length, pair in TOKENS]
        near_misses += ["ta" + token("sk" + ending, 30, "a1") + "\n" for ending in ("-", "_test_")]
        self.check(".py", secrets, near_misses)

    def test_a_named_literal(self):
        names = [
            *SECRET_WORDS, *(word.upper() for word in SECRET_WORDS), "api-key", "accessKey", "Private-Key",
            "my_token_2", "client-secret", "self.dbPassword",
            "DB_PASS", "db-pwd", "dbPass", "userPwd", "$env:PASS",
        ]
        secrets = [f'{name} = "{VALUE}"\n' for name in names]
        secrets += [
            f"password:'{VALUE}'\n", f'{{"token": "{VALUE}"}}\n', f"os.environ['TOKEN'] = '{VALUE}'\n",
            f'$Password="{VALUE}"\n', f"f(password=b'{VALUE}')\n", f"token = `{VALUE}`\n",
            f"def f(token: str | None = '{VALUE}'): pass\n", f'token = """{VALUE}"""\n',
            f'"{{\\"token\\": \\"{VALUE}\\"}}"\n', f'token = "a\\"{VALUE}"\n', f"token := '{VALUE}'\n",
            f"password = '{VALUE}$'\r\n", f"print('a\\npass: \"{VALUE}\"')\n",
            *(f'{name} = "{PHRASE}"\n' for name in ("password", "passwd", "passphrase", "DB_PASS", "pwd")),
        ]
        near_misses = [
            f'token = "{VALUE[:-1]}"\n', f'token = "{PHRASE}"\n', f'passport = "{VALUE}"\n',
            f"token = {VALUE}\n", f'print("{VALUE}")\n', f'token, "{VALUE}"\n',
            *(f'{name} = "{VALUE}"\n' for name in ("bypass", "COMPASS", "passes", "pass_count", "oldpwd")),
            f'password = "{PHRASE}\n"\n',
        ]
        self.check(".py", secrets, near_misses)

    def test_a_fallback_literal(self):
        self.check(
            ".py",
            [
                f'os.environ.get("TOKEN", "{VALUE}")\n', f"getenv('DB_PASS','{VALUE}')\n",
                f'get("api.token",\n    "{VALUE}")\n', f'get("password", "{PHRASE}")\n',
                f'["--token", "{VALUE}"]\n', f'"get(\\"TOKEN\\", \\"{VALUE}\\")"\n',
            ],
            [
                f'get("TOKEN", "{VALUE[:-1]}")\n', f'get("TOKEN", {VALUE})\n', f'get("NAME", "{VALUE}")\n',
                f'get("bypass", "{VALUE}")\n', f'get("TOKEN", "{PHRASE}")\n', f'get("a token", "{VALUE}")\n',
                f'get("TOKEN", get("{VALUE}"))\n',
            ],
        )

    def test_a_named_option(self):
        secrets = [
            f"run --token {VALUE}\n", f"run -Token  {VALUE}\r\n", f"run --db-password={VALUE}\n", f"run --pass {VALUE}\n",
            f'run --token "{LETTERS}"\n', f"run -ApiKey '{LETTERS}'\n", f"run --password '{PHRASE}'\n",
        ]
        near_misses = [
            f"run --token {LETTERS}\n", f"run --token {VALUE[:-1]}\n", f'run --token "{LETTERS[:-1]}"\n',
            f"run --bypass {VALUE}\n", f"run --name {VALUE}\n", f"run token {VALUE}\n", f'run --token "{PHRASE}"\n',
            "run --token (Get-Token1)\n", "run --token get_token1()\n",
        ]
        for suffix in (".sh", ".bash", ".zsh", ".ps1", ".psm1"):
            with self.subTest(suffix=suffix):
                self.check(suffix, secrets, near_misses)
        self.check(".py", [], secrets)

    def test_a_named_comment_value(self):
        secrets = [
            f"# token: {VALUE}\n", f"x = 1\r\n  // api_key = {VALUE}\r\n", f"#DB_PASS={VALUE}\n",
            f"# use the password: a&(b{VALUE}\n",
            f"x = 1  # token: {VALUE}\n", f"x = 1;\t// token: {VALUE}\n",
        ]
        near_misses = [
            f"# token: {LETTERS}\n", f"# token: {VALUE[:-1]}\n", f"# name: {VALUE}\n", f"# bypass: {VALUE}\n",
            f"# token {VALUE}\n", f"x = 1#token: {VALUE}\n", "# token: get_token1()\n",
        ]
        for suffix in (".py", ".js", ".ps1", ".sh"):
            with self.subTest(suffix=suffix):
                self.check(suffix, secrets, near_misses)

    def test_the_first_line_column_leaves_out_more_values(self):
        names = ("token", "DB_PASS", "passphrase")
        hidden = [f"# {name}{sign}{value}\n" for name in names for sign in ("=", ": ") for value in (LETTERS, VALUE)]
        hidden += [f"# {name}{value}\n" for name in names for value in ("=x", ": x7", " = 'x'", ': "x y"', ": (x)")]
        hidden += [f"# token: {value}x\n" for value in ("$DB_VALUE-", "${DB_VALUE}", "%DB_VALUE%")]
        hidden += [f"# see db://user:{VALUE[:3]}@host\n", f"# token: $ecret{VALUE}\n"]
        hidden += [f"# tool --token {VALUE}\n", f"# tool --password '{LETTERS} {LETTERS}'\n"]
        shown = [
            f"# bypass: {LETTERS}", f"# count each token {LETTERS}", "# token: get_token()", "# token == x", "# tokens: x",
            "# token-count: x", "# see db://user:$DB_VALUE@host", '# token: "$DB_VALUE"', "# token: $(get x)",
            "# tool --token TOKEN_NAME", "# tool --token-file path",
            *(f"# token: {value}" for value in PLACEHOLDERS),
        ]
        cases = {".ps1": hidden, ".py": hidden + [f'"""\nUse token={LETTERS}\n"""\n']}
        for suffix, leave_out in cases.items():
            with self.subTest(suffix=suffix):
                rows = self.rows_of(suffix, leave_out + shown)
                self.assertEqual(
                    {text: row["first_line"] for text, row in rows.items()},
                    {**dict.fromkeys(leave_out, ""), **{text: text for text in shown}},
                )
                self.assertEqual(rows[f"# token: {LETTERS}\n"]["flags"], [])  # the flag needs a digit

    def test_a_named_shell_value(self):
        secrets = [
            f"TOKEN={VALUE}\n", f"export DB_PASSWORD={VALUE}\n", f"A=1 api_key={VALUE} run\n",
            f"  local secret={VALUE}\r\n", f"PASS={VALUE}\n", f"DB_PWD={VALUE}\n",
        ]
        near_misses = [
            f"TOKEN={VALUE[:-1]}\n", f"NAME={VALUE}\n", f"TOKEN = {VALUE}\n", "TOKEN=`get_value`\n", "TOKEN=\n",
            f"COMPASS={VALUE}\n",
        ]
        for suffix in (".sh", ".bash", ".zsh"):
            with self.subTest(suffix=suffix):
                self.check(suffix, secrets, near_misses)
        self.check(".py", [], secrets)

    def test_a_url_with_a_password(self):
        self.check(
            ".py",
            [f"postgres://user:{VALUE}@host/db\n", f"get('https://user:{VALUE}@host')\n", f"redis://:{VALUE}@host\n"],
            ["https://user@host/x\n", "https://host:8080/a@b\n", "https://host/user:name@x\n", "a:b@c\n"],
        )

    def test_a_bearer_header(self):
        self.check(
            ".py",
            [f"Authorization: Bearer {VALUE * 3}\n", f"bearer  {VALUE}-._~+/={VALUE}\n"],
            [f"Bearer {'a' * 19}\n", f"Bearer: {VALUE * 3}\n", "the bearer of the token shall not pass\n"],
        )

    def test_a_placeholder_or_a_call_is_no_secret(self):
        texts = ["token = get_token()\n", "token = os.environ['MY_TOKEN_NAME']\n"]
        for value in PLACEHOLDERS:
            texts += [f'token = "{value}"\n', f"https://user:{value}@host\n", f"Bearer {value * 3}\n"]
            texts += [f'get("TOKEN", "{value}")\n', f"# token: {value}\n"]
        self.check(".py", [], texts)
        self.check(".sh", [], ["TOKEN=get_token()\n", "TOKEN=$(get_token)\n", *(f"TOKEN={v}\n" for v in PLACEHOLDERS)])
        options = [f"run --token {quote}{v}{quote}\n" for v in PLACEHOLDERS for quote in ("", '"')]
        for suffix in (".sh", ".ps1"):
            self.check(suffix, [], options)

    def test_a_value_with_more_than_a_placeholder_is_a_secret(self):
        parts = [f"$ecret{VALUE}", f"$DB_VALUE-{VALUE}", "$DB_VALUE$DB_VALUE"]
        for value in PLACEHOLDERS:
            parts += [f"{value}-x", f"x-{value}"]
        secrets = [f'token = "{part}"\n' for part in parts] + [f"db://user:{part}@host\n" for part in parts]
        secrets += [f'get("TOKEN", "{part}")\n' for part in parts]
        self.check(".py", secrets, [])
        options = [f'run --token "{part}"\n' for part in parts]
        self.check(".ps1", options, [])
        self.check(".sh", [*options, f"TOKEN=$ecret{VALUE}\n"], ['PASSWORD="$(get "$NAME" (x))"\n'])

    def test_a_secret_word_is_a_whole_part_of_a_name(self):
        ends = ("file", "path", "dir", "name", "count", "type", "prefix", "pattern", "re", "id")
        names = ["tokenizer", "tokens", "max_tokens", "TOKENS", "secretary", "monkey_api_keys", "tokenFile", "passwordId"]
        names += [f"token_{end}" for end in ends] + [f"API_KEY_{end.upper()}" for end in ends]
        others = [f'{name} = "{VALUE}"\n' for name in names]
        others += [f'get("{name}", "{VALUE}")\n' for name in names] + [f"# {name}: {VALUE}\n" for name in names]
        kept = ("DBPassword", "AWSSecretKey", "APIKey", "password1", "token_value", "file_token", "xApiKey", "accesskey")
        self.check(".py", [f'{name} = "{VALUE}"\n' for name in kept], others)
        self.check(".sh", [f"{name}={VALUE}\n" for name in kept], [f"{name}={VALUE}\n" for name in names])
        self.check(
            ".ps1", [f"run --{name} {VALUE}\n" for name in kept], [f"run --{name} {VALUE}\n" for name in names]
        )

    def test_a_comparison_is_no_assignment(self):
        signs = ("==", "===", "!=", "!==", "<=", ">=")
        others = [f'if token {sign} "{VALUE}":\n' for sign in signs] + [f'password{sign}"{VALUE}"\n' for sign in signs]
        others += [f"# token {sign} {VALUE}\n" for sign in signs]
        secrets = [f'token {sign} "{VALUE}"\n' for sign in ("=", ":", ":=", "=>", ": str =")]
        self.check(".py", secrets, others)

    def test_a_parenthesis_before_the_quoted_value(self):
        self.check(
            ".py",
            [f'token = ("{VALUE}")\n', f"token=( '{VALUE}')\n", f'password: ("{PHRASE}")\n', f'token = (\n  "{VALUE}"\n)\n'],
            [f'token = ("{VALUE[:-1]}")\n', f'token = get("{VALUE}")\n', 'token = ("$DB_VALUE")\n', f"token = ({VALUE})\n"],
        )

    def test_a_basic_header(self):
        self.check(
            ".py",
            [f"Authorization: Basic {part}\n" for part in ("Ab" * 6, "A1" * 6, "aB+/" * 4 + "==")],
            [f"Basic {part}\n" for part in ("Ab" * 5 + "A", "ab" * 6, "a1" * 6, "AB" * 6, "$DB_VALUE1234")]
            + [f"Basic: {'Ab' * 6}\n"],
        )

    def test_command_credentials(self):
        curl = "cu" + "rl"
        users = [
            f"-u name:{VALUE}", f"-u 'name:{VALUE[:4]}'", f'--user "name:{PHRASE}"', f"--user=name:{VALUE}",
            f"-s https://host -u name:{VALUE}", f"-s \\\n  -u name:{VALUE}", f'-u name:"{VALUE}"',
        ]
        others = [
            f"-u name:{VALUE[:3]}", "-u name", "-u name:$DB_VALUE", "-u 'name:${DB_VALUE}'", '-u "$NAME:$(get x)"',
            f"--user-agent name:{VALUE}", f"-H name:{VALUE}", f"-s\n-u name:{VALUE}",
        ]
        secrets = [f"{curl} {user}\n" for user in users]
        near_misses = [f"{curl} {user}\n" for user in others] + [f"run -u name:{VALUE}\n", f"my{curl} -u name:{VALUE}\n"]
        for suffix in (".sh", ".ps1", ".py"):
            with self.subTest(suffix=suffix):
                self.check(suffix, secrets, near_misses)
        self.check(".py", [f'["{curl}", "-u", "name:{VALUE}"]\n'], [f'["{curl}", "-u", name, "{VALUE}"]\n'])

    def test_a_secure_string(self):
        command = "ConvertTo-" + "SecureString"
        self.check(
            ".ps1",
            [
                f'{command} "{VALUE}" -AsPlainText\n', f"{command} -String '{VALUE[:4]}'\n",
                f'{command} -AsPlainText -Force "{PHRASE}"\n', f'{command.lower()} ("{VALUE}")\n',
            ],
            [
                f"{command} $value -AsPlainText\n", f'{command} "$env:DbValue"\n', f'{command} ""\n',
                f'ConvertFrom-SecureString "{VALUE}"\n', f'{command} (Read-Host "{VALUE}")\n',
            ],
        )

    def test_the_value_is_printed_nowhere(self):
        for name, content in (("a.sh", f"# TOKEN={VALUE}\n"), ("b.py", f'"""\npassword: "{VALUE}"\n"""\n')):
            self.write(self.scratch / name, content)
        for extra in ((), ("--json",)):
            result = self.run_cli("--scratchpad", self.scratch, *extra)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.count("secret"), 2, result.stdout)
            self.assertNotIn(VALUE, result.stdout + result.stderr)

    def test_a_placeholder_before_a_quote_or_an_operator_is_no_secret(self):
        self.check(".sh", [f"curl https://h -u name:{VALUE}; x\n", f'docker run -e "API_KEY={VALUE}" img\n'], [
            'docker run -e "API_KEY=$API_KEY" img\n', 'docker run -e "API_KEY=${API_KEY}" img\n',
            'echo "token=${TOKEN}" >> "$OUT"\n', 'bash -c "run --token $TOKEN1"\n',
            "R=$(curl https://h -u $USER:$PASS)\n", "curl https://h -u $USER:$PASS|jq .\n",
            "curl https://h -u $USER:$PASS; x\n", 'TOKEN="${TOKEN:-${OTHER_TOKEN}}"\n', "TOKEN=${TOKEN:-${OTHER_TOKEN}}\n",
        ])
        self.check(".ps1", [], ['iex "run --token $env:TOKEN1"\n'])
        self.check(".py", [], ["# set TOKEN=$TOKEN1, then run\n", "# (token: <your-token-1>)\n"])

    def test_a_curl_password_may_hold_an_operator(self):
        curl = "cu" + "rl"
        secrets, others = [], []
        for sign in ";&|()<>":
            word = f"x7{sign}{VALUE}"
            secrets += [f'{curl} -u name:"{word}"\n', f"{curl} --user=name:'{word}' https://h\n"]
            secrets += [f"{curl} -u name:x7\\{sign}{VALUE}\n", f'bash -c "{curl} -u name:\\"{word}\\""\n']
            others += [f'{curl} -u $USER:"$PASS"{sign} x\n', f"{curl} -u $USER:$PASS{sign}x\n"]
            secrets += [f'["{curl}", "-uname:{word}"]\n', f"{curl} '--user=name:{word}' https://h\n"]
            secrets += [f"TOKEN=${{USER1}}\\{sign}{VALUE}\n", f"run --token ${{USER1}}\\{sign}{VALUE}\n"]
            others += [f'{curl} "-u$USER:$PASS"{sign} x\n', f"run --token $TOKEN1\\{sign}\n"]
        self.check(".sh", secrets, others)

    def test_a_default_inside_a_nested_placeholder_is_a_secret(self):
        self.check(".sh", [f'TOKEN="${{TOKEN:-${{CI_TOKEN:-{VALUE}}}}}"\n', f"TOKEN=${{A:-${{B:-{VALUE}}}}}\n"], [])
        self.check(".py", [f'{{"a": {{"password": "${{x7{{{VALUE}"}}}}\n'], [])
        self.check(".sh", [f"TOKEN=${{A:-{VALUE}${{B}}}}\n", f'TOKEN="${{A:-${{B}}{VALUE}}}"\n'], ["TOKEN=${A=${B}}\n"])
        text = f"# token: ${{A:-${{B:-{VALUE}}}}}\n"
        self.assertEqual(self.rows_of(".sh", [text])[text]["first_line"], "")

    def test_punctuation_after_a_placeholder_counts_inside_quotes(self):
        self.check(".py", ["password = '$ECRETAB)]'\n", 'password = "{abcdef}}]"\n', "db://user:{abcdef}}]@host\n"], [])

    def test_an_open_bracket_alone_is_no_call(self):
        text = f"# password: Abc123({VALUE}\n"
        call = "# password: get_value(1)"
        rows = self.rows_of(".sh", [text, f"{call}\n"])
        self.assertEqual([rows[text]["first_line"], rows[f"{call}\n"]["first_line"]], ["", call])

    def test_a_long_line_does_not_hang_the_scan(self):
        parts = (
            "token", "a", "-", "token=", 'token="', "token='token=\"", 'token=\\"', "token: ", "://a:", "://a",
            "Bearer ", "sk" + "-", "A ", 'pass="', "pass='pass=\"", '"token",', '"token.', '"token", "', "--token ",
            "--token=", "--pass '", "token:token.", "# token=\n", "pass-", "sk" + "_test_", "token=$(", "token=\"$(",
            "token=${", "token=%", "token=(", "cu" + "rl -u ", "-u,", "cu" + "rl -u 'a:", "cu" + "rl -u a:'", "-u a:\\;", "cu" + "rl '-u", "'-ua:", " # token:", "Basic ", "Basic Aa/",
            "`", "aB", "ConvertTo-" + "SecureString ", "\\ntoken",
        )
        for number, part in enumerate(parts):
            self.write(self.scratch / f"{number}.sh", part * (300_000 // len(part)))
        for number, part in enumerate(("token=", "token: ", "token ", "pass", "#", "token:a.")):
            self.write(self.scratch / f"comment{number}.sh", "# " + part * (300_000 // len(part)))
        self.write(self.scratch / "key.sh", "-----BEGIN " + "A " * 150_000)
        self.write(self.scratch / "user.sh", "cu" + "rl " + "-u," * 100_000)
        self.write(self.scratch / "curl.sh", "cu" + "rl -u" + " " * 300_000 + "x")
        self.write(self.scratch / "nested.sh", "token=${" + "${a}" * 75_000)
        self.write(self.scratch / "gap.sh", "token" + " " * 300_000 + "=" + " " * 300_000)
        try:
            result = self.run_cli("--scratchpad", self.scratch, limit=50)
        except subprocess.TimeoutExpired:
            self.fail("the scan did not end in 50 s")
        self.assertIn(f"Session scripts: {len(list(self.scratch.iterdir()))} candidates", result.stdout)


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
            "attached_changed": False,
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


class TestCaptureRecord(_ConfigBase):
    """The lessons and their records come from the real `lesson_scripts.py`."""

    def setUp(self):
        super().setUp()
        self.yaml = self.config(self.dirs_line(self.scratch.as_posix()))
        self.script = self.write(self.scratch / "a.py", "import argparse  # one\n")

    def lesson_scripts(self, lesson, *args):
        result = self.run_cli(
            "--config", self.yaml, "--lesson", lesson, *args, script=SCRIPTS_DIR / "lesson_scripts.py"
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def capture(self, lesson, script):
        path = self.write(self.lessons / f"{lesson}-A.md", f"---\nid: {lesson}\ntitle: A\nstatus: captured\n---\n\nText.\n")
        self.lesson_scripts(lesson, "--attach", script)
        return path

    def attached(self):
        """{path: (lesson, changed)}, after a check that the table says the same."""
        rows = self.run_json("--config", self.yaml)["scripts"]
        cells = [
            line.split(" | ")[-1].removesuffix(" |")
            for line in self.run_cli("--config", self.yaml).stdout.splitlines() if line.startswith("| ")
        ][1:]
        expected = [f"{row['attached'] or '-'}{' (changed)' * row['attached_changed']}" for row in rows]
        self.assertEqual(cells, expected)
        return {row["path"]: (row["attached"], row["attached_changed"]) for row in rows}

    def test_an_edited_script_names_its_lesson_as_changed(self):
        self.write(self.scratch / "other.py", "import argparse  # other\n")
        self.capture("LL-001", self.script)
        other = ("scratch/other.py", (None, False))
        self.assertEqual(self.attached(), dict([("scratch/a.py", ("LL-001", False)), other]))
        self.write(self.script, "import argparse  # two\n")
        self.assertEqual(self.attached(), dict([("scratch/a.py", ("LL-001", True)), other]))
        self.assertIn("| LL-001 (changed) |", self.run_cli("--config", self.yaml).stdout)

    def test_the_newest_lesson_of_a_path_is_named(self):
        for number in range(1, 4):
            self.write(self.script, f"import argparse  # {number}\n")
            self.capture(f"LL-{number:03d}", self.script)
        self.write(self.script, "import argparse  # new\n")
        self.assertEqual(self.attached(), {"scratch/a.py": ("LL-003", True)})
        self.write(self.script, "import argparse  # 2\r\n")
        self.assertEqual(self.attached(), {"scratch/a.py": ("LL-002", False)})

    def test_equal_content_comes_before_an_equal_path(self):
        moved = self.write(self.scratch / "b.py", "import argparse  # b\n")
        self.capture("LL-001", self.script)
        self.capture("LL-002", moved)
        self.write(moved, self.script.read_bytes())
        self.assertEqual(self.attached(), {"scratch/a.py": ("LL-001", False), "scratch/b.py": ("LL-001", False)})

    def test_a_record_comes_before_a_stored_folder(self):
        self.write(self.lessons / "LL-001-Old.md", "lesson\n")
        self.write(self.lessons / "Scripts" / "LL-001" / "a.py", self.script.read_bytes())
        self.assertEqual(self.attached(), {"scratch/a.py": ("LL-001", False)})
        self.capture("LL-002", self.script)
        self.assertEqual(self.attached(), {"scratch/a.py": ("LL-002", False)})

    def test_a_detached_script_still_names_its_lesson(self):
        landed = self.write(self.scratch / "landed.py", "import argparse  # landed\n")
        self.capture("LL-001", self.script)
        path = self.capture("LL-002", landed)
        self.lesson_scripts("LL-001", "--detach", "--discard")
        path.write_bytes(path.read_bytes().replace(b"status: captured", b"status: applied"))
        self.lesson_scripts("LL-002", "--detach")
        (self.lessons / "Archive").mkdir()
        path.rename(self.lessons / "Archive" / path.name)
        self.assertEqual(list((self.lessons / "Scripts").glob("LL-*")), [])
        self.assertEqual(
            self.attached(), {"scratch/a.py": ("LL-001", False), "scratch/landed.py": ("LL-002", False)}
        )
        self.write(landed, "import argparse  # edited\n")
        self.assertEqual(self.attached()["scratch/landed.py"], ("LL-002", True))

    def test_a_lesson_that_cannot_be_read_is_named_and_the_others_count(self):
        self.capture("LL-002", self.script)
        broken = self.write(self.lessons / "LL-001-Broken.md", b"---\nid: LL-001\ntitle: \xff\n---\n")
        result = self.run_cli("--config", self.yaml)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, f"UNREADABLE: {broken}\n")
        self.assertEqual(self.attached(), {"scratch/a.py": ("LL-002", False)})

    def test_a_record_line_in_another_form_is_named(self):
        other = self.write(self.scratch / "b.py", "import argparse  # b\n")
        path = self.capture("LL-001", self.script)
        self.lesson_scripts("LL-001", "--attach", other)
        self.lesson_scripts("LL-001", "--detach", "--discard")
        self.assertEqual(self.run_cli("--config", self.yaml).stderr, "")
        path.write_bytes(path.read_bytes().replace(b" a.py", b" a.py # note"))
        self.assertEqual(self.run_cli("--config", self.yaml).stderr, f"BAD RECORD: {path}\n")
        self.assertEqual(self.attached(), {"scratch/a.py": (None, False), "scratch/b.py": ("LL-001", False)})

    def test_a_record_behind_a_damaged_fence_is_named(self):
        path = self.capture("LL-001", self.script)
        path.write_bytes(path.read_bytes().replace(b"\n---\n", b"\n--- \n"))
        self.assertEqual(self.run_cli("--config", self.yaml).stderr, f"BAD RECORD: {path}\n")

    def test_the_check_reports_each_record_that_the_listing_calls_bad(self):
        path = self.capture("LL-001", self.script)
        self.lesson_scripts("LL-001", "--detach", "--discard")
        good = path.read_bytes().replace(b"\r\n", b"\n")
        key, status, fence, bom = b"captured-scripts:", b"status: captured", b"\n---\n\nText.", b"\xef\xbb\xbf"
        record = good[good.index(key):good.index(fence)]
        item = record.split(b"- ")[1]
        single = good.replace(item, b"'" + item + b"'")
        none = good.replace(record + b"\n", b"")
        indented = good.replace(key, b"  " + key)
        bad = {
            "space before the colon": good.replace(key, b"captured-scripts :"),
            "double-quoted key": good.replace(key, b'"captured-scripts":'),
            "single-quoted key": good.replace(key, b"'captured-scripts':"),
            "indented key": indented,
            "key line lost": good.replace(key + b"\n", b""),
            "closing fence lost": good.replace(fence, b"\n\nText."),
            "closing fence lost, indented key": indented.replace(fence, b"\n\nText."),
            "byte order mark, indented key": bom + indented,
            "empty status, quoted key": good.replace(status, b"status:").replace(key, b'"captured-scripts":'),
            "comment behind an entry": good.replace(b" a.py", b" a.py # note"),
            "misspelled key": good.replace(key, b"captured-script:"),
            "misspelled key, single quotes": single.replace(key, b"captured-script:"),
            "quoted key, inline list": good.replace(record, b'"captured-scripts": [' + item + b"]"),
        }
        fine = {
            "no record": none,
            "no record, byte order mark": bom + none,
            "no record, empty status": none.replace(status, b"status:"),
            "no frontmatter": b"Text.\n",
        }
        self.assertNotIn(b"captured", none.replace(status, b""))
        for name, data in {"good record": good, **bad, **fine}.items():
            with self.subTest(name):
                self.assertEqual(data == good, name == "good record")
                path.write_bytes(data)
                listing = self.run_cli("--config", self.yaml)
                check = self.run_cli("--config", self.yaml, "--check", script=SCRIPTS_DIR / "lesson_scripts.py")
                lines = check.stdout.splitlines()
                if name in bad:
                    self.assertEqual(listing.stderr, f"BAD RECORD: {path}\n")
                    self.assertEqual((check.returncode, len(lines)), (1, 2), check.stdout)
                    self.assertIn("LL-001", lines[0])
                else:
                    self.assertEqual(listing.stderr, "")
                    self.assertEqual((check.returncode, len(lines)), (0, 1), check.stdout)

    def test_a_config_leaves_the_encoding_of_the_console(self):
        self.write(self.script, "# caf\u00e9 \u2192\n")
        gone = self.tmp / "gone-\u2192"
        self.lessons.mkdir()
        result = self.run_cli(
            "--config", self.yaml, "--scratchpad", gone, PYTHONIOENCODING="ascii", PYTHONUTF8="0"
        )
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("gone-?\n", result.stdout)
        self.assertIn("# caf? ?", result.stdout)
        self.assertEqual(result.stderr, "")

    def test_an_archive_that_cannot_be_listed_is_named(self):
        self.capture("LL-001", self.script)
        archive = self.write(self.lessons / "Archive", "no folder\n")
        self.assertEqual(self.run_cli("--config", self.yaml).stderr, f"UNREADABLE: {archive}\n")
        self.assertEqual(self.attached(), {"scratch/a.py": ("LL-001", False)})
        archive.unlink()
        archive.mkdir()
        with locked_folder(archive) as held:
            if held:
                self.assertEqual(self.run_cli("--config", self.yaml).stderr, f"UNREADABLE: {archive}\n")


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
