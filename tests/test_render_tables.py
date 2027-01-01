"""Tests for scripts/render_tables.py: the tables that the renderer writes from the typed fields of a plan."""

import copy
import re
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
SCRIPTS = Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import context_calibration as cc
import lint_execution_input
import lint_execution_input_plan as lint
import plan_fields as pf
import render_tables as rt
import scaffold_plan as sp
import turn_estimate as te
from test_plan_fields import Sample, _write
from test_render_rows import (
    MASTER,
    ORCHESTRATION,
    PARSE,
    PLAN,
    REPORT,
    SPRINT_PLAN,
    line_of,
    pairs_of,
    render_2,
    table_under,
)
from test_scaffold_plan import TEMPLATES, make_spec

DECISIONS, ITEMS, NAMES = "| ID | Decision |", "| Id | Kind |", "| Key | Kind |"
TASK_1, TASK_2, TASK_3 = "QZX-S01-01-01", "QZX-S01-01-02", "QZX-S01-02-01"


@pytest.fixture
def sample(tmp_path):
    return Sample(tmp_path)


def add_items(sample, *items):
    sample.spec["items"] += [{"tasks": [TASK_1], **item} for item in items]


def by_first(rows):
    return {row[0]: row[1:] for row in rows[1:]}


# ---- the items and who covers them

def test_an_item_that_nobody_covers_shows_an_empty_cover(sample):
    add_items(sample, {"id": "R4", "kind": "requirement", "statement": "The ledger opens in one second."})
    _spec, files = render_2(sample)
    rows = by_first(table_under(files[MASTER], ITEMS))
    assert rows["R4"] == ["requirement", "The ledger opens in one second.", "-", "-"]
    assert rows["S01-02.N1"] == ["requirement", "The report stays short.", "-", f"{TASK_3}: step 1, C1 (check C1.1)"]
    assert set(rows) == {"R1", "R4", "S01-01.N1", "S01-02.N1"}  # a decision stands in its own table


def test_a_rule_that_only_its_own_check_proves_says_so(sample):
    check = {"command": "grep -c x src", "expect": ["= 0"], "fails_on": "x"}
    add_items(sample, {"id": "R4", "kind": "rule", "statement": "Covered.", "check": check, "tasks": [TASK_1]},
              {"id": "R5", "kind": "rule", "statement": "Bare.", "tasks": []}, {"id": "R6", "kind": "constraint", "statement": "No rule.", "check": check})
    sample.task["steps"][0]["covers"] = ["R4", "D1"]
    rows = by_first(table_under(render_2(sample)[1][MASTER], ITEMS))
    assert rows["R1"][-1] == "its own check"
    assert rows["R4"][-1].startswith(f"{TASK_1}: step 1") and "own check" not in rows["R4"][-1]
    assert rows["R5"][-1] == rows["R6"][-1] == "-"


def test_the_items_stand_in_the_order_of_their_ids(sample):
    add_items(sample, *({"id": name, "kind": "decision", "statement": f"Choice {name}", "reason": "One writer"} for name in ("D35", "D26", "D4")),
              *({"id": name, "kind": "rule", "statement": name} for name in ("T2", "R10", "R2", "A-b", "7")))
    _spec, files = render_2(sample)
    assert [row[0] for row in table_under(files[MASTER], DECISIONS)[1:]] == ["D1", "D4", "D26", "D35"]
    assert [row[0] for row in table_under(files[MASTER], ITEMS)[1:]] == ["7", "A-b", "R1", "R2", "R10", "T2", "S01-01.N1", "S01-02.N1"]


def test_a_cover_names_the_step_the_criterion_and_its_checks(sample):
    add_items(sample, {"id": "R4", "kind": "constraint", "statement": "No row is lost.", "tasks": [TASK_1, TASK_2]})
    sample.task["steps"][1]["covers"] = ["R4", "D1"]
    sample.task["criteria"][0]["covers"] = ["R4"]
    sample.task["criteria"][0]["checks"].append({"id": "short", "command": "python -m pytest tests", "expect": ["exit 0"], "fails_on": "today"})
    sample.index["criteria"][0]["covers"] = ["R4"]
    _spec, files = render_2(sample)
    assert by_first(table_under(files[MASTER], ITEMS))["R4"][-1] == f"{TASK_1}: step 2, C1 (checks C1.1 and short); {TASK_2}: C1 (check C1.1)"
    # A criterion that proves what a step writes also proves the items of that step.
    decision = by_first(table_under(files[MASTER], DECISIONS))["D1"]
    assert decision == ["The ledger stays flat.", "One writer", f"{TASK_1}: steps 1 and 2, C1 (checks C1.1 and short), C2 (check C2.1)"]


