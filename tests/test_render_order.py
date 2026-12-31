"""Tests for scripts/render_order.py and scripts/render_writeback.py: the order that the fields give, the lines that show it, and the prerequisites."""

import copy
import json
import re
import subprocess
import sys

import pytest

sys.dont_write_bytecode = True

import dispatch_preflight as dp
import plan_fields as pf
import render_writeback as rw
import scaffold_plan as sp
from lint_verification_gates import _producer_entries
from scaffold_depends import dependency_set
from test_plan_fields import _read, _write
from test_render_rows import (
    INDEX,
    ORCHESTRATION,
    PARSE,
    PLAN,
    REPORT,
    SCRIPTS,
    SPRINT_PLAN,
    line_of,
    make_meta,
    pairs_of,
    render_2,
    rendered_1,
    sample,
    table_under,
)
from test_scaffold_plan import TEMPLATES, make_spec

__all__ = ["rendered_1", "sample"]
SECOND = "Sprint-01-LedgerCore/Session-02-WriteReport/QZX-S01-02-Orchestration.md"
LATE = "Sprint-02-Totals/Session-01-CountTotals/QZX-S02-01-01-Sonnet-CountTotals.md"
LATE_PLAN, LATE_ORCHESTRATION = "Sprint-02-Totals/QZX-S02-Sprint-Plan.md", "Sprint-02-Totals/Session-01-CountTotals/QZX-S02-01-Orchestration.md"


def _late_sprint(sample, *reads):
    """A second sprint with one task, which needs nothing of the first one except the files of `reads`."""
    planned = copy.deepcopy(sample.spec["sprints"][0]["sessions"][1]["tasks"][0])
    planned.update(number=1, name="CountTotals", title="Count the totals", outputs=[{"path": "docs/totals.md", "action": "create"}])
    sample.spec["sprints"].append({"number": 2, "name": "Totals", "purpose": "Count the totals", "sessions": [
        {"number": 1, "name": "CountTotals", "objective": "Count the totals", "tasks": [planned]}]})
    task = copy.deepcopy(sample.report)
    task["outputs"][0]["path"] = "docs/totals.md"
    task["steps"][0].update(text="Write the totals.", reads=[_read(path) for path in ("docs/orchard-guide.md", *reads)])
    task["steps"][0].pop("covers")
    task["criteria"][0]["checks"][0]["command"] = "grep -c '^## Rows' docs/totals.md"
    sample.files["S02-01"] = {"tasks": [task]}
    return planned, task


def _waits(text):
    """The lines below the Depends On line of a task file."""
    return [line for line in dict(pairs_of(text))["depends_on"][1:] if line]


def _sets(files, name, session_plan=SPRINT_PLAN):
    """The dependency set of a task on each of the three surfaces."""
    task_file = next(rel for rel in files if f"/{name}-" in rel)
    folder, number, session = task_file.rpartition("/")[0], int(name[-2:]), name[:-3]
    found = [dependency_set(line_of(files[task_file], "**Depends On:**").removeprefix("**Depends On:**"))]
    details = files[session_plan].split("## Session Details")[1]
    details = next(part for part in re.split(r"\n### ", details) if f"({session})" in part.split("\n")[0])
    for text in (files[f"{folder}/{session}-Orchestration.md"].split("## Session Task List")[1], details):
        rows = table_under(text, "| # | Task | Agent |")
        found.append(dependency_set(next(row[-1] for row in rows[1:] if int(row[0]) == number)))
    return found


# ---------------------------------------------------------------- the producers

def test_a_read_alone_puts_a_task_into_a_later_layer(sample):
    first, planned = sample.spec["sprints"][0]["sessions"][0]["tasks"]
    del planned["depends_on"]
    sample.index["steps"][0]["reads"].append(_read(first["outputs"][1]["path"]))
    _spec, files = render_2(sample)
    assert line_of(files[ORCHESTRATION], "**Declared layers:**") == "**Declared layers:** L1 = {1} · L2 = {2}"
    assert _sets(files, "QZX-S01-01-02") == [{("", 1)}] * 3
    assert _waits(files[INDEX]) == ["- 01 must be COMPLETE: this task uses docs/parse-notes.md"]


def test_a_task_without_a_producer_keeps_its_one_line(sample):
    _spec, files = render_2(sample)
    assert dict(pairs_of(files[PARSE]))["depends_on"] == ["**Depends On:** -"]


