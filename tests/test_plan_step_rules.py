"""Tests for scripts/plan_step_rules.py: the verdict words, the gates and the steps of version 2, and the effects of a step."""

import copy
import json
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
    EFFECT_AT,
    GATE,
    OWNER,
    PAID,
    POSTPONED,
    QUESTION,
    TEMPLATES,
    UNDO,
    VERDICT,
    _changed,
    _decision,
    _effect_errors,
    _lint_in,
    _only,
    _outcomes,
    _paths_of,
    _session_on_disk,
    _set,
    _task_error,
    _task_errors,
    _with_gate,
    _with_part,
    _without,
    make_spec,
    make_spec_2,
)

# pytest finds a fixture by its name in the module of the test.
orchard = scaffold_samples.orchard

# ---- the verdict words and the gates of version 2

def _words_errors(*values, judged=True, named="grades"):
    spec = make_spec_2()
    spec["facts"].append({"id": "grades", "kind": "words", "from": "assumption", "outcomes": _outcomes(*values)})
    if judged:
        task = spec["sprints"][0]["sessions"][0]["tasks"][0]
        task["verdicts"] = [dict(VERDICT, words=named)]
        task["outputs"][1]["holds"].append({"name": "Result", "kind": "status", "from": "step 1", "criterion": "C2"})
        task["criteria"][1]["outcomes"] = _outcomes(*(re.sub(r": exit \d+$", "", value) for value in values))
    return sp.lint_spec(spec, TEMPLATES)


CODES = ("PASS: exit 0", "FAIL: exit 1", "BLOCKED: exit 2", "UNCERTAIN: exit 3", "PARTIAL: exit 4", "wrong call: exit 5",
         "crash: exit 6")


@pytest.mark.parametrize("word", BAD_WORDS)
def test_the_words_of_a_verdict_hold_each_bad_outcome(word):
    assert _words_errors("PASS", *BAD_WORDS) == []
    rest = [w for w in BAD_WORDS if w != word]
    for named in ("grades", "{fact:grades}"):
        _only(_words_errors("PASS", *rest, named=named), f"plan.facts[1]: 'outcomes' lacks {word}, which each verdict owes")
    assert _words_errors("PASS", *rest, judged=False) == []


def test_one_exit_code_that_stands_for_two_outcomes_is_refused():
    assert _words_errors(*CODES) == []
    twice = [c.replace("wrong call: exit 5", "wrong call: exit 1") for c in CODES]
    _only(_words_errors(*twice), "plan.facts[1]: 'outcomes' gives exit 1 to FAIL and to wrong call")


@pytest.mark.parametrize("old,new,expected", [
    ("BLOCKED: exit 2", "BLOCKED", "gives an exit code to some words and none to BLOCKED"),
    ("BLOCKED: exit 2", "BLOCKED: 2", "must hold a word, or `<word>: exit <n>`, got \"BLOCKED: 2\""),
    ("BLOCKED: exit 2", "BLOCKED exit 2", "must hold a word, or `<word>: exit <n>`"),
    ("crash: exit 6", None, "lacks crash, which each list with exit codes owes"),
    ("wrong call: exit 5", None, "lacks wrong call, which each list with exit codes owes"),
])
def test_a_list_with_exit_codes_is_whole(old, new, expected):
    values = [new if c == old else c for c in CODES]
    for judged in (True, False):
        _only(_words_errors(*filter(None, values), judged=judged), f"plan.facts[1]: 'outcomes' {expected}")


GATE_AT = "sprint[0].session[0].gates[0]"


def _gate_errors(**changes):
    return sp.lint_spec(_with_gate(**changes), TEMPLATES)


def _answers(**thens):
    """One answer per word: `yes` in front of the text allows the work."""
    return [{"value": value, "allows": then.split()[0], "then": then.split(maxsplit=1)[1]} for value, then in thens.items()]


def test_a_gate_without_a_typed_no_or_yes_is_refused():
    assert _gate_errors() == []
    lacks = f"{GATE_AT}: 'outcomes' lacks a typed answer with `allows: "
    _only(_gate_errors(outcomes=_answers(approve="yes go on")), f"{lacks}no`")
    _only(_gate_errors(outcomes=_answers(refuse="no stop")), f"{lacks}yes`")


def _id_errors(name, approval=None, before="QZX-S01-01-02", at=1, kind="outside write", **changes):
    """The errors about the id of a gate. An effect stands in the task `at` of the session and names this gate, or the one of `approval`."""
    spec = _with_gate(id=name, before=before)
    session = spec["sprints"][0]["sessions"][0]
    if at is not None:
        session["tasks"][at]["effects"] = [{"step": 1, "kind": kind, "target": "the page", "approval": name if approval is None else approval, "cost_expected": "none"}]
    for path, value in changes.items():
        {"plan": spec, "sprint": spec["sprints"][0], "session": session, "task": session["tasks"][0]}[path].update(value)
    return [error for error in sp.lint_spec(spec, TEMPLATES) if "'id' is" in error]


WORDS_AS_IDS = ("commit", "push", "task", "approve-press", "approaches", "ratification", "the gate")


@pytest.mark.parametrize(("name", "is_right"), [*((name, True) for name in ("G1", "g1", "A10", "press-2", "Press_2b", "G-1", "x0_")),
                                                *((name, False) for name in (*WORDS_AS_IDS, "1G", "-G1", "_G1", "G 1", "G1|a", "G1.", "G\u0661", "\u00c91", "the 2"))])
def test_the_id_of_a_gate_in_front_of_an_effect_is_no_plain_word(name, is_right):
    """The effect names the gate, or it stands behind it: in the task of the gate, or in a later one."""
    for more in ({}, {"before": "session end"}, {"approval": "G7"}, {"approval": "G7", "before": "QZX-S01-01-01"}, {"approval": "G7", "before": "QZX-S01-01-01", "at": 0}, {"approval": "G7", "kind": "paid"}):
        found = _id_errors(name, **more)
        assert len(found) == (0 if is_right else 1), more
        assert all(error.startswith(f"{GATE_AT}: 'id' is {json.dumps(name, ensure_ascii=False)}") and "at least one digit" in error and "`G1`" in error for error in found)


