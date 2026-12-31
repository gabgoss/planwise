"""Tests for scripts/render_closing.py: the Write-Set rows of the files that closing a session changes."""

import os
import re
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.dont_write_bytecode = True
SCRIPTS = Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import render_closing as rcl
import scaffold_plan as sp
from test_plan_fields import Sample
from test_render_rows import MASTER, PLAN, SPRINT_PLAN, line_of, render_2, table_under
from test_scaffold_plan import TEMPLATES, make_spec

BELOW = PLAN.as_posix()


@pytest.fixture
def sample(tmp_path):
    return Sample(tmp_path)


def config_of(sample, **project):
    """The config of the sample as `config_loader` gives it."""
    root = sample.root / "planwise"
    return {"project": project, "_plans_dir": root / "Plans", "_plans_index": root / "Plans/00-Index-Plans.md", "_backlog_dir": root / "Backlog",
            "_archive_dir": root / "Backlog/Archive", "_index_path": root / "Backlog/00-Index-Backlog.md", "_lessons_dir": None, "_lessons_index": None}


def closing(files, session="QZX-S01-01"):
    """{path: the row} of one close."""
    rows = [row for row in table_under(files[SPRINT_PLAN], "| Path | Task |") if row[1] == f"closeout {session}"]
    return {re.match(r"`([^`]+)`", row[0])[1]: row for row in rows}


def item_12(sample):
    """The plan closes the backlog item 12."""
    folder = sample.root / "planwise/Backlog"
    folder.mkdir(parents=True)
    (folder / "BB-012-CountCrates.md").write_text("# BB-012\n\n**Status:** PLANNING\n", encoding="utf-8")
    sample.spec["resolves"] = "BB-012"


def render(sample, config=None):
    import plan_fields as pf
    spec, _errors = sample.derived()
    return sp.render_all(pf.to_core(spec, sample.root), TEMPLATES, project_root=sample.root, plan_dir=sample.root / PLAN, fields=spec, config=config)[0]


def test_each_session_lists_its_own_files_and_the_shared_ones(sample):
    files = render_2(sample, config=config_of(sample))[1]
    first, second = closing(files), closing(files, "QZX-S01-02")
    folder = f"{BELOW}/Sprint-01-LedgerCore/Session-01-ReadPath"
    assert list(first) == [f"{folder}/QZX-S01-01-Orchestration.md", f"{folder}/QZX-S01-01-Recovery.md", f"{folder}/Outputs/QZX-S01-01-Summary.md",
                           f"{BELOW}/{SPRINT_PLAN}", f"{BELOW}/{MASTER}", "planwise/Plans/00-Index-Plans.md"]
    # Two sessions that close at the same time show the files that both change.
    assert set(first) & set(second) == {f"{BELOW}/{SPRINT_PLAN}", f"{BELOW}/{MASTER}", "planwise/Plans/00-Index-Plans.md"}
    assert first[f"{folder}/Outputs/QZX-S01-01-Summary.md"][3] == "create" and first[f"{BELOW}/{MASTER}"][3] == "edit"


def test_the_last_session_lists_the_items_that_the_plan_closes(sample):
    item_12(sample)
    files = render(sample, config_of(sample))
    item, index = "planwise/Backlog/BB-012-CountCrates.md", "planwise/Backlog/00-Index-Backlog.md"
    assert {item, index} <= set(closing(files, "QZX-S01-02")) and not {item, index} & set(closing(files))


@pytest.mark.parametrize("resolves", ["none", "none because BB-012 stays open", "n/a", "the open rows"])
def test_a_plan_that_closes_no_item_lists_none(sample, resolves):
    sample.spec["resolves"] = resolves
    assert not any("Backlog" in path for path in closing(render(sample, config_of(sample)), "QZX-S01-02"))


def test_an_item_that_no_folder_holds_stands_with_its_id(sample):
    sample.spec["resolves"] = "BB-977"
    assert "planwise/Backlog/BB-977.md" in closing(render(sample, config_of(sample)), "QZX-S01-02")


def test_a_project_with_lessons_lists_their_index_with_its_condition(sample):
    config = {**config_of(sample), "_lessons_dir": sample.root / "planwise/Lessons", "_lessons_index": sample.root / "planwise/Lessons/00-Index.md"}
    assert "when: " in closing(render_2(sample, config=config)[1])["planwise/Lessons/00-Index.md"][0]


