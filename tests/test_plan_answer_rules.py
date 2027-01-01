"""Tests for scripts/plan_answer_rules.py: an entry of `answers` that dismisses the hit of a check, a question of the project, the plan keys of the fields copy,
and the answers and the design of version 2."""

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import plan_checks as pc
import plan_fields as pf
import plan_questions as pq
import plan_schema_2
import scaffold_plan as sp
import scaffold_samples
from plan_copies import spec_from_copies
from scaffold_samples import (
    CITED,
    DESIGN,
    OUTSIDE,
    REJECTED,
    _changed,
    _lint_in,
    _only,
    _set,
    _task_error,
    _with_design,
    _without,
    _write_design,
)
from simulated_error import simulated_errors
from test_plan_fields import _one, _recovery
from test_scaffold_plan import TASK_1, TEMPLATES, _spec_2_with, make_spec, make_spec_2
from test_typed_build import CONFIG, COPIES, Plan

# pytest finds a fixture by its name in the module of the test.
orchard = scaffold_samples.orchard

HIT = "loose-command:0123456789ab"
OPEN = {"id": "open-word", "kind": "check", "command": "grep -w somewhat {file}", "bad": "It is somewhat late.", "good": "It is late."}
TOLD = {"id": "who-is-told", "kind": "question", "words": "Who is told before the change goes live?", "bad": "TBD", "good": "The support team."}
PLAN_KEYS = ("answers", "dependencies", "design", "facts", "items", "ordering", "resolves", "spec_version")


def entry(ask=HIT, answer="dismiss", reason="A sample", **more):
    return {"ask": ask, "answer": answer, "reason": reason, **more}


def lint(*answers, on=(), config=None):
    return sp.lint_spec(_spec_2_with((*on, "answers"), list(answers)), TEMPLATES, config=config)


def project(*entries):
    return {"plan_checks": list(entries)}


# ---- the id of a hit

@pytest.mark.parametrize("on", [(), TASK_1], ids=["plan", "task"])
@pytest.mark.parametrize("ask", [HIT, "ledger-pin:0123456789ab", "hidden-spend:ffffffffffff", "growth-cap:0123456789ab"])
def test_a_hit_of_a_known_check_is_accepted_without_a_place(on, ask):
    assert lint(entry(ask), on=on) == []


@pytest.mark.parametrize(("ask", "said"), [
    ("loose-comand:0123456789ab", "no check"), ("row-order:0123456789ab", "no check"), (":0123456789ab", "no check"), ("project-checks:0123456789ab", "no check"),
    ("loose-command:0123456789a", "12 hexadecimal"), ("loose-command:0123456789abc", "12 hexadecimal"), ("loose-command:0123456789AB", "12 hexadecimal"),
    ("loose-command:0123456789ag", "12 hexadecimal"), ("loose-command:", "12 hexadecimal"), ("loose-command", "the id of a question"), ("0123456789ab", "the id of a question")])
def test_a_wrong_id_is_refused_once(ask, said):
    _one(lint(entry(ask, about="steps[0]"), on=TASK_1), "answers[0]: 'ask' ", said)


def test_a_dismissal_owes_the_word_and_a_reason():
    _one(lint(entry(answer="yes")), "plan.answers[0]: 'answer' must be the word `dismiss`", HIT)
    _one(lint({"ask": HIT, "answer": "dismiss"}), "plan.answers[0]", "'reason'")


@pytest.mark.parametrize("about", ["docs/archive", "docs/new page.md", "Sprint-01-LedgerCore/", "S01-01 task[0]", "S01-01 task[0].steps[0].text", "S01-01 facts[0]"])
def test_one_entry_for_a_whole_check_names_its_place(about):
    assert lint(entry("loose-command:*", about=about)) == []


@pytest.mark.parametrize("about", [None, "", " ", ".", "./", "docs/.."])
def test_one_entry_for_a_whole_check_without_a_place_is_refused(about):
    errors = lint(entry("loose-command:*", **({} if about is None else {"about": about})))
    assert errors and all("'about'" in error for error in errors), errors


@pytest.mark.parametrize("about", ["S01-01", "S09-01 task[0]", "S01-01 task[7]", "S01-01 task[0].speed"])
def test_a_place_that_no_session_has_is_refused(about):
    _one(lint(entry("loose-command:*", about=about)), "plan.answers[0]: 'about'", f"`{about}` names nothing")


def test_a_session_of_version_1_has_no_place_for_a_hit():
    spec = make_spec_2()
    spec["sprints"].append({**make_spec()["sprints"][0], "number": 2, "name": "OldRows"})
    spec["sprints"][1]["sessions"] = [{**spec["sprints"][1]["sessions"][0], "spec_version": 1}]
    spec["answers"] = [entry("loose-command:*", about="S02-01 task[0]")]
    assert [error for error in sp.lint_spec(spec, TEMPLATES) if "answers" in error and "names nothing" in error]


