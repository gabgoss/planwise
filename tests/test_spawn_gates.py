"""Tests for the slot `approval` of scripts/spawn_clauses.py, and for `amounts` and `taken_back` of scripts/spawn_slots.py: the answers of the user to a gate, and the caps."""

import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent / "plugins" / "planwise"
sys.path.insert(0, str(ROOT / "scripts"))

from test_render_rows import INDEX
from test_spawn_clauses import empty
from test_spawn_prompt import (  # noqa: F401  -- pytest takes the fixtures `built` and `run` from here
    FIRST,
    built_fixture,
    line_of,
    run_fixture,
)

# ---------------------------------------------------------------- the gate

def gate(run, answer=None, caps="-", status="RATIFIED", effect=None, **more):
    """A gate before the first task with a paid effect, and its row in the Recovery file."""
    effect = {"step": 1, "kind": "paid", "target": "the press service", "approval": "G1", "cost_expected": "2 USD", "cost_per_launch": "3 USD", "cost_total": "5 USD", **(effect or {})}
    outcomes = [{"value": "yes", "allows": "yes", "then": "The press run starts"}, {"value": "no", "allows": "no", "then": "The task stays closed"}]
    run.edit(lambda data: (data["session"].update(gates=[{"id": "G1", "before": FIRST, "hands": "The plan", "outcomes": outcomes}]),
                           data["session"]["tasks"][0].update(effects=[effect, *more.get("effects", [])])))
    if answer is not None:
        text = run.recovery.read_text(encoding="utf-8")
        table = f"\n## User-Action Gate\n\n| Gate | Status | Date Asked | Answer | Approved Caps |\n|---|---|---|---|---|\n| G1 | {status} | 2030-01-15 | {answer} | {caps} |\n"
        run.recovery.write_text(text + table + more.get("rows", ""), encoding="utf-8")


def test_the_answer_its_consequence_and_the_caps(run):
    gate(run, "yes, go ahead")
    text = run.prompt()
    line = line_of(text, "Approval G1:")
    assert "yes, go ahead" in line and "The press run starts" in line and "The task stays closed" not in text
    assert "at most 3 USD per launch and 5 USD in total" in text and "the press service" in text


@pytest.mark.parametrize(("caps", "shown"), [
    ("4 USD", "3 USD per launch and 4 USD in total"), ("9 USD", "3 USD per launch and 5 USD in total"), ("1 USD per launch, 9 USD in total", "1 USD per launch and 5 USD in total"),
    ("$2.50", "2.50 USD per launch and 2.50 USD in total"), ("per launch 2 USD; total 1,000 USD", "2 USD per launch and 5 USD in total"), ("as asked", "3 USD per launch and 5 USD in total"),
    ("0 USD", "0 USD per launch and 0 USD in total")])
def test_the_lower_cap_wins(run, caps, shown):
    gate(run, "yes", caps)
    assert f"at most {shown}" in run.prompt()


def test_a_cap_in_the_answer_counts(run):
    gate(run, "see the question rows below", rows="\n| Gate | Question | Answer | Answered By | Date | Rationale |\n|---|---|---|---|---|---|\n"
                                                  "| G1 | Start? | yes, up to 2 USD | Rowan | 2030-01-15 | none given |\n")
    text = run.prompt()
    assert "yes, up to 2 USD" in text and "at most 2 USD per launch and 2 USD in total" in text


TEN = {"cost_per_launch": "10 USD", "cost_total": "10 USD"}
QUESTIONS = "\n| Gate | Question | Answer | Answered By | Date | Rationale |\n|---|---|---|---|---|---|\n"


def questions(*answers):
    return QUESTIONS + "".join(f"| G1 | Question {k}? | {answer} | Rowan | 2030-01-15 | none given |\n" for k, answer in enumerate(answers, 1))


