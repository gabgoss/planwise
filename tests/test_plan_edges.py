"""Tests for scripts/plan_edges.py: the producers of each task, with what the two tasks share."""

import copy
import json
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import impact_search
import plan_edges
import plan_fields as pf
import test_plan_fields as base
from test_plan_fields import _read, _write
from test_scaffold_plan import make_spec

# pytest finds a fixture by its name in the module of the test.
sample = base.sample
FIRST, INDEX, REPORT = "QZX-S01-01-01", "QZX-S01-01-02", "QZX-S01-02-01"
ITEM = "planwise/Backlog/BB-012-SortRows.md"


def _edges(sample):
    """The producers of each task as {id: {producer: cause}}, for a plan whose `derive` may have found faults."""
    return {name: {row["task"]: row["cause"] for row in rows} for name, rows in pf.edges(sample.derived()[0], root=sample.root).items()}


def _of(sample, name=INDEX):
    return _edges(sample)[name]


def _planned(sample, k=1):
    """The planner's part of a task of the first session."""
    return sample.spec["sprints"][0]["sessions"][0]["tasks"][k]


def _add_output(sample, k, path, action="edit", **more):
    _planned(sample, k)["outputs"].append({"path": path, "action": action, **more})


def test_the_read_of_a_file_of_an_earlier_task_gives_a_producer_without_a_typed_dependency(sample):
    sample.index["steps"][0]["reads"].append(_read("docs/parse-notes.md"))
    _planned(sample)["depends_on"] = []
    assert _of(sample) == {FIRST: "uses docs/parse-notes.md"}


def test_the_task_that_closes_a_backlog_item_comes_after_the_task_that_proves_it(sample):
    _write(sample.root, ITEM)
    sample.spec["items"].append({"id": "Q1", "kind": "requirement", "statement": "The rows are sorted.", "tasks": [INDEX],
                                 "source": {"path": ITEM, "part": "# Notes"}})
    _add_output(sample, 0, "planwise/Backlog/Archive/BB-012-SortRows.md", "move", moved_from=ITEM)
    found = _edges(sample)
    assert found[FIRST] == {INDEX: "closes BB-012, which Q1 comes from"} and FIRST not in found[INDEX]


@pytest.mark.parametrize(("change", "closes"), [
    ({"new": "**Status:** COMPLETE"}, True), ({"new": "The rows are complete."}, False), ({"new": "**Status:** INCOMPLETE"}, False), ({}, False)])
def test_an_edit_of_a_backlog_item_closes_it_only_with_a_closed_status(sample, change, closes):
    _write(sample.root, ITEM)
    sample.spec["items"].append({"id": "Q1", "kind": "requirement", "statement": "The rows are sorted.", "tasks": [INDEX],
                                 "source": {"path": ITEM, "part": "# Notes"}})
    _add_output(sample, 0, ITEM)
    sample.task["changes"].append({"kind": "change text", "old": "x", "home": [ITEM], **change})
    assert (INDEX in _edges(sample)[FIRST]) is closes


def test_a_row_of_the_backlog_index_closes_the_item_that_it_names(sample):
    _write(sample.root, ITEM, "planwise/Backlog/00-Index.md")
    sample.spec["items"].append({"id": "Q1", "kind": "requirement", "statement": "The rows are sorted.", "tasks": [INDEX],
                                 "source": {"path": ITEM, "part": "# Notes"}})
    _add_output(sample, 0, "planwise/Backlog/00-Index.md")
    sample.task["changes"].append({"kind": "change text", "old": "| BB-012 | OPEN |", "new": "| BB-012 | COMPLETE |", "home": ["planwise/Backlog/00-Index.md"]})
    assert INDEX in _edges(sample)[FIRST]


def test_a_task_that_shares_nothing_gets_no_producer(sample):
    _planned(sample)["depends_on"] = []
    assert _edges(sample) == {FIRST: {}, INDEX: {}, REPORT: {FIRST: "uses docs/parse-notes.md"}}


def test_two_tasks_that_only_read_one_file_share_nothing(sample):
    for task in (sample.task, sample.index):
        task["steps"][0]["reads"].append(_read("tests/test_parse.py"))
    assert _of(sample) == {}


@pytest.mark.parametrize("use", [
    lambda s: s.index["criteria"][0]["checks"][0].update(reads=["docs/parse-notes.md"]),
    lambda s: s.index["criteria"][0]["checks"].append({"command": "grep -c Row docs/parse-notes.md", "expect": ["= 1"], "fails_on": "today"}),
    lambda s: s.index["criteria"][0]["checks"].append({"command": "grep -rc Row docs", "expect": ["= 1"], "fails_on": "today"}),
    lambda s: s.index["steps"][0].update(runs=[{"command": "cat ./docs/parse-notes.md"}]),
    lambda s: s.index["steps"][0]["reads"].append(_read("docs/")),
    lambda s: s.index["criteria"][0].update(items_from="docs/parse-notes.md ## Row Format"),
    lambda s: s.index.update(claims=[{"kind": "quote", "statement": "x", "source": {"path": "docs/parse-notes.md", "part": "x"}}]),
])
def test_each_place_that_uses_a_file_gives_the_producer(sample, use):
    use(sample)
    assert _of(sample) == {FIRST: "uses docs/parse-notes.md"}


