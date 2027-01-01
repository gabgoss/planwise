"""Tests for scripts/plan_life_rules.py: the write targets of version 2, the life of a file over the tasks, its size and its parts."""

import copy
import re
import shutil
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import scaffold_plan as sp
import scaffold_samples
from scaffold_samples import (
    INDEX_CHECK,
    KEPT,
    OWNER,
    PRESENT,
    TASK_1,
    TASK_2,
    TEMPLATES,
    _changed,
    _lint_in,
    _only,
    _session_on_disk,
    _set,
    _spec_2_with,
    _task_error,
    _task_errors,
    _with_part,
    _without,
    make_spec,
    make_spec_2,
)

# pytest finds a fixture by its name in the module of the test.
orchard = scaffold_samples.orchard

# ---- the write targets of version 2

def _output(path, action="create", **more):
    return {"path": path, "action": action, **more}


def _outputs_errors(output, **more):
    """The errors of `_lint_outputs` alone for a task with one output."""
    errors = []
    up = {"site": sp.Site(None, None, []), "plan": {}, "sprint": {}, "session": {}, "folder": None}
    sp._lint_outputs({"outputs": [output], **more}, "task", errors, up)
    return errors


def test_two_tasks_that_create_one_path_are_refused_with_both_ids():
    spec = make_spec_2()
    for task in spec["sprints"][0]["sessions"][0]["tasks"]:
        task["outputs"][0].update(path="src/report.py", action="create", section="the report")
        task["criteria"][0]["static_because"] = "No interpreter stands here"
        task["criteria"][0]["checks"][0]["proves"] = ["src/report.py"]
        task["changes"][0]["home"] = ["src/report.py"]
    errors = [e for e in sp.lint_spec(spec, TEMPLATES) if "src/report.py" in e]
    _only(errors, _task_error(1, ".outputs[0]: "))
    assert "QZX-S01-01-01" in errors[0] and "QZX-S01-01-02" in errors[0] and "'edit'" in errors[0]


@pytest.mark.parametrize("second", ["./src/report.py", "src\\report.py", "src/x/../report.py"])
def test_a_second_spelling_of_a_created_path_is_the_same_file(second):
    spec = make_spec_2()
    for task, path in zip(spec["sprints"][0]["sessions"][0]["tasks"], ("src/report.py", second), strict=True):
        task["outputs"][0].update(path=path, action="create")
    assert any("QZX-S01-01-01 already creates" in e for e in sp.lint_spec(spec, TEMPLATES))


def test_the_outputs_folder_of_each_session_is_its_own():
    spec = make_spec_2()
    first = spec["sprints"][0]["sessions"][0]
    first["tasks"][0]["outputs"][1]["path"] = "Outputs/notes.md"
    second = dict(copy.deepcopy(first), number=2, name="WritePath")
    second["tasks"] = second["tasks"][:1]
    second["tasks"][0]["outputs"] = second["tasks"][0]["outputs"][1:]
    spec["sprints"][0]["sessions"].append(second)
    assert not [e for e in sp.lint_spec(spec, TEMPLATES) if "already creates" in e or "'section'" in e]


@pytest.mark.parametrize("path,reason", [
    ("src/*.py", "a glob"), ("src/row?.py", "a glob"), ("src/{a,b}.py", "a glob"),
    ("the notes of the parser", "prose"), ("src/a.py, src/b.py", "more than one path"),
    ("src/a.py and src/b.py", "more than one path"),
])
def test_a_vague_path_is_refused_in_each_field_that_names_one(path, reason):
    for errors, field in (
        (_outputs_errors(_output(path)), "outputs[0]: 'path'"),
        (_outputs_errors(_output("src/c.py", "move", moved_from=path)), "outputs[0]: 'moved_from'"),
        (_outputs_errors(_output("src/c.py", split=["src/d.py", path])), "outputs[0]: 'split'"),
        (_outputs_errors(_output("src/c.py"), untouched=[{"path": path, "why": "a rule"}]), "untouched[0]: 'path'"),
        (_outputs_errors(_output("src/c.py"), takes=[{"kind": "scratch", "name": path}]), "takes[0]: 'name'"),
    ):
        _only(errors, f"task.{field} must be one path, and ")
        assert reason in errors[0]


@pytest.mark.parametrize("path", ["Makefile", "docs/", "docs/My Notes/a b.md", "src/[id].tsx", "{fact:scratch}/a.md"])
def test_one_path_is_accepted(path):
    more = {"endings": [".md"]} if path.endswith("/") else {}
    assert _outputs_errors(_output(path, **more)) == []


def test_a_number_series_is_no_path():
    assert _outputs_errors(_output("src/c.py"), takes=[{"kind": "number", "name": "the numbers of the decision records"}]) == []


@pytest.mark.parametrize("key", ["endings", "names_from"])
@pytest.mark.parametrize("action", ["create", "edit"])
def test_a_written_folder_owes_endings_and_names_from(key, action):
    folder = _output("docs/keys/", action, endings=[".md"], names_from="{fact:keys}", adds_bytes=0,
                     holds=[{"name": "## Key", "from": "step 1", "criterion": "C2"}])
    good = _spec_2_with((*TASK_1, "outputs", 1), folder)
    del folder[key]
    owed = _task_error(0, f".outputs[1]: missing required key '{key}' (owed when `path` is a folder")
    assert any(e.startswith(owed) for e in sp.lint_spec(good, TEMPLATES))


def test_endings_on_a_file_and_an_ending_without_a_dot_are_refused():
    _only(_outputs_errors(_output("docs/a.md", endings=[".md"])), "task.outputs[0]: 'endings' belongs to a folder")
    _only(_outputs_errors(_output("docs/", endings=["md"])), "task.outputs[0]: 'endings' must hold")
    assert _outputs_errors(_output("docs/", endings=[".md", "none"])) == []


@pytest.mark.parametrize("action,ok", [("edit", True), ("move", True), ("create", False), ("delete", False)])
def test_line_ends_belong_to_an_edit_or_a_move(action, ok):
    errors = _outputs_errors(_output("docs/a.md", action, line_ends="lf"))
    assert errors == [] if ok else errors[0].startswith("task.outputs[0]: 'line_ends' belongs to")


def test_line_ends_takes_two_words_and_a_move_owes_its_old_path():
    path = (*TASK_2, "outputs", 0)
    good = make_spec_2()["sprints"][0]["sessions"][0]["tasks"][1]["outputs"][0]
    errors = sp.lint_spec(_spec_2_with(path, dict(good, line_ends="cr")), TEMPLATES)
    _only(errors, _task_error(1, ".outputs[0]: 'line_ends' must be one of crlf, lf"))
    errors = sp.lint_spec(_spec_2_with(path, _output("docs/b.md", "move")), TEMPLATES)
    assert any("missing required key 'moved_from'" in e for e in errors)


@pytest.mark.parametrize("take,ok", [
    ({"kind": "port", "name": "8080", "freed_in": 2}, True), ({"kind": "port", "name": "8080", "freed_in": "step 1"}, True),
    ({"kind": "port", "name": "8080", "freed_in": 3}, False), ({"kind": "port", "name": "8080", "freed_in": "step 0"}, False),
    ({"kind": "port", "name": "8080", "freed_in": "later"}, False),
])
def test_a_take_is_freed_in_a_step_of_its_task(take, ok):
    errors = _outputs_errors(_output("src/c.py"), steps=[{"text": "a"}, {"text": "b"}], takes=[take])
    assert errors == [] if ok else errors[0].startswith("task.takes[0]: 'freed_in' must name a step")


