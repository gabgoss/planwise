"""Tests for scripts/plan_measured_rules.py: the searched text, the source of a number, the executed outputs and the measured runs."""

import copy
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import plan_fields as pf
import scaffold_plan as sp
import scaffold_samples
from scaffold_samples import (
    BAD_WORDS,
    GATE,
    GONE,
    INDEX_AT,
    INDEX_CHECK,
    KEPT,
    NOTES_AT,
    NOTES_CHECK,
    PAID,
    PRESENT,
    SOURCED,
    TASK_2,
    TEMPLATES,
    VERDICT,
    _changed,
    _check_with,
    _completed,
    _criterion_with,
    _lint_in,
    _only,
    _outcomes,
    _paths_of,
    _sampled,
    _set,
    _spec_2_with,
    _task_error,
    _task_errors,
    _unrun,
    make_spec_2,
)

# pytest finds a fixture by its name in the module of the test.
orchard = scaffold_samples.orchard

# ---- the criteria of version 2 and their checks

LISTS = {"command": "ls src/orchard/handlers", "expect": ["same as items"], "fails_on": "today", "proves": ["docs/index-notes.md"]}
COUNTED = {"id": "headings", "kind": "measured", "command": "grep -c '^## ' docs/index-notes.md", "counted": "The headings before the work"}


def _with_fact(**fact):
    spec = make_spec_2()
    spec["facts"].append({**COUNTED, **fact})
    return spec


# ---- the searched text, the earlier state and the order. The cases of these rules stand in `test_plan_lint_rules.py`

def test_a_searched_text_that_nothing_prints_is_refused(orchard):
    check = {"command": "grep -c 'exit code 3' docs/index-notes.md", "expect": [">= 1"], "expect_from": "docs/orchard-guide.md ## Ledger", "fails_on": "today"}

    def change(task):
        task["steps"][0]["text"] = "Write that the tool exits 3 on a bad row."
        task["criteria"][0]["checks"] = [dict(check)]
    assert any("no change, part, file of today or program of the command writes this text" in error for error in pf.derive(_changed(1, change), orchard.root))
    _only(_task_errors(1, change), f"{INDEX_CHECK}: missing required key 'literal_from': the check searches \"exit code 3\", and nothing says who writes this text")
    check.update(literal_from=["step 1"], passes_on="The tool exits 3.")
    _only(_task_errors(1, change), f"{INDEX_CHECK}: 'passes_on' is \"The tool exits 3.\", which does not hold the searched text \"exit code 3\"")
    check["passes_on"] = "It ends with exit code 3."
    assert _task_errors(1, change) == []


def test_a_git_status_without_its_options_and_paths_is_refused():
    check = {"command": "git status", "expect": ["exit 0"], "fails_on": "today", "proves": ["docs/index-notes.md"]}
    errors = _criterion_with(1, 0, [check])
    _only(errors, f"{INDEX_CHECK}: 'command' runs `git status` without `--porcelain` and `--untracked-files=all` and typed paths")
    assert errors[0].endswith("Write `git status --porcelain --untracked-files=all -- docs/index-notes.md`")
    assert _criterion_with(1, 0, [dict(check, command=errors[0].rpartition("Write `")[2][:-1])]) == []


def test_a_comparison_with_the_last_commit_is_refused_by_derive_alone():
    spec = _changed(1, lambda task: task["criteria"][0]["checks"].append(
        {"command": "git diff --stat", "expect": ["empty"], "fails_on": "a changed file", "fails_with": "1 file changed", "proves": ["docs/index-notes.md"]}))
    _only(_completed(spec), f"{INDEX_AT}.checks[1]: 'command' runs `git diff` without a fixed base")


def test_a_hash_that_a_later_step_makes_wrong_is_refused_with_the_step():
    def change(task):
        task["steps"] += [{"text": "Store the hash.", "if_fails": "Report it", "runs": [{"command": "sha256sum docs/index-notes.md > work/sum", "expect": ["exit 0"]}]},
                          {"number": 3, "text": "Write the rest."}]
        task["changes"][0]["step"] = 3
    start = _task_error(1, ".steps[1].runs[0]: step 2 stores the hash of docs/index-notes.md, and step 3 writes this file again")
    _only(_task_errors(1, change), start)
    copied = _changed(1, change)
    sp._plan_tasks(copied)[1]["steps"][1]["number"] = 2
    sp._plan_tasks(copied)[1]["criteria"][0]["checks"][0]["base"] = "copy in step 2"
    assert sp.lint_spec(copied, TEMPLATES) == []


def test_an_order_without_a_cause_is_refused_and_one_that_the_fields_give_is_dropped():
    spec, notes = _spec_2_with((*TASK_2, "depends_on", 0, "why")), []
    _only(sp.lint_spec(spec, TEMPLATES, notes=notes), _task_error(1, ".depends_on[0]: missing required key 'why'"))
    task = sp._plan_tasks(spec)[1]
    assert notes == [] and len(task["depends_on"]) == 1
    task["steps"][0]["reads"].append({"path": "docs/parse-notes.md", "part": "## Row Format", "for": "The format"})
    task["outputs"][0]["holds"][0]["from"] = "step 1: docs/index-notes.md"
    assert sp.lint_spec(spec, TEMPLATES, notes=notes) == [] and "depends_on" not in task
    _only(notes, _task_error(1, ".depends_on[0]: dropped the entry QZX-S01-01-01, because the fields give this order: QZX-S01-01-02 uses docs/parse-notes.md"))


def test_a_command_that_names_no_output_owes_proves():
    _only(_check_with(0, 0, proves=GONE), _task_error(0, ".criteria[0].checks[0]: missing required key 'proves'"))
    for command in ("python tools/key.py src/orchard/parse.py", "python -m pytest src", "python tools/key.py src/orchard/*.py", "ruff check ."):
        assert _check_with(0, 0, spec=_unrun(), proves=GONE, command=command) == []


@pytest.mark.parametrize("entry", [
    "exit 0", "= {fact:row_size}", ">= 0", "<= 0", "empty", 'has "## Row Format"', 'not "TODO"', "same as base", "same as {fact:row_size}",
])
def test_each_closed_form_of_expect_passes(entry):
    command = "python tools/key.py docs/parse-notes.md" if "row_size" not in entry else "wc -c docs/index-notes.md"
    assert _check_with(0, 1, command=command, expect=[entry, 'has "cells"'], expect_from=GONE, proves=["docs/parse-notes.md"],
                       fails_on="a copy without the heading", fails_with="0", passes_on="## Row Format of cells") == []


@pytest.mark.parametrize("entry", ["It passes", "3", "0 hits", "== 3", "has a heading", "same as before", "exit zero", 'seen "a heading"'])
def test_an_entry_of_expect_outside_the_closed_forms_is_refused(entry):
    _only(_check_with(0, 1, expect=[entry], expect_from=GONE), f"{NOTES_CHECK}: 'expect' ")


def test_expect_is_a_list():
    errors = _check_with(0, 1, expect="= 1")
    _only(errors, f"{NOTES_CHECK}: 'expect' must be a list of non-empty strings")


def test_a_check_against_a_claim_takes_the_command_of_the_claim():
    def change(task, **claim):
        task["claims"][0].update(id="K1", **claim)
        task["criteria"][0]["checks"] = [{"expect": ["same as {claim:K1}"], "fails_on": "a second reader", "fails_with": "2"}]
    assert _task_errors(0, change, _unrun()) == []

    def sourced(task):
        change(task, kind="behavior", source={"path": "docs/orchard-guide.md", "part": "## Ledger"}, commit="0a1b2c3", date="2030-01-15")
        del task["claims"][0]["command"]
    errors = _task_errors(0, sourced)
    assert any(e.startswith(_task_error(0, ".criteria[0].checks[0]: missing required key 'command'")) for e in errors), errors


