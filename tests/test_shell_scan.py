"""Tests for scripts/shell_scan.py through the lint: how a typed command is read."""

import re
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import scaffold_plan as sp
from scaffold_samples import (
    CHECK_AT,
    DEFERRAL,
    TASK_1,
    TEMPLATES,
    _check_errors,
    _item_errors,
    _only,
    _spec_2_with,
    _task_error,
    _task_errors,
)

# ---- the commands as they are typed

@pytest.mark.parametrize("command,start", [
    ('grep -c "<pattern>" src/load.py', "holds an open slot"), ("python tools/key.py {name}", "holds an open slot"),
    ("python tools/key.py {fact:nowhere}", "names {fact:nowhere}, which no fact"), ("python tools/key.py {claim:K9}", "names {claim:K9}, which no"),
    ("python -m pytest ...", "holds a word that is only `...`"), ('python -m pytest "..."', "holds a word that is only `...`"),
    ("python $TOOL", "uses $TOOL, which neither"), ('python "${TOOL}/a.py"', "uses $TOOL, which neither"),
    ("Grep 'row' over src", "must open with a program or a script"), ("Count the rows", "must open with a program or a script"),
    ("docs/index-notes.md", "must open with a program or a script"), ("--check src", "must open with a program or a script"),
    ("# count the rows", "must open with a program or a script"),
])
def test_a_command_that_cannot_run_as_typed_is_refused(command, start):
    _only(_check_errors(command, passes_on="<pattern>"), _task_error(0, f"{CHECK_AT}: 'command' {start}"))


@pytest.mark.parametrize("command", [
    "TOOL=tools/key.py; python $TOOL", 'for f in src/*.py; do python "$f"; done', "ls src | while read -r f; do test -s $f; done",
    "python $HOME/key.py", "python tools/key.py {fact:row_size}", "python {plugin_root}/scripts/key.py", "python $row_size",
    "grep -E 'a{2}' src/load.py", "grep '$TOOL' src/load.py", "python tools/key.py \\$TOOL", "./tools/key.sh src", "[ -s src/load.py ]",
    "MODE=x python tools/key.py", "go test ./...", "ls src/{load,save}.py", "Get-Content src/load.py", "! test -e src/load.py",
    '"C:/Program Files/key.exe" src', "cat ${TOOL:-none}", "cat<src/load.py", "PATH=$PATH:tools key",
    "$rows = 3; python tools/key.py $rows",
    "awk '{print $1}' a.txt", "awk '/x/{n++} END{print n+0}' a.py", "python -c \"print({'a': 1})\"", "sort <in.txt >out.txt",
    "jq '{a: .b}' f.json", "ls src | xargs -I{} echo {}", "git rev-parse HEAD^{commit}",
])
def test_a_command_that_can_run_as_typed_passes(command):
    assert _check_errors(command, passes_on="aa $TOOL") == []


@pytest.mark.parametrize("command,name", [
    ("$env:FOO = '1'; python x.py", None), ("$env:FOO='1'; python x.py", None), ("$env:FOO = '1'; python x.py $env:FOO", None),
    ('$env:FOO = "a;$env:FOO"; python x.py', None), ("${env:FOO} = '1'; python x.py ${env:FOO}", None), ("$env:FOO += 'a'; python x.py", None),
    ("$env:Foo = '1'; python x.py $env:FOO", None), ('$env:Path = "tools;$env:Path"; python x.py', None),
    ("echo $env:FOO", "FOO"), ("echo $env:FOO; $env:FOO = '1'", "FOO"), ("$env:BAR = '1'; echo $env:FOO", "FOO"), ("echo ${env:FOO}", "FOO"),
    ("python x.py ($env:FOO == 1)", "FOO"),
])
def test_a_command_sets_a_variable_of_the_environment_before_it_reads_it(command, name):
    errors = [e for e in _check_errors(command) if " uses $" in e]
    if name:
        _only(errors, _task_error(0, f"{CHECK_AT}: 'command' uses ${name}, which neither"))
    else:
        assert errors == []


