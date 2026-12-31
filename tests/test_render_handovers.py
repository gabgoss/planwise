"""Tests for scripts/render_handovers.py: the flag table of a session, and the steps for the items that the plan owes to others."""

import copy
import re
import subprocess
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
SCRIPTS = Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import render_handovers as rh
import scaffold_plan as sp
from lint_gate_checks_dispatch import _STAMP_RE
from test_plan_fields import Sample
from test_render_claims import add_sprint, assert_whole_rows
from test_render_rows import (
    ORCHESTRATION,
    PLAN,
    REPORT,
    SPRINT_PLAN,
    make_meta,
    pairs_of,
    render_2,
)
from test_scaffold_plan import TEMPLATES, make_spec

HEADING, TABLE = "## Pre-Known Cross-Task Coordination Flags", "| Flag # | Source Task |"
SECOND = f"{REPORT.rpartition('/')[0]}/QZX-S01-02-Orchestration.md"
MAKER, USER = "QZX-S01-01-01", "QZX-S01-02-01"


@pytest.fixture
def sample(tmp_path):
    return Sample(tmp_path)


def hand_on(sample, text="Write {fact:rows_seen} rows.", **more):
    sample.spec["facts"].append({"id": "rows_seen", "kind": "handoff", "made_by": f"{MAKER} step 1", "command": "wc -l < docs/orchard-guide.md",
                                 "counted": "number: Rows | of the ledger", **more})
    sample.report["steps"][0]["text"] = text


def decide(sample, path="docs/index-notes.md", kind="decision", tasks=(USER,), **more):
    sample.spec["items"].append({"id": "D7", "kind": kind, "statement": "Keep a | b.", "reason": "The notes say it", "reason_from": "own judgment",
                                 "source": {"path": path, "part": "## Key Order"}, "tasks": list(tasks), **more})
    sample.report["steps"][0]["covers"].append("D7")


def owe(sample, to, **more):
    sample.spec["items"].append({"id": "Q1", "kind": "deferral", "statement": "The print waits.", "reason": "Its form is open", "reason_from": "own judgment",
                                 "owed_to": to, "owed_when": "exists docs/print-form.md", **more})


def flags(files, rel=SECOND):
    return assert_whole_rows(files[rel], TABLE)[1:]


def owed(files, rel):
    return dict(pairs_of(files[rel]))["owed"]


def reader(sample, files):
    """The run of the script that a session start uses to find a flag which no task file holds."""
    folder = sample.root / PLAN
    for rel, text in files.items():
        (folder / rel).parent.mkdir(parents=True, exist_ok=True)
        (folder / rel).write_text(text, encoding="utf-8", newline="\n")
    return subprocess.run([sys.executable, "-B", str(SCRIPTS / "flag_subject_diff.py"), "--sprint-plan", str(folder / SPRINT_PLAN), "--orchestration", str(folder / SECOND),
                           "--session", "QZX-S01-02"], capture_output=True, text=True, encoding="utf-8", check=False)


# ---- the flags

def test_a_cited_handoff_has_a_row_with_its_source_and_its_consumer(sample):
    hand_on(sample)
    _spec, files = render_2(sample)
    ((number, source, user, says, action, routed),) = flags(files)
    assert (number, source, user, says) == ("1", f"{MAKER} step 1", USER, "rows_seen")
    assert action == "Use the value `rows_seen`: number: Rows | of the ledger"
    assert _STAMP_RE.match(routed) and routed.endswith(f"into `{REPORT.rpartition('/')[2]}`")
    assert re.search(r"^### From QZX-S01-01 — recorded \d{4}-\d\d-\d\d", files[SECOND], re.MULTILINE)
    assert HEADING not in files[ORCHESTRATION]


