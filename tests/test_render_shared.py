"""Tests for scripts/render_shared.py: the files that two sprints of a plan write."""

import copy
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import plan_fields as pf
import render_shared as rs
import scaffold_plan as sp
from lint_execution_input_plan import UNORDERED_RE, _paths
from test_plan_fields import Sample
from test_render_claims import SPRINT_2, add_sprint, assert_whole_rows
from test_render_rows import PLAN, SPRINT_PLAN, make_meta, render_2
from test_scaffold_plan import TEMPLATES, make_spec

TOUCHES, HEADING = "| File | Co-Writer Task |", "## Cross-Sprint File Touches"
NOTES = "docs/index-notes.md"
FIRST, LATER = "QZX-S01-01-02", "QZX-S02-01-01"


@pytest.fixture
def sample(tmp_path):
    return Sample(tmp_path)


def share(sample, path=NOTES, planned=None, **fields):
    """A second sprint whose task edits `path`, with these keys of the planner and of the author."""
    task = add_sprint(sample)
    typed = {"adds_bytes": "5 lines", "holds": [{"name": "## Print Order", "from": "step 1"}], **fields}
    sample.spec["sprints"][1]["sessions"][0]["tasks"][0]["outputs"].append({"path": path, "action": "edit", **(planned or {})})
    task["outputs"].append({"path": path, **typed})
    return task


def rows_of(files, name):
    return assert_whole_rows(files[name], TOUCHES)[1:]


def test_two_sprints_that_edit_one_file_name_each_other(sample):
    share(sample)
    _spec, files = render_2(sample)
    changed = "edit; adds 400 bytes; change text `Keys keep the file order.`; `## Key Order`"
    assert rows_of(files, SPRINT_PLAN) == [
        [f"`{NOTES}`", LATER, "`## Print Order`", "later: this sprint runs first", f"{FIRST}: {changed}"]]
    (row,) = rows_of(files, SPRINT_2)
    assert row[:4] == [f"`{NOTES}`", FIRST, "`## Key Order`, `Keys keep the file order.`", "prior: that sprint runs first"]
    assert row[4].startswith(f"{LATER}: edit; adds ") and row[4].endswith("`## Print Order`")
    assert not any(UNORDERED_RE.search(cells[3]) for name in (SPRINT_PLAN, SPRINT_2) for cells in rows_of(files, name))


def test_sprints_that_share_no_file_hold_no_section(sample):
    add_sprint(sample)
    _spec, files = render_2(sample)
    assert not any(line.startswith((HEADING, TOUCHES)) for name in (SPRINT_PLAN, SPRINT_2) for line in files[name].split("\n"))


def test_a_pair_that_may_run_side_by_side_has_no_order(sample):
    share(sample)
    spec = sample.derived()[0]
    spec["parallel_pairs"] = [[2, 1]]
    core = pf.to_core(spec, sample.root)
    files, _rec = sp.render_all(core, TEMPLATES, project_root=sample.root, plan_dir=sample.root / PLAN, fields=spec)
    for name in (SPRINT_PLAN, SPRINT_2):
        assert rows_of(files, name)[0][3] == "**none declared**: see the Master Plan's `(no edge)` row"


@pytest.mark.parametrize("path", [f"./{NOTES}", "docs\\index-notes.md", "{fact:notes}"])
def test_another_spelling_of_the_file_is_the_same_file(sample, path):
    sample.spec["facts"].append({"id": "notes", "kind": "name", "value": NOTES, "from": "assumption"})
    share(sample, path)
    _spec, files = render_2(sample)
    assert [row[1] for row in rows_of(files, SPRINT_2)] == [FIRST]
    assert [row[1] for row in rows_of(files, SPRINT_PLAN)] == [LATER]


def test_each_co_writer_of_a_file_has_a_row_and_the_files_keep_the_order_of_the_sprint(sample):
    share(sample)
    third = copy.deepcopy(sample.spec["sprints"][1]["sessions"][0])
    sample.spec["sprints"].append({**copy.deepcopy(sample.spec["sprints"][1]), "number": 3, "name": "Third", "sessions": [third]})
    sample.files["S03-01"] = copy.deepcopy(sample.files["S02-01"])
    _spec, files = render_2(sample)
    assert [(row[1], row[3][:5]) for row in rows_of(files, SPRINT_2)] == [(FIRST, "prior"), ("QZX-S03-01-01", "later")]


