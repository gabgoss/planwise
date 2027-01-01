"""Tests for scripts/plan_settle.py: the ids of the warnings, the dismissals, the outcomes file and the count of right and wrong hits."""

import json
import os
import sys
import threading
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import plan_checks as pc
import plan_settle as ps


def hit(text="Write the rows somehow.", check="loose-command", severity="WARNING", field="task[0].steps[0].text", session="S01-01", file="docs/plan/a.md", **more):
    return {**pc.finding(check=check, severity=severity, message="Say how.", command=text, field=field, session=session, file=file, line=3), **more}


def dismiss(row, reason="A sample", **more):
    return {"ask": row if isinstance(row, str) else ps.hit_id(row), "answer": "dismiss", **({"reason": reason} if reason else {}), **more}


def settle(findings, answers, *, ran=("loose-command", "todo"), sessions=None, **more):
    """A call behind a run of two checks over the whole plan. A list of names stands for checks that left out no session."""
    return ps.settle(findings, answers, ran=ran if isinstance(ran, dict) else dict.fromkeys(ran, frozenset()), sessions=sessions, **more)


def states(folder, abbrev="QZX"):
    path = folder / f"{abbrev}-outcomes.jsonl"
    return [(row["id"], row["state"]) for row in map(json.loads, path.read_text(encoding="utf-8").splitlines())]


# --- the id ---

def test_the_id_reads_check_field_and_text_only():
    row = hit()
    assert ps.HIT_ID_RE.fullmatch(ps.hit_id(row)) and ps.hit_id(row).startswith("loose-command:")
    assert ps.hit_id({**row, "line": 9, "message": "Other", "command": "Write  the\n rows somehow. ", "file": "b.md"}) == ps.hit_id(row)
    others = [hit("Write the rows."), hit(check="todo"), hit(field="task[0].steps[1].text")]
    assert len({ps.hit_id(other) for other in (row, *others)}) == 4
    assert ps.hit_id({**row, "command": None}) == ps.hit_id({**row, "command": ""})
    assert ps.hit_id(hit("\ud800"))


# --- what stays open ---

def test_a_warning_is_open_and_an_error_is_not_returned():
    row = hit()
    assert settle([row, hit(severity="ERROR")], []) == [{**row, "id": ps.hit_id(row)}]
    assert len(settle([row, {**row, "line": 8}], [])) == 2, "both places are shown"


def test_a_dismissal_with_a_reason_closes_the_hit_and_one_without_does_not():
    row, notes = hit(), []
    assert settle([row, hit("Other.")], [dismiss(row)], notes=notes)[0]["command"] == "Other."
    for reason in (None, " ", 4):
        notes.clear()
        assert len(settle([row], [dismiss(row, reason)], notes=notes)) == 1
        assert any("`reason`" in note and ps.hit_id(row) in note for note in notes)


def test_an_entry_with_another_answer_closes_nothing_and_says_so():
    row, notes = hit(), []
    assert len(settle([row], [{**dismiss(row), "answer": "yes"}], notes=notes)) == 1
    assert any("`dismiss`" in note for note in notes)


def test_a_changed_text_opens_the_warning_again():
    old = hit()
    new, notes = hit("Write the rows anyhow."), []
    assert [row["id"] for row in settle([new], [dismiss(old)], notes=notes)] == [ps.hit_id(new)] != [ps.hit_id(old)]
    assert any(ps.hit_id(old) in note and "no hit of this call" in note for note in notes)


def test_an_error_with_an_id_in_the_answers_stays_an_error():
    row, notes = hit(severity="ERROR"), []
    assert settle([row], [dismiss(row)], notes=notes) == [] and row["severity"] == "ERROR"
    assert any("error" in note and ps.hit_id(row) in note for note in notes)


def test_an_answer_to_a_question_and_a_wrong_type_are_left_alone():
    notes = []
    answers = [{"ask": "cases", "about": "x", "answer": "none"}, {"ask": "cases", "answer": "dismiss"}, "x", None, {"ask": 4}, {"ask": ["a:b"]}, {}]
    assert len(settle([hit()], answers, notes=notes)) == 1 and not any("answers" in note for note in notes)
    assert len(settle([hit()], None)) == 1


