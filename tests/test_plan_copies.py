"""Tests for scripts/plan_copies.py: the merged spec of a built plan, joined from the fields copies of its sessions."""

import ast
import copy
import json
import os
import re
import shutil
import sys
from pathlib import Path
from unittest import mock

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import lint_task_file_structure
import lint_verification_gates
import plan_copies as pc
import plan_decisions
import plan_fields as pf
import scaffold_plan as sp
import token_saver_scan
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


WAY = "Move what you need out of it, and take it out of the plan folder"


def second_sprint(built):
    return built.half / SPRINT, Path(shutil.copytree(built.half / SPRINT, built.half / "Sprint-01-LedgerZeta"))


def second_session(built):
    first = (built.half / SECOND).parent
    return first, Path(shutil.copytree(first, first.with_name("Session-02-Aside")))


def second_task(built, name="QZX-S01-01-01-Opus-Zeta.md", text="**Agent:** Opus\n\n## Required Context\n"):
    first = (built.half / FIRST).with_name("QZX-S01-01-01-Sonnet-ParseRows.md")
    first.write_text("**Agent:** Sonnet\n\n## Required Context\n", encoding="utf-8")
    second = first.with_name(name)
    second.write_text(text, encoding="utf-8")
    return first, second


def list_in_manifest(built, first):
    """A manifest in the folder where the handler keeps it, which lists what stands below `first`."""
    place = built.out.parent / "Plan-Build" / built.out.name / f"QZX{'-META' if built.half != built.out else ''}-build-manifest.json"
    place.parent.mkdir(parents=True, exist_ok=True)
    rel = first.relative_to(built.half).as_posix()
    place.write_text(json.dumps({"files": {rel if first.suffix else f"{rel}/a.md": "0"}}), encoding="utf-8")


@pytest.mark.parametrize("meta", [False, True])
@pytest.mark.parametrize("make", [second_sprint, second_session, second_task])
def test_two_places_for_one_number_stop_each_reader_and_name_both(tmp_path, make, meta):
    built = Built(tmp_path, meta)
    first, second = make(built)
    for known, other in ((None, None), (first, second), (second, first)):
        if known:
            list_in_manifest(built, known)
        for read in (lambda: pf.spec_from_copies(built.out), lambda: pc.check_folders(built.half), lambda: pc.check_below(built.root)):
            with pytest.raises(pc.DoubleFolder) as stop:
                read()
            said = str(stop.value)
            assert str(first) in said and str(second) in said
            assert f"{other} is not in the manifest. {WAY}" in said if known else "Nobody can tell here" in said
    second.rename(tmp_path / "taken")  # the way out
    assert pf.spec_from_copies(built.out) == built.spec
    pc.check_below(built.root)


def test_a_second_folder_counts_by_its_plan_files_and_not_by_its_copy(built):
    _first, second = second_session(built)
    next(second.glob("*-Fields.json")).unlink()
    pc.check_folders(built.out)  # nothing of the session is left in it
    (second / "Outputs").mkdir()
    (second / "Outputs" / "QZX-S01-02-Summary.md").write_text("# Text\n", encoding="utf-8")
    (second / "notes.md").write_text("# Text\n", encoding="utf-8")
    (second / "QZX-S01-01-Recovery.md").write_text("# Text\n", encoding="utf-8")
    pc.check_folders(built.out)
    (second / "QZX-S01-02-Recovery.md").write_text("# Text\n", encoding="utf-8")
    with pytest.raises(pc.DoubleFolder, match="Session-02-Aside"):
        pc.check_folders(built.out)


def test_a_plan_without_any_fields_copy_stays_as_it_is(built):
    second_sprint(built)
    second_session(built)
    for path in built.out.rglob("*-Fields.json"):
        path.with_name(path.name.replace("-Fields.json", "-Recovery.md")).write_text("# Text\n", encoding="utf-8")
        path.unlink()
    pc.check_folders(built.out)
    assert pf.spec_from_copies(built.out) is None and pc.session_places(built.out) == {}


@pytest.mark.parametrize(("name", "text", "counts"), [
    ("QZX-S01-01-01-Opus-ParseRows.md", None, True), ("QZX-S01-01-01-Sonnet-Parse.md", None, True),
    ("QZX-S01-01-01-Sonnet-Parse.md", "## Required Context\n\n**Agent:** Opus\n", True), ("QZX-S01-01-01-Sonnet-Parse.md", "# Task\r\n<!-- from: reads -->\r\n", True),
    ("QZX-S01-01-01-Sonnet-Parse.md", "# Notes\n", False), ("QZX-S01-01-01-Sonnet-Parse.md", "", False), ("QZX-S01-01-01-Review-Notes.md", None, False),
    ("QZX-S01-01-01-Sonnet-ParseRows (1).md", None, False), ("QZX-S01-01-01-Sonnet-ParseRows.bak.md", None, False), ("QZX-S01-01-01-Sonnet-ParseRows - Copy.md", None, False),
    ("QZX-S01-01-03-Sonnet-Extra.md", None, False), ("QZX-S01-02-01-Sonnet-ParseRows.md", None, False), ("old-QZX-S01-01-01-Sonnet-ParseRows.md", None, False)])
