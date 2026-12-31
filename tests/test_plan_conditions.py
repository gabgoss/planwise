"""Tests for scripts/plan_conditions.py: which condition of a template mark holds for a document of a plan."""

import copy
import re
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
SCRIPTS = Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import plan_conditions as pc
import plan_fields as pf
import scaffold_plan as sp
from test_plan_fields import Sample, _git
from test_scaffold_plan import TEMPLATES

TASK_1, TASK_2 = "QZX-S01-01-01", "QZX-S01-01-02"


@pytest.fixture
def sample(tmp_path):
    return Sample(tmp_path)


def held(sample, sprint=0, session=0, task=0, spec=None, **more):
    """The conditions of one document. `sprint`, `session` and `task` are places in the plan, and None stands for a document without one."""
    if spec is None:
        spec, errors = sample.derived()
        assert errors == []
    sprint = None if sprint is None else spec["sprints"][sprint]
    session = None if session is None else sprint["sessions"][session]
    task = None if task is None else session["tasks"][task]
    return pf.conditions(session, task, spec=spec, sprint=sprint, root=sample.root, **more)


def add_sprint(sample, *outputs):
    """A second sprint whose only task writes these paths."""
    late = copy.deepcopy(sample.spec["sprints"][0]["sessions"][1])
    late["number"], late["tasks"][0]["outputs"] = 1, [{"path": path, "action": "edit" if path.startswith("docs/index") else "create"} for path in outputs]
    sample.spec["sprints"].append({**copy.deepcopy(sample.spec["sprints"][0]), "number": 2, "name": "LedgerPrint", "sessions": [late]})
    report = copy.deepcopy(sample.report)
    report["steps"][0].update(covers=[], text="Write the pages.")
    report["outputs"] = [{"path": path, "adds_bytes": "20 lines", "holds": [{"name": "## Pages", "from": "step 1"}]} for path in outputs]
    sample.files["S02-01"] = {"tasks": [report]}
    return report


# ---- each row of the table, with one input that holds and one that does not

def _nothing(sample):
    pass


def _set(name, key, value):
    def change(sample):
        getattr(sample, name)[key] = value
    return change


def _claims(on_drift):
    return _set("index", "claims", [{"kind": "figure", "statement": "Rows", "value": 3, "counted": "rows", "command": "wc -l docs/index-notes.md", "on_drift": on_drift}])


def _change(kind):
    def change(sample):
        sample.index["changes"][0]["kind"] = kind
    return change


def _path(path, key=None, value=None):
    """The second task writes another file."""
    def change(sample):
        for rows in (sample.spec["sprints"][0]["sessions"][0]["tasks"][1], sample.index):
            rows["outputs"][0]["path"] = path
        if key:
            sample.spec["sprints"][0]["sessions"][0]["tasks"][1]["outputs"][0][key] = value
    return change


def _minutes(value, place="checks"):
    def change(sample):
        if place == "checks":
            sample.index["criteria"][0]["checks"][0]["minutes"] = value
        else:
            sample.index["steps"][0]["runs"] = [{"command": "python tools/count.py", "expect": ["exit 0"], "minutes": value}]
    return change


def _target(text):
    return _set("index", "effects", [{"step": 1, "kind": "live", "target": text}])


EFFECT = [{"step": 1, "kind": "delete", "target": "docs/old.md"}]
ROWS = [
    ("changes has any", _nothing, _set("index", "changes", [])),
    ("effects has any", _set("index", "effects", EFFECT), _set("task", "effects", EFFECT)),
    ("claims has any", _claims("halt"), _nothing),
    ("outputs has sql", _path("docs/Rows.SQL"), _path("docs/rows.sql.md")),
    ("outputs has sql", _path("docs/tables/", "endings", [".md", ".sql"]), _path("docs/tables/", "endings", [".md"])),
    ("outputs has sql", _target("database: orchard: crates, shelves"), _target("the database of the rows")),
    ("outputs has sql", _target("`Database: orchard`"), _target("docs/database.md")),
    ("outputs has code", _path("src/orchard/index.py"), _nothing),
    ("outputs has code", _path("src/pages/", "endings", [".py"]), _path("src/pages/", "endings", [".md"])),
    ("changes has copy", _change("copy"), _change("move")),
    *(("changes has move", _change(kind), _change("rename")) for kind in ("move", "copy", "split", "merge", "shorten")),
    ("criteria has full list", lambda s: s.index["criteria"][0].update(items_from="docs/orchard-guide.md ## Ledger"), lambda s: s.index["criteria"][0].update(items=["a"])),
    ("runs has long", _minutes(5.5), _minutes(5)),
    ("runs has long", _minutes("about 12 minutes", "runs"), _minutes("4 to 5 minutes", "runs")),
    ("facts has drift", _claims("halt"), _claims(None)),
]


