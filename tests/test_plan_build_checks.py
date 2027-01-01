"""Tests for scripts/plan_build_checks.py: the checks that `lint` and `build` of plan_build.py run, and the warnings that they hold open."""

import json
import os
import re
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import plan_build as pb
import plan_build_checks as bc
import plan_checks as pc
from lint_verification_gates import SEVERITY_ERROR, SEVERITY_WARNING
from test_plan_checks import write
from test_typed_build import (
    ANSWERS,
    COPIES,
    MASTER,
    Plan,
    built_line,
    late_session,
    lints,
    make_meta,
    make_spec,
    version_1,
)

OUTCOMES = "QZX-outcomes.jsonl"
OPTION = "Run either the parser or the report."


@pytest.fixture
def plan(tmp_path, capsys):
    plan = Plan(tmp_path, capsys)
    plan.fill()
    plan.answer()
    return plan


def starts(lines, word):
    return [line for line in lines if line.startswith(word)]


def ids(lines):
    return [re.match(r"\s*OPEN: ([\w-]+:[0-9a-f]{12})", line)[1] for line in lines if line.lstrip().startswith("OPEN: ")]


def row_of(lines):
    [row] = starts(lines, "gate=checks ")
    return row


def states(plan, name=OUTCOMES):
    path = plan.bodies / name
    return [(row["check"], row["session"], row["state"]) for row in map(json.loads, path.read_text(encoding="utf-8").splitlines())] if path.exists() else []


def status(plan):
    return re.search(r"^\*\*Status:\*\* (\w+)", plan.text(MASTER), re.MULTILINE)[1]


def steps(plan, name="S01-02"):
    return plan.files[name]["tasks"][0]["steps"]


def body(plan, text, name="S01-02"):
    """Give the first step of a session a long text in its bodies file."""
    path = plan.bodies / f"QZX-bodies-{name}.md"
    head = f"<!-- doc: {name}-01 -->\n"
    path.write_text(path.read_text(encoding="utf-8").replace(head, f"{head}<!-- fill: step 1 -->\n{text}\n"), encoding="utf-8")


def entry(run, *moments, name="probe", severity=SEVERITY_WARNING):
    return {"id": name, "versions": (2,), "moments": moments, "severity": severity, "run": run, "bad": {}, "good": {}}


def with_check(monkeypatch, *entries):
    monkeypatch.setattr(pc, "CHECKS", (*pc.CHECKS, *entries))


def says(text, session="S01-02"):
    def run(own):
        yield own.finding(text, command=text, field="task[0].name", session=session)
    return run


# ---------------------------------------------------------------- an open warning

def test_an_open_choice_in_a_step_waits_for_an_answer(plan):
    body(plan, OPTION)
    code, lines = plan.run("lint")
    [hit] = ids(lines)
    assert code == 1 and lints(lines) == [] and hit.startswith("open-option:")
    assert lines[-1].startswith("session=S01-02 keys_missing=0 errors=0 asks_open=0")
    code, lines = plan.run("build")
    assert code == 1 and ids(lines) == [hit] and row_of(lines).endswith("error=0 warning=1 left_out=0")
    assert status(plan) == "PLANNING"
    assert plan.run("build")[0] == 1 and status(plan) == "PLANNING"
    plan.files["S01-02"]["tasks"][0].setdefault("answers", []).append({"ask": hit, "answer": "dismiss", "reason": "The owner chooses the program at the gate"})
    code, lines = plan.run("lint")
    assert (code, ids(lines)) == (0, []), "\n".join(lines)
    code, lines = plan.run("build")
    assert code == 0 and row_of(lines).startswith("gate=checks status=ok ") and status(plan) == "READY_TO_EXECUTE"
    assert [state for _check, _session, state in states(plan)] == ["open", "dismissed"]