def test_the_reader_of_the_flags_finds_each_row_in_its_task_file(sample):
    hand_on(sample)
    decide(sample)
    _spec, files = render_2(sample)
    assert [row[3] for row in flags(files)] == ["rows_seen", "D7: Keep a | b. Reason: The notes say it."]
    run = reader(sample, files)
    assert run.returncode == 0 and "unrouted task flags: 0" in run.stdout, run.stdout + run.stderr
    files[REPORT] = files[REPORT].replace("Keep a | b.", "Keep it.")
    run = reader(sample, files)
    assert run.returncode == 1 and "unrouted task flags: 1" in run.stdout, run.stdout + run.stderr


@pytest.mark.parametrize("held", [40, "forty rows"])
def test_a_handoff_whose_value_the_plan_holds_shows_the_words_of_the_task_file(sample, held):
    hand_on(sample, value=held)
    _spec, files = render_2(sample)
    assert flags(files)[0][3] == str(held) and f"Write {held} rows." in files[REPORT]


def test_a_handoff_that_nobody_of_the_session_cites_has_no_row(sample):
    hand_on(sample, "Write the rows.")
    _spec, files = render_2(sample)
    assert HEADING not in files[SECOND]


def test_a_handoff_inside_one_session_has_no_row(sample):
    hand_on(sample, "Write the rows.")
    sample.index["steps"][0]["text"] += " Use {fact:rows_seen}."
    _spec, files = render_2(sample)
    assert HEADING not in files[ORCHESTRATION] and HEADING not in files[SECOND]


def test_a_handoff_behind_a_text_fact_counts_and_one_behind_a_command_does_not(sample):
    hand_on(sample, "Write {fact:told}.")
    sample.spec["facts"].append({"id": "told", "kind": "text", "value": "all {fact:rows_seen} rows", "from": "assumption"})
    _spec, files = render_2(sample)
    assert flags(files)[0][3] == "rows_seen"
    sample.spec["facts"][-1] = {"id": "told", "kind": "measured", "command": "echo {fact:rows_seen}", "counted": "number: Rows"}
    _spec, files = render_2(sample)
    assert HEADING not in files[SECOND]


@pytest.mark.parametrize("path", ["docs/index-notes.md", "./docs/index-notes.md", "docs\\index-notes.md"])
@pytest.mark.parametrize("kind", ["decision", "flag"])
def test_a_decision_from_a_file_of_an_earlier_session_has_a_row(sample, kind, path):
    decide(sample, path, kind)
    _spec, files = render_2(sample)
    assert [row[1:3] for row in flags(files)] == [["QZX-S01-01-02", USER]]


def test_the_last_writer_of_the_file_is_the_source(sample):
    add_sprint(sample)
    late = sample.spec["sprints"][1]["sessions"][0]["tasks"][0]
    decide(sample, tasks=["QZX-S02-01-01"])
    sample.report["steps"][0]["covers"].remove("D7")
    sample.files["S02-01"]["tasks"][0]["steps"][0]["covers"] = ["D7"]
    sample.spec["sprints"][0]["sessions"][1]["tasks"][0]["outputs"].append({"path": "docs/index-notes.md", "action": "edit"})
    sample.report["outputs"].append({"path": "docs/index-notes.md", "adds_bytes": "1 lines"})
    late["outputs"].append({"path": "docs/index-notes.md", "action": "edit"})
    sample.files["S02-01"]["tasks"][0]["outputs"].append({"path": "docs/index-notes.md", "adds_bytes": "1 lines"})
    _spec, files = render_2(sample)
    (own,) = [rel for rel in files if rel.endswith("QZX-S02-01-Orchestration.md")]
    assert [row[1:3] for row in flags(files, own)] == [[USER, "QZX-S02-01-01"]]


@pytest.mark.parametrize(("path", "kind"), [("docs/orchard-guide.md", "decision"), ("docs/index-notes.md", "requirement")])
def test_an_item_without_an_earlier_output_or_of_another_kind_has_no_row(sample, path, kind):
    decide(sample, path, kind)
    _spec, files = render_2(sample)
    assert HEADING not in files[SECOND]


