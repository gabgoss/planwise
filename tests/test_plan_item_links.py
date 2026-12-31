"""Tests for scripts/plan_item_links.py: the extra sections and the decisions that name no item of the plan.

The document of each heading case comes from `parse_bodies`, and the notes file of each decision case from the shipped template.
"""

import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import plan_build as pb
import plan_item_links as pl
import scaffold_plan as sp
from test_plan_fields import Sample
from test_render_rows import PARSE, render_2
from test_scaffold_plan import TEMPLATES
from test_typed_build import Plan, lints

DOC = "S01-01-01"
IDS = ["D7", "R1", "S01-01.N1", "N1"]
AT = f"doc={DOC} key=section: ## Plan-Specific Sections: "
ROW = "| 1 | {authoring choice the metadata spec did not fix} | {reason} | {ids of the items that hold the answer, or `-` in a plan of version 1} |"


@pytest.fixture
def sample(tmp_path):
    return Sample(tmp_path)


def parsed(text, key="section: ## Plan-Specific Sections"):
    docs, errors = pb.parse_bodies(f"<!-- doc: {DOC} -->\n<!-- {key} -->\n{text}\n")
    assert errors == []
    return docs[DOC]


def lines_of(text, ids=IDS):
    return pl.heading_errors(DOC, parsed(text), ids)


# ---- the ids

def test_a_document_of_a_session_may_use_the_short_ids_of_its_own_fields_file(sample):
    spec = sample.merged()
    whole = ["D1", "R1", "S01-01.N1", "S01-02.N1"]
    assert pl.item_ids(spec) == pl.item_ids(spec, "PLAN") == whole
    assert pl.item_ids(spec, "S01-01") == [*whole, "N1"]


def test_version_1_gives_no_ids(sample):
    spec = {**sample.merged(), "spec_version": 1}
    assert pl.item_ids(spec) is None and pl.item_ids(spec, "S01-01") is None and pl.item_ids(None) is None
    spec["sprints"][0]["sessions"][0]["spec_version"] = 2
    assert pl.item_ids(spec) is None and "N1" in pl.item_ids(spec, "S01-01") and pl.item_ids(spec, "S01-02") is None


def test_an_item_with_a_broken_id_gives_no_id(sample):
    spec = sample.merged()
    spec["items"] = [{"id": 7}, {}, "D9", {"id": " D7 "}]
    assert pl.item_ids(spec) == ["D7"]
    spec["items"] = None
    assert pl.item_ids(spec) == []


# ---- the headings

@pytest.mark.parametrize("text", [
    "### Rollback table (D7)", "### Rollback table (`D7`)", "### Rollback (old) table (D7, R1)", "### Notes (N1)", "### Notes (S01-01.N1)",
    "### Rollback table (D7) ###", "### Rollback table (D7) <!-- OPTIONAL -->", "### Rollback table (D7)  ",
    "### Rollback table (D7)\n\n#### Background\n\ntext", "A text (draft).", "```\n### Background\n```", "> ### Background", "###Background",
])
def test_a_heading_with_the_id_of_an_item_passes(text):
    assert lines_of(text) == []


@pytest.mark.parametrize(("text", "title"), [
    ("### Background", "### Background"), ("### Background (see the notes)", "### Background (see the notes)"),
    ("### Rollback (D7) table", "### Rollback (D7) table"), ("### Rollback ()", "### Rollback ()"), ("### Rollback D7", "### Rollback D7"),
    ("### Rollback (D7,)", "### Rollback (D7,)"), ("###", "### "), ("  ### Background", "### Background"),
    ("```\ntext\n```\n### Background", "### Background"),
])
def test_a_heading_without_an_id_is_refused(text, title):
    [line] = lines_of(text)
    assert line.startswith(f"{AT}{title}: the heading does not end with the id of the item that asks for it.")
    assert line.endswith("The plan holds D7, R1, S01-01.N1, N1")


def test_each_id_that_no_item_has_is_refused():
    assert lines_of("### Rollback table (D7, D9, X2)") == [
        f"{AT}### Rollback table (D7, D9, X2): no item has the id {name}. The plan holds D7, R1, S01-01.N1, N1" for name in ("D9", "X2")]
    assert lines_of("### Rollback table (D7)", [])[0].endswith("no item has the id D7. The plan holds no item")


