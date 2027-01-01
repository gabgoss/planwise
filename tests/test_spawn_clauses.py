"""Tests for scripts/spawn_clauses.py: the environment, the long commands, the ceiling notice, the gates, the stops and the blind text of a prompt."""

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent / "plugins" / "planwise"
sys.path.insert(0, str(ROOT / "scripts"))

import dispatch_preflight
import spawn_clauses
import spawn_lists
from render_waits import long_commands, wait_lines
from test_render_rows import INDEX, ORCHESTRATION
from test_spawn_prompt import (  # noqa: F401  -- pytest takes the fixtures `built` and `run` from here
    FIRST,
    SECOND,
    built_fixture,
    line_of,
    run_fixture,
)

LINTER = "/opt/orchard/bin/ruff"


@pytest.fixture(name="found")
def found_fixture(monkeypatch):
    """The programs of a machine, `{(name, shell): path}`, in place of the lookup, and each call of it."""
    programs, calls = {("ruff", "bash"): LINTER}, []

    def ask(name, folder, shell):
        calls.append((name, Path(folder).as_posix(), shell))
        return programs.get((name, shell))

    monkeypatch.setattr(spawn_clauses, "ask_shell", ask)
    return programs, calls


def runs(run, *rows, step=0, **fields):
    """The runs of a step of the first task, and further fields of the task."""
    def change(data):
        task = data["session"]["tasks"][0]
        task["steps"][step]["runs"] = list(rows)
        task.update(fields)
    run.edit(change)


def program(run, path, version="press 2.1"):
    """A small program in the project that prints its version."""
    file = run.root / path
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(f"#!/bin/sh\necho {version}\n", encoding="utf-8", newline="\n")
    file.chmod(0o755)
    return file.as_posix()


def approve(run, task=None):
    """The cell Approved Caps holds the entries that the message of the script gives."""
    line = empty(run, "approval", task=task)
    text, caps = run.recovery.read_text(encoding="utf-8"), line.partition("targets and costs, write `")[2].partition("`")[0]
    assert caps and text.count("| yes |") >= 1
    run.recovery.write_text(re.sub(r"(\| RATIFIED \| [^|]* \| yes \|)[^|]*\|", lambda match: f"{match[1]} {caps} |", text), encoding="utf-8")


def empty(run, slot, *extra, **more):
    code, _out, err = run.call(*extra, **more)
    assert code == 1, err
    line = next((line for line in err.splitlines() if line.startswith(f"EMPTY {slot}: ")), None)
    assert line, err
    return line


# ---------------------------------------------------------------- the environment

def test_the_path_and_the_version_of_a_program_and_the_command_that_prints_both(run, found):
    runs(run, {"command": "ruff check src", "tool": "ruff 0.15.2"})
    text = run.prompt()
    assert line_of(text, "Tools:") == "Tools:            `ruff 0.15.2`"
    assert line_of(text, "Programs:") == f"Programs:         `ruff 0.15.2` at `{LINTER}`"
    assert "`type -P ruff && ruff --version`" in line_of(text, "First command:")
    assert "HALT" in text[text.index("First command:"):text.index("First command:") + 400]


def test_an_environment_without_a_version_is_the_one_of_the_session(run):
    text = run.prompt()
    rendered = (run.plan / ORCHESTRATION).read_text(encoding="utf-8")
    for start in ("Environment:", "Interpreter:"):
        assert line_of(text, start) == line_of(rendered, start)
    assert text.count("\nEnvironment:") == 1 and "Programs:" not in text


def test_a_program_that_nobody_finds_stops_the_prompt(run, found):
    runs(run, {"command": "harvest src", "tool": "harvest 4.0"})
    line = empty(run, "environment")
    assert "harvest" in line and "bash" in line
    assert "EMPTY environment" in run.call("--dry-run")[2]


def test_a_tool_without_a_version_stops_the_prompt(run, found):
    runs(run, {"command": "ruff check src", "tool": "ruff"})
    assert "version" in empty(run, "environment")


def test_a_run_with_its_own_folder_and_shell_departs_from_the_rest(run, found):
    programs, calls = found
    programs["ruff", "pwsh"] = r"C:\Orchard Tools\ruff.exe"
    runs(run, {"command": "ls docs"}, {"command": "ruff check .", "folder": "src", "shell": "pwsh", "tool": "ruff 0.15.2"})
    text = run.prompt()
    assert "run each command from the project root in `bash`" in line_of(text, "Environment:")
    departs = line_of(text, "Departs:")
    assert "`ruff check .`" in departs and "`src`" in departs and "`pwsh`" in departs
    assert ("ruff", (run.root / "src").as_posix(), "pwsh") in calls
    first = line_of(text, "First command:")
    assert "`pwsh`" in first and "Get-Command" in first and "type -P" not in first
    assert r"`C:\Orchard Tools\ruff.exe`" in text


def test_the_folder_and_the_shell_of_the_task_hold_for_each_command(run, found):
    runs(run, {"command": "ruff check .", "tool": "ruff 0.15.2"}, folder="src", shell="zsh")
    found[0]["ruff", "zsh"] = LINTER
    text = run.prompt()
    assert "`src`, relative to the project root, in `zsh`" in line_of(text, "Environment:")
    assert line_of(text, "Departs:") is None and "command -v ruff" in line_of(text, "First command:")


def test_two_programs_with_one_name_in_two_folders(run):
    paths = [program(run, f"tools/{name}/press", f"press {version}") for name, version in (("old", "2.1"), ("new", "3.0"))]
    runs(run, {"command": "tools/old/press src", "tool": "press 2.1"}, {"command": "./press src", "folder": "tools/new", "tool": "press 3.0"})
    text = run.prompt()
    assert [line for line in text.split("\n") if line.startswith("Programs:")] == [
        f"Programs:         `press 2.1` at `{paths[0]}`", f"Programs:         `press 3.0` at `{paths[1]}`"]


def test_the_first_command_prints_the_path_and_the_version_in_bash(run):
    path = program(run, "tools/press")
    runs(run, {"command": "tools/press src", "tool": "press 2.1"})
    command = re.search(r"`(type -P [^`]+)`", run.prompt())[1]
    bash = spawn_clauses.shell_file("bash")
    done = subprocess.run([bash, "-c", command], capture_output=True, text=True, check=False, cwd=run.root)
    assert done.stdout.split("\n")[:2] == [path, "press 2.1"], done.stderr
    Path(path).unlink()
    assert subprocess.run([bash, "-c", command], capture_output=True, text=True, check=False, cwd=run.root).returncode != 0
    assert "tools/press" in empty(run, "environment")


@pytest.mark.parametrize("place", [".venv/Scripts/python.exe", ".venv/bin/python"])
def test_the_interpreter_of_the_project_comes_first(run, found, place):
    path = program(run, place, "Python 3.13.1")
    runs(run, {"command": "python -m pytest tests", "tool": "pytest 8.3"}, {"command": "python tools/x.py", "tool": "python 3.13"})
    text = run.prompt()
    assert line_of(text, "Interpreter:") == f"Interpreter:      `{place}`, from the project root"
    assert f"`pytest 8.3` at `{path}`" in text and f"`python 3.13` at `{path}`" in text
    assert "-m pytest --version" in line_of(text, "First command:")
    assert f'{place} -c "import sys; print(sys.executable)"' in text


