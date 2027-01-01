"""Tests for scripts/plan_item_texts.py: the item texts of a built plan against the items of its fields copies, as the check `item-cover` reports them."""

import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import plan_item_texts as it
import test_plan_block_checks
from test_plan_block_checks import FLAT, SAFE
from test_plan_fields_levels import INPUT, PROMISE, from_template, put
from test_render_rows import ORCHESTRATION, PARSE, SPRINT_PLAN
from test_typed_build import MASTER, SIGNOFF

built, plan = test_plan_block_checks.built, test_plan_block_checks.plan  # the fixtures
D1 = "The ledger stays flat. Reason: One writer."
# A place in a generated file: the file, the pair that prints it, an entry of it, and its item.
PLACED = [
    (MASTER, "decisions", "| D1 | The ledger stays flat. |", "D1"),
    (MASTER, "items", f"| G1 | guardrail | {SAFE} |", "G1"),
    (SPRINT_PLAN, "guardrails", f"| 1 | G1: {SAFE} |", "G1"),
    (SPRINT_PLAN, "criteria", f"- [ ] E1: {PROMISE}", "E1"),
    (PARSE, "steps", f"   - **Performs:** D1: {D1}", "D1"),
    (PARSE, "criteria", f"  - Guardrail G1: {SAFE}", "G1"),
    (ORCHESTRATION, "boundary", f"- K1 (constraint): {FLAT}", "K1"),
    (SIGNOFF, "criteria", f"- [ ] E1: {PROMISE}", "E1")]


def loosen(plan, rel, pair):
    """Take the comments of a pair away. `required-element` tells it, and `stale-block` compares the text no longer."""
    for mark in ("", "/"):
        plan.cut(rel, f"<!-- {mark}from: {pair} -->\n")


def row_of(plan, rel, entry):
    return next(line for line in plan.text(rel).split("\n") if line.startswith(entry))


def told(plan, **more):
    """The findings of `item-cover`, and those of the other two checks."""
    rows = plan.found(**more)
    return [row for row in rows if row["check"] == "item-cover"], [row["check"] for row in rows if row["check"] != "item-cover"]


@pytest.mark.parametrize(("rel", "pair", "entry", "item"), PLACED)
def test_an_edit_inside_of_a_generated_block_is_one_finding_of_the_other_check(plan, rel, pair, entry, item):
    plan.edit(rel, (entry, entry.replace(" is ", " was ").replace(" stays ", " was ").replace(" holds ", " has ")))
    plan.one("stale-block")


@pytest.mark.parametrize(("rel", "pair", "entry", "item"), PLACED)
def test_an_entry_with_other_words_an_added_and_a_missing_one(plan, rel, pair, entry, item):
    loosen(plan, rel, pair)
    whole = plan.text(rel)
    assert told(plan) == ([], ["required-element"])
    plan.edit(rel, (entry, entry.replace(" is ", " was ").replace(" stays ", " was ").replace(" holds ", " has ")))
    (row,), others = told(plan)
    assert f"the item {item} reads " in row["message"] and row["field"] == f"items[{item}].statement" and row["severity"] == "ERROR"
    assert row["file"].endswith(rel) and plan.text(rel).split("\n")[row["line"] - 1].startswith(entry[:10])
    assert row["session"] == ("S01-01" if "Session-" in rel else "") and others == ["required-element"]
    put(plan, rel, whole)
    line = row_of(plan, rel, entry)
    plan.edit(rel, (line, f"{line}\n{line.replace(item, 'X9')}"))
    (row,), _others = told(plan)
    assert "the item X9 stands below" in row["message"] and "`items` holds no such entry" in row["message"]
    put(plan, rel, whole)
    plan.cut(rel, f"{line}\n")
    rows, _others = told(plan)
    alone = pair in ("steps", "decisions", "guardrails") or item == "E1"
    assert [f"the item {item} is missing below" in row["message"] for row in rows] == ([] if alone else [True])  # the pair may have taken the only entry along


@pytest.mark.parametrize(("rel", "pair", "text", "said"), [
    (SPRINT_PLAN, "criteria", "- [ ] The report is fast.", "`The report is fast.` stands below 'Success Criteria'"),
    (SPRINT_PLAN, "criteria", "- [ ] G1: No row of the ledger is lost.", "`items` does not bind it there"),
    (PARSE, "criteria", "  - Guardrail G1: Some rows may go.", "the item G1 reads `Some rows may go.`")])
def test_an_item_text_behind_a_whole_pair_is_read_too(plan, rel, pair, text, said):
    plan.edit(rel, (f"<!-- /from: {pair} -->", f"<!-- /from: {pair} -->\n\n{text}"))
    row = plan.one("item-cover")
    assert said in row["message"]