def test_a_dismissal_stores_a_line_that_no_change_of_the_plan_opens_again(tmp_path):
    spec, lines = make_spec_2(), []
    spec["answers"] = [entry(), entry("loose-command:*", about="facts"), entry("loose-command:*", about="docs/a.md")]
    for title in ("One", "Two"):
        spec["facts"] = [{"id": "rows", "kind": "value", "value": title, "from": "assumption"}]
        lines.append(sp.store_answers(spec, tmp_path, tmp_path).read_text(encoding="utf-8"))
    assert lines[0] == lines[1]
    row = json.loads(lines[0].split("\n")[0])
    assert (row["at"], row["ask"], row["about"], row["answer"], row["reason"]) == ("plan.answers[0]", HIT, "", "dismiss", "A sample")


@pytest.mark.parametrize("value", [None, 7, "", "x:", ":", "a:b", [], [HIT], {"kind": []}])
def test_no_wrong_entry_ends_in_a_traceback(value):
    for key in ("ask", "about", "answer", "reason"):
        for base in (entry(), entry("loose-command:*", about="S01-01 task[0]")):
            for on in ((), TASK_1):
                lint({**base, key: value}, on=on, config=project(OPEN, TOLD))
    sp.lint_spec({**make_spec_2(), "answers": [entry("loose-command:*", about="S01-01 task[0]")], "sprints": value}, TEMPLATES)


# ---- the checks and the questions of the project

def test_a_hit_of_a_check_of_the_project_is_accepted_only_with_its_config():
    assert lint(entry("open-word:0123456789ab"), config=project(OPEN)) == []
    _one(lint(entry("open-word:0123456789ab"), config=project()), "no check")
    _one(lint(entry("who-is-told:0123456789ab"), config=project(TOLD)), "no check")


@pytest.mark.parametrize("on", [(), TASK_1], ids=["plan", "task"])
def test_an_answer_to_a_question_of_the_project_is_accepted(on):
    answer = {"ask": "who-is-told", "about": "plan", "answer": "The support team."}
    assert lint(answer, on=on, config=project(TOLD)) == []
    _one(lint(answer, on=on, config=project()), "'ask' must be the id of a question")


def test_an_answer_to_a_question_of_the_project_is_about_the_plan():
    _one(lint({"ask": "who-is-told", "about": "items[0]", "answer": "Ann."}, config=project(TOLD)), "'about' is items[0]", "asked about plan")
    _one(lint({"ask": "who-is-told", "answer": "Ann."}, config=project(TOLD)), "plan.answers[0]: missing required key 'about'")


def test_the_answers_file_holds_the_words_of_a_question_of_the_project(tmp_path):
    spec = {**make_spec_2(), "answers": [{"ask": "who-is-told", "about": "plan", "answer": "Ann."}]}
    assert json.loads(sp.store_answers(spec, tmp_path, tmp_path, project(TOLD)).read_text(encoding="utf-8"))["question"] == TOLD["words"]


def test_a_wrong_entry_of_the_config_gives_one_error_and_no_second_one():
    wrong, open_ = {**OPEN, "good": "It is somewhat late too."}, {**TOLD, "good": "TBD"}
    for answers in ((), (entry("open-word:0123456789ab"), {"ask": "who-is-told", "about": "plan", "answer": "Ann."})):
        errors = lint(*answers, config=project(wrong, open_))
        assert len(errors) == 2 and errors[0].startswith("config.plan_checks[0]: ") and errors[1].startswith("config.plan_checks[1]: "), errors
    _one(lint(config={"plan_checks": "open-word"}), "config.plan_checks: ")


def test_a_plan_of_version_1_reads_no_entry_of_the_config():
    assert sp.lint_spec(make_spec(), TEMPLATES, config=project({**OPEN, "good": "somewhat"})) == []


# ---- the built plan

@pytest.fixture
def plan(tmp_path, capsys):
    return Plan(tmp_path, capsys)


def _checked(plan):
    done = subprocess.run([sys.executable, "-B", pc.__file__, "--plan", str(plan.out)], capture_output=True, text=True, encoding="utf-8", check=False, cwd=plan.root)
    lines = done.stdout.splitlines()
    return done.returncode, [line.split()[1] for line in lines if line.startswith("OPEN: ")], done.stdout + done.stderr


def _dismissed(plan, check):
    """Build the plan, dismiss its open hits but those of `check`, and return these after a second build."""
    plan.fill()
    plan.run("build")
    code, ids, told = _checked(plan)
    own = [name for name in ids if name.startswith(f"{check}:")]
    assert code == 1 and own and "ERROR" not in told, told
    plan.spec["answers"] = [entry(name) for name in dict.fromkeys(ids) if name not in own]
    assert not [line for line in plan.run("build")[1] if line.startswith("LINT: ")]
    code, ids, told = _checked(plan)
    assert code == 1 and set(ids) == set(own), told
    return list(dict.fromkeys(own))


