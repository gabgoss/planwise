"""Tests for scripts/plan_open_checks.py: what another open plan writes, and the sums of the estimates."""

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import estimate_reconcile
import plan_checks as pc
import plan_open_checks as oc
import test_plan_checks
import test_typed_build
from test_plan_checks import one, run, tree, write

root = test_plan_checks.root  # the fixtures
plan = test_typed_build.plan
CONFIG = "project:\n  name: \"Orchard\"\n  plans_dir: Plans\n"
INDEX = "# Plans\n\n| Abbrev | Name | Status | Created | Last Updated | Path |\n|---|---|---|---|---|---|\n"
# On Windows a bare `bash` can be the one of WSL, which has another view of the disk.
SHELL = shutil.which("bash") if os.name != "nt" else next(
    (str(above / "bin/bash.exe") for above in Path(shutil.which("git") or "git").resolve().parents if (above / "bin/bash.exe").is_file()), None)
BARN = "planwise/Plans/Barn"
OUTPUT = "# Task\n\n**Output:** {}\n"
EDIT = {"outputs": [{"path": "scripts/a.py", "action": "edit", "adds_bytes": 4}]}
READ = {"steps": [{"text": "Count.", "reads": [{"path": "scripts/a.py", "for": "The rows"}]}]}


def row_of(abbrev="BRN", status="IN_PROGRESS", path="Barn/", name="Barn"):
    return f"| {abbrev} | {name} | {status} | 2020-01-01 | 2020-01-01 | {path} |\n"


def farm(root, *rows, output="`scripts/a.py`", **files):
    """A project with an open plan of version 1 whose one task has this Output value."""
    return write(root, {"planwise/config.yaml": CONFIG, "planwise/Plans/00-Index-Plans.md": INDEX + "".join(rows or [row_of()]),
                        f"{BARN}/Sprint-01-Roof/Session-01-Beams/BRN-S01-01-01-Sonnet-Beams.md": OUTPUT.format(output), **files})


def typed(root, task, **more):
    """The open plan with version 2: its session gets a fields copy with one task."""
    data = {"plan": {"spec_version": 2, "plan_name": "Barn", "abbrev": "BRN", **more}, "sprint": {"number": 1, "name": "Roof"},
            "session": {"number": 1, "name": "Beams", "mode": "DELEGATED", "tasks": [{"number": 1, "name": "Beams", "outputs": [], **task}]}}
    write(root, {f"{BARN}/Sprint-01-Roof/Session-01-Beams/BRN-S01-01-Fields.json": json.dumps(data)})


def noted(files, root, check, **more):
    """(the findings, the notes) of one entry, called as `run_checks` calls it."""
    held = pc.Plan(files, root, at=more.get("at", "build"))
    held.check = next(row for row in oc.CHECKS if row["id"] == check)
    try:
        return list(held.check["run"](held)), held.notes
    finally:
        held.disk.close()


def with_dependency(files, value):
    return {name: text.replace('"abbrev": "QZX",', f'"abbrev": "QZX", "dependencies": [{{"plan": {json.dumps(value)}}}],') if name.endswith(".json") else text for name, text in files.items()}


def test_the_entries_are_in_the_list_with_their_moments():
    assert [(row["id"], row["versions"], row["moments"], row["severity"]) for row in oc.CHECKS] == [
        ("plan-overlap", (2,), ("lint", "build", "review"), "ERROR"), ("estimate-sums", (1, 2), ("build", "review"), "ERROR")]
    assert {"plan-overlap", "estimate-sums"} < {row["id"] for row in pc.CHECKS}


@pytest.mark.parametrize("name", ["plan-overlap", "estimate-sums"])
@pytest.mark.parametrize("moment", ["lint", "build", "review", "dispatch", "close"])
def test_each_entry_reports_its_faulty_sample_and_passes_its_good_one(root, name, moment):
    held = next(row for row in oc.CHECKS if row["id"] == name)
    write(root, held["bad"].get("files", {}))
    assert len(run(held["bad"]["tree"], root, name, at=moment)) == (moment in held["moments"])
    assert run(held["good"]["tree"], root, name, at=moment) == []


# ---- plan-overlap

def test_two_open_plans_that_edit_one_file_are_refused(root):
    farm(root)
    row = one(run(tree([EDIT]), root, "plan-overlap"), "ERROR", "QZX-S01-01-01", "BRN-S01-01-01", "scripts/a.py", "both plans write it")
    assert (row["command"], row["field"], row["session"]) == ("scripts/a.py", "task[0].outputs[0].path", "S01-01")