def test_a_check_that_nobody_saw_fail_is_refused():
    check = {"command": "grep -c TODO docs/parse-notes.md", "expect": ["= 0", 'has "0"'], "expect_from": GONE, "passes_on": "0"}
    _only(_check_with(0, 1, **check), f"{NOTES_CHECK}: 'fails_on' is today, and docs/parse-notes.md does not exist before the work")
    _only(_check_with(0, 1, **dict(check, command="grep TODO docs/parse-notes.md", expect=["empty", 'has "0"'])), f"{NOTES_CHECK}: 'fails_on' is today")
    assert _check_with(0, 1, **check, fails_on="TODO: explain the cells", fails_with="1") == []
    _only(_check_with(0, 1, **check, fails_on=GONE), f"{NOTES_CHECK}: missing required key 'fails_on'")
    _only(_check_with(0, 1, **check, fails_on="TODO: explain the cells"), f"{NOTES_CHECK}: missing required key 'fails_with'")


def test_an_empty_result_on_a_file_of_today_may_fail_today(orchard):
    checks = [{"command": "grep -c 'Keys are sorted' docs/index-notes.md", "expect": ["= 0"], "fails_on": "today", **_sampled()}, PRESENT]
    assert _criterion_with(1, 0, checks) == []
    checks[0].update(command="python tools/key.py", proves=["docs/index-notes.md"], reads=["docs/keys.md"])
    spec = _changed(1, _set("criteria", 0, "checks", value=checks))
    _only(_lint_in(orchard, spec), f"{INDEX_CHECK}: 'fails_on' is today, and docs/keys.md does not exist before the work")
    (orchard.root / "docs" / "keys.md").write_text("", encoding="utf-8")
    assert _lint_in(orchard, spec) == []


def test_a_file_that_an_earlier_task_creates_exists_when_the_task_starts():
    checks = [{"command": "grep -c TODO docs/parse-notes.md", "expect": ["= 0"], "fails_on": "today", "proves": ["docs/index-notes.md"], **_sampled()}, PRESENT]
    assert _criterion_with(1, 0, checks) == []


def test_a_number_without_a_source_is_refused():
    tests = {"command": "python -m pytest tests/test_parse.py", "expect": ["= 47"]}
    _only(_check_with(0, 0, **tests), _task_error(0, ".criteria[0].checks[0]: missing required key 'expect_from'"))
    for number in ("<= 47", ">= 2", "= 0.5", "= -3"):
        _only(_check_with(0, 1, expect=[number, 'has "rows"'], expect_from=GONE, passes_on="## Row Format of rows"), f"{NOTES_CHECK}: missing required key 'expect_from'")
    for source in ("47", "I counted them", "The tests of today", "40 + 7", "items", "wc -l docs/orchard-guide.md"):
        _only(_check_with(0, 0, **tests, expect_from=source), _task_error(0, ".criteria[0].checks[0]: 'expect_from' must be"))


def test_two_commands_that_count_different_sets_are_refused():
    collected = _with_fact(id="tests", command="python -m pytest --collect-only tests/test_parse.py", counted="The tests of the parser")
    check = {"command": "python -m pytest tests/test_parse.py tests/test_index.py", "expect": ["= {fact:tests}"]}
    errors = _check_with(0, 0, copy.deepcopy(collected), **check)
    _only(errors, _task_error(0, ".criteria[0].checks[0]: 'expect' takes its number from {fact:tests}"))
    assert collected["facts"][1]["command"] in errors[0] and check["command"] in errors[0]
    for source in ("{fact:tests} + 3", "{fact:tests} + 3, the tests of the index", "({fact:tests} + {fact:row_size}) - 2"):
        assert _check_with(0, 0, copy.deepcopy(collected), **check, expect_from=source) == []
    typed = dict(check, expect=["= 47"], expect_from="{fact:tests}")
    _only(_check_with(0, 0, copy.deepcopy(collected), **typed), _task_error(0, ".criteria[0].checks[0]: 'expect' takes its number from"))
    _only(_check_with(0, 0, **check), _task_error(0, ".criteria[0].checks[0]: 'expect' names {fact:tests}, which no fact or claim holds"))


@pytest.mark.parametrize("command,ok", [
    ("grep -c '^## ' docs/index-notes.md", True), ("grep -c '^# ' docs/index-notes.md 2>/dev/null", True), ("grep -c x < docs/index-notes.md", True),
    ("grep -c '^## ' docs/index-notes.md docs/parse-notes.md", False), ("grep -ci '^## ' docs/index-notes.md", False),
    ("rg -c '^## ' docs/index-notes.md", False), ("cat docs/index-notes.md | wc -l", False), ("grep -c '^## ' docs", False),
])
def test_the_program_the_flags_and_the_paths_decide_what_a_command_counts(command, ok):
    checks = [{"command": command, "expect": ["= {fact:headings}"], "fails_on": "a copy without a heading", "fails_with": "0", **_sampled("## x")}]
    errors = _criterion_with(1, 0, checks, _with_fact())
    assert errors == [] if ok else (len(errors) == 1 and "takes its number from {fact:headings}" in errors[0]), errors


def test_the_pattern_of_a_search_does_not_count():
    assert sp._counts_alike("git grep -c old -- src", "git grep -c new -- src", None)
    assert not sp._counts_alike("git grep -c old -- src", "git grep -c old -- docs", None)
    assert not sp._counts_alike("grep -c -e old src/a.py", "grep -c -e old src/b.py", None)


@pytest.mark.parametrize("command,other,alike", [
    ("grep -c 42 a.md", "grep -c 43 b.md", False), ("grep -c 42 a.md", "grep -c x a.md", True), ("grep -c x a.md", "grep -c x b.md", False),
    ("git grep -c 42 a.md", "git grep -c 43 b.md", False), ("git -C sub grep -c 42 a.md", "git -C sub grep -c x a.md", True),
    ("git grep -c x -- src", "git grep -c x src", True), ("grep -c -e 42 a.md", "grep -c -e 43 a.md", True), ("grep -c -e42 a.md", "grep -c -ex a.md", True),
    ("grep -c -- -x a.md", "grep -c -- -y b.md", False), ("rg -c -g '*.md' x docs", "rg -c -g '*.md' y src", False),
    ("rg -c -g '*.md' x docs", "rg -c -g '*.py' x docs", False), ("rg -c --glob '*.md' 42 docs", "rg -c --glob '*.md' x docs", True),
    ("grep -m 5 -c x a.md", "grep -m 5 -c 42 a.md", True), ("grep -c x 42", "grep -c x 43", False),
    ("grep -c x a.md  # 42 rows", "grep -c x a.md  # 43", True), ("grep -c '# a' a.md", "grep -c '# b' b.md", False),
])
def test_a_number_is_a_pattern_or_a_file_by_its_place(command, other, alike):
    assert sp._counts_alike(command, other, None) is alike


@pytest.mark.parametrize("command", ["grep -m 5 -c x a.md", "grep -A 3 -c 42 a.md", "grep -cm 5 x a.md", "grep -c x a.md -B 2", "grep --max-count 5 -c x a.md"])
def test_the_value_of_a_search_option_is_no_file(command):
    ((_program, _flags, files),) = sp._counted_by(command)
    assert files == ["a.md"]