def _closes(plan, *answers):
    plan.spec["answers"] += answers
    lines = plan.run("build")[1]
    assert not [line for line in lines if line.startswith("LINT: ")], lines
    code, ids, told = _checked(plan)
    assert (code, ids) == (0, []), told


def test_an_entry_in_the_plan_closes_a_warning_of_the_built_plan(plan):
    plan.report["steps"][0]["text"] += " Run `python tools/rows.py --check`."
    _closes(plan, *map(entry, _dismissed(plan, "loose-command")))


def test_an_entry_in_the_plan_closes_a_warning_of_a_check_of_the_project(plan):
    rows = [f"{'  - ' if k == 0 else '    '}{key}: {json.dumps(value)}\n" for k, (key, value) in enumerate(OPEN.items())]
    plan.config_path.write_text(f"{CONFIG}plan_checks:\n{''.join(rows)}", encoding="utf-8")
    plan.report["steps"][0]["text"] += " The rows are somewhat long."
    _closes(plan, *map(entry, _dismissed(plan, "open-word")))


# ---- the plan keys of the fields copy

def test_the_fields_copy_holds_each_plan_key_that_a_check_reads(plan):
    plan.spec.update(answers=[entry()], dependencies=[{"plan": "Presses", "tasks": ["QZX-S01-01-01"], "needs": "The press runs."}], resolves="none")
    spec = plan.merged()
    assert set(PLAN_KEYS) <= set(spec)
    for session in spec["sprints"][0]["sessions"]:
        held = json.loads(pf.session_copy(spec, session, root=plan.root))["plan"]
        assert {key: held[key] for key in PLAN_KEYS if key not in ("facts", "items")} == {key: spec[key] for key in PLAN_KEYS if key not in ("facts", "items")}
        assert {"facts", "items"} <= set(held)


def test_a_copy_that_lacks_the_new_plan_keys_is_still_read(plan):
    plan.fill()
    plan.run("build")
    for name in COPIES:
        data = json.loads(plan.text(name))
        for key in PLAN_KEYS:
            if key != "spec_version":
                data["plan"].pop(key, None)
        (plan.out / name).write_text(json.dumps(data), encoding="utf-8")
    assert "answers" not in spec_from_copies(plan.out)
    code, _ids, told = _checked(plan)
    assert code in (0, 1) and "Traceback" not in told and "crashed" not in told, told


def test_a_started_session_keeps_its_dismissals(plan):
    _recovery(plan, "IN_PROGRESS", "PENDING")
    plan.task["answers"] = [entry()]
    assert plan.errors() == [] and sp.lint_spec(plan.derived()[0], TEMPLATES, plan.root, config=plan.config) == []


# ---- the answers and the design of version 2

def _asks(monkeypatch, about, moment="tasks", holds=lambda spec: True):
    """Add one sample question of a moment that is asked about one place while its condition holds."""
    question = pq.Question("row-order", moment, "author", lambda subject: [pq.Hit(about, {"found": "two rows"})] if holds(subject.spec) else [],
                           "Which of {found} comes first?", "`task.answers`", None, None)
    monkeypatch.setattr(pq, "QUESTIONS", (*pq.QUESTIONS, question))


def _answered(*answers, on=TASK_1):
    """The correct sample with answers in its first task, or in the plan."""
    return _spec_2_with((*on, "answers"), list(answers))


SAMPLE_ID = "sample-question"


@pytest.fixture
def sample_id(monkeypatch):
    """An id that only a clause of the schema holds, so no condition decides whether somebody asked it."""
    monkeypatch.setattr(plan_schema_2, "READER_IDS", plan_schema_2.READER_IDS | {SAMPLE_ID})  # where `_question_ids` looks it up


def _answer(ask=SAMPLE_ID, about="steps[0]", **more):
    return {"ask": ask, "about": about, "answer": "The first one", **more}


ANSWER_AT = _task_error(0, ".answers[0]: ")


@pytest.mark.usefixtures("sample_id")
def test_an_answer_about_a_step_that_the_task_does_not_have_is_refused():
    spec = _answered(_answer(about="steps[4]"))
    spec["sprints"][0]["sessions"][0]["tasks"][0]["steps"].append({"text": "Write the last note."})
    errors = sp.lint_spec(spec, TEMPLATES)
    _only(errors, f"{ANSWER_AT}'about' ")
    assert "`steps[4]` names nothing" in errors[0]
    spec["sprints"][0]["sessions"][0]["tasks"][0]["answers"][0]["about"] = "steps[2]"
    assert sp.lint_spec(spec, TEMPLATES) == []