@pytest.mark.parametrize(("command", "tool", "word", "version"), [
    ("uv run pytest tests", "pytest 8.1", "uv", "uv run pytest --version"), ("uv run --with rich pytest tests", "pytest 8.1", "uv", "uv run --with rich pytest --version"),
    ("npx eslint .", "eslint 9.1", "npx", "npx eslint --version"), ("npx eslint@9 .", "eslint 9.1", "npx", "npx eslint@9 --version"), ("uv run python -m pytest tests", "pytest 8.1", "uv", "uv run python -m pytest --version")])
def test_a_tool_that_a_launcher_starts(run, found, command, tool, word, version):
    found[0][word, "bash"] = f"/opt/orchard/bin/{word}"
    found[0]["pytest", "bash"] = "/usr/bin/pytest"
    runs(run, {"command": command, "tool": tool})
    text = run.prompt()
    assert line_of(text, "Programs:") == f"Programs:         `{tool}` at `/opt/orchard/bin/{word}`"
    assert f"`type -P {word} && {version}`" in line_of(text, "First command:")


def test_npm_gives_the_option_to_the_program(run, found):
    found[0]["npm", "bash"] = "/opt/orchard/bin/npm"
    runs(run, {"command": "npm exec eslint .", "tool": "eslint 9.1"}, {"command": "npm exec -- jest docs", "tool": "jest 30.1"})
    first = line_of(run.prompt(), "First command:")
    assert "npm exec eslint -- --version" in first and "npm exec -- jest --version" in first


@pytest.mark.parametrize("is_there", [True, False])
def test_the_program_of_a_check_of_the_orchestrator_is_no_matter_of_the_runner(run, found, is_there):
    if is_there:
        found[0]["harvest", "bash"] = "/opt/orchard/bin/harvest"
    check = {"command": "harvest src", "expect": ["exit 0"], "fails_on": "today", "owner": "orchestrator", "tool": "harvest 4.0", "folder": "docs"}
    run.edit(lambda data: data["session"]["tasks"][0]["criteria"][0]["checks"].append(check))
    text = run.prompt()
    assert "type -P harvest" not in text and "`harvest 4.0` at" not in text and "Departs:" not in text


def test_a_dry_run_with_a_shell_that_the_run_measures(run, found):
    run.edit(lambda data: data["plan"].setdefault("facts", []).append({"id": "sh", "kind": "value", "command": "echo $SHELL"}))
    runs(run, {"command": "ruff check src", "tool": "ruff 0.15.2"}, shell="{fact:sh}")
    code, _out, err = run.call("--dry-run")
    assert code == 0, err
    assert "sh" in empty(run, "environment")


@pytest.mark.skipif(shutil.which("powershell") is None and shutil.which("pwsh") is None, reason="this machine has no PowerShell")
def test_an_apostrophe_in_the_name_of_a_program_adds_no_command(tmp_path):
    shell, made = "powershell" if shutil.which("powershell") else "pwsh", tmp_path / "made.txt"
    assert spawn_clauses.ask_shell(f"x').Name; New-Item '{made}'; (Get-Command -Name 'y", tmp_path, shell) is None and not made.exists()


def test_a_launcher_is_a_program_of_its_own(run, found):
    found[0]["uv", "bash"] = "/opt/orchard/bin/uv"
    runs(run, {"command": "uv run pytest tests", "tool": "uv 0.9"})
    text = run.prompt()
    assert "`type -P uv && uv --version`" in line_of(text, "First command:")
    probes = text[text.index("First-spawn"):].split("\n\n")[0].split("\n")
    assert "  uv --version" in probes and "  pytest --version" not in probes


@pytest.mark.parametrize(("command", "tools", "shown"), [
    ("g++ x.cc", "g++ 13.2", ["g++ 13.2"]), ("g++ x.cc", "g++ 5.2.15+deb", ["g++ 5.2.15+deb"]), ("g++ x.cc && ruff check .", "g++ 13.2 + ruff 0.15", ["g++ 13.2", "ruff 0.15"])])
def test_a_plus_in_the_name_or_the_version_of_a_tool(run, found, command, tools, shown):
    found[0]["g++", "bash"] = "/usr/bin/g++"
    runs(run, {"command": command, "tool": tools})
    lines = [line for line in run.prompt().split("\n") if line.startswith("Programs:")]
    assert [re.search("`([^`]+)` at", line)[1] for line in lines] == shown


def test_a_word_of_an_argument_is_no_launcher(run, found):
    runs(run, {"command": "grep ruff docs", "tool": "ruff 0.15.2"})
    assert line_of(run.prompt(), "Programs:") == f"Programs:         `ruff 0.15.2` at `{LINTER}`"


@pytest.mark.parametrize(("python", "name"), [(".venv/Scripts/python.exe", "ruff.exe"), (".venv/bin/python", "ruff")])
def test_a_tool_beside_the_interpreter_of_the_project_comes_first(run, found, python, name):
    program(run, python, "Python 3.13.1")
    path = program(run, f"{python.rpartition('/')[0]}/{name}", "ruff 0.15.2")
    runs(run, {"command": "ruff check src", "tool": "ruff 0.15.2"})
    text = run.prompt()
    assert line_of(text, "Programs:") == f"Programs:         `ruff 0.15.2` at `{path}`"
    assert f"  {python.rpartition('/')[0]}/{name} --version" in text and "type -P ruff" not in text


def test_the_probes_of_a_task_in_a_folder_name_the_whole_path(run):
    program(run, ".venv/bin/python")
    program(run, ".venv/bin/ruff")
    program(run, "src/tools/press")
    runs(run, {"command": "ruff check . && python x.py && tools/press a"}, folder="src")
    text = run.prompt()
    probes = text[text.index("First-spawn"):].split("\n\n")[0]
    assert "  type -P tools/press" in probes
    for path in (".venv/bin/python", ".venv/bin/ruff"):
        assert f"{(run.root / path).as_posix()}'" in probes  # the folder of the project holds a space


def test_a_probe_of_a_run_in_a_folder_finds_its_program_from_the_folder_of_the_task(run):
    path = program(run, "src/tools/press")
    runs(run, {"command": "tools/press a", "folder": "src"})
    assert f"  type -P '{path}'" in run.prompt()


def test_the_recorded_value_of_a_fact_stands_in_front_of_the_typed_one(run, found):
    facts = [{"id": "pv", "kind": "value", "value": "0.15.0", "command": "ruff --version", "on_drift": "substitute"}, {"id": "where", "kind": "value", "value": "docs", "command": "ls", "on_drift": "substitute"}]
    run.edit(lambda data: data["plan"].setdefault("facts", []).extend(facts))
    runs(run, {"command": "ruff check .", "tool": "ruff {fact:pv}", "folder": "{fact:where}"})
    run.record("- CENSUS `pv` = 0.16.2 (scaffold 0.15.0; x at abc; 2030-01-15)", "- CENSUS `where` = src (scaffold docs; x at abc; 2030-01-15)")
    text = run.prompt()
    assert line_of(text, "Programs:") == f"Programs:         `ruff 0.16.2` at `{LINTER}`" and "0.15.0" not in text
    assert ("ruff", (run.root / "src").as_posix(), "bash") in found[1]


