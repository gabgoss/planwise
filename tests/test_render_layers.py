"""Tests for scripts/render_layers.py: how the tasks of one layer collide."""

import re
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
SCRIPTS = Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import lint_layer_disjointness as lld
import render_layers as rl
import scaffold_plan as sp
from lint_verification_gates import lint_plan
from test_plan_fields import Sample
from test_render_rows import ORCHESTRATION, make_meta, pairs_of, render_2, table_under
from test_scaffold_plan import TEMPLATES, make_spec

HEAD = "| Layer | Members |"


@pytest.fixture
def sample(tmp_path):
    sample = Sample(tmp_path)
    sample.spec["sprints"][0]["sessions"][0].update(mode="DELEGATED", mode_reason="The parser needs a window of its own")
    return sample


@pytest.fixture
def one_layer(monkeypatch):
    """Both tasks of the first session in one layer, whatever order their fields give."""
    monkeypatch.setattr(rl, "layers", lambda tasks: {1: [t["number"] for t in tasks]})


def add(sample, number, path, action="edit", **more):
    """One more output of a task of the first session."""
    sample.spec["sprints"][0]["sessions"][0]["tasks"][number - 1]["outputs"].append({"path": path, "action": action, **more})


def rows_of(files):
    """The rows of the table, each one by the names of its columns."""
    head, *rows = table_under(files[ORCHESTRATION], HEAD)
    assert all(len(row) == len(head) for row in rows)
    return [dict(zip(head, row, strict=True)) for row in rows]


def row_of(sample, **more):
    (row,) = rows_of(render_2(sample, **more)[1])
    return row


# ---- what two tasks write

def test_two_tasks_that_share_nothing_are_disjoint(sample, one_layer):
    row = row_of(sample)
    assert (row["Layer"], row["Members"], row["Intersection"], row["Allocates from"]) == ("L1", "{1, 2}", "∅", "∅")
    assert row["Reads from a layer-mate's Output"] == "∅" and row["Verdict"] == "✅ disjoint — parallel stands"
    assert row["Member write-targets"].count(" / ") == 1


@pytest.mark.parametrize(("folder", "file"), [("docs/", "docs/index.md"), ("./docs/", "docs\\index.md"), ("docs", "./docs/index.md"), ("Outputs/", "Outputs/index.md")])
@pytest.mark.parametrize("turned", [False, True])
def test_a_folder_collides_with_a_file_in_it(sample, one_layer, folder, file, turned):
    add(sample, 1, file if turned else folder, "create")
    add(sample, 2, folder if turned else file, "create")
    row = row_of(sample)
    assert f"`{file}`" in row["Intersection"].split(", ")
    assert row["Verdict"].startswith("❌ NOT disjoint — serialized: 2 after 1 on ") and f"`{file}`" in row["Verdict"]


@pytest.mark.parametrize("turned", [False, True])
def test_a_folder_with_other_endings_does_not_collide(sample, one_layer, turned):
    for number, (path, more) in enumerate([("data/", {"endings": [".csv"]}), ("data/index.md", {})][::-1 if turned else 1], 1):
        add(sample, number, path, "create", **more)
    assert row_of(sample)["Intersection"] == "∅"


@pytest.mark.parametrize(("first", "second", "collides"), [
    ("## Ledger", "## Keys", False), ("## Ledger", "Ledger", True), ("## `Ledger`", "##  ledger", True), ("## Ledger", None, True), (None, None, True)])
def test_two_sections_of_one_file_do_not_collide(sample, one_layer, first, second, collides):
    for number, section in ((1, first), (2, second)):
        add(sample, number, "docs/orchard-guide.md", **({"section": section} if section else {}))
    row = row_of(sample)
    assert row["Intersection"] == ("`docs/orchard-guide.md`" if collides else "∅")
    if not collides:
        assert row["Verdict"] == "✅ disjoint — Option A, each task has its own section of `docs/orchard-guide.md`"


