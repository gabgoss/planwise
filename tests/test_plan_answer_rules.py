"""Tests for scripts/plan_answer_rules.py: an entry of `answers` that dismisses the hit of a check, a question of the project, and the plan keys of the fields copy."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import plan_checks as pc
import plan_fields as pf
import scaffold_plan as sp
from plan_copies import spec_from_copies
from test_plan_fields import _one, _recovery
from test_scaffold_plan import TASK_1, TEMPLATES, _spec_2_with, make_spec, make_spec_2
from test_typed_build import CONFIG, COPIES, Plan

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
