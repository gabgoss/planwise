"""Tests for scripts/plan_named_files.py: the files that a command reads."""

import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import test_plan_fields as base
from test_plan_fields import _one, _write
from test_plan_output_rules import IF_FAILS, LATE, _runs

# pytest finds a fixture by its name in the module of the test.
sample = base.sample


def _read_errors(sample):
    return [error for error in sample.errors() if "the command reads" in error]


def _check(sample, command, **more):
    """The report task has this check beside its own."""
    sample.report["criteria"][0]["checks"][1:] = [{"command": command, "expect": ["exit 0"], "fails_on": "today", "proves": ["Outputs/report.md"], **more}]
    return _read_errors(sample)


def test_a_command_with_a_variable_in_the_place_of_its_file_is_refused(sample):
    _one(_check(sample, "wc -c $TARGET"), f"{LATE}.criteria[0].checks[1]: the command reads $TARGET, and nobody can name this file before the run", "in `reads`")
    assert _check(sample, "wc -c $TARGET", reads=["docs/orchard-guide.md"]) == []
    assert len(_check(sample, "wc -c $TARGET", reads=["none"])) == 1


@pytest.mark.parametrize("command", [
    "wc -c $TARGET", 'wc -c "${TARGET}"', "wc -l docs/*.md", "cat docs/[a-m]*.md | wc -l", "wc -c $(git ls-files docs)", "wc -c `git ls-files docs`", "cat < $TARGET", "grep -c x $DIR/a.md", 'python tests/test_parse.py "$DIR/a.md"',
    "cd $DIR && wc -l a.md", "python -m pytest tests/test_*.py", "while read f; do wc -c \"$f\"; done < docs/orchard-guide.md", "for f in docs/*.md; do wc -c $f; done", "git diff {base} -- 'docs/*.md'"])
def test_a_file_that_nobody_can_name_is_refused(sample, command):
    errors = _check(sample, command)
    assert errors and all("nobody can name this file" in error for error in errors), errors


@pytest.mark.parametrize("command", [
    "wc -c docs/orchard-guide.md", "F=docs/orchard-guide.md; wc -c $F", 'for f in docs/orchard-guide.md docs/index-notes.md; do wc -c "$f"; done', "cd docs && wc -l orchard-guide.md", "grep -rc 'x' src", "grep -c '$TARGET' docs/orchard-guide.md",
    "awk '{print $1}' docs/orchard-guide.md", "sed -n 's/a.md/b.md/p' docs/orchard-guide.md", "find docs -name '*.md' | xargs wc -l", "find docs -name '*.md' -exec wc -l {} +", "python -m pytest tests/test_parse.py::test_row", "head -n 3 docs/orchard-guide.md",
    "test ! -e docs/late.md", "wc -c Outputs/report.md", "wc -l docs/parse-notes.md", "git log --oneline origin/main", "curl https://example.org/a.md", "python tests/test_parse.py --out docs/none.md", "git show {base}:docs/none.md", "python -c 'open(\"docs/none.md\")'",
    "echo docs/none.md", "cat docs/orchard-guide.md | wc -l -", "wc -c /dev/null", "npm install left/pad.js", "grep -c x --include='*.md' -r docs", "sort -t , -k 2 docs/orchard-guide.md", "python {plugin_root}/scripts/any.py", "wc -l ./docs/../docs/orchard-guide.md",
    "git diff {base} -- docs/orchard-guide.md", "[ $(wc -l < docs/orchard-guide.md) -gt 3 ]", "printf '%s' $HOME", "tr a-z A-Z < docs/orchard-guide.md", "jq '.a' docs/orchard-guide.md", "wc -c '{fact:guide}'"])
def test_a_command_whose_files_exist_passes(sample, command):
    sample.spec["facts"].append({"id": "guide", "kind": "name", "value": "docs/orchard-guide.md", "from": "assumption"})
    assert _check(sample, command) == []


@pytest.mark.parametrize(("command", "path"), [
    ("wc -c docs/guide.md", "docs/guide.md"), ("grep -rc x srcs", "srcs"), ("cat < docs/guide.md", "docs/guide.md"), ("python tools/guide.py", "tools/guide.py"), ("python tests/test_parse.py docs/guide.md", "docs/guide.md"),
    ("python -m pytest tests/test_guide.py::test_a", "tests/test_guide.py"), ("F=docs/guide.md; wc -c $F", "docs/guide.md"), ("cd docs && wc -l guide.md", "guide.md"), ("git diff {base} -- docs/guide.md", "docs/guide.md"), ("cp docs/guide.md Outputs/report.md", "docs/guide.md"),
    ("python tests/test_parse.py --config=docs/guide.json", "docs/guide.json"), ("bash -c 'wc -c docs/guide.md'", "docs/guide.md"), ("bash tools/guide.sh", "tools/guide.sh")])
