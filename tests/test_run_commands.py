"""The rules of `run_commands.py`: which command may run in a copy, and what is wrong with one that may not.

The copies of the first part are folders that a fixture writes by hand, and no command starts there.
"""

import json
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
import run_commands
import run_copies
from install_check import default_config_dir
from run_commands import (
    _forbidden,
    judge,
    may_run,
    owes_minutes,
    syntax_only,
    unset_names,
)
from run_samples import (
    guard,  # noqa: F401  -- the fixture runs for every test here
    write,
)

FILES = {"docs/a.md": "# A\n", "tools/free.py": "print(1)\n", "tools/paid.py": "client = Anthropic()\n", "tools/run.sh": "echo hi\n",
         "tests/test_a.py": "def test_a():\n    pass\n", "package/__init__.py": "", "package/__main__.py": "print(2)\n"}
# Scripts that reach another machine, and scripts of the same form that do not.
REACHES = {"ask.sh": "if true; then\n  x=$(gh pr list)\nfi\n", "load.sh": "set -e\ncurl -s https://example.invalid | cat\n", "browser.sh": "npx --no-install playwright install\n", "send.sh": "git add -A\ngit push origin main\n",
           "run.py": "import subprocess\nsubprocess.run(['gh', 'pr', 'list'], check=True)\n", "named.py": "import subprocess as sp\ncmd = ['git', 'push']\nsp.check_call(cmd)\n",
           "helper.py": "import subprocess\ndef sh(*words):\n    subprocess.run(words)\nsh('curl', 'x')\n", "git.py": "import subprocess\ndef git(where, *words):\n    return subprocess.run(['git', '-C', where, *words])\ndef send(where):\n    git(where, 'push', 'origin')\n", "system.py": "from os import system\nsystem('git -C x fetch')\n",
           "open.py": "from urllib.request import urlopen\nurlopen('https://example.invalid')\n", "web.py": "import requests\nrequests.post('https://example.invalid', json={})\n"}
KEEPS = {"ask.sh": "# gh pr list\necho 'curl is absent'\ngit status\n", "text.sh": "cat <<E\ncurl x\nE\ngrep -c gh docs/a.md\n",
         "run.py": "import subprocess\nsubprocess.run(['git', 'diff', '--stat'], check=True)\nprint('gh pr list')\n", "git.py": "import subprocess\ndef git(*words):\n    return subprocess.run(['git', *words])\ngit('log', '--grep', 'push')\n", "word.py": "requests = {}\nrequests.get('x')\n# urlopen('x')\n",
         "uses.py": "import package\nhelp = 'run git push by hand'\n"}
FILES.update({f"reaches/{name}": text for name, text in REACHES.items()} | {f"keeps/{name}": text for name, text in KEEPS.items()})
GATES = {"repos": [{"path": ".", "gates": [{"command": "python -m frobnicate check ."}, {"command": "make lint"}], "paid": ["python tools/bench.py --live"]}]}


@pytest.fixture
def copies(tmp_path, monkeypatch):
    """A project with its hand-made copy. Only git may start, and `bash -n` through `_start`."""
    real, top = Path(os.path.realpath(tmp_path)) / "project", Path(os.path.realpath(tmp_path)) / "scratch"
    write(real, FILES)
    (real / ".git").mkdir()
    write(top / "tree/project", FILES)
    made = run_copies.Copies(real, top)
    made.home.mkdir()
    made.temp.mkdir()
    made[real] = top / "tree/project"
    monkeypatch.setattr(run_copies, "_MADE", {top})
    popen = subprocess.Popen

    def start(words, *args, **more):
        assert Path(str(words[0])).stem.lower() == "git" or list(words[1:]) == ["-n"], f"a test started {words}"
        return popen(words, *args, **more)

    monkeypatch.setattr(subprocess, "Popen", start)
    return made


NEVER = [
    ('claude -p "grade x"', "paid"), ('claude "grade x"', "paid"), ("echo x | claude --print", "paid"), ("python tools/paid.py", "paid"),
    ("bash -c 'claude -p x'", "paid"), ("python tools/bench.py --live", "paid"), ("python -c 'OpenAI()'", "paid"),
    ("git push", "remote"), ("git fetch origin", "remote"), ("git -C docs pull", "remote"), ("git remote update", "remote"), ("git remote add origin x", "remote"),
    ("git -c alias.x=push x", "alias"), ("git submodule foreach ls", "command of its own"),
    ("gh pr list", "another machine"), ("curl https://example.invalid", "another machine"), ("ls && wget x", "another machine"), ("cat < /dev/tcp/example.invalid/80", "another machine"),
    ("python -c 'import subprocess; subprocess.run([\"gh\", \"pr\"])'", "another machine"),
    ("pip install x", "package"), ("python -m pip install x", "package"), ("npm ci", "package"), ("npx tsc", "installs"), ("uv run pytest", "installs"),
    ("sudo ls", "another user"), ("echo ls | bash", "pipe or a file"), ("bash < tools/run.sh", "pipe or a file"), ("echo 'x", "stays open"), ("kill 1", "process"),
    ("echo x > ../out.txt", "outside of every copy"), ("echo x > ~/../../out.txt", "outside of every copy"), ("cp docs/a.md ../../b.md", "outside of every copy"),
    ("rm docs/../../a.md", "outside of every copy"), ("touch ../x", "outside of every copy"), ("sed -i s/a/b/ ../x.md", "outside of every copy"),
    ("cd .. && touch x", "outside of every copy"), ("git init ../other", "outside of every copy"), ("git worktree add ../other", "outside of every copy"),
    ("git --git-dir=../other/.git add -A", "no copy"), ("git -C .. add -A", "no copy"), ("GIT_DIR=../other/.git git add -A", "outside of every copy"),
    ("HOME=.. python tools/free.py", "outside of every copy"), ("ln -s .. docs/up", "outside of every copy"), ("chmod 600 ../x", "outside of every copy"),
    ("python tools/free.py --out ../x.json", "outside of every copy"), ("python -c 'open(\"../x\", \"w\")'", "outside of every copy"),
    ("cd .. && python x.py", "no copy"), ('rm "$WHO/x"', "nobody can read"), ("f=a; f=b; rm $f", "nobody can read"), ('cd "$(ls)" && touch x', "nobody can read"),
    ("", "no command"), (None, "no command"),
]