def test_a_part_of_a_split_and_the_old_place_of_a_move_are_writes(sample, one_layer):
    add(sample, 1, "docs/long.md", split=["long-1.md", "long-2.md"])
    add(sample, 2, "docs/long-2.md")
    add(sample, 1, "docs/new.md", "move", moved_from="docs/old.md")
    add(sample, 2, "docs/old.md")
    assert set(row_of(sample)["Intersection"].split(", ")) == {"`docs/long-2.md`", "`docs/old.md`"}


# ---- what a task reads from the other one

def test_a_read_of_the_other_output_stands_in_its_column(sample, one_layer):
    sample.index["steps"][0]["reads"].append({"path": "./docs/parse-notes.md", "part": "## Row Format", "for": "The format"})
    row = row_of(sample)
    assert row["Reads from a layer-mate's Output"] == "2 reads `docs/parse-notes.md` (Task 1's Output)"
    assert row["Intersection"] == "∅" and row["Verdict"] == "❌ NOT parallel — serialized: 2 after 1 on `docs/parse-notes.md`"


def test_the_earlier_task_reads_before_the_later_one_writes(sample, one_layer):
    sample.task["steps"][0]["reads"].append({"path": "docs/index-notes.md", "for": "The keys"})
    row = row_of(sample)
    assert row["Reads from a layer-mate's Output"] == "1 reads `docs/index-notes.md` (Task 2's Output)"
    assert row["Verdict"].endswith("2 after 1 on `docs/index-notes.md`")


# ---- what the tasks take

def test_a_number_that_both_take_is_a_collision(sample, one_layer):
    sample.task["takes"] = [{"kind": "number", "name": "press | order"}, {"kind": "port", "name": "8080"}]
    sample.index["takes"] = [{"kind": "number", "name": "Press |  Order"}]
    row = row_of(sample)
    assert row["Allocates from"] == "`press | order` (number, tasks 1 and 2); `8080` (port, task 1)"
    assert row["Verdict"] == "❌ NOT parallel — serialized: 2 after 1 on the number `press | order`"


def test_a_run_over_the_whole_tree_reads_what_the_other_task_writes(sample, one_layer):
    sample.index["takes"] = [{"kind": "whole tree run", "name": "the whole tree"}]
    row = row_of(sample)
    assert "2 reads `src/orchard/parse.py` (Task 1's Output)" in row["Reads from a layer-mate's Output"]
    assert row["Allocates from"] == "∅" and row["Verdict"].startswith("❌ NOT parallel")


def test_two_runs_over_one_tree_stand_side_by_side(sample, one_layer):
    for task in (sample.task, sample.index):
        task["takes"] = [{"kind": "whole tree run", "name": "the whole tree of vendor/press"}]
    row = row_of(sample)
    assert (row["Allocates from"], row["Verdict"]) == ("∅", "✅ disjoint — parallel stands")


@pytest.mark.parametrize(("one", "two"), [("decision ids", "the table of decisions"), ("docs/ids/", "docs/ids")])
def test_two_spellings_of_one_thing_are_a_collision(sample, one_layer, one, two):
    kind = "scratch" if "/" in one else "number"
    sample.task["takes"], sample.index["takes"] = ([{"kind": kind, "name": name}] for name in (one, two))
    row = row_of(sample)
    assert row["Allocates from"] == f"`{one}` ({kind}, tasks 1 and 2)"
    assert row["Verdict"] == f"❌ NOT parallel — serialized: 2 after 1 on the {kind} `{one}`"


@pytest.mark.parametrize(("name", "collides"), [("work/rows/a.txt", True), ("work/rows-old/a.txt", False)])
def test_a_scratch_folder_that_holds_a_temp_name_is_a_collision(sample, one_layer, name, collides):
    sample.task["takes"] = [{"kind": "scratch", "name": "work/rows"}]
    sample.index["takes"] = [{"kind": "temp name", "name": name}]
    row = row_of(sample)
    assert row["Allocates from"] == f"`work/rows` (scratch, task 1); `{name}` (temp name, task 2)"
    assert row["Verdict"] == (f"❌ NOT parallel — serialized: 2 after 1 on the scratch `work/rows` and the temp name `{name}`" if collides
                              else "✅ disjoint — parallel stands")


