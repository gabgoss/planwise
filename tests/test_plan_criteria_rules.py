"""Tests for scripts/plan_criteria_rules.py: the plan items, the criteria, the claims and the verdicts of version 2."""

import json
import shutil
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import scaffold_plan as sp
import scaffold_samples
from scaffold_samples import (
    BAD_WORDS,
    CONTROLS,
    DEFERRAL,
    GONE,
    INDEX_AT,
    INDEX_CHECK,
    NOTES_AT,
    NOTES_CHECK,
    POSTPONED,
    QUESTION,
    SOURCED,
    STATUS,
    TEMPLATES,
    VERDICT,
    _changed,
    _check_with,
    _completed,
    _criterion_with,
    _decision,
    _item_errors,
    _lint_in,
    _only,
    _outcomes,
    _sampled,
    _set,
    _task_error,
    _task_errors,
    _with_gate,
    _without,
    make_spec,
    make_spec_2,
)

# pytest finds a fixture by its name in the module of the test.
orchard = scaffold_samples.orchard

# ---- the plan items of version 2

@pytest.mark.parametrize("when", ["when there is time", "soon", "exists", "exists when there is time", "exists src/*.py",
                                  "exists src/a.py and src/b.py"])
def test_a_deferral_whose_condition_is_prose_is_refused(when):
    _only(_item_errors(dict(DEFERRAL, owed_when=when)), "plan.items[2]: 'owed_when' must be {command, expect} or `exists <path>`")


@pytest.mark.parametrize("when", ["exists src/orchard/reader.py", "exists docs/", {"command": "git tag -l v2", "expect": ["= 1"]}])
def test_a_deferral_with_a_condition_that_a_tool_can_test_passes(when, orchard):
    assert _item_errors(dict(DEFERRAL, owed_when=when)) == []
    spec = make_spec_2()
    spec["items"].append(dict(DEFERRAL, owed_when=when))
    assert _lint_in(orchard, spec) == []  # the path need not exist today


def test_the_condition_of_each_other_item_kind_has_the_same_form():
    item = {"id": "F1", "kind": "risk", "statement": "The file may grow.", "owed_to": "CiderPress",
            "answer": "It stays small", "owed_when": "later"}
    _only(_item_errors(item), "plan.items[2]: 'owed_when' must be")


@pytest.mark.parametrize("kind", ["requirement", "constraint", "flag"])
def test_an_item_with_neither_a_task_nor_a_receiver_is_refused(kind):
    errors = _item_errors({"id": "F1", "kind": kind, "statement": "The ledger has one owner."})
    assert len(errors) == 2, errors
    assert errors[0].startswith("plan.items[2]: missing required key 'tasks' (owed when `owed_to` is absent")
    assert errors[1].startswith("plan.items[2]: missing required key 'owed_to' (owed when `tasks` is absent")


@pytest.mark.parametrize("key", ["reason", "owed_to", "owed_when"])
def test_a_deferral_owes_its_reason_its_receiver_and_its_condition(key):
    errors = _item_errors(dict(_without(DEFERRAL, key), tasks=["QZX-S01-01-01"]) if key != "owed_when" else _without(DEFERRAL, key))
    if key == "owed_to":  # without a receiver nothing owes the condition, and the sample still holds one
        assert errors and all("'owed_to'" in e for e in errors), errors
    else:
        _only(errors, f"plan.items[2]: missing required key '{key}'")


def test_an_item_id_that_another_item_holds_is_refused():
    _only(_item_errors(dict(DEFERRAL, id="R1")), "plan.items[2]: 'id' is R1, which plan.items[1] already holds")


def _with_empty(level):
    """The sample with a second sprint that has no session, or a second session that has no task."""
    spec = make_spec_2()
    if level == "sprint":
        spec["sprints"].append({"number": 2, "name": "LedgerExport", "purpose": "Export the ledger", "sessions": []})
    else:
        spec["sprints"][0]["sessions"].append({"number": 2, "name": "WritePath", "objective": "Write the ledger", "tasks": []})
    return spec


