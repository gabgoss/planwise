"""Tests for scripts/spawn_lists.py: what a runner may write and read, by the fields copy of its task."""

import json
import re
import shutil
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import spawn_lists
from render_readers import session_readers
from test_render_rows import INDEX, READ_PATH
from test_spawn_prompt import (  # noqa: F401  -- pytest takes the fixtures `built` and `run` from here
    FIRST,
    SECOND,
    build,
    built_fixture,
    line_of,
    run_fixture,
)

OUTPUTS = f"planwise/Plans/OrchardLedger/{READ_PATH}/Outputs"
OWN = ["docs/parse-notes.md", "src/orchard/parse.py"]


def lists(run, task=None, **more):
    return spawn_lists.task_lists(spawn_lists.open_task(task or run.task, run.root), **more)


def writes(run, **more):
    return [entry["path"] for entry in lists(run, **more)["write"]]


def effect(**more):
    return {"kind": "settings", "step": 1, "target": "conf/app.json", "cost_expected": "none", "control": "ls", **more}


def test_the_log_of_an_effect_may_be_written(run):
    run.set(effects=[effect(log="docs/changes.md", undo="copy it back")])
    assert writes(run) == [*OWN, "docs/changes.md"]
    text = run.prompt()
    assert "`docs/changes.md`" in line_of(text, "Recovery file lists it as PENDING. Files you may write:")
    assert "`docs/changes.md`" in line_of(text, "- **In scope:**")


def test_a_task_without_a_further_source_writes_its_outputs_only(run):
    run.set(effects=[effect()], takes=[{"kind": "number", "name": "rows/table"}], stops=[{"after_step": 1, "leaves": "All rows, e.g. three"}])
    assert writes(run) == OWN


@pytest.mark.parametrize(("log", "path"), [
    ("`docs/changes.md`", "docs/changes.md"), (".\\docs\\changes.md", "docs/changes.md"), ("Outputs/changes.md", f"{OUTPUTS}/changes.md"),
    ("docs/the changes.md", "docs/the changes.md"), ("each row in docs/changes.md.", "docs/changes.md"), ("docs/\u00e4pfel.md", "docs/\u00e4pfel.md")])
def test_each_spelling_of_a_log(run, log, path):
    run.set(effects=[effect(log=log)])
    assert writes(run) == [*OWN, path]


@pytest.mark.parametrize(("undo", "paths"), [
    ("Copy the file, then `cp work/app.bak conf/app.json`", ["work/app.bak"]),
    ("`work/app.bak`, then `cp work/app.bak conf/app.json`", ["work/app.bak"]),
    ("work/app.bak; cp work/app.bak conf/app.json", ["work/app.bak"]),
    ("`Copy-Item -Path work/app.bak -Destination conf/app.json -Force`", ["work/app.bak"]),
    ("`mv 'work/the app.bak' ./conf/app.json`", ["work/the app.bak"]),
    ("`git checkout -- docs/orchard-guide.md`", []),
    ("copy it back", [])])
def test_the_copy_that_undo_restores(run, undo, paths):
    run.set(effects=[effect(undo=undo)])
    assert writes(run) == [*OWN, *paths]


@pytest.mark.parametrize("name", ["work/rows", "work\\rows\\", "./work/rows/"])
def test_the_scratch_folder(run, name):
    run.set(takes=[{"kind": "scratch", "name": name}])
    assert writes(run) == [*OWN, "work/rows/"]


def test_the_files_that_a_stop_leaves(run):
    run.set(stops=[{"after_step": 1, "leaves": "The parser parse.py, `docs/draft.md` and src/orchard/rows.py. Node.js stays"}])
    assert writes(run) == [*OWN, "docs/draft.md", "src/orchard/rows.py"]


def test_an_output_of_a_later_dispatch_stays_in_the_list(run):
    run.set(stops=[{"after_step": 1, "leaves": "docs/parse-notes.md is not there yet"}])
    assert writes(run) == OWN


def outputs(run, *more):
    run.edit(lambda data: data["session"]["tasks"][0]["outputs"].extend(more))
    run.show_outputs()


