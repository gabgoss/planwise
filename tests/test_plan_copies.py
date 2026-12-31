"""Tests for scripts/plan_copies.py: the merged spec of a built plan, joined from the fields copies of its sessions."""

import copy
import json
import os
import shutil
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import plan_copies as pc
import plan_fields as pf
import scaffold_plan as sp
from test_plan_fields import Sample, _recovery
from test_render_rows import make_meta
from test_typed_build import Plan, built_line, late_session

SPRINT = "Sprint-01-LedgerCore"
FIRST, SECOND = f"{SPRINT}/Session-01-ReadPath/QZX-S01-01-Fields.json", f"{SPRINT}/Session-02-WriteReport/QZX-S01-02-Fields.json"


class Built:
    """The sample plan behind `derive`, with the fields copy of each session in its folder."""

    def __init__(self, folder, meta=False):
        self.sample = Sample(folder)
        if meta:
            make_meta(self.sample)
        self.sample.hold_parts()
        self.root = self.sample.root
        self.spec, errors = self.sample.derived()
        assert errors == []
        self.out = self.root / "planwise" / "Plans" / "OrchardLedger"
        self.half = self.out / "Meta-QZX" if meta else self.out
        for name, session in zip((FIRST, SECOND), self.spec["sprints"][0]["sessions"], strict=True):
            path = self.half / name
            path.parent.mkdir(parents=True)
            path.write_text(pf.session_copy(self.spec, session, root=self.root), encoding="utf-8", newline="\n")

    def change(self, name, change):
        """Edit the data of one copy with `change`."""
        path = self.half / name
        data = json.loads(path.read_text(encoding="utf-8"))
        change(data)
        path.write_text(json.dumps(data), encoding="utf-8")

    def joined(self):
        notes = []
        return pf.spec_from_copies(self.out, notes=notes), notes


@pytest.fixture
def built(tmp_path):
    return Built(tmp_path)


def tasks_of(spec):
    """(the sprint, the session, the task) for each task of a spec."""
    return [(sprint, session, task) for sprint in spec["sprints"] for session in sprint["sessions"] for task in session["tasks"]]


def pairs(built):
    """The same task of the merged spec and of the joined one, each with its spec."""
    joined, notes = built.joined()
    assert notes == []
    return [((built.spec, *one), (joined, *other)) for one, other in zip(tasks_of(built.spec), tasks_of(joined), strict=True)]


# ---- the joined spec serves each reader as the merged one does

@pytest.mark.parametrize("meta", [False, True])
def test_the_joined_copies_are_the_merged_spec(tmp_path, meta):
    built = Built(tmp_path, meta)
    assert built.joined() == (built.spec, [])
    assert pf.spec_from_copies(built.half) == built.spec


@pytest.mark.parametrize("complete", [0, 1])
def test_each_task_has_the_same_sizes_behind_it(built, complete):
    if complete:
        _recovery(built.sample, "COMPLETE", "PENDING")
    paths = {out["path"] for _sprint, _session, task in tasks_of(built.spec) for out in task["outputs"]} | {"docs/orchard-guide.md"}
    figures = [[pf.size_after(spec, path, task, root=built.root, config=built.sample.config) for path in sorted(paths)]
               for pair in pairs(built) for spec, _sprint, _session, task in pair]
    assert figures[::2] == figures[1::2] and all(any(row) for row in figures)


def test_each_task_has_the_same_price(built):
    for pair in pairs(built):
        one, other = [pf.price(spec, session, task, root=built.root) for spec, _sprint, session, task in pair]
        assert one == other and one["total"] > 0


def test_each_task_has_the_same_conditions(built):
    for pair in pairs(built):
        one, other = [pf.conditions(session, task, spec=spec, sprint=sprint, root=built.root) for spec, sprint, session, task in pair]
        assert one == other and "spec version is 2" in one


def test_the_order_of_the_tasks_has_the_same_causes(built):
    one, other = pf.edges(built.spec, root=built.root), pf.edges(built.joined()[0], root=built.root)
    assert one == other and any(one.values())


def test_the_copy_of_each_joined_session_is_the_one_on_the_disk(built):
    joined, _notes = built.joined()
    for name, session in zip((FIRST, SECOND), joined["sprints"][0]["sessions"], strict=True):
        assert pf.session_copy(joined, session, root=built.root) == (built.out / name).read_text(encoding="utf-8")