def test_the_same_text_behind_a_whole_pair_and_prose_pass(plan):
    plan.edit(PARSE, ("<!-- /from: criteria -->", f"<!-- /from: criteria -->\n\n  - Guardrail G1: {SAFE}\n\nG7: a word of the author.\n\n- [ ] Read it again."))
    plan.edit(SPRINT_PLAN, ("<!-- /from: guardrails -->", "<!-- /from: guardrails -->\n\nG7: a word of the author."))
    assert plan.found() == []


def test_the_item_table_of_an_execution_input_is_compared(plan):
    text = from_template("ei", XX="01", ABBREV="QZX", Topic="Rows")
    head = "|----|------|-----------|--------|\n"
    items = {"D1": ("decision", "The ledger stays flat."), "E1": ("exit criterion", PROMISE), "G1": ("guardrail", SAFE), "K1": ("constraint", FLAT),
             "S01-01.N1": ("flag", "The notes state the key order."), "S01-02.N1": ("requirement", "The report stays short.")}
    rows = "".join(f"| {name} | {kind} | {words} | - |\n" for name, (kind, words) in items.items())
    assert text.count(head) == 1
    good = text.replace(head, head + rows)
    put(plan, INPUT, good)
    assert plan.found() == []
    put(plan, INPUT, good.replace("| The ledger stays flat. |", f"| {D1} |"))  # with its reason
    assert plan.found() == []
    for changed, said in ((good.replace(SAFE, "Some rows may go."), "the item G1 reads `Some rows may go.`"), (good.replace("| K1 |", "| K8 |"), None),
                          (good.replace(f"| E1 | exit criterion | {PROMISE} | - |\n", ""), "the item E1 is missing")):
        put(plan, INPUT, changed)
        rows, others = told(plan)
        assert others == []
        assert said in rows[0]["message"] and len(rows) == 1 if said else ["K8" in rows[0]["message"], "K1 is missing" in rows[1]["message"]] == [True, True]
        assert all(row["file"].endswith(INPUT) for row in rows)


def test_the_two_tables_of_a_scaffolded_master_plan_are_compared(plan):
    text = from_template("scaffolding-master", ABBREV="QZX", PlanName="OrchardLedger")
    sample = next(line for line in text.split("\n") if line.startswith("| D1 | "))
    head = "|----|------|-----------|--------|------------|\n"
    rows = "".join(f"| {name} | {kind} | {words} | - | - |\n" for name, kind, words in (
        ("E1", "exit criterion", PROMISE), ("G1", "guardrail", SAFE), ("K1", "constraint", FLAT), ("R1", "rule", "No module writes the ledger."),
        ("S01-01.N1", "flag", "The notes state the key order."), ("S01-02.N1", "requirement", "The report stays short.")))
    assert text.count(head) == 1
    good = text.replace(sample, "| D1 | The ledger stays flat. | One writer | - |").replace(head, head + rows)
    put(plan, MASTER, good)
    assert told(plan)[0] == []
    put(plan, MASTER, good.replace("The ledger stays flat.", "The ledger is a tree.").replace("| R1 | rule |", "| R7 | rule |"))
    assert [row["command"] for row in told(plan)[0]] == ["D1", "R7", "R1"]


def test_a_deleted_block_is_no_missing_item(plan):
    plan.cut(SPRINT_PLAN, "## Guardrails", "## Session Details")
    assert told(plan) == ([], ["required-element"])
    plan.fields("S01")
    plan.cut(PARSE, "<!-- from: criteria -->", "\n---")
    assert told(plan)[0] == []


@pytest.mark.parametrize("moment", ["lint", "build", "review", "dispatch", "close"])
def test_the_texts_are_compared_behind_the_moment_lint(plan, moment):
    plan.edit(PARSE, ("<!-- /from: criteria -->", "<!-- /from: criteria -->\n\n  - Guardrail G9: Another promise."))
    assert len(told(plan, at=moment)[0]) == (moment != "lint")


def test_the_entries_of_a_text_are_read_outside_of_code():
    text = "# T\n\n## Success Criteria\n\n- [x] E1: One.\n```\n- [ ] E2: Two.\n```\n- [ ] Three\n\n## Guardrails\n\n| # | Guardrail |\n|---|---|\n| 1 | G1: A \\| b |\n| 2 | No id |\n"
    held = it.entries_of("sprint", text)
    assert [(row.id, row.text) for row in held["criteria"]] == [("E1", "One."), ("", "Three")]
    assert [(row.id, row.text) for row in held["guardrails"]] == [("G1", "A | b"), ("", "No id")]
    steps = "## Execution Steps\n\n1. Do it.\n   - **Performs:**\n     - A1: One.\n     - A2: Two.\n   - **Reads:** `a`: b\n     - B1: no item\n"
    assert [(row.id, row.text) for row in it.entries_of("task", steps)["performs"]] == [("A1", "One."), ("A2", "Two.")]
    assert it.entries_of("task", "# T\n") == {} and it.entries_of("recovery", text) == {}
