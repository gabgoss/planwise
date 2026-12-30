"""Tests for scripts/render_totals.py: the one function that adds up a table, and the lines that it writes into a plan of version 2."""

import re
import sys
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.dont_write_bytecode = True
SCRIPTS = Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import render_totals as rt
import render_writeback as rw
import scaffold_plan as sp
from estimate_reconcile import _figure_after
from test_plan_fields import Sample
from test_render_rows import (
    MASTER,
    ORCHESTRATION,
    PLAN,
    SPRINT_PLAN,
    line_of,
    pairs_of,
    render_2,
    table_under,
)
from test_scaffold_plan import TEMPLATES, make_spec

SECOND = "Sprint-01-LedgerCore/Session-02-WriteReport/QZX-S01-02-Orchestration.md"
TASK_1, TASK_2 = "QZX-S01-01-01", "QZX-S01-01-02"


@pytest.fixture
def sample(tmp_path):
    return Sample(tmp_path)


def priced(*figures, mode="DELEGATED", **more):
    """A change of the plain spec: the estimates of the tasks of the first session, and its mode."""
    def change(core):
        session = core["sprints"][0]["sessions"][0]
        session["mode"] = mode
        for task, figure in zip(session["tasks"], figures, strict=True):
            task.update(estimate_k=figure, **more)
    return change


# ---- the function

@pytest.mark.parametrize(("figures", "shown"), [((1.1, 2.2), "3.3"), ((5, 7), "12"), ((5, 0.5), "5.5"), ((), "0")])
def test_the_total_of_a_session_shows_no_rounding_error(figures, shown):
    session = {"tasks": [{"estimate_k": figure} for figure in figures]}
    assert str(sp.session_total(session)) == str(sp.sprint_total({"sessions": [session]})) == shown


def test_the_total_of_eleven_rows_reads_eleven():
    rows = [{"class": "create"}] * 9 + [{"class": "edit"}] * 2
    assert rt.total_line(rows, "deliverables") == "**Total: 11 deliverables**"
    assert rt.total_line(rows, "deliverables", by=lambda row: row["class"]) == "**Total: 11 deliverables** (9 create, 2 edit)"


def test_a_figure_with_a_fraction_keeps_it():
    rows = [0.1, 0.2, 40]
    assert rt.total_line(rows, "tokens", label="Total Estimated", value=lambda k: k, unit="K") == "**Total Estimated:** ~40.3K tokens"
    assert rt.total_line([40], "tokens", label="T", value=lambda k: k, unit="K") == "**T:** ~40K tokens"


@pytest.mark.parametrize("odd", [float("nan"), float("inf")])
def test_a_figure_that_is_no_number_ends_in_no_traceback(odd):
    assert "over 2 windows" in rt.total_line([odd, 1], "tokens", label="T", value=lambda k: k, unit="K", windows=[("a", odd), ("b", 1)])


def test_one_window_is_not_told():
    assert rt.total_line([1], "tokens", label="T", value=lambda k: k, unit="K", windows=[("a", 1)]) == "**T:** ~1K tokens"


# ---- the tokens and the windows of a session

def test_a_session_total_names_its_windows_and_the_largest_one(sample):
    _spec, files = render_2(sample, priced(40, 55))
    line = line_of(files[ORCHESTRATION], "**Total Estimated:**")
    assert line == f"**Total Estimated:** ~95K tokens over 2 windows, the largest ~55K ({TASK_2}) <!-- REQUIRED -->"
    assert _figure_after(line) == 95000
    plan = files[SPRINT_PLAN]
    assert table_under(plan, "| Session | ID |")[1][4] == "~95K"
    assert f"- QZX-S01-01: 2 windows, the largest ~55K ({TASK_2})" in dict(pairs_of(plan))["sessions"]
    head = line_of(plan, "**Estimated Tokens:**")
    assert head == f"**Estimated Tokens:** ~95K total across all sessions over 3 windows, the largest ~55K ({TASK_2})"


def test_a_direct_session_is_one_window(sample):
    _spec, files = render_2(sample, priced(40, 55, mode="DIRECT"))
    assert line_of(files[ORCHESTRATION], "**Total Estimated:**") == "**Total Estimated:** ~95K tokens <!-- REQUIRED -->"
    assert not any(line.startswith("- QZX-S01-01") for line in dict(pairs_of(files[SPRINT_PLAN]))["sessions"])
    assert "over 2 windows, the largest ~95K (main session of QZX-S01-01)" in line_of(files[SPRINT_PLAN], "**Estimated Tokens:**")


def test_each_dispatch_of_a_task_is_a_window(sample):
    sample.task["stops"] = [{"after_step": 1, "leaves": "The parser"}]
    _spec, files = render_2(sample, priced(90, 40))
    assert f"~130K tokens over 3 windows, the largest ~45K ({TASK_1}, the mean of its 2 dispatches)" in line_of(files[ORCHESTRATION], "**Total Estimated:**")


