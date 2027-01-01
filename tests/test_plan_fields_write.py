"""Tests for scripts/plan_fields_write.py: the order of the writes of `scaffold_plan.py fields`, the hashes, the end of its loop, the files that it may not replace,
and the fields of another session that are missing."""

import contextlib
import json
import re
import shutil
import stat
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import plan_fields_command as fc
import plan_fields_pairs as fp
import plan_fields_write as fw
import plan_run_places as rp
import token_saver_writeback as tsw
from simulated_error import simulated_errors
from test_plan_fields_command import (
    OTHER_ORCHESTRATION,
    OTHER_RECOVERY,
    RECOVERY,
    Fields,
    between,
    copied,
    figure,
    header,
    larger,
)
from test_plan_fields_levels import (
    Levels,
    Printed,
    built,  # noqa: F401  -- a fixture
)
from test_plan_fields_pairs import pair
from test_plan_run_places import (
    DONE,
    START,
    TRACKING,
    WAITS,
    body,
    compared,
    fp_template,
    new_values,
    run,
    told_in,
)
from test_render_rows import INDEX, ORCHESTRATION, PARSE, REPORT, SPRINT_PLAN
from test_typed_build import ANSWERS, COPIES, MASTER, RECORD, SIGNOFF

OUTCOME = {"id": "E2", "kind": "exit criterion", "statement": "The report is short.", "tasks": ["QZX-S01-02-01"]}
TOTAL = r"\*\*Write-set total:\*\*"


@pytest.fixture
def plan(built, tmp_path, capsys):  # noqa: F811
    return copied(built, tmp_path, capsys, Levels)


def proved(plan):
    """The plan with a second exit criterion, which a task of the second session proves, and with a result for each criterion."""
    plan.spec["items"].append(dict(OUTCOME))
    plan.report["criteria"][0]["covers"] = ["E2"]
    plan.answer_planner()
    plan.answer_all()
    plan.again("S01-01", "S01-02", "S01")
    text = plan.text(SIGNOFF)
    assert text.count(" | not run |\n") == 2
    (plan.out / SIGNOFF).write_bytes(text.replace(" | not run |\n", " | PASS |\n").encode("utf-8"))


def without_file(plan, name):
    plan.store()
    (plan.bodies / f"QZX-fields-{name}.json").unlink()
    del plan.files[name]


def texts(plan):
    return {path.relative_to(plan.out).as_posix(): path.read_bytes() for path in plan.out.rglob("*") if path.is_file()}


def notes_of(out, *words):
    return [line for line in out.splitlines() if line.startswith("NOTE: ") and all(word in line for word in words)]


# ---------------------------------------------------------------- the fields of another session that are missing

def test_an_absent_fields_file_changes_no_text_of_the_sprint_and_loses_no_result(plan):
    proved(plan)
    before = texts(plan)
    without_file(plan, "S01-02")
    out = plan.again("S01")
    assert texts(plan) == before
    assert between(plan.text(SIGNOFF), "anchors").count(" | PASS |") == 2
    assert len(notes_of(out, "QZX-fields-S01-02.json does not exist yet", "the last fields copy of the session S01-02")) == 1


def test_another_change_still_arrives_beside_an_absent_fields_file(plan):
    proved(plan)
    without_file(plan, "S01-02")
    plan.spec["sprints"][0]["sessions"][0]["objective"] = "Read each row"
    plan.again("S01")
    assert "Read each row" in plan.text(SPRINT_PLAN)
    assert "No criterion of a task proves it" not in plan.text(SPRINT_PLAN) + plan.text(SIGNOFF)


def test_an_absent_file_without_a_copy_refuses_when_a_result_would_go(plan):
    proved(plan)
    (plan.out / COPIES[1]).unlink()
    without_file(plan, "S01-02")
    plan.refused("the filled row", "result: PASS", session="S01")


@pytest.mark.parametrize("change", [lambda plan: without_file(plan, "S01-01"), lambda plan: [plan.task.pop(key) for key in ("criteria", "answers")]], ids=["file", "list"])
def test_a_session_keeps_the_words_that_hang_on_a_missing_list_of_another_one(plan, change):
    proved(plan)
    plan.again("S01-02")
    before = plan.text(OTHER_ORCHESTRATION)
    change(plan)
    out = plan.again("S01-02")
    assert plan.text(OTHER_ORCHESTRATION) == before
    assert len(notes_of(out, "S01-01", "keeps the words of")) == 1


# ---------------------------------------------------------------- the hashes

def test_an_interrupt_behind_the_write_leaves_the_hashes_of_what_landed(plan, monkeypatch):
    def stops(*_given, **_more):
        raise KeyboardInterrupt
    plan.change()
    monkeypatch.setattr(tsw, "write_estimates", stops)
    with pytest.raises(KeyboardInterrupt):
        plan.fields()
    assert "Write the parser, its notes and one sample." in plan.text(PARSE)
    assert plan.hashes_hold() == []


