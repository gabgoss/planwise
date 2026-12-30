"""Tests for scripts/render_waits.py: the check that new code has a caller, and the way in which a runner waits for a long command."""

import re
import subprocess
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
SCRIPTS = Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import render_waits as rw
import scaffold_plan as sp
from test_plan_fields import Sample, _commit, _git
from test_render_checks import blocks, render, section
from test_render_rows import INDEX, PARSE, REPORT, make_meta, pairs_of
from test_scaffold_plan import TEMPLATES, make_spec

CODE = "src/orchard/parse.py"
CALLER = 'python -B "{plugin_root}/scripts/check_symbol_callers.py" --repo . --base {base} --production src/orchard -- src/orchard/parse.py'
BUILD = "python tools/build.py --all"
EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
LONG = "Commands above five minutes: "


@pytest.fixture
def sample(tmp_path):
    return Sample(tmp_path)


def wire(sample, *entries, **more):
    sample.task["changes"][0].update(wired_at=list(entries), **more)
    return sample


def caller_rows(files, rel=PARSE):
    return [(command, note) for command, note in blocks(files, rel)["After"] if note.startswith("# callers")]


def told(files, rel=PARSE):
    return [line for line in section(files, rel) if line.startswith(("Callers", "- callers"))]


# ---- the callers of new code

def test_the_task_that_wires_a_new_name_checks_its_caller(sample):
    files = render(sample)
    (command, note), = caller_rows(files)
    assert command == CALLER
    assert '→ expect not "ZERO function parse_rows (", has "added symbols scanned"; ' in note and "exit 0" not in note and "base: the base commit of the session" in note
    assert told(files) == []
    assert not any("check_symbol_callers" in command for command, _note in blocks(files)["Before"])


def test_a_task_that_only_defines_a_name_names_the_task_that_calls_it(sample):
    files = render(wire(sample, "QZX-S01-01-02 src/orchard/index.py index_rows"))
    assert caller_rows(files) == []
    assert told(files) == ["Callers: this task only defines `parse_rows`. QZX-S01-01-02 adds the call in `src/orchard/index.py` and checks it."]
    assert [command for command, _note in caller_rows(files, INDEX)] == [CALLER]


def test_a_name_without_a_caller_prints_its_reason_and_no_command(sample):
    files = render(wire(sample, "none, a user calls it\nfrom a | shell"))
    assert caller_rows(files) == [] and caller_rows(files, INDEX) == []
    assert told(files) == ["Callers: nothing calls `parse_rows`, because a user calls it from a | shell"]


def test_a_task_of_a_later_session_checks_from_the_commit_of_the_session_that_defines_the_name(sample):
    (_command, note), = caller_rows(render(wire(sample, "QZX-S01-02-01 src/orchard/index.py index_rows")), REPORT)
    assert "base: the base commit of the session QZX-S01-01, which defines the name" in note


def test_a_file_with_a_name_that_waits_for_its_caller_is_judged_by_the_wired_name(sample):
    first = sample.task["changes"][0]
    sample.task["changes"].append({**first, "new": "drop_rows(text)", "wired_at": ["none, a later plan calls it"]})
    (_command, note), = caller_rows(render(sample))
    assert '→ expect not "ZERO function parse_rows ("' in note and "exit 0" not in note


@pytest.mark.parametrize("new", ["class Row:", "LIMIT = 4", "Row"])
def test_a_name_that_the_script_cannot_see_gets_a_look_at_its_caller(sample, new):
    files = render(wire(sample, "src/orchard/index.py index_rows", new=new))
    assert caller_rows(files) == []
    line, = told(files)
    assert re.match(r"- callers 1 · runner · invariant: Look for a call of `\w+` in `src/orchard/index.py`", line)


def test_the_ids_of_a_meta_plan_stand_as_its_files_print_them(sample):
    wire(sample, "QZX-S01-01-02 src/orchard/index.py index_rows")
    make_meta(sample)
    files = render(sample)
    rel = next(rel for rel in files if "S01-01-01" in rel)
    assert "QZX-S01-01-02 adds the call" in told(files, rel)[0]


def test_an_entry_that_names_only_a_task_searches_the_folders_of_its_outputs(sample):
    (command, _note), = caller_rows(render(wire(sample, "QZX-S01-01-02")), INDEX)
    assert "--production docs --production src/orchard -- src/orchard/parse.py" in command