def test_a_warning_of_a_check_of_version_1_opens_nothing_and_goes_to_the_notes():
    notes = []
    assert settle([hit(check="verify-callout")], [], notes=notes) == []
    assert any("verify-callout S01-01 docs/plan/a.md:3: Say how." in note for note in notes)


@pytest.mark.parametrize("held", [{}, {"ran": ["todo"]}, {"sessions": None}])
def test_a_caller_that_forgets_what_ran_or_what_it_read_is_refused(held):
    with pytest.raises(TypeError, match="ran|sessions"):
        ps.settle([], [], **held)


@pytest.mark.parametrize(("call", "named"), [
    ({}, True), ({"ran": ()}, False), ({"ran": ("todo",)}, False), ({"sessions": ["S01-01"]}, True), ({"sessions": ["S01-02"]}, False), ({"sessions": ["S01-02", "S01-01"]}, True)])
def test_only_a_dismissal_that_this_call_could_need_is_told_to_go(tmp_path, call, named):
    row, held = hit(), {"bodies_dir": tmp_path, "abbrev": "QZX"}
    settle([row], [dismiss(row)], **held)
    for answers in ([dismiss(row)], [dismiss("loose-command:*", about="S01-01 task[0]")]):
        notes = []
        settle([], answers, notes=notes, **held, **call)
        assert any("no hit of this call" in note for note in notes) == named, notes


def test_a_dismissal_whose_session_nobody_knows_stays_when_only_one_session_was_read(tmp_path):
    for answer in (dismiss(hit()), dismiss("loose-command:*", about="docs/plan/a.md")):
        for more in ({}, {"bodies_dir": tmp_path, "abbrev": "QZX"}):
            notes = []
            settle([], [answer], sessions=["S01-01"], notes=notes, **more)
            assert not any("no hit of this call" in note for note in notes)


def test_a_dismissal_of_a_hit_of_two_sessions_is_told_to_go_when_both_were_read(tmp_path):
    rows, held = [hit(), hit(session="S01-02")], {"bodies_dir": tmp_path, "abbrev": "QZX"}
    settle(rows, [dismiss(rows[0])], **held)
    for sessions, named in ((["S01-01"], False), (["S01-01", "S01-02"], True)):
        notes = []
        settle([], [dismiss(rows[0])], sessions=sessions, notes=notes, **held)
        assert any("no hit of this call" in note for note in notes) == named


# --- one entry for many hits ---

@pytest.mark.parametrize(("about", "closed"), [
    ("docs/plan/a.md", 2), ("./docs\\plan\\a.md", 2), ("docs/plan", 3), ("docs/plan/", 3), ("docs/pla", 0), ("S01-01 task[0].steps[0].text", 2),
    ("S01-01 task[0].steps[0]", 2), ("S01-01 task[0]", 3), ("S01-02 task[0]", 1), ("S01-01 tas", 0), ("S01-01 task", 3), ("task[0]", 0), ("facts[rows]", 1)])
def test_one_entry_closes_each_hit_of_a_check_in_a_file_a_folder_or_a_field(about, closed):
    rows = [hit("One."), hit("Two."), hit("Three.", field="task[0].steps[1].text", file="docs/plan/b.md"), hit("Four.", session="S01-02", file="notes.md"),
            hit("Five.", field="facts[rows].value", session="", file="other.md")]
    beside, notes = hit("One.", check="todo"), []
    left = settle([*rows, beside], [dismiss("loose-command:*", about=about)], notes=notes)
    assert len(left) == 6 - closed and beside["check"] in {row["check"] for row in left}
    assert any((f"closes {closed} hit" in note if closed else "no hit of this call" in note) and about in note for note in notes)