@pytest.mark.parametrize("command,other,alike", [
    ("grep -rc x src", "grep -r -c x src", True), ("grep -rc x src", "grep -cr x src", True), ("grep -rc x src", "grep --count -r x src", True),
    ("grep -rc x src", "grep --recursive --count x src", True), ("grep -c -A3 x a.md", "grep -c -A 3 x a.md", True),
    ("grep -c -A 3 x a.md", "grep -c --after-context=3 x a.md", True), ("grep -cm5 x a.md", "grep -c --max-count 5 y a.md", True),
    ("grep -c --include='*.py' x src", "grep -c --include '*.py' x src", True), ("rg -ci x src", "rg --ignore-case --count x src", True),
    ("git grep -ic x src", "git grep -c -i x src", True), ("grep -cex a.md", "grep -c -e y a.md", True),
    ("grep -rc x src", "grep -c x src", False), ("grep -rc x src", "grep -ic x src", False), ("grep -c -A3 x a.md", "grep -c -B3 x a.md", False),
    ("grep -cm5 x a.md", "grep -cm6 x a.md", False), ("grep -c --include='*.py' x src", "grep -c --include='*.md' x src", False),
    ("find d -name '*.md' | xargs grep -c x", "find d -name '*.md' | xargs grep -c y", True), ("find d | xargs grep -c x", "find d | grep -c x", False),
    ("find d | xargs grep -c x e", "find d | xargs grep -c x f", False), ("env A=1 grep -c x a.md", "env A=1 grep -c y a.md", True),
    ("sudo grep -c x a.md", "sudo grep -c y a.md", True), ("! grep -c x a.md", "! grep -c y a.md", True), ("sudo grep -c x a.md", "grep -c x a.md", False),
    ("sudo -u bob grep -c x a.md", "sudo -u ann grep -c x a.md", False), ("git -C sub grep -c x a.md", "git -C src grep -c x a.md", False),
    ("grep -c 'x y > z' docs/a.md", "grep -c 'q' docs/a.md", True), ('grep -c "x; y" docs/a.md', "grep -c q docs/a.md", True),
    ("grep -c x docs/a.md > n.txt", "grep -c x docs/a.md", True), ("grep -c x \\\n docs/a.md", "grep -c x docs/a.md", True),
    ('n="$(grep -c x a.md)"', 'n="$(grep -c y a.md)"', True), ('test "$(grep -c x a.md)" = 3', 'test "$(grep -c x b.md)" = 3', False),
    ("python - <<'E'\nprint(1)\nE", "python - <<'E'\nprint(2)\nE", False), ("find d -exec grep -c x f +", "find d -exec grep -c y f +", True),
])
def test_two_spellings_of_one_count_are_alike(command, other, alike):
    assert sp._counts_alike(command, other, None) is alike
    assert sp._counts_alike(other, command, None) is alike


@pytest.mark.parametrize("command,other,powershell,alike", [
    ("rg -c row docs\\a.md", "rg -c row docs/a.md", True, True), ("rg -c row docs\\a.md", "rg -c row docs/a.md", False, False),
    ('rg -c row "docs\\a.md"', "rg -c row docs/a.md", True, True), ("rg -c row .\\docs\\a.md", "rg -c row docs\\a.md", True, True),
    ("rg -c row docs\\a.md", "rg -c row docs\\b.md", True, False), ("rg -c 'a\\.b' docs\\a.md", "rg -c x docs/a.md", True, True),
    ("Get-Content docs\\a.md", "Get-Content docs/a.md", True, True),
])
def test_a_backslash_of_powershell_separates_folders(command, other, powershell, alike):
    assert sp._counts_alike(command, other, None, powershell) is alike


def test_the_shell_of_a_check_decides_how_its_command_is_read():
    for shell, count in (({"shell": "powershell"}, 0), ({"shell": "pwsh 7"}, 0), ({"shell": "bash"}, 1), ({}, 1)):
        checks = [{"command": "grep -c '^## ' docs\\index-notes.md", "expect": ["= {fact:headings}"], "fails_on": "a copy", "fails_with": "0",
                   "proves": ["docs/index-notes.md"], **shell}]
        assert len(_criterion_with(1, 0, checks, _with_fact())) == count, shell


def test_a_check_in_its_own_folder_counts_the_same_files():
    checks = [{"command": "grep -c '^## ' index-notes.md", "folder": "docs", "expect": ["= {fact:headings}"], "fails_on": "a copy", "fails_with": "0"}]
    assert _criterion_with(1, 0, checks, _with_fact()) == []


def test_a_number_of_a_run_owes_a_source_too():
    def runs(**run):
        return _set("steps", 1, "runs", value=[{"command": "wc -l docs/orchard-guide.md", "expect": ["= 47"], **run}])
    at = _task_error(0, ".steps[1].runs[0]")
    _only(_task_errors(0, runs()), f"{at}: missing required key 'expect_from'")
    _only(_task_errors(0, runs(expect_from="I counted them")), f"{at}: 'expect_from' must be")
    _only(_task_errors(0, runs(expect_from="items")), f"{at}: 'expect_from' must be")
    _only(_task_errors(0, runs(expect_from="{fact:row_size}")), f"{at}: 'expect' takes its number from {{fact:row_size}}")
    assert _task_errors(0, runs(expect_from="docs/orchard-guide.md ## Ledger")) == []


@pytest.mark.parametrize("command", [
    "test 12 -eq 12", "[ 12 -eq 12 ]", "echo PASS", "true", "printf '%s' done", "N=12; test $N -eq 12", "test {fact:row_size} -eq 12",
    "echo $((6 + 6))", "true && echo ok", "echo -e PASS", "echo 'a; python b'",
])
def test_a_command_that_compares_two_typed_values_is_refused(command):
    errors = _check_with(0, 0, spec=_unrun(), command=command)
    _only(errors, _task_error(0, ".criteria[0].checks[0]: 'command' "))
    assert "two typed values" in errors[0]


@pytest.mark.parametrize("command", [
    "test -s src/orchard/parse.py", "test -e Makefile", "test $(grep -c row data) -eq 12", 'test "$(git rev-parse HEAD)" = x',
    "for f in src/orchard/*.py; do test -s $f; done", "python tools/key.py", "echo 12 | python -m key", "env", "echo $(<Makefile)",
    "if python -m key; then echo ok; fi", "[ -s Makefile ]", "test 12 -eq $(git rev-list --count HEAD)",
])
def test_a_command_that_reads_the_repository_is_evidence(command):
    assert _check_with(0, 0, spec=_unrun(), command=command, **_sampled("a row")) == []


def test_a_source_that_the_task_writes_is_no_evidence():
    check = {"command": "grep -c '^## ' docs/index-notes.md", "expect": ["= 2"], "fails_on": "a copy", "fails_with": "0"}
    made = _with_fact(id="made", kind="handoff", made_by="QZX-S01-01-02 step 1", counted="number: the headings, the tree, one heading")

    def errors(source):
        return _criterion_with(1, 0, [dict(check, expect_from=source)], copy.deepcopy(made))
    for source in ("docs/index-notes.md ## Keys", "## Key Order", "{fact:made} + 1", "docs/index-notes.md at base"):
        _only(errors(source), f"{INDEX_CHECK}: 'expect_from' names the work of the task itself")
    for source in ("docs/index-notes.md ## Keys at base", "docs/index-notes.md ## Keys at 0a1b2c3", "docs/parse-notes.md ## Row Format"):
        assert errors(source) == []
    for source, ok in (("docs/index-notes.md ## Keys", False), ("grep '^- ' docs/index-notes.md", False), ("{fact:made}", False),
                       ("docs/index-notes.md ## Keys at base", True), ("git show 0a1b2c3:docs/index-notes.md", True)):
        found = _criterion_with(1, 0, [copy.deepcopy(LISTS)], copy.deepcopy(made), items_from=source)
        assert found == [] if ok else (len(found) == 1 and found[0].startswith(f"{INDEX_AT}: 'items_from' names the work of the task")), found


def test_the_members_that_a_change_keeps_come_from_outside_the_task():
    def keeps(source):
        return _set("changes", 0, value={"kind": "shorten", "old": "Keys are sorted.", "new": "Sorted.", "search": "sorted",
                                         "keeps": ["Keys are sorted"], "keeps_from": source})
    _only(_task_errors(1, keeps("docs/index-notes.md ## Keys")), _task_error(1, ".changes[0]: 'keeps_from' names the work of the task itself"))
    assert _task_errors(1, keeps("docs/index-notes.md ## Keys at base")) == []