def test_a_split_output_brings_its_names(run):
    outputs(run, {"path": "docs/log.md", "action": "edit", "split": ["log-Part-1.md", "docs/more/log-2.md"]})
    assert set(writes(run)) == {*OWN, "docs/log.md", "docs/log-Part-1.md", "docs/more/log-2.md"}


def test_a_folder_output_keeps_its_endings(run):
    outputs(run, {"path": "docs/pages/", "action": "create", "endings": [".md", ".txt"]})
    entry = next(entry for entry in lists(run)["write"] if entry["path"] == "docs/pages/")
    assert entry["endings"] == [".md", ".txt"]
    assert "`docs/pages/` (only files that end in .md or .txt)" in run.prompt()


def test_the_section_of_a_shared_output_is_named(run):
    outputs(run, {"path": "docs/log.md", "action": "edit", "section": "## Rows"})
    assert "`docs/log.md` (only the section `## Rows`)" in run.prompt()


@pytest.mark.parametrize("fields", [
    {"stops": [{"after_step": 1, "leaves": "Half of `docs/log.md` and docs/draft.md"}]}, {"effects": [effect(log="docs/log.md"), effect(log="docs/draft.md")]},
    {"stops": [{"after_step": 1, "leaves": "./Docs/Log.md and docs/draft.md"}]}])
def test_a_further_source_keeps_the_section_of_an_output(run, fields):
    outputs(run, {"path": "docs/log.md", "action": "edit", "section": "## Rows"})
    run.set(**fields)
    assert sorted(writes(run)) == sorted([*OWN, "docs/draft.md", "docs/log.md"])
    line = line_of(run.prompt(), "- **In scope:**")
    assert line.count("docs/log.md`") == 1 and "`docs/log.md` (only the section `## Rows`)" in line and "Docs/Log.md" not in line


def test_an_output_in_the_outputs_folder_starts_at_the_project_with_and_without_a_config(run):
    outputs(run, {"path": "Outputs/QZX-S01-01-rows.md", "action": "create"})
    assert f"{OUTPUTS}/QZX-S01-01-rows.md" in writes(run)
    (run.root / "planwise" / "config.yaml").unlink()
    assert set(writes(run)) == {*OWN, f"{OUTPUTS}/QZX-S01-01-rows.md"}


def test_one_file_of_two_sources_stands_once(run):
    run.set(effects=[effect(log="./docs/parse-notes.md"), effect(log="docs/changes.md"), effect(log="docs\\changes.md")])
    assert writes(run) == [*OWN, "docs/changes.md"]


def test_the_recovery_file_only_in_a_sequential_dispatch(run):
    name = run.recovery.relative_to(run.root).as_posix()
    assert name in line_of(run.prompt(), "- **In scope:**")
    assert name not in line_of(run.prompt(with_ids=SECOND), "- **In scope:**")


def state(run, **more):
    folder = run.root / "planwise" / "Plans" / "Plan-Runs"
    folder.mkdir(exist_ok=True)
    orchestration = next(run.task.parent.glob("*-Orchestration.md")).relative_to(run.root).as_posix()
    data = {"phase": "run", "current": {"session": "QZX-S01-01", "orchestration": orchestration}, **more}
    (folder / "20300115-101010.json").write_text(json.dumps(data), encoding="utf-8")


def test_the_candidates_file_only_in_an_auto_run_of_this_session(run):
    name = f"{OUTPUTS}/{FIRST}-Candidates.md"
    assert name not in run.prompt()
    state(run)
    assert name in line_of(run.prompt(), "- **In scope:**")
    assert name in line_of(run.prompt(with_ids=SECOND), "- **In scope:**")
    for more in ({"phase": "done"}, {"current": {"orchestration": "Plans/Other/QZX-S01-01-Orchestration.md"}}, {"current": None}):
        state(run, **more)
        assert name not in run.prompt()


# ---------------------------------------------------------------- the Output line and the copy

