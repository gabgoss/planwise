"""Tests for scripts/plan_command_rules.py: the commands that no runner may use, and the ones that a plan rule forbids."""

import copy
import json
import random
import re
import sys
import time
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import scaffold_plan as sp
import scaffold_samples
from scaffold_samples import (
    BAD_WORDS,
    CHECK_AT,
    CONTROLS,
    EFFECT_AT,
    PAID,
    SOURCED,
    STATUS,
    TASK_1,
    TEMPLATES,
    UNDO,
    VERDICT,
    _changed,
    _check_errors,
    _check_with,
    _completed,
    _effect_errors,
    _item_errors,
    _new_session,
    _only,
    _outcomes,
    _paths_of,
    _set,
    _spec_2_with,
    _task_error,
    _task_errors,
    _unrun,
    make_spec_2,
)

# pytest finds a fixture by its name in the module of the test.
orchard = scaffold_samples.orchard

# ---- the commands that no runner may use, and the ones that a plan rule forbids

RUN_AT = _task_error(0, ".steps[1].runs[0]")


def _run_errors(command, text="Run the checks.", spec=None, config=None, **more):
    """The errors of the sample whose first task runs this command in its second step."""
    def change(task):
        task["steps"][1].update(text=text, runs=[{"command": command, **more}])
    return sp.lint_spec(_changed(0, change, spec), TEMPLATES, config=config)


COMMIT = "9f3c2ab41d7e8056c1b2a3948576e0fd1c2b3a49"


def _of_command(errors):
    return [error for error in errors if ": 'command' " in error]


@pytest.mark.parametrize("command", ["git diff {base} -- src/load.py", "git show {base}:src/load.py", 'git diff "{base}" -- src/load.py'])
def test_a_check_and_a_run_can_name_the_base_commit(command):
    assert _of_command(_check_errors(command, ["empty"])) == [] and _run_errors(command) == []


@pytest.mark.parametrize("slot", ["{bases}", "{base }", "{ base}", "{Base}", "<base>", "{run:base commit}"])
def test_only_the_exact_name_of_the_base_commit_fills_a_slot(slot):
    command = f"git diff {slot} -- src/load.py"
    _only(_of_command(_check_errors(command, ["empty"])), _task_error(0, f"{CHECK_AT}: 'command' holds an open slot"))
    _only(_run_errors(command), _task_error(0, ".steps[1].runs[0]: 'command' holds an open slot"))


@pytest.mark.parametrize(("path", "where"), [
    ((*TASK_1, "claims", 0, "command"), _task_error(0, ".claims[0]")), (("facts", 0, "command"), "plan.facts[0]"),
    (("items", 1, "check", "command"), "plan.items[1].check")])
def test_the_command_of_a_claim_a_fact_and_an_item_cannot_name_the_base_commit(path, where):
    _only(sp.lint_spec(_spec_2_with(path, "git diff {base} -- src/load.py"), TEMPLATES), f"{where}: 'command' holds an open slot")


def test_a_plan_of_version_1_cannot_name_the_base_commit():
    item = {"id": "S01-03.R1", "kind": "rule", "statement": "x", "check": {"command": "git diff {base} -- src", "expect": ["empty"], "fails_on": "x", "fails_with": "1"}}
    _only(_completed(_new_session(make_spec_2(), items=[item])), "plan.items[1].check: 'command' holds an open slot")


@pytest.mark.parametrize("change", [
    _set("outputs", 0, "cap", value="{base} lines"), _set("outputs", 0, "adds_bytes", value="{base} lines"), _set("outputs", 0, "size_from", value="{base}"),
    _set("criteria", 1, "checks", 0, "expect", value=["= {base}"]), _set("criteria", 1, "checks", 0, "expect_from", value="{base}")])
def test_a_field_that_is_no_command_cannot_take_a_value_from_the_base_commit(change):
    assert _task_errors(0, change) != []


@pytest.mark.parametrize("shell", ["bash", "powershell"])
@pytest.mark.parametrize("command", [
    "git diff @ -- src/load.py", "git show @:src/load.py > old.py", "git diff --name-only @ | wc -l", "git diff --quiet @ && rm old.py", "git reset --hard @", "git checkout @ -- src/load.py",
    "git stash; git diff @", "bash -c 'git diff @ | grep -c x'", 'echo "$(git diff @ -- $MISSING)"', "if git diff --quiet @; then git add src; fi",
    "git worktree add old @", "pip install rows@@", "git diff @..HEAD", "@ diff", "x=@; git diff $x", "for c in @ HEAD; do git show $c:a.py | grep -c x; done", "rm old.py; git log @", "git diff @ ..."])
def test_the_base_commit_changes_no_other_finding_of_a_command(command, shell):
    def told(name):
        typed = command.replace("@", name)
        return [error.replace(json.dumps(typed)[1:-1], "").replace(typed, "") for error in (*_check_errors(typed), *_run_errors(typed, shell=shell))]
    assert told("{base}") == told(COMMIT)


@pytest.mark.parametrize("command", [
    "git checkout -- src/load.py", "git -C tools/press checkout main", "git stash", "git stash pop", "git switch main", "git reset --hard",
    "git restore src/load.py", "git clean -fd", "git add src", "git add -N src/load.py", "git commit -m 'Keep the rows'",
    "python tools/key.py && git add src", "git -c core.pager=cat --no-pager commit", "VAR=1 git reset", "if git reset; then ls; fi",
    "bash -c 'git stash'", "echo \"$(git stash)\"", "ls src | xargs git add", "sudo git clean -f",
])
def test_a_git_verb_that_changes_the_shared_tree_is_refused(command):
    errors = _run_errors(command)
    _only(errors, f"{RUN_AT}: 'command' runs `git ")
    assert command in json.loads(errors[0][errors[0].rindex(': "') + 2:])


@pytest.mark.parametrize("command", [
    "git stash list", "git stash show -p", "git clean -n", "git clean -nd src", "git clean --dry-run", "git show HEAD:src/load.py",
    "git worktree add ../copy HEAD", "git log --grep 'git add'", "echo 'git stash'", "git diff --stat -- commit",
    "python - <<'EOF'\nprint('x')\ngit stash\nEOF", "ls src # git stash",
])
def test_a_git_command_that_changes_nothing_passes(command):
    assert _run_errors(command) == []