def test_a_producer_in_another_session_stands_on_each_surface(sample):
    _spec, files = render_2(sample)
    assert line_of(files[REPORT], "**Depends On:**") == "**Depends On:** cross-session: QZX-S01-01-01"
    assert _sets(files, "QZX-S01-02-01") == [{("cross-session", "QZX-S01-01-01")}] * 3
    assert _waits(files[REPORT]) == ["- QZX-S01-01-01 must be COMPLETE: this task uses docs/parse-notes.md"]


def test_a_producer_in_another_sprint_stands_on_each_surface(sample):
    _late_sprint(sample, "docs/parse-notes.md")
    _spec, files = render_2(sample)
    assert _sets(files, "QZX-S02-01-01", LATE_PLAN) == [{("cross-sprint", "QZX-S01-01-01")}] * 3
    assert _waits(files[LATE]) == ["- QZX-S01-01-01 must be COMPLETE: this task uses docs/parse-notes.md"]


def test_a_typed_dependency_that_no_field_shows_keeps_its_reason(sample):
    _spec, files = render_2(sample)
    assert _sets(files, "QZX-S01-01-02") == [{("", 1)}] * 3
    assert _waits(files[INDEX]) == ["- 01 must be COMPLETE: The parser must return rows"]


def test_a_typed_reason_stands_behind_the_cause_of_the_same_producer(sample):
    sample.index["steps"][0]["reads"].append(_read("docs/parse-notes.md"))
    sample.spec["sprints"][0]["sessions"][0]["tasks"][1]["depends_on"][0]["why"] = "The limit of {fact:row_size} holds.\nNo row is lost"
    _spec, files = render_2(sample)
    assert _waits(files[INDEX]) == [
        "- 01 must be COMPLETE: this task uses docs/parse-notes.md. The limit of {census:row_size} holds. No row is lost"]


@pytest.mark.parametrize(("name", "entries", "waits"), [
    ("S01", ["QZX-S01-01", "QZX-S01-02"], ["QZX-S01-01", "QZX-S01-02"]), ("QZX-S01-02", ["QZX-S01-02"], ["QZX-S01-02"]),
    ("S01-01-02", ["QZX-S01-01-02"], ["QZX-S01-01-02"])])
def test_a_typed_sprint_session_or_task_gives_its_reason_to_its_own_entries(sample, name, entries, waits):
    planned, _task = _late_sprint(sample, "docs/parse-notes.md")
    planned["depends_on"] = [{"task": name, "why": "The rows are final"}]
    _spec, files = render_2(sample)
    assert _sets(files, "QZX-S02-01-01", LATE_PLAN) == [{("cross-sprint", entry) for entry in [*entries, "QZX-S01-01-01"]}] * 3
    assert _waits(files[LATE]) == [*(f"- {entry} must be COMPLETE: The rows are final" for entry in waits),
                                   "- QZX-S01-01-01 must be COMPLETE: this task uses docs/parse-notes.md"]


def test_no_reader_of_the_header_takes_the_lines_for_a_second_part_of_the_value(sample):
    _spec, files = render_2(sample)
    for rel, entries in ((INDEX, ["01"]), (REPORT, ["cross-session: QZX-S01-01-01"])):
        assert _producer_entries(files[rel]) == (entries, False)
        assert not dp.runs_on(dp.header_field(files[rel], "Depends On")[1])


def test_the_surfaces_agree_for_the_check_that_compares_them(sample):
    _late_sprint(sample, "docs/parse-notes.md")
    _spec, files = render_2(sample)
    for rel, text in files.items():
        (sample.root / PLAN / rel).parent.mkdir(parents=True, exist_ok=True)
        (sample.root / PLAN / rel).write_text(text, encoding="utf-8")

    def found():
        run = subprocess.run([sys.executable, "-B", str(SCRIPTS / "lint_verification_gates.py"), "--no-execute", "--checks", "57,60",
                              str(sample.root / PLAN)], capture_output=True, text=True, encoding="utf-8", check=False)
        assert run.returncode in (0, 1, 2), run.stderr
        return [line for line in run.stdout.split("\n") if re.match(r"\[ERROR\] Check (?:57|60):", line)]
    assert found() == []
    (sample.root / PLAN / LATE).write_text(files[LATE].replace("cross-sprint: QZX-S01-01-01", "-"), encoding="utf-8")
    assert len(found()) == 2


