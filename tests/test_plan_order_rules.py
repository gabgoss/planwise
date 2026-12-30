"""Tests for scripts/plan_order_rules.py: work after each gate answer, a typed dependency, a cycle, and the prerequisites of a session."""

import copy
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import plan_fields as pf
import plan_order_rules as rules
import test_plan_fields as base
from test_plan_fields import _one, _read, _recovery, _write
from test_scaffold_plan import make_spec

# pytest finds a fixture by its name in the module of the test.
sample = base.sample
FIRST, INDEX, REPORT = "QZX-S01-01-01", "QZX-S01-01-02", "QZX-S01-02-01"
ONE, TWO, LATE = "sprint[0].session[0].task[0]", "sprint[0].session[0].task[1]", "sprint[0].session[1].task[0]"
NOTES = "docs/parse-notes.md"


def _gate(sample, value, then, allows="yes", before=FIRST, session=0):
    sample.spec["sprints"][0]["sessions"][session]["gates"] = [{"id": "A1", "before": before, "hands": "docs/orchard-guide.md", "outcomes": [
        {"value": "start", "allows": "yes", "then": "this task: start"}, {"value": value, "allows": allows, "then": then},
        {"value": "wait", "allows": "no", "then": "stop"}]}]


def _run(sample, rule):
    """The errors of one rule, behind `derive`."""
    sample.hold_parts()
    spec, errors = sample.derived()[0], []
    rule(spec, sample.config, sample.root, list(pf._walk(spec, sample.config, sample.root)), errors, [])
    return errors


def _item(sample, *tasks, kind="requirement", **more):
    sample.spec["items"].append({"id": "R3", "kind": kind, "statement": "The rows are listed.", "tasks": list(tasks), **more})


# ---- the work after a gate answer

@pytest.mark.parametrize("allows", ["yes", "no"])
def test_a_read_whose_producer_one_answer_skips_is_refused(sample, allows):
    _gate(sample, "skip the probe", f"{REPORT}: go on", allows)
    _one([error for error in sample.errors() if error.startswith(LATE)], f"{LATE}.steps[0].reads[0]", "if_absent", "skip the probe", "gate A1", FIRST, NOTES)
    sample.report["steps"][0]["reads"][0]["if_absent"] = "The report says that no format is known"
    assert [error for error in sample.errors() if error.startswith(LATE)] == []


def test_a_check_that_reads_the_missing_file_is_refused_too(sample):
    _gate(sample, "skip the probe", f"{INDEX}: go on")
    sample.index["criteria"][0]["checks"][0]["reads"].append(NOTES)
    _one([e for e in _run(sample, rules.gate_answers) if e.startswith(TWO)], f"{TWO}.criteria[0].checks[0]", NOTES, "skip the probe")
    sample.index["steps"][0]["reads"].append(_read(NOTES, if_absent="The notes stay short"))
    assert not [e for e in _run(sample, rules.gate_answers) if e.startswith(TWO)]


def test_a_file_that_a_command_names_by_a_list_fact_is_an_input(sample):
    _gate(sample, "skip the probe", f"{INDEX}: go on")
    sample.spec["facts"].append({"id": "files", "kind": "set", "value": ["docs/orchard-guide.md", NOTES], "from": "assumption"})
    sample.index["steps"][0]["runs"] = [{"command": "cat {fact:files}"}]
    _one([e for e in _run(sample, rules.gate_answers) if e.startswith(TWO)], f"{TWO}.steps[0].runs[0]", NOTES)
    sample.spec["facts"][-1]["value"].pop()
    assert not [e for e in _run(sample, rules.gate_answers) if e.startswith(TWO)]


def test_a_value_of_a_skipped_task_is_missing(sample):
    _gate(sample, "skip the probe", f"{INDEX}: go on")
    sample.spec["facts"].append({"id": "best_key", "kind": "handoff", "made_by": FIRST, "command": "cat key.txt", "counted": "text: the key"})
    sample.index["steps"][0]["text"] = "Describe {fact:best_key}."
    _one([e for e in _run(sample, rules.gate_answers) if e.startswith(TWO)], "best_key", FIRST, "skip the probe")


@pytest.mark.parametrize("then", ["this task: start", f"{FIRST}: start", "stop, and ask the user"])
def test_an_answer_that_skips_nothing_takes_no_input_away(sample, then):
    _gate(sample, "later", then)
    assert _run(sample, rules.gate_answers) == []


def test_an_edited_file_is_there_without_its_writer(sample):
    _gate(sample, "skip the probe", f"{REPORT}: go on", before=INDEX)
    sample.report["steps"][0]["reads"].append(_read("docs/index-notes.md", part="## Keys"))
    assert _run(sample, rules.gate_answers) == []


def test_a_gate_at_the_session_end_skips_the_tasks_of_the_next_session(sample):
    other = copy.deepcopy(sample.spec["sprints"][0]["sessions"][1])
    other.update(number=3, name="CheckReport")
    sample.spec["sprints"][0]["sessions"].append(other)
    sample.files["S01-03"] = copy.deepcopy(sample.files["S01-02"])
    sample.files["S01-03"]["items"][0]["tasks"] = ["QZX-S01-03-01"]
    sample.report["outputs"][0]["path"] = "docs/report.md"
    sample.spec["sprints"][0]["sessions"][1]["tasks"][0]["outputs"][0]["path"] = "docs/report.md"
    sample.files["S01-03"]["tasks"][0]["steps"][0]["reads"] = [_read("docs/report.md", part="## Rows")]
    _gate(sample, "no report", "QZX-S01-03-01: go on", before="session end")
    _one(_run(sample, rules.gate_answers), "sprint[0].session[2].task[0].steps[0].reads[0]", "docs/report.md", REPORT, "no report")


def test_an_item_whose_tasks_run_only_in_part_is_refused(sample):
    _item(sample, FIRST, REPORT)
    _gate(sample, "B", f"{INDEX}: go on")
    sample.report["steps"][0]["reads"] = [_read("docs/orchard-guide.md", part="## Ledger")]
    _one(_run(sample, rules.gate_answers), "sprint[0].session[0].gates[0].outcomes[1]", "answer B", "R3", REPORT, FIRST, "owed_to")


@pytest.mark.parametrize("arrange", [
    lambda s: s.spec["items"][-1].update(owed_to="BB-7", owed_when="exists x"),
    lambda s: s.spec["items"][-1].update(tasks=[FIRST]),
    lambda s: s.spec["items"][-1].update(tasks=[INDEX, REPORT]),
    lambda s: s.spec["items"][-1].update(kind="constraint"),
    lambda s: _gate(s, "B", f"{INDEX}: go on and do the rest of R3"),
    lambda s: _gate(s, "B", f"{INDEX}: go on, and {REPORT} does the rest"),
])
def test_an_item_whose_rest_somebody_does_passes(sample, arrange):
    _item(sample, FIRST, REPORT)
    _gate(sample, "B", f"{INDEX}: go on")
    sample.report["steps"][0]["reads"] = [_read("docs/orchard-guide.md", part="## Ledger")]
    arrange(sample)
    assert _run(sample, rules.gate_answers) == []


def test_a_gate_whose_answer_has_been_given_is_not_walked(sample):
    _gate(sample, "skip the probe", f"{INDEX}: go on")
    _item(sample, FIRST, REPORT)
    assert _run(sample, rules.gate_answers) != []
    _recovery(sample, "COMPLETE", "PENDING")
    assert _run(sample, rules.gate_answers) == []