def test_an_entry_for_a_plan_file_holds_in_lint_and_in_build(plan):
    body(plan, OPTION)
    assert plan.run("build")[0] == 1
    [path] = plan.out.rglob("QZX-S01-02-01-*.md")
    name = path.relative_to(plan.root).as_posix()
    plan.files["S01-02"]["tasks"][0].setdefault("answers", []).append({"ask": "open-option:*", "about": name, "answer": "dismiss", "reason": "The owner chooses"})
    for command in ("lint", "build", "lint", "build"):
        code, lines = plan.run(command)
        assert (code, ids(lines)) == (0, []), "\n".join(lines)
    assert [state for *_place, state in states(plan)] == ["open", "dismissed"]
    plan.files["S01-02"]["tasks"][0]["answers"].pop()
    [line] = starts(plan.run("lint")[1], "  OPEN: ") or starts(plan.run("lint")[1], "OPEN: ")
    assert f" {name}:" in line


@pytest.mark.parametrize("session", ["S01-01", "S01-02"])
def test_an_answer_about_another_session_stops_no_call_for_one(plan, session):
    plan.spec["answers"].append({"ask": "open-option:*", "about": "S01-02 task[0].steps[0]", "answer": "dismiss", "reason": "The owner chooses"})
    code, lines = plan.run("lint", "--session", session)
    assert (code, lints(lines)) == (0, [])


OTHER = {"planwise/Plans/00-Index-Plans.md": "# Plans\n\n| Abbrev | Name | Status | Created | Last Updated | Path |\n|---|---|---|---|---|---|\n"
         "| BRN | Barn | IN_PROGRESS | 2020-01-01 | 2020-01-01 | Barn/ |\n",
         "planwise/Plans/Barn/Sprint-01-Roof/Session-02-Beams/BRN-S01-02-01-Sonnet-Beams.md": "# Task\n\n**Output:** `src/orchard/parse.py`\n"}


def test_an_error_that_names_a_task_of_another_plan_rests_on_no_missing_field(plan):
    write(plan.root, OTHER)
    for more in ((), ("--session", "S01-01")):
        code, lines = plan.run("lint", *more)
        assert code == 2 and any("plan-overlap" in line and "BRN-S01-02-01" in line for line in lints(lines)), "\n".join(lines)


def test_a_call_for_one_session_counts_what_it_leaves_out(plan, monkeypatch):
    with_check(monkeypatch, entry(says("the row of QZX-S01-02-01 differs", "S01-01"), "lint", severity=SEVERITY_ERROR))
    code, lines = plan.run("lint", "--session", "S01-01")
    assert code == 0 and any("1 finding(s) of the checks" in line and "S01-02" in line for line in starts(lines, "NOTE")), "\n".join(lines)


def test_a_finished_task_of_the_built_plan_overlaps_nothing_at_lint(plan):
    assert plan.run("build")[0] == 0
    write(plan.root, OTHER)
    assert plan.run("lint")[0] == 2
    [path] = plan.out.rglob("QZX-S01-01-Recovery.md")
    text = path.read_text(encoding="utf-8")
    path.write_text(re.sub(r"(\*\*Session Status:\*\* )\w+", r"\1COMPLETE", text), encoding="utf-8")
    assert not [line for line in plan.run("lint")[1] if "plan-overlap" in line and "LINT" in line]


def test_a_repaired_step_closes_its_warning_once(plan):
    before = (plan.bodies / "QZX-bodies-S01-02.md").read_text(encoding="utf-8")
    body(plan, OPTION)
    for command in ("lint", "build", "lint", "build"):
        assert plan.run(command)[0] == 1
    assert [state for *_place, state in states(plan)] == ["open"]
    (plan.bodies / "QZX-bodies-S01-02.md").write_text(before, encoding="utf-8")
    for command in ("lint", "build", "build"):
        code, lines = plan.run(command)
        assert code == 0, "\n".join(lines)
    assert [state for *_place, state in states(plan)] == ["open", "fixed"] and status(plan) == "READY_TO_EXECUTE"