@pytest.mark.parametrize("command,refused", [
    ("cat <<<x\ngit commit -m a", True), ("cat <<< 'x'\ngit commit -m a", True), ("echo $((1<<n))\ngit reset", True),
    ("ls; ((n=1<<k))\ngit reset", True), ("echo $(((1+2)<<n))\ngit reset", True), ("echo $(( $(grep -c '(' f)<<n ))\ngit reset", True), ("echo '1 <<n'\ngit reset", True), ('echo "1 <<n"\ngit reset', True),
    ("ls # 1 <<n\ngit reset", True), ("cat <<E\nx\nE\ngit commit", True), ("cat <<E; git commit\nx\nE", True), ("cat <<E\nEnd\nE\ngit reset", True),
    ("cat <<E\ngit commit\nE\nls", False), ("cat <<-E\n\tgit commit\n\tE\nls", False), ("cat <<'E-1'\ngit commit\nE-1\nls", False),
    ("cat <<A <<B\ngit commit\nA\ngit reset\nB\nls", False), ("cat <<\\E\ngit commit\nE\nls", False),
    ("echo \"$(cat <<'E'\nsay \"x\ngit stash\nE\n)\"", False), ("echo \"$(cat <<'E'\nsay \"x\nE\n)\"; echo \"1 <<n\"\ngit reset", True),
])
def test_only_the_text_of_a_here_document_is_no_command(command, refused):
    errors = _run_errors(command)
    if refused:
        _only(errors, f"{RUN_AT}: 'command' runs `git ")
    else:
        assert errors == []


@pytest.mark.parametrize("command", [
    'x="$(grep "a b" f; git stash)"', "ls && \\\ngit stash", "git \\\n stash", "bash <<'EOF'\ngit stash\nEOF", "bash -s <<EOF\ngit stash\nEOF",
    "sudo bash -eo pipefail <<'EOF'\nls\ngit stash\nEOF", "bash <<< 'git stash'", "cat <<EOF\n$(git stash)\nEOF", "cat <<EOF\nit's `git stash`\nEOF",
    "git -C $(git rev-parse --show-toplevel) commit -m x", "git -C `git rev-parse --show-toplevel` commit -m x",
    'git -C "$(git rev-parse --show-toplevel)" commit -m x', "git -C $(pwd)/sub commit -m x", 'powershell -command "git stash"',
    'powershell -exec bypass -c "git stash"', "pwsh -Command git stash", 'pwsh -NoProfile -Command "git stash"', "powershell git stash",
    "pwsh -NoProfile -ExecutionPolicy Bypass -Command '& { git stash }'", "bash -o pipefail -c 'git stash'", "bash -cx 'git stash'",
    "echo ${x:-$(git stash)}", "echo $(( $(git stash) + 1 ))", "[[ -n $(git stash) ]]", "(( 1 < 2 )) && git stash", "diff <(git stash) a.md",
    "case x in a) git stash;; esac", "find src -exec git add @ +", "find src -execdir bash -c 'git stash' \\;", "echo \"`git stash`\"",
    "A=(x y) && git stash", "echo $((cd sub; ls) | cat; git stash)", "echo \"a \\\" b\"; git stash", "echo a\\'; git stash", "git > log.txt stash",
    "echo it\\\\; git stash", "eval \"git stash\"", "eval git stash",
])
def test_a_git_verb_is_found_wherever_the_shell_runs_it(command):
    errors = [e for e in _run_errors(command) if " runs `git " in e]
    assert len(errors) == 1, errors


HOSTED = [("$TMPDIR/rows", "", True), ("${LOCALAPPDATA}/Temp", "", True), ("$APPDATA", "", True), ("$USERPROFILE/x", "", True), ("$TEMP", "", True),
          ("$TMP/x", "", True), ("$env:LOCALAPPDATA/x", "powershell", True), ("$env:temp", "powershell", True), ("$TEMP", "powershell", False),
          ("$TMPDIRS", "", False), ("$tmpdir", "", False), ("$ORCHARD_TMPDIR", "", False), ("$BUILD_ROOT", "", False), ("$env:BUILD_ROOT", "powershell", False)]


@pytest.mark.parametrize(("word", "shell", "ok"), HOSTED)
def test_a_variable_that_the_host_sets_needs_no_fact(word, shell, ok):
    errors = [e for e in _run_errors(f"ls {word}", **({"shell": shell} if shell else {})) if "which neither the command nor a fact sets" in e]
    assert (errors == []) if ok else len(errors) == 1, errors


@pytest.mark.parametrize(("value", "ok"), [
    ("$BUILD_ROOT/rows", True), ("${BUILD_ROOT}/rows", True), ("python x.py --out $BUILD_ROOT", True), ("build/rows", False), ("BUILD_ROOT/rows", False),
    ("$BUILD_ROOTS/rows", False)])
def test_a_variable_in_the_text_of_a_fact_counts_as_set(value, ok):
    spec = make_spec_2()
    spec["facts"].append({"id": "folder", "kind": "text", "value": value, "from": "assumption"})
    errors = _run_errors("ls $BUILD_ROOT/a.md", spec=copy.deepcopy(spec))
    assert (errors == []) if ok else (len(errors) == 1 and "uses $BUILD_ROOT, which neither" in errors[0]), errors
    if ok:
        def change(task):
            task["steps"][1].update(text="List.", runs=[{"command": "ls {fact:folder}"}])
        assert _completed(_changed(0, change, spec)) == []


@pytest.mark.parametrize("command", [
    "cat <<'EOF'\n$(git stash)\nEOF", "python - <<'EOF'\ngit stash\nEOF", "bash tools/run.sh <<'EOF'\ngit stash\nEOF", "A=(git stash); ls",
    "[[ a < b && git > stash ]]", "echo a \\; git stash", "echo $'it\\'s; git stash'", "echo \"a; git stash\"", "ls # it's; git stash",
    "bash tools/run.sh -c 'git stash'", "pwsh -File tools/run.ps1 -c 'git stash'", "echo \\\ngit stash", "echo ${x:-; git stash}", "command -v git stash",
])
def test_a_git_verb_in_a_text_is_no_command(command):
    assert not [e for e in _run_errors(command) if " runs `git " in e]


@pytest.mark.parametrize("command", [
    "sudo -u bob git commit", "sudo --user bob git commit", "sudo --user=bob git commit", "sudo -ubob git commit", "sudo -Eu bob git commit",
    "sudo -E git commit", "sudo -- git commit", "env -u X git commit -m a", "env -i A=1 git commit", "env -C tools git commit", "env -S 'git commit'",
    "timeout -s KILL 5 git commit", "timeout -k 5 1.5m git commit", "timeout --signal=KILL 5 git commit", "timeout 5 git commit",
    "xargs -n 1 git add", "xargs -n1 git add", "xargs -0 git add", "xargs -I @ git add @", "xargs -I@ git add @", "xargs -d x -P 2 git add",
    "nice -n 5 git commit", "nice git commit", "exec -a name git commit", "nohup git commit", "time -p git commit",
    "sudo -u bob env -u X timeout -s KILL 5 git commit",
])
def test_a_wrapper_hides_no_program(command):
    _only(_run_errors(command), f"{RUN_AT}: 'command' runs `git ")