@pytest.mark.parametrize(("part", "place"), [
    ('"A crate takes a line."', '"A crate takes a line.", line 5'), ("## Ledger", "## Ledger, line 3"),
    ('"A crate takes two lines."', '"A crate takes two lines.", not found today'),
])
def test_the_source_of_an_item_shows_its_lines_of_today(sample, part, place):
    (sample.root / "docs/orchard-guide.md").write_text("# Notes\n\n## Ledger\n\nA crate takes a line.\n", encoding="utf-8")
    add_items(sample, {"id": "R4", "kind": "rule", "statement": "One line.", "source": {"path": "docs/orchard-guide.md", "part": part}},
              {"id": "D9", "kind": "decision", "statement": "Flat | wide", "reason": "It fits", "source": {"path": "docs/gone.md", "part": part}},
              {"id": "R5", "kind": "rule", "statement": "Two.", "source": {"path": "docs/gone.md", "part": part}})
    _spec, files = render_2(sample)
    rows = by_first(table_under(files[MASTER], ITEMS))
    assert rows["R4"][2] == f"`docs/orchard-guide.md` {place}"
    assert rows["R5"][2] == f"`docs/gone.md` {part}, and the file is absent"
    assert by_first(table_under(files[MASTER], DECISIONS))["D9"][0] == "Flat | wide"


def test_the_lines_of_a_source_move_with_the_file(sample):
    guide = sample.root / "docs/orchard-guide.md"
    add_items(sample, {"id": "R4", "kind": "rule", "statement": "One line.", "source": {"path": "docs/orchard-guide.md", "part": '"A crate"'}})
    cells = []
    for above in ("", "Old\n\n"):
        guide.write_bytes(f"{above}A crate takes a line.\n".replace("\n", "\r\n").encode())
        cells.append(by_first(table_under(render_2(sample)[1][MASTER], ITEMS))["R4"][2])
    assert [cell.rpartition(", ")[2] for cell in cells] == ["line 1", "line 3"]


def test_an_owed_item_shows_its_receiver_and_its_condition(sample):
    late = {"kind": "deferral", "reason": "Nobody sorts the keys", "tasks": []}
    add_items(sample, {"id": "F1", "statement": "Sort the keys.", "owed_to": "BB-12", "owed_when": "exists docs/keys.md", **late},
              {"id": "F2", "statement": "Count them.", "owed_to": "S02", "owed_when": {"command": "grep -c 'a|{{fact:x}}' docs/keys.md", "expect": [">= 1", "<= {fact:most}"]}, **late},
              {"id": "F3", "statement": "Name them.", "owed_to": "BB-13", **late, "tasks": [TASK_1]})
    sample.spec["facts"].append({"id": "most", "kind": "value", "value": 9, "from": "assumption"})
    sample.task["steps"][0]["covers"] = ["D1", "F3"]
    _spec, files = render_2(sample)
    rows = by_first(table_under(files[MASTER], ITEMS))
    assert rows["F1"] == ["deferral", "Sort the keys. Reason: Nobody sorts the keys.", "-", "owed to BB-12, when: exists docs/keys.md"]
    assert rows["F2"][-1] == "owed to S02, when: `grep -c 'a|{fact:x}' docs/keys.md` gives >= 1 and <= 9"
    assert rows["F3"][-1].startswith(f"{TASK_1}: step 1") and rows["F3"][-1].endswith("; owed to BB-13")


def test_a_plan_without_items_shows_an_empty_table_of_decisions(sample):
    for task in (sample.task, sample.index, sample.report):
        task["steps"][0].pop("covers", None)
    for rows in (sample.files["S01-01"], sample.files["S01-02"], sample.spec):
        rows["items"] = []
    _spec, files = render_2(sample)
    assert len(dict(pairs_of(files[MASTER]))["decisions"]) == 2 and len(table_under(files[MASTER], DECISIONS)) == 1
    assert "## Requirement Traceability" not in files[MASTER]


def test_a_plan_of_version_1_shows_no_cover():
    spec = make_spec()
    files, _rec = sp.render_all(spec, TEMPLATES)
    rows = table_under(files[MASTER], DECISIONS)
    assert len(rows) == 1 + len(spec["decisions"]) and {row[-1] for row in rows[1:]} == {"-"}


# ---- the shared names

def _share(sample, **more):
    """A name that the first task makes and the second one cites, with its section in the Master Plan and the Sprint Plan."""
    sample.spec["facts"].append({"id": "loader", "kind": "name", "value": "load_cfg", "from": 'requirement: "read with load_cfg | once"',
                                 "made_by": f"{TASK_1} step 1", **more})
    sample.index["steps"][0]["text"] = "Describe what {fact:loader} returns."
    sample.spec["optional_sections"] = sample.spec["sprints"][0]["optional_sections"] = ["Contract Keys"]