def test_one_dismissal_closes_the_same_warning_in_two_sessions(plan, monkeypatch):
    def run(own):
        for session in own.sessions:
            yield own.finding("two ways", command="A or B", field="task[0].steps[0].text", session=session.id)

    with_check(monkeypatch, entry(run, "lint", "build"))
    code, lines = plan.run("lint")
    [hit, again] = ids(lines)
    assert code == 1 and hit == again
    plan.spec["answers"].append({"ask": hit, "answer": "dismiss", "reason": "The gate decides"})
    for command in ("lint", "build"):
        code, lines = plan.run(command)
        assert code == 0, "\n".join(line for line in lines if not line.startswith("NOTE: sprint"))
    assert states(plan) == [("probe", "S01-01, S01-02", "open"), ("probe", "S01-01, S01-02", "dismissed")]


def test_each_line_of_a_warning_has_the_form_of_the_check_list(plan, monkeypatch, capsys):
    with_check(monkeypatch, entry(says("two\nlines"), "lint", "build"))
    _code, lines = plan.run("lint")
    at = next(k for k, line in enumerate(lines) if line.startswith("OPEN: probe:"))
    assert lines[at + 1] == "lines" and lines[at + 2] == "  WARNING probe S01-02 task[0].name" and lines[at + 3] == "  command: two"
    _code, lines = plan.run("build")
    at = next(k for k, line in enumerate(lines) if line.startswith("  OPEN: probe:"))
    assert lines[at + 2] == "    WARNING probe S01-02 task[0].name"


# ---------------------------------------------------------------- an error

def test_an_error_at_lint_is_a_lint_line_and_counts_for_its_session(plan, monkeypatch):
    with_check(monkeypatch, entry(says("broken"), "lint", severity=SEVERITY_ERROR), entry(says("shared", ""), "lint", name="other", severity=SEVERITY_ERROR))
    code, lines = plan.run("lint")
    assert code == 2 and [line.rpartition(": ")[2] for line in lints(lines)] == ["broken", "shared"]
    assert "plan missing=0 errors=1" in lines and lines[-1] == "session=S01-02 keys_missing=0 errors=1 asks_open=0"
    assert not [line for line in lines if "LINT: OPEN" in line]
    code, lines = plan.run("lint", "--session", "S01-01")
    assert code == 0 or lines[-1].startswith("session=S01-01 keys_missing=0 errors=")


def test_an_error_before_the_write_refuses_the_build_and_changes_no_file(plan, monkeypatch):
    body(plan, OPTION)
    assert plan.run("build")[0] == 1
    plan.store()
    before = plan.tree()
    assert {f"planwise/bodies/{OUTCOMES}", f"planwise/bodies/{ANSWERS}"} <= set(before)
    with_check(monkeypatch, entry(says("broken"), "lint", severity=SEVERITY_ERROR))
    code, lines = plan.run("build")
    assert code == 2 and len(lints(lines)) == 1 and lines[-1].startswith("REFUSED: 1 check error(s). Fix: ")
    assert plan.tree() == before


def test_an_error_behind_the_write_is_a_finding_of_the_row(plan, monkeypatch):
    with_check(monkeypatch, entry(says("broken"), "build", severity=SEVERITY_ERROR))
    code, lines = plan.run("build")
    assert code == 1 and lints(lines) == [] and status(plan) == "PLANNING"
    assert row_of(lines).startswith("gate=checks status=finding ") and row_of(lines).endswith("error=1 warning=0 left_out=0")
    assert any(line.startswith("  ERROR probe S01-02 ") and line.endswith(": broken") for line in lines)


def test_a_check_that_crashes_stops_lint_and_build(plan, monkeypatch):
    with_check(monkeypatch, entry(lambda own: 1 / 0, "lint", "build"))
    for command in ("lint", "build"):
        code, lines = plan.run(command)
        assert code == 2 and "ZeroDivisionError" in lints(lines)[0]
    assert not plan.out.exists()


def test_a_plan_that_the_checks_cannot_read_is_an_error(plan, monkeypatch):
    def broken(*_args, **_more):
        raise pc.PlanError("S01-02 has no copy")

    monkeypatch.setattr(pc, "run_checks", broken)
    for command in ("lint", "build"):
        code, lines = plan.run(command)
        assert code == 2 and "the checks cannot read this plan: S01-02 has no copy" in lints(lines)[0]
    assert not plan.out.exists()