def test_the_closing_rows_change_no_total_and_no_share(sample, monkeypatch):
    with_rows = render_2(sample)[1]
    monkeypatch.setattr("scaffold_render.closing_rows", lambda env, header: [])
    without = render_2(sample)[1]
    assert closing(with_rows) and not closing(without)
    assert line_of(with_rows[MASTER], "**Write-set total:**") == line_of(without[MASTER], "**Write-set total:**")
    assert {rel: text for rel, text in with_rows.items() if rel != SPRINT_PLAN} == {rel: text for rel, text in without.items() if rel != SPRINT_PLAN}
    assert [row for row in table_under(with_rows[SPRINT_PLAN], "| Path | Task |") if not row[1].startswith("closeout ")] == table_under(without[SPRINT_PLAN], "| Path | Task |")


def test_the_size_of_a_file_that_stands_comes_from_the_disk(sample):
    path = sample.root / PLAN / MASTER
    assert closing(render_2(sample)[1])[f"{BELOW}/{MASTER}"][-2:] == ["0.0", "~0.0K"]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"A crate.\n" * 1000)
    assert closing(render_2(sample)[1])[f"{BELOW}/{MASTER}"][-2] == "8.8"


def test_a_session_of_version_1_has_no_closing_row():
    text = next(text for rel, text in sp.render_all(make_spec(), TEMPLATES, fields=make_spec())[0].items() if rel.endswith("Sprint-Plan.md"))
    assert "closeout" not in text


def test_a_plan_without_a_known_folder_spells_its_files_from_that_folder(sample):
    import plan_fields as pf
    spec = sample.derived()[0]
    files = sp.render_all(pf.to_core(spec, sample.root), TEMPLATES, project_root=sample.root, fields=spec)[0]
    assert MASTER in closing(files) and SPRINT_PLAN in closing(files)


def test_a_session_of_version_2_in_an_old_plan_has_its_rows():
    old = make_spec()
    env = SimpleNamespace(typed_plan=old, spec=old, sprint=old["sprints"][0], config={}, project_root=Path("."), plan_dir=None, task_texts=[])
    header = ["path", "task"]
    assert rcl.closing_rows(env, header) == []
    old["sprints"][0]["sessions"][0]["spec_version"] = 2
    assert len(rcl.closing_rows(env, header)) == 5


def test_a_closing_row_joins_no_total_and_no_pair_of_sprints(sample):
    import lint_execution_input  # noqa: F401 - it binds the names that the module below reads
    import lint_execution_input_plan as lint
    import token_saver_derived as derived
    for rel, text in render(sample, config_of(sample)).items():
        path = sample.root / PLAN / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
    plan = sample.root / PLAN / SPRINT_PLAN
    printed = table_under(plan.read_text(encoding="utf-8"), "| Path | Task |")[1:]
    outputs = [row for row in printed if not row[1].startswith("closeout ")]
    assert outputs and len(outputs) < len(printed)
    assert [row[1] for row in derived._sprint_plan_rows(derived._Buffers(), plan.parent)] == [row[1] for row in outputs]
    held = lint._write_set(lint.core.read_doc(plan))
    assert held and all(tasks for _row, _path, tasks in held) and not any(path.endswith(MASTER) for _row, path, _tasks in held)


def test_a_root_behind_a_link_changes_no_path(sample, tmp_path):
    import plan_fields as pf
    link = tmp_path / "linked"
    if sys.platform == "win32":
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(sample.root)], check=True, capture_output=True)
    else:
        os.symlink(sample.root, link)
    item_12(sample)
    spec = sample.derived()[0]

    def paths(root, plan):
        files = sp.render_all(pf.to_core(spec, root), TEMPLATES, project_root=root, plan_dir=plan / PLAN, fields=spec, config=config_of(sample))[0]
        return list(closing(files, "QZX-S01-02"))

    wanted = paths(sample.root, sample.root)
    assert "planwise/Backlog/BB-012-CountCrates.md" in wanted and not any(path.startswith("..") for path in wanted)
    assert paths(link, sample.root) == paths(sample.root, link) == wanted
