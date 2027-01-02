"""The commands of a session on the tree of today: what each kind has to print, what is refused, and what stands in the run record."""

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import check_runs
import plan_fields as pf
import pytest
import run_commands
import run_jobs
import run_programs
import run_proofs
import run_today
import run_trees
from check_runs import RealChange, read_runs, run_session
from dispatch_preflight import _CENSUS_LINE_RE
from run_samples import (
    check,
    git,
    guard,  # noqa: F401  -- the fixture runs for every test here
    only,
    plan,
    planned_session,
    reading,
    repository,
    runs,
    scratch_folders,
    task,
    write,
)

INDEX = "from pathlib import Path\nPath('docs/index.md').write_text('new\\n')\n"
BENCH = "import argparse\nparser = argparse.ArgumentParser()\nparser.add_argument('--row')\nparser.parse_args()\n"
FILES = {"docs/a.md": "# A\n\n## Rows\n\nTODO one\n", "docs/b.md": "TODO two\nTODO three\n", "docs/index.md": "old\n", "docs/state.md": "## Status\n\nopen\n\n## Next\n\nclosed\n",
         "tests/test_a.py": "def test_a():\n    pass\n\n\ndef test_bad():\n    assert False\n", "tools/gen_index.py": INDEX, "tools/bench.py": BENCH,
         ".gitignore": "*.log\n"}


ALL_STATES = dict(check_runs.STATES)


@pytest.fixture(autouse=True)
def without_the_planned_tree(monkeypatch):
    """Most samples here name a command and not the text that the work writes, so the state `after` has its cases in `test_run_trees.py`
    and the states behind it in `test_run_proofs.py`, `test_run_variants.py` and `test_run_rows.py`."""
    monkeypatch.setattr(check_runs, "STATES", {name: state for name, state in ALL_STATES.items() if name not in ("after", "proof", "variants", "rows", "received", "weak")})


@pytest.fixture
def repo(tmp_path):
    return repository(tmp_path / "project", FILES)


@pytest.fixture
def ran(monkeypatch):
    """The commands that `run_session` starts. They run."""
    seen, real = [], run_jobs.run_one

    def run_one(command, *args, **more):
        seen.append(command)
        return real(command, *args, **more)

    monkeypatch.setattr(run_jobs, "run_one", run_one)
    return seen


def record(folder, session="S01-01"):
    return read_runs(folder, "ABC", session)


@pytest.fixture
def bodies(tmp_path):
    """A bodies folder outside the repository."""
    (tmp_path / "bodies").mkdir()
    return tmp_path / "bodies"


# ---- all states together

WHOLE = {"docs/r.md": "# R\n\n## Results\n\nTotal: 12\n\n- alpha\n- beta\n", "docs/old.md": "label one\nplain\n", "docs/list.md": "# List\n\nlabel two\n"}


def whole_plan():
    """A correct plan with a check of each kind: an invariant, a work check, a glob, one that waits, one of git and one with a method."""
    first = task(1, outputs=[{"path": "docs/old.md", "action": "edit"}], changes=[{"kind": "rename", "old": "label", "new": "mark"}],
                 criteria=[check("grep -c '^mark' docs/old.md", "= 1"),
                           check("grep -c '^## Results' docs/r.md", "= 1", fails_on="a copy without `## Results`", fails_with="0")])
    second = task(2, outputs=[{"path": "docs/list.md", "action": "edit"}], changes=[{"kind": "rename", "old": "label", "new": "mark"}],
                  criteria=[check("grep -c 'mark one' docs/old.md", "= 1", fails_on="a copy without `mark one`", fails_with="0"),
                            check("grep -l mark docs/l*.md", 'has "docs/list.md"'),
                            check("git diff --name-only {base} -- docs/r.md; git status --porcelain --untracked-files=all -- docs/r.md", "empty", fails_on="`echo x >> docs/r.md`", fails_with="docs/r.md"),
                            {"text": "Each row reads well.", "checks": [{"method": "Read each row of docs/list.md", "expect": "seen", "fails_on": "a row without a name"}]}])
    return plan(first, second)


def test_a_second_call_on_unchanged_files_starts_no_command_in_any_state(tmp_path, bodies, monkeypatch):
    monkeypatch.setattr(check_runs, "STATES", ALL_STATES)
    repo, seen = repository(tmp_path / "whole", WHOLE), []
    for module in (run_commands, run_programs):  # each process of the run scripts starts through one of these two
        monkeypatch.setattr(module, "_start", lambda *args, real=module._start, **more: seen.append(args) or real(*args, **more))
    assert runs(repo, whole_plan(), bodies_dir=bodies)[0] == []
    rows, started = record(bodies)["records"], len(seen)
    assert started >= len(rows)
    told = {row["command"]: row["states"] for row in rows}
    assert {name: state for name, state in told["grep -c 'mark one' docs/old.md"].items() if name in ("today", "received", "weak")} == {"today": "waits for ABC-S01-01-01", "received": "passed", "weak": "passed"}
    assert all(state == "passed" for name, states in told.items() if "mark one" not in name for state in states.values()), told
    assert {row["command"]: [one["copy"] for one in row.get("evidence", {}).get("weak", ())] for row in rows}["grep -c '^## Results' docs/r.md"] == ["empty-part", "other-number", "missing-member"]
    assert "method" in next(row for row in rows if row["field"].endswith(".method"))["evidence"]["no_copy"]
    assert runs(repo, whole_plan(), bodies_dir=bodies)[0] == []
    assert len(seen) == started
    assert record(bodies)["records"] == rows


def test_no_state_sees_a_commit_of_the_state_before(tmp_path, bodies, monkeypatch):
    """The state of git is tried with a commit, and each state starts with the copies as they were made."""
    repo, seen, commits = repository(tmp_path / "whole", WHOLE), {}, []
    real, head = run_proofs.run_one, git(repo, "rev-parse", "HEAD")

    def looked(name, state):
        def run_state(run):
            copy = run.copies[repo]
            seen[name] = (git(copy, "rev-parse", "HEAD") == head, git(copy, "status", "--porcelain"), {path: (copy / path).read_bytes().decode() for path in WHOLE} == WHOLE)
            state(run)
        return run_state

    def run_one(command, *args, **more):
        commits.extend([command] if " commit " in command else [])
        return real(command, *args, **more)
    monkeypatch.setattr(run_proofs, "run_one", run_one)
    monkeypatch.setattr(check_runs, "STATES", {name: looked(name, state) for name, state in ALL_STATES.items()})
    assert runs(repo, whole_plan(), bodies_dir=bodies)[0] == []
    assert commits
    assert seen == dict.fromkeys(ALL_STATES, (True, "", True))


# ---- checks

def test_a_check_that_passes_before_the_work_is_refused(repo):
    spec = plan(task(outputs=[{"path": "docs/a.md", "action": "edit"}], criteria=[check("grep -c '^## Rows' docs/a.md", "= 1")]))
    found, _notes = runs(repo, spec)
    only(found, "wrong-today", "meets its `expect` already", "task[0].criteria[0].checks[0].command")


