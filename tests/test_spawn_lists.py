"""Tests for scripts/spawn_lists.py: what a runner may write and read, by the fields copy of its task."""

import json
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