def test_which_file_is_a_second_task_file(built, name, text, counts):
    _first, second = second_task(built, name, *([] if text is None else [text]))
    if counts:
        with pytest.raises(pc.DoubleFolder, match="task S01-01-01 has 2 files"):
            pc.check_folders(built.out)
    else:
        pc.check_folders(built.out)
    assert (second in pc.task_files(second.parent).get(1, [])) == counts


def test_a_locked_task_file_counts_by_its_name(built, simulated):
    first, second = second_task(built)
    real = Path.read_text

    def locked(path, *args, **kwargs):
        if path.name == first.name:
            raise simulated.error(PermissionError("locked"))
        return real(path, *args, **kwargs)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(Path, "read_text", locked)
        with pytest.raises(pc.DoubleFolder, match="task S01-01-01 has 2 files") as said:
            pc.check_folders(built.out)
        assert f"Nobody could read {first}, so the name alone counted" in str(said.value) and f"read {second}" not in str(said.value)
        second.unlink()
        pc.check_folders(built.out)
        assert pc.task_files(first.parent) == {1: [first]}


def test_the_message_names_the_file_that_counted_by_its_name_also_when_the_lock_ends(built, simulated):
    """The lock holds until the first search gave up. The message comes from this search, and the next one reads the file."""
    first, note = second_task(built)
    note.write_text("# What I saw\n", encoding="utf-8")
    real, waits = Path.read_text, []

    def locked(path, *args, **kwargs):
        if path.name == note.name and not waits:
            raise simulated.error(PermissionError("locked"))
        return real(path, *args, **kwargs)

    def gives_up(read, path):
        try:
            return read(path)
        finally:
            waits.append(path)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(Path, "read_text", locked)
        patch.setattr(plan_decisions, "_read_retrying", gives_up)
        with pytest.raises(pc.DoubleFolder, match="Nobody could read .*run the same command again"):
            pc.check_folders(built.out)
        pc.check_folders(built.out)
    assert waits == [note] and pc.task_files(first.parent) == {1: [first]}


def test_a_file_that_stays_locked_costs_one_wait(built, simulated):
    """A file that is alone with its number costs none."""
    first, second = second_task(built)
    alone = first.with_name("QZX-S01-01-09-Sonnet-Alone.md")
    alone.write_bytes(first.read_bytes())
    waits = []

    def gives_up(read, path):
        waits.append(path)
        return read(path)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(Path, "read_text", simulated.side_effect(PermissionError("locked")))
        patch.setattr(plan_decisions, "_read_retrying", gives_up)
        for _call in range(3):
            assert pc.task_files(first.parent) == {1: sorted([first, second]), 9: [alone]}
    assert waits == sorted([first, second])


def test_a_file_that_is_gone_since_the_listing_is_no_second_file(built, simulated):
    first, second = second_task(built)
    real = Path.read_text

    def gone(path, *args, **kwargs):
        if path.name == second.name:
            raise simulated.error(FileNotFoundError("gone"))
        return real(path, *args, **kwargs)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(Path, "read_text", gone)
        pc.check_folders(built.out)
        assert pc.task_files(first.parent) == {1: [first]}


def test_a_note_that_is_locked_for_a_moment_is_no_second_file(built, simulated):
    first, note = second_task(built)
    note.write_text("# What I saw\n", encoding="utf-8")
    real, left = Path.read_text, [2]

    def locked(path, *args, **kwargs):
        if path.name == note.name and left[0]:
            left[0] -= 1
            raise simulated.error(PermissionError("locked"))
        return real(path, *args, **kwargs)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(Path, "read_text", locked)
        assert pc.task_files(first.parent) == {1: [first]} and left == [0]


def test_an_old_folder_in_a_half_stops_only_who_reads_the_half(built):
    half = built.out / "Meta-QZX"
    shutil.copytree(built.out / SPRINT, half / SPRINT)
    old = Path(shutil.copytree((half / SECOND).parent, half / SPRINT / "Session-02-Aside"))
    pc.check_folders(built.out)
    assert pc.double_at(built.out / FIRST) == "" and pf.spec_from_copies(built.out) == built.spec
    for path in (half, half / FIRST, built.out, built.root):
        assert str(old) in pc.double_at(path), path
    shutil.rmtree(built.out / SPRINT)
    with pytest.raises(pc.DoubleFolder, match="Session-02-Aside"):
        pc.check_folders(built.out)


def second_set(built):
    """The files of an old abbreviation beside those of the new one, as `build --force` leaves them."""
    found = []
    for name, above in (("QZX-Master-Plan.md", 0), ("QZX-S01-Sprint-Plan.md", 1), ("QZX-S01-Sprint-Signoff.md", 1), ("QZX-S01-01-Orchestration.md", 2), ("QZX-S01-01-Recovery.md", 2),
                        ("QZX-S01-01-01-Sonnet-ParseRows.md", 2), ("QZX-S01-01-Fields.json", 2)):
        path = [built.half, built.half / SPRINT, (built.half / FIRST).parent][above] / name
        if not path.exists():
            path.write_text("**Agent:** Sonnet\n\n## Required Context\n", encoding="utf-8")
        found.append((path, Path(shutil.copy2(path, path.with_name(name.replace("QZX", "ABC"))))))
    return found


