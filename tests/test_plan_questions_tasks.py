"""The questions of plan_questions.py about the tasks of a plan: when each one is owed, and which answer settles it."""

import json
import sys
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
    design,
    item,
    missing,
    plan,
    quoting,
    result,
    risky,
)
from test_plan_questions import asked as asked_of_spec
from test_scaffold_plan import TEMPLATES, make_spec_2

project = test_plan_questions.project  # the fixture
FIRST = "sprint[0].session[0].task[0]"
SECOND = "sprint[0].session[0].task[1]"


def asked(spec, qid, answered=False, config=None):
    """The questions with this id about the tasks, by the thing that each one is about."""
    return {ask.about: ask for ask in pq.owed(spec, "tasks", answered=answered, config=config or {}) if ask.id == qid}


def owes(qid, *tasks, config=None, **more):
    return asked(plan(tasks=tasks, **more), qid, config=config)


def step(text="Sort the rows.", **more):
    return {"steps": [{"text": text, **more}]}


def criterion(text="The rows are sorted.", **more):
    return {"criteria": [{"id": "C1", "text": text, **more}]}


def output(path, action="create", **more):
    return {"outputs": [{"path": path, "action": action, **more}]}


def column(name, origin="step 1"):
    return {"kind": "column", "name": name, "from": origin}


# --- Full lists, other endings and judges ---

def test_a_criterion_on_each_handler_with_no_field_for_the_handlers_owes_full_list(project):
    text = "Each handler has the new line."
    assert text in owes("full-list", criterion(text))[f"{FIRST}.criteria[0]"].seen
    assert owes("full-list", criterion(text, items=["print", "sort"])) == {}
    assert owes("full-list", criterion(text, items_from="ls handlers")) == {}


@pytest.mark.parametrize("text,expected", [
    ("All rows are sorted.", True), ("Both pages are new.", True), ("No page is empty.", True), ("Only the head is new.", True),
    ("The table has three columns.", True), ("The page names the clerk, the day and the sum.", True), ("It holds a, b, c.", True),
    ("The rows are sorted.", False), ("The overall small note is new.", False), ("When the file is gone, the parser stops and prints.", False),
    ("The page, which is new, is clear.", False),
])
def test_a_set_word_a_number_word_or_a_comma_list_owes_full_list(project, text, expected):
    assert bool(owes("full-list", criterion(text))) is expected


def test_a_decision_on_every_outgoing_text_owes_full_list_until_each_route_has_its_criterion(project):
    decision = item("D1", "Every outgoing text is scanned.", tasks=["LDG-S01-01-01"])
    scan = criterion("The reply is scanned.", covers=["D1"], items=["the reply"])
    ask = asked(plan(decision, tasks=[scan]), "full-list")["items[0]"]
    assert ask.who == "planner"
    answers = [answer("full-list", "items[0]", "the reply, the report")]
    left = asked(plan(decision, tasks=[scan], answers=answers), "full-list")["items[0]"]
    assert [line for line in left.missing if "report" in line] == list(left.missing)
    both = criterion("The routes are scanned.", covers=["D1"], items=["the reply", "the report"])
    assert asked(plan(decision, tasks=[both], answers=answers), "full-list") == {}


def test_an_item_may_name_the_source_of_its_members_or_speak_of_one_thing(project):
    decision = item("D1", "No row is lost.", tasks=["LDG-S01-01-01"])

    def left(text, *tasks):
        return asked(plan(decision, tasks=tasks, answers=[answer("full-list", "items[0]", text)]), "full-list")

    assert left("one thing because the file has one row") == {}
    assert left("one thing") != {}
    assert left("`ls data`", criterion(covers=["D1"])) != {}
    assert left("`ls data`", {**step(covers=["D1"]), **criterion(items_from="ls data")}) == {}


@pytest.mark.parametrize("text,expected", [("The state is kept per session.", True), ("The ledger is flat.", False), ("Only the clerk writes.", False)])
def test_an_item_owes_full_list_by_its_own_words(project, text, expected):
    assert bool(asked(plan(item("D1", text)), "full-list")) is expected


def test_a_postponed_item_owes_no_full_list(project):
    assert asked(plan(item("D1", "Every page is new.", owed_to="S02")), "full-list") == {}


@pytest.mark.parametrize("task", [
    step(reads=[{"path": "a.md", "only_if": ["open"]}]), step(reads=[{"path": "a.md", "if_absent": "stop"}]), step(fail_status="PARTIAL"),
    step("Sort the rows if they are open."), step("Skip the head."), step("Stop, unless a row is left."), step("The rows may be sorted already."),
    step("Sort them when they are new."),
])
def test_a_criterion_in_a_task_that_can_end_early_owes_endings(project, task):
    assert list(owes("endings", {**task, **criterion()})) == [f"{FIRST}.criteria[0]"]
    assert owes("endings", {**task, **criterion(outcomes=[{"value": "sorted", "then": "stop"}])}) == {}


def test_a_list_that_a_command_gives_owes_endings(project):
    assert owes("endings", {**step(), **criterion(items_from="ls data")})
    assert owes("endings", {**step(), **criterion(items_from="docs/rows.md ## Rows")}) == {}
    listed = {**step(), **criterion(), **output("docs/", names_from="{fact:pages}")}
    assert owes("endings", listed, facts=[{"id": "pages", "kind": "handoff", "command": "ls docs"}])
    assert owes("endings", listed, facts=[{"id": "pages", "kind": "set", "value": ["a.md"]}]) == {}


def test_a_task_with_one_way_to_end_owes_no_endings(project):
    assert owes("endings", {**step("Sort the rows of the notified clerk.", fail_status="BLOCKED"), **criterion()}) == {}


def test_endings_prints_the_outputs_that_have_no_condition(project):
    task = {**step("Sort if needed."), **criterion(), "outputs": [{"path": "a.md", "action": "create"}, {"path": "b.md", "action": "create", "when": "a row is open"}]}
    seen = owes("endings", task)[f"{FIRST}.criteria[0]"].seen
    assert "a.md" in seen and "b.md" not in seen


@pytest.mark.parametrize("text,part,expected", [
    ("**Status:** open\n", "", True), ("Verdict: accepted\n", "", True), ("| Row | Status |\n|---|---|\n| 1 | open |\n", "", True),
    ("## Rows\n\nA row is one of: open, closed.\n", "## Rows", True), ("## Rows\n\nA row is one of: open, closed.\n", "", False),
    ("The status line is gone.\n", "", False), ("## Rows\n\nA row.\n\n## End\n\nStatus: open\n", "## Rows", False),
])
def test_a_read_of_a_status_owes_go_on_values(project, text, part, expected):
    project(text, "review.md")
    read = {"path": "review.md", **({"part": part} if part else {})}
    assert bool(owes("go-on-values", step(reads=[read]))) is expected
    assert owes("go-on-values", step(reads=[{**read, "only_if": ["open"]}])) == {}


def test_a_read_of_the_verdict_of_an_earlier_task_owes_go_on_values(project):
    judge = output("Outputs/review.md", holds=[column("Verdict"), column("Row")])
    words = owes("go-on-values", judge, step(reads=[{"path": "Outputs/review.md"}]))[f"{SECOND}.steps[0].reads[0]"].words
    assert "Outputs/review.md" in words
    assert owes("go-on-values", judge, step(reads=[{"path": "Outputs/review.md", "part": "Row"}])) == {}


