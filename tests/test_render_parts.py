"""Tests for scripts/render_parts.py: the parts of each output with their writer and readers, and the deliverables of a sprint."""

import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
SCRIPTS = Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import plan_fields as pf
import scaffold_plan as sp
from test_plan_fields import Sample
from test_render_rows import (
    INDEX,
    PARSE,
    PLAN,
    REPORT,
    SPRINT_PLAN,
    make_meta,
    pairs_of,
    table_under,
)
from test_scaffold_plan import TEMPLATES, make_spec

PARTS, DELIVERABLES = "| Output | Part | Kind |", "| # | Deliverable |"
TASK_1, TASK_2, TASK_3 = "QZX-S01-01-01", "QZX-S01-01-02", "QZX-S01-02-01"
NOTES = "docs/parse-notes.md"


@pytest.fixture
def sample(tmp_path):
    return Sample(tmp_path)


def render_2(sample):
    """(None, the files of the sample). `derive` reports a changed part that a check still searches, and no handler reads its errors."""
    spec, _errors = sample.derived()
    files, _rec = sp.render_all(pf.to_core(spec, sample.root), TEMPLATES, project_root=sample.root, plan_dir=sample.root / PLAN, fields=spec)
    return spec, files


def parts(files, rel=PARSE):
    return table_under(files[rel], PARTS)[1:]


def taken(files, rel):
    """The lines below the table that name the parts of other tasks."""
    return [line for line in dict(pairs_of(files[rel]))["parts"] if line.startswith("- ")]


def hold(sample, *rows):
    """The parts of the notes that the first task writes."""
    sample.task["outputs"][1]["holds"] = [{"from": "step 1", "criterion": "C2", **row} for row in rows]


def reads(sample, path=NOTES, **more):
    sample.report["steps"][0]["reads"] = [{"path": path, "for": "The format", **more}]


# ---- the parts of each output

def test_the_writer_and_the_reader_of_a_column_show_one_name(sample):
    hold(sample, {"name": "Route", "kind": "column"}, {"name": "Route Count", "kind": "column"}, {"name": "Weight", "kind": "column"})
    reads(sample, part="Route")
    _spec, files = render_2(sample)
    rows = [row for row in parts(files) if row[0] == f"`{NOTES}`"]
    assert rows == [[f"`{NOTES}`", "`Route`", "column", "step 1", "C2", TASK_3], [f"`{NOTES}`", "`Route Count`", "column", "step 1", "C2", "-"],
                    [f"`{NOTES}`", "`Weight`", "column", "step 1", "C2", "-"]]
    assert taken(files, REPORT) == [f"- `{NOTES}`: `Route` (column) of {TASK_1}"]
    reads(sample, part="Route Count")  # the longer name wins over the one inside it
    _spec, files = render_2(sample)
    assert [row[5] for row in parts(files) if row[0] == f"`{NOTES}`"] == ["-", TASK_3, "-"]


def test_the_changes_of_a_code_file_are_its_parts(sample):
    reads(sample, "src/orchard/parse.py", part="parse_rows")
    _spec, files = render_2(sample)
    assert parts(files)[0] == ["`src/orchard/parse.py`", "`parse_rows(text)`", "add", "step 1", "C1", TASK_3]
    assert parts(files)[1] == [f"`{NOTES}`", "`## Row Format`", "heading", "step 1", "C2", "-"]


def test_a_status_part_shows_its_words_in_the_producer_and_in_the_reader(sample):
    sample.spec["facts"].append({"id": "routes", "kind": "words", "from": "assumption",
                                 "outcomes": [{"value": "KEEP: exit 0", "then": "go on"}, {"value": "DROP | LATE", "then": "stop"}]})
    hold(sample, {"name": "Route", "kind": "status"}, {"name": "Weight", "kind": "column"})
    sample.task["verdicts"] = [{"name": "Route", "words": "routes", "evidence": ["Weight"], "recompute": "read it"}]
    reads(sample)  # a read without a part takes the whole file
    _spec, files = render_2(sample)
    assert parts(files)[1][2].replace("\\", "") == "status, one of `KEEP` or `DROP | LATE`"
    assert parts(files)[2][2] == "column"
    assert taken(files, REPORT) == [f"- `{NOTES}`: `Route` (status, one of `KEEP` or `DROP | LATE`) of {TASK_1}", f"- `{NOTES}`: `Weight` (column) of {TASK_1}"]


def test_two_status_parts_with_other_names_than_their_verdicts_keep_the_order(sample):
    for name, words in (("first", ("A", "B")), ("second", ("C", "D"))):
        sample.spec["facts"].append({"id": name, "kind": "words", "from": "assumption", "outcomes": [{"value": word, "then": "go on"} for word in words]})
    hold(sample, {"name": "Route", "kind": "status"}, {"name": "State", "kind": "status"})
    sample.task["verdicts"] = [{"name": "one", "words": "{fact:first}"}, {"name": "two", "words": "second"}]
    _spec, files = render_2(sample)
    assert [row[2] for row in parts(files)[1:]] == ["status, one of `A` or `B`", "status, one of `C` or `D`"]


