"""A folder is no file: each script that measures files refuses one and never counts it as 0 tokens.

The three callers are measure_files.py, check_expected_output.py and scaffold_confirm.py.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
from simulated_error import locked_folder

SCRIPTS = Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"
REASON = "is a folder. Name its files instead"
TASK = "# Task: Topic\n\n**Context subtotal:** ~20.0K (reads) + ~10.0K (output) = **~30K total**\n"


def _run(script, *args, stdin=None):
    return subprocess.run([sys.executable, "-B", str(SCRIPTS / script), *map(str, args)], input=stdin,
                          capture_output=True, text=True, encoding="utf-8", check=False)


@pytest.fixture
def tree(tmp_path):
    """A folder that holds one file, a file beside it, and a task file."""
    (tmp_path / "held").mkdir()
    (tmp_path / "held" / "inner.md").write_bytes(b"x\n")
    (tmp_path / "plain.md").write_bytes(b"a\nb\n")
    (tmp_path / "task.md").write_text(TASK, encoding="utf-8")
    return tmp_path


@pytest.mark.parametrize("flags", [(), ("--md",), ("--max-bytes", 100)], ids=["report", "table", "ceiling"])
def test_measure_files_names_the_folder_and_measures_the_file_beside_it(tree, flags):
    done = _run("measure_files.py", *flags, tree / "held", tree / "plain.md")
    assert done.returncode == 1, done.stdout + done.stderr
    assert f"ERROR: {tree / 'held'}: " in done.stderr and REASON in done.stderr
    assert str(tree / "plain.md") in done.stdout and str(tree / "held") not in done.stdout


def test_measure_files_reports_a_file_that_does_not_open(tree):
    with locked_folder(tree / "held") as holds:
        done = _run("measure_files.py", tree / "held" / "inner.md", tree / "plain.md")
    assert done.returncode == (1 if holds else 0), done.stdout + done.stderr
    assert "bytes:  4 " in done.stdout


@pytest.mark.parametrize("flags", [(), ("--snapshot",)], ids=["compare", "snapshot"])
def test_check_expected_output_compares_and_saves_nothing(tree, flags):
    done = _run("check_expected_output.py", "--task", tree / "task.md", "--output", tree / "plain.md", tree / "held", *flags)
    assert (done.returncode, done.stdout) == (2, ""), done.stderr
    assert REASON in done.stderr and "held" in done.stderr
    # The refused snapshot left no entry, so a compare finds no line written since one.
    after = _run("check_expected_output.py", "--task", tree / "task.md", "--output", tree / "plain.md")
    assert "since the snapshot" not in after.stdout


def test_a_refused_snapshot_says_to_run_it_again_also_for_a_folder_not_there_yet(tree):
    """The task makes the folder, so the compare would refuse it and measure none of the Outputs."""
    for folder in (f"{tree / 'held'}", f"{tree / 'later'}/"):
        done = _run("check_expected_output.py", "--task", tree / "task.md", "--output", tree / "plain.md", folder, "--snapshot")
        assert (done.returncode, done.stdout) == (2, ""), (folder, done.stderr)
        assert REASON in done.stderr and "Nothing was saved" in done.stderr, folder
    again = _run("check_expected_output.py", "--task", tree / "task.md", "--output", tree / "plain.md", "--snapshot")
    assert again.returncode == 0 and "1 existing, 0 not there yet ->" in again.stdout, again.stdout + again.stderr


def test_scaffold_confirm_prints_no_block_for_a_folder_source(tree):
    config = tree / "config.yaml"
    config.write_text("project:\n  name: fixture\ncontext:\n  context_window: 1000000\n", encoding="utf-8")
    for scope in ("primary", "reference"):
        sprint = {"id": "S01", "primary": [str(tree / "plain.md")], "reference": [], "sessions": [{"id": "01", "tasks": 1}]}
        sprint[scope] = [str(tree / "held")]
        plan = {"plan": "Ledger (LDG)", "next": "LDG-Master-Plan.md", "sprints": [sprint]}
        done = _run("scaffold_confirm.py", "--config", config, stdin=json.dumps(plan))
        assert (done.returncode, done.stdout) == (2, ""), (scope, done.stderr)
        assert REASON in done.stderr and "held" in done.stderr, scope
