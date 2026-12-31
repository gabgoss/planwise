"""Tests for scripts/render_overview.py: sprints without a task, sprint pairs, modes, agents and the details of a session."""

import copy
import re
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import render_overview as ro
import scaffold_plan as sp
from test_plan_fields import Sample
from test_render_claims import SPRINT_2, add_sprint, assert_whole_rows
from test_render_rows import MASTER, SPRINT_PLAN, make_meta, pairs_of, render_2
from test_render_shared import NOTES, share
from test_scaffold_plan import TEMPLATES, make_spec

HEADING, DEFERRED, PAIRS = "## Deferred Authoring", "| Sprint / Session |", "| Declared pair |"
SERIAL = "✅ serial — ordering edge `Sprint-01 → Sprint-02`"


@pytest.fixture
def sample(tmp_path):
    return Sample(tmp_path)


def owe(sample, to, **more):
    sample.spec["items"].append({"id": "Q1", "kind": "deferral", "statement": "The print waits.", "reason": "Its form follows the report", "reason_from": "own judgment",
                                 "owed_to": to, "owed_when": "exists docs/print-form.md", **more})


def with_empty_sprint(sample, to="S02", **more):
    """A second sprint without a session, and a third one with a task."""
    add_sprint(sample)
    late = sample.spec["sprints"][1]
    late.update(number=3, name="Close")
    sample.files["S03-01"] = sample.files.pop("S02-01")
    sample.spec["sprints"].insert(1, {**{key: value for key, value in late.items() if key != "sessions"}, "number": 2, "name": "LedgerPrint", "sessions": []})
    if to:
        owe(sample, to, **more)


def with_empty_session(sample, to="S02-01"):
    add_sprint(sample)
    sample.spec["sprints"][1]["sessions"][0]["tasks"], sample.files["S02-01"]["tasks"] = [], []
    owe(sample, to)


def deferred(files):
    return assert_whole_rows(files[MASTER], DEFERRED)[1:]


def pairs(files):
    return assert_whole_rows(files[MASTER], PAIRS)[1:]


# ---- sprints and sessions without a task

def test_a_sprint_without_a_session_shows_the_reason_and_the_condition_of_its_deferral(sample):
    with_empty_sprint(sample)
    _spec, files = render_2(sample)
    assert deferred(files) == [["Sprint-02 (LedgerPrint)", "Its form follows the report", "exists docs/print-form.md"]]


def test_a_session_without_a_task_has_a_row_of_its_own(sample):
    with_empty_session(sample)
    _spec, files = render_2(sample)
    assert [row[0] for row in deferred(files)] == ["Sprint-02 Session-01"]


def test_the_section_goes_when_each_sprint_has_its_tasks(sample):
    with_empty_sprint(sample)
    written = copy.deepcopy(sample.spec["sprints"][2]["sessions"])
    sample.spec["sprints"][1]["sessions"], sample.files["S02-01"] = written, copy.deepcopy(sample.files["S03-01"])

    def ask(core):
        core["optional_sections"] = ["Deferred Authoring"]

    for change in (None, ask):
        _spec, files = render_2(sample, change)
        assert HEADING not in files[MASTER]


@pytest.mark.parametrize("to", ["QZX-S02", " S02 "])
def test_each_spelling_of_the_sprint_finds_the_deferral(sample, to):
    with_empty_sprint(sample, to=None)
    owe(sample, to)
    spec = {**sample.merged(), "sprints": sample.spec["sprints"]}
    env = type("Env", (), {"version": 2, "typed_plan": spec, "spec": spec, "project_root": sample.root})
    assert [row["not authored because"] for row in ro.deferred_rows(env)] == ["Its form follows the report"]


def test_a_command_with_a_pipe_and_two_deferrals_stay_in_one_row(sample):
    with_empty_sprint(sample, reason="The form | is open", owed_when={"command": "cat docs/a.md | wc -l", "expect": [">= 1", "exit 0"]})
    owe(sample, "S02", id="Q2", reason="The paper is missing")
    _spec, files = render_2(sample)
    assert deferred(files) == [["Sprint-02 (LedgerPrint)", "The form | is open; The paper is missing",
                                "`cat docs/a.md | wc -l` gives >= 1 and exit 0; exists docs/print-form.md"]]