def test_an_output_without_a_part_and_the_only_criterion(sample):
    sample.index["outputs"][0].pop("holds")
    sample.index["changes"] = []
    _spec, files = render_2(sample)
    assert parts(files, INDEX) == [["`docs/index-notes.md`", "the whole file", "edit", "-", "C1", "-"]]
    sample.index["outputs"][0]["made_by"] = "python tools/a.py | tee x"
    _spec, files = render_2(sample)
    assert parts(files, INDEX)[0][3].replace("\\", "") == "`python tools/a.py | tee x`"


def test_a_task_that_runs_before_the_writer_reads_no_new_part(sample):
    sample.index["steps"][0]["reads"] = [{"path": NOTES, "for": "The format"}]
    sample.index["outputs"][0]["path"] = sample.spec["sprints"][0]["sessions"][0]["tasks"][1]["outputs"][0]["path"]
    _spec, files = render_2(sample)
    assert parts(files)[1][5] == f"{TASK_2}, {TASK_3}"
    assert taken(files, PARSE) == []
    # The first task reads the file that the second one, which waits for it, changes later.
    sample.task["steps"][0]["reads"].append({"path": "docs/index-notes.md", "for": "The old keys"})
    _spec, files = render_2(sample)
    assert {row[5] for row in parts(files, INDEX)} == {"-"}


def test_a_report_of_another_session_is_another_file(sample):
    first = sample.spec["sprints"][0]["sessions"][0]["tasks"][0]["outputs"]
    first[1]["path"] = sample.task["outputs"][1]["path"] = "Outputs/rows.md"
    reads(sample, "Outputs/rows.md")
    _spec, files = render_2(sample)
    assert parts(files)[1][5] == "-"
    reads(sample, "planwise/Plans/OrchardLedger/Sprint-01-LedgerCore/Session-01-ReadPath/Outputs/rows.md")
    _spec, files = render_2(sample)
    assert parts(files)[1][5] == TASK_3


@pytest.mark.parametrize("wrong", [None, 7, "text", ["text"], [{}], [{"name": None}]])
def test_a_wrong_value_ends_in_no_traceback(sample, wrong):
    sample.task["outputs"][1]["holds"] = wrong
    _spec, files = render_2(sample)
    assert parts(files)[0][1] == "`parse_rows(text)`"


def test_a_meta_plan_shows_the_printed_ids(sample):
    make_meta(sample)
    _spec, files = render_2(sample)
    rel = next(name for name in files if name.endswith("ParseRows.md"))
    assert parts(files, rel)[1][5] == TASK_3


# ---- the deliverables

def deliverable(sample, *tasks, name="P1", step=None):
    sample.spec["items"].append({"id": name, "kind": "deliverable", "statement": "A report of the rows | in one page", "tasks": list(tasks)})
    if step is not None:
        step["covers"] = [*step.get("covers", []), name]


def test_a_deliverable_takes_its_row_from_the_output_that_its_step_writes(sample):
    deliverable(sample, TASK_3, step=sample.report["steps"][0])
    _spec, files = render_2(sample)
    rows = table_under(files[SPRINT_PLAN], DELIVERABLES)
    assert rows[0] == ["#", "Deliverable", "Class", "Producer", "Description"]
    assert rows[1][:4] == ["1", "`Session-02-WriteReport/Outputs/report.md`", "create", TASK_3]
    assert rows[1][4].replace("\\", "") == "A report of the rows | in one page"


def test_each_other_output_and_each_summary_is_a_working_file(sample):
    deliverable(sample, TASK_1, step=sample.task["steps"][1])
    sample.task["outputs"][1]["holds"][0]["from"] = "step 2"
    _spec, files = render_2(sample)
    rows = table_under(files[SPRINT_PLAN], DELIVERABLES)[1:]
    assert [row[0] for row in rows] == [str(n) for n in range(1, len(rows) + 1)]
    assert [(row[1], row[2], row[3]) for row in rows] == [
        (f"`{NOTES}`", "create", TASK_1),
        ("`src/orchard/parse.py`", "working file", TASK_1), ("`docs/index-notes.md`", "working file", TASK_2),
        ("`Session-01-ReadPath/Outputs/QZX-S01-01-Summary.md`", "working file", "QZX-S01-01"),
        ("`Session-02-WriteReport/Outputs/report.md`", "working file", TASK_3),
        ("`Session-02-WriteReport/Outputs/QZX-S01-02-Summary.md`", "working file", "QZX-S01-02")]
    assert "**Total: 6 deliverables** (1 create, 5 working file)" in files[SPRINT_PLAN]
    assert "Deliverable 1" not in files[SPRINT_PLAN]


def test_an_item_that_names_a_folder_takes_the_files_below_it(sample):
    deliverable(sample, "writes: docs")
    _spec, files = render_2(sample)
    rows = {row[1]: row[2] for row in table_under(files[SPRINT_PLAN], DELIVERABLES)[1:]}
    assert (rows[f"`{NOTES}`"], rows["`docs/index-notes.md`"], rows["`src/orchard/parse.py`"]) == ("create", "edit", "working file")


def test_a_plan_of_version_1_keeps_the_author_markers(tmp_path):
    files, _rec = sp.render_all(make_spec(), TEMPLATES, project_root=tmp_path)
    plan = next(text for name, text in files.items() if name.endswith("Sprint-Plan.md"))
    assert "Deliverable 1" in plan
    assert not any("| Output | Part |" in text and "Reads" in text for text in files.values())