@pytest.mark.parametrize(("answer", "one", "whole"), [
    ("yes, but USD 3 at most", "3", "3"), ("yes, max 5 dollars", "5", "5"), ("yes, max USD3", "3", "3"), ("yes, $3", "3", "3"), ("yes, US$ 3.50", "3.50", "3.50"), ("yes, 3$", "3", "3"),
    ("yes, 4 US dollars", "4", "4"), ("yes, usd: 4", "4", "4"), ("yes, $.50", "0.50", "0.50"), ("yes, one launch of 1 dollar", "1", "1"), ("yes, 4-USD cap", "4", "4"),
    ("yes, 1 USD per launch and USD 4 in total", "1", "4"), ("yes, per launch at most $2", "2", "10"), ("yes, 2 USD per launch or 4 USD", "2", "4"), ("yes, 2 launches up to 5 USD", "5", "5"),
    ("yes, 2 USD per launch and in total", "2", "2"), ("yes, up to 1,000 USD", "10", "10"), ("yes, 3 U.S. dollars", "3", "3"),
    ("yes, 1 USD per launch and in total 4 USD", "1", "4"), ("yes, 3 USD per launch and total 12 USD", "3", "10"), ("yes, 2 USD per launch and in total: at most $5", "2", "5"),
    ("yes, 1 USD per run", "1", "10"), ("yes, 2 USD each", "2", "10"), ("yes, $2 per call, 6 USD in total", "2", "6"), ("yes, per attempt 2 USD", "2", "10"), ("yes, 2 USD each run and in total", "2", "2"),
    ("yes, 3 USD each and 9 USD in total", "3", "9"), ("yes, 3 USD each but 9 USD in total", "3", "9"), ("yes, one try", "10", "10"), ("yes, 1 try only", "10", "10"), ("yes, try 3 USD", "3", "3"), ("yes, 2 launches of 3 USD each", "3", "10"),
    ("yes, with v2 USD 3", "3", "3"), ("yes, see docs/plan-2.md USD 3", "3", "3")])
def test_each_form_of_a_lower_cap_counts(run, answer, one, whole):
    gate(run, answer, effect=TEN)
    assert f"at most {one} USD per launch and {whole} USD in total" in run.prompt()


@pytest.mark.parametrize(("unit", "answer", "cap"), [("EUR", "yes, 3 euros", "3"), ("EUR", "yes, \u20ac3", "3"), ("$", "yes, USD 3", "3"), ("GBP", "yes, at most 3 pounds", "3"), ("credits", "yes, credits 4", "4"),
                                                     ("credits", "yes, 1 credit", "1")])
def test_the_usual_words_of_the_typed_unit(run, unit, answer, cap):
    gate(run, answer, effect={"cost_expected": f"1 {unit}", "cost_per_launch": f"10 {unit}", "cost_total": f"10 {unit}"})
    assert f"at most {cap} {unit} per launch and {cap} {unit} in total" in run.prompt()


@pytest.mark.parametrize("answer", [
    "yes, max 5", "yes, 3 EUR", "yes, EUR3", "yes, CAD $3", "yes, $3 CAD", "yes, 3,50 USD", "yes, USD 3,50", "yes, 3 to 5 USD", "yes, 5k USD", "yes, 50 cents", "yes, 50% of the cap", "yes, max5", "yes, MAX5",
    "yes, five dollars", "yes, at most five", "yes, a dollar", "yes, 100 tokens", "yes, run 5", "yes, per launch 3", "yes, step 5 max", "yes, approx3USD", "yes, 2x", "yes, G1-5 USD", "yes, 2030",
    "yes, 5 may be enough", "yes, 3 TRY", "yes, 3 USD per day", "yes, $1 per 1000 rows", "yes, 2 USD/hour", "yes, 2 USD a week", "yes, per day 3 USD"])
def test_an_amount_that_nobody_can_compare_stops_the_prompt(run, answer):
    gate(run, answer, effect=TEN)
    line = empty(run, "approval")
    assert "G1" in line and "USD" in line and "Answer" in line