def test_the_table_of_shared_names_holds_the_literal_of_the_fact(sample):
    _share(sample)
    _spec, files = render_2(sample)
    row = ["`loader`", "name", "`load_cfg`", 'requirement: "read with load_cfg | once"', TASK_1, TASK_2]
    for rel in (MASTER, SPRINT_PLAN):
        assert table_under(files[rel], NAMES)[1:] == [row], rel
        assert dict(pairs_of(files[rel]))["facts"][-1].startswith("| `loader` |")
        assert "{writeback:contract" not in files[rel] and "FILL: {KeyName}" not in files[rel]


def test_a_name_that_no_task_cites_is_external(sample):
    _share(sample)
    sample.spec["facts"] += [{"id": "alone", "kind": "name", "value": "`x`|y", "from": "assumption", "made_by": TASK_1},
                             {"id": "older", "kind": "name", "value": ["a", "b"], "from": "convention: src/orchard/index.py index_rows"},
                             {"id": "through", "kind": "value", "value": "see {fact:older}", "from": "assumption"}]
    sample.task["steps"][0]["text"] = "Write {fact:alone} and its notes."
    sample.report["steps"][0]["text"] = "Write {fact:through}, {fact:loader} and {fact:row_limit}."
    _spec, files = render_2(sample)
    rows = by_first(table_under(files[MASTER], NAMES))
    assert set(rows) == {"`loader`", "`alone`", "`older`"}
    assert rows["`loader`"][-1] == f"{TASK_2}, {TASK_3}"
    assert rows["`alone`"] == ["name", "`` `x`|y ``", "assumption", TASK_1, "external"]
    assert rows["`older`"][1:] == ["`b`", "convention: src/orchard/index.py index_rows", "-", TASK_3]


def test_a_name_with_several_values_has_one_row_for_each_and_the_lint_finds_it(sample, monkeypatch):
    _share(sample, value=["load_cfg", "save_cfg"])
    _spec, files = render_2(sample)
    rows = [["`loader`", "name", f"`{name}`", 'requirement: "read with load_cfg | once"', TASK_1, TASK_2] for name in ("load_cfg", "save_cfg")]
    for rel in (MASTER, SPRINT_PLAN):
        assert table_under(files[rel], NAMES)[1:] == rows, rel
    sp.write_tree(files, sample.root / PLAN)
    monkeypatch.setattr(lint, "core", lint_execution_input)
    keys, notes = lint._contract_keys(type("Context", (), {"sprint": (sample.root / PLAN / SPRINT_PLAN).parent}))
    assert (keys, notes) == ([(name, TASK_1, {TASK_2}) for name in ("load_cfg", "save_cfg")], [])
    assert all(lint._names_literal("1. Grep load_cfg, save_cfg in x", literal) for literal, _maker, _users in keys)


def test_a_sprint_plan_shows_the_names_of_its_own_tasks(sample):
    _share(sample)
    sample.spec["facts"].append({"id": "later", "kind": "name", "value": "later", "from": "assumption", "made_by": "QZX-S02-01-01"})
    _spec, files = render_2(sample)
    assert list(by_first(table_under(files[MASTER], NAMES))) == ["`loader`", "`later`"]
    assert list(by_first(table_under(files[SPRINT_PLAN], NAMES))) == ["`loader`"]


@pytest.mark.parametrize("named", [True, False])
def test_the_write_back_leaves_the_names_of_version_2(sample, named):
    _share(sample)
    if not named:
        sample.spec["facts"].pop()
        sample.index["steps"][0]["text"] = "Describe the key order."
    sample.report["steps"][0]["text"] = "Write {fact:loader}." if named else "Write the report."
    _spec, files = render_2(sample)
    out, notes, findings = sp.sprint_writeback(files, "QZX")
    assert not [line for line in notes + findings if "Contract Keys" in line]
    assert dict(pairs_of(out[SPRINT_PLAN]))["facts"] == dict(pairs_of(files[SPRINT_PLAN]))["facts"]
    header = next(line for line in out[REPORT].split("\n") if line.startswith("**Depends On:**"))
    assert header.count(TASK_1) == 1  # the report reads a file of this task, with or without the shared name


def test_the_write_back_of_version_1_still_copies_the_rows():
    spec = make_spec()
    spec["optional_sections"] = ["Contract Keys"]
    for sprint in spec["sprints"]:
        sprint["optional_sections"] = ["Contract Keys"]
    files, _rec = sp.render_all(spec, TEMPLATES)
    lines = files[MASTER].split("\n")
    at = next(i for i, line in enumerate(lines) if line.startswith(NAMES)) + 2
    assert "FILL: {KeyName}" in lines[at]
    lines[at] = f"| `Rows` | function | `rows` | assumption | {TASK_1} | {TASK_2} |"
    files[MASTER] = "\n".join(lines)
    plan = next(rel for rel in files if rel.endswith("-S01-Sprint-Plan.md"))
    assert "{writeback:contract_key_name}" in files[plan]
    out = sp.sprint_writeback(files, "QZX")[0]
    assert lines[at] in out[plan].split("\n") and "{writeback:contract" not in out[plan]