def test_a_file_that_the_measuring_cannot_read_ends_with_exit_3_and_the_hashes(plan, monkeypatch):
    plan.change()
    real = Path.rglob
    with simulated_errors() as sim:
        def held(self, pattern):
            if pattern == "*.md" and self == plan.out.absolute():
                raise sim.error(PermissionError("the folder is held"))
            return real(self, pattern)
        monkeypatch.setattr(Path, "rglob", held)
        code, out = plan.fields()
    monkeypatch.setattr(Path, "rglob", real)
    assert code == 3 and "the sizes and the totals are not written (PermissionError: the folder is held)" in out
    assert plan.hashes_hold() == []


@pytest.mark.parametrize("meta", [False, True])
def test_the_folder_of_another_plan_is_refused(plan, tmp_path, meta):
    real, other = plan.out, tmp_path / "copy" / "OrchardLedger"
    shutil.copytree(plan.out, other)
    held = json.loads(plan.manifest.read_text(encoding="utf-8"))
    plan.change()
    plan.out = other
    plan.refused(f"--out {other} is not the folder of QZX-build-manifest.json, which belongs to planwise/Plans/OrchardLedger")
    if meta:  # a plan that somebody moved has one folder only
        shutil.rmtree(real)
        assert plan.fields()[0] == 0
    assert json.loads(plan.manifest.read_text(encoding="utf-8"))["plan_dir"] == held["plan_dir"]


# ---------------------------------------------------------------- the end of the loop

def rounds(plan, monkeypatch, step, measure=lambda *_given: ([], None)):
    rel = "a.md"
    (plan.out / rel).write_bytes(b"0")
    monkeypatch.setattr(fw, "_measure", measure)
    plan.capsys.readouterr()
    code = fw.run({rel: (b"0", b"1")}, step, fw.Call("S01", {rel: None}, plan.out, plan.root, plan.bodies / "none.json", {}, plan.spec_path))
    return code, plan.capsys.readouterr().out


def test_a_figure_that_still_moves_behind_the_last_round_exits_3_and_is_named(plan, monkeypatch):
    turn = iter(range(2, 99))
    code, out = rounds(plan, monkeypatch, lambda: ({"a.md": ((plan.out / "a.md").read_bytes(), str(next(turn)).encode())}, [], []))
    assert code == 3
    assert f"FAILED: after {fw.ROUNDS} rounds the figures of these files still move: a.md." in out
    assert out.endswith("exit=3\n")


def test_a_round_that_ends_like_the_one_before_is_the_last(plan, monkeypatch):
    def measure(call, landed, _start):
        (Path(call.plan_dir) / "a.md").write_bytes(b"2")
        landed.append("a.md")
        return [], None
    code, out = rounds(plan, monkeypatch, lambda: ({"a.md": ((plan.out / "a.md").read_bytes(), b"1")}, [], []), measure)
    assert (code, "changed=1" in out) == (0, True), out


def test_a_file_that_breaks_between_two_rounds_is_named_with_exit_3(plan, monkeypatch):
    larger(plan)
    real = tsw.write_estimates

    def breaks(*given, **more):
        report = real(*given, **more)
        path = plan.out / ORCHESTRATION
        path.write_bytes(path.read_bytes().replace(b"<!-- /from: tasks -->\n", b"", 1))
        return report
    monkeypatch.setattr(tsw, "write_estimates", breaks)
    code, out = plan.fields()
    assert code == 3, out
    assert "FAILED: the files of the plan changed during this command" in out and f"{ORCHESTRATION}: the pair `tasks`" in out
    assert "files=0" not in out and PARSE in out


@pytest.mark.parametrize("name", [ORCHESTRATION, OTHER_ORCHESTRATION, SPRINT_PLAN])
def test_a_task_that_writes_a_file_of_the_plan_comes_to_rest_in_one_call(plan, name):
    """The author typed the growth in lines, so its bytes hang on the mean line of a file that the command writes."""
    rel = f"planwise/Plans/OrchardLedger/{name}"
    plan.spec["sprints"][0]["sessions"][0]["tasks"][0]["outputs"].append({"path": rel, "action": "edit"})
    first = plan.task["steps"][0]
    first["reads"].append({"path": rel, "for": "The old text"})
    plan.task["outputs"].append({"path": rel, "adds_bytes": "400 lines", "holds": [{"name": "## Row Format", "from": "step 1: docs/orchard-guide.md", "criterion": "C1"}]})
    plan.task["outputs"][1]["holds"][0]["from"] = "step 1: docs/orchard-guide.md"
    plan.task["criteria"][0]["checks"][0]["proves"].append(rel)
    plan.task["changes"][0].update(home=["parse.py", rel], after=next(line for line in plan.text(name).split("\n") if line.startswith("## ")).partition(" <!--")[0])
    plan.answer_all()
    plan.store()
    plan.renews = False
    plan.again("S01-01")
    before = texts(plan)
    assert "changed=0" in plan.again("S01-01")
    assert texts(plan) == before


# ---------------------------------------------------------------- the files that nobody may replace

def read_only(path):
    path.chmod(stat.S_IREAD)


def linked(path):
    target = path.with_name("kept.txt")
    path.rename(target)
    try:
        path.symlink_to(target)
    except OSError:
        target.rename(path)
        pytest.skip("the platform refuses a link")