def _commit_fact(sample, made_by, command="git rev-parse HEAD"):
    sample.spec["facts"].append({"id": "kept", "kind": "handoff", "made_by": made_by, "command": command, "counted": "text: a commit"})


def _at(sample, path=NOTES, task=None):
    (task or sample.index)["criteria"][0]["items_from"] = f"{path} ## Row Format at {{fact:kept}}"


def test_a_read_at_a_commit_that_a_task_of_the_session_makes_is_refused(sample):
    _commit_fact(sample, FIRST)
    _at(sample)
    _one(_run(sample, rules.own_commits), f"{TWO}.criteria[0]: 'items_from'", NOTES, FIRST, "at its end")


@pytest.mark.parametrize("arrange", [
    lambda s: (_commit_fact(s, FIRST), _at(s, "docs/orchard-guide.md")),
    lambda s: (_commit_fact(s, FIRST), _at(s, task=s.report)),
    lambda s: (_commit_fact(s, f"{INDEX} step 1"), _at(s, "docs/orchard-guide.md", s.index)),
    lambda s: s.index["criteria"][0].update(items_from="docs/index-notes.md ## Keys at base"),
], ids=["a file that nobody writes", "another session", "the own task", "the base"])
def test_a_read_at_a_commit_that_holds_the_file_passes(sample, arrange):
    arrange(sample)
    assert _run(sample, rules.own_commits) == []


def test_a_commit_recorded_before_the_first_edit_passes(sample):
    sample.task["steps"].insert(0, {"text": "Record the commit."})
    sample.task["changes"][0]["step"] = 2
    sample.task["outputs"][1]["holds"][0]["from"] = "step 2"
    _commit_fact(sample, f"{FIRST} step 1")
    _at(sample)
    assert _run(sample, rules.own_commits) == []
    sample.spec["facts"][-1]["made_by"] = f"{FIRST} step 3"
    assert len(_run(sample, rules.own_commits)) == 1


def test_the_last_state_of_a_deleted_file_may_be_read_at_the_commit(sample):
    sample.spec["sprints"][0]["sessions"][0]["tasks"][0]["outputs"].append({"path": "docs/orchard-guide.md", "action": "delete"})
    _commit_fact(sample, FIRST)
    _at(sample, "docs/orchard-guide.md")
    assert _run(sample, rules.own_commits) == []


def test_a_commit_that_the_task_itself_makes_is_refused_for_each_file(sample):
    sample.task["steps"][1]["runs"] = [{"command": "git commit -m rows"}]
    _commit_fact(sample, FIRST)
    _at(sample, "docs/orchard-guide.md")
    assert len(_run(sample, rules.own_commits)) == 1


def test_a_check_and_a_command_that_compare_with_such_a_commit_are_refused(sample):
    _commit_fact(sample, FIRST)
    check = sample.index["criteria"][0]["checks"][0]
    check.update(base="{fact:kept}", command=f"diff copy.md {NOTES}")
    sample.index["steps"][0]["runs"] = [{"command": f"git show {{fact:kept}}:{NOTES}"}]
    errors = _run(sample, rules.own_commits)
    assert [error.split(": ")[0] for error in errors] == [f"{TWO}.steps[0].runs[0]", f"{TWO}.criteria[0].checks[0]"]


# ---- a typed dependency

def _depend(sample, k, *names):
    sample.spec["sprints"][0]["sessions"][0]["tasks"][k]["depends_on"] = [{"task": name, "why": "The rows"} for name in names]


def _three_sprints(sample):
    """The sample with a second and a third sprint of one session each, whose tasks are the report task."""
    for number in (2, 3):
        sprint = copy.deepcopy(sample.spec["sprints"][0])
        sprint.update(number=number, name=f"Rows{number}", sessions=[{**copy.deepcopy(sample.spec["sprints"][0]["sessions"][1]), "number": 1}])
        sample.spec["sprints"].append(sprint)
        sample.files[f"S0{number}-01"] = copy.deepcopy(sample.files["S01-02"])
        sample.files[f"S0{number}-01"]["items"] = []
        sample.files[f"S0{number}-01"]["tasks"][0]["steps"][0]["covers"] = []


def test_a_task_that_depends_on_a_later_sprint_is_refused(sample):
    _three_sprints(sample)
    sample.spec["sprints"][1]["sessions"][0]["tasks"][0]["depends_on"] = [{"task": "QZX-S03-01-01", "why": "The rows"}]
    _one(_run(sample, rules.dependencies), "sprint[1].session[0].task[0].depends_on[0]: 'task' names QZX-S03-01-01", "not earlier")


@pytest.mark.parametrize("name", [INDEX, "QZX-S01-02", "S01-02", "S01-01", "S01", "S02", FIRST])
def test_a_later_place_and_the_own_one_are_refused(sample, name):
    _three_sprints(sample)
    _depend(sample, 0, name)
    _one(_run(sample, rules.dependencies), f"{ONE}.depends_on[0]: 'task' names {name}")


@pytest.mark.parametrize("name", ["S01", "S01-02", FIRST, "QZX-S02-01-01"])
def test_an_earlier_place_is_accepted(sample, name):
    _three_sprints(sample)
    sample.spec["sprints"][2]["sessions"][0]["tasks"][0]["depends_on"] = [{"task": name, "why": "The rows"}]
    assert _run(sample, rules.dependencies) == []


def test_a_sprint_that_runs_at_the_same_time_is_not_earlier(sample):
    _three_sprints(sample)
    sample.spec["sprints"][2]["sessions"][0]["tasks"][0]["depends_on"] = [{"task": "S02", "why": "The rows"}]
    sample.files["S02-01"]["tasks"][0]["steps"][0]["reads"] = []
    sample.spec["parallel_pairs"] = [[1, 2]]
    assert _run(sample, rules.dependencies) == []
    sample.spec["parallel_pairs"] = [[3, 2]]
    _one(_run(sample, rules.dependencies), "S02", "at the same time", "parallel_pairs")


def test_an_id_that_the_plan_does_not_have_is_refused_once(sample):
    _depend(sample, 1, "QZX-S01-01-09")
    _one(sample.errors(), f"{TWO}.depends_on[0]: 'task' names QZX-S01-01-09, and no task or session or sprint")


def test_a_cycle_of_a_typed_and_a_derived_entry_prints_the_chain(sample):
    sample.index["steps"][0]["reads"].append(_read(NOTES, part="## Row Format"))
    _depend(sample, 1)
    _depend(sample, 0, INDEX)
    _one([error for error in sample.errors() if "'task'" in error], f"{ONE}.depends_on[0]: 'task' names {INDEX}", "cycle",
         f"{FIRST} needs {INDEX} (The rows), and {INDEX} needs {FIRST} (uses {NOTES}")


def _closer(sample, k=0, tasks=(INDEX,)):
    """The task k closes a backlog item, and `tasks` cover an item from it."""
    path = "planwise/Backlog/BB-012-SortRows.md"
    _write(sample.root, path)
    sample.spec["items"].append({"id": "Q1", "kind": "requirement", "statement": "The rows are sorted.", "tasks": list(tasks), "source": {"path": path, "part": "x"}})
    sample.spec["sprints"][0]["sessions"][0]["tasks"][k]["outputs"].append(
        {"path": "planwise/Backlog/Archive/BB-012-SortRows.md", "action": "move", "moved_from": path})