def test_each_file_of_a_list_fact_in_a_command_is_used(sample):
    sample.spec["facts"].append({"id": "files", "kind": "set", "value": ["docs/orchard-guide.md", "docs/parse-notes.md"], "from": "assumption"})
    sample.index["steps"][0]["runs"] = [{"command": "cat {fact:files}"}]
    assert _of(sample) == {FIRST: "uses docs/parse-notes.md"}
    sample.spec["facts"][-1]["value"].pop()
    assert _of(sample) == {}


@pytest.mark.parametrize("command", ["git commit -m 'Add docs/parse-notes.md later'", "echo docs/parse-notes.md", "grep -c docs/parse-notes.md docs/orchard-guide.md"])
def test_a_command_that_only_names_a_file_does_not_use_it(sample, command):
    sample.index["steps"][0]["runs"] = [{"command": command}]
    assert _of(sample) == {}


def test_a_folder_with_other_endings_shares_nothing_with_a_file_below_it(sample):
    _add_output(sample, 0, "docs/", "create", endings=[".json"])
    sample.index["steps"][0]["reads"].append(_read("docs/orchard-guide.md"))
    assert _of(sample) == {}
    _planned(sample, 0)["outputs"][-1]["endings"] = [".json", ".md"]
    assert FIRST in _of(sample)


def test_a_folder_shares_a_file_whose_ending_holds_two_dots(sample):
    _add_output(sample, 0, "types/", "create", endings=[".d.ts"])
    sample.index["steps"][0]["reads"].append(_read("types/row.d.ts"))
    assert FIRST in _of(sample)


def test_two_tasks_that_write_one_file_have_an_order(sample):
    _add_output(sample, 0, "docs/index-notes.md")
    sample.index["steps"][0]["reads"] = []
    sample.index["criteria"] = []
    sample.spec["facts"] = []
    assert _of(sample) == {FIRST: "also writes docs/index-notes.md"}


def test_a_task_that_changes_what_an_earlier_one_reads_comes_later(sample):
    sample.task["steps"][0]["reads"].append(_read("docs/index-notes.md"))
    assert _of(sample) == {FIRST: "changes docs/index-notes.md, which the other task uses first"}


def test_a_moved_file_is_shared_by_its_old_path_too(sample):
    _add_output(sample, 0, "docs/guide.md", "move", moved_from="docs/orchard-guide.md")
    sample.index["steps"][0]["reads"].append(_read("docs/guide.md"))
    assert _of(sample) == {FIRST: "uses docs/guide.md"}


@pytest.mark.parametrize("cite", [
    lambda s: s.index["steps"][0].update(text="Describe {fact:best_key}."),
    lambda s: (s.spec["facts"].append({"id": "told", "kind": "text", "value": "sort by {fact:best_key}"}), s.index["steps"][0].update(text="Do {fact:told}.")),
    lambda s: s.index.update(verdicts=[{"name": "Key", "words": "best_key"}]),
])
def test_a_cited_fact_of_an_earlier_task_gives_the_producer(sample, cite):
    sample.spec["facts"].append({"id": "best_key", "kind": "handoff", "made_by": f"{FIRST} step 1", "command": "cat key.txt", "counted": "text: the key"})
    assert _of(sample) == {}
    cite(sample)
    assert _of(sample) == {FIRST: "cites the fact best_key"}


def test_a_value_that_an_earlier_task_moves_gives_the_producer(sample):
    sample.spec["facts"].append({"id": "src_size", "kind": "measured", "command": "wc -c docs/orchard-guide.md", "counted": "The bytes"})
    sample.index["steps"][0]["text"] = "Write {fact:src_size} bytes."
    assert _of(sample) == {}
    _add_output(sample, 0, "docs/orchard-guide.md")
    assert _of(sample) == {FIRST: "cites the fact src_size, which that task moves"}


def test_the_caller_of_a_new_name_comes_after_the_task_that_makes_the_name(sample):
    sample.task["changes"][0]["wired_at"] = [f"{INDEX}: src/orchard/index.py index_rows"]
    assert _of(sample) == {FIRST: "adds the call of parse_rows(text)"}


def test_a_task_that_writes_the_file_of_a_caller_comes_after_the_new_name(sample):
    _add_output(sample, 1, "src/orchard/index.py")
    sample.task["claims"] = []
    assert _of(sample) == {FIRST: "writes src/orchard/index.py, which calls parse_rows(text)"}