# ---- the measured inputs

INPUT = "Sprint-01-LedgerCore/QZX-S01-Execution-Input.md"


def _sources(sample):
    sample.spec["optional_sections"] = ["Execution Inputs"]
    sample.spec["sprints"][0]["sources"] = [
        {"path": "docs/part-2.md", "use": "reference", "sections": ["2"], "number": 2},
        {"path": "docs/part-1.md", "use": "primary", "sections": ["1"], "number": 1},
        {"path": "docs/part-1.md", "part": "## Keys", "use": "reference", "sections": ["3"], "number": 1}]
    _write(sample.root, "docs/part-1.md")


def _input(sample, name, count, end="\n"):
    path = sample.root / PLAN / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(end.join(["x"] * count).encode())


def input_rows(files):
    return table_under(files[MASTER], "| Sprint | Execution Input File |")[1:], table_under(files[MASTER], "| Part | File |")[1:]


def test_the_line_count_of_an_input_is_measured(sample):
    _sources(sample)
    _input(sample, INPUT, 412)
    assert input_rows(render_2(sample)[1])[0][0][2] == "412"
    _input(sample, INPUT, 530, "\r\n")
    rows, parts = input_rows(render_2(sample)[1])
    assert rows == [["01", f"`{INPUT}`", "530", "Part 2 + Part 1"]]
    assert parts == [["1", "`docs/part-1.md`", "1", "LedgerCore"], ["2", "`docs/part-2.md`", "not written yet", "Cross-sprint reference"]]


def test_an_input_that_does_not_exist_is_not_written_yet(sample):
    _sources(sample)
    spec, files = render_2(sample)
    assert input_rows(files)[0] == [["01", f"`{INPUT}`", "not written yet", "Part 2 + Part 1"]]
    _input(sample, INPUT, 3)
    files, _rec = sp.render_all(pf.to_core(spec, sample.root), TEMPLATES, project_root=sample.root, fields=spec)
    assert input_rows(files)[0][0][2] == "not written yet"  # nobody knows the plan folder


def test_an_input_in_parts_has_one_row_for_each_part(sample):
    _sources(sample)
    for number, count in ((10, 5), (2, 7)):
        _input(sample, INPUT.replace(".md", f"-Part-{number}-Keys.md"), count)
    rows = input_rows(render_2(sample)[1])[0]
    assert [(row[1].rpartition("-Input")[2], row[2]) for row in rows] == [("-Part-2-Keys.md`", "7"), ("-Part-10-Keys.md`", "5")]


def test_a_sprint_without_sources_leaves_the_rows_to_the_author(sample):
    sample.spec["optional_sections"] = ["Execution Inputs"]
    rows, parts = input_rows(render_2(sample)[1])
    assert all("<!-- FILL:" in row[2] for row in (*rows, *parts))


# ---- the start cost of a subagent

def _delegate(sample):
    sample.spec["sprints"][0]["sessions"][0]["mode"] = "DELEGATED"


def _measured(runner=3100, median=71000, **more):
    return {"context": {**more, "token_saver_runner_overhead": runner, "token_saver_session_start_range": {"min": 1, "median": median, "max": 90000}}}


def _overhead(files, rel=ORCHESTRATION):
    return line_of(files[rel], "**Subagent overhead:**")


def test_the_overhead_shows_the_figures_of_the_config(sample):
    _delegate(sample)
    line = _overhead(render_2(sample, config=_measured())[1])
    assert "holds about 71,000 tokens" in line and "counts 3,100 tokens" in line
    assert "54,000" not in line and "uncalibrated" not in line and "{run:" not in line


def test_the_overhead_names_the_window_of_the_model_of_each_task(sample):
    _delegate(sample)
    sample.spec["sprints"][0]["sessions"][0]["tasks"][1]["agent"] = "Haiku"
    line = _overhead(render_2(sample, config=_measured())[1])
    assert line.endswith("Windows of this session: task 1 (Sonnet) 1M, task 2 (Haiku) 1M.")
    assert not re.search(r"inherit|main session", line)


def test_a_task_of_the_main_session_has_no_window_of_its_own(sample):
    _delegate(sample)
    sample.spec["sprints"][0]["sessions"][0]["tasks"][0]["runs_in"] = "main session, because step 1 asks the user"
    files = render_2(sample)[1]
    assert _overhead(files).endswith("Windows of this session: task 2 (Opus) 1M.")
    # A DIRECT session dispatches nobody.
    assert "**Subagent overhead:**" not in files[REPORT.rpartition("/")[0] + "/QZX-S01-02-Orchestration.md"]