def test_a_derived_entry_may_reorder_one_session_without_a_cycle(sample):
    _closer(sample)
    _depend(sample, 1)
    assert _run(sample, rules.dependencies) == []
    _depend(sample, 1, FIRST)
    _one(_run(sample, rules.dependencies), "cycle", f"{FIRST} needs {INDEX} (closes BB-012", f"{INDEX} needs {FIRST} (The rows)")


def test_a_derived_entry_never_waits_for_a_later_session(sample):
    _closer(sample, tasks=(REPORT,))
    sample.report["steps"][0]["reads"] = []
    _one(_run(sample, rules.dependencies), f"{ONE}: ", "closes BB-012", REPORT, "later session")


def test_a_cycle_ends_the_walk_of_its_own_rule_only(sample):
    _depend(sample, 0, INDEX)
    sample.task["steps"][0]["covers"].append("Q9")
    assert len(sample.errors()) == 2


# ---- a value and the task that makes it

def _three_tasks(sample):
    """The plan with a second sprint of one session, whose three tasks are copies of the report task."""
    sprint = copy.deepcopy(sample.spec["sprints"][0])
    planned = sprint["sessions"][1]["tasks"][0]
    sprint.update(number=2, name="Rows2", sessions=[{**sprint["sessions"][1], "number": 1, "tasks": [{**copy.deepcopy(planned), "number": n} for n in (1, 2, 3)]}])
    sample.spec["sprints"].append(sprint)
    sample.files["S02-01"] = {"tasks": [{**copy.deepcopy(sample.report), "number": n} for n in (1, 2, 3)]}
    for task in sample.files["S02-01"]["tasks"]:
        task["steps"] = [{"number": 1, "text": "Write the report.", "reads": []}]
    for rows in (sprint["sessions"][0]["tasks"], sample.files["S02-01"]["tasks"]):
        for task in rows:
            task["outputs"][0]["path"] = f"Outputs/report{task['number']}.md"
    return sample.files["S02-01"]["tasks"]


def _value(sample, made_by, name="best_key", **more):
    sample.spec["facts"].append({"id": name, "kind": "handoff", "made_by": made_by, "command": "cat key.txt", "counted": "text: the key", **more})


def test_a_handoff_that_a_later_task_makes_is_refused(sample):
    tasks = _three_tasks(sample)
    _value(sample, "QZX-S02-01-03")
    tasks[1]["steps"][0]["text"] = "Sort by {fact:best_key}."
    _one(_run(sample, rules.made_values), "sprint[1].session[0].task[1].steps[0]: 'text'", "{fact:best_key}", "QZX-S02-01-03", "QZX-S02-01-02")
    _value(sample, "QZX-S02-01-01", "other_key")
    tasks[1]["steps"][0]["text"] = "Sort by {fact:other_key}."
    tasks[2]["steps"][0]["text"] = "Sort by {fact:best_key} and {fact:other_key}."
    sample.spec["facts"][-2]["made_by"] = "QZX-S02-01-02"
    assert _run(sample, rules.made_values) == []


@pytest.mark.parametrize("arrange, place", [
    (lambda s: s.task["steps"][0].update(text="Use {fact:best_key}."), "steps[0]: 'text'"),
    (lambda s: s.task["steps"][0].update(runs=[{"command": "sort -k {fact:best_key} rows"}]), "steps[0].runs[0]: 'command'"),
    (lambda s: (s.task["steps"][0].update(checks=["C2"]), s.task["criteria"][1]["checks"][0].update(expect=["= {fact:best_key}"])), "criteria[1].checks[0]: 'expect'"),
    (lambda s: s.task["changes"][0].update(new="{fact:best_key}(text)"), "changes[0]: 'new'"),
], ids=["text", "run", "check of the step", "change"])
def test_a_step_that_uses_a_value_before_the_step_that_makes_it_is_refused(sample, arrange, place):
    _value(sample, f"{FIRST} step 2")
    sample.index["steps"][0]["text"] = "Describe {fact:best_key}."
    arrange(sample)
    _one(_run(sample, rules.made_values), f"{ONE}.{place}", "{fact:best_key}", "step 2", "step 1")
    sample.spec["facts"][-1]["made_by"] = f"{FIRST} step 1"
    assert _run(sample, rules.made_values) == []


def test_a_check_that_runs_behind_all_steps_may_use_the_value_of_a_late_step(sample):
    _value(sample, f"{FIRST} step 2")
    sample.task["criteria"][1]["checks"][0]["expect"] = ["= {fact:best_key}"]
    assert _run(sample, rules.made_values) == []


def test_a_value_behind_another_fact_counts_as_used(sample):
    _value(sample, INDEX)
    sample.spec["facts"].append({"id": "line", "kind": "text", "value": "sort -k {fact:best_key}", "from": "assumption"})
    sample.task["steps"][0]["text"] = "Run {fact:line}."
    _one(_run(sample, rules.made_values), f"{ONE}.steps[0]: 'text'", "{fact:best_key}", INDEX, FIRST)


def test_a_handoff_that_no_task_cites_is_refused(sample):
    _value(sample, FIRST)
    _one(_run(sample, rules.made_values), "plan.facts[1]", "best_key", "no task cites")
    _value(sample, FIRST, "count", kind="measured")
    sample.index["steps"][0]["text"] = "Describe {fact:best_key}."
    assert _run(sample, rules.made_values) == []


def test_a_handoff_is_not_judged_while_a_session_has_no_fields_yet(sample):
    _value(sample, FIRST)
    del sample.files["S01-02"]
    spec, _errors = sample.load(sessions=["S01-01"])
    errors = []
    rules.made_values(spec, sample.config, sample.root, list(pf._walk(spec, sample.config, sample.root)), errors, [])
    assert errors == []


def test_a_value_of_a_task_that_has_run_is_there(sample):
    _value(sample, INDEX)
    sample.task["steps"][0]["text"] = "Use {fact:best_key}."
    assert len(_run(sample, rules.made_values)) == 1
    _recovery(sample, "PENDING", "COMPLETE")
    assert _run(sample, rules.made_values) == []


def _table(sample, *readers, cite=True):
    """A design with the parts `invoice`, `export` and `year-end report`, where the first one says who reads its values."""
    rows = "\n".join(f"| total{k} | the rows | the export | {reader} | cents | the key |" for k, reader in enumerate(readers))
    (sample.root / "docs/design.md").write_text(
        "# Ledger Design\n\n## Design Parts\n\n### invoice\n\n**Kind:** format\n\nA line.\n\n#### value-path\n\n"
        f"| Value | Comes from | Written by | Read by | Exact form | Joined by |\n|---|---|---|---|---|---|\n{rows}\n\n- counts twice: never\n- changed by: nobody\n\n"
        "### export\n\n**Kind:** code\n\nIt writes.\n\n### year-end and tax report\n\n**Kind:** code\n\nIt adds.\n\n## Design Questions\n", encoding="utf-8")
    sample.spec["design"] = ["docs/design.md"]
    if cite:
        _item(sample, FIRST, source={"path": "docs/design.md", "part": "### export"})
        _item(sample, FIRST, source={"path": "docs/design.md", "part": "It adds."})