@pytest.mark.parametrize("row,error", [
    ({"what": "task", "choice": "1M"}, None), ({"what": "src/c.py", "choice": "split"}, None),
    ({"what": "docs/guide.md", "choice": "paged read"}, None), ({"what": "docs/guide.md", "choice": "ORC-012"}, None),
    ({"what": "docs/other.md", "choice": "split"}, "'what' must be `task` or a file that the task writes or reads"),
    ({"what": "task", "choice": "later"}, "'choice' must be 1M, paged read, split or a backlog id"),
])
def test_an_over_limit_entry_names_a_file_of_the_task_and_a_known_choice(row, error):
    errors = _outputs_errors(_output("src/c.py"), steps=[{"reads": [{"path": "guide.md"}]}], over_limit=[row])
    assert errors == [] if error is None else errors[0].startswith(f"task.over_limit[0]: {error}"), errors


@pytest.mark.parametrize("output,kinds", [
    (_output("src/a.py"), {"code"}), (_output("docs/a.md"), {"text"}), (_output("docs/a.svg"), {"media"}),
    (_output("docs/", endings=[".md", ".PNG", "none"]), {"text", "media", "code"}), (_output("docs/", "delete"), set()),
])
def test_file_kinds_reads_a_file_or_the_endings_of_a_folder(output, kinds):
    assert sp.file_kinds(output) == kinds


def test_the_sample_passes_in_its_project(orchard):
    assert _lint_in(orchard, make_spec_2()) == []


def test_an_edit_of_a_file_that_nothing_holds_is_refused(orchard):
    (orchard.root / "docs" / "index-notes.md").unlink()
    _only(_lint_in(orchard, make_spec_2()), _task_error(1, ".outputs[0]: 'edit' of docs/index-notes.md, which neither"))
    assert sp.lint_spec(make_spec_2(), TEMPLATES) == []


def test_an_earlier_task_can_hold_the_file_or_its_folder(orchard):
    (orchard.root / "docs" / "index-notes.md").unlink()
    first = (*TASK_1, "outputs", 1)
    note = make_spec_2()["sprints"][0]["sessions"][0]["tasks"][0]["outputs"][1]
    for output in (dict(note, path="docs/index-notes.md"), dict(note, split=["docs/index-notes.md"]),
                   dict(note, path="docs/", endings=[".md"], names_from="{fact:notes}")):
        assert not [e for e in _lint_in(orchard, _spec_2_with(first, output)) if "neither" in e], output


def test_a_file_that_an_earlier_task_removes_is_held_no_more(orchard):
    for output in (_output("docs/index-notes.md", "delete"),
                   _output("docs/old-notes.md", "move", moved_from="docs/index-notes.md")):
        errors = _lint_in(orchard, _spec_2_with((*TASK_1, "outputs", 1), output))
        assert any(e.startswith(_task_error(1, ".outputs[0]: 'edit' of docs/index-notes.md")) for e in errors), errors


def test_a_create_of_a_file_on_disk_counts_only_while_the_task_is_pending(orchard):
    (orchard.root / "src" / "orchard").mkdir(parents=True)
    (orchard.root / "src" / "orchard" / "parse.py").write_text("", encoding="utf-8")
    refused = _task_error(0, ".outputs[0]: 'create' of src/orchard/parse.py, which exists")
    _only(_lint_in(orchard, make_spec_2()), refused)
    folder = _session_on_disk(orchard, ["PENDING", "PENDING"])
    _only(_lint_in(orchard, make_spec_2()), refused)
    shutil.rmtree(folder)
    _session_on_disk(orchard, ["COMPLETE", "PENDING"])
    assert _lint_in(orchard, make_spec_2()) == []


def test_an_untouched_path_must_be_there(orchard):
    kept = [{"path": "docs/orchard-guide.md", "why": "The review reads it"}]
    assert _lint_in(orchard, _spec_2_with((*TASK_1, "untouched"), kept)) == []
    kept[0]["path"] = "docs/orchard-gide.md"
    _only(_lint_in(orchard, _spec_2_with((*TASK_1, "untouched"), kept)),
          _task_error(0, ".untouched[0]: 'path' is docs/orchard-gide.md, which neither"))


def test_a_version_1_task_holds_its_outputs_for_a_version_2_session(orchard):
    (orchard.root / "docs" / "index-notes.md").unlink()
    spec = make_spec()
    spec["sprints"][0]["sessions"].append(dict(make_spec_2()["sprints"][0]["sessions"][0], number=3, spec_version=2))
    assert len([e for e in _lint_in(orchard, spec) if "neither" in e]) == 1
    spec["sprints"][0]["sessions"][0]["tasks"][0]["outputs"].append("docs/index-notes.md")
    assert not [e for e in _lint_in(orchard, spec) if "neither" in e]


# ---- the life of a file over the tasks of version 2

def _all_life(*tasks, orchard=None, statuses=None):
    """Each error of a session whose task `k` has the outputs `tasks[k]`."""
    spec = make_spec_2()
    session = spec["sprints"][0]["sessions"][0]
    index = dict(session["tasks"][1], depends_on=[])
    session["tasks"] = [dict(copy.deepcopy(index), number=k, name=f"Work{'ABCDE'[k - 1]}", outputs=copy.deepcopy(outputs))
                        for k, outputs in enumerate(tasks, 1)]
    if statuses:
        _session_on_disk(orchard, statuses)
    return _lint_in(orchard, spec) if orchard else sp.lint_spec(spec, TEMPLATES)


def _life(*tasks, orchard=None, statuses=None):
    """The errors on write targets, sizes and limits of such a session. A delete of a file that nothing holds is left out."""
    found = _all_life(*tasks, orchard=orchard, statuses=statuses)
    return [e for e in found if re.search(r"'create' of|'edit' of|already creates|'path' is|'moved_from' is|'(adds_bytes|size_from)' (must|names)|over_limit: |'move' to|'split' names", e)]


CREATE, EDIT, DELETE = (lambda path, action=action, **more: _output(path, action, **more) for action in ("create", "edit", "delete"))


def _move(old, new, **more):
    return _output(new, "move", moved_from=old, **more)


@pytest.fixture
def conf(orchard):
    """The project with the folder `conf/` of two files."""
    (orchard.root / "conf").mkdir()
    for name in ("a.md", "b.md"):
        (orchard.root / "conf" / name).write_text("# Conf\n", encoding="utf-8")
    return orchard


@pytest.mark.parametrize("ending", [DELETE("src/x.md"), _move("src/x.md", "src/y.md"), DELETE("./src/x.md"), DELETE("src/"), _move("src/", "lib/")])
def test_a_file_that_was_removed_can_be_created_again(ending):
    first, again = [CREATE("src/x.md")], [CREATE("src/x.md")]
    assert _life(first, [ending], again) == []
    _only(_life(first, [ending], [EDIT("src/x.md")]), _task_error(2, ".outputs[0]: 'edit' of src/x.md, which an earlier task removed"))
    _only(_life(first, [ending], again, again), _task_error(3, ".outputs[0]: QZX-S01-01-03 already creates src/x.md, so QZX-S01-01-04"))
    if ending != _output(ending["path"], "delete") or ending["path"].endswith("/"):  # a delete of the file itself is a doubled path
        assert _life(first, [ending, CREATE("src/x.md")]) == _life(first, [CREATE("src/x.md"), ending]) == []


def test_a_second_create_stays_refused_when_the_file_was_left_alone():
    for between in (EDIT("src/x.md"), DELETE("src/x.md.bak"), DELETE("src/x/"), _move("src/w.md", "src/x2.md"), EDIT("src/")):
        _only(_life([CREATE("src/x.md")], [between], [CREATE("src/x.md")]),
              _task_error(2, ".outputs[0]: QZX-S01-01-01 already creates src/x.md, so QZX-S01-01-03"))