def test_an_end_of_a_path_is_no_output_when_another_file_has_that_name(orchard):
    (orchard.root / "README.md").write_text("# Notes\n", encoding="utf-8")
    spec = _changed(1, _set("criteria", 0, "items_from", value="README.md ## Keys"))
    task = spec["sprints"][0]["sessions"][0]["tasks"][1]
    task["criteria"][0]["checks"] = [copy.deepcopy(LISTS)]
    task["outputs"].append({"path": "docs/README.md", "action": "create", "adds_bytes": "9 lines", "holds": [{"name": "## Keys", "from": "step 1"}]})
    task["changes"][0]["home"] = ["index-notes.md"]
    assert _lint_in(orchard, spec) == []


FULL = {"text": "All 12 handlers are listed.", "items_from": "git ls-files src/orchard/handlers"}
FLOOR = {"command": "grep -c '^- ' docs/index-notes.md", "expect": [">= 12"], "expect_from": "docs/orchard-guide.md ## Handlers",
         "fails_on": "a copy without the list", "fails_with": "0"}


@pytest.mark.parametrize("text,exact", [
    ("a maximum of 3 open rows", False), ("a minimum of 3 rows", False), ("between 3 and 5 rows", False), ("3 or more rows", False),
    ("3 or fewer rows", False), ("up to 3 rows", False), ("no more than 3 rows", False), ("no fewer than 3 rows", False), ("from 3 to 5 rows", False),
    ("3 to 5 rows", False), ("between two rows and five rows", False), ("3 rows or more", False), ("3 rows at most", False), ("3+ rows", False),
    ("a maximum number of 3 rows", False), ("max. 3 rows", False), (">= 3 rows", False), ("around 3 rows", False), ("\u2264 3 rows", False), ("as many as 3 rows", False),
    ("3 rows", True), ("All twelve rows", True), ("3 rows and at most 2 notes", True), ("at least 2 notes and 3 rows", True),
    ("between 3 and 5 notes in 7 files", True), ("a link between 2 tables", True), ("3 rows from 5 files", True), ("3 of the 5 rows or 2 more", True),
    ("Section 3 holds the rules", False), ("steps 3 and 4 pass", False), ("Sections 3, 4 and 5 hold the rules", False), ("row 3", False), ("table 2", False),
    ("3\u20135 rows", False), ("3 \u2013 5 rows", False), ("steps 3\u20134 pass", False), ("10 KB or smaller", False), ("10 KB or larger", False),
    ("The blocks 1.1\u20131.5 stand", False), ("Steps 2.2\u20132.4 read well", False), ("Steps 2 and 2.4 read well", False),
    ("The script checks 3 rows", True), ("Section 3 holds 4 rules", True), ("steps 3 and 4 write 7 rows", True), ("The table holds 2 rows", True),
    ("The 12 handlers run at least once", True),
])
def test_a_limit_is_no_exact_number(text, exact):
    assert sp._states_count(text) is exact


def test_a_full_list_that_only_a_lower_limit_checks_is_refused():
    start = f"{INDEX_CHECK}: 'expect' holds only a limit"
    _only(_criterion_with(1, 0, [FLOOR], text=FULL["text"]), start)
    _only(_criterion_with(1, 0, [FLOOR], text="All twelve handlers are listed."), start)
    _only(_criterion_with(1, 0, [FLOOR, LISTS], **dict(FULL, text="The handlers are listed.")), start)
    assert _criterion_with(1, 0, [dict(FLOOR, expect=[">= 1"]), LISTS], **FULL) == []
    assert _criterion_with(1, 0, [dict(FLOOR, expect=["= 12"])], text=FULL["text"]) == []
    for text in ("At least 12 handlers are listed.", "The notes list the handlers.", "Step 3 lists the handlers.", "Check 79 passes.", "The list has no more than 12 rows."):
        assert _criterion_with(1, 0, [FLOOR], text=text) == []


def test_a_limit_from_a_cap_is_allowed():
    def change(cap):
        def edit(task):
            if cap:
                task["outputs"][0]["cap"] = "90 lines"
            task["criteria"][0].update(text="The 12 rows fit.", checks=[
                dict(FLOOR, command="wc -l docs/index-notes.md", expect=["exit 0", "<= 90"], expect_from="cap of docs/index-notes.md")])
        return edit
    assert _task_errors(1, change(True)) == []
    errors = _task_errors(1, change(False))
    assert any("'expect_from' must be" in e for e in errors), errors


def test_a_list_owes_a_comparison_of_its_members():
    _only(_criterion_with(1, 0, [dict(FLOOR, expect=["= 12"])], **FULL), f"{INDEX_AT}: 'items_from' owes a check with `same as items`")
    assert _criterion_with(1, 0, [LISTS], **FULL) == []
    method = make_spec_2()["sprints"][0]["sessions"][0]["tasks"][1]["criteria"][0]["checks"][0]
    _only(_criterion_with(1, 0, [method], **FULL), f"{INDEX_AT}: 'items_from' owes a check with `same as items`")
    assert _criterion_with(1, 0, [dict(method, method="Find each handler in the notes")], **FULL) == []


def test_an_item_that_no_check_names_is_refused():
    check = {"command": "grep -e load docs/index-notes.md", "expect": ['has "save"'], "fails_on": "a copy", "fails_with": "load", **_sampled("load and save")}
    _only(_criterion_with(1, 0, [check], items=["load", "save", "drop"]), f"{INDEX_AT}: 'items' holds drop, which no check compares")
    assert _criterion_with(1, 0, [check], items=["load", "save"]) == []
    assert _criterion_with(1, 0, [check, LISTS], items=["load", "save", "drop"]) == []


@pytest.mark.parametrize("source", [
    "the changes of this task", "the edits of the plan", "task.changes", "plan.items", "outputs", "QZX-S01-01-01", "{fact:handlers}",
    "All of them",
])
def test_a_list_that_the_plan_made_is_no_source(source):
    spec = _with_fact(id="handlers", kind="set", value=["load", "save"], **{"from": "assumption"})
    spec["facts"][-1] = {k: v for k, v in spec["facts"][-1].items() if k not in ("command", "counted")}
    _only(_criterion_with(1, 0, [dict(LISTS, command="git diff --name-only")], spec, items_from=source),
          f"{INDEX_AT}: 'items_from' must name a file part or a command of the repository")


@pytest.mark.parametrize("source", ["items.md ## Handlers", "docs/handlers.md", "`ls src/orchard/handlers`", "jq .handlers data/orchard.json"])
def test_a_file_part_or_a_command_gives_a_list(source):
    assert _criterion_with(1, 0, [LISTS], items_from=source) == []


@pytest.mark.parametrize("source", ["convention: src/orchard/registry.py HANDLERS", 'requirement: "load and save"'])
def test_a_set_with_a_source_outside_the_plan_gives_a_list(source):
    spec = make_spec_2()
    spec["facts"].append({"id": "handlers", "kind": "set", "value": ["load", "save"], "from": source})
    assert _criterion_with(1, 0, [LISTS], spec, items_from="{fact:handlers}") == []


ENDINGS = [{"value": "one file", "then": "this task ends"}, {"value": "two files", "then": "QZX-S01-01-02 reads both"}]


def test_a_criterion_of_an_output_with_split_owes_each_ending():
    def split(outcomes=None):
        def change(task):
            task["outputs"][0].update(split=["index-notes-a.md", "index-notes-b.md"])
            task["over_limit"] = [dict(KEPT, choice="split")]
            if outcomes:
                task["criteria"][0]["outcomes"] = outcomes
        return change
    _only(_task_errors(1, split()), f"{INDEX_AT}: missing required key 'outcomes' (owed when its output has `when` or `split`)")
    _only(_task_errors(1, split(ENDINGS[:1])), f"{INDEX_AT}: 'outcomes' holds one value")
    _only(_task_errors(1, split([ENDINGS[0], dict(ENDINGS[0])])), f"{INDEX_AT}: 'outcomes' holds one value")
    _only(_task_errors(1, split([ENDINGS[0], {"value": "two files"}])), f"{INDEX_AT}.outcomes[1]: missing required key 'then'")
    assert _task_errors(1, split(ENDINGS)) == []