@pytest.mark.parametrize("kind", ["number", "port", "temp name", "scratch", "git index"])
def test_a_shared_name_gives_an_order(sample, kind):
    for task, name in ((sample.task, "Row checks"), (sample.index, "Row  checks")):
        task["takes"] = [{"kind": kind, "name": name, "freed_in": 1}]
    assert _of(sample) == {FIRST: f"takes the {kind} Row checks too"}
    sample.index["takes"][0]["name"] = "Page checks"
    assert _of(sample) == {}
    sample.index["takes"][0].update(name="Row checks", kind="number" if kind != "number" else "port")
    assert _of(sample) == {}


@pytest.mark.parametrize(("one", "two", "cause"), [
    (("number", "decision ids"), ("number", "the table of  decisions"), "takes the number decision ids too"),
    (("number", "decision ids"), ("number", "row ids"), None),
    (("scratch", "work/{fact:folder}"), ("temp name", "work/rows/a.txt"), "takes the temp name work/rows/a.txt, and the other one the scratch work/{fact:folder}"),
    (("temp name", "work/rows/a.txt"), ("scratch", "./work/rows/"), "takes the scratch ./work/rows/, and the other one the temp name work/rows/a.txt"),
    (("scratch", "work/rows"), ("temp name", "work/rows-old/a.txt"), None), (("scratch", "8080"), ("port", "8080"), None)])
def test_two_takes_that_collide_give_an_order(sample, one, two, cause):
    sample.spec["facts"].append({"id": "folder", "kind": "value", "value": "rows", "from": "assumption"})
    _planned(sample)["depends_on"] = []
    for task, (kind, name) in ((sample.task, one), (sample.index, two)):
        task["takes"] = [{"kind": kind, "name": name, "freed_in": 1}]
    assert _of(sample) == ({FIRST: cause} if cause else {})


def test_the_tree_of_a_run_can_come_from_a_fact(sample):
    sample.spec["facts"].append({"id": "part", "kind": "value", "value": "docs", "from": "assumption"})
    sample.index["takes"] = [{"kind": "whole tree run", "name": "the whole tree of {fact:part}"}]
    assert _of(sample) == {FIRST: "runs over the whole tree"}


def test_a_run_over_the_whole_tree_comes_after_each_task_that_writes_and_before_the_next_one(sample):
    sample.index["criteria"][0]["checks"].append({"command": "git status --porcelain", "expect": ["empty"], "fails_on": "today"})
    sample.index["takes"] = [{"kind": "whole tree run", "name": "the whole tree"}]
    found = _edges(sample)
    assert found[INDEX] == {FIRST: "runs over the whole tree"}
    assert found[REPORT][INDEX] == "writes into the tree that the other task runs over first"


def test_a_whole_run_that_derive_finds_gives_one_cause(sample):
    sample.index["criteria"][0]["checks"].append({"command": "python -m pytest", "expect": ["exit 0"], "fails_on": "today"})
    assert _of(sample) == {FIRST: "runs over the whole tree"}


def test_a_run_over_another_repository_shares_nothing_with_the_files_of_this_one(sample):
    sample.index["takes"] = [{"kind": "whole tree run", "name": "the whole tree of vendor/press"}]
    assert _of(sample) == {}


def _wire(sample, line="from orchard import ledger\n"):
    """A test that imports a module which the first task edits."""
    _write(sample.root, "src/orchard/ledger.py", "src/orchard/__init__.py")
    (sample.root / "src/orchard/ledger.py").write_text("ROWS = 1\n", encoding="utf-8")
    (sample.root / "tests/test_ledger.py").write_text(line, encoding="utf-8")
    _add_output(sample, 0, "src/orchard/ledger.py")
    sample.index["criteria"][0]["checks"].append({"command": "python -m pytest tests/test_ledger.py", "expect": ["exit 0"], "fails_on": "today"})


def test_the_run_of_a_test_that_imports_an_edited_file_gives_the_producer(sample):
    _wire(sample)
    assert _of(sample) == {FIRST: "uses tests/test_ledger.py, which reads src/orchard/ledger.py"}


def test_a_test_that_does_not_read_the_edited_file_gives_none(sample):
    _wire(sample, "import json\n")
    assert _of(sample) == {}


def test_the_readers_are_asked_once_for_each_edited_file_and_never_without_a_later_use(sample, monkeypatch):
    asked, real = [], impact_search.readers
    monkeypatch.setattr(impact_search, "readers", lambda path, **more: asked.append(path) or real(path, **more))
    spec = sample.derived()[0]
    pf.edges(spec, root=sample.root)
    assert asked == []
    _wire(sample)
    _add_output(sample, 1, "src/orchard/ledger.py")
    spec = sample.derived()[0]
    pf.edges(spec, root=sample.root)
    assert asked == ["src/orchard/ledger.py"]