def test_a_column_without_a_command_and_a_check_by_a_person_owe_who_judges(project):
    task = {**output("a.md", holds=[column("Class")]), **step(reads=[{"path": "b.md"}])}
    assert "Class" in owes("who-judges", task)[FIRST].words
    assert owes("who-judges", {**task, "verdicts": [{"name": "Class"}]}) == {}
    by_hand = criterion(checks=[{"method": "Read the page"}])
    assert "Read the page" in owes("who-judges", {**by_hand, "verdicts": [{"name": "Class"}]})[FIRST].words


def test_a_column_that_a_command_supplies_owes_no_who_judges(project):
    runs = [{"command": "wc -l b.md"}]
    assert owes("who-judges", {**output("a.md", holds=[column("Lines")]), **step(runs=runs)}) == {}
    both = step(runs=runs, reads=[{"path": "b.md"}])
    assert owes("who-judges", {**output("a.md", holds=[column("Lines", "step 1: wc -l b.md")]), **both}) == {}
    assert owes("who-judges", {**output("a.md", holds=[column("Lines", "step 1: b.md")]), **both})


def test_an_output_with_two_sources_or_a_total_owes_data_steps(project):
    reads = step(reads=[{"path": "a.csv"}, {"path": "b.csv"}])

    def seen(*parts):
        return owes("data-steps", {**output("out.md", holds=list(parts)), **reads})

    assert "a.csv, b.csv" in seen(column("Row", "step 1: a.csv"), column("Clerk", "step 1: b.csv"))[f"{FIRST}.outputs[0]"].seen
    assert seen(column("Row", "step 1: a.csv"), column("Clerk", "step 1: a.csv")) == {}
    for name, expected in (("Total", True), ("row_count", True), ("Sum of rows", True), ("Country", False), ("Summary", False)):
        assert bool(seen(column(name, "step 1: a.csv"))) is expected, name


# --- What the text of a task leaves open ---

def test_left_open_stands_once_per_task(project):
    task = {"steps": [{"text": "Describe the rows."}, {"text": "Word the head."}, {"text": "Sort.", "runs": [{"command": "make sort"}]}]}
    asks = owes("left-open", task)
    assert list(asks) == [FIRST]
    assert "step 1" in asks[FIRST].seen and "step 2" in asks[FIRST].seen and "step 3" not in asks[FIRST].seen


def test_a_step_with_an_exact_old_and_new_text_owes_no_left_open(project):
    change = {"kind": "change text", "old": "Rows are sorted.", "new": "Rows keep their order.", "step": 1}
    assert owes("left-open", {**step("Change the sentence."), "changes": [change]}) == {}
    assert owes("left-open", {**step("Change the sentence."), "changes": [{**change, "new": ""}]})
    assert owes("left-open", {"steps": [{"text": "Change it."}, {"text": "Word the head."}], "changes": [change]})


@pytest.mark.parametrize("text", ["Record the size.", "Measure the file.", "Hash the page.", "Do a dry run first."])
def test_a_step_that_measures_without_a_command_owes_left_open(project, text):
    change = {"kind": "change text", "old": "Rows are sorted.", "new": "Rows keep their order.", "step": 1}
    assert owes("left-open", {**step(text), "changes": [change]})
    assert owes("left-open", {**step(text, runs=[{"command": "wc -c a.md"}]), "changes": [change]}) == {}


def test_a_check_with_a_command_is_a_command_of_its_step(project):
    def left(**check):
        return owes("left-open", {**step("Run the check.", checks=["C1"]), **criterion(checks=[check])})
    assert left(command="grep -c Rows a.md") == {}
    assert left(method="Read the page")


def test_none_settles_left_open(project):
    task = {**step("Describe the rows."), "answers": [answer("left-open", "task", "none")]}
    assert owes("left-open", task) == {}


def test_a_sentence_that_names_a_file_owes_untyped_statement_until_a_field_holds_it(project):
    text = "Follow docs/guide.md. Sort the rows, e.g. by day."
    ask = owes("untyped-statement", step(text))[f"{FIRST}.steps[0].text"]
    assert "Follow docs/guide.md." in ask.words and "by day" not in ask.words
    assert owes("untyped-statement", step(text, reads=[{"path": "docs/guide.md"}])) == {}
    assert owes("untyped-statement", {**step(text), **output("docs/guide.md", "edit")}) == {}


@pytest.mark.parametrize("text,expected", [
    ("The command `rows` returns 0.", True), ("`rows` ignores the head.", True), ("The command returns 0.", False),
    ("Sort `rows` by day.", False), ("Call `rows` once.", False),
])
def test_a_sentence_on_how_code_behaves_owes_untyped_statement(project, text, expected):
    assert bool(owes("untyped-statement", step(text))) is expected
    claims = [{"kind": "behavior", "statement": "`rows` returns 0 and ignores the head."}]
    assert owes("untyped-statement", {**step(text), "claims": claims}) == {}


def test_a_block_that_designs_a_function_owes_untyped_statement_until_a_change_holds_it(project):
    text = "Write it.\n\n```\ndef sort_rows(rows):\n    ...\n```\n"
    assert "def sort_rows" in owes("untyped-statement", step(text))[f"{FIRST}.steps[0].text"].words
    assert owes("untyped-statement", {**step(text), "changes": [{"kind": "design", "new": "sort_rows(rows)"}]}) == {}
    assert owes("untyped-statement", step("Write it.\n\n```\nsorted rows\n```\n")) == {}


ROWS = "# Guide\n\n## Rows\n\nA row starts with `row_key`.\n\n## Totals\n\nThe sum stands in `row_total`.\n"


def test_a_name_outside_the_part_owes_read_size_with_its_line(project):
    project(ROWS, "guide.md")
    read = {"path": "guide.md", "part": "## Rows", "for": "The key"}
    words = owes("read-size", step("Print `row_key` and `row_total`.", reads=[read]))[f"{FIRST}.steps[0].reads[0]"].words
    assert "row_total stands at line 9 outside the part" in words
    assert owes("read-size", step("Print `row_key`.", reads=[read])) == {}
    assert owes("read-size", step("Print `row_key` and `row_total`.", reads=[read, {"path": "guide.md", "part": "## Totals"}])) == {}


def test_a_part_from_which_the_step_takes_nothing_owes_read_size(project):
    project(ROWS, "guide.md")
    read = {"path": "guide.md", "part": "## Rows", "for": "The order"}
    assert "takes no name" in owes("read-size", step("Sort the lines.", reads=[read]))[f"{FIRST}.steps[0].reads[0]"].words
    assert owes("read-size", step("Sort the lines.", reads=[{**read, "for": "The name row_key"}])) == {}
    assert owes("read-size", step("Sort the lines.", reads=[{**read, "use": "copy"}])) == {}