def test_a_check_that_fails_before_the_work_is_right(repo, bodies):
    spec = plan(task(criteria=[check("grep -c '^## Rows' docs/report.md", "= 1"), check("grep -c '^## Sums' docs/a.md", "= 1")]))
    assert runs(repo, spec, bodies_dir=bodies) == ([], [])
    data = record(bodies)
    assert data["counts"] == {"typed": 2, "ran": 2, "not_run": 0, "passed": 2}
    assert data["records"][0]["refusal"].startswith("a file is missing")
    assert data["repositories"] == {".": git(repo, "rev-parse", "HEAD").strip()}


def test_an_absent_file_that_nobody_writes_is_refused(repo):
    spec = plan(task(criteria=[check("grep -c x a.md", "= 1", folder="tools")]))
    only(runs(repo, spec)[0], "cannot-run", "No such file")
    spec = plan(task(criteria=[check("grep -c x a.md", "= 1", folder="absent")]))
    only(runs(repo, spec)[0], "cannot-run", "`absent` is not in the copy")


def test_an_invariant_that_fails_today_needs_the_claim_with_the_old_findings(repo):
    grep = "grep -rhw TODO docs"
    only(runs(repo, plan(task(criteria=[check(grep, "empty", fails_on="TODO x")])))[0], "wrong-today", "although it is an invariant")
    for value, right in (("TODO one\nTODO two\nTODO three", True), ("TODO one", False)):
        claims = [{"id": "K1", "kind": "quote", "statement": "Old marks stay.", "value": value, "source": {"path": "docs/a.md"}}]
        found, _notes = runs(repo, plan(task(claims=claims, criteria=[check(grep, "empty", fails_on="TODO x", exempt="{claim:K1}")])))
        assert [row[0] for row in found] == ([] if right else ["wrong-today"])


def test_an_invariant_over_a_file_of_the_own_task_is_not_proven(repo, bodies):
    spec = plan(task(criteria=[check("grep -c TODO docs/report.md", "= 0", fails_on="TODO x")]))
    found, notes = runs(repo, spec, bodies_dir=bodies)
    assert found == []
    assert notes[0].startswith("NOT RUN task[0].criteria[0].checks[0].command: grep -c TODO docs/report.md (not proven before the work")
    assert record(bodies)["counts"] == {"typed": 1, "ran": 0, "not_run": 1, "passed": 0}


def test_an_output_with_more_than_one_number_is_a_wrong_output(repo):
    only(runs(repo, plan(task(criteria=[check("grep -rc TODO docs", "= 4")])))[0], "wrong-output", "needs exactly one number")


def test_a_check_waits_for_the_task_that_writes_its_file(repo, bodies, ran):
    first = task(1, outputs=[{"path": "docs/new.md", "action": "create"}])
    second = task(2, criteria=[check("grep -c x docs/new.md", "= 1")])
    for spec, number in ((plan(first, second), 0), (plan(sessions=[[first], [{**second, "number": 1}]]), 1)):
        found, notes = runs(repo, spec, bodies_dir=bodies, number=number)
        assert found == []
        assert [note.partition("(")[2] for note in notes] == ["waits for ABC-S01-01-01)"]
        row = record(bodies, f"S01-0{number + 1}")["records"][0]
        assert row["states"]["today"] == row["not_run"] == "waits for ABC-S01-01-01"
    assert ran == []


def test_a_check_gets_the_file_that_a_step_of_its_task_makes(repo, bodies):
    steps = [{"number": 1, "text": "Count.", "runs": [{"command": "grep -rhc TODO docs > counts.txt"}]}]
    takes = [{"kind": "scratch", "name": "counts.txt"}]
    right = task(steps=steps, takes=takes, criteria=[check("grep -c 9 counts.txt", "= 1"), check("grep -c 2 counts.txt", "= 1", fails_on="3")])
    assert runs(repo, plan(right), bodies_dir=bodies)[0] == []
    assert [row["output"] for row in record(bodies)["records"]] == ["", "0\n", "1\n"]
    steps[0]["runs"][0]["command"] = "curl -o counts.txt https://example.invalid"
    found, notes = runs(repo, plan(right), bodies_dir=bodies)
    assert found == []
    assert sum("it needs step 1, which did not run" in note for note in notes) == 2
    assert record(bodies)["records"][1]["states"]["today"] == run_jobs.NOT_PROVEN
    steps[0]["runs"] = []  # the runner writes the file by hand
    found, notes = runs(repo, plan(right), bodies_dir=bodies)
    assert found == []
    assert len(notes) == 2


def test_same_as_items_takes_the_paths_as_the_items_write_them(repo):
    items = ["docs/a.md", "./docs/b.md"]
    for command in ("Grep pattern='TODO' path='docs' output_mode='files_with_matches'", "Glob pattern='*[ab].md' path='docs'", f"ls -d '{repo.as_posix()}/docs/a.md' docs/b.md"):
        criterion = {**check(command, "same as items", fails_on="a new file"), "items": items}
        assert runs(repo, plan(task(criteria=[criterion])))[0] == []
    found, _notes = runs(repo, plan(task(criteria=[{**criterion, "items": ["docs/a.md"]}])))
    only(found, "wrong-today", "docs/b.md")


def test_a_message_and_the_record_name_the_real_path(repo, bodies):
    found, _notes = runs(repo, plan(task(criteria=[check("pwd -W 2>/dev/null || pwd", "empty", fails_on="x")])), bodies_dir=bodies)
    only(found, "wrong-today", repo.as_posix())
    assert record(bodies)["records"][0]["output"].strip() == repo.as_posix()


def test_a_list_that_the_tool_cuts_is_refused(repo):
    write(repo, {f"many/{k}.txt": "" for k in range(101)})
    only(runs(repo, plan(task(criteria=[check("Glob pattern='*.txt' path='many'", "empty", fails_on="x")])))[0], "cut-list", "101")


# ---- claims, facts and values

@pytest.mark.parametrize(("command", "value", "wrong"), [
    ("grep -c TODO docs/b.md", 2, None), ("grep -c TODO docs/b.md", "2 marks", None), ("grep -c TODO docs/b.md", 3, "wrong-today"), ("grep -rc TODO docs/b.md docs/a.md", 3, "wrong-output"),
    ("grep -h two docs/b.md", "TODO two", None), ("grep -h two docs/b.md", "TODO six", "wrong-today"), ("cat docs/absent.md", 3, "cannot-run"), ("grep nothing docs/a.md", None, "wrong-output"),
    ("grep -c TODO docs/b.md", None, None)])
def test_a_claim_and_a_fact_hold_what_the_command_prints(repo, command, value, wrong):
    row = {"kind": "figure", "statement": "Marks.", "command": command, "counted": "marks", **({} if value is None else {"value": value})}
    found, _notes = runs(repo, plan(task(claims=[{"id": "K1", **row}])))
    assert [name for name, _message, _field in found] == ([wrong] if wrong else [])
    found, _notes = runs(repo, plan(task(), facts=[{"id": "marks", **row, "kind": "measured"}]))
    assert [name for name, _message, _field in found] == ([wrong] if wrong else [])


