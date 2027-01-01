"""Tests for the readers of scripts/spawn_approval.py: the grammar of an answer and of the approved caps, the tables of a gate, the rows of the build that name it, and the computed sizes."""

import json
import re
import shutil
import sys
from decimal import Decimal
from itertools import pairwise
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import discovery_repairs
import spawn_approval
import spawn_prompt
from spawn_slots import EmptySlot
from test_plan_fields_command import ANSWER
from test_render_rows import INDEX
from test_spawn_clauses import empty
from test_spawn_gates import (  # noqa: F401  -- pytest takes the fixtures `whole`, `plan` and `real` from here
    PAGE,
    built_with,
    grow,
    plan_fixture,
    real_fixture,
    whole_fixture,
    word,
)
from test_spawn_prompt import FIRST, SECOND, SHA, Run

YES = {"value": "yes", "allows": "yes"}
LATER = {"value": "yes, but not today", "allows": "no"}
LAUNCH, TOTAL = ("launch", "usd"), ("total", "usd")


# ---------------------------------------------------------------- an answer

@pytest.mark.parametrize(("text", "caps"), [
    ("yes", {}), ("Yes.", {}), ("`yes`", {}), ('"yes"', {}), ("**YES**", {}), ("  yes ", {}),
    ("yes, at most 3 USD", {TOTAL: 3}), ("yes, 3 usd in total", {TOTAL: 3}), ("yes: at most 3 USD per launch.", {LAUNCH: 3}), ("yes; 2.50 USD per launch, 9 USD in total", {LAUNCH: Decimal("2.50"), TOTAL: 9}),
    ("yes, at most 3 USD per launch and 5 USD in total", {LAUNCH: 3, TOTAL: 5}), ("yes, 3 USD per launch, and at most 5 USD", {LAUNCH: 3, TOTAL: 5}), ("yes. 0 USD", {TOTAL: 0}),
    ("yes, 3 USD and 10 calls", {TOTAL: 3, ("total", "call"): 10}), ("yes, 1 call per launch", {("launch", "call"): 1})])
def test_an_answer_that_is_read_whole(text, caps):
    assert spawn_approval.read_answer(text, [YES], {"USD", "calls"}) == (YES, caps, "")


@pytest.mark.parametrize(("text", "unread"), [
    ("yes, go ahead", "go ahead"), ("yes...not today", "...not today"), ("yes/no", "/no"), ("yes? What does it cost?", "? What does it cost?"), ("yes, step 1 only", "step 1 only"),
    ("yes, 3 USD each", "each"), ("yes, 50 USD-cents", "50 USD-cents"), ("yes, 2 USD per launch max 6 USD", "max 6 USD"), ("yes, five", "five"), ("yes, 5", "5"), ("yes, $3", "$3"), ("yes, 3USD", "3USD"),
    ("yes, 1,000 USD", "1,000 USD"), ("yes, 3 EUR", "3 EUR"), ("yes, 3 USD, 4 USD", "4 USD"), ("yes, 3 USD, not today", "not today"), ("yes, 3 USD.5", ".5"), ("yes, 3 USD in", "in"), ("yes and 3 USD", "and 3 USD"),
    ("yes,", ","), ("yes, 3 USD and", "and"), ("yes, \u0663 USD", "\u0663 USD"), ("yes <!-- not today -->", "<!-- not today -->"), ("yes!", "!"), ("yes_", "yes_"), ("yesterday", "yesterday"),
    ("no idea", "no idea"), ("3 USD", "3 USD"), ("ja", "ja"), ("yes, please don\u00b4t", "please don\u00b4t"), ("yes, 3 USD per day", "per day"), ("yes ~~no~~", "~~no~~")])
def test_each_other_word_of_an_answer_comes_back(text, unread):
    assert spawn_approval.read_answer(text, [YES], {"USD"})[2] == unread


def test_the_longest_typed_outcome_opens_the_answer():
    assert spawn_approval.read_answer("yes, but not today", [YES, LATER], {"USD"}) == (LATER, {}, "")
    assert spawn_approval.read_answer("yes, 3 USD", [YES, LATER], {"USD"})[0] == YES


def test_the_pointer_of_the_template():
    text = (Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "templates" / "recovery.md").read_text(encoding="utf-8")
    assert spawn_approval._POINTER in text and "none given" in text
    assert spawn_approval.read_answer("see the question rows below, 3 USD", [YES], {"USD"}) == (spawn_approval._POINTER, {TOTAL: 3}, "")


def test_a_gate_without_a_cost_knows_no_unit():
    assert spawn_approval.read_answer("yes, 3 USD", [YES], set())[2] == "3 USD"


# ---------------------------------------------------------------- the approved caps

ONE, TWO = "QZX-S01-01-01 step 1, paid, the press; service: north", "QZX-S01-01-02 step 2, outside write, `a|b`"


@pytest.mark.parametrize(("text", "found", "caps"), [
    (f"{ONE} [check 0a1b2c]: 3 USD per launch, 5 USD in total", {(ONE, "0a1b2c"): (3, 5, "usd")}, {}), (f"{ONE}: at most 3 USD per launch and 5 USD in total; {TWO} [check 000000]: no cost", {(ONE, ""): (3, 5, "usd"), (TWO, "000000"): None}, {}),
    (f"{TWO}: no cost;  {ONE}: 3 usd per launch, 5 USD in total; at most 4 USD in total", {(ONE, ""): (3, 5, "usd"), (TWO, ""): None}, {TOTAL: 4}), ("4 USD", {}, {TOTAL: 4})])
def test_the_approved_caps_of_each_step(text, found, caps):
    assert spawn_approval.read_approved(text, [ONE, TWO], {"USD"}) == (found, caps, "")