@pytest.mark.parametrize("reader", ["export", "the `export`", "year-end and tax report", "export and the year-end and tax report", "`docs/orchard-guide.md`", "src/orchard/parse.py parse_rows",
                                    "the export, docs/parse-notes.md", "parse.py"])
def test_a_reader_that_somebody_builds_passes(sample, reader):
    _table(sample, reader)
    assert _run(sample, rules.read_by) == []


@pytest.mark.parametrize("reader, said", [("the bookkeeper", "the bookkeeper"), ("export and the bookkeeper", "the bookkeeper"), ("docs/lost.md", "docs/lost.md"),
                                          ("invoice", "no item cites"), ("exporter", "exporter")])
def test_an_unknown_reader_of_a_value_is_refused(sample, reader, said):
    _table(sample, "export", reader)
    _one(_run(sample, rules.read_by), "docs/design.md", "invoice", "total1", "'Read by'", said)


def test_a_design_part_that_no_item_cites_reads_nothing(sample):
    _table(sample, "export", cite=False)
    _one(_run(sample, rules.read_by), "no item cites", "export")


# ---- work that rests on something open

def _open(sample, settled_by, *tasks, kind="hypothesis", **more):
    _item(sample, *tasks, kind=kind, settled_by=settled_by, **more)
    sample.spec["items"][-1]["id"] = "H1"


def test_work_that_builds_on_a_hypothesis_before_its_test_is_refused(sample):
    tasks = _three_tasks(sample)
    _open(sample, "QZX-S02-01-03", "QZX-S02-01-02")
    _one(_run(sample, rules.assumptions), "plan.items[2]", "'settled_by'", "H1", "QZX-S02-01-02", "QZX-S02-01-03")
    sample.spec["items"][-1].update(tasks=["QZX-S02-01-03", "QZX-S02-01-02"], settled_by="QZX-S02-01-01")
    assert len(_run(sample, rules.assumptions)) == 2  # nothing says that they wait
    planned = sample.spec["sprints"][1]["sessions"][0]["tasks"]
    planned[1]["depends_on"] = [{"task": "QZX-S02-01-01", "why": "H1"}]
    planned[2]["depends_on"] = [{"task": "QZX-S02-01-02", "why": "H1"}]
    assert _run(sample, rules.assumptions) == []
    del planned[2]["depends_on"]
    planned[0]["outputs"][0]["path"] = "docs/verdict.md"
    tasks[0]["outputs"][0]["path"] = "docs/verdict.md"
    tasks[2]["steps"][0]["reads"] = [_read("docs/verdict.md", part="## Rows")]
    assert _run(sample, rules.assumptions) == []


@pytest.mark.parametrize("change", [{"answer": "It holds"}, {"kind": "requirement"}, {"settled_by": REPORT, "tasks": [REPORT]}, {"settled_by": None}],
                         ids=["answered", "other kind", "the test itself", "no test"])
def test_an_item_with_nothing_open_asks_for_no_order(sample, change):
    _open(sample, REPORT, FIRST)
    assert len(_run(sample, rules.assumptions)) == 1
    sample.spec["items"][-1].update(change)
    assert _run(sample, rules.assumptions) == []


def test_a_later_sprint_waits_and_one_that_runs_at_the_same_time_does_not(sample):
    _three_tasks(sample)
    _open(sample, FIRST, "QZX-S02-01-01")
    assert _run(sample, rules.assumptions) == []
    sample.spec["parallel_pairs"] = [[1, 2]]
    assert len(_run(sample, rules.assumptions)) == 1


@pytest.mark.parametrize("before, task, count", [(INDEX, FIRST, 1), (INDEX, INDEX, 0), (FIRST, INDEX, 0), ("session end", INDEX, 1), ("session end", REPORT, 0)])
def test_a_task_that_rests_on_the_answer_of_a_gate_stands_behind_it(sample, before, task, count):
    _gate(sample, "skip", "stop", "no", before=before)
    _open(sample, "A1", task, kind="question", decider="user", default="none")
    errors = _run(sample, rules.assumptions)
    assert len(errors) == count and all("gate A1" in error and task in error for error in errors)


def test_a_later_task_that_can_start_before_the_gate_is_refused(sample):
    _three_tasks(sample)
    session = sample.spec["sprints"][1]["sessions"][0]
    session["gates"] = [{"id": "A1", "before": "QZX-S02-01-02", "hands": "The choice", "outcomes": []}]
    _open(sample, "A1", "QZX-S02-01-03")
    assert _run(sample, rules.assumptions) == []
    session["tasks"][1]["depends_on"] = [{"task": "QZX-S02-01-01", "why": "The rows"}]
    _one(_run(sample, rules.assumptions), "QZX-S02-01-03", "gate A1")
    session["tasks"][2]["depends_on"] = [{"task": "QZX-S02-01-01", "why": "The rows"}]
    assert _run(sample, rules.assumptions) == []


def test_a_gate_stands_behind_the_task_that_writes_what_it_hands(sample):
    _gate(sample, "B", "stop", "no", before=FIRST)
    gate = sample.spec["sprints"][0]["sessions"][0]["gates"][0]
    assert _run(sample, rules.assumptions) == []
    gate["hands"] = "The two options in docs/parse-notes.md, with their times."
    _one(_run(sample, rules.assumptions), "sprint[0].session[0].gates[0]: 'hands'", NOTES, FIRST)
    gate["before"] = INDEX
    assert _run(sample, rules.assumptions) == []
    gate["before"] = "session end"
    assert _run(sample, rules.assumptions) == []
    _gate(sample, "B", "stop", "no", before=REPORT, session=1)
    sample.spec["sprints"][0]["sessions"][1]["gates"][0]["hands"] = "Outputs/report.md"
    assert len(_run(sample, rules.assumptions)) == 1


def test_a_gate_may_hand_an_old_file_that_a_later_task_edits(sample):
    _gate(sample, "B", "stop", "no", before=INDEX)
    gate = sample.spec["sprints"][0]["sessions"][0]["gates"][0]
    gate["hands"] = "docs/index-notes.md"
    assert _run(sample, rules.assumptions) == []
    gate["hands"] = "The part `## Key Order` of docs/index-notes.md"
    _one(_run(sample, rules.assumptions), "'hands'", "docs/index-notes.md", INDEX)


# ---- the prerequisite line

def _lines(sample, root=True):
    core = pf.to_core(sample.derived()[0], sample.root if root else None)
    return [session["prerequisite"] for sprint in core["sprints"] for session in sprint["sessions"]]


@pytest.mark.parametrize("root", [True, False])
def test_the_first_session_of_a_late_sprint_names_the_session_whose_file_it_reads(sample, root):
    _three_sprints(sample)
    sample.files["S02-01"]["tasks"][0]["steps"][0]["reads"] = [_read("docs/orchard-guide.md", part="## Ledger")]
    assert _lines(sample, root) == ["None (first session)", "QZX-S01-01", "None", "QZX-S01-01"]


def test_a_dependency_on_a_whole_sprint_names_each_of_its_sessions(sample):
    _three_sprints(sample)
    task = sample.spec["sprints"][2]["sessions"][0]["tasks"][0]
    task["depends_on"] = [{"task": "S02", "why": "The rows"}, {"task": "S01", "why": "The rows"}]
    assert _lines(sample)[-1] == "QZX-S01-01, QZX-S01-02, QZX-S02-01"
    core = pf.to_core(sample.derived()[0], sample.root)
    assert core["sprints"][2]["sessions"][0]["tasks"][0]["depends_on"] == ["cross-sprint: QZX-S02-01", "cross-sprint: QZX-S01-01", "cross-sprint: QZX-S01-02"]