def test_an_absence_may_print_nothing(repo):
    claim = {"kind": "absence", "statement": "No mark.", "command": "grep -rl NOTHING docs", "counted": "4 files"}
    assert runs(repo, plan(task(claims=[claim])))[0] == []


def test_a_number_fact_with_a_file_name_is_refused(repo):
    fact = {"id": "marks", "kind": "measured", "command": "grep -c TODO docs/a.md docs/b.md | head -1", "counted": "marks"}
    only(runs(repo, plan(task(), facts=[fact]))[0], "wrong-output", "docs/a.md:1")


def test_a_check_cites_the_value_of_a_fact_and_of_a_claim_that_the_run_gives(repo, ran):
    facts = [{"id": "name", "kind": "measured", "command": "ls docs | grep {fact:sign}", "counted": "a name", "on_drift": "substitute"},
             {"id": "sign", "kind": "measured", "command": "echo b.md", "counted": "a name", "on_drift": "substitute"}]
    claims = [{"id": "K1", "kind": "figure", "statement": "Two marks.", "command": "grep -c TODO docs/b.md", "counted": "marks"}]
    spec = plan(task(claims=claims, criteria=[check("grep -c TODO docs/{fact:name}", "= {claim:K1}", fails_on="x")]), facts=facts)
    assert runs(repo, spec) == ([], [])
    assert ran == ["echo b.md", "ls docs | grep b.md", "grep -c TODO docs/b.md", "grep -c TODO docs/b.md"][:len(ran)]
    assert "grep -c TODO docs/b.md" in ran
    assert spec["sprints"][0]["sessions"][0]["tasks"][0]["claims"][0]["value"] == 2


def test_a_fact_of_another_session_runs_only_when_something_cites_it(repo, ran):
    facts = [{"id": f"S01-02.{name}", "kind": "measured", "command": f"echo {name}", "counted": "a word"} for name in ("one", "two")]
    spec = plan(sessions=[[task(steps=[{"number": 1, "text": "Take {fact:S01-02.one}."}])], [task()]], facts=facts)
    runs(repo, spec)
    assert ran == ["echo one"]


def test_the_state_of_a_dependency_is_a_note(repo):
    row = {"plan": "OtherPlan", "artifact": "docs/b.md", "needs": "two marks", "expect": ["= 9"]}
    found, notes = runs(repo, plan(task(), dependencies=[{**row, "command": "grep -c TODO docs/b.md"}]))
    assert found == []
    assert notes == ["dependencies[0].command: the dependency OtherPlan docs/b.md prints `2`, which does not meet its `expect`"]
    only(runs(repo, plan(task(), dependencies=[{**row, "command": "cat docs/absent.md"}]))[0], "cannot-run", "dependencies[0].command")


def test_a_gate_of_the_config_runs_over_the_files_of_the_session(repo, ran):
    gate = {"kind": "lint", "paths": ["**/*.md"], "command": "grep -L '^#' {path}", "expect": ["empty"]}
    spec = plan(task(outputs=[{"path": path, "action": "edit"} for path in ("docs/a.md", "docs/index.md", "tools/bench.py")]))
    found, notes = runs(repo, spec, config={"repos": [{"path": ".", "gates": [gate]}]})
    assert (found, ran) == ([], ["grep -L '^#' docs/a.md docs/index.md"])
    assert "this gate does not pass before the work" in notes[0]
    found, notes = runs(repo, plan(task()), config={"repos": [{"path": ".", "gates": [gate]}]})
    assert notes == ["NOT RUN config.repos[0].gates[0].command: grep -L '^#' {path} (no file of this session that exists today falls under it)"]


def test_a_part_that_holds_none_of_the_values_is_refused(repo):
    def spec(part, *values, path="docs/state.md"):
        return plan(task(steps=[{"number": 1, "text": "Go on.", "reads": [{"path": path, "part": part, "for": "The state", "only_if": list(values)}]}]))
    only(runs(repo, spec("## Status", "closed", "done"))[0], "wrong-today", "task[0].steps[0].reads[0].only_if", "open")
    for right in (spec("## Status", "open"), spec("## Next", "closed"), spec("## Status", "closed", path="docs/report.md"), spec("## Absent", "closed")):
        assert runs(repo, right)[0] == []


def test_the_test_of_a_repair_has_to_fail_today(repo):
    def spec(name):
        change = {"kind": "repair", "new": "count", "defect": "The last row is lost.", "cases": [{"kind": "fails", "given": "x", "test": f"tests/test_a.py::{name}"}]}
        return plan(task(changes=[change]))
    only(runs(repo, spec("test_a"))[0], "wrong-today", "task[0].changes[0].cases[0].test", "does not show the defect")
    assert runs(repo, spec("test_bad")) == ([], [])
    assert runs(repo, spec("test_later")) == ([], [])


# ---- the runs of the steps

def test_a_step_that_copies_into_a_folder_that_nobody_creates_is_refused(repo):
    def spec(*commands, **more):
        return plan(task(outputs=[{"path": "out/new/a.md", "action": "create"}], steps=[{"number": 1, "text": "Copy.", "runs": [{"command": text} for text in commands]}], **more))
    only(runs(repo, spec("cp docs/a.md out/new/a.md"))[0], "cannot-run", "task[0].steps[0].runs[0].command", "No such file")
    assert runs(repo, spec("mkdir -p out/new", "cp docs/a.md out/new/a.md"))[0] == []
    other = spec("cp docs/a.md out/new/a.md")  # the runner writes a second file into the folder
    other["sprints"][0]["sessions"][0]["tasks"][0]["outputs"].append({"path": "out/new/by-hand.md", "action": "create"})
    found, notes = runs(repo, other)
    assert found == []
    assert "not proven before the work" in notes[0]


def test_the_runs_of_a_task_stand_in_one_copy_and_those_of_the_next_one_do_not(repo, bodies):
    first = task(1, takes=[{"kind": "scratch", "name": "one.txt"}], steps=[{"number": 1, "text": "Go.", "runs": [{"command": "echo 1 > one.txt"}]},
                                                                         {"number": 2, "text": "Go on.", "runs": [{"command": "cat one.txt"}]}])
    second = task(2, steps=[{"number": 1, "text": "Look.", "runs": [{"command": "ls | cat"}]}])
    assert runs(repo, plan(first, second), bodies_dir=bodies)[0] == []
    rows = record(bodies)["records"]
    assert rows[1]["output"] == "1\n"
    assert "one.txt" not in rows[2]["output"]
    assert rows[2]["tree"] != rows[1]["tree"]


# ---- flags and writes