def test_a_version_that_stands_beside_the_name_of_its_tool(run, found):
    run.edit(lambda data: data["plan"].setdefault("facts", []).append({"id": "lv", "kind": "value", "command": "ruff --version", "on_drift": "substitute"}))
    runs(run, {"command": "ruff check src", "tool": "ruff {fact:lv}"})
    assert run.call("--dry-run")[0] == 0 and "lv" in empty(run, "environment")
    run.record("- CENSUS `lv` = 0.16.0 (scaffold 1; x at abc; 2030-01-15)")
    assert line_of(run.prompt(), "Programs:") == f"Programs:         `ruff 0.16.0` at `{LINTER}`"


def test_a_version_that_the_run_brings_comes_from_the_recovery_file(run, found):
    run.edit(lambda data: data["plan"].setdefault("facts", []).append({"id": "linter", "kind": "value", "command": "ruff --version", "on_drift": "substitute"}))
    runs(run, {"command": "ruff check src", "tool": "{fact:linter}"})
    assert "linter" in empty(run, "environment")
    assert run.call("--dry-run")[0] == 0
    run.record("- CENSUS `linter` = ruff 0.16.0 (scaffold 1; x at abc; 2030-01-15)")
    assert line_of(run.prompt(), "Programs:") == f"Programs:         `ruff 0.16.0` at `{LINTER}`"


def test_a_task_that_a_person_runs_gets_the_first_lines_of_its_sheet(run, found):
    runs(run, {"command": "ruff check src", "tool": "ruff 0.15.2"}, runs_in="main session: step 1 needs a tool of the terminal")
    text = run.prompt()
    assert "You are dispatched" not in text and "HARD CONSTRAINTS" not in text
    assert "`type -P ruff && ruff --version`" in text and f"at `{LINTER}`" in text and "main session: step 1" in text
    assert run.call("--dry-run")[0] == 0


@pytest.mark.parametrize("shell", ["cmd", "cmd.exe", r"C:\Windows\System32\cmd.exe"])
def test_cmd_gets_its_own_separator(run, found, shell):
    found[0].update({("ruff", shell): r"C:\Orchard Tools\ruff.exe", ("git", shell): r"C:\git\git.exe"})
    runs(run, {"command": "ruff check .", "shell": shell, "tool": "ruff 0.15.2"}, {"command": "git status", "shell": shell, "tool": "git 2.50"})
    assert "`where ruff && ruff --version & where git && git --version`" in line_of(run.prompt(), "First command:")


@pytest.mark.parametrize(("shell", "separator"), [("bash", "; "), ("zsh", "; "), ("pwsh", "; "), ("/opt/powershell tools/bash", "; ")])
def test_each_other_shell_takes_a_semicolon(run, found, shell, separator):
    found[0].update({("ruff", shell): LINTER, ("git", shell): "/usr/bin/git"})
    runs(run, {"command": "ruff check .", "shell": shell, "tool": "ruff 0.15.2"}, {"command": "git status", "shell": shell, "tool": "git 2.50"})
    first = line_of(run.prompt(), "First command:")
    assert f"ruff --version{separator}" in first and ("Get-Command" in first) is (shell == "pwsh")


def test_a_probe_line_of_cmd_quotes_a_path_with_a_slash(run, found):
    program(run, ".venv/Scripts/python.exe")
    program(run, "my tools/press")
    runs(run, {"command": "python tools/x.py && tools/press src", "shell": "cmd"}, shell="cmd")
    text = run.prompt()
    probes = text[text.index("First-spawn"):].split("\n\n")[0]
    assert '  ".venv/Scripts/python.exe" -c "import sys; print(sys.executable)"' in probes and '  where "tools:press"' in probes


@pytest.mark.skipif(os.name != "nt", reason="only Windows has the shell cmd")
def test_the_first_command_and_the_probes_run_in_a_real_cmd(run):
    for folder, version in (("my tools", "2.1"), ("old & new", "3.0")):
        file = run.root / folder / "press.cmd"
        file.parent.mkdir()
        file.write_bytes(f"@echo press {version}\r\n".encode())
    runs(run, {"command": '"my tools/press.cmd" src', "shell": "cmd", "tool": "press 2.1"}, {"command": "press.cmd src", "folder": "my tools", "shell": "cmd", "tool": "press 2.1"},
         {"command": '"old & new/press.cmd" src', "shell": "cmd", "tool": "press 3.0"}, {"command": "git status", "shell": "cmd", "tool": "git 2"})
    text = run.prompt()
    command = re.search(r"First command: +in `cmd`, before step 1: `([^`]+)`", text)[1]
    done = subprocess.run(f'cmd /d /s /c "{command}"', capture_output=True, text=True, check=False, cwd=run.root / "my tools")
    lines = [line.strip() for line in done.stdout.splitlines()]
    assert done.returncode == 0 and not done.stderr, done.stderr
    paths = [str(run.root / folder / "press.cmd") for folder in ("my tools", "old & new")]
    assert lines[:2] == [paths[0], "press 2.1"] and lines[lines.index(paths[1]) + 1] == "press 3.0" and any(line.startswith("git version") for line in lines)
    assert all(f"at `{path}`" in text for path in paths)


# ---------------------------------------------------------------- the long commands

def test_the_timeout_of_a_command_of_three_and_one_of_eight_minutes(run):
    runs(run, {"command": "ls src", "minutes": 3}, {"command": "ls tests", "minutes": 8})
    lines = run.prompt().split("\n")
    three, eight = (next(line for line in lines if line.startswith("- step 1") and f"`ls {name}`" in line) for name in ("src", "tests"))
    assert "foreground" in three and "timeout 360000 ms" in three
    assert "foreground" in eight and "timeout 600000 ms" in eight
    assert any("every 60 to 90 s" in line and "Poll" in line for line in lines)
    assert "step 1 run 1" not in line_of("\n".join(lines), "Commands above five minutes:")


@pytest.mark.parametrize(("minutes", "timeout", "polls"), [(5, 600000, False), (0.5, 60000, False), (5.5, 600000, True), ("2 to 4", 480000, False), (12, 600000, True)])
def test_the_poll_recipe_starts_above_five_minutes(run, minutes, timeout, polls):
    runs(run, {"command": "ls src", "minutes": minutes})
    text = run.prompt()
    assert f"timeout {timeout} ms" in line_of(text, "- step 1, `ls src`")
    assert ("Commands above five minutes" in text) is polls
    assert ("run it in the foreground" in line_of(text, "- step 1, `ls src`")) is (minutes != 12)


def test_a_task_without_a_long_command_or_without_a_command_gets_no_line(run):
    assert "Long commands" not in run.prompt()
    run.edit(lambda data: (data["session"]["tasks"][0]["steps"][1].pop("checks"), data["session"]["tasks"][0].update(criteria=[], changes=[], claims=[])))
    text = run.prompt()
    assert "Long commands" not in text and "First-spawn" in text and "launches none" in text


