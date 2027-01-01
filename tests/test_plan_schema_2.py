"""Tests for scripts/plan_schema_2.py and scripts/plan_value_forms.py: the version of a spec, the keys and forms of version 2, and its facts, titles, numbers and abbreviation."""

import copy
import json
import re
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import config_loader
import generate_plans_index as gpi
import plan_register
import scaffold_plan as sp
import scaffold_samples
from scaffold_samples import (
    DEFERRAL,
    GONE,
    TASK_1,
    TASK_2,
    TEMPLATES,
    VERSION_1_NOTE,
    _completed,
    _lint_in,
    _new_session,
    _only,
    _paths_of,
    _session_on_disk,
    _spec_2_with,
    _task_error,
    make_spec,
    make_spec_2,
)

# pytest finds a fixture by its name in the module of the test.
orchard = scaffold_samples.orchard

# ---- the version of a spec, and the schema of version 2

def test_lint_good_spec_of_version_2_is_clean():
    notes = []
    assert sp.lint_spec(make_spec_2(), TEMPLATES, notes=notes) == []
    assert notes == []


def test_the_correct_sample_gives_no_error_behind_derive():
    spec, notes = make_spec_2(), []
    assert _completed(spec, notes=notes) == [] and notes == []
    assert [check["kind"] for task in sp._plan_tasks(spec) for row in task["criteria"] for check in row["checks"]] == ["work"] * 3


@pytest.mark.parametrize(("path", "value"), [
    ((*TASK_1, "criteria", 0, "checks", 0, "kind"), "work"), ((*TASK_1, "criteria", 0, "checks", 0, "because"), {"tool": "x"}),
    ((*TASK_1, "changes", 0, "because"), {"step": "x"}), ((*TASK_1, "outputs", 1, "holds", 0, "because"), {"criterion": "x"}),
    ((*TASK_1, "takes", 0, "cause"), "paid"), ((*TASK_1, "takes", 0, "because"), {"freed_in": "x"}),
    (("items", 0, "because"), {"scope": "x"}), (("dependencies", 0, "because"), {"tasks": "x"}),
])
def test_a_key_that_only_the_build_writes_passes_in_its_own_kind_of_object(path, value):
    def spec_with(path, value):
        spec = make_spec_2()
        spec["sprints"][0]["sessions"][0]["tasks"][0]["takes"] = [{"kind": "port", "name": "8080", "freed_in": 1}]
        spec["dependencies"] = [dict(PRESS)]
        owner = spec
        for part in path[:-1]:
            owner = owner[part]
        owner[path[-1]] = value
        return spec
    assert sp.lint_spec(spec_with(path, value), TEMPLATES) == []
    for other in ((*TASK_1, "steps", 0, path[-1]), (*TASK_1, "criteria", 0, path[-1])):
        _only(sp.lint_spec(spec_with(other, value), TEMPLATES), _task_error(0, f".{other[6]}[0]: unknown key '{path[-1]}'"))


def test_the_list_of_computed_keys_names_no_key_of_the_table():
    for kind, keys in sp.COMPUTED.items():
        assert not set(keys) & set(sp.SCHEMA_2[kind]), kind


PRESS = {"plan": "ABC", "artifact": "docs/orchard-guide.md", "needs": "the guide states the row format",
         "command": "grep -c '^## Ledger' docs/orchard-guide.md", "expect": ["= 1"]}


def _depends(notes=None, spec=None, **keys):
    """The errors of the sample with one dependency on another plan, in which these keys changed. GONE drops a key."""
    spec = spec or make_spec_2()
    spec["dependencies"] = [{key: value for key, value in {**PRESS, **keys}.items() if value is not GONE}]
    return sp.lint_spec(spec, TEMPLATES, notes=notes)


def test_a_dependency_with_a_status_word_and_no_command_is_refused():
    assert _depends() == []
    errors = _depends(status="pending", needs=GONE, command=GONE, expect=GONE)
    assert [e.partition(": ")[0] for e in errors] == ["plan.dependencies[0]"] * 4
    assert "key 'status' belongs to version 1; version 2 takes `needs` with `command`" in errors[0]
    for key in ("plan", "artifact", "needs", "command", "expect"):
        _only(_depends(**{key: GONE}), f"plan.dependencies[0]: missing required key '{key}'")


@pytest.mark.parametrize(("expect", "ok"), [
    (["= 1"], True), (["exit 0", 'has "Ledger"'], True), (["empty"], True), (["pending"], False), (["= 1", "the guide is ready"], False), (['seen "a guide"'], False)])
