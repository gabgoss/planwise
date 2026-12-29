"""The questions of plan_questions.py about the spec of a plan: more cases of its sources, its conditions and its risk."""

import copy
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import plan_questions as pq
import pytest
import scaffold_plan as sp
import test_plan_questions
from test_plan_questions import (
    TASK,
    add_file,
    answer,
    asked,
    design,
    item,
    plan,
    quoting,
    result,
    risky,
)
from test_scaffold_plan import TEMPLATES, make_spec_2

project = test_plan_questions.project  # the fixture


# --- Risk ---

@pytest.mark.parametrize("code,expected", [
    ("shutil.rmtree(p)", "rm"), ("os.rmdir(p)", "rm"), ("os.removedirs(p)", "remove"), ("fs.rmSync(p)", "rm"), ("fs.unlinkSync(p)", "unlink"), ("db.deleteMany()", "delete"),
    ("db.bulkDelete(p)", "delete"), ("DropTable(p)", "drop"), ("path.unlink()", "unlink"), ("# overwritten each day", "overwrite"), ("db.DELETE_ROWS()", "delete"),
    ("text.removeprefix(p)", None), ("platform.confirm()", None), ("dropDown.open()", None), ("backdrop(p)", None), ("armRest(p)", None), ("rmse(p)", None),
])
def test_a_compound_call_that_destroys_owes_destructive(project, code, expected):
    project(design(text="It adds rows.", name="old_rows"))
    add_file("src/prune.py", f"{code}\n")
    found = asked(risky(), "destructive")
    assert found[TASK].seen == f"{expected} in src/prune.py" if expected else found == {}


def _export(**more):
    return {"agent": "Opus", "outputs": [{"path": "src/export.py", "action": "create"}], **more}


def test_destructive_finds_a_part_whose_answers_stand_beside_the_design(project):
    project("It exports rows.\n", "old.md")
    project("Design: old.md\n\n" + design(text="It deletes rows.", name="export"), "ans.md")
    for path, owed in (("old.md", True), ("ans.md", True), ("other.md", False)):
        one = item("D1", source={"path": path, "part": "## export"}, tasks=["LDG-S01-01-01"])
        assert bool(asked(plan(one, design=["old.md", "ans.md"], tasks=[_export()]), "destructive")) is owed, path
        change = _export(changes=[{"kind": "add", "design": f"{path}#export"}])
        assert bool(asked(plan(design=["old.md", "ans.md"], tasks=[change]), "destructive")) is owed, path


def test_destructive_reads_only_the_design_that_the_change_names(project):
    project(design(text="It adds rows.", name="export"), "a.md")
    project(design(text="It deletes rows.", name="export"), "b.md")
    for named, owed in (("a.md#export", False), ("a.md ## export", False), ("b.md#export", True), ("export", True), ("## export", True), ("b.md#other", False)):
        spec = plan(design=["a.md", "b.md"], tasks=[_export(changes=[{"kind": "add", "design": named}])])
        assert bool(asked(spec, "destructive")) is owed, named


@pytest.mark.parametrize("named,owed", [
    ("docs/d.md ## Purge job", True), ("d.md ## Purge job", True), ("the part ### Purge job", True), ("`d.md` ## `Purge job`", True), ("docs/d.md, the part ### Purge job", True),
    ("Purge job", True), ("./docs/d.md#Purge job", True), ("e.md ## Purge job", False), ("d.md ## Sort job", False), ("d.md", False), ("#", False), ("d.md ## Purge", False),
    ("d.md ## C# export", True), ("C# export", True),
])
def test_a_change_names_its_design_part_by_a_short_path_or_behind_a_sentence(project, named, owed):
    texts = {"Purge job": "It deletes rows.", "Sort job": "It adds rows.", "C# export": "It drops rows."}
    add_file("docs/d.md", "## Design Parts\n" + "".join(f"\n### {name}\n\n**Kind:** code\n\n{text}\n" for name, text in texts.items()))
    change = _export(changes=[{"kind": "add", "design": named}])
    assert bool(asked(plan(design=["docs/d.md"], tasks=[change]), "destructive")) is owed
    if "." not in named and "part" not in named:
        one = item("D1", source={"path": "docs/d.md", "part": named}, tasks=["LDG-S01-01-01"])
        assert bool(asked(plan(one, design=["docs/d.md"], tasks=[_export()]), "destructive")) is owed