def test_an_answer_to_an_unknown_question_is_refused():
    errors = sp.lint_spec(_answered(_answer(ask="row-order")), TEMPLATES)
    _only(errors, f"{ANSWER_AT}'ask' must be the id of a question")
    assert "read-size" in errors[0] and "open-choice" in errors[0]
    _only(sp.lint_spec(_answered(_answer(ask="hidden-spend"), on=()), TEMPLATES), "plan.answers[0]: 'ask' must be the id of a question")


@pytest.mark.usefixtures("sample_id")
def test_an_answer_to_a_question_owes_its_place():
    spec = _answered(_without(_answer(), "about"))
    assert sp.lint_spec(spec, TEMPLATES) == [f"{ANSWER_AT}missing required key 'about' (owed when `ask` names a question)"]


@pytest.mark.parametrize("on,at", [(TASK_1, ANSWER_AT), ((), "plan.answers[0]: ")], ids=["task", "plan"])
@pytest.mark.parametrize("moment", ["spec", "tasks"])
def test_an_answer_passes_only_while_its_question_is_asked(monkeypatch, moment, on, at):
    step = "sprint[0].session[0].task[0].steps[0]"
    _asks(monkeypatch, step, moment, holds=lambda spec: spec["ordering"] != "None")
    spec = _answered(_answer("row-order", step), on=on)
    assert sp.lint_spec(spec, TEMPLATES) == []
    spec["ordering"] = "None"
    _only(sp.lint_spec(spec, TEMPLATES), f"{at}'ask' answers row-order, which nobody asked")


def test_an_answer_names_the_place_that_the_question_is_about(monkeypatch):
    _asks(monkeypatch, "sprint[0].session[0].task[0].steps[1]")
    for about in ("steps[1]", "task.steps[1]", "sprint[0].session[0].task[0].steps[1]", "plan.sprints[0].sessions[0].tasks[0].steps[1]"):
        assert sp.lint_spec(_answered(_answer("row-order", about)), TEMPLATES) == [], about
    errors = sp.lint_spec(_answered(_answer("row-order", "steps[0]")), TEMPLATES)
    _only(errors, f"{ANSWER_AT}'about' is steps[0], and row-order is asked about sprint[0].session[0].task[0].steps[1]")


@pytest.mark.usefixtures("sample_id")
@pytest.mark.parametrize("about,ok", [
    ("steps", True), ("steps[0].reads[0].part", True), ("steps[1].retries", True), ("outputs[1].holds[0]", True),
    ("untouched", True), ("task", True), ("session.mode_reason", True), ("plan.items[1].check.command", True),
    ("items[1].source.path", False), ("plan.items[1].source.path", True), ("steps[2]", False), ("steps.reads", False),
    ("steps[0].speed", False), ("plan.items[2]", False), ("speed", False), ("criteria[0].text.words", False),
    ("the second step", False), ("docs/orchard-guide.md", True), ("docs/orchard-guide.md # Notes", True),
    ("docs/orchard-guide.md#Notes", True), ("docs/orchard-guide.md ## Ledger", False),
    ('docs/orchard-guide.md "one file"', True), ('docs/orchard-guide.md "two files"', False), ("docs/gone.md", False),
])
def test_an_answer_is_about_a_field_or_a_part_of_a_file(orchard, about, ok):
    (orchard.root / "docs" / "orchard-guide.md").write_text("# Notes\n\nThe owner wants\none file.\n", encoding="utf-8")
    errors = _lint_in(orchard, _answered(_answer(about=about)))
    if ok:
        assert errors == []
    else:
        _only(errors, f"{ANSWER_AT}'about' ")


def test_an_answer_to_a_question_about_the_design_needs_a_design_that_owes_it(orchard):
    about = _write_design(orchard)
    spec = _with_design(_answered(_answer("open-choice", about)))
    assert _lint_in(orchard, spec) == []
    spec["design"], spec["items"] = "none because the guide states each rule", spec["items"][:2]
    _only(_lint_in(orchard, spec), f"{ANSWER_AT}'ask' answers open-choice, which nobody asked")


@pytest.mark.usefixtures("sample_id")
def test_an_answer_in_a_version_2_session_of_an_old_plan_is_tested():
    spec = make_spec()
    session = _answered(_answer(about="steps[4]"))["sprints"][0]["sessions"][0]
    spec["sprints"][0]["sessions"].append(dict(session, number=3, spec_version=2))
    _only(sp.lint_spec(spec, TEMPLATES), "sprint[0].session[2].task[0].answers[0]: 'about' ")


@pytest.mark.usefixtures("sample_id")
def test_no_wrong_answer_ends_in_a_traceback(monkeypatch):
    _asks(monkeypatch, "steps[0]")
    for on in ((), TASK_1):
        for value in (None, 7, "", "x", [], [[]], {}, {"kind": []}):
            assert sp.lint_spec(_answered(_answer(ask=value), on=on), TEMPLATES)
            assert sp.lint_spec(_answered(_answer(about=value), on=on), TEMPLATES)