@pytest.mark.parametrize("rel", [PARSE, COPIES[0], MASTER, REPORT])
@pytest.mark.parametrize(("lock", "said"), [(read_only, "is read-only"), (linked, "is a link")])
def test_a_linked_and_a_read_only_file_are_refused_before_the_first_write(plan, rel, lock, said):
    lock(plan.out / rel)
    plan.change()
    larger(plan)
    try:
        plan.refused(f"LINT: {rel}: this file {said}")
    finally:
        (plan.out / rel).chmod(stat.S_IREAD | stat.S_IWRITE)


def test_a_read_only_file_that_the_call_leaves_alone_refuses_nothing(plan):
    plan.edit(OTHER_RECOVERY, ("**Session Status:** NOT_STARTED", "**Session Status:** COMPLETE"))
    for rel in (OTHER_RECOVERY, REPORT, OTHER_ORCHESTRATION):
        read_only(plan.out / rel)
    plan.change()
    assert plan.fields()[0] == 0
    read_only(plan.out / MASTER)
    assert "changed=0" in plan.again("S01-01")
    for rel in (OTHER_RECOVERY, REPORT, OTHER_ORCHESTRATION, MASTER):
        (plan.out / rel).chmod(stat.S_IREAD | stat.S_IWRITE)


# ---------------------------------------------------------------- the sizes of a sprint

def sized_row(plan):
    [row] = [line for line in between(plan.text(SPRINT_PLAN), "write_set").split("\n") if line.startswith("| `docs/parse-notes.md`")]
    cells = [cell.strip() for cell in row.strip("|").split("|")]
    return int(re.match(r"\d+", cells[5])[0]), float(cells[6])


@pytest.mark.parametrize("started", [False, True])
def test_a_growth_and_its_size_fit_at_each_level(plan, started):
    for rel in (RECOVERY, OTHER_RECOVERY) if started else ():
        plan.edit(rel, ("**Session Status:** NOT_STARTED", "**Session Status:** IN_PROGRESS"))
    old = sized_row(plan)
    larger(plan)
    out = plan.again("S01", "PLAN")
    assert sized_row(plan) == old
    assert len(notes_of(out, "the outputs of S01-01-01 changed", "Run `fields --session S01-01`")) == 2
    assert "changed=0" in plan.again("S01")
    assert "the outputs of" not in plan.again("S01-01", "S01", "PLAN")
    growth, kib = sized_row(plan)
    assert growth > 40_000
    assert abs(growth / 1024 - kib) < 0.1
    row = next(line for line in plan.text(MASTER).split("\n") if line.startswith("| Sprint-01 | `src"))
    assert row.endswith(f"| ~{figure(plan, MASTER, TOTAL)}K |")


def test_a_new_output_in_a_plan_whose_sessions_all_run_joins_the_total(plan):
    for rel in (RECOVERY, OTHER_RECOVERY):
        plan.edit(rel, ("**Session Status:** NOT_STARTED", "**Session Status:** IN_PROGRESS"))
    figures = {rel: header(plan, rel) for rel in (INDEX, REPORT)}
    extra(plan)
    plan.again("S01-01", "S01")
    total = figure(plan, MASTER, TOTAL)
    plan.again("PLAN")
    text = plan.text(MASTER)
    assert "over 4 distinct paths" in text and figure(plan, MASTER, TOTAL) == total
    assert next(line for line in text.split("\n") if line.startswith("| Sprint-01 | `src")).endswith(f"| ~{total}K |")
    assert header(plan, REPORT) == figures[REPORT]


def extra(plan):
    """The first task gets one more output."""
    plan.spec["sprints"][0]["sessions"][0]["tasks"][0]["outputs"].append({"path": "docs/parse-more.md", "action": "create"})
    plan.task["outputs"].append({"path": "docs/parse-more.md", "adds_bytes": "2000 lines", "holds": [{"name": "## Row Format", "from": "step 1", "criterion": "C2"}]})
    plan.task["criteria"][1]["checks"][0]["proves"] = ["docs/parse-notes.md", "docs/parse-more.md"]
    plan.answer_all()


def test_the_sentence_behind_the_total_names_the_same_number(plan):
    def numbers():
        text = plan.text(SPRINT_PLAN)
        return re.search(r"\*\*Total: (\d+) deliverables", text)[1], re.search(r"rather than repeating (\d+)\.", text)[1]
    assert numbers() == ("6", "6")
    extra(plan)
    plan.again("S01-01", "S01")
    assert numbers() == ("7", "7")
    plan.edit(SPRINT_PLAN, ("rather than repeating 7.", "rather than repeating a number."))
    plan.again("S01")
    assert "rather than repeating a number." in plan.text(SPRINT_PLAN)


# ---------------------------------------------------------------- the numbers that an author typed

BUDGET = "**Token Budget:** ~{}K (exception: 1M (cost), because: One read of ~{}K)"


def test_a_new_number_in_the_reason_of_a_budget_line_arrives():
    old, new = BUDGET.format("12.0", 90), BUDGET.format("4.5", 120)
    assert fc.keep_figures(new, old) == new
    assert fc.keep_figures(BUDGET.format("4.5", 90), old) == old