@pytest.mark.parametrize("name", WORDS_AS_IDS)
def test_the_id_of_another_gate_can_be_a_plain_word(name):
    """No effect that needs an approval stands behind the gate: the session has none, only one of an earlier task, one that opens nothing, or the gate holds the end of the session."""
    for more in ({"at": None}, {"at": None, "before": "session end"}, {"approval": "G7", "at": 0}, {"approval": "G7", "kind": "settings"}, {"approval": "G7", "before": "session end"}):
        assert _id_errors(name, **more) == [], more


@pytest.mark.parametrize(("name", "changes"), [
    ("Press1", {"task": {"name": "Press1"}}), ("press-1", {"task": {"title": "Start Press1, and wait"}}), ("P2", {"session": {"name": "P2"}}), ("P2", {"session": {"name": "P-2"}}), ("L3", {"sprint": {"name": "L3"}}),
    ("B4", {"plan": {"plan_name": "B4"}}), ("S01", {}), ("QZX-S01", {})])
def test_the_id_of_a_gate_stands_in_no_name_of_the_plan(name, changes):
    """Also for a gate that no effect names, and in a session without an effect."""
    for more in ({}, {"approval": "G7"}, {"at": None}, {"at": None, "before": "session end"}):
        found = _id_errors(name, **more, **changes)
        assert len(found) == 1 and "holds this id as a word" in found[0] and "Rename the gate" in found[0], more
        way_out = re.search(r"to an id such as `([^`]+)`", found[0])[1]
        assert _id_errors(way_out, **more, **changes) == []


def test_a_typed_no_answer_is_no_refusal_and_changes_its_then_only():
    silent = {"value": "no answer", "allows": "no", "then": "stop, and ask again after a day"}
    assert _gate_errors(outcomes=[*GATE["outcomes"], silent]) == []
    _only(_gate_errors(outcomes=[*_answers(approve="yes go on"), silent]), f"{GATE_AT}: 'outcomes' lacks a typed answer with `allows: no`")
    _only(_gate_errors(outcomes=[*GATE["outcomes"], dict(silent, allows="yes")]), f"{GATE_AT}.outcomes[2]: 'no answer' always has `allows: no`")


NO_ANSWER = {"value": "no answer", "allows": "no", "then": "stop, and ask again"}


def test_the_lint_adds_the_outcome_no_answer_to_each_gate():
    spec = _with_gate()
    gate = spec["sprints"][0]["sessions"][0]["gates"][0]
    for _run in range(2):
        assert sp.lint_spec(spec, TEMPLATES) == []
        assert gate["outcomes"] == [*GATE["outcomes"], NO_ANSWER]
    silent = dict(NO_ANSWER, then="stop, and ask again after a day")
    spec = _with_gate(outcomes=[*GATE["outcomes"], silent])
    assert sp.lint_spec(spec, TEMPLATES) == []
    assert spec["sprints"][0]["sessions"][0]["gates"][0]["outcomes"] == [*GATE["outcomes"], silent]


def test_the_added_no_answer_hides_no_error_and_changes_no_other_gate():
    spec = _with_gate(outcomes=_answers(approve="yes go on"))
    first = sp.lint_spec(spec, TEMPLATES)
    _only(first, f"{GATE_AT}: 'outcomes' lacks a typed answer with `allows: no`")
    assert sp.lint_spec(spec, TEMPLATES) == first
    for value in (None, "approve", [], {}):
        spec = _with_gate(outcomes=value)
        sp.lint_spec(spec, TEMPLATES)
        assert spec["sprints"][0]["sessions"][0]["gates"][0]["outcomes"] == value
    spec = make_spec()
    spec["sprints"][0]["sessions"][0]["gates"] = [copy.deepcopy(GATE)]
    sp.lint_spec(spec, TEMPLATES)
    assert spec["sprints"][0]["sessions"][0]["gates"] == [GATE]


@pytest.mark.parametrize("key", ["hands", "before", "outcomes"])
def test_a_gate_owes_what_it_hands_what_it_blocks_and_its_answers(key):
    spec = _with_gate()
    del spec["sprints"][0]["sessions"][0]["gates"][0][key]
    _only(sp.lint_spec(spec, TEMPLATES), f"{GATE_AT}: missing required key '{key}'")


def test_a_gate_blocks_a_task_of_its_session_or_the_session_end():
    for before in ("QZX-S01-02-01", "QZX-S01-01-09", "the end"):
        _only(_gate_errors(before=before), f"{GATE_AT}: 'before' must be a task id of this session or `session end`, got")


@pytest.mark.parametrize("hands", ["docs/parse-notes.md", "The new notes, `docs/parse-notes.md`.", "parse-notes.md"])
@pytest.mark.parametrize("then,ok", [
    ("stop, and ask again", False), ("QZX-S01-02-01 writes the notes again", False), ("QZX-S01-01-01 writes the notes again", True),
    ("run `git revert HEAD`", True), ("read `docs/parse-notes.md`", False),
])
def test_a_gate_before_the_session_end_can_take_the_work_back(hands, then, ok):
    errors = _gate_errors(before="session end", hands=hands, outcomes=_answers(accept="yes close the session", refuse=f"no {then}"))
    if ok:
        assert errors == []
    else:
        _only(errors, f"{GATE_AT}: 'outcomes' lacks an answer with `allows: no` that takes the work back")


@pytest.mark.parametrize("path,hands", [
    (".claude/rules/rows.md", "The rule (.claude/rules/rows.md)."), ("docs/rows/", "The pages, first docs/rows/one.md"),
    ("Outputs/QZX-rows.md", "`plans/QZX/Outputs/QZX-rows.md`"),
])
def test_a_gate_can_hand_an_output_in_each_spelling(path, hands):
    output = {"path": path, "action": "create", "adds_bytes": "9 lines", "holds": [{"name": "# Rows", "from": "step 1", "criterion": "C2"}]}
    if path.endswith("/"):
        output.update(endings=[".md"], names_from="row_size")
    spec = _with_gate(before="session end", hands=hands)
    spec["sprints"][0]["sessions"][0]["tasks"][0]["outputs"].append(output)
    spec["sprints"][0]["sessions"][0]["tasks"][0]["steps"][0]["if_fails"] = "When the write is denied, hand the text to the user"
    _only(sp.lint_spec(spec, TEMPLATES), f"{GATE_AT}: 'outcomes' lacks an answer with `allows: no` that takes the work back")