def test_the_completeness_checks_subtract_the_row_and_nothing_else(sample):
    """The checks read the sprints of the first column only, because the condition can name another sprint."""
    with_empty_sprint(sample, owed_when="Sprint-01 Recovery shows COMPLETE")
    _spec, files = render_2(sample)
    subtracted = {int(n) for row in deferred(files) for n in re.findall(r"^Sprint-(\d+) \(", row[0])}
    declared = {int(row[0]) for row in assert_whole_rows(files[MASTER], "| Sprint | Name |")[1:]}
    authored = {int(m[1]) for rel in files if (m := re.match(r"Sprint-(\d+)-.*-Orchestration\.md", rel))}
    assert (subtracted, declared - subtracted) == ({2}, authored)


def test_a_meta_plan_finds_the_deferral_of_its_sprint(sample):
    with_empty_sprint(sample, "QZX-S02")
    make_meta(sample)
    _spec, files = render_2(sample)
    assert [row[0] for row in deferred(files)] == ["Sprint-02 (LedgerPrint)"]


# ---- the pairs of sprints

def side_by_side(core_or_spec):
    core_or_spec["parallel_pairs"] = [[2, 1], [1, 2]]


def test_two_sprints_in_series_show_the_file_and_the_edge(sample):
    share(sample)
    _spec, files = render_2(sample)
    assert pairs(files) == [["Sprint-01 → Sprint-02", f"`{NOTES}`", f"{SERIAL}, by `S01-01-02 → S02-01-01`"]]


def test_two_sprints_that_share_nothing_have_no_row(sample):
    add_sprint(sample)
    _spec, files = render_2(sample)
    ((name, shared, _verdict),) = pairs(files)
    assert (name, shared) == ("none declared", "∅")


def test_a_parallel_pair_without_a_shared_file_stands(sample):
    add_sprint(sample)
    side_by_side(sample.spec)
    _spec, files = render_2(sample)
    assert pairs(files) == [["Sprint-01 ∥ Sprint-02", "∅", "✅ disjoint — parallel stands"]]


def pair_rows(sample, edges=None):
    """The rows for a parallel pair that shares files, which the lint refuses for two tasks of version 2."""
    import plan_fields as pf
    spec = sample.derived()[0]
    side_by_side(spec)
    core = pf.to_core(spec, sample.root)
    env = type("Env", (), {"version": 2, "typed_plan": spec, "spec": core, "project_root": sample.root, "config": None,
                           "edges": pf.edges(spec, root=sample.root) if edges is None else edges, "tmpl": "master", "rec": sp.render_all.__globals__["Rec"]()})
    lines = ["<!-- from: pairs -->", "| Declared pair | Intersection | Verdict |", "|---|---|---|", "| {x} | {y} | {z} |", "<!-- /from: pairs -->"]
    out, count = ro.m_pairs(lines, 0, env)
    assert count == 5 and out[0] == lines[0] and out[-1] == lines[-1]
    return out[3:-1]


def test_a_parallel_pair_that_shares_a_file_names_the_edge_of_the_file(sample):
    share(sample)
    assert pair_rows(sample) == [f"| Sprint-01 ∥ Sprint-02 (no edge) | `{NOTES}` | ⚠ NOT disjoint — qualified per-file: `S01-01-02 → S02-01-01` |"]


def test_a_parallel_pair_without_an_order_must_not_run_at_the_same_time(sample):
    share(sample, "./docs/")
    (row,) = pair_rows(sample, {})
    assert row.endswith("❌ NOT disjoint — MUST NOT run concurrently (shared files: `docs/parse-notes.md`, `docs/index-notes.md`) |")