def test_a_large_whole_read_owes_read_size_with_the_size_of_each_heading(project):
    project("# Guide\n\n## Rows\n\n" + "A row is long.\n" * 1500 + "\n## Totals\n\nA sum.\n", "guide.md")
    about = f"{FIRST}.steps[0].reads[0]"
    task = step(reads=[{"path": "guide.md"}])
    words = owes("read-size", task)[about].words
    assert "## Rows ~" in words and "## Totals ~" in words
    assert owes("read-size", step(reads=[{"path": "guide.md", "use": "search"}])) == {}
    assert owes("read-size", {**task, "answers": [answer("read-size", "steps[0].reads[0]", "all of it")]})
    assert owes("read-size", {**task, "answers": [answer("read-size", "steps[0].reads[0]", "whole because each row counts")]}) == {}
    project(ROWS, "guide.md")
    assert owes("read-size", task) == {}


def test_the_part_of_a_code_file_is_its_symbol(project):
    project("def first(rows):\n    return KEY_A\n\n\ndef second(rows):\n    return KEY_B\n", "rows.py")
    read = {"path": "rows.py", "part": "first", "for": "KEY_A"}
    assert owes("read-size", step("Use `KEY_A`.", reads=[read])) == {}
    assert "line 6" in owes("read-size", step("Use `KEY_B`.", reads=[read]))[f"{FIRST}.steps[0].reads[0]"].words


def test_a_sentence_on_an_earlier_task_is_printed_beside_the_outputs_of_that_task(project):
    tasks = [output(f"docs/{name}.md", holds=[{"name": f"## {name}", "from": "step 1"}]) for name in ("days", "clerks", "rows")]
    words = owes("true-of-target", *tasks, step("Task 03 has checked the config."))["sprint[0].session[0].task[3].steps[0].text"].words
    assert "docs/rows.md with ## rows" in words and "docs/days.md" not in words
    assert "no such task" in owes("true-of-target", step("Task 07 has checked the config."))[f"{FIRST}.steps[0].text"].words
    assert owes("true-of-target", step("Task 1 sorts the rows.")) == {}


def test_a_title_or_an_objective_that_names_an_order_is_printed_beside_the_steps(project):
    steps = {"steps": [{"text": "Build the page."}, {"text": "Lint the page."}]}
    words = owes("true-of-target", {**steps, "title": "Lint the page before the build"})[f"{FIRST}.title"].words
    assert words.index("step 1: Build the page.") < words.index("step 2: Lint the page.")
    assert owes("true-of-target", {**steps, "title": "Lint and build the page"}) == {}
    spec = plan(tasks=[steps])
    spec["sprints"][0]["sessions"][0]["objective"] = "Run the lint, then the build"
    assert "step 2: Lint the page." in asked(spec, "true-of-target")["sprint[0].session[0].objective"].words
    spec["sprints"][0]["sessions"][0]["tasks"][0]["answers"] = [answer("true-of-target", "session.objective", "yes, the build lints first")]
    assert asked(spec, "true-of-target") == {}


def test_a_sentence_on_a_step_a_section_or_a_page_is_printed_beside_what_it_holds(project):
    project(ROWS, "guide.md")
    steps = [{"text": "Read the key.", "reads": [{"path": "guide.md"}]}]

    def words(text):
        return next((ask.words for ask in owes("true-of-target", {"steps": [*steps, {"text": text}]}).values()), "")

    assert "step 1: Read the key." in words("Sort by the key of step 1.")
    assert words("Do step 2 once.") == ""
    assert "row_total" in words("The sum stands in `guide.md ## Totals`.")
    assert "row_key" in words("The section Rows names the key.")
    assert "stands in no file" in words("The section Clerks names the key.")
    assert "no script reads" in words("The page https://example.com/rows lists them.")


def test_a_sentence_with_all_none_or_only_is_printed_beside_a_declared_list(project):
    asks = owes("true-of-target", criterion("All pages are new.", items=["head", "foot"]))
    assert "head, foot" in asks[f"{FIRST}.criteria[0].text"].words
    assert owes("true-of-target", criterion("The pages are new.", items=["head", "foot"])) == {}
    assert owes("true-of-target", criterion("All pages are new.")) == {}
    fact = [{"id": "pages", "kind": "set", "value": ["head", "foot"]}]
    assert "head, foot" in owes("true-of-target", step("Sort only {fact:pages}."), facts=fact)[f"{FIRST}.steps[0].text"].words


def test_a_notice_to_the_user_is_printed_beside_the_decision_on_it(project):
    change = {"kind": "add", "new": "You will be asked before each delete."}
    decision = item("D1", "A delete asks nobody.", kind="decision", tasks=["LDG-S01-01-01"])
    asks = asked(plan(decision, tasks=[{"changes": [change]}]), "true-of-target")
    assert "A delete asks nobody." in asks[f"{FIRST}.changes[0].new"].words
    assert "no decision" in owes("true-of-target", step("Tell the user that the row will go."))[f"{FIRST}.steps[0].text"].words
    assert owes("true-of-target", {"changes": [{**change, "new": "The row is gone."}]}) == {}


# --- What a command or a file takes from others ---

REPORT = "python tools/report.py --all"


def test_a_project_script_whose_report_no_output_lists_owes_unknown_command(project):
    task = {**step(runs=[{"command": REPORT}]), **output("docs/rows.md")}
    assert REPORT in owes("unknown-command", task)[f"{FIRST}.steps[0].runs[0]"].seen
    assert owes("unknown-command", {**task, **output("docs/report.md", made_by=REPORT)}) == {}
    assert owes("unknown-command", {**task, "effects": [{"step": 1, "kind": "paid"}]}) == {}
    assert owes("unknown-command", {**task, "effects": [{"step": 2, "kind": "paid"}]})
    assert owes("unknown-command", {**task, "answers": [answer("unknown-command", "steps[0].runs[0]", "nothing")]}) == {}


@pytest.mark.parametrize("command,expected", [
    ("grep -c 'a|b' x.md", False), ("grep -rl rows docs | wc -l", False), ("git log --oneline", False), ("grep -c rows x.md 2>/dev/null", False),
    ("git push origin main", True), ("grep rows x.md > y.md", True), ("grep -c rows x.md && make send", True), ("wc -l $(make list)", True),
    ("grep 'rows", True),
    ("grep -c rows x.md\nrm -rf out", True), ("grep -c rows x.md\r\nrm -rf out", True), ("grep -c rows x.md\ngrep -c days x.md", False), ("grep -c rows \\\n x.md", False),
    ("grep -c '>' x.md", False), ("grep -c '|' x.md", False), ('grep -c "a > b; c" x.md', False), ("grep -c rows x.md # a > b", False),
    ("grep rows x.md >| y.md", True), ("grep rows x.md &> y.md", True), ("grep -c rows x.md 2>&1", False),
    ("grep -c rows $(grep -l rows docs/*.md)", False), ('grep -c rows "$(rm x.md)"', True), ("grep -c rows `make list`", True),
    ("for f in a.md b.md; do grep -c rows $f; done", False), ("for f in a.md b.md; do rm $f; done", True), ("tools/grep rows x.md", True), ("sudo grep rows x.md", True),
])
def test_only_a_command_that_the_gate_linter_runs_counts_as_read_only(project, command, expected):
    assert bool(owes("unknown-command", step(runs=[{"command": command}]))) is expected