def test_a_check_with_minutes_is_named_by_its_id(run):
    run.edit(lambda data: data["session"]["tasks"][0]["criteria"][0]["checks"][0].update(minutes=4))
    assert "timeout 480000 ms" in line_of(run.prompt(), "- C1.1, `python -m pytest tests/test_parse.py`")


def test_a_long_check_of_the_orchestrator_stands_in_no_rule(run):
    run.edit(lambda data: data["session"]["tasks"][0]["criteria"][0]["checks"][0].update(minutes=20, owner="orchestrator"))
    assert "Commands above five minutes" not in run.prompt()
    runs(run, {"command": "ls src", "minutes": 8})
    line = line_of(run.prompt(), "Commands above five minutes")
    assert "C1.1" not in line and "about 8 minutes" in line


# ---------------------------------------------------------------- the ceiling notice

def outputs(count, action="create"):
    return [{"path": f"src/orchard/row{k}.py", "action": action, "adds_bytes": 10} for k in range(count)]


def links(count, times=1):
    return [{"command": f"curl https://orchard.example/{k}", **({"times": times} if times > 1 else {})} for k in range(count)]


def checks(count):
    return [{"text": "The rows are there.", "checks": [{"command": f"ls src{k}", "expect": ["exit 0"], "fails_on": "today"} for k in range(count)]}]


@pytest.mark.parametrize(("fields", "stands"), [
    ({"outputs": outputs(25)}, False), ({"outputs": outputs(26)}, True), ({"outputs": outputs(13) + outputs(13, "edit")}, True),
    ({"outputs": outputs(25) + outputs(1, "delete")}, False), ({"runs": links(30)}, False), ({"runs": links(31)}, True), ({"runs": links(2, 15)}, False),
    ({"runs": links(2, 16)}, True), ({"criteria": checks(8)}, False), ({"criteria": checks(9)}, True)])
def test_each_count_of_the_notice_at_its_limit_and_above(run, monkeypatch, fields, stands):
    monkeypatch.setattr(spawn_clauses, "price_of", lambda _call: {"addends": {"reads": 0, "rules": 0}, "total": 0})
    runs(run, *fields.pop("runs", []), changes=[], **fields)
    run.show_outputs()
    assert ("## Operational Ceiling Notice" in run.prompt()) is stands


@pytest.mark.parametrize(("reads", "total", "stands"), [(100_000, 80_000, False), (100_001, 80_000, True), (0, 80_001, True)])
def test_each_size_of_the_notice_at_its_limit_and_above(run, monkeypatch, reads, total, stands):
    monkeypatch.setattr(spawn_clauses, "price_of", lambda _call: {"addends": {"reads": reads, "rules": 0}, "total": total})
    text = run.prompt()
    assert ("## Operational Ceiling Notice" in text) is stands
    if stands:
        assert re.search(r"- \*\*Edit ceiling:\*\* ~2 file edits expected \(ceiling: 25 per dispatch\)\n- \*\*Context ceiling:\*\* ~\d+K expected context load\n"
                         r"- \*\*Turn ceiling:\*\* ~\d+ tool calls expected \(\d+ per dispatch\); harness limit 50 turns\n", text)
        assert "Filler line" not in text


def test_the_write_by_line_holds_80_percent_of_the_turn_limit(run):
    assert "Write by tool call 40: write every file" in run.prompt()


# ---------------------------------------------------------------- the first dispatch

def give_id(run, number, value):
    text = run.recovery.read_text(encoding="utf-8")
    row = next(line for line in text.split("\n") if line.startswith(f"| {number} | "))
    cells = row.split("|")
    cells[6] = f" {value} "
    run.recovery.write_text(text.replace(row, "|".join(cells)), encoding="utf-8")


def test_only_the_first_dispatch_of_the_session_gets_the_probe_lines(run):
    text = run.prompt()
    assert "First-spawn diagnostic" in text and "HALT if a probe is denied" in text
    assert '  python -c "import sys; print(sys.executable)"' in text and "  grep --version" in text
    give_id(run, 2, "-")
    assert run.prompt() == text
    give_id(run, 2, "a1b2c3")
    assert "First-spawn diagnostic" not in run.prompt()


def test_a_probe_starts_no_script_of_the_project(run):
    program(run, "tools/press")
    runs(run, {"command": "cd src && ls && tools/press --all"})
    text = run.prompt()
    probes = text[text.index("First-spawn"):].split("\n\n")[0]
    assert "  ls --version" in probes and "  type -P tools/press" in probes
    assert "press --version" not in probes and "cd --version" not in probes


@pytest.mark.parametrize(("paid", "probe"), [(False, "/press --version"), (True, "type -P ")])
def test_a_probe_starts_no_paid_program_beside_the_interpreter_of_the_project(run, paid, probe):
    folder = run.root / ".venv" / ("Scripts" if os.name == "nt" else "bin")
    program(run, (folder / f"python{'.exe' if os.name == 'nt' else ''}").relative_to(run.root).as_posix())
    program(run, (folder / f"press{'.exe' if os.name == 'nt' else ''}").relative_to(run.root).as_posix())
    if paid:
        config = run.root / "planwise" / "config.yaml"
        config.write_text(f"{config.read_text(encoding='utf-8')}repos:\n  - path: .\n    paid: [press]\n", encoding="utf-8")
    runs(run, {"command": "press --all"})
    line = next(line for line in probes_of(run.prompt()) if "press" in line)
    assert (probe.replace("press ", "press.exe ") if os.name == "nt" else probe) in line and ("--version" in line) is not paid


@pytest.mark.parametrize("shell", ["cmd", "powershell"])
def test_a_probe_of_a_windows_shell_starts_no_command_that_writes(run, shell):
    runs(run, {"command": "mkdir docs/new; New-Item x; dir docs; git status", "shell": shell}, {"command": "mkdir docs/new", "shell": shell}, {"command": "git status", "shell": shell},
         {"command": "Get-ChildItem docs", "shell": shell})
    text = run.prompt()
    probes = text[text.index("First-spawn"):].split("\n\n")[0].split("\n")
    assert not any(re.search(r"(?i)(?:mkdir|new-item|dir|get-childitem) --version", line) for line in probes)
    if shell == "powershell":
        assert all(f"  in `powershell`: Get-Command {word}" in probes for word in ("mkdir", "Get-ChildItem", "git"))
    else:
        assert "  in `cmd`: where git" in probes and not any(line.endswith((" mkdir", " dir")) for line in probes)
    runs(run, {"command": "git status"}, shell=shell)
    assert ("  Get-Command git" if shell == "powershell" else "  where git") in probes_of(run.prompt())