@pytest.mark.parametrize("answer", [
    "yes, from 2030-01-15 on", "yes, on 15 January 2030 at 14:30", "yes, January 15", "yes, with v2 of the press", "yes, version 3.1", "yes, press 2.1.0", "yes, as in S01-01-02 and QZX-S01-01-01",
    "yes, see AB-12 and #14", "yes, 2 launches", "yes, two launches", "yes, at most two launches", "yes, 1-2 paid launches", "yes, after step 3", "yes, steps 1, 2 and 3", "yes, within 30 minutes", "yes, the 2nd one",
    "yes, see docs/plan-2.md", "yes, the USD cap is fine"])
def test_a_number_that_is_no_amount_changes_no_cap(run, answer):
    gate(run, answer, effect=TEN)
    text = run.prompt()
    assert "at most 10 USD per launch and 10 USD in total" in text and answer in text


def test_a_number_in_the_words_of_a_typed_outcome_is_no_amount(run):
    gate(run, "yes, plan 7", effect=TEN)
    empty(run, "approval")
    run.edit(lambda data: data["session"]["gates"][0]["outcomes"].append({"value": "yes, plan 7", "allows": "yes", "then": "Plan 7 starts"}))
    assert "10 USD in total" in run.prompt()


@pytest.mark.parametrize("answers", [("yes", "do not launch today"), ("do not launch today", "yes"), ("yes", "2 launches, 3 USD"), ("yes", "3 USD, but not today"), ("yes", "2 launches")])
def test_an_answer_without_an_allowed_outcome_beside_a_yes_stops_the_prompt(run, answers):
    gate(run, "see the question rows below", effect=TEN, rows=questions(*answers))
    line = empty(run, "approval")
    assert "G1" in line and "do not launch" not in line


@pytest.mark.parametrize("answer", [
    "yes, but do not launch today", "yes, but don't start it", "yes, but don\u2019t start it", "yes, but wait for Rowan", "yes, on hold", "yes, but later", "yes, tomorrow", "yes. Stop, I changed my mind",
    "yes, no launch today", "yes, never mind", "yes, but cancel the second one", "yes, up to 3 USD, but not today", "yes, no more than 3 USD, but not now", "yes, next week", "yes, postponed", "yes, dont run it",
    "yes, the press cannot run", "Yes: NOT YET", "yes, but no need to run it now", "yes, stop before the launch", "yes, no changes until friday", "yes, stop when it rains", "yes, no rush", "yes, no more",
    "yes, no-go for today", "yes, but not-yet", "yes, not-now", "yes. Abort", "yes, nope", "yes, stop at once", "yes, today or later", "yes, no problem, but not today", "yes, no limit on waiting, so wait"])
def test_a_yes_that_its_own_words_take_back_stops_the_prompt(run, answer):
    gate(run, answer, effect=TEN)
    line = empty(run, "approval")
    assert "G1" in line and "Ask the user" in line


@pytest.mark.parametrize("rows", [("yes", "yes, but not today"), ("yes, but not today", "yes")])
def test_one_answer_of_several_that_takes_its_yes_back_stops_the_prompt(run, rows):
    gate(run, "see the question rows below", effect=TEN, rows=questions(*rows))
    assert "Ask the user" in empty(run, "approval")


@pytest.mark.parametrize(("first", "word"), [("RATIFIED | 2030-01-14 | no | -", "not allow"), ("OPEN | 2030-01-14 | - | -", "OPEN"), ("RATIFIED | 2030-01-14 | - | -", "answer")])
@pytest.mark.parametrize("is_first", [True, False])
def test_each_row_of_a_gate_counts(run, first, word, is_first):
    gate(run, "yes", effect=TEN)
    text, row = run.recovery.read_text(encoding="utf-8"), "| G1 | RATIFIED | 2030-01-15 | yes | - |\n"
    assert text.count(row) == 1
    run.recovery.write_text(text.replace(row, f"| G1 | {first} |\n{row}" if is_first else f"{row}| G1 | {first} |\n"), encoding="utf-8")
    assert word in empty(run, "approval")


