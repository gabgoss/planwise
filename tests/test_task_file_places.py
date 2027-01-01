"""Tests for the place of a plan on the disk: no name above a plan, no spelling of a path and no fixture in it changes the answer of a command."""

import importlib
import inspect
import os
import shutil
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

from test_plan_fields_command import Fields
from test_task_file_doubles import _further, set_base
from test_task_file_names import CAPS, first_file

PLACES = ["sprint above", "worktree", "letter case", "relative", "from the session", "fixture", "plan named sprint"]


def in_place(folder, capsys, place):
    """The plan with its answers, in a place that a search by folder names reads wrong."""
    folder = folder / {"sprint above": "Sprint-42-fixes", "worktree": ".claude/worktrees/Sprint-42-fixes"}.get(place, "plain")
    folder.mkdir(parents=True)
    plan = Fields(folder, capsys)
    if place == "plan named sprint":
        plan.out = plan.out.with_name("Sprint-07-Ledger")
        plan.spec["plan_name"] = plan.out.name
    plan.config_path.write_text(plan.config_path.read_text(encoding="utf-8") + f"context:\n  token_saver: true\n{CAPS}", encoding="utf-8")
    for session in plan.spec["sprints"][0]["sessions"]:
        session.update(mode="DELEGATED", mode_reason="The user wants runners")
    plan.answer_all()
    plan.fill()
    plan.run("build")
    set_base(first_file(plan))
    if place == "fixture":  # a saved state of a plan, with two folders for its second session
        session = first_file(plan).parent
        saved = session / "Outputs" / "fixture" / session.parent.name
        shutil.copytree(session.parent, saved, ignore=shutil.ignore_patterns("Outputs"))
        shutil.copytree(next(saved.glob("Session-02-*")), saved / "Session-02-Aside")
    return plan


def answers(plan, file, capsys, monkeypatch, place):
    """{a command: (its exit code, its text)} for each command of the two lists, with its paths spelled as the place says."""
    import plan_checks
    session = file.parent
    home = session if place == "from the session" else plan.root
    monkeypatch.chdir(home)

    def spelled(word):
        if not isinstance(word, Path):
            return str(word)
        if place in ("relative", "from the session"):
            return os.path.relpath(word, home)
        if place == "letter case" and word != plan.root:  # the folders only: the task commands match the name of a file letter by letter
            return str(plan.root / str(word.relative_to(plan.root).parent).swapcase() / (word.name if word.is_file() else word.name.swapcase()))
        return str(word)

    recovery = next(session.glob("*-Recovery.md"))
    spawn = ("--task", file, "--project-root", plan.root, "--recovery", recovery, "--with", "none")
    scan = ("--scan", "--plan", plan.out, "--config", plan.config_path)
    fields = ("fields", "--spec", plan.spec_path, "--bodies-dir", plan.bodies, "--out", plan.out, "--config", plan.config_path, "--session")
    asked = [("token_saver_scan", scan), ("token_saver_scan", (*scan, "--write-estimates", "--task", file)), ("spawn_prompt", spawn), ("spawn_prompt", (*spawn, "--lists")), ("spawn_prompt", (*spawn, "--dry-run")),
             *(("plan_checks", ("--plan", plan.out, "--bodies-dir", plan.bodies, "--at", moment)) for moment in plan_checks.MOMENTS), *(("scaffold_plan", (*fields, level)) for level in ("S01-01", "S01", "PLAN")),
             ("dispatch_preflight", ("overlap", "--candidate", file, "--running", next(session.glob("*-S01-01-02-*.md")))), ("scaffold_deviations", ("check", plan.out)), ("resolve_next_session", ("--config", plan.config_path, "--orchestration", next(session.glob("*-Orchestration.md")))),
             *((name, words) for name, calls in _further(plan, file).items() for words in calls)]
    found = {}
    for number, (name, words) in enumerate(asked):
        capsys.readouterr()
        monkeypatch.setattr(sys, "argv", [f"{name}.py", *map(spelled, words)])
        try:
            main_of = importlib.import_module(name).main
            code = main_of(sys.argv[1:]) if inspect.signature(main_of).parameters else main_of()
        except SystemExit as stop:
            code = stop.code
        said = capsys.readouterr()
        found[f"{number} {name}"] = code or 0, said.out + said.err
    return found


@pytest.mark.parametrize("place", [pytest.param(place, marks=pytest.mark.skipif(place == "letter case" and os.path.normcase("A") == "A", reason="this system tells two spellings of one name apart")) for place in PLACES])
def test_each_command_answers_in_each_place_as_in_the_plain_one(tmp_path, capsys, monkeypatch, place):
    plans = {"plain": in_place(tmp_path / "one", capsys, "plain"), place: in_place(tmp_path / "two", capsys, place)}
    for is_double in (True, False):
        codes = {}
        for where, plan in plans.items():
            file = first_file(plan)
            old = file.parent.with_name("Session-01-Zebra")
            if is_double:
                shutil.copytree(file.parent, old, ignore=shutil.ignore_patterns("Outputs"))
            before = plan.tree()
            said = answers(plan, file, capsys, monkeypatch, where)
            monkeypatch.chdir(tmp_path)
            codes[where] = {name: (code, "no command works beside both" in text) for name, (code, text) in said.items()}
            if is_double:
                assert [(name, said[name]) for name, (code, is_told) in codes[where].items() if not is_told or code not in (1, 2, 3)] == [], where
                assert plan.tree() == before
                shutil.rmtree(old)
            else:
                if where == "fixture":  # the scan measures each file below the plan
                    for of_place in codes.values():
                        of_place.pop("0 token_saver_scan")
                assert [(name, said[name]) for name, (_code, is_told) in codes[where].items() if is_told] == [], where
        assert codes[place] == codes["plain"]