def test_each_source_session_has_one_heading(sample):
    add_sprint(sample)
    task = sample.files["S02-01"]["tasks"][0]
    for name, maker in (("late_rows", USER), ("rows_seen", MAKER)):
        sample.spec["facts"].append({"id": name, "kind": "handoff", "made_by": maker, "command": "wc -l < docs/orchard-guide.md", "counted": "number: Rows"})
        task["steps"][0]["text"] += f" Use {{fact:{name}}}."
    _spec, files = render_2(sample)
    (own,) = [rel for rel in files if rel.endswith("QZX-S02-01-Orchestration.md")]
    block = dict(pairs_of(files[own]))["flags"]
    assert [line.split(" — ")[0] for line in block if line.startswith("###")] == ["### From QZX-S01-01", "### From QZX-S01-02"]
    assert [line.split(" | ")[0] for line in block if re.match(r"\| \d", line)] == ["| 1", "| 2"]
    assert all(block[k + 1] == "" for k, line in enumerate(block) if line.startswith("###"))


def test_a_section_that_the_author_asks_for_stays_with_its_template(sample):
    def ask(core):
        core["sprints"][0]["sessions"][0]["optional_sections"] = [HEADING[3:]]

    _spec, files = render_2(sample, ask)
    assert "FILL: {source-session-id}" in files[ORCHESTRATION]


def test_a_meta_plan_prints_its_ids_without_the_mark(sample):
    hand_on(sample)
    decide(sample)
    make_meta(sample)
    _spec, files = render_2(sample)
    rel = next(rel for rel in files if rel.endswith("S01-02-Orchestration.md"))
    rows = flags(files, rel)
    assert [row[1:3] for row in rows] == [[f"{MAKER} step 1", USER], ["QZX-S01-01-02", USER]]


# ---- the items that the plan owes to others

def test_a_deferral_to_the_backlog_has_its_step_in_the_last_session_only(sample):
    owe(sample, "BB-0417: the print form")
    _spec, files = render_2(sample)
    assert owed(files, ORCHESTRATION) == []
    assert owed(files, SECOND) == [
        "- [ ] **Hand over Q1** — file the text below in BB-0417: the print form. The work starts when: exists docs/print-form.md",
        "  Text: The print waits. Reason: Its form is open."]


@pytest.mark.parametrize(("to", "outside"), [
    ("BLI-12", True), ("PressRoom", True), ("PRS-S02-01", True), ("S02", False), ("S01-02-01", False), ("QZX-S02", False), ("QZX", False), ("OrchardLedger, later", False)])
def test_a_part_of_this_plan_is_no_receiver_for_a_step(to, outside):
    assert rh._is_outside(to, {"plan_name": "OrchardLedger", "abbrev": "QZX"}) is outside


def test_the_other_half_of_a_meta_plan_is_another_plan():
    plan = {"plan_name": "OrchardLedger", "abbrev": "QZX", "meta": True}
    assert (rh._is_outside("QZX-META-S02", plan), rh._is_outside("QZX-S02", plan)) == (False, True)


# ---- version 1

def test_a_plan_of_version_1_has_no_row_and_no_step():
    spec = make_spec()
    env = type("Env", (), {"version": 1, "typed_plan": None, "spec": spec})
    assert rh.flag_rows(env) == [] and rh.owed_lines(env) == [] and rh.o_flags(["<!-- from: flags -->"], 0, env) is None
    files, _rec = sp.render_all(spec, TEMPLATES)
    assert not any(HEADING in text for text in files.values())


def test_the_new_session_of_an_old_plan_files_the_item(sample):
    """The last session of version 2 files it, because a session of version 1 stays as it is."""
    owe(sample, "BB-0417")
    spec = sample.merged()
    old = copy.deepcopy(spec["sprints"][0]["sessions"][1])
    spec["sprints"][0]["sessions"][1] = {**old, "number": 3, "spec_version": 1}
    first = spec["sprints"][0]["sessions"][0]
    env = type("Env", (), {"version": 2, "typed_plan": spec, "sprint": spec["sprints"][0], "session": first, "project_root": sample.root})
    assert rh.owed_lines(env)[0].startswith("- [ ] **Hand over Q1**")