def test_two_sets_of_files_in_one_folder_are_named_file_by_file(built, tmp_path):
    """A note of another name, and a file in lower case, belong to no set."""
    places = second_set(built)
    (places[-1][0].with_name("notes-S01-01-Recovery.md")).write_text("# Text\n", encoding="utf-8")
    for k, (new, old) in enumerate(places):
        said = pc.double_at(built.out)
        assert str(new) in said and str(old) in said, old.name
        assert said.count(", and no command works beside both") == len(places) - k
        assert said.count("it needs a name of another form") == sum("ParseRows" not in path.name for path, _old in places[k:])
        assert ("a note needs a name" in said) == any("ParseRows" in path.name for path, _old in places[k:])
        old.rename(tmp_path / f"taken-{k}")
    assert pc.double_at(built.out) == "" and pf.spec_from_copies(built.out) == built.spec


def test_two_sets_of_files_without_a_fields_copy_stay_as_they_are(built):
    second_set(built)
    for path in built.out.rglob("*-Fields.json"):
        path.unlink()
    assert pc.double_at(built.out) == ""


def manifest(built, name, *rels):
    place = built.out.parent / "Plan-Build" / built.out.name / f"{name}-build-manifest.json"
    place.parent.mkdir(parents=True, exist_ok=True)
    place.write_text(json.dumps({"files": dict.fromkeys(rels, "0")}), encoding="utf-8")
    return place


def test_each_half_of_a_plan_is_compared_with_its_own_manifest(tmp_path):
    """The sprints at the root belong to another plan than the `Meta-` half beside them."""
    built = Built(tmp_path, meta=True)
    shutil.copytree(built.half / SPRINT, built.out / SPRINT)
    _first, old = second_session(built)
    new = (built.half / SECOND).parent
    root = manifest(built, "QZX", *[path.relative_to(built.out).as_posix() for path in (built.out / SPRINT).rglob("*-Fields.json")], f"{SPRINT}/Session-02-Aside/a.md")
    manifest(built, "QZX-META", SECOND)
    for said in (pc.double_at(built.out), pc.double_at(built.out, manifest=root), pc.double_at(built.half), pc.double_at(new / "QZX-S01-02-Recovery.md")):
        assert f"{old} is not in the manifest" in said and f"{new} is not in the manifest" not in said
    pc.check_folders(built.out, root)  # a reader of the root plan alone opens no file of the half
    _place, root_old = (built.out / SECOND).parent, Path(shutil.copytree((built.out / SECOND).parent, built.out / SPRINT / "Session-02-Zebra"))
    assert f"{root_old} is not in the manifest" in pc.double_at(built.out, manifest=root)


def test_two_manifests_for_one_plan_name_no_folder_as_old(built):
    """A new abbreviation leaves the old manifest beside the new one."""
    _first, _old = second_session(built)
    manifest(built, "ABC", SECOND)
    manifest(built, "QZX", f"{SPRINT}/Session-02-Aside/a.md")
    assert "Nobody can tell here" in pc.double_at(built.out) and "is not in the manifest" not in pc.double_at(built.out)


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


# ---- where the plan stands, and how somebody spells its path

def moved_to(built, top):
    """The whole project below another folder, and the folder of its plan."""
    shutil.copytree(built.root, top / built.root.name)
    return top / built.root.name / built.out.relative_to(built.root)


@pytest.mark.parametrize("name", ["Sprint-42-fixes", "Sprint-42-fixes/Session-07-rows", "plain", "Sprint-1-x/Outputs/y"])
@pytest.mark.parametrize("make", [None, second_sprint, second_session, second_task])
def test_no_name_above_the_plan_changes_the_answer(built, tmp_path, name, make):
    if make:
        make(built)
    plan = moved_to(built, tmp_path / name)
    session = (plan / SECOND).parent
    for path in (plan, plan / SPRINT, session, plan / SECOND, plan / "QZX-Master-Plan.md", plan.parent, tmp_path / name):
        said = pc.double_at(path)
        assert ("no command works beside both" in said) == (make is not None), path
        assert said == "" or str(plan / SPRINT) in said


def test_a_plan_folder_can_have_the_name_of_a_sprint(built):
    _first, old = second_session(built)
    plan = built.out.rename(built.out.with_name("Sprint-07-Ledger"))
    for path in (plan, plan / SPRINT, plan / SECOND):
        assert str(plan / old.relative_to(built.out)) in pc.double_at(path)