def test_the_lowest_cap_of_the_rows_of_a_gate_wins(run):
    gate(run, "yes, max 2 USD", "5 USD", effect=TEN)
    text, row = run.recovery.read_text(encoding="utf-8"), "| G1 | RATIFIED | 2030-01-15 | yes, max 2 USD | 5 USD |\n"
    for caps, shown in (("9 USD", 2), ("1 USD", 1)):
        run.recovery.write_text(text.replace(row, f"{row}| G1 | RATIFIED | 2030-01-16 | yes | {caps} |\n"), encoding="utf-8")
        assert f"at most {shown} USD per launch and {shown} USD in total" in run.prompt()


@pytest.mark.parametrize("caps", ["1 launch only", "step 1 only", "3 USD, one launch"])
def test_the_words_of_the_cell_with_the_caps_reach_the_runner(run, caps):
    gate(run, "yes", caps, effect=TEN)
    assert caps in line_of(run.prompt(), "Approval G1:")


def test_the_words_of_a_pointer_reach_the_runner(run):
    gate(run, "see the question rows below, 1 launch only", effect=TEN, rows=questions("yes"))
    assert "1 launch only" in line_of(run.prompt(), "Approval G1:")


@pytest.mark.parametrize(("answer", "usd", "calls"), [("yes, 3 USD and 10 calls", 3, 10), ("yes, $3 per launch, 10 calls", 3, 10), ("yes", 10, 40), ("yes, 10 calls", 10, 10)])
def test_a_gate_with_two_units_takes_a_cap_for_each(run, answer, usd, calls):
    second = {"step": 2, "kind": "live", "target": "the scale", "approval": "G1", "cost_expected": "1 calls", "cost_per_launch": "40 calls", "cost_total": "40 calls"}
    gate(run, answer, effect=TEN, effects=[second])
    text = run.prompt()
    assert f"the press service: at most {usd} USD per launch" in text and f"the scale: at most {calls} calls per launch" in text


def test_a_cap_in_two_units_alone_beside_a_yes(run):
    second = {"step": 2, "kind": "live", "target": "the scale", "approval": "G1", "cost_expected": "1 calls", "cost_per_launch": "40 calls", "cost_total": "40 calls"}
    gate(run, "see the question rows below", effect=TEN, effects=[second], rows=questions("yes", "3 USD and 10 calls"))
    assert "at most 3 USD per launch" in run.prompt()


@pytest.mark.parametrize(("answers", "is_open"), [(("no", "yes"), True), (("yes", "no"), False), (("no answer", "yes"), True), (("yes", "DEFERRED"), False)])
def test_the_last_row_of_one_question_counts(run, answers, is_open):
    rows = QUESTIONS + "".join(f"| G1 | Start the press? | {answer} | Rowan | 2030-01-1{k} | none given |\n" for k, answer in enumerate(answers))
    gate(run, "see the question rows below", effect=TEN, rows=rows)
    assert run.call()[0] == (0 if is_open else 1)


def test_a_pointer_in_the_gate_row_that_takes_the_answer_back_stops_the_prompt(run):
    gate(run, "see the question rows below, but do not start today", effect=TEN, rows=questions("yes"))
    assert "Ask the user" in empty(run, "approval")


@pytest.mark.parametrize(("answer", "whole"), [
    ("yes, no more than 3 USD", "3"), ("yes, but not more than 3 USD", "3"), ("yes, but do not spend more than 3 USD", "3"), ("yes, don't exceed 3 USD", "3"), ("yes, never go above 3 USD", "3"),
    ("yes, stop at 3 USD", "3"), ("yes, stop at $3", "3"), ("yes, no problem, at most 3 USD", "3"), ("yes, do not exceed the cap", "10"), ("yes, stop after 2 launches", "10"), ("yes, no problem", "10"), ("yes, why not", "10"), ("yes, no objections", "10"), ("yes, stop after step 3", "10"), ("yes, version 2.1.0 or later", "10"),
    ("yes, see docs/stop-list.md", "10"), ("yes, with `do-not-scan.py`", "10"), ("yes, the holdings and the waiter", "10"), ("yes, now", "10")])