def test_a_new_typed_number_in_the_words_of_a_size_arrives(plan):
    plan.task["steps"][0]["text"] = "Write the parser and leave {size:S01-01-01} tokens for the rest."
    plan.index["steps"][0]["text"] = "Write the parser and leave ~40K tokens for the rest."
    plan.again("S01-01")
    assert "leave ~40K tokens" in plan.text(INDEX)
    plan.index["steps"][0]["text"] = "Write the parser and leave ~60K tokens for the rest."
    plan.again("S01-01")
    assert "leave ~60K tokens" in plan.text(INDEX)
    assert f"leave ~{header(plan, PARSE):.0f}K tokens" in plan.text(PARSE)
    assert "changed=0" in plan.again("S01-01")


# ---------------------------------------------------------------- the change log, the record and a sprint without a session

def test_the_log_names_a_field_that_the_run_of_the_session_already_recorded(plan):
    plan.renews = False
    plan.spec["sprints"][0]["sessions"][0]["objective"] = "Zebra rows are read"
    plan.again("S01-01", "S01")
    rows = between(plan.text(SPRINT_PLAN), "change_log")
    assert "S01-01: `objective` changed" in rows
    assert "the record names no field" not in rows
    plan.spec["sprints"][0]["sessions"][1]["objective"] = "Each crate is counted"
    plan.again("S01")  # no run of that session recorded this one, and the older entry is told already
    last = between(plan.text(SPRINT_PLAN), "change_log").strip().split("\n")[-1]
    assert "S01-02: `objective` changed" in last and "S01-01" not in last


def test_a_held_answers_file_leaves_the_record_as_it_was(plan, monkeypatch):
    import atomic_replace
    real = atomic_replace.write_text_atomic
    plan.change()
    for held in (None, b'{"field": "x"}\n'):
        if held:
            (plan.bodies / RECORD).write_bytes(held)
        with simulated_errors() as sim:
            def flaky(path, text):
                if Path(path).name == ANSWERS:
                    raise sim.error(PermissionError("the file is held"))
                real(path, text)
            monkeypatch.setattr(atomic_replace, "write_text_atomic", flaky)
            plan.refused("cannot keep the answers in this file", "no file was written")
        monkeypatch.setattr(atomic_replace, "write_text_atomic", real)
    assert plan.fields()[0] == 0
    assert (plan.bodies / RECORD).read_bytes().startswith(held)


def test_a_sprint_without_a_session_is_a_sprint_of_the_plan(plan):
    plan.spec["sprints"].append({"number": 2, "name": "Later", "purpose": "Later work", "sessions": []})
    plan.spec["items"].append({"id": "F1", "kind": "deferral", "statement": "The rest waits.", "reason": "No reader today", "reason_from": "own judgment", "owed_to": "S02",
                               "owed_when": "exists src/orchard/reader.py"})
    out = plan.refused("this folder of the render is absent", session="S02")
    assert "is not in the spec" not in out
    plan.fill()
    plan.answer_planner()
    plan.run("build")
    [path] = plan.out.rglob("QZX-S02-Sprint-Plan.md")
    rel = path.relative_to(plan.out).as_posix()
    plan.again("S02")
    before = plan.text(rel)
    plan.edit(rel, ("**Master Plan:** [", "**Master Plan:** x ["))
    plan.again("S02")
    assert plan.text(rel).partition("## Change Log")[0] == before.partition("## Change Log")[0]
    assert "changed=0" in plan.again("S02")




# ---------------------------------------------------------------- the answers file

def answers_of(plan, session):
    return [line for line in (plan.bodies / ANSWERS).read_text(encoding="utf-8").splitlines() if f"session[{session}]" in line]


def test_two_sessions_with_one_name_keep_their_answers_apart(tmp_path, capsys):
    plan = Fields(tmp_path, capsys)
    first, second = plan.spec["sprints"][0]["sessions"]
    second["name"] = first["name"]
    plan.answer_all()
    plan.fill()
    plan.run("build")
    held = [answers_of(plan, number) for number in (0, 1)]
    assert len(held[0]) > 3 and held[1]
    plan.renews = False
    for name in ("S01-02", "S01-01"):
        assert plan.fields(name)[0] == 0
        assert [answers_of(plan, number) for number in (0, 1)] == held
    plan.task["criteria"][0]["text"] = "The parser reads a row of four cells."
    plan.refused("changed since the answer to", session="S01-01")


@pytest.mark.parametrize("session", [0, 1])
def test_a_broken_byte_in_the_answers_file_is_named_and_stays(plan, session):
    path = plan.bodies / ANSWERS
    lines = path.read_bytes().split(b"\n")
    at = next(k for k, line in enumerate(lines) if f"session[{session}]".encode() in line)
    lines[at] = lines[at].replace(b'"reason": "', b'"reason": "\xff', 1)
    path.write_bytes(b"\n".join(lines))
    plan.refused(f"{ANSWERS}:{at + 1}: this line is no answer that the build wrote", session="S01-01")


# ---------------------------------------------------------------- what goes without a rule for it

WRITTEN = "a person or a run changed this line, and it is written again: "


