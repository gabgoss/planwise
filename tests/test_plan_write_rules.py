"""Tests for scripts/plan_write_rules.py: two tasks that write one file or take one shared thing."""

import copy
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import plan_fields as pf
import scaffold_plan as sp
import test_plan_fields as base
from test_plan_fields import _one, _recovery, _write
from test_scaffold_plan import TEMPLATES

MAIN = "scripts/main.py"
EARLY, LATE = "QZX-S02-01-01", "QZX-S03-01-01"
LATE_AT = "sprint[2].session[0].task[0]"
ORDER, PART = "at the same time", "missing required key 'section'"


@pytest.fixture
def sample(tmp_path):
    held = base.Sample(tmp_path)
    (held.root / "scripts").mkdir()
    (held.root / MAIN).write_text("def read_rows(text):\n    pass\n\n\ndef print_rows(rows):\n    pass\n", encoding="utf-8")
    return held


def _three_sprints(sample, pairs=((2, 3),)):
    """Two more sprints of one task each, which share nothing."""
    for number in (2, 3):
        sprint = copy.deepcopy(sample.spec["sprints"][0])
        sprint.update(number=number, name=f"Rows{number}", sessions=[{**copy.deepcopy(sample.spec["sprints"][0]["sessions"][1]), "number": 1}])
        sample.spec["sprints"].append(sprint)
        own = sample.files[f"S0{number}-01"] = copy.deepcopy(sample.files["S01-02"])
        own["items"], own["tasks"][0]["steps"][0]["covers"], own["tasks"][0]["steps"][0]["reads"] = [], [], []
    sample.spec["parallel_pairs"] = [list(pair) for pair in pairs]


def _writes(sample, place, path, action="edit", **more):
    """Give one more output to the task at (sprint, session, task), in numbers from 0."""
    sprint, session, task = place
    own = {"path": path, "action": action, **{key: value for key, value in more.items() if key in ("section", "endings", "moved_from")}}
    sample.spec["sprints"][sprint]["sessions"][session]["tasks"][task]["outputs"].append(own)
    typed = {"path": path} if action in ("delete", "move") else {"path": path, "adds_bytes": 0, "holds": [{"name": "rows", "from": "step 1"}]}
    sample.files[f"S{sprint + 1:02d}-{session + 1:02d}"]["tasks"][task]["outputs"].append(typed)


def _takes(sample, name, *takes):
    sample.files[name]["tasks"][0]["takes"] = [{"kind": kind, "name": text, **({"freed_in": 1} if kind != "git index" else {})} for kind, text in takes]


def _told(sample):
    """The errors of `resolve` and of the lint about the order of two tasks or about a section."""
    spec = sample.derived()[0]
    errors = pf.resolve(spec, sample.config, sample.root) + sp.lint_spec(spec, TEMPLATES, sample.root, config=sample.config)
    return [error for error in errors if ORDER in error or "'section'" in error]


ONE, TWO, REPORT, SECOND, THIRD = (0, 0, 0), (0, 0, 1), (0, 1, 0), (1, 0, 0), (2, 0, 0)


# ---- two tasks without an order

def test_the_sample_shares_nothing(sample):
    _three_sprints(sample)
    assert _told(sample) == []


@pytest.mark.parametrize("pair", [(2, 3), (3, 2)])
def test_two_sprints_at_the_same_time_that_edit_one_file_are_refused_once(sample, pair):
    _three_sprints(sample, [pair])
    for place, part in ((SECOND, "read_rows"), (THIRD, "print_rows")):
        _writes(sample, place, MAIN, section=part)
    _one(_told(sample), LATE_AT, MAIN, EARLY, LATE)


def test_the_same_file_in_two_sprints_with_an_order_passes(sample):
    _three_sprints(sample, [(1, 2)])
    for place, part in ((SECOND, "read_rows"), (THIRD, "print_rows")):
        _writes(sample, place, MAIN, section=part)
    assert _told(sample) == []


@pytest.mark.parametrize("path", ["./scripts/main.py", "scripts\\main.py"])
def test_each_spelling_of_the_file_counts(sample, path):
    _three_sprints(sample)
    _writes(sample, SECOND, MAIN, section="read_rows")
    _writes(sample, THIRD, path, section="print_rows")
    _one(_told(sample), "main.py", EARLY, LATE)