@pytest.mark.parametrize("tasks,refused", [
    ([[DELETE("conf/")], [EDIT("conf/a.md")]], True),
    ([[_move("conf/", "setup/")], [EDIT("conf/a.md")]], True),
    ([[_move("conf/", "setup/")], [EDIT("setup/a.md")]], False),
    ([[CREATE("new/")], [DELETE("new/a.md")], [EDIT("new/a.md")]], True),
    ([[CREATE("new/")], [DELETE("new/a.md")], [EDIT("new/b.md")]], False),
    ([[DELETE("conf/")], [CREATE("conf/a.md")], [EDIT("conf/a.md")]], False),
    ([[DELETE("conf/")], [CREATE("conf/a.md")], [EDIT("conf/b.md")]], True),
    ([[DELETE("conf/")], [CREATE("conf/a.md")], [EDIT("conf/")]], False),  # the new file brings the folder back
    ([[DELETE("conf/")], [CREATE("conf/")], [EDIT("conf/b.md")]], False),
    ([[DELETE("conf/a.md")], [EDIT("conf/")], [EDIT("conf/a.md")]], False),
    ([[CREATE("new/a.md")], [DELETE("new/")], [EDIT("new/a.md")]], True),
    ([[DELETE("conf/")], [EDIT("conf2/a.md")]], True),  # another folder, which nothing holds
    ([[DELETE("conf/a.md")], [EDIT("conf/b.md")]], False),
    ([[DELETE("conf/a.md"), EDIT("conf/b.md")]], False),
])
def test_the_most_recent_action_on_a_path_or_a_folder_above_it_decides(conf, tasks, refused):
    errors = _life(*tasks, orchard=conf)
    assert len(errors) == refused and all(e.startswith(_task_error(len(tasks) - 1, ".outputs[0]: 'edit' of ")) for e in errors), errors


@pytest.mark.parametrize("tasks,refused", [
    ([[DELETE("conf/")], [CREATE("conf/a.md")]], False),
    ([[DELETE("conf/"), CREATE("conf/a.md")]], False),
    ([[CREATE("conf/a.md"), DELETE("conf/")]], False),
    ([[DELETE("conf/")], [CREATE("conf/")], [CREATE("conf/a.md")]], False),
    ([[DELETE("conf/a.md")], [EDIT("conf/")], [CREATE("conf/a.md")]], False),
    ([[DELETE("conf/b.md")], [CREATE("conf/a.md")]], True),
    ([[EDIT("conf/")], [CREATE("conf/a.md")]], True),
    ([[DELETE("conf/a.md")], [_move("conf/b.md", "conf/a.md")], [CREATE("conf/a.md")]], True),
])
def test_a_create_below_a_removed_folder_passes_while_the_disk_holds_the_file(conf, tasks, refused):
    errors = _life(*tasks, orchard=conf)
    assert len(errors) == refused and all("'create' of conf/a.md, which exists" in e for e in errors), errors


def test_an_untouched_file_below_a_removed_folder_is_refused(conf):
    spec = _spec_2_with((*TASK_1, "outputs", 1), DELETE("conf/"))
    spec["sprints"][0]["sessions"][0]["tasks"][1]["untouched"] = [{"path": "conf/a.md", "why": "A rule"}]
    assert any(e.startswith(_task_error(1, ".untouched[0]: 'path' is conf/a.md, which an earlier task removed")) for e in _lint_in(conf, spec))


def test_a_task_that_has_started_is_not_measured_against_the_disk(orchard):
    _grown(orchard)
    grown, share = [EDIT("docs/index-notes.md")], [CREATE("docs/new.md", adds_bytes="1 x docs/old.md"), DELETE("docs/old.md")]
    sized = [CREATE("docs/more.md", adds_bytes=9, size_from="docs/old.md")]
    assert [e.split(": ")[0][-10:] for e in _life(grown, share, sized, orchard=orchard)] == ["over_limit", "outputs[0]", "outputs[0]"]
    assert _life(grown, share, sized, orchard=orchard, statuses=["COMPLETE", "IN_PROGRESS", "BLOCKED"]) == []
    shutil.rmtree(orchard.plan)
    _only(_life(grown, share, orchard=orchard, statuses=["PENDING", "COMPLETE"]), _task_error(0, ".over_limit: docs/index-notes.md holds"))
    shutil.rmtree(orchard.plan)
    for change in ({"adds_bytes": "a few lines"}, {"adds_bytes": "1 x docs/*.md"}, {"size_from": "a guess"}):
        assert len(_life([CREATE("docs/new.md", **change)], orchard=orchard, statuses=["COMPLETE"])) == 1, change
        shutil.rmtree(orchard.plan)


def test_a_check_of_a_task_that_has_started_is_not_measured_against_the_disk(orchard):
    checks = [{"command": "python tools/key.py", "proves": ["docs/index-notes.md"], "reads": ["docs/keys.md"], "expect": ["= 0"], "fails_on": "today"}, PRESENT]
    spec = _changed(1, _set("criteria", 0, "checks", value=checks))
    absent = f"{INDEX_CHECK}: 'fails_on' is today, and docs/keys.md does not exist before the work"
    _only(_lint_in(orchard, copy.deepcopy(spec)), absent)
    folder = _session_on_disk(orchard, ["COMPLETE", "COMPLETE"])
    assert _lint_in(orchard, copy.deepcopy(spec)) == []
    shutil.rmtree(folder)
    (orchard.root / "docs" / "keys.md").write_text("", encoding="utf-8")
    assert _lint_in(orchard, copy.deepcopy(spec)) == []
    spec["sprints"][0]["sessions"][0]["tasks"][0]["outputs"].append(DELETE("docs/keys.md"))
    assert absent in " ".join(_lint_in(orchard, spec))  # an earlier task removes it


def test_a_check_may_read_a_file_that_the_same_task_removes(orchard):
    checks = [{"command": "python tools/key.py", "proves": ["docs/index-notes.md"], "reads": ["docs/parse-notes.md"], "expect": ["= 0"], "fails_on": "today"}]

    def change(task):
        task["criteria"][0]["checks"] = checks
        task["outputs"].append(DELETE("docs/parse-notes.md"))
    assert not [e for e in _lint_in(orchard, _changed(1, change)) if "'fails_on'" in e]


@pytest.mark.parametrize("size", [{"adds_bytes": "1 x docs/parse-notes.md"}, {"adds_bytes": "9 lines like docs/parse-notes.md"},
                                  {"adds_bytes": 9, "size_from": "docs/parse-notes.md"}])
def test_a_size_may_come_from_a_file_that_the_same_task_removes(orchard, size):
    first, new = [CREATE("docs/parse-notes.md")], CREATE("docs/new.md", **size)
    old = DELETE("docs/parse-notes.md")
    for outputs in ([new, old], [old, new], [new, _move("docs/parse-notes.md", "docs/kept.md")], [new, DELETE("docs/")],
                    [_move("docs/parse-notes.md", "docs/new.md", **size)]):
        assert _life(first, outputs, orchard=orchard) == [], outputs
    (orchard.root / "docs" / "parse-notes.md").write_text("", encoding="utf-8")
    for ending in (old, _move("docs/parse-notes.md", "docs/kept.md"), DELETE("docs/")):
        for project in (orchard, None):
            errors = _life([ending], [new], orchard=project)
            assert len(errors) == 1 and errors[0].startswith(_task_error(1, ".outputs[0]: ")) and "an earlier task removed it" in errors[0], errors
    assert _life([old], [CREATE("docs/parse-notes.md"), new], orchard=orchard) == []


@pytest.mark.parametrize("output", ["docs/keys.md (new)", "`docs/keys.md`", "`docs/keys.md` (new)", "docs/keys.md:10", "**docs/keys.md**",
                                    "docs\\keys.md (new) (draft)", "docs/ (new)", "./docs/keys.md", "docs/keys.md \u2014 the keys"])
