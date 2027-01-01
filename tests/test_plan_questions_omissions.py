"""The questions of plan_questions_omissions.py about what a plan leaves out: when each one is owed, and which answer settles it."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import plan_fields as pf
import plan_questions as pq
import plan_questions_omissions as po
import pytest
import scaffold_plan as sp
import test_plan_questions
from test_plan_questions import add_file, answer, design, item, plan
from test_plan_questions_tasks import criterion, output, step

project = test_plan_questions.project  # the fixture
FIRST = "sprint[0].session[0].task[0]"
SECOND = "sprint[0].session[0].task[1]"
PLACES = {"plan_name": "Ledger"}
CONFIG = {"_plans_dir": "plans", "_plan_build_dir": "plans/Plan-Build"}


def asked(spec, qid, config=None, moment="tasks"):
    """The open questions with this id, by the thing that each one is about."""
    return {ask.about: ask for ask in pq.owed(spec, moment, config=config or {}) if ask.id == qid}


def owes(qid, *tasks, items=(), config=None, **more):
    return asked(plan(*items, tasks=tasks, **more), qid, config)


def changed(kind="add", home="tools/load.py", action="edit", **more):
    """A task with one output and one change in it."""
    return {**output(home, action), "changes": [{"kind": kind, **more}]}


def answered(task, qid, about, text):
    return {**task, "answers": [answer(qid, about, text)]}


# --- absent-fields ---

ABSENT = {
    "plan.parallel_pairs", "plan.dependencies", "item.scope", "item.finding", "item.forbids", "fact.made_by", "fact.tool", "sprint.sources", "input.part",
    "session.gates", "task.blind_to", "task.depends_on", "output.section", "output.line_ends", "step.checks", "run.tool", "run.times", "check.tool",
    "check.reads", "check.base", "claim.tool", "change.wired_at"}
THREE_RUNS = step("Time the export three times.", runs=[{"command": "python tools/time_export.py"}])


def test_the_rows_of_absent_fields_come_from_the_field_rules():
    assert {f"{kind}.{key}" for kind, key in po.asked_fields()} == ABSENT
    assert set(po.OWED_WHEN) == po.asked_fields()


def test_a_field_that_joins_the_rules_is_listed_without_a_second_list(project, monkeypatch):
    form, *clauses = sp.SCHEMA_2["step"]["retries"]
    monkeypatch.setitem(sp.SCHEMA_2["step"], "retries", (form, *clauses, sp.ASKED))
    assert "steps[0].retries, when " in owes("absent-fields", step())[FIRST].seen


def test_a_step_that_runs_its_command_three_times_without_times_owes_absent_fields(project):
    ask = owes("absent-fields", THREE_RUNS)[FIRST]
    assert "steps[0].runs[0].times, when " in ask.seen and ask.who == "session author"
    typed = step("Time the export three times.", runs=[{"command": "python tools/time_export.py", "times": 3, "tool": "Python 3.12"}])
    assert owes("absent-fields", typed) == {}
    assert owes("absent-fields", answered(THREE_RUNS, "absent-fields", "task", "none holds")) == {}
    for text in ("none", "times", "maybe"):
        assert owes("absent-fields", answered(THREE_RUNS, "absent-fields", "task", text)), text


def test_the_answer_none_holds_opens_again_when_the_list_has_grown(project):
    add_file("plans/Plan-Build/Ledger/none.txt", "")

    def spec(text="none holds", **more):
        return plan(tasks=[answered({**THREE_RUNS, **more}, "absent-fields", "task", text)], **PLACES)

    def store(spec):
        sp.store_answers(spec, "plans/Plan-Build/Ledger", project_root=".", config=CONFIG)

    store(spec())
    assert asked(spec(), "absent-fields", CONFIG) == {}
    grown = output("docs/rows.md", "edit")
    for _again in range(2):  # a second build stores the grown list, and the old answer still does not hold for it
        ask = asked(spec(**grown), "absent-fields", CONFIG)[FIRST]
        assert "outputs[0].section" in ask.missing[0] and "times" not in ask.missing[0]
        store(spec(**grown))
    new = spec("none holds, also not for outputs[0].section", **grown)
    assert asked(new, "absent-fields", CONFIG) == {}
    store(new)
    assert asked(new, "absent-fields", CONFIG) == {}
    assert asked(spec(), "absent-fields", CONFIG) == {}, "a shorter list opens nothing"


def test_a_stored_answer_with_a_line_separator_is_still_read(project):
    add_file("plans/Plan-Build/Ledger/none.txt", "")
    task = answered(THREE_RUNS, "absent-fields", "task", "none holds")
    path = sp.store_answers(plan(tasks=[task], **PLACES), "plans/Plan-Build/Ledger", project_root=".", config=CONFIG)
    path.write_bytes(json.dumps({**json.loads(path.read_bytes()), "reason": "a\u2028b"}, ensure_ascii=False).encode() + b"\n")
    missing = asked(plan(tasks=[{**task, **output("docs/rows.md", "edit")}], **PLACES), "absent-fields", CONFIG)[FIRST].missing[0]
    assert "outputs[0].section" in missing and "times" not in missing


def test_a_task_at_another_place_keeps_the_list_of_its_own_answer(project):
    """The first line belongs to a task with another list, which stood where the second task stands today."""
    folder = "plans/Plan-Build/Ledger"
    add_file(f"{folder}/none.txt", "")
    task = answered({**THREE_RUNS, **output("docs/rows.md", "edit")}, "absent-fields", "task", "none holds")
    today = plan(tasks=[answered(THREE_RUNS, "absent-fields", "task", "none holds"), task], **PLACES)
    sprint = today["sprints"][0]
    sprint["name"], sprint["sessions"][0]["name"] = "Ledger", "Load"
    for row, name in zip(sprint["sessions"][0]["tasks"], ("Count", "Rows"), strict=True):
        row.update(name=name, depends_on=[{"task": "S01-01-09"}])  # else the second place asks for this field and the first one does not
    path = sp.store_answers(today, folder, project_root=".", config=CONFIG)
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    for row, name in zip(rows, ("Count", "Rows"), strict=True):
        row["names"] = ["Ledger", "Load", name]
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    assert asked(today, "absent-fields", CONFIG) == {}
    sprint["sessions"][0]["tasks"].reverse()
    assert asked(today, "absent-fields", CONFIG) == {}


@pytest.mark.parametrize("task,field", [
    (step("Repeat the run until it is stable.", runs=[{"command": "make load"}]), "steps[0].runs[0].times"),
    (step("Take the median of the runs.", runs=[{"command": "make load"}]), "steps[0].runs[0].times"),
    (step(runs=[{"command": "make load"}]), "steps[0].runs[0].tool"),
    (step("Save the page with crlf line ends."), None),
    ({**output("docs/a.md", "edit", section="## Rows"), **step("Save the page with crlf line ends.")}, "outputs[0].line_ends"),
    (output("docs/a.md", "edit"), "outputs[0].section"),
    ({**step("Verify the rows."), **criterion(checks=[{"command": "grep -c Rows docs/a.md"}])}, "steps[0].checks"),
    (criterion("The page is as before.", checks=[{"command": "git diff --stat docs/a.md"}]), "criteria[0].checks[0].base"),
    (criterion(checks=[{"command": "python tools/count.py"}]), "criteria[0].checks[0].reads"),
    (criterion(checks=[{"method": "Read the page"}]), "criteria[0].checks[0].tool"),
    ({"claims": [{"kind": "figure", "statement": "Two.", "command": "python tools/count.py"}]}, "claims[0].tool"),
    ({"verdicts": [{"name": "Verdict"}]}, "blind_to"),
    (changed("rename", "docs/a.md", old="load_x", new="read_x"), "changes[0].wired_at"),
    (changed("change text", "docs/a.md", "create", old="x", new="def read_x():\n    pass\n"), "changes[0].wired_at"),
])
def test_each_field_is_listed_when_the_part_of_its_condition_that_code_tests_holds(project, task, field):
    seen = [ask.seen for ask in owes("absent-fields", task).values()]
    assert (any(f"{field}, when " in text for text in seen)) if field else seen == []


@pytest.mark.parametrize("task", [
    step(), step(runs=[{"command": "grep -c Rows docs/a.md"}]), criterion(checks=[{"command": "grep -c Rows docs/a.md"}]), output("docs/a.md"),
    changed("remove", "docs/new.md", "create", old="load_x"), changed("change text", "docs/new.md", "create", old="old", new="new"),
])
def test_a_task_whose_conditions_do_not_hold_owes_no_absent_fields(project, task):
    assert owes("absent-fields", task) == {}


def test_an_order_that_nothing_explains_lists_depends_on(project):
    rows = output("docs/rows.md")
    assert "depends_on, when " in owes("absent-fields", rows, step())[SECOND].seen
    assert owes("absent-fields", rows, step(reads=[{"path": "docs/rows.md"}])) == {}


def test_the_planner_gets_the_fields_of_plan_sprint_and_session_once_per_plan(project):
    spec = plan(item("D1", "Never call the bank.", kind="guardrail"), item("D2", "The ledger is flat."), tasks=[THREE_RUNS],
                facts=[{"id": "F1", "kind": "measured", "command": "python tools/count.py"}])
    (about, ask), = asked(spec, "absent-fields", moment="spec").items()
    assert (about, ask.who) == ("plan", "planner")
    for field in ("dependencies", "sprint[0].sources", "sprint[0].session[0].gates", "items[0].forbids", "facts[0].tool"):
        assert f"{field}, when " in ask.seen, field
    for field in ("parallel_pairs", "items[1].forbids", "scope", "times"):
        assert field not in ask.seen, field
    assert asked(dict(spec, answers=[answer("absent-fields", "plan", "none holds")]), "absent-fields", moment="spec") == {}
    two = dict(spec, sprints=[*spec["sprints"], dict(spec["sprints"][0], number=2)])
    seen = asked(two, "absent-fields", moment="spec")["plan"].seen
    assert "parallel_pairs, when " in seen and "items[0].scope, when " in seen
    assert asked(dict(spec, spec_version=1), "absent-fields", moment="spec") == {}


def test_a_fact_that_a_task_creates_and_a_postponed_finding_are_listed(project):
    spec = plan(item("D1", "Later.", kind="deferral"), item("D2", "Later.", kind="deferral", source={"path": "Reviews/one.md", "part": "## Rows"}),
                tasks=[changed(new="LIMIT = 40\n")], facts=[{"id": "F1", "kind": "name", "value": "LIMIT"}, {"id": "F2", "kind": "name", "value": "CEILING"}])
    seen = asked(spec, "absent-fields", moment="spec")["plan"].seen
    assert "facts[0].made_by" in seen and "facts[1].made_by" not in seen
    assert "items[0].finding" in seen and "items[1].finding" not in seen


# --- rule-binds ---

RULED = {"repos": [{"path": ".", "rules": ["docs/style.md"]}]}


def test_a_rule_file_of_the_config_that_no_check_names_owes_rule_binds(project):
    ask = owes("rule-binds", output("docs/rows.md"), config=RULED)["docs/style.md"]
    assert "docs/style.md" in ask.words and ask.who == "session author"
    named = {**output("docs/rows.md"), **criterion(checks=[{"command": "python tools/lint.py --rules docs/style.md"}])}
    assert owes("rule-binds", named, config=RULED) == {}
    assert owes("rule-binds", output("docs/rows.md")) == {}
    other = {"repos": [{"path": "web", "rules": ["docs/style.md"]}]}
    assert owes("rule-binds", output("docs/rows.md"), config=other) == {}
    gated = {"repos": [{"path": ".", "rules": ["docs/style.md"], "gates": [{"kind": "lint", "command": "python tools/lint.py docs/style.md"}]}]}
    assert owes("rule-binds", output("docs/rows.md"), config=gated) == {}
    longer = {**output("docs/rows.md"), **criterion(checks=[{"command": "grep -c x docs/old-style.md"}])}
    assert owes("rule-binds", longer, config=RULED)


def test_rule_binds_names_a_step_and_a_check_or_says_why_it_binds_none(project):
    task = {**output("docs/rows.md"), **step(), **criterion(checks=[{"id": "K1", "command": "grep -c x docs/rows.md"}])}

    def left(text):
        return owes("rule-binds", answered(task, "rule-binds", "docs/style.md", text), config=RULED)

    for text in ("binds no step because the page holds no prose", "step 1, and the check K1 fails", "Step 1; C1 fails when a row has no date"):
        assert left(text) == {}, text
    for text in ("none", "binds no step", "step 1", "step 7, and the check K1 fails", "the check K1 fails", "step 1, and the check K9 fails"):
        assert left(text), text


def test_one_answer_holds_for_the_tasks_of_a_session_with_the_same_kinds_of_output(project):
    page, code = output("docs/rows.md"), output("tools/rows.py")
    done = answered(page, "rule-binds", "docs/style.md", "binds no step because the page holds no prose")
    assert owes("rule-binds", done, output("docs/more.md"), config=RULED) == {}
    left = owes("rule-binds", done, code, config=RULED)["docs/style.md"]
    assert "LDG-S01-01-02" in left.seen and "LDG-S01-01-01" not in left.seen
    spec = plan(tasks=[done])
    spec["sprints"][0]["sessions"].append({"number": 2, "tasks": [dict(page, number=1)]})
    assert "LDG-S01-02-01" in asked(spec, "rule-binds", RULED)["docs/style.md"].seen


@pytest.mark.parametrize("scope,binds", [(None, True), ("plan", True), ("S01", True), ("S01-01", True), ("S02", False), ("S01-02", False)])
def test_a_constraint_in_scope_owes_rule_binds(project, scope, binds):
    rule = item("G1", "Never write a total.", kind="constraint", **({"scope": scope} if scope else {}))
    assert bool(owes("rule-binds", step(), items=[rule])) is binds
    assert owes("rule-binds", criterion(covers=["G1"]), items=[rule]) == {}
    assert owes("rule-binds", step(covers=["G1"]), items=[dict(rule, kind="decision")]) == {}


@pytest.mark.parametrize(("name", "scope", "first", "second"), [
    ("S01-02.G9", None, False, True), ("S01-01.G9", None, True, False), ("G9", None, True, True), ("S01-02.G9", "plan", True, True), ("S02-01.G9", None, False, False)])
def test_an_item_of_one_session_asks_only_the_tasks_of_that_session(project, name, scope, first, second):
    rule = item(name, "Never write a total.", kind="guardrail", **({"scope": scope} if scope else {}))
    spec = plan(rule, tasks=[step()])
    sessions = spec["sprints"][0]["sessions"]
    sessions.append({**json.loads(json.dumps(sessions[0])), "number": 2})
    seen = "".join(ask.seen for ask in pq.owed(spec, "tasks", config={}) if ask.id == "rule-binds")
    assert ("LDG-S01-01-01" in seen, "LDG-S01-02-01" in seen) == (first, second)


def test_a_constraint_on_reading_shows_the_reads_of_the_task(project):
    reads = step(reads=[{"path": "docs/secret.md"}])
    assert "docs/secret.md" in owes("rule-binds", reads, items=[item("G1", "Read no bank file.", kind="guardrail")])["items[0]"].seen
    assert "docs/secret.md" not in owes("rule-binds", reads, items=[item("G1", "Write no total.", kind="guardrail")])["items[0]"].seen


def test_a_gate_of_the_session_that_names_the_rule_settles_rule_binds(project):
    spec = plan(item("G1", "Write no total.", kind="guardrail"), tasks=[step()])
    for before, open_ in (("LDG-S01-01-01", False), ("session end", False), ("LDG-S01-01-02", True)):
        spec["sprints"][0]["sessions"][0]["gates"] = [{"id": "A1", "before": before, "hands": "the pages that G1 speaks of", "outcomes": []}]
        assert bool(asked(spec, "rule-binds")) is open_, before


# --- whole-item ---

FLAG = item("D1", "Rename the flag and update its help text.")


def test_an_item_with_two_parts_whose_task_does_one_owes_whole_item(project):
    task = step("Rename the flag.", covers=["D1"])
    ask = owes("whole-item", task, items=[FLAG])["items[0]"]
    assert "Rename the flag and update its help text." in ask.words and "step 1: Rename the flag." in ask.words
    assert owes("whole-item", step("Rename the flag."), items=[FLAG]) == {}
    two = {"steps": [{"text": "Rename the flag.", "covers": ["D1"]}, {"text": "Write the help text.", "covers": ["D1"]}]}
    assert owes("whole-item", two, items=[FLAG]) == {}
    assert owes("whole-item", criterion(covers=["D1"]), items=[FLAG])


def test_whole_item_takes_none_or_a_missing_part_that_goes_back_to_the_planner(project):
    def left(text):
        return owes("whole-item", answered(step(covers=["D1"]), "whole-item", "items[0]", text), items=[FLAG])

    assert left("none") == {} and left("The help text, returned in caller_actions") == {}
    assert left("the help text")


@pytest.mark.parametrize("statement,expected", [
    ("Sort, print the rows.", True), ("The page and the head are new.", True), ("Keep 3 of 5 rows.", True), ("Keep three of 5 rows.", True),
    ("The brand is new.", False), ("Keep 3 rows.", False), ("Keep 1,000 rows.", False), ("D1 and D2 hold.", True), ("Follow D1 from D2.", False),
])
def test_a_comma_the_word_and_or_two_numbers_owe_whole_item(project, statement, expected):
    assert bool(owes("whole-item", step(covers=["D1"]), items=[item("D1", statement)])) is expected


def test_a_deliverable_whose_task_proves_a_number_that_it_does_not_name_owes_whole_item(project):
    def left(statement, task=None, kind="deliverable"):
        proof = task or criterion("The page has 40 rows.", covers=["D1"], checks=[{"command": "grep -c x a.md", "expect": ["40"]}])
        return owes("whole-item", proof, items=[item("D1", statement, kind=kind, tasks=["LDG-S01-01-01"])])

    assert "40" in left("The page of rows.")["items[0]"].seen
    assert left("The page of 40 rows.") == {}
    assert left("The page of rows.", kind="requirement") == {}
    assert left("The page of rows.", criterion("The page is new.", checks=[{"command": "test -e a.md", "expect": ["exit 0", "1"]}])) == {}
    assert left("The page of rows.", criterion("It takes less than 9 seconds."))
    assert left("The page of rows.", criterion("It takes less than 9 seconds.", covers=["D2"])) == {}


# --- fact-moved ---

COPY = "plans/Ledger/Sprint-01-Rows/Session-01-Rows/LDG-S01-01-Fields.json"


def built(spec, root, name=COPY):
    """Store the fields copy of the first session of a project at `root`, as a build does."""
    spec = json.loads(json.dumps(spec))
    add_file(name, pf.session_copy(spec, spec["sprints"][0]["sessions"][0], root=root))


def limit(value=3, tasks=(), items=(), **more):
    return plan(*items, tasks=tasks or [step("Keep {fact:F1} rows."), step()], facts=[{"id": "F1", "kind": "value", "value": value}], **PLACES, **more)


def test_a_fact_with_another_value_than_in_the_last_copy_owes_fact_moved_at_each_place(project, tmp_path):
    both = [{**step("Keep {fact:F1} rows."), **criterion("It has {fact:F1} rows.")}, step()]
    items = [item("D1", "Keep {fact:F1} rows.")]
    assert asked(limit(tasks=both), "fact-moved", CONFIG) == {}, "a session without a copy owes nothing"
    built(limit(tasks=both, items=items), tmp_path)
    assert asked(limit(tasks=both, items=items), "fact-moved", CONFIG) == {}
    found = asked(limit(5, tasks=both, items=items), "fact-moved", CONFIG)
    assert set(found) == {f"{FIRST}.steps[0]", f"{FIRST}.criteria[0]", "items[0]"}
    assert "The value of F1 was 3 and is 5." in found["items[0]"].words
    both[0]["answers"] = [answer("fact-moved", about, "It holds, because the page is longer") for about in ("steps[0]", "criteria[0]", "items[0]")]
    assert asked(limit(5, tasks=both, items=items), "fact-moved", CONFIG) == {}
    built(limit(tasks=both, items=items), tmp_path)
    assert asked(limit("3", tasks=both, items=items), "fact-moved", CONFIG) == {}, "the same value in another spelling"
    built(limit(5, tasks=both, items=items), tmp_path)
    assert set(asked(limit(6, tasks=[dict(both[0], answers=[])], items=items), "fact-moved", CONFIG)) == set(found)


def test_a_fact_that_moves_behind_another_fact_is_found(project, tmp_path):
    def spec(value):
        rows = limit(value, tasks=[step("Run {fact:F2}.")])
        return dict(rows, facts=[*rows["facts"], {"id": "F2", "kind": "text", "value": "head -n {fact:F1} a.md"}])

    built(spec(3), tmp_path)
    assert "F1" in asked(spec(5), "fact-moved", CONFIG)[f"{FIRST}.steps[0]"].seen


OPEN_POINT = "# Plan\n\nIt is open whether D12 keeps the old rows.\n\nThe rows are sorted.\n"


@pytest.mark.parametrize("place", ["plans/Plan-Build/Ledger/LDG-bodies-plan.md", "plans/Ledger/LDG-Master-Plan.md", "design.md"])
def test_a_decision_that_settles_a_point_which_the_plan_still_calls_open_owes_fact_moved(project, place, tmp_path):
    add_file(place, OPEN_POINT)

    def spec(*items):
        return plan(*items, tasks=[step()], design=["design.md"], **PLACES)

    decision = item("D12", "Drop the old rows.", kind="decision")
    assert asked(spec(decision), "fact-moved", CONFIG) == {}, "nothing was built before"
    built(spec(), tmp_path)
    (about, ask), = asked(spec(decision), "fact-moved", CONFIG).items()
    assert about.startswith(f'{place} "It is open whether D12') and "Drop the old rows." in ask.seen
    done = spec(decision)
    done["sprints"][0]["sessions"][0]["tasks"][0]["answers"] = [answer("fact-moved", about, "No: the paragraph goes")]
    assert asked(done, "fact-moved", CONFIG) == {}
    built(spec(decision), tmp_path)
    assert asked(spec(decision), "fact-moved", CONFIG) == {}
    assert list(asked(spec(dict(decision, statement="Keep the old rows.")), "fact-moved", CONFIG)) == [about]
    question = item("D12", "Do the old rows stay?", kind="question")
    built(spec(question), tmp_path)
    assert "yes" in asked(spec(dict(question, answer="yes")), "fact-moved", CONFIG)[about].seen


def test_a_generated_pair_of_a_plan_file_is_no_paragraph(project, tmp_path):
    pair = "<!-- from: criteria -->\n- [ ] D12: Keep the old rows.\n\n- [ ] D12: Twice.\n<!-- /from: criteria -->"

    def spec(statement):
        return plan(item("D12", statement, kind="decision"), tasks=[step()], **PLACES)

    built(spec("Keep the old rows."), tmp_path)
    for end in ("\n", "\r\n"):
        add_file("plans/Ledger/LDG-Master-Plan.md", f"# Plan\n\n{pair}\n".replace("\n", end))
        assert asked(spec("Drop the old rows."), "fact-moved", CONFIG) == {}
    add_file("plans/Ledger/LDG-Master-Plan.md", f"# Plan\n\nD12 ends it.\n\n{pair}\n")
    (about,) = asked(spec("Drop the old rows."), "fact-moved", CONFIG)
    assert "D12 ends it." in about


def test_a_paragraph_shares_a_path_or_a_name_with_a_moved_item(project, tmp_path):
    add_file("plans/Plan-Build/Ledger/LDG-notes.md", "Look at `load_rows` first.\n\nThe file docs/rows.md is old.\n\nD120 is far.\n\nNothing here.\n")
    built(plan(tasks=[step()], **PLACES), tmp_path)
    found = asked(plan(item("D12", "Drop `load_rows` from docs/rows.md."), tasks=[step()], **PLACES), "fact-moved", CONFIG)
    assert [about.partition(' "')[2] for about in found] == ['Look at `load_rows` first."', 'The file docs/rows.md is old."']


def test_a_fields_copy_that_is_no_json_is_reported(project):
    add_file(COPY, "{")
    with pytest.raises(OSError, match="Build the plan again"):
        asked(limit(), "fact-moved", CONFIG)


# --- like-neighbor ---

METHODS = "class TestRows:\n    def test_one(self):\n        assert 1\n\n    def test_two(self):\n        assert 2\n        assert 3\n"
NEW_TEST = "def test_three():\n    assert 3\n"


def test_a_new_test_function_beside_the_methods_of_a_class_owes_like_neighbor(project):
    add_file("tests/test_rows.py", METHODS)
    task = changed(home="tests/test_rows.py", new=NEW_TEST, after='"assert 3"')
    ask = owes("like-neighbor", task)[f"{FIRST}.changes[0]"]
    assert "`test_two`" in ask.words and "3 lines" in ask.words and "method of the class TestRows" in ask.words
    first = changed(home="tests/test_rows.py", new=NEW_TEST, after='"assert 1"')
    assert "`test_one`" in owes("like-neighbor", first)[f"{FIRST}.changes[0]"].words

    def left(text):
        return owes("like-neighbor", answered(task, "like-neighbor", "changes[0]", text))

    assert left("test_two, and it stands outside the class because it needs no setup") == {}
    for text in ("the last one", "test_two", "none"):
        assert left(text), text


def test_like_neighbor_needs_an_add_and_two_parts_of_the_same_kind(project):
    add_file("tests/test_rows.py", METHODS)
    add_file("tests/test_one.py", "def test_one():\n    pass\n\n\ndef rows():\n    pass\n")
    assert owes("like-neighbor", changed("change text", "tests/test_rows.py", old="assert 1", new=NEW_TEST)) == {}
    assert owes("like-neighbor", changed(home="tests/test_one.py", new=NEW_TEST)) == {}
    assert owes("like-neighbor", changed(home="tests/test_rows.py", new="def rows():\n    pass\n")) == {}
    assert owes("like-neighbor", changed(home="tests/test_rows.py", new="test_three"))


def test_a_new_heading_prompt_and_file_owe_like_neighbor(project):
    add_file("docs/guide.md", "# Guide\n\n## Rows\n\nOne.\n\n## Totals\n\nTwo.\n\nAskUserQuestion: which row?\n\nAskUserQuestion: which total?\n")
    add_file("docs/more.md", "# More\n")
    heading = owes("like-neighbor", changed(home="docs/guide.md", new="## Sums\n\nThree.\n", after="## Rows"))[f"{FIRST}.changes[0]"]
    assert "`Rows`" in heading.words
    assert "which total" in owes("like-neighbor", changed(home="docs/guide.md", new="AskUserQuestion: which sum?"))[f"{FIRST}.changes[0]"].words
    assert "docs/more.md" in owes("like-neighbor", output("docs/new.md"))[f"{FIRST}.outputs[0]"].words
    for name in ("test_a", "test_b", "tools_z"):
        add_file(f"tests/{name}.py", "x = 1\n")
    assert "tests/test_b.py" in owes("like-neighbor", output("tests/test_c.py"))[f"{FIRST}.outputs[0]"].words
    assert owes("like-neighbor", output("docs/new.txt")) == {} and owes("like-neighbor", output("docs/more.md", "edit")) == {}


def test_one_answer_holds_for_all_new_parts_of_one_kind_in_one_file(project):
    add_file("docs/one.md", "One.\n")
    add_file("docs/two.md", "Two.\n")
    first = output("docs/new.md")
    assert list(owes("like-neighbor", first, output("docs/newer.md"))) == [f"{FIRST}.outputs[0]"]
    second = answered(output("docs/newer.md"), "like-neighbor", "outputs[0]", "two.md, and it departs in nothing")
    assert owes("like-neighbor", first, second) == {}


def test_a_new_part_with_fewer_checks_than_its_neighbor_shows_the_missing_ones(project):
    add_file("tools/one.py", "def one():\n    return 1\n")
    add_file("tools/two.py", "def two():\n    return 2\n\n\ndef three():\n    return 3\n")
    add_file("tests/test_two.py", "from tools.two import three\n\n\ndef test_three():\n    assert three() == 3\n")
    add_file("tests/test_budget.py", 'FILES = ["tools/two.py"]\n')
    seen = owes("like-neighbor", output("tools/zero.py"))[f"{FIRST}.outputs[0]"].seen
    assert "tests/test_budget.py" in seen
    seen = owes("like-neighbor", changed(home="tools/two.py", new="def four():\n    return 4\n"))[f"{FIRST}.changes[0]"].seen
    assert "tests/test_two.py" in seen and "tests/test_budget.py" not in seen
    checked = {**changed(home="tools/two.py", new="def four():\n    return 4\n"), **criterion(checks=[{"command": "pytest tests/test_two.py"}])}
    assert "tests/test_two.py" not in owes("like-neighbor", checked)[f"{FIRST}.changes[0]"].seen


# --- branches ---

BRANCHING = design(answers={"cases": "| Input | From | Result |\n|---|---|---|\n| accepted: a row | made up because none exists | kept |\n"})


def test_a_change_of_code_that_no_design_part_with_cases_covers_owes_branches(project):
    project(BRANCHING)
    project(design(), "bare.md")
    about = f"{FIRST}.changes[0].cases"
    task = changed("change text", old="rows = 3", new="rows = read()")
    assert about in owes("branches", task)
    assert owes("branches", changed("change text", old="rows = 3", new="rows = read()", design="add_rows"), design=["design.md"]) == {}
    assert owes("branches", changed("change text", old="rows = 3", new="rows = read()", design="add_rows"), design=["bare.md"])
    decided = item("D1", "It adds two numbers.", source={"path": "design.md", "part": "### add_rows"}, tasks=["LDG-S01-01-01"])
    assert owes("branches", task, design=["design.md"], items=[decided]) == {}


@pytest.mark.parametrize("task,expected", [
    (changed("change text", "docs/a.md", old="a", new="b"), False), (changed("rename", old="load_x", new="read_x"), False), (changed("move", old="load_x", new="b.py"), False),
    (changed("change text", "tests/test_a.py", old="a", new="b"), False), (changed("remove", old="load_x"), True), (changed("change setting", old="a", new="b"), True),
])
def test_only_a_change_of_what_code_does_owes_branches(project, task, expected):
    assert bool(owes("branches", task)) is expected


def test_a_named_condition_needs_its_case(project):
    def left(text=None, *cases):
        task = changed("change text", old="a", new="b", **({"cases": list(cases)} if cases else {}))
        return owes("branches", answered(task, "branches", "changes[0].cases", text) if text else task)

    empty = {"given": "an empty file", "kind": "fails", "result": "exit 2"}
    assert left(None, empty) == {} and left("none because only a comment moves") == {}
    assert left("an empty file") and left("none")
    assert left("an empty file", empty) == {} and left("It refuses: an empty file.", empty) == {}
    ask = left("an empty file; a missing key", empty)[f"{FIRST}.changes[0].cases"]
    assert ask.missing == ("a case in `changes[].cases` for `a missing key`",)
    assert left("an empty file, a missing key", empty)[f"{FIRST}.changes[0].cases"].missing == ask.missing
    assert left("It stops at an empty file", empty) == {}


# --- rollback ---

@pytest.mark.parametrize("task", [
    changed("change text", old="a", new="with db.transaction():"), changed("change text", home="tests/test_a.py", old="a", new="db.rollback()"),
    changed("change text", old="a", new="b", cases=[{"given": "a savepoint", "kind": "works", "result": "kept"}]),
    changed("change text", home="tools/store.py", old="a", new="b"), {**step(), **criterion(checks=[{"command": "pytest tests/test_store.py"}])},
    changed("change text", old="a", new="session.beginTransaction()"), changed("change text", old="a", new="db.roll_back()"),
])
def test_a_test_a_case_or_a_tested_file_with_a_rollback_owes_rollback(project, task):
    add_file("tools/store.py", "def save():\n    db.savepoint()\n")
    add_file("tests/test_store.py", "def test_save():\n    db.ROLLBACK()\n")
    assert list(owes("rollback", task)) == [FIRST]
    assert owes("rollback", answered(task, "rollback", "task", "save() commits once, and the fixture rolls it back")) == {}
    assert owes("rollback", answered(task, "rollback", "task", "none"))


def test_a_task_without_a_rollback_owes_none(project):
    add_file("tools/store.py", "def save():\n    db.commit()\n")
    for task in (changed("change text", "tools/store.py", old="a", new="b"), changed("change text", "docs/a.md", old="a", new="one transaction"), step("Roll back.")):
        assert owes("rollback", task) == {}


# --- described-where ---

def test_a_changed_default_whose_help_text_is_no_output_owes_described_where(project):
    add_file("docs/help.md", "The limit is five by default.\n")
    task = changed("change setting", "tools/config.yaml", old="limit: 5", new="limit: 9", search="limit: 5")
    about = f"{FIRST}.changes[0]"
    assert about in owes("described-where", task)

    def left(text, **more):
        return owes("described-where", answered({**task, **more}, "described-where", "changes[0]", text))

    assert left("none") == {} and left("`limit is five`") == {}
    ask = left("`limit is five`; docs/help.md")[about]
    assert ask.missing == ("`docs/help.md` in `outputs`, or in `dismiss` of the change",)
    assert left("docs/help.md", outputs=[*task["outputs"], {"path": "docs/help.md", "action": "edit"}]) == {}
    for path in ("docs/help.md", "docs/"):
        assert left("docs/help.md", changes=[{**task["changes"][0], "dismiss": [{"path": path, "why": "It is frozen"}]}]) == {}
    assert left("")


@pytest.mark.parametrize("kind,expected", [("add", False), ("copy", False), ("design", False), ("rename", True), ("remove", True), ("change text", True)])
def test_only_a_change_that_owes_search_owes_described_where(project, kind, expected):
    assert bool(owes("described-where", changed(kind, old="a", new="b"))) is expected


@pytest.mark.parametrize("text,found", [
    ("none", ([], [])), ("None, because nothing names it.", ([], [])), ("`limit is five`, `max[_ ]rows`", (["limit is five", "max[_ ]rows"], [])),
    ("docs/help.md, docs/more.md and `five rows`", (["five rows"], ["docs/help.md", "docs/more.md"])), ("`docs/help.md`", ([], ["docs/help.md"])),
    ("five rows; the ceiling, max_rows", (["five rows", "the ceiling", "max_rows"], [])), ("None of the pages, only `five rows`", (["five rows"], [])),
    ("none because `five rows` stands only here", ([], [])), ("none; docs/help.md", ([], ["docs/help.md"])), ("- patterns: five rows\n- files: docs/help.md", (["five rows"], ["docs/help.md"])),
])
def test_an_answer_to_described_where_gives_patterns_and_files(text, found):
    assert po.described_in(text) == found


# --- roster ---

def test_a_new_file_in_a_folder_that_a_document_lists_owes_roster(project):
    for name in ("one", "two"):
        add_file(f"tools/{name}.py", "x = 1\n")
    add_file("README.md", "The tools are `one.py` and tools/two.py.\n")
    add_file("docs/single.md", "Only `one.py` counts.\n")
    add_file("docs/longer.md", "Not done-one.py and two.pyc.\n")
    about = f"{FIRST}.outputs[0]"
    for task in (output("tools/three.py"), output("tools/two.py", "delete"), output("tools/three.py", "move", moved_from="docs/three.py")):
        ask = owes("roster", task)[about]
        assert ask.words == "These documents list the files of tools/: README.md. Change each one, or say why it stays."
    add_file("web/one.py", "x = 1\n")
    add_file("tools/INDEX.md", "one.py, two.py\n")
    add_file("docs/web.md", "web/one.py and `../web/one.py`\n")
    assert "README.md, tools/INDEX.md." in owes("roster", output("tools/three.py"))[about].words, "another folder holds a file of the same name"
    Path("tools/INDEX.md").unlink()
    assert owes("roster", output("tools/one.py", "edit")) == {} and owes("roster", output("docs/three.py")) == {}
    both = {"outputs": [*output("tools/three.py")["outputs"], {"path": "README.md", "action": "edit"}]}
    assert owes("roster", both) == {}
    assert owes("roster", {**output("tools/three.py"), "changes": [{"kind": "add", "new": "x = 1", "dismiss": [{"path": "README.md", "why": "It lists two"}]}]}) == {}
    assert owes("roster", answered(output("tools/three.py"), "roster", "outputs[0]", "It shows two examples")) == {}
    assert owes("roster", answered(output("tools/three.py"), "roster", "outputs[0]", "none"))


def test_the_records_of_the_project_are_no_roster(project):
    for name in ("one", "two"):
        add_file(f"tools/{name}.py", "x = 1\n")
    add_file("plans/Old/OLD-Master-Plan.md", "tools/one.py and tools/two.py\n")
    assert owes("roster", output("tools/three.py"))
    assert owes("roster", output("tools/three.py"), config=CONFIG) == {}


@pytest.mark.parametrize("name", ["fields-S01-01.json", "build-spec.json", "bodies-S01-01.md", "answers.jsonl"])
def test_the_input_files_of_the_plan_itself_are_no_roster(project, name):
    for tool in ("one", "two"):
        add_file(f"tools/{tool}.py", "x = 1\n")
    abbrev = plan()["abbrev"]
    add_file(f"work/{abbrev}-{name}", "tools/one.py and tools/two.py\n")
    add_file("work/spec.json", "tools/one.py and tools/two.py\n")
    assert owes("roster", output("tools/three.py")) == {}
    add_file(f"{abbrev}-{name}", "tools/one.py and tools/two.py\n")
    add_file("README.md", "tools/one.py and tools/two.py\n")
    assert "of tools/: README.md." in next(iter(owes("roster", output("tools/three.py")).values())).words, "the folder of the project holds more than the plan"


# --- The registry ---

def test_the_nine_questions_are_in_the_registry():
    ids = {question.id for question in po.OMISSION_QUESTIONS}
    assert ids == {"absent-fields", "rule-binds", "whole-item", "fact-moved", "like-neighbor", "branches", "rollback", "described-where", "roster"}
    assert all(question in pq.QUESTIONS for question in po.OMISSION_QUESTIONS) and len({question.id for question in pq.QUESTIONS}) == 42
    assert [question.moment for question in po.OMISSION_QUESTIONS if question.id == "absent-fields"] == ["spec", "tasks"]
    assert {question.moment for question in po.OMISSION_QUESTIONS if question.id != "absent-fields"} == {"tasks"}


def test_a_session_of_version_1_owes_none_of_them(project):
    spec = plan(FLAG, tasks=[{**THREE_RUNS, **changed("change text", old="a", new="db.rollback()")}])
    assert {ask.id for ask in pq.owed(spec, "tasks", config={})} & {question.id for question in po.OMISSION_QUESTIONS}
    assert not {ask.id for moment in ("spec", "tasks") for ask in pq.owed(dict(spec, spec_version=1), moment, config={})} & {question.id for question in po.OMISSION_QUESTIONS}