@pytest.mark.parametrize(("folder", "file"), [(SECOND, THIRD), (THIRD, SECOND)])
def test_a_file_in_a_folder_that_the_other_sprint_writes_is_refused(sample, folder, file):
    _three_sprints(sample)
    _writes(sample, folder, "docs/pages/", "create", endings=[".md"])
    _writes(sample, file, "docs/pages/index.md", "create")
    _one(_told(sample), LATE_AT, "docs/pages", EARLY, LATE)


@pytest.mark.parametrize("path", ["docs/pages/rows.csv", "docs/pages-old/index.md", "docs/page"])
def test_a_file_that_the_folder_does_not_hold_passes(sample, path):
    _three_sprints(sample)
    _writes(sample, SECOND, "docs/pages/", "create", endings=[".md"])
    _writes(sample, THIRD, path, "create")
    assert _told(sample) == []


def test_the_outputs_folder_of_each_session_is_its_own(sample):
    _three_sprints(sample)
    for place in (SECOND, THIRD):
        _writes(sample, place, "Outputs/notes.md", "create")
    assert _told(sample) == []


@pytest.mark.parametrize(("one", "two"), [
    (("port", "8080"), ("port", "8080")), (("git index", "the git index"), ("git index", "The  git index")), (("temp name", "/tmp/rows"), ("temp name", "/tmp/rows/")),
    (("scratch", "scratch/rows"), ("temp name", "scratch/rows/a")), (("scratch", "./scratch/rows/a"), ("scratch", "scratch/rows"))])
def test_a_name_that_two_sprints_take_at_the_same_time_is_refused(sample, one, two):
    _three_sprints(sample)
    _takes(sample, "S02-01", one)
    _takes(sample, "S03-01", two)
    _one(_told(sample), LATE_AT, " ".join(two[1].split()), EARLY, LATE, "`parallel_pairs`")
    sample.spec["parallel_pairs"] = []
    assert _told(sample) == []


@pytest.mark.parametrize(("one", "two"), [
    (("port", "8080"), ("port", "8081")), (("port", "8080"), ("temp name", "8080")), (("temp name", "/tmp/rows"), ("temp name", "/tmp/rows-old")),
    (("whole tree run", "the whole tree"), ("whole tree run", "the whole tree"))])
def test_two_names_that_differ_pass(sample, one, two):
    _three_sprints(sample)
    _takes(sample, "S02-01", one)
    _takes(sample, "S03-01", two)
    assert not [error for error in _told(sample) if "take" in error]


@pytest.mark.parametrize(("other", "met"), [("the table of decisions", True), ("row ids", False)])
def test_two_spellings_of_one_number_series_collide(sample, other, met):
    _three_sprints(sample)
    _takes(sample, "S02-01", ("number", "decision ids"))
    _takes(sample, "S03-01", ("number", other))
    assert bool(_told(sample)) is met


def test_a_number_series_and_a_file_of_two_sprints_give_one_error_each_pair(sample):
    _three_sprints(sample)
    for name, place, part in (("S02-01", SECOND, "read_rows"), ("S03-01", THIRD, "print_rows")):
        _takes(sample, name, ("number", "the rows of docs/index.md"))
        _writes(sample, place, MAIN, section=part)
    _one(_told(sample), MAIN, "number", EARLY, LATE)


def test_two_sessions_of_one_sprint_may_take_one_port(sample):
    _takes(sample, "S01-01", ("port", "8080"))
    _takes(sample, "S01-02", ("port", "8080"))
    assert _told(sample) == []


def test_a_task_that_has_ended_shares_nothing_any_more(sample):
    _three_sprints(sample, [(1, 3)])
    _takes(sample, "S01-01", ("port", "8080"))
    _takes(sample, "S03-01", ("port", "8080"))
    _one(_told(sample), "8080", "QZX-S01-01-01", LATE)
    _recovery(sample, "COMPLETE", "PENDING")
    assert _told(sample) == []


def _with_old_session(sample, sprint, *paths):
    """Turn the session of a sprint into one of version 1 whose task writes these files."""
    session = sample.spec["sprints"][sprint]["sessions"][0]
    session.update(spec_version=1, prerequisite="None")
    session["tasks"] = [{"number": 1, "name": "OldRows", "title": "Old", "agent": "Sonnet", "estimate_k": 9, "depends_on": [], "outputs": list(paths), "required_context": []}]
    del sample.files[f"S{sprint + 1:02d}-01"]


@pytest.mark.parametrize(("old", "new", "at"), [(1, 2, LATE_AT), (2, 1, "sprint[1].session[0].task[0]")], ids=["old first", "old last"])
def test_a_session_of_version_1_at_the_same_time_counts_too(sample, old, new, at):
    _three_sprints(sample)
    _with_old_session(sample, old, MAIN)
    _writes(sample, (new, 0, 0), MAIN, section="read_rows")
    _one(_told(sample), at, MAIN, EARLY, LATE)