def test_a_new_session_of_an_old_plan_gets_the_old_task_that_writes_its_file(sample):
    late = {**sample.spec["sprints"][0]["sessions"][1], "number": 3, "spec_version": 2}
    old = make_spec()
    old["sprints"][0]["sessions"].append(late)
    sample.spec, sample.files = old, {"S01-03": sample.files["S01-02"]}
    sample.files["S01-03"]["items"][0]["tasks"] = ["QZX-S01-03-01"]
    path = old["sprints"][0]["sessions"][0]["tasks"][0]["outputs"][0]
    sample.report["steps"][0]["reads"] = [_read(path)]
    found = _edges(sample)
    assert found == {"QZX-S01-03-01": {FIRST: f"uses {path}"}}


@pytest.mark.parametrize("spec", [make_spec(), dict(make_spec(), spec_version=1), {}, None, [], {"spec_version": 2}])
def test_a_plan_without_a_session_of_version_2_has_no_edges(spec, tmp_path):
    before = copy.deepcopy(spec)
    assert pf.edges(spec, root=tmp_path) == {} and spec == before


def test_the_result_is_plain_data_and_the_spec_stays_as_it_is(sample):
    spec = sample.derived()[0]
    before = copy.deepcopy(spec)
    found = pf.edges(spec, root=sample.root)
    assert json.loads(json.dumps(found)) == found and spec == before


def _closing(sample, path, new):
    """The first task changes a line of a file, and the second one covers an item from the backlog item BB-012."""
    _write(sample.root, ITEM, *([] if (sample.root / path).exists() else [path]))
    sample.spec["items"].append({"id": "Q1", "kind": "requirement", "statement": "The rows are sorted.", "tasks": [INDEX],
                                 "source": {"path": ITEM, "part": "# Notes"}})
    if path != "src/orchard/parse.py":
        _add_output(sample, 0, path)
    sample.task["changes"].append({"kind": "change text", "old": "x", "new": new, "home": [path]})
    return INDEX in _edges(sample)[FIRST]


@pytest.mark.parametrize(("path", "new", "closes"), [
    ("src/orchard/parse.py", "parse_rows(text)  # BB-012 stays open until its parser is COMPLETE", False),
    ("planwise/Plans/00-Index-Plans.md", "| BB-012 | COMPLETE |", False),
    ("planwise/Backlog/BB-013-ReadRows.md", "It needs BB-012, which is COMPLETE.", False),
    ("planwise/Backlog/00-Index-Backlog.md", "| BB-013 | COMPLETE | after BB-012 |", False),
    ("planwise/Backlog/00-Index-Backlog.md", "| BB-012 | Complete |", True),
    ("planwise/Backlog/00-Index-Backlog.md", "| BB-012 | The rows are complete |", False),
    ("planwise/Backlog/00-Index-Backlog.md", "| [BB-012](BB-012-SortRows.md) | Sort | **COMPLETE** (2026-01-02) |", True),
    ("planwise/Backlog/00-Index-Backlog.md", "| BB-012 | Complete the parser | OPEN |", False),
    ("planwise/Backlog/00-Index-Backlog.md", "BB-011 and BB-012 are COMPLETE", False),
    (ITEM, "**Status:** Complete", True), (ITEM, "status: closed", True), (ITEM, "| Status | Complete (2026-01-02) |", True),
    (ITEM, "**Status:** Incomplete", False), (ITEM, "**Status:** Open until complete", False), (ITEM, "The status is complete.", False)])
def test_only_a_status_in_the_item_or_the_index_closes_an_item(sample, path, new, closes):
    assert _closing(sample, path, new) is closes


def test_the_narrow_search_finds_each_write_that_a_use_shares(tmp_path):
    keys = [".", "docs", "docs/a.md", "docs/sub/a.md", "docs2/a.md", "../x/a.md", "/abs/a.md", "/abs", "src/a.py"]
    rows = [(str(k), plan_edges.Out(plan_edges.Write(str(k), key, "new"), key, ())) for k, key in enumerate(keys)]
    near, met = plan_edges._near(rows), 0
    for key in [*keys, "docs/*.md", "docs/**", "docs/sub", "..", "/"]:
        use = plan_edges.Use(plan_edges._whole(key), key)
        found = [row for row in rows if plan_edges._shares(use, row[1], tmp_path)]
        assert [row for row in near(key) if plan_edges._shares(use, row[1], tmp_path)] == found, key
        met += len(found)
    assert met > 15 and len(near("docs/a.md")) == 2


def test_a_custom_index_of_the_backlog_counts_too(sample):
    sample.config["project"] = {"index_files": {"backlog": "Todo.md"}}
    _closing(sample, "planwise/Backlog/Todo.md", "| BB-012 | COMPLETE |")
    spec = sample.derived()[0]
    causes = plan_edges.causes_of(spec, list(pf._walk(spec, sample.config, sample.root)), sample.root, sample.config)
    assert INDEX in {cause.task for cause in causes[FIRST]}