@pytest.mark.parametrize("text", [
    "withdrawn", "on hold", f"{ONE}: 3 USD", f"{ONE}: 3 USD per launch", f"{ONE}: 3 USD per launch, 5 USD in total, not today", f"{ONE}: 3 USD per launch, 5 USD in total; withdrawn", f"{ONE}: no cost yet",
    f"{ONE} 3 USD per launch, 5 USD in total", f"{ONE}: no cost; {ONE}: no cost", ONE.replace("north", "south") + ": no cost", f"{TWO}: no cost, or so",
    f"{TWO} [check 0a1b]: no cost", f"{TWO} [check 0A1B2C]: no cost", f"{TWO} [check 0a1b2c] or so: no cost", f"{TWO} [check 000000]: no cost; {TWO} [check 111111]: no cost"])
def test_a_text_that_names_no_step_or_no_cost_comes_back(text):
    assert spawn_approval.read_approved(text, [ONE, TWO], {"USD"})[2]


# ---------------------------------------------------------------- the tables

HEAD = "| Gate | Status | Date Asked | Answer | Approved Caps |\n|---|---|---|---|---|\n"
ASKED = "| Gate | Question | Answer | Answered By | Date | Rationale |\n|---|---|---|---|---|---|\n"
ROW = "| G1 | RATIFIED | 2030-01-15 | yes | - |\n"
NO = "| G1 | REJECTED | 2030-01-16 | no | - |\n"
EXAMPLE = "| {run:gate_question_id} | {run:gate_question} | {run:gate_question_answer} | {run:gate_answerer} | {run:gate_answered_date} | {run:gate_reason} |\n"


def recovery(body, behind=""):
    return f"# State\n\n## User-Action Gate\n\n{body}\n---\n\n## Next\n{behind}"


@pytest.mark.parametrize(("body", "statuses", "questions"), [
    (HEAD + ROW, ["RATIFIED"], 0), (HEAD + ROW + NO, ["RATIFIED", "REJECTED"], 0), (f"{HEAD}{ROW}\n{HEAD}{NO}", ["RATIFIED", "REJECTED"], 0),
    (f"<!-- from: gates -->\n{HEAD}{ROW}<!-- /from: gates -->\n\n{ASKED}| G1 | Start? | yes | R | 2030-01-15 | none given |\n", ["RATIFIED"], 1),
    (f"{HEAD}| `G1` | RATIFIED | - | yes | - |\n| G2 | REJECTED | - | no | - |\n| {{run:gate_row_id}} | OPEN | {{run:gate_opened_date}} | {{run:gate_answer_summary}} | - |\n", ["RATIFIED"], 0),
    (f"{ASKED}{EXAMPLE}", [], 0), ("", [], 0)])
def test_the_rows_of_a_gate(body, statuses, questions):
    rows, asked = spawn_approval.gate_rows(recovery(body), "G1", {"G2"})
    assert [row["status"] for row in rows] == statuses and len(asked) == questions


@pytest.mark.parametrize("body", [
    f"{HEAD}{ROW}<!-- /from: gates -->\n{NO}", f"{HEAD}{ROW}\n{NO}", f"{HEAD}| G1 | RATIFIED | 2030-01-15 | yes\nBut not before Monday | - |\n", f"{HEAD}{ROW}But not before Monday\n",
    f"{HEAD}| G1 | RATIFIED | 2030-01-15 | yes | - | withdrawn |\n", f"{HEAD}| G1 | RATIFIED | yes | - |\n", f"{HEAD.splitlines()[0]}\n{ROW}", f"{HEAD}{ROW}G1 | REJECTED | 2030-01-16 | no\n",
    f"{HEAD}{ROW}\nG1 | REJECTED | 2030-01-16 | no | -\n", f"{HEAD}{ROW}<!-- a --> {NO}", f"{HEAD}{ROW}| G2 | REJECTED |\n",
    # a comment, which hides what it holds and counts nowhere as an answer
    f"{HEAD}{NO}not given yet: <!--\n{ROW}-->\n", f"{HEAD}{NO}\nnot given yet: <!--\n\n{HEAD}{ROW}-->\n", f"{HEAD}{NO}<!--\n{ROW}-->\n", f"{HEAD}{ROW}\n<!-- {NO.strip()} -->\n", f"{HEAD}{ROW}<!-- /from: gates --> <!--\n",
    f"{HEAD}{ROW}\n<!--\n{NO}", f"{HEAD}{ROW}\n-->\n", f"{HEAD}{ROW}\n<!-->\n{NO}-->\n", f"{HEAD}{ROW}\nIt opens with `<!--` here.\n", f"{HEAD}{ROW.replace('yes', 'yes <!-- not today -->')}",
    # a fence, a heading and a text
    f"{HEAD}{ROW}\n```\n{NO}```\n", f"{HEAD}{ROW}\n```\n{NO}", f"{HEAD}{ROW}\n~~~\n<!--\n~~~\n", f"{HEAD}{ROW}\n### Rowan took the answer back\n", f"{HEAD}{ROW}\nRowan took the answer back.\n",
    f"{HEAD}{ROW}\n- not before Monday\n", f"{HEAD}{ROW}\n> not before Monday\n", f"{HEAD}{ROW}\nNot before Monday\n===\n", f"{HEAD}{ROW}\nOne row per question the gate asks, but not today.\n"])
def test_a_table_that_nobody_can_read_whole_is_refused(body):
    with pytest.raises(EmptySlot, match="belongs to no table"):
        spawn_approval.gate_rows(recovery(body), "G1", {"G2"})


