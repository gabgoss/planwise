"""Tests for scripts/plan_record_rules.py: the record of the values that changed since the last build."""

import json
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import plan_fields as pf
import test_plan_fields as base
from test_plan_fields import _one
from test_scaffold_plan import make_spec

# pytest finds a fixture by its name in the module of the test.
sample = base.sample
RECORD = "QZX-value-changes.jsonl"


def _record(sample):
    path = sample.bodies / RECORD
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.is_file() else []


def _copies(sample, spec=None):
    """The fields copy of each session behind `derive`, as a build writes them."""
    spec = spec or sample.derived()[0]
    return [json.loads(pf.session_copy(spec, session, root=sample.root)) for session in spec["sprints"][0]["sessions"]]


def _count(sample, value=12):
    sample.spec["facts"].append({"id": "rows", "kind": "value", "value": value, "from": "assumption"})
    sample.report["steps"][0]["text"] = "Write {fact:rows} rows of {fact:row_limit}."


def test_a_fact_that_moves_gives_one_line_with_both_values_and_its_tasks(sample):
    _count(sample)
    last = _copies(sample)
    sample.spec["facts"][-1]["value"] = 14
    assert sample.load(last_copy=last)[1] == []
    line, = _record(sample)
    assert {key: line[key] for key in ("field", "old", "new", "tasks")} == {"field": "plan.facts[rows].value", "old": 12, "new": 14, "tasks": ["QZX-S01-02-01"]}
    assert len(line["date"]) == 10 and set(line) == {"field", "old", "new", "date", "tasks"}
    sample.load(last_copy=last)
    assert len(_record(sample)) == 1, "a second run on the same input"
    sample.spec["facts"][-1]["value"] = 12
    last = [{**one, "plan": {**one["plan"], "facts": [{**fact, "value": 14} if fact["id"] == "rows" else fact for fact in one["plan"]["facts"]]}} for one in last]
    sample.load(last_copy=last)
    assert [(line["old"], line["new"]) for line in _record(sample)] == [(12, 14), (14, 12)]


def test_a_value_with_a_line_separator_is_recorded_once(sample):
    last = _copies(sample)
    sample.report["steps"][0]["text"] = "Write\u2028the report.\x85"
    for _call in range(2):
        assert sample.load(last_copy=last)[1] == []
    assert (sample.bodies / RECORD).read_bytes().count(b"\n") == 1


def test_a_copy_of_the_same_input_gives_no_line(sample):
    sample.task["changes"][0]["step"] = "2 because the checks make it"
    sample.task["steps"][0]["reads"][0]["path"] = "orchard-guide.md"
    sample.spec["facts"].append({"id": "tool", "kind": "text", "value": "grep -c", "from": "assumption"})
    sample.report["criteria"][0]["checks"][0]["command"] = "{fact:tool} '^## Rows' Outputs/report.md"
    merged = sample.merged()
    for last in (_copies(sample, merged), _copies(sample)):
        assert sample.load(last_copy=last)[1] == []
        assert _record(sample) == []
    for one, session in zip(_copies(sample, merged), merged["sprints"][0]["sessions"], strict=True):
        assert "readers" in one["session"]["tasks"][0]["outputs"][0] and session
        assert pf.changed(one, merged) == []


def test_a_new_size_on_the_disk_is_no_new_value_of_the_author(sample):
    last = _copies(sample)
    (sample.root / "docs" / "more.md").write_text("a much longer line than the other ones have\n" * 9, encoding="utf-8")
    sample.load(last_copy=last)
    assert _record(sample) == []


@pytest.mark.parametrize(("change", "field", "values", "tasks"), [
    (lambda s: s.report["steps"][0].update(text="Write it."), "S01-02.tasks[1].steps[1].text", ("Write the report with {fact:S01-02.row_limit} rows at most.", "Write it."), ["QZX-S01-02-01"]),
    (lambda s: s.report["steps"][0].update(retries=2), "S01-02.tasks[1].steps[1].retries", (None, 2), ["QZX-S01-02-01"]),
    (lambda s: s.files["S01-02"]["facts"][0].update(value=50), "plan.facts[S01-02.row_limit].value", (40, 50), ["QZX-S01-02-01"]),
    (lambda s: s.spec["items"][0].update(statement="The ledger is deep."), "plan.items[D1].statement", ("The ledger stays flat.", "The ledger is deep."), ["QZX-S01-01-01"]),
    (lambda s: s.spec["sprints"][0].update(purpose="Build it"), "S01.purpose", ("Build the ledger core", "Build it"), []),
    (lambda s: s.spec.update(ordering="Any"), "plan.ordering", ("Sprint one only", "Any"), []),
    (lambda s: s.task["outputs"][0].update(adds_bytes="95 lines"), "S01-01.tasks[1].outputs[src/orchard/parse.py].adds_bytes", None, ["QZX-S01-01-01"])])