def test_a_build_prints_the_note_of_a_check_that_could_not_finish(plan, monkeypatch):
    with_check(monkeypatch, entry(lambda own: own.incomplete("git is absent") or [], "build"))
    code, lines = plan.run("build")
    assert code == 0 and "  NOTE: probe did not do its whole work, so it closes no older hit: git is absent" in lines


def test_a_gate_that_raises_is_a_finding_and_the_next_gate_runs(plan, monkeypatch):
    def broken(_args):
        raise pc.PlanError("no plan")

    monkeypatch.setattr(bc, "gate_checks", broken)
    code, lines = plan.run("build")
    assert code == 1 and row_of(lines).startswith("gate=checks status=finding ") and row_of(lines).endswith("crashed=1")
    assert "  the gate raised PlanError: no plan" in lines and starts(lines, "gate=scan ") and status(plan) == "PLANNING"


def test_a_build_that_a_hand_edit_refuses_closes_no_warning(plan):
    body(plan, OPTION)
    assert plan.run("build")[0] == 1
    before = states(plan)
    path = plan.bodies / "QZX-bodies-S01-02.md"
    path.write_text(path.read_text(encoding="utf-8").replace(OPTION, "Run the parser."), encoding="utf-8")
    copy = plan.out / COPIES[0]
    copy.write_bytes(copy.read_bytes() + b"\n")
    assert plan.run("build")[0] == 2 and states(plan) == before


def test_the_checks_wait_for_a_clean_bodies_lint(plan, monkeypatch):
    with_check(monkeypatch, entry(says("two ways"), "lint", "build"))
    body(plan, "x")
    path = plan.bodies / "QZX-bodies-S01-02.md"
    path.write_text(path.read_text(encoding="utf-8").replace("fill: step 1 ", "fill: no such marker "), encoding="utf-8")
    code, lines = plan.run("lint")
    assert code == 2 and ids(lines) == [] and "NOTE: the checks did not run, because of the errors of this call" in lines and states(plan) == []


# ---------------------------------------------------------------- a call that reads a part of the plan

def test_a_session_that_lacks_a_field_is_left_out_and_keeps_its_hits(plan):
    body(plan, OPTION)
    body(plan, "Run either the parser or the notes.", "S01-01")
    assert len(ids(plan.run("lint")[1])) == 2
    criteria = plan.report.pop("criteria")
    code, lines = plan.run("lint")
    assert code == 1 and lints(lines) == [] and len(ids(lines)) == 1, "\n".join(lines)
    path = plan.bodies / "QZX-bodies-S01-01.md"
    path.write_text(path.read_text(encoding="utf-8").replace("either the parser or the notes", "the parser"), encoding="utf-8")
    assert ids(plan.run("lint")[1]) == []
    assert {session: state for _check, session, state in states(plan)} == {"S01-01": "open", "S01-02": "open"}, "a call without all sessions closes no hit"
    plan.report["criteria"] = criteria
    assert len(ids(plan.run("lint")[1])) == 1
    assert {session: state for _check, session, state in states(plan)} == {"S01-01": "fixed", "S01-02": "open"}


def test_a_call_for_one_session_closes_no_hit_of_two_sessions(plan, monkeypatch):
    def run(own):
        if all(one.data["tasks"][0].get("steps") for one in own.sessions):  # a fields file that the call does not read gives none
            yield own.finding("two facts with one value", command="7", session="S01-02", involves=("S01-01", "S01-02"))

    with_check(monkeypatch, entry(run, "lint"))
    [hit] = ids(plan.run("lint")[1])
    held = states(plan)
    assert ids(plan.run("lint", "--session", "S01-02")[1]) == [] and states(plan) == held
    plan.spec["answers"].append({"ask": hit, "answer": "dismiss", "reason": "The values agree by chance"})
    assert plan.run("lint")[0] == 0
    assert not [line for line in plan.run("lint", "--session", "S01-02")[1] if hit in line]