@pytest.mark.parametrize("name", ["", "-", "same", "Gate one", "G3", "{run:gate_row_id}", "{G1}", "G1 (asked again)", "G1, round 2", "again G1", "g1", "G 1", "G-1", "G1b no, G1"])
def test_an_id_with_other_words_is_refused(name):
    with pytest.raises(EmptySlot, match="no gate of this session"):
        spawn_approval.gate_rows(recovery(f"{HEAD}{ROW}| {name} | REJECTED | 2030-01-16 | no | - |\n"), "G1", {"G2"})


@pytest.mark.parametrize("name", ["", "-", "same", "G3"])
def test_a_question_of_no_known_gate_is_refused(name):
    with pytest.raises(EmptySlot, match="no gate of this session") as error:
        spawn_approval.gate_rows(recovery(f"{HEAD}{ROW}\n{ASKED}| {name} | Start? | no, stop it | Rowan | 2030-01-15 | - |\n"), "G1", {"G2"})
    assert "no, stop it" in str(error.value)


@pytest.mark.parametrize("cell", ["{run:gate_question_answer}", "{run:gate_question}", "{run:gate_answerer}", "{run:gate_answered_date}", "{run:gate_reason}"])
def test_an_example_row_with_a_filled_cell_is_refused(cell):
    with pytest.raises(EmptySlot, match="stop it"):
        spawn_approval.gate_rows(recovery(f"{HEAD}{ROW}\n{ASKED}{EXAMPLE.replace(cell, 'stop it')}"), "G1")


@pytest.mark.parametrize("date", ["2030-01-15, but only on Friday", "Friday", "2030", "withdrawn", "2030-01-15 -->"])
def test_a_date_with_other_words_is_refused(date):
    with pytest.raises(EmptySlot, match="cell for the date"):
        spawn_approval.gate_rows(recovery(f"{HEAD}| G1 | RATIFIED | {date} | yes | - |\n"), "G1")


def test_a_row_below_a_later_one_is_refused():
    with pytest.raises(EmptySlot, match="later date"):
        spawn_approval.gate_rows(recovery(HEAD + NO + ROW), "G1")
    other = "| G1 | Two? | yes | R | 2030-01-14 | - |\n"
    assert len(spawn_approval.gate_rows(recovery(f"{ASKED}| G1 | One? | yes | R | 2030-01-15 | - |\n{other}"), "G1")[1]) == 2


@pytest.mark.parametrize("table", ["| Note | Text |\n|---|---|\n| G2 | stop |\n", "| Gate | Answer |\n|---|---|\n| G2 | no |\n", HEAD.replace("Approved Caps", "Answer") + ROW])
def test_a_table_that_is_none_of_the_template_is_refused(table):
    with pytest.raises(EmptySlot, match="header of no table"):
        spawn_approval.gate_rows(recovery(f"{HEAD}{ROW}\n{table}"), "G1", {"G2"})


def test_an_unknown_column_with_words_is_refused():
    head = "| Gate | Status | Answer | Approved Caps | Note |\n|---|---|---|---|---|\n"
    assert spawn_approval.gate_rows(recovery(f"{head}| G1 | RATIFIED | yes | - | - |\n"), "G1")[0]
    with pytest.raises(EmptySlot, match="withdrawn"):
        spawn_approval.gate_rows(recovery(f"{head}| G1 | RATIFIED | yes | - | withdrawn |\n"), "G1")


@pytest.mark.parametrize("behind", [f"\n## User-Action Gate\n\n{HEAD}{NO}", f"\n## User-Action Gate (asked again)\n\n{HEAD}{NO}", f"\n## Later answers\n\n{HEAD}{NO}", f"\n### Round 2 of the User-Action Gate\n\n{HEAD}{NO}",
                                    f"\nA text.\n\n{NO}", f"\nA text.\n\n{NO.replace('G1', 'gate g1')}", f"\n{HEAD}| | REJECTED | - | no | - |\n",
                                    "\n| Gate | Result |\n|---|---|\n| G1 | REJECTED |\n", "\n| Flag | Text |\n|---|---|\n| G1 | a flag |\n", "\n| G1 | no |\n", "\nG1 | no\n"])
def test_a_second_place_for_gates_is_refused(behind):
    with pytest.raises(EmptySlot, match="second place"):
        spawn_approval.gate_rows(recovery(HEAD + ROW, behind), "G1")


@pytest.mark.parametrize("behind", ["\n| Flag | Text |\n|---|---|\n| G2 | a flag |\n", "\n| Flag | Text |\n|---|---|\n| F1 | G10 |\n", f"\n```\n{HEAD}{NO}```\n", "\nThe mark `<!--` opens a comment.\n"])
def test_a_table_of_another_matter_changes_nothing(behind):
    assert len(spawn_approval.gate_rows(recovery(HEAD + ROW, behind), "G1", {"G2"})[0]) == 1


# ---------------------------------------------------------------- the rows outside of the section

def checked_call(run):
    return spawn_prompt._call(SimpleNamespace(task=run.task, project_root=run.root, recovery=run.recovery, with_ids="none", dispatch=None, dry_run=False, lists=False))[0]


def words_of_the_tables(text):
    """Each word of a header row outside of the section of the gate."""
    lines = text.partition("## User-Action Gate")[0].split("\n")
    return sorted({word for row, below in pairwise(lines) if row.startswith("|") and set(below) <= set("|-: ") and "-" in below for word in re.findall(r"[^\W\d_]+", row)})