@pytest.mark.parametrize(("name", "holds", "fails"), ROWS)
def test_a_condition_on_a_task_has_an_input_on_each_side(tmp_path, name, holds, fails):
    for change, expected in ((holds, True), (fails, False)):
        sample = Sample(tmp_path / str(expected))
        change(sample)
        spec = sample.merged()  # a rule of `derive` can refuse a value that the condition must still read
        assert (name in held(sample, task=1, spec=spec)) == expected
        if name != "changes has any" and name not in ("outputs has code", "claims has any"):  # the first task of the sample holds these itself
            assert (name in held(sample, task=None, spec=spec)) == (expected or name in held(sample, task=0, spec=spec))


def test_the_version_is_that_of_the_session_and_without_one_that_of_the_plan(sample):
    spec = sample.derived()[0]
    assert "spec version is 2" in held(sample, spec=spec) and "spec version is 1" not in held(sample, spec=spec)
    spec["spec_version"] = 1
    spec["sprints"][0]["sessions"][0]["spec_version"] = 2
    for place, version in (({}, 2), ({"session": None, "task": None}, 1), ({"session": 1}, 1), ({"sprint": None, "session": None, "task": None}, 1)):
        assert [n for n in (1, 2) if f"spec version is {n}" in held(sample, spec=spec, **place)] == [version]


def test_the_mode_is_that_of_the_session(sample):
    spec = sample.derived()[0]
    for mode in ("DELEGATED", "DIRECT"):
        spec["sprints"][0]["sessions"][0]["mode"] = mode
        assert {name for name in held(sample, spec=spec) if name.startswith("mode")} == {f"mode is {mode}"}
    assert not any(name.startswith("mode") for name in held(sample, session=None, task=None, spec=spec))


def test_the_gates_are_those_of_the_document(sample):
    sample.spec["sprints"][0]["sessions"][1]["gates"] = [{"id": "G1", "before": "session end", "hands": "x", "outcomes": [{"value": "go", "allows": "yes", "then": "go"}]}]
    spec = sample.derived()[0]
    found = [("gates has any" in held(sample, spec=spec, **place)) for place in (
        {"task": None}, {"session": 1, "task": None}, {"session": None, "task": None}, {"sprint": None, "session": None, "task": None})]
    assert found == [False, True, True, True]


def test_the_items_are_those_of_the_plan(sample):
    spec = sample.derived()[0]
    assert "items has any" in held(sample, None, None, None, spec=spec)
    spec["items"] = []
    assert "items has any" not in held(sample, None, None, None, spec=spec)


@pytest.mark.parametrize(("item", "expected"), [
    ({"scope": "S02"}, True), ({"scope": "S02-01"}, True), ({"scope": "QZX-S02-01"}, True), ({"scope": "S01"}, False), ({"scope": "plan"}, False), ({}, False),
    ({"tasks": ["QZX-S02-01-01"]}, True), ({"tasks": [TASK_1]}, False), ({"tasks": [3, "QZX-S02"]}, False),
    ({"source": {"path": "./docs/orchard-guide.md"}}, True), ({"source": {"path": "docs/index-notes.md"}}, False), ({"source": None}, False), ({"scope": 2}, False)])
def test_an_item_is_for_a_sprint_by_its_scope_its_tasks_or_its_source(sample, item, expected):
    add_sprint(sample, "docs/pages.md")
    spec = sample.derived()[0]
    spec["items"] = [{"id": "R9", "kind": "rule", "statement": "x", **item}]
    spec["sprints"][1]["sources"] = [{"path": "docs/orchard-guide.md", "use": "primary", "sections": ["1"], "number": 1}]
    assert ("items has sprint" in held(sample, 1, None, None, spec=spec)) == expected
    assert "items has sprint" not in held(sample, None, None, None, spec=spec)


@pytest.mark.parametrize(("path", "expected"), [("docs/index-notes.md", True), ("./docs/index-notes.md", True), ("docs/pages.md", False), ("Outputs/report.md", False)])
def test_an_output_is_shared_when_another_sprint_writes_it(sample, path, expected):
    add_sprint(sample, "docs/other.md")
    spec = sample.derived()[0]
    spec["sprints"][1]["sessions"][0]["tasks"][0]["outputs"][0]["path"] = path
    for sprint in (0, 1):
        assert ("outputs has shared" in held(sample, sprint, None, None, spec=spec)) == expected
    assert "outputs has shared" not in held(sample, 0, 0, 0, spec=spec)


@pytest.mark.parametrize(("output", "expected"), [({"path": "docs/", "action": "edit"}, True), ({"path": "docs/", "action": "edit", "endings": [".txt"]}, False),
                                                  ({"path": "docs/new-notes.md", "action": "move", "moved_from": "docs/index-notes.md"}, True)])
def test_a_folder_and_an_old_path_share_the_file_as_the_rows_of_the_section_say(sample, output, expected):
    add_sprint(sample, "docs/other.md")
    spec = sample.derived()[0]
    spec["sprints"][1]["sessions"][0]["tasks"][0]["outputs"][0] = output
    assert ("outputs has shared" in held(sample, 1, None, None, spec=spec)) == expected