def test_a_version_1_output_is_held_under_its_clean_path(orchard, output):
    spec = make_spec()
    late = _changed(1, _set("outputs", 0, value=EDIT("docs/keys.md")))["sprints"][0]["sessions"][0]
    spec["sprints"][0]["sessions"].append(dict(late, number=3, spec_version=2))
    assert [e for e in _lint_in(orchard, spec) if "'edit' of docs/keys.md, which neither" in e]
    spec["sprints"][0]["sessions"][0]["tasks"][0]["outputs"].append(output)
    assert not [e for e in _lint_in(orchard, spec) if "'edit' of" in e]


@pytest.mark.parametrize("output,path", [("docs/keys.md (old)", "docs/keys.md"), ("``", "docs/keys.md"), ("docs/keys.md (new)", "docs/other.md")])
def test_a_version_1_output_holds_no_other_file(orchard, output, path):
    (orchard.root / "docs" / "keys.md (old)").write_text("", encoding="utf-8")  # a file of that full name
    spec = make_spec()
    late = _changed(1, _set("outputs", 0, value=EDIT(path)))["sprints"][0]["sessions"][0]
    spec["sprints"][0]["sessions"].append(dict(late, number=3, spec_version=2))
    spec["sprints"][0]["sessions"][0]["tasks"][0]["outputs"].append(output)
    assert [e for e in _lint_in(orchard, spec) if f"'edit' of {path}, which neither" in e]


def test_a_version_1_output_in_the_outputs_folder_is_held_in_its_session(orchard):
    spec = make_spec()
    spec["sprints"][0]["sessions"][0]["tasks"][0]["outputs"].append("`Outputs/keys.md` (new)")
    session = {**make_spec_2()["sprints"][0]["sessions"][0], "number": 3, "spec_version": 2}
    session["tasks"][1]["outputs"][0] = EDIT("plans/OrchardLedger/Sprint-01-LedgerCore/Session-01-ReadPath/Outputs/keys.md")
    spec["sprints"][0]["sessions"].append(session)
    assert not [e for e in _lint_in(orchard, spec) if "'edit' of" in e]


@pytest.mark.parametrize("second", ["src/x.md", "./src/x.md", "src\\x.md", "src/y/../x.md"])
@pytest.mark.parametrize("make", [CREATE, EDIT, DELETE, lambda path, **more: _move("src/w.md", path, **more)])
def test_one_path_in_two_outputs_of_a_task_is_refused(make, second):
    other = _move("src/v.md", second) if make("a")["action"] == "move" else make(second)
    errors = _life([make("src/x.md"), other])
    _only(errors, _task_error(0, f".outputs[1]: 'path' is {second}, which outputs[0] names too"))
    assert "one entry" in errors[0] and "`section`" in errors[0]


def test_two_actions_on_one_path_in_a_task_are_refused():
    for one, other in ((CREATE, EDIT), (EDIT, DELETE), (DELETE, CREATE)):
        _only(_life([one("src/x.md"), CREATE("src/z.md"), other("src/x.md")]), _task_error(0, ".outputs[2]: 'path' is src/x.md, which outputs[0] names too"))


def test_only_two_different_sections_part_one_path():
    for action in (CREATE, EDIT):
        assert _life([action("src/x.md", section="## Rows"), action("src/x.md", section="## Keys")]) == []
        for one, other in (({"section": "## Rows"}, {"section": " ## Rows"}), ({"section": "## Rows"}, {})):
            assert len(_life([action("src/x.md", **one), action("src/x.md", **other)])) == 1, (one, other)
    assert len(_life([EDIT("src/x.md", section=s) for s in ("## Rows", "## Keys", "## Rows")])) == 1


def test_a_move_away_from_a_path_stands_beside_a_new_file_there(orchard):
    away, new = _move("docs/index-notes.md", "docs/old-notes.md"), CREATE("docs/index-notes.md")
    assert _life([away, new], orchard=orchard) == _life([new, away], orchard=orchard) == []
    assert _life([away, new], [EDIT("docs/index-notes.md"), EDIT("docs/old-notes.md")], orchard=orchard) == []
    # Two files change places.
    assert _life([away, _move("docs/old-notes.md", "docs/index-notes.md")], [EDIT("docs/index-notes.md")], orchard=orchard) == []


@pytest.mark.parametrize("other", [EDIT("src/x.md"), DELETE("src/x.md"), _move("./src/x.md", "src/z.md")])
def test_a_moved_file_has_no_second_entry_for_its_old_path(other):
    for outputs in ([_move("src/x.md", "src/y.md"), other], [other, _move("src/x.md", "src/y.md")]):
        errors = _life(outputs)
        assert len(errors) == 1 and "'moved_from' is " in errors[0] and "outputs[0]" in errors[0] and "outputs[1]" in errors[0], errors


@pytest.mark.parametrize("first,again,by", [
    ([_move("conf/a.md", "src/x.md")], "src/x.md", "01"),
    ([CREATE("conf/new.md", split=["c.md", "d.md"])], "conf/c.md", "01"),
    ([EDIT("conf/a.md", split=["src/c.md"])], "src/c.md", "01"),
    ([EDIT("conf\\a.md", split=["c.md"])], "conf/c.md", "01"),
    ([EDIT("src/x.md")], "src/x.md", "01"),  # an edited file is there, whoever made it
    ([_move("src/", "lib/")], "lib/", "01"),
])
def test_a_create_of_a_file_that_an_earlier_task_wrote_names_that_task(first, again, by):
    for between in ([], [[EDIT("docs/index-notes.md")]], [[EDIT(again)]]):
        tasks = [first, *between, [CREATE(again)]]
        _only(_life(*tasks), _task_error(len(tasks) - 1, f".outputs[0]: 'create' of {again}, which exists, because QZX-S01-01-{by} writes it"))
    assert _life(first, [DELETE(again)], [CREATE(again)]) == []


def test_a_file_that_moves_with_its_folder_is_held_at_its_new_place(conf):
    moved = [_move("conf/", "setup/")]
    _only(_life(moved, [CREATE("setup/a.md")], orchard=conf), _task_error(1, ".outputs[0]: 'create' of setup/a.md, which exists, because QZX-S01-01-01"))
    assert _life(moved, [CREATE("setup/c.md")], orchard=conf) == []
    assert _life([DELETE("conf/a.md")], moved, [CREATE("setup/a.md")], orchard=conf) == []
    assert _life([CREATE("new/a.md")], [_move("new/", "lib/")], [_move("lib/", "src/")], [CREATE("src/a.md")])[0].startswith(
        _task_error(3, ".outputs[0]: 'create' of src/a.md, which exists, because QZX-S01-01-03"))
    # Two folders change places.
    swapped = [_move("conf/", "setup/"), _move("docs/", "conf/")]
    assert _life(swapped, [EDIT("conf/index-notes.md")], [EDIT("setup/a.md")], orchard=conf) == []
    _only(_life(swapped, [CREATE("conf/index-notes.md")], [CREATE("conf/a.md")], orchard=conf), _task_error(1, ".outputs[0]: 'create' of conf/index-notes.md"))


def test_an_output_of_version_1_says_not_whether_it_is_a_new_file(orchard):
    spec = make_spec()
    late = _changed(1, _set("outputs", 0, value=CREATE("docs/keys.md")))["sprints"][0]["sessions"][0]
    spec["sprints"][0]["sessions"].append(dict(late, number=3, spec_version=2))
    spec["sprints"][0]["sessions"][0]["tasks"][0]["outputs"].append("docs/keys.md")
    assert not [e for e in _lint_in(orchard, spec) if "docs/keys.md" in e and "'create' of" in e]
    (orchard.root / "docs" / "keys.md").write_text("", encoding="utf-8")
    assert [e for e in _lint_in(orchard, spec) if "'create' of docs/keys.md, which exists;" in e]