@pytest.mark.parametrize("meta", [False, True])
def test_the_copies_of_a_real_build_are_joined(tmp_path, capsys, meta):
    plan = Plan(tmp_path, capsys)
    if meta:
        make_meta(plan)
    plan.fill()
    lines = plan.run("build")[1]
    assert built_line(lines).startswith("built "), "\n".join(lines)
    notes = []
    spec = pf.spec_from_copies(plan.out, notes=notes)
    assert notes == [] and [len(session["tasks"]) for session in spec["sprints"][0]["sessions"]] == [2, 1]
    assert all(pf.price(spec, session, task, root=plan.root)["total"] > 0 for _sprint, session, task in tasks_of(spec))


# ---- sessions without a copy

def test_a_plan_without_a_copy_gives_none(built, tmp_path):
    for name in (FIRST, SECOND):
        (built.out / name).unlink()
    spec, notes = built.joined()
    assert spec is None and len(notes) == 1 and "2 sessions" in notes[0]
    empty = []
    assert pf.spec_from_copies(tmp_path / "absent", notes=empty) is None and empty == []
    assert pf.spec_from_copies(built.out) is None


def test_a_session_without_a_copy_is_absent_and_counted(tmp_path, capsys):
    plan = Plan(tmp_path, capsys)
    late_session(plan)
    plan.fill({("S01-01-01", name) for name in "OW"})
    lines = plan.run("build")[1]
    assert built_line(lines).startswith("built "), "\n".join(lines)
    notes = []
    spec = pf.spec_from_copies(plan.out, notes=notes)
    (_sprint, session, task), = tasks_of(spec)
    assert session["number"] == 3 and pf.version_of(spec) == 1 and pf.version_of(spec, session) == 2
    assert len(notes) == 1 and "2 sessions" in notes[0] and "S01-01, S01-02" in notes[0]
    assert pf.price(spec, session, task, root=plan.root)["total"] > 0


# ---- copies that lack a part, or that differ

def test_a_sprint_part_that_no_copy_holds_leaves_its_number(built):
    for name in (FIRST, SECOND):
        built.change(name, lambda data: data.pop("sprint"))
    spec, notes = built.joined()
    assert spec["sprints"] == [{"number": 1, "sessions": built.spec["sprints"][0]["sessions"]}]
    assert len(notes) == 1 and "S01" in notes[0] and "sprint" in notes[0]


def test_a_part_that_one_copy_lacks_comes_from_the_other(built):
    for part in ("plan", "sprint"):
        built.change(FIRST, lambda data, part=part: data.pop(part))
    spec, notes = built.joined()
    assert {**spec, "facts": 0, "items": 0} == {**built.spec, "facts": 0, "items": 0}
    assert len(notes) == 2 and all("S01-01" in line for line in notes)


def test_a_plan_part_that_no_copy_holds_leaves_the_sprints(built):
    for name in (FIRST, SECOND):
        built.change(name, lambda data: data.pop("plan"))
    spec, notes = built.joined()
    assert spec == {"sprints": built.spec["sprints"]} and len(notes) == 1 and "plan" in notes[0]


@pytest.mark.parametrize("name", [FIRST, SECOND])
@pytest.mark.parametrize("value", ["A new key", []])
def test_a_key_that_one_copy_lacks_is_named_with_the_session(built, name, value):
    built.change(SECOND if name == FIRST else FIRST, lambda data: data["plan"].update(later=value))
    spec, notes = built.joined()
    assert spec["later"] == value
    assert len(notes) == 1 and "'later'" in notes[0] and name.split("QZX-")[1][:6] in notes[0]


@pytest.mark.parametrize("part", ["plan", "sprint"])
def test_a_key_that_differs_has_the_value_of_the_first_session(built, part):
    built.change(FIRST, lambda data: data[part].update(later=1))
    built.change(SECOND, lambda data: data[part].update(later=True))
    spec, notes = built.joined()
    held = spec if part == "plan" else spec["sprints"][0]
    assert held["later"] == 1 and held["later"] is not True
    assert len(notes) == 1 and all(word in notes[0] for word in ("'later'", "S01-01", "S01-02"))


def test_a_key_that_no_copy_holds_is_absent_without_a_note(built):
    for name in (FIRST, SECOND):
        built.change(name, lambda data: data["plan"].pop("goal", None))
    spec, notes = built.joined()
    assert "goal" not in spec and notes == []