def test_no_session_with_its_fields_runs_no_check(plan, monkeypatch):
    del plan.report["criteria"], plan.task["steps"], plan.files["S01-01"]["tasks"][1]["steps"]
    monkeypatch.setattr(pc, "run_checks", None)
    code, lines = plan.run("lint")
    assert code == 1 and lints(lines) == [] and ids(lines) == []


def test_a_finding_that_rests_on_a_missing_field_is_left_out(plan, monkeypatch):
    def run(own):
        yield own.finding("nobody reads what QZX-S01-02-01 writes", command="a", session="S01-01", severity=SEVERITY_ERROR)
        yield own.finding("a fact of the shared spec", command="b")
        yield own.finding("a hit of its own", command="c", session="S01-01")

    with_check(monkeypatch, entry(run, "lint", "build"), entry(lambda own: own.missing, "lint", name="crash"))
    assert plan.run("lint")[0] == 2
    held = states(plan)
    del plan.report["criteria"]
    code, lines = plan.run("lint")
    assert code == 1 and lints(lines) == [] and [line.rpartition(": ")[2] for line in starts(lines, "OPEN: ")] == ["a hit of its own"]
    assert any("3 finding(s) of the checks that may rest on the missing fields of S01-02 are left out" in line for line in lines)
    assert states(plan) == held


def test_a_hit_of_the_shared_spec_stays_open_while_a_field_is_missing(plan, monkeypatch):
    def run(own):
        if all(task.get("criteria") for _where, _up, task in own.tasks):
            yield own.finding("a fact of the shared spec", command="b")

    with_check(monkeypatch, entry(run, "lint"))
    assert plan.run("lint")[0] == 1
    held = states(plan)
    del plan.report["criteria"]
    assert ids(plan.run("lint")[1]) == [] and states(plan) == held == [("probe", "", "open")]


@pytest.mark.parametrize(("name", "words"), [("S01-01", ["one"]), ("S01-02", ["two"]), ("PLAN", ["shared"]), (None, ["one", "two", "shared"])])
def test_a_call_for_one_part_shows_the_hits_of_this_part(plan, monkeypatch, name, words):
    def run(own):
        for text, session in (("one", "S01-01"), ("two", "S01-02"), ("shared", "")):
            yield own.finding(text, command=text, session=session)

    with_check(monkeypatch, entry(run, "lint"))
    code, lines = plan.run("lint", *(("--session", name) if name else ()))
    assert code == 1 and [line.rpartition(": ")[2] for line in starts(lines, "OPEN: ")] == words
    assert len(states(plan)) == len(words)


@pytest.mark.parametrize("name", ["S01-01", "S01-02", "PLAN"])
def test_a_correct_plan_gives_no_line_in_a_call_for_one_part(plan, name):
    code, lines = plan.run("lint", "--session", name)
    assert (code, lints(lines), ids(lines)) == (0, [], []), "\n".join(lines)


def test_the_session_of_another_author_with_broken_bodies_stops_nobody(plan):
    (plan.bodies / "QZX-bodies-S01-01.md").write_text("<!-- doc: S01-01-01 -->\n<!-- fill: nothing -->\nx\n<!-- section: ## Nowhere -->\ny\n", encoding="utf-8")
    code, lines = plan.run("lint", "--session", "S01-02")
    assert (code, lints(lines), ids(lines)) == (0, [], []), "\n".join(lines)


def test_a_dropped_session_on_the_disk_opens_nothing(plan):
    body(plan, OPTION)
    assert plan.run("build")[0] == 1
    [hit] = ids(plan.run("lint")[1])
    plan.spec["sprints"][0]["sessions"].pop()
    plan.spec["items"] = [item for item in plan.spec["items"] if "QZX-S01-02-01" not in item.get("tasks", ())]
    plan.files.pop("S01-02")
    for answer in plan.spec["answers"]:
        answer["reason"] = "The plan is shorter now"
    for path in plan.bodies.glob("*S01-02*"):
        path.unlink()
    _code, lines = plan.run("build")
    assert built_line(lines).startswith("built ") and hit not in ids(lines) and starts(lines, "gate=checks "), "\n".join(lines)