@pytest.mark.parametrize("level,where,names,wrong", [
    ("sprint", "sprint[1]: 'sessions' is empty, and no deferral names S02 in `owed_to`", ["S02", "QZX-S02"],
     ["S01", "S02-01", "ABC-S02", "CiderPress"]),
    ("session", "sprint[0].session[1]: 'tasks' is empty, and no deferral names S01-02 in `owed_to`", ["S01-02", "QZX-S01-02"],
     ["S01", "S02", "S01-01", "ABC-S01-02"]),
])
def test_an_empty_sprint_or_session_needs_a_deferral(level, where, names, wrong):
    _only(sp.lint_spec(_with_empty(level), TEMPLATES), where)
    for name in names:
        assert _item_errors(dict(DEFERRAL, owed_to=name), _with_empty(level)) == [], name
    for name in wrong:
        _only(_item_errors(dict(DEFERRAL, owed_to=name), _with_empty(level)), where)
    flag = dict(_without(DEFERRAL, "reason", "reason_from"), kind="flag", owed_to=names[0])
    _only(_item_errors(flag, _with_empty(level)), where)


def test_a_version_1_spec_may_hold_an_empty_sprint_and_session():
    spec = make_spec()
    spec["sprints"][0]["sessions"][1]["tasks"] = []
    spec["sprints"].append(dict(spec["sprints"][0], number=2, sessions=[]))
    assert sp.lint_spec(spec, TEMPLATES) == []
    spec["sprints"][0]["sessions"][1] = {"number": 2, "name": "WritePath", "objective": "Write", "spec_version": 2, "tasks": []}
    _only(sp.lint_spec(spec, TEMPLATES), "sprint[0].session[1]: 'tasks' is empty")


REVIEWED = {"path": "docs/Reviews/orchard.md", "part": "## Export"}


def test_a_postponed_finding_that_no_fact_shows_is_refused():
    assert _item_errors(POSTPONED) == []
    errors = _item_errors(_without(POSTPONED, "shown_by", "remedy_changes"))
    owed = "(owed when the item postpones a finding)"
    assert errors == [f"plan.items[2]: missing required key 'shown_by' {owed}",
                      f"plan.items[2]: missing required key 'remedy_changes' {owed}"]


def test_a_deferral_from_a_review_file_postpones_a_finding():
    item = dict(_without(POSTPONED, "finding"), source=REVIEWED)
    assert _item_errors(item) == []
    _only(_item_errors(_without(item, "shown_by")), "plan.items[2]: missing required key 'shown_by'")
    _only(_item_errors(_without(item, "remedy_changes")), "plan.items[2]: missing required key 'remedy_changes'")
    assert _item_errors(dict(DEFERRAL, source={"path": "docs/orchard-guide.md", "part": "## Export"})) == []


def test_a_finding_shown_by_no_fact_with_a_command_is_refused():
    module = {"id": "module", "kind": "name", "value": "parse_rows", "from": "assumption"}
    spec = make_spec_2()
    spec["facts"].append(module)
    _only(_item_errors(dict(POSTPONED, shown_by="module"), spec),
          "plan.items[2]: 'shown_by' must name a fact with a `command` that shows the fault, got \"module\"")
    _only(_item_errors(dict(POSTPONED, shown_by="nowhere")), "plan.items[2]: 'shown_by' must name a fact")


RULE = {"id": "R2", "kind": "rule", "statement": "Every script prints LF only."}


def test_a_rule_with_neither_a_check_nor_a_task_is_refused():
    errors = _item_errors(RULE)
    for key in ("check", "tasks"):
        assert sum(e.startswith(f"plan.items[2]: missing required key '{key}'") for e in errors) == 1, errors