@pytest.mark.parametrize(("config", "window", "runner"), [
    (None, "54,000 (uncalibrated)", "2,400 (uncalibrated)"), ({"context": None}, "54,000 (uncalibrated)", "2,400 (uncalibrated)"),
    (_measured(0, 0), "54,000 (uncalibrated)", "2,400 (uncalibrated)"), (_measured(0), "71,000", "2,400 (uncalibrated)"),
    (_measured("3100", "71000"), "71,000", "3,100"), (_measured("many", None), "54,000 (uncalibrated)", "2,400 (uncalibrated)"),
    (_measured(-5, -5), "54,000 (uncalibrated)", "2,400 (uncalibrated)"), (_measured(True, 1), "1", "2,400 (uncalibrated)"),
    # A config holds a fallback pair behind a failed calibration. One figure of a pair beside another one was measured.
    (_measured(2400, 0, token_saver_orchestrator_overhead=2400), "54,000 (uncalibrated)", "2,400 (uncalibrated)"),
    (_measured("2400", 0, token_saver_orchestrator_overhead="2400"), "54,000 (uncalibrated)", "2,400 (uncalibrated)"),
    (_measured(54000, token_saver_orchestrator_overhead=60000), "71,000", "54,000 (uncalibrated)"),
    (_measured(2400), "71,000", "2,400 (uncalibrated)"),
    (_measured(2400, token_saver_orchestrator_overhead=2500), "71,000", "2,400"), (_measured(2401, token_saver_orchestrator_overhead=2401), "71,000", "2,401"),
    (_measured(54000, token_saver_orchestrator_overhead=54000), "71,000", "54,000")])
def test_the_overhead_works_for_version_1_and_marks_a_figure_nobody_measured(config, window, runner):
    files, _rec = sp.render_all(make_spec(), TEMPLATES, config=config)
    lines = [_overhead(files, rel) for rel in files if rel.endswith("-Orchestration.md")]
    assert lines and all(f"about {window} tokens" in line and f"counts {runner} tokens" in line for line in lines)


def test_the_overhead_marks_the_figures_of_a_calibration_that_failed():
    result = cc.calibrate(capture=lambda *args, **kwargs: "I cannot run that command.", plugin_root=Path(cc.__file__).resolve().parent.parent)
    assert result["uncalibrated"]
    files, _rec = sp.render_all(make_spec(), TEMPLATES, config={"context": result})
    assert "counts 2,400 (uncalibrated) tokens" in _overhead(files, next(rel for rel in files if rel.endswith("-Orchestration.md")))


# ---- the plan levels that a session may close

def _close(files, session):
    text = next(text for rel, text in files.items() if rel.endswith(f"QZX-{session}-Orchestration.md"))
    (line,) = dict(pairs_of(text))["close_status"]
    return line


def test_a_session_closes_only_the_levels_that_end_with_it(sample):
    late = {**copy.deepcopy(sample.spec["sprints"][0]["sessions"][1]), "number": 3, "name": "Close"}
    sample.spec["sprints"][0]["sessions"].append(late)
    second = {**sample.spec["sprints"][0], "number": 2, "name": "LedgerPrint", "sessions": [{**copy.deepcopy(late), "number": 1}]}
    sample.spec["sprints"].append(second)
    for name in ("S01-03", "S02-01"):
        sample.files[name] = {**sample.files["S01-02"], "items": [], "facts": [{**sample.files["S01-02"]["facts"][0]}]}
        sample.files[name]["tasks"] = [{**sample.report, "steps": [{**sample.report["steps"][0], "covers": []}]}]
    _spec, files = render_2(sample)
    named = {session: re.findall(r"`([^`]+)`", _close(files, session)) for session in ("S01-01", "S01-02", "S01-03", "S02-01")}
    assert named == {
        "S01-01": ["QZX-S01-01-Orchestration.md", "QZX-S01-01-Recovery.md"], "S01-02": ["QZX-S01-02-Orchestration.md", "QZX-S01-02-Recovery.md"],
        "S01-03": ["QZX-S01-03-Orchestration.md", "QZX-S01-03-Recovery.md", "QZX-S01-Sprint-Plan.md"],
        "S02-01": ["QZX-S02-01-Orchestration.md", "QZX-S02-01-Recovery.md", "QZX-S02-Sprint-Plan.md", "QZX-Master-Plan.md"]}
    assert "leave the status of the Sprint Plan and of the Master Plan as it is" in _close(files, "S01-01")
    assert "leave the status of the Master Plan as it is" in _close(files, "S01-03")
    assert "leave" not in _close(files, "S02-01")
    assert all(_close(files, session).startswith("- [ ] **Update plan status** ") for session in named)


def test_the_last_session_is_the_one_with_the_highest_number(sample):
    sample.spec["sprints"][0]["sessions"].reverse()
    _spec, files = render_2(sample)
    assert "Master-Plan.md" in _close(files, "S01-02") and "Sprint-Plan.md" not in _close(files, "S01-01")


def test_the_status_item_of_version_1_stays():
    files, _rec = sp.render_all(make_spec(), TEMPLATES)
    assert "mark this orchestration COMPLETE; update sprint plan and master plan status fields" in files[ORCHESTRATION]


