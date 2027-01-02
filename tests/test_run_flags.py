"""The flags of a script call against those that the script knows.

The cases copy one small repository and start its scripts with `--help` only.
"""

from pathlib import Path

import pytest
import run_copies
from run_flags import _reads_help, arguments
from run_samples import (
    guard,  # noqa: F401  -- the fixture runs for every test here
    repository,
)

BENCH = """import argparse, pathlib
parser = argparse.ArgumentParser()
parser.add_argument("--row", type=int)
parser.add_argument("--report")
parser.add_argument("--name", required=True)
parser.add_argument("-v", action="store_true")
parser.add_argument("files", nargs="*")
parser.parse_args()
pathlib.Path("ran.txt").write_text("x")
"""
VERBS = """import argparse
parser = argparse.ArgumentParser()
parser.add_argument("--root")
verbs = parser.add_subparsers(dest="verb", required=True)
build = verbs.add_parser("build")
build.add_argument("--out", required=True)
verbs.add_parser("check").add_argument("--fast", action="store_true")
parser.parse_args()
"""
ONE_OF = """import argparse
parser = argparse.ArgumentParser()
group = parser.add_mutually_exclusive_group(required=True)
group.add_argument("--all", action="store_true")
group.add_argument("--one")
parser.parse_args()
"""
TWO_NAMES = """import argparse
parser = argparse.ArgumentParser()
parser.add_argument("-o", "--out", required=True)
parser.parse_args()
"""
SCRIPTS = {"tools/bench.py": BENCH, "tools/two.py": TWO_NAMES, "tools/verbs.py": VERBS, "tools/one_of.py": ONE_OF, "tools/exact.py": BENCH.replace("ArgumentParser()", "ArgumentParser(allow_abbrev=False)"),
           "tools/silent.py": "import pathlib\npathlib.Path('ran.txt').write_text('x')\n", "tools/broken.py": "import argparse\nraise SystemExit(3)\n",
           "tools/paid.py": "import argparse\nclient = Anthropic()\n", "tools/loose.py": BENCH.replace("parse_args", "parse_known_args"),
           "tools/rest.py": "import argparse\np = argparse.ArgumentParser()\np.add_argument('--root')\np.add_argument('command', nargs=argparse.REMAINDER)\np.parse_args()\n",
           "tools/run.sh": "#!/bin/sh\ncase \"$1\" in\n  -h|--help) echo 'usage: run.sh [--fast] --out FILE'; exit 0 ;;\nesac\ntouch ran.txt\n",
           # These do their work when they get `--help`, and only a comment or a text speaks of it.
           "tools/deploy.sh": "#!/bin/sh\n# usage: deploy.sh [--help] --out FILE\necho 'case --help) usage'\ntouch ran.txt\n",
           "tools/deploy.py": "# usage: deploy.py --help, by argparse\nimport pathlib\nprint('argparse --help')\npathlib.Path('ran.txt').write_text('x')\n",
           "tools/gone.py": BENCH.replace("import argparse, pathlib", "import argparse, pathlib, subprocess\ndef send():\n    subprocess.run(['gh', 'pr', 'list'])"),
           "tools/shared.py": "import argparse, requests\nfrom package import more\nparser = argparse.ArgumentParser()\nparser.add_argument('--row')\nmore(parser)\nparser.parse_args()\nrequests.get('x')\n",
           # The code of these parsers does not show all their flags, and each one calls `gh`, so none starts.
           **{f"tools/hidden_{name}.py": f"import argparse, subprocess\nsubprocess.run(['gh', 'pr'])\nparser = argparse.ArgumentParser()\nparser.add_argument('--row')\n{more}\nparser.parse_args()\n" for name, more in {
               "boolean": "parser.add_argument('--fast', action=argparse.BooleanOptionalAction)", "action": "parser.add_argument('--fast', action=Own)", "group": "group = parser.add_argument_group('x')\nmore(group)",
               "one_of": "more(parser.add_mutually_exclusive_group())", "attribute": "class A:\n    def go(self):\n        self.parser = argparse.ArgumentParser()\n        more(self.parser)", "verb": "verbs = parser.add_subparsers()\nmore(here=verbs.add_parser('x'))",
               "two": "other = argparse.ArgumentParser()\nother.add_argument('--fast')", "spread": "parser.add_argument('--fast', **more)"}.items()},
           "package/__init__.py": "", "package/__main__.py": BENCH, "my tools/bench.py": BENCH}