def test_a_meta_plan_shows_the_producers_without_its_mark(sample):
    _late_sprint(sample, "docs/parse-notes.md")
    make_meta(sample)
    _spec, files = render_2(sample)
    assert _sets(files, "QZX-S01-02-01") == [{("cross-session", "QZX-S01-01-01")}] * 3
    assert _waits(files[LATE]) == ["- QZX-S01-01-01 must be COMPLETE: this task uses docs/parse-notes.md"]
    assert dict(pairs_of(files[LATE_PLAN]))["prerequisites"] == ["- QZX-S01-01 COMPLETE"]
    assert line_of(files[SECOND], "**Prerequisite:**") == "**Prerequisite:** QZX-S01-01 COMPLETE"


def test_a_plan_of_version_1_keeps_its_order_lines(rendered_1):
    files = sp.render_all(make_spec(), TEMPLATES, fields=make_spec())[0]
    assert files == rendered_1
    assert not any("must be COMPLETE:" in text for text in files.values())


# ---------------------------------------------------------------- a plan with sessions of both versions

def _mixed(sample, producer="S01-01"):
    """A plan of version 1 with one later session of version 2, whose task waits for `producer`."""
    late = {**sample.spec["sprints"][0]["sessions"][1], "number": 3, "spec_version": 2}
    late["tasks"][0]["depends_on"] = [{"task": producer, "why": "The rows are final"}]
    old = make_spec()
    old["sprints"][0]["sessions"].append(late)
    sample.spec, sample.files = old, {"S01-03": sample.files["S01-02"]}
    sample.files["S01-03"]["items"][0]["tasks"] = ["QZX-S01-03-01"]
    _write(sample.root, "src/orchard/ledger.py")
    (sample.root / "docs/parse-notes.md").write_text("## Row Format\n", encoding="utf-8")


@pytest.mark.parametrize(("producer", "session"), [("S01-01", "QZX-S01-01"), ("QZX-S01-02-01", "QZX-S01-02")])
def test_a_producer_in_an_old_session_stands_on_each_surface(sample, producer, session):
    _mixed(sample, producer)
    _spec, files = render_2(sample)
    name = producer if producer.startswith("QZX") else f"QZX-{producer}"
    assert _sets(files, "QZX-S01-03-01") == [{("cross-session", name)}] * 3
    folder = "Sprint-01-LedgerCore/Session-03-WriteReport"
    assert line_of(files[f"{folder}/QZX-S01-03-Orchestration.md"], "**Prerequisite:**") == f"**Prerequisite:** {session} COMPLETE"
    assert _waits(files[f"{folder}/QZX-S01-03-01-Sonnet-ReportRows.md"]) == [f"- {name} must be COMPLETE: The rows are final"]
    for rel, text in sp.render_all(make_spec(), TEMPLATES, project_root=sample.root)[0].items():
        if "/Session-0" in rel and "Session-03" not in rel:
            assert files[rel] == text, rel


def test_a_read_of_a_file_of_an_old_session_needs_no_typed_dependency(sample):
    _mixed(sample)
    sample.spec["sprints"][0]["sessions"][2]["tasks"][0]["depends_on"] = []
    sample.files["S01-03"]["tasks"][0]["steps"][0]["reads"] = [_read("src/orchard/parse.py")]
    _spec, files = render_2(sample)
    assert _sets(files, "QZX-S01-03-01") == [{("cross-session", "QZX-S01-01-01")}] * 3
    folder = "Sprint-01-LedgerCore/Session-03-WriteReport"
    assert line_of(files[f"{folder}/QZX-S01-03-Orchestration.md"], "**Prerequisite:**") == "**Prerequisite:** QZX-S01-01 COMPLETE"


def test_a_sprint_of_version_2_reads_the_dependencies_of_its_old_session(sample):
    _late_sprint(sample)
    spec, errors = sample.derived()
    assert errors == []
    core = pf.to_core(spec, sample.root)
    spec["sprints"][1]["sessions"][0]["spec_version"] = 1
    core["sprints"][1]["sessions"][0]["tasks"][0]["depends_on"] = ["cross-sprint: QZX-S01-02-01"]
    spec["sprints"][1]["sessions"][0]["tasks"][0] = {**core["sprints"][1]["sessions"][0]["tasks"][0]}
    files, _rec = sp.render_all(core, TEMPLATES, project_root=sample.root, fields=spec)
    assert dict(pairs_of(files[LATE_PLAN]))["prerequisites"] == ["- QZX-S01-02 COMPLETE"]