def test_a_session_that_only_changes_what_another_one_read_has_no_prerequisite(sample):
    sample.task["steps"][0]["reads"].append(_read("docs/later.md"))
    sample.report["steps"][0]["reads"] = []
    planned = sample.spec["sprints"][0]["sessions"][1]["tasks"][0]
    planned["outputs"].append({"path": "docs/later.md", "action": "edit"})
    assert _lines(sample) == ["None (first session)", "None"]


def test_a_version_1_plan_keeps_its_line_and_gets_no_rule(tmp_path):
    for spec in (make_spec(), dict(make_spec(), spec_version=1)):
        assert pf.to_core(spec, tmp_path) == make_spec() | ({"spec_version": 1} if "spec_version" in spec else {})
        assert pf.resolve(spec, {}, tmp_path) == []


# ---- the other side of each verdict

def _edit(sample, path, *holds, action="edit", task=1, **more):
    """One more output of a task of the first session, with the parts that its fields name."""
    planned, typed = sample.spec["sprints"][0]["sessions"][0]["tasks"][task]["outputs"], sample.files["S01-01"]["tasks"][task]["outputs"]
    planned[:], typed[:] = [out for out in planned if out["path"] != path], [out for out in typed if out["path"] != path]
    planned.append({"path": path, "action": action, **more})
    typed.append({"path": path, "holds": [{"name": name, "from": "step 1"} for name in holds]})


def _part_run(sample, rule, *sessions):
    """The errors of one rule while only these sessions have their fields."""
    sample.hold_parts()
    sample.load()
    spec, errors = sample.load(sessions=list(sessions))[0], []
    rule(spec, sample.config, sample.root, list(pf._walk(spec, sample.config, sample.root)), errors, [])
    return errors


def _hand(sample, text, before=INDEX):
    _gate(sample, "B", "stop", "no", before=before)
    sample.spec["sprints"][0]["sessions"][0]["gates"][0]["hands"] = text


@pytest.mark.parametrize(("path", "part"), [(NOTES, "## Row Format"), ("docs/index-notes.md", "## Keys")], ids=["an earlier task", "the disk"])
def test_a_gate_may_hand_a_part_that_a_later_task_revises(sample, path, part):
    _hand(sample, f"The part `{part}` of {path}")
    _edit(sample, path, part)
    assert _run(sample, rules.assumptions) == []
    _hand(sample, f"The part `## Limits` of {path}")
    sample.index["outputs"][-1]["holds"][0]["name"] = "## Limits"
    _one(_run(sample, rules.assumptions), "'hands'", path, INDEX)


def test_a_gate_may_hand_an_old_file_below_a_folder_that_a_later_task_writes(sample):
    _hand(sample, "docs/orchard-guide.md")
    _edit(sample, "docs/", action="create", endings=[".json"])
    assert _run(sample, rules.assumptions) == []
    folder = sample.spec["sprints"][0]["sessions"][0]["tasks"][1]["outputs"][-1]
    folder["endings"] = [".md"]
    assert _run(sample, rules.assumptions) == [], "the file stands there today"
    _hand(sample, "docs/new.md")
    _one(_run(sample, rules.assumptions), "'hands'", "docs/new.md", INDEX)
    _hand(sample, "docs/orchard-guide.md")
    sample.index["outputs"][-1]["holds"] = [{"name": "orchard-guide.md", "from": "step 1"}]
    _one(_run(sample, rules.assumptions), "'hands'", "docs/orchard-guide.md", INDEX)


def _two(sample):
    return [error for error in _run(sample, rules.gate_answers) if error.startswith(TWO)]


def test_an_if_absent_covers_its_own_file_only(sample):
    _gate(sample, "skip the probe", f"{INDEX}: go on")
    _edit(sample, "docs/second.md", action="create", task=0)
    sample.index["steps"][0]["reads"] += [_read(NOTES, if_absent="The notes stay short"), _read("docs/second.md")]
    sample.index["criteria"][0]["checks"][0]["reads"] += [NOTES, "docs/second.md"]
    errors = _two(sample)
    assert len(errors) == 2 and all("docs/second.md" in error for error in errors)
    sample.index["steps"][0]["reads"][-1]["if_absent"] = "The notes name one file"
    assert _two(sample) == []


@pytest.mark.parametrize("arrange", [
    lambda s, text: s.index["criteria"][0].update(items_from=text), lambda s, text: s.index["criteria"][0]["checks"][0].update(expect_from=text)],
    ids=["items_from", "expect_from"])
def test_a_source_of_items_or_of_a_value_is_an_input_too(sample, arrange):
    _gate(sample, "skip the probe", f"{INDEX}: go on")
    arrange(sample, f"{NOTES} ## Row Format")
    _one(_two(sample), f"{TWO}.criteria[0]", NOTES, "skip the probe")
    arrange(sample, "docs/orchard-guide.md ## Ledger")
    assert _two(sample) == []


SHOWS = "git show {fact:kept}:docs/parse-notes.md"


def _reads_at(sample, command, made="git rev-parse HEAD", **more):
    _commit_fact(sample, FIRST, made)
    sample.index["criteria"][0]["checks"][0].update(command=command, **more)
    return _run(sample, rules.own_commits)


@pytest.mark.parametrize(("made", "count"), [
    ("git rev-parse HEAD", 1), ("git rev-parse --short HEAD", 1), ("git log -1 --format=%H", 1), ("git log --oneline -1 | cut -d' ' -f1", 1),
    ("git -C . commit -m rows && git rev-parse HEAD", 1), ("git describe --always", 1), ("git merge-base HEAD origin/main", 0), ("git log --oneline | wc -l", 0),
    ("git rev-list --count HEAD", 0), ("git show -s --format=%s", 0), ("git rev-parse --show-toplevel", 0), ("git rev-parse HEAD:docs/parse-notes.md", 0)])
def test_only_a_command_that_prints_a_new_commit_makes_one(sample, made, count):
    assert len(_reads_at(sample, SHOWS, made)) == count


@pytest.mark.parametrize(("command", "expect", "count"), [
    ("git diff --stat {fact:kept} -- docs/parse-notes.md", 'has "parse-notes"', 0), ("git diff {fact:kept}..HEAD -- docs/parse-notes.md", 'has "x"', 0),
    ("git diff --exit-code docs/parse-notes.md | head -n {fact:kept}", "exit 0", 0), ("git diff docs/parse-notes.md | grep {fact:kept}", "exit 0", 0),
    ("git log -n {fact:kept} -- docs/parse-notes.md", 'has "x"', 0), ("git diff --quiet {fact:kept} -- docs/parse-notes.md", "exit 1", 0),
    ("git diff --exit-code {fact:kept} -- docs/parse-notes.md", "exit 0", 1), ("git diff {fact:kept} -- docs/parse-notes.md", "empty", 1),
    ("git diff HEAD~1 {fact:kept} -- docs/parse-notes.md", 'has "x"', 1), ("git diff HEAD~1..{fact:kept} -- docs/parse-notes.md", 'has "x"', 1),
    ("git grep -c x {fact:kept} -- docs/parse-notes.md", "= 1", 1), (SHOWS, 'has "x"', 1)])