@pytest.mark.skipif(os.path.normcase("A") == "A", reason="this system tells two spellings of one name apart")
def test_a_path_in_another_letter_case_is_read_as_the_disk_spells_it(built):
    first, old = second_session(built)
    said = pc.double_at(first)
    assert str(old) in said
    for spell in (str.lower, str.upper, str.swapcase):
        rel = spell(str(built.half.relative_to(built.root)))
        for path in (built.root / rel, built.root / rel / spell(SPRINT), built.root / rel / spell(SPRINT) / spell(first.name), built.root / rel / spell(SECOND)):
            assert pc.double_at(path) == said, path
        with pytest.raises(pc.DoubleFolder) as stop:
            pc.check_folders(built.root / rel)
        assert str(stop.value) == said


def test_a_path_from_the_working_folder_gives_the_answer_of_the_full_one(built, monkeypatch):
    first, _old = second_session(built)
    said = pc.double_at(built.out)
    for folder, paths in ((built.root, [built.out.relative_to(built.root)]), (built.out, [".", SPRINT, SECOND]), (first, [".", "..", "../..", Path(SECOND).name])):
        monkeypatch.chdir(folder)
        for path in paths:
            assert pc.double_at(path) == said, (folder, path)


@pytest.mark.parametrize("has_master", [True, False])
def test_a_plan_below_outputs_is_no_part_of_the_plan_around_it(built, has_master):
    """A test fixture or a saved plan. It is checked when a path names it, and only then."""
    fixture = (built.out / FIRST).parent / "Outputs" / "fixture"
    shutil.copytree(built.out / SPRINT, fixture / SPRINT, ignore=shutil.ignore_patterns("Outputs"))
    if has_master:
        (fixture / "QZX-Master-Plan.md").write_text("# Fixture\n", encoding="utf-8")
    shutil.copytree((fixture / SECOND).parent, fixture / SPRINT / "Session-02-Aside")
    for path in (built.out, built.out / SPRINT, built.out / FIRST, fixture.parent.parent, built.out.parent, built.root):
        assert pc.double_at(path) == "", path
    pc.check_below(built.root)
    for path in (fixture.parent, fixture, fixture / SPRINT, fixture / SECOND, (fixture / SECOND).parent):
        assert str(fixture / SPRINT / "Session-02-Aside") in pc.double_at(path), path
    _first, old = second_session(built)  # a double state of the plan itself still counts, also from its `Outputs/`
    for path in (built.out, built.out / FIRST, fixture.parent, fixture.parent / "report.md", built.root):
        said = pc.double_at(path)
        assert str(old) in said and str(fixture) not in said, path


def test_a_nested_plan_is_left_out_too(built):
    nested = (built.out / FIRST).parent / "samples" / "one"
    shutil.copytree(built.out / SPRINT, nested / SPRINT, ignore=shutil.ignore_patterns("samples"))
    (nested / "ABC-Master-Plan.md").write_text("# Sample\n", encoding="utf-8")
    (built.out / "QZX-Master-Plan.md").write_text("# Plan\n", encoding="utf-8")
    shutil.copytree((nested / SECOND).parent, nested / SPRINT / "Session-02-Aside")
    pc.check_below(built.root)
    assert pc.double_at(built.out) == "" and "Session-02-Aside" in pc.double_at(nested)


def family(built):
    """{a name: the folder of a plan}: an outer plan with a half, two plans nested in it, and a fixture below `Outputs/`."""
    sprint = built.out / SPRINT
    plans = {"outer": built.out, "half": built.out / "Meta-QZX", "one": built.out / "Subplans" / "One", "two": (built.out / FIRST).parent / "samples" / "Two",
             "fixture": (built.out / FIRST).parent / "Outputs" / "saved" / "Three"}
    kept = built.root / "kept"
    shutil.copytree(sprint, kept)
    for name, plan in plans.items():
        if name != "outer":
            shutil.copytree(kept, plan / SPRINT)
        (plan / f"{'QZX-META' if name == 'half' else 'QZX'}-Master-Plan.md").write_text("# Plan\n", encoding="utf-8")
    shutil.rmtree(kept)
    return plans


@pytest.mark.parametrize("name", [None, "outer", "half", "one", "two", "fixture"])
def test_each_folder_of_a_tree_asks_the_plan_that_holds_it_and_each_plan_below_it(built, name):
    """The expected answer comes from the files that `files_below` gives, and from the folders above the path."""
    plans = family(built)
    old = ""
    if name:
        first = (plans[name] / SECOND).parent
        old = str(shutil.copytree(first, first.with_name("Session-02-Aside")))
    refused = set()
    for path in (built.root, *(path for path in built.root.rglob("*") if path.is_dir() and ".git" not in path.parts)):
        holder = next((above for above in (path, *path.parents) if above in plans.values()), None)
        asked = {holder} | {file.parents[2] for file in sp.files_below(path, "*-Fields.json")}
        said = pc.double_at(path)
        assert bool(said) == (name is not None and plans[name] in asked), path
        if said:
            assert old in said, path
            refused.add(path)
    assert bool(refused) == (name is not None)
    if name:
        assert {plans[name], plans[name] / SPRINT, Path(old), plans[name].parent} <= refused
        assert (plans["outer"] in refused) == (name in ("outer", "half"))