@pytest.mark.parametrize("command,program", [
    ("A=1;wc -l a.md", "wc"), ("X=1;grep foo a.md", "grep"), ("A=1&&wc a.md", "wc"), ("A=1||wc a.md", "wc"), ("A=1|wc a.md", "wc"),
    ("A=1 wc -l a.md", "wc"), ("A=1; B=2;wc a.md", "wc"), ("A='x;y';wc a.md", "wc"), ('A="x;y"z;wc a.md', "wc"), ("A=$(ls; pwd);wc a.md", "wc"),
    ("A=$(ls $(pwd); pwd);wc a.md", "wc"), ("A=`ls; pwd`;wc a.md", "wc"), ("A=x\\;y;wc a.md", "wc"), ("A=(x y);wc a.md", "wc"), ("A=;wc a.md", "wc"),
    ("A=$(grep -c '(' b.md);wc a.md", "wc"), ("A=1;(wc a.md)", "wc"), ("A=1; ! wc a.md", "wc"), ("A=1;", None), ("A=1", None),
])
def test_an_unquoted_value_ends_at_a_separator(command, program):
    assert sp._program(command) == program


@pytest.mark.parametrize("command,program", [
    ('n="$(grep -c "a b" docs/a.md)"; test "$n" = 3', "test"), ("x=${y:-a b}; ls", "ls"), ('x="${y:-"a b"}"; ls', "ls"), ("A=$((1 + 2)) wc a.md", "wc"),
    ("# the rows\nwc a.md", "wc"), ("A=1 \\\n  wc a.md", "wc"), ("A=$(cat <<E\n)\nE\n); wc a.md", "wc"), ("A=$'it\\'s; x' wc a.md", "wc"),
    ("& 'C:/key tool.exe' x", "C:/key tool.exe"), ("`which python` x.py", "$(which python)"), ("if ls; then wc a.md; fi", "if"),
])
def test_a_value_ends_where_the_shell_ends_it(command, program):
    assert sp._program(command) == program
    assert sp._is_program(program)
    assert not [e for e in _check_errors(command) if "must open with" in e]


@pytest.mark.parametrize("command,names", [
    ("cat <<'E'\n$name\nE", []), ('cat <<"E"\n$name\nE', []), ("cat <<\\E\n$name\nE", []), ("cat <<E\n$name\nE", ["name"]), ("cat <<E\n\\$name\nE", []),
    ("cat <<E\nit's $name\nE", ["name"]), ("ls # $name", []), ("ls # it's\necho $name", ["name"]), ("echo a#$name", ["name"]),
    ("echo '$name'", []), ('echo "$name"', ["name"]), ("echo \"'$name'\"", ["name"]), ("echo $(echo $name)", ["name"]), ("echo `echo $name`", ["name"]),
    ("echo ${a:-$name}", ["name"]), ("echo $((name + $name))", ["name"]), ("[[ $name = a ]]", ["name"]), ("test $name = 3", ["name"]),
    ("bash -c 'echo $name'", []), ("bash <<'E'\necho $name\nE", []), ("echo $'$name'", []), ("ls > $name", ["name"]),
    ('read -d "" -r x; echo $x', []), ("read -p text x; echo $x $text", ["text"]), ("while IFS= read -r x; do echo $x; done", []),
    ("read -ra x; echo $x", []), ("mapfile -t x; echo $x", []), ("printf -v x 3; echo $x", []), ("printf x; echo $x", ["x"]),
    ("declare -i x; echo $x", []), ("declare -i x=3 y; echo $x $y", []), ("local x; echo $x", []), ("typeset x; echo $x", []), ("export x; echo $x", []),
    ("readonly x; echo $x", []), ("while getopts ab x; do echo $x; done", []), ("getopts ab x; echo $ab", ["ab"]), ("select x in a b; do echo $x; done", []),
    ("(( x = 3 )); echo $x", []), ("for ((x=0; x<3; x++)); do echo $x; done", []), ("(( x == 3 )); echo $x", ["x"]), ("echo ${x:=3} $x", []),
    ("foreach ($x in $rows) { ls $x }", ["rows"]), ("$rows | ForEach-Object { $x = 1; ls $x }", ["rows"]), ("[int]$x = 3; ls $x", []),
])
def test_only_a_name_that_the_shell_reads_is_a_variable(command, names):
    found = [re.search(r" uses \$(\w+),", e)[1] for e in _check_errors(command) if " uses $" in e]
    assert found == names