def test_an_option_of_one_wrapper_takes_no_value_behind_another():
    for command, program in (("sudo -n git status", "git"), ("nice -n 5 git status", "git"), ("xargs -s 9 git status", "git"), ("sudo -s git status", "git")):
        assert sp._shell_scripts(command)[0][0].bare[0] == program


def test_a_check_may_register_a_new_file():
    assert _check_with(0, 0, spec=_unrun(), command="git add -N src/orchard/parse.py") == []
    assert _check_with(0, 0, spec=_unrun(), command="git add --intent-to-add src/orchard/parse.py") == []
    _only(_check_with(0, 0, spec=_unrun(), command="git add src/orchard/parse.py"), _task_error(0, ".criteria[0].checks[0]: 'command' runs `git add`"))


def test_the_forbidden_verbs_are_those_of_the_prompt_skeleton():
    text = " ".join((TEMPLATES / "orchestration.md").read_text(encoding="utf-8").split())
    found = re.search(r"The forbidden verbs: git ([\w, ]+?) \(exempt: ([^)]+)\)", text)
    assert re.split(r", | and ", found[1]) == list(sp.FORBIDDEN_VERBS)
    exempt = {verb: words for verb, words in sp.FORBIDDEN_VERBS.items() if words}
    assert found[2] == "stash list and show, clean -n, and a -N add that a Verification Command runs"
    assert exempt == {"stash": ("list", "show"), "clean": ("-n",), "add": ("-N",)}


@pytest.mark.parametrize("command", [
    "rm -r build && test ! -e build", "test -e build || rm -r build", "rm a.txt; ls", "ls src\nrm a.txt", "rm -f a.txt || true",
    "mv a.txt b.txt && cat b.txt", "cp a.txt b.txt; cat b.txt", "python tools/key.py > out.txt && cat out.txt", "cat a.txt | tee b.txt; ls",
    "find src -name '*.tmp' -delete && ls src", "Remove-Item build; Test-Path build", "git rm a.txt && ls",
    "bash -c 'rm a.txt && ls'", "sed -i s/a/b/ a.txt && cat a.txt",
])
def test_a_delete_that_is_joined_with_another_command_is_refused(command):
    _only(_run_errors(command), f"{RUN_AT}: 'command' deletes or overwrites a path and is joined with another command")


@pytest.mark.parametrize("command,refused", [
    ("cd sub && \\\nrm x", True), ("n=$(wc -l < f); (( n > 3 )) && echo ok", False), ("[[ $HOME > b ]] && ls", False), ("echo $(( 3 > 2 )) && ls", False),
    ('ls > "/dev/null" && ls', False), ("ls >| /dev/null; ls", False), ("ls > '/dev/null'; ls", False), ("ls >| out.txt; ls", True), ('ls > "out.txt" && ls', True),
    ("ls 2> err.txt; ls", True), ("ls &> out.txt; ls", True), ("ls >& out.txt; ls", True), ("ls >&2; ls", False), ("ls 2>&1; ls", False), ("ls 2>&-; ls", False),
    ("ls &>> out.txt; ls", False), ("ls < in.txt; ls", False), ("echo 'a > b'; ls", False), ("echo a \\> b; ls", False), ("ls # > b\nls", False),
    ("ls > >(cat); ls", False), ("ls | Out-File log.txt; ls", True), ("Get-Content a.md > $null; ls", False),
    ("cp -rn a b && ls", False), ("cp -r a b && ls", True), ("mv -vn a b && ls", False), ("cp -t new a && ls", True), ("cp -Sn a b && ls", True),
    ("ls | tee -ai log; ls", False), ("ls | tee -ia log; ls", False), ("ls | tee -i log; ls", True), ("ls | tee data; ls", True),
    ("ls | Out-File log.txt -Append; ls", False), ("ls | out-file -append log.txt; ls", False),
    ("find src -exec sed -i s/a/b/ @ + && ls", True), ("find . -name del && ls", False), ("find . -name rm -print && ls", False),
    ("find . -exec rm @ \\; && ls", True), ("find . -ok rm @ \\; ; ls", True), ("find . -okdir rm @ \\; ; ls", True), ("find . -execdir ls @ + && ls", False),
    ("find . -exec ls @ \\; -delete && ls", True), ("find src -exec rm @ +", False),
    ("for f in a; do cat $f; done > out.txt && cat out.txt", True), ("if ls; then ls; fi > out.txt; cat out.txt", True),
    ("case x in a) ls;; esac > out.txt; cat out.txt", True), ("{ ls; ls; } > out.txt; cat out.txt", True), ("(ls; ls) > out.txt; cat out.txt", True),
    ("for f in a; do cat $f; done > out.txt", False), ("for f in a; do cat $f; done >> out.txt && ls", False), ("(ls; ls) > out.txt", False),
    ("command -v rm || echo no", False), ("command -V rm || echo no", False), ("command -pv rm || echo no", False), ("command rm a || echo no", True),
    ("bash <<'E'\nrm a\nls\nE", True), ("echo \"$(rm a; ls)\"", True), ("pwsh -c 'Remove-Item a; ls'", True),
])
def test_only_a_joined_command_that_replaces_a_file_is_refused(command, refused):
    errors = [e for e in _run_errors(command) if "deletes or overwrites" in e]
    assert len(errors) == refused, errors