@pytest.mark.parametrize(("path", "typed"), [("src/orchard/index.py", "{fact:main}"), ("Outputs/run.py", "Outputs/run.py")], ids=["a fact", "the own folder"])
def test_a_caller_is_found_by_each_spelling_of_its_file(sample, path, typed):
    sample.spec["facts"].append({"id": "main", "kind": "name", "value": "src/orchard/index.py"})
    _add_output(sample, 1, path, "edit" if typed != path else "create")
    sample.task["changes"][0]["wired_at"] = [typed]
    sample.task["claims"] = []
    assert _of(sample) == {FIRST: f"writes {path}, which calls parse_rows(text)"}


def test_a_source_that_a_fact_names_gives_the_producer(sample):
    sample.spec["facts"].append({"id": "notes", "kind": "name", "value": "docs/parse-notes.md"})
    sample.index["criteria"][0]["items_from"] = "{fact:notes} ## Row Format"
    assert _of(sample) == {FIRST: "uses docs/parse-notes.md"}


def test_the_calls_of_a_build_share_one_search(sample, monkeypatch):
    _wire(sample)
    spec, made, real = sample.derived()[0], [], impact_search._Index
    monkeypatch.setattr(impact_search, "_Index", lambda *args: made.append(args) or real(*args))
    alone = pf.edges(spec, root=sample.root), pf.to_core(spec, sample.root)
    assert len(made) == 2
    shared = {}
    assert (pf.edges(spec, root=sample.root, shared=shared), pf.to_core(spec, sample.root, shared=shared)) == alone
    pf.resolve(spec, sample.config, sample.root, shared=shared)
    assert len(made) == 3
    (sample.root / "tests/test_ledger.py").write_text("import json\n", encoding="utf-8")
    assert pf.edges(spec, root=sample.root)[INDEX] == [], "a call without it reads the files of today"


@pytest.mark.parametrize("wrong", [7, "x", [7], {"x": 1}, None], ids=["number", "text", "list", "object", "null"])
def test_no_value_of_a_wrong_form_ends_in_a_traceback(sample, wrong):
    sample.task["takes"] = [{"kind": "number", "name": "Rows"}]
    sample.task["effects"] = [{"step": 1, "kind": "hook", "target": "docs/x.md"}]
    sample.spec["items"][0]["source"] = {"path": ITEM, "part": "x"}
    spec = sample.merged()
    places = {tuple("" if isinstance(key, int) else key for key in at): at for at in base._fields_of(spec)}
    for at in places.values():
        one = copy.deepcopy(spec)
        above = one
        for key in at[:-1]:
            above = above[key]
        above[at[-1]] = wrong
        tasks = list(pf._walk(one, sample.config, sample.root))
        plan_edges.causes_of(one, tasks, sample.root, sample.config, imports=False)


@pytest.mark.parametrize("value", ["docs/index-notes.md", ["docs/orchard-guide.md", "docs/index-notes.md"]], ids=["text", "list"])
def test_a_fact_whose_command_reads_the_files_of_another_fact_gives_their_writer(sample, value):
    sample.spec["facts"] += [{"id": "listed", "kind": "set" if isinstance(value, list) else "name", "value": value, "from": "assumption"},
                             {"id": "lines", "kind": "measured", "value": 3, "command": "cat {fact:listed} | wc -l", "counted": "lines of the notes"}]
    sample.report["steps"][0]["text"] = "Write {fact:lines} rows and {fact:row_limit} at most."
    assert _of(sample, REPORT)[INDEX] == "cites the fact lines, which that task moves"
    sample.spec["facts"][-2]["value"] = "docs/orchard-guide.md" if isinstance(value, str) else ["docs/orchard-guide.md"]
    assert INDEX not in _of(sample, REPORT)


@pytest.mark.parametrize("value", ["docs/index-notes.md", ["docs/orchard-guide.md", "docs/index-notes.md"]], ids=["text", "list"])
@pytest.mark.parametrize("place", [lambda s: s.report["criteria"][0], lambda s: s.report["criteria"][0]["checks"][0]], ids=["items_from", "expect_from"])
def test_a_source_field_that_names_the_files_of_a_fact_gives_their_writer(sample, place, value):
    sample.spec["facts"].append({"id": "listed", "kind": "set" if isinstance(value, list) else "name", "value": value, "from": "assumption"})
    place(sample)["expect_from" if "command" in place(sample) else "items_from"] = "{fact:listed}"
    assert _of(sample, REPORT)[INDEX] == "uses docs/index-notes.md"


INDEX_FILE = "planwise/Backlog/00-Index-Backlog.md"