def test_a_path_that_only_one_side_names_stops_the_prompt_and_the_lists(run):
    line = re.search(r"(?m)^\*\*Output:\*\* ([^\r\n]*)", run.task.read_text(encoding="utf-8"))[1]
    for value, only, silent in ((f"{line}, `docs/late.md` (create)", ["only the `**Output:**` line", "`docs/late.md`"], "only the fields copy"),
                                ("`docs/parse-notes.md`", ["only the fields copy names `src/orchard/parse.py`"], "only the `**Output:**` line"),
                                ("`docs/parse-notes.md`, `src/orchard/rows.py`", ["`src/orchard/rows.py`, and only the fields copy names `src/orchard/parse.py`"], "docs/parse-notes.md")):
        run.output_line(value)
        for extra in ((), ("--lists",), ("--dry-run",)):
            code, _out, err = run.call(*extra)
            assert code == 1 and err.startswith("EMPTY write_list: ") and all(words in err for words in only) and silent not in err, err
    run.output_line(line)
    assert run.prompt()


@pytest.mark.parametrize(("value", "fields"), [
    ("`docs/parse-notes.md` (edit), `src/orchard/parse.py`, `docs/changes.md`", {"effects": [effect(log="docs/changes.md")]}),
    ("`docs/parse-notes.md`, `src/orchard/parse.py`, `work/rows/one.md`", {"takes": [{"kind": "scratch", "name": "work/rows"}]}),
    ("`Docs/Parse-Notes.md` and `src\\orchard\\parse.py`", {})])
def test_a_path_that_the_runner_may_write_anyway_is_no_difference(run, value, fields):
    run.set(**fields)
    run.output_line(value)
    assert run.prompt()


def test_a_path_that_another_task_got_is_out_of_scope(run):
    run.output_line("`docs/index-notes.md`, `docs/late.md`", task=run.plan / INDEX)
    line = line_of(run.prompt(with_ids=SECOND), "- **Out of scope:**")
    assert "`docs/index-notes.md`" in line and "`docs/late.md`" in line
    assert run.call(task=run.plan / INDEX)[0] == 1


# ---------------------------------------------------------------- the task file

@pytest.mark.parametrize("has_new", [True, False])
def test_an_old_file_with_the_number_of_a_task_gets_no_prompt(run, has_new):
    old = run.task.with_name(f"{FIRST}-Opus-OldName.md")
    old.write_bytes(run.task.read_bytes())
    if not has_new:
        run.task.unlink()
    for extra in ((), ("--lists",), ("--dry-run",)):
        code, _out, err = run.call(*extra, task=old)
        assert code == 2 and old.name in err and (str(run.task) if has_new else f"Use {run.task.name}") in err
    if has_new:
        assert run.call()[0] == 2
        old.unlink()
        assert run.prompt() and run.prompt(task=run.task.parent / ".." / run.task.parent.name / run.task.name)


# ---------------------------------------------------------------- the reads

def test_the_reads_are_those_of_the_session_readers(run):
    for task, name in ((run.task, FIRST), (run.plan / INDEX, SECOND)):
        job = spawn_lists.open_task(task, run.root)
        wanted = {f"{read.path.rstrip('/')}/" if read.folder else read.path for read in session_readers(job.env)[name]}
        found = spawn_lists.task_lists(job)["read"]
        assert {entry["path"] for entry in found} == wanted
        shown = line_of(run.prompt(task=task), "Files you may read:")
        assert {word for k, word in enumerate(shown.split("`")) if k % 2 and not word.startswith("#")} == wanted


def test_the_lines_of_a_part_are_those_of_today(run):
    assert "`docs/orchard-guide.md` lines 3-5 (`## Ledger`)" in run.prompt()
    guide = run.root / "docs" / "orchard-guide.md"
    guide.write_text(f"# First\n\nA new text.\n\n{guide.read_text(encoding='utf-8')}", encoding="utf-8")
    assert "`docs/orchard-guide.md` lines 7-9 (`## Ledger`)" in run.prompt()
    entry = next(entry for entry in lists(run)["read"] if entry["part"])
    assert (entry["part"], entry["lines"]) == ("## Ledger", [7, 9])


@pytest.mark.parametrize("text", ["# Notes\n", None])
def test_a_part_that_is_gone_exits_1(run, text):
    guide = run.root / "docs" / "orchard-guide.md"
    guide.write_text(text, encoding="utf-8") if text else guide.unlink()
    for extra in ((), ("--lists",), ("--dry-run",)):
        code, _out, err = run.call(*extra)
        assert code == 1 and "EMPTY read_list: " in err and "## Ledger" in err