def test_the_tasks_of_the_main_session_share_one_window(sample):
    _spec, files = render_2(sample, priced(40, 55, runs_in="main session, because it asks"))
    assert line_of(files[ORCHESTRATION], "**Total Estimated:**") == "**Total Estimated:** ~95K tokens <!-- REQUIRED -->"


def test_the_total_of_the_sessions_counts_each_sprint(sample):
    _spec, files = render_2(sample)
    assert line_of(files[MASTER], "**Total Sessions:**") == "**Total Sessions:** 2 <!-- REQUIRED -->"
    assert table_under(files[MASTER], "| Sprint | Name |")[1][3] == "2"


# ---- the windows behind the write-back

def written(sample, *subtotals, change=None, only=None):
    """(the files of the plan behind the write-back of the measured figures, its report). Each task takes its working tokens in thousands."""
    import token_saver_writeback as tsw
    plan, paths = sample.root / PLAN, []
    for rel, text in render_2(sample, change)[1].items():
        (plan / rel).parent.mkdir(parents=True, exist_ok=True)
        if re.search(r"-S01-\d\d-\d\d-", rel):
            text = re.sub(r"~[\d.]+K \(working: [^)]*\)", f"~{subtotals[len(paths)]}K (working)", text)
            paths.append(plan / rel)
        (plan / rel).write_text(text, encoding="utf-8", newline="\n")
    report = tsw.write_estimates([path for path in paths if only is None or only in path.name], plan, sample.root)
    return {path.relative_to(plan).as_posix(): path.read_text(encoding="utf-8") for path in plan.rglob("*.md")}, report


def size_of(files, name):
    return re.search(r"^\*\*Estimated Tokens:\*\* (~[\d.]+K)", next(text for rel, text in files.items() if f"/{name}-" in rel), re.MULTILINE)[1]


def both_delegated(core):
    for session in core["sprints"][0]["sessions"]:
        session["mode"] = "DELEGATED"


def test_the_write_back_moves_the_largest_window(sample):
    files, report = written(sample, 6, 20, 9, change=both_delegated)
    assert report["unreadable"] == [], report["unreadable"]
    size, told = size_of(files, TASK_2), re.compile(r"windows?, the largest ~0K")
    assert size != "~0K" and not told.search("\n".join(files.values()))
    assert f" over 2 windows, the largest {size} ({TASK_2})" in line_of(files[ORCHESTRATION], "**Total Estimated:**")
    assert f" over 3 windows, the largest {size} ({TASK_2})" in line_of(files[SPRINT_PLAN], "**Estimated Tokens:**")
    assert f"- QZX-S01-01: 2 windows, the largest {size} ({TASK_2})" in files[SPRINT_PLAN].split("\n")
    # A second run changes nothing.
    import token_saver_writeback as tsw
    plan = sample.root / PLAN
    assert tsw.write_estimates(sorted(plan.glob("*/*/QZX-S01-0?-0?-*.md")), plan, sample.root)["written"] == []


def test_the_write_back_counts_the_dispatches_and_the_main_session(sample):
    sample.task["stops"] = [{"after_step": 1, "leaves": "The parser"}]

    def change(core):
        both_delegated(core)
        core["sprints"][0]["sessions"][0]["tasks"][1]["runs_in"] = "main session, because it asks"

    files, _report = written(sample, 90, 2, 3, change=change)
    half = Decimal(size_of(files, TASK_1)[1:-1]) / 2
    told = f"the largest ~{rt._figure(half.quantize(Decimal('0.1')))}K ({TASK_1}, the mean of its 2 dispatches)"
    assert f"over 3 windows, {told}" in line_of(files[ORCHESTRATION], "**Total Estimated:**")
    assert f"over 4 windows, {told}" in line_of(files[SPRINT_PLAN], "**Estimated Tokens:**")
    files, _report = written(sample, 2, 90, 3, change=change)
    assert f"the largest {size_of(files, TASK_2)} (main session of QZX-S01-01)" in line_of(files[SPRINT_PLAN], "**Estimated Tokens:**")


def test_the_write_back_of_one_session_reads_the_others_from_the_disk(sample):
    files, _report = written(sample, 6, 20, 90, change=both_delegated)
    whole = line_of(files[SPRINT_PLAN], "**Estimated Tokens:**")
    import token_saver_writeback as tsw
    plan = sample.root / PLAN
    task = next(plan.glob(f"*/*/{TASK_1}-*.md"))
    task.write_text(re.sub(r"(?m)^(\*\*Estimated Tokens:\*\*) ~[\d.]+K", r"\1 ~1K", task.read_text(encoding="utf-8")), encoding="utf-8", newline="\n")
    tsw.write_estimates([task], plan, sample.root)
    assert "(QZX-S01-02-01)" in whole and line_of((plan / SPRINT_PLAN).read_text(encoding="utf-8"), "**Estimated Tokens:**") == whole