def test_the_state_of_a_dependency_has_a_form_that_a_command_can_meet(expect, ok):
    errors = _depends(expect=expect)
    if ok:
        assert errors == []
    else:
        _only(errors, "plan.dependencies[0]: 'expect' must hold entries such as")


@pytest.mark.parametrize(("task", "ok"), [
    ("QZX-S01-01-01", True), ("QZX-S01-01-02", True), ("QZX-S01-01-03", False), ("QZX-S02-01-01", False), ("QZX-S01-01", False),
    ("ABC-S01-01-01", False), ("the parser task", False)])
def test_a_dependency_names_only_tasks_that_exist(task, ok):
    errors = _depends(tasks=["QZX-S01-01-01", task])
    if ok:
        assert errors == []
    else:
        _only(errors, f"plan.dependencies[0]: 'tasks' names {task}, which is no task of this plan")


def test_a_dependency_may_name_a_task_that_stands_on_the_disk_only(shelf):
    folder = shelf.plans / "OrchardLedger" / "Sprint-01-LedgerCore" / "Session-02-Old"
    folder.mkdir(parents=True)
    (folder / "QZX-S01-02-04-Sonnet-Old.md").write_text("x", encoding="utf-8")
    spec = make_spec_2()
    for name, ok in (("QZX-S01-02-04", True), ("QZX-S01-02-05", False)):
        spec["dependencies"] = [dict(PRESS, tasks=[name])]
        errors = [e for e in _lint_shelf(shelf, spec) if "'tasks' names" in e]
        assert (errors == []) is ok, errors


@pytest.mark.parametrize(("needs", "asks"), [
    ("the guide exists and holds the row format", True), ("the guide exists, the format is fixed", True), ("It is merged AND released", True),
    ("the guide states the row format", False), ("it holds 1,200 rows", False), ("the standard is in place", False),
    ("the heading `Rows and Keys` stands", False), ('it says "ready, set"', False)])
def test_two_joined_states_give_a_note_and_no_error(needs, asks):
    notes = []
    assert _depends(notes, needs=needs) == []
    assert (len(notes) == 1 and "plan.dependencies[0]: 'needs'" in notes[0] and "one entry for each state" in notes[0]) if asks else notes == [], notes


def test_the_facts_and_items_of_a_new_session_stand_in_an_old_plan():
    assert _completed(_new_session(make_spec_2())) == []
    row = {"id": "S01-03.limit", "kind": "value", "value": 4, "from": "assumption"}
    assert _completed(_new_session(make_spec_2(), row)) == []
    slot = {"id": "S01-03.R1", "kind": "rule", "statement": "x", "check": {
        "command": "wc -l {name}", "expect": ["= 0"], "fails_on": "x", "fails_with": "1"}}
    for errors, said in (
        (_completed(_new_session(make_spec_2(), dict(row, colour="red"))), "plan.facts[1]: unknown key 'colour'"),
        (_completed(_new_session(make_spec_2(), dict(row, id="limit"))), "plan.facts[1]: 'id' is limit, and a plan of version 1 holds only"),
        (_completed(_new_session(make_spec_2(), items=[slot])), "plan.items[1].check: 'command' holds an open slot"),
        (_completed(_new_session(make_spec_2(), items=[dict(DEFERRAL, id="S01-03.F1", owed_when="later")])), "plan.items[1]: 'owed_when'"),
    ):
        _only(errors, said)
    cites = _new_session(make_spec_2())
    cites["sprints"][0]["sessions"][2]["tasks"][1]["steps"].append({"text": "List.", "runs": [{"command": "ls {fact:S01-03.none}"}], "if_fails": "Stop"})
    _only(_completed(cites), "sprint[0].session[2].task[1].steps[1].runs[0]: 'command' names {fact:S01-03.none}")


@pytest.mark.parametrize("key", ["facts", "items"])
def test_a_plan_of_version_1_alone_knows_no_facts_and_no_items(key):
    assert sp.lint_spec(dict(make_spec(), **{key: []}), TEMPLATES) == [
        f"plan: unknown key '{key}' (the spec is metadata only and declares no headings)"]


def test_version_2_task_without_an_agent_reason_is_refused():
    assert sp.lint_spec(_spec_2_with((*TASK_1, "agent_reason")), TEMPLATES) == [
        _task_error(0, ": missing required key 'agent_reason'")]