@pytest.mark.parametrize("named,owed", [
    ('"Purge job"', True), ('`"Purge job"`', True), ("'Purge job'", True), ("\u201cPurge job\u201d", True), ('"### Purge job"', True), ('"docs/d.md ## Purge job"', True),
    ('docs/d.md "Purge job"', True), ('"docs/d.md"#"Purge job"', True), ("docs/d.md#`Purge job`", True), ('"Sort job"', False), ('e.md "Purge job"', False), ('"Purge"', False), ('""', False),
])
def test_a_change_may_quote_the_name_of_its_design_part(project, named, owed):
    add_file("docs/d.md", "## Design Parts\n\n### Purge job\n\n**Kind:** code\n\nIt deletes rows.\n\n### Sort job\n\n**Kind:** code\n\nIt adds rows.\n")
    assert bool(asked(plan(design=["docs/d.md"], tasks=[_export(changes=[{"kind": "add", "design": named}])]), "destructive")) is owed


# --- The sources ---

def test_the_form_of_a_design_owes_no_uncovered_source(project):
    for kind in pq.KINDS:
        project(f"# Design\n\n## Design Parts\n\n{pq.form(kind)}\n{pq.form_of_design()}")
        found = asked(plan(design=["design.md"]), "uncovered-source")
        text = pq.KIND_EXAMPLES[kind][1]
        assert list(found) and all(words.split('"')[1] in text for words in found), (kind, list(found))
        assert asked(plan(quoting("D1", text, path="design.md"), design=["design.md"]), "uncovered-source") == {}, kind


def test_a_text_outside_the_answers_of_a_design_owes_uncovered_source(project):
    text = design(text="It adds rows.\n\n- Print each total.", answers={"call-fails": "- error: it stops"}, whole={"open-choice": "none"})
    project("Design: old.md\n\nEach row is new.\n\n" + text + "\n## Limits\n\nNo row is lost.\n")
    found = " ".join(asked(plan(design=["design.md"]), "uncovered-source"))
    assert all(words in found for words in ("Each row is new.", "It adds rows.", "Print each total.", "No row is lost."))
    assert not any(words in found for words in ("old.md", "Kind", "it stops", "none"))
    project("**Kind:** a ledger\n", "design.md")
    assert asked(plan(design=["design.md"]), "uncovered-source")


def test_an_item_about_a_design_covers_the_file_with_its_answers(project):
    project("Sum the rows.\n", "old.md")
    project("Design: old.md\n\n" + design(text="It adds rows.", name="export"), "ans.md")
    items = [quoting("D1", "Sum the rows.", path="old.md"), item("D2", "It adds rows.", source={"path": "old.md", "part": "## export"})]
    assert asked(plan(*items, design=["old.md", "ans.md"]), "uncovered-source") == {}
    assert asked(plan(items[0], design=["old.md", "ans.md"]), "uncovered-source")


def test_quoted_words_that_a_sprint_leaves_to_a_later_plan_are_settled(project):
    project("Print each invoice.\n\nSort the rows.\n", "r.md")
    for part, left in (('"Print each invoice."', ["Sort"]), ("Print each invoice.", ["Sort"]), ("whole file", []), ('"Print no invoice."', ["Print", "Sort"])):
        spec = plan()
        spec["sprints"][0]["sources"] = [{"path": "r.md", "part": part, "left_to": "the next plan"}]
        assert [about.split('"')[1].split()[0] for about in asked(spec, "uncovered-source")] == left, part