def test_a_gate_that_judges_no_finished_work_owes_no_way_back():
    assert _gate_errors(before="session end", hands="The plan in docs/orchard-guide.md") == []
    assert _gate_errors() == []  # it hands an output, and it stands before a task


def test_a_gate_knows_a_task_that_only_the_session_folder_holds(orchard):
    folder = _session_on_disk(orchard, ["PENDING"])
    (folder / "QZX-S01-01-03-Opus-CutRows.md").write_text("# Task\n", encoding="utf-8")
    spec = _with_gate(before="QZX-S01-01-03")
    assert _lint_in(orchard, spec) == []


def test_no_wrong_value_of_a_gate_a_verdict_or_an_item_ends_in_a_traceback(orchard):
    def full():
        spec = _with_gate(before="session end")
        spec["items"] += [dict(QUESTION), dict(POSTPONED), _decision('docs/orchard-guide.md "# Notes"')]
        spec["facts"].append({"id": "grades", "kind": "words", "from": "assumption", "outcomes": _outcomes(*CODES)})
        spec["sprints"][0]["sessions"][0]["tasks"][0]["verdicts"] = [dict(VERDICT)]
        return copy.deepcopy(spec)  # the loop below writes into the lists of the samples

    paths = [p for p in _paths_of(full()) if {"gates", "items", "facts", "verdicts"} & set(p)]
    assert len(paths) > 80
    for path in paths:
        for value in (None, 7, True, "", "x", [], [[]], [{}], {}, {"kind": []}):
            spec = full()
            owner = spec
            for part in path[:-1]:
                owner = owner[part]
            owner[path[-1]] = value
            assert isinstance(_lint_in(orchard, spec), list), (path, value)


# ---- the steps and the effects of version 2

def test_an_edited_file_that_no_step_reads_is_refused():
    for reads in ([{"path": "docs/orchard-guide.md", "part": "## Ledger", "for": "The words"}],
                  [{"path": "docs/", "use": "search", "for": "The words"}]):
        def change(task, reads=reads):
            task["steps"][0]["reads"], task["changes"][0]["step"] = reads, 1
        _only(_task_errors(1, change), _task_error(1, ".outputs[0]: no step reads docs/index-notes.md, which the task edits"))

    def by_command(task):
        task["steps"][0].update(runs=[{"command": "sed -n 1,9p docs/index-notes.md"}], if_fails="Keep the notes")
        task["steps"][0]["reads"][0]["path"], task["changes"][0]["step"] = "docs/orchard-guide.md", 1
        task["outputs"][0]["holds"][0]["from"] = "step 1: docs/orchard-guide.md"

    _only(_task_errors(1, by_command), _task_error(1, ".outputs[0]: no step reads docs/index-notes.md"))


def test_a_step_number_that_is_not_its_place_is_refused():
    _only(_task_errors(0, _set("steps", 1, "number", value=3)), _task_error(0, ".steps[1]: 'number' is 3 and must be 2"))
    assert _task_errors(0, _set("steps", 1, "number", value=2)) == []


@pytest.mark.parametrize("path,reason", [
    ("docs/*.md", "a glob"), ("docs/a.md, docs/b.md", "more than one path"), ("the notes of the parser", "prose"),
    ("docs/orchard-guide.md:12", "a line number"), ("docs/orchard-guide.md:12-40", "a line number"),
])
def test_a_read_and_a_check_name_one_path(path, reason):
    errors = _task_errors(0, _set("steps", 0, "reads", 0, "path", value=path))
    _only(errors, _task_error(0, ".steps[0].reads[0]: 'path' must be one file or folder, such as docs/guide.md, and "))
    assert reason in errors[0]
    errors = _task_errors(1, _set("criteria", 0, "checks", 0, "reads", value=["docs/index-notes.md", path]))
    _only(errors, _task_error(1, ".criteria[0].checks[0]: 'reads' must hold one file or folder in each entry"))
    assert reason in errors[0]


def test_a_check_that_reads_no_file_says_none():
    assert _task_errors(1, _set("criteria", 0, "checks", 0, "reads", value=["none"])) == []


@pytest.mark.parametrize("part", ["12", "line 12", "lines 10-40", "L10-L40", ":10", "Lines 3 to 9"])
def test_a_bare_line_number_is_no_part(part):
    _only(_task_errors(0, _set("steps", 0, "reads", 0, "part", value=part)),
          _task_error(0, ".steps[0].reads[0]: 'part' must be a heading, a symbol or quoted words, such as ## Ledger"))


def test_a_read_holds_one_part():
    for part in ("## Ledger, ## Keys", "## Ledger and ## Keys"):
        _only(_task_errors(0, _set("steps", 0, "reads", 0, "part", value=part)),
              _task_error(0, ".steps[0].reads[0]: 'part' must be one part; give each further part an entry of its own"))
    for part in ("## Keys and Rows", "parse_rows", '"a row of 3 cells"', "## 12"):
        assert _task_errors(0, _set("steps", 0, "reads", 0, "part", value=part)) == []


def test_a_read_says_what_the_step_takes_from_it():
    def change(task):
        del task["steps"][0]["reads"][0]["for"]
    _only(_task_errors(0, change), _task_error(0, ".steps[0].reads[0]: missing required key 'for'"))


@pytest.mark.parametrize("more", [
    {"runs": [{"command": "python tools/key.py"}]}, {"checks": ["C1"]},
])
def test_a_step_with_a_run_or_a_check_owes_if_fails(more):
    def change(task):
        task["steps"][0].update(more)
        task["criteria"][0]["id"] = "C1"
        task["outputs"][0]["holds"][0]["from"] = "step 1: docs/index-notes.md"
    _only(_task_errors(1, change), _task_error(1, ".steps[0]: missing required key 'if_fails' (owed when"))


HAND_OFF = "Leave the file as it is. When the write is denied, hand the text to the user"