@pytest.mark.parametrize("command,refused", [
    ("grep -h row docs/a.md |\nsort > out.txt", False), ("ls src |\nxargs rm", False), ("ls src |&\nxargs rm", False), ("ls src | # the files\n\nxargs rm", False),
    ("ls src &&\nrm a", True), ("ls src ||\nrm a", True), ("ls src\nrm a", True), ("ls src |\ncat\nrm a", True), ("cat <<E |\nrow\nE\nsort > out.txt", False),
    ('for f in docs/*.md; do wc -c "$f"; done | sort -n > sizes.txt', False), ("(ls a; ls b) | sort > out.txt", False), ("{ ls a; ls b; } | sort > out.txt", False),
    ('for f in docs/*.md; do wc -c "$f"; done | sort -n > sizes.txt && cat sizes.txt', True), ("(ls a; ls b) | sort > out.txt; cat out.txt", True),
    ("(ls a; ls b) | cat | sort > out.txt", False), ("ls; (ls a; ls b) | sort > out.txt", True), ("(ls a; ls b) | while read -r f; do echo $f; done > out.txt", False),
    ("for f in a b; do rm $f; done | cat", False), ("ls | (sort; ls) > out.txt", False), ("if ls a; then ls b; fi | tee out.txt", False),
    ("find build -name '*.tmp' | while read -r f; do rm \"$f\"; done", False), ("while read -r f; do rm \"$f\"; done < list.txt", False),
    ("while IFS= read -r f || [ -n \"$f\" ]; do rm \"$f\"; done < list.txt", False), ("while read -r f\ndo\n  rm $f\ndone < list.txt", False),
    ("until read -r f; do rm $f; done", False), ("while read -r f; do rm $f; ls; done < list.txt", True), ("for f in a; do rm $f; ls; done", True),
    ("while read -r f; do rm $f; done < list.txt; ls", True), ("while read -r f; do rm $f; done < list.txt > out.txt; ls", True), ("while test -e a; do rm a; done", True),
    ("for f in a; do read -r x; rm $f; done", True), ("if test -e a; then rm a; fi", True), ("for d in a b; do for f in $d; do rm $f; done; done", False),
    ("for d in a b; do ls; for f in $d; do rm $f; done; done", True), ("ls a; for f in b; do rm $f; done", True), ("(rm a); ls", True), ("(rm a)", False),
    ("cp $(cd src && pwd)/a.md b.md", False), ('cp "$(cd src && pwd)/a.md" b.md', False), ("cp `cd src && pwd`/a.md b.md", False),
    ("diff <(cd a && ls) <(cd b && ls) > d.txt", False), ("echo $(rm a && ls)", True), ("echo $(ls) $(rm a; ls)", True), ("cp $(cd src && pwd)/a.md b.md && ls", True),
    ("cp $(ls; ls) b; ls", True), ("echo $(for f in a; do rm $f; done)", False), ("ls > $Null; ls", False), ("ls > $NULL; ls", False), ("ls > Nul; ls", False), ("ls > $Nullable; ls", True),
])
def test_only_a_command_of_another_list_entry_is_a_neighbour(command, refused):
    errors = [e for e in _run_errors(command) if "deletes or overwrites" in e]
    assert len(errors) == refused, errors


@pytest.mark.parametrize("command,refused", [
    ("perl -Mstrict -e 1", False), ("perl -Ilib -e 1", False), ("perl -I lib -e 1", False), ("perl -e -i", False), ("perl tools/a.pl -i", False),
    ("perl -Mre -e 1", False), ("perl -ne 'print if /i/' f", False), ("sed -n -e '/i/p' f", False), ("sed -fscript.sed f", False), ("sed -e i f", False),
    ("perl -pi -e 1 f", True), ("perl -i.bak -e 1 f", True), ("perl -Mstrict -pi -e 1 f", True), ("perl -0777pi -e 1 f", True), ("perl -gpi -e 1 f", True), ("perl -e 1 -pi f", True),
    ("sed -i s/a/b/ f", True), ("sed -i.bak s/a/b/ f", True), ("sed -ni p f", True), ("sed -Ei s/a/b/ f", True), ("sed s/a/b/ f -i", True),
    ("sed -e s/a/b/ --in-place=.bak f", True), ("sudo -u bob rm a", True),
])
def test_only_the_switch_i_edits_in_place(command, refused):
    errors = _run_errors(f"ls && {command}")
    if refused:
        _only(errors, f"{RUN_AT}: 'command' deletes or overwrites a path and is joined with another command")
    else:
        assert errors == []


@pytest.mark.parametrize("command", [
    "rm -r build", "test ! -e build", "ls src | xargs rm", "rm $(cat list.txt)", "python tools/key.py > out.txt", "python tools/key.py 2>/dev/null && ls",
    "python tools/key.py >/dev/null 2>&1 && ls", "python tools/key.py >> out.txt && ls", "echo 'rm a' && ls", "cat a.txt | tee -a b.txt; ls",
    "cp -n a.txt b.txt && ls", "for f in a b; do rm $f; done", "ls src && python tools/key.py",
])
def test_a_delete_of_its_own_and_a_join_without_one_pass(command):
    assert _run_errors(command) == []


@pytest.mark.parametrize("command,text,ok", [
    ("pip install pandas", "Run the checks.", False), ("pip install pandas", "Install pandas.", True),
    ("pip install pandas", "Install the packages.", False), ("pip install pandas", "Use pandas.", False),
    ("python -m pip install --upgrade 'pandas>=2'", "Install pandas 2.", True), ("python -m pip install pandas", "Run it.", False),
    ("npm ci", "Install the locked packages.", True), ("npm ci", "Build it.", False), ("uv pip install rich", "Print it.", False),
    ("pip install -r tools/requirements.txt", "Install the packages of requirements.txt.", True),
    ("claude plugin install press", "Load it.", False), ("pip uninstall pandas", "Run it.", False), ("Install-Module Press", "Run it.", False),
    ("pip list", "Run it.", True), ("npm run install-hooks", "Run it.", True), ("grep install docs/a.md", "Run it.", True),
])
def test_an_install_stands_in_the_text_of_its_step(command, text, ok):
    errors = _run_errors(command, text)
    if ok:
        assert errors == []
    else:
        _only(errors, f"{RUN_AT}: 'command' installs, updates or removes a package")


@pytest.mark.parametrize("command,text,ok", [
    ("pip \\\ninstall x", "Run the checks.", False), ("pip install pandas > log.txt", "Install pandas.", True), ("pip install pandas 2>&1", "Install pandas.", True),
    ("bash <<'E'\npip install pandas\nE", "Run it.", False), ("echo \"pip install x\"", "Run it.", True), ("find . -exec pip install @ +", "Run it.", False),
])
def test_an_install_is_read_as_the_shell_reads_it(command, text, ok):
    errors = [e for e in _run_errors(command, text) if "installs, updates or removes" in e]
    assert len(errors) == (not ok), errors


@pytest.mark.parametrize("command,text,ok", [
    ("npm --prefix web ci", "Build it.", False), ("npm --prefix web ci", "Install the locked packages.", True), ("npm --prefix web install left-pad", "Install it.", False),
    ("npm --prefix web install left-pad", "Install left-pad.", True), ("yarn --cwd web add left-pad", "Build it.", False), ("uv --directory tools sync", "Build it.", False),
    ("pnpm -C web add left-pad", "Build it.", False), ("pnpm --dir web install", "Build it.", False), ("uv --project tools add rich", "Build it.", False),
    ("npm --prefix=web ci", "Build it.", False), ("make -C web install", "Build it.", False), ("make -n install", "Build it.", False), ("npm -w web install left-pad", "Build it.", False),
    ("pnpm -w add left-pad", "Build it.", False), ("python -m pip --proxy http://a install x", "Build it.", False), ("uv --project tools pip install rich", "Install rich.", True),
    ("yarn add --cwd web left-pad", "Install left-pad.", True), ("npm --prefix install run build", "Build it.", True), ("npm --prefix web run build", "Build it.", True),
    ("make -C web deploy", "Build it.", True),
])
def test_an_option_with_a_value_hides_no_install(command, text, ok):
    errors = [e for e in _run_errors(command, text) if "installs, updates or removes" in e]
    assert len(errors) == (not ok), errors