def test_each_heading_of_the_section_is_read():
    assert len(lines_of("### One\n\ntext\n\n### Two (D7)\n\n### Three (D9)")) == 2


def test_version_1_and_another_section_give_no_line():
    assert lines_of("### Background", None) == []
    assert pl.heading_errors(DOC, parsed("### Background", "section: ## Objective"), IDS) == []


def test_the_bodies_of_the_slots_below_the_section_count_too(sample):
    def ask(core):
        core["sprints"][0]["sessions"][0]["tasks"][0]["optional_sections"] = ["Plan-Specific Sections"]

    _spec, files = render_2(sample, ask)
    info = pb.doc_index({PARSE: files[PARSE]}, TEMPLATES)[DOC]
    [line] = pl.heading_errors(DOC, parsed("Background", "fill: Section Heading"), IDS, info)
    assert line.startswith(f"{AT}### Background: the heading does not end")
    assert pl.heading_errors(DOC, parsed("Background (D7)", "fill: Section Heading"), IDS, info) == []
    assert len(pl.heading_errors(DOC, parsed("text\n\n### More", "fill: content"), IDS, info)) == 1
    child = "section: ### <!-- FILL: {Section Heading} -->"
    assert len(pl.heading_errors(DOC, parsed("### More", child), IDS, info)) == 1
    assert pl.heading_errors(DOC, parsed("### More", "section: ## Objective"), IDS, info) == []


# ---- the decisions

def notes(sample, rows, change=lambda text: text, newline="\n"):
    """Write the notes file from the template with these rows in the table, and return the result of the check."""
    text = sp.extract_body(TEMPLATES / "plan-notes.md")
    assert ROW in text
    text = change(text.replace(ROW + "\n", "".join(f"{row}\n" for row in rows)))
    (sample.bodies / "QZX-PlanNotes.md").write_bytes(text.replace("\n", newline).encode("utf-8"))
    return pl.decision_errors(sample.merged(), sample.bodies)


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_a_row_with_an_item_passes(sample, newline):
    rows = ["| 1 | no paid run | the budget | D1 |", "| 2 | two | both | `D1`, S01-02.N1 |", r"| 3 | run `a \| b` | short | R1 |",
            "| 4 | run `a | b` | short | R1 |"]
    assert notes(sample, rows, newline=newline) == ([], [])


@pytest.mark.parametrize("cell", ["", "-", "none yet", "`-`", "D1,", "{ids of the items that hold the answer, or `-` in a plan of version 1}"])
@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_an_answer_without_an_item_is_refused(sample, cell, newline):
    errors, told = notes(sample, ["| 1 | kept | why | D1 |", f"| 2 | no paid run | the budget | {cell} |"], newline=newline)
    assert told == [] and len(errors) == 1
    assert errors[0].startswith("QZX-PlanNotes.md:") and "the decision 2 names no item, so no task sees the answer" in errors[0]


def test_the_line_of_an_error_is_the_line_of_the_row(sample):
    [error], _told = notes(sample, ["| 1 | no paid run | the budget | |"])
    line = int(error.split(":")[1])
    assert (sample.bodies / "QZX-PlanNotes.md").read_text(encoding="utf-8").split("\n")[line - 1].startswith("| 1 | no paid run")


def test_an_id_that_no_item_has_is_refused(sample):
    errors, _told = notes(sample, ["| 1 | no paid run | the budget | D1, D9 |", "| 2 | short | why | N1 |"])
    assert ["the item D9, and no item has this id" in errors[0], "the item N1, and no item has this id" in errors[1], len(errors)] == [True, True, 2]
    assert "S01-01.N1" in errors[1]  # the notes belong to the whole plan, so the full id is due


def test_a_row_with_another_number_of_cells_is_refused(sample):
    [error], _told = notes(sample, ["| 1 | run a | b | why | D1 |"])
    assert "the row has 5 cells, and the table ## Decisions has 4 columns" in error


def test_a_table_with_only_its_header_passes(sample):
    assert notes(sample, []) == ([], [])