def test_a_comparison_that_shows_the_new_work_needs_no_commit_of_it(sample, command, expect, count):
    assert len(_reads_at(sample, command, expect=[expect])) == count
    if "-n {" in command or "grep {" in command:
        return  # `base` then names a state that the command itself does not
    sample.spec["facts"].pop()
    named = _reads_at(sample, command.replace("{fact:kept}", "{base}"), expect=[expect], base="{fact:kept}")
    assert len(named) == count


def test_a_gate_does_not_hold_a_task_whose_layer_only_an_import_lowers(sample):
    _write(sample.root, "src/orchard/ledger.py", "src/orchard/__init__.py")
    (sample.root / "tests/test_ledger.py").write_text("from orchard import ledger\n", encoding="utf-8")
    _edit(sample, "src/orchard/ledger.py", task=0)
    sample.index["criteria"][0]["checks"].append({"command": "python -m pytest tests/test_ledger.py", "expect": ["exit 0"], "fails_on": "today"})
    session = sample.spec["sprints"][0]["sessions"][0]
    session["tasks"][1]["depends_on"] = []
    session["tasks"].append({**copy.deepcopy(session["tasks"][1]), "number": 3, "name": "Third", "outputs": [{"path": "docs/third.md", "action": "create"}]})
    sample.files["S01-01"]["tasks"].append({"number": 3, "steps": [{"text": "Write the file."}], "outputs": [{"path": "docs/third.md", "adds_bytes": "2 lines"}]})
    _gate(sample, "skip", "stop", "no", before=INDEX)
    _open(sample, "A1", "QZX-S01-01-03")
    _one(_run(sample, rules.assumptions), "QZX-S01-01-03", "gate A1")
    session["tasks"][2]["depends_on"] = [{"task": INDEX, "why": "The answer"}]
    assert _run(sample, rules.assumptions) == []


def test_a_handoff_that_only_its_maker_cites_reaches_nobody(sample):
    _value(sample, FIRST)
    sample.task["steps"][0]["text"] = "Write {fact:best_key}."
    _one(_run(sample, rules.made_values), "plan.facts[1]", "best_key")
    sample.index["steps"][0]["text"] = "Describe {fact:best_key}."
    assert _run(sample, rules.made_values) == []


@pytest.mark.parametrize("arrange, count", [
    (lambda s: s.task["steps"][1].update(text="Use {fact:best_key}."), 0),
    (lambda s: s.task["steps"][1].update(runs=[{"command": "sort -k {fact:best_key} rows"}]), 0),
    (lambda s: s.task["criteria"][1]["checks"][0].update(expect=["= {fact:best_key}"]), 0),
    (lambda s: (s.task["steps"][0].update(checks=["C2"]), s.task["criteria"][1]["checks"][0].update(expect=["= {fact:best_key}"])), 0),
    (lambda s: (s.spec["facts"].append({"id": "line", "kind": "text", "value": "sort -k {fact:best_key}", "from": "assumption"}), s.task["steps"][1].update(text="Run {fact:line}.")), 0),
    (lambda s: s.task["steps"][0].update(text="Write {fact:best_key}."), 1),
    (lambda s: s.spec["sprints"][0]["sessions"][0]["tasks"][0].update(title="Make {fact:best_key}"), 1),
], ids=["later step", "later run", "check behind the steps", "check of the making step", "through a fact", "making step", "title"])
def test_a_later_step_of_the_maker_can_receive_the_handoff(sample, arrange, count):
    _value(sample, f"{FIRST} step 1")
    arrange(sample)
    errors = _run(sample, rules.made_values)
    assert len(errors) == count and all("no task cites" in error for error in errors)
    sample.spec["facts"][1]["made_by"] = FIRST
    assert len(_run(sample, rules.made_values)) == 1


def test_an_order_is_not_judged_while_a_session_that_can_give_it_has_no_fields(sample):
    _open(sample, FIRST, REPORT)
    assert _run(sample, rules.assumptions) == []
    assert _part_run(sample, rules.assumptions, "S01-01") == [] == _part_run(sample, rules.assumptions, "S01-02")
    sample.report["steps"][0]["reads"] = []
    assert len(_run(sample, rules.assumptions)) == 1


def test_an_order_within_the_sessions_that_have_their_fields_is_judged(sample):
    _open(sample, INDEX, FIRST)
    assert len(_part_run(sample, rules.assumptions, "S01-01")) == 1
    _gate(sample, "B", "stop", "no", before=FIRST)
    sample.spec["sprints"][0]["sessions"][0]["gates"][0]["hands"] = NOTES
    assert len([error for error in _part_run(sample, rules.assumptions, "S01-01") if "'hands'" in error]) == 1


def test_a_reader_is_not_looked_up_while_a_session_has_no_fields_yet(sample):
    _table(sample, "export", cite=False)
    sample.report["steps"][0]["covers"].append("N2")
    sample.files["S01-02"]["items"].append({"id": "N2", "kind": "requirement", "statement": "It exports.", "tasks": [REPORT],
                                            "source": {"path": "docs/design.md", "part": "### export"}})
    assert _run(sample, rules.read_by) == [] == _part_run(sample, rules.read_by, "S01-01")


def test_a_shared_port_gives_no_order_between_two_sessions(sample):
    sample.report["steps"][0]["reads"] = []
    sample.spec["sprints"][0]["sessions"][0]["tasks"][1]["depends_on"] = []
    for task in (sample.task, sample.index, sample.report):
        task["takes"] = [{"kind": "port", "name": "8080"}]
    _open(sample, FIRST, REPORT, INDEX)
    _one(_run(sample, rules.assumptions), REPORT, FIRST)
    assert _lines(sample) == ["None (first session)", "None"]
    sample.report["steps"][0]["reads"] = [_read(NOTES)]
    assert _run(sample, rules.assumptions) == []


@pytest.mark.parametrize("wrong", [7, "x", [7], {"x": 1}, None, "absent"], ids=["number", "text", "list", "object", "null", "absent"])
def test_no_value_of_a_wrong_form_ends_in_a_traceback(sample, wrong):
    _gate(sample, "skip the probe", f"{INDEX}: go on")
    _item(sample, FIRST, REPORT)
    _commit_fact(sample, FIRST)
    _at(sample)
    _closer(sample)
    _open(sample, "A1", INDEX)
    _open(sample, REPORT, INDEX)
    _table(sample, "export", "nobody else")
    sample.spec["parallel_pairs"] = [[1, 2]]
    spec = sample.merged()
    places = {tuple("" if isinstance(key, int) else key for key in at): at for at in base._fields_of(spec)}
    for at in places.values():
        one = copy.deepcopy(spec)
        above = one
        for key in at[:-1]:
            above = above[key]
        if wrong == "absent":
            del above[at[-1]]
        else:
            above[at[-1]] = wrong
        tasks = list(pf._walk(one, sample.config, sample.root))
        for rule in (rules.gate_answers, rules.own_commits, rules.dependencies, rules.made_values, rules.read_by, rules.assumptions):
            rule(one, sample.config, sample.root, tasks, [], [])
        rules.prerequisites(one, tasks, None, None)