def test_a_criterion_of_a_conditional_part_or_change_owes_outcomes():
    _only(_task_errors(0, _set("outputs", 1, "when", value="the format is new")),
          f"{NOTES_AT}: missing required key 'outcomes' (owed when its output has `when` or `split`)")
    _only(_task_errors(0, _set("outputs", 0, "when", value="no parser stands there")),
          _task_error(0, ".criteria[0]: missing required key 'outcomes' (owed when its output has `when` or `split`)"))


def test_a_criterion_that_judges_a_verdict_accepts_each_of_its_words():
    def judged(outcomes=None):
        spec = make_spec_2()
        spec["facts"].append({"id": "grades", "kind": "words", "from": "assumption", "outcomes": _outcomes("PASS", *BAD_WORDS)})
        task = spec["sprints"][0]["sessions"][0]["tasks"][0]
        task["verdicts"] = [dict(VERDICT)]
        task["outputs"][1]["holds"].append({"name": "Result", "kind": "status", "from": "step 1", "criterion": "C2"})
        if outcomes:
            task["criteria"][1]["outcomes"] = _outcomes(*outcomes)
        return sp.lint_spec(spec, TEMPLATES)
    _only(judged(), f"{NOTES_AT}: missing required key 'outcomes' (owed when it judges a verdict)")
    _only(judged(["PASS", "FAIL", "BLOCKED", "PARTIAL"]), f"{NOTES_AT}: 'outcomes' lacks UNCERTAIN, a word of the verdict Result")
    assert judged(["PASS", *BAD_WORDS]) == []


@pytest.mark.parametrize("status,owed", [("PARTIAL", True), ("go on", True), ("BLOCKED", False)])
def test_a_criterion_whose_step_may_end_in_part_owes_outcomes(status, owed):
    errors = _task_errors(0, _set("steps", 0, "fail_status", value=status))
    if owed:
        _only(errors, _task_error(0, ".criteria[0]: missing required key 'outcomes' (owed when a step of its change may end PARTIAL or go on)"))
    else:
        assert errors == []


def test_no_wrong_value_of_a_criterion_ends_in_a_traceback(orchard):
    def full():
        spec = _with_fact()
        spec["facts"].append({"id": "grades", "kind": "words", "from": "assumption", "outcomes": _outcomes("PASS", *BAD_WORDS)})
        task = spec["sprints"][0]["sessions"][0]["tasks"][1]
        task["verdicts"] = [dict(VERDICT)]
        task["outputs"][0].update(split=["a.md", "b.md"], cap="90 lines")
        task["steps"][0]["fail_status"] = "PARTIAL"
        task["claims"] = [{"id": "K1", "kind": "figure", "statement": "Two", "command": "wc -l docs/a.md", "counted": "Lines"}]
        task["criteria"][0].update(FULL, items=["load"], outcomes=copy.deepcopy(ENDINGS), checks=[
            copy.deepcopy(LISTS), dict(FLOOR, expect_from="{fact:headings} + 2", folder="docs"),
            {"expect": ["same as {claim:K1}"], "fails_on": "today"}])
        task["changes"][0].update(keeps=["one"], keeps_from="docs/a.md ## B")
        return copy.deepcopy(spec)

    paths = [p for p in _paths_of(full()) if {"facts", "criteria", "changes", "outputs", "verdicts", "claims", "steps"} & set(p)]
    assert len(paths) > 100
    for path in paths:
        for value in (None, 7, True, "", "x", [], [[]], [{}], {}, {"kind": []}):
            spec = full()
            owner = spec
            for part in path[:-1]:
                owner = owner[part]
            owner[path[-1]] = value
            assert isinstance(_lint_in(orchard, spec), list), (path, value)


# ---- the runs of a version 2 task: executed outputs, measured outcomes and run records

LOADS = {"path": "db/load.sql", "action": "create", "adds_bytes": "40 lines"}
LOAD_AT = _task_error(1, ".outputs[1]: ")


def _executed(*checks, output=None, **criterion):
    """The errors of the sample whose second task also makes `db/load.sql`, with these checks behind its criterion C2."""
    def change(task):
        task["outputs"].append(copy.deepcopy(output or LOADS))
        task["outputs"][0]["holds"][0]["criterion"] = "C1"
        task["changes"][0].update(home=["docs/index-notes.md"], criterion="C1")
        path = task["outputs"][1]["path"]
        task["changes"].append({"kind": "add", "new": "load_rows", "home": [path], "step": 1, "criterion": "C2",
                                "wired_at": ["src/orchard/index.py index_rows"],
                                "cases": [{"given": "one row", "kind": "works", "result": "one row", "test": "test_load.py::test_row"},
                                          {"given": "none", "kind": "fails", "result": "no input can fail", "test": "none"}]})
        task["criteria"][0]["id"] = "C1"
        task["criteria"].append({"id": "C2", "text": "The query loads the rows.", "checks": [
            {"expect": ["exit 0"], "fails_on": "today", **check} for check in checks], **criterion})
    return _task_errors(1, change)


def test_a_query_that_only_a_text_search_checks_is_refused():
    search = {"command": "grep -c SELECT db/load.sql", "expect": [">= 1"], "expect_from": "docs/orchard-guide.md ## Ledger", **_sampled("SELECT a")}
    _only(_executed(search), f"{LOAD_AT}no check runs db/load.sql")
    assert _executed(search, static_because="No database stands on this machine") == []
    _only(_executed(search, static_because="none"), _task_error(1, ".criteria[1]: 'static_because' must say why nothing can run"))
    assert _executed(search, {"command": "psql -f db/load.sql orchard_test"}) == []


@pytest.mark.parametrize("command,runs", [
    ("sqlite3 rows.db < db/load.sql", True), ("cat db/load.sql | psql orchard_test", True), ("python -m pytest tests/test_load.py", True),
    ("bash -c 'psql -f db/load.sql'", True), ("uv run pytest tests/test_load.py", True), ("python db/load.sql rows.csv", True),
    ('test "$(psql -f db/load.sql)" = 3', True), ("find db -name load.sql -exec psql -f {} +", True), ("env -i psql -f db/load.sql", True),
    ("python tools/run.py -m ruff db/load.sql", True), ("python -W error -m pytest tests/test_load.py", True), ("bash db/load.sql -c rows.csv", True),
    ("bash -lc 'cat db/load.sql'", False), ("python -W error -m ruff check db/load.sql", False),
    ("cat db/load.sql", False), ("test -s db/load.sql && echo ok", False), ("git diff --quiet -- db/load.sql", False),
    ("head -3 db/load.sql", False), ("python -m ruff check db/load.sql", False), ("ruff check db/load.sql", False), ("bash -n db/load.sql", False),
    ("python -m py_compile db/load.sql", False), ("bash -c 'grep x db/load.sql'", False), ("jq . db/load.sql", False),
    ("npx eslint db/load.sql", False), ("python db/load.sql --help", False), ("python -m pytest --collect-only tests/test_load.py", False),
    ("find db -name load.sql -exec grep x {} +", False), ("jupyter nbconvert --to html db/load.sql", False),
    ("jupyter nbconvert --execute db/load.sql", True), ("node --check db/load.sql", False), ("node db/load.sql rows.csv", True),
])
def test_a_check_runs_an_output_when_its_program_does_more_than_read_text(command, runs):
    errors = _executed({"command": command, "proves": ["db/load.sql"], **_sampled("select x")})
    if runs:
        assert errors == []
    else:
        _only(errors, f"{LOAD_AT}no check runs db/load.sql")