def test_a_single_member_shows_what_it_takes(sample, monkeypatch):
    monkeypatch.setattr(rl, "layers", lambda tasks: {1: [1], 2: [2]})
    sample.index["takes"] = [{"kind": "port", "name": "8080"}]
    first, second = rows_of(render_2(sample)[1])
    assert [row["Reads from a layer-mate's Output"] for row in (first, second)] == ["n/a", "n/a"]
    assert (first["Allocates from"], second["Allocates from"]) == ("∅", "`8080` (port, task 2)")
    assert first["Verdict"] == second["Verdict"] == "✅ single member"


# ---- the document around the table

def test_the_table_has_the_declared_layers_also_for_a_producer_that_only_the_fields_show(sample):
    sample.index["steps"][0]["reads"].append({"path": "docs/parse-notes.md", "part": "## Row Format", "for": "The format"})
    files = render_2(sample, lambda core: core["sprints"][0]["sessions"][0]["tasks"][1].update(depends_on=[]))[1]
    assert "**Declared layers:** L1 = {1} · L2 = {2}" in files[ORCHESTRATION]
    assert [(row["Layer"], row["Members"]) for row in rows_of(files)] == [("L1", "{1}"), ("L2", "{2}")]


def test_nobody_types_a_cell_and_a_direct_session_has_no_table(sample):
    _spec, files = render_2(sample)
    assert "FILL" not in "\n".join(dict(pairs_of(files[ORCHESTRATION]))["collisions"])
    sample.spec["sprints"][0]["sessions"][0].update(mode="DIRECT")
    assert HEAD not in render_2(sample)[1][ORCHESTRATION]


def test_a_meta_plan_has_the_same_rows(tmp_path, sample, one_layer):
    add(sample, 1, "docs/", "create")
    add(sample, 2, "docs/index.md", "create")
    plain = rows_of(render_2(sample)[1])
    make_meta(sample)
    files = render_2(sample)[1]
    assert rows_of(files) == plain


def test_the_linters_read_the_rows(sample, one_layer, tmp_path):
    add(sample, 1, "docs/orchard-guide.md", section="## Ledger / Notes")
    add(sample, 2, "docs/orchard-guide.md", section="## Keys")
    files = render_2(sample)[1]

    def findings(files, name):
        folder = tmp_path / name
        sp.write_tree(files, folder)
        found = [f for f in lint_plan(folder, execute=False) if f["check"] == 59 and "Member write-targets" in f["message"]]
        return found, [text for text in lld.lint(folder / ORCHESTRATION)[0] if "intersection" in text]

    files = {rel: re.sub(r"\*\*Declared layers:\*\*[^\r\n]*", "**Declared layers:** L1 = {1, 2}", text) for rel, text in files.items()}
    assert findings(files, "good") == ([], [])
    text = files[ORCHESTRATION]
    row = next(line for line in text.split("\n") if line.startswith("| L1 | {1, 2}"))
    wrong = {**files, ORCHESTRATION: text.replace(row, row.replace("`docs/index-notes.md`", "`docs/other.md`", 1).replace("Option A", "Option"))}
    lint, overlap = findings(wrong, "bad")
    assert lint and overlap


def test_version_1_keeps_both_author_markers():
    spec = make_spec()
    spec["sprints"][0]["sessions"][0]["tasks"][1]["depends_on"] = []
    text = sp.render_all(spec, TEMPLATES)[0][ORCHESTRATION]
    row = next(line for line in text.split("\n") if line.startswith("| L1 | {1, 2"))
    assert "<!-- FILL: {Reads from a layer-mate's Output} -->" in row and "<!-- FILL: {Allocates from} -->" in row