def test_a_part_that_stands_twice_names_both_places(run):
    guide = run.root / "docs" / "orchard-guide.md"
    guide.write_text(f"{guide.read_text(encoding='utf-8')}\n## Ledger\n\nMore.\n", encoding="utf-8")
    assert "`docs/orchard-guide.md` lines 3-6, and again at 7-9 (`## Ledger`)" in run.prompt()


def test_a_part_that_an_earlier_task_still_writes_is_no_fault(run):
    run.edit(lambda data: data["session"]["tasks"][1]["steps"][0]["reads"].append({"path": "docs/parse-notes.md", "part": "## Row Format", "for": "The form"}))
    entry = next(entry for entry in lists(run, run.plan / INDEX)["read"] if entry["part"] == "## Row Format")
    assert entry["lines"] is None
    assert "`docs/parse-notes.md` (`## Row Format`, not written yet)" in run.prompt(task=run.plan / INDEX)


APART = "A command opens the next files, and you never open them: "


def opened(run, task=None):
    return {(entry["path"], entry["part"]): entry["opened_by"] for entry in lists(run, task)["read"]}


def test_the_fields_copy_stands_apart_because_only_a_command_opens_it(run):
    copy = run.copy.relative_to(run.root).as_posix()
    assert opened(run, run.plan / INDEX)[copy, ""] == "command"
    own, _apart, theirs = line_of(run.prompt(task=run.plan / INDEX), "Files you may read:").partition(APART)
    assert f"`{copy}`" in theirs and copy not in own and run.plan.joinpath(INDEX).name in own
    code, out, _err = run.call("--lists", task=run.plan / INDEX)
    assert code == 0 and next(entry for entry in json.loads(out)["read"] if entry["path"] == copy)["opened_by"] == "command"


@pytest.mark.parametrize("first", ["run", "search", "copy"])
def test_a_file_with_both_uses_stays_a_normal_read(run, first):
    reads = [{"path": "docs/rows.md", "use": first, "for": "The count"}]
    (run.root / "docs" / "rows.md").write_text("# Rows\n\n## One\n\nA row.\n", encoding="utf-8")
    run.edit(lambda data: data["session"]["tasks"][0]["steps"][0].update(reads=reads))
    assert opened(run)["docs/rows.md", ""] == "command"
    assert "docs/rows.md" in line_of(run.prompt(), "Files you may read:").partition(APART)[2]
    run.edit(lambda data: data["session"]["tasks"][0]["steps"][1].update(reads=[{"path": "./docs/rows.md", "part": "## One", "for": "The row"}]))
    assert {who for (path, _part), who in opened(run).items() if path == "docs/rows.md"} == {"runner"}
    assert "docs/rows.md" not in line_of(run.prompt(), "Files you may read:").partition(APART)[2]


def test_the_own_outputs_and_the_task_file_are_normal_reads(run):
    found = opened(run)
    assert all(found[path, ""] == "runner" for path in (*OWN, run.task.relative_to(run.root).as_posix()))


def test_a_list_without_a_read_of_a_command_has_one_part():
    entry = {"path": "docs/a.md", "part": "", "lines": None, "again": [], "opened_by": "runner"}
    assert spawn_lists.read_text([entry]) == "`docs/a.md`"
    assert spawn_lists.read_text([{**entry, "opened_by": "command"}]) == f"{APART}`docs/a.md`"


# ---------------------------------------------------------------- the names that the build cuts

LONG = "ParseEachRowOfTheLedgerAndWriteTheNotesAboutItsFormatForReaders"