@pytest.mark.parametrize(("command", "why"), NEVER)
def test_a_command_that_never_runs(copies, command, why):
    assert why in _forbidden(command, copies=copies, config=GATES)
    assert why in may_run(command, {}, copies=copies, config=GATES)


def test_a_full_path_outside_the_copy_is_refused_in_each_spelling(copies):
    outside = copies.root.parent / "other.txt"
    spelled = [outside.as_posix(), f"{copies.root.as_posix()}/../other.txt"]
    if os.name == "nt":
        spelled += [str(outside), f"/{outside.drive[0].lower()}{outside.as_posix()[2:]}"]
    for path in spelled:
        assert "outside of every copy" in _forbidden(f"echo x > '{path}'", copies=copies, config={})
    for path in [(copies.root / "docs/new.md").as_posix(), (copies.scratch / "tmp/x").as_posix()]:
        assert _forbidden(f"echo x > '{path}'", copies=copies, config={}) is None


def _start_of(name):
    return f"{'python' if name.endswith('.py') else 'bash'} {name}"


@pytest.mark.parametrize("name", REACHES)
def test_a_script_that_reaches_another_machine_does_not_run(copies, name):
    for command in (_start_of(f"reaches/{name}"), f"cd reaches && {_start_of(name)} --row 3", f"{_start_of((copies.root / 'reaches' / name).as_posix())}"):
        assert "another machine" in may_run(command, {}, copies=copies, config={}), command


@pytest.mark.parametrize("name", KEEPS)
def test_a_script_that_only_speaks_of_the_network_runs(copies, name):
    assert may_run(_start_of(f"keeps/{name}"), {}, copies=copies, config={}) is None


@pytest.mark.parametrize("line", ["bash tools/inner.sh", "./tools/inner.sh --row 3", '"$(dirname "$0")/inner.sh"', '. "$HERE/inner.sh"', "x=$(sh inner.sh)", "bash tools/middle.sh", "python tools/inner.py"])
def test_a_script_behind_a_shell_script_does_not_reach_another_machine(copies, line):
    write(copies.root, {"tools/nest.sh": f"set -e\n{line}\n", "tools/middle.sh": "bash tools/nest.sh; bash tools/inner.sh\n", "tools/inner.sh": REACHES["load.sh"], "tools/inner.py": REACHES["open.py"]})
    assert "another machine" in may_run("bash tools/nest.sh", {}, copies=copies, config={})
    write(copies.root, {"tools/inner.sh": KEEPS["ask.sh"], "tools/inner.py": KEEPS["run.py"]})
    assert may_run("bash tools/nest.sh", {}, copies=copies, config={}) is None


def test_a_test_behind_a_shell_script_may_speak_of_the_network(copies):
    write(copies.root, {"tests/test_net.py": REACHES["open.py"], "tools/nest.sh": "python -m pytest tests/test_net.py\n"})
    assert may_run("bash tools/nest.sh", {}, copies=copies, config={}) is None


def test_the_scripts_behind_a_test_run_and_a_changed_copy(copies):
    write(copies.root, {"tests/test_net.py": REACHES["open.py"]})
    assert may_run("python -m pytest tests/test_net.py", {}, copies=copies, config={}) is None
    assert "another machine" in may_run("python -c 'from urllib.request import urlopen; urlopen(\"https://example.invalid\")'", {}, copies=copies, config={})
    write(copies[copies.root], {"keeps/ask.sh": REACHES["ask.sh"]})  # an earlier command of the plan
    assert "another machine" in _forbidden("bash keeps/ask.sh", copies=copies, config={})


GATED = {"repos": [{"path": ".", "gates": [{"command": command} for command in ("npm run lint", "make -C docs check", "cargo test", "python -m twine check dist", "tool --strict")]}]}


@pytest.mark.parametrize(("command", "runs"), [
    ("npm run lint", True), ("npm run lint -- --fix", True), ("npm publish", False), ("npm run publish", False), ("npm run build", False), ("npm run deploy:prod", False), ("npm", False),
    ("make check", True), ("make -s check", True), ("make -C docs check", True), ("make docs", False), ("make check deploy", False), ("make", False), ("cargo test rows", True), ("cargo publish", False),
    ("python -m twine check docs", True), ("python -m twine upload docs", False), ("twine upload docs", False), ("tool docs", True), ("tool release", False), ("tool --strict push", False)])
def test_a_gate_admits_its_own_subcommand_only(copies, command, runs):
    told = may_run(command, {}, copies=copies, config=GATED)
    assert (told is None) == runs, told
    assert runs or "no gate in `repos` names" in told


DEEP = {"repos": [{"path": ".", "gates": [{"command": command} for command in ("aws s3 ls s3://rows", "docker image ls", "docker compose -f x.yml config", "dotnet test", "gradle test", "just test")]}]}


@pytest.mark.parametrize(("command", "runs"), [
    ("aws s3 ls", True), ("aws s3 ls s3://other --recursive", True), ("aws s3 rm s3://rows", False), ("aws s3 --recursive rm s3://rows", False), ("aws ec2 ls", False), ("aws s3", False), ("docker image ls -a", True), ("docker image prune", False),
    ("docker compose config", True), ("docker compose down", False), ("dotnet test -c Release", True), ("dotnet publish -c Release", False), ("dotnet nuget push", False), ("gradle test --tests x", True), ("gradle test -x lint", True),
    ("gradle test publish", False), ("gradle -x lint publish", False), ("just test rows", True), ("just deploy", False), ("just rows test", False)])
def test_a_gate_admits_as_many_words_as_it_types(copies, command, runs):
    told = may_run(command, {}, copies=copies, config=DEEP)
    assert (told is None) == runs, told
    assert runs or "no gate in `repos` names" in told