def test_a_paid_step_with_an_unknown_flag_is_refused_and_does_not_run(repo, ran):
    steps = [{"number": 1, "text": "Measure.", "runs": [{"command": "python tools/bench.py --rows 5", "minutes": 3}]}]
    effects = [{"step": 1, "kind": "paid", "target": "the model"}]
    found, notes = runs(repo, plan(task(steps=steps, effects=effects)))
    only(found, "wrong-flag", "--rows", "--row")
    assert ran == []
    assert notes[0].startswith("NOT RUN task[0].steps[0].runs[0].command: python tools/bench.py --rows 5 (step 1 has an effect")


def test_a_wrong_flag_gives_one_finding_and_a_new_one_of_the_own_task_none(repo):
    wrong = check("python tools/bench.py --rows 5", "exit 0", fails_on="x")
    only(runs(repo, plan(task(criteria=[wrong])))[0], "wrong-flag", "--rows")
    change = {"kind": "add", "new": "--rows <n>", "home": ["bench.py"], "step": 1}
    spec = plan(task(outputs=[{"path": "tools/bench.py", "action": "edit"}], changes=[change], criteria=[check("python tools/bench.py --rows 5", "exit 0")]))
    assert runs(repo, spec)[0] == []


def test_a_command_that_writes_a_file_that_nobody_declared_is_refused(repo, bodies):
    def spec(*outputs):
        return plan(task(outputs=[{"path": path, "action": "edit"} for path in ("docs/a.md", *outputs)], criteria=[check("python tools/gen_index.py", "exit 0", fails_on="x")]))
    for _again in range(2):  # the second time from the run record
        only(runs(repo, spec(), bodies_dir=bodies)[0], "undeclared-write", "docs/index.md")
    assert runs(repo, spec("docs/index.md"), bodies_dir=bodies)[0] == []
    assert runs(repo, spec("docs/"))[0] == []


def test_a_cache_of_a_test_runner_and_an_ignored_file_are_no_write(repo):
    checks = [check("python -m pytest -q tests/test_a.py::test_a", "exit 0", fails_on="x"), check("echo x > run.log", "exit 0", fails_on="x")]
    assert runs(repo, plan(task(criteria=checks)))[0] == []


def test_a_command_meets_no_file_of_the_one_before(repo):
    checks = [check("echo 1 > docs/b.md && git add -A && git commit -qm x", "exit 0", fails_on="x"), check("cat docs/b.md; git status --porcelain", "has \"two\"", "not \"M\"", fails_on="x")]
    only(runs(repo, plan(task(criteria=checks)))[0], "undeclared-write", "docs/b.md")


# ---- the run record

def test_a_changed_word_runs_no_command_again_and_a_changed_file_does(repo, bodies, ran):
    def spec(text="Write the report.", expect="= 9"):
        return plan(task(steps=[{"number": 1, "text": text, "runs": [{"command": "ls docs"}]}], criteria=[check("grep -c TODO docs/b.md", expect)]),
                    facts=[{"id": "marks", "kind": "measured", "command": "grep -rhc TODO docs/a.md", "counted": "marks"}])
    assert runs(repo, spec(), bodies_dir=bodies)[0] == []
    assert len(ran) == 3
    first = record(bodies)
    assert runs(repo, spec("Write another report."), bodies_dir=bodies)[0] == []
    assert len(ran) == 3
    assert record(bodies) == first
    only(runs(repo, spec(expect="= 2"), bodies_dir=bodies)[0], "wrong-today", "meets its `expect` already")
    assert len(ran) == 3
    write(repo, {"docs/a.md": "TODO\n", "docs/b.md": "TODO\n"})
    assert runs(repo, spec(expect="= 2"), bodies_dir=bodies)[0] == []
    assert len(ran) == 6
    assert record(bodies)["records"][2]["output"] == "1\n"


def test_a_cut_output_is_not_judged_again_from_its_rest(repo, bodies, ran):
    def spec(expect):
        return plan(task(criteria=[check("seq 1 30000", expect, fails_on="x")]))
    assert runs(repo, spec('has "29999"'), bodies_dir=bodies)[0] == []
    assert runs(repo, spec('has "29999"'), bodies_dir=bodies)[0] == []
    assert len(ran) == 1
    only(runs(repo, spec('not "29999"'), bodies_dir=bodies)[0], "wrong-today")
    only(runs(repo, spec('not "29999"'), bodies_dir=bodies)[0], "wrong-today")
    assert len(ran) == 2


def test_a_call_whose_time_is_over_goes_on_with_the_next_call(repo, bodies, ran, monkeypatch):
    spec = plan(task(criteria=[check("grep -c x docs/a.md", "= 1"), check("grep -c y docs/a.md", "= 1", minutes=3)]))
    monkeypatch.setattr(run_jobs, "CALL_SECONDS", 200)
    only(runs(repo, spec, bodies_dir=bodies)[0], "not-finished", "before 1 of 2 commands ran", "checks[0].command")
    assert ran == ["grep -c x docs/a.md"]
    assert record(bodies)["counts"] == {"typed": 2, "ran": 1, "not_run": 0, "passed": 1}
    monkeypatch.setattr(run_jobs, "CALL_SECONDS", 540)
    assert runs(repo, spec, bodies_dir=bodies)[0] == []
    assert ran == ["grep -c x docs/a.md", "grep -c y docs/a.md"]


def no_start(*_args, **_more):
    raise AssertionError("a command started")


def test_the_time_of_a_call_has_to_cover_the_commands_in_front(repo, monkeypatch):
    """A command that ran counts with its duration, and any other one with its limit."""
    from run_proofs import _Ground, _Input
    from run_trees import _Block
    run = planned_session(repo, check("grep -c x docs/a.md", "= 1", minutes=4), check("grep -c y docs/a.md", "= 1", minutes=4), check("grep -c z docs/a.md", "= 1"))
    first, second, third = run.jobs
    monkeypatch.setattr(run_proofs, "run_one", no_start)
    monkeypatch.setattr(run_trees, "run_one", no_start)
    assert not run.covered(second, (first,))  # two limits of 480 s
    first.record = {"seconds": 5.0}
    assert run.covered(second, (first,))
    assert not run.covered(second, (first,) * 20)
    first.record = {"seconds": 500.0}
    third.chain = (first,)
    block = object.__new__(_Block)
    block.__dict__.update(run=run, tree=type("Tree", (), {"digest": lambda _self: "d"})(), left=[], laid=None, closing={})
    assert block.row(third, third.chain) is None
    assert block.left == [third]
    ground = _Ground(third, None, spec=run.spec, config={}, notes=[], run=run)
    assert ground.result(third.text, _Input()) is None
    assert ground.is_over
    assert "Only `--long` helps" in run.again([third])
    assert "Call the script again" in run.again([first])