@pytest.mark.parametrize("command,expected", [
    ("python -m pytest -q", False), ("python -m pytest -q tests/test_rows.py", False), ("ruff check docs/", False), ("ruff check docs", True), ("make lint", False),
    ("ruff check --fix docs/", True), ("ruff format docs", True), ("python -m build", True), ("make send", True), ("python tools/render.py", False),
    ("ruff check gone", True), ("ruff check docs/new.md .", False), ("make lint send", True), ("make lint -v send", True), ("python -m pytest -q publish", True),
    ("ruff check docs/\npython -m pytest -q", False), ("ruff check docs/\nmake send", True), ("ruff check docs/ > x.md", True), ("ruff check < x.md", True),
    ("ruff check -q docs/", False), ("ruff -q check docs/", True), ("make lint DEST=/srv", True), ("ruff check $(make send)/a.md", True), ("ruff check @a/b.txt", True),
    ("ruff check ssh://a/b", True), ("ruff check {--fix,a/b}", True), ("python -m pytest -q tests/test_rows.py::test_a[1]", False),
])
def test_a_gate_of_the_config_owes_no_unknown_command(project, command, expected):
    add_file("docs/rows.md", "")
    config = {"build_commands": {"lint": "ruff check", "test": "python -m pytest -q"},
              "repos": [{"path": ".", "gates": [{"kind": "lint", "command": "make lint"}], "generated": [{"command": "python tools/render.py"}]}]}
    assert bool(owes("unknown-command", step(runs=[{"command": command}]), config=config)) is expected
    checked = {**step(checks=["C1"]), **criterion(checks=[{"command": command}])}
    assert bool(owes("unknown-command", checked, config=config)) is expected


@pytest.mark.parametrize("gate,command,expected", [
    ("make", "make", False), ("make", "make deploy", True), ("make", "make data", True), ("make test", "make test deploy", True),
    ("python tools/suite.py", "python -B tools/suite.py", True), ("python tools/suite.py", "python tools/suite.py data/", False), ("python tools/suite.py", "python tools/suite.py publish", True),
    ("python tools/suite.py", "python tools/publish.py", True), ("bash tools/test.sh", "bash tools/test.sh data/rows.csv", False),
    ("bash tools/test.sh", "bash tools/deploy.sh", True), ("uv run python tools/a.py", "uv run python tools/b.py", True),
    ("uv run python tools/a.py", "uv run python tools/a.py", False), ("pytest > log.txt", "pytest > log.txt", False), ("pytest -n 4", "pytest -n 4 data/", False), ("pytest -n 4", "pytest -n 4 data", True),
    ("yarn test", "yarn build", True), ("npm run test", "npm run docs", True), ("cargo test", "cargo build", True), ("yarn test", "yarn test", False),
    ("uv run tools/check.py", "uv run tools/deploy.py", True), ("go run ./cmd/lint", "go run ./cmd/deploy", True), ("npx tsx a/lint.ts", "npx tsx a/deploy.ts", True),
    ("python -W ignore tools/lint.py", "python -W ignore tools/deploy.py", True), ("uv run tools/check.py", "uv run tools/check.py data/", False),
    ("ruff check .", "ruff check data", False), ("ruff check .", "ruff check billing", False), ("ruff check .", "ruff check billing data/rows.csv", False),
    ("ruff check .", "ruff check later", True), ("ruff check .", "ruff check old", True), ("ruff check .", "ruff check", True), ("ruff check .", "ruff check -q", True),
    ("ruff check .", "ruff check --fix data", True), ("ruff . check", "ruff data check", True), ("go vet ./...", "go vet ./data/", False),
    ("make a && make b", "make a && make b", False), ("make a && make b", "make a", True), ("python -", "python - <<E\nx\nE", True), ("python -", "python - <<< x", True),
])
def test_another_target_script_or_subcommand_than_that_of_the_gate_owes_unknown_command(project, gate, command, expected):
    for folder in ("test", "build", "docs", "cmd/lint", "cmd/deploy"):
        Path(folder).mkdir(parents=True)
    add_file("docs/rows.md", "")
    config = {"build_commands": {"test": gate}}
    makers = {"outputs": [{"path": "billing/rows.py", "action": "create"}, {"path": "old/rows.py", "action": "delete"}, {"path": "later.md", "action": "create"}]}
    assert bool(owes("unknown-command", makers, step(runs=[{"command": command}]), config=config)) is expected


@pytest.mark.parametrize("made_by,command,expected", [
    (REPORT, REPORT, False), ("python tools/report.py", REPORT, True), (REPORT, "python tools/report.py", True), (f"step 1: {REPORT}", REPORT, False), ("tools/run.sh all", "tools/run.sh all", False),
    ("make", "make deploy", True), ("make report", "make", True), ("python tools/report.py", "python tools/report.pyc", True),
    (REPORT, f"{REPORT}\nrm -rf out", True), (REPORT, f"{REPORT} > docs/report.md", True), ("cp a.md b.md", "cp c.md d.md", True),
    ("grep a b > f.md", "grep a b > g.md", True), ("grep a b > f.md", "grep a b > f.md", False), ("python a.py > f.md", "python a.py", True), ("python a.py >f.md", "python a.py", True),
    ("sort a.md", "sort a.md > b.md", True), ("the task's `python tools/a.py`", "python tools/a.py", False), ("python tools/a.py, then sorted", "python tools/a.py", False),
    ("It runs 'python  tools/a.py'.", "python tools/a.py", False), ("`python tools/a.py` in step 1", "python tools/a.py", False), ("`python tools/a.py` > f.md", "python tools/a.py", True),
    ("cp a.md,b.md c", "cp a.md", True), ("python tools/a.py; python tools/b.py", "python tools/a.py", False), ("python tools/a.py && rm x", "python tools/a.py", True),
    ("make report", "report", True), ("step 1: report", "report", False), ("python tools/a.py\npython tools/b.py", "python tools/b.py", False), ("grep 'a b' x", "grep 'a b", True),
    ("python - <<E\nprint(1)\nE", "python - <<E\nprint(1)\nE", False), ("python - <<E\nprint(1)\nE", 'python - <<E\nos.remove("x")\nE', True),
    ("python - <<E\nif a:\n  b\n  c\nE", "python - <<E\nif a:\n  b\nc\nE", True), ("python - <<E\na\nb\nE", "python - <<E\na\nE", True), ("python - <<< a", "python - <<< b", True),
    ("python - <<E\na\nE", "python -", True), ("python - <<E\r\na\r\nE\r\n", "python - <<E\na\nE", False),
])
def test_an_output_covers_the_command_that_makes_it_and_no_other_one(project, made_by, command, expected):
    task = {**step(runs=[{"command": command}]), **output("docs/report.md", made_by=made_by)}
    assert bool(owes("unknown-command", task)) is expected


def test_a_command_is_read_in_the_shell_that_its_task_names(project):
    run = {"command": "grep -c rows `\n x.md"}
    assert owes("unknown-command", step(runs=[run]))
    assert owes("unknown-command", step(runs=[{**run, "shell": "powershell"}])) == {}
    assert owes("unknown-command", {**step(runs=[run]), "shell": "pwsh"}) == {}
    backslash = {**step(runs=[{"command": r"python tools\a.py --out docs\b.md"}]), "shell": "powershell"}
    assert owes("unknown-command", {**backslash, **output("docs/b.md", made_by=r"python tools\a.py --out docs\b.md")}) == {}
    assert owes("unknown-command", backslash, config={"build_commands": {"test": r"python tools\a.py --out docs\b.md"}}) == {}
    assert owes("unknown-command", {**step(runs=[{"command": r"tools\lint.ps1 docs\b.md"}]), "shell": "pwsh"}, config={"build_commands": {"lint": r"tools\lint.ps1"}}) == {}