def test_the_questions_that_only_the_schema_holds():
    assert {"absent-fields", "branches", "endings", "full-list", "go-on-values", "left-open", "must-stay", "read-size", "shared-number",
            "uncovered-source", "unknown-command", "untyped-statement", "who-judges"} == sp.READER_IDS


@pytest.mark.usefixtures("sample_id")
@pytest.mark.parametrize("about", ["plan", "sprint", "session", "task"])
def test_an_answer_about_a_whole_object_is_read_and_stored(orchard, monkeypatch, about):
    assert _lint_in(orchard, _answered(_answer(about=about))) == []
    in_plan = _lint_in(orchard, _answered(_answer(about=about), on=()))
    assert in_plan == [] if about == "plan" else in_plan[0].startswith("plan.answers[0]: 'about' ")
    place = {"plan": "plan", "sprint": "sprint[0]", "session": "sprint[0].session[0]", "task": "sprint[0].session[0].task[0]"}[about]
    _asks(monkeypatch, place)
    spec = _answered(_answer("row-order", about))
    assert _lint_in(orchard, spec) == []
    first = _stored(orchard, spec)[0]
    assert first["question"] == "Which of two rows comes first?"
    spec["sprints"][0]["sessions"][0]["tasks"][0]["title"] = "Read the rows of the ledger"
    # An answer about several tasks holds until its question changes, because nearly each edit changes their text.
    assert (_stored(orchard, spec)[0]["hash"] != first["hash"]) == (about == "task")


def test_the_place_of_the_whole_plan_is_no_missing_place(monkeypatch):
    _asks(monkeypatch, "sprint[0]")
    _only(sp.lint_spec(_answered(_answer("row-order", "plan")), TEMPLATES), f"{ANSWER_AT}'about' is plan, and row-order is asked about sprint[0]")


def test_an_answer_is_not_judged_when_its_condition_looked_at_an_absent_project(monkeypatch):
    """The condition decides it for this spec, so the same question is judged when it looked at nothing."""
    def ask(looks):
        def condition(subject):
            assert not looks or subject.text("docs/gone.md") is None
            return []
        question = pq.Question("row-order", "tasks", "author", condition, "Which one comes first?", "`task.answers`", None, None)
        monkeypatch.setattr(pq, "QUESTIONS", (*pq.QUESTIONS[:-1], question))
        return sp.lint_spec(_answered(_answer("row-order")), TEMPLATES)
    monkeypatch.setattr(pq, "QUESTIONS", (*pq.QUESTIONS, None))
    assert ask(looks=True) == []
    _only(ask(looks=False), f"{ANSWER_AT}'ask' answers row-order, which nobody asked")


def test_an_answer_is_not_judged_when_the_condition_cannot_read_the_project(orchard, monkeypatch):
    with simulated_errors() as sim:
        question = pq.Question("row-order", "tasks", "author", sim.side_effect(OSError("the config is broken")), "Which one comes first?",
                               "`task.answers`", None, None)
        monkeypatch.setattr(pq, "QUESTIONS", (*pq.QUESTIONS, question))
        assert _lint_in(orchard, _answered(_answer("row-order"))) == []


def test_an_answer_to_a_question_about_a_file_is_not_judged_without_a_project_root(orchard, monkeypatch):
    guide = orchard.root / "docs" / "orchard-guide.md"
    guide.write_text("# Notes\n\n1. Print each invoice.\n", encoding="utf-8")
    parse = orchard.root / "src" / "orchard" / "parse.py"
    parse.parent.mkdir(parents=True)
    parse.write_text("os.unlink(path)\n", encoding="utf-8")
    step = "sprint[0].session[0].task[0]"

    def edited():
        spec = _changed(0, _set("outputs", 0, "action", value="edit"))
        task = spec["sprints"][0]["sessions"][0]["tasks"][0]
        task["changes"][0]["after"] = '"os.unlink(path)"'
        task["outputs"][1]["holds"][0]["from"] = "step 1: docs/orchard-guide.md"
        task["steps"][0]["reads"].append({"path": "src/orchard/parse.py", "part": "whole file", "for": "The old text"})
        spec["requirements"] = "docs/orchard-guide.md"
        return spec

    def judged(root, *names):
        spec = edited()
        asked = [ask for ask in pq.owed(spec, "spec", answered=True, config=orchard.config) if ask.id in names]
        spec["answers"] = [_answer(ask.id, ask.about, answer="no because each row has a copy") for ask in asked]
        return asked, sp.lint_spec(spec, TEMPLATES, root, config=orchard.config)
    monkeypatch.chdir(orchard.root)
    names = ("uncovered-source", "destructive")
    asked, errors = judged(orchard.root, *names)
    assert {ask.id for ask in asked} == set(names) and errors == []
    elsewhere = orchard.root / "elsewhere"
    elsewhere.mkdir()
    spec = edited()
    spec["answers"] = [_answer("uncovered-source", "docs/orchard-guide.md # Notes"), _answer("destructive", step, answer="no because each row has a copy")]
    monkeypatch.chdir(elsewhere)
    assert sp.lint_spec(spec, TEMPLATES) == []
    parse.write_text("print(path)\n", encoding="utf-8")
    spec["answers"] = spec["answers"][1:]
    spec["sprints"][0]["sessions"][0]["tasks"][0]["changes"][0]["after"] = '"print(path)"'
    _only(_lint_in(orchard, spec), "plan.answers[0]: 'ask' answers destructive, which nobody asked")