def test_two_tasks_of_the_sprint_each_tell_their_own_change(sample):
    share(sample)
    late = sample.spec["sprints"][0]["sessions"][1]["tasks"][0]
    late["outputs"].append({"path": NOTES, "action": "edit", "section": "## Rows"})
    sample.report["outputs"].append({"path": NOTES, "adds_bytes": "2 lines", "holds": [{"name": "a | b", "from": "step 1"}]})
    _spec, files = render_2(sample)
    (row,) = rows_of(files, SPRINT_PLAN)
    first, second = row[4].split(". ")
    assert first.startswith(f"{FIRST}: edit; ")
    assert second.startswith("QZX-S01-02-01: edit; section: ## Rows; adds ") and second.endswith("`a | b`")


def test_a_file_that_only_loses_text_has_no_marker(sample):
    share(sample, planned={"action": "delete"}, adds_bytes=0, holds=[])
    _spec, files = render_2(sample)
    assert rows_of(files, SPRINT_PLAN)[0][2] == "none, that task deletes the file"
    assert rows_of(files, SPRINT_2)[0][4] == f"{LATER}: delete"


def test_the_first_line_of_a_longer_change_is_the_marker(sample):
    sample.index["changes"][0]["new"] = "\nKeys keep the file order.\nNo key moves."
    share(sample)
    _spec, files = render_2(sample)
    assert rows_of(files, SPRINT_2)[0][2] == "`## Key Order`, `Keys keep the file order.`"


def test_a_folder_and_an_old_path_meet_the_file_in_a_section_that_stands(sample):
    share(sample)
    planned, typed = sample.spec["sprints"][1]["sessions"][0]["tasks"][0]["outputs"], sample.files["S02-01"]["tasks"][0]["outputs"]
    planned += [{"path": "src/orchard", "action": "edit", "endings": [".py"]}, {"path": "docs/new-notes.md", "action": "move", "moved_from": "docs/parse-notes.md"}]
    typed += [{"path": "src/orchard", "adds_bytes": "1 lines"}, {"path": "docs/new-notes.md", "adds_bytes": 0}]
    _spec, files = render_2(sample)
    for name in (SPRINT_PLAN, SPRINT_2):
        assert {_paths(row[0])[0] for row in rows_of(files, name)} == {NOTES, "src/orchard/parse.py", "docs/parse-notes.md"}
    assert any(row[4] == f"{LATER}: move to `docs/new-notes.md`" for row in rows_of(files, SPRINT_2))


def test_a_folder_with_other_endings_holds_no_shared_file(sample):
    share(sample)
    sample.spec["sprints"][1]["sessions"][0]["tasks"][0]["outputs"].append({"path": "src/orchard", "action": "edit", "endings": [".txt"]})
    sample.files["S02-01"]["tasks"][0]["outputs"].append({"path": "src/orchard", "adds_bytes": "1 lines"})
    _spec, files = render_2(sample)
    assert {row[0] for row in rows_of(files, SPRINT_2)} == {f"`{NOTES}`"}


@pytest.mark.parametrize("order", [1, -1])
def test_a_folder_and_a_file_in_it_that_one_task_writes_join_their_texts(sample, order):
    share(sample, holds=[{"name": "## In the file", "from": "step 1"}])
    planned, typed = sample.spec["sprints"][1]["sessions"][0]["tasks"][0]["outputs"], sample.files["S02-01"]["tasks"][0]["outputs"]
    planned.append({"path": "docs", "action": "edit", "endings": [".md"]})
    typed.append({"path": "docs", "adds_bytes": "1 lines", "holds": [{"name": "## In the folder", "from": "step 1"}]})
    planned[1:], typed[1:] = planned[1:][::order], typed[1:][::order]
    _spec, files = render_2(sample)
    (row,) = [row for row in rows_of(files, SPRINT_PLAN) if row[0] == f"`{NOTES}`"]
    assert row[2] == "`## In the file`, `## In the folder`"
    (row,) = [row for row in rows_of(files, SPRINT_2) if row[0] == f"`{NOTES}`"]
    exact, folder = row[4].split("; in `docs`: ")
    assert exact.startswith(f"{LATER}: edit; ") and exact.endswith("`## In the file`")
    assert folder.startswith("edit; ") and folder.endswith("`## In the folder`")