@pytest.mark.parametrize("path,reason", [
    (".claude/rules/keys.md", "lies below .claude/"), ("config/settings.json", "is a settings file"),
    ("../cider/docs/keys.md", "lies in another repository"),
])
def test_a_step_that_writes_a_guarded_file_owes_a_hand_off(path, reason):
    def change(task, **more):
        task["outputs"][0]["path"] = task["steps"][0]["reads"][0]["path"] = path
        task["steps"][0].update(more)
    errors = _task_errors(1, change)
    _only(errors, _task_error(1, f".steps[0]: missing required key 'if_fails': the step writes {path}, which {reason}"))
    assert "for example" in errors[0]
    errors = _task_errors(1, lambda task: change(task, if_fails="Keep the old text"))
    _only(errors, _task_error(1, f".steps[0]: 'if_fails' must say who writes {path} when the write is denied"))
    assert _task_errors(1, lambda task: change(task, if_fails=HAND_OFF)) == []


def test_a_nested_repository_is_another_repository(orchard):
    (orchard.root / ".git").mkdir()
    (orchard.root / "press" / ".git").mkdir(parents=True)
    (orchard.root / "press" / "keys.md").write_text("# Keys\n", encoding="utf-8")

    def change(task):
        task["outputs"][0]["path"] = task["steps"][0]["reads"][0]["path"] = "press/keys.md"
    _only(_lint_in(orchard, _changed(1, change)), _task_error(1, ".steps[0]: missing required key 'if_fails': the step writes press/keys.md"))


def test_only_the_step_that_writes_a_guarded_file_owes_the_hand_off():
    def change(task):
        task["outputs"][0]["path"] = task["steps"][0]["reads"][0]["path"] = ".claude/rules/keys.md"
        task["steps"][0]["if_fails"] = HAND_OFF
        task["steps"].append({"text": "Read the rows.", "reads": [{"path": "src/rows.py", "for": "The names"}]})
    assert _task_errors(1, change) == []


def test_a_step_that_gives_a_verdict_names_the_part_that_it_reads():
    def change(task):
        task["outputs"][0]["holds"] = [{"name": "Result", "kind": "status", "from": "step 1"}]
        task["verdicts"] = [dict(VERDICT)]
        task["criteria"][0]["outcomes"] = _outcomes("PASS", *BAD_WORDS)
        del task["steps"][0]["reads"][0]["part"]
    spec = make_spec_2()
    spec["facts"].append({"id": "grades", "kind": "words", "from": "assumption", "outcomes": _outcomes("PASS", *BAD_WORDS)})
    errors = _task_errors(1, change, spec)
    _only(errors, _task_error(1, ".steps[0].reads[0]: missing required key 'part': the step gives a verdict"))
    spec["sprints"][0]["sessions"][0]["tasks"][1]["steps"][0]["reads"][0]["part"] = "## Keys"
    assert sp.lint_spec(spec, TEMPLATES) == []


def _reads_the_notes(**more):
    def change(task):
        task["steps"][0]["reads"].append({"path": "docs/parse-notes.md", "for": "The format", **more})
        task["outputs"][0]["holds"][0]["from"] = "step 1: docs/index-notes.md"
    return change


def test_a_read_of_an_earlier_task_names_its_part():
    _only(_task_errors(1, _reads_the_notes()),
          _task_error(1, ".steps[0].reads[1]: missing required key 'part': QZX-S01-01-01 writes docs/parse-notes.md"))
    assert _task_errors(1, _reads_the_notes(part="## Row Format")) == []
    assert _task_errors(1, _reads_the_notes(use="search")) == []


def test_a_read_of_a_verdict_names_the_values_that_go_on():
    spec = _changed(0, lambda task: task["outputs"][1]["holds"].append(
        {"name": "Result", "kind": "status", "from": "step 1", "criterion": "C2"}))
    spec["facts"].append({"id": "grades", "kind": "words", "from": "assumption", "outcomes": _outcomes("PASS", *BAD_WORDS)})
    judging = spec["sprints"][0]["sessions"][0]["tasks"][0]
    judging["verdicts"], judging["criteria"][1]["outcomes"] = [dict(VERDICT)], _outcomes("PASS", *BAD_WORDS)
    _only(_task_errors(1, _reads_the_notes(part="Result"), copy.deepcopy(spec)),
          _task_error(1, ".steps[0].reads[1]: missing required key 'only_if': QZX-S01-01-01 gives the verdict Result"))
    assert _task_errors(1, _reads_the_notes(part="Result", only_if=["PASS"]), copy.deepcopy(spec)) == []
    assert _task_errors(1, _reads_the_notes(part="## Row Format"), copy.deepcopy(spec)) == []


def test_a_read_of_a_conditional_output_owes_if_absent():
    spec = _changed(0, lambda task: task["outputs"][1].update(when="the parser is new"))
    errors = _task_errors(1, _reads_the_notes(part="## Row Format"), copy.deepcopy(spec))
    assert any(e.startswith(_task_error(1, ".steps[0].reads[1]: missing required key 'if_absent'")) for e in errors), errors
    errors = _task_errors(1, _reads_the_notes(part="## Row Format", if_absent="End the task as done"), copy.deepcopy(spec))
    assert not any("if_absent" in e for e in errors), errors


def test_a_paid_step_that_tests_no_condition_is_refused():
    assert _effect_errors(PAID) == []
    _only(_effect_errors(dict(PAID, before=PAID["before"][:2])), f"{EFFECT_AT}: 'before' lacks an entry `condition:`")
    _only(_effect_errors(dict(PAID, before=PAID["before"][1:])), f"{EFFECT_AT}: 'before' lacks an entry `review:`")


@pytest.mark.parametrize("key", ["kind", "target", "approval", "cost_expected", "cost_per_launch", "cost_total", "before"])
def test_a_paid_effect_owes_each_field(key):
    errors = _effect_errors(_without(PAID, key))
    assert any(e.startswith(f"{EFFECT_AT}: missing required key '{key}'") for e in errors), errors


@pytest.mark.parametrize("kind", ["hook", "settings", "delete"])
@pytest.mark.parametrize("key", ["undo", "log", "control"])
def test_a_change_of_a_foreign_file_owes_its_undo(kind, key):
    effect = {"step": 2, "kind": kind, "target": "config/keys.json", **UNDO}
    assert _effect_errors(effect) == []
    _only(_effect_errors(_without(effect, key)), f"{EFFECT_AT}: missing required key '{key}' (owed when `kind` is hook or settings or delete)")