def test_a_fact_that_differs_is_one_row_with_the_first_value(built):
    limit = {"id": "limit", "kind": "value", "from": "assumption"}
    built.change(FIRST, lambda data: data["plan"].update(facts=[{**limit, "value": 3}]))
    built.change(SECOND, lambda data: data["plan"].update(facts=[{"id": "early", "kind": "value", "value": 1}, {**limit, "value": 4},
                                                                 {"id": "S01-02.row_limit", "kind": "value", "value": 9}]))
    spec, notes = built.joined()
    assert [(fact["id"], fact["value"]) for fact in spec["facts"]] == [("early", 1), ("limit", 3), ("S01-02.row_limit", 9)]
    assert len(notes) == 1 and all(word in notes[0] for word in ("limit", "S01-01", "S01-02"))


def test_an_answer_that_only_one_copy_holds_is_in_the_joined_plan(built):
    one, other = ({"ask": f"open-option:{mark * 12}", "answer": "dismiss", "reason": reason} for mark, reason in (("a", "Both ways are right."), ("b", "The user chose.")))
    built.change(FIRST, lambda data: data["plan"].update(answers=[one]))
    built.change(SECOND, lambda data: data["plan"].update(answers=[{**one, "reason": "A later word."}, {**one, "about": "docs/a.md"}, other]))
    spec, notes = built.joined()
    assert spec["answers"] == [one, {**one, "about": "docs/a.md"}, other]
    assert len(notes) == 1 and "answers" in notes[0], "one question about one thing has two reasons, and the first one counts"


def test_a_shared_fact_stands_before_the_facts_of_the_sessions(built):
    built.change(FIRST, lambda data: data["plan"].update(facts=[{"id": "a"}, {"id": "S01-01.x"}]))
    built.change(SECOND, lambda data: data["plan"].update(facts=[{"id": "a"}, {"id": "b"}, {"id": "S01-01.x"}, {"id": "S01-02.x"}, {"no": "id"}, "text"]))
    assert [fact.get("id") if isinstance(fact, dict) else fact for fact in built.joined()[0]["facts"]] == ["a", "b", "S01-01.x", "S01-02.x", None, "text"]


def test_a_shared_fact_behind_the_facts_of_the_sessions_keeps_its_place(built):
    built.change(FIRST, lambda data: data["plan"].update(facts=[{"id": "a"}, {"id": "S01-01.x"}, {"id": "last"}]))
    built.change(SECOND, lambda data: data["plan"].update(facts=[{"id": "a"}, {"id": "S01-02.x"}, {"id": "last"}]))
    assert [fact["id"] for fact in built.joined()[0]["facts"]] == ["a", "S01-01.x", "S01-02.x", "last"]


def test_copies_with_two_orders_of_the_facts_give_each_fact_once(built):
    built.change(FIRST, lambda data: data["plan"].update(facts=[{"id": "a"}, {"id": "b"}, {"id": "c"}]))
    built.change(SECOND, lambda data: data["plan"].update(facts=[{"id": "c"}, {"id": "b"}, {"id": "a"}]))
    assert [fact["id"] for fact in built.joined()[0]["facts"]] == ["a", "b", "c"]


def test_two_rows_of_one_copy_with_one_id_both_stay(built):
    for name in (FIRST, SECOND):
        built.change(name, lambda data: data["plan"].update(facts=[{"id": "a", "value": 1}, {"id": "a", "value": 2}]))
    spec, notes = built.joined()
    assert [fact["value"] for fact in spec["facts"]] == [1, 2] and notes == []


@pytest.mark.parametrize("value", ["none", None, {"id": "a"}, 4])
def test_facts_of_a_wrong_form_give_no_traceback(built, value):
    built.change(FIRST, lambda data: data["plan"].update(facts=value))
    spec, notes = built.joined()
    assert spec["facts"] == value and len(notes) == 1 and "'facts'" in notes[0]


# ---- copies that cannot be read

@pytest.mark.parametrize("text", [b"{", b"\xff\xfe{", b"[]", b"null", b'"text"', b"{}", b'{"plan": {}, "sprint": {}}', b'{"plan": [], "sprint": {}, "session": {}}',
                                  b'{"plan": {}, "sprint": null, "session": {}}', b'{"plan": {}, "sprint": {}, "session": []}', b"[" * 200_000], ids=range(11))
def test_a_copy_that_cannot_be_read_is_an_error_with_its_name(built, text):
    pf.spec_from_copies(built.out)
    (built.out / SECOND).write_bytes(text)
    for _call in range(2):
        with pytest.raises(ValueError, match=r"Session-02-WriteReport.QZX-S01-02-Fields\.json"):
            pf.spec_from_copies(built.out)


# ---- the folders