@pytest.mark.parametrize("command,names", [
    ("python x.py; exit $LastExitCode", []), ("python x.py $True $False", []), ("if ($Null -eq 1) { ls }", []), ("$Rows = 3; python x.py $rows", []),
    ("$rows = 3; python x.py $ROWS", []), ("foreach ($File in 1..3) { ls $file }", []), ("[int]$N = 3; python x.py $n", []),
    ("Rows=3; echo $rows", ["rows"]), ("read -r Rows; echo $rows", ["rows"]), ("for F in a; do ls $f; done", ["f"]), ("echo $home", ["home"]), ("echo $Rows; $ows = 3", ["Rows"]),
])
def test_only_a_name_of_powershell_has_no_case(command, names):
    found = [re.search(r" uses \$(\w+),", e)[1] for e in _check_errors(command) if " uses $" in e]
    assert found == names


@pytest.mark.parametrize("command,names", [
    ("source tools/env.sh; echo $rows", []), (". tools/env.sh && echo $rows", []), ("set -a; . ./.env; set +a; echo ${rows}", []), ('. ./.env; echo "$rows"', []),
    ("if ls; then source a.sh; fi; echo $rows", []), (". ./env.ps1; echo $env:ROWS", []), ("source $file; echo $rows", ["file"]),
    ("echo $rows; source a.sh", ["rows"]), ("echo $rows; source a.sh; echo $keys", ["rows"]), ("(source a.sh); echo $rows", ["rows"]),
    ("echo $(. a.sh; echo $keys) $rows", ["rows"]), ("bash -c 'source a.sh'; echo $rows", ["rows"]), ("source a.sh & echo $rows", ["rows"]),
    ("bash a.sh; echo $rows", ["rows"]), ("echo source a.sh; echo $rows", ["rows"]), ("source a.sh | cat; echo $rows", ["rows"]),
    ('eval "$(ssh-agent)"; echo $rows', []), ("eval ls; echo $rows", ["rows"]),
])
def test_a_sourced_file_may_set_any_name_behind_it(command, names):
    found = [re.search(r" uses \$(\w+),", e)[1] for e in _check_errors(command) if " uses $" in e]
    assert found == names


@pytest.mark.parametrize("command,opens", [
    ('& "C:/Program Files (x86)/Tool/tool.exe" src', True), ("& 'C:/R&D/tool.exe' src", True), ("[int]$n = (Get-Content a.md).Count; python x.py $n", True),
    ("[IO.File]::ReadAllBytes('a.md').Length", True), ("1..5 | ForEach-Object { ls }", True), ("[string[]]$rows = 'a'; ls $rows", True),
    ("[System.Collections.Generic.List[string]]::new()", True), ("[xml](Get-Content a.xml)", True), ("@(Get-ChildItem src).Count", True),
    ("[ -s a.md ]", True), ("[command] src", False), ("[Rows] of the table", False), ("5 rows", False), ("1. Count the rows", False), ("Rows (all) of src", False),
    ("(x86) tool", True), ('"Rows (all)" of src', False), ("\\(rows\\) of src", False),
])
def test_an_expression_of_powershell_opens_with_a_program(command, opens):
    assert (not [e for e in _check_errors(command) if "must open with" in e]) is opens