def test_an_effect_outside_the_repository_owes_approval_cost_and_undo():
    outside = {"step": 2, "kind": "settings", "target": "~/.keys/settings.json", "approval": "G1", "cost_expected": "none", **UNDO}
    assert _effect_errors(outside) == []
    for key in ("approval", "cost_expected"):
        _only(_effect_errors(_without(outside, key)), f"{EFFECT_AT}: missing required key '{key}': ~/.keys/settings.json lies outside the repository")
    write = dict(outside, kind="outside write", target="../cider/keys.md")
    assert _effect_errors(write) == []
    for key in ("undo", "log", "control"):
        _only(_effect_errors(_without(write, key)), f"{EFFECT_AT}: missing required key '{key}': ../cider/keys.md lies outside the repository")
    service = dict(_without(write, "undo", "log", "control"), target="https://cider.example/keys")
    assert _effect_errors(service) == []


@pytest.mark.parametrize("kind,runs,ok", [
    ("paid", 0, False), ("paid", 1, True), ("paid", 2, False), ("run once", 0, False), ("run once", 2, False),
    ("live", 0, True), ("live", 1, True), ("live", 2, False), ("outside write", 2, True), ("outside write", 0, True),
])
def test_the_step_of_an_effect_holds_its_one_run(kind, runs, ok):
    errors = _effect_errors(dict(PAID, kind=kind), runs)
    if ok:
        assert errors == []  # a live step without a run acts by a tool call
    else:
        _only(errors, f"{EFFECT_AT}: step 2 holds {runs} entries in `runs`")


def test_an_effect_names_a_step_of_the_task():
    for step in (0, 3):
        _only(_effect_errors(dict(PAID, step=step)), f"{EFFECT_AT}: 'step' must name a step of the task, 1 to 2, got {step}")


@pytest.mark.parametrize("kind", ["paid", "live"])
def test_a_paid_or_live_effect_costs_something(kind):
    free = dict(_without(PAID, "cost_per_launch", "cost_total"), cost_expected="none")
    _only(_effect_errors(dict(free, kind=kind)), f"{EFFECT_AT}: 'cost_expected' must be a cost, because the kind is {kind}")
    assert _effect_errors(dict(free, kind="run once")) == []


def _costs(*costs):
    """The errors of the sample whose two tasks each have one paid effect with these three costs."""
    spec = _with_gate(before="QZX-S01-01-01")
    for task, cost in zip(spec["sprints"][0]["sessions"][0]["tasks"], costs, strict=True):
        last = len(task["steps"])
        task["steps"][-1].pop("checks", None)
        task["steps"][-1].update(number=last, runs=[{"command": "python tools/grade.py"}], if_fails="Report it")
        task["effects"] = [dict(PAID, step=last, before=["review: none, one line", "rehearsal: none, no stub exists", PAID["before"][2]],
                                **dict(zip(("cost_expected", "cost_per_launch", "cost_total"), cost, strict=True)))]
    spec["sprints"][0]["sessions"][0]["tasks"][1]["outputs"][0]["holds"][0]["from"] = "step 1: docs/index-notes.md"
    return sp.lint_spec(spec, TEMPLATES)


def test_costs_that_cannot_be_added_up_are_refused():
    second = _task_error(1, ".effects[0]")
    start = "must read `<number> <unit>`, such as `3 USD`"
    errors = _costs(("2-5 USD", "6 USD", "9 USD"), ("300K tokens", "7 USD", "8 USD"))
    assert len(errors) == 2, errors
    assert errors[0].startswith(f"{EFFECT_AT}: 'cost_expected' {start}") and errors[1].startswith(f"{second}: 'cost_expected' {start}")
    errors = _costs(("3 USD", "4 USD", "8 USD"), ("300000 tokens", "4 USD", "8 USD"))
    _only(errors, f"{second}: 'cost_expected' is in tokens, and the plan counts its costs in USD")
    assert _costs(("3 USD", "4 USD", "8 USD"), ("0.5 USD", "1 USD", "2.25 USD")) == []
    assert _costs(("1 token", "4 tokens", "8 tokens"), ("5 tokens", "5 tokens", "5 tokens")) == []


@pytest.mark.parametrize("cost,ok", [
    ("3 USD", True), ("0.75 EUR", True), ("40 GPU-hours", True), ("about 3 USD", False), ("~3 USD", False), ("3 to 5 USD", False),
    ("3 USD per run", False), ("3", False), ("USD 3", False), ("up to 3 USD", False), ("3 USD, at most", False), ("3-5 USD", False),
    ("{fact:row_size} USD", False),
])
@pytest.mark.parametrize("key", ["cost_expected", "cost_per_launch", "cost_total"])
def test_a_cost_is_one_number_and_one_unit(key, cost, ok):
    unit = cost.split()[-1]
    full = {name: f"4 {unit}" for name in ("cost_expected", "cost_per_launch", "cost_total")} if ok else {}
    errors = _effect_errors({**PAID, **full, key: cost})
    if ok:
        assert errors == []
    else:
        _only(errors, f"{EFFECT_AT}: '{key}' must read `<number> <unit>`")


def test_a_cost_of_none_stands_only_where_the_kind_allows_it():
    free = dict(_without(PAID, "cost_per_launch", "cost_total"), kind="run once", cost_expected="none")
    assert _effect_errors(free) == []
    assert _effect_errors(dict(free, cost_per_launch="none", cost_total="none")) == []
    _only(_effect_errors(dict(PAID, kind="run once", cost_total="none")), f"{EFFECT_AT}: 'cost_total' must read `<number> <unit>`")


def test_an_effect_that_costs_none_carries_no_other_cost():
    for word in ("none", "None"):
        free = dict(PAID, kind="run once", cost_expected=word)
        errors = _effect_errors(free)
        assert [e.split(" is ")[0] for e in errors] == [f"{EFFECT_AT}: '{key}'" for key in ("cost_per_launch", "cost_total")], errors
        assert all("'cost_expected' is none" in e for e in errors)
        _only(_effect_errors(dict(free, cost_per_launch="none")), f"{EFFECT_AT}: 'cost_total' is 8 USD, and 'cost_expected' is none")
        assert _effect_errors(dict(free, cost_per_launch="none", cost_total="None")) == []
        assert _effect_errors(_without(free, "cost_per_launch", "cost_total")) == []