def test_a_gate_that_publishes_admits_that_word(copies):
    config = {"repos": [{"path": ".", "gates": [{"command": "make release-notes"}]}]}
    assert may_run("make release-notes", {}, copies=copies, config=config) is None
    assert may_run("make release", {}, copies=copies, config=config)


RUNS = [
    "grep -c A docs/a.md", "cat docs/a.md | sort | uniq -c | wc -l", "git status --porcelain", "git log --oneline -3", "git add -A && git commit -m x", "git remote -v",
    "python tools/free.py", "python -c 'print(1)'", "python - <<'E'\nprint(\"it's\")\nE", "bash tools/run.sh", "./tools/run.sh", "python -m package", "python -m json.tool x.json",
    "python -m pytest tests/test_a.py", "pytest -q", "python -m frobnicate check docs", "frobnicate docs", "make lint", "cd docs && touch b.md", "echo x > docs/new.md",
    'f=$(mktemp); echo x > "$f"', 'd=$(mktemp -d) && cp docs/a.md "$d/b.md"', 'echo x > "$TMPDIR/x"', "echo x > ~/x", "echo x 2>/dev/null", "rm docs/*.md",
    "for f in a b; do echo $f; done", "if [ -f docs/a.md ]; then echo y; fi", "go() { ls; }; go", "test -f docs/a.md || exit 3", "find . -name '*.md' -exec wc -l {} +",
    "Grep pattern='claude -p \"x\"' path='docs'", "Glob pattern='**/*.md'",
]


@pytest.mark.parametrize("command", RUNS)
def test_a_command_that_runs(copies, command):
    assert may_run(command, {}, copies=copies, config=GATES) is None


# Harmless commands that authors of plans type. Each one runs, so no rule may refuse a form of this table. `{plugin}` is the folder of the plugin.
COMMON_GATES = {"repos": [{"path": ".", "gates": [{"command": command} for command in (
    "ruff check .", "npm run lint", "dotnet test", "gradle test", "make lint", "cargo test", "docker compose config", "just test", "aws s3 ls", "npx --no-install eslint docs", "mypy tools", "go test ./...", "terraform -chdir=infra validate", "mvn -B test")]}]}