# ---- the section of a shared file

def test_two_ordered_tasks_that_write_one_file_owe_a_section_each(sample):
    for place in (ONE, TWO):
        _writes(sample, place, MAIN)
    errors = _told(sample)
    assert len(errors) == 2 and all(PART in error for error in errors), errors
    assert errors[0].startswith("sprint[0].session[0].task[0].outputs[2]") and errors[1].startswith("sprint[0].session[0].task[1].outputs[1]")


def test_two_sections_of_one_file_with_an_order_pass(sample):
    _writes(sample, ONE, MAIN, section="read_rows")
    _writes(sample, REPORT, MAIN, section="print_rows")
    assert _told(sample) == []


@pytest.mark.parametrize("path", ["./scripts/main.py", "scripts\\main.py", "scripts/old/../main.py"])
def test_two_spellings_of_one_file_owe_a_section_too(sample, path):
    _writes(sample, ONE, MAIN, section="read_rows")
    _writes(sample, REPORT, path)
    _one(_told(sample), f"sprint[0].session[1].task[0].outputs[1]: {PART}", "QZX-S01-01-01", MAIN)


def test_an_edit_in_a_folder_that_another_task_writes_owes_a_section(sample):
    _write(sample.root, "docs/pages/index.md")
    _writes(sample, ONE, "docs/pages/", "create", endings=[".md"])
    _writes(sample, REPORT, "docs/pages/index.md")
    _one(_told(sample), f"sprint[0].session[1].task[0].outputs[1]: {PART}", "docs/pages/", "QZX-S01-01-01")


@pytest.mark.parametrize(("path", "action"), [("docs/pages/new.md", "create"), ("docs/pages/index.md", "delete"), ("docs/pages/rows.csv", "edit"), ("docs/pages/more/", "create")])
def test_a_whole_file_in_the_folder_of_another_task_owes_none(sample, path, action):
    _write(sample.root, "docs/pages/index.md", "docs/pages/rows.csv")
    _writes(sample, ONE, "docs/pages/", "create", endings=[".md"])
    _writes(sample, REPORT, path, action, **({"endings": [".md"]} if path.endswith("/") else {}))
    assert _told(sample) == []


def test_an_edit_before_the_move_of_the_file_owes_none(sample):
    _write(sample.root, MAIN)
    _writes(sample, ONE, MAIN)
    _writes(sample, REPORT, "scripts/rows.py", "move", moved_from=MAIN)
    assert _told(sample) == []


def test_a_task_that_has_started_owes_no_section(sample):
    _writes(sample, ONE, "./scripts/main.py")
    _writes(sample, REPORT, MAIN, section="print_rows")
    _one(_told(sample), PART)
    _recovery(sample, "IN_PROGRESS", "PENDING")
    assert _told(sample) == []


def test_a_file_that_a_task_of_version_1_writes_owes_a_section(sample):
    _three_sprints(sample, [])
    _with_old_session(sample, 1, MAIN)
    _writes(sample, THIRD, MAIN)
    _one(_told(sample), f"{LATE_AT}.outputs[1]: {PART}", EARLY)


@pytest.mark.parametrize("wrong", [7, "x", [7], {"x": 1}, None, [[1, "x"]]])
def test_no_value_of_a_wrong_form_ends_in_a_traceback(sample, wrong):
    _three_sprints(sample)
    _writes(sample, ONE, MAIN)
    _takes(sample, "S02-01", ("port", "8080"))
    spec = sample.derived()[0]
    task = ("sprints", 1, "sessions", 0, "tasks", 0)
    for place in (("parallel_pairs",), (*task, "outputs"), (*task, "outputs", 0, "path"), (*task, "outputs", 0, "section"), (*task, "takes"), (*task, "takes", 0, "name"),
                  (*task, "takes", 0, "kind"), (*task, "number")):
        one = above = copy.deepcopy(spec)
        for key in place[:-1]:
            above = above[key]
        above[place[-1]] = wrong
        from plan_write_rules import shared_writes
        shared_writes(one, sample.config, sample.root, list(pf._walk(one, sample.config, sample.root)), [], [])


def test_a_plan_of_version_1_gets_no_error(sample):
    from test_scaffold_plan import make_spec
    assert pf.resolve({**make_spec(), "parallel_pairs": [[1, 2]]}, sample.config, sample.root) == []