def test_an_action_on_a_folder_removes_no_file_below_it(conf):
    for between in (EDIT("conf/"), CREATE("conf/")):
        _only(_life([DELETE("conf/a.md")], [between], [CREATE("conf/b.md")], orchard=conf), _task_error(2, ".outputs[0]: 'create' of conf/b.md, which exists;"))
        assert _life([DELETE("conf/a.md")], [between], [CREATE("conf/a.md")], orchard=conf) == []


@pytest.mark.parametrize("removal", [DELETE("conf/"), _move("conf/", "setup/")])
def test_a_task_edits_no_file_below_a_folder_that_it_removes(conf, removal):
    for path in ("conf/a.md", "./conf/a.md", "conf/sub/"):
        for project in (conf, None):
            for k, outputs in enumerate(([removal, EDIT(path)], [EDIT(path), removal])):
                errors = _life(outputs, orchard=project)
                _only(errors, _task_error(0, f".outputs[{1 - k}]: 'path' is {path}, which lies below conf/, and outputs[{k}] removes that folder"))
    for beside in (CREATE("conf/a.md"), CREATE("conf/new.md"), _move("conf/a.md", "src/a.md"), _move("docs/index-notes.md", "conf/i.md"),
                   DELETE("conf/a.md"), EDIT("conf2.md")):
        assert _life([removal, beside]) == [], beside


def test_a_moved_folder_brings_its_files_to_the_same_task(conf):
    moved = _move("conf/", "setup/")
    assert not [e for e in _all_life([moved, EDIT("setup/a.md"), DELETE("setup/b.md")], orchard=conf) if "which neither" in e]
    assert [e for e in _all_life([moved, EDIT("setup/c.md")], orchard=conf) if "'edit' of setup/c.md, which neither" in e]


@pytest.mark.parametrize("ending,start", [
    (lambda path: DELETE(path), "'delete' of {}, which "), (lambda path: _move(path, "src/new.md"), "'moved_from' is {}, which ")])
def test_only_a_file_that_is_there_can_be_removed(conf, ending, start):
    def errors(*tasks, **more):
        return [e for e in _all_life(*tasks, **more) if re.search(r"'delete' of|'moved_from' is", e)]
    for path in ("docs/gone.md", "gone/", "conf/c.md"):
        _only(errors([ending(path)], orchard=conf), _task_error(0, ".outputs[0]: " + start.format(path) + "neither the disk nor an earlier task holds"))
        assert errors([ending(path)]) == errors([ending(path)], orchard=conf, statuses=["COMPLETE"]) == []
        shutil.rmtree(conf.plan)
        assert errors([CREATE(path)], [ending(path)], orchard=conf) == []
    for path in ("conf/a.md", "conf/", "{plugin_root}/x.md"):
        assert errors([ending(path)], orchard=conf) == [], path
    for project in (conf, None):
        for first in (DELETE("conf/a.md"), DELETE("conf/"), _move("conf/a.md", "src/a.md")):
            _only(errors([first], [ending("conf/a.md")], orchard=project), _task_error(1, ".outputs[0]: " + start.format("conf/a.md") + "an earlier task removed"))


@pytest.mark.parametrize("tasks,start", [
    ([[_move("conf/a.md", "conf/b.md")]], "'move' to conf/b.md, which exists;"),
    ([[CREATE("src/x.md")], [_move("conf/a.md", "src/x.md")]], "'move' to src/x.md, which exists, because QZX-S01-01-01 writes it;"),
    ([[EDIT("conf/a.md", split=["b.md", "c.md"])]], "'split' names conf/b.md, which exists;"),
    ([[CREATE("conf/new.md", split=["conf/a.md"])]], "'split' names conf/a.md, which exists;"),
    ([[EDIT("conf/a.md", split=["a.md", "c.md"])], [EDIT("conf/b.md", split=["c.md"])]], "'split' names conf/c.md, which exists, because QZX-S01-01-01"),
    ([[EDIT("conf/a.md", split=["a.md", "c.md"])]], None),  # the file itself stays a part
    ([[_move("conf/a.md", "conf/b.md"), _move("conf/b.md", "conf/a.md")]], None),
    ([[_move("conf/a.md", "conf/b.md"), _move("conf/b.md", "conf/c.md")]], None),
    ([[_move("conf/a.md", "conf/A.md")]], None),  # a disk without case holds the file under its new name
    ([[_move("conf/a.md", "conf/c.md", split=["c.md", "a.md"])]], None),
    ([[DELETE("conf/b.md")], [_move("conf/a.md", "conf/b.md")]], None), ([[DELETE("conf/")], [_move("docs/index-notes.md", "conf/b.md")]], None),
    ([[_move("conf/", "docs/")]], None),  # a folder may take the files of another one
])
def test_a_move_or_a_split_replaces_no_file(conf, tasks, start):
    errors = _life(*tasks, orchard=conf)
    if start:
        _only(errors, _task_error(len(tasks) - 1, f".outputs[0]: {start}"))
    else:
        assert errors == []


def test_a_move_or_a_split_of_a_started_task_is_not_measured_against_the_disk(conf):
    tasks = [_move("docs/orchard-guide.md", "conf/b.md")], [EDIT("conf/a.md", split=["a.md", "b.md"])]
    assert _life(*tasks, orchard=conf, statuses=["COMPLETE", "COMPLETE"]) == []


@pytest.mark.parametrize("output,kept,refused", [
    (EDIT("conf/a.md"), "conf/a.md", True), (CREATE("conf/new.md"), "conf/new.md", True), (DELETE("conf/a.md"), "./conf/a.md", True),
    (_move("conf/a.md", "src/a.md"), "conf/a.md", True), (_move("docs/index-notes.md", "conf/a.md"), "conf/a.md", True),
    (EDIT("conf/b.md", split=["b.md", "a.md"]), "conf/a.md", True), (EDIT("conf/a.md", split=["c.md"]), "conf/a.md", True),
    (DELETE("conf/"), "conf/a.md", True), (_move("conf/", "setup/"), "conf/a.md", True), (EDIT("conf/a.md"), "conf/", True),
    (EDIT("conf/b.md"), "conf/a.md", False), (EDIT("conf/"), "conf/a.md", False), (CREATE("conf/a.md.bak"), "conf/a.md", False),
    (DELETE("conf/b.md"), "conf/a.md", False), (_move("conf/b.md", "conf/c.md"), "conf/a.md", False),
])
def test_a_task_leaves_its_untouched_files_alone(conf, output, kept, refused):
    spec = _spec_2_with((*TASK_1, "outputs", 1), output)
    spec["sprints"][0]["sessions"][0]["tasks"][0]["untouched"] = [{"path": kept, "why": "A rule"}]
    for errors in (_lint_in(conf, copy.deepcopy(spec)), sp.lint_spec(spec, TEMPLATES)):
        found = [e for e in errors if ".untouched[0]: " in e and "neither" not in e]
        assert len(found) == refused and all(f"'path' is {kept}, which outputs[1] " in e for e in found), errors


@pytest.fixture
def home(orchard, tmp_path, monkeypatch):
    """A home folder of its own, with one file."""
    folder = tmp_path / "own-home"
    (folder / "notes").mkdir(parents=True)
    (folder / "notes" / "key.md").write_text("# Key\n", encoding="utf-8")
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(folder))
    return folder