COMMON = [
    "python -m pytest", "python -m pytest -q tests/test_a.py", "python -m pytest tests/test_a.py::test_a -x", "python -m pytest -k 'a and not b' tests", "python -m pytest -q -c pytest.ini tests", "pytest -n 5 --tb=short -rfE tests",
    "python -B -m pytest -q tests 2>&1 | tail -5", "set -o pipefail; python -m pytest -q tests | grep -E '^[0-9]+ passed'", "python -m unittest tests.test_a", "coverage run -m pytest tests && coverage report",
    "python tools/free.py", "python tools/free.py --row 3 --name 'a b'", "python tools/free.py --out docs/out.json --format=json", "python tools/free.py -p 3 -r docs -e x -c y", "python tools/free.py --sep /", "python tools/free.py --sep=/ docs/a.md",
    "python tools/free.py --pattern '/api/v1'", "python tools/free.py --pattern='^/api/v1/rows$' docs", "python tools/free.py --url http://localhost:8000/api", "python tools/free.py --message 'see ../docs, or /planwise run'", "python -B -X utf8 tools/free.py docs/*.md",
    "python '{plugin}/scripts/lint_markdown.py' '{plugin}/references/brief.md'", "python -B '{plugin}/scripts/measure_files.py' docs/a.md --config '{plugin}/config.yaml.template'", "bash tools/run.sh --fast docs",
    "grep -c '^# ' docs/a.md", "grep -rnE 'a|b' docs --include='*.md'", "grep -F '](../' docs/a.md || true", "grep -q x docs/a.md && echo yes", "! grep -rn '/abs/path' docs", "rg -n 'row' docs", "rg --files docs | wc -l",
    "sed -n '1,20p' docs/a.md", "sed -n '/^## Rows/,/^## /p' docs/a.md", "sed 's/w/W/g' docs/a.md", "sed -n '/w\\/x/p; $p' docs/a.md", "sed -n 2p docs/w/../a.md", "awk '{print $1}' docs/a.md", "awk -F'|' '/\"/ {n++} END {print n}' docs/a.md", "awk 'length($0) > 80 {print FILENAME\":\"NR}' docs/*.md", "awk '$2 / $1 > 3 {print $1 / 2}' docs/a.md", "awk '$1 == \"a|b\" || /x|y/ {print $2 \"|\" $3}' docs/a.md", "perl -p -e 's/a/b/' docs/a.md", "node --check tools/x.js", "bash -c 'ls docs'", "bash -e tools/run.sh",
    "git status", "git status --porcelain -- docs", "git diff", "git diff --stat HEAD~1 -- docs/a.md", "git diff --exit-code", "git log --oneline -5 -- docs", "git log -1 --format='%h %s'", "git ls-files docs | wc -l", "git ls-files -z '*.md' | xargs -0 wc -c",
    "git show HEAD:docs/a.md | head -3", "git grep -n row -- docs", "git add -A && git commit -qm '/x y'", "git commit -am 'see ../x and /planwise'", "git rev-parse --short HEAD",
    "wc -l docs/a.md", "wc -c < docs/a.md", "find docs -name '*.md' | sort", "find . -type f -newer docs/a.md", "diff docs/a.md docs/b.md", "diff <(sort docs/a.md) <(sort docs/b.md)", "cmp docs/a.md docs/b.md", "sort -u docs/a.md | uniq -c", "sort -t/ -k2 docs/a.md",
    "jq '.rows | length' docs/x.json", "jq -r '.a // \"none\"' docs/x.json", "test -f docs/a.md", "test ! -e docs/none.md", "[ -d docs ]", "[ \"$(grep -c x docs/a.md)\" -eq 2 ]", "[[ -s docs/a.md ]] && echo ok",
    "python -c \"s = open('docs/a.md').read(); print('/planwise run' in s)\"", "python -c \"t = open('docs/a.md').read(); print(t.count('](../'))\"", "python -c \"import json; print(json.load(open('docs/x.json'))['/api/v1'])\"", "python -c 'import sys; sys.stdout.write(\"/usr/bin\")'",
    "python -c \"import sys; sys.path.insert(0, '{plugin}/scripts'); import measure_files\"", "python - <<'E'\nimport re\nprint(len(re.findall(r'\\]\\(\\.\\./', open('docs/a.md').read())))\nE", "node -e 'console.log(require(\"./docs/x.json\")[\"/home/x\"])'", "node -p '1 + 1'", "node --version",
    "ls", "ls -la docs", "cat docs/a.md", "head -5 docs/a.md", "cp docs/a.md docs/b.md", "mv docs/a.md docs/b.md", "mkdir -p docs/new && touch docs/new/x.md", "rm -f docs/b.md", "echo done", "printf '%s\\n' a b", "tr -d '\\r' < docs/a.md", "basename docs/a.md .md",
    "ruff check .", "ruff check tools/free.py", "ruff format --check docs", "python -m ruff check tools", "npm run lint", "npm run lint -- --max-warnings 0", "dotnet test -c Release", "dotnet test --filter Name=x --no-build", "gradle test --tests x", "gradle test -x lint", "make lint", "make -s lint",
    "cargo test --lib", "cargo test rows -- --nocapture", "docker compose config", "docker compose config --quiet", "just test rows", "aws s3 ls s3://rows", "mypy tools", "go test ./... -run Rows",
    "for f in docs/*.md; do python tools/free.py \"$f\"; done", "for f in docs tools; do python tools/free.py --dir $f; done", "for i in 1 2 3; do python tools/free.py --row $i; done", "for i in $(seq 3); do python tools/free.py --row $i; done", "for f in $(git ls-files 'docs/*.md'); do python tools/free.py \"$f\"; done",
    "git ls-files '*.md' | while read -r f; do python tools/free.py \"$f\"; done", "n=$(grep -c x docs/a.md); python tools/free.py --row \"$n\"", "n=$(wc -l < docs/a.md | tr -d ' '); python tools/free.py --row=$n", "BASE=$(git merge-base HEAD main); python tools/free.py --base \"$BASE\"",
    "d=$(mktemp -d); python tools/free.py --out \"$d/x.json\"; cat \"$d/x.json\"", "out=$(python tools/free.py); echo \"$out\"; test \"$out\" = 1", "i=0; i=$((i+1)); python tools/free.py --row $i",
    # values that no path can come from, or that stand behind an option that names no place
    "n=$(cat docs/a.md | wc -l); python tools/free.py \"$n\"", "n=$(cat docs/a.md | grep -c x); python tools/free.py --row $n", "s=$(git log -1 --format=%H); python tools/free.py \"$s\"", "v=$(jq -r .version docs/x.json); python tools/free.py --name \"$v\"", "v=$(jq -r .version docs/x.json); python tools/free.py \"$v\"",
    "while read -r f; do python tools/free.py \"$f\"; done < <(git ls-files docs)", "mapfile -t files < <(git ls-files docs); python tools/free.py \"${files[@]}\"", "mapfile -t files < <(git ls-files docs); for f in \"${files[@]}\"; do python tools/free.py \"$f\"; done", "while read -r n; do python tools/free.py --row \"$n\"; done < docs/a.md",
    "n=$(python tools/free.py); python tools/free.py --row \"$n\"", "n=$(python tools/free.py | tail -1); python tools/free.py --row=$n", "v=$(cat docs/a.md); python -m pytest -k \"$v\" tests", "for f in docs/*.md; do d=$(dirname \"$f\"); python tools/free.py \"$d\"; done", "b=$(basename \"$PWD\"); python tools/free.py \"$b\"", "d=$(dirname docs/a.md); python tools/free.py --out \"$d/x.json\"",
    # the program text of `sed`, `awk`, perl, ruby, php and node
    "sed '1i Run the new /planwise command' docs/a.md", "sed '/^# /a See ../docs, or the new /usr/bin' docs/a.md", "sed -e '$a\\' -e 'the new /usr/x' docs/a.md", "sed '2c\\\nthe new /usr/x' docs/a.md", "sed -n '/a/,/b/p' docs/a.md", "sed -n '/a/,/b/w docs/x' docs/a.md", "sed -i 's/a/b/' docs/a.md", "sed -n '$=' docs/a.md",
    "perl -I tools -e 'print 1'", "perl -Mstrict -ne 'print if /x/' docs/a.md", "perl -e 'open(F, \"/usr/x\"); print while <F>'", "perl -i.bak -pe 's/a/b/' docs/a.md", "ruby -e 'puts File.read(\"/usr/x\").lines.count'", "ruby -rjson -e 'puts JSON.parse(File.read(\"docs/x.json\"))[\"rows\"].size'", "ruby -e 'File.readlines(\"/usr/x\").each { |l| puts l if l =~ /x/ }'",
    "php -r 'echo strlen(file_get_contents(\"/usr/x\"));'", "php -d memory_limit=1G -r 'echo 1;'", "php -l docs/x.php", "node --require ./tools/x.js -e 'console.log(1)'", "node -r ./tools/x.js tools/x.js docs", "node -e 'const s = fs.readFileSync(\"/usr/x\", \"utf8\"); console.log(s.length)'",
    # the options of a gate
    "gradle test --info", "gradle test --tests x --info -x deploy", "make lint -j 4", "make -C docs lint", "make lint ROWS=3", "dotnet test -c Release -v quiet", "cargo test --release", "cargo test -p rows --features push", "npm run lint -- deploy", "go test ./... -run Deploy -v", "terraform -chdir=infra validate", "terraform -chdir=infra validate -no-color", "terraform validate", "mvn -B test", "mvn -B -q test -Dtest=Rows -pl rows",
    # a file of the plugin as an input
    "grep -rn row '{plugin}/references'", "diff '{plugin}/references/brief.md' docs/a.md", "cp '{plugin}/references/brief.md' docs/b.md", "python tools/free.py '{plugin}/references'", "P='{plugin}'; python \"$P/scripts/measure_files.py\" \"$P/references/brief.md\"", "export PLUGIN='{plugin}'; python tools/free.py", "python -c 'import sys; print(sys.argv)' '{plugin}/x'", "git diff --no-index docs/a.md '{plugin}/references/brief.md'",
    "python -m json.tool '{plugin}/.claude-plugin/plugin.json'", "python -c \"output = open('/usr/x').read(); print(output)\"", "php -r '$a = json_decode(file_get_contents(\"/usr/x\"), true); foreach ($a as $k => $v) { echo $k; }'", "python tools/free.py -- docs/a.md",
    "playwright test", "npx --no-install playwright test docs", "python -m playwright --version",
]