def test_the_entry_to_paste_settles_the_hit_and_its_command_runs(root):
    farm(root, **{f"{BARN}/BRN-Master-Plan.md": "# Barn\n\n**Status:** IN_PROGRESS\n"})
    if not SHELL:
        pytest.skip("no shell on this machine")
    row = one(run(tree([EDIT]), root, "plan-overlap"), "ERROR")
    entry = json.loads(re.search(r"\{\"plan\".*\}", row["message"])[0])
    assert set(entry) == {"plan", "artifact", "needs", "command", "expect"} and entry["artifact"] == "scripts/a.py" and entry["expect"] == ["= 1"]
    for status, printed in (("IN_PROGRESS", "0"), ("\N{LARGE GREEN CIRCLE} COMPLETE (2020-01-02)", "1")):
        write(root, {f"{BARN}/BRN-Master-Plan.md": f"# Barn\n\n**Status:** {status}\n"})
        assert subprocess.run([SHELL, "-c", entry["command"]], cwd=root, capture_output=True, text=True, check=False).stdout.strip() == printed
    assert run(with_dependency(tree([EDIT]), entry["plan"]), root, "plan-overlap") == []


@pytest.mark.parametrize("value, settled", [("BRN", True), ("Barn", True), ("planwise/Plans/Barn", True), ("the plan BRN", True), ("BRNX", False), ("Barnyard", False), ("ABC", False)])
def test_a_dependency_settles_only_the_plan_that_it_names(root, value, settled):
    farm(root)
    assert bool(run(with_dependency(tree([EDIT]), value), root, "plan-overlap")) != settled


@pytest.mark.parametrize(("text", "abbrev", "named"), [
    ("the run plan", "RUN", False), ("Rerun of the ledger core", "CORE", False), ("BRN-2", "BRN", False), ("the plan BRN", "BRN", True), ("`brn`", "BRN", True), ("BRN-S01-02", "BRN", True),
    ("BRN-META", "BRN", True), ("X-BRN", "BRN", False), ("Barn (BRN)", "BRN", True)])
def test_an_abbreviation_is_no_common_word(text, abbrev, named):
    assert oc._names(text, abbrev) == named


def test_a_dependency_of_the_other_plan_settles_it_too(root):
    farm(root)
    typed(root, EDIT, dependencies=[{"plan": "QZX"}])
    assert run(tree([EDIT]), root, "plan-overlap") == []


@pytest.mark.parametrize(("value", "settled"), [("Ledger", True), ("ledger rows", True), ("planwise/Plans/Ledger", True), ("the plan QZX", True), ("Ledgers", False), ("Rows", False)])
def test_the_other_plan_can_name_this_one_by_its_name_or_its_folder(root, value, settled):
    farm(root, row_of(), row_of("QZX", path="Ledger/", name="Ledger Rows"))
    typed(root, EDIT, dependencies=[{"plan": value}])
    assert bool(run(tree([EDIT]), root, "plan-overlap")) != settled


@pytest.mark.parametrize(("value", "settled"), [("Ledger", True), ("Plans/Ledger", True), ("The Ledger", True), ("Barn", False)])
def test_a_plan_that_the_index_lacks_has_its_name_and_its_folder_too(root, value, settled):
    farm(root)
    typed(root, EDIT, dependencies=[{"plan": value}])
    files = {name: re.sub(r'"plan_name": "[^"]*"', '"plan_name": "The  Ledger"', text) for name, text in tree([EDIT]).items()}
    write(root, {f"planwise/Plans/Ledger/{name}": text for name, text in files.items()})
    assert bool(run(root / "planwise/Plans/Ledger", root, "plan-overlap")) != settled


@pytest.mark.parametrize("status", ["COMPLETE", "\N{WHITE HEAVY CHECK MARK} COMPLETE", "CLOSED"])
def test_a_finished_plan_is_left_out(root, status):
    farm(root, row_of(status=status))
    assert noted(tree([EDIT]), root, "plan-overlap") == ([], [])


def state(session="IN_PROGRESS", *tasks):
    """A Recovery file with this status of its session and of each task."""
    rows = "".join(f"| {n} | Beams | Sonnet | {status} | - |\n" for n, status in enumerate(tasks, 1))
    return f"# State\n\n**Session Status:** {session}\n\n## Step Completion Status\n\n| Step | Task | Agent | Status | Completed |\n|---|---|---|---|---|\n{rows}"