@pytest.mark.parametrize("place,entry,ok", [
    (0, "review: none, the script is one line", True), (0, "review: none", False), (0, "review: none,", False), (0, "review: somebody", False),
    (0, "review: step 1", True), (0, "review: step 2", False), (0, "review: step 9", False),
    (1, "rehearsal: step 1, with a stub", True), (1, "rehearsal: a dry run", False),
    (2, "condition: `git diff --quiet` expect clean", False), (2, "condition: git diff --quiet", False),
    (2, 'condition: `git status` expect has "clean"', True), (2, "condition: `ls src | wc -l` expect = {fact:row_size}", True),
    (2, "condition: `git log {name}` expect empty", False), (2, "condition: none, nothing can change", False),
])
def test_each_entry_of_before_has_its_form(place, entry, ok):
    before = [entry if k == place else e for k, e in enumerate(PAID["before"])]
    errors = _effect_errors(dict(PAID, before=before))
    assert errors == [] if ok else (len(errors) == 1 and errors[0].startswith(EFFECT_AT)), errors


def test_an_entry_of_before_opens_with_one_of_three_words():
    _only(_effect_errors(dict(PAID, before=[*PAID["before"], "approval: the user"])),
          f"{EFFECT_AT}: 'before' must hold entries that open with review:, rehearsal: or condition:, got")


def test_the_approval_is_a_gate_before_this_task_or_an_earlier_one():
    start = f"{EFFECT_AT}: 'approval' must name a gate of this session whose `before` is this task or an earlier one, got"
    _only(_effect_errors(PAID, gate="QZX-S01-01-02"), start)
    assert any(e.startswith(start) for e in _effect_errors(PAID, gate="session end"))
    _only(_effect_errors(dict(PAID, approval="G2")), start)


def test_an_approval_before_an_earlier_task_holds():
    def change(task):
        task["effects"] = [dict(PAID, step=1, before=["review: none, one line", *PAID["before"][1:]])]
        task["steps"][0].update(runs=[{"command": "python tools/grade.py"}], if_fails="Report it")
        task["outputs"][0]["holds"][0]["from"] = "step 1: docs/index-notes.md"
    assert _task_errors(1, change, _with_gate(before="QZX-S01-01-01")) == []


@pytest.mark.parametrize("target,start", [
    ("{fact:row_size}; none: stop and report", None), ("{fact:row_size}", "'target' must read `{fact:<id>}; none: <what happens>`"),
    ("{fact:row_size}; none:", "'target' must read"), ("{fact:module}; none: stop", "'target' must cite a measured fact"),
    ("{fact:nowhere}; none: stop", "'target' must cite a measured fact"),
    ("$TREE/rows", "'target' holds a shell variable"), ("${TREE}", "'target' holds a shell variable"), ("%TREE%/rows", "'target' holds a shell variable"),
    ("data/*.csv", "'target' holds a glob"), ("data/{a,b}.csv", "'target' holds a glob"), ("https://cider.example/rows?key=1", None),
    ("database: orchard: rows, keys", None),
])
def test_the_target_of_an_effect_is_one_known_thing(target, start):
    def lint(spec):
        spec["facts"].append({"id": "module", "kind": "name", "value": "parse_rows", "from": "assumption"})
        return sp.lint_spec(spec, TEMPLATES)
    errors = _effect_errors(dict(PAID, target=target), lint=lint)
    assert errors == [] if start is None else (len(errors) == 1 and errors[0].startswith(f"{EFFECT_AT}: {start}")), errors


def test_a_write_to_a_scratch_folder_is_no_effect():
    def lint(spec):
        spec["sprints"][0]["sessions"][0]["tasks"][0]["takes"] = [{"kind": "scratch", "name": "tmp/press", "freed_in": 2}]
        return sp.lint_spec(spec, TEMPLATES)
    for target in ("tmp/press", "tmp/press/rows.csv"):
        _only(_effect_errors({"step": 2, "kind": "delete", "target": target, **UNDO}, lint=lint),
              f"{EFFECT_AT}: 'target' lies in the scratch folder tmp/press of `takes`, so this is no effect; drop the entry")
    assert _effect_errors({"step": 2, "kind": "delete", "target": "tmp/presses", **UNDO}, lint=lint) == []


@pytest.mark.parametrize(("name", "commands", "ok"), [
    ("work/rows", ["rm -rf work/rows"], True), ("work/rows/", ["rm -rf ./work/rows"], True), ("work/rows", ["rm -rf work"], True),
    ("work/rows", ["bash -c 'rm -rf work/rows'"], True), ("work/rows", ["python -c \"import shutil; shutil.rmtree('work/rows')\""], True),
    ("{fact:folder}", ["rm -rf work/rows"], True), ("work/rows", ["rm -rf {fact:folder}"], True), ("work/rows", ["rm -rf {fact:folders}"], True),
    ("work/lines", ["rm -rf {fact:folders}"], False), ("$TMPDIR/rows", ["rm -rf $TMPDIR/rows"], True),
    ("work/rows", ["rm -rf work/rows-old"], False), ("work/rows", ["rm -rf old/work/rows"], False), ("work/rows", ["rm -f work/rows/a.md"], False),
    ("work/rows", ["ls work/rows"], False), ("work/rows", ["echo rm work/rows"], False), ("work/rows", ["rm -rf work/rows", "rm -rf work/rows"], False),
    ("work/rows", ["rm -rf work/rows", "rm -rf work/rows-old"], True),
])
def test_only_a_command_that_removes_the_scratch_folder_itself_frees_it(name, commands, ok):
    spec = make_spec_2()
    spec["facts"] += [{"id": "folder", "kind": "name", "value": "work/rows", "from": "assumption"},
                      {"id": "folders", "kind": "set", "value": ["work/keys", "work/rows"], "from": "assumption"}]

    def change(task):
        task["takes"] = [{"kind": "scratch", "name": name}]
        task["steps"] += [{"text": "Clean.", "runs": [{"command": command}], "if_fails": "Stop"} for command in commands]
    errors = _task_errors(0, change, spec)
    if ok:
        assert errors == []
    else:
        _only(errors, _task_error(0, ".takes[0]: missing required key 'freed_in' (owed when not exactly one step removes the scratch folder"))


