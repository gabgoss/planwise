"""Tests for scripts/render_criteria.py: the criteria and the guardrails on each level of a plan."""

import copy
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
SCRIPTS = Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import render_criteria as rc
import scaffold_plan as sp
from test_plan_fields import Sample
from test_render_rows import (
    INDEX,
    MASTER,
    ORCHESTRATION,
    PARSE,
    REPORT,
    SPRINT_PLAN,
    pairs_of,
    render_2,
    table_under,
)
from test_scaffold_plan import TEMPLATES, make_spec

TASK_1, TASK_3 = "QZX-S01-01-01", "QZX-S01-02-01"
ORCHESTRATION_2 = "Sprint-01-LedgerCore/Session-02-WriteReport/QZX-S01-02-Orchestration.md"
ALL_PASS = {"id": "E1", "kind": "exit criterion", "statement": "All tests pass | on each system.", "tasks": [TASK_1]}
PROOF = f"  - must: {TASK_1} C1, check C1.1: `python -m pytest tests/test_parse.py` → expect exit 0"
GUARD = "| # | Guardrail |"


@pytest.fixture
def sample(tmp_path):
    return Sample(tmp_path)


def criteria_in(files, file):
    return dict(pairs_of(files[file]))["criteria"]


def add(sample, *items, covers=0):
    """Put items into the plan, and let a criterion of the first task cover them."""
    sample.spec["items"] += items
    sample.task["criteria"][covers].setdefault("covers", []).extend(item["id"] for item in items)


# ---- one text on each level

@pytest.mark.parametrize("scope", ["plan", "S01", "S01-01", None])
def test_an_exit_criterion_reads_the_same_on_the_three_levels(sample, scope):
    add(sample, {**ALL_PASS, **({"scope": scope} if scope else {})})
    files = render_2(sample)[1]
    wanted = ["- [ ] E1: All tests pass | on each system.", PROOF]
    for file in (MASTER, SPRINT_PLAN, ORCHESTRATION):
        lines = criteria_in(files, file)
        assert lines.count(wanted[0]) == 1
        assert lines[lines.index(wanted[0]):][:2] == wanted
    assert criteria_in(files, ORCHESTRATION_2) == ["None: no exit criterion of the plan binds this session."]


def test_the_master_plan_puts_each_criterion_under_the_heading_of_its_scope(sample):
    add(sample, {**ALL_PASS, "scope": "S01-01"}, {"id": "E2", "kind": "exit criterion", "statement": "The ledger opens.", "tasks": [TASK_1]},
        {"id": "E3", "kind": "exit criterion", "statement": "A sprint that the plan lacks.", "scope": "S07", "tasks": [TASK_1]})
    lines = criteria_in(render_2(sample)[1], MASTER)
    project = next(k for k, line in enumerate(lines) if line.startswith("### Project Complete When:"))
    assert lines[0].startswith("### Sprint-01 Complete When:")
    assert [line for line in lines[:project] if line.startswith("- [ ]")] == ["- [ ] E1: All tests pass | on each system."]
    assert [line for line in lines[project:] if line.startswith("- [ ]")] == [
        "- [ ] E2: The ledger opens.", "- [ ] E3: A sprint that the plan lacks.", "- [ ] All sprints complete — Owner: QZX-S01-02",
        '- [ ] Every item in **Resolves:** is COMPLETE with a dated resolution note (or Resolves is "none") — Owner: QZX-S01-02']


def test_each_sprint_has_a_heading_of_its_own(sample):
    session = copy.deepcopy(sample.spec["sprints"][0]["sessions"][1])
    sample.spec["sprints"].append({"number": 2, "name": "Later", "purpose": "Later work", "sessions": [{**session, "number": 1}]})
    sample.files["S02-01"] = copy.deepcopy(sample.files["S01-02"])
    sample.files["S02-01"]["items"][0]["tasks"] = ["QZX-S02-01-01"]
    lines = criteria_in(render_2(sample)[1], MASTER)
    at = next(k for k, line in enumerate(lines) if line.startswith("### Sprint-02 Complete When:"))
    assert lines[at + 1] == "None: no exit criterion of the plan binds this sprint alone."
    assert "- [ ] All sprints complete — Owner: QZX-S02-01" in lines