THEIRS = f"{BARN}/Sprint-01-Roof/Session-01-Beams/BRN-S01-01-Recovery.md"
OURS = "Sprint-01-Ledger/Session-01-Rows/QZX-S01-01-Recovery.md"
STATES = [(("COMPLETE", "PENDING"), False), (("\N{WHITE HEAVY CHECK MARK} COMPLETE (2020-01-02)",), False), (("IN_PROGRESS", "COMPLETE"), False), (("IN_PROGRESS", "\N{WHITE HEAVY CHECK MARK} COMPLETE"), False),
          (("IN_PROGRESS", "IN_PROGRESS"), True), (("IN_PROGRESS", "BLOCKED"), True), (("NOT_STARTED", "PENDING"), True), (("PARTIAL",), True), (("IN_PROGRESS", "PENDING", "COMPLETE"), True)]


@pytest.mark.parametrize(("states", "hit"), STATES)
@pytest.mark.parametrize("version", [1, 2])
def test_a_finished_task_of_the_other_plan_is_left_out_and_a_running_one_counts(root, states, hit, version):
    farm(root, **{THEIRS: state(*states)})
    if version == 2:
        typed(root, EDIT)
    found, notes = noted(tree([EDIT]), root, "plan-overlap")
    assert len(found) == hit and notes == [f"plan-overlap compared the plan with 1 open plan of the index: BRN ({int(hit)} task{'' if hit else 's'})"]


@pytest.mark.parametrize(("states", "hit"), STATES)
def test_a_finished_task_of_this_plan_is_left_out_and_a_running_one_counts(root, states, hit):
    farm(root)
    files = {**tree([EDIT]), OURS: state(*states)}
    assert len(run(files, root, "plan-overlap")) == hit
    assert len(run(write(root / "Ledger", files, newline="\r\n"), root, "plan-overlap")) == hit


def test_only_the_finished_tasks_are_left_out(root):
    farm(root)
    files = {**tree([EDIT, EDIT], [EDIT]), OURS: state("IN_PROGRESS", "COMPLETE", "PENDING")}
    assert [(row["session"], row["message"].split(" ")[0]) for row in run(files, root, "plan-overlap")] == [("S01-01", "QZX-S01-01-02"), ("S01-02", "QZX-S01-02-01")]


def test_a_dependency_in_a_finished_session_of_the_other_plan_still_settles_a_hit(root):
    farm(root, **{THEIRS: state("COMPLETE"), f"{BARN}/Sprint-01-Roof/Session-02-Tiles/BRN-S01-02-01-Sonnet-Tiles.md": OUTPUT.format("`scripts/a.py`")})
    typed(root, EDIT)
    one(run(tree([EDIT]), root, "plan-overlap"), "ERROR", "BRN-S01-02-01")
    typed(root, EDIT, dependencies=[{"plan": "QZX"}])
    assert run(tree([EDIT]), root, "plan-overlap") == []


def test_a_recovery_file_that_cannot_be_read_finishes_nothing(root):
    farm(root)
    (root / THEIRS).mkdir()
    found, notes = noted(tree([EDIT]), root, "plan-overlap")
    assert len(found) == 1 and "BRN-S01-01-Recovery.md" in notes[0]


@pytest.mark.parametrize("ours, theirs, word", [(EDIT, EDIT, "both plans write it"), (EDIT, READ, "this plan writes it and the other one reads it"), (READ, EDIT, "this plan reads it and the other one writes it"),
                                                (READ, READ, None)])
def test_a_plan_of_version_2_gives_its_outputs_and_its_reads(root, ours, theirs, word):
    farm(root)
    typed(root, theirs)
    found = run(tree([ours]), root, "plan-overlap")
    if word:
        assert one(found, "ERROR", word)["field"].endswith(("outputs[0].path", "reads[0].path"))
    else:
        assert found == []


@pytest.mark.parametrize("output, hit", [("`./scripts/a.py`", True), ("`scripts\\a.py`", True), ("`scripts/`", True), ("`scripts/b.py`", False), ("`Outputs/a.py`", False), ("`a.py`", False),
                                         ("none", False), ("`other/scripts/`", False), ("`scripts/{name}.py`", False)])