@pytest.mark.parametrize("command,counts", [
    ("(Get-ChildItem src -Filter *.py).Count", True), ("(Get-Content a.md | Measure-Object -Line).Lines", True), ("[IO.File]::ReadAllBytes('a.md').Length", True),
    ("(Get-Item a.md).Length", True), ("(Get-Content a.md).count", True), ("$rows = Get-Content a.md; $rows.Count", True), ("@(Get-ChildItem src).Count", True),
    ("(Get-ChildItem src).Where({ $_ }).Count", True), ("$n = (Get-Content a.md).Count", False), ("[int]$n=(Get-Content a.md).Count", False),
    ("if ((Get-Content a.md).Count -gt 3) { exit 1 }", False), ("(Get-Content a.md).Count -eq 3", False), ("(Get-Content a.md).Count > n.txt", False),
    ("(Get-Item a.md).Name", False), ("Get-Content a.md | measure-object -Line", True),
    ("wc -l < docs/a.md | tr -d ' '", True), ("grep -c row docs/a.md || echo 0", True), ("wc -l < docs/a.md | tr -d ' ' || echo 0", True),
    ("wc -l docs/a.md | awk '{print $1}'", True), ("wc -l docs/a.md | cut -d ' ' -f 1", True), ("(ls; wc -l a.md) | tr -d ' '", True), ("wc -l a.md |\n tr -d ' '", True),
    ("ls src | wc -l | xargs", True), ("wc -l a.md | tee n.txt", True), ("grep -c row a.md || exit 1", True),
    ("wc -l docs/a.md | tr -d ' ' > n.txt", False), ("cat docs/a.md | tr -d ' '", False), ("wc -l docs/a.md; echo done", False), ("wc -l docs/a.md && echo ok", False),
    ("wc -l docs/a.md | grep -q 3", False), ("wc -l docs/a.md | awk '{exit $1 > 3}'", False), ("grep -q row docs/a.md || echo 0", False), ("ls | sort", False),
])
def test_a_count_behind_a_filter_or_in_a_property_is_a_count(command, counts):
    assert sp._prints_count(command) is counts


@pytest.mark.parametrize("command,counts", [
    ("grep -c row src/load.py", True), ("grep -rc row src", True), ("wc -l src/load.py", True), ("ls src | wc -l", True),
    ("git -C src grep --count row", True), ("git rev-list --count HEAD", True), ("grep -c row src/load.py || true", True),
    ("grep -c row src/load.py 2>/dev/null", True),
    ("grep -q row src/load.py", False), ("wc -l src/load.py > size.txt", False), ("test $(grep -c row a) -eq 3", False),
    ("grep -e count src/load.py", False), ("python tools/key.py -c", False), ("(wc -l src/load.py)", True), ("ls src | xargs grep -c row", True),
    ("grep -c 'a > b' src/load.py", True), ("grep -c \"a; b\" src/load.py", True), ("wc -l src/load.py >&2", True), ("n=$(wc -l < src/load.py)", False),
    ("wc -l src/load.py  # the rows; > 3", True), ("wc -l \\\n src/load.py", True), ("grep -e -c src/load.py", False),
])
def test_a_program_that_prints_a_count_owes_expect(command, counts):
    def change(expect):
        def edit(task):
            task["steps"][1]["runs"] = [{"command": command, **({"expect": expect} if expect else {})}]
        return edit
    owed = _task_error(0, ".steps[1].runs[0]: 'expect' must state the count")
    for expect in (None, ["exit 0"]):
        errors = _task_errors(0, change(expect))
        if counts:
            _only(errors, owed)
        else:
            assert errors == []
    assert _task_errors(0, change([">= 0"])) == []


def test_each_place_that_holds_a_command_is_tested():
    slot = "python tools/key.py {name}"
    for path, where in (
        ((*TASK_1, "criteria", 0, "checks", 0, "command"), _task_error(0, ".criteria[0].checks[0]")),
        ((*TASK_1, "claims", 0, "command"), _task_error(0, ".claims[0]")),
        ((*TASK_1, "steps", 1, "runs"), _task_error(0, ".steps[1].runs[0]")),
        (("facts", 0, "command"), "plan.facts[0]"), (("items", 1, "check", "command"), "plan.items[1].check"),
        (("dependencies",), "plan.dependencies[0]"),
    ):
        value = {"runs": [{"command": slot}], "dependencies": [{
            "plan": "CiderPress", "artifact": "The press", "needs": "It runs", "command": slot, "expect": ["exit 0"]}]}.get(path[-1], slot)
        _only(sp.lint_spec(_spec_2_with(path, value), TEMPLATES), f"{where}: 'command' holds an open slot")
    _only(_item_errors(dict(DEFERRAL, owed_when={"command": slot, "expect": ["exit 0"]})), "plan.items[2].owed_when: 'command' holds an open slot")