def test_a_path_of_the_home_folder_is_looked_up_there(orchard, home):
    def errors(path):
        found = _all_life([EDIT(path)], [CREATE("docs/n.md", adds_bytes=f"1 x {path}")], [CREATE("docs/m.md", adds_bytes=9, size_from=path)], orchard=orchard)
        spec = _spec_2_with((*TASK_1, "untouched"), [{"path": path, "why": "A rule"}])
        return [e for e in found + _lint_in(orchard, spec) if re.search("which neither|and of .* neither|nobody can measure", e)]
    assert errors("~/notes/key.md") == errors("~\\notes\\key.md") == errors("~/notes/") == []
    assert len(errors("~/notes/gone.md")) == 2  # task 1 of the first spec edits it, so the later tasks find it
    for size in ({"adds_bytes": "1 x ~/notes/gone.md"}, {"adds_bytes": 9, "size_from": "~/notes/gone.md"}):
        assert len(_life([CREATE("docs/n.md", **size)], orchard=orchard)) == 1, size
    # Nobody knows the home folder of another user.
    assert errors("~somebody/notes/key.md") == []


def test_two_spellings_of_a_file_of_the_home_folder_are_one_file(orchard, home, monkeypatch):
    whole = (home / "notes" / "key.md").as_posix()
    _only(_life([DELETE("~/notes/key.md")], [EDIT(whole)], orchard=orchard), _task_error(1, f".outputs[0]: 'edit' of {whole}, which an earlier"))
    (home / "notes" / "key.md").write_text(BIG, encoding="utf-8")
    _only(_life([EDIT("~/notes/key.md")], orchard=orchard), _task_error(0, ".over_limit: ~/notes/key.md holds 24,000 tokens"))
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(orchard.root.parent))
    below = f"~/{orchard.root.name}/docs/index-notes.md"
    _only(_life([DELETE("docs/index-notes.md")], [EDIT(below)], orchard=orchard), _task_error(1, f".outputs[0]: 'edit' of {below}, which an earlier"))


# ---- the sizes and the parts of version 2

# 2.6 bytes of plain text count as one token.
BIG = "x" * 62_400


def _grown(orchard, name="index-notes.md", text=BIG):
    (orchard.root / "docs" / name).write_text(text, encoding="utf-8")


def test_an_edit_of_a_large_file_owes_an_over_limit_entry(orchard):
    _grown(orchard)
    owed = _task_error(1, ".over_limit: docs/index-notes.md holds 24,000 tokens today")
    _only(_lint_in(orchard, make_spec_2()), owed)  # its read has a `part`, and `adds_bytes` is typed

    def neither(task):
        del task["outputs"][0]["adds_bytes"], task["outputs"][0]["size_from"]
    errors = _lint_in(orchard, _changed(1, neither))
    assert len(errors) == 2 and errors[0].startswith(_task_error(1, ".outputs[0]: missing required key 'adds_bytes'")), errors
    assert errors[1].startswith(owed)
    searched = _changed(1, _set("steps", 0, "reads", 0, "use", value="search"))
    _only(_lint_in(orchard, searched), owed)
    assert _lint_in(orchard, _changed(1, _set("over_limit", value=[KEPT]))) == []


def test_the_limit_has_a_margin_of_five_percent(orchard):
    _grown(orchard, text="x" * 54_340)  # 20,900 tokens
    _only(_lint_in(orchard, make_spec_2()), _task_error(1, ".over_limit: docs/index-notes.md holds 20,900 tokens"))
    _grown(orchard, text="x" * 54_300)
    assert _lint_in(orchard, make_spec_2()) == []


def test_a_large_file_that_is_only_read_owes_an_entry_when_it_is_read_whole(orchard):
    _grown(orchard, "orchard-guide.md")
    assert _lint_in(orchard, make_spec_2()) == []

    def whole(task):
        del task["steps"][0]["reads"][0]["part"]
    _only(_lint_in(orchard, _changed(0, whole)), _task_error(0, ".over_limit: docs/orchard-guide.md holds 24,000 tokens"))
    spec = _changed(0, whole)
    spec["sprints"][0]["sessions"][0]["tasks"][0]["steps"][0]["reads"][0]["use"] = "copy"
    assert _lint_in(orchard, spec) == []


def test_a_cap_replaces_the_limit_of_its_file(orchard):
    _grown(orchard)
    assert _lint_in(orchard, _changed(1, _set("outputs", 0, "cap", value="90000 bytes"))) == []
    _grown(orchard, text="row\n" * 100)
    _only(_lint_in(orchard, _changed(1, _set("outputs", 0, "cap", value="100 lines"))),
          _task_error(1, ".over_limit: docs/index-notes.md holds 100 lines today"))


NOTES = "docs/index-notes.md"


@pytest.mark.parametrize("earlier", [
    [[DELETE(NOTES)], [CREATE(NOTES)]], [[_move(NOTES, "docs/old.md")], [CREATE(NOTES)]], [[_move(NOTES, "docs/old.md"), CREATE(NOTES)]],
    [[EDIT(NOTES, split=["docs/more.md"])]], [[EDIT(NOTES, split=[NOTES, "docs/more.md"])]], [[_move("docs/orchard-guide.md", NOTES)]],
    [[DELETE("docs/")], [CREATE(NOTES)]], [[DELETE("docs/")], [CREATE("docs/")]],
])
def test_the_size_of_today_says_nothing_after_an_earlier_task_replaced_the_file(orchard, earlier):
    _grown(orchard)
    assert not [e for e in _life(*earlier, [EDIT(NOTES)], orchard=orchard) if f"task[{len(earlier)}]" in e]


@pytest.mark.parametrize("earlier", [[EDIT(NOTES)], [EDIT("docs/")], [CREATE("docs/new/")], [DELETE("docs/orchard-guide.md")], [EDIT("docs/orchard-guide.md", split=["docs/g.md"])]])
def test_the_size_of_today_counts_when_nobody_replaced_the_file(orchard, earlier):
    _grown(orchard)
    assert [e for e in _life(earlier, [EDIT(NOTES)], orchard=orchard) if e.startswith(_task_error(1, f".over_limit: {NOTES} holds"))]


def test_the_disk_shows_the_work_of_a_completed_task(orchard):
    _grown(orchard)
    tasks = [CREATE(NOTES)], [EDIT(NOTES)]
    _only(_life(*tasks, orchard=orchard, statuses=["COMPLETE", "PENDING"]), _task_error(1, f".over_limit: {NOTES} holds"))
    shutil.rmtree(orchard.plan)
    assert _life(*tasks, orchard=orchard, statuses=["IN_PROGRESS", "PENDING"]) == []


def test_a_large_file_that_an_earlier_task_replaces_can_be_read_whole(orchard):
    _grown(orchard, "orchard-guide.md")
    spec = _changed(1, lambda task: task["steps"][0]["reads"].append({"path": "docs/orchard-guide.md", "for": "The rows"}))
    assert len([e for e in _lint_in(orchard, copy.deepcopy(spec)) if ".over_limit: docs/orchard-guide.md" in e]) == 1
    spec["sprints"][0]["sessions"][0]["tasks"][0]["outputs"].append(_move("docs/index-notes.md", "docs/orchard-guide.md"))
    assert not [e for e in _lint_in(orchard, spec) if ".over_limit: docs/orchard-guide.md" in e]


@pytest.mark.parametrize("cap,owed", [
    ("{fact:row_size} bytes", False), ("{claim:K1} lines", False), ("90000  bytes", False), ("90000 bytes", False), ("60000  bytes", True), (None, True)])
def test_a_cap_that_cites_its_number_replaces_the_limit(orchard, cap, owed):
    _grown(orchard)
    given = {"cap": cap} if cap else {}
    assert len(_life([EDIT(NOTES, **given)], orchard=orchard)) == owed
    assert len(_life([EDIT(NOTES, section="## Rows"), EDIT(NOTES, section="## Keys", **given)], orchard=orchard)) == owed