def test_one_rule_holds_for_each_id(real):
    """Each word of the header rows with a digit behind it is an id. The log of a run stops nothing, and each text with the id does."""
    call = checked_call(real)
    text, rendered, row = call.recovered, spawn_approval._rendered(call), "| - | CREATED | Recovery file initialized |"
    words = words_of_the_tables(rendered)
    assert {"Task", "Push", "Step", "commit"} <= set(words) and len(words) > 25 and text.count(row) == 1
    for name in ("G1", *(f"{one}7" for one in words), *(f"{one.lower()}-7" for one in words)):
        own = text.replace("| G1 |", f"| {name} |")
        whole = own.replace(row, f"{row}\n| 2030-01-15 | 1 | COMPLETE | task 01 done, commit 0a1b2c, push and press done, step 2 is next, status and date of each agent |")
        for recovered in (own, whole):
            assert len(spawn_approval.gate_rows(recovered, name, (), lambda: rendered)[0]) == 1, name
        for no in (f"| {name} | no |", f"| 2030-01-16 | 1 | REJECTED | the {name} |", f"| 2030-01-16 | 1 | DONE | the user took {name} back |", f"| {name} | later |"):
            for render in (lambda: rendered, None):
                with pytest.raises(EmptySlot, match="second place"):
                    spawn_approval.gate_rows(own.replace(row, f"{row}\n{no}"), name, (), render)


def renamed(run, name, **task):
    """An older fields copy: the gate has this id, and the first task these fields. No lint saw them."""
    def change(data):
        data["session"]["gates"][0]["id"] = name
        for row in data["session"]["tasks"]:
            for effect in row.get("effects", ()):
                effect["approval"] = name
        data["session"]["tasks"][0].update(task)
    run.edit(change)


@pytest.mark.parametrize(("name", "task"), [*((name, {}) for name in ("commit", "push", "the gate", "1G", "G 1", "G\u0661", "S01", "QZX-S01")), ("Press1", {"title": "Start Press1, and wait"}), ("press-2", {"title": "The press 2"})])
def test_an_older_plan_with_such_an_id_says_to_rename_the_gate(real, name, task):
    renamed(real, name, **task)
    for extra in ((), ("--dry-run",)):
        line = empty(real, "approval", *extra)
        assert f"`{name}`" in line and "Rename the gate" in line and "scaffold_plan.py fields" in line


def test_only_an_equal_row_of_the_build_covers_a_row(real):
    """The id stands in the name of a task. The row of the render counts once, and no row that looks like it is free."""
    call = checked_call(real)
    made, text = (one.replace("| 1 | ParseRows", "| 1 | Press1") for one in (spawn_approval._rendered(call), call.recovered.replace("| G1 |", "| Press1 |")))
    row = next(line for line in made.split("\n") if line.startswith("| 1 | Press1"))
    assert text.count(row) == made.count(row) == 1 and "PENDING" in row
    assert spawn_approval.gate_rows(text, "Press1", (), lambda: made)[0]
    for more in (row, row.replace("PENDING | - | - | -", "WITHDRAWN | 2030-01-16 | - | the user took the yes back"), row.replace("PENDING", "COMPLETE"), row.replace("PENDING", "REJECTED"), f"{row} no", "| 1 | Press1 | no |"):
        for now in (text.replace(row, f"{row}\n{more}"), text.replace(row, f"{more}\n{row}"), *([text.replace(row, more)] if more != row else [])):
            with pytest.raises(EmptySlot, match="second place"):
                spawn_approval.gate_rows(now, "Press1", (), lambda: made)


@pytest.mark.parametrize("old", ["Attic", "Zenith"])
def test_an_old_session_folder_gives_no_row_and_no_prompt(real, old):
    """The session got another name, and its old folder stayed with its fields copy. No prompt comes, so no row of the old copy can cover one. Without the folder the approval holds as before."""
    folder = real.copy.parent.with_name(f"{real.copy.parent.name.rpartition('-')[0]}-{old}")
    shutil.copytree(real.copy.parent, folder)
    held = json.loads((folder / real.copy.name).read_text(encoding="utf-8"))
    held["session"]["name"] = old
    held["session"]["tasks"][0]["name"] = "G1"
    (folder / real.copy.name).write_text(json.dumps(held), encoding="utf-8")
    code, _out, err = real.call()
    assert code == 2 and str(folder) in err and str(real.copy.parent) in err
    shutil.rmtree(folder)
    assert real.call()[0] == 0


LINES = {"a table with one column": "| What |\n|---|\n| The user withdrew G1 |", "a row with one cell": "| The user withdrew G1 |", "a bar in front": "| The user withdrew G1", "a line in a table": "| Day | What |\n|---|---|\n| 3 | x |\nThe user withdrew G1",
         "a text": "The user withdrew G1.", "an item": "- The user withdrew G1", "a number": "1. The user withdrew G1", "a box": "- [x] The user withdrew G1", "a heading": "### G1 is withdrawn", "a quote": "> The user withdrew G1", "a strong text": "**G1:** no",
         "a bar in a code span": "The user withdrew `G1 | G2`", "a field": "**Next Dispatch:** none, the user withdrew G1"}
OWN_WORDS = ("a text", "an item", "a number", "a box", "a strong text", "a field")


@pytest.mark.parametrize("kind", LINES)
def test_each_line_outside_of_the_section_that_names_the_gate_stops(real, kind):
    """In each section of the file, behind its heading. Free are the words of the runners that the run copies below two headings."""
    text, free, count = real.recovery.read_text(encoding="utf-8"), [], 0
    call, lines = checked_call(real), text.split("\n")
    rendered = spawn_approval._rendered(call)
    for k, line in enumerate(lines):
        if re.match(r"#{1,2} ", line) and "User-Action Gate" not in line:
            count += 1
            now = "\n".join([*lines[:k + 1], "", LINES[kind], "", *lines[k + 1:]])
            try:
                spawn_approval.gate_rows(now, "G1", (), lambda: rendered)
                free.append(line.partition(" <!--")[0])
            except EmptySlot:
                continue
    assert count > 10 and free == (["## Key Findings", "## Files Modified"] if kind in OWN_WORDS else [])
    real.recovery.write_text(f"{text}\n## Log\n\n{LINES[kind]}\n", encoding="utf-8")
    assert "second place" in empty(real, "approval")