def test_the_files_below_a_folder_leave_out_outputs_and_nested_plans_for_each_pattern(tmp_path):
    plan, kept = tmp_path / "Plan", []
    for rel, counts in (("ABC-Master-Plan.md", True), ("a/one.json", True), ("a/b/two.json", True), ("a/Outputs/three.json", False), ("a/nested/XYZ-Master-Plan.md", False),
                        ("a/nested/b/four.json", False), ("Meta-ABC/ABC-META-Master-Plan.md", True), ("Meta-ABC/five.json", True)):
        path = plan / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{}", encoding="utf-8")
        kept += [path] if counts else []
    assert sp.files_below(plan, "*.json") == sorted(path for path in kept if path.suffix == ".json")
    assert sp.files_below(plan) == sp.collect_plan_files([plan]) == sorted(path for path in kept if path.suffix == ".md")
    assert [path.name for path in sp.files_below(plan / "a" / "nested", "*.json")] == ["four.json"]


@pytest.mark.parametrize("half", ["", "Exec-ABC/"])
def test_with_outputs_only_a_second_plan_is_left_out(tmp_path, half):
    """Each row: a file of the plan, and whether it counts when somebody names the plan folder."""
    plan, kept = tmp_path / "Plan", []
    own = f"{half}Sprint-01-A/Session-01-B"
    rows = [
        ("ABC-Master-Plan.md", True), (f"{own}/ABC-S01-01-01-Opus-C.md", True), (f"{own}/Outputs/report.md", True), (f"{own}/Outputs/deep/report.md", True),
        # a lone copy of a Master Plan, and a sprint folder without a session, are reports
        (f"{own}/Outputs/drafts/ABC-Master-Plan.md", True), (f"{own}/Outputs/drafts/notes.md", True), (f"{own}/Outputs/sizes/Sprint-01-A/sizes.md", True), ("lone/XYZ-Master-Plan.md", True), ("lone/a.md", True),
        # a saved plan: with a Master Plan, without one, and with a half
        (f"{own}/Outputs/saved/XYZ-Master-Plan.md", False), (f"{own}/Outputs/saved/notes.md", False), (f"{own}/Outputs/saved/Sprint-01-A/Session-01-B/x.md", False),
        (f"{own}/Outputs/bare/Sprint-01-A/Session-01-B/x.md", False), (f"{own}/Outputs/bare/Sprint-01-A/XYZ-S01-Sprint-Plan.md", False),
        (f"{own}/Outputs/halved/XYZ-Master-Plan.md", False), (f"{own}/Outputs/halved/Meta-XYZ/Sprint-01-A/Session-01-B/x.md", False),
        # a plan saved into `Outputs/` itself keeps the reports beside it
        ("Outputs/report.md", True), ("Outputs/deep/report.md", True), ("Outputs/XYZ-Master-Plan.md", False), ("Outputs/Sprint-01-A/Session-01-B/x.md", False), ("Outputs/Sprint-01-A/XYZ-S01-Sprint-Plan.md", False),
        # a nested plan outside of `Outputs/`, which needs no session
        ("nested/XYZ-Master-Plan.md", False), ("nested/notes.md", False), ("nested/Sprint-01-A/XYZ-S01-Sprint-Plan.md", False),
        ("paired/XYZ-Master-Plan.md", False), ("paired/Meta-XYZ/XYZ-META-Master-Plan.md", False), ("paired/Meta-XYZ/Sprint-01-A/XYZ-META-S01-Sprint-Plan.md", False)]
    if half:
        rows.append((f"{half}ABC-Master-Plan.md", True))
    rows += [(f"{Path(rel).parent.as_posix()}/{k}.json", counts) for k, (rel, counts) in enumerate(rows) if Path(rel).parent != Path("Outputs")]  # one name in each folder
    for rel, counts in rows:
        path = plan / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("# Text\n", encoding="utf-8")
        kept += [path] if counts else []
    assert sp.files_below(plan, "*.json", outputs=True) == sorted(path for path in kept if path.suffix == ".json")
    kept_md = [path for path in kept if path.suffix == ".md"]
    assert sp.files_below(plan, outputs=True) == sorted(kept_md)
    assert sp.files_below(plan, "*Master-Plan*.md", outputs=True) == sorted(path for path in kept if "Master-Plan" in path.name)
    for rel, counts in rows:  # the search for one name goes a shorter way and gives the same answer
        name = Path(rel).name
        assert sp.files_below(plan, name, outputs=True) == sorted(path for path in kept if path.name == name), name
    assert sp.files_below(plan, "none.md", outputs=True) == []
    for inside in (own, f"{own}/Outputs/saved", f"{own}/Outputs/bare", f"{own}/Outputs/halved", "Outputs/Sprint-01-A", "nested", "paired"):
        below = [plan / rel for rel, counts in rows if rel.startswith(f"{inside}/") and rel.endswith(".md") and (counts or inside != own)]
        assert sp.files_below(plan / inside, outputs=True) == sorted(below), inside