@pytest.mark.parametrize(("command", "words"), [
    ("ls a{,.bak}", ["a", "a.bak"]), ("ls {a,b}{1,2}", ["a1", "a2", "b1", "b2"]), ("ls {a,b", ["{a,b"]), ("ls {a,{b,c}", ["{a,b", "{a,c"]), ("ls {a,b}}", ["a}", "b}"]), ("ls {}", ["{}"]),
    ("ls {3..1}", ["3", "2", "1"]), ("ls {1..5..2}", ["1", "3", "5"]), ("ls {-1..1}", ["-1", "0", "1"]), ("ls {a..c}", ["a", "b", "c"]), ("ls {a..3}", ["{a..3}"]), ("ls {1..99999}", ["{1..99999}"]),
    ("ls $(pwd)/{a,b}", ["$(pwd)/a", "$(pwd)/b"]), ("ls ${A}{b,c}", ["${A}b", "${A}c"]), ("ls --x={a,b}", ["--x=a", "--x=b"]), ("ls " + "{a,b}" * 40, ["{a,b}" * 40]),
    ("ls f" + "{a,b}" * 11, ["f" + "{a,b}" * 11]), ("ls {x,y{1..600}{a,b}}", ["{x,y{1..600}{a,b}}"]), ("ls {1..99999}{a,b}", ["{1..99999}{a,b}"]),
    ("ls {a,b}{x}", ["a{x}", "b{x}"]),
    ("ls " + "{a," * 5000, ["{a," * 5000])], ids=lambda value: str(value)[:24])
def test_a_brace_list_is_expanded_as_bash_does(command, words):
    part = sp._scan(command).parts[0]
    assert part.bare[1:] == words
    assert [word.outer for word in part.bare[1:]] == [word.replace("$(pwd)", "$()") for word in words]


def test_only_a_brace_list_of_a_bash_command_is_expanded():
    assert sp._scan("ls {a,b}", True).parts[0].bare[1:] == ["{a,b}"]
    assert sp._scan("X={a,b} ls").parts[0].words == ["X={a,b}", "ls"]
    assert sp._scan("[[ {a,b} == x ]]").parts[0].words[1] == "{a,b}"
    assert sp._scan("ls {a,b}").parts[0].typed == ["ls", "{a,b}"], "`typed` holds the text of the author"


@pytest.mark.parametrize(("command", "powershell", "programs"), [
    ("setsid rm -rf work", False, ["rm"]), ("stdbuf -oL rm work", False, ["rm"]), ("cmd /c del work", False, ["cmd", "del"]), ("cmd /k", False, ["cmd"]), ("cmd /d //c \"del work\"", False, ["cmd", "del"]),
    ("iex 'Remove-Item work'", True, ["iex", "Remove-Item"]), ("Invoke-Expression -Command 'Remove-Item a, b'", True, ["Invoke-Expression", "Remove-Item"]), ("iex", True, ["iex"])])
def test_the_command_behind_a_wrapper_is_read(command, powershell, programs):
    assert [part.bare[0] for part in sp._scan(command, powershell).parts] == programs


def test_a_publish_tests_each_check_of_the_live_step_before_it():
    live = dict(PAID, step=2, kind="live")
    push = dict(_without(PAID, "before"), step=3, kind="outside write", target="https://cider.example/rows")

    def lint(command="git push origin rows", live_command="python tools/grade.py", **more):
        """The errors of the push alone. The checks of a live step owe a record rule, which other cases test."""
        def change(task):
            task["steps"][1].update(runs=[{"command": live_command}])
            task["steps"].append({"text": "Send it.", "runs": [{"command": command}], "if_fails": "Report it"})
            task["effects"] = [live, dict(push, **more)]
        return [e for e in _task_errors(0, change, _with_gate(before="QZX-S01-01-01")) if e.startswith(at)]

    at = _task_error(0, ".effects[1]")
    first = "condition: `python -m pytest tests/test_parse.py` expect exit 0"
    second = "condition: `grep -c '^## Row Format' docs/parse-notes.md` expect = 1"
    assert lint(before=[first, second]) == []
    _only(lint(before=[first]), f"{at}: 'before' lacks a `condition:` with the command of the check C2.1 of live step 2")
    assert len(lint()) == 2
    assert lint(command="python tools/send.py") == []
    # The live step names the module or the notes, and the push sends the notes. A longer path that holds the name of an output is none.
    notes = "git push origin docs/parse-notes.md"
    for named, owed in (("src/orchard/parse.py", 0), ("./src/orchard/parse.py", 0), ("docs/parse-notes.md", 2), ("HEAD:docs/parse-notes.md", 2),
                        ("xsrc/orchard/parse.py", 2), ("src/orchard/parse.py.bak", 2), ("old/src/orchard/parse.pyc", 2), ("old/src/orchard/parse.py docs/parse-notes.md", 2), ("old/docs/parse-notes.md src/orchard/parse.py", 0),
                        ("orchard/parse.py", 0), ("parse-notes.md", 2), ("--out=docs/parse-notes.md", 2), ("$PWD/docs/parse-notes.md src/orchard/parse.py", 2),
                        ("$PWD/src/orchard/parse.py", 2)):
        assert len(lint(notes, f"python tools/grade.py {named}")) == owed, named
    # A file outside the repository may only look like an output, so such a name alone leaves each output open.
    for config, owed in (("~/.tool/src/orchard/parse.py", 2), ("../tool/src/orchard/parse.py", 2), ("$HOME/src/orchard/parse.py", 2), ("src/orchard/parse.py", 0),
                         ("~/.tool/docs/parse-notes.md src/orchard/parse.py", 2)):
        assert len(lint(f"./publish.sh --config {config}", "python tools/grade.py docs/parse-notes.md")) == owed, config