@pytest.mark.parametrize("command,refused", [
    ("uv add evil", True), ("uv add --workspace evil", True), ("pnpm add --workspace evil", True), ("pnpm --workspace add evil", True), ("npm install --workspace web left-pad", False),
    ("npm --workspace web install left-pad", False), ("npm install -w web left-pad", False), ("pnpm add -F web left-pad", False), ("npm install --workspace web evil", True),
    ("conda install -C evil", True), ("mamba install -C evil", True), ("conda install -n web -c forge left-pad", False), ("dnf install -C evil", True), ("dnf -C install evil", True), ("yum install -C evil", True),
    ("uv add -n evil", True), ("poetry add -n evil", True), ("npm install -n evil", True), ("cargo add -n evil", True), ("brew install -n evil", True), ("go install -n evil", True), ("dotnet add -n evil", True),
    ("choco install -n evil", True), ("choco install -i evil", True), ("apk add -i evil", True), ("brew install -i evil", True), ("winget install -i evil", True), ("winget install --name evil", True),
    ("pnpm update -i evil", True), ("yarn add -i evil", True), ("bun update -i evil", True), ("scoop install -i evil", True), ("make install -n evil", True), ("make install -i evil", True), ("make install -t evil", True),
    ("pip install -i http://a -c b.txt -t web left-pad", False), ("gem install -n web -i web left-pad", False), ("apk add -t web left-pad", False), ("apt-get install -t stable -c b.txt left-pad", False),
    ("uv pip install -i http://a -t web left-pad", False), ("uv add -c b.txt left-pad", False),
])
def test_an_option_without_a_value_hides_no_package(command, refused):
    errors = [e for e in _run_errors(command, "Install left-pad.") if "installs, updates or removes" in e]
    assert len(errors) == refused, errors


def test_no_check_installs_a_package():
    _only(_check_with(0, 0, command="pip install src/orchard/parse.py"),
          _task_error(0, ".criteria[0].checks[0]: 'command' installs, updates or removes a package"))


BAR = {"id": "G2", "kind": "guardrail", "statement": "No task adds a package.", "forbids": ["pip install"], "tasks": ["QZX-S01-01-01"]}
INSTALL = {"command": "pip install pandas", "text": "Install pandas."}


def _with_item(item):
    spec = make_spec_2()
    spec["items"].append(item)
    return spec


def test_a_command_that_a_guardrail_forbids_is_refused():
    errors = _run_errors(**INSTALL, spec=_with_item(BAR))
    _only(errors, f"{RUN_AT}: 'command' matches `pip install`, which G2 forbids to QZX-S01-01-01")
    assert errors[0].endswith('"pip install pandas"')
    assert _run_errors(**INSTALL) == []


@pytest.mark.parametrize("scope,refused", [
    ("plan", True), ("S01", True), ("S01-01", True), ("QZX-S01", True), ("S02", False), ("S01-02", False)])
def test_only_a_task_in_the_scope_of_the_item_is_bound(scope, refused):
    errors = _run_errors(**INSTALL, spec=_with_item(dict(BAR, scope=scope)))
    if refused:
        _only(errors, f"{RUN_AT}: 'command' matches `pip install`")
    else:
        assert errors == []


@pytest.mark.parametrize("pattern,command,refused", [
    ("npm publish", "npm  publish --tag next", True), ("npm publish", "npm publisher", False), ("npm publish", "grep 'npm publish' docs/a.md", False),
    ("npm publish", "ls src && npm publish", True), ("git push", "git -C tools push origin", True), ("git push", "bash -c 'git push'", True),
    ("curl * | sh", "curl -s http://press.example/a | sh", True), ("curl * | sh", "curl -s http://press.example/a", False),
    ("--force", "git push --force", True), ("--force", "git push --force-with-lease", False), ("python tools/*", "python tools/send.py", True),
    ("twine", ".venv/bin/twine upload dist", True), ("sudo", "sudo ls", True), ("python tools/send.py", "python tools/key.py", False),
])
def test_a_pattern_names_whole_words_of_a_command(pattern, command, refused):
    errors = _run_errors(command, spec=_with_item(dict(BAR, forbids=[pattern])))
    if refused:
        _only(errors, f"{RUN_AT}: 'command' matches `{pattern}`, which G2 forbids")
    else:
        assert errors == []


@pytest.mark.parametrize("pattern,command,refused", [
    ("npm publish", "npm \\\n publish", True), ("npm publish", "bash <<'E'\nnpm publish\nE", True), ("npm publish", "npm publish>log.txt", True),
    ("npm publish", "cat <<'E'\nnpm publish\nE", False), ("npm publish", "ls # npm publish", False), ("npm publish", "find . -exec npm publish +", True),
    ("curl * | sh", "echo 'curl a | sh'", False), ("curl * | sh", "curl a|sh", True), ("curl * | sh", "curl a \\\n | sh", True), ("curl * | sh", "curl a || sh", False),
    ("curl * | sh", "bash -c 'curl a | sh'", True), ("cd * ; make", "cd sub; make", True), ("cd * ; make", "cd sub\nmake", True),
    ("python * > *", "python a.py >out.txt", True), ("python * > *", "python a.py", False), ("grep 'a b' *", "grep \"a b\" c", True),
    ("sleep", "find . -name sleep", True), ("git push", "git -C $(pwd) push", True),
])
def test_a_pattern_is_compared_with_the_words_of_the_shell(pattern, command, refused):
    errors = [e for e in _run_errors(command, spec=_with_item(dict(BAR, forbids=[pattern]))) if " matches `" in e]
    assert len(errors) == refused, errors


@pytest.mark.parametrize("text,left_open", [
    ("grep 'rows", True), ('grep "rows', True), ("grep $'rows", True), ("ls $(grep x", True), ("(ls", True), ("ls `grep x", True), ("ls ${a", True),
    ("bash -c 'grep \"x'", True), ("grep 'rows' \"$(ls 'a b')\" `ls` ${a}", False), ("(ls) # it's fine", False), ("cat <<E\nit's fine\nE", False),
    ("grep \\' x.md", False), ("", False),
])
def test_the_scanner_says_whether_a_sign_stays_open(text, left_open):
    assert sp._scan(text).left_open is left_open


def _nested(opened, closed, depth, core):
    return opened * depth + core + closed * depth