@pytest.mark.skipif(shutil.which("powershell") is None and shutil.which("pwsh") is None, reason="this machine has no PowerShell")
def test_the_probe_of_a_command_of_powershell_runs_there(run):
    shell = "powershell" if shutil.which("powershell") else "pwsh"
    runs(run, {"command": "New-Item x", "shell": shell}, {"command": "cd docs", "shell": shell})
    text = run.prompt()
    probe = next(line.partition(": ")[2] for line in text[text.index("First-spawn"):].split("\n") if "New-Item" in line)
    done = subprocess.run([shell, "-NoProfile", "-Command", probe], capture_output=True, text=True, check=False, cwd=run.root)
    assert done.returncode == 0 and "New-Item" in done.stdout and not (run.root / "--version").exists()


def probes_of(text):
    return text[text.index("First-spawn"):].split("\n\n")[0].split("\n")


@pytest.mark.parametrize(("command", "probe"), [
    ("git -C src log", "git --version"), ("git --no-pager diff", "git --version"), ("git -C cloned/press diff --stat", "git --version"), ("cd src && tools/press -C docs a", "type -P tools/press")])
def test_an_option_in_front_of_a_verb_is_no_program(run, command, probe):
    runs(run, {"command": command})
    probes = probes_of(run.prompt())
    assert f"  {probe}" in probes and not any(word in line for line in probes for word in ("--no-pager", "cloned", "  src", "docs"))


@pytest.mark.parametrize("folder", [".", "tools"])
def test_a_program_that_the_task_writes_gets_no_probe(run, folder):
    path = "check.sh" if folder == "tools" else "tools/check.sh"
    runs(run, {"command": f"./{path} docs", "folder": folder}, {"command": "tools/other.sh docs"}, step=1)
    run.edit(lambda data: data["session"]["tasks"][0]["outputs"].append({"path": "tools/check.sh", "action": "create", "adds_bytes": 10}))
    run.show_outputs()
    probes = "\n".join(probes_of(run.prompt()))
    assert "check.sh" not in probes and "other.sh" in probes
    program(run, "tools/check.sh")
    assert "check.sh" in "\n".join(probes_of(run.prompt()))


@pytest.mark.skipif(shutil.which("powershell") is None and shutil.which("pwsh") is None, reason="this machine has no PowerShell")
def test_powershell_finds_a_script(run):
    shell = "powershell" if shutil.which("powershell") else "pwsh"
    script = run.root / "tools" / "x.ps1"
    script.parent.mkdir()
    script.write_text("'x'\n", encoding="utf-8")
    runs(run, {"command": "./tools/x.ps1", "shell": shell}, shell=shell)
    probe = next(line.strip() for line in probes_of(run.prompt()) if "x.ps1" in line)
    done = subprocess.run([shell, "-NoProfile", "-Command", probe], capture_output=True, text=True, check=False, cwd=run.root)
    assert done.returncode == 0 and Path(done.stdout.strip()).samefile(script), done.stderr


def test_a_sourced_file_in_a_project_with_its_own_interpreter(run):
    program(run, ".venv/bin/python")
    runs(run, {"command": ". ./env.sh && pytest tests"})
    assert "  pytest --version" in probes_of(run.prompt())


@pytest.mark.parametrize("word", ["pushd docs", "popd", "shopt -s globstar", "let x=1", "mapfile rows", "declare -a x", "ulimit -n 9", "umask 022", "getopts a x", "readonly x", "alias x=y"])
def test_a_builtin_of_bash_gets_no_probe(run, word):
    runs(run, {"command": f"{word} && ls docs"})
    probes = probes_of(run.prompt())
    assert "  ls --version" in probes and not any(line.startswith(f"  {word.split()[0]} ") for line in probes)


@pytest.mark.parametrize("folder", [".", "docs"])
def test_a_probe_below_the_home_folder_names_the_whole_path(run, folder, monkeypatch):
    home = (run.root / "a home").as_posix()
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, home)
    runs(run, {"command": "~/tools/press a", "folder": folder})
    assert f"  type -P '{home}/tools/press'" in probes_of(run.prompt())


def test_the_probes_know_a_folder_and_a_shell_that_cite_a_fact(run):
    run.edit(lambda data: data["plan"].setdefault("facts", []).extend([{"id": "where", "kind": "value", "value": "docs"}, {"id": "sh", "kind": "value", "value": "cmd"}]))
    runs(run, {"command": "tools/press a", "folder": "{fact:where}"}, {"command": "mkdir x", "shell": "{fact:sh}"})
    probes = probes_of(run.prompt())
    assert f"  type -P '{(run.root / 'docs' / 'tools' / 'press').as_posix()}'" in probes and not any("mkdir" in line for line in probes)


# ---------------------------------------------------------------- the stops

def stop_after_one(run):
    run.set(stops=[{"after_step": 1, "leaves": "`src/orchard/parse.py` with one case,\nand the notes without a table"}])


def test_a_planned_dispatch_names_its_number_its_steps_and_its_files(run):
    stop_after_one(run)
    first, second = run.prompt("--dispatch", 1), run.prompt("--dispatch", 2)
    assert line_of(first, "Dispatch:") == "Dispatch:         1" and line_of(second, "Dispatch:") == "Dispatch:         2"
    assert "**Stop after step 1:** dispatch 1 ends here and leaves: `src/orchard/parse.py` with one case, and the notes without a table." in first
    assert "Do steps 1 to 1" in first and "PARTIAL" in line_of(first, "Planned stop:")
    assert "Do steps 2 to 2" in second and "PARTIAL" not in line_of(second, "Planned stop:")
    assert "First-spawn" in first and "First-spawn" not in second


def test_a_middle_dispatch_of_a_task_with_two_stops(run):
    run.edit(lambda data: data["session"]["tasks"][0]["steps"].append({"number": 3, "text": "Report."}))
    run.set(stops=[{"after_step": 2, "leaves": "The report draft"}, {"after_step": 1, "leaves": "The parser"}])
    text = run.prompt("--dispatch", 2)
    assert "Do steps 2 to 2" in text and "The parser" in text and "The report draft" in text
    assert "leaves: The parser" not in run.prompt("--dispatch", 3) and "leaves: The report draft" in run.prompt("--dispatch", 3)
    assert run.call("--dispatch", 4)[0] == 1 and run.call("--dispatch", 0)[0] == 1


def test_a_task_with_stops_and_no_number_shows_each_stop(run):
    stop_after_one(run)
    text = run.prompt()
    assert "**Stop after step 1:**" in text and line_of(text, "Dispatch:") is None and line_of(text, "Planned stop:") is None
    assert "Stop after step" not in run.prompt(task=run.plan / INDEX)


# ---------------------------------------------------------------- the branches and the permitted commands

def test_the_branch_of_each_step_and_the_outcomes_of_each_criterion(run):
    run.edit(lambda data: data["session"]["tasks"][0]["criteria"][1].update(outcomes=[{"value": "no table", "then": "Report the {case}\nand stop"}]))
    line = line_of(run.prompt(), "- **Decision branches:**")
    assert "A step with no `If it fails:` line: try 1 more times, then BLOCKED" in line
    assert "step 2: try 1 more times, then BLOCKED. Keep the module and report the failing case" in line
    assert "C2 `no table`: Report the {case} and stop" in line