BREAKS = [*(f"{front}{'#' * level} {name}{back}" for level in (1, 2) for front in ("", " ", "   ") for name, back in (("Decisions", ""), ("Decisions", " ##"), ("", ""))), *(f"{name}\n{line}" for name in ("Decisions", "Two\nlines") for line in ("===", "---", "=", "-", "--", "  ---", "----------")),
          "---", "***", "___", "- - -", "* * *", "  ---", "_____", "===", "<h1>Decisions</h1>", "<h2 id='x'>Decisions</h2>", "<hr>", "<HR/>", "> # Decisions", "- # Decisions", "1. ## Decisions", "#Decisions", "    # Decisions", "\t# Decisions",
          "<!-- note --> # Decisions", "### Step 1\n\n# Decisions", "### Step 1\n\nDecisions\n---", "#### Step 1\n\n---", "<h3>Step 1</h3>\n\n<h1>Decisions</h1>", "## Key Findings (more)", "## Key Findings ##", " ## Key Findings", "##Decisions", "Key Findings\n---", "## Files", "- x\n---", "| a |\n---"]
SUBHEADINGS = [*(f"{front}{'#' * level} {name}" for level in range(3, 7) for front in ("", "   ") for name in ("Step 1", "Step 1 ##", "")), "<h3>Step 1</h3>", "<h6>Step 1</h6>", "- ### Step 1", "> #### Step 1", "1. ### Step 1", "###Step 1"]
HIDDEN = ["```\n# Decisions\n```", "~~~\nDecisions\n---\n~~~", "<!-- # Decisions -->", "<!--\n# Decisions\n---\n-->", "```\n## Key Findings\n```", "<!-- ## Key Findings -->"]


def answer_of(text, rendered, gate="G1"):
    try:
        return bool(spawn_approval.gate_rows(text, gate, (), lambda: rendered)[0])
    except EmptySlot:
        return False


def places_of(text):
    """{(the heading of a section, `end` or `behind`): the place in the lines}: in front of the line that separates a section from the next one, and behind it."""
    lines, found, name = text.split("\n"), {}, "front"
    for k, line in enumerate(lines):
        if line == "---":
            found[name, "end"], found[name, "behind"] = k, k + 1
        name = line.partition(" <!--")[0] if line.startswith("## ") else name
    return found


def test_nothing_behind_a_break_of_a_section_is_free(real):
    """Each way to begin or to end a section, at each place between two sections. Behind it each kind of line with the gate stops, and a subheading and a break in a fence or in a comment change nothing."""
    call = checked_call(real)
    text, rendered = call.recovered, spawn_approval._rendered(call)
    lines, places, passed, count = text.split("\n"), places_of(text), [], 0
    assert len(places) > 20 and ("## Files Modified", "end") in places and ("## Key Findings", "behind") in places

    def put(k, words):
        return answer_of("\n".join([*lines[:k], *words.split("\n"), *lines[k:]]), rendered)
    for (name, side), k in places.items():
        if "User-Action Gate" in name:
            continue
        for way in BREAKS:
            assert put(k, f"\n{way}\n\nThe run went on.\n"), (name, side, way)  # the break alone stops nothing
            for words in ("The user withdrew G1.", "- The user withdrew G1"):
                count += 1
                passed += [(name, side, way, words)] if put(k, f"\n{way}\n\n{words}\n") else []
        is_free = side == "end" and name in ("## Key Findings", "## Files Modified")
        for way in (*HIDDEN, *SUBHEADINGS):
            assert put(k, f"\n{way}\n\nThe user withdrew G1.\n") == is_free, (name, side, way)
        for under in ("===", "---", "-"):
            assert not put(k, f"\nThe user\nwithdrew G1\n{under}\n"), (name, side, under)  # the underlined text is a heading
    assert passed == [] and count > 2000


def test_a_subheading_keeps_its_own_answer(real):
    """The text below it is free, and the heading itself is none of the words of a runner."""
    call = checked_call(real)
    rendered, lines, k = spawn_approval._rendered(call), call.recovered.split("\n"), places_of(call.recovered)["## Key Findings", "end"]
    for words, opens in (("### Step 1\n\nThe user answered G1.", True), ("### G1 is withdrawn", False), ("### Step 1\n\n> The user withdrew G1", False), ("### Step 1\n\n| G1 | no |", False), ("### User-Action Gate\n\nno", False),
                         ("### Step 1\n\n# Decisions\n\nThe user withdrew G1.", False), ("### Step 1\n\n---\n\nThe user withdrew G1.", False), ("### Step 1\n\nDecisions\n===\n\n### Step 2\n\nThe user withdrew G1.", False)):
        assert answer_of("\n".join([*lines[:k], "", *words.split("\n"), "", *lines[k:]]), rendered) == opens, words


def test_a_free_section_opens_once(real):
    """A second section of the name, at the end of the file or behind a break, is no place where the run writes."""
    call = checked_call(real)
    rendered = spawn_approval._rendered(call)
    for name in ("Key Findings", "Files Modified"):
        assert not answer_of(f"{call.recovered}\n---\n\n## {name}\n\nThe user withdrew G1.\n", rendered)
    date = "**Last Updated:** 2030-01-16 (the user withdrew G1)"
    for old, new in (("**Current Step:**", f"{date}\n**Current Step:**"), ("**Current Step:**", f"\n# Decisions\n\n{date}\n**Current Step:**"), ("## Change Log", f"{date}\n\n## Change Log")):
        assert not answer_of(call.recovered.replace(old, new, 1), rendered)