def test_a_chain_that_never_fits_asks_for_long_and_starts_nothing(repo, bodies, ran):
    spec = plan(task(outputs=[{"path": "docs/new.md", "action": "create", "adds_bytes": 9}], steps=[{"number": 1, "text": "Make it.", "runs": [{"command": "printf 'x\\n' > docs/made.md"}]}],
                     takes=[{"kind": "scratch", "name": "docs/made.md"}], criteria=[check("grep -c x docs/made.md", "= 1", fails_on="a copy without `x`")]))
    assert runs(repo, spec, bodies_dir=bodies)[0] == []
    path = bodies / "ABC-S01-01-Runs.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    step, last = data["records"]
    assert (step["field"], last["states"]["today"]) == ("task[0].steps[0].runs[0].command", "passed")
    step["seconds"], data["records"] = 500.0, [step]
    path.write_text(json.dumps(data), encoding="utf-8")
    ran.clear()
    only(runs(repo, spec, bodies_dir=bodies)[0], "not-finished", "before 1 of 2 commands ran", "Only `--long` helps", "620 s")
    assert ran == []


def test_a_limit_that_never_fits_behind_the_start_of_the_call_names_the_ways_out(repo, monkeypatch):
    clock = SimpleNamespace(now=1000.0, monotonic=lambda: clock.now)
    monkeypatch.setattr(run_jobs, "time", clock)
    rows = check("grep -c x docs/a.md", "= 1"), check("grep -c y docs/a.md", "= 1", minutes=4)
    run = planned_session(repo, *rows)
    clock.now += 100  # the copies of other sessions, and no command ran
    assert not run.covered(run.jobs[1])
    told = run.again(run.jobs[1:])
    assert all(part in told for part in ("`--session S01-01`", "`--long`", "480 s", "100 s")), told
    assert "Call the script again" not in told
    run, other = planned_session(repo, *rows), planned_session(repo, *rows)
    clock.now += 5
    assert run.covered(run.jobs[0])
    clock.now += 95  # a command of this call took the time, and the next call does not run it again
    assert not other.covered(other.jobs[1])
    assert "Call the script again" in other.again(other.jobs[1:])


def test_the_help_text_of_a_script_needs_time_too(repo, monkeypatch):
    asked = []

    def arguments(_command, *, allow=None, notes=None, **_more):
        asked.append(allow())
        if not asked[-1]:
            notes.append("no time for the help text")
        return []
    monkeypatch.setattr(run_today, "arguments", arguments)
    run = planned_session(repo, check("python tools/bench.py --row 1", "exit 0"))
    run_today._flags(run)
    assert (asked, run.jobs[0].states["flags"], run.findings) == ([True], "passed", [])
    run.began -= 1000
    run_today._flags(run)
    assert (asked, run.jobs[0].states["flags"]) == ([True, False], "not finished")
    only([(row["check"], row["message"], row["field"]) for row in run.findings], "not-finished", "help text", "Call the script again")

    def stopped(*_args, **_more):
        raise run_programs.CallOver
    monkeypatch.setattr(run_today, "arguments", stopped)
    run = planned_session(repo, check("python tools/bench.py --row 1", "exit 0"))
    run_today._flags(run)
    assert (run.jobs[0].states["flags"], [row["check"] for row in run.findings]) == ("not finished", ["not-finished"])


def test_a_script_of_a_step_with_an_effect_never_starts_for_its_help_text(tmp_path):
    repo = repository(tmp_path / "project", {"tools/deploy.py": "import argparse\nopen('made.txt', 'a').write('x')\nparser = argparse.ArgumentParser()\nparser.add_argument('--row')\nparser.parse_args()\n"})
    started, real = [], run_programs.run_one

    def run_one(command, *args, **more):
        started.append(command)
        return real(command, *args, **more)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(run_programs, "run_one", run_one)
        row = task(steps=[{"text": "Deploy.", "runs": [{"command": "python tools/deploy.py --rows 5"}]}], effects=[{"step": 1, "kind": "run once", "target": "the page", "undo": "none"}],
                   criteria=[check("python tools/deploy.py --rows 5", "exit 0")])  # a check with the same text
        found, notes = runs(repo, plan(row))
    assert [(name, field) for name, _told, field in found if name == "wrong-flag"] == [("wrong-flag", f"task[0].{place}.command") for place in ("steps[0].runs[0]", "criteria[0].checks[0]")]
    assert any("step 1 has an effect" in note for note in notes)
    assert not [command for command in started if "deploy.py" in command]


def test_all_sessions_of_a_call_share_one_clock(built, capsys, bodies, monkeypatch):
    spec, seen = plan(sessions=[[task()], [task()], [task()]]), []
    calls = [(f"S01-0{k}", session, bodies, None) for k, session in enumerate(spec["sprints"][0]["sessions"], 1)]

    def run_session(_spec, session, *, began, **_more):
        seen.append((session["number"], began))
        monkeypatch.setattr(run_jobs, "CALL_SECONDS", 30)  # as if the first session took the rest
        return []
    monkeypatch.setattr(check_runs, "_of_lint", lambda *_args: (spec, calls))
    monkeypatch.setattr(check_runs, "run_session", run_session)
    args = ("--at", "lint", "--spec", "s.json", "--bodies-dir", bodies)
    code, told = built.call(capsys, *args)
    assert (code, [number for number, _began in seen]) == (1, [1])
    assert [line.split(":")[1].split()[:2] for line in told if line.startswith("LINT:")] == [["not-finished", "S01-02"], ["not-finished", "S01-03"]]
    assert sum(line.startswith("runs session=") for line in told) == 3
    seen.clear()
    assert built.call(capsys, *args, "--long")[0] == 0
    assert [number for number, _began in seen] == [1, 2, 3]
    assert len({began for _number, began in seen}) == 1


# ---- a task that is not pending

def recovery(repo, *statuses):
    rows = "".join(f"| {k} | Rows | Sonnet | {status} | - |\n" for k, status in enumerate(statuses, 1))
    write(repo, {"planwise/Plans/RowLedger/Sprint-01-Rows/Session-01-Part1/ABC-S01-01-Recovery.md":
                 f"## Step Completion Status\n\n| Step | Task | Agent | Status | Completed |\n|---|---|---|---|---|\n{rows}"})
    return {"_plans_dir": repo / "planwise/Plans"}


def test_the_checks_of_a_finished_task_have_to_hold(repo, monkeypatch):
    monkeypatch.setattr(check_runs, "STATES", ALL_STATES)
    config = recovery(repo, "COMPLETE", "COMPLETE", "IN_PROGRESS", "PENDING")
    holds, fails = check("grep -c TODO docs/b.md", "= 2"), check("grep -c gone docs/b.md", "= 1")
    rows = [holds, fails, fails, holds]
    spec = plan(*(task(k, outputs=[{"path": f"docs/r{k}.md", "action": "create", "adds_bytes": 9}], criteria=[json.loads(json.dumps(row))]) for k, row in enumerate(rows, 1)))
    found, notes = runs(repo, spec, config=config)
    assert [(name, field) for name, _message, field in found] == [("wrong-today", "task[1].criteria[0].checks[0].command"), ("wrong-today", "task[3].criteria[0].checks[0].command")]
    assert "its task is finished" in found[0][1]
    assert "before the work" in found[1][1]
    assert any("task[2].criteria[0].checks[0].command" in note and "has begun" in note for note in notes)