@pytest.mark.parametrize("part,left", [
    ("## Totals", ["Draw"]), ("Totals", ["Draw"]), ("`Totals`", ["Draw"]), ("totals ", ["Draw"]), ('"Totals"', ["Draw", "Print", "Mail"]), ("Sort the totals.", ["Draw", "Print", "Mail"]),
    ("## Sort the totals.", ["Draw", "Print", "Sort", "Mail"]), ("#", ["Draw", "Print", "Sort", "Mail"]), ("## Empty", ["Draw", "Print", "Sort", "Mail"]), ("Empty", ["Draw", "Print", "Sort", "Mail"]),
])
def test_a_heading_typed_without_its_mark_leaves_its_whole_section_to_a_later_plan(project, part, left):
    project("# Wishes\n\n- Draw an empty line.\n\n## Totals\n\n- Print each invoice.\n- Sort the totals.\n- Mail it out.\n\n## Empty\n", "r.md")
    spec = plan()
    spec["sprints"][0]["sources"] = [{"path": "r.md", "part": part, "left_to": "the next plan"}]
    assert [about.split('"')[1].split()[0] for about in asked(spec, "uncovered-source")] == left


@pytest.mark.parametrize("part,left", [
    ("Print the C# totals.", ["Print each", "Mail it", "Sum up"]), ("the C# totals", ["Print each", "Mail it", "Sum up"]), ("Use C# Totals", ["Print the", "Print each", "Mail it", "Sum up"]),
    ("See #Totals", ["Print the", "Print each", "Mail it", "Sum up"]), ("#Totals", ["Print the", "Print each", "Mail it", "Sum up"]), ("## Totals", ["Print the", "Sum up"]),
    ("r.md#Totals", ["Print the", "Sum up"]), ("`r.md` ## Totals", ["Print the", "Sum up"]), ("`## Totals`", ["Print the", "Sum up"]), ("the part ## Totals", ["Print the", "Sum up"]),
    ("Sums", ["Print the", "Print each", "Mail it", "Sum up"]), ("Rows", ["Print the", "Print each", "Mail it", "Sum up"]), ("## Rows", ["Print the", "Print each", "Mail it"]),
    ("\u201cTotals\u201d", ["Print each", "Mail it", "Sum up"]), ("`#Totals`", ["Print the", "Print each", "Mail it", "Sum up"]),
])
def test_a_number_sign_inside_a_word_opens_no_heading_and_a_unit_goes_before_a_heading(project, part, left):
    project("- Print the C# totals.\n- Rows\n\n## Totals\n\n- Print each invoice.\n- Mail it out.\n\n## Rows\n\n- Sum up.\n", "r.md")
    spec = plan(quoting("D1", "Rows", path="r.md"))
    spec["sprints"][0]["sources"] = [{"path": "r.md", "part": part, "left_to": "the next plan"}]
    assert [" ".join(about.split('"')[1].rstrip(".").split()[:2]) for about in asked(spec, "uncovered-source")] == left


# --- Conditions and their facts ---