def test_a_rule_without_a_check_command_gives_the_reason_and_its_tasks():
    untestable = dict(RULE, check="none because a person reads the output", tasks=["QZX-S01-01-01"])
    assert _item_errors(untestable) == []
    assert any(e.startswith("plan.items[2]: missing required key 'tasks'") for e in _item_errors(_without(untestable, "tasks")))
    receiver = dict(_without(untestable, "tasks"), owed_to="CiderPress", owed_when="exists docs/lf.md")
    _only(_item_errors(receiver), "plan.items[2]: missing required key 'tasks' (owed when `check` is no command)")
    for text in ("somebody looks at it", "none", "none because "):
        _only(_item_errors(dict(untestable, check=text)), "plan.items[2]: 'check' must be {command, expect, fails_on, fails_with} or")


def test_a_question_to_the_user_that_no_gate_asks_is_refused():
    assert _item_errors(QUESTION, _with_gate()) == []
    ways = ("plan.items[2]: nobody settles the question Q3. Its decider is the user, so type the 'answer', or add a gate "
            "before the first task that uses it and name the gate in 'settled_by', got")
    _only(_item_errors(QUESTION), f'{ways} "G1"')
    _only(_item_errors(dict(QUESTION, settled_by="QZX-S01-01-01"), _with_gate()), ways)
    assert any(e.startswith(f"{ways} null") for e in _item_errors(_without(QUESTION, "settled_by")))


def test_a_question_with_an_answer_or_another_decider_needs_no_gate():
    assert _item_errors(dict(_without(QUESTION, "settled_by"), answer="The key column")) == []
    assert _item_errors(dict(QUESTION, decider="the parser task", settled_by="QZX-S01-01-01")) == []


@pytest.mark.parametrize("key", ["decider", "default", "settled_by"])
def test_a_question_owes_its_decider_its_default_and_who_settles_it(key):
    item = dict(QUESTION, decider="the parser task")
    errors = _item_errors(_without(item, key), _with_gate())
    assert any(e.startswith(f"plan.items[2]: missing required key '{key}'") for e in errors), errors


def _reason(orchard, source):
    spec, notes = make_spec_2(), []
    spec["items"].append(_decision(source))
    return sp.lint_spec(spec, TEMPLATES, orchard.root, config=orchard.config, notes=notes), notes


def test_a_reason_that_its_source_does_not_say_is_refused(orchard):
    guide = orchard.root / "docs" / "orchard-guide.md"
    guide.write_text("# Guide\n\nThe owner wants\none file.\n", encoding="utf-8")
    errors, notes = _reason(orchard, 'docs/orchard-guide.md "The owner refuses two files"')
    _only(errors, "plan.items[2]: 'reason_from' quotes words that docs/orchard-guide.md does not hold: "
                  '"The owner refuses two files"')
    assert notes == []
    errors, notes = _reason(orchard, 'docs/orchard-guide.md "The owner wants one file"')
    assert errors == []
    _only(notes, 'plan.items[2]: the reason "The owner asked for it" rests on these words of docs/orchard-guide.md: '
                 '"The owner wants one file"')
    errors, notes = _reason(orchard, 'docs/gone.md "The owner wants one file"')
    _only(errors, "plan.items[2]: 'reason_from' names docs/gone.md, which is no file")


def test_an_own_judgment_needs_no_source_and_each_other_form_is_refused(orchard):
    assert _reason(orchard, "own judgment") == ([], [])
    for source in ("the owner said so", "docs/orchard-guide.md", '"The owner wants one file"', 'docs/orchard-guide.md ""',
                   'the notes of the owner "one file"', 'docs/*.md "one file"'):
        errors, notes = _reason(orchard, source)
        _only(errors, "plan.items[2]: 'reason_from' must be a path with quoted words, or `own judgment`, got")
        assert notes == []


def test_without_a_project_root_no_reason_is_looked_up():
    notes, spec = [], make_spec_2()
    spec["items"].append(_decision('docs/gone.md "one file"'))
    assert sp.lint_spec(spec, TEMPLATES, notes=notes) == [] and notes == []


