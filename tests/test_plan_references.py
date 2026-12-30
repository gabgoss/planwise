"""Tests for scripts/plan_references.py: counts, lists, owners, readers and sizes that a text takes from the plan."""

import copy
import json
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import plan_fields as pf
import scaffold_plan as sp
import test_plan_fields as base
from test_plan_fields import _one, _write, make_spec

# pytest finds a fixture by its name in the module of the test.
sample = base.sample


class Texts:
    """The spec of the sample behind `derive`, and the text of each reference in one of its tasks."""

    def __init__(self, sample):
        self.root = sample.root
        self.spec, errors = sample.derived()
        assert errors == []
        self.tasks = sp._plan_tasks(self.spec)

    def of(self, name, task=0, command=False):
        return pf.substitute(f"{{{name}}}", self.spec, None if task is None else self.tasks[task], command, root=self.root)

    def __call__(self, name, task=0, command=False):
        text, errors = self.of(name, task, command)
        assert errors == []
        return text


@pytest.fixture
def texts(sample):
    sample.spec["facts"] += [
        {"id": "crops", "kind": "set", "value": ["pear", "plum"], "from": "assumption"},
        {"id": "marks", "kind": "words", "from": "assumption", "made_by": "QZX-S01-01-02",
         "outcomes": [{"value": "PASS: exit 0", "then": "this task goes on"}, {"value": "FAIL", "then": "stop, and report it"}]}]
    sample.files["S01-02"]["facts"].append({"id": "boxes", "kind": "set", "value": ["a", "b", "c"], "from": "assumption"})
    sample.report["criteria"][0]["items"] = ["pear", "plum", "fig"]
    sample.report["outputs"][0]["holds"] += [{"kind": "column", "name": name, "from": "step 1"} for name in ("Crop", "Row", "Id")]
    sample.report["outputs"][0]["rows"] = ["Crop: items of C1", "Row: >= 1", "Id: = {fact:row_size}"]
    return Texts(sample)


def test_the_count_of_the_criteria_is_the_one_of_the_task(sample):
    sample.task["criteria"] += [dict(copy.deepcopy(sample.task["criteria"][0]), id=f"C{k}") for k in range(3, 7)]
    sample.task["steps"][1]["text"] = "Check the {count:criteria} criteria."
    texts = Texts(sample)
    assert pf.substitute(texts.tasks[0]["steps"][1]["text"], texts.spec, texts.tasks[0]) == ("Check the 6 criteria.", [])


@pytest.mark.parametrize(("name", "count", "members"), [
    ("criteria", "2", "C1, C2"), ("checks", "2", "C1.1, C2.1"), ("steps", "2", "1, 2"), ("outputs", "2", "src/orchard/parse.py, docs/parse-notes.md"),
    ("tasks", "3", "QZX-S01-01-01, QZX-S01-01-02, QZX-S01-02-01"), ("tasks of S01-01", "2", "QZX-S01-01-01, QZX-S01-01-02"), ("tasks of S01", "3", "QZX-S01-01-01, QZX-S01-01-02, QZX-S01-02-01"),
    ("sessions", "2", "QZX-S01-01, QZX-S01-02"), ("sessions of S01", "2", "QZX-S01-01, QZX-S01-02"), ("items of decision", "1", "D1"), ("items of exit criterion", "0", "none"),
    ("members of crops", "2", "pear, plum"), ("members of marks", "2", "PASS, FAIL")])
def test_the_length_and_the_members_of_a_list(texts, name, count, members):
    assert (texts(f"count:{name}"), texts(f"list:{name}")) == (count, members)
    if members != "none":
        assert texts(f"list:{name}", command=True) == members.replace(", ", " ")


def test_the_rows_of_a_table(texts):
    assert (texts("count:rows of Crop", 2), texts("list:rows of Crop", 2)) == ("3", "pear, plum, fig")
    _one(texts.of("count:rows of Row", 2)[1], "at least 1")
    _one(texts.of("count:rows of Id", 2)[1], "{fact:row_size}")
    _one(texts.of("count:rows of Crop", 0)[1], "rows of Crop")