def test_a_step_names_an_output_by_its_path_and_not_by_that_of_a_copy(tmp_path):
    task = {"outputs": [{"path": "docs/rows.md"}, {"path": "docs/b.md"}, {"path": "pages/"}, {"path": "Outputs/note.md"}]}
    up = {"site": sp.Site(tmp_path, None, []), "plan": {}, "sprint": {"number": 1, "name": "Rows"}, "session": {"number": 2, "name": "Sort"}, "folder": None, "task": task}
    paths = [out["path"] for out in task["outputs"]]
    for text, named in (("cat old/docs/rows.md docs/b.md", ["docs/b.md"]), (f"cat {tmp_path.as_posix()}/docs/rows.md", ["docs/rows.md"]), ("cat /srv/docs/rows.md", paths),
                        ("cat rows.md", ["docs/rows.md"]), (r"cat docs\rows.md", ["docs/rows.md"]), ("cat pages/a.md", ["pages/"]), ("cat old/pages/a.md", paths),
                        ("git show HEAD:docs/rows.md", ["docs/rows.md"]), ("cat Session-02-Sort/Outputs/note.md", ["Outputs/note.md"]), ("cat Session-01-Sort/Outputs/note.md", paths)):
        assert sp._step_files({**task, "steps": [{"runs": [{"command": text}]}]}, 1, up) == named, text
        read = text.split()[-1]
        if "HEAD" not in text:
            assert sp._step_files({**task, "steps": [{"reads": [{"path": read}]}]}, 1, up) == named, read


@pytest.mark.parametrize("word,named", [
    ("$PWD/src/p.py", "src/p.py"), ("${PWD}/src/p.py", "src/p.py"), ('"$PWD/src/p.py"', "src/p.py"), ('"$PWD"/src/p.py', "src/p.py"), ("$env:ROOT\\src\\p.py", "src/p.py"), ("%CD%\\src\\p.py", "src/p.py"),
    ("../repo/src/p.py", "src/p.py"), ("../src/p.py", "src/p.py"), ("./../repo/src/p.py", "src/p.py"), ("~/repo/src/p.py", "src/p.py"), ("$X/a/b/src/p.py", "src/p.py"), ("$(pwd)/src/p.py", "src/p.py"),
    ('"$(git rev-parse --show-toplevel)"/src/p.py', "src/p.py"), ("`pwd`/src/p.py", "src/p.py"), ("--in=$PWD/src/p.py", "src/p.py"), ("@$PWD/src/p.py", "src/p.py"), ("$PWD/src/p.py:12", "src/p.py"),
    ("$X-old/src/p.py", "src/p.py"), ("$PWD/pages/a.md", "pages/"), ("$PWD/pages", "pages/"), ('"$PWD/my docs/a.md"', "my docs/a.md"), ("$PWD/Outputs/note.md", "Outputs/note.md"),
    ("$P/Sprint-01-Rows/Session-02-Sort/Outputs/note.md", "Outputs/note.md"), ("$P/Sprint-01-Rows/Session-01-Sort/Outputs/note.md", None), ("$P/Sprint-02-Days/Session-02-Sort/Outputs/note.md", None),
    ('$(dirname "$(pwd)")/src/p.py', "src/p.py"), ("${{ github.workspace }}/src/p.py", "src/p.py"), ("${X:=a}/src/p.py", "src/p.py"), ("file://$PWD/src/p.py", "src/p.py"),
    ("old/src/p.py", None), ("/srv/src/p.py", None), ("$PWD/src/p.pyc", None), ("$PWD/xsrc/p.py", None), ("$PWD/src/p.py.bak", None), ("$PWD/p.py", None), ("$PWD/pages.md", None), ("a/../old/src/p.py", None),
    ("$PWD/src/p.py/x", None), ("$PWD", None),
])
def test_a_step_names_an_output_behind_a_variable_or_a_parent_folder(tmp_path, word, named):
    paths = ["src/p.py", "docs/b.md", "pages/", "Outputs/note.md", "my docs/a.md"]
    task = {"outputs": [{"path": path} for path in paths]}
    up = {"site": sp.Site(tmp_path, None, []), "plan": {}, "sprint": {"number": 1, "name": "Rows"}, "session": {"number": 2, "name": "Sort"}, "folder": None, "task": task}

    def files(**step):
        return sp._step_files({**task, "steps": [step]}, 1, up)

    expected = [path for path in paths if path in ("docs/b.md", named)]
    assert files(runs=[{"command": f"python g.py {word} docs/b.md"}]) == expected
    if word[0] in "$~." and not {*" (="} & {*word}:
        assert files(reads=[{"path": word}, {"path": "docs/b.md"}]) == expected


@pytest.mark.parametrize("piece", ["$a", "$a ", "%a%", "%a", "${{", "../", "~/", "$(", "$(a)", "`", "` ", "${", "'", "src/p.py", "$a/src/", "a", "/", " ", "=$a/"])
def test_a_long_command_is_searched_for_an_output_in_linear_time(tmp_path, piece):
    task = {"outputs": [{"path": "src/p.py"}, {"path": "docs/"}], "steps": [{"runs": [{"command": (piece * 20000)[:20000]}]}]}
    up = {"site": sp.Site(tmp_path, None, []), "plan": {}, "sprint": {"number": 1}, "session": {"number": 2}, "folder": None, "task": task}
    start = time.perf_counter()
    sp._step_files(task, 1, up)
    assert time.perf_counter() - start < 5


def test_no_wrong_value_of_a_step_or_an_effect_ends_in_a_traceback(orchard):
    def full():
        spec = _with_gate(before="QZX-S01-01-01")
        tasks = spec["sprints"][0]["sessions"][0]["tasks"]
        tasks[0]["effects"] = [copy.deepcopy(PAID), dict(PAID, kind="live"), dict(PAID, kind="outside write", **UNDO)]
        tasks[0]["takes"] = [{"kind": "scratch", "name": "tmp/press", "freed_in": 2}]
        tasks[0]["steps"][1]["runs"] = [{"command": "git push", "expect": ["exit 0"]}]
        _with_part(dict(OWNER), rows=("Owner: = {fact:row_size}",))(tasks[1])
        tasks[1]["outputs"][0]["cap"] = "900 lines"
        _reads_the_notes(part="## Row Format")(tasks[1])
        return copy.deepcopy(spec)

    paths = [p for p in _paths_of(full()) if {"steps", "effects", "outputs", "takes", "facts", "gates", "claims", "criteria"} & set(p)]
    assert len(paths) > 150
    for path in paths:
        for value in (None, 7, True, "", "x", [], [[]], [{}], {}, {"kind": []}):
            spec = full()
            owner = spec
            for part in path[:-1]:
                owner = owner[part]
            owner[path[-1]] = value
            assert isinstance(_lint_in(orchard, spec), list), (path, value)