def test_each_cited_fact_is_compared_with_its_own_result(project):
    facts = [{"id": name, "kind": "measured", "command": f"ls {name}"} for name in "AB"]
    runs = [{"id": "A", "output": "x", "exit": 0}, {"id": "B", "output": "0", "exit": 1}]
    for text, holds in (("{fact:A} holds when exit 0; {fact:B} holds when = 0", True), ("{fact:A} holds when exit 0, {fact:B} holds when = 3", False),
                        ('{fact:A} holds when has "x"; {fact:B} holds when has "0"', True), ('{fact:A} holds when has "0"; {fact:B} holds when has "0"', False),
                        ("{fact:B} holds when >= 0; {fact:B} holds when <= 3; {fact:A} holds when exit 0", True), ("{fact:A} holds when exit 0; see {fact:B}", True),
                        ("{fact:A} and {fact:B}: each holds when exit 0", False)):
        ask = result(runs=runs, text=f"stop; {text}", facts=facts, tasks=["LDG-S01-01-01"])
        assert (ask.missing == ()) is holds, text
    runs = [{"id": "A", "output": "1", "exit": 0}, {"id": "B", "output": "9", "exit": 0}]
    for text, holds in (("{fact:B} is only the total. {fact:A} holds when = 1", True), ("{fact:B} is only the total and {fact:A} holds when = 1", True),
                        ("{fact:B}\n\n{fact:A} holds when = 1", True), ("{fact:A} is v1.5 and holds when = 1", True), ("{fact:A} and {fact:B} hold it, which holds when = 1", False),
                        ("`{fact:A}`, `{fact:B}` holds when = 1", False), ("{fact:A}, or {fact:B} holds when = 1", False), ("It holds when = 1. See {fact:A} and {fact:B}", False)):
        assert (result(runs=runs, text=f"stop. {text}", facts=facts, tasks=["LDG-S01-01-01"]).missing == ()) is holds, text
    for text in ("{fact:A} holds when exit 0; {fact:B} holds when it is there", "{fact:C} holds when exit 0; {fact:A}"):
        assert "holds when <result>" in result(runs=runs, text=f"stop; {text}", facts=facts).missing[0], text


def test_a_fact_in_the_event_of_a_state_needs_no_result(project):
    facts = [{"id": name, "kind": "measured", "command": f"ls {name}"} for name in "AB"]
    text = "stop; {fact:A} holds when >= 1; starts: the merge; ends: the release that {fact:B} lists"
    assert result("Keep the old route when a client uses it, until the release", text=text, facts=facts).missing == ()


@pytest.mark.parametrize("text,settled", [
    ("{fact:A} (the routes) and {fact:B} (the tests): each holds when = 1", False), ("{fact:A} and also {fact:B} holds when = 1", False), ("{fact:A} & {fact:B} holds when = 1", False),
    ("{fact:A}, the routes, and {fact:B} holds when = 1", False), ("{fact:A} with {fact:B} holds when = 1", False), ("{fact:A}; {fact:B}: each holds when = 1", False),
    ("{fact:B} holds when = 1. So does {fact:A}.", False), ("{fact:A}, e.g. the routes, and {fact:B} holds when = 1", False), ("{fact:A} beside {fact:B} holds when = 1. {fact:B} holds when = 1", False),
    ("{fact:A} is only the first and {fact:B} the second: each holds when = 1", False), ("see {fact:A} with {fact:B}: each holds when = 1", False),
    ("{fact:A} is only the total. {fact:B} holds when = 1", True), ("The total is {fact:A}! {fact:B} holds when = 1", True), ("{fact:B} holds when = 1. See {fact:A}.", True),
    ("{fact:B} holds when same as {fact:A}", True),
    ("see {fact:A} for all routes; {fact:B} holds when = 1", True), ("{fact:A} is only the total of all rows, and {fact:B} holds when = 1", True),
    ("{fact:B} holds when = 1; see {fact:A}, which counts both files", True), ("{fact:A} is just a sum of each file and {fact:B}: both holds when = 1", False),
    ("{fact:B} holds when = 1; starts: the merge; ends: the release that {fact:A} lists", True), ("{fact:B} holds when = 1, starts: the merge that {fact:A} lists, ends: noon", True),
    ("starts: {fact:A}; ends: noon; {fact:B} holds when = 1", True), ("{fact:B} holds when = 1; {fact:A}: 9 rows", False), ("starts: the merge; {fact:A} & {fact:B} holds when = 9", False),
    ("ends: noon; {fact:A} with {fact:B} holds when = 1", False),
    ("{fact:A} (the routes) holds when = 9 and {fact:B} (the tests) holds when = 1", True), ("{fact:A} holds when = 9, and also {fact:B} holds when = 1", True),
])
def test_a_cited_fact_without_a_result_is_never_silent(project, text, settled):
    facts = [{"id": name, "kind": "measured", "command": f"ls {name}"} for name in "AB"]
    runs = [{"id": "A", "output": "9", "exit": 0}, {"id": "B", "output": "1", "exit": 0}]
    assert (result(runs=runs, text=f"stop. {text}", facts=facts, tasks=["LDG-S01-01-01"]).missing == ()) is settled