HARD_TEXTS = [
    "\"$(" * 20000, "$((" * 20000, "((" * 20000, "${a:-" * 20000, "`" * 20001, "'" * 20001, "\"" * 20001, "\\" * 20001, "<<E " * 9000 + "\nx",
    "eval " * 20000, "sudo " * 20000, "env -S env " * 9000, "find -exec " * 9000, "bash -c " * 9000, "[[ " * 20000, "a=(" * 20000, "<(" * 20000,
    "{ " * 20000, "if " * 20000, "for a in b; do " * 5000, "a" * 100000, "1" * 100000, "$a" * 30000, "$a " + " " * 100000, "#" * 100000, "a > " * 20000,
    "\"$((\" " * 9000, "$((a) b) " * 9000, "(( ' " * 9000, "cat <<E\n$(\nE\n" * 5000, "x[" * 20000, "a=" * 20000, "\n" * 50000, "git -C a " * 9000, "$(cd a; " * 9000,
    "rm a; " * 9000, "rm a | " * 9000, "cd a; " * 9000, "pushd a; " * 9000, "\t" * 50000, "<<-E\n" + "\t" * 50000,
    _nested('eval "$(', ')"', 60, "ls"), _nested("$(", ")", 5000, "ls"), _nested("(", ")", 5000, "ls"), _nested("`", "`", 5000, "ls"),
    _nested("bash <<E\n$(", ")\nE\n", 60, "ls"),
]


def _time_to_read(text):
    """The seconds of the processor that the readers of a command need for a text, so that a busy machine adds little."""
    started = time.process_time()
    sp._scan(text)
    sp._shell_scripts(text)
    sp._counts_alike(text, text, None)
    sp._prints_count(text)
    sp._judges_nothing(text)
    sp._lint_shell(text, "run", "", [], {})
    sp._bars(text, {}, {"plan": {"items": [{"forbids": ["npm *", "curl * | sh"]}]}, "config": NO_MAKE})
    return time.process_time() - started