@pytest.mark.parametrize("command,runs", [
    ("uv run --python 3.12 ruff check db/load.sql", False), ("uv --directory a run ruff check db/load.sql", False), ("uv run -p 3.12 --with rich ruff check db/load.sql", False),
    ("uvx --from ruff ruff check db/load.sql", False), ("uvx ruff@0.16 check db/load.sql", False), ("uv tool run ruff check db/load.sql", False),
    ("uv run -m ruff check db/load.sql", False), ("uv run -- ruff check db/load.sql", False), ("poetry -C a run ruff check db/load.sql", False),
    ("npx -p eslint eslint db/load.sql", False), ("npx --package=eslint eslint db/load.sql", False), ("pnpm --filter web exec eslint db/load.sql", False),
    ("npm exec eslint db/load.sql", False), ("uv run --python 3.12 python -m ruff check db/load.sql", False), ("bash -o pipefail -c 'grep x db/load.sql'", False),
    ("bash -o pipefail -n db/load.sql", False), ("uv run --python 3.12 pytest tests/test_load.py", True), ("uv --directory a run psql -f db/load.sql", True),
    ("uv run --with rich db/load.sql", True), ("uvx --from pytest pytest tests/test_load.py", True), ("bash -o pipefail -c 'psql -f db/load.sql'", True),
    ("npx -p tsx tsx db/load.sql", True), ("bash -o pipefail db/load.sql -n", True),
    ("python db/load.sql --version 2", True), ("python db/load.sql --co 3", True), ("python db/load.sql --collect-only rows", True),
    ("python db/load.sql --version", False), ("python --version db/load.sql", False), ("pytest --co tests/test_load.py", False),
    ("pytest tests/test_load.py --collect-only -q", False), ("uv run --python 3.12 pytest --co tests/test_load.py", False),
])
def test_an_option_and_its_value_say_nothing_about_the_program(command, runs):
    errors = _executed({"command": command, "proves": ["db/load.sql"], **_sampled("select x")})
    if runs:
        assert errors == []
    else:
        _only(errors, f"{LOAD_AT}no check runs db/load.sql")


@pytest.mark.parametrize("new,check,settled", [
    ("run(path)", {"command": "npm run build", "proves": ["docs/index-notes.md"]}, False),
    ("run(path)", {"command": "npm --silent run build", "proves": ["docs/index-notes.md"]}, False),
    ("load(path)", {"command": "python tools/reload.py", "proves": ["docs/index-notes.md"]}, False),
    ("load(path)", {"command": "python tools/build.py", "proves": ["the reloaded docs/index-notes.md"]}, False),
    ("main(path)", {"command": "python tools/build.py", "proves": ["docs/index-notes.md, the main table"]}, False),
    ("run(path)", {"command": "python -m pytest tests -k run", "proves": ["docs/index-notes.md"]}, True),
    ("run(path)", {"command": "python -m pytest tests/test_job.py::run", "proves": ["docs/index-notes.md"]}, True),
    ("run(path)", {"command": "python tools/build.py", "proves": ["run"]}, True),
    ("run(path)", {"command": "python tools/build.py", "proves": ["db/load.sql run"]}, True),
    ("run(path)", {"command": "python -c 'import load; load.run(1)'", "proves": ["docs/index-notes.md"]}, True),
    ("load_rows(path)", {"command": "cargo test load_rows", "proves": ["docs/index-notes.md"]}, True),
])
def test_the_name_of_a_part_is_a_word_of_its_own(new, check, settled):
    """The check stands behind the criterion of the other output, so only its words can tell that it runs the script."""
    def change(task):
        task["outputs"].append(copy.deepcopy(LOADS))
        task["changes"].append({"kind": "add", "new": new, "home": ["db/load.sql"], "step": 1, "criterion": "C1", "wired_at": ["src/orchard/index.py index_rows"],
                                "cases": [{"given": "one row", "kind": "works", "result": "one row", "test": "test_load.py::test_row"},
                                          {"given": "none", "kind": "fails", "result": "no input can fail", "test": "none"}]})
        task["changes"][0].update(home=["docs/index-notes.md"])
        task["criteria"][0]["id"] = "C1"
        task["criteria"].append({"id": "C2", "text": "The notes are built.", "checks": [{"expect": ["exit 0"], "fails_on": "today", **check}]})
    errors = [e for e in _task_errors(1, change) if "no check runs" in e]
    assert errors == [] if settled else len(errors) == 1, errors


@pytest.mark.parametrize("output,owed", [
    ({"path": "db/rows.ipynb"}, True), ({"path": "db/run.sh"}, True), ({"path": "db/rows.py", "action": "edit"}, True),
    ({"path": "db/rows.css"}, False), ({"path": "db/Makefile"}, False),
])
def test_an_executed_output_is_known_by_its_ending(output, owed):
    path = output["path"]
    more = {"holds": [{"name": "load_rows", "kind": "symbol", "from": "step 1", "criterion": "C2"}]} if output.get("action") else {}
    errors = [e for e in _executed({"command": f"grep -c load_rows {path}"}, output={**LOADS, **output, **more}) if "no check runs" in e]
    assert len(errors) == owed


def test_the_scripts_of_a_folder_owe_a_run_and_its_notes_none():
    def folder(*endings):
        output = {"path": "db/loads/", "action": "create", "endings": list(endings), "names_from": "{fact:row_size}", "adds_bytes": "40 lines",
                  "holds": [{"name": "load_rows", "kind": "symbol", "from": "step 1", "criterion": "C2"}]}
        return [e for e in _executed({"command": "grep -rc load_rows db/loads/"}, output=output) if "no check runs" in e]
    _only(folder(".sql"), f"{LOAD_AT}no check runs db/loads/")
    assert folder(".md") == []


def test_a_run_that_speaks_of_another_output_does_not_count():
    _only(_executed({"command": "python tools/notes.py docs/index-notes.md"}), f"{LOAD_AT}no check runs db/load.sql")
    _only(_executed({"command": "python tools/notes.py", "proves": ["docs/index-notes.md"]}), f"{LOAD_AT}no check runs db/load.sql")
    assert _executed({"command": "python tools/run.py", "proves": ["load_rows"]}) == []


def test_a_test_file_that_the_task_writes_runs_the_module_beside_it():
    def change(task):
        task["outputs"].append({"path": "tests/test_parse.py", "action": "create", "adds_bytes": "40 lines"})
        task["changes"][0]["home"].append("tests/test_parse.py")
        del task["criteria"][0]["checks"][0]["proves"]
    assert _task_errors(0, change) == []


RECORDS = {"tool": "grade.py 2.1", "repeats": 5, "record_rule": (
    "Missing: run it again. Empty: run it again. Double: keep the first one. Wrong version: drop it. Not exercised: drop it. "
    "The header shows a wrong switch, and such a record is dropped, while a failed run has the right header.")}
ONCE_AT = _task_error(0, ".criteria[0]")
ONCE_CHECK = f"{ONCE_AT}.checks[0]"


def _measured(kind="live", spec=None, criterion=None, **keys):
    """The errors of the sample whose check C1 runs in a step with an effect of this kind, or with `times: 5` for no kind."""
    def change(task):
        task["steps"][1].update(number=2, checks=["C1"], runs=[{"command": "python tools/grade.py", **({} if kind else {"times": 5})}])
        if kind:
            task["effects"] = [dict(PAID, kind=kind)]
        check = task["criteria"][0]["checks"][0]
        check.update({**RECORDS, **keys})
        for key in [name for name, value in keys.items() if value is GONE]:
            del check[key]
        task["criteria"][0].update({"text": "The run ends in time.", "outcomes": _outcomes("PASS", "not applicable"), **(criterion or {})})
    gate = {**GATE, "before": "QZX-S01-01-01"}
    spec = spec or make_spec_2()
    spec["sprints"][0]["sessions"][0]["gates"] = [copy.deepcopy(gate)]
    return _task_errors(0, change, spec)