def _stored(orchard, spec):
    folder = orchard.root / "bodies"
    folder.mkdir(exist_ok=True)
    assert sp.store_answers(spec, folder, orchard.root, orchard.config) == folder / "QZX-answers.jsonl"
    data = (folder / "QZX-answers.jsonl").read_bytes()
    assert b"\r" not in data
    return [json.loads(line) for line in data.decode("utf-8").splitlines()]


def test_the_answers_file_holds_one_line_per_answer(orchard, monkeypatch):
    _asks(monkeypatch, "sprint[0].session[0].task[0].steps[0]")
    spec = _answered(_answer("row-order", answer="Zuerst die \u00e4ltere", reason="It is older"))
    spec["answers"] = [_answer("uncovered-source", "docs/orchard-guide.md # Notes")]
    rows = _stored(orchard, spec)
    assert [row.pop("hash") for row in rows if re.fullmatch(r"[0-9a-f]{64}", row["hash"])] and not any("hash" in row for row in rows)
    assert rows == [
        {"at": "plan.answers[0]", "ask": "uncovered-source", "about": "docs/orchard-guide.md # Notes", "question": "", "evidence": "",
         "answer": "The first one", "reason": ""},
        {"at": "sprint[0].session[0].task[0].answers[0]", "ask": "row-order", "about": "steps[0]", "question": "Which of two rows comes first?",
         "evidence": "two rows", "answer": "Zuerst die \u00e4ltere", "reason": "It is older"}]


@pytest.mark.usefixtures("sample_id")
@pytest.mark.parametrize("about,edit", [
    ("steps[0]", lambda task, guide: task["steps"][0].update(text="Write the notes.")),
    ("steps[0].text", lambda task, guide: task["steps"][0].update(text="Write the notes.")),
    ("steps[0].retries", lambda task, guide: task["steps"][0].update(text="Write the notes.")),
    ("docs/orchard-guide.md # Notes", lambda task, guide: guide.write_text("# Notes\n\nMore.\n", encoding="utf-8")),
], ids=["object", "field", "absent field", "part of a file"])
def test_a_stored_answer_changes_its_hash_only_with_the_text_behind_it(orchard, about, edit):
    spec = _answered(_answer(about=about), _answer(about="criteria"))
    task = spec["sprints"][0]["sessions"][0]["tasks"][0]
    first = _stored(orchard, spec)
    task["title"], task["answers"][0]["answer"] = "Read the rows of the ledger", "The second one"
    assert [row["hash"] for row in _stored(orchard, spec)] == [row["hash"] for row in first]
    edit(task, orchard.root / "docs" / "orchard-guide.md")
    second = _stored(orchard, spec)
    assert second[0]["hash"] != first[0]["hash"] and second[1]["hash"] == first[1]["hash"]


@pytest.mark.usefixtures("sample_id")
def test_a_plan_without_answers_stores_no_file_and_empties_an_old_one(orchard):
    assert sp.store_answers(make_spec_2(), orchard.root, orchard.root) is None
    assert sp.store_answers(make_spec(), orchard.root, orchard.root) is None
    assert not (orchard.root / "QZX-answers.jsonl").exists()
    sp.store_answers(_answered(_answer()), orchard.root, orchard.root)
    assert sp.store_answers(make_spec_2(), orchard.root, orchard.root).read_bytes() == b""


def test_a_design_part_without_a_rejected_example_is_refused(orchard):
    _write_design(orchard, REJECTED)
    errors = _lint_in(orchard, _with_design())
    _only(errors, f"plan.design: ASK: cases | {DESIGN}#totals per customer ")
    words = next(question.words for question in pq.QUESTIONS if question.id == "cases")
    assert words in errors[0] and "rejected" in errors[0].partition("missing: ")[2]


def test_a_design_with_each_answer_passes(orchard):
    _write_design(orchard)
    assert _lint_in(orchard, _with_design()) == []
    spec = _with_design()
    spec["design"] = DESIGN
    assert _lint_in(orchard, spec) == []


def test_a_design_is_read_below_the_project_root_only(orchard):
    _write_design(orchard, REJECTED)
    before = Path.cwd()
    assert sp.lint_spec(_with_design(), TEMPLATES) == []
    assert _lint_in(orchard, _with_design()) and Path.cwd() == before