@pytest.fixture(scope="module")
def scripts(tmp_path_factory):
    repo = repository(tmp_path_factory.mktemp("scripts") / "project", SCRIPTS)
    with run_copies.open_copies([repo], root=repo) as made:
        yield made


WRONG_CALLS = [
    ("python tools/bench.py --rows 5 --name a", "--rows"), ("python tools/bench.py --row 5", "--name"), ("python tools/bench.py --name a --r 5", "--r"),
    ("python tools/bench.py --name a -x", "-x"), ("python tools/exact.py --nam a --name b", "--nam"), ("python -m package --name a --rows 5", "--rows"),
    ("cd tools && python bench.py --rows=5 --name a", "--rows"), ("python 'my tools/bench.py' --name a --rows 5", "--rows"), ("echo x | python tools/bench.py --rows 5 --name a", "--rows"),
    ("python tools/verbs.py build", "--out"), ("python tools/verbs.py build --fast --out x", "--fast"), ("python tools/verbs.py --fast check", "--fast"),
    ("python tools/one_of.py", "--all"), ("bash tools/run.sh --slow --out x", "--slow"), ("python tools/rest.py --fast x", "--fast"),
]


@pytest.mark.parametrize(("command", "flag"), WRONG_CALLS)
def test_a_wrong_or_missing_flag_is_refused_with_the_usage(scripts, command, flag):
    told = arguments(command, copies=scripts)
    assert len(told) == 1, told
    assert f"`{flag}`" in told[0]
    assert "usage:" in told[0].lower()
    assert not list(scripts.scratch.glob("tree/**/ran.txt"))


@pytest.mark.parametrize("command", [
    "python tools/bench.py --row 5 --name a", "python tools/bench.py --row=5 --nam a", "python tools/bench.py --name a -v -- --rows", "python tools/bench.py --name a x.md -5",
    "python tools/verbs.py --root . build --out x", "python tools/verbs.py check --fast", "python tools/one_of.py --one x", "bash tools/run.sh --fast --out x", "python tools/rest.py --root . ls --fast",
    "python tools/two.py --out x", "python tools/two.py --ou x", "python tools/two.py -o x", "python tools/two.py -ox",
    "python tools/bench.py --help", "python -m pytest --frobnicate", "git diff --frobnicate", "ls", "Grep pattern='--rows' path='tools'", 'python tools/bench.py --name "a b"'])
def test_a_call_that_the_script_accepts_passes(scripts, command):
    notes = []
    assert arguments(command, copies=scripts, notes=notes) == []
    assert notes == []


@pytest.mark.parametrize("command", ["python tools/bench.py $ARGS", 'python tools/bench.py "$@"', "ls | xargs python tools/bench.py", "python tools/bench.py $(cat flags.txt)"])
def test_a_flag_that_nobody_can_read_gives_a_note(scripts, command):
    notes = []
    assert arguments(command, copies=scripts, notes=notes) == []
    assert "--name" in notes[0]
    assert arguments(command.replace("bench.py", "bench.py --rows 5"), copies=scripts)


def test_the_value_of_a_flag_may_be_a_variable(scripts):
    assert "--name" in arguments("python tools/bench.py --row $N", copies=scripts)[0]


@pytest.mark.parametrize("script", ["silent.py", "broken.py", "paid.py", "deploy.py", "deploy.sh", "shared.py"])
def test_a_script_that_nobody_can_ask_gives_a_note_and_does_not_work(scripts, script):
    notes = []
    assert arguments(f"{'bash' if script.endswith('.sh') else 'python'} tools/{script} --rows 5", copies=scripts, notes=notes) == []
    assert len(notes) == 1
    assert f"tools/{script}" in notes[0]
    assert not list(scripts.scratch.glob("tree/**/ran.txt"))


def test_a_script_that_takes_any_flag_is_refused_for_a_missing_one_only(scripts):
    notes = []
    assert arguments("python tools/loose.py --rows 5 --name a", copies=scripts, notes=notes) == []
    assert "--rows" in notes[0]
    assert "--name" in arguments("python tools/loose.py", copies=scripts)[0]