@pytest.mark.parametrize("about", ["docs/plan/a.md", "docs/plan", "Docs/Plan/A.md", "DOCS\\plan", "Docs/Pla"])
def test_an_entry_names_a_file_as_the_system_reads_it(about):
    """Windows reads two letter cases of a path as one file. Elsewhere they are two files."""
    same = about in ("docs/plan/a.md", "docs/plan") or (os.path.normcase("A") == "a" and about != "Docs/Pla")
    assert (settle([hit()], [dismiss("loose-command:*", about=about)]) == []) == same


@pytest.mark.parametrize("about", [None, "", ".", "./", 3])
def test_an_entry_for_a_whole_check_is_refused(about):
    notes = []
    assert len(settle([hit()], [dismiss("loose-command:*", about=about)], notes=notes)) == 1
    assert any("`about`" in note for note in notes)
    assert len(settle([hit()], [dismiss("loose-command:*", None, about="docs")], notes=notes)) == 1
    assert any("`reason`" in note for note in notes)


# --- the outcomes file ---

def test_the_states_of_a_hit_are_kept_one_line_for_each_change(tmp_path):
    row, call = hit(), {"bodies_dir": tmp_path, "abbrev": "QZX"}
    name = ps.hit_id(row)
    settle([row], [], **call)
    settle([row], [], **call)
    settle([], [], **call)
    settle([row], [], **call)
    settle([row], [dismiss(row)], **call)
    settle([], [], **call)
    assert states(tmp_path) == [(name, "open"), (name, "fixed"), (name, "open"), (name, "dismissed")]
    data = (tmp_path / "QZX-outcomes.jsonl").read_bytes()
    last = json.loads(data.decode().splitlines()[-1])
    assert set(last) == {"id", "check", "session", "field", "state", "reason", "hash"} and last["reason"] == "A sample" and len(last["hash"]) == 64 and b"\r" not in data


@pytest.mark.parametrize(("call", "state"), [
    ({}, "fixed"), ({"sessions": ["S01-01"]}, "fixed"), ({"sessions": ["S01-02"]}, "open"), ({"ran": ()}, "open"), ({"ran": ["todo"]}, "open")])
def test_a_hit_that_this_call_could_not_find_stays_open(tmp_path, call, state):
    settle([hit()], [], bodies_dir=tmp_path, abbrev="QZX")
    settle([], [], bodies_dir=tmp_path, abbrev="QZX", **call)
    assert states(tmp_path)[-1][1] == state


def test_a_check_outside_the_list_is_read_only_when_the_caller_names_it(tmp_path):
    call = {"bodies_dir": tmp_path, "abbrev": "QZX"}
    settle([hit(check="ledger-pin")], [], **call)
    settle([], [], **call)
    assert states(tmp_path)[-1][1] == "open"
    settle([], [], ran=("ledger-pin",), **call)
    assert states(tmp_path)[-1][1] == "fixed"


def test_a_check_that_crashed_fixes_nothing(tmp_path):
    call = {"bodies_dir": tmp_path, "abbrev": "QZX"}
    settle([hit()], [], **call)
    settle([hit(severity="ERROR", message=f"{ps.CRASHED}, so nobody knows")], [], **call)
    assert states(tmp_path)[-1][1] == "open"


LEFT = {"loose-command": {"S01-01"}, "todo": set()}


@pytest.mark.parametrize(("row", "state"), [
    ({}, "open"), ({"session": "S01-02"}, "fixed"), ({"check": "todo"}, "fixed"), ({"session": "", "field": "facts[rows].value"}, "fixed"),
    ({"session": "", "field": "S01 Goal"}, "open"), ({"session": "", "field": "S02 Goal"}, "fixed"), ({"session": "", "field": "S01x Goal"}, "fixed")])
def test_a_hit_of_a_session_that_its_check_left_out_stays_as_it_is(tmp_path, row, state):
    call = {"bodies_dir": tmp_path, "abbrev": "QZX"}
    settle([hit(**row)], [], **call)
    settle([], [], ran=LEFT, **call)
    assert states(tmp_path)[-1][1] == state
    settle([], [], ran=LEFT, sessions=["S01-01", "S01-02"], **call)
    assert states(tmp_path)[-1][1] == state
    settle([], [], **call)
    assert states(tmp_path)[-1][1] == "fixed" and LEFT == {"loose-command": {"S01-01"}, "todo": set()}


