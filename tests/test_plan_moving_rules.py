"""Tests for scripts/plan_moving_rules.py: a value that another task moves, and the base of a git command."""

import copy
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import plan_fields as pf
import plan_moving_rules as rules
import scaffold_plan as sp
import test_plan_fields as base
from test_plan_fields import _commit, _lints, _one, _recovery
from test_scaffold_plan import make_spec

# pytest finds a fixture by its name in the module of the test.
sample = base.sample
FIRST, SECOND, THIRD = "QZX-S01-01-01", "QZX-S01-01-02", "QZX-S01-02-01"
COUNT = "grep -c '' docs/index-notes.md"
FULL = "0123456789abcdef0123456789abcdef01234567"


def _check(sample, command, *expect, entry=None, **more):
    """The last task, or `entry`, gets this one check."""
    (entry or sample.report)["criteria"][0]["checks"] = [{"command": command, "expect": list(expect), "fails_on": "today", **more}]


def _adds_tests(sample, path="tests/test_rows.py"):
    """The second task writes one more file."""
    sample.spec["sprints"][0]["sessions"][0]["tasks"][1]["outputs"].append({"path": path, "action": "create"})
    sample.index["outputs"].append({"path": path, "adds_bytes": "9 lines", "holds": [{"name": "test_rows", "kind": "symbol", "from": "step 1"}]})


def _moved(sample, **more):
    return [error for error in sample.derived(**more)[1] if "moves with the work of" in error]


def _claim(sample, command=COUNT, entry=None, **more):
    entry = entry or sample.report
    entry["claims"] = [{"id": "K1", "kind": "figure", "statement": "The notes have rows.", "command": command, "counted": "lines of the notes", **more}]


# ---- a typed value in `expect`

def test_a_typed_count_over_a_folder_that_another_task_fills_is_refused(sample):
    _adds_tests(sample)
    _check(sample, "ls tests/*.py | wc -l", "= 41", expect_from="the tree of today")
    _one(_moved(sample), "sprint[0].session[1].task[0].criteria[0].checks[0]: 'expect' holds the typed 41", SECOND, "{claim:K1}")


def test_a_count_that_cites_a_claim_passes_and_a_second_call_changes_nothing(sample):
    _adds_tests(sample)
    _claim(sample, "ls tests/*.py | wc -l")
    _check(sample, "ls tests/*.py | wc -l", "= {claim:K1}", proves=["Outputs/report.md"])
    spec, errors = sample.derived()
    claim = sp._plan_tasks(spec)[2]["claims"][0]
    assert errors == [] and claim["on_drift"] == "halt"
    before = copy.deepcopy(spec)
    assert pf.derive(spec, sample.root, config=sample.config) == [] and spec == before
    assert [error for error in _lints(sample) if "session[1]" in error] == []


@pytest.mark.parametrize(("command", "expect", "more", "refused"), [
    ("python -m pytest --collect-only -q tests | wc -l", "= 41", {}, True), ("python -m pytest -q", 'has "41 passed"', {}, True),
    ("python -m pytest -q tests/test_parse.py", 'has "41 passed"', {}, False), ("python -m pytest -q tests", "exit 0", {}, False),
    ("find tests -name '*.py' | wc -l", "= 41", {}, True), ("git ls-files tests | wc -l", "= 41", {}, True), ("git ls-files | wc -l", "= 41", {}, True),
    ("find docs -name '*.py' | wc -l", "= 41", {}, False), ("find . -name '*.md' | wc -l", "= 41", {}, True), ("git ls-files '*.py' | wc -l", "= 41", {}, True), ("ls -R . | wc -l", "= 41", {}, True), ("git ls-files '*.rs' | wc -l", "= 41", {}, False), ("ls | wc -l", "= 5", {}, False), ("ls tests | wc -l", "= 41", {}, True),
    ("ls tests/*.md | wc -l", "= 41", {}, False), ("grep -rc rows tests", "= 0", {}, False), ("grep -rl 'def rows' tests | wc -l", "= 1", {}, False),
    ("grep -rc rows tests", "= 7", {}, True), ("wc -c tests/test_rows.py", "<= 9000", {}, False), ("wc -l tests/test_rows.py", "= 90", {}, True),
    ("ls tests | wc -l", "= 41", {"expect_from": "docs/orchard-guide.md ## Ledger"}, False), ("ls tests | wc -l", "= 41", {"expect_from": "tests/"}, True),
    ("ls tests | wc -l", "= 3", {"expect_from": "items"}, False), ("cd tests && ls | wc -l", "= 41", {}, True), ("ls ./tests/ | wc -l", "= 41", {}, True)])