@pytest.mark.parametrize(("level", "rel", "old", "new"), [
    ("S01-01", PARSE, "1. Write the parser and its notes.", "1. Write the parser and its notes, says Ada."), ("S01-01", ORCHESTRATION, "| 1 | ParseRows: ", "| 1 | Ada: "),
    ("S01", SPRINT_PLAN, "### Session 01: ReadPath (QZX-S01-01)", "### Session 01: Ada reads (QZX-S01-01)"), ("PLAN", MASTER, "**Prerequisite For:** None", "**Prerequisite For:** the plan of Ada, None"),
    ("S01-01", PARSE, "| 12.", "| Ada 12."), ("S01-01", PARSE, "**Measured:** ", "**Measured:** by Ada, "), ("S01-01", PARSE, "**Context subtotal:** ", "**Context subtotal:** Ada ")])
def test_a_hand_edit_that_goes_is_quoted_with_its_whole_line(plan, level, rel, old, new):
    """Inside of a pair, in a heading, and in the cells and lines of the write-back."""
    before = plan.text(rel)
    plan.edit(rel, (old, new))
    [line] = [line for line in plan.text(rel).split("\n") if "Ada" in line]
    out = plan.again(level)
    assert "Ada" not in plan.text(rel) and mask(plan.text(rel)) == mask(before)
    assert [note for note in out.split("\n") if "changed this line" in note] == [f"NOTE: {rel}: {WRITTEN}{line}"]
    assert f"{rel}: somebody edited this file" not in out  # the line says more
    assert "changed this line" not in plan.again(level)


def mask(text):
    return fc.mask_figures(re.sub(r"Measured:.*", "", text.partition("<!-- from: change_log -->")[0]))


def test_many_edited_lines_are_quoted_up_to_a_number():
    old = "\n".join(["a title", *(f"line {k} of Ada" for k in range(33)), "", "12 rows"])
    lines = fw.rewritten(old, "a title\n12 rows", lambda: ["line 5 of Ada"], lambda text: text.split("\n"))
    assert len(lines) == 32 and f"{WRITTEN}line 5 of Ada" not in lines
    call = fw.Call("S01", {}, None, None, None, {}, None, givens=lambda _rel: SimpleNamespace(texts=list, mask=lambda text: text.split("\n"), names=set, carried=lambda _old: {}))
    notes = fw._quoted(call, "x.md", old.encode(), b"a title\n12 rows")
    assert len(notes) == fw.QUOTED + 1
    assert notes[0] == f"x.md: {WRITTEN}line 0 of Ada" and notes[-1] == "x.md: 13 more lines that a person or a run changed are written again"
    assert fw._quoted(call, "x.json", old.encode(), b"") == fw._quoted(call, "x.md", None, b"") == fw._quoted(call._replace(known={"x.md": fw.file_hash(old.encode())}), "x.md", old.encode(), b"") == []


def test_the_last_line_of_a_master_plan_is_quoted_only_with_a_word_of_somebody():
    rows = [{"field": "S01-01.objective", "old": "a", "new": "b", "tasks": []}, {"field": "plan.items[E1].statement", "old": "a", "new": "b", "tasks": []}]
    names = fw.told_names([("S01-02", {"name": "Report", "tasks": [{"number": 1, "answers": [{"reason": "x"}]}], "mode": {"kind": "DIRECT"}})], rows)
    for note, hand in (("S01-02 task 1 answer 1: `reason` changed; S01-02: `mode.kind`, `name` changed; S01-02 task 1 added", False), ("S01-02 task 2 added", True), ("S01-01: `objective` changed and 3 more", False), ("12 changes", False), ("text changed, and the record names no field", False), ("S01-01: `objective` changed by Ada", True), ("", False),
                       ("items E1: `statement` changed; S01-01: `objective` changed", None), ("changed S01-01: `objective`", True), ("S01-01: `statement` changed", True),
                       ("S01-01 changed and 3 more", True), ("S01-01: `objective` changed and changed", True)):
        if hand is None:  # as the function writes both rows
            from render_links import told_changes
            note, hand = told_changes(rows), False
        line = f"*Last Updated: 2030-02-03 ({note})*" if note else "*Last Updated: 2030-02-03*"
        # the render takes the line of the disk, so a known text holds it too
        assert fw.rewritten(line, "*Last Updated: 2031-01-01*", lambda line=line: [line], lambda text: text.split("\n"), names) == ([f"{WRITTEN}{line}"] if hand else []), note


def test_a_day_of_a_run_is_no_edit_and_a_word_beside_it_is_one():
    from plan_run_places import DAY_SLOT
    for old, hand in (("**Last Updated:** 2029-01-01", False), ("**Last Updated:** 2029-01-01 by Ada", True)):
        assert fw.rewritten(old, "x", lambda: [f"**Last Updated:** {DAY_SLOT}"], lambda text: text.split("\n")) == ([f"{WRITTEN}{old}"] if hand else [])