# ---------------------------------------------------------------- the prerequisites

def test_a_session_waits_for_the_session_whose_output_it_reads(sample):
    _late_sprint(sample)
    _spec, files = render_2(sample)
    assert [line_of(files[rel], "**Prerequisite:**") for rel in (ORCHESTRATION, SECOND, LATE_ORCHESTRATION)] == [
        "**Prerequisite:** None (first session)", "**Prerequisite:** QZX-S01-01 COMPLETE", "**Prerequisite:** None"]
    assert dict(pairs_of(files[SECOND]))["prerequisite"] == ["**Prerequisite:** QZX-S01-01 COMPLETE"]


def test_a_session_and_a_sprint_name_each_session_they_wait_for(sample):
    planned, _task = _late_sprint(sample)
    planned["depends_on"] = [{"task": "S01", "why": "The rows"}]
    _spec, files = render_2(sample)
    assert line_of(files[LATE_ORCHESTRATION], "**Prerequisite:**") == "**Prerequisite:** QZX-S01-01 COMPLETE, QZX-S01-02 COMPLETE"
    assert dict(pairs_of(files[LATE_PLAN]))["prerequisites"] == ["- QZX-S01-01 COMPLETE", "- QZX-S01-02 COMPLETE"]


def test_a_sprint_leaves_out_its_own_sessions(sample):
    _spec, files = render_2(sample)
    assert dict(pairs_of(files[SPRINT_PLAN]))["prerequisites"] == ["- None"]


def test_a_sprint_whose_only_prerequisite_is_a_program(sample):
    _late_sprint(sample)
    sample.files["S02-01"]["tasks"][0]["criteria"][0]["checks"][0]["tool"] = "GNU grep 3.8"
    _spec, files = render_2(sample)
    assert dict(pairs_of(files[LATE_PLAN]))["prerequisites"] == ["- GNU grep 3.8"]
    assert dict(pairs_of(files[SPRINT_PLAN]))["prerequisites"] == ["- None"]


def test_each_program_of_a_run_a_check_a_claim_and_a_cited_fact_stands_once(sample):
    _planned, task = _late_sprint(sample, "docs/parse-notes.md")
    sample.spec["facts"] += [{"id": "press", "kind": "value", "value": "7", "from": "assumption", "tool": "press 1.4"},
                             {"id": "unused", "kind": "value", "value": "8", "from": "assumption", "tool": "loom 2"}]
    task["steps"][0].update(text="Write {fact:press} totals.", runs=[{"command": "git --version", "tool": "Git  2.9"}])
    task["criteria"][0]["checks"][0]["tool"] = "git version 2.10"
    task["claims"] = [{"id": "K1", "kind": "state", "statement": "The rows are sorted", "command": "sort -c docs/index-notes.md", "tool": "sort from\nthe shell"}]
    spec, _errors = sample.derived()
    env = _sprint_env(spec, sample)
    assert _bullets(env) == ["- QZX-S01-01 COMPLETE", "- Git 2.9, 2.10", "- press 1.4", "- sort from the shell"]


def _sprint_env(spec, sample):
    from types import SimpleNamespace

    import render_rows as rr
    core = pf.to_core(spec, sample.root)
    return SimpleNamespace(version=2, spec=core, sprint=core["sprints"][1], typed_plan=spec, typed_sprint=spec["sprints"][1],
                           project_root=sample.root, rec=rr.Rec(), tmpl="sprint")


def _bullets(env):
    import render_order as ro
    lines = ["<!-- from: prerequisites -->", "- {Prerequisite 1}", "<!-- /from: prerequisites -->", "next"]
    new, count = ro.s_prerequisites(lines, 0, env)
    assert (new[0], new[-1], count) == (lines[0], lines[2], 3)
    return new[1:-1]


# ---------------------------------------------------------------- the write-back

ROW = "| ledger | value | 7 | plan | QZX-S01-01-01 | QZX-S01-02-01 |"
MASTER = f"# QZX\n\n## Contract Keys\n\n| Key | Kind | Value | Source | Defining Task | Consuming Tasks |\n|---|---|---|---|---|---|\n{ROW}\n"
FOLDER = "Sprint-01-LedgerCore/Session-02-WriteReport"