@pytest.mark.parametrize("path,value,expected", [
    ((*TASK_1, "outputs", 0, "action"), GONE, _task_error(0, ".outputs[0]: missing required key 'action'")),
    ((*TASK_1, "steps"), [], _task_error(0, ": missing required key 'steps'")),
    ((*TASK_1, "changes"), GONE, _task_error(0, ": missing required key 'changes' (owed when an output without `made_by`")),
    ((*TASK_1, "criteria", 1, "id"), GONE, _task_error(0, ".criteria[1]: missing required key 'id' (owed when another field names")),
    ((*TASK_1, "criteria", 1, "checks", 0, "id"), GONE, _task_error(0, ".criteria[1].checks[0]: missing required key 'id'")),
    ((*TASK_1, "steps", 0, "number"), GONE, _task_error(0, ".steps[0]: missing required key 'number'")),
    ((*TASK_1, "steps", 1, "if_fails"), GONE, _task_error(0, ".steps[1]: missing required key 'if_fails' (owed when `checks` is given)")),
    ((*TASK_1, "changes", 0, "wired_at"), GONE, _task_error(0, ".changes[0]: missing required key 'wired_at'")),
    ((*TASK_1, "changes", 0, "home"), GONE, _task_error(0, ".changes[0]: missing required key 'home'")),
    ((*TASK_1, "claims", 0, "counted"), GONE, _task_error(0, ".claims[0]: missing required key 'counted'")),
    ((*TASK_2, "outputs", 0, "holds"), GONE, _task_error(1, ".outputs[0]: missing required key 'holds'")),
    ((*TASK_2, "outputs", 0, "size_from"), GONE, _task_error(1, ".outputs[0]: missing required key 'size_from'")),
    ((*TASK_2, "criteria", 0, "checks", 0, "fails_on"), "a copy without the part", _task_error(1, ".criteria[0].checks[0]: missing required key 'fails_with'")),
    (("items", 0, "reason_from"), GONE, "plan.items[0]: missing required key 'reason_from' (owed when `reason` is given)"),
    (("items", 1, "check", "expect"), GONE, "plan.items[1].check: missing required key 'expect'"),
    (("facts", 0, "kind"), "handoff", "plan.facts[0]: missing required key 'made_by' (owed when `kind` is handoff)"),
])
def test_version_2_refuses_a_missing_key_that_a_clause_owes(path, value, expected):
    errors = sp.lint_spec(_spec_2_with(path, value), TEMPLATES)
    assert any(e.startswith(expected) for e in errors), errors


def test_a_clause_can_read_another_task_and_the_config():
    second = {"path": "src/orchard/parse.py", "action": "edit", "adds_bytes": "5 lines"}
    errors = sp.lint_spec(_spec_2_with((*TASK_2, "outputs", 0), second), TEMPLATES)
    owed = ": missing required key 'section' (owed when another task writes the same file)"
    assert _task_error(0, f".outputs[0]{owed}") in errors and _task_error(1, f".outputs[0]{owed}") in errors
    paid = {"repos": [{"path": ".", "paid": ["-m pytest"]}]}
    assert sp.lint_spec(make_spec_2(), TEMPLATES, config=paid) == [
        _task_error(0, ": missing required key 'effects' (owed when a command starts a program of `repos[].paid`)")]


@pytest.mark.parametrize(("command", "owed"), [
    ("python tools/ask_rows.py", True), ("python -B tools/ask_rows.py --dry-run", True), ("uv run tools/ask_rows.py", True), ("timeout 60 python tools/ask_rows.py", True),
    ("test -n \"$(python tools/ask_rows.py)\"", True), ("bash -c 'python tools/ask_rows.py'", True), ("cd tools && python ask_rows.py", True), ("python -m tools.ask_rows", True),
    ("ruff check tools/ask_rows.py", False), ("python -m py_compile tools/ask_rows.py", False), ("grep -c rows tools/ask_rows.py", False), ("python tools/ask_rows.py.old", False),
    ("python -m pytest tests/test_ask_rows.py", False)])
def test_only_a_command_that_starts_a_paid_program_owes_an_effect(command, owed):
    paid = {"repos": [{"path": ".", "paid": ["tools/ask_rows.py"]}]}
    for value in ((*TASK_1, "criteria", 0, "checks", 0, "command"), command), ((*TASK_1, "steps", 0, "runs"), [{"command": command}]):
        errors = sp.lint_spec(_spec_2_with(*value), TEMPLATES, config=paid)
        assert (_task_error(0, ": missing required key 'effects' (owed when a command starts a program of `repos[].paid`)") in errors) is owed, errors