def test_lint_spec_prints_the_found_words_beside_the_reason(orchard, capsys):
    config = orchard.root / "planwise" / "config.yaml"
    config.parent.mkdir()
    shutil.copyfile(sp.PLUGIN_ROOT / "config.yaml.template", config)
    spec = make_spec_2()
    spec["items"].append(_decision('docs/orchard-guide.md "# Notes"'))
    path = orchard.root / "spec.json"
    path.write_text(json.dumps(spec), encoding="utf-8")
    assert sp.main(["lint-spec", "--spec", str(path), "--config", str(config)]) == 0
    assert capsys.readouterr().out.splitlines() == [
        'NOTE: plan.items[2]: the reason "The owner asked for it" rests on these words of docs/orchard-guide.md: "# Notes"',
        "lint=clean"]


# ---- the criteria of version 2 and their checks

def test_a_criterion_without_a_check_is_refused():
    _only(_task_errors(0, _set("criteria", 1, value={"id": "C2", "text": "The loader handles empty files."})),
          f"{NOTES_AT}: missing required key 'checks'")


def test_a_check_owes_a_command_or_a_method():
    errors = _check_with(0, 0, command=GONE)
    assert any(e.startswith(_task_error(0, ".criteria[0].checks[0]: missing required key 'command'")) for e in errors), errors
    _only(_check_with(1, 0, reads=GONE), f"{INDEX_CHECK}: missing required key 'reads' (owed when `method` is given)")
    _only(_check_with(0, 1, owner="reviewer"), f"{NOTES_CHECK}: 'owner' must be one of runner, orchestrator")


GREPS = {"command": "grep -c TODO docs/index-notes.md", "expect": ["empty"], "fails_on": "today", **_sampled()}
WORDY = {"command": "grep -c '^## Key Order' docs/index-notes.md", "expect": ["= 1"], "expect_from": "docs/orchard-guide.md ## Ledger", "fails_on": "today",
         **_sampled("## Key Order")}


def _derived_checks(*checks, **criterion):
    """The errors behind `derive` when the second task has these checks in its one criterion."""
    def change(task):
        task["criteria"][0].update(checks=[dict(check) for check in checks], **criterion)
    return _completed(_changed(1, change))


def _passes_today(check):
    return {**check, "fails_on": "a copy without the part", "fails_with": "0"}


def test_a_task_whose_checks_all_pass_before_the_work_is_refused():
    start = _task_error(1, ": each check of the task passes on the tree that the task receives")
    assert _derived_checks(WORDY) == [] and _derived_checks(_passes_today(WORDY), WORDY) == []
    _only(_derived_checks(_passes_today(WORDY)), start)
    _only(_derived_checks(_passes_today(WORDY), dict(_passes_today(WORDY), command="grep -c 'Key' docs/index-notes.md")), start)
    _only(_derived_checks(WORDY, strength="report"), start)


@pytest.mark.parametrize("action", ["create", "edit", "delete", "move"])
def test_each_change_of_a_file_owes_a_check_that_fails_before_the_work(action):
    def change(task):
        task["outputs"][0].update(action=action, **({"moved_from": "docs/old-notes.md"} if action == "move" else {}))
        task["criteria"][0]["checks"] = [_passes_today(WORDY)]
    errors = [e for e in _completed(_changed(1, change)) if "each check of the task passes" in e]
    assert len(errors) == 1, errors


def test_a_task_that_writes_no_file_owes_no_check_that_fails_before_the_work():
    def change(task):
        task.update(outputs=[], changes=[])
        task["criteria"][0]["checks"] = [_passes_today(dict(WORDY, proves=["The part"]))]
    assert not [e for e in _completed(_changed(1, change)) if "each check of the task passes" in e]


def test_a_spec_before_derive_is_not_asked_for_a_check_of_the_kind_work():
    assert _criterion_with(1, 0, checks=[_passes_today(WORDY)]) == []