def test_a_short_id_of_the_own_session_counts(texts):
    assert texts("count:members of boxes", 2) == "3" and texts("list:items of requirement", 2) == "N1"
    assert texts("count:members of S01-02.boxes", 0) == "3"
    _one(texts.of("count:members of boxes", 0)[1], "no fact boxes")


@pytest.mark.parametrize("name", ["count:criterions", "list:", "count:items", "count:items of thing", "count:members of nothing", "count:tasks of S09", "count:rows of Id",
                                  "owner:docs/no-notes.md", "owner:X9", "readers:docs/no-notes.md", "size:docs/no-notes.md", "size:S09", "lines:docs/no-notes.md", "lines:D1"])
@pytest.mark.parametrize("command", [False, True])
def test_a_reference_that_names_nothing_is_an_error(texts, name, command):
    text, errors = texts.of(name, command=command)
    assert text == f"{{{name}}}"
    _one(errors, text, "names nothing")
    if name.startswith(("count", "list")):
        assert "criteria, checks, steps, outputs, tasks, sessions" in errors[0]


def test_a_list_of_the_task_needs_a_task(texts):
    _one(texts.of("count:criteria", None)[1], "names nothing", "the text of a task")
    assert texts("count:tasks", None) == "3"


def test_the_error_of_a_command_prints_the_references(texts):
    _one(texts.of("counts", command=True)[1], "{count:<list>}", "{list:<list>}", "{owner:<item, path or fact>}", "{readers:<path>}", "{size:<task, session, sprint or path>}", "{lines:<path>}")


def test_a_value_that_can_move_has_no_count(sample):
    sample.spec["facts"].append({"id": "found", "kind": "measured", "value": ["a"], "command": "ls docs", "counted": "list: the notes", "on_drift": "substitute"})
    _one(Texts(sample).of("count:members of found")[1], "{fact:found}", "can move")


@pytest.mark.parametrize(("name", "owner"), [
    ("docs/parse-notes.md", "QZX-S01-01-01"), ("./docs/parse-notes.md", "QZX-S01-01-01"), ("D1", "QZX-S01-01-01"), ("marks", "QZX-S01-01-02"), ("docs/index-notes.md", "QZX-S01-01-02")])
def test_the_owner_is_the_task_that_makes_the_thing(texts, name, owner):
    assert texts(f"owner:{name}") == owner


def test_the_task_that_creates_a_file_owns_it_and_a_later_editor_does_not(sample):
    sample.spec["sprints"][0]["sessions"][0]["tasks"][1]["outputs"].append({"path": "docs/parse-notes.md", "action": "edit"})
    sample.index["outputs"].append({"path": "docs/parse-notes.md", "adds_bytes": 9, "size_from": "docs/index-notes.md"})
    spec = sample.merged()
    assert pf.substitute("{owner:docs/parse-notes.md}", spec, root=sample.root) == ("QZX-S01-01-01", [])


def test_an_item_that_another_plan_receives_names_the_receiver(sample):
    sample.spec["items"].append({"id": "F1", "kind": "deferral", "statement": "The export waits.", "owed_to": "CiderPress"})
    assert pf.substitute("{owner:F1}", sample.merged(), root=sample.root) == ("CiderPress", [])


def test_a_path_in_a_fact_can_stand_in_a_reference(sample):
    sample.spec["facts"].append({"id": "notes", "kind": "name", "value": "docs/parse-notes.md", "from": "assumption"})
    sample.files["S01-02"]["facts"].append({"id": "guide", "kind": "name", "value": "docs/index-notes.md", "from": "assumption"})
    texts = Texts(sample)
    assert texts("owner:{fact:notes}") == "QZX-S01-01-01" and texts("owner:{fact:guide}", 2) == "QZX-S01-01-02"


def test_the_readers_are_the_tasks_that_read_the_path(texts):
    assert texts("readers:docs/parse-notes.md") == "QZX-S01-02-01"
    assert texts("readers:docs/index-notes.md") == "QZX-S01-01-02"
    assert texts("readers:src/orchard/parse.py") == "none"
    assert texts("readers:docs") == "QZX-S01-01-01, QZX-S01-01-02, QZX-S01-02-01"