def of_kind(tmp_path, capsys, kind):
    """The answered sample as a DIRECT, a DELEGATED or a Meta plan, or as an old plan with one session of version 2."""
    plan = Plan(tmp_path, capsys)
    if kind == "old":
        late_session(plan)
        plan.fill({("S01-01-01", name) for name in "OW"})
        plan.files["S01-03"]["tasks"][0].setdefault("answers", []).extend({"ask": ask, "about": "sprint[0].session[2].task[0]", "answer": answer}
                                                                              for ask, answer in (("left-open", "none"), ("absent-fields", "none holds")))
        return plan
    if kind == "meta":
        make_meta(plan)
    else:
        for session in plan.spec["sprints"][0]["sessions"]:
            session.update({"mode": kind, "mode_reason": "The owner of the ledger asked for it"} if kind == "DELEGATED" else {"mode": kind})
    plan.fill()
    plan.answer()
    return plan


KINDS = ["DIRECT", "DELEGATED", "meta", "old"]


@pytest.mark.parametrize("kind", KINDS)
def test_the_gate_reads_the_folder_of_a_renamed_sprint_and_not_the_old_one(tmp_path, capsys, kind):
    plan = of_kind(tmp_path, capsys, kind)
    name = "S01-03" if kind == "old" else "S01-02"
    path = plan.bodies / f"QZX-bodies-{name}.md"
    before = path.read_text(encoding="utf-8")
    body(plan, OPTION, name)
    code, lines = plan.run("build")
    [hit] = ids(lines)
    assert code == 1 and "Sprint-01-LedgerCore/" in "".join(starts(lines, "  OPEN: "))
    path.write_text(before, encoding="utf-8")
    plan.spec["sprints"][0]["name"] = "LedgerBase"  # it stands before the old name in the alphabet
    lines = plan.run("build")[1]
    assert row_of(lines).startswith("gate=checks status=ok ") and hit not in ids(lines), "\n".join(lines)
    top = plan.out / "Meta-QZX" if kind == "meta" else plan.out
    assert "**Status:** READY_TO_EXECUTE" in next(top.glob("*-Master-Plan.md")).read_text(encoding="utf-8")
    body(plan, OPTION, name)
    before = plan.tree()
    code, lines = plan.run("build")  # the old folder stands before this run, so it writes nothing
    assert code == 2 and "Sprint-01-LedgerCore is not in the manifest" in "".join(starts(lines, "REFUSED: "))
    assert plan.tree() == before
    (top / "Sprint-01-LedgerCore").rename(tmp_path / "taken")
    code, lines = plan.run("build")
    [line] = starts(lines, "  OPEN: ")
    assert code == 1 and f" planwise/Plans/OrchardLedger/{'Meta-QZX/' if kind == 'meta' else ''}Sprint-01-LedgerBase/Session-0" in line


def test_the_gate_reads_what_the_last_build_wrote_and_what_the_author_added(plan, monkeypatch):
    seen = {}
    with_check(monkeypatch, entry(lambda own: seen.update(names=set(own.tree.names)) or [], "build"))
    plan.run("build")
    written = set(pb.read_manifest(plan.manifest))
    assert seen["names"] == written
    folder = "Sprint-01-LedgerCore/Session-02-WriteReport"
    plan.spec["sprints"][0]["sessions"][1]["name"] = "Audit"
    plan.run("build")
    written = set(pb.read_manifest(plan.manifest))
    assert (plan.out / folder).is_dir() and seen["names"] == written and not [name for name in written if name.startswith(folder)]
    shutil.rmtree(plan.out / folder)
    plan.spec["sprints"][0]["name"] = "Ledgercore"  # Windows keeps the old spelling of the folder
    added = plan.out / "Sprint-01-Ledgercore/Session-02-Audit/Outputs/mine.bin"
    added.parent.mkdir(parents=True, exist_ok=True)
    added.write_bytes(b"\xff\xfe\x00")
    _code, lines = plan.run("build", "--force")
    written = {name.casefold() for name in pb.read_manifest(plan.manifest)}
    assert {name.casefold() for name in seen["names"]} == {*written, "sprint-01-ledgercore/session-02-audit/outputs/mine.bin"}, "\n".join(lines)
    assert built_line(lines).startswith("built ") and added.read_bytes() == b"\xff\xfe\x00", "\n".join(lines)