def test_a_check_takes_its_command_from_the_claim_that_it_cites(project):
    def task(command, expect="same as {claim:K1}"):
        return {**step("Record the size.", checks=["C1"]), **criterion(checks=[{"expect": [expect]}]), "claims": [{"id": "K1", "command": command}]}
    assert owes("left-open", task("grep -c x y")) == {}
    assert owes("left-open", task("grep -c x y", "same as {claim:K2}"))
    assert list(owes("unknown-command", task(REPORT))) == [f"{FIRST}.claims[0]"]
    assert owes("unknown-command", {**task(REPORT), "effects": [{"step": 1, "kind": "live"}]}) == {}
    assert owes("unknown-command", {**task(REPORT, "exit 0"), "effects": [{"step": 1, "kind": "live"}]})
    assert "checks grep -c x y" in owes("true-of-target", task("grep -c x y"), step("Use what task 1 has checked."))[f"{SECOND}.steps[0].text"].words
    project("## Rows\n\nThe `row_key`.\n", "guide.md")
    reads = task("grep -c row_key y")
    reads["steps"][0]["reads"] = [{"path": "guide.md", "part": "## Rows", "for": "The order"}]
    assert owes("read-size", reads) == {}


def test_the_effect_of_a_step_covers_the_checks_that_it_runs(project):
    task = {**step(checks=["C1"]), **criterion(checks=[{"command": REPORT}])}
    assert list(owes("unknown-command", task)) == [f"{FIRST}.criteria[0].checks[0]"]
    assert owes("unknown-command", {**task, "effects": [{"step": 1, "kind": "live"}]}) == {}


def test_a_file_a_heading_a_row_or_a_port_that_differs_only_in_its_number_owes_shared_number(project):
    project("# Checks\n\n## Check 11: days\n\n| Id | Rule |\n|---|---|\n| R4 | one |\n\nThe port: 8080\n", "checks-1.md")

    def series(task):
        return next((ask.words for ask in owes("shared-number", task).values()), "")

    def adds(new):
        return {**output("checks-1.md", "edit"), "changes": [{"kind": "add", "new": new}]}

    assert "checks-2.md beside checks-1.md" in series(output("checks-2.md"))
    assert "Check 12: rows beside Check 11: days" in series(output("checks-1.md", "edit", holds=[{"name": "## Check 12: rows"}]))
    assert "Check 12: rows" in series(adds("## Check 12: rows"))
    assert "R5 beside R4" in series(adds("| R5 | two |"))
    assert "port 8081 beside port 8080" in series(adds("The port: 8081"))
    for task in (output("rows-2.md"), output("checks-1.md", "edit"), adds("## Rows"), adds("| R4 | two |"), adds("The port: 8080")):
        assert series(task) == "", task
    assert series({**output("checks-2.md"), "takes": [{"kind": "number", "name": "checks"}]}) == ""
    assert series({**output("checks-2.md"), "takes": [{"kind": "scratch", "name": "tmp"}]})


def test_a_text_that_keeps_something_owes_must_stay(project):
    for text in ("The other pages are unchanged.", "Change only the head.", "The sum is equal to the old one."):
        assert list(owes("must-stay", step(text), step(text))) == [f"{FIRST}.untouched", f"{SECOND}.untouched"], text
        assert owes("must-stay", {**step(text), "untouched": [{"path": "a.md", "why": "It is frozen"}]}) == {}
    assert owes("must-stay", step("Change the commonly used head.")) == {}


NOTE = output("Outputs/note.md")


def test_an_output_that_nobody_names_owes_who_reads(project):
    assert "Outputs/note.md" in owes("who-reads", NOTE)[f"{FIRST}.outputs[0]"].words
    assert owes("who-reads", output("docs/note.md")) == {}
    assert owes("who-reads", step(reads=[{"path": "Outputs/note.md"}]), NOTE), "an earlier read is no later one"
    for later in (step(reads=[{"path": "Outputs/note.md"}]), step(reads=[{"path": "Outputs/"}]),
                  criterion(checks=[{"command": "grep -c Rows Outputs/note.md"}])):
        assert owes("who-reads", NOTE, later) == {}, later
    assert owes("who-reads", NOTE, step(reads=[{"path": "Outputs/other-note.md"}]))


def test_a_deliverable_or_a_gate_that_names_the_output_reads_it(project):
    deliverable = item("D1", "The note Outputs/note.md reaches the clerk.", kind="deliverable")
    assert asked(plan(deliverable, tasks=[NOTE]), "who-reads") == {}
    assert asked(plan(dict(deliverable, kind="decision"), tasks=[NOTE]), "who-reads")
    spec = plan(tasks=[NOTE])
    spec["sprints"][0]["sessions"][0]["gates"] = [{"id": "G1", "hands": "The note, Outputs/note.md"}]
    assert asked(spec, "who-reads") == {}


def test_another_session_names_an_output_with_the_folder_of_its_session(project):
    def spec(path):
        found = plan(tasks=[NOTE])
        found["sprints"][0]["sessions"].append({"number": 2, "tasks": [{"number": 1, **step(reads=[{"path": path}])}]})
        return found
    assert asked(spec("Sprint-01-Rows/Session-01-Sort/Outputs/note.md"), "who-reads") == {}
    assert asked(spec("Sprint-01-Rows/Session-02-Sort/Outputs/note.md"), "who-reads")
    assert asked(spec("Outputs/note.md"), "who-reads")


def test_who_reads_takes_a_reader_and_not_nobody(project):
    def left(text):
        return owes("who-reads", {**NOTE, "answers": [answer("who-reads", "outputs[0]", text)]})
    assert left("the clerk, at the end of the day") == {}
    assert left("none") and left("nobody, it is a log")


def test_a_status_file_with_silent_tasks_between_its_writer_and_its_reader_owes_who_updates(project):
    board = output("docs/board.md", holds=[column("Status")])
    reader = step(reads=[{"path": "docs/board.md"}])
    silent, writer = output("docs/rows.md"), output("docs/board.md", "edit")
    ask = owes("who-updates", board, silent, reader)[f"{FIRST}.outputs[0]"]
    assert ask.who == "planner" and "LDG-S01-01-02" in ask.words and "LDG-S01-01-03" not in ask.words
    for tasks in ((board, reader), (board, silent), (board, writer, silent, reader), (output("docs/board.md", holds=[column("Row")]), silent, reader)):
        assert owes("who-updates", *tasks) == {}, tasks
    answers = [answer("who-updates", f"{FIRST}.outputs[0]", "none because the day is over")]
    assert owes("who-updates", board, silent, reader, answers=answers) == {}


# --- Parts, readers, names and words that look alike ---

LONG = "# Guide\n\n## Rows\n\n" + "A row is long.\n" * 1500


def test_a_read_of_the_whole_file_is_a_read_without_a_part(project):
    project(LONG, "guide.md")
    about = f"{FIRST}.steps[0].reads[0]"
    for part in ("whole file", "`Whole file`"):
        assert "The whole file has ~" in owes("read-size", step(reads=[{"path": "guide.md", "part": part}]))[about].words
    project("**Verdict:** accepted\n", "r.md")
    assert owes("go-on-values", step(reads=[{"path": "r.md", "part": "whole file"}]))[about].seen == "r.md"
    project(ROWS, "guide.md")
    assert owes("read-size", step(reads=[{"path": "guide.md", "part": "whole file"}])) == {}