@pytest.mark.parametrize("value,ok", [
    ("none because the request states all", True), ("none", False), ("none because", False), ("none because {reason}", False),
    ("none, it is small", False), (["none because it is small"], False), (["docs/*.md"], False), (["docs/a.md and docs/b.md"], False)])
def test_a_plan_without_a_design_gives_the_reason(value, ok):
    errors = sp.lint_spec(_spec_2_with(("design",), value), TEMPLATES)
    if ok:
        assert errors == []
    else:
        _only(errors, "plan.design: ")


def test_a_design_file_that_cannot_be_read_is_refused(orchard):
    spec = _spec_2_with(("design",), ["docs/gone.md"])
    _only(_lint_in(orchard, spec), "plan.design: docs/gone.md is no file")
    (orchard.root / "docs" / "gone.md").write_bytes(b"\xff\xfe\x00")
    _only(_lint_in(orchard, spec), "plan.design: ")
    (orchard.root / "docs" / "gone.md").write_text("## Design Parts\n\n### rows\n\nThey count.\n", encoding="utf-8")
    errors = _lint_in(orchard, spec)
    _only(errors, "plan.design: docs/gone.md: the part `rows` has no kind")


@pytest.mark.parametrize("left_out,line", [(0, "binding-rules"), (1, "binding-rules"), (2, "open-choice")])
def test_a_line_of_the_design_that_no_item_cites_is_refused(orchard, left_out, line):
    _write_design(orchard)
    cited = [words for k, words in enumerate(CITED) if k != left_out]
    errors = _lint_in(orchard, _with_design(cited=cited))
    _only(errors, f"plan.design: {DESIGN}: no item cites ")
    assert f"`{line}`" in errors[0] and CITED[left_out] in errors[0]
    for part in ("### binding-rules", "the"):  # a heading is no line, and these words stand in more than one place
        assert len(_lint_in(orchard, _with_design(cited=[*cited, part]))) == 1
    assert _lint_in(orchard, _with_design(cited=[*cited, f'"{CITED[left_out]}"'])) == []
    elsewhere = _with_design(cited=[*cited, CITED[left_out]])
    elsewhere["items"][-1]["source"]["path"] = "docs/orchard-guide.md"
    assert len(_lint_in(orchard, elsewhere)) == 1


WINS = "- wins: the rule about amounts, before the form of the old sheet"


@pytest.mark.parametrize("words,winner", [
    ("no rule, they do not clash", False), ("none of them", False), ("neither", False), ("No rule wins over another", False), ("no conflict", False),
    ("n/a", False), ("there is no conflict between the rules", False), ("neither of the two rules wins", False), ("the two rules do not clash", False),
    ("no one, one rule applies", False), ("no rule beats the rule about amounts", True), ("no rule wins over the rule about amounts", True),
    ("neither beats the rule about amounts", True), ("the rule about amounts, no conflict stands", True), ("`a|b` before c", True),
    ("the rule about `str|None`", True), ("the rule about amounts\n  before `a|b`", True),
])
def test_a_line_that_names_a_winner_is_told_from_one_that_names_none(orchard, words, winner):
    found = sp._answer_lines(f"- wins: {words}")
    assert found == ([" ".join(f"- wins: {words}".split())] if winner else [])
    _write_design(orchard, WINS, f"- wins: {words}")
    errors = _lint_in(orchard, _with_design(cited=(CITED[0], CITED[2])))
    if winner:
        _only(errors, f"plan.design: {DESIGN}: no item cites this line of `binding-rules`: - wins: ")
        assert "`none because <reason>`" in errors[0]
    else:
        assert errors == []


def test_a_line_with_a_bar_hides_no_table_and_a_table_no_winner():
    table = "| Path | Heading | Limits |\n|---|---|---|\n| a.md | Rows | one unit |"
    row = "| a.md | Rows | one unit |"
    assert sp._answer_lines(f"A type `str|None` is a value.\n{table}\n\n- wins: `a|b`") == [row, "- wins: `a|b`"]
    assert sp._answer_lines(f"{table}\n- wins: `a|b`") == [row, "- wins: `a|b`"]
    assert sp._answer_lines(f"- wins: the first one\n{table}") == ["- wins: the first one", row]
    assert sp._answer_lines("Path | Heading | Limits\n--- | --- | ---\na.md | Rows | one unit") == ["a.md | Rows | one unit"]
    assert sp._answer_lines("The type is `a|b`.") == []


def test_the_config_of_the_caller_says_whether_the_project_has_rules(orchard):
    """A project without a rule file owes the answer to `binding-rules` only when its config names one."""
    _write_design(orchard)
    text = (orchard.root / DESIGN).read_text(encoding="utf-8")
    head, _name, tail = text.partition("### binding-rules")
    (orchard.root / DESIGN).write_text(head + tail[tail.index("\n### ") + 1:], encoding="utf-8")
    (orchard.root / "CLAUDE.md").unlink()
    spec = _with_design(cited=CITED[2:])
    assert _lint_in(orchard, spec) == []
    config = {**orchard.config, "repos": [{"path": ".", "rules": ["docs/orchard-guide.md"]}]}
    _only(sp.lint_spec(spec, TEMPLATES, orchard.root, config=config), "plan.design: ASK: binding-rules")