def test_a_typed_number_in_a_kept_pair_stays(plan):
    """The write-back finds the words of a printed size, and the pair belongs to somebody."""
    plan.spec["sprints"][0]["purpose"] = "Build the core of the ledger with {size:S01} tokens"
    plan.again("S01", "PLAN")
    line = "Build the core of the ledger with ~1K tokens"
    plan.edit(RECOVERY, ("<!-- from: received -->\n", f"<!-- from: received -->\n{line}\n"))
    before = (plan.out / RECOVERY).read_bytes()
    larger(plan)
    out = plan.again("S01-01")
    assert (plan.out / RECOVERY).read_bytes() == before
    assert f"the pair `received` stays as it is: '{line}'" in out
    assert "with ~1K tokens" not in between(plan.text(MASTER), "sprints")


def test_a_hash_is_given_back_only_to_a_file_without_any_edit(plan):
    """A moved figure is no edit. A word more and a line less are two."""
    figure_line = next(line for line in plan.text(SPRINT_PLAN).split("\n") if line.startswith("**Estimated Tokens:**"))
    moved = re.sub(r"~[\d.]+K", "~99.9K", figure_line)
    old = plan.text(SPRINT_PLAN)
    for change, healed in (((figure_line, moved),), True), (((figure_line, moved), ("**Review:** not reviewed", "**Review:** by Ada")), False), (((figure_line, moved), ("**Review:** not reviewed\n", "")), False):
        (plan.out / SPRINT_PLAN).write_bytes(old.encode("utf-8"))
        plan.edit(SPRINT_PLAN, *change)
        out = plan.again("S01-01")
        assert ("somebody edited this file" in out or SPRINT_PLAN in plan.hashes_hold()) is not healed
        assert "changed this line" not in out


# ---------------------------------------------------------------- what a function carried, and the day of a run

def through(old, new, *known):
    """(the new text of the pair `steps`, what the safety net says about it), by the record that `new_text` hands on."""
    texts = [pair(text)[0] for text in known]
    lines = pair(old)[1]
    result = run(lines, pair(new)[0], *texts)
    assert result.faults == [], result.faults
    return body(result), fw.rewritten(lines, result.text, lambda: [pair(new)[0], *texts], lambda text: text.split("\n"), (), result.carried)


BUILT_ROW, NEW_ROW = "| Sprint-01 | Session-01-Read | {} | {} | {} |", "| Sprint-01 | Session-01-Scan | {} | {} | {} |"


def test_a_mark_that_was_carried_into_new_words_is_no_loss():
    head = TRACKING.partition("\n| Sprint")[0]
    last, new = (f"{head}\n{row.format(WAITS, '-', '-')}" for row in (BUILT_ROW, NEW_ROW))
    old, wanted = (f"{head}\n{row.format(*DONE.split(' | '))}" for row in (BUILT_ROW, NEW_ROW))
    assert through(old, new, last) == (wanted, [])
    for old, new, wanted in (("- [x] C1: a", "- [ ] C1: b", "- [x] C1: b"), ("- [OK] C1: a", "- [ ] C1: b", "- [OK] C1: b")):
        assert through(old, new, "- [ ] C1: a") == (wanted, [])
    count = "| Sprint | Sessions |\n|---|---|\n| 01 | {} |"
    assert through(count.format("1 / 2 (one deferred)"), count.format("3"), count.format("2")) == (count.format("1 / 3 (one deferred)"), [])


@pytest.mark.parametrize(("old", "new", "last"), [
    ("- [x] C1: a (Ada: also tabs)", "- [ ] C1: a", "- [ ] C1: a"), ("- [x] C1: a (Ada: also tabs)", "- [ ] C1: b", "- [ ] C1: a"),
    (TRACKING.format(DONE, START).replace("-Read", "-Read (Ada)"), TRACKING.format(START, START), TRACKING.format(START, START)),
    ("| Sprint | Sessions |\n|---|---|\n| 01 | 1 / 7 |", "| Sprint | Sessions |\n|---|---|\n| 01 | 3 |", "| Sprint | Sessions |\n|---|---|\n| 01 | 2 |")])
def test_the_other_words_of_a_carried_line_are_quoted(old, new, last):
    """The mark stays, and the words beside it go. Only the mark is on the record."""
    text, told = through(old, new, last)
    line = next(line for line in old.split("\n") if "Ada" in line or "7" in line)
    assert line not in text
    assert told == [f"a person or a run changed this line, and it is written again: {line}"]


WORDS = " (Ada: also tabs)"


@pytest.mark.parametrize(("level", "rel"), [("S01-01", PARSE), ("S01-01", ORCHESTRATION), ("S01", SPRINT_PLAN), ("S01", SIGNOFF), ("PLAN", MASTER)])
def test_the_same_words_in_two_lines_hide_each_other_from_nobody(plan, monkeypatch, level, rel):
    """The words stay in one line outside of the pairs, and they go in another one."""
    new_values(plan, 7)
    go, call = compared(plan, monkeypatch, level)
    path, lines = plan.out / rel, plan.text(rel).split("\n")
    inside = {k for one in fp.find_pairs(lines, fp._names(lines))[0] for k in range(one.start + 1, one.end)}
    prose = max(k for k, line in enumerate(lines) if k not in inside and line.strip() and not line.startswith(("#", "<!--", "|", "---", "*Last")))
    went = 0
    for k in sorted(inside):
        if not lines[k].strip() or lines[k].startswith("*Last Updated"):
            continue
        line = f"{lines[k][:-2]}{WORDS} |" if lines[k].endswith(" |") else f"{lines[k]}{WORDS}"
        text = [*lines]
        text[k], text[prose] = line, f"{lines[prose]}{WORDS}"
        path.write_bytes("\n".join(text).encode("utf-8"))
        files, faults, notes = go()
        if not faults and files[rel][1].decode("utf-8").count(WORDS) < 2:
            went += 1
            assert any(line in note for note in [*notes, *fw._quoted(call, rel, *files[rel])]), line
    assert went > 3