def test_only_a_number_that_the_work_of_another_task_moves_is_refused(sample, command, expect, more, refused):
    _adds_tests(sample)
    _check(sample, command, expect, **more)
    assert bool(_moved(sample)) is refused


def test_an_edit_moves_the_text_of_a_file_and_not_the_list_of_names(sample):
    _check(sample, "ls docs/index-notes.md docs/orchard-guide.md | wc -l", "= 2")
    assert _moved(sample) == []
    _check(sample, "wc -l < docs/index-notes.md", "= 20")
    _one(_moved(sample), SECOND)


def test_the_own_work_of_a_task_moves_no_number_of_its_checks(sample):
    _check(sample, "wc -l docs/index-notes.md", "= 20", entry=sample.index)
    assert _moved(sample) == []


def test_a_number_from_a_moving_fact_is_refused_in_each_form(sample):
    sample.spec["facts"].append({"id": "rows", "kind": "measured", "command": COUNT, "counted": "The lines"})
    for expect in ("= 41", ">= 41", "<= 41"):
        _check(sample, "wc -l docs/orchard-guide.md", expect, expect_from="{fact:rows} + 1")
        _one(_moved(sample), "41", SECOND)
    _check(sample, "wc -l docs/orchard-guide.md", "= 41", expect_from="{fact:S01-02.row_limit} + 1")
    assert _moved(sample) == []


def test_a_run_of_a_step_is_tested_like_a_check(sample):
    _adds_tests(sample)
    sample.report["steps"][0].update(runs=[{"command": "ls tests | wc -l", "expect": ["= 41"], "expect_from": "today"}], if_fails="Report it")
    _one(_moved(sample), "steps[0].runs[0]", "41")


def test_a_completed_task_moves_nothing_any_more(sample):
    _adds_tests(sample)
    _check(sample, "ls tests | wc -l", "= 41")
    _recovery(sample, "COMPLETE", "IN_PROGRESS")
    assert len(_moved(sample)) == 1
    _recovery(sample, "COMPLETE", "COMPLETE")
    assert _moved(sample) == []


@pytest.mark.parametrize(("command", "expect", "refused"), [
    ("git rev-parse --short HEAD", 'has "1a2b3c4"', True), ("git cat-file -t 1a2b3c4", 'has "commit"', False), ("cat docs/orchard-guide.md", 'has "1a2b3c4"', False)])
def test_a_typed_commit_of_today_is_refused(sample, command, expect, refused):
    _check(sample, command, expect)
    assert bool(_moved(sample) or [e for e in sample.derived()[1] if "next commit" in e]) is refused


def test_a_number_series_that_another_task_takes_moves_the_next_id(sample):
    _check(sample, "python tools/next_id.py --rule ids", 'has "R-105"')
    assert _moved(sample) == []
    sample.index["takes"] = [{"kind": "number", "name": "the rule ids"}]
    _one(_moved(sample), "R-105", SECOND)
    _claim(sample, "python tools/next_id.py --rule", statement="The next free rule id")
    assert sp._plan_tasks(sample.derived()[0])[2]["claims"][0]["on_drift"] == "substitute"


# ---- the word of a value

def test_a_value_that_a_criterion_a_path_or_a_stop_cites_halts_and_another_one_is_substituted(sample):
    _claim(sample)

    def word():
        return sp._plan_tasks(sample.derived()[0])[2]["claims"][0].get("on_drift")
    assert word() == "substitute"
    sample.report["steps"][0]["text"] = "Write {claim:K1} rows."
    assert word() == "substitute"
    sample.report["stops"] = [{"after_step": 1, "leaves": "{claim:K1} rows"}]
    assert word() == "halt"
    del sample.report["stops"]
    sample.report["criteria"][0]["text"] = "The report has {claim:K1} rows."
    assert word() == "halt"


