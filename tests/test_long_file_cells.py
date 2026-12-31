"""A File cell of any length gets an answer from every reader, also where the file system refuses the name.

Linux raises ENAMETOOLONG for a name above 255 bytes, and Windows reads it as absent. So the tests with
the real file system fail on Linux without the fix, and the tripwire test fails without it on both.
"""

import errno
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))
import dispatch_preflight as dp
import estimate_reconcile as er
import file_checks as fc
import lint_gate_checks_dispatch as dispatch
import lint_gate_checks_plan as plan_checks
import lint_task_file_structure as structure
import token_saver_derived as tsd
import token_saver_scan as tss
import token_saver_writeback as tsw
from simulated_error import simulated_errors

LONG = "x" * 400
CELLS = {
    "one name": f"docs/{LONG}.md",
    "one word": LONG,
    "bare file name": f"{LONG}.md",
    "session output": f"`Outputs/{LONG}.md`",
    "output of the plan": f"`planwise/Plans/P/Outputs/{LONG}.md`",
    "folder": f"docs/{LONG}/",
    "full path": f"{{project_root}}/docs/{LONG}.md",
    "name in a long folder": f"docs/{LONG}/a.md",
    "words behind the path": f"docs/here.md, {LONG}",
    "prose": "the output of " + "word " * 80,
    "note on an absent file": f"docs/new.md ({LONG})",
    "note on a file": f"docs/here.md ({LONG})",
}


@pytest.fixture
def tree(tmp_path):
    (tmp_path / ".git").mkdir()
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "here.md").write_text("x\n", encoding="utf-8")
    session = tmp_path / "planwise" / "Plans" / "P" / "Sprint-01-A" / "Session-01-B"
    (session / "Outputs").mkdir(parents=True)  # Linux raises only when the folder above the name exists
    (session.parent.parent / "Outputs").mkdir()
    (tmp_path / "planwise" / "config.yaml").write_text("context: {}\n", encoding="utf-8")
    return tmp_path, session.parent.parent, session / "QZX-S01-01-01-Opus-A.md"


def _task(cell, output="docs/made.md", number="01"):
    return (f"**Task ID:** QZX-S01-01-{number}\n**Agent:** Opus\n**Output:** {output}\n\n## Required Context\n\n| Priority | File | KiB | ~Tokens |\n"
            f"|---|---|---|---|\n| 1 | {cell} | 1.0 | ~1.0K |\n")


def _answers(cell, tree):
    """The answer of each reader of a File cell."""
    root, plan, task = tree
    at = (task, plan, root)
    return {
        "resolved": tss.resolve_context_path(cell, *at),
        "key": tsd._surface_key(cell, task, {}, plan, root),
        "write-set": tsd._write_set_keys([(cell, "")], {}, {}, plan, root),
        "price": tsw.price_row(cell, *at, None)["priced"],
        "state": dispatch._file_state(cell, *at),
        "listed": plan_checks._listed_markdown_files(["## Required Context", f"| 1 | {cell} |"], *at),
        "reconciled": er.Checker(plan, root).surface_rows(
            task.with_name("QZX-S01-01-Orchestration.md"), [(task, _task(cell))], []),
        "located": [dp._Tree(task.parent, root).locate(path) for path in dp._row_paths(cell)],
        "classed": [dp.classify_output(path, task.parent, {}) for path in dp._row_paths(cell)],
    }


def _run_commands(cell, tree):
    """Run the scan, the blind check and the structure lint on a task whose File cell is `cell`."""
    root, plan, task = tree
    sibling = task.with_name("QZX-S01-01-02-Opus-B.md")
    # A task that edits a file names it on both lines, and an output can be the folder above the file.
    for output in ("docs/made.md", cell, CELLS["folder"]):
        task.write_text(_task(cell, output), encoding="utf-8")
        sibling.write_text(_task(cell, output, "02"), encoding="utf-8")
        assert tss.scan_plan(plan, {"context": {"token_saver": True}}, root)["summary"]["tasks"] == 2
        for prompt in (None, f"Files you may read: {cell}"):
            report = dp.blind_findings(task, None, blind_to="02", prompt=prompt, config=root / "planwise" / "config.yaml")
            assert "required-context rows: 1" in report
        _findings, files, error = structure.lint_paths([task])
        assert (files, error) == ([task], None)


@pytest.mark.parametrize("cell", CELLS.values(), ids=CELLS)
def test_every_reader_answers_for_a_long_cell(tree, cell):
    answers = _answers(cell, tree)
    assert answers["resolved"] is None and answers["price"] is False
    assert (answers["key"] is None) == (cell == CELLS["prose"])