@pytest.mark.parametrize("value", [NOTES, ["docs/orchard-guide.md", NOTES]], ids=["text", "list"])
def test_a_source_field_that_names_the_files_of_a_fact_needs_their_maker(sample, value):
    from plan_part_rules import PartFinder
    sample.report["steps"][0]["reads"] = []
    sample.report["criteria"][0]["items_from"] = "{fact:listed}"
    sample.spec["facts"].append({"id": "listed", "kind": "set" if isinstance(value, list) else "name", "value": value, "from": "assumption"})
    spec = sample.derived()[0]
    tasks = list(pf._walk(spec, sample.config, sample.root))
    needs = list(rules._needs(LATE, tasks[-1][2], PartFinder(spec, sample.root, tasks)))
    assert needs == [(f"{LATE}.criteria[0]", NOTES, FIRST)]


def test_a_source_field_reads_each_file_of_a_list_at_the_commit(sample):
    sample.spec["facts"] += [{"id": "listed", "kind": "set", "value": ["docs/orchard-guide.md", NOTES], "from": "assumption"},
                             {"id": "kept", "kind": "value", "value": "0123456789abcdef0123456789abcdef01234567", "from": "assumption"}]
    sample.index["criteria"][0]["items_from"] = "{fact:listed} ## Row Format at {fact:kept}"
    up = list(pf._walk(sample.derived()[0], sample.config, sample.root))[2][2]
    assert next(paths for _at, key, _fact, paths, _left in rules._at_commits(TWO, up) if key == "items_from") == ["docs/orchard-guide.md", NOTES]


@pytest.mark.parametrize("value", ["git commit -m rows", ["git", "commit", "-m", "rows"]], ids=["text", "list"])
def test_a_commit_whose_words_stand_in_a_fact_is_a_commit(value):
    up = {"plan": {"facts": [{"id": "listed", "value": value}]}, "task": {"steps": [{"runs": [{"command": "{fact:listed}"}]}]}}
    assert rules._commits(up)
    assert not rules._commits({**up, "plan": {"facts": [{"id": "listed", "value": "git status"}]}})


# ---- sprints that run at the same time, and causes against each other

def test_a_file_of_a_sprint_that_runs_at_the_same_time_is_refused(sample):
    _three_sprints(sample)
    assert _run(sample, rules.dependencies) == []
    sample.spec["parallel_pairs"] = [[1, 2]]
    _one(_run(sample, rules.dependencies), "sprint[1].session[0].task[0]: QZX-S02-01-01", FIRST, NOTES, "at the same time", "`parallel_pairs`")
    _recovery(sample, "COMPLETE", "PENDING")
    assert _run(sample, rules.dependencies) == [], "the file stands there"


def test_a_port_of_two_sprints_that_run_at_the_same_time_is_no_need(sample):
    _three_sprints(sample)
    sample.spec["parallel_pairs"] = [[1, 2]]
    late = sample.files["S02-01"]["tasks"][0]
    late["steps"][0]["reads"] = []
    sample.task["takes"] = late["takes"] = [{"kind": "port", "name": "8080"}]
    assert _run(sample, rules.dependencies) == []


@pytest.mark.parametrize("takes", [[{"kind": "port", "name": "8080"}], [{"kind": "git index", "name": "the index"}]], ids=["port", "index"])
def test_a_shared_name_makes_no_cycle_with_the_close_of_an_item(sample, takes):
    _closer(sample)
    _depend(sample, 1)
    sample.task["takes"], sample.index["takes"] = takes, copy.deepcopy(takes)
    assert _run(sample, rules.dependencies) == []
    sample.index["steps"][0]["reads"].append(_read(NOTES))
    _one(_run(sample, rules.dependencies), "cycle", f"uses {NOTES}", "closes BB-012")


# ---- the inputs behind a gate answer

@pytest.mark.parametrize(("out", "count"), [({"path": NOTES, "action": "edit"}, 1), ({"path": NOTES, "action": "delete"}, 1), ({"path": "docs/new.md", "action": "move", "moved_from": NOTES}, 1),
                                            ({"path": "docs/new.md", "action": "create"}, 0), ({"path": "docs/orchard-guide.md", "action": "edit"}, 0)])
def test_an_output_that_changes_a_missing_file_is_refused(sample, out, count):
    _gate(sample, "skip the probe", f"{INDEX}: go on")
    _edit(sample, out["path"], **{key: value for key, value in out.items() if key != "path"})
    errors = _two(sample)
    assert len(errors) == count and all(NOTES in error and ".outputs[" in error for error in errors)


@pytest.mark.parametrize(("command", "count"), [(f"test ! -e {NOTES}", 0), (f"rm -f {NOTES}", 0), (f"test -f {NOTES} && cat {NOTES} || true", 0), (f"test -f {NOTES} && cat {NOTES}", 1),
                                                (f"git status --porcelain --untracked-files=all -- {NOTES}", 0), (f"cat {NOTES}", 1)])
def test_a_command_that_works_without_the_file_misses_nothing(sample, command, count):
    _gate(sample, "skip the probe", f"{INDEX}: go on")
    sample.index["steps"][0]["runs"] = [{"command": command}]
    assert len(_two(sample)) == count


def test_a_read_of_a_list_of_files_misses_the_one_that_nobody_makes(sample):
    _gate(sample, "skip the probe", f"{INDEX}: go on")
    sample.spec["facts"].append({"id": "files", "kind": "set", "value": ["docs/orchard-guide.md", NOTES], "from": "assumption"})
    sample.index["steps"][0]["reads"].append(_read("{fact:files}"))
    _one(_two(sample), f"{TWO}.steps[0].reads[1]", NOTES)


# ---- a commit of the own session

@pytest.mark.parametrize(("command", "count"), [
    ("git diff {base}..{fact:kept} -- docs/parse-notes.md", 1), ("git diff {fact:kept}^..{fact:kept} -- docs/parse-notes.md", 1), ("git diff {fact:start}..{fact:kept} -- docs/parse-notes.md", 1),
    ("git diff {fact:start}...{fact:kept} -- docs/parse-notes.md", 1), ("git diff {fact:kept}.. -- docs/parse-notes.md", 0), ("git diff {fact:kept}..HEAD -- docs/parse-notes.md", 0),
    ("git log {fact:kept}..HEAD -- docs/parse-notes.md", 0), ("git log HEAD~3..{fact:kept} -- docs/parse-notes.md", 1),
    ("cd docs && git grep x {fact:kept} -- parse-notes.md", 1), ("cd docs && git grep x {fact:kept} -- index-notes.md", 0), ("git -C docs grep x {fact:kept} -- parse-notes.md", 1),
    ("cd docs && git show {fact:kept}:docs/parse-notes.md", 1), ("cd docs && git show {fact:kept}:./parse-notes.md", 1), ("git grep x {fact:kept} -- docs", 1), ("git grep x {fact:kept} -- tests", 0),
    ("git grep x {fact:kept}", 1), ("cd tests && git grep x {fact:kept}", 0), ("git diff --name-only {fact:kept}", 0), ("git diff --name-only HEAD~1 {fact:kept}", 1), ("git show -s {fact:kept}", 0)])
def test_each_end_and_each_path_of_a_comparison_counts(sample, command, count):
    sample.spec["facts"].append({"id": "start", "kind": "value", "value": "0123456789abcdef0123456789abcdef01234567", "from": "assumption"})
    errors = _reads_at(sample, command, expect=['has "x"'])
    assert len(errors) == count, errors