@pytest.mark.parametrize("path,kind", [
    ("docs/", "folder"), ("docs/a.md", "text"), ("data/rows.JSON", "text"), ("docs/map.svg", "media"),
    ("src/a.py", "code"), ("Makefile", "code"), ("src/a.orchard", "code"),
])
def test_path_kind_names_the_type_of_a_written_path(path, kind):
    assert sp.path_kind(path) == kind


def test_a_clause_of_each_kind_is_refused_or_kept_for_its_owner():
    """`always` and a test refuse. A question and a check are stored, and the lint refuses nothing for them."""
    schema = sp.SCHEMA[2]
    assert schema["task"]["agent_reason"][1:] == (sp.ALWAYS,)
    assert isinstance(schema["item"]["reason_from"][1], sp.When)
    assert schema["task"]["blind_to"][1:] == ("asked:absent-fields",)
    assert schema["task"]["runs_in"][1:] == ("check:withheld-tool",)
    spec = make_spec_2()
    task = spec["sprints"][0]["sessions"][0]["tasks"][0]
    assert "blind_to" not in task and "runs_in" not in task
    assert sp.lint_spec(spec, TEMPLATES) == []


def test_the_schema_of_version_2_is_closed():
    """Each clause has a known form, and each kind of object is named by a form or read by the lint itself."""
    named = {"plan", "sprint", "session", "task"}
    for kind, keys in sp.SCHEMA[2].items():
        for key, (form, *clauses) in keys.items():
            for clause in clauses:
                assert (isinstance(clause, sp.When) or clause in (sp.ALWAYS, sp.UNTESTED, sp.LINTED)
                        or re.fullmatch(r"(asked|check):[a-z-]+", clause)), (kind, key, clause)
            if isinstance(form, str) and form not in sp.FORMS:
                named.add(re.search(r"[\[{](.+)[\]}]", form)[1])
    assert named == set(sp.SCHEMA[2])


@pytest.mark.parametrize("path,value,expected", [
    ((*TASK_1, "estimate_k"), 20, _task_error(0, ": key 'estimate_k' belongs to version 1; version 2 takes the price")),
    ((*TASK_1, "required_context"), [], _task_error(0, ": key 'required_context' belongs to version 1; version 2 takes `steps[].reads`")),
    (("sprints", 0, "sessions", 0, "prerequisite"), "none", "sprint[0].session[0]: key 'prerequisite' belongs to version 1"),
    (("decisions",), [], "plan: key 'decisions' belongs to version 1; version 2 takes `items`"),
    ((*TASK_1, "colour"), "red", _task_error(0, ": unknown key 'colour' (the keys are number, ")),
    ((*TASK_1, "steps", 0, "colour"), "red", _task_error(0, ".steps[0]: unknown key 'colour'")),
])
def test_version_2_refuses_a_key_of_version_1_and_an_unknown_key(path, value, expected):
    errors = sp.lint_spec(_spec_2_with(path, value), TEMPLATES)
    assert len(errors) == 1 and errors[0].startswith(expected), errors


@pytest.mark.parametrize("path,value,expected", [
    (("items", 0, "kind"), "wish", "plan.items[0]: 'kind' must be one of requirement, deliverable, decision, rule,"),
    ((*TASK_1, "outputs", 0, "action"), "write", _task_error(0, ".outputs[0]: 'action' must be one of create, edit, delete, move,")),
    ((*TASK_1, "agent"), "Mini", _task_error(0, ": 'agent' must be one of Opus, Sonnet, Haiku, got")),
    (("sprints", 0, "sessions", 0, "mode"), "SOLO", "sprint[0].session[0]: 'mode' must be one of DIRECT, DELEGATED, got"),
    ((*TASK_1, "outputs", 0), "src/orchard/parse.py", _task_error(0, ".outputs[0]: expected an object, got")),
    ((*TASK_1, "criteria", 0, "checks", 0, "expect"), "exit 0", _task_error(0, ".criteria[0].checks[0]: 'expect' must be a list")),
    ((*TASK_1, "title"), "  ", _task_error(0, ": 'title' must be a non-empty string")),
    (("facts",), {"id": "x"}, "plan: 'facts' must be a list of objects"),
])
def test_version_2_refuses_a_wrong_value_with_the_path_of_its_field(path, value, expected):
    errors = sp.lint_spec(_spec_2_with(path, value), TEMPLATES)
    assert any(e.startswith(expected) for e in errors), errors