def test_a_line_that_waits_for_its_body_opens_nothing(tmp_path, capsys, monkeypatch):
    def run(own):
        for k, line in enumerate(own.tree.text(MASTER).split("\n"), 1):
            if "<!-- FILL: " in line:
                yield own.finding("a line of the template", command=line, file=MASTER, line=k)

    with_check(monkeypatch, entry(run, "lint"))
    plan = Plan(tmp_path, capsys)
    plan.fill()
    (plan.bodies / "QZX-bodies-plan.md").write_text("<!-- doc: MASTER -->\n", encoding="utf-8")
    code, lines = plan.run("lint")
    assert code == 1 and ids(lines) == [] and states(plan) == [], "\n".join(lines)


# ---------------------------------------------------------------- the other kinds of plans

def test_a_meta_plan_keeps_outcomes_of_its_own(tmp_path, capsys):
    plan = Plan(tmp_path, capsys)
    make_meta(plan)
    plan.fill()
    body(plan, OPTION)
    _code, lines = plan.run("lint")
    [hit] = [one for one in ids(lines) if one.startswith("open-option:")]
    _code, lines = plan.run("build")
    assert hit in ids(lines) and row_of(lines).startswith("gate=checks status=finding ")
    assert states(plan, "QZX-META-outcomes.jsonl") and not (plan.bodies / OUTCOMES).exists()


def test_the_checks_see_the_same_files_of_a_meta_plan_before_and_behind_the_write(tmp_path, capsys, monkeypatch):
    seen = {}
    with_check(monkeypatch, entry(lambda own: seen.update({own.at: set(own.tree.names)}) or [], "lint", "build"))
    plan = Plan(tmp_path, capsys)
    make_meta(plan)
    plan.fill()
    plan.run("lint")
    before = seen.pop("lint")
    plan.run("build")
    assert before == seen["lint"] == seen["build"]


def test_a_plan_of_version_1_prints_the_eight_gates_and_runs_no_check(plan, monkeypatch):
    version_1(plan)
    plan.files = {}
    plan.fill()
    monkeypatch.setattr(pc, "run_checks", None)
    code, lines = plan.run("lint")
    assert code == 0 and not [line for line in lines if "check" in line], "\n".join(lines)
    _code, lines = plan.run("build")
    assert [line.split()[0].removeprefix("gate=") for line in starts(lines, "gate=")] == list(pb.GATES) and len(pb.GATES) == 8
    assert not list(plan.bodies.glob("*outcomes*"))


def test_an_old_plan_with_one_typed_session_counts_the_old_ones(tmp_path, capsys):
    plan = Plan(tmp_path, capsys)
    late_session(plan)
    plan.fill({("S01-01-01", name) for name in "OW"})
    _code, lines = plan.run("build")
    assert row_of(lines).endswith("left_out=2"), "\n".join(lines)
    dropped = plan.out / "Sprint-01-LedgerCore" / "Session-09-Gone" / "QZX-S01-09-Orchestration.md"
    dropped.parent.mkdir()
    dropped.write_text("# Gone\n", encoding="utf-8")
    assert row_of(plan.run("build")[1]).endswith("left_out=2")
    names = [line.split()[0].removeprefix("gate=") for line in starts(lines, "gate=")]
    assert names == [*pb.GATES[:6], "checks", *pb.GATES[6:]]
    assert plan.run("lint", "--session", "S01-01")[1][-1] == "session=S01-01 keys_missing=0 errors=0"