def test_the_columns_are_read_by_their_names(sample):
    swapped = "| Item | Decision |\n|---|---|\n| D1 | no paid run |\n| | two |"
    errors, _told = notes(sample, [], lambda text: text.replace("| Number | Decision | Reason | Item |\n|--------|----------|--------|------|", swapped))
    assert len(errors) == 1 and "the decision names no item" in errors[0]


def test_a_table_without_the_column_item_is_refused(sample):
    errors, _told = notes(sample, ["| 1 | no paid run | the budget |"], lambda text: text.replace("| Reason | Item |\n|--------|----------|--------|------|", "| Reason |\n|---|---|---|"))
    assert len(errors) == 1 and "has no column Item" in errors[0]


def test_a_numbered_list_is_refused_in_version_2_and_passes_in_version_1(sample):
    text = "# QZX Plan Notes\n\n## Decisions\n\n1. no paid run\n\n## Open Questions\n\nnone\n"
    [error], told = notes(sample, [], lambda _text: text)
    assert "QZX-PlanNotes.md:5: ## Decisions is a list. Write it as a table" in error and told == []
    spec = {**sample.merged(), "spec_version": 1}
    assert pl.decision_errors(spec, sample.bodies) == ([], [])


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_a_table_in_a_fence_or_in_another_section_is_no_decision(sample, newline):
    fence = "```\n| Number | Decision | Reason | Item |\n|---|---|---|---|\n| 1 | a | b | |\n```\n\n## Open Questions"
    assert notes(sample, [], lambda text: text.replace("## Open Questions", fence, 1), newline) == ([], [])


def test_a_missing_file_or_section_gives_one_note(sample):
    errors, [told] = pl.decision_errors(sample.merged(), sample.bodies)
    assert errors == [] and told.startswith("QZX-PlanNotes.md is missing from ")
    errors, [told] = notes(sample, [], lambda text: text.replace("## Decisions", "## Rulings"))
    assert errors == [] and "holds no section ## Decisions" in told


def test_a_file_that_nobody_can_read_is_an_error(sample):
    (sample.bodies / "QZX-PlanNotes.md").write_bytes(b"\xff\xfe\x00")
    [error], told = pl.decision_errors(sample.merged(), sample.bodies)
    assert "nobody can read this file (UnicodeDecodeError" in error and told == []


# ---- the commands

@pytest.fixture
def plan(tmp_path, capsys):
    return Plan(tmp_path, capsys)


@pytest.mark.parametrize("title,count", [("Background", 1), ("Rows (D1)", 0), ("Rows (N1)", 0), ("Rows (Q9)", 1)])
def test_lint_and_build_refuse_an_extra_heading_without_an_item(plan, title, count):
    plan.spec["sprints"][0]["sessions"][0]["tasks"][0]["optional_sections"] = ["Plan-Specific Sections"]
    plan.fill()
    path = plan.bodies / "QZX-bodies-S01-01.md"
    text = path.read_text(encoding="utf-8")
    start = text.index("\n", text.index("<!-- fill: Section Heading")) + 1
    path.write_text(f"{text[:start]}{title}\n{text[text.index('<!--', start):]}", encoding="utf-8")
    for command in ("lint", "build"):
        _code, lines = plan.run(command)
        assert len([line for line in lints(lines) if "item" in line]) == count, "\n".join(lines)
    assert plan.out.exists() is not bool(count)


def test_only_the_lint_of_the_plan_reads_the_notes(plan):
    plan.fill()
    plan.answer()
    code, lines = plan.run("lint")
    assert code == 0 and any("QZX-PlanNotes.md is missing" in line for line in lines)
    (plan.bodies / "QZX-PlanNotes.md").write_text(
        "# N\n\n## Decisions\n\n| Number | Decision | Reason | Item |\n|---|---|---|---|\n| 1 | no paid run | b | |\n", encoding="utf-8")
    code, lines = plan.run("lint")
    assert code == 2 and "plan missing=0 errors=1" in lines
    assert plan.run("lint", "--session", "PLAN")[0] == 2
    assert plan.run("lint", "--session", "S01-01")[0] == 0
    assert plan.run("build")[0] != 2