@pytest.mark.parametrize(("expects", "ok"), [
    ([["empty"]], False), ([['not "TODO"']], False), ([["<= 90"]], False), ([["= 0"]], False), ([["exit 1", "empty"]], False),
    ([["exit 0", 'not "TODO"']], True), ([["exit 0", "<= 90"]], True), ([["exit 0", "empty"]], False), ([["exit 0", "= 0"]], False),
    ([["exit 1", 'not "TODO"']], False), ([["exit 0", "<= 0"]], False), ([["empty"], ['not "FIXME"'], ["<= 90"]], False), ([[">= 0"]], False),
    ([["empty"], ["= 1"]], True), ([["empty"], [">= 1"]], True), ([['not "TODO"', 'has "Rows"']], True), ([[">= 1", "<= 90"]], True),
    ([["empty"], ["exit 0"]], True), ([["exit 1"]], True), ([["same as base"]], True), ([["<= {fact:row_size}"]], False),
    ([["empty"], ["= {fact:row_size}"]], True),
])
def test_a_criterion_of_absences_owes_a_check_that_something_is_present(expects, ok):
    checks = [dict(GREPS, command=f"python tools/key.py {k} docs/index-notes.md", expect=expect, expect_from="docs/orchard-guide.md ## Ledger", tool="key.py 1")
              for k, expect in enumerate(expects)]
    start = f"{INDEX_AT}: each check expects `empty`, `not`, 0 or an upper limit"
    errors = [e for e in _derived_checks(*checks) if "each check" in e]
    assert errors == [] if ok else (len(errors) == 1 and errors[0].startswith(start)), errors


def test_a_criterion_of_two_empty_searches_is_refused_and_a_third_check_repairs_it():
    second = dict(GREPS, command="grep -c FIXME docs/index-notes.md")
    _only(_derived_checks(GREPS, second), f"{INDEX_AT}: each check expects")
    assert _derived_checks(GREPS, second, WORDY) == []


# ---- the claims and the verdicts of version 2

CLAIM_AT = _task_error(0, ".claims[0]")


def _claim_errors(claim):
    return _task_errors(0, _set("claims", value=[claim]))


def test_a_claim_without_evidence_is_refused():
    errors = _claim_errors({"kind": "behavior", "statement": "The loader has two callers."})
    for key in ("command", "source", "unverified"):
        assert any(e.startswith(f"{CLAIM_AT}: missing required key '{key}'") for e in errors), (key, errors)
    assert _claim_errors({"kind": "behavior", "statement": "Two callers.", "command": "grep -rl load_rows src"}) == []
    _only(_claim_errors(dict(SOURCED, on_drift="halt")), f"{CLAIM_AT}: missing required key 'command' (owed when `on_drift` is given")


def test_a_claim_that_only_a_source_supports_owes_its_commit_and_date():
    assert _claim_errors(SOURCED) == []
    for key in ("commit", "date"):
        for more in ({}, {"unverified": "The host hides its log"}):
            _only(_claim_errors(_without(dict(SOURCED, **more), key)), f"{CLAIM_AT}: missing required key '{key}'")


@pytest.mark.parametrize("key,value,ok", [
    ("commit", "base", True), ("commit", "{fact:row_size}", True), ("commit", "the last one", False), ("commit", "HEAD", False),
    ("date", "yesterday", False), ("date", "14.01.2030", False),
])
def test_the_commit_and_the_date_of_a_claim_have_one_form(key, value, ok):
    errors = _claim_errors(dict(SOURCED, **{key: value}))
    if ok:
        assert errors == []
    else:
        _only(errors, f"{CLAIM_AT}: '{key}' must be ")


def test_an_unverified_claim_gives_its_reason():
    claim = {"kind": "behavior", "statement": "The host retries a call."}
    assert _claim_errors(dict(claim, unverified="The host hides its log")) == []
    for word in ("yes", "unverified", "none.", "unknown"):
        _only(_claim_errors(dict(claim, unverified=word)), f"{CLAIM_AT}: 'unverified' must say why")