def test_the_numbers_and_not_the_names_give_the_order(built):
    session = json.loads((built.out / FIRST).read_text(encoding="utf-8"))
    for sprint, own in ((10, 1), (2, 10), (2, 9)):
        path = built.out / f"Sprint-{sprint}-Rows" / f"Session-{own}-Rows" / f"QZX-S{sprint:02d}-{own:02d}-Fields.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({**session, "sprint": {"number": sprint, "name": "Rows"}, "session": {"number": own, "name": "Rows", "tasks": []}}), encoding="utf-8")
    spec, _notes = built.joined()
    assert [(sprint["number"], [row["number"] for row in sprint["sessions"]]) for sprint in spec["sprints"]] == [(1, [1, 2]), (2, [9, 10]), (10, [1])]


def test_each_spelling_of_the_plan_folder_is_one_plan(built, monkeypatch):
    monkeypatch.chdir(built.root)
    pc._HELD.clear()
    for place in (built.out, str(built.out), f"{built.out}{os.sep}", f"{built.out.as_posix()}/", "planwise/Plans/OrchardLedger/", "./planwise/Plans/../Plans/OrchardLedger"):
        assert pf.spec_from_copies(place) == built.spec
    assert len(pc._HELD) == 1


def test_a_copy_with_another_file_name_belongs_to_its_folder(built):
    path = built.out / SECOND
    path.rename(path.with_name("ABC-S07-09-Fields.json"))
    assert built.joined() == (built.spec, [])


def test_the_copy_of_another_folder_counts_once_and_is_named(built):
    shutil.copyfile(built.out / FIRST, built.out / SECOND)
    spec, notes = built.joined()
    assert spec["sprints"][0]["sessions"] == built.spec["sprints"][0]["sessions"][:1]
    assert len(notes) == 1 and all(word in notes[0] for word in ("S01-02", "session 1 of the sprint 1", "left out"))


@pytest.mark.parametrize("number", [7, None, [1], "2"])
def test_a_copy_with_the_number_of_no_folder_stays_and_is_named(built, number):
    built.change(SECOND, lambda data: data["session"].update(number=number))
    spec, notes = built.joined()
    assert [row["number"] for row in spec["sprints"][0]["sessions"]] == [1, number]
    assert len(notes) == 1 and "S01-02" in notes[0] and "left out" not in notes[0]


def test_two_copies_in_one_folder_count_once_and_as_read_copy_takes_them(built):
    path = built.out / FIRST
    other = path.with_name("ZZZ-S01-01-Fields.json")
    other.write_text(path.read_text(encoding="utf-8").replace("Read the ledger", "Stale"), encoding="utf-8")
    spec, notes = built.joined()
    assert spec == built.spec and len(notes) == 1 and path.name in notes[0] and other.name in notes[0]
    assert pf.read_copy(path.parent)["session"]["objective"] == spec["sprints"][0]["sessions"][0]["objective"]


def test_two_folders_with_one_number_count_once(built):
    shutil.copytree(built.out / SPRINT, built.out / "Sprint-01-LedgerZeta")
    shutil.copytree((built.out / FIRST).parent, built.out / "Sprint-01-LedgerZeta" / "Session-01-Aside")
    spec, notes = built.joined()
    assert spec == built.spec and len(notes) == 2
    assert all(any(word in line for line in notes) for word in ("Sprint-01-LedgerCore", "Sprint-01-LedgerZeta", "Session-01-Aside"))


def test_a_folder_without_a_copy_does_not_hide_the_one_with_it(built):
    (built.out / "Sprint-01-Zeta" / "Session-01-Rows").mkdir(parents=True)
    (built.out / SPRINT / "Session-01-Zeta").mkdir()
    (built.out / SPRINT / "Session-02-Zeta.md").write_text("A file\n", encoding="utf-8")
    spec, notes = built.joined()
    assert spec == built.spec and len(notes) == 2


def test_the_two_halves_of_a_plan_are_two_specs(tmp_path):
    built = Built(tmp_path, meta=True)
    other = built.out / "Exec-QZX"
    shutil.copytree(built.half, other)
    with pytest.raises(ValueError, match=r"Exec-QZX.*Meta-QZX"):
        pf.spec_from_copies(built.out)
    assert pf.spec_from_copies(built.half) == built.spec == pf.spec_from_copies(other)
    for name in (FIRST, SECOND):
        (other / name).unlink()
    assert pf.spec_from_copies(built.out) == built.spec


# ---- the cache