def test_add_sessions_opens_nothing_in_another_session_of_version_2(plan, capsys, monkeypatch):
    whole, files = json.loads(json.dumps([plan.spec, plan.files]))
    held = {path: path.read_bytes() for path in plan.bodies.glob("*S01-02*")}
    plan.spec["sprints"][0]["sessions"].pop()
    plan.spec["items"] = [item for item in plan.spec["items"] if "QZX-S01-02-01" not in item.get("tasks", ())]
    plan.files.pop("S01-02")
    for path in held:
        path.unlink()
    assert built_line(plan.run("build")[1]).startswith("built ")
    plan.spec, plan.files = whole, files
    for answer in plan.spec["answers"]:  # the new item changes the fields that an answer about the plan leaves out
        answer["reason"] = "The plan has one more session now"
    plan.store()
    for path, data in held.items():
        path.write_bytes(data)
    with_check(monkeypatch, entry(lambda own: iter([own.finding(one.id, session=one.id, command=one.id) for one in own.sessions]), "build"))
    capsys.readouterr()
    pb.main(["add-sessions", "--spec", str(plan.spec_path), "--bodies-dir", str(plan.bodies), "--out", str(plan.out),
             "--config", str(plan.config_path), "--skip-index", "--session", "S01-02"])
    lines = capsys.readouterr().out.splitlines()
    assert [line.rpartition(": ")[2] for line in lines if line.startswith("  OPEN: probe:")] == ["S01-02"], "\n".join(lines)


def test_add_sessions_prints_the_row_and_opens_nothing_in_an_old_session(tmp_path, capsys, monkeypatch):
    plan = Plan(tmp_path, capsys)
    late_session(plan)
    whole, files = plan.spec, plan.files
    plan.fill({("S01-01-01", name) for name in "OW"})
    bodies = {path: path.read_text(encoding="utf-8") for path in plan.bodies.glob("QZX-bodies-*")}
    for path in bodies:
        path.unlink()
    plan.spec, plan.files = make_spec(), {}
    plan.fill()
    _code, lines = plan.run("build")
    assert built_line(lines).startswith("built ") and not starts(lines, "gate=checks")
    plan.spec, plan.files = whole, files
    plan.store()
    for path, text in bodies.items():
        path.write_text(text, encoding="utf-8")
    old = {**entry(lambda own: iter([own.finding("old", session=name, command=name) for name in own.old]), "build", name="old"), "versions": (1,)}
    with_check(monkeypatch, old, entry(says("two ways", "S01-03"), "build"))
    before = (plan.out / MASTER).read_bytes()
    capsys.readouterr()
    code = pb.main(["add-sessions", "--spec", str(plan.spec_path), "--bodies-dir", str(plan.bodies), "--out", str(plan.out),
                    "--config", str(plan.config_path), "--skip-index", "--session", "S01-03"])
    lines = capsys.readouterr().out.splitlines()
    assert code == 1 and row_of(lines).startswith("gate=checks status=finding "), "\n".join(lines)
    assert "probe" in {one.partition(":")[0] for one in ids(lines)} and "old" not in {one.partition(":")[0] for one in ids(lines)}
    assert {session for _check, session, _state in states(plan)} <= {"S01-03", ""}
    assert (plan.out / MASTER).read_bytes() == before


@pytest.mark.skipif(os.path.normcase("A") == "A", reason="this system tells two spellings of one name apart")
@pytest.mark.parametrize("place", ["planwise/Plans/OrchardLedger", "planwise/plans/orchardledger"])
def test_lint_names_a_plan_file_as_the_disk_spells_it(tmp_path, place):
    """The build names it so, and an entry of `answers` copies the name from the one or the other."""
    write(tmp_path, {"planwise/config.yaml": "project:\n  name: \"Orchard\"\n", "planwise/Plans/OrchardLedger/a.md": "# A\n", "bodies/QZX-build-manifest.json": json.dumps({"plan_dir": place, "files": {}})})
    args = SimpleNamespace(config=str(tmp_path / "planwise" / "config.yaml"), spec=str(tmp_path / "bodies" / "spec.json"))
    assert bc._placed([{"file": "a.md"}], {"a.md": ""}, args, make_spec()) == [{"file": "planwise/Plans/OrchardLedger/a.md"}]