# ---- effects, gates and costs

GATES, COSTS, PAID = "| Gate | Blocks Task |", "| Gate | Task | Effect |", "| Effect | Task | Cost |"
RECOVERY = ORCHESTRATION.replace("Orchestration", "Recovery")


def _gate(name="G1", before=TASK_1, **more):
    return {"id": name, "before": before, "hands": "The costs, in Outputs/costs.md", "outcomes": [
        {"value": "go", "allows": "yes", "then": "start the runs"}, {"value": "wait, please", "allows": "no", "then": "ask on Monday"}], **more}


def _paid(expected, launch, total, gate="G1", **more):
    return {"step": 1, "kind": "paid", "target": "the press service", "approval": gate, "cost_expected": expected, "cost_per_launch": launch,
            "cost_total": total, "before": ["review: none, no code changes"], **more}


def _with_gates(sample, *gates, at=0):
    sample.spec["sprints"][0]["sessions"][at]["gates"] = list(gates)


def test_the_gate_row_shows_the_sum_of_the_costs_behind_it(sample):
    _with_gates(sample, _gate(), _gate("G2", "session end"))
    sample.task["effects"] = [_paid("2 USD", "2 USD", "5 USD")]
    sample.index["effects"] = [_paid("4 USD", "3 USD", "8 USD")]
    planned = sample.spec["sprints"][0]["sessions"][0]["tasks"]
    third = {"number": 3, "name": "PrintRows", "outputs": [{**planned[1]["outputs"][0], "path": "docs/print-notes.md", "action": "create"}]}
    planned.append({**copy.deepcopy(planned[1]), **third})
    sample.files["S01-01"]["tasks"].append({**copy.deepcopy(sample.index), "number": 3, "effects": [_paid("9.50 USD", "1 USD", "12.25 USD")],
                                            "outputs": [{**sample.index["outputs"][0], "path": "docs/print-notes.md"}]})
    _spec, files = render_2(sample)
    rows = by_first(table_under(files[ORCHESTRATION], GATES))
    assert rows["G1"] == [TASK_1, "The costs, in Outputs/costs.md. Cost of the 3 paid effects behind this gate: 15.5 USD expected, 25.25 USD at most",
                          "go (allows the work); wait, please", "go: start the runs; wait, please: ask on Monday",
                          "stop, and ask again. The gate stays `OPEN`"]
    assert rows["G2"][:2] == ["session end", "The costs, in Outputs/costs.md"]
    effect = "step 1, paid, the press service"
    assert table_under(files[ORCHESTRATION], COSTS)[1:] == [
        ["G1", TASK_1, effect, "2 USD", "2 USD", "5 USD"], ["G1", TASK_2, effect, "4 USD", "3 USD", "8 USD"],
        ["G1", "QZX-S01-01-03", effect, "9.50 USD", "1 USD", "12.25 USD"], ["Total", "-", "-", "15.5 USD", "-", "25.25 USD"]]
    assert dict(pairs_of(files[ORCHESTRATION]))["gates"]


@pytest.mark.parametrize("name", ["Gate  A", " G1 ", "Gate A"])
def test_a_gate_finds_its_costs_by_the_id_as_typed(sample, name):
    _with_gates(sample, _gate(name))
    sample.task["effects"] = [_paid("2 USD", "2 USD", "5 USD", name)]
    _spec, files = render_2(sample)
    assert "Cost of the paid effect behind this gate: 2 USD expected, 5 USD at most" in table_under(files[ORCHESTRATION], GATES)[1][2]
    assert table_under(files[ORCHESTRATION], COSTS)[1][0] == table_under(files[ORCHESTRATION], GATES)[1][0] == name.strip()


def test_the_recovery_file_opens_a_row_for_each_gate(sample):
    _with_gates(sample, _gate(), _gate("G2", "session end"))
    rows = table_under(render_2(sample)[1][RECOVERY], "| Gate | Status |")
    assert [row[:2] for row in rows[1:]] == [["G1", "OPEN"], ["G2", "OPEN"]]
    assert {tuple(row[2:]) for row in rows[1:]} == {("{run:gate_opened_date}", "{run:gate_answer_summary}", "-")}


def test_the_run_fills_each_cell_of_the_example_row_of_the_questions(sample):
    _with_gates(sample, _gate())
    text = render_2(sample)[1][RECOVERY]
    assert "| {run:gate_question_id} | {run:gate_question} | {run:gate_question_answer} | {run:gate_answerer} | {run:gate_answered_date} | {run:gate_reason} |\n" in text
    assert "FILL: {the user's answer" not in text
    old = make_spec()
    for session in old["sprints"][0]["sessions"]:
        session["optional_sections"] = ["User-Action Gate"]
    texts = [text for name, text in sp.render_all(old, TEMPLATES)[0].items() if name.endswith("-Recovery.md")]
    assert texts and all("| {run:gate_question} | <!-- FILL: {the user's answer, verbatim, or `DEFERRED` or `no answer`} --> |" in text for text in texts)  # version 1 keeps its marker