@pytest.mark.parametrize("text", HARD_TEXTS, ids=range(len(HARD_TEXTS)))
def test_a_long_text_of_open_signs_is_read_in_one_pass(text):
    # One pass takes twice as long for twice the text. A reader that starts again at each sign takes four times as long.
    spent = _time_to_read(text)
    assert spent < 4 or spent < 3 * _time_to_read(text[:len(text) // 2])


def test_no_text_ends_the_scanner_in_a_traceback():
    signs = ["'", '"', "\\", "\n", "$(", "$((", "((", "))", ")", "(", "`", "${", "}", "{", "[[", "]]", "<<E", "<<'E'", "<<-E", "E", "<<<", "<", ">", ">|", ">&", "&>",
             "|", "||", "&", "&&", ";", ";;", "#", "$", "$x", "$env:A", "=", "x=", "x=(", " ", " ", " ", "\t", "\r\n", "git", "stash", "-C", "cd", "popd", "bash", "-c", "pwsh", "-Command",
             "env", "-S", "timeout", "command", "-v", "find", "-exec", "+", "for", "do", "done", "read", "printf", "getopts", "eval", "sudo", "grep", "-m", "--", "$'", "\0", "\u2013"]
    chance = random.Random(20)
    for _ in range(4000):
        text = "".join(chance.choice(signs) for _ in range(chance.randrange(1, 25)))
        found = sp._scan(text)
        assert all(isinstance(word, str) for part in found.parts for word in part.typed), text
        for rule in (sp._program, sp._prints_count, sp._counted_by, sp._shell_scripts, sp._judges_nothing):
            rule(text)
        assert sp._counts_alike(text, text, None), text
        assert isinstance(_run_errors(text, config=NO_MAKE), list) if chance.random() < 0.02 else True


def test_each_command_of_a_task_and_a_fact_is_compared():
    spec = _with_item(dict(BAR, forbids=["grep -rlc", "wc -c", "python -m pytest"]))
    starts = ["plan.facts[0]", _task_error(0, ".criteria[0].checks[0]"), _task_error(0, ".claims[0]")]
    errors = sp.lint_spec(spec, TEMPLATES)
    assert len(errors) == 3
    for start in starts:
        assert any(e.startswith(f"{start}: 'command' matches") for e in errors), (start, errors)
    outside = _with_item(dict(BAR, forbids=["wc -c"], scope="S01"))
    assert sp.lint_spec(outside, TEMPLATES) == []


def test_the_commands_of_an_effect_are_compared():
    def errors_of(pattern):
        def lint(spec):
            spec["items"].append(dict(BAR, forbids=[pattern]))
            return sp.lint_spec(spec, TEMPLATES)
        return _effect_errors(dict(PAID, **UNDO), lint=lint)
    _only(errors_of("git diff"), f"{EFFECT_AT}.before: 'command' matches `git diff`")
    _only(errors_of("cmp"), f"{EFFECT_AT}: 'control' matches `cmp`, which G2 forbids")
    _only(errors_of("cp"), f"{EFFECT_AT}: 'undo' matches `cp`, which G2 forbids")


def test_forbids_stands_on_a_rule_a_constraint_or_a_guardrail_with_a_known_scope():
    _only(_item_errors(dict(BAR, kind="risk", settled_by="nothing")), "plan.items[2]: 'forbids' belongs to an item of the kind")
    _only(_item_errors(dict(BAR, scope="the press")), "plan.items[2]: 'scope' must be `plan`, a sprint such as `S02`")
    assert _item_errors(dict(BAR, kind="constraint")) == []


def test_a_repository_of_the_config_forbids_a_command_there():
    config = {"repos": [{"path": ".", "forbids": ["npm publish"]}, {"path": "tools/press", "forbids": ["git push"]}]}
    _only(_run_errors("npm publish", config=config), f"{RUN_AT}: 'command' matches `npm publish`, which config.repos[0] forbids")
    for command, more in (("git push", {"folder": "tools/press"}), ("git -C tools/press push", {}), ("cd tools/press && git push", {}),
                          ("git push", {"folder": "tools/press/src"})):
        _only(_run_errors(command, config=config, **more), f"{RUN_AT}: 'command' matches `git push`, which config.repos[1] forbids")
    # The entry with the longest path decides, so the list of the root does not hold below it.
    for command, more in (("git push", {}), ("npm publish", {"folder": "tools/press"}), ("git push", {"folder": "tools/presses"})):
        assert _run_errors(command, config=config, **more) == []


NO_MAKE = {"repos": [{"path": ".", "forbids": ["make *"]}, {"path": "sub", "forbids": ["npm *"]}]}


@pytest.mark.parametrize("command", [
    "git -C C:/other make x", "cd C:/other && make x", "cd ~/other && make x", "cd .. && make x", "cd ../other && make x", "cd C:\\other && make x",
    "cd 'C:\\other' && make x", "cd ..\\other && make x", "cd ~ && make x", "cd && make x", "cd ~bob && make x", 'cd "$HOME/other" && make x',
    "cd ${HOME}/other && make x", "cd /other && make x", "cd sub/../.. && make x", "cd /other/a && cd .. && make x", "cd ~/a/.. && make x",
    "cd /other >/dev/null && make x", "Set-Location C:/other; make x", "cd C:/.. && make x",
])
def test_a_folder_outside_the_project_is_below_no_entry(orchard, command):
    assert _run_errors(command, config=NO_MAKE) == []
    assert sp.lint_spec(_changed(0, lambda task: task["steps"][1].update(text="Run it.", runs=[{"command": command}])), TEMPLATES, orchard.root,
                        config={**orchard.config, **NO_MAKE}) == []


@pytest.mark.parametrize("command", [
    "make x", "cd docs && make x", "cd docs/.. && make x", "cd ./docs >/dev/null && make x", "cd ../{name} && make x", "cd {root} && make x",
    "cd '{root}/docs' && make x", "git -C {root}/docs make x", "cd /other && cd {root} && make x", "cd /other && cd - && make x",
    "pushd /other && popd && make x", "make x && cd /other", "cd $(git rev-parse --show-toplevel) && make x",
])
def test_a_path_below_the_project_root_is_inside_in_each_spelling(orchard, command):
    command = command.replace("{root}", orchard.root.as_posix()).replace("{name}", orchard.root.name)
    spec = _changed(0, lambda task: task["steps"][1].update(text="Run it.", runs=[{"command": command}]))
    _only(sp.lint_spec(spec, TEMPLATES, orchard.root, config={**orchard.config, **NO_MAKE}), f"{RUN_AT}: 'command' matches `make *`, which config.repos[0]")


WEB = {"repos": [{"path": ".", "forbids": ["go test *"]}, {"path": "web", "forbids": ["make *", "npm *", "yarn publish", "uv publish", "tar *"]}]}


@pytest.mark.parametrize("command,refused", [
    ("make -C web deploy", True), ("npm --prefix web publish", True), ("make deploy -C web", True), ("make -Cweb deploy", True), ("make --directory=web deploy", True),
    ("npm --prefix=web publish", True), ("yarn --cwd web publish", True), ("uv --directory web publish", True), ("cd web && make -C sub x", True), ("cd sub && make -C ../web x", True),
    ("make -C . -C web x", True), ("env -C web make deploy", True), ("sudo -D web make deploy", True), ("make -C $(pwd) x", False),
    ("make deploy", False), ("make -C docs deploy", False), ("make -C webs deploy", False), ("make -C web/.. deploy", False), ("cd web && make -C .. x", False),
    ("npm run x -- --prefix web", False), ("grep -C web x", False), ("go -C docs test ./...", True), ("go -C web test ./...", False),
])
def test_a_folder_option_names_the_folder_of_the_program(command, refused):
    errors = [e for e in _run_errors(command, config=WEB) if " matches `" in e]
    assert len(errors) == refused, errors


OTHER = {"repos": [{"path": "other", "forbids": ["make *", "tar *", "just *", "npm *", "uv *", "uv publish", "poetry *", "cargo *", "cargo build"]}]}


def _bars_in_other(command):
    return len([e for e in _run_errors(command, config=OTHER) if " matches `" in e])


@pytest.mark.parametrize("command,refused", [
    ("make build > other/log", True), ("make -C libs build > other/log", True), ("make -C libs build 2>> other/log", True), ("make -C libs build < other/list", True),
    ("npm --prefix libs run build > other/log", True), ("env -C libs make build > other/log", True), ("cd other && make -C ../libs build > log", True), ("cd libs && make -C sub build > ../other/log", True),
    ("make -C libs build > log", False), ("make -C libs build > libs/other/log", False), ("cd other && make -C ../libs build 2>&1", False), ("cd other && make -C ../libs build >/dev/null 2>&1", False),
    ("cd other && make -C ../libs build > ../log", False), ("env -C libs bash -c 'make build > other/log'", False), ("env -C other bash -c 'make -C ../libs build > log'", True),
    ("make -C libs build > $(cat other/name)", False),
])
def test_the_shell_opens_a_redirect_in_its_own_folder(command, refused):
    assert _bars_in_other(command) == refused


@pytest.mark.parametrize("command,refused", [
    ("tar -xf other/a.tar", True), ("tar -xf other/a.tar -C libs", True), ("tar -C libs -xf other/a.tar", True), ("tar -xzfother/a.tar -C libs", True), ("tar -x --file=other/a.tar -C libs", True),
    ("tar -x -C libs --file other/a.tar", True), ("tar xf other/a.tar -C libs", True), ("tar xfC other/a.tar libs", True), ("cd other && tar -xf a.tar -C ../libs", True), ("cd other && tar xf a.tar -C ../libs", True),
    ("tar -cf x.tar other/src -C libs b", True), ("tar -cf x.tar -C libs a -C ../other b", True), ("tar -xzC other -f a.tar", True), ("tar xfC a.tar other", True), ("tar -cf x.tar -C other a -C ../libs b", True),
    ("tar -xf a.tar -C libs", False), ("tar -cf x.tar -C libs other/src", False), ("cd other && tar -xf ../a.tar -C ../libs", False), ("env -C libs tar -xf other/a.tar -C sub", False),
    ("cd other && tar -xf - -C ../libs", False), ("tar -xvfC other", False), ("tar", False),
    ("just -d libs -f other/justfile x", True), ("just --justfile=other/justfile --working-directory libs x", True), ("just -d libs -f justfile x", False), ("make -C libs -f other/Makefile x", False),
])
def test_a_program_opens_its_first_file_before_it_changes_the_folder(command, refused):
    assert _bars_in_other(command) == refused


@pytest.mark.parametrize("command,refused", [
    ("uv run x other/a.py", True), ("uv run --project tools x other/a.py", True), ("uv run --project other x", True), ("uv run --project=other x", True), ("uv --project other sync", True),
    ("uv --directory other run x", True), ("uv --directory libs --project ../other run x", True), ("poetry -P tools run x other/a.py", True), ("poetry --project other run x", True), ("poetry -Pother run x", True),
    ("poetry -C other run x", True), ("cargo --manifest-path=other/Cargo.toml test", True), ("cargo test --manifest-path other/Cargo.toml", True),
    ("uv run --project tools x a.py", False), ("uv --directory libs --project other run x", False), ("uv --directory libs run x other/a.py", False), ("uv --project $(pwd) run x", False),
    ("poetry -C libs run x other/a.py", False), ("cargo --manifest-path=libs/Cargo.toml test", False), ("npm --prefix other run x", True), ("npm --prefix libs run x other/a.js", False),
])
def test_an_option_that_selects_a_project_keeps_the_folder(command, refused):
    assert _bars_in_other(command) == refused


def test_a_pattern_sees_no_option_that_selects_a_project():
    for command in ("uv --project other publish", "cargo --manifest-path=other/Cargo.toml build"):
        assert _bars_in_other(command) == 2


@pytest.mark.parametrize("command,powershell,refused", [
    ("cd tools\\press; npm publish", {"shell": "powershell"}, True), ("cd tools\\press; npm publish", {}, False), ("cd 'tools\\press'; npm publish", {"shell": "pwsh"}, True),
    ('cd "tools\\press\\"; npm publish', {"shell": "PowerShell"}, True), ("Set-Location .\\tools\\press\\; npm publish", {"shell": "powershell"}, True),
    ("npm --prefix tools\\press publish", {"shell": "powershell"}, True), ("cd tools\\press; npm `\n publish", {"shell": "powershell"}, True),
    ("cd tools\\pressed; npm publish", {"shell": "powershell"}, False), ("bash -c 'cd tools\\press; npm publish'", {"shell": "powershell"}, False),
])
def test_a_backslash_parts_folders_when_the_shell_is_powershell(command, powershell, refused):
    config = {"repos": [{"path": "tools/press", "forbids": ["npm publish"]}]}
    for more, on_task in ((powershell, {}), ({}, powershell)):  # the shell of the task holds for its commands too
        spec = _changed(0, lambda task, on_task=on_task: task.update(on_task))
        errors = [e for e in _run_errors(command, spec=spec, config=config, **more) if " matches `" in e]
        assert len(errors) == refused, errors


def test_a_repository_beside_the_project_has_an_entry_of_its_own(orchard):
    config = {**orchard.config, "repos": [{"path": "../press", "forbids": ["make *"]}]}
    beside = (orchard.root.parent / "press").as_posix()
    for command, refused in ((f"cd {beside}/src && make x", True), ("cd ../press && make x", True), ("cd ../presses && make x", False), ("make x", False)):
        spec = _changed(0, lambda task, command=command: task["steps"][1].update(text="Run it.", runs=[{"command": command}]))
        errors = sp.lint_spec(spec, TEMPLATES, orchard.root, config=config)
        assert len(errors) == refused, (command, errors)


@pytest.mark.parametrize("command,folders", [
    ("(cd sub && x) && y", ["", "sub", ""]), ("(cd sub && x); x", ["", "sub", ""]), ("echo $(cd sub && ls); y", ["", "", "sub", ""]),
    ("cd sub && y", ["", "sub"]), ("(cd a && (cd b && x) && y) && z", ["", "a", "a/b", "a", ""]), ("echo `cd sub && ls`; y", ["", "", "sub", ""]),
    ("cd sub && (x) && y", ["", "sub", "sub"]), ("{ cd sub; x; }; y", ["", "sub", "sub"]), ("f() { cd sub; }; y", ["", "", "sub"]),
    ("(cd sub && echo $((2*(1+n))) && x); y", ["", "sub", "sub", ""]), ("cd sub | cat; y", ["", "", ""]), ("ls | cd sub; y", ["", "", ""]),
    ("cd sub && ls | cat; y", ["", "sub", "sub", "sub"]), ("cd sub & y", ["", ""]), ("cd a; cd b && ls & y", ["", "a", "a/b", "a"]),
    ("(cd sub; x", ["", "sub"]), ("cd sub; x) ; y", ["", "sub", "sub"]), ("pushd a; popd; y", ["", "a", ""]),
])
def test_the_folder_of_a_subshell_ends_with_it(command, folders):
    ((*parts,),) = sp._shell_scripts(command)
    assert [part.folder.rstrip("/") for part in parts] == folders


def test_a_subshell_between_double_quotes_keeps_its_folder_too():
    _line, script = sp._shell_scripts('echo "$(cd sub && ls) $(y)"')
    assert [(part.bare[0], part.folder.rstrip("/")) for part in script] == [("cd", ""), ("ls", "sub"), ("y", "")]


@pytest.mark.parametrize("command,pattern", [
    ("(cd sub && x) && make y", "make *"), ("(cd sub && npm test); npm test", "npm *"), ("echo $(cd sub && ls); make y", "make *"),
    ("echo `cd sub && ls`; make y", "make *"), ("cd sub && make y", None),
])
def test_a_command_behind_a_subshell_runs_in_the_folder_before_it(command, pattern):
    errors = _run_errors(command, config=NO_MAKE)
    if pattern:
        _only(errors, f"{RUN_AT}: 'command' matches `{pattern}`")
    else:
        assert errors == []


def test_no_wrong_value_of_a_verdict_or_a_forbidden_command_ends_in_a_traceback():
    def full():
        spec = _with_item(dict(BAR, scope="S01"))
        spec["facts"].append({"id": "grades", "kind": "words", "from": "assumption", "outcomes": _outcomes("PASS", *BAD_WORDS)})
        task = spec["sprints"][0]["sessions"][0]["tasks"][0]
        task["verdicts"] = [dict(VERDICT, name="Class", second="QZX-S01-01-02", controls=CONTROLS)]
        task["claims"] = [dict(SOURCED)]
        task["outputs"][1].update(rows=["Class: >= 1"])
        task["outputs"][1]["holds"].append(dict(STATUS, kind="column"))
        task["criteria"][1]["outcomes"] = _outcomes("PASS", *BAD_WORDS)
        task["steps"][1]["runs"] = [{"command": "cd tools && git push", "folder": "src"}]
        return copy.deepcopy(spec)

    config = {"repos": [{"path": "tools", "forbids": ["npm publish"]}]}
    assert sp.lint_spec(full(), TEMPLATES, config=config) == []
    paths = [p for p in _paths_of(full()) if {"items", "facts", "verdicts", "claims", "outputs", "steps", "criteria", "mode"} & set(p)]
    assert len(paths) > 80
    for path in paths:
        for value in (None, 7, True, "", "x", "'", "git -C", "\"$(", [], [[]], [{}], {}, {"kind": []}):
            spec = full()
            owner = spec
            for part in path[:-1]:
                owner = owner[part]
            owner[path[-1]] = value
            assert isinstance(sp.lint_spec(spec, TEMPLATES, config=config), list), (path, value)
    for entry in (None, 7, {"path": 7, "forbids": 7}, {"path": "", "forbids": ["", 3]}, {"forbids": ["x"]}, {"path": "/x", "forbids": ["*"]}):
        assert isinstance(sp.lint_spec(full(), TEMPLATES, config={"repos": [entry]}), list), entry