def test_a_fact_in_the_path_of_an_output_halts(sample):
    sample.spec["facts"].append({"id": "rows", "kind": "measured", "value": "x", "command": COUNT, "counted": "The lines"})
    sample.spec["sprints"][0]["sessions"][1]["tasks"][0]["outputs"].append({"path": "docs/{fact:rows}.md", "action": "create"})
    assert next(fact for fact in sample.derived()[0]["facts"] if fact["id"] == "rows")["on_drift"] == "halt"


@pytest.mark.parametrize(("typed", "ok"), [("substitute", True), ("halt", False), ("pinned", False), ("halt because the number decides the design", True), ("pinned because", False)])
@pytest.mark.parametrize("kind", ["claim", "fact"])
def test_another_word_needs_its_reason(sample, typed, ok, kind):
    if kind == "claim":
        _claim(sample, on_drift=typed)
    else:
        sample.spec["facts"].append({"id": "rows", "kind": "measured", "command": COUNT, "counted": "The lines", "on_drift": typed})
    spec, errors = sample.derived()
    if ok:
        assert errors == [] and _lints(sample) == []
        assert (sp._plan_tasks(spec)[2]["claims"][0] if kind == "claim" else next(f for f in spec["facts"] if f["id"] == "rows"))["on_drift"] == typed
    else:
        _one(errors, "'on_drift' is", "the build computes substitute", "because <reason>")


def test_a_fact_that_only_its_writer_uses_does_not_move(sample):
    assert "on_drift" not in sample.derived()[0]["facts"][0]
    sample.report["steps"][0]["text"] = "Write {fact:row_size} rows."
    assert sample.derived()[0]["facts"][0]["on_drift"] == "substitute"


def test_a_fact_that_its_own_task_makes_does_not_move_with_that_task(sample):
    fact = {"id": "made", "kind": "handoff", "made_by": SECOND, "command": COUNT, "counted": "number: lines"}
    sample.spec["facts"].append(fact)
    sample.report["steps"][0]["text"] = "Write {fact:made} rows."
    assert "on_drift" not in sample.derived()[0]["facts"][1]


def test_the_text_marks_the_task_behind_which_the_value_is_measured(sample):
    _claim(sample, value=41)
    spec = sample.derived()[0]
    first, _index, report = sp._plan_tasks(spec)
    assert pf.substitute("It has {claim:K1} rows.", spec, report) == (f"It has {{census:K1}} (after task {SECOND}) rows.", [])
    assert pf.substitute("test {claim:K1}", spec, report, command=True) == ("test {census:K1}", [])
    sample.report["steps"][0]["text"] = "Write {fact:row_size} rows."
    spec = sample.derived()[0]
    first = sp._plan_tasks(spec)[0]
    assert pf.substitute("{fact:row_size}", spec, first) == ("{census:row_size}", []), "no earlier task moves it"


def test_a_task_of_version_1_moves_a_value_too(sample):
    old = make_spec()
    old["sprints"][0]["sessions"].append({**sample.spec["sprints"][0]["sessions"][1], "number": 3, "spec_version": 2})
    path = old["sprints"][0]["sessions"][0]["tasks"][0]["outputs"][0].split("`")[-1].strip()
    sample.files = {"S01-03": sample.files["S01-02"]}
    sample.files["S01-03"]["items"][0]["tasks"] = ["QZX-S01-03-01"]
    _claim(sample, f"wc -l {path}")
    sample.spec, before = old, copy.deepcopy(old["sprints"][0]["sessions"][:2])
    base._write(sample.root, "docs/parse-notes.md", "src/orchard/ledger.py")
    spec, _errors = sample.derived()
    assert spec["sprints"][0]["sessions"][2]["tasks"][0]["claims"][0]["on_drift"] == "substitute"
    assert spec["sprints"][0]["sessions"][:2] == before


# ---- the base of a git command

@pytest.mark.parametrize("command", [
    "git diff --stat HEAD~1", "git diff", "git diff --cached", "git log --oneline -5", "git show HEAD:docs/orchard-guide.md", "git diff main -- docs", "git diff -- {base}",
    "git -C docs diff --stat HEAD", "git diff 0123456", f"git diff {FULL}", "cd docs && git log main..HEAD | wc -l", "test -z \"$(git diff --name-only)\"",
    "git diff $BASE -- docs"])