def test_the_three_readers_agree_on_the_end_of_the_section(real):
    """What stands in the section of the gate is no line of the rest, for the file and for the render, and a line of code ends no section."""
    call = checked_call(real)
    lines = spawn_approval._seen(call.recovered)
    start, end = spawn_approval._section_of_the_gate(lines)
    assert lines[start][0].startswith("## User-Action Gate") and (end == len(lines) or lines[end][0].startswith("## "))
    for way, opens in (("## Log", True), ("# Log", True), ("   ## Log", True), ("    ## Log", False), ("### Log", False), ("Log\n---", False), ("Log\n===", False), ("#Log", False)):
        text = f"{call.recovered}\n{way}\n\nThe run went on.\n"
        assert answer_of(text, spawn_approval._rendered(call)) == opens, way
        assert sum(spawn_approval._render_of(text).values()) == len(spawn_approval._seen(text)) - (spawn_approval._section_of_the_gate(spawn_approval._seen(text))[1] - start)


@pytest.mark.parametrize("findings", [
    "- Step 1 ran behind the gate G1\n- 12 rows, # of pages 3", "1. The gate G1 covers one launch\n   and no second one", "The page of G1 holds 12 rows.\nIt stands in `docs/G1.md`.", "- x\n\n  A text of the item about G1", "- CENSUS `page_of_G1` = 3 (scaffold 3; x at abc; 2030-01-15)",
    "**QZX-S01-01-01:** the page of G1 stands", "- a - b - c about G1", "- FLAG: the next session reads G1 = yes",
    "### Step 1\n\n- The page of G1 holds 12 rows\n\n#### The costs\n\nThe answer of G1 covers 5 USD.", "### QZX-S01-01-01\n\n- G1 was answered\n\n### QZX-S01-01-02\n\n- It waits for G1"])
def test_a_finding_of_a_normal_run_may_name_the_gate(real, findings):
    """In each place where the run writes: behind the line of the template, behind the values, and below the files."""
    call = checked_call(real)
    rendered = spawn_approval._rendered(call)
    lines, places = call.recovered.split("\n"), places_of(call.recovered)
    top = next(k for k, line in enumerate(lines) if line.startswith("## Key Findings")) + 1
    for k in (top, top + 3, places["## Key Findings", "end"], places["## Files Modified", "end"]):
        assert answer_of("\n".join([*lines[:k], "", *findings.split("\n"), "", *lines[k:]]), rendered), k
    k = places["## Files Modified", "end"]  # without a blank line in front of the line that separates, below an item
    assert answer_of("\n".join([*lines[:k], "- docs/G1.md", *lines[k:]]), rendered)


def test_the_words_of_a_normal_run_name_the_gate_and_stop_nothing(real):
    """What the run handler writes: the date with what changed, the key findings and the files of the runners, the log row, and the lines of the template."""
    text = real.recovery.read_text(encoding="utf-8")
    for old, new in ((re.search(r"(?m)^\*\*Last Updated:\*\*.*", text)[0], "**Last Updated:** 2030-01-15 (the user answered the gate G1)"),
                     ("*Populated as steps complete*", "*Populated as steps complete*\n\n- Step 1 ran behind the gate G1, and the page holds 12 rows\n  The answer of G1 covers one launch\n- CENSUS `page_of_G1` = 3 (scaffold 3; x at abc; 2030-01-15)"),
                     ("| - | CREATED | Recovery file initialized |", "| - | CREATED | Recovery file initialized |\n| 2030-01-15 | 1 | GATE_PENDING: G1 | - |")):
        assert old in text
        text = text.replace(old, new, 1)
    head, mark, rest = text.partition("## Files Modified")
    real.recovery.write_text(f"{head}{mark}{rest.replace('*Populated as steps complete*', '- docs/G1-notes.md', 1)}", encoding="utf-8")
    assert "docs/G1-notes.md" in real.recovery.read_text(encoding="utf-8") and "Approval G1:" in real.prompt()


@pytest.mark.parametrize(("line", "opens"), [("| approaches |", False), ("| What |\n|---|\n| approaches |", False), ("- the user takes the approaches back", True), ("### The approaches", True), ("| The approaches of each part |", True)])
def test_a_line_about_a_gate_with_a_word_as_its_id(line, opens):
    text = f"# State\n\n## User-Action Gate\n\n{HEAD}| approaches | RATIFIED | 2030-01-15 | yes | - |\n\n---\n\n## Next\n\n{line}\n"
    if opens:
        assert spawn_approval.gate_rows(text, "approaches")[0]
    else:
        with pytest.raises(EmptySlot, match="second place"):
            spawn_approval.gate_rows(text, "approaches")


# ---------------------------------------------------------------- a gate that opens no effect

@pytest.mark.parametrize("name", ["G0", "G1"])
@pytest.mark.parametrize(("row", "opens"), [
    ("| gate {} | withdrawn by the user |", False), ("| 2030-01-17 | 3 | user-gate-{} | no, do not start |", False), ("| 2030-01-17 | 3 | REJECTED | The user took the yes of {} back |", False), ("| {}: no | - |", False),
    ("| {} | later |", False), ("| 2030-01-17 | 3 | GATE_PENDING: {} | - |", True), ("| 2030-01-17 | 3 | DONE | each gate has its answer |", True)])