@pytest.mark.parametrize("adds,owed", [
    (-40_000, False), ("-200 lines", False), ("0.4 x docs/index-notes.md", False), ("-0.5 x ./docs/index-notes.md", False), ("-0.5 x reads", False),
    ("-0.5 x docs/large.md", False), ("-0.9 x docs/orchard-guide.md", True), (-100, True), ("0.99 x docs/index-notes.md", True),
    (400, True), ("20 lines", True), ("1 x docs/index-notes.md", True), ("0.5 x docs/orchard-guide.md", True), (0, True),
])
def test_a_file_that_an_earlier_task_shortens_has_no_longer_its_size_of_today(orchard, adds, owed):
    _grown(orchard)
    _grown(orchard, "large.md")
    errors = _life([EDIT(NOTES, adds_bytes=adds)], [EDIT(NOTES)], orchard=orchard)
    assert len([e for e in errors if e.startswith(_task_error(1, f".over_limit: {NOTES} holds"))]) == owed, errors
    shutil.rmtree(orchard.plan, ignore_errors=True)
    done = _life([EDIT(NOTES, adds_bytes=adds)], [EDIT(NOTES)], orchard=orchard, statuses=["COMPLETE", "PENDING"])
    assert [e for e in done if e.startswith(_task_error(1, f".over_limit: {NOTES} holds"))]


@pytest.mark.parametrize("lines,cap,adds,owed", [
    (False, "50000 bytes", -20_000, False), (False, "50000 bytes", -13_000, True), (False, "50000 bytes", 0, True), (False, "50000 bytes", "0.5 x docs/index-notes.md", False),
    (False, "50000 bytes", "-20 lines", True), (False, "70000 bytes", 0, False), (False, "70000 bytes", 6_000, True),
    (True, "80 lines", "-30 lines", False), (True, "80 lines", "-10 lines", True), (True, "80 lines", -100, True),
    (False, None, -40_000, True),  # a whole read takes the file as it is before the edit
])
def test_a_cap_is_compared_with_the_size_after_the_typed_change(orchard, lines, cap, adds, owed):
    _grown(orchard, text="row\n" * 100 if lines else BIG)
    given = {"cap": cap} if cap else {}
    assert len(_life([EDIT(NOTES, adds_bytes=adds, **given)], orchard=orchard)) == owed
    if cap and adds == -20_000:  # two entries of one file cut it together
        assert _life([EDIT(NOTES, section="## Rows", adds_bytes=-10_000, cap=cap), EDIT(NOTES, section="## Keys", adds_bytes=-10_000)], orchard=orchard) == []


def test_no_typed_change_ends_the_size_rule_in_a_traceback(orchard):
    for text in (BIG, ""):
        _grown(orchard, text=text)
        for adds in (10 ** 400, -10 ** 400, "9" * 5000 + " lines", "9" * 5000 + " x docs/index-notes.md", "-1 x docs/index-notes.md", "-1 x \0", "-1 x docs/*.md", "-1 x ", None, True, [1]):
            for cap in ("50000 bytes", "9" * 5000 + " bytes", "50 lines"):
                tasks = [EDIT(NOTES, adds_bytes=adds)], [EDIT(NOTES, adds_bytes=500)], [EDIT(NOTES, adds_bytes=adds, cap=cap)]
                assert isinstance(_life(*tasks, orchard=orchard), list)


def test_two_files_with_one_name_are_two_files(orchard):
    readme = orchard.root / "README.md"

    def reads(path, spec=None):
        def change(task):
            task["outputs"][0]["path"] = "docs/index-notes.md"
            task["steps"][0]["reads"][0]["path"] = path
        return _changed(1, change, spec)
    owed = _task_error(1, ".outputs[0]: no step reads docs/index-notes.md")
    assert _lint_in(orchard, reads("index-notes.md")) == []
    (orchard.root / "index-notes.md").write_text("# Other\n", encoding="utf-8")
    assert [e for e in _lint_in(orchard, reads("index-notes.md")) if e.startswith(owed)]
    assert _lint_in(orchard, reads("./docs/index-notes.md")) == []

    # The large file is read whole beside an edit of the other one, and each needs an entry of its own.
    readme.write_text(BIG, encoding="utf-8")
    (orchard.root / "docs" / "README.md").write_text(BIG, encoding="utf-8")

    def both(*what):
        def change(task):
            task["outputs"].append(EDIT("docs/README.md"))
            task["steps"][0]["reads"] += [{"path": "README.md", "for": "The rows"}, {"path": "docs/README.md", "part": "## Rows", "for": "The rows"}]
            task["over_limit"] = [dict(KEPT, what=name) for name in what]
        return [e.split(" holds")[0] for e in _lint_in(orchard, _changed(1, change)) if ".over_limit" in e]
    at = _task_error(1, ".over_limit: ")
    assert sorted(both()) == [f"{at}README.md", f"{at}docs/README.md"]
    assert both("README.md") == [f"{at}docs/README.md"]
    assert both("docs/README.md") == [f"{at}README.md"]
    assert both("README.md", "docs/README.md") == []
    readme.unlink()
    assert both("README.md") == []


def test_a_command_names_the_file_that_has_the_name(orchard):
    def errors():
        return [e for e in _lint_in(orchard, _check_command("grep -c '^## ' index-notes.md")) if "'proves'" in e]
    assert errors() == []
    (orchard.root / "index-notes.md").write_text("# Other\n", encoding="utf-8")
    assert len(errors()) == 1


def test_a_folder_covers_an_output_below_it_with_its_own_name(orchard):
    for folder in ("web", "docs/web"):
        (orchard.root / folder).mkdir()
    up = {"site": sp.Site(orchard.root, None, []), "plan": {}, "sprint": {}, "session": {}, "folder": None}
    for command, path, named in (
            ("grep -r x web", "web/web/", True), ("grep -r x web", "web/web", True), ("grep -r x web", "web/a.md", True), ("grep -r x web", "web/sub/web/", True),
            ("grep -r x docs/web", "docs/web/docs/web", True), ("grep -r x web", "docs/web/", False), ("grep -r x web", "docs/web/a.md", True), ("grep -r x web", "webs/web", False)):
        assert sp._names_file(command, path, up, above=True) == named, (command, path)
        assert not sp._names_file(command, path, up), (command, path)

    def change(task):
        task["outputs"][0]["path"] = "web/web/"
        task["criteria"][0]["checks"][0].pop("proves", None)
        task["criteria"][0]["checks"][0]["command"] = "grep -r x web"
    assert [e for e in _lint_in(orchard, _changed(1, change)) if "'proves'" in e] == []


def _check_command(command):
    """The sample whose second task has a check with this command and no `proves`."""
    def change(task):
        check = task["criteria"][0]["checks"][0]
        check.pop("proves", None)
        check["command"] = command
    return _changed(1, change)


def test_a_change_names_its_output_by_the_full_path_first():
    task = {"outputs": [EDIT("README.md"), EDIT("docs/README.md"), EDIT("docs/a.md")]}
    for home, paths in ((["README.md"], ["README.md"]), (["docs/README.md"], ["docs/README.md"]), (["a.md"], ["docs/a.md"]),
                        (["README.md", "docs/README.md"], ["README.md", "docs/README.md"])):
        assert [out["path"] for out in sp._home_outputs({"home": home}, task)] == paths