def _tree(*copies, late="-"):
    """A tree with two later sessions that a register row makes consumers, with the fields copy of each session of `copies`."""
    files = {"QZX-Master-Plan.md": MASTER.replace("QZX-S01-02-01", "QZX-S01-02-01, QZX-S01-03-01")}
    for number, value in ((1, "-"), (2, late), (3, "-")):
        folder = f"Sprint-01-LedgerCore/Session-{number:02d}-Rows"
        files[f"{folder}/QZX-S01-{number:02d}-01-Sonnet-Rows.md"] = f"# T\n\n**Task ID:** QZX-S01-{number:02d}-01\n**Depends On:** {value}\n\n## Objective\n"
        if number in copies:
            files[f"{folder}/QZX-S01-{number:02d}-Fields.json"] = json.dumps({"tasks": []})
    return files


def _depends(files):
    return [line_of(text, "**Depends On:**")[15:].strip() for rel, text in sorted(files.items()) if rel.endswith("Rows.md")]


def test_the_write_back_fills_the_task_files_of_a_plan_without_copies():
    out, _notes, findings = rw.sprint_writeback(_tree(), "QZX")
    assert findings == [] and _depends(out) == ["-", "cross-session: QZX-S01-01-01", "cross-session: QZX-S01-01-01"]


def test_the_write_back_leaves_a_plan_with_a_copy_in_each_session_alone():
    files = _tree(1, 2, 3)
    assert rw.sprint_writeback(files, "QZX") == (files, [], [])


@pytest.mark.parametrize(("copies", "changed"), [((), 2), ((1, 2, 3), 0)])
def test_the_command_over_a_folder_knows_the_sessions_with_a_copy(tmp_path, capsys, copies, changed):
    files = _tree(*copies)
    for rel, text in files.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text, encoding="utf-8", newline="\n")
    assert sp.main(["writeback", "--dir", str(tmp_path)]) == 0
    assert f"writeback changed={changed} " in capsys.readouterr().out


@pytest.mark.parametrize("windows", [False, True])
def test_the_write_back_keeps_its_result_only_for_the_old_sessions(windows):
    files = _tree(1, 2, late="QZX-S01-01-01")  # this form of an entry is a finding in a session of version 1
    assert len(rw.sprint_writeback(_tree(1, late="QZX-S01-01-01"), "QZX")[2]) == 1
    if windows:
        files = {rel.replace("/", "\\"): text for rel, text in files.items()}
    out, notes, findings = rw.sprint_writeback(files, "QZX")
    assert (notes, findings, set(out)) == ([], [], set(files))
    assert _depends(out)[:2] == ["-", "QZX-S01-01-01"]
    if not windows:
        assert _depends(out)[2] == "cross-session: QZX-S01-01-01"


def test_one_rule_names_the_files_of_the_old_sessions():
    assert set(_tree()) - set(rw.old_part(_tree(2))) == {rel for rel in _tree() if "/Session-02-" in rel}


def test_a_copy_in_a_folder_of_outputs_makes_no_session_new():
    files = {**_tree(), "Sprint-01-LedgerCore/Session-02-Rows/Outputs/QZX-S01-02-Fields.json": "{}"}
    assert _depends(rw.sprint_writeback(files, "QZX")[0])[1] == "cross-session: QZX-S01-01-01"


def test_the_rendered_plan_needs_no_write_back(sample):
    _late_sprint(sample, "docs/parse-notes.md")
    sample.spec["facts"].append({"id": "loader", "kind": "name", "value": "load_cfg", "from": "handoff: QZX-S01-01-01", "made_by": "QZX-S01-01-01 step 1"})
    sample.report["steps"][0]["text"] = "Write {fact:loader} and {fact:row_limit}."

    def ask(core):
        for plan in (core, *core["sprints"]):
            plan["optional_sections"] = ["Contract Keys"]
    _spec, files = render_2(sample, ask)
    written, _notes, findings = rw.sprint_writeback(files, "QZX")
    assert findings == []
    for rel in (INDEX, REPORT, LATE, SECOND, LATE_ORCHESTRATION):
        assert written[rel] == files[rel], rel


@pytest.mark.parametrize("first", ["render_order", "render_writeback"])
def test_each_module_starts_an_import_alone(first):
    done = subprocess.run([sys.executable, "-B", "-c", f"import sys; sys.path.insert(0, {str(SCRIPTS)!r}); import {first}"], capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