def test_a_script_of_an_earlier_task_is_compared_with_its_signature(scripts):
    made = {"tools/new.py": "python tools/new.py --row N [--out FILE]", "./tools/code.py": ["parser.add_argument('--row', required=True)", 'parser.add_argument("-o", "--out")'],
            "tools/plain.py": "def build(row)"}
    for command, flag in (("python tools/new.py --rows 5 --row 1", "--rows"), ("python tools/new.py --out x", "--row"), ("python tools/code.py --out x", "--row"), ("python tools/code.py --row 1 --frob", "--frob")):
        told = arguments(command, copies=scripts, made=made)
        assert len(told) == 1
        assert f"`{flag}`" in told[0]
    notes = []
    assert arguments("python tools/new.py --row 5; python tools/code.py --row 1 -o x", copies=scripts, made=made, notes=notes) == []
    assert notes == []
    assert arguments("python tools/plain.py --row 5", copies=scripts, made=made, notes=notes) == []
    assert "tools/plain.py" in notes[0]


@pytest.fixture
def asked(monkeypatch):
    """The commands that `arguments` starts."""
    import run_programs
    seen, real = [], run_programs.run_one
    monkeypatch.setattr(run_programs, "run_one", lambda command, *args, **more: seen.append(command) or real(command, *args, **more))
    return seen


def test_the_code_of_a_parser_serves_when_the_command_never_runs(scripts, asked):
    told = arguments("python tools/gone.py --rows 5 --name a", copies=scripts)
    assert len(told) == 1
    assert "`--rows`" in told[0]
    assert "--name" in arguments("python tools/gone.py --row 5", copies=scripts)[0]
    assert arguments("python tools/gone.py --row 5 --nam a -v", copies=scripts) == []
    assert "--rows" in arguments("python tools/bench.py --rows 5 --name a && git push", copies=scripts)[0]
    assert asked == []


@pytest.mark.parametrize("name", [name for name in SCRIPTS if "hidden_" in name])
def test_a_parser_whose_code_hides_flags_gives_a_note(scripts, asked, name):
    notes = []
    assert arguments(f"python {name} --no-fast --rows 5", copies=scripts, notes=notes) == []
    assert (len(notes), asked) == (1, [])
    assert "nobody compared the flags" in notes[0]


def test_no_script_starts_when_the_caller_says_no(scripts, asked):
    scripts.cache.pop("helps", None)
    notes, calls = [], []
    command = "python tools/verbs.py check --fast"
    assert arguments(command, copies=scripts, notes=notes, allow=lambda: calls.append(1)) == []
    assert (asked, len(calls), len(notes)) == ([], 1, 1)
    assert "time" in notes[0]
    assert arguments(command, copies=scripts, notes=notes, allow=lambda: calls.append(1) or True) == []
    assert (len(asked), len(calls), len(notes)) == (2, 3, 1)  # the script and its verb
    scripts.cache.pop("helps", None)
    assert arguments(command, copies=scripts, notes=notes, allow=lambda: "its step publishes a page") == []
    assert (len(asked), len(notes)) == (2, 1)  # its parser could be read, so no note is needed


@pytest.mark.parametrize(("name", "code", "reads"), [
    ("a.py", "import click\n@click.command()\ndef go():\n    pass\n", True), ("a.py", "import typer\ntyper.run(print)\n", True), ("a.py", "from getopt import getopt\ngetopt([], 'h', ['help'])\n", True),
    ("a.py", "from argparse import ArgumentParser as Own\nOwn()\n", True), ("a.py", "import argparse\n# argparse.ArgumentParser()\nx = '--help'\n", False), ("a.py", "import sys\nprint('usage: --help', sys.argv)\n", False),
    ("a.sh", "while getopts 'hx:' o; do :; done\n", True), ("a.sh", "case $1 in\n  --fast|--help) echo x;;\nesac\n", True), ("a.sh", "case $1 in -h) exit;; esac\n", True), ("a.sh", "# case $1 in --help) x;; esac\nrm x\n", False),
    ("a.sh", "cat <<E\ncase x in --help) y;; esac\nE\n", False), ("a.sh", "echo 'usage: a.sh [--help]'\n", False), ("a.sh", "case $1 in --helper) x;; esac\n", False)])
def test_only_the_syntax_of_a_script_shows_that_it_reads_the_flag(name, code, reads):
    assert _reads_help(code, Path(name)) == reads