def test_a_cut_output_gets_a_new_run_when_its_task_is_finished(repo, bodies, ran):
    write(repo, {"docs/big.md": "".join(f"row {k}\n" for k in range(9000))})
    spec = plan(task(criteria=[check("grep -n row docs/big.md", 'not "row 8999"')]))
    assert runs(repo, spec, bodies_dir=bodies, config=recovery(repo, "PENDING"))[0] == []
    assert record(bodies)["records"][0]["cut"]
    for _again in range(2):
        only(runs(repo, spec, bodies_dir=bodies, config=recovery(repo, "COMPLETE"))[0], "wrong-today", "its task is finished")
    assert len(ran) == 2


def test_a_task_that_is_dispatched_owes_its_failure_whatever_its_status(built, capsys):
    built.build(plan(task(criteria=[check("grep -c TODO docs/b.md", "= 2")])))
    recovery(built.repo, "IN_PROGRESS")
    code, told = built.call(capsys, "--at", "dispatch", "--task", "ABC-S01-01-01")
    assert code == 1
    assert any("it meets its `expect` already" in line for line in told)


def test_two_folders_of_one_number_give_exit_2_and_one_line(built, capsys):
    built.build(plan(task(criteria=[check("grep -c TODO docs/b.md", "= 3")])))
    copy = (built.folder / "ABC-S01-01-Fields.json").read_bytes()
    write(built.folder.parent / "Session-01-Other", {"ABC-S01-01-Fields.json": copy})
    for args in (("--at", "start", "--session", "S01-01"), ("--at", "dispatch", "--task", "ABC-S01-01-01")):
        code, told = built.call(capsys, *args)
        assert code == 2
        assert [line.startswith("check_runs: ") and "Session-01-Other" in line for line in told] == [True], told


def test_a_command_that_reaches_its_limit_is_stored_and_runs_again_only_with_more_time(repo, bodies, ran, monkeypatch):
    import run_programs
    monkeypatch.setattr(run_programs, "SHORTEST", 1)
    limits = {"short": 1.0}
    monkeypatch.setattr(run_jobs, "_limit", lambda minutes, long=False: 30.0 if long else limits["short"])
    monkeypatch.setattr(run_programs, "_limit", lambda minutes, long=False: 30.0 if long else limits["short"])
    spec = plan(task(criteria=[check("sleep 3", "exit 0", fails_on="x")]))
    for _again in range(2):
        only(runs(repo, spec, bodies_dir=bodies)[0], "cannot-run", "it did not end within 1 seconds", "--long")
    assert ran == ["sleep 3"]
    assert record(bodies)["records"][0]["states"]["today"] == "over 1 s"
    assert runs(repo, spec, bodies_dir=bodies, long=True)[0] == []
    assert len(ran) == 2


def test_the_duration_fills_minutes_and_leaves_a_typed_value(repo):
    spec = plan(task(criteria=[check("grep -c x docs/a.md", "= 1"), check("grep -c y docs/a.md", "= 1", minutes=4)]))
    runs(repo, spec)
    criteria = spec["sprints"][0]["sessions"][0]["tasks"][0]["criteria"]
    assert [row["checks"][0]["minutes"] for row in criteria] == [1, 4]


def test_a_change_of_the_real_status_stops_it_and_stores_nothing(repo, bodies, monkeypatch):
    real = run_jobs.run_one

    def run_one(*args, **more):
        write(repo, {"from-outside.md": "x\n"})
        return real(*args, **more)
    monkeypatch.setattr(run_jobs, "run_one", run_one)
    spec = plan(task(criteria=[check("grep -c x docs/a.md", "= 1")]))
    with pytest.raises(RealChange, match="from-outside.md") as caught:
        run_session(spec, spec["sprints"][0]["sessions"][0], root=repo, config={}, bodies_dir=bodies)
    assert caught.value.paths == [(repo / "from-outside.md").as_posix()]
    assert list(bodies.iterdir()) == []
    assert scratch_folders() == []


def test_a_session_of_version_1_runs_nothing(repo, ran, bodies):
    spec = {**plan(task(criteria=[check("grep -c x docs/a.md", "= 1")])), "spec_version": 1}
    assert runs(repo, spec, bodies_dir=bodies) == ([], [])
    assert ran == []
    assert list(bodies.iterdir()) == []


# ---- commands that do not run, and values of a wrong form

def test_a_command_that_does_not_run_needs_its_form_and_its_minutes(repo, ran):
    found, notes = runs(repo, plan(task(criteria=[check('claude -p "grade x', "exit 0"), check("npm run build", "exit 0")])))
    assert ran == []
    assert len(notes) == 2
    assert {row[0] for row in found} == {"cannot-run"}
    assert any(row[2].endswith("checks[0].minutes") for row in found)


@pytest.mark.parametrize("wrong", [None, 3, [], {}, "", "x\0y", ["a"]])
def test_no_value_of_a_wrong_form_ends_in_a_traceback(repo, wrong):
    keys = ("command", "expect", "fails_on", "folder", "shell", "minutes", "exempt", "reads", "kind")
    criteria = [{"text": "t", "items": wrong, "checks": [{"command": f"echo {k}", "expect": ["= 1"], "fails_on": "x", key: wrong}, wrong]} for k, key in enumerate(keys)]
    spec = plan(task(criteria=criteria, steps=[{"runs": [{"command": "echo 1", "expect": wrong}], "reads": wrong}], claims=[{"command": "echo 1", "value": wrong}], changes=wrong),
                facts=[{"id": wrong, "kind": "measured", "command": "echo 2"}], dependencies=[{"command": "echo 3", "expect": wrong}])
    found = run_session(spec, spec["sprints"][0]["sessions"][0], root=repo, config={"repos": [{"path": wrong, "gates": wrong}]})
    assert all(isinstance(row["message"], str) for row in found)


def test_the_script_offers_each_call_and_answers_for_help():
    for name in check_runs.__all__:
        assert hasattr(check_runs, name), name
    assert list(ALL_STATES) == ["today", "flags", "after", "proof", "variants", "rows", "received", "weak", "writes"]
    assert sys.dont_write_bytecode
    assert os.path.isfile(Path(check_runs.__file__))


# ---- the run at the start and at the dispatch

CONFIG = "project:\n  name: RowLedger\n  plans_dir: Plans\n"


def claim(word, value, command="grep -c TODO docs/b.md", name="K1", **more):
    return {"id": name, "kind": "figure", "statement": "Marks.", "counted": "marks", "command": command, **({"on_drift": f"{word} because it can move"} if word else {}), "value": value, **more}