def test_an_absence_whose_search_saw_no_file_is_refused():
    absent = {"kind": "absence", "statement": "No other script reads the key.", "command": "grep -rl key src"}
    start = f"{CLAIM_AT}: 'counted' must open with the number of members that the search saw"
    for counted in ("0 files below src", "00 files", "The scripts below src", "no files", "all 12 files"):
        _only(_claim_errors(dict(absent, counted=counted)), start)
    for counted in ("12 files below src", "1 file", "1,204 files at base", "10 files", "{fact:row_size} files below src"):
        assert _claim_errors(dict(absent, counted=counted)) == [], counted
    _only(_claim_errors(dict(absent, counted="{fact:nowhere} files")), start)
    figure = dict(absent, kind="figure", counted="The keys below src, one per line")
    assert _claim_errors(figure) == []


@pytest.mark.parametrize("value,ok", [(0, False), ("0", False), ("0 files", False), (0.0, False), (12, True), ("12 files", True), ("0.4", True), ("docs", True)])
def test_an_absence_reads_the_number_behind_a_citation(value, ok):
    spec = make_spec_2()
    spec["facts"].append({"id": "seen", "kind": "value", "value": value, "from": "assumption"})
    absent = {"kind": "absence", "statement": "No other script reads the key.", "command": "grep -rl key src", "counted": "{fact:seen} files below src"}
    errors = _task_errors(0, _set("claims", value=[absent]), spec)
    figure = {"id": "K9", "kind": "figure", "statement": "The files.", "command": "ls src", "value": value, "counted": "The files below src"}
    cited = _task_errors(0, _set("claims", value=[figure, dict(absent, id="K8", counted="{claim:K9} files below src")]))
    for found, at in ((errors, CLAIM_AT), (cited, _task_error(0, ".claims[1]"))):
        if ok:
            assert found == []
        else:
            _only(found, f"{at}: 'counted' must open with the number of members that the search saw")


def test_a_cited_0_on_a_new_file_proves_nothing_today():
    for value in (0, 3):
        spec = make_spec_2()
        spec["facts"].append({"id": "todos", "kind": "value", "value": value, "from": "assumption"})
        spec["sprints"][0]["sessions"][0]["tasks"][0]["outputs"].append({"path": "tests/test_new.py", "action": "create", "adds_bytes": "40 lines"})
        errors = _check_with(0, 0, spec, command="grep -c TODO tests/test_new.py", expect=["= {fact:todos}"], expect_from="{fact:todos}", proves=["parse.py"])
        assert len([e for e in errors if "'fails_on' is today" in e]) == (value == 0), errors


@pytest.mark.parametrize("path,ok", [
    ("planwise/Plans/CiderPress/CDR-Master-Plan.md", False), ("Outputs/count.md", False), ("Outputs/count.py", False), ("docs/Reviews/round-1.md", False),
    ("labs/Outputs/count.csv", False), ("planwise/Backlog/BLI-012-Press.md", False), ("BLI-012", False), ("notes/CDR-S01-01-02-Opus-Press.md", False),
    ("notes/CDR-S01-01-Orchestration.md", False),
    ("src/orchard/load.py", True), ("src/Reviews/Index.cs", True), ("src/Plans/index.ts", True), ("docs/Disaster-Recovery.md", True), ("docs/plans.md", True),
])
def test_a_claim_that_rests_on_a_plan_document_is_refused(path, ok):
    claim = dict(SOURCED, source={"path": path, "part": "load_rows"})
    for kind in ("behavior", "figure"):
        errors = _claim_errors(dict(claim, kind=kind, counted="The callers"))
        if ok:
            assert errors == []
        else:
            _only(errors, f"{CLAIM_AT}: 'source' names {path}, ")
    assert _claim_errors(dict(claim, command="grep -rl load_rows src")) == []
    assert _claim_errors(dict(claim, unverified="The host hides its log")) == []
    assert _claim_errors({**claim, "kind": "quote", "source": {"path": path}}) == []