@pytest.mark.parametrize("wrong", [None, 7, "text", "  ", [], [7, None], [""], {"a": 1}])
@pytest.mark.parametrize("key", ["wired_at", "home", "new"])
def test_a_change_of_a_wrong_form_ends_in_no_traceback(sample, key, wrong):
    spec, _errors = sample.derived()
    session = spec["sprints"][0]["sessions"][0]
    session["tasks"][0]["changes"][0][key] = wrong
    from render_acceptance import _task_env
    from render_checks import up_of
    from render_readers import session_env
    env = session_env(spec, spec["sprints"][0], session, sample.root)
    env = _task_env(env, env.session["tasks"][0], session["tasks"][0])
    assert isinstance(rw.caller_checks(env, up_of(env)), list)


def test_a_change_without_a_name_expects_that_each_new_name_has_a_caller(sample):
    (_command, note), = caller_rows(render(wire(sample, "src/orchard/index.py index_rows", new="The parser strips each row.")))
    assert "→ expect exit 0; " in note


def test_a_change_without_a_name_stands_apart_from_one_with_a_name(sample):
    first = sample.task["changes"][0]
    sample.task["changes"].append({**first, "new": "The parser strips each row."})
    notes = [note for _command, note in caller_rows(render(sample))]
    assert ['expect not "ZERO function parse_rows ("' in note for note in notes] == [True, False] and "→ expect exit 0; " in notes[1]


@pytest.mark.parametrize("head, body, is_called", [
    ("text", "", True), ("text", "", False), ("text, strict=False", "", True), ("text, strict=False", "", False), ("text", "    text = {}.get('row_name')\n", True)])
