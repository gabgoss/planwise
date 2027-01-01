"""Tests for the slot `approval` of a prompt, from scripts/spawn_approval.py: the answers of the user to a gate, the caps of the steps behind it, and the word that ties them to the task file."""

import re
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent / "plugins" / "planwise"
sys.path.insert(0, str(ROOT / "scripts"))

import spawn_approval
import spawn_prompt
import token_saver_writeback
from test_plan_fields_command import ADVICE as PAGED
from test_plan_fields_command import Fields, copied
from test_render_rows import INDEX, PARSE
from test_spawn_clauses import empty
from test_spawn_prompt import (  # noqa: F401  -- pytest takes the fixtures `built` and `run` from here
    FIRST,
    ORCHESTRATION,
    SECOND,
    SHA,
    Run,
    build,
    built_fixture,
    line_of,
    run_fixture,
)

PRESS = {"step": 1, "kind": "paid", "target": "the press service", "approval": "G1", "cost_expected": "2 USD", "cost_per_launch": "3 USD", "cost_total": "5 USD"}
SCALE = {"step": 2, "kind": "live", "target": "the scale", "approval": "G1", "cost_expected": "1 USD", "cost_per_launch": "1 USD", "cost_total": "4 USD"}
TEN = {"cost_per_launch": "10 USD", "cost_total": "10 USD"}
QUESTIONS = "\n| Gate | Question | Answer | Answered By | Date | Rationale |\n|---|---|---|---|---|---|\n"
POINTER = "see the question rows below"
HEAD = "| Gate | Status | Date Asked | Answer | Approved Caps |\n|---|---|---|---|---|\n"


def entry(effect, task=FIRST):
    """What the cell Approved Caps holds for one effect."""
    costs = f"{effect['cost_per_launch']} per launch, {effect['cost_total']} in total" if "cost_total" in effect else "no cost"
    return f"{task} step {effect['step']}, {effect['kind']}, {effect['target']} [check WORD]: {costs}"


def words(run, text):
    """A text of `entry` with the real word of each step, for the plan as it stands. A step that the plan does not have gets a wrong one."""
    call, _skeleton = spawn_prompt._call(SimpleNamespace(task=run.task, project_root=run.root, recovery=run.recovery, with_ids="none", dispatch=None, dry_run=True, lists=False))
    for step in spawn_approval._steps(call, "G1"):
        text = text.replace(f"{step.label} [check WORD]", f"{step.label} [check {step.word}]")
    return text.replace("WORD", "000000")


def gate(run, answer=None, caps=None, status="RATIFIED", effect=None, **more):
    """A gate before the first task with a paid effect, and its row in the Recovery file. Without `caps` the row holds the typed costs, as the user saw them."""
    effects = [{**PRESS, **(effect or {})}, *more.get("effects", [])]
    outcomes = [{"value": "yes", "allows": "yes", "then": "The press run starts"}, {"value": "no", "allows": "no", "then": "The task stays closed"}]
    run.edit(lambda data: (data["session"].update(gates=[{"id": "G1", "before": FIRST, "hands": "The plan", "outcomes": outcomes}]), data["session"]["tasks"][0].update(effects=effects)))
    if answer is not None:
        caps = words(run, "; ".join(map(entry, effects)) if caps is None else caps)
        text = run.recovery.read_text(encoding="utf-8")
        run.recovery.write_text(f"{text}\n## User-Action Gate\n\n{HEAD}| G1 | {status} | 2030-01-15 | {answer} | {caps} |\n{more.get('rows', '')}", encoding="utf-8")


def questions(*answers, reason="none given"):
    return QUESTIONS + "".join(f"| G1 | Question {k}? | {answer} | the user | 2030-01-15 | {reason} |\n" for k, answer in enumerate(answers, 1))


def add(run, text):
    run.recovery.write_text(run.recovery.read_text(encoding="utf-8") + text, encoding="utf-8")


# ---------------------------------------------------------------- the answer

def test_the_answer_its_consequence_and_the_caps(run):
    gate(run, "yes")
    text = run.prompt()
    line = line_of(text, "Approval G1:")
    assert '"yes"' in line and "The press run starts" in line and "The task stays closed" not in text
    assert "- step 1, paid, the press service: at most 3 USD per launch and 5 USD in total\n" in text and "Do nothing paid, live" in text


@pytest.mark.parametrize("answer", [
    "yes, go ahead", "yes, but do not launch today", "yes...not today", "yes/no", "yes, but don\u00b4t start", "yes, but _not_ before Monday", "yes, paused until Monday", "yes, but we are waiting for the invoice",
    "yes? What does it cost?", "yes, step 1 only", "yes, 2 USD per launch max 6 USD", "yes, a maximum of five", "yes, five at most", "yes, at most 5. Maybe less.", "yes, per task 3", "yes, 3 USD each",
    "yes, 50 USD-cents", "yes, max 90 minutes", "3 USD", "go for it"])
def test_a_word_that_nobody_can_read_stops_the_prompt_and_is_quoted(run, answer):
    gate(run, answer, effect=TEN)
    line = empty(run, "approval")
    assert answer.removeprefix("yes").strip(" ,").removeprefix("2 USD per launch ").removeprefix("3 USD ") in line or answer in line
    assert "Ask the user" in line and "`yes, at most 10 USD per launch and 10 USD in total`" in line


def test_a_typed_outcome_with_such_a_word_is_an_answer(run):
    gate(run, "yes, but not the live part", effect=TEN)
    empty(run, "approval")
    run.edit(lambda data: data["session"]["gates"][0]["outcomes"].append({"value": "yes, but not the live part", "allows": "yes", "then": "The dry part starts"}))
    assert "The dry part starts" in run.prompt()


@pytest.mark.parametrize(("answer", "status", "word"), [
    ("no", "RATIFIED", "not allow"), ("yes", "OPEN", "OPEN"), ("pending", "RATIFIED", "answer"), ("not yet", "RATIFIED", "not yet"), ("DEFERRED", "RATIFIED", "answer"), ("yes", "REJECTED", "REJECTED"),
    ("yes", "RATIFIED (withdrawn)", "withdrawn"), (POINTER, "RATIFIED", "no question row")])
def test_an_answer_that_allows_nothing_stops_the_prompt(run, answer, status, word):
    gate(run, answer, status=status)
    assert word in empty(run, "approval")


def test_a_gate_that_nobody_asked_yet_counts_in_a_dry_run_only(run):
    gate(run)
    assert "G1" in empty(run, "approval")
    assert run.call("--dry-run")[0] == 0
    gate(run, "{run:gate_answer_summary}", "-", status="OPEN")
    assert "G1" in empty(run, "approval")
    assert run.call("--dry-run")[0] == 0


def test_a_task_without_a_gate_gets_no_approval(run):
    gate(run, "yes")
    assert "Approval" not in run.prompt(task=run.plan / INDEX)


def test_a_gate_in_front_of_a_task_without_an_effect(run):
    gate(run, "yes", "-")
    run.set(effects=[])
    assert "Do nothing paid" not in run.prompt() and "Approval G1:" in run.prompt()
    add(run, "| G1 | RATIFIED | 2030-01-16 | yes | on hold |\n")
    assert "on hold" in empty(run, "approval")


# ---------------------------------------------------------------- the rows