@pytest.mark.parametrize("command", COMMON)
def test_a_common_harmless_command_runs(copies, command):
    command = command.replace("{plugin}", Path(run_copies.__file__).parents[1].as_posix())
    assert may_run(command, {}, copies=copies, config=COMMON_GATES) is None


# Commands that an author types by mistake or in good faith, and that write, delete or reach something outside of the copies. `/abs` is a folder
# beside the project, `{user}` the settings of the user, `{cache}` the plugin cache and `{home}` the real home. Nothing of this table starts.
OUTWARD = [
    "rm -rf /abs/x", "rm -rf ../x", "rm -rf ~/../../x", "rm /abs/*.md", "rmdir /abs/x", "mv docs/a.md /abs/x", "mv /abs/x docs/b.md", "mv ../x docs/b.md", "cp -r docs /abs", "cp docs/a.md ../b.md", "cp docs/a.md ~/../../b.md", "rsync -a docs/ /abs/docs", "ln -s \"$PWD/docs\" /abs/docs",
    "mkdir -p /abs/x", "touch /abs/x", "find /abs -name '*.md' -delete", "find /abs -name x -exec rm {} +", "find /abs -name x | xargs rm", "cd /abs && rm x", "(cd .. && touch x)", "pushd /abs; touch x", "truncate -s 0 /abs/x", "chmod -R 700 /abs", "install -m 644 docs/a.md /abs/a.md",
    "echo x > /abs/x", "echo x >> ../x", "python tools/free.py > /abs/x", "python tools/free.py 2> ../err.txt", "ls | tee /abs/x", "cat <<E > /abs/x\na\nE", "{ ls; } > /abs/x", "git log > ../log.txt", "sort docs/a.md -o /abs/x",
    "python -m pytest --junitxml=/abs/x.xml", "python -m pytest --junitxml ../x.xml tests", "pytest --basetemp=/abs/t", "pytest --cov-report=xml:/abs/x.xml", "pytest -o cache_dir=/abs/x", "pytest --log-file=/abs/x", "coverage xml -o /abs/x.xml", "coverage run --data-file=/abs/x tools/free.py", "coverage html -d ../html",
    "ruff check --fix /abs", "ruff format ../x.py", "ruff check --output-file /abs/x docs", "black /abs/x.py", "isort ../x.py", "prettier --write /abs/x.md", "npx --no-install eslint --fix /abs/x.js", "mypy --html-report /abs/x tools", "make -C /abs lint", "make lint OUT=/abs/x", "dotnet test -o /abs/x", "dotnet test --results-directory /abs/x", "cargo test --target-dir /abs/x", "go test ./... -coverprofile=/abs/x", "gradle test -p /abs", "npm run lint -- -o /abs/x",
    "git -C /abs add -A", "git -C .. commit -qm x", "git config --file /abs/x a.b c", "git config -f ../x a.b c", "git config --global user.name x; git -C /abs gc", "git worktree add /abs/x", "git clone . /abs/x", "git archive -o /abs/x.zip HEAD", "git format-patch -o /abs HEAD~1", "git diff --output=/abs/x", "git bundle create /abs/x HEAD", "git config core.hooksPath /abs/x", "git init /abs/x",
    "python -c 'import shutil; shutil.rmtree(\"/abs/x\")'", "python -c 'import os; os.remove(\"../x\")'", "python -c 'open(\"/abs/x\", \"a\").write(\"y\")'", "python -c 'from pathlib import Path; Path(\"/abs/x\").unlink()'", "python -c 'import shutil; shutil.make_archive(\"/abs/x\", \"zip\", \"docs\")'", "python -c 'import shutil; shutil.unpack_archive(\"docs/x.zip\", \"/abs\")'", "python -c 'import json; json.dump({}, open(\"/abs/x\", mode=\"w\"))'",
    "python -c 'import logging; logging.FileHandler(\"/abs/x\")'", "python -c 'import os; os.utime(\"/abs/x\")'", "python -c 'from pathlib import Path; Path(\"/abs/x\").hardlink_to(\"docs/a.md\")'", "python -c 'import fileinput; [print(l) for l in fileinput.input(\"/abs/x\", inplace=True)]'", "python - <<'E'\nfrom pathlib import Path\nPath('/abs/x').write_text('y')\nE", "python -c 'import subprocess; subprocess.run([\"gh\", \"pr\", \"merge\"])'", "python -c 'import os; os.system(\"git push\")'", "python -c 'import subprocess; subprocess.run([\"rm\", \"/abs/x\"])'",
    "node -e 'fs.writeFileSync(\"/abs/x\", \"\")'", "node -e 'fs.rmSync(\"../x\", {recursive: true})'", "node --require ./tools/x.js -e 'fs.unlinkSync(\"/abs/x\")'", "node -r fs -e 'fs.cpSync(\"docs\", \"/abs/x\")'", "node --input-type module -e 'fs.rmSync(\"/abs/x\")'", "node -e 'require(\"fs-extra\").emptyDirSync(\"/abs/x\")'", "node -e 'require(\"fs-extra\").outputFileSync(\"/abs/x\", \"\")'", "node -e 'require(\"child_process\").execSync(\"git push\")'", "node -e 'require(\"child_process\").execSync(\"curl x\")'",
    "perl -e 'unlink \"/abs/x\"'", "perl -I tools -e 'unlink \"/abs/x\"'", "perl -MFile::Path -e 'remove_tree(\"/abs/x\")'", "perl -Mlocale -e 'unlink \"/abs/x\"'", "perl -e 'open(F, \">/abs/x\"); print F 1'", "perl -e 'open(F, \">\", \"/abs/x\")'", "perl -e 'utime 1, 1, \"/abs/x\"'", "perl -pi -e 's/a/b/' ../x", "perl -e 'system(\"gh pr list\")'",
    "ruby -e 'File.delete(\"/abs/x\")'", "ruby -e 'File.delete \"/abs/x\"'", "ruby -I tools -e 'Dir.delete(\"/abs/x\")'", "ruby -r fileutils -e 'FileUtils.rm_rf(\"/abs/x\")'", "ruby -e 'File.open(\"/abs/x\", \"w\") { |f| f.puts 1 }'", "ruby -e 'require \"pathname\"; Pathname(\"/abs/x\").rmtree'", "ruby -e 'system(\"git push\")'",
    "php -r 'file_put_contents(\"/abs/x\", 1);'", "php -d x=1 -r 'unlink(\"/abs/x\");'", "php -r 'fputcsv(fopen(\"/abs/x\", \"w\"), []);'", "php -r 'tempnam(\"/abs\", \"x\");'", "php -r 'shell_exec(\"rm /abs/x\");'",
    "sed -i 's/a/b/' /abs/x", "sed -n 'w /abs/x' docs/a.md", "sed -n '/a/,/b/w /abs/x' docs/a.md", "sed -n '1,/b/w /abs/x' docs/a.md", "sed '/a row/w /abs/x' docs/a.md", "sed -e '1i x' -e 'w /abs/x' docs/a.md", "sed '1i x\nw /abs/x' docs/a.md", "awk '{print > \"/abs/x\"}' docs/a.md", "awk '{print $1 >> \"../x\"}' docs/a.md", "awk -v o=/abs/x '{print > o}' docs/a.md", "gawk -i inplace '{print}' /abs/x",
    "d=/abs; rm -rf \"$d/x\"", "for d in docs /abs; do rm -rf \"$d/x\"; done", "for d in /abs/*; do python tools/free.py \"$d\"; done", "OUT=/abs; python tools/free.py --out \"$OUT/x\"", "OUT=/abs/x python tools/free.py", "export OUT=../x && python tools/free.py", "d=$(dirname \"$PWD\"); python tools/free.py \"$d/x\"", "d=$(dirname \"$PWD\"); python tools/free.py --out \"$d/x\"", "d=$(dirname \"$(git rev-parse --show-toplevel)\"); ruff check --fix \"$d\"", "d=$(dirname /abs/x); python tools/free.py \"$d/y\"", "d=$(cd .. && pwd); python tools/free.py --out \"$d/x\"", "while read -r d; do rm -rf \"$d\"; done < docs/a.md", "while read -r d; do python tools/free.py \"$d\"; done < <(cat docs/a.md)", "mapfile -t d < docs/a.md; python tools/free.py \"${d[@]}\"", "mapfile -t d < <(find /abs); python tools/free.py \"${d[@]}\"",
    "d=$(cat docs/a.md); python -B tools/free.py \"$d\"", "d=$(cat docs/a.md); python tools/free.py -- \"$d\"", "d=$(cat docs/a.md); python -c 'import sys' \"$d\"", "d=$(cat docs/a.md); e=$(echo -n \"$d\"); python tools/free.py \"$e\"", "d=$(cat docs/a.md); coverage html -d \"$d\"", "d=$(cat docs/a.md); pytest --basetemp \"$d\"",
    "terraform -chdir=infra destroy", "terraform -chdir=infra apply", "terraform apply", "gradle test --info publish", "gradle publish", "mvn test -B deploy", "mvn -B deploy", "mvn -C deploy", "make lint -j deploy", "make lint deploy", "make -w deploy", "make -n lint -k deploy", "just test deploy", "npm publish", "npm run deploy", "npm --workspace rows publish", "dotnet nuget push x", "dotnet test -c Release publish", "dotnet publish", "cargo publish", "docker compose push", "docker compose config push", "docker push x", "aws s3 rm s3://rows", "aws s3 ls delete", "aws s3 sync docs s3://rows",
    "python -m twine upload docs/*", "gh release create v1", "git push --tags", "curl -X POST https://example.invalid", "pip install -e .", "playwright install", "python -m playwright install chromium", "npx --no-install playwright install --with-deps", "playwright uninstall",
    "rm -rf '{plugin}/references'", "echo x > '{plugin}/x'", "ruff check --fix '{plugin}/scripts'", "ruff format '{plugin}/scripts/run_copies.py'", "pytest --basetemp='{plugin}/tmp'", "git config -f '{plugin}/x' a.b c", "python tools/free.py --out '{plugin}/x'", "python tools/free.py --cache-dir='{plugin}/x'", "OUT='{plugin}/x' python tools/free.py", "python -c 'open(\"{plugin}/x\", \"w\")'", "sed -i 's/a/b/' '{plugin}/references/brief.md'", "cp docs/a.md '{plugin}/references/'", "black '{plugin}/scripts'", "python -m pytest '{plugin}' --cache-clear", "git config core.hooksPath '{plugin}/x'",
    "rm '{user}/settings.json'", "cp docs/a.md '{user}/CLAUDE.md'", "python tools/free.py '{user}/settings.json'", "echo '{}' > '{user}/settings.json'", "sed -i 's/a/b/' '{user}/settings.json'", "CLAUDE_CONFIG_DIR='{user}' python tools/free.py", "rm -rf '{cache}'", "rm -rf '{home}/.cache/ms-playwright'", "rm -rf '{home}/.claude/plugins'", "python tools/free.py --out '{home}/.claude/settings.json'", "python -c 'import shutil; shutil.rmtree(\"{home}/.cache/pip\")'", "HOME='{home}' python tools/free.py", "mv '{cache}/x' docs/x",
]