def _limits(sample, size=52_000):
    (sample.root / "docs/index-notes.md").write_bytes((b"x" * 51 + b"\n") * (size // 52))


def test_a_size_is_the_measured_figure_in_tokens(sample):
    _limits(sample)
    texts = Texts(sample)
    assert texts("lines:docs/index-notes.md") == "1000" and texts("size:docs/index-notes.md") == "~20K"
    first, second, third = ([pf.price(texts.spec, session, task, root=sample.root)["total"] for session in texts.spec["sprints"][0]["sessions"] for task in session["tasks"]])
    assert texts("size:QZX-S01-01-02") == texts("size:S01-01-02") == f"~{second / 1000:.0f}K" and second > 10_000
    assert texts("size:S01-01") == f"~{(first + second) / 1000:.0f}K" and texts("size:QZX-S01") == f"~{(first + second + third) / 1000:.0f}K"


def test_a_small_size_keeps_one_decimal(sample):
    _limits(sample, 2_600)
    assert Texts(sample)("size:docs/index-notes.md") == "~1.0K"


def test_the_size_of_a_file_is_the_one_that_the_task_receives(sample):
    _limits(sample, 5_200)
    sample.index["outputs"][0]["adds_bytes"] = "50 lines"
    texts = Texts(sample)
    assert [texts("lines:docs/index-notes.md", task) for task in (0, 1, 2)] == ["100", "100", "150"]
    assert texts("lines:docs/parse-notes.md") == "30" == texts("lines:docs/parse-notes.md", 2)


def test_a_fact_of_words_prints_its_branches_in_the_task_that_makes_it_only(texts):
    branches = "PASS (exit 0): this task goes on; FAIL: stop, and report it"
    assert texts("fact:marks", 1) == branches
    assert texts("fact:marks", 1, command=True) == "PASS FAIL"
    assert texts("fact:marks", 0) == texts("fact:marks", None) == "PASS, FAIL"


def test_the_task_that_returns_the_verdict_makes_its_words(sample):
    sample.spec["facts"].append({"id": "marks", "kind": "words", "from": "assumption", "outcomes": [{"value": "PASS", "then": "this task ends"}]})
    sample.index["verdicts"] = [{"name": "Rows", "words": "marks", "evidence": ["Id"], "recompute": "x"}]
    spec = sample.merged()
    assert [pf.substitute("{fact:marks}", spec, task)[0] for task in sp._plan_tasks(spec)[:2]] == ["PASS", "PASS: this task ends"]


def test_the_fields_copy_records_each_place_of_a_size(sample):
    sample.report["steps"][0]["text"] = "Read {size:docs/index-notes.md} and {lines:docs/index-notes.md}, not {{size:x}}."
    sample.report["steps"].append({"number": 2, "text": "Stay below {size:S01-02} of {size:{fact:row_limit}}."})
    sample.spec["sprints"][0]["purpose"] = "Build it with {size:S01}"
    spec = sample.merged()
    sessions = spec["sprints"][0]["sessions"]
    data = json.loads(pf.session_copy(spec, sessions[1], root=sample.root))
    assert data["sizes"] == [
        {"place": "session.tasks[0].steps[0].text", "of": "docs/index-notes.md"}, {"place": "session.tasks[0].steps[1].text", "of": "S01-02"},
        {"place": "session.tasks[0].steps[1].text", "of": "{fact:row_limit}"}, {"place": "sprint.purpose", "of": "S01"}]
    spec["sprints"][0]["purpose"] = "Build it"
    assert "sizes" not in json.loads(pf.session_copy(spec, sessions[0], root=sample.root))


@pytest.mark.parametrize(("text", "written"), [("{{count:criteria}}", "{count:criteria}"), ("{counted:x}", "{counted:x}"), ("{{size: 4}}", "{size: 4}"),
                                               *((text, text) for text in ("jq '{count: length}' docs/a.json", "{size: 3}", "const {lines: rows} = f()", "{ owner: x }", "{count:\n 1}", "{list: a, readers: b}"))])
@pytest.mark.parametrize("command", [False, True])
def test_a_text_that_is_no_reference_stays(texts, text, written, command):
    if command and text == "{counted:x}":
        return  # a name of a command must be known
    assert pf.substitute(text, texts.spec, texts.tasks[0], command) == (written, [])


def test_the_lint_takes_a_reference_in_a_step(sample):
    sample.task["steps"][1]["text"] = "Run the {count:checks} checks of {owner:docs/parse-notes.md}."
    assert sample.errors() == [] and base._lints(sample) == []


def test_a_plan_of_version_1_gives_its_own_counts(tmp_path):
    _write(tmp_path, "docs/x.md")
    spec = make_spec()
    before, count = copy.deepcopy(spec), len(sp._plan_tasks(spec))
    assert pf.substitute("{count:tasks}", spec, root=tmp_path) == (str(count), [])
    assert spec == before


@pytest.mark.parametrize("wrong", [7, "x", [7], {"x": 1}, None])
def test_a_value_of_a_wrong_form_ends_in_no_traceback(texts, wrong):
    names = ["count:criteria", "count:checks", "list:steps", "list:outputs", "count:rows of Crop", "owner:docs/report.md", "readers:docs/x.md", "size:S01", "size:S01-02-01", "lines:docs/index-notes.md", "count:members of crops", "owner:D1"]
    for key in ("steps", "criteria", "outputs", "verdicts"):
        spec = copy.deepcopy(texts.spec)
        task = sp._plan_tasks(spec)[2]
        task[key] = wrong
        for name in names:
            pf.substitute(f"{{{name}}}", spec, task, root=texts.root)
    for key in ("items", "facts", "sprints"):
        spec = {**copy.deepcopy(texts.spec), key: wrong}
        for name in names:
            pf.substitute(f"{{{name}}}", spec, None, root=texts.root)


def test_a_reference_beside_other_braces_is_written_and_a_fact_in_them_too(texts):
    sizes = pf.substitute("{size: {fact:marks}, n: {count:criteria}}", texts.spec, texts.tasks[0])
    assert sizes == ("{size: PASS, FAIL, n: 2}", [])


@pytest.mark.parametrize(("entries", "owner"), [
    (["writes: docs/"], "QZX-S01-01-01, QZX-S01-01-02"), (["writes: docs"], "QZX-S01-01-01, QZX-S01-01-02"), (["writes: src/"], "QZX-S01-01-01"), (["QZX-S01-01-02", "writes: docs/"], "QZX-S01-01-02, QZX-S01-01-01"),
    (["QZX-S01-02-01"], "QZX-S01-02-01")])
def test_the_owner_of_an_item_is_a_task_and_no_folder(sample, entries, owner):
    sample.spec["items"].append({"id": "Z1", "kind": "decision", "statement": "The notes stay short.", "tasks": entries})
    assert pf.substitute("{owner:Z1}", sample.merged(), root=sample.root) == (owner, [])


def test_a_folder_that_no_task_writes_into_has_no_owner(sample):
    sample.spec["items"].append({"id": "Z1", "kind": "decision", "statement": "The notes stay short.", "tasks": ["writes: maps/"]})
    _one(pf.substitute("{owner:Z1}", sample.merged(), root=sample.root)[1], "{owner:Z1} names nothing", "No task writes into maps/")


def test_a_task_of_version_1_owns_the_folder_that_it_writes_into(sample):
    spec = sample.merged()
    spec["sprints"][0]["sessions"][0]["spec_version"] = 1
    spec["sprints"][0]["sessions"][0]["tasks"][0]["outputs"] = ["docs/parse-notes.md"]
    spec["sprints"][0]["sessions"][0]["tasks"][1]["outputs"] = ["src/orchard/index.py"]
    spec["items"].append({"id": "Z1", "kind": "decision", "statement": "The notes stay short.", "tasks": ["writes: docs/"]})
    assert pf.substitute("{owner:Z1}", spec, root=sample.root) == ("QZX-S01-01-01", [])