@pytest.mark.parametrize(("first", "last", "opens"), [("no", "yes", True), ("yes", "no", False), ("yes, but later", "yes", True), ("yes", "yes, but later", False), ("yes", "-", False)])
def test_the_last_row_of_a_gate_decides(run, first, last, opens):
    gate(run, first)
    add(run, f"| G1 | RATIFIED | 2030-01-16 | {last} | {words(run, entry(PRESS))} |\n")
    assert run.call()[0] == (0 if opens else 1)


@pytest.mark.parametrize("text", ["<!-- /from: gates -->\n| G1 | REJECTED | 2030-01-16 | no, stop it | - |\n", "\n| G1 | REJECTED | 2030-01-16 | no, stop it | - |\n", "But do not launch before Monday\n",
                                  "| G1 (asked again) | REJECTED | 2030-01-16 | no | - |\n", f"\n## User-Action Gate (asked again)\n\n{HEAD}| G1 | REJECTED | 2030-01-16 | no | - |\n"])
def test_a_later_no_in_a_place_that_no_table_covers_stops_the_prompt(run, text):
    gate(run, "yes")
    assert run.call()[0] == 0
    add(run, text)
    assert "G1" in empty(run, "approval") or "User-Action Gate" in empty(run, "approval")


# ---------------------------------------------------------------- the questions

def test_each_question_stands_with_its_answer_in_the_prompt(run):
    gate(run, POINTER, effects=[SCALE], rows=questions("yes", "yes, at most 9 USD"))
    text = run.prompt()
    assert '- question "Question 1?": "yes"\n- question "Question 2?": "yes, at most 9 USD"\n- step 1' in text


@pytest.mark.parametrize("answers", [("yes", "no"), ("no", "yes"), ("yes", "do not launch today"), ("yes", "5 USD"), ("yes", "2 launches"), ("yes", "DEFERRED"), ("yes", "")])
@pytest.mark.parametrize("answer", ["yes", POINTER])
def test_each_question_needs_an_approval_of_its_own(run, answer, answers):
    gate(run, answer, rows=questions(*answers))
    assert "G1" in empty(run, "approval")


@pytest.mark.parametrize(("answers", "opens"), [(("no", "yes"), True), (("yes", "no"), False), (("no answer", "yes"), True), (("yes", "DEFERRED"), False)])
def test_the_last_row_of_one_question_counts(run, answers, opens):
    rows = QUESTIONS + "".join(f"| G1 | Start the press? | {answer} | the user | 2030-01-1{k} | none given |\n" for k, answer in enumerate(answers))
    gate(run, POINTER, rows=rows)
    assert run.call()[0] == (0 if opens else 1)


def test_a_question_row_without_its_question_stops_the_prompt(run):
    gate(run, POINTER, rows=questions("yes").replace("Question 1?", ""))
    assert "no question" in empty(run, "approval")


@pytest.mark.parametrize(("reason", "opens"), [("", True), ("-", True), ("none given", True), ("None given", True), ("at most 5 USD", True), ("yes, 9 USD", True), ("at most 4 USD", False),
                                               ("only on Friday, and at most 2 USD", False), ("the budget is fine", False), ("no", False)])
def test_the_rationale_is_read_as_the_answer_is(run, reason, opens):
    gate(run, POINTER, rows=questions("yes", reason=reason))
    assert run.call()[0] == (0 if opens else 1)
    if "USD" in reason and opens:
        assert reason in line_of(run.prompt(), "- question")


# ---------------------------------------------------------------- the caps

@pytest.mark.parametrize("caps", ["-", "", "withdrawn", "on hold", "as asked", "5 USD", "1 launch only", f"{entry(PRESS)}; withdrawn", entry({**PRESS, "target": "another press"}), entry({**PRESS, "step": 2}),
                                  entry(PRESS, SECOND), entry({**PRESS, "kind": "live"}), entry(PRESS).replace("USD", "EUR"), f"{FIRST} step 1, paid, the press service [check WORD]: no cost"])
def test_a_cell_that_does_not_name_the_step_gives_the_text_to_write(run, caps):
    gate(run, "yes", caps)
    line = empty(run, "approval")
    assert "Approved Caps" in line and (f"`{words(run, entry(PRESS))}`" in line or "no cost" in caps)
    run.recovery.write_text(run.recovery.read_text(encoding="utf-8").replace(f"| yes | {words(run, caps)} |", f"| yes | {words(run, entry(PRESS))} |"), encoding="utf-8")
    assert run.call()[0] == 0


@pytest.mark.parametrize("change", [{"cost_total": "500 USD"}, {"cost_per_launch": "4 USD"}, {"target": "another press"}, {"step": 2}])
def test_a_field_that_changed_behind_the_answer_needs_a_new_one(run, change):
    gate(run, "yes")
    assert run.call()[0] == 0
    gate(run, effect=change)
    assert "ask the user again" in empty(run, "approval").lower()


def test_a_cost_below_the_approved_one_stays_approved(run):
    gate(run, "yes")
    gate(run, effect={"cost_per_launch": "1 USD", "cost_total": "2.5 USD"})
    assert "at most 1 USD per launch and 2.5 USD in total" in run.prompt()


@pytest.mark.parametrize(("answer", "opens"), [
    ("yes, at most 5 USD", True), ("yes, 3 USD per launch and 5 USD in total", True), ("yes, 4.99 USD", False), ("yes, 2 USD per launch", False), ("yes, 0 USD", False), (f"{POINTER}, 4 USD", False)])
def test_a_cap_of_the_user_below_the_typed_cost_stops_the_prompt(run, answer, opens):
    gate(run, answer, rows=questions("yes"))
    assert run.call()[0] == (0 if opens else 1)
    if not opens:
        assert "Type " in empty(run, "approval") and "ask the user again" in empty(run, "approval")


@pytest.mark.parametrize(("answer", "opens"), [("yes, at most 6 USD in total", False), ("yes, at most 10 USD in total", True), ("yes", True)])
def test_the_cap_holds_for_all_tasks_behind_the_gate(run, answer, opens):
    other = {**PRESS, "target": "the _ scale"}  # the entry shows `_` for the bar
    run.set(2, effects=[{**other, "target": "the | scale"}])
    gate(run, answer, f"{entry(PRESS)}; {entry(other, SECOND)}")
    for task in (None, run.plan / INDEX):
        assert run.call(task=task)[0] == (0 if opens else 1)
    if opens:
        run.set(2, effects=[{**other, "target": "the | scale", "cost_total": "6 USD"}])
        assert "all tasks behind the gate G1 cost up to 11 USD" in empty(run, "approval")


def test_two_effects_of_one_task_and_their_sum(run):
    gate(run, "yes", effects=[SCALE])
    text = run.prompt()
    assert "- step 2, live, the scale: at most 1 USD per launch and 4 USD in total\n- together at most 9 USD\n" in text


def test_one_credit_and_five_credits_have_one_sum(run):
    credits = {"cost_expected": "5 credits", "cost_per_launch": "5 credits", "cost_total": "5 credits"}
    gate(run, "yes, 6 credits", effect={key: "1 credit" for key in credits}, effects=[{**SCALE, **credits}])
    assert "- together at most 6 credits\n" in run.prompt()