@pytest.mark.parametrize("last", [[], [{"number": 1, "name": "Late", "objective": "Print.", "mode": "DIRECT", "tasks": []}]])
def test_the_last_session_with_a_task_owns_the_items_of_the_plan(sample, last):
    """A sprint that waits for its design has no session yet, or one without a task."""
    first = sample.spec["sprints"][0]
    sample.spec["sprints"].append({**{key: value for key, value in first.items() if key != "sessions"}, "number": 2, "name": "Print", "sessions": last})
    if last:
        sample.files["S02-01"] = {"tasks": []}
    assert "- [ ] All sprints complete — Owner: QZX-S01-02" in render_2(sample)[1][MASTER].split("\n")


def test_a_plan_with_a_gate_keeps_the_item_on_its_gates(sample):
    wanted = "- [ ] Every row of User-Action Gates is resolved — Owner: QZX-S01-02"
    assert wanted not in criteria_in(render_2(sample)[1], MASTER)
    sample.spec["sprints"][0]["sessions"][0]["gates"] = [{"id": "G9", "before": TASK_1, "hands": "Read the notes", "outcomes": [
        {"value": "yes", "then": "this task", "allows": "yes"}, {"value": "no answer", "then": "stop"}]}]
    assert wanted in criteria_in(render_2(sample)[1], MASTER)


def test_a_criterion_that_only_reports_says_so_on_each_level(sample):
    add(sample, ALL_PASS)
    sample.task["criteria"][0]["strength"] = "report"
    files = render_2(sample)[1]
    assert PROOF.replace("must:", "report:") in criteria_in(files, SPRINT_PLAN)
    assert "- [ ] C1 (report): The parser reads a row of three cells." in criteria_in(files, PARSE)


def test_an_exit_criterion_names_each_task_and_each_check_that_proves_it(sample):
    add(sample, {**ALL_PASS, "tasks": [TASK_1, TASK_3]})
    sample.report["criteria"][0]["covers"] = ["E1"]
    sample.task["criteria"][0]["checks"].append({"method": "Read each row.", "reads": ["none"], "expect": ['seen "three cells"'], "fails_on": "today", "folder": "docs"})
    lines = criteria_in(render_2(sample)[1], ORCHESTRATION)
    assert lines[1:] == [PROOF, f"  - must: {TASK_1} C1, check C1.2: Read each row. Expect seen \"three cells\"",
                         f"  - must: {TASK_3} C1, check C1.1: `grep -c '^## Rows' \"{{run:plan_root}}/Sprint-01-LedgerCore/Session-02-WriteReport/Outputs/report.md\"` → expect == 1"]


def test_a_proof_names_the_outputs_of_its_own_session_from_the_project_root(sample):
    sample.spec["items"].append({**ALL_PASS, "tasks": [TASK_3]})
    sample.report["criteria"][0]["covers"] = ["E1"]
    files = render_2(sample)[1]
    wanted = "`grep -c '^## Rows' \"{run:plan_root}/Sprint-01-LedgerCore/Session-02-WriteReport/Outputs/report.md\"`"
    for file in (MASTER, SPRINT_PLAN, ORCHESTRATION_2):
        assert any(wanted in line for line in criteria_in(files, file)), file


def test_a_proof_with_a_base_names_the_session_of_the_commit(sample):
    add(sample, ALL_PASS)
    sample.task["criteria"][0]["checks"][0]["command"] = "git diff --check {base} -- src/orchard/parse.py"
    for file in (MASTER, SPRINT_PLAN, ORCHESTRATION):
        assert any("with the base commit of QZX-S01-01 →" in line for line in criteria_in(render_2(sample)[1], file))


def test_a_command_of_several_lines_stays_inside_its_criterion(sample):
    add(sample, ALL_PASS)
    sample.task["criteria"][0]["checks"][0].update(command="python - <<'END'\n## x\nEND", folder="tools")
    lines = criteria_in(render_2(sample)[1], ORCHESTRATION)
    assert lines[1:] == [f"  - must: {TASK_1} C1, check C1.1: the command below, in the folder `tools` → expect exit 0", "", "    ```", "    python - <<'END'", "    ## x", "    END", "    ```"]