def test_the_commands_the_files_and_the_targets_of_each_step(run):
    runs(run, {"command": "ls {{docs}} | wc -l"}, {"command": "curl https://orchard.example/rows"}, effects=[
        {"step": 1, "kind": "run once", "target": "the press service", "approval": "G9"}, {"step": 2, "kind": "settings", "target": "~/.orchard/settings.json"}])
    run.edit(lambda data: data["session"].update(gates=[{"id": "G9", "before": FIRST, "hands": "The plan", "outcomes": [{"value": "yes", "allows": "yes", "then": "It starts"}]}]))
    text = run.recovery.read_text(encoding="utf-8")
    run.recovery.write_text(f"{text}\n## User-Action Gate\n\n| Gate | Status | Date Asked | Answer | Approved Caps |\n|---|---|---|---|---|\n"
                            f"| G9 | RATIFIED | 2030-01-15 | yes | - |\n", encoding="utf-8")
    approve(run)
    line = line_of(run.prompt(), "6. Permitted per Execution Step")
    one, two = line.split("; Step 2: ")
    assert "Step 1: launches `ls {docs} | wc -l`, `curl https://orchard.example/rows`, writes " in one
    assert "`src/orchard/parse.py`" in one and "`docs/parse-notes.md`" in one
    assert "fetches " in one and "the press service" in one and "https://orchard.example/rows" in one.partition("fetches ")[2]
    assert "check C1.1" in two and "check C2.1" in two and "~/.orchard/settings.json" in two and two.endswith("fetches none")


def test_a_command_of_several_lines_shows_its_first_one(run):
    runs(run, {"command": "for row in a b; do\n  echo $row\ndone"})
    assert "`for row in a b; do` and the lines below it" in run.prompt()


def test_a_cited_fact_without_a_value_names_the_slot(run):
    run.edit(lambda data: data["plan"].setdefault("facts", []).append({"id": "crates", "kind": "value"}))
    run.edit(lambda data: data["session"]["tasks"][0]["steps"][1].update(if_fails="Keep {fact:crates} rows"))
    assert "crates" in empty(run, "census")


# ---------------------------------------------------------------- the blind task

SECRET = "4127"


class Blind:
    """The second task of the sample, blind to the first one and to a counted value."""

    def __init__(self, run, blind_to="01, census:ref_count"):
        self.run, self.task = run, run.plan / INDEX
        config = run.root / "planwise" / "config.yaml"
        config.write_text(f"{config.read_text(encoding='utf-8')}plugin_root: '{ROOT.as_posix()}'\n", encoding="utf-8")
        run.edit(lambda data: (data["session"]["tasks"][1].update(blind_to=blind_to),
                               data["plan"].setdefault("facts", []).append({"id": "ref_count", "kind": "value", "command": "wc -l docs/orchard-guide.md"})))
        text = self.task.read_text(encoding="utf-8")
        self.task.write_text(re.sub(r"(?m)^\*\*Review:\*\*", f"**Blind To:** {blind_to}\n**Review:**", text), encoding="utf-8")
        run.record(f"- CENSUS `ref_count` = {SECRET} (scaffold 4100; the guide at abc; 2030-01-15)")

    def set(self, **fields):
        self.run.set(2, **fields)

    def step(self, **fields):
        self.run.edit(lambda data: data["session"]["tasks"][1]["steps"][0].update(fields))

    def add(self, text):
        """The task file shows this text, as a build of the changed fields writes it."""
        self.task.write_text(f"{self.task.read_text(encoding='utf-8')}\n{text}\n", encoding="utf-8")

    def prompt(self, *extra):
        return self.run.prompt(*extra, task=self.task)

    def findings(self, *extra):
        """The lines with which the blind check refuses the prompt."""
        path = self.task.parent / "Outputs" / f"{SECOND}-blind-prompt.md"
        path.parent.mkdir(exist_ok=True)
        path.write_text(self.prompt(*extra), encoding="utf-8")
        self.run.capsys.readouterr()
        code = dispatch_preflight.main(["blind", "--candidate", str(self.task), "--recovery", str(self.run.recovery), "--prompt", str(path)])
        lines = self.run.capsys.readouterr().out.splitlines()
        assert code != 2, lines
        return [line for line in lines if line.startswith(dispatch_preflight._BLIND_FAILURES)]


@pytest.fixture(name="blind")
def blind_fixture(run):
    return Blind(run)


def test_a_blind_prompt_names_its_entries_and_the_withheld_paths_and_no_recovery(blind):
    text = blind.prompt()
    assert "## BLIND DISPATCH" in text and "This task must stay blind to: 01, census:ref_count." in text
    withheld = line_of(text, "Withheld paths:")
    assert "docs/parse-notes.md" in withheld and "src/orchard/parse.py" in withheld
    assert line_of(text, "Recovery file:") is None and "SEQUENTIAL DISPATCH" not in text and "PARALLEL DISPATCH —" not in text
    assert blind.run.recovery.name not in text and "Environment source: none" in text
    assert text.count("## Status Block delivery") == 1


def test_a_blind_prompt_passes_the_blind_check(blind):
    assert blind.findings() == []
    assert blind.run.main("--task", blind.task, "--project-root", blind.run.root, "--recovery", blind.run.recovery, "--with", "none", "--dry-run")[0] == 0


def test_a_blind_task_that_writes_into_the_outputs_folder_passes(blind):
    blind.set(outputs=[{"path": "Outputs/judged.md", "action": "create", "adds_bytes": 10}], changes=[])
    text = blind.task.read_text(encoding="utf-8")
    blind.task.write_text(re.sub(r"(?m)^\*\*Output:\*\*[^\r\n]*", "**Output:** `Outputs/judged.md` (create)", text), encoding="utf-8")
    assert "Files you may write: `Outputs/judged.md`." in blind.prompt() and blind.findings() == []


def test_a_blind_task_with_the_interpreter_of_the_project_passes(blind):
    program(blind.run, ".venv/bin/python")
    blind.step(runs=[{"command": "python tools/count.py"}])
    blind.add("- **Runs:** `python tools/count.py`")
    assert "  interpreter:  .venv/bin/python" in blind.prompt() and blind.findings() == []


def test_a_blind_planned_dispatch_passes_the_blind_check(blind):
    blind.set(steps=[{"number": 1, "text": "Describe the key order."}, {"number": 2, "text": "Report."}], changes=[], stops=[{"after_step": 1, "leaves": "The notes"}])
    blind.add("**Stop after step 1:** dispatch 1 ends here and leaves: The notes. Dispatch 2 starts with step 2: the same runner gets a message, or past its size ceiling a fresh "
              "runner reads these files\n\nKeep Describe Report")
    text = blind.task.read_text(encoding="utf-8")
    blind.task.write_text(text.replace("1. Describe the key order.", "1. Describe the key order.\n\n2. Report."), encoding="utf-8")
    assert blind.findings("--dispatch", "2") == []


def recipe(blind):
    """The lines on the long commands that the build writes into a task file."""
    job = spawn_lists.open_task(blind.task, blind.run.root)
    return wait_lines(long_commands(*spawn_clauses._around(SimpleNamespace(job=job))))