class Built:
    """A small project with a built plan: its fields copies, its config and the calls of the command."""

    def __init__(self, repo):
        self.repo, self.config = repo, repo / "planwise/config.yaml"
        write(repo, {"planwise/config.yaml": CONFIG})

    def build(self, spec, name="RowLedger", lint=False):
        pf.derive(spec, self.repo, config={})
        for number, session in enumerate(spec["sprints"][0]["sessions"], 1):
            self.folder = self.repo / f"planwise/Plans/{name}/Sprint-01-Rows/Session-{number:02d}-Part{number}"
            write(self.folder, {f"ABC-S01-{number:02d}-Fields.json": pf.session_copy(spec, session, root=self.repo)})
            if lint:
                run_session(spec, session, root=self.repo, config={}, bodies_dir=self.folder)
        return self

    def call(self, capsys, *args):
        """(the exit code, the lines of the output and of the errors) of a call of the command."""
        before = reading(self.repo)[0]
        code = check_runs.main([*map(str, args), "--config", str(self.config)])
        assert reading(self.repo)[0] == before
        assert scratch_folders() == []
        told = capsys.readouterr()
        return code, [*told.out.splitlines(), *told.err.splitlines()]


@pytest.fixture
def built(repo):
    return Built(repo)


def census(lines):
    found = [_CENSUS_LINE_RE.match(line) for line in lines if "CENSUS" in line]
    assert all(found), lines
    assert all(line.startswith("CENSUS ") for line in lines if "CENSUS" in line)
    return {match[2]: match[3].strip() for match in found}


@pytest.mark.parametrize(("word", "value", "start", "dispatch"), [
    ("substitute", 2, (0, {"K1": "2"}), (0, {})), ("substitute", 5, (0, {"K1": "2"}), (0, {"K1": "2"})),
    ("halt", 2, (0, {"K1": "2"}), (0, {})), ("halt", 5, (1, {}), (1, {})),
    ("pinned", 2, (0, {"K1": "2"}), (0, {})), ("pinned", 5, (0, {"K1": "5"}), (0, {})), (None, 5, (1, {}), (1, {}))])
def test_a_moved_value_does_what_its_word_says(built, capsys, word, value, start, dispatch):
    built.build(plan(task(claims=[claim(word, value)])))
    for args, (wanted, lines) in ((("--at", "start", "--session", "S01-01"), start), (("--at", "dispatch", "--task", "ABC-S01-01-01"), dispatch)):
        code, told = built.call(capsys, *args)
        assert (code, census(told)) == (wanted, lines), told
        if wanted:
            finding = next(line for line in told if line.startswith("LINT: wrong-today"))
            assert "5" in finding
            assert "`2`" in finding


def test_a_moved_list_stands_on_one_line_and_the_checks_get_the_new_value(built, capsys):
    fact = {"id": "names", "kind": "measured", "command": "grep -rl TODO docs | sort", "counted": "files", "on_drift": "substitute because it moves", "value": ["docs/a.md"]}
    built.build(plan(task(claims=[claim("substitute", 9)], criteria=[check("cat docs/b.md | grep -c TODO", "= {claim:K1}", fails_on="x")],
                          steps=[{"number": 1, "text": "Take {fact:names}."}]), facts=[fact]))
    code, told = built.call(capsys, "--at", "start", "--session", "S01-01")
    assert code == 0, told
    assert census(told) == {"names": "docs/a.md docs/b.md", "K1": "2"}


def test_a_halt_value_that_the_start_stored_still_stops_the_dispatch(built, capsys, ran):
    built.build(plan(task(claims=[claim("halt", 5)])))
    assert built.call(capsys, "--at", "start", "--session", "S01-01")[0] == 1
    assert record(built.folder)["records"][0]["output"] == "2\n"
    for _again in range(2):
        code, told = built.call(capsys, "--at", "dispatch", "--task", "ABC-S01-01-01")
        assert code == 1
        assert not census(told)
    assert len(ran) == 1


def test_a_dispatch_runs_the_checks_that_waited_and_only_these(built, capsys, ran):
    first = task(1, outputs=[{"path": "docs/new.md", "action": "create"}])
    second = task(2, criteria=[check("grep -c x docs/new.md", "= 1"), check("grep -c y docs/a.md", "= 1")])
    built.build(plan(first, second), lint=True)
    assert ran == ["grep -c y docs/a.md"]
    write(built.repo, {"docs/new.md": "rows\n"})
    code, told = built.call(capsys, "--at", "dispatch", "--task", "ABC-S01-01-02")
    assert (code, told[-1]) == (0, "runs session=S01-01 typed=2 ran=2 not_run=0 passed=2")
    assert ran == ["grep -c y docs/a.md", "grep -c x docs/new.md"]


def test_a_dispatch_reads_the_parts_of_its_own_task_only(built, capsys):
    steps = [{"number": 1, "text": "Go on.", "reads": [{"path": "docs/state.md", "part": "## Status", "for": "The state", "only_if": ["closed"]}]}]
    built.build(plan(task(1), task(2, steps=steps)))
    assert built.call(capsys, "--at", "dispatch", "--task", "ABC-S01-01-01")[0] == 0
    assert built.call(capsys, "--at", "dispatch", "--task", "ABC-S01-01-02")[0] == 1


def test_a_work_check_that_passes_at_the_dispatch_stops_the_task_each_time(built, capsys):
    first = task(1, outputs=[{"path": "docs/new.md", "action": "create"}])
    built.build(plan(first, task(2, criteria=[check("grep -c x docs/new.md", "= 1")])), lint=True)
    write(built.repo, {"docs/new.md": "x\n"})
    for _again in range(2):
        code, told = built.call(capsys, "--at", "dispatch", "--task", "ABC-S01-01-02")
        assert code == 1
        assert any(line.startswith("LINT: wrong-today S01-01 task[1].criteria[0].checks[0].command: it meets its `expect` already") for line in told), told


def test_the_start_names_the_commits_that_touched_a_write_target(built, capsys):
    built.build(plan(task(outputs=[{"path": "docs/a.md", "action": "edit"}], claims=[claim("pinned", 2)])), lint=True)
    write(built.repo, {"docs/b.md": "TODO\n"})
    git(built.repo, "commit", "--quiet", "-am", "elsewhere")
    write(built.repo, {"docs/a.md": "TODO\n"})
    git(built.repo, "commit", "--quiet", "-am", "touch the target")
    for _again in range(2):  # the record keeps the commit of the build
        code, told = built.call(capsys, "--at", "start", "--session", "S01-01")
        assert code == 0, told
        line = next(line for line in told if "since the build" in line)
        assert line.startswith("NOTE: ")
        assert "touch the target" in line
        assert "elsewhere" not in line
    assert any(line.startswith("NOTE: pinned task[0].claims[0].command: grep -c TODO docs/b.md") for line in told)