def _with_items(*items):
    spec = make_spec_2()
    spec["items"] += items
    spec["facts"] += [{"id": "limit", "kind": "value", "value": 40, "from": "assumption"},
                      {"id": "rows_in", "kind": "measured", "command": "python -m pytest tests/test_parse.py", "counted": "The rows of the source"}]
    return spec


def _wish(name="R7", kind="requirement"):
    return {"id": name, "kind": kind, "statement": "A run ends below 40 seconds.", "tasks": ["QZX-S01-01-01"]}


def test_a_live_run_with_a_time_limit_that_nobody_asked_for_is_refused():
    start = f"{ONCE_CHECK}: 'expect' lets a figure of a measured run decide whether the work passes"
    limit = {"expect": ["exit 0", "<= 40"]}
    text = {"text": "The live run finishes below 40 seconds."}
    for source in ("{fact:limit}", "{fact:rows_in}", "docs/orchard-guide.md ## Ledger"):
        _only(_measured(spec=_with_items(_wish()), criterion=text, expect_from=source, **limit), start)
    _only(_measured(spec=_with_items(_wish("D7", "deliverable")), criterion=text, expect_from="D7", **limit), start)
    for kind in ("requirement", "exit criterion"):
        for source in ("R7", "R7, the time limit", "requirement R7"):
            assert _measured(spec=_with_items(_wish(kind=kind)), criterion=text, expect_from=source, **limit) == []
    assert _measured(spec=_with_items(), criterion={**text, "strength": "report"}, expect_from="{fact:limit}", **limit) == []


@pytest.mark.parametrize("kind", ["paid", "live", "run once", None])
def test_each_measured_check_is_found_by_its_step_or_its_record_rule(kind):
    errors = _measured(kind, spec=_with_items(), expect=["<= 40", 'has "rows"'], expect_from="{fact:limit}", **_sampled("40 rows"))
    _only(errors, f"{ONCE_CHECK}: 'expect' lets a figure")


@pytest.mark.parametrize("expect,ok", [
    (["exit 0"], True), (["= 0", 'has "rows"'], True), (["= {fact:rows_in}"], True), (['has "rows"'], True), (["<= {fact:limit}", 'has "rows"'], False),
])
def test_only_a_typed_figure_of_a_measured_run_is_refused(expect, ok):
    errors = _measured(spec=_with_items(), expect=expect, fails_on="a broken row", fails_with="1 failed", **_sampled("40 rows"))
    if ok:
        assert errors == []
    else:
        _only(errors, f"{ONCE_CHECK}: 'expect' lets a figure")


@pytest.mark.parametrize("command,expect,source,ok", [
    ("grep -c '^## Result' docs/index-notes.md", "= 1", "docs/orchard-guide.md ## Ledger", True), ("wc -l docs/index-notes.md", "= 12", "docs/orchard-guide.md ## Ledger", True),
    ("uv run --python 3.12 ruff check docs/index-notes.md", "= 1", "docs/orchard-guide.md ## Ledger", True),
    ("grep -c PASS docs/index-notes.md", ">= 4", "docs/orchard-guide.md ## Ledger", False), ("grep -c PASS docs/index-notes.md", "= {fact:limit}", "{fact:limit}", False),
    ("python tools/time.py docs/index-notes.md", "= 40", "docs/orchard-guide.md ## Ledger", False),
])
def test_an_exact_count_in_a_text_is_no_figure_of_the_run(command, expect, source, ok):
    errors = _measured("paid", spec=_with_items(), command=command, expect=[expect], expect_from=source, proves=["docs/index-notes.md"])
    errors = [e for e in errors if "a figure of a measured run" in e]
    assert errors == [] if ok else len(errors) == 1, errors


def test_a_fact_that_holds_0_types_no_figure():
    spec = _with_items()
    spec["facts"] += [{"id": "zero", "kind": "value", "value": 0, "from": "assumption"}]
    assert _measured(spec=spec, expect=["= {fact:zero}", 'has "rows"'], expect_from="{fact:zero}", fails_on="a broken row", fails_with="1 failed",
                     **_sampled("0 rows")) == []


def test_a_check_of_a_plain_step_may_hold_a_figure_from_a_fact():
    def errors(source):
        return _criterion_with(0, 0, [{"command": "python tools/key.py src/orchard/parse.py", "expect": ["exit 0", "<= 40"], "expect_from": source,
                                       "fails_on": "today"}], _with_items(_wish()), text="The module stays small.")
    assert errors("{fact:limit}") == []
    _only(errors("R7"), f"{ONCE_CHECK}: 'expect_from' must be")


def test_five_runs_without_a_word_on_an_empty_record_are_refused():
    assert _measured(None) == []
    rule = RECORDS["record_rule"].replace(" Empty: run it again.", "")
    _only(_measured(None, record_rule=rule), f"{ONCE_CHECK}: 'record_rule' does not say what happens to a record that is empty")
    for word, gone in (("missing", "Missing: run it again. "), ("double", "Double: keep the first one. "), ("of a wrong version", "Wrong version: drop it. "),
                       ("not exercised", "Not exercised: drop it. ")):
        _only(_measured(record_rule=RECORDS["record_rule"].replace(gone, "")), f"{ONCE_CHECK}: 'record_rule' does not say what happens to a record that is {word}")


def test_a_run_with_the_wrong_switch_that_counts_as_a_fail_is_refused():
    head, _the, _tail = RECORDS["record_rule"].partition("The header")
    start = f"{ONCE_CHECK}: 'record_rule' counts a run with a wrong setting as a FAIL"
    for text in ("A run with the wrong switch counts as a FAIL.", "Wrong switch: FAIL.", "A wrong setting is noted, and counts as a failure.",
                 "A record with a wrong input, or an old one, reads as failed.", "A wrong switch means FAIL."):
        _only(_measured(record_rule=head + text), start)
    _only(_measured(record_rule=head), f"{ONCE_CHECK}: 'record_rule' does not say what happens to a record with a wrong setting or input")
    for text in ("A run with the wrong switch is no FAIL: drop it.", "A wrong setting never counts as a FAIL.", "Wrong input: drop it, exit 1: FAIL.",
                 "Wrong input: failure of the harness, so run it again.",
                 "A wrong setting is told from a failed run by the header, and is run again."):
        assert _measured(record_rule=head + text) == [], text


FAIR = ("Missing: run it again. Empty: run it again. Double: keep the first one. Wrong version: drop it. Not exercised: drop it. "
        "Wrong setting: drop it, the header shows it. ")


@pytest.mark.parametrize("text", [
    "A run with no output counts as 0", "empty: counts 0", "missing records score 0", "Missing records count for zero", "empty: the record gets 0 points",
    "Treat an empty record as 0", "Empty records are counted as 0", "Not exercised: 0", "A record that was not exercised counts as 0", "empty = 0",
    "When a record is empty, it counts as 0", "If empty then count it as 0", "empty: note it, and then use 0", "An empty record is 0", "| empty | 0 |",
    "empty -> its score is 0", "A run whose output is empty counts as 0", "A run without a result counts as 0 in the mean", "empty: set the value to 0",
    "A record with a wrong version counts as 0", "Empty: run it twice. It then counts as 0", "A missing record is noted, which reads as 0",
    "A run with a wrong setting counts as 0", "A record counts as 0 when it is empty", "a missing record becomes 0", "Missing or empty: 0",
    "empty: value 0", "empty: give it 0 points", "empty: as 0", "For a missing record, use 0", "An empty record gives a score of 0", "missing: treated as 0",
    "empty: 0 points", "missing -> zero points", "empty: 0%", "empty: 0 %", "empty: 0.0", "empty: 0.00 points", "An empty record counts as 0.0", "missing: a score of 0.0",
    "empty: 0 for the run", "empty: 0 percent in the mean", "empty: zero for this case", "empty: 0 for that record", "empty: 0 for the record", "empty: 0 in this mean",
    "empty: 0 to it", "An empty record counts 0 for this run", "empty: 0 for this session in the total",
])
def test_a_bad_record_whose_action_gives_0_is_refused(text):
    _only(_measured(record_rule=f"{FAIR}{text}."), f"{ONCE_CHECK}: 'record_rule' lets a record that does not count read as 0")