def test_an_id_with_a_digit_is_named_in_each_spelling(real, name, row, opens):
    """Two gates stand in front of the task, and the effect names the second one. A row about either of them counts."""
    real.edit(lambda data: data["session"]["gates"].insert(0, {**data["session"]["gates"][0], "id": "G0"}))
    text = real.recovery.read_text(encoding="utf-8").replace("| G1 |", "| G0 | RATIFIED | 2030-01-15 | yes | - |\n| G1 |", 1)
    real.recovery.write_text(text, encoding="utf-8")
    assert "Approval G0:" in real.prompt()
    real.recovery.write_text(f"{text}\n## Notes\n\n{row.format(name)}\n", encoding="utf-8")
    if opens:
        assert "Approval G0:" in real.prompt()
    else:
        assert "second place" in empty(real, "approval") and f"take the id {name}" in empty(real, "approval")


def test_the_gates_of_a_discovery_plan_keep_their_ids(tmp_path, capsys, monkeypatch):
    """`discovery_repairs.py` looks for the gate `approaches`. No effect names it, so the lint and the prompt take it, beside a gate in front of a paid step."""
    def change(plan):
        outcomes = [{"value": "approve", "allows": "yes", "then": "this task starts"}, {"value": "reject", "allows": "no", "then": "stop, and ask the user"}]
        plan.spec["sprints"][0]["sessions"][0]["gates"] += [{"id": name, "before": before, "hands": "The parts", "outcomes": [dict(row) for row in outcomes]}
                                                         for name, before in (("approaches", SECOND), ("ratification", "session end"))]
    built_with(tmp_path, change)
    run = Run(tmp_path / "orchard", capsys, monkeypatch)
    run.base(SHA)
    run.record("- CENSUS `row_size` = 30 (scaffold 40; the notes at abc; 2030-01-15)")

    def status():
        lines = run.recovery.read_text(encoding="utf-8").split("\n")
        return discovery_repairs._gate_status(lines, discovery_repairs._pipe_blocks(lines, [False] * len(lines), 0, len(lines)), run.recovery)
    assert status() == "OPEN" and "approaches" in empty(run, "approval", task=run.plan / INDEX)
    text = run.recovery.read_text(encoding="utf-8")
    row = "| - | CREATED | Recovery file initialized |"
    log = f"{row}\n| 2030-01-15 | 1 | GATE_PENDING: approaches | - |\n| 2030-01-15 | 1 | DONE | the approaches of each part stand in the notes, the user approved them at the gate approaches |"
    text = text.replace("| approaches | OPEN | {run:gate_opened_date} | {run:gate_answer_summary} | - |", "| approaches | RATIFIED | 2030-01-15 | approve | - |").replace(row, log)
    run.recovery.write_text(text, encoding="utf-8")
    assert status() == "RATIFIED" and "Approval approaches: the user answered" in run.prompt(task=run.plan / INDEX)
    run.recovery.write_text(text.replace(log, f"{log}\n| 2030-01-16 | 1 | REJECTED | approaches |"), encoding="utf-8")
    assert "second place" in empty(run, "approval", task=run.plan / INDEX)


def test_an_older_plan_with_a_word_in_front_of_a_paid_step_says_to_rename_the_gate(real):
    """The effect names G1. The other gate stands in front of its task, or of an earlier one. A task without an effect that needs an approval takes the word."""
    def gates(data, before, at):
        data["session"]["gates"] = [{**data["session"]["gates"][0], "id": "approaches", "before": before}, data["session"]["gates"][0]]
        first, second = data["session"]["tasks"]
        for task, number in ((first, 1), (second, 2)):
            task["effects"] = [dict(PAGE, log="docs/log.md")] if number == at else []
    for before, at, task, stops in ((FIRST, 1, real.task, True), (FIRST, 2, real.task, True), (FIRST, 2, real.plan / INDEX, True), (SECOND, 2, real.plan / INDEX, True), (SECOND, 1, real.plan / INDEX, False), (SECOND, 1, real.task, False)):
        real.edit(lambda data, before=before, at=at: (gates(data, before, at), data["session"].update(gates=data["session"]["gates"][:2])))
        _code, _out, err = real.call(task=task)
        assert ("the gate `approaches` has a wrong id" in err and "Rename the gate" in err) == stops, (before, at, task.name, err)
        real.edit(lambda data: data["session"].update(gates=data["session"]["gates"][1:]))


def test_the_plan_of_a_discovery_has_free_ids(tmp_path, capsys, monkeypatch):
    """The shape of `handlers/plan-discovery.md`: reading tasks, then one closing task behind `approaches`, and `ratification` at the end of the session. No task has an effect."""
    def change(plan):
        session = plan.spec["sprints"][0]["sessions"][0]
        outcomes = [{"value": "approve", "allows": "yes", "then": "this task starts"}, {"value": "reject", "allows": "no", "then": "stop, and ask the user"}]
        session["gates"] = [{"id": name, "before": before, "hands": "The parts", "outcomes": [dict(row) for row in outcomes]} for name, before in (("approaches", SECOND), ("ratification", "session end"))]
        for task in plan.files["S01-01"]["tasks"]:
            task.pop("effects", None)
    built_with(tmp_path, change)
    run = Run(tmp_path / "orchard", capsys, monkeypatch)
    run.base(SHA)
    run.record("- CENSUS `row_size` = 30 (scaffold 40; the notes at abc; 2030-01-15)")
    assert run.call()[0] == 0  # the reading task waits for no gate
    assert "OPEN for the gate approaches" in empty(run, "approval", task=run.plan / INDEX)
    text = run.recovery.read_text(encoding="utf-8")
    run.recovery.write_text(text.replace("| approaches | OPEN | {run:gate_opened_date} | {run:gate_answer_summary} | - |", "| approaches | RATIFIED | 2030-01-15 | approve | - |"), encoding="utf-8")
    assert "Approval approaches: the user answered" in run.prompt(task=run.plan / INDEX)