@pytest.mark.parametrize(("path", "new", "closes"), [
    *((ITEM, f"**Status:** {text}", closes) for text, closes in [
        ("Complete - merged", True), ("Complete, merged", True), ("Complete: merged", True), ("Complete. It is merged.", True), ("**COMPLETE** \u2014 merged", True), ("_Complete_", True),
        ("Closed 2026-01-02", True), ("Closed rows", False), ("Closed-loop rows", False), ("Closed **rows**", False), ("Completed", False)]),
    (ITEM, "The rows are COMPLETE when sorted", False), (ITEM, "COMPLETE", False),
    (INDEX_FILE, "| BB-012 | Sort | Complete - merged |", True), (INDEX_FILE, "| BB-012 | Sort | OPEN | COMPLETE parser first |", False),
    (INDEX_FILE, "| BB-012 | Sort | OPEN | Complete, says the owner |", False), (INDEX_FILE, "| BB-012 Sort the rows | COMPLETE |", True),
    (INDEX_FILE, "| BB-013 | COMPLETE |\n\nBB-012 follows, which is COMPLETE", False), (INDEX_FILE, "| Rows | COMPLETE | needs BB-012 |", False)])
def test_the_status_alone_closes_an_item(sample, path, new, closes):
    assert _closing(sample, path, new) is closes


@pytest.mark.parametrize(("path", "today", "old", "new", "closes"), [
    (ITEM, "**Status:** OPEN\n", "OPEN", "COMPLETE", True), (ITEM, "**Status:** OPEN\n\nThe rows are OPEN.\n", "are OPEN", "are COMPLETE", False),
    (ITEM, "**Status:** COMPLETE\n\nSort.\n", "Sort.", "Sort all.", False),
    (INDEX_FILE, "| ID | Title | Status | Note |\n|---|---|---|---|\n| BB-012 | Sort | OPEN | - |\n", "Sort | OPEN", "Sort | COMPLETE", True),
    (INDEX_FILE, "| ID | Title | Status | Note |\n|---|---|---|---|\n| BB-012 | Sort | Waits | - |\n", "| BB-012 | Sort | Waits | - |", "| BB-012 | Sort | Waits | Complete |", False),
    (INDEX_FILE, "| ID | Status |\n|---|---|\n| BB-012 | COMPLETE |\n| BB-013 | OPEN |\n", "BB-013 | OPEN", "BB-013 | COMPLETE", False)])
def test_a_change_of_a_part_of_a_line_is_read_in_its_file(sample, path, today, old, new, closes):
    _closing(sample, path, new)
    (sample.root / path).write_text(today, encoding="utf-8")
    sample.task["changes"][-1]["old"] = old
    assert (INDEX in _edges(sample)[FIRST]) is closes


@pytest.mark.parametrize("place", ["path", "reads"])
def test_each_member_of_a_list_fact_in_a_read_gives_its_writer(sample, place):
    sample.spec["facts"].append({"id": "files", "kind": "set", "value": ["docs/orchard-guide.md", "docs/parse-notes.md"], "from": "assumption"})
    _planned(sample)["depends_on"] = []
    if place == "path":
        sample.index["steps"][0]["reads"].append(_read("{fact:files}"))
    else:
        sample.index["criteria"][0]["checks"][0]["reads"].append("{fact:files}")
    assert _of(sample) == {FIRST: "uses docs/parse-notes.md"}
    sample.spec["facts"][-1]["value"].pop()
    assert _of(sample) == {}


def test_a_list_fact_inside_a_path_gives_one_path_for_each_member():
    up = {"plan": {"facts": [{"id": "names", "value": ["a", "b c"]}, {"id": "dir", "value": "docs"}, {"id": "none", "value": []}]}}
    assert plan_edges.paths_of(" {fact:dir}/{fact:names}.md ", up) == ["docs/a.md", "docs/b c.md"]
    assert plan_edges.paths_of("{fact:none}", up) == ["{fact:none}"] and plan_edges.paths_of(" ", up) == []


def _takes_too(sample, *numbers):
    for number in numbers:
        sample.files["S01-01"]["tasks"][number]["takes"] = [{"kind": "port", "name": "8080"}]


def test_a_shared_name_gives_way_to_the_order_that_a_need_gives(sample):
    _planned(sample)["depends_on"] = []
    _takes_too(sample, 0, 1)
    assert _edges(sample)[INDEX] == {FIRST: "takes the port 8080 too"}
    _closing(sample, ITEM, "**Status:** COMPLETE")
    found = _edges(sample)
    assert found[FIRST] == {INDEX: "closes BB-012, which Q1 comes from"} and found[INDEX] == {}