def test_a_brace_in_the_text_of_a_gate_stays_and_a_citation_gets_its_value(sample):
    sample.spec["facts"].append({"id": "logs", "kind": "value", "value": ["a.log", "b.log"], "from": "assumption"})
    _with_gates(sample, _gate(hands="{fact:logs} and `docs/{name}.md`"))
    _spec, files = render_2(sample)
    assert table_under(files[ORCHESTRATION], GATES)[1][2] == "a.log, b.log and `docs/{name}.md`"
    _with_gates(sample, _gate(hands="{fact:gone}"))
    with pytest.raises(ValueError, match="QZX-S01-01, gate G1: `hands`: .*fact:gone"):
        render_2(sample)


def test_a_typed_no_answer_is_told_once_and_a_gate_without_costs_shows_none(sample):
    gate = _gate()
    gate["outcomes"].append({"value": "no answer", "allows": "no", "then": "stop | wait"})
    _with_gates(sample, gate)
    _spec, files = render_2(sample)
    (row,) = table_under(files[ORCHESTRATION], GATES)[1:]
    assert row[-1] == "stop | wait. The gate stays `OPEN`" and not any("no answer" in cell for cell in row)
    assert "Cost of" not in files[ORCHESTRATION] and COSTS not in files[ORCHESTRATION]


def test_a_session_without_a_typed_gate_has_no_gate_section(sample):
    _with_gates(sample)
    _spec, files = render_2(sample)
    assert not any("\n## User-Action Gate" in files[rel] for rel in (ORCHESTRATION, RECOVERY))


def test_the_master_plan_adds_the_costs_of_the_sessions(sample):
    _with_gates(sample, _gate())
    _with_gates(sample, _gate("G2", TASK_3), at=1)
    sample.task["effects"] = [_paid("2 credits", "1 credit", "3 credits"), {"step": 2, "kind": "delete", "target": "docs/old.md"}]
    sample.report["effects"] = [_paid("1 credit", "1 credit", "1 credit", "G2", kind="live"), _paid("none", "none", "none", kind="outside write")]
    _spec, files = render_2(sample)
    assert table_under(files[MASTER], PAID)[1:] == [
        ["step 1, paid, the press service", TASK_1, "2 credits expected, 1 credit per launch, 3 credits at most", "G1"],
        ["step 1, live, the press service", TASK_3, "1 credit expected, 1 credit per launch, 1 credit at most", "G2"],
        ["Total", "all sessions", "3 credits expected, 4 credits at most", "-"]]


def test_a_plan_without_a_paid_effect_shows_an_empty_cost_table(sample):
    _with_gates(sample, _gate())
    assert len(table_under(render_2(sample)[1][MASTER], PAID)) == 1


@pytest.mark.parametrize(("key", "cost"), [("cost_expected", "2-3 USD"), ("cost_expected", None), ("cost_expected", "none"), ("cost_total", "about 3 USD"),
                                            ("cost_per_launch", 4)])
def test_a_cost_that_nobody_can_add_is_refused(sample, key, cost):
    _with_gates(sample, _gate())
    sample.task["effects"] = [_paid("2 USD", "2 USD", "5 USD", **{key: cost})]
    with pytest.raises(ValueError, match=rf"{TASK_1}, `effects`, step 1: `{key}`.*`3 USD`"):
        render_2(sample)


def _effects(files, rel=PARSE):
    return dict(pairs_of(files[rel]))["effects"]


def test_each_effect_has_a_line_with_all_its_parts(sample):
    sample.spec["facts"].append({"id": "logs", "kind": "value", "value": ["a.log", "b.log"], "from": "assumption"})
    sample.task["effects"] = [_paid("2 USD", "1 USD", "5 USD", before=["review: `/code-review`", "rehearsal: none, no dry run",
                                                                             "condition: `cat {fact:logs}` expect exit 0"],
                                    undo="copy in build/old, then `cp {fact:logs} docs`", log="{fact:logs}", control="ls {fact:logs}")]
    (line,) = _effects(render_2(sample)[1])
    assert line == (
        "**Effect:** step 1, paid, the press service; approval G1; expected 2 USD, per launch 1 USD, in total 5 USD; "
        "before: review: `/code-review`, rehearsal: none, no dry run, condition: `cat a.log b.log` expect exit 0; "
        "undo: copy in build/old, then `cp a.log b.log docs`; log: a.log, b.log; control: ls a.log b.log")