@pytest.mark.parametrize("source,named", [
    ("{plugin_root}/references/x.md", None), ("`wc -c {plugin_root}/references/x.md`", None), ("{fact:row_size} and docs/gone.md", None),
    ("60 bytes/row of docs/index-notes.md", None), ("`wc -c docs/index-notes.md`: its bytes", None), ("wc -c <docs/index-notes.md", None),
    ("Half of docs/index-notes.md.", None), ("docs/index-notes.md: 60 bytes and/or more", None), ("docs/gone.md or docs/index-notes.md", None),
    ("60 bytes/row of docs/gone.md", "docs/gone.md"), ("`wc -c docs/gone.md`: its bytes", "docs/gone.md"), ("docs/gone.md and docs/lost.md", "docs/gone.md"),
    ("60 bytes/row", "bytes/row"), ("{fact:nowhere}/x.md", "{fact:nowhere}"), ("docs/index-notes.md and {fact:nowhere}", "{fact:nowhere}"),
])
def test_a_source_of_a_size_names_one_thing_that_can_be_measured(orchard, source, named):
    errors = _lint_in(orchard, _changed(1, _set("outputs", 0, "size_from", value=source)))
    assert errors == [] if named is None else (
        len(errors) == 1 and errors[0].startswith(_task_error(1, f".outputs[0]: 'size_from' names {named}, which "))), errors


@pytest.mark.parametrize("value,ok", [
    (400, True), (-400, True), (0, True), ("15 lines", True), ("1 line", True), ("-15 lines", True),
    ("120 lines like docs/index-notes.md", True), ("0.6 x docs/index-notes.md", True), ("0.6 x reads", True),
    (4.5, False), ("a few lines", False), ("15", False), ("15 bytes", False), ("half of reads", False), ("0.6 x", False),
    ("0.6 x docs/*.md", False),
])
def test_adds_bytes_has_four_forms(orchard, value, ok):
    errors = [e for e in _lint_in(orchard, _changed(1, _set("outputs", 0, "adds_bytes", value=value))) if "gets smaller" not in e]
    if ok:
        assert errors == []
    else:
        _only(errors, _task_error(1, ".outputs[0]: 'adds_bytes' must be "))


@pytest.mark.parametrize("value,start", [
    ("40000 bytes", None), ("400 lines", None), ("{fact:row_size} bytes", None), ("40000", "'cap' has no unit"),
    ("40 kilobytes", "the unit of 'cap' must be bytes or lines"), ("large", "'cap' must be a number"),
])
def test_a_cap_has_a_number_and_a_known_unit(value, start):
    errors = _task_errors(1, _set("outputs", 0, "cap", value=value))
    assert errors == [] if start is None else (len(errors) == 1 and errors[0].startswith(_task_error(1, f".outputs[0]: {start}"))), errors


def test_a_cap_or_a_number_owes_its_source(orchard):
    def change(task):
        task["outputs"][0].update(adds_bytes="9 lines", cap="400 lines")
        del task["outputs"][0]["size_from"]
    _only(_task_errors(1, change), _task_error(1, ".outputs[0]: missing required key 'size_from' (owed when `cap` is given)"))
    for value, start in (("docs/orchard-guide.md", None), ("{fact:row_size} + 800", None), ("a guess", "must name a measured file, a fact or a claim"),
                         ("{fact:nowhere}", "names {fact:nowhere}, which"), ("docs/gone.md", "names docs/gone.md, which")):
        errors = _lint_in(orchard, _changed(1, _set("outputs", 0, "size_from", value=value)))
        assert errors == [] if start is None else (
            len(errors) == 1 and errors[0].startswith(_task_error(1, f".outputs[0]: 'size_from' {start}"))), errors


@pytest.mark.parametrize("kind", ["split", "merge"])
def test_a_split_or_a_merge_takes_a_share_of_its_input(kind):
    def change(task, size="0.5 x docs/index-notes.md"):
        task["changes"] = [{"kind": kind, "old": "## Keys", "new": "## Keys", "search": "Keys", "keeps": ["The rows"],
                            "keeps_from": "docs/index-notes.md ## Keys at base"}]
        task["outputs"][0]["adds_bytes"] = size
    assert _task_errors(1, change) == []
    for size in (400, "20 lines"):
        _only(_task_errors(1, lambda task, size=size: change(task, size)),
              _task_error(1, f".outputs[0]: 'adds_bytes' must be a share, such as 0.5 x <path>, because a change of the kind {kind}"))


def test_a_table_column_without_a_source_is_refused():
    assert _task_errors(1, _with_part(OWNER)) == []
    _only(_task_errors(1, _with_part(_without(OWNER, "from"))), _task_error(1, ".outputs[0].holds[1]: missing required key 'from'"))
    for source in ("the list of owners", "step 4", "step 0"):
        _only(_task_errors(1, _with_part(dict(OWNER, **{"from": source}))),
              _task_error(1, ".outputs[0].holds[1]: 'from' must be `step <n>` or `step <n>: <read or command>`, with a step from 1 to 1"))


def test_a_part_whose_step_reads_and_runs_nothing_has_no_source():
    def change(task):
        task["steps"].append({"number": 2, "text": "Think of the owners."})
        _with_part(dict(OWNER, **{"from": "step 2"}))(task)
    _only(_task_errors(1, change), _task_error(1, ".outputs[0].holds[1]: 'from' names step 2, which reads and runs nothing"))


def test_a_part_names_its_source_when_the_step_has_several():
    more = {"runs": [{"command": "git shortlog -s"}], "if_fails": "Keep the notes"}

    def change(source):
        def edit(task):
            _with_part(dict(OWNER, **{"from": source}), **more)(task)
            task["outputs"][0]["holds"][0]["from"] = "step 1: docs/index-notes.md ## Keys"
        return edit
    assert _task_errors(1, change("step 1: git shortlog -s")) == []
    _only(_task_errors(1, change("step 1")), _task_error(1, ".outputs[0].holds[1]: 'from' must name the read or the command of step 1"))
    _only(_task_errors(1, change("step 1: docs/owners.md")), _task_error(1, ".outputs[0].holds[1]: 'from' must name the read or the command of step 1"))


def test_a_column_owes_a_row_count():
    _only(_task_errors(1, _with_part(OWNER, rows=())), _task_error(1, ".outputs[0]: missing required key 'rows' (owed when `holds` has a `column`)"))


@pytest.mark.parametrize("row,start", [
    ("Owner: = {fact:row_size}", None), ("Owner: >= 1", None), ("Owner: items of C1", None),
    ("Owner: 12", "'rows' must read `<column>: <count>`"), ("Owner: = 12", "'rows' must read `<column>: <count>`"),
    ("Owner", "'rows' must read `<column>: <count>`"), ("Owner: = {fact:nowhere}", "'rows' must cite a measured fact"),
    ("Owner: = {fact:module}", "'rows' must cite a measured fact"), ("Owner: items of C7", "'rows' must cite a criterion with `items`"),
    ("Tree: >= 1", "'rows' names the column Tree, which `holds` does not have"),
])
def test_a_row_count_has_a_source(row, start):
    def change(task):
        _with_part(OWNER, rows=(row,))(task)
        task["criteria"][0].update(id="C1", items=["Ann", "Bo"])
        task["criteria"][0]["checks"][0]["method"] = "Find each owner in the notes"
    spec = make_spec_2()
    spec["facts"].append({"id": "module", "kind": "name", "value": "parse_rows", "from": "assumption"})
    errors = _task_errors(1, change, spec)
    errors = [e for e in errors if "'id'" not in e]
    assert errors == [] if start is None else (len(errors) == 1 and errors[0].startswith(_task_error(1, f".outputs[0]: {start}"))), errors


def test_a_row_count_without_a_column_is_refused():
    _only(_task_errors(1, _set("outputs", 0, "rows", value=["Owner: >= 1"])), _task_error(1, ".outputs[0]: 'rows' names the column Owner"))


def test_a_code_file_in_home_of_a_change_owes_no_part():
    assert "holds" not in make_spec_2()["sprints"][0]["sessions"][0]["tasks"][0]["outputs"][0]
    errors = _task_errors(0, _set("changes", 0, "home", value=["parse-notes.md"]))
    assert any(e.startswith(_task_error(0, ".outputs[0]: missing required key 'holds'")) for e in errors), errors