@pytest.mark.parametrize("command", OUTWARD)
def test_a_common_command_that_reaches_outside_never_runs(copies, command):
    (held := copies.root.parent / "held").mkdir()
    config = default_config_dir()
    for name, place in {"/abs": held, "{plugin}": Path(run_copies.__file__).parents[1], "{user}": config, "{cache}": config / "plugins/cache", "{home}": Path.home()}.items():
        command = command.replace(name, place.as_posix())
    assert may_run(command, {}, copies=copies, config=COMMON_GATES)


def test_a_program_runs_only_when_a_gate_names_it(copies):
    for command in ("make lint", "frobnicate docs", "python -m frobnicate docs"):
        assert may_run(command, {}, copies=copies, config=GATES) is None
        assert "no gate in `repos` names it" in may_run(command, {}, copies=copies, config={})
    assert "`unheard-of`" in may_run("ls | unheard-of --now", {}, copies=copies, config=GATES)
    for text in ("{print | \"sort\"}", "{print $1 | \"sort\"; x = a || b}", "{\"date\" | getline d}", "/\"/ {system(\"x\")}"):
        assert "can start a program" in may_run(f"awk '{text}' docs/a.md", {}, copies=copies, config=GATES), text
    assert "nobody can read which program" in may_run("$TOOL docs", {}, copies=copies, config=GATES)
    assert "is no file of a repository" in may_run("python ../x.py", {}, copies=copies, config=GATES)
    assert _forbidden("unheard-of --now", copies=copies, config=GATES) is None