def test_an_effect_leaves_out_each_absent_part(sample):
    sample.task["effects"] = [{"step": 2, "kind": "delete", "target": "docs/old.md"}, {"step": 1, "kind": "hook", "target": "x", "before": [],
                              "cost_expected": "none", "log": " ", "undo": "copy\n  back"}]
    sample.task["effects"][1]["undo"] = "copy\r\n  back"
    files = render_2(sample)[1]
    assert _effects(files) == ["**Effect:** step 2, delete, docs/old.md", "**Effect:** step 1, hook, x; expected none; undo: copy back"]
    assert _effects(files, REPORT) == []


def test_a_citation_of_an_effect_that_names_nothing_is_refused(sample):
    sample.task["effects"] = [{"step": 2, "kind": "delete", "target": "{fact:gone}"}]
    with pytest.raises(ValueError, match=rf"{TASK_1}, `effects`, step 2: `target`: .*fact:gone"):
        render_2(sample)


# ---- the turns, and where the next dispatch starts

def _turns(files, rel=PARSE):
    return dict(pairs_of(files[rel]))["stops"]


def test_the_turn_line_shows_the_counted_terms(sample):
    lines = _turns(render_2(sample)[1])
    assert lines == ["**Turn estimate:** about 11 tool calls (1 reads + 2 edits + 0 runs + 8 checks), in 1 dispatch"]
    assert te.read_line(lines) == te.EstimateLine(1, "legacy", 11, 1)


def test_the_turn_line_counts_the_generated_commands_of_its_own_file(sample):
    sample.task["steps"][0]["reads"].append({"path": "docs/index-notes.md", "for": "The keys"})
    config = {**sample.config, "build_commands": {"lint": "ruff check", "test": "python -m pytest -q tests"}}
    spec, files = render_2(sample, config=config)
    for sprint in spec["sprints"]:
        for session in sprint["sessions"]:
            for task in session["tasks"]:
                (rel,) = [rel for rel in files if f"S01-{session['number']:02d}-{task['number']:02d}-" in rel]
                lines = files[rel].splitlines()
                counted = te.estimate(lines, te.task_in({"plan": spec, "session": session}, task["number"]))
                assert te.read_line(lines).value == counted.total, rel
                assert counted.total > te.estimate([], task).total, rel


def test_the_turn_line_agrees_with_the_count_of_the_fields(sample):
    sample.spec["facts"].append({"id": "guide", "kind": "value", "value": "docs/orchard-guide.md", "from": "assumption"})
    # Two spellings of one read count once, as the script that reads the fields copy counts them.
    sample.task["steps"][0]["reads"].append({"path": "{fact:guide}", "part": "## Ledger", "for": "Again"})
    assert "(1 reads + " in _turns(render_2(sample)[1])[0]


def test_a_task_with_two_dispatches_says_where_the_second_one_starts(sample):
    sample.spec["facts"].append({"id": "out", "kind": "value", "value": "src/orchard/parse.py", "from": "assumption"})
    sample.task["stops"] = [{"after_step": 1, "leaves": "{fact:out} with\n its notes."}]
    lines = _turns(render_2(sample)[1])
    assert lines[0].endswith(", in 2 dispatches") and te.read_line(lines).dispatches == 2
    assert lines[1:] == [("**Stop after step 1:** dispatch 1 ends here and leaves: src/orchard/parse.py with its notes. Dispatch 2 starts with step 2: "
                         "the same runner gets a message, or past its size ceiling a fresh runner reads these files")]


def test_the_stops_stand_in_the_order_of_the_steps_and_the_last_step_is_no_stop(sample):
    sample.task["steps"].insert(1, {"text": "Look at the rows."})
    del sample.task["steps"][0]["number"]
    sample.task["stops"] = [{"after_step": n, "leaves": f"state {n}"} for n in (3, 2, 1, 9, 0)]
    lines = _turns(render_2(sample)[1])
    assert [re.match(r"\*\*Stop after step (\d):", line)[1] for line in lines[1:]] == ["1", "2"]
    assert "Dispatch 3 starts with step 3" in lines[2] and ", in 3 dispatches" in lines[0]


def test_one_dispatch_prints_no_stop_line(sample):
    sample.task["stops"] = [{"after_step": 2, "leaves": "all"}]
    assert len(_turns(render_2(sample)[1])) == 1


def test_the_turn_line_of_version_1_keeps_its_markers():
    files, _rec = sp.render_all(make_spec(), TEMPLATES)
    assert "about <!-- FILL: {turn extra calls} --> tool calls, in <!-- FILL: {turn dispatches} --> dispatch(es)" in files[PARSE]


# ---- what the tables share

def test_a_pair_that_the_template_broke_is_refused():
    for inner, said in (["No table"], "holds no table"), (["| Id | Colour |", "|---|---|"], "column 'Colour'"):
        with pytest.raises(ValueError, match=said):
            rt.filled_pair("Items", ["<!-- from: items -->", *inner, "<!-- /from: items -->"], 0, _Env, [{"id": "R1"}])


class _Env:
    """What `consume` reads of an environment."""

    tmpl = "master"

    class rec:
        names = staticmethod(lambda *_given: None)