def test_each_changed_field_gives_one_line(sample, change, field, values, tasks):
    last = _copies(sample)
    change(sample)
    sample.load(last_copy=last)
    line, = _record(sample)
    assert line["field"] == field and line["tasks"] == tasks
    assert values is None or (line["old"], line["new"]) == values


def test_a_changed_read_with_a_short_name_gives_its_line(sample):
    sample.task["steps"][0]["reads"][0]["path"] = "orchard-guide.md"
    last = _copies(sample)
    sample.task["steps"][0]["reads"][0]["for"] = "The cells"
    sample.load(last_copy=last)
    assert [(line["field"], line["new"]) for line in _record(sample)] == [("S01-01.tasks[1].steps[1].reads[docs/orchard-guide.md].for", "The cells")]


def test_a_new_entry_gives_one_line_and_leaves_the_others_alone(sample):
    last = _copies(sample)
    sample.task["criteria"].insert(0, {"id": "C9", "text": "The parser is quick.", "checks": [{"id": "C9.1", "command": "true", "expect": ["exit 0"], "fails_on": "today"}]})
    sample.spec["facts"].insert(0, {"id": "rows", "kind": "value", "value": 3, "from": "assumption"})
    sample.load(last_copy=last)
    assert [(line["field"], line["old"]) for line in _record(sample)] == [("plan.facts[rows]", None), ("S01-01.tasks[1].criteria[C9]", None)]


def test_the_fact_of_another_session_that_a_copy_leaves_out_is_no_new_one(sample):
    first, _second = _copies(sample)
    assert [fact["id"] for fact in first["plan"]["facts"]] == ["row_size", "own_ids"]
    sample.load(last_copy=[first])
    assert _record(sample) == []


def test_two_copies_of_different_builds_give_their_lines_once(sample):
    _count(sample)
    last = _copies(sample)
    next(fact for fact in last[1]["plan"]["facts"] if fact["id"] == "rows")["value"] = 13
    sample.spec["facts"][-1]["value"] = 14
    for _run in range(3):
        sample.load(last_copy=last)
    assert [(line["old"], line["new"]) for line in _record(sample)] == [(12, 14), (13, 14)]


@pytest.mark.parametrize("last", [None, [], [None], [{}], [[]], [{"plan": None, "session": 3}], [{"plan": {}, "sprint": {}, "session": {}}]])
def test_a_missing_or_empty_copy_gives_no_line(sample, last):
    spec, errors = sample.load(last_copy=last)
    assert errors == [] and spec == sample.merged() and not (sample.bodies / RECORD).exists()


def test_a_record_with_a_cut_line_is_continued(sample):
    _count(sample)
    last = _copies(sample)
    sample.spec["facts"][-1]["value"] = 14
    (sample.bodies / RECORD).write_text('{"field": "plan.facts[rows].value", "old": 12, "ne', encoding="utf-8")
    assert sample.load(last_copy=last)[1] == []
    lines = (sample.bodies / RECORD).read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2 and json.loads(lines[1])["new"] == 14
    sample.load(last_copy=last)
    assert len((sample.bodies / RECORD).read_text(encoding="utf-8").splitlines()) == 2
    (sample.bodies / RECORD).write_bytes(b'\xff\xfe[3]\n{"field": [1]}\n7')
    assert sample.load(last_copy=last)[1] == []


def test_a_record_that_cannot_be_written_is_a_named_error(sample):
    _count(sample)
    last = _copies(sample)
    sample.spec["facts"][-1]["value"] = 14
    (sample.bodies / RECORD).mkdir()
    _one(sample.load(last_copy=last)[1], RECORD)


def test_a_version_1_spec_gets_no_record(tmp_path):
    spec, new = make_spec(), dict(make_spec(), ordering="Another one")
    last = {"plan": {key: value for key, value in spec.items() if key != "sprints"}, "sprint": {"number": 1}, "session": spec["sprints"][0]["sessions"][0]}
    merged, errors = pf.load(new, tmp_path, last_copy=[last])
    assert merged is new and errors == [] and list(tmp_path.iterdir()) == []