def test_a_hit_of_two_sessions_keeps_the_one_that_its_check_left_out(tmp_path):
    call = {"bodies_dir": tmp_path, "abbrev": "QZX"}
    settle([hit(), hit(session="S01-02")], [], **call)
    settle([hit(session="S01-02")], [], ran=LEFT, **call)
    settle([], [], ran=LEFT, **call)
    assert states(tmp_path) == [(ps.hit_id(hit()), "open")]


@pytest.mark.parametrize(("row", "about", "named"), [
    ({}, None, False), ({}, "S01-01 task[0]", False), ({}, "docs/plan/a.md", False), ({}, "S01 Goal", False), ({"session": "S01-02"}, None, True), ({"session": "S01-02"}, "S01-02 task[0]", True),
    ({"check": "todo"}, "docs/plan/a.md", True)])
def test_a_dismissal_in_a_session_that_its_check_left_out_is_not_idle(tmp_path, row, about, named):
    row, held = hit(**row), {"bodies_dir": tmp_path, "abbrev": "QZX"}
    answer = dismiss(f"{row['check']}:*", about=about) if about else dismiss(row)
    settle([row], [answer], **held)
    for more in (held, {}) if about or not named else (held,):
        notes = []
        settle([], [answer], ran=LEFT, notes=notes, **more)
        assert any("no hit of this call" in note for note in notes) == named, notes


def test_one_hit_of_two_sessions_is_fixed_when_both_are_read(tmp_path):
    call = {"bodies_dir": tmp_path, "abbrev": "QZX"}
    settle([hit(), hit(session="S01-02")], [], **call)
    settle([], [], sessions=["S01-01"], **call)
    assert states(tmp_path)[-1][1] == "open"
    settle([hit()], [], sessions=["S01-01"], **call)
    settle([], [], sessions=["S01-01"], **call)
    assert states(tmp_path)[-1][1] == "open", "S01-02 still holds it"
    settle([], [], **call)
    assert states(tmp_path)[-1][1] == "fixed"


def kept(folder):
    """The last line of the outcomes file as (state, session), and the number of lines."""
    rows = [json.loads(line) for line in (folder / "QZX-outcomes.jsonl").read_text(encoding="utf-8").splitlines()]
    return (rows[-1]["state"], rows[-1]["session"]), len(rows)


def test_a_hit_that_is_open_in_an_unread_session_stays_open(tmp_path):
    call, two = {"bodies_dir": tmp_path, "abbrev": "QZX"}, [hit(), hit(session="S01-02")]
    here = [dismiss("loose-command:*", about="S01-01 task[0]")]
    settle(two, here, **call)
    assert kept(tmp_path) == (("open", "S01-01, S01-02"), 1)
    assert settle(two[:1], here, sessions=["S01-01"], **call) == []
    assert kept(tmp_path) == (("open", "S01-01, S01-02"), 1)
    settle(two[:1], here, **call)
    assert kept(tmp_path) == (("dismissed", "S01-01"), 2)


def test_a_dismissal_keeps_the_sessions_that_a_call_did_not_read(tmp_path):
    call, two = {"bodies_dir": tmp_path, "abbrev": "QZX"}, [hit(), hit(session="S01-02")]
    answer, notes = [dismiss(two[0])], []
    settle(two, answer, **call)
    for one in (0, 1, 0, 1):
        settle([two[one]], answer, sessions=[two[one]["session"]], **call)
    assert kept(tmp_path) == (("dismissed", "S01-01, S01-02"), 1)
    settle([], answer, sessions=["S01-02"], notes=notes, **call)
    assert not any("name no hit" in note for note in notes), notes