def test_a_yes_with_a_word_of_a_cap_or_of_a_file_stays_a_yes(run, answer, whole):
    gate(run, answer, effect=TEN)
    assert f"{whole} USD in total" in run.prompt()


def test_a_typed_outcome_with_such_a_word_is_an_answer(run):
    gate(run, "yes, but not the live part", effect=TEN)
    empty(run, "approval")
    run.edit(lambda data: data["session"]["gates"][0]["outcomes"].append({"value": "yes, but not the live part", "allows": "yes", "then": "The dry part starts"}))
    assert "The dry part starts" in run.prompt()


@pytest.mark.parametrize("cap", ["3 USD", "at most USD 3", "No more than $3 in total.", "3 USD per run, 3 USD in total", "3 dollars per launch, 3 dollars in total"])
def test_an_answer_that_holds_only_an_amount_is_a_cap(run, cap):
    gate(run, "see the question rows below", effect=TEN, rows=questions("yes", cap))
    assert "at most 3 USD per launch and 3 USD in total" in run.prompt()


def test_only_an_amount_and_no_yes_stops_the_prompt(run):
    gate(run, "3 USD", effect=TEN)
    assert "G1" in empty(run, "approval")


@pytest.mark.parametrize("rows", [("do not launch today",), ("no",)])
def test_a_yes_in_the_gate_row_hides_no_question_row(run, rows):
    gate(run, "yes", effect=TEN, rows=questions(*rows))
    assert "G1" in empty(run, "approval")


@pytest.mark.parametrize(("answer", "row"), [("yes", "yes, max USD 3"), ("see the question rows below, max USD 3", "yes")])
def test_a_cap_in_the_gate_row_or_in_a_question_row_counts(run, answer, row):
    gate(run, answer, effect=TEN, rows=questions(row))
    assert "at most 3 USD per launch and 3 USD in total" in run.prompt()


def test_two_effects_share_the_approved_total(run):
    second = {"step": 2, "kind": "live", "target": "the scale", "approval": "G1", "cost_expected": "1 USD", "cost_per_launch": "1 USD", "cost_total": "4 USD"}
    gate(run, "yes", "6 USD in total", effects=[second])
    assert "together at most 6 USD" in run.prompt()


@pytest.mark.parametrize(("answer", "status", "caps", "word"), [
    ("no", "RATIFIED", "-", "not allow"), ("yes", "OPEN", "-", "OPEN"), ("pending", "RATIFIED", "-", "answer"), ("not yet", "RATIFIED", "-", "answer"),
    ("DEFERRED", "RATIFIED", "-", "answer"), ("yes", "REJECTED", "-", "REJECTED"), ("yes", "RATIFIED", "4 EUR", "EUR"), ("yes", "RATIFIED", "about 3", "about 3")])
def test_an_answer_that_allows_nothing_stops_the_prompt(run, answer, status, caps, word):
    gate(run, answer, caps, status)
    assert word in empty(run, "approval")


def test_a_gate_that_nobody_asked_yet_counts_in_a_dry_run_only(run):
    gate(run)
    assert "G1" in empty(run, "approval")
    assert run.call("--dry-run")[0] == 0
    gate(run, "{run:gate_answer_summary}", status="OPEN")
    assert "G1" in empty(run, "approval")
    assert run.call("--dry-run")[0] == 0


def test_a_task_without_a_gate_gets_no_approval(run):
    gate(run, "yes")
    assert "Approval" not in run.prompt(task=run.plan / INDEX)