def test_each_spelling_of_an_output_line(root, output, hit):
    farm(root, output=output, **{"other/scripts/a.py": "", "scripts/a.py": ""})
    assert bool(run(tree([EDIT]), root, "plan-overlap")) == hit


@pytest.mark.parametrize(("path", "output", "hit"), [
    ("Makefile", "`Makefile`", True), ("Makefile", "`./Makefile` (the targets), `docs/a.md`", True), ("Makefile", "Makefile", True), ("NOTICE.md", "`NOTICE.md`", True), ("tox.ini", "`src/a.py`, `tox.ini`", True),
    ("Makefile", "`farm/Makefile`", False), ("Makefile", "`Makefile.am`", False), ("Makefile", "none (`Makefile` stays)", False), ("farm/Makefile", "`Makefile`", False), ("NOTICE.md", "`docs/`: `NOTICE.md`", False),
    ("BRN-S01-01-Findings.md", "`BRN-S01-01-Findings.md`", False), ("Findings.md", "`Findings.md`", False), ("NOTICE.md", "`NOTICE.md` in `Outputs/`", False)])
def test_a_new_file_at_the_root_is_compared_and_a_report_of_a_session_is_not(root, path, output, hit):
    farm(root, output=output, **{"farm/Makefile": ""})
    assert bool(run(tree([{"outputs": [{"path": path, "action": "create", "adds_bytes": 4}]}]), root, "plan-overlap")) == hit


def test_a_new_file_of_a_folder_is_not_the_file_of_that_name_at_the_root(root):
    farm(root, output="`farm/Makefile`")
    assert run(tree([{"outputs": [{"path": "Makefile", "action": "create", "adds_bytes": 4}]}]), root, "plan-overlap") == []
    one(run(tree([{"outputs": [{"path": "farm/Makefile", "action": "create", "adds_bytes": 4}]}]), root, "plan-overlap"), "ERROR", "both plans write it")


def test_a_file_without_an_ending_that_stands_at_the_root_is_compared(root):
    farm(root, output="`Makefile`", Makefile="all:\n")
    one(run(tree([{"outputs": [{"path": "Makefile", "action": "edit", "adds_bytes": 4}]}]), root, "plan-overlap"), "ERROR", "Makefile")
    one(run(tree([{"steps": [{"text": "Count.", "reads": [{"path": "Makefile", "for": "The targets"}]}]}]), root, "plan-overlap"), "ERROR", "this plan reads it")


def test_two_files_with_one_ending_that_both_stand_on_the_disk_are_two(root):
    farm(root, output="`docs/a.md`", **{"docs/a.md": "", "farm/docs/a.md": ""})
    assert run(tree([{"outputs": [{"path": "farm/docs/a.md", "action": "edit", "adds_bytes": 4}]}]), root, "plan-overlap") == []


def test_the_reports_of_two_sessions_never_meet(root):
    farm(root, output="`Outputs/report.md`")
    ours = {"outputs": [{"path": "Outputs/report.md", "action": "create", "adds_bytes": 4}]}
    assert run(tree([ours]), root, "plan-overlap") == []
    typed(root, ours)
    assert run(tree([ours]), root, "plan-overlap") == []


def test_the_plan_itself_is_no_other_plan(root):
    farm(root, row_of(), row_of("QZX", path="Ledger/", name="Ledger"))
    folder = write(root / "planwise/Plans/Ledger", tree([EDIT]))
    for files in (folder, tree([EDIT])):
        found, notes = noted(files, root, "plan-overlap")
        assert len(found) == 1 and notes == ["plan-overlap compared the plan with 1 open plan of the index: BRN (1 task)"]


def test_a_project_without_an_index_or_a_folder_gives_a_note(root):
    assert "no config" in noted(tree([EDIT]), root, "plan-overlap")[1][0]
    write(root, {"planwise/config.yaml": CONFIG})
    assert "cannot be read" in noted(tree([EDIT]), root, "plan-overlap")[1][0]
    farm(root, row_of("GON", path="Gone/"), row_of())
    found, notes = noted(tree([EDIT]), root, "plan-overlap")
    assert len(found) == 1 and notes[0] == "plan-overlap left out GON, because its folder Gone/ does not exist"