def test_a_word_between_two_facts_joins_them_to_one_result(project):
    facts = [{"id": name, "kind": "measured", "command": f"ls {name}"} for name in "AB"]
    runs = [{"id": name, "output": "1", "exit": 0} for name in "AB"]
    for between in (" (the routes) and ", " and also ", " & ", ", ", " as well as ", "` (the routes), `"):
        assert result(runs=runs, text=f"stop. {{fact:A}}{between}{{fact:B}} (the tests): each holds when = 1", facts=facts, tasks=["LDG-S01-01-01"]).missing == (), between


# --- Wrong forms and long texts ---

def _paths(value, at=()):
    """The path of each value of a spec."""
    below = value.items() if isinstance(value, dict) else enumerate(value) if isinstance(value, list) else ()
    return [found for key, held in below for found in ((*at, key), *_paths(held, (*at, key)))]


@pytest.mark.parametrize("moment", pq.MOMENTS)
def test_no_wrong_value_of_a_spec_ends_in_a_traceback(project, moment):
    project(design(text="It deletes rows.", name="old_rows"))
    project("# Guide\n\n## Rows\n\n- Print each `row_key`.\n\n| Id | Status |\n|---|---|\n| R1 | open |\n", "guide.md")
    note = "Sprint-01-Rows/Session-01-Sort/Outputs/note.md"
    add_file(note, "## Totals\n")
    check = {"id": "C1.1", "command": "grep -c x guide.md", "method": "Read it", "expect": ["same as {claim:K1}"]}
    task = {
        "title": "Sort before the count", "agent": "Opus", "agent_reason": "It is exact.", "shell": "bash",
        "outputs": [{"path": "src/rows.py", "action": "edit", "made_by": "python a.py", "split": ["src/rows-2.py"], "holds": [{"kind": "column", "name": "Status 1", "from": "step 1: guide.md"}]},
                    {"path": "Outputs/note.md", "action": "create", "names_from": "{fact:A}", "endings": [".md"], "holds": [{"kind": "status", "name": "## Days", "from": "step 1"}]}],
        "steps": [{"text": "See `row_key` in guide.md ## Rows if task 2 is done.", "if_fails": "Stop.", "fail_status": "PARTIAL", "covers": ["D1"], "checks": ["C1"],
                   "runs": [{"command": "python b.py > x.md", "shell": "bash"}], "reads": [{"path": "guide.md", "part": "## Rows", "for": "The key", "only_if": ["open"]}]},
                  {"text": "Read it.", "reads": [{"path": note, "part": "## Days"}, {"path": "guide.md", "part": "## Days"}]}],
        "criteria": [{"id": "C1", "text": "All rows are new.", "covers": ["D1"], "items": ["a"], "items_from": "ls", "checks": [check], "outcomes": [{"value": "a", "then": "stop"}]}],
        "changes": [{"kind": "add", "new": "## Days 2\n\nYou will see it.", "old": "a b", "after": "x", "design": "old_rows", "home": ["src/rows.py"], "step": 1, "cases": [{"test": "t"}], "keeps_from": "a.md"}],
        "claims": [{"id": "K1", "command": "ls", "statement": "x"}], "facts": [{"id": "F", "kind": "set", "value": ["a"]}], "effects": [{"step": 2, "kind": "live", "before": ["x"]}],
        "takes": [{"kind": "scratch", "name": "x"}], "verdicts": [{"name": "x", "evidence": ["a.md"]}], "answers": [answer("left-open", "task", "none")]}
    whole = plan(item("D1", "Print each row when {fact:A} holds until noon", source={"path": "guide.md", "part": "## Rows"}, tasks=["LDG-S01-01-01"], reason="It is.", reason_from="guide.md"),
                 item("D2", "Tell it.", kind="deliverable"), design=["design.md"], requirements="guide.md", facts=[{"id": "A", "kind": "measured", "command": "ls", "outcomes": [{"value": "x", "then": "stop"}]}],
                 answers=[answer("other-branch", "items[0]", "stop; {fact:A} holds when = 1; starts: a; ends: b"), answer("uncovered-source", "guide.md ## Rows", "none")], tasks=[task, task])
    whole["sprints"][0].update(name="Rows", sources=[{"path": "guide.md", "part": "## Rows", "left_to": "x"}])
    whole["sprints"][0]["sessions"][0].update(name="Sort", objective="Sort, then count", spec_version=2, gates=[{"id": "G1", "hands": "x", "outcomes": [{"value": "a", "then": "stop"}]}])
    whole["sprints"][0]["sessions"].append({"number": 2, "spec_version": 1, "tasks": [{"number": 1, "outputs": ["Outputs/a.md"]}]})
    whole["sprints"].append({"number": 2, "sessions": [{"number": 1, "tasks": [task]}]})
    runs = [{"id": "A", "output": "1", "exit": 0}]
    pq.owed(whole, moment, runs=runs, config={})
    paths = [path for path in _paths(whole) if path[:3] != ("sprints", 1, "sessions")]
    assert len(paths) > 300
    failed = []
    for path in paths:
        for value in (7, None, [], [7], {}, ""):
            spec = copy.deepcopy(whole)
            owner = spec
            for part in path[:-1]:
                owner = owner[part]
            owner[path[-1]] = value
            try:
                pq.owed(spec, moment, runs=runs, config={})
            except (pq.DesignError, OSError):
                pass
            except (TypeError, ValueError, LookupError, AttributeError) as error:
                failed.append(f"{path} = {value!r}: {error!r}")
    assert failed == []