def test_a_half_in_outputs_itself_is_left_out_with_its_master_plan(tmp_path):
    for rel in ("ABC-Master-Plan.md", "Outputs/report.md", "Outputs/XYZ-Master-Plan.md", "Outputs/Exec-XYZ/Sprint-01-A/XYZ-S01-Sprint-Plan.md", "Outputs/Exec-none/a.md"):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text("# Text\n", encoding="utf-8")
    assert [path.relative_to(tmp_path).as_posix() for path in sp.files_below(tmp_path, outputs=True)] == ["ABC-Master-Plan.md", "Outputs/Exec-none/a.md", "Outputs/report.md"]


PLAN_COMMANDS = {
    # {the command: (the call with a plan folder and the config, what it prints about `BROKEN_TASK`)}
    "token_saver_scan": (lambda path, config: token_saver_scan.main(["--plan", str(path), "--config", str(config)]), "docs/none-at-all.md"),
    "lint_task_file_structure": (lambda path, config: lint_task_file_structure.main([str(path), "--config", str(config)]), "has no '> [!verify]' callout"),
    "lint_verification_gates": (lambda path, _config: gate_lint(path), "git diff --name-only | wc -l"),
}


def gate_lint(path):
    with mock.patch.object(sys, "argv", ["lint", str(path), "--no-execute"]), pytest.raises(SystemExit) as stop:
        lint_verification_gates.main()
    return stop.value.code


BROKEN_TASK = """# Task: Parse the rows

**Task ID:** QZX-S01-01-01
**Agent:** Sonnet
**Depends On:** None
**Output:** `src/none.py`

## Required Context

| # | File | Lines |
|---|------|-------|
| 1 | `docs/none-at-all.md` | All |

## Execution Steps

1. Parse them.

## Verification Commands

**After:**

```bash
git diff --name-only | wc -l
# expect: 0 broken rows
```
"""


@pytest.mark.parametrize("name", PLAN_COMMANDS)
@pytest.mark.parametrize(("place", "has_master", "has_copies"), [("fixture", True, True), (".", True, True), ("fixture", False, True), ("fixture", False, False)])
def test_a_saved_plan_changes_no_answer(tmp_path, capsys, name, place, has_master, has_copies):
    plan = Plan(tmp_path, capsys)
    plan.config_path.write_text(plan.config_path.read_text(encoding="utf-8") + "context:\n  token_saver: true\n", encoding="utf-8")
    plan.fill()
    assert built_line(plan.run("build")[1]).startswith("built ")
    session = (plan.out / FIRST).parent
    report = session / "Outputs" / "report.md"
    report.parent.mkdir(exist_ok=True)
    report.write_text("# Report\n", encoding="utf-8")

    def answers(*paths):
        found = []
        for path in paths:
            capsys.readouterr()
            found.append((PLAN_COMMANDS[name][0](path, plan.config_path), *capsys.readouterr()))
        return found

    before = answers(plan.out, session)
    saved = session / "Outputs" / place
    shutil.copytree(plan.out / SPRINT, saved / SPRINT, ignore=shutil.ignore_patterns("Outputs", *([] if has_copies else ["*-Fields.json"])))
    if has_master:
        (saved / "QZX-Master-Plan.md").write_text("# Plan\n\n**Token Saver:** on\n", encoding="utf-8")
    for path in (saved / SPRINT).rglob("*-S01-01-01-*.md"):
        path.write_text(BROKEN_TASK, encoding="utf-8")
    assert answers(plan.out, session) == before
    sign = PLAN_COMMANDS[name][1]
    assert sign in answers(saved / SPRINT)[0][1], "a path into the saved plan still reads it"
    assert not any(sign in out for _code, out, _err in before)


# ---- each script that reads a plan folder

