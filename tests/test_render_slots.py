"""Tests for scripts/render_slots.py: the places of a Recovery file that the run fills."""

import re
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
SCRIPTS = Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import dispatch_preflight as dp
import render_slots as rs
import scaffold_plan as sp
from markdown_parser import split_row_cells
from test_plan_fields import Sample, vendored
from test_render_claims import CENSUS, CONSUMES, add_sprint, claim, fact
from test_render_rows import (
    ORCHESTRATION,
    PARSE,
    make_meta,
    pairs_of,
    render_2,
    table_under,
)
from test_render_tables import _gate, _with_gates
from test_scaffold_plan import TEMPLATES, make_spec

RECOVERY = ORCHESTRATION.replace("Orchestration", "Recovery")
RECOVERY_2 = "Sprint-02-LedgerPrint/Session-01-Close/QZX-S02-01-Recovery.md"
STEPS, PIN = "| Step | Task |", "| Repository | Session commit |"
OWN_BASE = "- `QZX_S01_BASE` = (the repository of this plan; pending)"
__all__ = ["vendored"]  # a fixture


@pytest.fixture
def sample(tmp_path):
    return Sample(tmp_path)


def pair(files, name, rel=RECOVERY):
    return dict(pairs_of(files[rel]))[name]


def check_of(task, number=1):
    return task["criteria"][number - 1]["checks"][0]


# ---- the steps

def test_a_task_of_the_main_session_has_a_row_for_each_step(sample):
    sample.spec["sprints"][0]["sessions"][0]["tasks"][0]["runs_in"] = "main session, because step 2 asks the user"
    files = render_2(sample)[1]
    rows = table_under(files[RECOVERY], STEPS)[1:]
    assert [row[:4] for row in rows] == [
        ["1", "ParseRows", "Sonnet", "PENDING"], ["1, step 1", "ParseRows", "main session", "PENDING"],
        ["1, step 2", "ParseRows", "main session", "PENDING"], ["2", "IndexRows", "Opus", "PENDING"]]
    done = files[RECOVERY].replace("| 1 | ParseRows | Sonnet | PENDING", "| 1 | ParseRows | Sonnet | COMPLETE")
    assert dp.step_statuses(done) == {(1, ""): "COMPLETE", (2, ""): "PENDING"}


def test_a_session_without_such_a_task_keeps_one_row_for_each_task(sample):
    assert [row[0] for row in table_under(render_2(sample)[1][RECOVERY], STEPS)[1:]] == ["1", "2"]


# ---- the base commits

def test_the_base_of_the_session_has_a_slot(sample):
    assert pair(render_2(sample)[1], "base") == [OWN_BASE]


def test_each_typed_base_has_one_slot(sample):
    sample.spec["facts"].append({"id": "old", "kind": "value", "value": "a1b2c3d", "from": "assumption"})
    check_of(sample.task, 1)["base"] = "{fact:old}"
    check_of(sample.task, 2)["base"] = "copy in step 1"
    check_of(sample.index)["base"] = " {fact:old} "
    assert pair(render_2(sample)[1], "base")[1:] == [
        "- `BASE` `fact:old` = (checks QZX-S01-01-01 C1.1, QZX-S01-01-02 C1.1; pending)",
        "- `BASE` `QZX-S01-01-01 copy in step 1` = (check QZX-S01-01-01 C2.1; pending)"]
    check_of(sample.task, 1)["base"] = "a1b2c3d"
    check_of(sample.task, 2)["base"] = check_of(sample.index)["base"] = "base"
    assert pair(render_2(sample)[1], "base")[1:] == ["- `BASE` `a1b2c3d` = (check QZX-S01-01-01 C1.1; pending)"]


def test_a_second_repository_has_a_slot_and_a_commit_row(vendored):
    files = render_2(vendored)[1]
    assert pair(files, "base") == [OWN_BASE, "- `QZX_S01_BASE` = (`vendor/press`; pending)"]
    assert table_under(files[RECOVERY], PIN)[1:] == [["the repository of this plan", "-", "not pushed", "-"], ["`vendor/press`", "-", "not pushed", "-"]]


def test_a_repository_that_a_check_compares_has_a_base_and_no_commit_row(vendored):
    outs = vendored.spec["sprints"][0]["sessions"][0]["tasks"][0]["outputs"], vendored.task["outputs"]
    for rows in outs:
        rows[1]["path"] = "docs/parse-notes.md"
    check_of(vendored.task, 2).update(command="git diff --stat {base} -- docs/press.md", folder="vendor/press")
    files = render_2(vendored)[1]
    assert pair(files, "base") == [OWN_BASE, "- `QZX_S01_BASE` = (`vendor/press`; pending)"]
    assert len(table_under(files[RECOVERY], PIN)) == 2


def test_a_file_outside_each_repository_has_no_commit_row(sample):
    sample.spec["sprints"][0]["sessions"][0]["tasks"][0]["outputs"].append({"path": "../notes/press.md", "action": "create"})
    sample.spec["sprints"][0]["sessions"][0]["tasks"][0]["outputs"].append({"path": "./Outputs/", "action": "create"})
    assert [row[0] for row in table_under(render_2(sample)[1][RECOVERY], PIN)[1:]] == ["the repository of this plan"]