@pytest.mark.parametrize(("command", "needs"), [
    ("test ! -e f.md", False), ("rm -f f.md", False), ("rm f.md", False), ("ls f.md", False), ("git status --porcelain --untracked-files=all -- f.md", False), ("[ -s f.md ]", False),
    ("cat f.md", True), ("wc -l < f.md", True), ("cat f.md | wc -l", True), ("test -f f.md && cat f.md", True), ("test -f f.md && cat f.md || true", False),
    ("[ ! -e f.md ] || cat f.md", False), ("! test -f f.md || cat f.md", False), ("test ! -f f.md && cat f.md || true", False), ("test -f f.md || cat f.md", True),
    ("if test -f f.md; then cat f.md; fi", False), ("if [ -f f.md ]; then cat f.md; else echo none; fi", False), ("if [ ! -f f.md ]; then cat f.md; fi", True), ("if [ -f f.md ]; then echo; else cat f.md; fi", True),
    ("if [ -f f.md ]; then if true; then cat f.md; else cat f.md; fi; fi", False), ("if true; then if [ -f f.md ]; then echo; else cat f.md; fi; fi", True),
    ("test -f f.md && { cat f.md; echo x; }; true", False), ("(test -f f.md && cat f.md) || true", False), ("(cat f.md) || true", False), ("cat f.md || true", False), ("cat f.md || exit 1", True),
    ("cat f.md; true", True), ("test -f f.md || exit 0; cat f.md", False), ("test -f f.md || exit 1; cat f.md", True), ("n=$(cat f.md || echo 0)", False), ("n=$(cat f.md)", True),
    ("if test -f f.md; then n=$(cat f.md); fi", False), ("bash -c 'test -f f.md && cat f.md || true'", False), ("bash -c 'cat f.md'", True), ("find f.md -exec cat {} +", True),
    ("test -d docs && cat f.md || true", False), ("test -d docs && cat f.md", True), ("cd docs && cat ../f.md", True), ("while test -f f.md; do cat f.md; done", False), ("until test -f f.md; do cat f.md; done", True)])
def test_a_command_needs_a_file_only_when_it_cannot_do_without_it(sample, command, needs):
    up = list(pf._walk(sample.derived()[0], sample.config, sample.root))[1][2]
    assert plan_edges.opens_file(command, "f.md", {"command": command}, up) is needs


def _whole_runs(sample):
    sample.index["takes"] = [{"kind": "whole tree run", "name": "the whole tree"}]


def _same_log(sample):
    _write(sample.root, "CHANGELOG.md")
    for k in (0, 1):
        _add_output(sample, k, "CHANGELOG.md")


def _next_numbers(sample):
    for task in (sample.task, sample.index):
        task["takes"] = [{"kind": "number", "name": "Row checks"}]


@pytest.mark.parametrize(("share", "cause"), [(_whole_runs, "runs over the whole tree"), (_same_log, "also writes CHANGELOG.md"), (_next_numbers, "takes the number Row checks too")], ids=["tree", "write", "number"])
def test_a_cause_that_keeps_two_tasks_apart_follows_the_close_of_an_item(sample, share, cause):
    _planned(sample)["depends_on"] = []
    share(sample)
    assert _of(sample) == {FIRST: cause}
    _closing(sample, ITEM, "**Status:** COMPLETE")
    found = _edges(sample)
    assert found[FIRST] == {INDEX: "closes BB-012, which Q1 comes from"} and found[INDEX] == {}
    sample.index["steps"][0]["reads"].append(_read("docs/parse-notes.md"))
    assert "uses docs/parse-notes.md" in _edges(sample)[INDEX][FIRST], "a need stays"


@pytest.mark.parametrize(("command", "needs"), [
    ("if (Test-Path f.md) { Get-Content f.md }", False), ("if (Test-Path f.md) { 'x' } else { Get-Content f.md }", False), ("if (-not (Test-Path f.md)) { exit 0 }; Get-Content f.md", False), ("if (!(Test-Path f.md)) {\n  return\n}\nGet-Content f.md", False),
    ("try { Get-Content f.md } catch { 'none' }", False), ("try { 'x' } catch { Get-Content f.md }", False), ("if ($a)\n{\n  Get-Content f.md\n}\nelseif ($b) { cat f.md }", False), ("$n = if (Test-Path f.md) { (Get-Content f.md).Count } else { 0 }", False),
    ("Get-Content f.md -ErrorAction SilentlyContinue", False), ("(Get-Content f.md -ea Ignore).Count", False), ("if (ls docs | Where-Object { $_.Length }) { Get-Content f.md }", False), ("if (Test-Path f.md) { python x.py f.md; if ($LASTEXITCODE) { exit 1 } }", False),
    ("foreach ($a in 1, 2) { if (Test-Path f.md) { Get-Content f.md } }", False),
    ("Get-Content f.md", True), ("Get-Content f.md -ErrorAction Stop", True), ("if (Test-Path f.md) { 'x' }; Get-Content f.md", True), ("if (-not (Test-Path f.md)) { exit 1 }; Get-Content f.md", True), ("if ($a) { 'x' } else { 'y' }\nGet-Content f.md", True),
    ("try { 'x' } catch { 'y' } finally { Get-Content f.md }", True), ("foreach ($a in 1, 2) { Get-Content f.md }", True), ("if ($a) { exit 0 }; try { 'x' } catch { 'y' }; Get-Content f.md", True)])
def test_a_command_of_powershell_needs_a_file_only_outside_of_a_condition(sample, command, needs):
    up = list(pf._walk(sample.derived()[0], sample.config, sample.root))[1][2]
    assert plan_edges.opens_file(command, "f.md", {"command": command, "shell": "powershell"}, up) is needs