def test_a_changed_copy_gives_the_new_value_and_the_new_price(built):
    before, _notes = built.joined()
    path = built.out / FIRST
    times, size = path.stat(), path.stat().st_size
    old = json.loads(path.read_text(encoding="utf-8"))["session"]["tasks"][0]["outputs"][0]["path"]
    held = pf.size_after(before, old, before["sprints"][0]["sessions"][0]["tasks"][0], root=built.root)
    text = path.read_text(encoding="utf-8")
    data = json.loads(text)
    figure = data["session"]["tasks"][0]["outputs"][0]["adds_bytes"]
    assert isinstance(figure, int)
    new = figure + 1 if len(str(figure + 1)) == len(str(figure)) else figure - 1
    path.write_text(text.replace(f'"adds_bytes": {figure}', f'"adds_bytes": {new}', 1), encoding="utf-8", newline="\n")
    os.utime(path, ns=(times.st_atime_ns, times.st_mtime_ns))
    assert path.stat().st_size == size
    after, _notes = built.joined()
    assert after["sprints"][0]["sessions"][0]["tasks"][0]["outputs"][0]["adds_bytes"] == new
    assert pf.size_after(after, old, after["sprints"][0]["sessions"][0]["tasks"][0], root=built.root) == held + new - figure

    def longer(data):
        data["session"]["tasks"][0]["outputs"][0]["adds_bytes"] = figure + 40_000
    totals = []
    for change in (lambda data: None, longer):
        built.change(FIRST, change)
        spec, _notes = built.joined()
        session = spec["sprints"][0]["sessions"][0]
        totals.append(pf.price(spec, session, session["tasks"][0], root=built.root)["total"])
    assert totals[1] > totals[0]


def test_a_new_session_and_a_removed_one_are_seen(built):
    pf.spec_from_copies(built.out)
    (built.out / SPRINT / "Session-03-Late").mkdir()
    assert "S01-03" in built.joined()[1][0]
    (built.out / SECOND).unlink()
    spec, notes = built.joined()
    assert [row["number"] for row in spec["sprints"][0]["sessions"]] == [1] and "S01-02, S01-03" in notes[0]


def test_a_caller_that_changes_its_result_changes_no_other_one(built):
    built.change(FIRST, lambda data: data["plan"].update(later=1))
    spec, notes = built.joined()
    whole = copy.deepcopy(spec), list(notes)
    pf.derive(spec, built.root, config=built.sample.config)
    spec["sprints"].clear()
    spec["facts"].clear()
    notes.clear()
    assert built.joined() == whole


def test_a_second_call_parses_no_copy(built, monkeypatch):
    first = built.joined()
    monkeypatch.setattr(pf, "read_copy", lambda folder: pytest.fail("the copy is parsed again"))
    assert built.joined() == first


def test_the_lint_takes_the_joined_spec(built):
    """No key of the copy, such as `readers`, is left in an output."""
    spec, _notes = built.joined()
    assert not [out for *_around, task in tasks_of(spec) for out in task["outputs"] if "readers" in out]
    config = built.sample.config
    assert sp.lint_spec(spec, sp.DEFAULT_TEMPLATES, built.root, config=config) == sp.lint_spec(built.spec, sp.DEFAULT_TEMPLATES, built.root, config=config)


def test_parsed_copies_are_joined_without_a_new_object(built):
    copies = [pc.Copy(1, number, Path(name), json.loads((built.out / name).read_text(encoding="utf-8"))) for number, name in enumerate((FIRST, SECOND), 1)]
    notes = []
    spec = pc.joined(copies, notes)
    assert notes == [] and all(session is own.data["session"] for session, own in zip(spec["sprints"][0]["sessions"], copies, strict=True))
    assert any("readers" in out for _sprint, _session, task in tasks_of(spec) for out in task["outputs"])
    assert not any("readers" in out for _sprint, _session, task in tasks_of(built.joined()[0]) for out in task["outputs"])
    assert pc.joined([], notes) == {"sprints": []}


@pytest.mark.parametrize(("places", "chosen"), [
    ({"a/Session-01-A": False, "a/Session-01-B": False}, "a/Session-01-B"), ({"a/Session-01-A": True, "a/Session-01-B": False}, "a/Session-01-A"),
    ({"a/Session-01-B": True, "a/Session-01-A": True}, "a/Session-01-B")])
def test_the_last_folder_with_a_copy_counts(places, chosen):
    notes = []
    assert pc.one_of(places, notes) == chosen and len(notes) == 1 and f"{chosen[2:]} counts" in notes[0]
    assert pc.one_of({chosen: False}, notes) == chosen and len(notes) == 1