def test_a_git_command_with_a_moving_base_is_refused(sample, command):
    _check(sample, command, "exit 0")
    _one(sample.derived()[1], "criteria[0].checks[0]: 'command' runs `git ", "next commit", "{base}")


@pytest.mark.parametrize("command", [
    "git diff --stat {base} -- docs", "git log --oneline {base}..HEAD", "git show {base}:docs/orchard-guide.md", "git -C docs diff {base}", "B={base}; git diff $B -- docs",
    "git diff --no-index docs/index-notes.md docs/orchard-guide.md", "git status --porcelain", "grep -c 'git diff HEAD' docs/orchard-guide.md", "git grep -c rows"])
def test_a_git_command_with_a_fixed_base_passes(sample, command):
    _check(sample, command, "exit 0")
    assert [error for error in sample.derived()[1] if "next commit" in error] == []


def test_a_full_commit_id_must_stand_in_a_fact(sample):
    sample.spec["facts"].append({"id": "start", "kind": "value", "value": FULL, "from": "assumption"})
    for command in (f"git diff {FULL} -- docs", "git diff {fact:start} -- docs", f"git show {FULL}:docs/orchard-guide.md"):
        _check(sample, command, "exit 0")
        assert sample.derived()[1] == []
    sample.spec["facts"][-1]["value"] = FULL[:7]
    _check(sample, "git diff {fact:start} -- docs", "exit 0")
    _one(sample.derived()[1], "next commit")
    sample.spec["facts"][-1] = {"id": "start", "kind": "handoff", "made_by": FIRST, "command": "git rev-parse HEAD", "counted": "text: the commit"}
    assert sample.derived()[1] == []


def test_a_comparison_with_the_base_in_expect_passes(sample):
    _check(sample, "git show HEAD:docs/orchard-guide.md", "same as base")
    assert sample.derived()[1] == []


def test_each_typed_command_is_tested(sample):
    _commit(sample)
    _claim(sample, "git log -1 --format=%cd")
    sample.report["steps"][0].update(runs=[{"command": "git diff HEAD~1"}], if_fails="Report it")
    sample.spec["facts"].append({"id": "last", "kind": "measured", "command": "git log -1 --stat", "counted": "The last commit"})
    errors = [error.partition(":")[0] for error in sample.derived()[1] if "next commit" in error]
    at = "sprint[0].session[1].task[0]"
    assert sorted(errors) == sorted(["plan.facts[1]", f"{at}.steps[0].runs[0]", f"{at}.claims[0]"])


def test_the_command_of_a_config_entry_is_not_typed(sample):
    config = {"repos": [{"path": ".", "generated": [{"from": ["docs/index-notes.md"], "writes": ["docs/list.md"], "command": "python tools/list.py",
                                                     "check": "git diff --exit-code docs/list.md"}]}]}
    assert not [error for error in sample.derived(config=config)[1] if "next commit" in error]


def test_an_old_plan_is_not_tested(tmp_path):
    spec = make_spec()
    spec["sprints"][0]["sessions"][0]["tasks"][0]["title"] = "git diff HEAD~1"
    before = copy.deepcopy(spec)
    assert pf.derive(spec, tmp_path) == [] and spec == before


@pytest.mark.parametrize("command", ["git log -1 --format=%H -- docs", "git log -n 1 --format=%h", "git log -n1 --pretty=format:%H", "git log --max-count=1 --oneline", "git log -1", "git -C docs log -1 --format='%H %s'",
                                     "git log -1 --format=%H | cut -c 1-7"])
def test_a_fact_and_a_claim_that_record_the_last_commit_need_no_base(sample, command):
    _commit(sample)
    sample.spec["facts"].append({"id": "last", "kind": "measured", "command": command, "counted": "text: the last commit"})
    _claim(sample, command)
    assert [error for error in base._lints(sample) if "next commit" in error or "open slot" in error] == []


@pytest.mark.parametrize("command", ["git log -2 --format=%H", "git log --format=%H", "git log -1 --format=%cd", "git log -1 --format=%%H", "git log -1 -p", "git log -1 --name-only --format=%H", "git diff --stat -- docs", "git log -n 10 --format=%H",
                                     "git log -1 --format=%H && git diff"])