def test_an_exit_criterion_that_no_task_proves_says_so(sample):
    sample.spec["items"] += [{**ALL_PASS, "tasks": []}, {"id": "E2", "kind": "exit criterion", "statement": "The press runs.", "owed_to": "OrchardPress", "owed_when": "exists press"}]
    lines = criteria_in(render_2(sample)[1], MASTER)
    assert "  - No criterion of a task proves it" in lines and "  - owed to OrchardPress, when: exists press" in lines


# ---- the guardrails

def test_a_guardrail_names_the_step_and_the_check_that_keep_it(sample):
    add(sample, {"id": "G1", "kind": "guardrail", "statement": "No row | is lost.", "tasks": [TASK_1]})
    files = render_2(sample)[1]
    assert table_under(files[SPRINT_PLAN], GUARD)[1:] == [["1", "G1: No row | is lost.", "-", f"{TASK_1} step 1", (
        f'Success Criterion "The parser reads a row of three cells.", must: {TASK_1} C1, check C1.1: `python -m pytest tests/test_parse.py` → expect exit 0')]]
    assert "| 1 | G1: No row \\| is lost. |" in files[SPRINT_PLAN]
    assert "  - Guardrail G1: No row | is lost." in criteria_in(files, PARSE)


def test_a_step_that_covers_a_guardrail_wins_over_the_steps_of_its_criterion(sample):
    add(sample, {"id": "G1", "kind": "guardrail", "statement": "No row is lost.", "tasks": [TASK_1]})
    sample.task["steps"][1]["covers"] = ["G1"]
    assert table_under(render_2(sample)[1][SPRINT_PLAN], GUARD)[1][3] == f"{TASK_1} step 2"


def test_a_sprint_without_a_guardrail_keeps_the_head_of_the_table(sample):
    assert len(table_under(render_2(sample)[1][SPRINT_PLAN], GUARD)) == 1


def later_sprint(sample):
    """A second sprint, whose tasks cover no item of the plan."""
    session = copy.deepcopy(sample.spec["sprints"][0]["sessions"][1])
    sample.spec["sprints"].append({"number": 2, "name": "Later", "purpose": "Later work", "sessions": [{**session, "number": 1}]})
    sample.files["S02-01"] = copy.deepcopy(sample.files["S01-02"])
    sample.files["S02-01"]["items"][0]["tasks"] = ["QZX-S02-01-01"]
    return "Sprint-02-Later/QZX-S02-Sprint-Plan.md"


@pytest.mark.parametrize("scope, count", [("plan", 1), (None, 1), ("S02", 1), ("S01", 0), ("S01-01", 0)])
def test_a_guardrail_binds_each_sprint_of_its_scope(sample, scope, count):
    later = later_sprint(sample)
    add(sample, {"id": "G1", "kind": "guardrail", "statement": "No row is lost.", "tasks": [TASK_1], **({"scope": scope} if scope else {})})
    files = render_2(sample)[1]
    assert [row[3] for row in table_under(files[later], GUARD)[1:]] == [f"{TASK_1} step 1"] * count
    assert len(table_under(files[SPRINT_PLAN], GUARD)) == 2


def test_an_exit_criterion_of_the_plan_stays_with_the_sprint_that_proves_it(sample):
    later = later_sprint(sample)
    add(sample, {**ALL_PASS, "scope": "plan"})
    assert criteria_in(render_2(sample)[1], later) == ["None: no exit criterion of the plan binds this sprint."]


def test_a_command_of_several_lines_is_named_in_a_table_cell(sample):
    add(sample, {"id": "G1", "kind": "guardrail", "statement": "No row is lost.", "tasks": [TASK_1]})
    sample.task["criteria"][0]["checks"][0].update(command="python - <<'END'\nimport sys\nprint(1 | 2)\nEND", folder="tools")
    files = render_2(sample)[1]
    cell = table_under(files[SPRINT_PLAN], GUARD)[1][4]
    assert cell.endswith(f"C1, check C1.1: the command of check C1.1 in {TASK_1}, in the folder `tools` \u2192 expect exit 0")
    assert "```" not in cell and "import sys" not in cell