def test_a_part_that_the_file_does_not_hold_owes_read_size_unless_a_task_makes_it(project):
    project(ROWS, "guide.md")
    task = step(reads=[{"path": "guide.md", "part": "## Days"}])
    words = owes("read-size", task)[f"{FIRST}.steps[0].reads[0]"].words
    assert "## Days stands nowhere in the file" in words and "## Totals ~" in words
    for maker in (output("guide.md", "edit", holds=[{"name": "## Days"}]), {**output("guide.md", "edit"), "changes": [{"kind": "add", "new": "## Days\n\nA day.", "step": 1}]}):
        assert owes("read-size", maker, task) == {}
        assert owes("read-size", {**maker, **task}), "a read of step 1 comes before each change of its task"
        assert owes("read-size", {**maker, "steps": [{"text": "Add it."}, *task["steps"]]}) == {}
        assert owes("read-size", task, maker), "a later task makes it"
    assert owes("read-size", output("other.md", holds=[{"name": "## Days"}]), task)
    assert owes("read-size", step(reads=[{"path": "guide.md", "part": "## Days", "use": "search"}])) == {}
    project("**Verdict:** accepted\n", "r.md")
    assert owes("go-on-values", step(reads=[{"path": "r.md", "part": "## Days"}]))


@pytest.mark.parametrize("maker,expected", [
    ({"changes": [{"kind": "add", "new": "Make a list of days"}]}, True), ({"changes": [{"kind": "add", "new": "## Days of rest\n\nA day."}]}, True),
    ({"changes": [{"kind": "add", "new": "Add it below ## Days here"}]}, False), ({"changes": [{"kind": "remove", "old": "## Days"}]}, True),
    ({"changes": [{"kind": "design", "new": "A list of days"}]}, False), ({"changes": [{"kind": "add"}]}, False), ({}, False),
    (output("guide.md", "edit", holds=[{"name": "## Rows"}]), True), (output("guide.md", "edit", holds=[{"name": "Days"}]), False),
    (output("guide.md", "edit", holds=[{"name": "## Days of rest"}]), True), (output("guide.md", "delete"), True), (output("./"), False), (output("docs/"), True),
])
def test_an_earlier_task_makes_a_part_by_its_heading_and_not_by_a_word_of_a_sentence(project, maker, expected):
    project(ROWS, "guide.md")
    read = step(reads=[{"path": "guide.md", "part": "## Days"}])
    assert bool(owes("read-size", {**output("guide.md", "edit"), **maker}, read)) is expected
    add_file("docs/guide.md", ROWS)
    assert bool(owes("read-size", maker, step(reads=[{"path": "docs/guide.md", "part": "## Days"}]))) is (maker.get("outputs", [{}])[0].get("path") not in ("./", "docs/"))


def test_only_an_earlier_step_of_the_same_task_makes_the_part_that_a_step_reads(project):
    project(ROWS, "guide.md")
    steps = [{"text": "Add it."}, {"text": "Read it.", "reads": [{"path": "guide.md", "part": "## Days"}]}, {"text": "End it."}]
    for number, owed in ((1, False), (2, True), (3, True), (None, False)):
        change = {"kind": "add", "new": "## Days\n\nA day.", **({"step": number} if number else {})}
        assert bool(owes("read-size", {**output("guide.md", "edit"), "steps": steps, "changes": [change]})) is owed, number
        held = {"name": "## Days", **({"from": f"step {number}"} if number else {})}
        assert bool(owes("read-size", {**output("guide.md", "edit", holds=[held]), "steps": steps})) is owed, number


@pytest.mark.parametrize("outputs,expected", [(["guide.md"], False), (["guide.md (a new section)"], False), (["other.md"], True), ([], True), ("guide.md", True)])
def test_a_task_of_version_1_that_writes_the_file_may_make_the_part(project, outputs, expected):
    project(ROWS, "guide.md")
    spec = plan(tasks=[step(reads=[{"path": "guide.md", "part": "## Days"}])])
    spec["sprints"][0]["sessions"].insert(0, {"number": 0, "spec_version": 1, "tasks": [{"number": 1, "outputs": outputs}]})
    assert bool(asked(spec, "read-size")) is expected


@pytest.mark.parametrize("part,stands", [
    ("## New", True), ('"first one\n\nsecond two"', True), ('"one second"', True), ("first one second two last", True), ('"second one"', False), ("## Gone", False), ('""', False), ("#", False),
])
def test_an_empty_section_and_a_quote_over_two_paragraphs_stand_in_the_file(project, part, stands):
    project("## New\n## Rows\n\nfirst one\n\n---\n\nsecond two\n\nlast\n", "g.md")
    assert bool(owes("read-size", step(reads=[{"path": "g.md", "part": part}]))) is not stands


@pytest.mark.parametrize("field,reads", [
    ({"claims": [{"id": "K1", "source": {"path": "Outputs/note.md", "part": "## A"}}]}, True), ({"verdicts": [{"evidence": ["Outputs/note.md ## A"]}]}, True),
    ({"verdicts": [{"recompute": "grep -c x Outputs/note.md"}]}, True), ({"changes": [{"kind": "copy", "keeps_from": "Outputs/note.md"}]}, True),
    ({"changes": [{"kind": "add", "new": "See Outputs/note.md"}]}, False), ({"claims": [{"id": "K1", "source": {"path": "Outputs/a-note.md"}}]}, False),
    ({"criteria": [{"text": "It holds.", "items_from": "{fact:rows}"}]}, True), ({"criteria": [{"text": "It holds.", "items_from": "{fact:days}"}]}, False),
])
def test_each_typed_field_that_names_an_output_reads_it(project, field, reads):
    facts = [{"id": "rows", "kind": "measured", "command": "grep -c x Outputs/note.md"}, {"id": "days", "kind": "measured", "command": "ls"}]
    assert bool(owes("who-reads", NOTE, {**step(), **field}, facts=facts)) is not reads
    board = output("Outputs/note.md", holds=[column("Status")])
    assert bool(owes("who-updates", board, output("docs/rows.md"), {**step(), **field}, facts=facts)) is reads


def test_a_source_of_a_later_sprint_reads_the_output(project):
    spec = plan(tasks=[NOTE])
    spec["sprints"].append({"number": 2, "sources": [{"path": "Sprint-01-Rows/Session-01-Sort/Outputs/note.md"}]})
    assert asked(spec, "who-reads") == {}
    spec["sprints"][1]["sources"][0]["path"] = "Sprint-01-Rows/Session-01-Sort/Outputs/days.md"
    assert asked(spec, "who-reads")


@pytest.mark.parametrize("text,names", [
    ("Use Node.js here.", False), ("Use Next.js here.", False), ("It is about 3.5/4.0 wide.", False), ("It moves 2/3.5GB now.", False),
    ("Use tools/node.js here.", True), ("Use rows.js here.", True), ("Follow docs/v1.5.md here.", True), ("See man/rows.1 here.", True),
])
def test_a_product_or_a_fraction_is_no_file(project, text, names):
    assert bool(owes("untyped-statement", step(text))) is names