def test_the_lines_of_a_reload_stand_behind_the_base_slots(sample, monkeypatch):
    monkeypatch.setattr(rs, "reload_slots", lambda env: ["- reload"])
    assert pair(render_2(sample)[1], "base") == [OWN_BASE, "- reload"]


# ---- the values that move

def _with_values(sample):
    """A moving value of the second sprint beside one that the first sprint makes."""
    late = add_sprint(sample, "Write {fact:rows} rows of {fact:files} files.")
    sample.spec["facts"] += [fact("rows", made_by="QZX-S01-01-01 step 1", on_drift="halt because the count decides"),
                             fact("files", value=40, on_drift="substitute because files come and go")]
    late["claims"] = [claim(value=7, on_drift="substitute because files come and go")]
    late["steps"][0]["text"] += " There are {claim:K1} files."
    return late


def test_each_moving_value_has_one_slot_with_the_id_of_its_table(sample):
    _with_values(sample)
    files = render_2(sample)[1]
    assert pair(files, "census", RECOVERY_2) == ["- CENSUS `files` = (scaffold 40; pending)",
                                                 "- CENSUS `K1` = (scaffold 7; row `S02-01-01 K1`; pending)"]
    assert pair(files, "consumes", RECOVERY_2) == ["- CONSUMES `rows` = (producer QZX-S01-01-01 step 1; pending)"]
    census = [row[0] for row in table_under(files[RECOVERY_2.replace("Recovery", "Orchestration")], CENSUS)[1:]]
    assert {"`files`", "`S02-01-01 K1`"} <= set(census)
    assert [row[0] for row in table_under(files["Sprint-02-LedgerPrint/QZX-S02-Sprint-Plan.md"], CONSUMES)[1:]] == ["`rows`"]
    assert pair(files, "consumes") == []


def test_the_preflight_finds_each_slot_and_takes_no_value_until_the_run_fills_it(sample):
    _with_values(sample)
    files = render_2(sample)[1]
    text = files[RECOVERY_2]
    names = [found[2] for line in text.split("\n") if (found := dp._CENSUS_LINE_RE.match(line))]
    assert names == ["files", "K1", "rows"]
    task = next(text for rel, text in files.items() if rel.endswith("QZX-S02-01-01-Sonnet-ReportRows.md"))
    assert set(dp._census_names(task)) >= set(names)
    assert not any(dp._recovery_values(text).values())
    filled = text.replace("`files` = (", "`files` = 41 (").replace("`rows` = (", "`rows` = 12 (")
    assert {name: found for name, found in dp._recovery_values(filled).items() if found} == {"files": ["41"], "rows": ["12"]}


def test_a_session_without_a_moving_value_has_two_empty_pairs(sample):
    files = render_2(sample)[1]
    assert pair(files, "consumes") == [] and all(line.startswith("- CENSUS `") for line in pair(files, "census"))


# ---- the gates, and the other plans

def test_a_gate_has_a_row_with_a_place_for_its_caps(sample):
    _with_gates(sample, _gate(), _gate("G2", "session end"))
    head, *rows = table_under(render_2(sample)[1][RECOVERY], "| Gate | Status |")
    assert head[-1] == "Approved Caps" and [(row[0], row[1], row[-1]) for row in rows] == [("G1", "OPEN", "-"), ("G2", "OPEN", "-")]


def test_a_meta_plan_names_its_tasks_as_their_files_do(sample):
    _with_values(sample)
    check_of(sample.task, 2)["base"] = "copy in step 1"
    make_meta(sample)
    files = render_2(sample)[1]
    slots = [line for rel in (RECOVERY, RECOVERY_2) for name in ("base", "census", "consumes") for line in pair(files, name, rel)]
    assert not [line for line in slots if "-META-" in line]
    assert "- CONSUMES `rows` = (producer QZX-S01-01-01 step 1; pending)" in slots
    assert "- `BASE` `QZX-S01-01-01 copy in step 1` = (check QZX-S01-01-01 C2.1; pending)" in slots


def test_a_cell_with_a_pipe_keeps_its_slot_whole(sample):
    late = _with_values(sample)
    late["claims"][0]["value"] = "a | b"
    assert "- CENSUS `K1` = (scaffold a | b; row `S02-01-01 K1`; pending)" in pair(render_2(sample)[1], "census", RECOVERY_2)


def test_version_1_has_no_slot():
    files = sp.render_all(make_spec(), TEMPLATES)[0]
    text = files[RECOVERY]
    assert "; pending)" not in text and re.search(r"^\| the repository of this plan \| - \| not pushed \| - \|$", text, re.MULTILINE)
    assert [split_row_cells(line)[0] for line in text.split("\n") if re.match(r"\| \d+ \|", line)][:2] == ["1", "2"]
    assert PARSE in files
