"""The rules of `run_writes.py`: which path a command that may write can name."""

import os
from pathlib import Path

import pytest
import run_copies
from run_commands import _forbidden, may_run
from run_samples import (
    guard,  # noqa: F401  -- the fixture runs for every test here
    write,
)
from test_run_commands import copies  # noqa: F401  -- the fixture of its hand-made copy


@pytest.fixture
def real(copies):  # noqa: F811
    """The copies, with a folder beside the project that holds a file. The file is there at the end."""
    held = copies.root.parent / "held"
    write(held, {"x": "kept"})
    copies.held = held.as_posix()
    yield copies
    assert (held / "x").read_text(encoding="utf-8") == "kept"


# `/abs` stands for a folder that exists on this machine, outside of every copy.
OUTSIDE = [
    "python -m pytest --basetemp=/abs/x", "python -m pytest --basetemp /abs/x tests", "pytest --cov-report=html:/abs/x", "awk '{print > \"/abs/x\"}' docs/a.md", "awk -v out=/abs/x '{print $1 > out}' docs/a.md",
    "awk '{printf(\"%s\", $1) >> \"../x\"}' docs/a.md", "git config --file /abs/x a.b c", "git config -f ../x a.b c", "git -c core.hooksPath=/abs/x commit -m x", "mktemp -p /abs", "mktemp /abs/XXXX", "coverage html -d /abs/x", "coverage html -d/abs/x",
    "ruff check --fix /abs/x", "ruff check --fix ../x", "perl -e 'unlink \"/abs/x\"'", "perl -ne 'unlink q(/abs/x)' docs/a.md", "perl -pi -e 's/a/b/' /abs/x", "python -c \"import os; os.system('rm -rf /abs/x')\"", "python -c \"import os; os.system('rm -rf ../x')\"",
    "node -e 'require(\"fs\").rmSync(\"/abs/x\")'", "python - <<'E'\nimport shutil\nshutil.rmtree('/abs/x')\nE", "python tools/free.py ../x", "python tools/free.py --row=~/../../../x", "sort -o /abs/x docs/a.md", "sort -o/abs/x docs/a.md",
    "sed -n 'w /abs/x' docs/a.md", "uniq docs/a.md /abs/x", "find docs -fprint /abs/x", "OUT=/abs/x python tools/free.py", "export OUT=/abs/x; python tools/free.py", "sed 's/a/b/w /abs/x' docs/a.md", 'python tools/free.py "$PWD/../x"', 'd=/abs; ruff check --fix "$d/x"', "python tools/free.py file:///abs/x",
    # an option behind a script holds no code
    "python tools/free.py -p /abs/x", "python tools/free.py -r /abs/x", "python tools/free.py -e /abs/x", "python tools/free.py -c /abs/x", "bash tools/run.sh -c /abs/x", "node tools/x.js -p /abs/x", "python -m package -e /abs/x",
    # each value of a variable
    'for d in /abs; do python tools/free.py -x "$d"; done', 'for d in docs /abs/x; do python tools/free.py "$d/y"; done', 'd=docs; d=/abs; python tools/free.py "$d"', 'd=/abs; e=$d/x; python tools/free.py --out=$e', 'd=docs; [ -d x ] && d=..; ruff check --fix ${d}/x',
    'for d in /abs; do e="$d/x"; python tools/free.py "$e"; done', 'for d in /abs/; do python tools/free.py "${d%/}/x"; done',
    # the program text of `sed` and `awk`
    "sed -n 'w/abs/x' docs/a.md", "sed -n 'W /abs/x' docs/a.md", "sed -n 'W/abs/x' docs/a.md", "sed -n '/a/w/abs/x' docs/a.md", "sed -n -e p -e '2w/abs/x' docs/a.md", "sed --expression='w/abs/x' docs/a.md", "sed 's/a/b/w/abs/x' docs/a.md", "sed 'w../x' docs/a.md",
    "awk '/\"/ {print > \"/abs/x\"}' docs/a.md", "awk '$1 ~ /a\"b/ {print > \"/abs/x\"}' docs/a.md", "awk '/[/\"]/ {print $1 > \"/abs/x\"}' docs/a.md",
    # an option that names a place, and code that can write
    "python tools/free.py --out /nowhere/x", "python tools/free.py --cache-dir=/nowhere/x", "python -c 'open(\"/abs/x\", \"w\")'", "python -c 'from pathlib import Path; Path(\"/abs/x\").write_text(\"\")'", "python -c 'import shutil; shutil.copy(\"docs/a.md\", \"/abs/x\")'", "node -e 'fs.writeFileSync(\"/abs/x\", \"\")'",
    "python tools/free.py /tmp/x", 'd=(docs /abs/x); python tools/free.py "${d[@]}"', 'R=$(git rev-parse --show-toplevel); python tools/free.py "$R/../x"', "perl -p -i -e 's/a/b/' /abs/x", "ruby -ne 'File.write(\"/abs/x\", $_)' docs/a.md", "python -m pytest --basetemp=/nowhere/x", "git config core.x /abs/x",
]
UNREAD = [
    'd=$(cat docs/a.md); python tools/free.py "$d"', 'd=$(python tools/free.py); ruff check --fix $d', 'while read -r d; do python tools/free.py "$d"; done < docs/a.md', 'for d in $(cat docs/a.md); do python tools/free.py --out $d; done', 'd=$(find .. -name x); python tools/free.py "$d"',
    'd=$(<docs/a.md); python tools/free.py "$d"', 'd=$(git ls-files | xargs cat); python tools/free.py "$d"', 'cat docs/a.md | while read -r d; do python tools/free.py "$d"; done',
]
STAYS = [
    "python -m pytest tests/test_a.py", "python -m pytest --basetemp=tmp tests", "pytest --cov-report=html:docs/x", "awk '{print > \"docs/x\"}' docs/a.md", "awk '{print \"a > /b\"}' /abs/x", "awk -F/ '$1 > 3 {print $2 > \"/dev/stderr\"}' docs/a.md",
    "git config --file docs/x a.b c", "git diff --stat", "git diff --no-index /abs/a docs/a.md", "git add ':/docs'", "git commit -m '/abs/x goes'", "cd docs && git -C .. status", "mktemp -p docs", "coverage html -d docs/html", "ruff check --fix docs", "ruff check .",
    "perl -ne 'print if /TODO/' docs/a.md", "perl -pi -e 's/a/b/' docs/a.md", "python tools/free.py --row 3", "python tools/free.py --out docs/x.json", "grep -c x /abs/x", "cat ../x", "diff /abs/x docs/a.md", "cp /abs/x docs/b.md", "sed -n '/TODO/p' /abs/x", "sed 's/ w / /' docs/a.md", "export PATH=/abs/bin:$PATH; ls",
    "sort -u /abs/x", "find /abs -name x", "python -c 'print(\"a/b\".split(\"/\"), 1/2)' && cd docs", "python tools/free.py https://example.invalid/x", "cd docs && python ../tools/free.py ../docs/a.md", 'python tools/free.py "$PWD/docs"',
    "for f in docs/*.md; do python tools/free.py $f; done", "python tools/free.py > /dev/null", "python tools/free.py --log /dev/null", "python tools/free.py --name 'a, b: c'",
    "python tools/free.py --pattern '/nowhere/v1'", "python tools/free.py --sep /", "git commit -qm '/abs/x y'", "git commit -am '../x y'", "python -c 'print(open(\"/abs/x\").read())'", "python -c 'import sys; sys.path.insert(0, \"/abs\")'", "python -c 'open(\"docs/x\", \"w\").write(\"/nowhere/x\")'",
    "sed -n '/w\\/abs/p' docs/a.md", "sed -n p /abs/w/x", "sed -n '/a/w docs/x' docs/a.md", "awk '/\"/ {print > \"docs/x\"}' docs/a.md", "awk '{print \"/a\" > \"docs/x\"}' docs/a.md", 'd=docs; d=tools; python tools/free.py "$d"', 'for d in /abs; do ls "$d"; done', 'd=$(cat docs/a.md); echo "$d"; test "$d" = x',
    'for d in $(ls docs); do python tools/free.py "docs/$d"; done', 'd=$(find docs -name "*.md" | head -1); python tools/free.py "$d"', 'd=$(date +%F); python tools/free.py --name "$d"', "python tools/free.py <<'E'\n/abs/x\nE", "ls docs/a.md | xargs python tools/free.py", 'R=$(git rev-parse --show-toplevel); python tools/free.py "$R/docs"', 'd=docs; export d; python tools/free.py "$d"', 'for f in a b; do python tools/free.py --out "docs/$f.json"; done',
]