@pytest.mark.parametrize("cell", CELLS.values(), ids=CELLS)
def test_no_reader_makes_the_call_that_raises(tree, cell, monkeypatch):
    if sys.version_info < (3, 12) and cell == CELLS["bare file name"]:
        pytest.skip("the search of this Python makes the call itself, and the script reads its error as absent")
    with simulated_errors(expect=0) as sim:
        for name, real in (("is_file", Path.is_file), ("is_dir", Path.is_dir), ("exists", Path.exists)):
            def linux(path, real=real, **kwargs):
                if any(len(part.encode()) > 255 for part in path.parts):
                    raise sim.error(OSError(errno.ENAMETOOLONG, "File name too long", str(path)))
                return real(path, **kwargs)
            monkeypatch.setattr(Path, name, linux)
        _answers(cell, tree)
        _run_commands(cell, tree)


@pytest.mark.parametrize("cell", CELLS.values(), ids=CELLS)
def test_the_plan_commands_finish_on_a_long_cell(tree, cell):
    _run_commands(cell, tree)


def test_a_search_that_raises_reads_the_name_as_absent(tree, monkeypatch):
    root, plan, task = tree
    with simulated_errors() as sim:  # Python 3.11 and earlier raise inside the search
        monkeypatch.setattr(Path, "rglob", sim.side_effect(OSError(errno.ENAMETOOLONG, "File name too long")))
        assert tss.resolve_context_path(CELLS["bare file name"], task, plan, root) is None


def test_another_error_of_the_search_still_raises(tree, monkeypatch, simulated):
    root, plan, task = tree
    monkeypatch.setattr(Path, "rglob", simulated.side_effect(OSError(errno.EIO, "Input/output error")))
    with pytest.raises(OSError, match="Input/output"):
        tss.resolve_context_path(CELLS["bare file name"], task, plan, root)


@pytest.mark.parametrize("name", ["docs/here.md", "docs", "docs/none.md", "docs/here.md/below", "a\0b", f"docs/{LONG}"])
def test_a_check_answers_as_path_does(tree, name):
    path = tree[0] / name
    known = {"docs/here.md": (True, True, False), "docs": (True, False, True)}
    assert (fc.exists(path), fc.is_file(path), fc.is_dir(path)) == known.get(name, (False, False, False))


@pytest.mark.parametrize("number", [errno.ENAMETOOLONG, errno.ENOTDIR, errno.ELOOP])
def test_a_name_that_the_system_refuses_reads_as_absent(monkeypatch, simulated, number):
    """Each platform refuses other names, so the error itself is simulated."""
    monkeypatch.setattr(os, "stat", simulated.side_effect(OSError(number, os.strerror(number))))
    try:
        answers = (fc.exists("docs/a.md"), fc.is_file("docs/a.md"), fc.is_dir("docs/a.md"))
    finally:
        monkeypatch.undo()  # pytest itself reads the disk
    assert answers == (False, False, False)


@pytest.fixture
def closed(tree, monkeypatch, simulated):
    """A path below a folder that this user may not open."""
    real = os.stat

    def locked(path, *args, **kwargs):
        if "docs/closed/" in str(path).replace("\\", "/"):
            raise simulated.error(PermissionError(errno.EACCES, "Permission denied", str(path)))
        return real(path, *args, **kwargs)
    monkeypatch.setattr(os, "stat", locked)
    return "docs/closed/result.md"


def test_an_output_that_the_check_may_not_read_stops_it(tree, closed):
    _root, _plan, task = tree
    task.write_text(_task("docs/here.md"), encoding="utf-8")
    task.with_name("QZX-S01-01-02-Opus-B.md").write_text(_task("docs/here.md", closed, "02"), encoding="utf-8")
    with pytest.raises(PermissionError):
        dp.blind_findings(task, None, blind_to="02")


def test_a_file_that_the_reader_may_not_read_is_neither_swapped_nor_called_absent(tree, closed):
    root, plan, task = tree
    (plan / "docs" / "closed").mkdir(parents=True)
    (plan / "docs" / "closed" / "result.md").write_text("another file\n", encoding="utf-8")
    for read in (lambda: tss.resolve_context_path(closed, task, plan, root), lambda: dp.classify_output(closed, task.parent, {}),
                 lambda: structure._resolve(closed, task.parent, root)):
        with pytest.raises(PermissionError):
            read()
    with pytest.raises(OSError):  # the lint reads this error as "not known" and reports no absent file
        dispatch._file_state(closed, task, plan, root)


@pytest.mark.parametrize(("path", "endings", "answer"), [
    ("types/a.d.ts", [".d.ts"], True), ("types/a.d.ts", [".ts"], True), ("types/a.ts", [".d.ts"], False), ("a.test.js", [".md", ".test.js"], True),
    ("bin/Makefile", ["none"], True), ("bin/.env", ["none"], True), ("bin/a.sh", ["none"], False), ("bin.d/run", ["none", ".sh"], True), ("a.md", [], False)])
def test_an_ending_can_hold_two_dots(path, endings, answer):
    assert fc.has_ending(path, endings) is answer