def test_a_line_without_windows_gets_none(sample):
    files, _report = written(sample, 6, 20, 9, change=lambda core: core["sprints"][0]["sessions"][0].update(mode="DIRECT"))
    assert "window" not in line_of(files[ORCHESTRATION], "**Total Estimated:**")


# ---- the counted tables

def test_the_deliverables_count_their_rows_by_class(sample):
    sample.spec["items"].append({"id": "P1", "kind": "deliverable", "statement": "A report", "tasks": ["QZX-S01-02-01"]})
    _spec, files = render_2(sample)
    rows = table_under(files[SPRINT_PLAN], "| # | Deliverable |")[1:]
    assert len(rows) == 6
    assert "**Total: 6 deliverables** (1 create, 5 working file)" in dict(pairs_of(files[SPRINT_PLAN]))["deliverables"]
    text = files[SPRINT_PLAN].split("\n")
    notes, findings = [], []
    written = rw._writeback_total(text, "S01", notes, findings)
    assert [line for line in written if "Total: " in line] == [line for line in text if "Total: " in line]
    assert (notes, findings) == ([], [])


@pytest.mark.parametrize(("rel", "pair", "total"), [
    (MASTER, "decisions", "**Total: 1 decision**"), (MASTER, "items", "**Total: 3 items** (1 rule, 1 flag, 1 requirement)"),
    (SPRINT_PLAN, "write_set", "**Total: 3 writes** (2 create, 1 edit)")])
def test_a_generated_table_has_its_total_behind_the_rows(sample, rel, pair, total):
    _spec, files = render_2(sample)
    lines = dict(pairs_of(files[rel]))[pair]
    assert any(line.startswith(total) for line in lines[-1:]), lines
    assert lines[-2] == "" and lines[-3].startswith("|")


def test_the_measured_inputs_count_their_files(sample):
    sample.spec["optional_sections"] = ["Execution Inputs"]
    sample.spec["sprints"][0]["sources"] = [{"number": n, "path": f"docs/part-{n}.md", "use": "primary"} for n in (1, 2)]
    _spec, files = render_2(sample)
    pairs = dict(pairs_of(files[MASTER]))
    assert (pairs["input_lines"][-1], pairs["part_lines"][-1]) == ("**Total: 1 file**", "**Total: 2 files**")


def test_a_table_without_a_row_has_no_total():
    pair = ["<!-- from: facts -->", "| Key | Kind |", "|---|---|", "<!-- /from: facts -->"]
    row = ["<!-- from: facts -->", "| Key | Kind |", "|---|---|", "| a | b |", "Text", "<!-- /from: facts -->"]
    for lines, total in ((pair, []), (row, ["", "**Total: 1 literal** (1 b)"])):
        out, count = rt.with_total(lambda lines, i, env: (list(lines), len(lines)), "literals", "Kind")(lines, 0, SimpleNamespace(version=2))
        assert (out, count) == ([*lines[:-1], *total, lines[-1]], len(lines))


def test_the_closing_files_join_no_total(sample, monkeypatch):
    import scaffold_render as sr
    monkeypatch.setattr(sr, "closing_rows", lambda env, header: ["| " + " | ".join(["x"] * len(header)) + " |"])
    _spec, files = render_2(sample)
    assert dict(pairs_of(files[SPRINT_PLAN]))["write_set"][-1] == (
        "**Total: 3 writes** (2 create, 1 edit). The files that closing a session changes join no total.")


def test_a_sprint_that_writes_only_outputs_has_no_total_of_writes(sample, monkeypatch):
    import scaffold_render as sr
    monkeypatch.setattr(sr, "closing_rows", lambda env, header: [])
    for task, own in zip(sample.spec["sprints"][0]["sessions"][0]["tasks"], (sample.task, sample.index), strict=True):
        for k, (out, more) in enumerate(zip(task["outputs"], own["outputs"], strict=True)):
            out["path"] = more["path"] = f"Outputs/{task['number']}-{k}.md"
    spec, _errors = sample.derived()
    import plan_fields as pf
    files, _rec = sp.render_all(pf.to_core(spec, sample.root), TEMPLATES, project_root=sample.root, fields=spec)
    inner = dict(pairs_of(files[SPRINT_PLAN]))["write_set"]
    assert inner[-1].startswith("| none |")


def test_a_plan_of_version_1_keeps_its_totals():
    files, _rec = sp.render_all(make_spec(), TEMPLATES)
    text = "\n".join(files.values())
    assert " windows, the largest" not in text
    assert "{writeback:deliverables_total}" in text
    assert re.search(r"^\*\*Total Estimated:\*\* ~\d+K tokens <!-- REQUIRED -->$", text, re.MULTILINE)