def test_the_config_says_where_the_plans_and_the_backlog_stand(orchard):
    root = orchard.root
    config = {**orchard.config, "_plans_dir": root / "work" / "roadmaps", "_backlog_dir": root / "work" / "todo"}

    def refused(path):
        claim = dict(SOURCED, source={"path": path, "part": "load_rows"})
        errors = sp.lint_spec(_changed(0, _set("claims", value=[claim])), TEMPLATES, orchard.root, config=config)
        return any("'source' names" in e for e in errors)
    assert refused("work/roadmaps/CiderPress/notes.md") and refused("work/todo/press.md") and refused(str(root / "work" / "todo" / "press.md"))
    assert not refused("work/guide.md") and not refused("src/todo/press.py")


def test_a_code_file_below_the_configured_plans_folder_is_evidence(orchard):
    config = {**orchard.config, "_plans_dir": orchard.root / "work" / "roadmaps", "_backlog_dir": orchard.root / "work" / "todo"}
    for path, ok in (("work/roadmaps/Lab/run.py", True), ("work/todo/press.py", True), ("work/roadmaps/Lab/run.md", False)):
        claim = dict(SOURCED, source={"path": path, "part": "load_rows"})
        errors = sp.lint_spec(_changed(0, _set("claims", value=[claim])), TEMPLATES, orchard.root, config=config)
        assert (not any("'source' names" in e for e in errors)) == ok, (path, errors)


def test_a_status_owes_a_command_that_reads_something():
    status = {"kind": "status", "statement": "The press item is open."}
    _only(_claim_errors(dict(SOURCED, **status)), f"{CLAIM_AT}: missing required key 'command'")
    _only(_claim_errors(dict(status, command="echo open")), f"{CLAIM_AT}: 'command' reads neither the item, the plan nor the repository")
    for command in ("grep -c open planwise/Backlog/BLI-012-Press.md", "git status --porcelain", "test -e docs/a.md"):
        assert _claim_errors(dict(status, command=command)) == []


NO_ROWS = object()


def _verdict_errors(part=None, rows="Rule: >= 1", mode=None, then="stop", edit=None, **verdict):
    """The errors of the sample whose first task gives one verdict for each row of a table, or `part` in place of the table."""
    spec = make_spec_2()
    words = _outcomes("PASS", *BAD_WORDS)
    words[0]["then"] = then
    spec["facts"].append({"id": "grades", "kind": "words", "from": "assumption", "outcomes": words})
    session = spec["sprints"][0]["sessions"][0]
    if mode:
        session["mode"] = mode
    task = session["tasks"][0]
    column = {"name": "Class", "kind": "column", "from": "step 1", "criterion": "C2"}
    task["outputs"][1]["holds"] += [dict(column, name="Rule"), column] if part is None else [part] if part else []
    if part is None:
        task["outputs"][1]["rows"] = [rows]
    task["verdicts"] = [{**VERDICT, "name": "Class", **verdict}]
    if part != {}:
        task["criteria"][1]["outcomes"] = _outcomes("PASS", *BAD_WORDS)
    if edit:
        edit(task)
    return sp.lint_spec(spec, TEMPLATES)


VERDICT_AT = _task_error(0, ".verdicts[0]")


def test_a_verdict_table_without_known_answers_is_refused():
    _only(_verdict_errors(), f"{VERDICT_AT}: a verdict table with more than one row owes two or more `controls`")
    _only(_verdict_errors(controls=CONTROLS[:1]), f"{VERDICT_AT}: a verdict table with more than one row owes")
    _only(_verdict_errors(controls=[CONTROLS[0], dict(CONTROLS[1], answer="PASS")]), f"{VERDICT_AT}: a verdict table with more than one row owes")
    _only(_verdict_errors(controls=[CONTROLS[0], dict(CONTROLS[1], item="Rule 4")]), f"{VERDICT_AT}: a verdict table with more than one row owes")
    assert _verdict_errors(controls=CONTROLS) == []