def test_an_answer_that_names_no_rule_and_no_choice_needs_no_item(orchard):
    whole = pq.form_of_design()
    text = f"# Totals\n\n## Design Parts\n\n{pq.form('code')}\n{whole.partition('### binding-rules')[0]}"
    _write_design(orchard)
    (orchard.root / DESIGN).write_text(f"{text}### binding-rules\n\nnone because no rule speaks of totals\n\n### open-choice\n\nnone\n", encoding="utf-8")
    assert _lint_in(orchard, _with_design(cited=())) == []
    _write_design(orchard, "- wins: the rule about amounts, before the form of the old sheet", "- wins: none, because one rule applies")
    assert _lint_in(orchard, _with_design(cited=(CITED[0], CITED[2]))) == []
    _write_design(orchard, "- wins: the rule about amounts, before", "- wins: nothing beats the rule about amounts, not even")
    _only(_lint_in(orchard, _with_design(cited=(CITED[0], CITED[2]))), f"plan.design: {DESIGN}: no item cites ")
    assert _lint_in(orchard, _with_design(cited=(CITED[0], CITED[2], "wins: nothing beats the rule"))) == []


def test_a_design_part_that_nothing_names_is_refused_only_on_demand(orchard):
    _write_design(orchard, "Windows and Linux", "Windows")

    def errors(spec, **more):
        return sp.lint_spec(spec, TEMPLATES, orchard.root, config=orchard.config, **more)

    assert errors(_with_design()) == []
    _only(errors(_with_design(), design_parts=True), f"plan.design: {DESIGN}#totals per customer: no item names this part")
    for part in ("### totals per customer", "It reads `data/invoices.csv` and writes one total"):
        assert errors(_with_design(cited=[*CITED, part]), design_parts=True) == [], part
    for heading in ("totals per customer", "### totals per customer", f"{DESIGN}#totals per customer"):
        spec = _with_design()
        change = spec["sprints"][0]["sessions"][0]["tasks"][0]["changes"][0]
        change["design"] = heading
        change["cases"].append(OUTSIDE)
        assert errors(spec, design_parts=True) == [], heading
    spec["sprints"][0]["sessions"][0]["tasks"][0]["changes"][0]["design"] = "totals"
    assert [e.partition(": ")[0] for e in errors(spec, design_parts=True)] == ["plan.design", _task_error(0, ".changes[0]")]


def test_a_change_names_the_part_of_one_design_file_only(orchard):
    other = "docs/other-design.md"
    for name in (DESIGN, other):
        _write_design(orchard, "Windows and Linux", "Windows", name=name)

    def missing(*designs):
        spec = _with_design(_with_design(path=other))
        for k, item in enumerate(spec["items"]):
            item["id"] = f"N{k}"
        spec["design"] = [DESIGN, other]
        first, second = spec["sprints"][0]["sessions"][0]["tasks"]
        first["changes"][0]["cases"].append(OUTSIDE)
        for task, design in zip((first, second), designs, strict=False):
            task["changes"][0]["design"] = design
        errors = [e for e in sp.lint_spec(spec, TEMPLATES, orchard.root, config=orchard.config, design_parts=True) if "which 2 design parts bear" not in e]
        assert all("no item names this part" in e for e in errors), errors
        return [e.partition("#")[0].removeprefix("plan.design: ") for e in errors]
    assert missing(f"{DESIGN}#totals per customer") == [other] and missing(f"{other} ### totals per customer") == [DESIGN]
    assert missing(f"./{DESIGN}#totals per customer", f"{other}#totals per customer") == []
    assert missing("totals per customer") == [DESIGN, other]  # the bare name says of neither file that a task builds it


def test_the_answers_file_of_a_design_without_parts_stands_beside_it(orchard):
    old, answers = "docs/old-design.md", _write_design(orchard)
    (orchard.root / old).write_text("# Old\n\nIt adds the invoices.\n", encoding="utf-8")
    text = (orchard.root / answers).read_text(encoding="utf-8")
    (orchard.root / answers).write_text(f"Design: {old}\n\n{text}", encoding="utf-8")
    spec = _with_design()
    spec["design"] = [old, answers]
    assert _lint_in(orchard, spec) == []
    spec["items"].append(dict(spec["items"][-1], id="T9", source={"path": old, "part": "### totals per customer"}))
    assert sp.lint_spec(spec, TEMPLATES, orchard.root, config=orchard.config, design_parts=True) == []
    spec["design"] = [old]
    _only(_lint_in(orchard, spec), f"plan.design: {old}: no `## Design Parts` stands here")