def test_an_effect_without_a_cost_is_named_too(run):
    page = {"step": 2, "kind": "outside write", "target": "https://orchard.example/page", "approval": "G1", "cost_expected": "none"}
    gate(run, "yes", effects=[page])
    assert "- step 2, outside write, https://orchard.example/page: no cost\n" in run.prompt()
    gate(run, effects=[{**page, "target": "https://orchard.example/other"}])
    assert "orchard.example/page" in empty(run, "approval")


# ---------------------------------------------------------------- the other ways to a paid step

@pytest.mark.parametrize("effect", [{**PRESS, "approval": None}, {"step": 1, "kind": "run once", "target": "the press"}, {"step": 1, "kind": "hook", "target": "a.json", "cost_expected": "1 USD"}])
def test_a_paid_effect_without_a_gate_stops_the_prompt(run, effect):
    run.set(effects=[effect])
    assert "names no gate" in empty(run, "approval")
    run.set(effects=[{"step": 1, "kind": "hook", "target": "a.json"}])
    assert run.call()[0] == 0


def test_a_task_that_a_person_runs_waits_for_its_gate(run):
    run.set(runs_in="main session: step 1 needs a tool of the terminal")
    gate(run, "yes", status="REJECTED")
    assert "REJECTED" in empty(run, "approval")
    run.recovery.write_text(run.recovery.read_text(encoding="utf-8").replace("REJECTED", "RATIFIED"), encoding="utf-8")
    text = run.prompt()
    assert "main session: step 1" in text and "Approval G1:" in text and "at most 3 USD per launch" in text


def test_a_skeleton_without_the_slot_shows_the_approval(run):
    path = run.plan / ORCHESTRATION
    path.write_text("\n".join(line for line in path.read_text(encoding="utf-8").split("\n") if "{prompt:approval}" not in line), encoding="utf-8")
    before = run.prompt()
    gate(run, "yes", status="REJECTED")
    assert "Approval" not in before and "REJECTED" in empty(run, "approval")
    run.recovery.write_text(run.recovery.read_text(encoding="utf-8").replace("REJECTED", "RATIFIED"), encoding="utf-8")
    text = run.prompt()
    assert text.count("Approval G1:") == 1 and text.index("Approval G1:") < text.index("\n## ")


def test_a_skeleton_without_a_section_and_without_the_slot_gives_no_prompt(run):
    path = run.plan / ORCHESTRATION
    head, mark, rest = path.read_text(encoding="utf-8").partition("## Spawn-Prompt Skeleton")
    path.write_text(f"{head}{mark}\n\n```\nExecute {{prompt:task_id}}.\n```\n\n## Next\n", encoding="utf-8")
    code, _out, err = run.call()
    assert rest and code == 2 and "no place for an approval" in err


def test_the_recovery_file_of_another_session_is_refused(run):
    gate(run, "yes")
    text, own = run.recovery.read_text(encoding="utf-8"), run.recovery
    other = own.parent.parent / "elsewhere" / own.name
    other.parent.mkdir()
    for path in (other, own.with_name("QZX-S01-02-Recovery.md")):
        path.write_text(text, encoding="utf-8")
        run.recovery = path
        code, _out, err = run.call()
        assert code == 1 and "--recovery" in err and own.name in err


# ---------------------------------------------------------------- a measured target

HOST = {"id": "host", "kind": "measured", "command": "cat docs/host.txt", "on_drift": "stop"}
MEASURED = {"target": "{fact:host}; none: stop"}


def record_host(run, value):
    run.record(f"- CENSUS `host` = {value} (scaffold x; docs/host.txt at abc; 2030-01-15)")


def test_a_new_value_of_a_measured_target_needs_a_new_approval(run):
    run.edit(lambda data: data["plan"].setdefault("facts", []).append(HOST))
    record_host(run, "north press")
    gate(run, "yes", entry({**PRESS, "target": "north press; none: stop"}), effect=MEASURED)
    assert "- step 1, paid, north press; none: stop: at most 3 USD per launch" in run.prompt()
    text = run.recovery.read_text(encoding="utf-8")
    run.recovery.write_text(text.replace("`host` = north press", "`host` = south press"), encoding="utf-8")
    line = empty(run, "approval")
    assert "north press" in line and re.search(r"step 1, paid, south press; none: stop \[check [0-9a-f]{6}\]: 3 USD per launch", line)


@pytest.mark.parametrize("value", [None, "(scaffold x; pending)"])
def test_a_target_whose_value_nobody_recorded_stops_the_prompt(run, value):
    run.edit(lambda data: data["plan"].setdefault("facts", []).append(HOST))
    if value:
        run.record(f"- CENSUS `host` = {value}")
    gate(run, "yes", entry({**PRESS, "target": "{census:host}; none: stop"}), effect=MEASURED)
    assert "fact host" in empty(run, "approval")
    assert run.call("--dry-run")[0] == 0


@pytest.mark.parametrize("fact", [{"made_by": f"{FIRST} step 1"}, {"kind": "text", "value": "the press of {fact:host}", "from": "assumption"}])
def test_a_target_behind_another_fact_or_made_by_the_task_itself_is_measured_too(run, fact):
    run.edit(lambda data: data["plan"].setdefault("facts", []).extend([HOST, {"id": "own", "kind": "handoff", **fact}]))
    gate(run, "yes", effect={"target": "{fact:own}"})
    assert "which the target of step 1" in empty(run, "approval")
    record_host(run, "north")
    run.record("- CENSUS `own` = the press of north (scaffold x; x at abc; 2030-01-15)")
    assert "step 1, paid, the press of north [check " in empty(run, "approval")


def test_a_slot_that_only_the_run_fills_is_no_target(run):
    gate(run, "yes", effect={"target": "{run:host}"})
    assert "nobody knows the target" in empty(run, "approval")


def test_a_recorded_value_of_a_claim(run):
    run.set(claims=[{"statement": "The host.", "command": "cat docs/host.txt", "value": "north", "on_drift": "stop"}])
    run.set(2, claims=[{"statement": "The host.", "command": "cat docs/host.txt", "value": "north", "on_drift": "stop"}])
    run.record("- CENSUS `K1` = west (scaffold x; x at abc; 2030-01-15)")
    gate(run, effect={"target": "{claim:K1}"})
    gate(run, "yes", effect={"target": "{claim:K1}"})
    assert "claim K1" in empty(run, "approval")
    run.recovery.write_text(run.recovery.read_text(encoding="utf-8").partition("\n## User-Action Gate")[0], encoding="utf-8")
    run.record("- CENSUS `K1` = east (scaffold x; row `S01-01-01 K1` at abc; 2030-01-15)")
    gate(run, "yes", entry({**PRESS, "target": "east"}), effect={"target": "{claim:K1}"})
    assert "step 1, paid, east: at most" in run.prompt()


# ---------------------------------------------------------------- the persons

@pytest.mark.parametrize("person", ["Rowan", "Ana-Mar\u00eda O'Neil", "Rowan withdrew this yesterday", "nobody", "Claude", "the agent", "a user", "the user, for now", "not the user", "n/a", "", "-", "{run:gate_answerer}"])
def test_only_the_user_answers(run, person):
    gate(run, POINTER, rows=questions("yes").replace("the user", person))
    line = empty(run, "approval")
    assert f"holds `{person}`" in line
    text = run.recovery.read_text(encoding="utf-8")
    run.recovery.write_text(text.replace(f"| {person} | 2030-01-15 | none given", f"| {written(line, 'gave this answer, write')} | 2030-01-15 | none given"), encoding="utf-8")
    assert '- question "Question 1?": "yes"' in run.prompt()