def test_the_printed_command_tells_a_called_name_from_an_uncalled_one(sample, head, body, is_called):
    (command, note), = caller_rows(render(sample))
    wanted = re.search(r'expect not "([^"]+)"', note)[1]
    _commit(sample)
    base = subprocess.run(["git", "-C", str(sample.root), "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
    (sample.root / CODE).write_text(f"def parse_rows({head}):\n{body}    return _cells(text)\n\n\ndef _cells(text):\n    return text\n", encoding="utf-8")
    (sample.root / "src/orchard/index.py").write_text(
        f"from orchard.parse import x\n{'print(parse_rows(1))' if is_called else ''}\n", encoding="utf-8")
    (sample.root / "tests/test_parse.py").write_text("import parse\nparse.parse_rows(1)\n", encoding="utf-8")
    words = command.replace("{plugin_root}", SCRIPTS.parent.as_posix()).replace("{base}", base).replace('"', "").split()
    ran = subprocess.run([sys.executable, *words[1:]], cwd=sample.root, capture_output=True, text=True, check=False)
    assert ran.returncode in (0, 1) and "added symbols scanned" in ran.stdout, ran.stdout + ran.stderr
    assert (wanted not in ran.stdout) is is_called, ran.stdout


def test_a_name_in_another_repository_is_checked_there(sample):
    press = sample.root / "vendor" / "press"
    (press / "src").mkdir(parents=True)
    _git(press, "init", "-q")
    (press / "src/use.py").write_text("x = 1\n", encoding="utf-8")
    sample.spec["sprints"][0]["sessions"][0]["tasks"][0]["outputs"][0]["path"] = "vendor/press/src/rows.py"
    sample.task["outputs"][0]["path"] = "vendor/press/src/rows.py"
    wire(sample, "vendor/press/src/use.py main", home=["vendor/press/src/rows.py"])
    (command, note), = caller_rows(render(sample))
    assert "--repo vendor/press --base {base} --production src -- src/rows.py" in command
    assert "base: the base commit of vendor/press" in note


@pytest.mark.parametrize("entry", ["src/orchard/index.py index_rows", "QZX-S01-01-01"])
def test_a_change_in_two_repositories_has_a_command_for_each_one(sample, entry):
    press = sample.root / "vendor" / "press"
    (press / "src").mkdir(parents=True)
    _git(press, "init", "-q")
    (press / "src/rows.py").write_text("x = 1\n", encoding="utf-8")
    sample.spec["sprints"][0]["sessions"][0]["tasks"][0]["outputs"][1]["path"] = "vendor/press/src/rows.py"
    sample.task["outputs"][1]["path"] = "vendor/press/src/rows.py"
    rows = caller_rows(render(wire(sample, entry, home=[CODE, "vendor/press/src/rows.py"])))
    assert [re.search(r"--repo (\S+) .* -- (.*)", command).groups() for command, _note in rows] == [(".", CODE), ("vendor/press", "src/rows.py")]
    assert ["base: the base commit of vendor/press" in note for _command, note in rows] == [False, True]
    assert all('not "ZERO function parse_rows ("' in note for _command, note in rows)
    (press / "src/rows.py").write_text("def parse_rows(text):\n    return text\n", encoding="utf-8")
    _git(press, "add", "-A")
    command = rows[1][0].replace("{plugin_root}", SCRIPTS.parent.as_posix()).replace("{base}", EMPTY_TREE).replace('"', "").split()
    seen = []
    for call in ("import rows\n", "import rows\nprint(rows.parse_rows(1))\n"):
        (sample.root / CODE).write_text(call, encoding="utf-8")
        (sample.root / "src/orchard/index.py").write_text(call, encoding="utf-8")
        ran = subprocess.run([sys.executable, *command[1:]], cwd=sample.root, capture_output=True, text=True, check=False)
        assert "added symbols scanned" in ran.stdout, ran.stdout + ran.stderr
        seen.append("ZERO function parse_rows (" in ran.stdout)
    assert seen == [True, False]


# ---- a long command

def check(command=BUILD, minutes=8, **more):
    return {"command": command, "expect": ["exit 0"], "fails_on": "a broken file", **({} if minutes is None else {"minutes": minutes}), **more}


def steps_in(files, rel=PARSE):
    return "\n".join(dict(pairs_of(files[rel]))["steps"])


def test_a_long_check_has_a_timeout_and_one_recipe(sample):
    sample.task["criteria"][0]["checks"] = [check()]
    sample.task["criteria"][1]["checks"].append(check("python tools/scan.py", 6))
    files = render(sample)
    text = "\n".join(section(files))
    assert text.count(LONG) == 1
    assert "C1.1 (about 8 minutes, timeout 600000 ms" in text and "C2.2 (about 6 minutes, timeout 600000 ms" in text
    assert "Poll" in text and "every 60 to 90 s" in text and "two polls" in text
    note = next(note for command, note in blocks(files)["After"] if command == BUILD)
    assert note.endswith("; timeout: 600000 ms") and "→ expect exit 0" in note


@pytest.mark.parametrize("minutes", [None, 5, "4 to 5 minutes", True])
def test_a_command_of_five_minutes_gets_no_recipe(sample, minutes):
    sample.task["criteria"][0]["checks"] = [check(minutes=minutes)]
    text = render(sample)[PARSE]
    assert LONG not in text and "timeout: " not in "\n".join(note for _command, note in blocks({PARSE: text})["After"])


@pytest.mark.parametrize("minutes, timeout", [(5.5, 600000), (6, 600000), (240, 600000), ("about 12 minutes", 600000)])
def test_the_timeout_is_twice_the_duration_up_to_the_limit(minutes, timeout):
    assert rw.timeout_of(rw.minutes_of(minutes, {"plan": {}})) == timeout


def test_two_checks_with_one_long_command_run_it_once(sample):
    sample.task["criteria"][0]["checks"] = [check(minutes=6), check(minutes=6, expect=['has "done"'])]
    files = render(sample)
    for name in ("Before", "After"):
        assert [command for command, _note in blocks(files)[name]].count(BUILD) == 1, name
    lines = [line for line in section(files) if line.startswith("- C1.2 · runner · invariant: ")]
    assert len(lines) == 2
    assert all("saved output of C1.1" in line and 'expect has "done"' in line and "-C1.1.log`" in line for line in lines)


@pytest.mark.parametrize("change", [
    {"minutes": None}, {"command": "python tools/build.py --some"}, {"folder": "docs"}, {"owner": "orchestrator"}])
def test_only_equal_long_commands_share_a_run(sample, change):
    first, second = check(minutes=6), {**check(minutes=6), **change}
    if change == {"minutes": None}:
        first, second = check(minutes=5), check(minutes=5)
    sample.task["criteria"][0]["checks"] = [first, second]
    assert len([note for _command, note in blocks(render(sample))["After"] if note.startswith("# C1.")]) == 2


def runs(sample, *steps):
    """The first task with these steps. A step is the list of its runs."""
    sample.task["steps"] = [{"text": f"Do part {n}.", "runs": rows} for n, rows in enumerate(steps, 1)]
    for part in sample.task["outputs"][1]["holds"]:
        part["from"] = "step 1"
    return sample


def test_a_step_reads_the_saved_output_of_an_earlier_one(sample):
    runs(sample, [], [{"command": BUILD, "minutes": 6}], [{"command": BUILD, "minutes": 6, "expect": ["exit 0"]}])
    files = render(sample)
    text = steps_in(files)
    assert text.count(BUILD) == 1
    assert "read the saved output of step 2 in `/tmp/QZX-S01-01-01-step-2.log`" in text and text.rstrip().find("→ expect exit 0") > 0
    assert BUILD not in [command for command, _note in blocks(files)["After"]]


def test_a_changed_output_between_two_equal_commands_makes_both_run(sample):
    runs(sample, [{"command": BUILD, "minutes": 6}], [], [{"command": BUILD, "minutes": 6}])
    sample.task["outputs"][1]["holds"][0]["from"] = "step 2"
    text = steps_in(render(sample))
    assert text.count(BUILD) == 2 and "saved output of step 1" not in text


def test_a_step_with_an_effect_between_two_equal_commands_makes_both_run(sample):
    runs(sample, [], [{"command": BUILD, "minutes": 6}], [{"command": "python tools/load.py"}], [{"command": BUILD, "minutes": 6}])
    sample.task["effects"] = [{"step": 3, "kind": "writes data", "target": "the ledger"}]
    assert steps_in(render(sample)).count(BUILD) == 2


def test_a_check_with_the_command_of_the_last_step_reads_its_output(sample):
    runs(sample, [], [{"command": BUILD, "minutes": 6}])
    sample.task["criteria"][0]["checks"] = [check(minutes=6)]
    files = render(sample)
    assert BUILD in [command for command, _note in blocks(files)["Before"]]
    assert BUILD not in [command for command, _note in blocks(files)["After"]]
    assert any(line.startswith("- C1.1 · runner · ") and "saved output of step 2" in line for line in section(files))


def test_a_run_that_repeats_its_command_is_no_reader(sample):
    runs(sample, [], [{"command": BUILD, "minutes": 6}], [{"command": BUILD, "minutes": 6, "times": 3}])
    assert steps_in(render(sample)).count(BUILD) == 2


@pytest.mark.parametrize("repeats, starts", [(5, True), (1, False)])
def test_a_check_that_repeats_its_command_is_no_reader(sample, repeats, starts):
    runs(sample, [], [{"command": BUILD, "minutes": 6}])
    sample.task["criteria"][0]["checks"] = [check(minutes=6, repeats=repeats, record_rule="each run passes")]
    files = render(sample)
    assert (BUILD in [command for command, _note in blocks(files)["After"]]) is starts
    assert any("saved output of step 2" in line for line in section(files)) is not starts


@pytest.mark.parametrize("between, starts", [([{"command": "python tools/fix.py"}], 2), ([], 1), ([{"command": BUILD, "minutes": 6}], 1),
                                             ([{"command": BUILD, "minutes": 6, "folder": "docs"}], 3)])
def test_a_command_between_two_equal_runs_of_one_step_makes_both_run(sample, between, starts):
    runs(sample, [], [{"command": BUILD, "minutes": 6}, *between, {"command": BUILD, "minutes": 6}])
    text = steps_in(render(sample))
    assert text.count(BUILD) == starts
    assert ("read the saved output of step 2 run 1" in text) is (starts == 1)


def test_a_third_equal_run_reads_the_one_behind_the_command_between(sample):
    long = {"command": BUILD, "minutes": 6}
    runs(sample, [], [long, {"command": "python tools/fix.py"}, long, long])
    text = steps_in(render(sample))
    assert text.count(BUILD) == 2 and "saved output of step 2 run 3" in text and "saved output of step 2 run 1" not in text


def test_the_checks_of_a_shared_long_command_stay_in_the_list_of_the_criteria(sample):
    runs(sample, [], [{"command": BUILD, "minutes": 6, "expect": ["exit 0"]}])
    assert "step 2" in next(line for line in dict(pairs_of(render(sample)[PARSE]))["criteria"] if "the build adds" in line)


def test_a_plan_of_version_1_gets_no_line():
    files = sp.render_all(make_spec(), TEMPLATES, fields=make_spec())[0]
    assert not any(word in text for text in files.values() for word in ("check_symbol_callers", LONG))