def test_a_wrong_form_of_a_design_list_names_no_design(project):
    project("- Print each row.\n")
    for wrong in (7, {}, [7], [None, [], ""], True):
        assert asked(plan(design=wrong), "uncovered-source") == {}, wrong
        assert pq.owed({"design": wrong}, "design", config={}) == [], wrong
    assert asked(plan(design=[7, "design.md"]), "uncovered-source")


@pytest.mark.parametrize("piece", ["#", "# ", "{fact:A}, ", "{fact:A} & ", "{fact:A} (", "{fact:A} (a) and also ", "see {fact:A}, ", "{fact:A} is only a ", ". A", "\n\n", "\n ", " ", "`", "a/", "r.md#", '"', "holds when = 1. ", "x"])
def test_a_long_text_is_read_in_linear_time(project, piece):
    long = (piece * 20000)[:20000]
    project("## Totals\n\n- Print it.\n", "r.md")
    project(design(text="It deletes rows.", name="old_rows"))
    start = time.perf_counter()
    result(text=f"stop {long} {{fact:A}}", facts=[{"id": "A", "kind": "measured", "command": "ls"}])
    spec = plan(design=["design.md"], tasks=[_export(changes=[{"kind": "add", "design": long}])])
    spec["sprints"][0]["sources"] = [{"path": "r.md", "part": f"{long} Totals", "left_to": "x"}]
    asked(spec, "destructive")
    assert time.perf_counter() - start < 5


# --- The lint ---

def test_the_lint_accepts_a_correct_answer_to_a_question_about_the_spec():
    spec = make_spec_2()
    spec["items"][0]["statement"] = "The ledger stays flat unless a second writer comes."
    question = answer("other-branch", "items[0]", "stop, no fact because the writer is a person")
    assert "items[0]" in {ask.about for ask in pq.owed(spec, "spec", config={}) if ask.id == "other-branch"}
    spec["answers"] = [question]
    assert sp.lint_spec(json.loads(json.dumps(spec)), TEMPLATES) == []
    assert not {ask.about for ask in pq.owed(spec, "spec", config={}) if ask.id == "other-branch"} & {"items[0]"}