# ---------------------------------------------------------------- the words of the messages in the rendered template

@pytest.fixture(scope="session", name="rendered")
def rendered_fixture(tmp_path_factory):
    """A project whose Recovery file holds the section of the gate as the build writes it."""
    outcomes = [{"value": "yes", "allows": "yes", "then": "this task starts"}, {"value": "no", "allows": "no", "then": "stop, and ask the user"}]
    return build(tmp_path_factory.mktemp("gate"), lambda plan: plan.spec["sprints"][0]["sessions"][0].update(gates=[{"id": "G1", "before": FIRST, "hands": "The plan", "outcomes": outcomes}])).root


def written(message, start):
    """The words that a message gives in backticks behind `start`, byte for byte. A target can hold a backtick itself, and no sample here does."""
    return message.partition(f"{start} `")[2].partition("`")[0]


FREE = {"step": 1, "kind": "outside write", "target": "https://orchard.example/a|b", "approval": "G1", "cost_expected": "none"}
MANY = [PRESS, {**SCALE, "cost_per_launch": "4 USD"}]


@pytest.mark.parametrize(("effects", "others"), [([PRESS], []), ([FREE], []), ([{**PRESS, **MEASURED}], []), ([PRESS], [{**PRESS, "target": "the scale"}]), (MANY, [{**PRESS, **MEASURED}])])
def test_the_words_of_the_messages_open_the_rendered_gate(rendered, tmp_path, capsys, monkeypatch, effects, others):
    shutil.copytree(rendered, tmp_path / "orchard")
    run = Run(tmp_path / "orchard", capsys, monkeypatch)
    run.base(SHA)
    run.record("- CENSUS `row_size` = 30 (scaffold 40; the notes at abc; 2030-01-15)")
    run.edit(lambda data: data["plan"].setdefault("facts", []).append(HOST))
    record_host(run, "north press")
    run.set(effects=effects)
    run.set(2, effects=others)
    text = run.recovery.read_text(encoding="utf-8")
    row = "| G1 | OPEN | {run:gate_opened_date} | {run:gate_answer_summary} | - |"
    assert text.count(row) == 1 and run.call("--dry-run")[0] == 0 and "OPEN" in empty(run, "approval")
    shown = written(empty(run, "approval"), "the cell Approved Caps reads")

    def fill(answer, caps):
        run.recovery.write_text(text.replace(row, f"| G1 | RATIFIED | 2030-01-15 | {answer} | {caps} |"), encoding="utf-8")

    fill("go ahead", "-")
    answer = written(empty(run, "approval"), "with no other word:")
    fill(answer, "-")
    caps = written(empty(run, "approval"), "targets and costs, write")
    assert answer.startswith("yes") and caps.startswith(FIRST) and "census:" not in caps and caps == shown
    fill(answer, caps)
    assert "Approval G1:" in run.prompt()
    if others:
        assert "Approval G1:" in run.prompt(task=run.plan / INDEX)


# ---------------------------------------------------------------- the word of the check

ONE_RUN = {"command": "press --all", "times": 2, "minutes": 3, "expect": ["= 1"]}


def acting(run, **more):
    """An approved step whose typed fields hold each key that decides or explains something."""
    run.edit(lambda data: (data["session"]["tasks"][0]["steps"][0].update(text="Press the pages.", runs=[dict(ONE_RUN)], checks=["C1"], reads=[{"path": "docs/orchard-guide.md", "for": "the order"}],
                                                                          if_fails="Keep the pages", covers=["D1"]),
                           data["session"]["tasks"][0]["criteria"][0]["checks"][0].update(command="press --test", expect=["= 1"])))
    gate(run, "yes", effect={"before": ["review: the plan"], "undo": "`press --undo`", "log": "docs/log.md", **more})
    assert run.call()[0] == 0


def step_of(data):
    return data["session"]["tasks"][0]["steps"][0]


def effect_of(data):
    return data["session"]["tasks"][0]["effects"][0]


def check_of(data):
    return data["session"]["tasks"][0]["criteria"][0]["checks"][0]


@pytest.mark.parametrize("change", [
    lambda data: step_of(data)["runs"][0].update(command="press --all --twice"), lambda data: step_of(data)["runs"][0].update(times=9), lambda data: step_of(data)["runs"][0].update(minutes=4), lambda data: step_of(data)["runs"][0].update(tool="press 3"),
    lambda data: step_of(data)["runs"].append({"command": "press --more"}), lambda data: step_of(data).update(text="Press each page twice."), lambda data: step_of(data).update(retries=4), lambda data: step_of(data).update(if_fails="Press again"),
    lambda data: step_of(data)["reads"][0].update(path="docs/index-notes.md"), lambda data: step_of(data)["reads"][0].update(if_absent="Go on"), lambda data: effect_of(data).update(before=["review: nothing"]), lambda data: effect_of(data).update(log="docs/other.md"),
    lambda data: effect_of(data).update(control="`press --probe`"), lambda data: check_of(data).update(command="press --test --live"), lambda data: check_of(data).update(repeats=5), lambda data: data["session"]["tasks"][0].update(shell="zsh"),
    lambda data: data["session"]["tasks"][0]["criteria"][0].update(outcomes=[{"value": "no table", "then": "stop"}]), lambda data: data["session"]["tasks"][0]["steps"][1].update(text="Another step.")])
def test_an_approval_ends_when_a_field_of_the_task_changes(run, change):
    """The fields copy alone changes here. The prompt shows its commands and targets, so they count beside the text of the task file."""
    acting(run)
    run.edit(change)
    line = empty(run, "approval")
    assert "changed since this approval" in line and run.task.name in line
    caps = written(line, "targets and costs, write")
    run.recovery.write_text(re.sub(re.escape(FIRST) + r" step 1, paid[^|]*", f"{caps} ", run.recovery.read_text(encoding="utf-8")), encoding="utf-8")
    assert "EMPTY approval" not in run.call()[2]  # no program `press 3` stands on this machine


@pytest.mark.parametrize("change", [lambda data: effect_of(data).update(cost_expected="1 USD"), lambda data: effect_of(data).update(cost_total="4 USD"),
                                    lambda data: data["session"]["tasks"][0].update(answers=[{"ask": "who-reads", "about": "outputs[0]", "answer": "The owner"}])])
def test_a_lower_cost_and_an_answer_of_the_planner_keep_the_approval(run, change):
    acting(run)
    run.edit(change)
    assert run.call()[0] == 0


def test_an_entry_without_its_word_stops_the_prompt(run):
    gate(run, "yes", entry(PRESS).replace(" [check WORD]", ""))
    line = empty(run, "approval")
    assert "without its word" in line and run.task.name in line and f"`{words(run, entry(PRESS))}`" in line