def test_a_long_command_of_a_blind_task_passes_with_the_words_of_its_file(blind):
    blind.step(runs=[{"command": "ls src", "minutes": 8}])
    blind.add("- **Runs:** `ls src`\n" + "\n".join(f"> {line}" for line in recipe(blind)))
    assert "every 60 to 90 s" in blind.prompt() and blind.findings() == []


def test_the_reads_of_a_blind_task_open_no_withheld_file(blind):
    blind.step(reads=[{"path": path, "for": "The rows"} for path in ("docs/index-notes.md", "src/orchard/parse.py", "src/", "docs/")])
    blind.add("Read `docs/index-notes.md`, `src/orchard/parse.py`, `src/` and `docs/`.")
    line = line_of(blind.prompt(), "Files you may read:")
    assert "`docs/index-notes.md`" in line and "parse.py" not in line and "`src" not in line and "`docs/`" not in line and "Fields.json" not in line


def test_the_reads_of_a_blind_task_leave_out_what_only_a_command_opens(blind):
    blind.step(reads=[{"path": "docs/index-notes.md", "for": "The rows"}, {"path": "docs/orchard-guide.md", "use": "run", "for": "The count"}])
    blind.add("Read `docs/index-notes.md`, and count `docs/orchard-guide.md`.")
    line = line_of(blind.prompt(), "Files you may read:")
    assert "`docs/index-notes.md`" in line and "orchard-guide" not in line and blind.findings() == []


def test_the_reads_of_a_blind_task_hold_each_place_of_a_part(blind):
    file = blind.run.root / "docs" / "two.md"
    file.write_text("# Two\n\n## Rows\n\na\n\n## Other\n\nb\n\n## Rows\n\nc\n", encoding="utf-8")
    blind.step(reads=[{"path": "docs/two.md", "part": "## Rows", "for": "The rows"}])
    blind.add("Read `docs/two.md`, the part `## Rows`.")
    line = line_of(blind.prompt(), "Files you may read:")
    assert "`docs/two.md:3-6`" in line and "`docs/two.md:11-13`" in line and blind.findings() == []


@pytest.mark.parametrize("path", ["/gone/planwise/1.0", ""])
def test_a_blind_task_without_a_plugin_root_that_exists(blind, path):
    config = blind.run.root / "planwise" / "config.yaml"
    config.write_text(re.sub(r"(?m)^plugin_root:[^\r\n]*", f"plugin_root: '{path}'", config.read_text(encoding="utf-8")), encoding="utf-8")
    assert "plugin_root" in empty(blind.run, "plugin_root", task=blind.task)
    assert "the folder of this script" in blind.run.prompt()


def test_a_plugin_root_below_the_home_folder(blind, monkeypatch):
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(blind.run.root))
    (blind.run.root / "plug").mkdir()
    config = blind.run.root / "planwise" / "config.yaml"
    config.write_text(re.sub(r"(?m)^plugin_root:[^\r\n]*", "plugin_root: ~/plug", config.read_text(encoding="utf-8")), encoding="utf-8")
    assert f"Plugin root:      {(blind.run.root / 'plug').as_posix()}" in blind.prompt() and blind.findings() == []
    assert f"Plugin root:      {(blind.run.root / 'plug').as_posix()}  (from " in blind.run.prompt()


def test_a_blind_task_with_ids_exits_1(blind):
    code, _out, err = blind.run.call(task=blind.task, with_ids=FIRST)
    assert code == 1 and "blind" in err and "--with" in err


def test_a_blind_task_with_two_census_values_passes(blind):
    blind.step(text="Describe {fact:aa} and {fact:bb}.")
    blind.run.edit(lambda data: data["plan"]["facts"].extend({"id": name, "kind": "value", "command": f"wc -l docs/{name}.md"} for name in ("aa", "bb")))
    for name, value in (("aa", 501), ("bb", 602)):
        blind.run.record(f"- CENSUS `{name}` = {value} (scaffold 1; x at abc; 2030-01-15)")
    blind.add("Count {census:aa} and {census:bb}. Describe both.")
    assert line_of(blind.prompt(), "Census:") == "Census:           aa=501; bb=602" and blind.findings() == []


def test_a_withheld_value_leaves_the_census_line(blind):
    blind.step(text="Describe {fact:ref_count} and {fact:crates}.")
    blind.run.edit(lambda data: data["plan"]["facts"].append({"id": "crates", "kind": "value", "command": "wc -l docs/index-notes.md"}))
    blind.run.record("- CENSUS `crates` = 512 (scaffold 1; x at abc; 2030-01-15)")
    blind.add("Count {census:crates} crates.")
    text = blind.prompt()
    assert line_of(text, "Census:") == "Census:           crates=512"
    assert SECRET not in text


@pytest.mark.parametrize("words", [" step 1", ", step 1", ": step 1", "", " (step 1)"])
def test_the_result_of_a_withheld_task_leaves_the_census_line(blind, words):
    blind.run.edit(lambda data: data["plan"]["facts"].append({"id": "parsed", "kind": "value", "made_by": f"{FIRST}{words}"}))
    blind.step(text="Describe {fact:parsed}.")
    blind.run.record(f"- CONSUMES `parsed` = 733 (producer {FIRST})")
    blind.add("Count {census:parsed} rows.")
    text = blind.prompt()
    assert "733" not in text and line_of(text, "Census:") is None


@pytest.mark.parametrize(("slot", "change"), [
    ("branches", lambda blind: blind.step(if_fails=f"Keep the {SECRET} rows")),
    ("branches", lambda blind: blind.step(if_fails="Keep the 4,127 rows")),
    ("permitted", lambda blind: blind.step(runs=[{"command": f"head -{SECRET} docs/index-notes.md"}])),
    ("out_of_scope", lambda blind: blind.set(untouched=[{"path": f"docs/{SECRET}/", "why": "It stays"}])),
    ("stop", lambda blind: blind.set(steps=[{"number": 1, "text": "A"}, {"number": 2, "text": "B"}], stops=[{"after_step": 1, "leaves": f"A list of {SECRET} rows"}]))])
def test_a_withheld_value_in_a_field_stops_the_prompt(blind, slot, change):
    change(blind)
    line = empty(blind.run, slot, task=blind.task)
    assert "census:ref_count" in line and SECRET not in line


def test_a_withheld_value_with_backticks_stops_the_prompt(blind):
    blind.run.edit(lambda data: data["plan"]["facts"][-1].update(value="`plum cake`"))
    blind.step(if_fails="Keep the `plum cake` rows")
    line = empty(blind.run, "branches", task=blind.task)
    assert "census:ref_count" in line and "plum" not in line


@pytest.mark.parametrize("value", ["01", "02", "an orchard"])
def test_a_withheld_value_that_stands_in_an_id_or_a_path_of_the_header(run, value):
    blind = Blind(run, "census:rows")
    run.record(f"- CENSUS `rows` = {value} (scaffold 2; x at abc; 2030-01-15)")
    assert blind.prompt() and blind.findings() == []