@pytest.mark.parametrize("caps", ["", "  folder_max: 20\n  file_max: 30\n"])
@pytest.mark.parametrize("cut", ["task", "session", "sprint", "all"])
def test_a_task_opens_and_each_read_exists_whatever_name_the_build_cut(tmp_path, cut, caps):
    def change(plan):
        sprint = plan.spec["sprints"][0]
        places = {"task": sprint["sessions"][0]["tasks"][0], "session": sprint["sessions"][0], "sprint": sprint}
        for place in places if cut == "all" else [cut]:
            places[place]["name"] = LONG
        plan.config_path.write_text(f"{plan.config_path.read_text(encoding='utf-8')}plan_names:\n  path_max: 400\n{caps}", encoding="utf-8")

    plan = build(tmp_path, change)
    files = sorted(plan.out.rglob("QZX-S01-01-0*.md"))
    assert len(files) == 2 and not any(LONG in path.as_posix() for path in files)
    for file in files:
        job = spawn_lists.open_task(file, plan.root)
        reads = [entry["path"] for entry in spawn_lists.task_lists(job)["read"]]
        below = [path for path in reads if path.startswith("planwise/Plans/")]
        assert file.relative_to(plan.root).as_posix() in below
        assert [path for path in below if not (plan.root / path).exists()] == []
        assert set(job.ids.values()) == set(files)
    assert any(path.endswith("-Fields.json") for path in below)  # the second task reads the copy, in the folder of the session


def test_built_spec_changes_no_name_of_the_spec_that_it_takes():
    task = {"number": 1, "name": LONG, "agent": "Sonnet"}
    spec = {"abbrev": "QZX", "sprints": [{"number": 1, "name": LONG, "sessions": [{"number": 1, "name": LONG, "tasks": [task]}]}]}
    before = json.dumps(spec)
    made = spawn_lists.built_spec(spec)["sprints"][0]
    assert json.dumps(spec) == before
    assert all(LONG.startswith(row["name"]) and row["name"] != LONG for row in (made, made["sessions"][0], made["sessions"][0]["tasks"][0]))


# ---------------------------------------------------------------- an old folder beside the new one

# Pairs of an old and a new name. The new one stands in front of the old one or behind it, is a part of it, or holds it. The last pairs are cut by the caps.
PAIRS = [("ReadPath", "ReadPathFast"), ("ReadPathFast", "ReadPath"), ("ReadPath", "Abacus"), ("Abacus", "ReadPath"), ("ReadPath", "Read"),
         (LONG, "ParseEachRow"), ("ParseEachRow", LONG), (LONG, LONG.replace("Readers", "Writers").replace("Ledger", "Book"))]


@pytest.mark.parametrize("level", ["sprint", "session", "task"])
@pytest.mark.parametrize(("old", "new"), PAIRS)
def test_an_old_and_a_new_name_stop_the_prompt_and_the_scan_until_the_old_one_is_gone(tmp_path, capsys, level, old, new):
    import token_saver_derived as tsd
    import token_saver_scan as tss
    import token_saver_writeback as tsw

    def place_of(plan):
        sprint = plan.spec["sprints"][0]
        return {"sprint": sprint, "session": sprint["sessions"][0], "task": sprint["sessions"][0]["tasks"][0]}[level]

    def named(plan):
        place_of(plan)["name"] = old
        plan.config_path.write_text(plan.config_path.read_text(encoding="utf-8") + "context:\n  token_saver: true\nplan_names:\n  path_max: 400\n", encoding="utf-8")

    def scan():
        capsys.readouterr()
        code = tss.main(["--scan", "--plan", str(plan.out), "--config", str(plan.config_path)])
        said = capsys.readouterr()
        return code, said.out + said.err

    plan = build(tmp_path, named)
    before = set(plan.out.rglob("QZX-S01-01-0*.md"))
    place_of(plan)["name"] = new
    plan.files["S01-01"]["tasks"][0]["steps"][0]["text"] = "Write the parser of the new plan."
    plan.capsys = capsys
    plan.run("build")
    added = set(plan.out.rglob("QZX-S01-01-0*.md")) - before
    assert len(added) == (1 if level == "task" else 2)
    fresh, left = (next(path for path in files if path.name.startswith("QZX-S01-01-01")) for files in (added, before))
    both = [str({"sprint": path.parent.parent, "session": path.parent, "task": path}[level]) for path in (fresh, left)]
    for file in (fresh, left):
        with pytest.raises(spawn_lists.DoubleFolder) as stop:
            spawn_lists.open_task(file, plan.root)
        assert all(path in str(stop.value) for path in both)
    code, said = scan()
    assert code == 2 and all(path in said for path in both)
    Path(both[1]).rename(tmp_path / "taken")
    current = set(plan.out.rglob("QZX-S01-01-0*.md"))
    for file in current:
        job = spawn_lists.open_task(file, plan.root)
        paths = [plan.root / entry["path"] for side in spawn_lists.task_lists(job).values() for entry in side if entry["path"].startswith("planwise/Plans/")]
        assert file in paths and all(path.is_relative_to(fresh.parent) for path in paths)
        assert set(job.ids.values()) == current and job.up["folder"] == fresh.parent
        assert "new plan" in json.dumps(job.env.typed_session)
    assert {path for path, _text in tsd._surface_tasks(tsw._Buffers(), fresh.parent)} == current
    code, said = scan()
    assert code == 0 and "Scanned 3 task(s)" in said