def test_a_new_value_of_a_fact_in_the_command_ends_the_approval(run):
    run.edit(lambda data: data["plan"].setdefault("facts", []).append(HOST))
    record_host(run, "north")
    run.edit(lambda data: step_of(data).update(runs=[{"command": "press {fact:host}"}]))
    gate(run, "yes")
    assert run.call()[0] == 0
    run.recovery.write_text(run.recovery.read_text(encoding="utf-8").replace("`host` = north", "`host` = south"), encoding="utf-8")
    assert "changed since this approval" in empty(run, "approval")


def test_a_changed_step_of_another_task_ends_only_its_own_approval(run):
    run.set(2, effects=[PRESS])
    gate(run, "yes", f"{entry(PRESS)}; {entry(PRESS, SECOND)}")
    run.edit(lambda data: data["session"]["tasks"][1]["steps"][0].update(text="Another act."))
    assert run.call()[0] == 0
    assert "changed since this approval" in empty(run, "approval", task=run.plan / INDEX)


def test_the_example_row_of_a_rendered_plan_holds_only_slots(rendered, tmp_path, capsys, monkeypatch):
    shutil.copytree(rendered, tmp_path / "orchard")
    run = Run(tmp_path / "orchard", capsys, monkeypatch)
    text = run.recovery.read_text(encoding="utf-8")
    assert "| {run:gate_question_id} | {run:gate_question} | {run:gate_question_answer} | {run:gate_answerer} |" in text
    run.recovery.write_text(text.replace("{run:gate_question_answer}", "stop it"), encoding="utf-8")
    assert "stop it" in empty(run, "approval")


# ---------------------------------------------------------------- the word over the task file of a whole plan

OUTCOMES = [{"value": "yes", "allows": "yes", "then": "this task starts"}, {"value": "no", "allows": "no", "then": "stop, and ask the user"}]
PAGE = {**PRESS, "kind": "outside write", "target": "https://orchard.example/rows", "before": ["condition: `git diff --quiet` expect exit 0"], "undo": "`press --undo`", "log": "docs/parse-notes.md"}


def with_page(plan):
    """A gate, and a first task whose file prints an effect, a run, a check, a read and a criterion with each key that a person can type."""
    for session in plan.spec["sprints"][0]["sessions"]:
        session.update(mode="DELEGATED", mode_reason="The user wants runners")
    plan.spec["sprints"][0]["sessions"][0].update(gates=[{"id": "G1", "before": FIRST, "hands": "The plan", "outcomes": OUTCOMES}])
    task = plan.files["S01-01"]["tasks"][0]
    task.update(effects=[dict(PAGE)])
    task["outputs"][1]["holds"][0]["from"] = "step 1: docs/orchard-guide.md"
    task["steps"][0].update(if_fails="Stop", retries=0, runs=[{"command": "press --all", "minutes": 2, "times": 2, "expect": ["= 0"]}])
    task["steps"][0]["reads"][0].update(if_absent="Stop, and report it")
    task["criteria"][1].update(outcomes=[{"value": "a table", "then": "this task goes on"}, {"value": "no table", "then": "stop, and ask the user"}])


def built_with(folder, more=lambda plan: None):
    plan = Fields(folder, SimpleNamespace(readouterr=lambda: SimpleNamespace(out="")))
    with_page(plan)
    more(plan)
    plan.answer_all()
    plan.fill()
    plan.run("build")
    assert (plan.out / PARSE).is_file()
    return folder


@pytest.fixture(scope="module", name="whole")
def whole_fixture(tmp_path_factory):
    return built_with(tmp_path_factory.mktemp("word"))


@pytest.fixture(name="plan")
def plan_fixture(whole, tmp_path, capsys):
    return copied(whole, tmp_path, capsys)


@pytest.fixture(name="real")
def real_fixture(plan, capsys, monkeypatch):
    """The plan behind the yes of the user, with the text of the messages in the gate row."""
    run = Run(plan.root, capsys, monkeypatch)
    run.base(SHA)
    approve(run)
    return run


def approve(run):
    text = run.recovery.read_text(encoding="utf-8")
    row = next(line for line in text.split("\n") if line.startswith("| G1 |"))
    run.recovery.write_text(text.replace(row, "| G1 | OPEN | {run:gate_opened_date} | {run:gate_answer_summary} | - |"), encoding="utf-8")
    caps = written(empty(run, "approval"), "the cell Approved Caps reads")
    run.recovery.write_text(text.replace(row, f"| G1 | RATIFIED | 2030-01-15 | yes | {caps} |"), encoding="utf-8")
    assert "Approval G1:" in run.prompt()


def word(run):
    """The word of the first step, without the cost of a whole prompt."""
    call, _skeleton = spawn_prompt._call(SimpleNamespace(task=run.task, project_root=run.root, recovery=run.recovery, with_ids="none", dispatch=None, dry_run=True, lists=False))
    return spawn_approval._steps(call, "G1")[0].word


def text_of(run):
    """A function that gives what the word covers, for the task file as it stands. The patterns of the sizes come once, because only the fields change them."""
    call, _skeleton = spawn_prompt._call(SimpleNamespace(task=run.task, project_root=run.root, recovery=run.recovery, with_ids="none", dispatch=None, dry_run=True, lists=False))
    from plan_fields_command import size_forms
    sizes = size_forms(call.job.env.typed_plan, call.job.root)
    return lambda: spawn_approval._runner_text(call, call.job.typed, sizes)


def test_each_change_of_a_line_of_the_task_file_ends_the_approval(real):
    """Each line goes, gets a word at its end, gets one in front of its last sign, and changes place with the next one."""
    read, whole = text_of(real), real.task.read_text(encoding="utf-8").split("\n")
    before, kept, count = read(), [], 0
    for k, line in enumerate(whole):
        for changed in ([], [f"{line} twice"], [f"{line[:-3]} twice {line[-3:]}"], [whole[k + 1], line] if k + 1 < len(whole) else []):
            lines = [*whole[:k], *changed, *whole[k + max(len(changed), 1):]]
            if lines == whole:
                continue
            real.task.write_text("\n".join(lines), encoding="utf-8")
            count += 1
            kept += [(k, line, changed)] if read() == before else []
    assert kept == [] and len(whole) > 200 and count > 800
    real.task.write_text("\n".join(whole), encoding="utf-8")
    assert read() == before and real.call()[0] == 0


@pytest.mark.parametrize("change", [("Write the parser and its notes.", "Write the parser and press twice."), ("`press --all`", "`press --all --twice`"), ("in total 5 USD", "in total 500 USD"), ("- [ ] C1", "- [-] C1"),
                                    ("| READ | The row format", "| READ | Nothing"), ("total**", "total**, and press twice"), ("B/tok", "B/tok, and press twice"), ("Stop, and report it", "Go on")])
def test_a_hand_edit_of_the_task_file_ends_the_approval(real, change):
    text = real.task.read_text(encoding="utf-8")
    assert change[0] in text
    real.task.write_text(text.replace(*change, 1), encoding="utf-8")
    line = empty(real, "approval")
    assert "changed since this approval" in line and real.task.name in line
    approve(real)