@pytest.mark.parametrize("command", OUTSIDE)
def test_a_program_that_may_write_gets_no_path_outside(real, command):
    told = may_run(command.replace("/abs", real.held), {}, copies=real, config={})
    assert told, command
    assert "outside of every copy" in told


@pytest.mark.parametrize("command", UNREAD)
def test_a_variable_that_nobody_can_read_holds_a_program_that_may_write(real, command):
    assert "nobody can read the value of `$d`" in (may_run(command, {}, copies=real, config={}) or "")
    assert may_run(command.replace("python tools/free.py", "echo").replace("ruff check --fix", "echo"), {}, copies=real, config={}) is None


@pytest.mark.parametrize("command", STAYS)
def test_a_path_inside_and_a_path_that_is_only_read_run(real, command):
    assert may_run(command.replace("/abs", real.held), {}, copies=real, config={}) is None


def test_each_spelling_of_a_path_outside_is_seen_behind_an_option(copies):  # noqa: F811
    outside, inside = copies.root.parent / "other", copies.root / "docs"
    spelled = [(path.as_posix(), f"{path.as_posix()}/") for path in (outside, inside)]
    if os.name == "nt":
        spelled = [(*own, str(path), path.as_posix().lower(), f"/{path.drive[0].lower()}{path.as_posix()[2:]}") for own, path in zip(spelled, (outside, inside), strict=True)]
    for bad, good in zip(*spelled, strict=True):
        for form in ("python -m pytest --basetemp='{}'", "ruff check --fix '{}'", "python tools/free.py '{}'"):
            assert "outside of every copy" in _forbidden(form.format(bad), copies=copies, config={}), bad
            assert _forbidden(form.format(good), copies=copies, config={}) is None, good


def test_a_script_of_the_plugin_runs_by_its_full_path(copies):  # noqa: F811
    place = Path(run_copies.__file__).parent
    for name in ("byte_tally.py", "recovery_surfaces.py"):
        assert may_run(f"python '{(place / name).as_posix()}' docs/a.md", {}, copies=copies, config={}) is None


def test_a_file_of_the_plugin_is_an_input_and_no_output(copies):  # noqa: F811
    above = Path(run_copies.__file__).parents[1].as_posix()
    for rest in (f"'{above}/references/brief.md'", f"--config='{above}/config.yaml.template'", f"--root '{above}' docs/a.md"):
        assert may_run(f"python '{above}/scripts/byte_tally.py' {rest}", {}, copies=copies, config={}) is None, rest
    for rest in (f"--out '{above}/x.json'", f"--output='{above}/x.json'", f"-o '{above}/x.json'", f"> '{above}/x.json'"):
        assert "outside of every copy" in may_run(f"python tools/free.py {rest}", {}, copies=copies, config={}), rest