def test_several_files_each_name_their_own_edge(sample):
    task = share(sample)
    sample.spec["sprints"][1]["sessions"][0]["tasks"][0]["outputs"].append({"path": "docs\\parse-notes.md", "action": "edit"})
    task["outputs"].append({"path": "docs\\parse-notes.md", "adds_bytes": "2 lines"})
    _spec, files = render_2(sample)
    assert pairs(files) == [["Sprint-01 → Sprint-02", f"`docs/parse-notes.md`, `{NOTES}`",
                             f"{SERIAL}, by `docs/parse-notes.md`: `S01-01-01 → S02-01-01`; `{NOTES}`: `S01-01-02 → S02-01-01`"]]


def test_a_parallel_pair_with_a_sprint_that_has_no_task_stays_open(sample):
    with_empty_sprint(sample)
    sample.spec["parallel_pairs"] = [[2, 3]]
    _spec, files = render_2(sample)
    assert pairs(files) == [["Sprint-02 ∥ Sprint-03", "∅ so far", "⚠ open until each session of Sprint-02 has its tasks"]]


def test_a_meta_plan_prints_its_edges(sample):
    share(sample)
    make_meta(sample)
    _spec, files = render_2(sample)
    assert pairs(files)[0][2] == f"{SERIAL}, by `S01-01-02 → S02-01-01`"


# ---- the sessions

def test_the_sprint_overview_shows_the_mode_and_the_agents_of_each_session(sample):
    with_empty_session(sample)
    sample.spec["sprints"][0]["sessions"][0]["tasks"][1]["agent"] = "Sonnet"
    _spec, files = render_2(sample, lambda core: core["sprints"][0]["sessions"][1].update(mode="DELEGATED"))
    lines = dict(pairs_of(files[MASTER]))["strategy"]
    assert lines[2:] == ["- QZX-S01-01 ReadPath: DIRECT, 2 Sonnet", "- QZX-S01-02 WriteReport: DELEGATED, 1 Sonnet", "- QZX-S02-01 Close: DIRECT, no task yet"]


def details(files, rel):
    return [inner for name, inner in pairs_of(files[rel]) if name in ("objective", "key_requirements")]


def test_a_session_shows_its_objective_and_the_items_that_its_tasks_cover(sample):
    sample.spec["sprints"][0]["sessions"][1]["objective"] = "Report the\nledger"
    _spec, files = render_2(sample)
    assert details(files, SPRINT_PLAN) == [
        ["**Objective:** Read the ledger"], ["- D1 (decision): The ledger stays flat. Reason: One writer.", "- S01-01.N1 (flag): The notes state the key order."],
        ["**Objective:** Report the ledger"], ["- S01-02.N1 (requirement): The report stays short."]]


def test_a_session_whose_tasks_cover_no_item_says_so(sample):
    add_sprint(sample)
    _spec, files = render_2(sample)
    assert details(files, SPRINT_2)[1] == ["None: no task of this session covers an item of the plan."]


def test_a_session_without_a_task_points_to_the_reason(sample):
    with_empty_session(sample)
    _spec, files = render_2(sample)
    assert details(files, SPRINT_2)[1][0].startswith("None: this session has no task yet.")


# ---- version 1

def test_a_plan_of_version_1_keeps_its_places():
    spec = make_spec()
    files, _rec = sp.render_all(spec, TEMPLATES)
    (master,) = [text for rel, text in files.items() if rel.endswith("-Master-Plan.md")]
    assert HEADING not in master and "Mode and agents" not in master
    env = type("Env", (), {"version": 1, "typed_plan": None, "spec": spec, "typed_session": None})
    assert ro.deferred_rows(env) == [] and {fn([], 0, env) for fn in (ro.m_deferred, ro.m_pairs, ro.m_strategy, ro.s_details)} == {None}


def test_a_session_of_version_1_in_a_new_plan_keeps_its_lines(sample):
    spec = sample.merged()
    env = type("Env", (), {"version": 2, "typed_plan": spec, "typed_session": {**spec["sprints"][0]["sessions"][0], "spec_version": 1}})
    assert ro.s_details(["<!-- from: objective -->"], 0, env) is None