SCRIPTS = Path(pc.__file__).parent
SEARCHES = {"glob", "rglob", "iglob", "iterdir", "walk", "listdir", "scandir", "collect_plan_files", "files_below", "markdown_files", "_on_disk"}
PLAN_WORD_RE = re.compile(r"(?i)(?<!i)sprint|orchestration|recovery|master.plan|task.files?\b|fields\.json|session.(?:dir|folder)")
# {the script: the call that stops it beside two folders or two files of one number}
ASKS = {
    "accept_runner_return": "double_at", "auto_run": "open_session_lines", "check_runs": "spec_from_copies", "check_session_fill": "double_at", "closeout_session": "check_folders", "discovery_repairs": "double_at",
    "dispatch_preflight": "double_at", "estimate_reconcile": "typed_sizes", "flag_subject_diff": "double_at", "lint_context_part": "double_at", "lint_execution_input": "double_at",
    "lint_plan_strategy": "double_at", "lint_task_file_structure": "double_at", "lint_verification_gates": "double_at", "outputs_coverage": "double_at", "plan_add_sessions": "double_at",
    "plan_build": "double_at", "plan_checks": "check_folders", "plan_copies": "check_folders", "plan_decisions": "load_graph", "plan_dependencies": "scan_orchestrations", "plan_fields_command": "check_folders", "prompt_compare": "open_task",
    "release_review": "double_at", "resolve_next_session": "check_folders", "scaffold_deviations": "spec_from_copies", "scaffold_plan": "double_at", "spawn_lists": "check_folders",
    "token_saver_derived": "typed_sizes", "token_saver_scan": "check_below", "token_saver_typed": "check_folders",
}
# {the script, which has no command: the scripts that load it and ask first}
BEHIND = {
    "left_out_checks": ("lint_verification_gates", "plan_build"), "lint_execution_input_plan": ("lint_gate_checks_layers",),
    **dict.fromkeys(("lint_gate_checks_census", "lint_gate_checks_commands", "lint_gate_checks_destructive", "lint_gate_checks_dispatch", "lint_gate_checks_layers", "lint_gate_checks_measure",
                     "lint_gate_checks_ownset", "lint_gate_checks_plan", "lint_gate_checks_verify", "lint_gate_glob_tool"), ("lint_verification_gates",)),
    **dict.fromkeys(("plan_built_checks", "plan_citation_checks", "plan_code_checks", "plan_name_checks", "plan_open_checks", "plan_path_checks", "plan_spend_checks", "plan_texts"), ("plan_checks",)),
    "plan_files": ("token_saver_scan", "lint_task_file_structure", "lint_verification_gates", "discovery_repairs", "scaffold_plan"),
    "plan_build_checks": ("plan_build", "plan_add_sessions"), "plan_typed_build": ("plan_build", "plan_fields_command"), "plan_run_places": ("plan_fields_command",),
    "plan_fields_write": ("plan_fields_command",), "plan_writeback": ("plan_fields_command",),
    **dict.fromkeys(("plan_fields", "plan_price_rules", "plan_question_types", "plan_resolve_rules", "plan_settle"), ("plan_build", "plan_fields_command", "plan_checks", "spawn_lists")),
    **dict.fromkeys(("render_guards", "render_links", "render_tables", "render_window", "scaffold_render"), ("plan_build", "plan_fields_command", "spawn_lists")),
    "run_proofs": ("check_runs",), "typed_surfaces": ("spawn_lists", "typed_targets"), **dict.fromkeys(("plan_headings", "plan_spec_base", "plan_step_rules"), ("scaffold_plan",)),
}
# {the script: why an old folder cannot mislead it}
REASONS = {
    **dict.fromkeys(("artifact_upgrade", "doctor_audits", "doctor_cli", "doctor_sweeps", "lessons_migration"), "It reads the installed files and the indexes, and no file of a sprint."),
    **dict.fromkeys(("change_closeout", "check_identifier_leaks", "check_plan_plugin_paths", "check_section_citations"), "It names each hit by the path of its file. It adds nothing up and picks no session."),
    "check_prior_sprint_outputs": "It takes each Outputs folder from the path in a row of the Master Plan, and searches for Master Plans only.",
    "impact_search": "It searches the files of the project for a name, and prints each hit by its path.",
    **dict.fromkeys(("parse_plans", "plan_preflight"), "It finds the plans by their Master Plan and goes into no sprint folder."),
    "plan_questions_spec": "Its `files_below` is a method of the subject, which lists the files of one folder that a question names.",
    "plan_register": "It refuses a plan folder that holds any file.",
    "score_backlog": "It reads the backlog, and no plan folder.",
}


def _calls(tree):
    return {getattr(node.func, "attr", getattr(node.func, "id", "")) for node in ast.walk(tree) if isinstance(node, ast.Call)}


def _words(tree):
    """The names and the texts of a script, less its docstrings."""
    docs = {id(node.body[0].value) for node in ast.walk(tree)
            if isinstance(node, (ast.Module, ast.FunctionDef, ast.ClassDef)) and node.body and isinstance(node.body[0], ast.Expr)}
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docs:
            yield node.value
        elif isinstance(node, (ast.Name, ast.Attribute)):
            yield node.id if isinstance(node, ast.Name) else node.attr


@pytest.fixture(scope="module")
def trees():
    return {path.stem: ast.parse(path.read_text(encoding="utf-8")) for path in SCRIPTS.glob("*.py")}


def test_the_list_names_each_script_that_searches_a_plan_folder(trees):
    """A new script that reads plan folders comes into one of the three lists. Without its row this test fails."""
    found = {name for name, tree in trees.items() if _calls(tree) & SEARCHES and any(map(PLAN_WORD_RE.search, _words(tree)))}
    lists = [set(ASKS), set(BEHIND), set(REASONS)]
    assert found - set().union(*lists) == set(), "these scripts search a plan folder and have no row"
    assert set().union(*lists) - found == set(), "these rows name a script that searches no plan folder"
    assert sum(map(len, lists)) == len(set().union(*lists))