def test_an_empty_comparison_without_a_path_needs_the_work_in_the_commit(sample):
    _one(_reads_at(sample, "git diff --name-only {fact:kept}", expect=["empty"]), f"{TWO}.criteria[0].checks[0]: 'command'", NOTES, "src/orchard/parse.py")
    sample.task["outputs"], sample.spec["sprints"][0]["sessions"][0]["tasks"][0]["outputs"] = [], []
    assert _run(sample, rules.own_commits) == []


# ---- who reads a value

def test_a_gate_that_shows_a_handoff_reads_it(sample):
    _value(sample, FIRST)
    _gate(sample, "B", "stop", "no", before=INDEX)
    _one(_run(sample, rules.made_values), "no task cites the handoff best_key")
    _hand(sample, "The key {fact:best_key}")
    assert _run(sample, rules.made_values) == []


@pytest.mark.parametrize("reader", ["export (reads the total, then sorts)", "export (reads the total (in cents, rounded), then sorts)", "src/orchard/parse.py: parse_rows, index_rows",
                                    "src/orchard/parse.py: parse, index", "docs/orchard-guide.md, section Ledger", "`src/orchard/parse.py`, `parse_rows`", "src/orchard/parse.py: parse_rows(text, limit)"])
def test_a_remark_with_a_comma_names_no_reader(sample, reader):
    _table(sample, reader)
    assert _run(sample, rules.read_by) == []


@pytest.mark.parametrize(("reader", "said"), [("docs/orchard-guide.md, the bookkeeper", "the bookkeeper"), ("export (monthly), the bookkeeper", "the bookkeeper"), ("(the bookkeeper)", "the bookkeeper"),
                                              ("the bookkeeper (with the export)", "the bookkeeper"), ("export, section Ledger", "section Ledger"), ("docs/orchard-guide.md, bookkeeper", "bookkeeper")])
def test_a_person_behind_a_reader_is_refused(sample, reader, said):
    _table(sample, reader)
    _one(_run(sample, rules.read_by), said)


# ---- what a gate hands on

def test_a_gate_may_hand_an_old_file_that_a_part_of_an_edited_folder_names(sample):
    _hand(sample, "docs/orchard-guide.md")
    _edit(sample, "docs/", "orchard-guide.md")
    assert _run(sample, rules.assumptions) == []
    _hand(sample, NOTES)
    sample.index["outputs"][-1]["holds"][0]["name"] = "parse-notes.md"
    assert _run(sample, rules.assumptions) == [], "the first task makes this file"
    _hand(sample, "docs/new.md")
    sample.index["outputs"][-1]["holds"][0]["name"] = "new.md"
    _one(_run(sample, rules.assumptions), "'hands'", "docs/new.md", INDEX)


def test_a_gate_hands_each_file_of_a_list_fact(sample):
    sample.spec["facts"].append({"id": "files", "kind": "set", "value": ["docs/orchard-guide.md", NOTES], "from": "assumption"})
    _hand(sample, "The files {fact:files}", before=FIRST)
    _one(_run(sample, rules.assumptions), "'hands'", NOTES, FIRST)
    sample.spec["facts"][-1]["value"].pop()
    assert _run(sample, rules.assumptions) == []


# ---- readers and commands in their other spellings

@pytest.mark.parametrize("pair", [[2, 3], [3, 2]])
@pytest.mark.parametrize("reader", [2, 3])
def test_a_race_of_two_parallel_sprints_is_refused_in_both_directions(sample, reader, pair):
    _three_sprints(sample)
    guide = "docs/orchard-guide.md"
    sample.files[f"S0{reader}-01"]["tasks"][0]["steps"][0]["reads"] = [_read(guide)]
    sample.files[f"S0{5 - reader}-01"]["tasks"][0]["steps"][0]["reads"] = []
    sample.files[f"S0{5 - reader}-01"]["tasks"][0]["outputs"].append({"path": guide, "adds_bytes": 0, "holds": [{"name": "## Rows", "from": "step 1"}]})
    sample.spec["sprints"][4 - reader]["sessions"][0]["tasks"][0]["outputs"].append({"path": guide, "action": "edit"})
    assert _run(sample, rules.dependencies) == []
    sample.spec["parallel_pairs"] = [pair]
    _one(_run(sample, rules.dependencies), "QZX-S02-01-01", "QZX-S03-01-01", guide, "so it needs", "at the same time", "`parallel_pairs`")


def test_the_close_of_an_item_comes_after_a_run_over_the_whole_tree(sample):
    _closer(sample)
    _depend(sample, 1)
    sample.index["criteria"][0]["checks"].append({"command": "python -m pytest -q", "expect": ["exit 0"], "fails_on": "today"})
    assert _run(sample, rules.dependencies) == []
    sample.index["steps"][0]["reads"].append(_read(NOTES))
    _one(_run(sample, rules.dependencies), "cycle", f"uses {NOTES}", "closes BB-012")


@pytest.mark.parametrize("reader", ["[guide](docs/orchard-guide.md)", "[guide, second part](docs/orchard-guide.md#ledger)", "[guide](orchard-guide.md)", "[parser](../src/orchard/parse.py) and export", "[the export](#export)", "[guide](docs/orchard-guide.md \"The guide\")",
                                    "docs/orchard-guide.md#ledger", "docs/orchard-guide.md:3", "`docs/orchard-guide.md:3-9`", "src/orchard/parse.py::parse_rows", "src/orchard/parse.py:parse_rows", "docs/orchard-guide.md:3, export"])
def test_a_reader_with_a_link_or_a_place_is_the_file_itself(sample, reader):
    _table(sample, reader)
    assert _run(sample, rules.read_by) == []


@pytest.mark.parametrize(("reader", "said"), [("[guide](docs/lost.md)", "docs/lost.md"), ("[the bookkeeper](https://example.com/a)", "example.com"), ("docs/lost.md#ledger", "docs/lost.md"), ("docs/lost.md:3", "docs/lost.md"),
                                              ("src/lost.py::rows", "src/lost.py"), ("[the bookkeeper](#ledger)", "the bookkeeper"), ("[guide](docs/orchard-guide.md), the bookkeeper", "the bookkeeper")])
def test_a_link_or_a_place_of_an_unknown_file_is_refused(sample, reader, said):
    _table(sample, reader)
    _one(_run(sample, rules.read_by), said)


@pytest.mark.parametrize(("command", "count"), [
    ("git diff --name-only {fact:kept} -- ':!docs' ':!src' ':!tests'", 0), ("git diff --name-only {fact:kept} ':!docs' ':^src' ':(exclude)tests'", 0), ("cd docs && git diff --name-only {fact:kept} -- ':!.' ':(exclude,top)src' ':!/tests'", 0),
    ("git diff --name-only {fact:kept} -- docs ':!docs/parse-notes.md'", 0), ("git diff --name-only {fact:kept} -- docs ':!*.md'", 0), ("git diff --name-only {fact:kept} -- ':!$LEFT'", 0),
    ("git diff --name-only {fact:kept} -- ':!docs' ':!tests'", 1), ("git diff --name-only {fact:kept} -- docs ':!docs/index-notes.md'", 1), ("cd docs && git diff --name-only {fact:kept} -- ':!docs' ':!src' ':!tests'", 1), ("git diff --name-only {fact:kept} -- src ':!*.md'", 1)])
def test_a_path_that_a_comparison_leaves_out_needs_no_commit(sample, command, count):
    errors = _reads_at(sample, command, expect=["empty"])
    assert len(errors) == count, errors