def test_a_file_that_does_not_stand_in_the_folder_is_refused(sample, command, path):
    _one(_check(sample, command), f"the command reads {path} from the folder ", "neither the disk nor an output of this or an earlier task holds it there. No file has this name")


def test_the_message_prints_the_right_path_of_a_file_in_another_folder(sample):
    _one(_check(sample, "wc -c orchard-guide.md"), "from the folder ., and", "The right path from this folder is docs/orchard-guide.md")
    _one(_check(sample, "wc -c docs/orchard-guide.md", folder="tests"), "from the folder tests, and", "The right path from this folder is ../docs/orchard-guide.md")
    assert _check(sample, "wc -c ../docs/orchard-guide.md", folder="tests") == []
    _write(sample.root, "src/orchard-guide.md")
    _one(_check(sample, "wc -c orchard-guide.md"), "2 files have this name: docs/orchard-guide.md, src/orchard-guide.md")


def test_a_glob_needs_a_read_that_it_matches(sample):
    for reads, count in ((["docs/orchard-guide.md"], 0), (["docs/"], 0), (["src/orchard/index.py"], 1)):
        assert len(_check(sample, "wc -l docs/*.md", reads=reads)) == count, reads


def test_a_run_takes_the_reads_of_its_own_step(sample):
    _runs(sample, "wc -c $TARGET")
    assert _read_errors(sample) == []
    sample.report["steps"].append({"text": "Count.", "runs": [{"command": "wc -c $TARGET"}], "if_fails": IF_FAILS})
    _one(_read_errors(sample), f"{LATE}.steps[1].runs[0]: the command reads $TARGET", "in `reads` of the step")


def test_a_file_of_a_later_task_is_named_with_its_writer(sample):
    sample.task["criteria"][0]["checks"].append({"command": "wc -l Outputs/report.md docs/late.md", "expect": ["exit 0"], "fails_on": "today", "proves": ["src/orchard/parse.py"]})
    sample.spec["sprints"][0]["sessions"][1]["tasks"][0]["outputs"].append({"path": "docs/late.md", "action": "create"})
    errors = _read_errors(sample)
    assert len(errors) == 2 and "The later task QZX-S01-02-01 writes it" in errors[1]


def test_the_command_of_a_fact_and_of_a_rule_is_tested_too(sample):
    sample.spec["facts"][0]["command"] = "wc -c docs/notes.md"
    sample.spec["items"][1]["check"]["command"] = "grep -c x docs/notes.md"
    errors = _read_errors(sample)
    assert [error.partition(": ")[0] for error in errors] == ["plan.facts[0]", "plan.items[1].check"]


def test_a_task_that_has_started_may_have_moved_its_files(sample):
    sample.task["claims"][0]["command"] = "grep -c x docs/gone.md"
    assert len(_read_errors(sample)) == 1
    base._recovery(sample, "IN_PROGRESS", "PENDING")
    assert _read_errors(sample) == []


# ---- the words that are no file

HERE = "python - <<'EOF'\nprint(1)\nEOF"


@pytest.mark.parametrize("command", [
    HERE, "cat <<'EOF' | wc -l\ndocs/none.md\nEOF", "cat <<-EOF | wc -l\n\tdocs/none.md\n\tEOF", "wc -c <<< abc", "wc -c <<< docs/none.md", "wc -c <<< \"$TARGET\"", "wc -c 0< docs/orchard-guide.md",
    "wc -c docs/orchard-guide.md <<< abc"])
def test_a_text_that_the_command_brings_along_is_no_file(sample, command):
    assert _check(sample, command) == []


@pytest.mark.parametrize(("command", "path"), [
    ("wc -c 0< docs/none.md", "docs/none.md"), ("wc -c < docs/none.md", "docs/none.md"), ("wc -c docs/none.md <<< abc", "docs/none.md"), ("python tools/none.py <<'EOF'\nprint(1)\nEOF", "tools/none.py")])
def test_a_file_beside_such_a_text_is_still_read(sample, command, path):
    _one(_check(sample, command), f"the command reads {path} from the folder ")