def test_each_row_of_the_list_holds(trees):
    for name, call in ASKS.items():
        assert call in _calls(trees[name]), f"{name} no longer calls {call}"
    for name, loaders in BEHIND.items():
        for loader in loaders:
            seen, rest = set(), [loader]
            while rest and name not in seen:
                one = rest.pop()
                if one in trees and one not in seen:
                    seen.add(one)
                    rest += [node.module for node in ast.walk(trees[one]) if isinstance(node, ast.ImportFrom) and node.module]
                    rest += [alias.name for node in ast.walk(trees[one]) if isinstance(node, ast.Import) for alias in node.names]
            assert name in seen, f"{loader} does not load {name}"


# ---- each function that can receive `DoubleFolder`

RAISERS = {"check_folders", "check_below", "spec_from_copies", "first_open_session", "scan_orchestrations", "open_task", "typed_sizes", "_refuse_double", "_sizes_behind", "load_graph", "_own_graph", "held_state"}
# The `with` blocks that catch the error, as a `try` does.
CATCHING_BLOCKS = {"double_folder_stop"}
CATCHES_RE = re.compile(r"DoubleFolder|ValueError|BROKEN|CloseoutRefusal|\bException\b")
# {the function without a catch: the functions that catch the error for it}
HANDED_ON = {
    ("check_runs", "_of_plan"): [("check_runs", "main")], ("closeout_session", "_find_recovery"): [("closeout_session", "main")], ("plan_block_checks", "_compared"): [("plan_checks", "run_checks")],
    ("plan_copies", "spec_from_copies"): [("plan_checks", "_open_warnings"), ("scaffold_deviations", "_halves"), ("spawn_prompt", "main")], ("plan_copies", "check_below"): [("plan_copies", "double_at"), ("token_saver_scan", "main")],
    ("prompt_compare", "compare"): [("prompt_compare", "check_prompt")], ("resolve_next_session", "scan_orchestrations"): [("resolve_next_session", "main"), ("auto_run", "double_folder_stop"), ("plan_chain", "last_sprint_failures")],
    ("plan_decisions", "_graph"): [("plan_decisions", "read_plans"), ("plan_decisions", "main")],
    ("plan_decisions", "_dependents"): [("plan_decisions", "main")], ("plan_decisions", "cmd_runnable"): [("plan_decisions", "main")],
    ("plan_decisions", "held_state"): [("auto_run", "double_folder_stop")],
    ("plan_dependencies", "find_sessions"): [("plan_decisions", "read_plans"), ("plan_decisions", "main"), ("plan_chain", "cmd_boundary"), ("auto_run", "double_folder_stop")],
    ("plan_chain", "check_gates_placed"): [("plan_chain", "cmd_boundary")],
    ("resolve_next_session", "resolve"): [("resolve_next_session", "main")], ("resolve_next_session", "first_open_session"): [("auto_run", "double_folder_stop"), ("plan_chain", "last_sprint_failures")],
    ("scaffold_deviations", "_half"): [("scaffold_deviations", "_halves")], ("spawn_lists", "_opened"): [("spawn_prompt", "main")], ("spawn_prompt", "_call"): [("spawn_prompt", "main")],
    ("token_saver_typed", "__init__"): [("token_saver_typed", "_asked")], ("token_saver_typed", "_view"): [("token_saver_typed", "_asked")],
    ("typed_targets", "_sizes_behind"): [("estimate_reconcile", "typed_copies"), ("token_saver_derived", "writeset_figures"), ("token_saver_derived", "_write_writeset")],
}


def _handlers(node):
    return " ".join(ast.unparse(handler.type) if handler.type else "Exception" for handler in node.handlers)


def _open_calls(tree):
    """(the function, the call) of each call of `RAISERS` that stands in no `try` and no `with` which catches the error."""
    def walk(node, function, is_caught):
        for child in ast.iter_child_nodes(node):
            name, caught = function, is_caught
            if isinstance(child, ast.FunctionDef):
                name, caught = child.name, False
            elif isinstance(node, ast.Try) and child in node.body:
                caught = caught or bool(CATCHES_RE.search(_handlers(node)))
            elif isinstance(node, ast.With) and child in node.body:
                caught = caught or any(getattr(getattr(item.context_expr, "func", None), "id", "") in CATCHING_BLOCKS for item in node.items)
            if isinstance(child, ast.Call) and not caught and getattr(child.func, "id", getattr(child.func, "attr", "")) in RAISERS:
                yield name
            yield from walk(child, name, caught)
    return set(walk(tree, "", False))


def test_each_function_that_can_receive_the_error_catches_it_or_has_a_row(trees):
    found = {(name, function) for name, tree in trees.items() for function in _open_calls(tree)}
    assert found - set(HANDED_ON) == set(), "these functions let the error through and have no row"
    assert set(HANDED_ON) - found == set(), "these rows name a function that lets no error through"
    for row in HANDED_ON.values():
        for name, function in row:
            body = next(node for node in ast.walk(trees[name]) if isinstance(node, ast.FunctionDef) and node.name == function)
            assert any(CATCHES_RE.search(_handlers(node)) for node in ast.walk(body) if isinstance(node, ast.Try)), (name, function)