@pytest.mark.parametrize("value,ok", [
    ('requirement: "a flat ledger"', True), ("convention: src/orchard/parse.py parse_rows", True), ("assumption", True),
    ("requirement: a flat ledger", False), ("convention: src/orchard/parse.py", False), ("my guess", False),
])
def test_the_source_of_a_fact_has_a_closed_form(value, ok):
    fact = {"id": "module", "kind": "name", "value": "parse_rows", "from": value}
    errors = sp.lint_spec(_spec_2_with(("facts",), [fact, *make_spec_2()["facts"]]), TEMPLATES)
    assert (errors == []) if ok else (len(errors) == 1 and errors[0].startswith("plan.facts[0]: 'from' must be `requirement:")), errors


def test_no_wrong_value_of_version_2_ends_in_a_traceback():
    paths = list(_paths_of(make_spec_2()))
    assert len(paths) > 100
    for path in paths:
        for value in (None, 7, True, "", "x", [], [[]], [{}], {}, {"kind": []}):
            assert isinstance(sp.lint_spec(_spec_2_with(path, value), TEMPLATES), list), (path, value)


@pytest.mark.parametrize("value", [3, 0, "2", True, 2.0, None, [2]])
def test_an_unknown_version_number_is_refused_and_names_the_known_ones(value):
    expected = "'spec_version' must be one of 1, 2, the versions this plugin knows, got"
    errors = sp.lint_spec(dict(make_spec(), spec_version=value), TEMPLATES)
    assert len(errors) == 1 and errors[0].startswith(f"plan: {expected}"), errors
    spec = make_spec()
    spec["sprints"][0]["sessions"][1]["spec_version"] = value
    errors = sp.lint_spec(spec, TEMPLATES)
    assert len(errors) == 1 and errors[0].startswith(f"sprint[0].session[1]: {expected}"), errors


def test_a_session_of_version_2_in_a_version_1_plan_takes_its_own_schema():
    spec = make_spec()
    session = make_spec_2()["sprints"][0]["sessions"][0]
    spec["sprints"][0]["sessions"].append(dict(session, number=3, spec_version=2))
    assert sp.lint_spec(spec, TEMPLATES) == []
    del spec["sprints"][0]["sessions"][2]["tasks"][0]["agent_reason"]
    del spec["sprints"][0]["sessions"][0]["tasks"][0]["estimate_k"]
    assert sp.lint_spec(spec, TEMPLATES) == [
        "sprint[0].session[0].task[0]: missing required key 'estimate_k'",
        "sprint[0].session[2].task[0]: missing required key 'agent_reason'"]


@pytest.mark.parametrize("named", [False, True], ids=["no version", "version 1"])
def test_a_version_1_spec_prints_one_note_in_both_commands(tmp_path, capsys, named):
    spec = dict(make_spec(), spec_version=1) if named else make_spec()
    path = tmp_path / "spec.json"
    path.write_text(json.dumps(spec), encoding="utf-8")
    for argv in (["lint-spec"], ["render", "--out", str(tmp_path / "plan")]):
        assert sp.main([*argv, "--spec", str(path)]) == 0
        lines = capsys.readouterr().out.splitlines()
        assert [ln for ln in lines if ln.startswith("NOTE: ")] == [VERSION_1_NOTE]


def test_a_version_2_spec_prints_no_version_note(tmp_path, capsys):
    path = tmp_path / "spec.json"
    path.write_text(json.dumps(make_spec_2()), encoding="utf-8")
    assert sp.main(["lint-spec", "--spec", str(path)]) == 0
    assert capsys.readouterr().out.splitlines() == ["lint=clean"]


BAD_REPOS = {"repos": [{"rules": []}]}
BAD_REPOS_ERROR = "config.repos[0]: missing required key 'path'"


def test_the_repos_rules_run_for_version_2_only():
    assert sp.lint_spec(make_spec_2(), TEMPLATES, config=BAD_REPOS) == [BAD_REPOS_ERROR]
    assert sp.lint_spec(make_spec(), TEMPLATES, config=BAD_REPOS) == []