# ---- the criteria of a task

def test_a_task_prints_each_criterion_and_the_checks_that_the_build_adds(sample):
    files = render_2(sample, config={"build_commands": {"lint": "ruff check {path}", "test": "pytest -q"}})[1]
    assert criteria_in(files, PARSE) == [
        "- [ ] C1 (must): The parser reads a row of three cells.", "  - Check: C1.1", "- [ ] C2 (must): The notes explain the row format.", "  - Check: C2.1",
        "- [ ] Each check that the build adds gives its expected result: lint 1, test 1, callers 1, line ends 1, size 1, size 2"]
    # A task with a producer in another session also tests that the producer has ended.
    assert any("build adds" in line and "producer 1" in line for line in criteria_in(files, REPORT))


def test_a_criterion_prints_its_items_and_its_accepted_outcomes(sample):
    sample.task["criteria"][0].update(items=["a row\nof one cell", "a | b"], items_from="docs/orchard-guide.md ## Ledger", outcomes=[
        {"value": "refuted", "then": "stop, and ask"}, {"value": "not applicable", "then": "this task goes on"}])
    assert criteria_in(render_2(sample)[1], PARSE)[1:3] == [
        "  - Items: a row of one cell; a | b; each other one of `docs/orchard-guide.md ## Ledger`",
        "  - Accepted outcomes: `refuted`: stop, and ask; `not applicable`: this task goes on"]


def test_a_command_of_several_lines_that_lists_the_items_stands_in_a_fence(sample):
    sample.task["criteria"][0].update(items=["a row"], items_from="python - <<'END'\nprint(1)\nEND")
    assert criteria_in(render_2(sample)[1], PARSE)[1:7] == [
        "  - Items: a row; each other one of the command below", "", "    ```", "    python - <<'END'", "    print(1)", "    END"]


def test_a_criterion_prints_the_full_statement_of_the_kinds_that_need_a_proof(sample):
    add(sample, *({"id": f"X{k}", "kind": kind, "statement": f"Statement {k}\nof the plan.", "tasks": [TASK_1]} for k, kind in enumerate(
        ("constraint", "guardrail", "exit criterion", "hypothesis", "requirement"), 1)))
    lines = criteria_in(render_2(sample)[1], PARSE)
    assert lines[2:6] == ["  - Constraint X1: Statement 1 of the plan.", "  - Guardrail X2: Statement 2 of the plan.",
                          "  - Exit criterion X3: Statement 3 of the plan.", "  - Hypothesis X4: Statement 4 of the plan."]
    assert not any("X5" in line for line in lines)


def test_a_criterion_prints_an_item_of_the_step_whose_work_it_proves(sample):
    sample.spec["items"].append({"id": "X1", "kind": "constraint", "statement": "One writer only.", "tasks": [TASK_1]})
    sample.task["steps"][0]["covers"].append("X1")
    lines = criteria_in(render_2(sample)[1], PARSE)
    assert lines.index("  - Constraint X1: One writer only.") < lines.index("- [ ] C2 (must): The notes explain the row format.")


def test_a_criterion_without_a_text_is_refused(sample):
    del sample.task["criteria"][1]["text"]
    with pytest.raises(ValueError, match=rf"{TASK_1}, C2, `text`: the criterion says nothing"):
        render_2(sample)


# ---- the documents that keep the markers of the author

def test_a_task_without_criteria_keeps_the_markers_of_the_author(sample):
    del sample.index["criteria"]
    assert "- [ ] <!-- FILL: {Measurable criterion 1} -->" in criteria_in(render_2(sample)[1], INDEX)


def test_each_handler_declines_for_version_1():
    files = sp.render_all(make_spec(), TEMPLATES)[0]
    assert sum("- [ ] <!-- FILL: {Measurable criterion 1} -->" in text for text in files.values()) > 3
    assert not any("no exit criterion of the plan binds" in text for text in files.values())


def test_a_line_of_a_detail_stays_below_its_criterion():
    assert rc.criteria_lines([rc.Criterion("One", ["two\n\nthree"]), rc.Criterion("Four", [])]) == ["- [ ] One", "  - two", "", "    three", "- [ ] Four"]