def test_a_file_that_a_task_deletes_beside_its_folder_has_no_marker(sample):
    share(sample, planned={"action": "delete"}, adds_bytes=0, holds=[])
    sample.spec["sprints"][1]["sessions"][0]["tasks"][0]["outputs"].insert(1, {"path": "docs", "action": "edit", "endings": [".md"]})
    sample.files["S02-01"]["tasks"][0]["outputs"].insert(1, {"path": "docs", "adds_bytes": "1 lines", "holds": [{"name": "## In the folder", "from": "step 1"}]})
    _spec, files = render_2(sample)
    assert next(row for row in rows_of(files, SPRINT_PLAN) if row[0] == f"`{NOTES}`")[2] == "none, that task deletes the file"


def written(path, **out):
    return rs.Written(path.rstrip("/"), path, "edit", {"path": path, **out})


@pytest.mark.parametrize("file, endings, meets", [
    ("src/Makefile", [".py"], False), ("src/Makefile", ["none"], True), ("src/Makefile", [".py", "none"], True), ("src/Makefile", [], True),
    ("src/.env", [".py"], False), ("src/a.py", [".py"], True), ("src/deep/", [".py"], True), ("src/v1.2/", [".py"], True),
    ("src/a.d.ts", [".d.ts"], True), ("src/deep/a.test.js", [".test.js"], True), ("src/a.d.ts", [".ts"], True), ("src/a.ts", [".d.ts"], False), ("src/a.d.ts", ["none"], False)])
def test_a_file_meets_a_folder_that_takes_its_ending(file, endings, meets):
    pair = written("src/", endings=endings), written(file)
    assert [rs._meet(*pair), rs._meet(*pair[::-1])] == [file if meets else None] * 2


def test_a_file_without_an_ending_has_no_row_for_a_folder_with_another_one(sample):
    share(sample)
    sample.spec["sprints"][0]["sessions"][0]["tasks"][0]["outputs"].append({"path": "src/Makefile", "action": "create"})
    sample.task["outputs"].append({"path": "src/Makefile", "adds_bytes": 60})
    sample.spec["sprints"][1]["sessions"][0]["tasks"][0]["outputs"].append({"path": "src", "action": "edit", "endings": [".py"]})
    sample.files["S02-01"]["tasks"][0]["outputs"].append({"path": "src", "adds_bytes": "1 lines"})
    names = {row[0] for row in rows_of(render_2(sample)[1], SPRINT_2)}
    assert "`src/orchard/parse.py`" in names and "`src/Makefile`" not in names


def test_the_ids_of_a_meta_plan_read_as_its_files_print_them(sample):
    share(sample)
    make_meta(sample)
    _spec, files = render_2(sample)
    text = next(text for name, text in files.items() if "S02-Sprint-Plan" in name)
    assert assert_whole_rows(text, TOUCHES)[1][1] == FIRST


def test_a_plan_of_version_1_gets_no_row():
    old, _rec = sp.render_all(make_spec(), TEMPLATES, fields=make_spec())
    assert not any("this sprint runs first" in text or "<!-- from:" in text for text in old.values())


def test_the_writes_of_a_task_hold_each_file_once(sample):
    spec = sample.derived()[0]
    session = spec["sprints"][0]["sessions"][0]
    task = session["tasks"][0]
    task["outputs"] = [{"path": "docs/big.md", "action": "edit", "split": ["big-1.md", "big-2.md"]}, {"path": "docs/./big.md", "action": "edit"}, {"action": "edit"}]
    up = {"plan": spec, "sprint": spec["sprints"][0], "session": session, "task": task, "folder": None, "site": sp.Site(sample.root, None, [])}
    assert [(row.key, row.does) for row in rs.writes_of(up)] == [
        ("docs/big.md", "edit"), ("docs/big-1.md", "edit, as a part of `docs/big.md`"), ("docs/big-2.md", "edit, as a part of `docs/big.md`")]
    task["outputs"] = ["`docs/old.md`", "src\\orchard\\index.py"]
    assert [(row.key, row.does, row.out) for row in rs.writes_of(up)] == [("docs/old.md", "write", None), ("src/orchard/index.py", "write", None)]