def test_lint_spec_finds_the_config_only_below_a_given_root(tmp_path, monkeypatch):
    (tmp_path / "planwise").mkdir()
    shutil.copyfile(sp.PLUGIN_ROOT / "config.yaml.template", tmp_path / "planwise" / "config.yaml")
    config = tmp_path / "planwise" / "config.yaml"
    config.write_text(config.read_text(encoding="utf-8").replace("\nrepos: []\n", "\nrepos:\n  - rules: []\n"), encoding="utf-8")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "index-notes.md").write_text("", encoding="utf-8")
    (tmp_path / "test_parse.py").write_text("", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    assert sp.lint_spec(make_spec_2(), TEMPLATES, tmp_path) == [BAD_REPOS_ERROR]
    assert sp.lint_spec(make_spec_2(), TEMPLATES) == []
    assert sp.lint_spec(make_spec_2(), TEMPLATES, tmp_path, config={"repos": []}) == []
    inner = tmp_path / "inner"
    (inner / "docs").mkdir(parents=True)
    (inner / "docs" / "index-notes.md").write_text("", encoding="utf-8")
    (inner / "test_parse.py").write_text("", encoding="utf-8")
    assert sp.lint_spec(make_spec_2(), TEMPLATES, inner) == []


# ---- the shared values of version 2

COUNT = {"id": "rows", "kind": "handoff", "made_by": "QZX-S01-01-01", "command": "wc -l docs/parse-notes.md",
         "counted": "number: the parsed rows, the tree after the parser task, lines"}


def _fact_errors(fact):
    return sp.lint_spec(_spec_2_with(("facts",), [fact, *make_spec_2()["facts"]]), TEMPLATES)


def test_a_handoff_that_says_not_which_tree_and_unit_it_counts_is_refused():
    assert _fact_errors(COUNT) == []
    _only(_fact_errors({k: v for k, v in COUNT.items() if k != "counted"}), "plan.facts[0]: missing required key 'counted'")
    _only(_fact_errors(dict(COUNT, counted="number: the row count")), "plan.facts[0]: 'counted' must name")
    _only(_fact_errors(dict(COUNT, counted="the row count")), "plan.facts[0]: 'counted' must open with")


def test_a_list_of_texts_that_no_output_holds_is_refused():
    fact = dict(COUNT, counted="list: the 40 removed texts", command="git show --stat HEAD")
    _only(_fact_errors(fact), "plan.facts[0]: 'command' must read a file that QZX-S01-01-01 writes")
    assert _fact_errors(dict(fact, command="cat docs/parse-notes.md")) == []
    assert _fact_errors(dict(fact, command="cat docs/parse-notes.md", made_by="QZX-S01-01-01 step 2")) == []
    _only(_fact_errors(dict(fact, command="cat docs/index-notes.md")), "plan.facts[0]: 'command' must read")
    _only(_fact_errors(dict(fact, made_by="QZX-S09-01-01")), "plan.facts[0]: 'made_by' names no task")


def test_the_producer_of_a_list_can_stand_in_the_plan_folder(orchard):
    fact = dict(COUNT, counted="list: the removed texts", command="cat docs/removed.md", made_by="QZX-S01-01-04")
    spec = _spec_2_with(("facts",), [fact, *make_spec_2()["facts"]])
    assert any("'made_by' names no task" in e for e in _lint_in(orchard, spec))
    folder = _session_on_disk(orchard, ["PENDING", "PENDING"])
    (folder / "QZX-S01-01-04-Opus-CutRows.md").write_text("# Task\n", encoding="utf-8")
    assert _lint_in(orchard, spec) == []


@pytest.mark.parametrize("kind,key", [
    ("measured", "command"), ("measured", "counted"), ("handoff", "command"), ("handoff", "made_by"),
    ("pattern", "matches"), ("pattern", "matches_not"),
])
def test_a_fact_owes_the_keys_of_its_kind(kind, key):
    good = {"measured": {"id": "size", "kind": "measured", "command": "wc -c a.md", "counted": "The bytes of a.md"},
            "handoff": COUNT,
            "pattern": {"id": "row", "kind": "pattern", "value": "^a", "from": "assumption", "matches": "ab", "matches_not": "ba"}}[kind]
    assert _fact_errors(good) == []
    _only(_fact_errors({k: v for k, v in good.items() if k != key}), f"plan.facts[0]: missing required key '{key}'")
    if kind == "pattern":
        _only(_fact_errors(dict(good, **{key: "ab\nba"})), f"plan.facts[0]: '{key}' must be one line")


# ---- the title and the numbers of version 2

@pytest.mark.parametrize("title,ok", [
    ("Load config", False), ("LoadConfig", False), ("load  CONFIG.", False), ("Load config - read the file", False),
    ("LoadConfig \u2014 read the file", False), ("Load config\u2013read it", False), ("Load config: read the file", False),
    ("Load config files once per run", True), ("Load config-driven rules", True), ("Read the settings", True),
])
def test_a_title_that_only_repeats_the_task_name_is_refused(title, ok):
    spec = _spec_2_with((*TASK_1, "name"), "LoadConfig")
    spec["sprints"][0]["sessions"][0]["tasks"][0]["title"] = title
    errors = sp.lint_spec(spec, TEMPLATES)
    if ok:
        assert errors == []
    else:
        _only(errors, _task_error(0, ": 'title' repeats the task name"))


def test_the_title_rule_of_version_1_is_unchanged():
    spec = make_spec()
    task = spec["sprints"][0]["sessions"][0]["tasks"][0]
    task["title"] = "Parse rows"
    assert sp.lint_spec(spec, TEMPLATES) == []


def _numbered(level, numbers, spec=None):
    """The sample with one copy of its sprint, session or task for each number."""
    spec = spec or make_spec_2()
    owner, key = {"sprint": (spec, "sprints"), "session": (spec["sprints"][0], "sessions"),
                  "task": (spec["sprints"][0]["sessions"][0], "tasks")}[level]
    owner[key] = [dict(copy.deepcopy(owner[key][0]), number=n) for n in numbers]
    return spec


def _number_errors(errors):
    return [e for e in errors if "'number'" in e or "duplicate" in e]


def test_a_sprint_with_the_sessions_1_2_and_4_is_refused():
    errors = _number_errors(sp.lint_spec(_numbered("session", [1, 2, 4]), TEMPLATES))
    _only(errors, "sprint[0].session[2]: 'number' is 4 and must be 3")


@pytest.mark.parametrize("level", ["sprint", "session", "task"])
@pytest.mark.parametrize("numbers,wrong", [([1, 2, 3], 0), ([2, 3], 1), ([0, 1], 1), ([1, 3, 4], 1), ([2, 1], 2), ([1, 1, 2], 1)])
def test_each_list_counts_from_1_without_a_gap(level, numbers, wrong):
    assert len(_number_errors(sp.lint_spec(_numbered(level, numbers), TEMPLATES))) == wrong


def test_a_version_1_spec_may_keep_a_gap():
    spec = _numbered("session", [1, 2, 4], make_spec())
    assert sp.lint_spec(spec, TEMPLATES) == []


@pytest.mark.parametrize("half,extra", [("", {}), ("Exec-QZX", {}), ("Meta-QZX", {"meta": True})])
def test_a_spec_that_adds_a_sprint_passes_at_each_build(orchard, half, extra):
    spec = dict(_numbered("sprint", [3]), **extra)
    for n in (1, 2):
        (orchard.plan / half / f"Sprint-0{n}-Old").mkdir(parents=True)
    assert _lint_in(orchard, spec) == []
    (orchard.plan / half / "Sprint-03-LedgerCore").mkdir()
    assert _lint_in(orchard, spec) == []
    _only(_number_errors(_lint_in(orchard, dict(_numbered("sprint", [5]), **extra))), "sprint[0]: 'number' is 5 and must be 4")


def test_a_spec_that_adds_a_session_or_a_task_passes(orchard):
    folder = _session_on_disk(orchard, ["PENDING"])
    assert _number_errors(_lint_in(orchard, _numbered("session", [2]))) == []
    assert len(_number_errors(_lint_in(orchard, _numbered("task", [2])))) == 1
    (folder / "QZX-S01-01-01-Opus-ParseRows.md").write_text("# Task\n", encoding="utf-8")
    assert _number_errors(_lint_in(orchard, _numbered("task", [2]))) == []


def test_a_whole_spec_built_again_over_its_own_folder_passes(orchard):
    folder = _session_on_disk(orchard, ["PENDING", "PENDING"])
    for name in ("QZX-S01-01-01-Sonnet-ParseRows.md", "QZX-S01-01-02-Opus-IndexRows.md"):
        (folder / name).write_text("# Task\n", encoding="utf-8")
    assert _lint_in(orchard, make_spec_2()) == []


# ---- the abbreviation of version 2

@pytest.fixture
def shelf(orchard):
    """The sample's project with a config file on disk, which the lint finds itself, and an empty plans folder."""
    (orchard.root / "planwise" / "Plans").mkdir(parents=True)
    (orchard.root / "planwise" / "config.yaml").write_text(
        'project:\n  name: "Orchard"\n  planwise_root: "planwise"\n  plans_dir: "Plans"\n'
        '  index_files:\n    plans: "00-Index-Plans.md"\n', encoding="utf-8")
    return SimpleNamespace(root=orchard.root, plans=orchard.root / "planwise" / "Plans")


def _master(shelf, rel):
    path = shelf.plans / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("# Master Plan\n\n**Status:** PLANNED\n**Created:** 2030-01-01\n", encoding="utf-8")


def _index(shelf, *rows):
    """A generated plans index with one row for each (abbreviation, name, path)."""
    config = config_loader.load_config(config_path=shelf.root / "planwise" / "config.yaml")
    text = "".join(f"| {a} | {n} | PLANNED | 2030-01-01 | 2030-01-01 | {p} |\n" for a, n, p in rows)
    mark = gpi.TABLE_SEPARATOR + "\n"
    (shelf.plans / "00-Index-Plans.md").write_text(
        gpi.render_plans_index(config).frame.replace(mark, mark + text, 1), encoding="utf-8")


def _lint_shelf(shelf, spec=None):
    return sp.lint_spec(spec or make_spec_2(), TEMPLATES, shelf.root)


def test_an_abbreviation_that_another_plan_of_the_index_holds_is_refused(shelf):
    _index(shelf, ("ABC", "Pressing", "Pressing/"), ("QZX", "CiderPress", "CiderPress/"))
    _only(_lint_shelf(shelf), "plan: the plan CiderPress already holds the abbreviation QZX")


@pytest.mark.parametrize("rel", ["CiderPress/QZX-Master-Plan.md", "CiderPress/Meta-QZX/QZX-META-Master-Plan.md",
                                 "CiderPress/Exec-QZX/QZX-Master-Plan.md", "Archive/CiderPress/QZX-Master-Plan.md"])
def test_an_abbreviation_that_a_plan_folder_holds_is_refused_without_an_index(shelf, rel):
    _master(shelf, rel)
    _only(_lint_shelf(shelf), "plan: the plan CiderPress already holds the abbreviation QZX")


def test_a_meta_folder_without_a_master_plan_holds_its_abbreviation(shelf):
    (shelf.plans / "CiderPress" / "Meta-QZX").mkdir(parents=True)
    _only(_lint_shelf(shelf), "plan: the plan CiderPress already holds the abbreviation QZX")


@pytest.mark.parametrize("rel,path", [
    ("OrchardLedger/QZX-Master-Plan.md", "OrchardLedger/"),
    ("OrchardLedger/Meta-QZX/QZX-META-Master-Plan.md", "OrchardLedger/Meta-QZX/"),
    ("OrchardLedger/Exec-QZX/QZX-Master-Plan.md", "OrchardLedger/Exec-QZX/"),
], ids=["own folder", "meta half", "exec half"])
def test_the_own_plan_may_hold_its_abbreviation(shelf, rel, path):
    _master(shelf, rel)
    assert _lint_shelf(shelf) == []
    _index(shelf, ("QZX", "OrchardLedger", path))
    assert _lint_shelf(shelf) == []


def test_the_registered_stub_of_the_own_plan_passes(shelf):
    path = shelf.plans / "OrchardLedger" / plan_register.stub_name("QZX")
    path.parent.mkdir()
    path.write_text(plan_register.stub_text("OrchardLedger", "QZX", "2030-01-15"), encoding="utf-8")
    assert _lint_shelf(shelf) == []


def test_a_second_folder_beside_the_own_one_is_refused(shelf):
    _master(shelf, "OrchardLedger/QZX-Master-Plan.md")
    _master(shelf, "CiderPress/QZX-Master-Plan.md")
    _only(_lint_shelf(shelf), "plan: the plan CiderPress already holds the abbreviation QZX")
    _index(shelf, ("QZX", "OrchardLedger", "OrchardLedger/"))
    _only(_lint_shelf(shelf), "plan: the plan CiderPress already holds the abbreviation QZX")


def test_the_abbreviation_rule_holds_for_version_2_and_with_a_config_only(shelf):
    _master(shelf, "CiderPress/QZX-Master-Plan.md")
    assert sp.lint_spec(make_spec(), TEMPLATES, shelf.root) == []
    assert sp.lint_spec(make_spec_2(), TEMPLATES) == []