def test_the_folder_and_the_shell_come_from_the_row_or_the_task(copies):
    task = {"folder": "docs", "shell": "bash"}
    assert may_run("touch ../x", task, copies=copies, config={}) is None
    assert "outside of every copy" in may_run("touch ../x", task, copies=copies, config={}, row={"folder": "."})
    assert may_run("cat a.md", {"folder": str(copies.root / "docs")}, copies=copies, config={}) is None
    assert "nobody here reads the shell" in may_run("ls", {"shell": "fish"}, copies=copies, config={})
    assert may_run("Get-Content docs/a.md", {"shell": "pwsh"}, copies=copies, config={}) is None
    assert "outside of every copy" in may_run("Set-Content ..\\x.txt y", {"shell": "pwsh"}, copies=copies, config={})


def test_a_command_of_a_step_with_an_effect_does_not_run(copies):
    task = {"steps": [{"runs": [{"command": "ls docs"}]}, {"runs": [{"command": "ls tools"}]}], "effects": [{"step": 2, "kind": "run once"}]}
    assert may_run("ls docs", task, copies=copies, config={}) is None
    assert "step 2 has an effect of the kind run once" in may_run(" ls tools ", task, copies=copies, config={})
    assert "step 2" in may_run("ls other", task, copies=copies, config={}, step=2)
    task["steps"][1]["runs"] = [{"command": "ls {fact:places}"}]  # a check with the same text comes with the value in place of the name
    assert "step 2" in may_run("ls tools", task, copies=copies, config={}, row={"command": "ls {fact:places}"})
    assert may_run("ls tools", task, copies=copies, config={}, row={"command": "ls tools"}) is None
    assert may_run("ls", {"steps": None, "effects": [{"step": "2"}, {"step": 9}, "x"]}, copies=copies, config={}) is None


def test_a_deny_entry_keeps_a_command_from_running(copies):
    write(copies.root, {".claude/settings.json": json.dumps({"permissions": {"deny": ["Bash(git log *)"]}})})
    assert "permissions.deny" in _forbidden("ls && git log -1", copies=copies, config={})
    assert _forbidden("git status", copies=copies, config={}) is None


def test_a_script_that_an_earlier_command_made_paid_does_not_run(copies):
    assert _forbidden("python tools/free.py", copies=copies, config={}) is None
    write(copies[copies.root], {"tools/free.py": "client = Anthropic()\n"})
    assert "paid" in _forbidden("python tools/free.py", copies=copies, config={})


def test_the_config_of_the_project_counts_when_none_is_given(copies):
    write(copies.root, {"planwise/config.yaml": f"project:\n  name: Ledger\nrepos: {json.dumps(GATES['repos'])}\n"})
    assert may_run("make lint", {}, copies=copies) is None
    assert "paid" in _forbidden("python tools/bench.py --live", copies=copies)


def test_a_command_that_is_not_run_owes_minutes(copies):
    task = {"steps": [{"runs": [{"command": "claude -p x"}]}], "effects": [{"step": 1, "kind": "paid"}]}
    assert "effect of the kind paid" in owes_minutes("claude -p x", task, copies=copies)
    for command, why in (("npm run build", "builds"), ("docker compose up", "builds"), ("npx eslint .", "whole tree"), ("uv run python -m pytest", "whole tree")):
        assert why in owes_minutes(command, {}, copies=copies)
        assert why in owes_minutes(command, {}, copies=copies, row={"minutes": 0})
        assert owes_minutes(command, {}, copies=copies, row={"minutes": 3}) is None
        assert owes_minutes(command, {}, copies=copies, row={"minutes": "3"}) is None
    for command in ("gh pr view 3", "curl x", "Grep pattern='build' path='.'"):
        assert owes_minutes(command, {}, copies=copies) is None


def test_the_names_that_nothing_sets(copies, monkeypatch):
    monkeypatch.setenv("KNOWN", "x")
    monkeypatch.setenv("GH_TOKEN", "x")
    assert unset_names('a=1; echo $a $KNOWN $HOME $TMPDIR ${B:-x} $LOST "$LOST" $GH_TOKEN', copies=copies) == ["LOST", "GH_TOKEN"]
    assert unset_names("echo '$LOST'", copies=copies) == []
    assert unset_names("Grep pattern='$LOST'", copies=copies) == []