def test_a_known_answer_is_a_word_of_the_verdict():
    _only(_verdict_errors(controls=[CONTROLS[0], dict(CONTROLS[1], answer="maybe")]),
          f"{VERDICT_AT}.controls[1]: 'answer' must be a word of the verdict")


def test_a_verdict_table_with_one_row_owes_no_known_answer():
    def items(*names):
        def change(task):
            task["criteria"][1]["items"] = list(names)
            task["criteria"][1]["checks"].append({"method": "Read each row", "reads": ["docs/parse-notes.md"], "expect": ['seen "a row"'],
                                                  "fails_on": "a copy without the row", "fails_with": "no row"})
        return change
    assert _verdict_errors(rows="Rule: items of C2", edit=items("Rule 4")) == []
    _only(_verdict_errors(rows="Rule: items of C2", edit=items("Rule 4", "Rule 9")), f"{VERDICT_AT}: a verdict table with more than one row owes")


def test_a_direct_session_takes_no_known_answer():
    start = f"{VERDICT_AT}: a DIRECT session would read the known answers"
    for controls in ([], CONTROLS):
        errors = _verdict_errors(mode="DIRECT", controls=controls)
        _only(errors, start)
        assert "`mode: DELEGATED`" in errors[0]
    _only(_verdict_errors(part=STATUS, mode="DIRECT", controls=CONTROLS), start)
    assert _verdict_errors(part=STATUS, mode="DIRECT") == []
    assert _verdict_errors(mode="DELEGATED", controls=CONTROLS) == []


def test_a_verdict_that_no_output_holds_is_refused():
    errors = _verdict_errors(part={})
    _only(errors, f"{VERDICT_AT}: no output holds the verdict Class")
    assert _verdict_errors(part=STATUS) == []


def test_each_part_that_gives_a_verdict_owes_an_entry():
    second = _task_errors(0, lambda task: task["outputs"][1]["holds"].append(STATUS))
    assert any(e.startswith(_task_error(0, ": missing required key 'verdicts'")) for e in second), second
    more = dict(STATUS, name="Route")
    _only(_verdict_errors(part=STATUS, edit=lambda task: task["outputs"][1]["holds"].append(more)),
          _task_error(0, ".outputs[1].holds[2]: the part Route gives a verdict, and no entry of `verdicts` describes it"))


@pytest.mark.parametrize("key", ["words", "evidence", "recompute"])
def test_a_verdict_owes_its_words_its_evidence_and_the_way_to_it(key):
    errors = _verdict_errors(part=STATUS, edit=lambda task: task["verdicts"][0].pop(key))
    assert any(e.startswith(f"{VERDICT_AT}: missing required key '{key}'") for e in errors), errors


def test_a_result_that_decides_later_work_owes_a_status():
    later = "QZX-S01-01-02"
    _only(_verdict_errors(then=later, controls=CONTROLS), _task_error(0, f": an outcome sends the work to {later}, and no output holds a part"))
    assert _verdict_errors(part=STATUS, then=later) == []
    assert _verdict_errors(then="QZX-S01-01-01 runs step 1 again", controls=CONTROLS) == []
    outcomes = [{"value": "one file", "then": f"{later} reads it"}, {"value": "two files", "then": "stop"}]
    _only(_task_errors(0, _set("criteria", 1, "outcomes", value=outcomes)), _task_error(0, f": an outcome sends the work to {later}"))


@pytest.mark.parametrize("second,ok", [
    ("QZX-S01-01-02", True), ("QZX-S01-01-01", False), ("QZX-S01-01-07", False), ("the next reader", False)])
def test_a_second_reader_is_a_later_task(second, ok):
    errors = _verdict_errors(part=STATUS, second=second)
    if ok:
        assert errors == []
    else:
        _only(errors, f"{VERDICT_AT}: 'second' must name a later task of the plan")