@pytest.mark.parametrize("command", [
    "jq --arg a b '.x' docs/orchard-guide.md", "jq --argjson a 1 '.x' docs/orchard-guide.md", "jq -n --arg a none.md '$a'", "jq --slurpfile a docs/index-notes.md '.x' docs/orchard-guide.md",
    "jq -n '$ARGS' --args docs/none.md x", "jq -er '.x' docs/orchard-guide.md", "jq -e -r '.x' docs/orchard-guide.md", "jq -f docs/index-notes.md docs/orchard-guide.md", "jq --indent 2 . docs/orchard-guide.md",
    "tree -L 2 docs", "tree -I '*.md' docs", "head --lines 3 docs/orchard-guide.md", "head --lines=3 docs/orchard-guide.md", "head -qn 3 docs/orchard-guide.md", "head -n3 docs/orchard-guide.md", "tail --bytes 3 docs/orchard-guide.md",
    "tail -fn 5 docs/orchard-guide.md", "diff --label a --label b docs/orchard-guide.md docs/index-notes.md", "diff -L old.md -L new.md docs/orchard-guide.md docs/index-notes.md", "diff -ru --exclude '*.pyc' docs src",
    "ls --ignore '*.md' docs", "ls --ignore='*.md' docs", "sort -rk 2 docs/orchard-guide.md", "sort --key 2 docs/orchard-guide.md", "cut --delimiter , --fields 1 docs/orchard-guide.md", "du --max-depth 1 docs", "du -d 1 docs",
    "nl --number-width 3 docs/orchard-guide.md", "sed -E 's/a.md/b/' docs/orchard-guide.md", "sed -ne '/a/p' -e '/b/p' docs/orchard-guide.md", "sed --expression 's/a.md/b/' docs/orchard-guide.md", "awk --assign 'x=a b' '{print x}' docs/orchard-guide.md",
    "awk -F , 'x=\"a b\"' docs/orchard-guide.md", "yq eval '.a' docs/orchard-guide.md", "yq -e '.a' docs/orchard-guide.md", "stat --format '%s' docs/orchard-guide.md", "git diff {base} -- . ':!docs/*.md'", "git diff {base} -- docs ':(exclude)docs/none.md'"])
def test_the_value_of_an_option_is_no_file(sample, command):
    assert _check(sample, command) == []


@pytest.mark.parametrize(("command", "path"), [
    ("jq --arg a b '.x' docs/none.md", "docs/none.md"), ("jq -er '.x' docs/none.md", "docs/none.md"), ("jq --slurpfile a docs/none.md '.x' docs/orchard-guide.md", "docs/none.md"), ("tree -L 2 docs/none", "docs/none"),
    ("head --lines 3 docs/none.md", "docs/none.md"), ("head --quiet docs/none.md", "docs/none.md"), ("diff --label a --label b docs/orchard-guide.md docs/none.md", "docs/none.md"), ("diff -r docs none", "none"),
    ("sed -E 's/a/b/' docs/none.md", "docs/none.md"), ("sed -n 's/a/b/' docs/none.md", "docs/none.md"), ("sed -ne 's/a/b/' docs/none.md", "docs/none.md"), ("sort -r docs/none.md", "docs/none.md"), ("wc --lines docs/none.md", "docs/none.md"),
    ("yq eval '.a' docs/none.md", "docs/none.md"), ("awk --assign x=1 '{print x}' docs/none.md", "docs/none.md")])
def test_the_file_behind_such_an_option_is_still_read(sample, command, path):
    _one(_check(sample, command), f"the command reads {path} from the folder ")


@pytest.mark.parametrize(("command", "path"), [("Get-ChildItem docs -Filter *.md", None), ("Get-Content docs/orchard-guide.md -Tail 3", None), ("Get-Content docs/none.md -Tail 3", "docs/none.md"),
                                               ("Get-ChildItem none -Filter *.md", "none"), ("Get-Content docs/orchard-guide.md | Measure-Object -Property Length", None)])
def test_the_value_of_an_option_of_powershell_is_no_file(sample, command, path):
    errors = _check(sample, command, shell="powershell")
    assert errors == [] if path is None else len(errors) == 1 and f"the command reads {path} from" in errors[0]


@pytest.mark.parametrize("command", [
    "diff <(sort docs/orchard-guide.md) <(sort docs/index-notes.md)", "wc -l < <(sort docs/orchard-guide.md)", "diff docs/orchard-guide.md <(sort docs/index-notes.md)", "f=$(mktemp) && sort docs/orchard-guide.md > $f && wc -l $f",
    "f=\"$(mktemp -d)\"; sort docs/orchard-guide.md > \"$f/x\"; wc -l \"${f}/x\"", "f=`mktemp`; wc -l < $f", "export f=$(mktemp); wc -l $f", "wc -l $(mktemp)", "export F=docs/orchard-guide.md; wc -l $F"])
def test_a_process_and_a_temp_file_of_the_command_are_no_file_of_the_project(sample, command):
    assert _check(sample, command) == []