def test_a_product_name_is_a_file_where_one_stands(project):
    project("x", "node.js")
    assert owes("untyped-statement", step("Use node.js here."))
    assert "call-fails" not in {ask.id for ask in pq.missing_answers([project(design(text="It runs on Node.js."))])}
    assert "call-fails" in {ask.id for ask in pq.missing_answers([project(design(text="It loads rows.js."))])}
    decision = item("D1", "Every runtime is tested.", tasks=["LDG-S01-01-01"])
    task = criterion("The runtimes work.", covers=["D1"], items=["Node.js", "Deno"])
    assert asked(plan(decision, tasks=[task], answers=[answer("full-list", "items[0]", "Next.js, Deno")]), "full-list")["items[0]"].missing[0].startswith("`Next.js`")


def test_a_file_inside_a_longer_name_is_no_source_of_a_command(project):
    def judges(origin):
        return owes("who-judges", {**step(runs=[{"command": "python tools/count.py data.md"}]), **output("docs/a.md", holds=[column("Rows", origin)])})
    assert judges("step 1: python tools/count.py") == {}
    assert judges("step 1: data.md") == {}
    assert judges("step 1: a.md")


@pytest.mark.parametrize("name,expected", [
    ("rowTotal", True), ("totalAmount", True), ("row_count", True), ("sumOfDays", True), ("discount", False), ("Account", False), ("summary", False), ("subtotal", False),
])
def test_a_total_is_found_in_a_compound_name(project, name, expected):
    assert bool(owes("data-steps", output("docs/rows.md", holds=[column(name)]))) is expected


@pytest.mark.parametrize("name,expected", [("row_status", True), ("paidState", True), ("Status", True), ("statement", False), ("estate", False)])
def test_a_status_is_found_in_a_compound_name(project, name, expected):
    tasks = (output("docs/board.md", holds=[column(name)]), output("docs/rows.md"), step(reads=[{"path": "docs/board.md"}]))
    assert bool(owes("who-updates", *tasks)) is expected


# --- More cases of the moments `spec` and `design` ---

@pytest.mark.parametrize("code,expected", [
    ("shutil.rmtree(p)", "rm"), ("os.rmdir(p)", "rm"), ("os.removedirs(p)", "remove"), ("fs.rmSync(p)", "rm"), ("fs.unlinkSync(p)", "unlink"), ("db.deleteMany()", "delete"),
    ("db.bulkDelete(p)", "delete"), ("DropTable(p)", "drop"), ("path.unlink()", "unlink"), ("# overwritten each day", "overwrite"), ("db.DELETE_ROWS()", "delete"),
    ("text.removeprefix(p)", None), ("platform.confirm()", None), ("dropDown.open()", None), ("backdrop(p)", None), ("armRest(p)", None), ("rmse(p)", None),
])
def test_a_compound_call_that_destroys_owes_destructive(project, code, expected):
    project(design(text="It adds rows.", name="old_rows"))
    add_file("src/prune.py", f"{code}\n")
    found = asked_of_spec(risky(), "destructive")
    assert found[TASK].seen == f"{expected} in src/prune.py" if expected else found == {}


def _export(**more):
    return {"agent": "Opus", "outputs": [{"path": "src/export.py", "action": "create"}], **more}


def test_destructive_finds_a_part_whose_answers_stand_beside_the_design(project):
    project("It exports rows.\n", "old.md")
    project("Design: old.md\n\n" + design(text="It deletes rows.", name="export"), "ans.md")
    for path, owed in (("old.md", True), ("ans.md", True), ("other.md", False)):
        one = item("D1", source={"path": path, "part": "## export"}, tasks=["LDG-S01-01-01"])
        assert bool(asked_of_spec(plan(one, design=["old.md", "ans.md"], tasks=[_export()]), "destructive")) is owed, path
        change = _export(changes=[{"kind": "add", "design": f"{path}#export"}])
        assert bool(asked_of_spec(plan(design=["old.md", "ans.md"], tasks=[change]), "destructive")) is owed, path


def test_destructive_reads_only_the_design_that_the_change_names(project):
    project(design(text="It adds rows.", name="export"), "a.md")
    project(design(text="It deletes rows.", name="export"), "b.md")
    for named, owed in (("a.md#export", False), ("a.md ## export", False), ("b.md#export", True), ("export", True), ("## export", True), ("b.md#other", False)):
        spec = plan(design=["a.md", "b.md"], tasks=[_export(changes=[{"kind": "add", "design": named}])])
        assert bool(asked_of_spec(spec, "destructive")) is owed, named


@pytest.mark.parametrize("named,owed", [
    ("docs/d.md ## Purge job", True), ("d.md ## Purge job", True), ("the part ### Purge job", True), ("`d.md` ## `Purge job`", True), ("docs/d.md, the part ### Purge job", True),
    ("Purge job", True), ("./docs/d.md#Purge job", True), ("e.md ## Purge job", False), ("d.md ## Sort job", False), ("d.md", False), ("#", False), ("d.md ## Purge", False),
    ("d.md ## C# export", True), ("C# export", True),
])
def test_a_change_names_its_design_part_by_a_short_path_or_behind_a_sentence(project, named, owed):
    texts = {"Purge job": "It deletes rows.", "Sort job": "It adds rows.", "C# export": "It drops rows."}
    add_file("docs/d.md", "## Design Parts\n" + "".join(f"\n### {name}\n\n**Kind:** code\n\n{text}\n" for name, text in texts.items()))
    change = _export(changes=[{"kind": "add", "design": named}])
    assert bool(asked_of_spec(plan(design=["docs/d.md"], tasks=[change]), "destructive")) is owed
    if "." not in named and "part" not in named:
        one = item("D1", source={"path": "docs/d.md", "part": named}, tasks=["LDG-S01-01-01"])
        assert bool(asked_of_spec(plan(one, design=["docs/d.md"], tasks=[_export()]), "destructive")) is owed


def test_the_form_of_a_design_owes_no_uncovered_source(project):
    for kind in pq.KINDS:
        project(f"# Design\n\n## Design Parts\n\n{pq.form(kind)}\n{pq.form_of_design()}")
        found = asked_of_spec(plan(design=["design.md"]), "uncovered-source")
        text = pq.KIND_EXAMPLES[kind][1]
        assert list(found) and all(words.split('"')[1] in text for words in found), (kind, list(found))
        assert asked_of_spec(plan(quoting("D1", text, path="design.md"), design=["design.md"]), "uncovered-source") == {}, kind


def test_a_text_outside_the_answers_of_a_design_owes_uncovered_source(project):
    text = design(text="It adds rows.\n\n- Print each total.", answers={"call-fails": "- error: it stops"}, whole={"open-choice": "none"})
    project("Design: old.md\n\nEach row is new.\n\n" + text + "\n## Limits\n\nNo row is lost.\n")
    found = " ".join(asked_of_spec(plan(design=["design.md"]), "uncovered-source"))
    assert all(words in found for words in ("Each row is new.", "It adds rows.", "Print each total.", "No row is lost."))
    assert not any(words in found for words in ("old.md", "Kind", "it stops", "none"))
    project("**Kind:** a ledger\n", "design.md")
    assert asked_of_spec(plan(design=["design.md"]), "uncovered-source")