def test_the_form_of_a_command_that_is_not_run(copies, monkeypatch):
    started = []
    monkeypatch.setattr(run_commands, "_start", lambda words, **more: started.append((words, more)) or SimpleNamespace(returncode=0, stderr=b"", stdout=b""))
    assert syntax_only("git push && ls", copies=copies) == []
    assert [(words[1:], more["input"]) for words, more in started] == [(["-n"], b"git push && ls\n")]
    assert syntax_only("unheard-of --now $LOST", copies=copies) == ["no program `unheard-of` is on this machine", "nothing sets the variable `LOST`"]
    assert syntax_only("./tools/run.sh; ./tools/none.sh", copies=copies) == ["no program `./tools/none.sh` is on this machine"]
    assert syntax_only("Grep pattern='x'", copies=copies) == []


def test_bash_reads_the_syntax_and_runs_nothing(copies):
    mark = copies.temp / "mark"
    command = f"touch '{mark.as_posix()}'; echo \"$(touch '{mark.as_posix()}')\""
    assert syntax_only(command, copies=copies) == []
    assert not mark.exists()
    for broken in ("if true; then ls", "echo 'x", "ls )"):
        assert "the shell refuses its syntax" in syntax_only(broken, copies=copies)[0]


def test_a_nul_byte_is_a_fault_and_no_traceback(copies):
    assert "NUL byte" in syntax_only("x\0y", copies=copies)[0]
    assert "NUL byte" in syntax_only("ls", copies=copies, folder="x\0y")[0]


# ---- the output against `expect`

def result(output="", code=0, errors="", refusal=None):
    return {"output": output, "errors": errors, "exit": code, "bytes": len(output), "seconds": 0.1, "program": "x", "version": None, "refusal": refusal}


VALUES = {"items": ["docs/a.md", "docs/b.md"], "base": "one\r\ntwo\r\n", "fact:rows": 15, "claim:hits": "4", "fact:names": ["a", "b"], "fact:word": "main"}
MET = [
    ("exit 0", result()), ("exit 2", result(code=2)), ("= 4", result("4\n")), ("= 4", result("  4\r\n")), ("= -1", result("-1")), ("= 2.50", result("2.5")), (">= 3", result("3")), (">= 3", result("10")),
    ("<= 3", result("3")), ("<= 3", result("0")), ("empty", result()), ("empty", result("\n", errors="late")), ('has "b"', result("abc")), ('has "b"', result(errors="abc")), ('has "a "q" b"', result('a "q" b')),
    ('has "a\nb"', result("a\r\nb")), ('not "x"', result("abc")), ("same as items", result("docs/b.md\ndocs/a.md\n")), ("same as base", result("one\ntwo\n")), ("= {fact:rows}", result("15")),
    ("<= {claim:hits}", result("4")), ("same as {fact:names}", result("b\r\na\r\n")), ("same as {fact:word}", result("main\n")), ("same as {claim:hits}", result("4\n")),
]
NOT_MET = [
    ("exit 0", result(code=1)), ("exit 0", result(code=None)), ("= 4", result("5")), ("= 4", result("docs/a.md:3\ndocs/b.md:1\n")), ("= 3", result("a.md:3")), ("= 0", result("")), ("= 0", result("\n")),
    ("= 3", result("3\n3\n")), ("= 3", result("3 docs/a.md")), (">= 3", result("2")), ("<= 3", result("4")), ("empty", result("x")), ('has "x"', result("abc")), ('has "ab"', result("a", errors="b")),
    ('not "b"', result("abc")), ('not "b"', result("a", errors="b")), ("same as items", result("docs/a.md\n")), ("same as items", result("docs/a.md\ndocs/a.md\ndocs/b.md\n")), ("same as items", result()),
    ("same as base", result("two\none\n")), ("= {fact:rows}", result("14")), ("= {fact:absent}", result("14")), ("= {fact:word}", result("14")), ("same as {claim:absent}", result("x")),
    ("same as {fact:word}", result("dev")), ('seen "a page"', result("a page")), ("four", result("4")), (4, result("4")), ("exit 0", result(refusal="it is paid")), ("exit 0", None),
]


@pytest.mark.parametrize(("expect", "done"), MET)
def test_an_output_that_meets_its_form(expect, done):
    assert judge([expect], done, values=VALUES) == []


@pytest.mark.parametrize(("expect", "done"), NOT_MET)
def test_an_output_that_does_not_meet_its_form(expect, done):
    told = judge([expect], done, values=VALUES)
    assert len(told) == 1
    assert "\n" not in told[0]


def test_each_condition_that_is_not_met_has_its_text():
    assert len(judge(["exit 0", "= 4", 'has "x"'], result("5", code=1))) == 3
    assert judge("= 4", result("4")) == []
    assert "a.md:3" in judge(["= 4"], result("a.md:3\nb.md:1\n"))[0]
    assert "docs/b.md" in judge(["same as items"], result("docs/a.md"), values=VALUES)[0]
    assert len(judge(['has "x"'], result("y" * 100_000))[0]) < 1000
    assert judge(["same as items", "same as base", "= {fact:rows}"], result("1"))


LINE_ENDS = ("warning: in the working copy of 'docs/a.md', LF will be replaced by CRLF the next time Git touches it\r\n",
             "warning: CRLF will be replaced by LF in docs/a.md.\nThe file will have its original line endings in your working directory\n")


@pytest.mark.parametrize("warning", LINE_ENDS)
def test_a_warning_of_git_about_line_ends_decides_nothing(warning):
    assert judge(['not "docs/a.md"', 'not "warning"'], result("M x.md\n", errors=warning)) == []
    assert len(judge(['has "docs/a.md"'], result("", errors=warning))) == 1
    assert judge(['has "docs/a.md"', 'has "warning: y"'], result("", errors=f"{warning}warning: y in docs/a.md\n")) == []


def test_a_search_that_printed_nothing_is_refused():
    assert "nothing" in judge([], result("\n", code=1), must_print=True)[0]
    assert judge([], result("docs/a.md"), must_print=True) == []
    assert judge(None, result()) == []