def test_a_later_run_keeps_what_the_record_holds_beside_its_own_keys(built, capsys):
    built.build(plan(task(claims=[claim("substitute", 2)], criteria=[check("grep -c y docs/a.md", "= 1")])), lint=True)
    path = built.folder / "ABC-S01-01-Runs.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["refusals"], data["records"][1]["evidence"] = ["one"], ["two"]
    path.write_text(json.dumps(data), encoding="utf-8")
    assert built.call(capsys, "--at", "start", "--session", "S01-01")[0] == 0
    after = record(built.folder)
    assert (after["refusals"], after["records"][1]["evidence"]) == (["one"], ["two"])
    assert after["records"][1]["states"].keys() == data["records"][1]["states"].keys()


def test_a_session_without_a_fields_copy_runs_nothing(built, capsys):
    write(built.repo, {"planwise/Plans/Old/Sprint-01-A/Session-01-B/OLD-S01-01-Recovery.md": "# R\n"})
    for args in (("--at", "start", "--session", "S01-01"), ("--at", "dispatch", "--task", "OLD-S01-01-01"), ("--at", "start", "--session", "S01-01", "--plan", built.repo / "planwise/Plans/Old")):
        code, told = built.call(capsys, *args)
        assert code == 0
        assert any("S01-01 has no fields copy" in line for line in told)
        assert told[-1] == "runs session=S01-01 typed=0 ran=0 not_run=0 passed=0"


def test_two_plans_that_fit_one_task_id_need_the_plan(built, capsys):
    for name in ("RowLedger", "OtherLedger"):
        built.build(plan(task()), name)
    write(built.repo, {"planwise/Plans/RowLedger/Outputs/Sprint-01-Rows/Session-01-Part1/ABC-S01-01-Fields.json": "{}"})
    code, told = built.call(capsys, "--at", "dispatch", "--task", "ABC-S01-01-01")
    assert code == 2
    assert all(any(name in line for line in told) for name in ("RowLedger", "OtherLedger", "--plan"))
    assert built.call(capsys, "--at", "dispatch", "--task", "ABC-S01-01-01", "--plan", built.repo / "planwise/Plans/OtherLedger")[0] == 0


@pytest.mark.parametrize("fault", ["copy", "shape", "config", "absent", "task", "record"])
def test_a_broken_file_is_named_and_gives_exit_2(built, capsys, fault):
    built.build(plan(task(claims=[claim("halt", 2)])))
    copy, args = built.folder / "ABC-S01-01-Fields.json", ["--at", "dispatch", "--task", "ABC-S01-01-01"]
    if fault == "copy":
        copy.write_text("{", encoding="utf-8")
    elif fault == "shape":
        copy.write_text('{"plan": [], "sprint": 3, "session": {"number": 1, "tasks": [4]}}', encoding="utf-8")
    elif fault == "config":
        built.config.write_text("project: [\n", encoding="utf-8")
    elif fault == "absent":
        args[3] = "ABC-S07-01-01"
    elif fault == "task":
        args[3] = "ABC-S01-01-09"
    else:
        (built.folder / "ABC-S01-01-Runs.json").write_text("{", encoding="utf-8")  # it is made again
    code, told = built.call(capsys, *args)
    assert code == (0 if fault == "record" else 2), told
    assert not any("Traceback" in line for line in told)
    assert fault == "record" or any(line.startswith("check_runs: ") for line in told)


def test_the_lint_reads_the_spec_and_the_bodies_folder(built, capsys, tmp_path, bodies):
    spec = {**plan(task(1)), "spec_version": 2}
    own = spec["sprints"][0]["sessions"][0]["tasks"][0]
    shared, fields = {**own}, {"number": 1, "steps": own["steps"], "criteria": [check("grep -c TODO docs/b.md", "= 2")], "outputs": [{"path": "docs/report.md", "adds_bytes": 100}]}
    for key in ("steps", "criteria"):
        shared.pop(key)
    shared["outputs"] = [{"path": "docs/report.md", "action": "create"}]
    spec["sprints"][0]["sessions"][0]["tasks"] = [shared]
    write(bodies, {"ABC-fields-S01-01.json": json.dumps({"tasks": [fields]})})
    write(tmp_path, {"spec.json": json.dumps(spec)})
    args = ("--at", "lint", "--session", "S01-01", "--spec", tmp_path / "spec.json", "--bodies-dir", bodies)
    code, told = built.call(capsys, *args)
    assert code == 1
    assert any(line.startswith("LINT: wrong-today S01-01 task[0].criteria[0].checks[0].command: ") for line in told), told
    assert told[-1].startswith("runs session=S01-01 typed=1 ran=1 not_run=0 passed=0")
    write(tmp_path, {"spec.json": "{"})
    assert built.call(capsys, *args)[0] == 2


def started(built, *args, tmp):
    """The command as a process in the small project."""
    env = {**os.environ, "TEMP": str(tmp), "TMP": str(tmp), "TMPDIR": str(tmp), "PYTHONIOENCODING": "utf-8"}
    return subprocess.Popen([sys.executable, "-B", check_runs.__file__, *map(str, args), "--config", str(built.config)], cwd=built.repo, env=env, text=True,
                            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8")


def test_a_changed_line_of_the_real_status_gives_exit_2_and_stores_nothing(built, capsys, monkeypatch):
    built.build(plan(task(claims=[claim("halt", 2)])))
    real = run_jobs.run_one

    def run_one(*args, **more):
        write(built.repo, {"from-outside.md": "x\n"})
        return real(*args, **more)
    monkeypatch.setattr(run_jobs, "run_one", run_one)
    code, told = built.call(capsys, "--at", "start", "--session", "S01-01")
    assert code == 2
    assert any("from-outside.md" in line for line in told)
    assert record(built.folder) is None


def test_a_kill_of_the_command_leaves_the_old_record(built, tmp_path):
    built.build(plan(task(claims=[claim("halt", 2, command="echo 2 > run.log; sleep 8; cat run.log")])), lint=True)
    path = built.folder / "ABC-S01-01-Runs.json"
    write(built.repo, {"docs/b.md": "TODO two\n"})
    old, before = path.read_bytes(), reading(built.repo)
    (tmp_path / "temp").mkdir()
    process = started(built, "--at", "start", "--session", "S01-01", tmp=tmp_path / "temp")
    try:
        end = time.monotonic() + 40
        while time.monotonic() < end and process.poll() is None and not list((tmp_path / "temp").rglob("run.log")):
            time.sleep(0.1)
        assert process.poll() is None
        process.kill()
    finally:
        process.communicate(timeout=30)
    assert path.read_bytes() == old
    assert reading(built.repo) == before


def test_the_command_runs_as_a_process_in_a_small_project(built, tmp_path):
    built.build(plan(task(claims=[claim("substitute", 5)])))
    (tmp_path / "temp").mkdir()
    process = started(built, "--at", "start", "--session", "S01-01", tmp=tmp_path / "temp")
    told = process.communicate(timeout=60)[0].splitlines()
    assert process.returncode == 0, told
    assert told[-2:] == ["CENSUS K1 = 2", "runs session=S01-01 typed=1 ran=1 not_run=0 passed=1"]
    assert list((tmp_path / "temp").iterdir()) == []