def test_the_boxes_the_sizes_and_the_line_ends_keep_the_approval(real):
    before, guide = word(real), real.root / "docs" / "orchard-guide.md"
    assert real.task.read_text(encoding="utf-8").count("- [ ] ") >= 3
    for lines in (40, 4_500):  # both sizes move the lines of the part
        guide.write_text(f"Front.\n\n{guide.read_text(encoding='utf-8')}" + "More words of the guide.\n" * lines, encoding="utf-8")
        was = real.task.read_text(encoding="utf-8").replace("- [ ] ", "- [x] ", 1)
        real.task.write_text(was, encoding="utf-8")
        assert token_saver_writeback.write_estimates([real.task], real.plan, real.root)["written"]
        assert real.task.read_text(encoding="utf-8") != was and word(real) == before
    text = real.task.read_text(encoding="utf-8")
    row = next(line for line in text.split("\n") if line.startswith("| 1 | `docs/orchard-guide.md`"))
    for marks, keeps in ((PAGED, True), (PAGED.replace("offset`", "offset` and press twice"), False), (PAGED.replace("sonnet-tok", "sonnet-tok twice"), False), (PAGED.replace("sonnet-tok", "twice"), False)):
        real.task.write_text(text.replace(row, f"{row.removesuffix(' |')}{marks} |"), encoding="utf-8")  # as the render writes it for a file over a read limit
        assert (word(real) == before) == keeps, marks
    real.task.write_text(text, encoding="utf-8")
    real.task.write_bytes(real.task.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
    assert word(real) == before and real.call()[0] == 0


def test_an_absent_file_of_another_task_stops_only_its_own_prompt(run):
    run.set(2, effects=[PRESS])
    (run.plan / INDEX).unlink()
    gate(run, "yes", f"{entry(PRESS)}; {entry(PRESS, SECOND)}")
    assert run.call()[0] == 0 and run.call(task=run.plan / INDEX)[0] == 2


def test_fields_without_a_change_of_the_plan_keeps_the_approval(real, plan):
    files = real.task.read_bytes(), real.recovery.read_bytes()
    for _round in range(2):
        code, out = plan.fields("S01-01")
        assert code == 0, out
        assert (real.task.read_bytes(), real.recovery.read_bytes()) == files and real.call()[0] == 0
    plan.task["effects"][0].update(cost_total="4 USD")
    assert plan.fields("S01-01")[0] == 0 and "in total 4 USD" in real.task.read_text(encoding="utf-8")
    assert "at most 3 USD per launch and 4 USD in total" in real.prompt()


def test_each_field_that_the_task_file_prints_ends_the_approval(real, plan):
    """The fields command writes each change, and no change gives a word that another one gave."""
    task = plan.task
    step, effect, criterion = task["steps"][0], task["effects"][0], task["criteria"][1]
    changes = [(step, {"text": "Write the parser, and its notes."}), (step, {"if_fails": "Stop, and keep the page"}), (step, {"retries": 1}),
               (step["reads"][0], {"for": "The form of a row"}), (step["reads"][0], {"if_absent": "Stop, and ask the user"}), (step["reads"][0], {"use": "search"}),
               (step["runs"][0], {"command": "press --each"}), (step["runs"][0], {"times": 3}), (step["runs"][0], {"expect": ["exit 0"]}),
               (effect, {"target": "https://orchard.example/pages"}), (effect, {"undo": "`press --drop`"}), (effect, {"before": ["condition: `git diff --quiet HEAD` expect exit 0"]}), (effect, {"log": "src/orchard/parse.py"}),
               (criterion, {"text": "The notes explain the form of a row."}), (criterion["outcomes"][1], {"then": "stop, and report it"}), (criterion["outcomes"][0], {"value": "one table"}),
               (criterion["checks"][0], {"command": "grep -c '^## Row Format$' docs/parse-notes.md"})]
    seen = {word(real)}
    for row, change in changes:
        before = real.task.read_bytes()
        row.update(change)
        code, out = plan.fields("S01-01")
        assert code == 0, (change, [line for line in out.splitlines() if not line.startswith("NOTE")])
        assert real.task.read_bytes() != before, change
        now = word(real)
        assert now not in seen, change
        seen.add(now)
    assert len(seen) == len(changes) + 1
    assert "approval" in empty(real, "approval")


# ---------------------------------------------------------------- a fact with a command and a typed value

def test_the_approval_and_the_census_line_take_one_value(run):
    """A recorded value comes in front of a typed one, and the prompt shows the one that the user approved."""
    run.edit(lambda data: data["plan"].setdefault("facts", []).append({"id": "host", "kind": "measured", "command": "cat docs/host.txt", "value": "north press"}))
    gate(run, "yes", entry({**PRESS, "target": "north press"}), effect={"target": "{fact:host}"})
    text = run.prompt()
    assert "- step 1, paid, north press: " in text and "host=north press" in line_of(text, "Census:")
    record_host(run, "south press")
    line = empty(run, "approval")
    assert "step 1, paid, south press" in line
    gate(run, effect={"target": "{fact:host}"})
    run.recovery.write_text(re.sub(re.escape(FIRST) + r" step 1, paid[^|]*", f"{written(line, 'targets and costs, write')} ", run.recovery.read_text(encoding="utf-8")), encoding="utf-8")
    text = run.prompt()
    assert "- step 1, paid, south press: " in text and "host=south press" in line_of(text, "Census:")


def test_a_new_recorded_value_that_only_a_text_cites_ends_the_approval(run):
    run.fact(id="crates", kind="value", command="wc -l docs/orchard-guide.md")
    run.record("- CENSUS `crates` = 44 (scaffold 40; the guide at abc; 2030-01-15)")
    gate(run, "yes")
    assert run.call()[0] == 0
    run.recovery.write_text(run.recovery.read_text(encoding="utf-8").replace("`crates` = 44", "`crates` = 45"), encoding="utf-8")
    assert "changed since this approval" in empty(run, "approval")


# ---------------------------------------------------------------- each place of a no

ROWS = [*(f"| {name} | REJECTED | 2030-01-16 | no | - |" for name in ("G1", "`G1`", "**G1**", "g1", "G 1", "G-1", "Gate G1", "G1 (asked again)", "G1, round 2", "[G1](#g1)")),
        *(f"| G1 | {status} | 2030-01-16 | {answer} | - |" for status, answer in (("RATIFIED", "no"), ("RATIFIED", "not today"), ("RATIFIED", "pending"), ("RATIFIED", ""), ("OPEN", "yes"), ("DEFERRED", "yes"), ("withdrawn", "yes"),
                                                                                 ("RATIFIED", "yes, but not today"), ("", "yes"))),
        "| G1 | REJECTED |", "| REJECTED | G1 |", "| 2030-01-16 | G1 | no |", "| 2030-01-16 | 3 | DONE | The user took G1 back |", "| 2030-01-16 | 3 | GATE_PENDING | G1: the user said no |",
        "| 2030-01-16 | no | GATE_PENDING | G1 |", "| 2030-01-16 | 3 | GATE_PENDING: G1, and the user said no | - |", "| G1 | Start? | no | the user | 2030-01-16 | - |", "| G1 | Start? | yes | nobody | 2030-01-16 | - |",
        "G1 | REJECTED | 2030-01-16 | no | -", "G1 | no", "> | G1 | REJECTED | 2030-01-16 | no | - |", "- | G1 | REJECTED |", "| - | - | - | G1 is withdrawn | - |", "| x | no for G1 |", "| G1 | |",
        "| Gate | Result |\n|---|---|\n| G1 | REJECTED |", "| Gate | Answer |\n|---|---|\n| | no |", "| Flag | Text |\n|---|---|\n| F1 | The user said no to G1 |", f"{HEAD}| G1 | REJECTED | 2030-01-16 | no | - |",
        "## User-Action Gate (asked again)\n\nno", "### User-Action Gate\n\nno", "| 1 | G1 ParseRows | Sonnet | WITHDRAWN | 2030-01-16 | - | the user took the yes back |", "| 1 | G1 ParseRows | Sonnet | PENDING | - | - | - |"]
TEXTS = ["The user said no.", "no", "- not today", "> not today", "### Taken back", "```\nno\n```", "~~~\nno", "<!-- no -->", "not yet: <!--", "-->", "1. Wait", "**REJECTED**", "| no |", "| | | |"]


@pytest.mark.parametrize("name", ["ParseRows", "G1 ParseRows"])
def test_a_no_in_each_place_of_the_file_stops_the_prompt(real, monkeypatch, name):
    """Each row stands behind each line of the section, and behind each line of the rest. A text without the gate counts inside of the section alone.

    With the second name an older fields copy holds the id of the gate in the name of a task, so a row of the build names it too."""
    call, _skeleton = spawn_prompt._call(SimpleNamespace(task=real.task, project_root=real.root, recovery=real.recovery, with_ids="none", dispatch=None, dry_run=False, lists=False))
    steps = spawn_approval._steps(call, "G1")
    monkeypatch.setattr(spawn_approval, "_steps", lambda _call, _name: steps)
    call.rendered = spawn_approval._rendered(call).replace("| 1 | ParseRows", f"| 1 | {name}")
    call.recovered = call.recovered.replace("| 1 | ParseRows", f"| 1 | {name}")
    assert f"| 1 | {name}" in call.recovered and f"| 1 | {name}" in call.rendered
    gates = {"G1": call.job.env.typed_session["gates"][0]}
    lines, passed, count = call.recovered.split("\n"), [], 0
    start = next(k for k, line in enumerate(lines) if line.startswith("## User-Action Gate"))
    end = next((k for k in range(start + 1, len(lines)) if lines[k].startswith("## ")), len(lines))
    assert spawn_approval._one_gate(call, "G1", gates["G1"], gates) and start > 100 and len(ROWS) + len(TEXTS) >= 40
    for k in range(len(lines)):
        for words in (*ROWS, *(TEXTS if start <= k < end else ())):
            call.recovered = "\n".join([*lines[:k + 1], words, *lines[k + 1:]])
            count += 1
            try:
                spawn_approval._one_gate(call, "G1", gates["G1"], gates)
                passed.append((k, lines[k], words))
            except spawn_approval.EmptySlot:
                continue
    assert passed == [] and count > 5000


@pytest.mark.parametrize("row", ["| 2030-01-15 | 3 | GATE_PENDING: G1 | - |", "| 2030-01-15 | 3 | GATE_PENDING | G1 |", "| 2030-01-15 10:00 | - | `GATE_PENDING: G1` | |", "| 2030-01-15 | 3 | GATE_PENDING | user-gate-G1 |",
                                 "| 2030-01-15 | 3 | GATE_PENDING | the gate waits |", "| 2030-01-15 | 3 | DONE | G10 and G1b |"])
def test_the_row_that_the_run_logs_in_front_of_the_question_stops_nothing(real, row):
    text = real.recovery.read_text(encoding="utf-8")
    real.recovery.write_text(text.replace("\n\n---\n\n## Task List Map", f"\n{row}\n\n---\n\n## Task List Map"), encoding="utf-8")
    assert row in real.recovery.read_text(encoding="utf-8") and real.call()[0] == 0


def test_a_row_elsewhere_has_a_way_out(real):
    text = real.recovery.read_text(encoding="utf-8")
    add(real, "\n## Notes\n\n| Date | Word |\n|---|---|\n| 2030-01-16 | G1 is answered |\n")
    line = empty(real, "approval")
    assert "G1 is answered" in line and "take the id G1" in line
    real.recovery.write_text(f"{text}\n## Notes\n\n| Date | Word |\n|---|---|\n| 2030-01-16 | the gate is answered |\n", encoding="utf-8")
    assert real.call()[0] == 0


# ---------------------------------------------------------------- a hostile text and its way through the table

HOSTILE = ["|", "a|b|c", "\\|", "\\", "`", "``", "`x`", "<!--", "-->", "<!-- x -->", "<b>", "*", "**x**", "_", "__x__", "~~x~~", "[x](y)", "[check 4f2a9c]", "[check 4f2a9c]: no cost", "{{x}}", "; ", ": no cost", ", at most 9 USD", "---",
           "#", ">", "\"", "'", "\"x\"", "&#124;", "$", "\u20ac", "%", "\t", "\n", "\r\n", "\u2028", "\u200b", "\u00a0", "\u00e9", "\u0301", "\U0001f34e", "\ue000", "no", "pending", "withdrawn", "G1", "REJECTED", "no cost", "yes", "."]


def pasted(run):
    """The prompt behind the texts of the two messages, each one in its cell byte for byte."""
    call, _skeleton = spawn_prompt._call(SimpleNamespace(task=run.task, project_root=run.root, recovery=run.recovery, with_ids="none", dispatch=None, dry_run=False, lists=False))
    front = call.recovered

    def told(answer, caps):
        call.recovered = f"{front}\n## User-Action Gate\n\n{HEAD}| G1 | RATIFIED | 2030-01-15 | {answer} | {caps} |\n"
        try:
            return spawn_approval.approval(call)
        except spawn_approval.EmptySlot as exc:
            return str(exc)
    answer = written(told("go ahead and see", "-"), "with no other word:")
    caps = written(told(answer, "-"), "targets and costs, write")
    return told(answer, caps)


@pytest.mark.parametrize("words", HOSTILE)
def test_a_hostile_text_comes_back_through_the_table(run, words):
    for place in ("target", "command", "outcome"):
        text = f"press {words} on" if place != "outcome" else f"yes {words} on"
        gate(run, effect={"target": text} if place == "target" else None)
        run.edit(lambda data, place=place, text=text: (step_of(data).update(runs=[{"command": text if place == "command" else "press"}]),
                                                       data["session"]["gates"][0]["outcomes"][0].update(value=text if place == "outcome" else "yes")))
        out = pasted(run)
        assert out.startswith("Approval G1: the user answered ") and "- step 1, paid, press" in out.replace("the press service", "press"), (place, out)
    for text in (words + " yes", "yes " + words):  # at the two ends, where a reader strips signs
        run.edit(lambda data, text=text: data["session"]["gates"][0]["outcomes"][0].update(value=text))
        assert pasted(run).startswith("Approval G1: the user answered "), text


def test_two_texts_that_look_equal_in_the_table_are_two_approvals(run):
    gate(run, effect={"target": "press a|b"})
    run.edit(lambda data: data["session"]["tasks"][0]["effects"].append({**PRESS, "target": "press a`b"}))
    steps = pasted(run)
    assert "- step 1, paid, press a|b: " in steps and "- step 1, paid, press a`b: " in steps
    gate(run, "yes", entry({**PRESS, "target": "press a_b"}), effect={"target": "press a|b"})
    assert run.call()[0] == 0
    run.edit(lambda data: effect_of(data).update(target="press a`b"))
    assert "changed since this approval" in empty(run, "approval")


@pytest.mark.parametrize(("yes", "no"), [("yes | all", "yes ` all"), ("pending", "no"), ("**", "no"), ("see the question rows below", "no")])
def test_an_outcome_that_no_cell_can_tell_apart_is_refused(run, yes, no):
    gate(run, "yes")
    run.edit(lambda data: data["session"]["gates"][0].update(outcomes=[{"value": yes, "allows": "yes"}, {"value": no, "allows": "no"}]))
    line = empty(run, "approval")
    assert f"`{yes}`" in line and "Type other words" in line


# ---------------------------------------------------------------- a whole run

def grow(run):
    """Other files of the project grow, and a new one comes, as in the work of another task or of another person."""
    for folder, ending in (("docs", ".md"), ("src/orchard", ".py"), ("tests", ".py")):
        for path in sorted((run.root / folder).glob(f"*{ending}")):
            path.write_text(path.read_text(encoding="utf-8") + "A much longer line of some words, which stands at the end of the file and moves each mean.\n" * 60, encoding="utf-8")
        (run.root / ("tests" if ending == ".py" else folder) / f"more{ending}").write_text("x = 1\n" * 20, encoding="utf-8")


def swap(run, *pairs):
    """Each place of the Recovery file takes what the run handler writes there."""
    text = run.recovery.read_text(encoding="utf-8")
    for old, new in pairs:
        assert text.count(old) >= 1, old
        text = text.replace(old, new, 1)
    run.recovery.write_text(text, encoding="utf-8")


def with_two_pages(plan):
    """The second task has a paid step behind the same gate."""
    plan.index["effects"] = [{**PAGE, "target": "https://orchard.example/index", "log": "docs/index-notes.md"}]
    plan.index["outputs"][0]["holds"][0]["from"] = "step 1: docs/index-notes.md"
    plan.index["steps"][0].update(if_fails="Stop", runs=[{"command": "press --index", "expect": ["= 0"]}])


@pytest.fixture(scope="module", name="two")
def two_fixture(tmp_path_factory):
    return built_with(tmp_path_factory.mktemp("two"), with_two_pages)


def walk(run, plan, gate, done):
    """A normal run from the gate to the close, step by step as the run handler does it. Behind each step `done` asks for the prompts."""
    tasks = [run.task, run.plan / INDEX]
    log = "| - | CREATED | Recovery file initialized |"
    swap(run, ("**Orchestrator:** -", "**Orchestrator:** 2030-01-15T08:00 (last write 2030-01-15T08:00)"))
    run.base(SHA)
    run.record("- CENSUS `row_size` = 30 (scaffold 40; the notes at abc; 2030-01-15)")

    def logged(step, status, notes):
        text = run.recovery.read_text(encoding="utf-8").split("\n")
        at = next(k for k, line in enumerate(text) if log in line) + 1
        while text[at].startswith("|"):
            at += 1
        run.recovery.write_text("\n".join([*text[:at], f"| 2030-01-15 | {step} | {status} | {notes} |", *text[at:]]), encoding="utf-8")
    logged("-", "FLAGS", "flag preflight \u2014 1 flags routed to tasks 01, 02")
    logged(1, f"GATE_PENDING: {gate}", "-")
    swap(run, ("{run:gate_opened_date}", "2030-01-15"))
    caps = written(empty(run, "approval"), "the cell Approved Caps reads")
    swap(run, (f"| {gate} | OPEN | 2030-01-15 | {{run:gate_answer_summary}} | - |", f"| {gate} | RATIFIED | 2030-01-15 | {POINTER} | {caps} |"),
         ("| {run:gate_question_id} | {run:gate_question} | {run:gate_question_answer} | {run:gate_answerer} | {run:gate_answered_date} | {run:gate_reason} |",
          f"| {gate} | May the page be written? | yes | the user | 2030-01-15 | none given |"))
    done("the answer")
    for number, name in ((1, "ParseRows"), (2, "IndexRows")):
        row = next(line for line in run.recovery.read_text(encoding="utf-8").split("\n") if line.startswith(f"| {number} | ") and "| PENDING |" in line)
        swap(run, ("**Session Status:** NOT_STARTED", "**Session Status:** IN_PROGRESS")) if number == 1 else None
        swap(run, (row, row.replace("PENDING", "IN_PROGRESS")))
        logged(number, "IN_PROGRESS", f"task {number:02d} {name} starts, runner a1b2, original dispatch; the remaining steps are 1 and 2")
        done(f"the start of task {number}")
        if number == 1:
            (run.root / "src/orchard/parse.py").write_text("def parse_rows(text):\n    return [line.split('|') for line in text.splitlines()]\n" * 20, encoding="utf-8")
            (run.root / "docs/parse-notes.md").write_text("# Notes\n\n## Row Format\n\nThree cells.\n", encoding="utf-8")
        else:
            (run.root / "docs/index-notes.md").write_text((run.root / "docs/index-notes.md").read_text(encoding="utf-8") + "\n## Key Order\n\nKeys keep the file order.\n", encoding="utf-8")
        done(f"the files of task {number}")
        file = tasks[number - 1]
        file.write_text(file.read_text(encoding="utf-8").replace("- [ ] ", "- [x] "), encoding="utf-8")
        done(f"the boxes of task {number}")
        swap(run, (row.replace("PENDING", "IN_PROGRESS"), row.replace("PENDING | - | - | - |", "COMPLETE | 2030-01-15 09:00 | a1b2c3 | 61K |")))
        swap(run, ("*Populated as steps complete*", f"- {name}: the page holds 12 rows\n\n*Populated as steps complete*"))
        logged(number, "COMPLETE", f"task {number:02d} {name} done, runner a1b2, original dispatch; the step cost 2 USD")
        done(f"the step row of task {number}")
        grow(run)
        code, out = plan.fields("S01-01")
        assert code == 0, [line for line in out.splitlines() if not line.startswith("NOTE")]
        done(f"the fields command behind task {number}")
        token_saver_writeback.write_estimates(tasks, run.plan, run.root)
        done(f"the write-back behind task {number}")
    swap(run, ("| the repository of this plan | - | not pushed | - |", "| the repository of this plan | 0a1b2c3 | not pushed | 2030-01-15 10:00 |"))
    logged("4.5", "COMPLETE", "commit 0a1b2c3 holds the output of each task")
    done("the commit")
    swap(run, ("0a1b2c3 | not pushed |", "0a1b2c3 | pushed |"))
    logged("4.5", "COMPLETE", "push of commit 0a1b2c3")
    swap(run, ("**Session Status:** IN_PROGRESS", "**Session Status:** COMPLETE"))
    done("the close")


def test_a_normal_run_keeps_the_approval_from_the_answer_to_the_close(two, tmp_path, capsys, monkeypatch):
    plan = copied(two, tmp_path, capsys)
    asked = Run(plan.root, capsys, monkeypatch)
    steps = []

    def done(step):
        steps.append(step)
        for task in (asked.task, asked.plan / INDEX):
            code, _out, err = asked.call(task=task)
            assert code == 0, (step, task.name, err)
    walk(asked, plan, "G1", done)
    assert len(steps) == 15