def test_an_item_about_a_design_covers_the_file_with_its_answers(project):
    project("Sum the rows.\n", "old.md")
    project("Design: old.md\n\n" + design(text="It adds rows.", name="export"), "ans.md")
    items = [quoting("D1", "Sum the rows.", path="old.md"), item("D2", "It adds rows.", source={"path": "old.md", "part": "## export"})]
    assert asked_of_spec(plan(*items, design=["old.md", "ans.md"]), "uncovered-source") == {}
    assert asked_of_spec(plan(items[0], design=["old.md", "ans.md"]), "uncovered-source")


def test_quoted_words_that_a_sprint_leaves_to_a_later_plan_are_settled(project):
    project("Print each invoice.\n\nSort the rows.\n", "r.md")
    for part, left in (('"Print each invoice."', ["Sort"]), ("Print each invoice.", ["Sort"]), ("whole file", []), ('"Print no invoice."', ["Print", "Sort"])):
        spec = plan()
        spec["sprints"][0]["sources"] = [{"path": "r.md", "part": part, "left_to": "the next plan"}]
        assert [about.split('"')[1].split()[0] for about in asked_of_spec(spec, "uncovered-source")] == left, part


@pytest.mark.parametrize("part,left", [
    ("## Totals", ["Draw"]), ("Totals", ["Draw"]), ("`Totals`", ["Draw"]), ("totals ", ["Draw"]), ('"Totals"', ["Draw", "Print", "Mail"]), ("Sort the totals.", ["Draw", "Print", "Mail"]),
    ("## Sort the totals.", ["Draw", "Print", "Sort", "Mail"]), ("#", ["Draw", "Print", "Sort", "Mail"]), ("## Empty", ["Draw", "Print", "Sort", "Mail"]), ("Empty", ["Draw", "Print", "Sort", "Mail"]),
])
def test_a_heading_typed_without_its_mark_leaves_its_whole_section_to_a_later_plan(project, part, left):
    project("# Wishes\n\n- Draw an empty line.\n\n## Totals\n\n- Print each invoice.\n- Sort the totals.\n- Mail it out.\n\n## Empty\n", "r.md")
    spec = plan()
    spec["sprints"][0]["sources"] = [{"path": "r.md", "part": part, "left_to": "the next plan"}]
    assert [about.split('"')[1].split()[0] for about in asked_of_spec(spec, "uncovered-source")] == left


def test_an_answer_that_only_cites_a_fact_or_a_claim_is_an_answer(project):
    decision = item("D1", "Each route is scanned.", tasks=["LDG-S01-01-01"])
    task = criterion("The routes are scanned.", covers=["D1"], items_from="{fact:F1}")
    for text, open_ in (("{fact:F1}", False), ("the fact {fact:F1}", False), ("{claim:K1}", False), ("{fact:<id>}", True), ("{fact:}", True), ("{the members}", True), ("<the members>", True)):
        spec = plan(decision, tasks=[dict(task, answers=[answer("left-open", "task", text)], steps=[{"text": "Do it."}])], answers=[answer("full-list", "items[0]", text)])
        assert bool(asked(spec, "left-open")) is open_, text
        if "claim" not in text:
            assert bool(asked(spec, "full-list")) is open_, text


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


@pytest.mark.parametrize("named", ["docs/old.md", "old.md"])
@pytest.mark.parametrize("more", [False, True])
def test_the_design_behind_an_answers_file_is_no_hit_of_its_search(project, named, more):
    add_file("docs/old.md", "It adds the invoices.\n")
    search = {"already-there": "- search: `grep -rl invoices docs`\n- hits: none"}
    add_file("docs/ans.md", f"Design: {named}\n\n" + design(text="It adds the invoices.", answers=search))
    if more:
        add_file("docs/more.md", "The invoices.\n")
    left = [line for ask in pq.missing_answers(["docs/old.md", "docs/ans.md"]) if ask.id == "already-there" for line in ask.missing]
    assert left == (["a row for each hit that the search prints: `docs/more.md`"] if more else [])


def test_a_product_name_is_no_record_of_a_program(project):
    text = "| Outcome | Shows | Record |\n|---|---|---|\n| a | one | {} |\n| b | two | `out/b.json` |\n"
    for record, open_ in (("Node.js", True), ("times.js", False)):
        assert ("names the file" in missing(project(design("experiment", answers={"separates": text.format(record)})), "separates")) is open_


# --- The registry as a whole ---

SPEC_IDS = {"uncovered-source", "source-says", "other-branch", "destructive", "no-gate", "agent-tier"}
TASK_IDS = {"full-list", "endings", "go-on-values", "who-judges", "data-steps", "left-open", "untyped-statement", "read-size", "true-of-target",
            "unknown-command", "shared-number", "must-stay", "who-reads", "who-updates"}


def test_the_registry_names_each_question_about_the_spec_and_the_tasks_once():
    for moment, ids in (("spec", SPEC_IDS), ("tasks", TASK_IDS)):
        assert sorted(question.id for question in pq.QUESTIONS if question.moment == moment) == sorted(ids)
    assert not {question.id for question in pq.QUESTIONS if question.moment == "design"} & (SPEC_IDS | TASK_IDS)


def test_an_answered_question_about_a_task_returns_on_request(project):
    task = {**step("Describe the rows."), "answers": [answer("left-open", "task", "none")]}
    assert owes("left-open", task) == {}
    assert asked(plan(tasks=[task]), "left-open", answered=True)[FIRST].missing == ()


def test_the_questions_about_the_tasks_read_only_sessions_of_version_2(project):
    spec = plan(item("D1", "Every page is new."), tasks=[{**step("Task 7 sorts only docs/a.md."), **NOTE}])
    assert pq.owed(spec, "tasks", config={})
    assert pq.owed(dict(spec, spec_version=1), "tasks", config={}) == []
    spec["sprints"][0]["sessions"][0]["spec_version"] = 2
    assert "full-list" not in {ask.id for ask in pq.owed(dict(spec, spec_version=1), "tasks", config={})}
    assert pq.owed(dict(spec, spec_version=1), "tasks", config={})


def test_a_field_of_a_wrong_type_ends_in_no_traceback(project):
    for value in (None, 7, "x", [None], ["x"], {"x": 1}, [{"path": 7, "text": 7, "name": 7, "from": 7, "command": 7, "new": 7, "holds": 7}]):
        for key in ("steps", "criteria", "outputs", "changes", "claims", "effects", "takes", "verdicts", "facts"):
            pq.owed(plan(tasks=[{**step("Task 7 sorts only docs/a.md."), **NOTE, key: value}]), "tasks", config={})


def test_the_lint_accepts_a_correct_answer_to_a_question_about_the_spec():
    spec = make_spec_2()
    spec["items"][0]["statement"] = "The ledger stays flat unless a second writer comes."
    question = answer("other-branch", "items[0]", "stop, no fact because the writer is a person")
    assert "items[0]" in {ask.about for ask in pq.owed(spec, "spec", config={}) if ask.id == "other-branch"}
    spec["answers"] = [question]
    assert sp.lint_spec(json.loads(json.dumps(spec)), TEMPLATES) == []
    assert not {ask.about for ask in pq.owed(spec, "spec", config={}) if ask.id == "other-branch"} & {"items[0]"}