@pytest.mark.parametrize(("command", "said"), [
    ("diff <(sort docs/none.md) <(sort docs/index-notes.md)", "reads docs/none.md from"), ("diff <(sort $X) docs/orchard-guide.md", "reads $X, and nobody can name"), ("f=$(mktemp) && wc -l $g", "reads $g, and nobody"),
    ("f=$(mktemp); f=$X; wc -l $f", "reads $f, and nobody"), ("f=$(ls docs | head -1); wc -l $f", "reads $f, and nobody"), ("f=$(mktemp); read f; wc -l $f", "reads $f, and nobody"), ("f=$(mktemp); wc -l $f docs/none.md", "reads docs/none.md from")])
def test_a_file_beside_them_that_nobody_can_name_is_refused(sample, command, said):
    _one(_check(sample, command), said)


# ---- a path below a temp folder of the command

GUIDE = "docs/orchard-guide.md"


@pytest.mark.parametrize("command", [
    f"d=$(mktemp -d) && cp {GUIDE} $d/ && cd $d && wc -l orchard-guide.md", f"d=$(mktemp -d); cp {GUIDE} $d; cd \"$d/sub\"; cat a.md; cd ..; cat *.md", "d=$(mktemp -d); pushd $d; wc -l < a.md",
    "cd \"$(mktemp -d)\" && wc -l a.md", "cd $(mktemp -d); cd sub; wc -l a.md", f"(cd \"$(mktemp -d)\" && wc -l a.md); wc -l {GUIDE}", f"(d=$(mktemp -d); cd $d; wc -l a.md); wc -l {GUIDE}",
    f"t=$(mktemp -d); out=\"$t/r.txt\"; sort {GUIDE} > \"$out\"; wc -l \"$out\"", "t=$(mktemp -d); a=$t/a; b=${a}/b; wc -l $b/c.md", "t=$(mktemp -d); a=${t%/}/a; wc -l ${a:-x}", "t=$(mktemp -d); cd $t; o=$t/a.md; cat $o",
    "for f in a b; do t=$(mktemp); cat $t; done", "while true; do t=$(mktemp); cat $t; done", "if true; then t=$(mktemp); else t=$(mktemp -d)/a; fi; cat $t", "if t=$(mktemp); then cat $t; fi", "{ t=$(mktemp); cat $t; }",
    "if ! t=$(mktemp); then exit 1; fi; cat $t", "for f in a b; do export t=$(mktemp); cat $t; done", "d=$(mktemp -d); for f in $d/*.md; do wc -l $f; done", "d=$(mktemp -d); for f in a; do for g in $d/a $d/b; do cat $g; done; done",
    f"if true; then t=$(mktemp); else t={GUIDE}; fi; wc -l $t", "t=$(mktemp)\nwc -l $t"])
def test_a_variable_keeps_the_temp_path_through_each_form(sample, command):
    assert _check(sample, command) == []


@pytest.mark.parametrize(("command", "said"), [
    ("d=$(mktemp -d); cd $d; wc -l $X", "$X, and nobody"), ("d=$(mktemp -d); cd $X; wc -l a.md", "a.md, and nobody"), ("(cd \"$(mktemp -d)\"); wc -l docs/none.md", "docs/none.md from"),
    ("t=$(mktemp -d); t=$X; out=$t/a; wc -l $out", "$out, and nobody"), ("out=$X/a; t=$(mktemp); wc -l $out", "$out, and nobody"), ("for f in a b; do t=$X; cat $t; done", "$t, and nobody"),
    ("if true; then t=$(mktemp); else t=docs/none.md; fi; wc -l $t", "docs/none.md from"), ("if true; then t=$(mktemp); else t=$X; fi; wc -l $t", "$t, and nobody"), ("cd \"$(mktemp -d)\"; cd -; wc -l docs/none.md", "docs/none.md from"),
    ("a=$b; b=$a; wc -l $a", "$a, and nobody"), ("cd $(ls -d docs); wc -l none.md", "none.md from")])
def test_a_path_beside_the_temp_folder_is_still_read(sample, command, said):
    _one(_check(sample, command), f"the command reads {said}")


def test_each_file_of_a_list_must_exist(sample):
    sample.spec["facts"].append({"id": "listed", "kind": "set", "value": ["docs/orchard-guide.md", "docs/guide.md"], "from": "assumption"})
    _one(_check(sample, "wc -c {fact:listed}"), "the command reads docs/guide.md from the folder ")
    sample.spec["facts"][-1]["value"] = ["docs/orchard-guide.md", "docs/index-notes.md"]
    assert _check(sample, "wc -c {fact:listed}") == []