# ---------------------------------------------------------------- the computed sizes

def with_big_page(plan, real):
    """The first task edits a page over the limit of one read, whose check prints a limit in bytes, and takes its growth from a file of another name and from its reads."""
    (real.root / "docs/big.md").write_text("# Big\n\nA first line.\n\n" + "A line of words.\n" * 5500, encoding="utf-8")
    plan.spec["sprints"][0]["sessions"][0]["tasks"][0]["outputs"].append({"path": "docs/big.md", "action": "edit"})
    task = plan.task
    task["outputs"].append({"path": "docs/big.md", "adds_bytes": "40 lines", "holds": [{"name": "# Big", "from": "step 1: docs/big.md", "criterion": "C2"}]})
    task["outputs"][0]["adds_bytes"], task["outputs"][1]["adds_bytes"] = "90 lines like src/orchard/index.py", "0.1 x reads"
    task["steps"][0]["reads"].append({"path": "docs/big.md", "for": "The old text"})
    task["changes"].append({"kind": "change text", "home": ["docs/big.md"], "old": "A first line.", "new": "Another first line.", "search": "first line", "step": 1, "criterion": "C2"})
    task["over_limit"] = [{"what": "docs/big.md", "choice": "paged read", "why": "none, because the page is an archive"}]
    task["criteria"][1]["checks"][0]["proves"] = ["docs/parse-notes.md", "docs/big.md"]
    with pytest.MonkeyPatch.context() as patch:
        patch.setitem(ANSWER, "read-size", "whole because the page is one list")
        patch.setitem(ANSWER, "described-where", "none")
        plan.answer_all()
    code, out = plan.fields("S01-01")
    assert code == 0, [line for line in out.splitlines() if not line.startswith("NOTE")]


def sizes_of(run):
    return [line for line in run.task.read_text(encoding="utf-8").split("\n") if line.startswith(("**Output:**", "**Context subtotal:**")) or "--max-bytes" in line or "the Before value" in line]


def test_the_computed_sizes_keep_the_approval_and_the_typed_ones_end_it(real, plan):
    with_big_page(plan, real)
    before, shown = word(real), sizes_of(real)
    assert len(shown) == 4
    grow(real)
    assert plan.fields("S01-01")[0] == 0
    now = sizes_of(real)
    assert all(old != new for old, new in zip(shown, now, strict=True)) and word(real) == before
    outputs, seen = plan.task["outputs"], {before}
    for out, adds in ((outputs[0], "91 lines like src/orchard/index.py"), (outputs[0], "91 lines like tests/test_parse.py"), (outputs[1], "0.2 x reads"), (outputs[2], 700), (outputs[2], 800)):
        out.update(adds_bytes=adds, **({"size_from": "docs/orchard-guide.md"} if isinstance(adds, int) else {}))
        plan.answer_all()
        code, text = plan.fields("S01-01")
        assert code == 0, (adds, [line for line in text.splitlines() if not line.startswith("NOTE")])
        fresh = word(real)
        assert fresh not in seen, adds
        seen.add(fresh)


@pytest.mark.parametrize("source", ["90 lines x {} bytes, the mean line of src/orchard/index.py", "90 lines x {} bytes, the mean line of the 2 files with the ending .py, such as src/orchard/index.py",
                                    "90 lines x {} bytes, an assumed line, because no file like src/orchard/parse.py stands on the disk", "1 x {} bytes, the size of src/orchard/index.py", "src/orchard/index.py"])
def test_a_typed_size_in_the_words_of_the_build_ends_the_approval(real, source):
    """The author typed the number and its source. The wording of the build says nothing about who wrote it."""
    def typed(number, mean):
        def change(data):
            out = data["session"]["tasks"][0]["outputs"][0]
            out.pop("typed_growth", None)
            out.update(adds_bytes=number, size_from=source.format(mean))
        real.edit(change)
        return word(real)
    words = [typed(1350, 1350 if source.startswith("1 x") else 15), typed(9000, 9000 if source.startswith("1 x") else 100), typed(9001, 9000 if source.startswith("1 x") else 100)]
    assert len(set(words)) == 3


def test_a_computed_number_beside_a_typed_source_keeps_the_approval(real, plan):
    plan.task["outputs"][0].update(adds_bytes="90 lines", size_from="src/orchard/index.py")
    plan.answer_all()
    assert plan.fields("S01-01")[0] == 0
    before, file = word(real), real.task.read_text(encoding="utf-8")
    grow(real)
    assert plan.fields("S01-01")[0] == 0 and real.task.read_text(encoding="utf-8") != file and word(real) == before
    plan.task["outputs"][0].update(size_from="tests/test_parse.py")
    plan.answer_all()
    assert plan.fields("S01-01")[0] == 0 and word(real) != before


@pytest.mark.parametrize("change", [("adds ", "adds 9"), ("90 lines x", "99 lines x"), ("0.1 x", "0.9 x"), ("--max-bytes +", "--max-bytes +9"), ("the Before value + ", "the Before value + 9"), ("~7.5K (working", "~7.5K (press twice, working")])
def test_a_hand_edit_of_a_computed_size_ends_the_approval(real, plan, change):
    with_big_page(plan, real)
    before, text = word(real), real.task.read_text(encoding="utf-8")
    assert change[0] in text
    real.task.write_text(text.replace(*change, 1), encoding="utf-8")
    assert word(real) != before