DAY = "2031-05-05"


def on_the_day(monkeypatch):
    import plan_owed as owed
    import scaffold_render as sr
    monkeypatch.setattr(sr, "_today", lambda: DAY)
    monkeypatch.setattr(owed, "open_questions", lambda *_args: [])  # a date in a text opens a question of the planner


@pytest.fixture(scope="module")
def dated_plan(built, tmp_path_factory):  # noqa: F811
    """A plan whose fields and bodies hold the day of today as a typed date."""
    folder = tmp_path_factory.mktemp("dated")
    plan = copied(built, folder, Printed(), Levels)
    sprint = plan.spec["sprints"][0]
    sprint["purpose"], sprint["sessions"][0]["objective"], plan.task["steps"][0]["text"] = f"Build before {DAY}", f"Read the ledger before {DAY}", f"Write the parser until {DAY}"
    plan.spec["items"][2]["statement"] = f"The ledger is readable on {DAY}."
    line = f"Freeze the format on {DAY}, not later."
    path = next(path for path in plan.bodies.glob("QZX-bodies-*.md") if "Body for S01-01-01." in path.read_text(encoding="utf-8"))
    path.write_text(path.read_text(encoding="utf-8").replace("Body for S01-01-01.", line), encoding="utf-8", newline="\n")
    (plan.out / PARSE).write_bytes(plan.text(PARSE).replace("Body for S01-01-01.", line).encode("utf-8"))
    with pytest.MonkeyPatch.context() as patch, contextlib.redirect_stdout(plan.capsys.text):
        on_the_day(patch)
        plan.again("S01-01", "S01", "PLAN", "S01-01")
    assert plan.hashes_hold() == []
    shutil.rmtree(folder / "other")  # `copied` makes this one again
    return folder


@pytest.fixture
def dated(dated_plan, tmp_path, capsys, monkeypatch):
    on_the_day(monkeypatch)
    return copied(dated_plan, tmp_path, capsys, Levels)


def test_a_typed_date_that_somebody_changes_is_an_edit(dated):
    dated.edit(PARSE, (f"format on {DAY}", "format on 2027-02-15"))
    dated.edit(ORCHESTRATION, (f"before {DAY}", "before 2027-02-15"))
    out = dated.again("S01-01")
    assert PARSE in dated.hashes_hold()  # the Orchestration has its old text again
    assert any("Read the ledger before 2027-02-15" in line and "written again" in line for line in told_in(out))
    held = dated.text(PARSE)
    assert "format on 2027-02-15, not later." in held
    dated.run("build")
    assert dated.text(PARSE) == held


@pytest.mark.parametrize(("level", "rel"), [("S01-01", PARSE), ("S01-01", ORCHESTRATION), ("S01-01", RECOVERY), ("S01", SPRINT_PLAN), ("S01", SIGNOFF), ("PLAN", MASTER)])
def test_each_changed_date_stays_or_refuses_or_is_quoted(dated, monkeypatch, level, rel):
    """Only the day of a run may move without a word."""
    dated.spec["sprints"][0]["sessions"][0]["tasks"][0]["title"] = "Read all rows"
    go, call = compared(dated, monkeypatch, level)
    on_the_day(monkeypatch)
    path, text = dated.out / rel, dated.text(rel)
    seen, silent = 0, []
    for at in re.finditer(r"\d{4}-\d{2}-\d{2}", text):
        path.write_bytes(f"{text[:at.start()]}2027-02-15{text[at.end():]}".encode())
        line = (text[:at.start()].rpartition("\n")[2] + "2027-02-15" + text[at.end():].partition("\n")[0])
        files, faults, notes = go()
        seen += 1
        new = files[rel][1].decode("utf-8") if rel in files else line
        if not faults and "2027-02-15" not in new and not any(line in note for note in [*notes, *fw._quoted(call, rel, *files[rel])]):
            silent.append(line)
    assert seen and all("Last Updated:" in line or "recomputed:" in line or "orchestrator placement grant" in line for line in silent), silent


def test_a_day_of_a_run_moves_without_a_word(dated, monkeypatch):
    import scaffold_render as sr
    for k, rels in enumerate(((PARSE, ORCHESTRATION, RECOVERY, SPRINT_PLAN, MASTER), (MASTER,)), 1):  # each file has an old hash, and no word of its text differs
        held = json.loads(dated.manifest.read_text(encoding="utf-8"))
        held["files"].update(dict.fromkeys(rels, "0" * 64))
        dated.manifest.write_text(json.dumps(held), encoding="utf-8")
        monkeypatch.setattr(sr, "_today", lambda k=k: f"2031-06-0{k}")
        new_values(dated, k)
        told = told_in(dated.again("S01-01", "S01", "PLAN") if k == 1 else dated.again("PLAN"))
        assert told and all(f"{MASTER}: somebody edited this file" in line and "keeps its old hash" in line for line in told)  # its status and its last line can come from a person
        assert dated.hashes_hold() == [MASTER]