@pytest.mark.parametrize("text", ["{", "[]", "{}", '{"plan": {"spec_version": 2}, "sprint": {}, "session": {"spec_version": 2, "tasks": [1]}}'])
def test_a_broken_copy_of_another_plan_crashes_nothing(root, text):
    farm(root, **{f"{BARN}/Sprint-01-Roof/Session-01-Beams/BRN-S01-01-Fields.json": text})
    found, _notes = noted(tree([EDIT]), root, "plan-overlap")
    assert all("crashed" not in row["message"] for row in found)


# ---- estimate-sums

def priced(total):
    return dict(oc._priced(total)["tree"])


def test_a_total_that_differs_from_its_rows_is_refused_with_both_figures(root):
    found, notes = noted(priced(210), root, "estimate-sums")
    row = one(found, "ERROR", "~210K", "~240K", "Total Estimated")
    assert (row["session"], row["file"].endswith("-Orchestration.md"), row["field"]) == ("S01-01", True, "orchestration-total Total Estimated")
    assert "**Total Estimated:** ~210K" in priced(210)[row["file"]].split("\n")[row["line"] - 1]
    assert notes[-1].startswith("estimate-sums read 1 session")


def test_a_sprint_total_over_its_sessions_is_refused(root):
    name = "Sprint-01-One/ABC-S01-Sprint-Plan.md"
    files = priced(240)
    files[name] = files[name].replace("**Estimated Tokens:** ~240K", "**Estimated Tokens:** ~210K")
    row = one(run(files, root, "estimate-sums"), "ERROR", "~210K", "~240K")
    assert (row["file"], row["session"]) == (name, "")


def test_a_cell_without_a_figure_is_an_error(root):
    files = {name: text.replace("| 1 | One | ~100K |", "| 1 | One | ~?K |") if name.endswith("-Orchestration.md") else text for name, text in priced(240).items()}
    found = run(files, root, "estimate-sums")
    assert found and all(row["severity"] == "ERROR" for row in found) and any("nobody can add it up" in row["message"] for row in found)


def test_a_task_of_version_1_without_a_row_for_its_own_size_is_none(root):
    files = priced(240)
    assert any("task-self" in line for line in estimate_reconcile.reconcile(write(root / "plan", files), root).unread)
    found, notes = noted(files, root, "estimate-sums")
    assert found == [] and "2 task files of version 1" in notes[-1]


def test_a_plan_with_no_session_to_read_is_an_error(root):
    files = {name: text for name, text in priced(240).items() if not name.endswith("-Orchestration.md")}
    found, notes = noted(files, root, "estimate-sums")
    one(found, "ERROR", "no session of the plan")
    assert notes[-1].startswith("estimate-sums read 0 sessions")


def test_a_folder_with_a_blank_and_another_line_end_gives_the_same_hit(root):
    folder = write(root / "planwise/Plans/Caf\u00e9 plan", {name.replace("Session-01-One", "Session-01-One row"): text for name, text in priced(210).items()}, newline="\r\n")
    row = one(run(folder, root, "estimate-sums"), "ERROR", "~210K")
    assert row["session"] == "S01-01" and row["file"].startswith("planwise/Plans/Caf\u00e9 plan/Sprint-01-One/Session-01-One row/")


def test_the_figures_of_a_started_task_are_left_to_its_run(plan):
    plan.fill()
    plan.run("build")
    [recovery] = plan.out.rglob("QZX-S01-01-Recovery.md")
    text = recovery.read_text(encoding="utf-8")
    for name in ("src/orchard/parse.py", "docs/parse-notes.md", "docs/index-notes.md"):
        path = plan.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("a line of the task\n" * 900, encoding="utf-8")
    levels = {row["field"].split()[0] for row in noted(plan.out, plan.root, "estimate-sums", at="review")[0]}
    assert {"writeset-tokens", "writeset-kib"} <= levels, "a file that somebody else wrote"
    for old, new in (("**Session Status:** NOT_STARTED", "**Session Status:** COMPLETE"),):
        assert old in text
        recovery.write_text(text.replace(old, new), encoding="utf-8")
    found, notes = noted(plan.out, plan.root, "estimate-sums", at="review")
    assert not [row for row in found if row["field"].startswith("writeset")], found
    assert any("write set" in note for note in notes), notes


def test_a_correct_plan_of_version_2_gives_no_finding(plan):
    plan.fill()
    _code, lines = plan.run("build")  # an open question of the sample makes the exit code 1
    assert next(plan.out.rglob("*-Fields.json"), None), lines
    for check in ("estimate-sums", "plan-overlap"):
        found, _notes = noted(plan.out, plan.root, check)
        assert found == []