def test_an_output_of_two_sessions_of_one_sprint_is_not_shared_and_one_of_an_old_task_is(sample):
    spec = sample.derived()[0]
    spec["sprints"][0]["sessions"][1]["tasks"][0]["outputs"][0]["path"] = "docs/index-notes.md"
    assert "outputs has shared" not in held(sample, session=None, task=None, spec=spec)
    spec["sprints"].append({"number": 2, "name": "Old", "sessions": [{"number": 1, "name": "Old", "spec_version": 1, "tasks": [{"number": 1, "outputs": ["docs/index-notes.md"]}]}]})
    assert "outputs has shared" in held(sample, session=None, task=None, spec=spec)


@pytest.mark.parametrize(("maker", "expected"), [("QZX-S01-01-01 step 1", True), ("QZX-S02-01-01 step 1", False), ("QZX-S03-01-01", False), (None, False), ("someone", False)])
def test_a_fact_is_from_an_earlier_sprint_by_its_maker(sample, maker, expected):
    add_sprint(sample, "docs/pages.md")
    spec = sample.derived()[0]
    spec["facts"].append({"id": "loader", "kind": "name", "value": "load_cfg", "from": "assumption", "made_by": maker})
    assert "facts has earlier" not in held(sample, 1, None, None, spec=spec)  # nobody cites it
    spec["sprints"][1]["sessions"][0]["tasks"][0]["steps"][0]["text"] = "Read {fact:loader}."
    assert ("facts has earlier" in held(sample, 1, None, None, spec=spec)) == expected
    assert "facts has earlier" not in held(sample, 0, None, None, spec=spec)


def test_a_drifting_fact_counts_where_a_task_cites_it(sample):
    sample.spec["facts"].append({"id": "rows", "kind": "measured", "command": "wc -l docs/index-notes.md", "counted": "lines", "on_drift": "substitute"})
    spec = sample.merged()
    everywhere = [{"task": None}, {"session": 1, "task": None}, {"session": None, "task": None}]
    assert not any("facts has drift" in held(sample, spec=spec, **place) for place in everywhere)
    assert "facts has drift" in held(sample, None, None, None, spec=spec)
    spec["sprints"][0]["sessions"][1]["tasks"][0]["steps"][0]["text"] = "Write {fact:rows}."
    assert ["facts has drift" in held(sample, spec=spec, **place) for place in everywhere] == [False, True, True]


def test_a_rule_holds_for_a_task_by_its_file_by_a_text_or_by_another_repository(sample):
    rule = sample.root / ".claude/rules/notes.md"
    rule.parent.mkdir(parents=True)
    rule.write_text("---\npaths:\n  - docs/index-notes.md\n---\n\n# Notes\n", encoding="utf-8")
    spec = sample.derived()[0]
    assert ["rules has any" in held(sample, spec=spec, task=task) for task in (0, 1, None)] == [False, True, False]
    assert "rules has any" in held(sample, spec=spec, texts=["Follow `.claude/rules/notes.md`."])
    assert "rules has any" not in held(sample, spec=spec, texts=["Follow the notes."])
    other = sample.root.parent / "vendored"
    other.mkdir()
    _git(other, "init", "-q")
    spec["sprints"][0]["sessions"][0]["tasks"][0]["outputs"][0]["path"] = (other / "pages.md").as_posix()
    assert "rules has any" in held(sample, spec=spec)


# ---- the table and the templates

def test_the_table_holds_each_condition_of_the_templates():
    found = {name for path in TEMPLATES.glob("*.md") for name in re.findall(r"<!-- REQUIRED when: ([^<>]+?) -->", sp.read_lf(path))}
    assert found and found <= set(pc.CONDITIONS)


@pytest.mark.parametrize("wrong", [None, 3, "x", [], {}, [3, None, "x"], [{}], [{"path": 4, "kind": [], "minutes": True, "made_by": 5, "id": 6, "tasks": 7, "scope": []}]])
def test_a_value_of_a_wrong_form_ends_in_no_traceback(sample, wrong):
    spec = sample.derived()[0]
    for obj, keys in ((spec, ("items", "facts")), (spec["sprints"][0], ("sources",)), (spec["sprints"][0]["sessions"][0], ("gates", "mode")),
                      (spec["sprints"][0]["sessions"][0]["tasks"][0], ("outputs", "steps", "criteria", "claims", "changes", "effects"))):
        obj.update(dict.fromkeys(keys, copy.deepcopy(wrong)))
    for place in ({}, {"task": None}, {"session": None, "task": None}, {"sprint": None, "session": None, "task": None}):
        assert held(sample, spec=spec, **place) <= set(pc.CONDITIONS)


def test_without_a_plan_only_the_version_and_the_mode_hold():
    assert pf.conditions(None, None) == {"spec version is 1"}
    session = {"number": 1, "spec_version": 2, "mode": "DIRECT", "tasks": []}
    assert pf.conditions(session, None) == {"spec version is 2", "mode is DIRECT"}