def accept(run, entry):
    text = run.recovery.read_text(encoding="utf-8")
    assert text.count("\n## Scope-Expansion Decisions") == 1
    run.recovery.write_text(re.sub(r"(?m)^(## Scope-Expansion Decisions[^\r\n]*)$", lambda line: f"{line[1]}\n\nBLIND-ACCEPT {SECOND} {entry}\n", text), encoding="utf-8")


def test_a_withheld_value_that_is_the_word_none(run):
    blind = Blind(run, "census:rows")
    run.record("- CENSUS `rows` = none (scaffold 2; x at abc; 2030-01-15)")
    assert f"`BLIND-ACCEPT {SECOND} census:rows`" in empty(run, "blind", task=blind.task)
    accept(run, "census:rows")
    assert "Dispatched with:  none" in blind.prompt() and blind.findings() == []
    blind.step(if_fails="The rows are none")
    assert "census:rows" in empty(run, "branches", task=blind.task)


def test_a_withheld_value_under_another_name_stops_the_prompt(blind):
    blind.run.edit(lambda data: data["plan"]["facts"].append({"id": "crates", "kind": "value", "command": "wc -l docs/index-notes.md"}))
    blind.step(text="Describe {fact:crates}.")
    blind.add("Count {census:crates} crates.")
    blind.run.record(f"- CENSUS `crates` = {SECRET} (scaffold 1; x at abc; 2030-01-15)")
    assert "census:ref_count" in empty(blind.run, "census", task=blind.task)


def test_a_short_withheld_number_meets_no_step_number(run):
    blind = Blind(run, "census:rows")
    run.record("- CENSUS `rows` = 1 (scaffold 2; x at abc; 2030-01-15)")
    blind.prompt()
    blind.step(if_fails="Keep 1 row")
    assert "census:rows" in empty(run, "branches", task=blind.task)


@pytest.mark.parametrize("where", ["recovery", "header"])
def test_ids_beside_a_task_that_another_file_makes_blind_exit_1(run, where):
    if where == "recovery":
        run.recovery.write_text(f"{run.recovery.read_text(encoding='utf-8')}\nBLIND {SECOND} = 01\n", encoding="utf-8")
    else:
        file = run.plan / INDEX
        file.write_text(re.sub(r"(?m)^\*\*Review:\*\*", "**Blind To:** 01\n**Review:**", file.read_text(encoding="utf-8")), encoding="utf-8")
    code, _out, err = run.call(task=run.plan / INDEX, with_ids=FIRST)
    assert code == 1 and "is blind to 01, so it runs alone" in err


def test_a_declaration_of_the_recovery_file_makes_a_task_blind(run):
    run.recovery.write_text(f"{run.recovery.read_text(encoding='utf-8')}\nBLIND {SECOND} = 01\n", encoding="utf-8")
    config = run.root / "planwise" / "config.yaml"
    config.write_text(f"{config.read_text(encoding='utf-8')}plugin_root: '{ROOT.as_posix()}'\n", encoding="utf-8")
    text = run.prompt(task=run.plan / INDEX)
    assert "This task must stay blind to: 01." in text and "SEQUENTIAL DISPATCH" not in text


@pytest.mark.parametrize("words", [None, ("sound", "rotten")])
def test_the_answer_of_a_control_never_appears(run, words):
    verdict = {"name": "crate state", "words": "{fact:states}", "evidence": ["docs/orchard-guide.md"], "recompute": "Read the crate again",
               "controls": [{"item": "crate 7", "answer": "rotten"}, {"item": "crate 9", "answer": "sound"}]}
    if words:
        run.edit(lambda data: (data["plan"].setdefault("facts", []).append({"id": "states", "kind": "words", "outcomes": [{"value": word, "then": "-"} for word in words]}),
                               data["session"]["tasks"][0]["criteria"][1].update(outcomes=[{"value": word, "then": "Go on"} for word in words])))
    run.set(verdicts=[verdict])
    text = run.prompt()
    assert "rotten" not in text and "sound" not in text and "crate 7" not in text
    run.edit(lambda data: data["session"]["tasks"][0]["steps"][1].update(if_fails="Crate state: crate 7 is rotten"))
    line = empty(run, "branches")
    assert "control" in line and "rotten" not in line


def test_the_answer_of_a_control_with_backticks_never_appears(run):
    run.set(verdicts=[{"name": "the file", "evidence": ["docs/orchard-guide.md"], "recompute": "Look again", "controls": [{"item": "row nine", "answer": "`src/a.py`"}]}])
    for text in ("Row nine is `src/a.py`, so stop", "Row nine is src/a.py"):
        run.edit(lambda data, text=text: data["session"]["tasks"][0]["steps"][1].update(if_fails=text))
        assert "control" in empty(run, "branches")


def test_a_control_whose_answer_is_a_small_number(run):
    controls = [{"item": "crate 7", "answer": "2"}, {"item": "crate 9", "answer": "1"}]
    run.set(verdicts=[{"name": "rotten rows", "evidence": ["docs/orchard-guide.md"], "recompute": "Count the crate again", "controls": controls}])
    text = run.prompt()
    assert "Step 1: launches" in text and "Step 2: launches" in text and "crate 7" not in text
    run.edit(lambda data: data["session"]["tasks"][0]["steps"][1].update(if_fails="Remember that crate 7 has 2 rows"))
    line = empty(run, "branches")
    assert "control" in line and "crate" not in line


# ---------------------------------------------------------------- the lookup

@pytest.mark.skipif(os.name != "nt", reason="only the shells of Windows write in a code page")
@pytest.mark.parametrize("shell", ["cmd", "powershell", "pwsh", "bash"])
def test_a_path_with_letters_of_another_alphabet(tmp_path, monkeypatch, shell):
    if shell != "bash" and shutil.which(shell) is None:
        pytest.skip(f"this machine has no {shell}")
    folder = tmp_path / "Jos\u00e9 \u0142"
    folder.mkdir()
    (folder / "zpress.exe").write_bytes(b"MZ")
    monkeypatch.setenv("PATH", f"{folder}{os.pathsep}{os.environ['PATH']}")
    path = spawn_clauses.ask_shell("zpress", tmp_path, shell)
    assert path and "Jos\u00e9 \u0142" in path


def test_a_shell_finds_no_name_that_does_not_exist():
    assert spawn_clauses.ask_shell("no-such-program-of-the-orchard", Path.cwd(), "bash") is None
    assert spawn_clauses.ask_shell("ls", Path.cwd(), "no-such-shell-of-the-orchard") is None


@pytest.mark.skipif(shutil.which("powershell") is None and shutil.which("pwsh") is None, reason="this machine has no PowerShell")
def test_powershell_finds_a_program_and_prints_it_again():
    shell = "powershell" if shutil.which("powershell") else "pwsh"
    path = spawn_clauses.ask_shell("git", Path.cwd(), shell)
    assert path and Path(path).is_file()


def test_the_fields_copy_stays_as_it_was(run, found):
    runs(run, {"command": "ruff check src", "tool": "ruff 0.15.2", "folder": "src"})
    before = json.loads(run.copy.read_text(encoding="utf-8"))
    run.prompt()
    assert json.loads(run.copy.read_text(encoding="utf-8")) == before