@pytest.mark.parametrize("text", [
    "A wrong setting fails the run", "a wrong input makes the run a FAIL", "a wrong setting, treat as a FAIL", "Wrong flag: mark it failed",
    "Wrong flag: it counts as a FAIL of the work", "A run whose flag is wrong counts as a FAIL", "If the setting is wrong, the run counts as a FAIL",
    "A wrong setting is a failed run", "Another input means a failure", "A record with a wrong model setting is graded as FAIL", "A run with a wrong switch fails",
    "Count a run with a wrong option as a FAIL", "wrong parameter -> FAIL", "A wrong setting makes the check fail", "The header shows a wrong switch. Such a run counts as a FAIL",
    "wrong setting: record a FAIL", "A run with a wrong setting has failed", "A mismatched flag counts as a FAIL", "wrong setting or input: FAIL",
    "wrong setting: FAIL for the run", "wrong setting: a failed run of the check", "wrong setting: FAIL for this run", "wrong setting: a FAIL of that case",
])
def test_a_wrong_setting_whose_action_is_a_fail_is_refused(text):
    _only(_measured(record_rule=f"{FAIR}{text}."), f"{ONCE_CHECK}: 'record_rule' counts a run with a wrong setting as a FAIL")


@pytest.mark.parametrize("text", [
    "empty: run it again when the size is 0", "empty: a file whose row count is 0, run it again", "empty: the size is 0, so run it again",
    "An empty record has 0 rows and is run again", "empty: the tool reports 0, run it again", "empty: drop it, never count it as 0", "Do not treat a missing record as 0",
    "empty: run it again instead of counting it as 0", "A missing record must not be read as 0", "No record that is empty counts as 0", "Nothing here counts as 0",
    "A missing record is neither dropped nor counted as 0", "empty: the exit code is 0, run it again", "An empty record that counts as 0 today is dropped",
    "A non-empty answer without the key counts as 0", "A wrong answer counts as 0", "empty: drop it. Another answer scores 0", "Double: keep the first one, a wrong answer gets 0",
    "a record with a wrong flag is dropped and other runs count as FAIL", "wrong setting: drop it. An answer other than the option A is a FAIL",
    "A wrong setting is dropped, an answer without the key is a FAIL", "A run with the right flag and a wrong answer is a FAIL", "wrong flag: the start fails, so run it again",
    "A wrong flag fails to parse, so drop the record", "A run with a wrong flag fails, so run it again", "An empty record counts as a FAIL", "wrong input: drop it, never mark it failed",
    "A wrong setting is no failure", "wrong setting: a FAIL of the harness, run it again", "A wrong setting is handled by hand", "The version is 0.4", "The input holds 0 rows",
    "A wrong setting: set the flag to 0 and run it again", "Unless the record is empty, it counts as 0 or 1",
    "An empty record is dropped, and only a wrong answer counts as 0", "empty: drop it, because a record with 0 rows is no result",
    "Missing, empty, double: none of them counts as 0", "wrong setting: drop it. FAIL: the total is wrong", "wrong setting: drop it, a FAIL has the right header",
    "A run with a wrong setting is told from a FAIL by its header, and dropped", "wrong setting: rerun it rather than mark it as a FAIL",
    "empty: 0.5 points", "empty: 0.05", "empty: 0 rows in the file, run it again", "empty: 0 points are never given", "A wrong answer: 0 points",
    "wrong setting: FAIL in the header means that it is dropped", "empty: 0 in this file means a crash, run it again", "wrong setting: FAIL in that log, run it again",
])
def test_a_rule_that_only_looks_like_a_wrong_pair_passes(text):
    assert _measured(record_rule=f"{FAIR}{text}.") == []


def test_the_message_on_a_record_rule_states_the_accepted_form():
    for text in ("empty: counts 0", "wrong setting: FAIL"):
        assert "`<case>: <action>`, such as `" in _measured(record_rule=f"{FAIR}{text}.")[0]


@pytest.mark.parametrize("old,new,ok", [
    ("Empty: run it again.", "An empty record reads as 0.", False), ("Missing: run it again.", "Missing: counts as zero.", False),
    ("Double: keep the first one.", "Double: 0.", False), ("Not exercised: drop it.", "Not exercised counts as 0.", False),
    ("Empty: run it again.", "An empty record never reads as 0.", True), ("Double: keep the first one.", "Double: keep one. None of them may read as 0.", True),
    ("Wrong version: drop it.", "The version is 0.4, and a wrong version is dropped.", True),
    ("Empty: run it again.", "A record counts when its exit code is 0. Empty: run it again.", True),
])
def test_no_record_that_does_not_count_reads_as_0(old, new, ok):
    errors = _measured(record_rule=RECORDS["record_rule"].replace(old, new))
    if ok:
        assert errors == []
    else:
        _only(errors, f"{ONCE_CHECK}: 'record_rule' lets a record that does not count read as 0")


@pytest.mark.parametrize("kind,why", [
    ("paid", "the step of the check is paid, live or run once"), ("live", "the step of the check is paid, live or run once"),
    ("run once", "the step of the check is paid, live or run once"), (None, "the check or its step runs more than once"),
])
def test_a_check_over_run_records_owes_its_rule_its_tool_and_its_repeats(kind, why):
    for key in ("record_rule", "tool", "repeats"):
        errors = _measured(kind, **{key: GONE})
        assert len(errors) == 1 and errors[0].startswith(f"{ONCE_CHECK}: missing required key '{key}' (owed when "), errors
    assert why in _measured(kind, record_rule=GONE)[0]
    _only(_measured(kind, criterion={"outcomes": []}), f"{ONCE_AT}: missing required key 'outcomes' (owed when a check has a `record_rule`)")
    _only(_measured(kind, repeats=0), f"{ONCE_CHECK}: 'repeats' must be 1 or more")


def test_a_check_that_runs_once_in_a_plain_step_owes_no_record_rule():
    assert _check_with(0, 0, repeats=1) == [] and _task_errors(0, _set("steps", 1, "runs", value=[{"command": "git status", "times": 1}])) == []
    _only([e for e in _check_with(0, 0, repeats=5) if "'record_rule'" in e], f"{ONCE_CHECK}: missing required key 'record_rule' (owed when the check or its step")


def test_no_wrong_value_of_a_measured_check_ends_in_a_traceback(orchard):
    def full():
        spec = _with_items(_wish())
        task = spec["sprints"][0]["sessions"][0]["tasks"][0]
        task["steps"][1].update(number=2, runs=[{"command": "python tools/grade.py", "times": 5}])
        task["effects"] = [copy.deepcopy(PAID)]
        task["criteria"][0].update(outcomes=_outcomes("PASS", "none"), static_because="No server stands here", strength="must")
        task["criteria"][0]["checks"][0].update(RECORDS, expect=["<= {fact:limit}"], expect_from="R7")
        task["claims"].append(copy.deepcopy(SOURCED))
        return copy.deepcopy(spec)

    paths = [p for p in _paths_of(full()) if {"facts", "items", "criteria", "changes", "outputs", "effects", "claims", "steps"} & set(p)]
    assert len(paths) > 100
    for path in paths:
        for value in (None, 7, True, "", "x", [], [[]], [{}], {}, {"kind": []}):
            spec = full()
            owner = spec
            for part in path[:-1]:
                owner = owner[part]
            owner[path[-1]] = value
            assert isinstance(_lint_in(orchard, spec), list), (path, value)