def test_a_call_without_a_bodies_folder_writes_no_file_and_says_so(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for more in ({}, {"bodies_dir": tmp_path}, {"abbrev": "QZX"}):
        notes = []
        assert len(settle([hit()], [], notes=notes, **more)) == 1
        assert any("outcome" in note for note in notes) and list(tmp_path.iterdir()) == []


def test_a_call_without_a_hit_makes_no_file(tmp_path):
    settle([hit(severity="ERROR")], [], bodies_dir=tmp_path, abbrev="QZX")
    assert list(tmp_path.iterdir()) == []


def test_a_broken_line_is_passed_over_and_the_next_one_stands_alone(tmp_path):
    path, call = tmp_path / "QZX-outcomes.jsonl", {"bodies_dir": tmp_path, "abbrev": "QZX"}
    settle([hit()], [], **call)
    broken = b'[1]\n{"id": 4}\nnull\n\xff\xfe\n{"id": "loose-command:0", "che'
    path.write_bytes(path.read_bytes() + broken)
    settle([], [], **call)
    settle([], [], **call)
    lines = path.read_bytes().split(b"\n")
    assert json.loads(lines[-2])["state"] == "fixed" and lines[-1] == b"" and lines[-3] == broken.split(b"\n")[-1]


def test_a_file_that_cannot_be_written_gives_a_note_and_keeps_the_answer(tmp_path):
    (tmp_path / "QZX-outcomes.jsonl").mkdir()
    for folder in (tmp_path, tmp_path / "absent"):
        notes = []
        assert len(settle([hit()], [], bodies_dir=folder, abbrev="QZX", notes=notes)) == 1
        assert any("QZX-outcomes.jsonl" in note for note in notes)


def test_several_authors_at_one_time_lose_no_line(tmp_path):
    def author(n):
        for k in range(5):
            settle([hit(f"Row {n} {k}.", session=f"S01-{n:02d}")], [], sessions=[f"S01-{n:02d}"], bodies_dir=tmp_path, abbrev="QZX")
    threads = [threading.Thread(target=author, args=(n,)) for n in range(1, 7)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    found = states(tmp_path)
    assert len({name for name, _state in found}) == 30


# --- the score ---

def _outcomes(plans, plan, *rows):
    folder = plans / "Plan-Build" / plan
    folder.mkdir(parents=True)
    lines = [json.dumps({"id": f"{check}:{n:012x}", "check": check, "session": "", "field": "", "state": state, "reason": "", "hash": ""})
             for check, state, numbers in rows for n in numbers]
    (folder / "QZX-outcomes.jsonl").write_text("\n".join(lines) + "\n{", encoding="utf-8")


def test_the_score_counts_right_and_wrong_hits_over_all_plans(tmp_path):
    _outcomes(tmp_path, "One", ("todo", "open", range(12)), ("todo", "fixed", range(10)), ("vague", "fixed", range(14)), ("late", "open", range(3)))
    _outcomes(tmp_path, "Two", ("todo", "fixed", range(9)), ("todo", "dismissed", range(10, 11)), ("vague", "dismissed", range(1)))
    files, counts = ps.score(tmp_path)
    assert files == 2
    assert counts == {"late": ps.Score(0, 0, 3, False), "todo": ps.Score(19, 1, 2, True), "vague": ps.Score(14, 1, 0, False)}
    lines = ps.score_lines(tmp_path)
    assert lines[0] == "files=2 checks=3" and [line.split()[1] for line in lines[1:]] == ["late", "todo", "vague"]
    assert "right=19 wrong=1 open=2" in lines[2] and "may refuse" in lines[2] and "may refuse" not in lines[3]


@pytest.mark.parametrize(("right", "wrong", "marked"), [(15, 0, True), (14, 0, False), (19, 1, True), (18, 1, False), (0, 15, False)])
def test_the_mark_needs_15_judged_hits_and_95_percent_right(tmp_path, right, wrong, marked):
    _outcomes(tmp_path, "One", ("todo", "fixed", range(right)), ("todo", "dismissed", range(100, 100 + wrong)))
    assert ps.score(tmp_path)[1]["todo"].marked is marked


def test_a_folder_without_outcomes_scores_nothing(tmp_path):
    assert ps.score_lines(tmp_path) == ["files=0 checks=0"]