@pytest.mark.parametrize(("command", "found"), [
    ("cd web && npm run build", True), ("pushd web && make && popd", True), ("(cd web && cargo build)", True), ("cd web; make all", True), ("cd web && npm run build --mode=prod > ../work/log.txt", True), ("cd web && make && cd ..", True),
    ("cd web && echo ok", False), ("cd web && mkdir out", False), ("cd web", False), ("cd tools && make", False), ("cd web && cat page.md", False), ("cd web && python ../tools/x.py", False), ("cd web && make && cat ../docs/orchard-guide.md", False),
    ("cd web && docker build .", True), ("cd web && docker compose up -d", True), ("cd web && git add -A && npm run build", True), ("cd web && rm -rf dist/old && cargo build", True), ("cd web && go vet ./...", True),
    ("cd web && git branch --show-current", False), ("cd web && git tag", False), ("cd web && git remote -v", False), ("cd web && which node", False), ("cd web && npm --version", False), ("cd web && npm -v", False), ("cd web && go version", False),
    ("cd web && vite build", True), ("cd web && npx next build", True), ("cd web && python -m build", True), ("cd web && node --test", True), ("cd web && npx playwright test", True), ("cd web && docker-compose build", True),
    ("cd web && git commit -m test", False), ("cd web && echo build", False), ("cd web && gh run view build", False), ("cd web && mkdir build", False), ("cd web; Move-Item build dist", False), ("cd web && du build", False), ("cd web && npx webpack", True), ("cd web && npx webpack --mode production", True), ("cd web && npx webpack info", False), ("cd web && uv build", True), ("cd web && mv build dist", False), ("cd web && cat build", False), ("cd web && tar -cf ../a.tar test", False),
    ("cd web && gh pr list", False), ("cd web && docker ps", False), ("cd web; Write-Output ok", False)])
def test_a_program_in_a_folder_waits_for_the_files_of_this_folder(sample, command, found):
    _planned(sample)["depends_on"] = []
    _add_output(sample, 0, "web/app.js", "create")
    sample.index["steps"][0]["runs"] = [{"command": command}]
    assert _of(sample) == ({FIRST: "uses web/app.js"} if found else {})


@pytest.mark.parametrize(("command", "needs"), [
    ("try { Get-Content f.md -ErrorAction Stop } catch { exit 1 }", True), ("try { Get-Content f.md } catch { throw }", True), ("try { python tools/x.py f.md } catch { Write-Error $_; exit 1 }", True), ("try { Get-Content f.md } finally { 'x' }", True),
    ("if (Test-Path f.md) { Get-Content f.md } else { exit 1 }", True), ("if (-not (Test-Path f.md)) { throw 'none' } else { Get-Content f.md }", True), ("if ($a) { Get-Content f.md } elseif ($b) { exit 2 } else { throw }", True),
    ("try {\n  Get-Content f.md\n}\ncatch {\n  exit 1\n}", True), ("try { if ($a) { 'x' } else { exit 1 }; Get-Content f.md } catch { exit 1 }", True),
    ("try { Get-Content f.md } catch { exit 0 }", False), ("try { Get-Content f.md } catch { Write-Output 'throw' }", False), ("try { Get-Content f.md } catch { if ($a) { exit 1 } }", False), ("try { Get-Content f.md } catch [IOException] { 'x' } catch { exit 1 }", False),
    ("if (Test-Path f.md) { Get-Content f.md } else { exit 0 }", False), ("if ($a) { Get-Content f.md } elseif ($b) { 'x' } else { exit 1 }", False), ("if (Test-Path f.md) { Get-Content f.md }; if ($a) { exit 1 }", False),
    ("try { if (Test-Path f.md) { Get-Content f.md } } catch { exit 1 }", False), ("try { try { Get-Content f.md } catch { throw } } catch { 'x' }", False), ("try { Get-Content f.md -ErrorAction Ignore } catch { exit 1 }", False),
    ("try { Remove-Item f.md } catch { exit 1 }", False), ("try { Test-Path f.md } catch { exit 1 }", False), ("try{Get-ChildItem f.md}catch{exit 1}", False), ("try { 'x'; Remove-Item f.md } catch [IOException] { exit 1 }", False),
    ("if ($a) { 'x' } else { try { Test-Path f.md } catch { throw } }", False), ("try { Remove-Item f.md } finally { Get-Content f.md }", True), ("try{Get-Content f.md}catch{exit 1}", True), ("try { Remove-Item f.md; Get-Content f.md } catch { exit 1 }", True)])
def test_a_block_whose_other_way_fails_the_step_needs_its_file(sample, command, needs):
    up = list(pf._walk(sample.derived()[0], sample.config, sample.root))[1][2]
    assert plan_edges.opens_file(command, "f.md", {"command": command, "shell": "powershell"}, up) is needs