# ---------------------------------------------------------------- an edit in the words that only a build or a box writes

@pytest.mark.parametrize(("first", "typed"), [("READY_TO_EXECUTE", "PLANNING"), ("READY_TO_EXECUTE", "APPROVED"), ("PLANNING", "APPROVED")])
def test_a_status_that_somebody_sets_in_the_master_plan_keeps_the_old_hash(plan, first, typed):
    """Also a word that a build writes itself. Nobody can tell whose it is, and the next build leaves the file alone."""
    plan.again("PLAN")
    now = re.search(r"\*\*Status:\*\* (.+)", plan.text(MASTER))[1]
    plan.edit(MASTER, (f"**Status:** {now}\n", f"**Status:** {first}\n"))
    held, old = json.loads(plan.manifest.read_text(encoding="utf-8")), fw.file_hash((plan.out / MASTER).read_bytes())
    held["files"][MASTER] = old
    plan.manifest.write_text(json.dumps(held), encoding="utf-8")
    plan.edit(MASTER, (f"**Status:** {first}\n", f"**Status:** {typed}\n"))
    plan.again("S01-01", "PLAN")
    assert json.loads(plan.manifest.read_text(encoding="utf-8"))["files"][MASTER] == old
    plan.run("build")
    assert f"\n**Status:** {typed}\n" in plan.text(MASTER)


@pytest.mark.parametrize("mark", [" ", "x"])
def test_an_edited_path_in_a_step_of_the_orchestration_is_quoted(plan, mark):
    """A box outside of the pairs. Its mark stays, and the words of the person go with a note, with a tick and without one."""
    plan.edit(ORCHESTRATION, ("- [ ] **Generate session summary**", f"- [{mark}] **Generate session summary**"), ("`Outputs/QZX-S01-01-Summary.md`", "`Outputs/Ada-Summary.md`"))
    [line] = [line for line in plan.text(ORCHESTRATION).split("\n") if "`Outputs/Ada-Summary.md`" in line]
    out = plan.again("S01-01")
    text = plan.text(ORCHESTRATION)
    assert "`Outputs/Ada-Summary.md`" not in text
    assert f"NOTE: {ORCHESTRATION}: {WRITTEN}{line}" in out.split("\n")
    assert f"- [{mark}] **Generate session summary**" in text


def test_only_a_mark_of_a_run_makes_a_carried_line(plan):
    """The tick stays beside a new name, and that is no loss. Without a tick, nothing was carried."""
    text, template = plan.text(ORCHESTRATION), fp_template(ORCHESTRATION)
    new = text.replace("QZX-S01-01-Summary.md", "QZX-S01-07-Summary.md")
    for mark, count in (("x", 1), (" ", 0)):
        old = text.replace("- [ ] **Generate session summary**", f"- [{mark}] **Generate session summary**")
        result = fp.new_text(old, new, new, template, former=rp.Former([text], []), ids=rp.Ids())
        boxes = [line for rest, line in result.carried.values() if "Generate session summary" in line]
        assert len(boxes) == count
        assert fw.rewritten(old, result.text, lambda: [new, text], lambda one: one.split("\n"), (), result.carried) == []


def test_a_known_text_takes_nothing_from_the_file():
    """The new line of a carried one stands in the known text too, and that makes the old line no known one."""
    known, old = "- [ ] a: write `x`", "- [x] a: write `Ada`"
    for carried in ({0: ("- [ ] a: write `Ada`", "- [x] a: write `x`")}, {0: ("- [ ] a: write `Ada`", known)}):
        assert fw.rewritten(old, carried[0][1], lambda: [known], lambda text: text.split("\n"), (), carried) == [f"{WRITTEN}{old}"]


def test_a_filled_slot_that_names_another_place_is_a_difference():
    """Two slots begin alike. A place that no slot has makes the line no filled one of them."""
    render = "<!-- from: base -->\n- `B` = (the first; pending)\n- `B` = (the second; pending)\n<!-- /from: base -->"
    for value in ("1f56249 (the third)", "1f56249 (the first) (x)"):
        old = render.replace("(the second; pending)", value)
        assert fp.with_run_cells(render, old) == render
    one = render.replace("- `B` = (the second; pending)\n", "")
    assert fp.with_run_cells(one, one.replace("(the first; pending)", "1f56249 (as read today)")) != one  # one slot alone takes each value


def test_blanks_behind_a_row_with_figures_are_an_edit():
    row = "<!-- from: reads -->\n| Priority | File | KiB | ~Tokens |\n|---|---|---|---|\n| 1 | `a.md` | 1.0 | ~0.4K |{}\n<!-- /from: reads -->"
    first, second, third = ([form for form, _line in fw._forms(row.format(end).replace("1.0", size), fc.mask_figures)][3] for end, size in (("", "1.0"), ("", "7.5"), ("  ", "1.0")))
    assert first == second != third