def test_a_fact_that_compares_or_counts_needs_a_fixed_commit(sample, command):
    sample.spec["facts"].append({"id": "last", "kind": "measured", "command": command, "counted": "text: the last commit"})
    _one([error for error in sample.derived()[1] if "next commit" in error], "plan.facts[1]: 'command' runs `git ")


def test_a_check_that_reads_the_last_commit_needs_a_base(sample):
    _check(sample, "git log -1 --format=%H", "exit 0")
    _one(sample.derived()[1], "criteria[0].checks[0]: 'command' runs `git log`", "{base}")


def test_the_message_names_a_form_that_the_lint_takes(sample):
    _commit(sample)
    sample.spec["facts"].append({"id": "start", "kind": "value", "value": FULL, "from": "assumption"})
    for wrong, told in (("git diff --stat -- docs", "git diff {fact:<id>} -- <path>"), ("git show HEAD:docs/orchard-guide.md", "git show {fact:<id>}:<path>")):
        _claim(sample, wrong)
        errors = [error for error in sample.derived()[1] if "next commit" in error]
        _one(errors, "claims[0]: 'command'", told, "a full commit id")
        assert "{base}" not in errors[0]
        _claim(sample, told.replace("<id>", "start").replace("<path>", "docs/orchard-guide.md"))
        assert [error for error in base._lints(sample) if "next commit" in error or "open slot" in error] == []
    sample.spec["items"][1]["check"]["command"] = "git diff"
    _one([error for error in sample.derived()[1] if "next commit" in error], "plan.items[1].check: 'command'", "{fact:<id>}")


@pytest.mark.parametrize("value", ["docs/index-notes.md", ["docs/index-notes.md"], ["docs/orchard-guide.md", "docs/index-notes.md"]], ids=["text", "list of one", "list"])
def test_a_typed_count_over_the_files_of_a_fact_moves_as_over_a_typed_path(sample, value):
    sample.spec["facts"].append({"id": "listed", "kind": "set" if isinstance(value, list) else "name", "value": value, "from": "assumption"})
    _check(sample, "cat {fact:listed} | wc -l", "= 7")
    _one(_moved(sample), "'expect' holds the typed 7", SECOND)
    sample.spec["facts"][-1]["value"] = "docs/orchard-guide.md" if isinstance(value, str) else ["docs/orchard-guide.md"]
    assert _moved(sample) == []


def test_a_fact_whose_command_reads_the_files_of_a_list_moves_with_them(sample):
    sample.spec["facts"].append({"id": "listed", "kind": "set", "value": ["docs/index-notes.md"], "from": "assumption"})
    sample.spec["facts"].append({"id": "lines", "kind": "measured", "value": 3, "command": "cat {fact:listed} | wc -l", "counted": "lines of the notes"})
    sample.report["steps"][0]["text"] = "Write {fact:lines} rows and {fact:row_limit} at most."

    def drift():
        return next(fact.get("on_drift") for fact in sample.derived()[0]["facts"] if fact["id"] == "lines")
    assert drift() == "substitute"
    sample.spec["facts"][-2]["value"] = ["docs/orchard-guide.md"]
    assert drift() is None


def test_a_commit_that_the_command_names_by_a_list_may_stand_in_the_result(sample):
    sample.spec["facts"].append({"id": "listed", "kind": "set", "value": [FULL], "from": "assumption"})
    for command, count in ((f"git rev-parse {FULL}", 0), ("git rev-parse {fact:listed}", 0), ("git rev-parse main", 1)):
        _check(sample, command, f'has "{FULL}"')
        assert len([error for error in sample.derived()[1] if "'expect' holds the commit" in error]) == count


def test_the_folder_of_a_cd_is_a_look_only_for_a_caller_that_asks(sample):
    up = list(pf._walk(sample.derived()[0], sample.config, sample.root))[1][2]

    def keys(command, **more):
        return [look.key for look in rules._looks(command, {"command": command}, up, **more) if look.key == "web"]
    assert keys("cd web && npm run build") == [] and keys("cd web && npm run build", folders=True) == ["web"]
    assert keys("cd web && cat app.js", folders=True) == keys("cd web && echo ok", folders=True) == keys("cd web", folders=True) == keys("cd web && git tag", folders=True) == []