def test_the_one_folder_of_another_cap_gives_its_name_when_the_exact_one_is_absent(tmp_path):
    plan = build(tmp_path, lambda plan: plan.spec["sprints"][0]["sessions"][1].update(name="WriteReportAboutRows"))
    exact = next(next(plan.out.glob("Sprint-*")).glob("Session-02-*"))
    spec = {"abbrev": "QZX", "sprints": [{"number": 1, "name": "LedgerCore", "sessions": [{"number": 2, "name": "WriteReportAboutRows", "tasks": []}]}]}

    def name():
        return spawn_lists.built_spec(spec, None, plan.out)["sprints"][0]["sessions"][0]["name"]

    empty = exact.with_name(f"{exact.name[:10]}-Write")
    empty.mkdir()  # a folder without a file of the plan
    assert name() == "WriteReportAboutRows"
    exact = exact.rename(exact.with_name(f"{exact.name[:10]}-WriteReport"))
    assert name() == "WriteReport"
    exact.rename(exact.with_name(f"{exact.name[:10]}-WriteDown"))  # no cut of the name
    assert name() == "WriteReportAboutRows"


def doubled(run, number, name="Session-{:02d}-Zebra"):
    """A second folder for a session of the built plan, as a renamed session leaves one behind."""
    first = next(path for path in (run.plan / READ_PATH).parent.glob(f"Session-{number:02d}-*"))
    second = first.with_name(name.format(number))
    shutil.copytree(first, second)
    return first, second


@pytest.mark.parametrize("extra", [(), ("--lists",), ("--dry-run",)])
@pytest.mark.parametrize("number", [1, 2])
def test_two_folders_of_a_session_stop_the_prompt_until_one_is_gone(run, number, extra):
    """Session 01 is the one of the task, and session 02 another one of the plan."""
    before = run.call(*extra)
    assert before[0] == 0
    first, second = doubled(run, number)
    code, out, err = run.call(*extra)
    assert (code, out) == (2, "") and str(first) in err and str(second) in err and "take it out of the plan folder" in err
    second.rename(run.root / second.name)  # the way out
    assert run.call(*extra) == before


@pytest.mark.parametrize("left", ["nothing", "outputs", "note", "other"])
def test_a_folder_without_a_file_of_the_plan_is_no_second_one(run, left):
    before = run.call("--lists")
    folder = (run.plan / READ_PATH).with_name("Session-01-Zebra")
    (folder / "Outputs").mkdir(parents=True)
    files = {"outputs": "Outputs/QZX-S01-01-Summary.md", "note": "notes.md", "other": "QZX-S01-02-Recovery.md"}
    if left in files:
        (folder / files[left]).write_text("# Text\n", encoding="utf-8")
    assert run.call("--lists") == before


def test_an_old_folder_whose_copy_is_gone_still_counts(run):
    first, second = doubled(run, 1)
    next(second.glob("*-Fields.json")).unlink()
    for task in (run.task, second / run.task.name):
        code, _out, err = run.call(task=task)
        assert code == 2 and str(first) in err and str(second) in err


def test_two_sprint_folders_stop_the_prompt(run):
    sprint = (run.plan / READ_PATH).parent
    shutil.copytree(sprint, sprint.with_name("Sprint-01-Abacus"))
    code, _out, err = run.call()
    assert code == 2 and "Sprint-01-Abacus" in err and sprint.name in err
