"""Tests for scripts/impact_search.py: the users of an old name that nobody updates, and the tests that read an edited file.

Each test builds a small git repository in a temporary folder. No test starts a program that a sample names.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import impact_search as im
from check_identifier_leaks import git_env
from lint_verification_gates import SEVERITY_WARNING
from temp_tree import remove_tree, stop_config_walk

KEYS = {"check", "severity", "file", "line", "command", "message", "field", "session"}
CODE = "def load_x(path):\n    return path\n"
CALLER = "from a import load_x\n\n\ndef test_b():\n    assert load_x(1) == 1\n"


def git(folder, *args):
    subprocess.run(["git", "-C", str(folder), "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "core.autocrlf=false", *args], check=True, capture_output=True, env=git_env())


def write(folder, files):
    for name, text in files.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text if isinstance(text, bytes) else text.encode("utf-8"))


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """An empty repository without a commit."""
    stop_config_walk(tmp_path)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "user"))
    project = tmp_path / "orchard"
    project.mkdir()
    git(project, "init", "-q")
    yield project
    remove_tree(project)


def edit(path, action="edit", **more):
    return {"path": path, "action": action, **more}


def change(kind="rename", old="load_x", new="read_x", **more):
    return {"kind": kind, **({"old": old} if old else {}), **({"new": new} if new else {}), **more}


def plan(*sprints, version=2):
    """A spec with one session for each entry, which is the list of its tasks."""
    return {"spec_version": version, "plan_name": "Ledger", "abbrev": "QZX", "sprints": [{"number": n, "name": "Rows", "sessions": [{"number": 1, "name": "Rows", "tasks": [
        {"number": k, "name": f"Task{k}", "outputs": [], **task} for k, task in enumerate(tasks, 1)]}]} for n, tasks in enumerate(sprints, 1)]}


def search(repo, *sprints, at=0, notes=None, version=2, pins=False):
    """The refusals of a session, or with `pins` its findings `ledger-pin`."""
    spec = plan(*sprints, version=version)
    found = im.search_changes(spec, spec["sprints"][at]["sessions"][0], root=repo, notes=notes)
    assert isinstance(found, list) and all(set(row) == KEYS for row in found)
    assert found == sorted(found, key=lambda row: (row["file"], row["line"]))
    assert all((row["severity"] == "WARNING") == (row["check"] == "ledger-pin") for row in found)
    return [row for row in found if (row["check"] == "ledger-pin") == pins]


def renames(repo, *outputs, notes=None, **more):
    """The findings for one task that renames `load_x` in scripts/a.py."""
    rows = [edit("scripts/a.py"), *outputs]
    return search(repo, [{"outputs": rows, "changes": [change(home=["scripts/a.py"], **more)]}], notes=notes)


def files_of(found):
    return [row["file"] for row in found]


# --- users of the old name ---

def test_a_test_that_calls_the_old_name_and_stands_in_no_output_is_refused(repo):
    write(repo, {"scripts/a.py": CODE, "tests/test_b.py": CALLER, "tests/test_c.py": "def test_c():\n    pass\n"})
    row, = renames(repo)
    assert (row["check"], row["severity"], row["file"], row["line"]) == ("old-name", "ERROR", "tests/test_b.py", 1)
    assert row["command"] == r"\bload_x\b" and row["field"] == "task[0].changes[0]" and row["session"] == "S01-01"
    assert "1: from a import load_x" in row["message"] and "5: assert load_x(1) == 1" in row["message"]
    assert '{"path": "tests/test_b.py", "why": "' in row["message"] and '{"path": "tests/test_b.py", "action": "edit"}' in row["message"]


def test_a_test_that_an_earlier_sprint_creates_is_refused_before_it_stands_on_the_disk(repo):
    write(repo, {"docs/page.md": "Weigh the pears.\n"})
    pins = "def test_page():\n    assert 'Weigh the pears.' in PAGE\n"
    first = [{"outputs": [edit("tests/test_page.py", "create")], "changes": [change("add", None, pins)]}]
    second = [{"outputs": [edit("docs/page.md")], "changes": [change("change text", "Weigh the pears.", "Weigh the plums.", search="Weigh the pears")]}]
    row, = search(repo, first, second, at=1)
    assert (row["check"], row["severity"], row["file"], row["session"]) == ("old-name", "ERROR", "tests/test_page.py", "S02-01")
    assert "QZX-S01-01-01" in row["message"] and '"path": "tests/test_page.py"' in row["message"]
    held = [{"outputs": [edit("docs/list.md", "create", holds=[{"name": "Weigh the pears.", "kind": "item"}])]}]
    notes = []
    assert search(repo, held, second, at=1, notes=notes) == []
    assert len(notes) == 1 and "docs/list.md" in notes[0] and "QZX-S01-01-01" in notes[0]


def test_an_output_of_the_task_and_a_dismissed_file_or_folder_are_no_finding(repo):
    write(repo, {"scripts/a.py": CODE, "tests/test_b.py": CALLER, "tests/deep/test_c.py": CALLER, "tests_old/test_d.py": CALLER})
    assert files_of(renames(repo, edit("tests/test_b.py"))) == ["tests/deep/test_c.py", "tests_old/test_d.py"]
    for typed in ("tests", "tests/", "./tests/", "tests\\", "`tests/`", str(repo / "tests")):
        assert files_of(renames(repo, dismiss=[{"path": typed, "why": "they stay"}])) == ["tests_old/test_d.py"], typed
    assert files_of(renames(repo, dismiss=[{"path": "tests/deep/test_c.py", "why": "it stays"}])) == ["tests/test_b.py", "tests_old/test_d.py"]


def test_an_output_of_another_task_gives_a_note_but_a_test_needs_its_own_task(repo):
    write(repo, {"scripts/a.py": CODE, "docs/guide.md": "Call load_x first.\n", "tests/test_b.py": CALLER})
    notes = []
    other = {"outputs": [edit("docs/guide.md"), edit("tests/test_b.py")]}
    found = search(repo, [{"outputs": [edit("scripts/a.py")], "changes": [change()]}, other], notes=notes)
    assert files_of(found) == ["tests/test_b.py"] and "QZX-S01-01-02" in found[0]["message"]
    assert len(notes) == 1 and "docs/guide.md" in notes[0] and "QZX-S01-01-02" in notes[0] and "NOTE" not in notes[0]


def test_tracked_untracked_and_odd_files_are_searched_and_ignored_or_deleted_ones_are_not(repo):
    write(repo, {"scripts/a.py": CODE, "gone.md": "load_x\n", ".gitignore": "build/\n", "docs/my page.md": "one\r\nload_x\r\n"})
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "one")
    os.remove(repo / "gone.md")
    write(repo, {"build/out.md": "load_x\n", "docs/größe.md": "load_x\n", "docs/old.txt": "gr\u00f6\u00dfe load_x\n".encode("latin-1"),
                 "docs/wide.txt": "load_x\n".encode("utf-16"), "docs/pixels.bin": b"\0\1load_x\n", "docs/longer.md": "preload_x load_x2 load_xy\n"})
    found = {row["file"]: row for row in renames(repo)}
    assert set(found) == {"docs/größe.md", "docs/my page.md", "docs/old.txt", "docs/wide.txt"}
    assert found["docs/my page.md"]["line"] == 2 and "\r" not in found["docs/my page.md"]["message"]


def test_a_call_that_finds_nothing_returns_an_empty_list(repo):
    write(repo, {"scripts/a.py": CODE})
    assert renames(repo) == []
    assert search(repo, [{"outputs": [edit("scripts/a.py")]}]) == []


def test_a_session_of_version_1_is_not_searched(repo):
    write(repo, {"scripts/a.py": CODE, "tests/test_b.py": CALLER})
    assert search(repo, [{"outputs": ["scripts/a.py"]}], version=1) == []


def test_a_folder_without_git_returns_an_error(tmp_path):
    folder = tmp_path / "plain"
    write(folder, {"scripts/a.py": CODE})
    if im.pf.repository_of(folder):
        pytest.skip("the temp folder of this machine lies in a git repository")
    row, = renames(folder)
    assert row["severity"] == "ERROR" and "git" in row["message"] and "git init" in row["message"]


def test_a_git_that_cannot_list_returns_an_error(repo, monkeypatch):
    write(repo, {"scripts/a.py": CODE})
    monkeypatch.setattr(im.pf, "_git", lambda *args, **more: None)
    row, = renames(repo)
    assert row["severity"] == "ERROR" and "cannot list" in row["message"]


def test_a_repository_inside_another_one_is_searched_for_its_own_changes(repo):
    inner = repo / "vendor" / "tool"
    write(repo, {".gitignore": "vendor/\n", "docs/guide.md": "load_x\n"})
    write(inner, {"a.py": CODE, "user.md": "load_x\n"})
    git(inner, "init", "-q")
    found = search(repo, [{"outputs": [edit("vendor/tool/a.py")], "changes": [change()]}])
    assert files_of(found) == ["docs/guide.md", "vendor/tool/user.md"]
    write(repo, {"b.py": CODE})
    assert files_of(search(repo, [{"outputs": [edit("b.py")], "changes": [change()]}])) == ["docs/guide.md"]


def test_a_project_below_the_top_of_its_repository_searches_the_whole_repository(repo):
    write(repo, {"app/a.py": CODE, "app/use.md": "load_x\n", "docs/guide.md": "load_x\n"})
    found = search(repo / "app", [{"outputs": [edit("a.py")], "changes": [change()]}])
    assert files_of(found) == ["../docs/guide.md", "use.md"]


def test_the_plan_does_not_find_itself_and_finds_other_plans(repo):
    write(repo, {"scripts/a.py": CODE, "work/config.yaml": "paths:\n  planwise_root: work\n  plans_dir: Plans\n", ".gitignore": "work/Plans/\n",
                 "work/Plans/Ledger/QZX-Master-Plan.md": "Rename load_x.\n", "work/Plans/Harvest/HRV-Master-Plan.md": "Call load_x.\n"})
    config = {"_plans_dir": repo / "work" / "Plans", "_project_root": repo}
    index = im._Index(repo, config)
    names = index.searched([repo], plan([]))
    assert "work/Plans/Harvest/HRV-Master-Plan.md" in names and "work/Plans/Ledger/QZX-Master-Plan.md" not in names


# --- the patterns ---

def test_the_typed_pattern_runs_and_a_wrong_one_is_refused(repo):
    write(repo, {"scripts/a.py": CODE, "docs/guide.md": "call load-x or load_x\n"})
    row, = renames(repo, search="load[-_]x")
    assert row["command"] == "load[-_]x"
    for typed, told in (("load_x(", r"load_x\("), ("x*", "each line"), ("*load", r"\*load")):
        row, = [row for row in renames(repo, search=typed) if row["command"] == typed]
        assert row["severity"] == "ERROR" and row["file"] == "" and told in row["message"] and row["field"] == "task[0].changes[0]", typed


def test_the_patterns_of_an_answer_to_described_where_run_like_a_typed_search(repo):
    write(repo, {"scripts/a.py": CODE, "docs/help.md": "It loads the x of a path.\n", "docs/list.md": "one\nthe loader\n"})
    task = {"outputs": [edit("scripts/a.py")], "changes": [change(home=["scripts/a.py"])]}
    assert search(repo, [task]) == []

    def answered(text, about="changes[0]", ask="described-where"):
        return search(repo, [{**task, "answers": [{"ask": ask, "about": about, "answer": text}]}])

    for about in ("changes[0]", "sprint[0].session[0].task[0].changes[0]"):
        found = answered("`loads the x`, `the loader$` and docs/more.md", about)
        assert [(row["file"], row["line"], row["command"]) for row in found] == [("docs/help.md", 1, "loads the x"), ("docs/list.md", 2, "the loader$")]
        assert {(row["check"], row["severity"], row["field"]) for row in found} == {("old-name", "ERROR", "task[0].changes[0]")}
    assert answered("none") == answered("`loads the x`", "changes[1]") == answered("`loads the x`", ask="left-open") == []
    row, = answered("`loads (the`")
    assert row["file"] == "" and "described-where" in row["message"] and row["command"] == "loads (the"
    task["changes"][0]["dismiss"] = [{"path": "docs/", "why": "It is frozen"}]
    assert answered("`loads the x`") == []


@pytest.mark.parametrize(("pattern", "text", "hit"), [
    ("load_x(?!\\w)", "a load_x\nb\n", True), ("^load_x$", "one\nload_x\ntwo\n", True), ("one\\s+two", "one\ntwo\n", False), ("load_x\\Z", "load_x\nb\n", True),
    ("load[[:space:]]x", "load x\n", True), ("one\\ntwo", "one\ntwo\n", True)])
def test_a_pattern_is_read_line_by_line(repo, pattern, text, hit):
    write(repo, {"scripts/a.py": "x = 1\n", "docs/guide.md": text})
    assert files_of(search(repo, [{"outputs": [edit("scripts/a.py")], "changes": [change("change text", "Zebra", "Horse", search=pattern)]}])) == (["docs/guide.md"] if hit else [])


def test_the_default_pattern_of_a_signature_is_the_name(repo):
    write(repo, {"scripts/a.py": CODE, "docs/guide.md": "Use `load_x('p')`.\n"})
    row, = search(repo, [{"outputs": [edit("scripts/a.py")], "changes": [change("change signature", "def load_x(path)", "def load_x(path, strict)")]}])
    assert row["file"] == "docs/guide.md" and row["command"] == r"\bload_x\b"


def test_a_change_that_leaves_the_old_text_is_not_searched(repo):
    write(repo, {"scripts/a.py": CODE, "docs/guide.md": "load_x\n"})
    for kind in ("add", "copy", "design"):
        assert search(repo, [{"outputs": [edit("scripts/a.py")], "changes": [change(kind)]}]) == []


def test_a_name_of_old_that_new_no_longer_holds_is_searched(repo):
    write(repo, {"docs/page.md": "Run read_rows and sort_rows first.\n", "docs/list.md": "sort_rows is fast\n", "docs/other.md": "read_rows and first\n"})
    task = {"outputs": [edit("docs/page.md")], "changes": [change("change text", "Run read_rows and sort_rows first.", "Run read_rows.", search="and sort_rows first")]}
    row, = search(repo, [task])
    assert row["file"] == "docs/list.md" and row["command"] == r"\bsort_rows\b"
    write(repo, {"docs/page.md": "Run read_rows and sort_rows first.\nLater, sort_rows again.\n"})
    assert search(repo, [task]) == []  # the page still holds the name
    write(repo, {"docs/page.md": "Run read_rows and sort_rows first.\n", "lib/rows.py": "def sort_rows():\n    pass\n"})
    assert search(repo, [task]) == []  # only a sentence goes, and the function stays


def test_a_test_is_searched_for_the_old_text_itself(repo):
    write(repo, {"docs/page.md": "Weigh the pears\nat noon.\n", "tests/test_page.py": "PIN = 'Weigh the pears\\nat noon.'\n", "docs/copy.md": "Weigh the pears\nat noon.\n"})
    task = {"outputs": [edit("docs/page.md")], "changes": [change("change text", "Weigh the pears\nat noon.", "Weigh the plums.", search="no such line")]}
    assert files_of(search(repo, [task])) == ["tests/test_page.py"]
    task["changes"][0]["new"] = "Weigh the pears\nat noon. Then rest."
    assert search(repo, [task]) == []  # the pinned text still stands


@pytest.mark.parametrize(("pin", "hit"), [
    ("PIN = 'scripts/a.py:12'\n", True), ("PINS = [('a.py', 12)]\n", True), ("# a.py line 12\n", True), ("PIN = 'data.py:12'\n", False), ("PIN = 'a.py: twelve'\n", False),
    ("URL = 'a.py#L12'\n", True), ("PIN = 'a.python:12'\n", False)])
def test_a_test_is_searched_for_the_file_name_with_a_line_number(repo, pin, hit):
    write(repo, {"scripts/a.py": CODE, "tests/test_pin.py": pin, "docs/pin.md": pin})
    assert files_of(renames(repo)) == (["tests/test_pin.py"] if hit else [])


def test_several_hits_of_one_change_in_one_file_give_one_finding_and_two_changes_give_two(repo):
    write(repo, {"scripts/a.py": CODE + "def save_x():\n    pass\n", "docs/guide.md": "load_x\nsave_x\nload_x\n"})
    found = search(repo, [{"outputs": [edit("scripts/a.py")], "changes": [change(), change(old="save_x", new="put_x")]}])
    assert [(row["file"], row["line"], row["field"]) for row in found] == [("docs/guide.md", 1, "task[0].changes[0]"), ("docs/guide.md", 2, "task[0].changes[1]")]


# --- the pins of an edited file ---

FLOOR = 'PINS = {\n    "plan.md": 39000,\n    "run.md": 41210,\n}\n'
HASH = "47979a1cef42168e2f600c759eb3f650bc33f515baa7a9674a632db16b2533e1"
GROWS = {"outputs": [edit("handlers/run.md")], "changes": [change("add", None, "One more step.")]}


def pinned(repo, *tasks):
    return search(repo, list(tasks), pins=True)


def test_a_size_of_the_edited_file_in_a_test_is_a_warning(repo):
    write(repo, {"handlers/run.md": "Run it.\n", "handlers/plan.md": "Plan it.\n", "tests/test_floor.py": FLOOR})
    row, = pinned(repo, GROWS)
    assert (row["check"], row["severity"], row["file"], row["line"]) == ("ledger-pin", SEVERITY_WARNING, "tests/test_floor.py", 3)
    assert row["field"] == "task[0].changes[0]" and row["session"] == "S01-01" and "run" in row["command"]
    assert '3: old value `41210` in "run.md": 41210,' in row["message"] and "handlers/run.md" in row["message"] and "39000" not in row["message"]
    assert '{"path": "tests/test_floor.py", "why": "' in row["message"] and '{"path": "tests/test_floor.py", "action": "edit"}' in row["message"]


def test_a_line_number_and_a_hash_of_the_edited_file_are_warnings_too(repo):
    write(repo, {"handlers/run.md": "Run it.\n", "docs/list.md": "one\r\nSee handlers/run.md:12.\r\nand run.md, line 14\r\n", "SHA256SUMS": f"{HASH.upper()}  handlers/run.md\n"})
    sums, page = pinned(repo, GROWS)
    assert (sums["file"], sums["line"], page["file"], page["line"]) == ("SHA256SUMS", 1, "docs/list.md", 2)
    assert HASH.upper() in sums["message"] and "2: old value `12` in See handlers/run.md:12." in page["message"] and "3: old value `14` in and run.md, line 14" in page["message"] and "\r" not in page["message"]


def test_an_output_a_file_of_a_check_and_a_dismissed_file_are_no_pin(repo):
    write(repo, {"handlers/run.md": "Run it.\n", "tests/test_floor.py": FLOOR})
    assert pinned(repo, {**GROWS, "outputs": [*GROWS["outputs"], edit("tests/test_floor.py")], "changes": [{**GROWS["changes"][0], "home": ["handlers/run.md"]}]}) == []

    def checked(**check):
        return pinned(repo, {**GROWS, "criteria": [{"text": "It holds.", "checks": [check]}]})

    for check in ({"command": "python -m pytest -q tests/test_floor.py"}, {"command": "python -m pytest -q tests"}, {"command": "python -m pytest -q tests/test_floor.py::test_a"},
                  {"command": "python -B tools/measure.py", "reads": ["tests/test_floor.py"]}, {"method": "Read the pins.", "reads": ["tests/"]}):
        assert checked(**check) == [], check
    for check in ({"command": "python -m pytest -q tests/test_other.py"}, {"command": "ls tests"}, {"method": "Read it.", "reads": ["none"]}, {"command": "git status --short"}, {"command": 5, "reads": "tests"}):
        assert files_of(checked(**check)) == ["tests/test_floor.py"], check
    for typed in ("tests/test_floor.py", "tests/", "tests\\test_floor.py"):
        assert pinned(repo, {**GROWS, "changes": [{**GROWS["changes"][0], "dismiss": [{"path": typed, "why": "It has room"}]}]}) == [], typed


def test_only_the_check_and_the_output_of_the_own_task_count(repo):
    write(repo, {"handlers/run.md": "Run it.\n", "tests/test_floor.py": FLOOR})
    other = {"outputs": [edit("tests/test_floor.py")], "criteria": [{"text": "It holds.", "checks": [{"command": "python -m pytest -q tests/test_floor.py"}]}]}
    assert files_of(pinned(repo, GROWS, other)) == ["tests/test_floor.py"]


def test_a_date_a_version_and_a_longer_name_are_no_pin(repo):
    write(repo, {"handlers/run.md": "Run it.\n", "docs/log.md": "| run.md | 2026-12-28 | 1.0.5 |\nrun.md 2026-12-28\nrun.md v3\nauto-run.md: 41210\ndocs/run.md:12\n"})
    assert pinned(repo, GROWS) == []


def test_a_pin_alone_gives_only_warnings_and_no_note(repo):
    write(repo, {"handlers/run.md": "Run it.\n", "tests/test_floor.py": FLOOR})
    spec, notes = plan([GROWS]), []
    found = im.search_changes(spec, spec["sprints"][0]["sessions"][0], root=repo, notes=notes)
    assert [row["severity"] for row in found] == [SEVERITY_WARNING] and notes == []


def test_one_file_gives_one_finding_for_each_edited_file_and_names_its_first_change(repo):
    write(repo, {"handlers/run.md": "Run it.\n", "handlers/plan.md": "Plan it.\n", "tests/test_floor.py": FLOOR + "# run.md:12\n", "new.md": "x\n"})
    home = {"home": ["handlers/run.md"]}
    task = {"outputs": [edit("handlers/plan.md"), edit("handlers/run.md"), edit("late.md", "create"), edit("handlers")], "changes": [change("add", None, "x", home=["late.md"]), change("add", None, "y", **home), change("add", None, "z", **home)]}
    plan_row, run_row = pinned(repo, task)
    assert (plan_row["field"], plan_row["line"]) == ("task[0].outputs[0]", 2) and (run_row["field"], run_row["line"]) == ("task[0].changes[1]", 3)
    assert "3: " in run_row["message"] and "5: old value `12` in # run.md:12" in run_row["message"]


def test_a_file_that_goes_or_comes_is_searched_for_no_pin(repo):
    write(repo, {"handlers/run.md": "Run it.\n", "tests/test_floor.py": FLOOR})
    for out in (edit("handlers/run.md", "delete"), edit("handlers/go.md", "move", moved_from="handlers/run.md"), edit("handlers/run.md", "create")):
        assert pinned(repo, {"outputs": [out]}) == [], out


# --- the readers of a file ---

def read(repo, path, **more):
    found = im.readers(path, root=repo, **more)
    assert all(set(row) == {"path", "how", "reason"} and all(isinstance(value, str) for value in row.values()) for row in found)
    json.dumps(found)
    return found


def pairs(found):
    return [(row["path"], row["how"]) for row in found]


def test_a_test_that_reads_the_edited_file_by_name_is_returned_with_its_reason(repo):
    write(repo, {"scripts/a.py": CODE, "tests/test_wiring.py": "from pathlib import Path\n\nTEXT = Path('scripts/a.py').read_text()\n",
                 "tests/test_data.py": "NAME = 'scripts/data.py'\n", "docs/guide.md": "scripts/a.py\n"})
    assert read(repo, "scripts/a.py") == [{"path": "tests/test_wiring.py", "how": "names", "reason": "TEXT = Path('scripts/a.py').read_text()"}]
    for typed in ("./scripts/a.py", "scripts\\a.py", "`scripts/a.py`", str(repo / "scripts" / "a.py")):
        assert pairs(read(repo, typed)) == [("tests/test_wiring.py", "names")], typed


def test_a_name_that_several_files_share_needs_its_folder(repo):
    write(repo, {"one/page.md": "1\n", "two/page.md": "2\n", "tests/test_one.py": "P = ROOT / 'one' / 'page.md'\n", "tests/test_two.py": "P = 'two/page.md'\n"})
    assert pairs(read(repo, "one/page.md")) == [("tests/test_one.py", "names")]
    assert pairs(read(repo, "two/page.md")) == [("tests/test_two.py", "names")]


def test_an_import_counts_in_each_form(repo):
    write(repo, {"scripts/a.py": CODE, "scripts/user.py": "import a\n", "scripts/late.py": "def f():\n    from a import load_x\n    return load_x\n", "scripts/ab.py": "import ab\n",
                 "tests/test_b.py": CALLER, "tests/test_word.py": "import json\n\n\ndef test_a():\n    a = 1\n", "web/m.js": "export const m = 1\n", "web/n.test.js": "import { m } from './m.js'\n"})
    assert pairs(read(repo, "scripts/a.py")) == [("scripts/late.py", "imports"), ("scripts/user.py", "imports"), ("tests/test_b.py", "imports")]
    assert ("web/n.test.js", "imports") in pairs(read(repo, "web/m.js"))


GLOBS = "from pathlib import Path\n\nHERE = Path(__file__).resolve().parent\nSCRIPTS = HERE.parent / 'scripts'\n\n\ndef test_all():\n    assert sorted(SCRIPTS.{}) == []\n"


@pytest.mark.parametrize(("call", "how"), [("glob('*.py')", "glob"), ("rglob('*.py')", "glob"), ("glob('*.md')", None), ("iterdir()", None)])
def test_a_glob_that_matches_the_file_counts(repo, call, how):
    write(repo, {"scripts/a.py": CODE, "tests/test_all.py": GLOBS.format(call)})
    assert pairs(read(repo, "scripts/a.py")) == ([("tests/test_all.py", how)] if how else [])
    assert read(repo, "lib/a.py") == []


def test_a_glob_of_a_temporary_folder_does_not_count(repo):
    write(repo, {"scripts/a.py": CODE, "tests/test_tmp.py": "import sys\nsys.path.insert(0, 'scripts')\n\n\ndef test_t(tmp_path):\n    assert list(tmp_path.glob('*.py')) == list(tmp_path.iterdir())\n"})
    assert read(repo, "scripts/a.py") == [] == read(repo, "scripts/new.py", action="create")


@pytest.mark.parametrize("call", ["glob('*.py')", "iterdir()"])
def test_a_test_that_lists_the_folder_of_a_new_file_is_returned_and_refused(repo, call):
    write(repo, {"scripts/a.py": CODE, "tests/test_all.py": GLOBS.format(call)})
    assert ("tests/test_all.py", "folder") in pairs(read(repo, "scripts/new.py", action="create"))
    assert ("tests/test_all.py", "folder") not in pairs(read(repo, "scripts/a.py"))
    adds = change("add", None, "def fresh():\n    pass\n", home=["scripts/new.py"])
    row, = search(repo, [{"outputs": [edit("scripts/new.py", "create")], "changes": [adds]}])
    assert (row["check"], row["severity"], row["file"], row["line"]) == ("edited-test", "ERROR", "tests/test_all.py", 8)
    assert "scripts/new.py" in row["message"] and '{"path": "tests/test_all.py", "why": "' in row["message"] and row["field"] == "task[0].changes[0]"
    assert search(repo, [{"outputs": [edit("scripts/new.py", "create"), edit("tests/test_all.py")], "changes": [adds]}]) == []
    assert search(repo, [{"outputs": [edit("scripts/new.py", "create")], "changes": [{**adds, "dismiss": [{"path": "tests/", "why": "it takes each file"}]}]}]) == []


def test_a_new_part_breaks_a_test_that_pins_the_list_of_parts(repo):
    write(repo, {"handlers/run-Part-1.md": "1\n", "handlers/run-Part-2.md": "2\n", "handlers/ask.md": "3\n", "tests/test_parts.py": "PARTS = ['run-Part-1.md', 'run-Part-2.md']\n",
                 "tests/test_two.py": "SOME = ['run-Part-1.md', 'ask.md']\n"})
    assert pairs(read(repo, "handlers/run-Part-3.md", action="create")) == [("tests/test_parts.py", "folder")]
    assert files_of(search(repo, [{"outputs": [edit("handlers/run-Part-3.md", "create")]}])) == ["tests/test_parts.py"]
    assert search(repo, [{"outputs": [edit("handlers/walk-Part-3.md", "create")]}]) == []


def test_a_script_test_lists_a_folder_by_a_call_and_not_by_a_word(repo):
    write(repo, {"scripts/a.mjs": "export const a = 1\n", "tests/list.test.mjs": "const names = readdirSync(join(root, 'scripts'))\n", "tests/word.test.mjs": "run('cd scripts/ && ls x')\n"})
    assert pairs(read(repo, "scripts/new.mjs", action="create")) == [("tests/list.test.mjs", "folder")]


def test_a_moved_file_changes_both_folders(repo):
    write(repo, {"lib/b.py": CODE, "tests/test_all.py": GLOBS.format("iterdir()")})
    for old, new in (("lib/b.py", "scripts/b.py"), ("scripts/c.py", "lib/c.py")):
        write(repo, {old: CODE})
        assert files_of(search(repo, [{"outputs": [edit(new, "move", moved_from=old)]}])) == ["tests/test_all.py"]


CONFTEST = "import pytest\n\n\n@pytest.fixture\ndef store():\n    return {}\n\n\n@pytest.fixture\ndef shop(store):\n    return [store]\n\n\n@pytest.fixture\ndef clock():\n    return 0\n"


def test_a_changed_fixture_brings_each_test_that_uses_it(repo):
    write(repo, {"tests/conftest.py": CONFTEST, "tests/test_store.py": "def test_s(store):\n    assert store == {}\n", "tests/test_shop.py": "def test_s(shop):\n    assert shop\n",
                 "tests/test_clock.py": "def test_c(clock):\n    assert clock == 0\n", "tests/test_own.py": "import pytest\n\n\n@pytest.fixture\ndef store():\n    return 1\n\n\ndef test_o(store):\n    assert store\n",
                 "other/test_far.py": "def test_f(store):\n    pass\n"})
    assert pairs(read(repo, "tests/conftest.py")) == [(f"tests/test_{name}.py", "shared") for name in ("clock", "shop", "store")]
    changed = change("change text", "def store():\n    return {}", "def store():\n    return {1: 2}", search="no such line")
    found = search(repo, [{"outputs": [edit("tests/conftest.py")], "changes": [changed]}])
    assert [(row["file"], row["check"], row["line"]) for row in found] == [("tests/test_shop.py", "edited-test", 1), ("tests/test_store.py", "edited-test", 1)]
    assert "store" in found[0]["message"]
    adds = change("add", None, "@pytest.fixture\ndef fresh():\n    return 1\n")
    assert search(repo, [{"outputs": [edit("tests/conftest.py")], "changes": [adds]}]) == []


def test_a_changed_set_up_brings_each_test_that_builds_on_its_class(repo):
    write(repo, {"tests/base.py": "import unittest\n\n\nclass Base(unittest.TestCase):\n    def setUp(self):\n        self.rows = []\n\n\ndef helper():\n    return 1\n",
                 "tests/test_rows.py": "from base import Base\n\n\nclass Rows(Base):\n    def test_r(self):\n        pass\n", "tests/test_help.py": "from base import helper\n\n\ndef test_h():\n    assert helper()\n"})
    changed = change("change text", "    def setUp(self):\n        self.rows = []", "    def setUp(self):\n        self.rows = [1]", search="no such line")
    assert files_of(search(repo, [{"outputs": [edit("tests/base.py")], "changes": [changed]}])) == ["tests/test_rows.py"]


def test_a_paid_test_is_left_out_and_named(repo):
    calls = "import subprocess\n\nPAGE = 'scripts/a.py'\n\n\ndef test_ask():\n    subprocess.run(['claude', '-p', 'hi'])\n"
    write(repo, {"scripts/a.py": CODE, "tests/test_ask.py": calls, "tests/test_free.py": "PAGE = 'scripts/a.py'  # never call `claude -p `\n"})
    notes = []
    assert pairs(read(repo, "scripts/a.py", notes=notes)) == [("tests/test_free.py", "names")]
    assert len(notes) == 1 and "tests/test_ask.py" in notes[0] and "NOTE" not in notes[0]


ASKS = "import subprocess\n\nCMD = ['claude', '-p', 'hi']\n\n\ndef ask():\n    subprocess.run(['claude', '-p', 'hi'])\n\n\nclass Judge:\n    def rate(self):\n        subprocess.run(['claude', '-p', 'hi'])\n\n\nif __name__ == '__main__':\n    ask()\n"


@pytest.mark.parametrize(("body", "paid"), [
    ("import front\n\n\ndef test_t():\n    front.serve()\n", True), ("def test_t(answer):\n    assert answer\n", True), ("def test_t():\n    with mock.patch('judge.ask'):\n        pass\n", True),
    ("import judge\n\n\ndef test_t(made):\n    made.rate()\n", True), ("import judge\n\n\ndef test_t():\n    run(judge.CMD)\n", True), ("def test_t():\n    run([sys.executable, 'scripts/judge.py'])\n", True),
    ("import judge\n\n\ndef test_t():\n    assert judge\n", False)])
def test_a_test_is_left_out_only_when_it_can_run_the_paid_call(repo, body, paid):
    write(repo, {"docs/page.md": "x\n", "scripts/judge.py": ASKS, "scripts/middle.py": "import judge\n\n\ndef pass_on():\n    judge.ask()\n", "scripts/front.py": "import middle\n\n\ndef serve():\n    middle.pass_on()\n",
                 "tests/conftest.py": "import judge\nimport pytest\n\n\n@pytest.fixture\ndef answer():\n    return judge.ask()\n", "tests/test_t.py": f"PAGE = 'docs/page.md'\n{body}"})
    notes = []
    assert pairs(read(repo, "docs/page.md", notes=notes)) == ([] if paid else [("tests/test_t.py", "names")])
    assert len(notes) == paid and (not paid or ("tests/test_t.py" in notes[0] and "scripts/judge.py:" in notes[0]))


PINS = "from pathlib import Path\n\nPAGE = Path(__file__).parent.parent / 'docs' / 'page.md'\n\n\ndef test_page():\n    text = PAGE.read_text(encoding='utf-8')\n    assert {} text\n"


@pytest.mark.parametrize(("wanted", "refused"), [("'Old line' in", False), ("'New line' in", False), ("'No line' in", True), ("'No line' not in", False), ("'old line' in", True)])
def test_a_literal_that_a_test_searches_in_the_edited_file_needs_a_producer(repo, wanted, refused):
    write(repo, {"docs/page.md": "# Page\r\nOld line\r\n", "tests/test_page.py": PINS.format(wanted)})
    found = search(repo, [{"outputs": [edit("docs/page.md")], "changes": [change("add", None, "New line")]}])
    assert files_of(found) == (["tests/test_page.py"] if refused else [])
    if refused:
        assert (found[0]["check"], found[0]["severity"], found[0]["line"]) == ("edited-test", "ERROR", 8)
        assert "No line" in found[0]["message"] or "old line" in found[0]["message"]
        assert found[0]["command"] in ("No line", "old line") and "docs/page.md" in found[0]["message"]


def test_a_literal_of_a_planned_test_needs_a_producer_too(repo):
    write(repo, {"docs/page.md": "Old line\n", "docs/other.md": "x\n"})

    def planned(wanted):
        return search(repo, [{"outputs": [edit("docs/page.md"), edit("tests/test_page.py", "create")], "changes": [
            change("add", None, "New line", home=["docs/page.md"]), change("add", None, PINS.format(wanted), home=["tests/test_page.py"])]}])

    assert planned("'New line' in") == []
    row, = planned("'No line' in")
    assert row["file"] == "tests/test_page.py" and row["field"] == "task[0].changes[1]" and row["command"] == "No line"


def test_a_paid_test_that_lists_the_folder_of_a_new_file_is_refused_too(repo):
    write(repo, {"scripts/a.py": CODE, "tests/test_all.py": GLOBS.format("iterdir()") + "    run(['claude', '-p', 'hi'])\n"})
    assert files_of(search(repo, [{"outputs": [edit("scripts/new.py", "create")]}])) == ["tests/test_all.py"]


@pytest.mark.parametrize(("line", "paid"), [
    ("run('claude -p hi', shell=True)", True), ("run('cd x && claude -p hi')", True), ("client = Anthropic()", True), ("run(['curl', 'https://api.anthropic.com/v1'])", True),
    ("NOTE = 'see how claude -p works'", False), ("x = 1  # claude -p hi", False), ("'A docstring that names `claude -p hi` here'", False)])
def test_only_code_that_starts_a_paid_program_counts(repo, line, paid):
    write(repo, {"scripts/a.py": CODE, "scripts/ask.py": f"{line}\n", "tests/test_a.py": "import ask\n\nPAGE = 'scripts/a.py'\n"})
    notes = []
    assert bool(read(repo, "scripts/a.py", notes=notes)) != paid and len(notes) == paid
    assert not paid or "scripts/ask.py:1" in notes[0]


def test_a_literal_in_the_output_of_a_program_needs_no_producer(repo):
    write(repo, {"docs/page.md": "Old line\n", "tests/test_run.py": "import run\n\n\ndef test_r(tmp_path):\n    text = run.main('docs/page.md')\n    assert 'No line' in text\n    copy = tmp_path / 'page.md'\n"
                 "    assert 'No line' in copy.read_text()\n    if 'No line' in open('docs/page.md').read():\n        pass\n"})
    assert search(repo, [{"outputs": [edit("docs/page.md")]}]) == []


def test_a_literal_is_seen_through_assert_in_and_a_helper(repo):
    write(repo, {"docs/page.md": "Old line\n", "tests/test_unit.py": "import unittest\nfrom pathlib import Path\n\nROOT = Path(__file__).resolve().parents[1]\n\n\ndef load(name):\n"
                 "    return (ROOT / name).read_text()\n\n\nclass Page(unittest.TestCase):\n    def setUp(self):\n        self.text = load('docs/page.md')\n\n    def test_p(self):\n"
                 "        self.assertIn('Old line', self.text)\n        self.assertIn('No line', self.text)\n"})
    row, = search(repo, [{"outputs": [edit("docs/page.md")]}])
    assert row["line"] == 17 and row["command"] == "No line"


def test_readers_outside_a_repository_walks_the_folder(tmp_path):
    folder = tmp_path / "plain"
    write(folder, {"scripts/a.py": CODE, "tests/test_w.py": "P = 'scripts/a.py'\n"})
    assert pairs(im.readers("scripts/a.py", root=folder)) == [("tests/test_w.py", "names")]
    assert im.readers("scripts/none.py", root=folder) == []


def test_one_index_answers_for_several_files(repo, monkeypatch):
    write(repo, {"scripts/a.py": CODE, "scripts/b.py": CODE, "tests/test_a.py": "P = 'scripts/a.py'\n", "tests/test_b.py": "P = 'scripts/b.py'\n"})
    index = im._Index(repo)
    monkeypatch.setattr(im, "_Index", lambda *_args: pytest.fail("a call with an index builds no other one"))
    assert [pairs(im.readers(path, index=index)) for path in ("scripts/a.py", "scripts/b.py")] == [[("tests/test_a.py", "names")], [("tests/test_b.py", "names")]]


# --- what defines a name, and what only uses it ---

def test_a_call_of_a_removed_function_is_no_definition_of_it(repo):
    write(repo, {"scripts/a.py": CODE, "scripts/b.py": "from a import load_x\n\nload_x(1)\n", "docs/u.md": "Call load_x first.\n", "tests/test_b.py": CALLER})
    removes = [{"outputs": [edit("scripts/a.py")], "changes": [change("remove", new=None)]}]
    assert files_of(search(repo, removes)) == ["docs/u.md", "scripts/b.py", "tests/test_b.py"]


@pytest.mark.parametrize(("name", "text", "defines"), [
    ("scripts/b.py", "load_x(1)\n", False), ("scripts/b.py", "load_x\n", False), ("scripts/b.py", "from a import (\n    load_x\n)\n", False), ("scripts/b.py", "run(\n    load_x=load_x,\n)\n", False),
    ("scripts/b.py", "run(\n    load_x=3,\n)\n", False), ("scripts/b.py", "run(\n    load_x=3\n)\n", False), ("scripts/b.py", "load_x == 1\n", False), ("scripts/b.sh", "load_x 1\n", False), ("scripts/b.js", "export default load_x\n", False),
    ("scripts/b.py", "def f():\n    load_x = 3\n", False), ("scripts/b.py", "def f(load_x: str):\n    pass\n", False), ("scripts/b.py", "def f():\n    load_x: int = 3\n", False), ("scripts/b.py", "ROWS = {\n    'load_x': 1}\n", False),
    ("conf/b.yml", "load_x: 1\n", False), ("conf/b.yml", "jobs:\n  load_x: make\n", False), ("conf/b.json", '{"load_x": 1}\n', False), ("scripts/b.js", "const a = {\n  load_x: 1\n}\n", False), ("scripts/b.sh", "load_x=1\n", False),
    ("scripts/b.py", "def load_x(path):\n    pass\n", True), ("scripts/b.py", "async def load_x():\n    pass\n", True), ("scripts/b.py", "load_x = 1\n", True), ("scripts/b.py", "load_x: int = 1\n", True),
    ("scripts/b.py", "class Table:\n    def load_x(self):\n        pass\n", True), ("scripts/b.py", "print 1\ndef load_x(path):\n    pass\n", True),
    ("scripts/b.sh", "load_x() {\n  ls\n}\n", True), ("scripts/b.js", "export const load_x = 1\n", True), ("scripts/b.js", "export async function load_x(a) {\n}\n", True)])
def test_a_name_stays_only_where_another_file_defines_it(repo, name, text, defines):
    write(repo, {"docs/page.md": "Run load_x now.\n", "docs/list.md": "load_x is fast\n", name: text})
    found = search(repo, [{"outputs": [edit("docs/page.md")], "changes": [change("change text", "Run load_x now.", "Run it now.", search="no such line")]}])
    assert files_of(found) == ([] if defines else sorted(["docs/list.md", name]))


# --- a name that goes, beside another one with its spelling ---

ROWS = "def rows(n):\n    return n\n"
USES = "from c import rows\n\nrows(1)\n"


@pytest.mark.parametrize(("name", "text", "reported"), [
    ("scripts/e.py", "def f():\n    rows = 3\n    return rows\n", False), ("scripts/e.py", "def f(rows: str):\n    return rows\n", False), ("scripts/e.py", "for rows in (1, 2):\n    print(rows)\n", False),
    ("scripts/e.py", "class T:\n    rows = 3\n", False), ("scripts/e.py", ROWS + "rows(2)\n", False), ("scripts/e.py", "class T:\n    def rows(self):\n        return self.rows()\n", False),
    ("scripts/e.py", "def f():\n    rows = __import__('c').rows\n", True), ("scripts/e.py", "import c\n\nrows = c.rows(1)\n", True), ("scripts/e.py", "from c import *\n\nrows(2)\n", True),
    ("scripts/e.py", "run(rows=3)\n", True), ("scripts/e.py", "KEYS = {'rows': 3}\n", True), ("scripts/e.py", "print 'rows'\nrows(1)\n", True), ("scripts/e.js", "const a = {\n  rows: 1\n}\n", True),
    ("conf/e.yml", "run:\n  rows: 3\n", True), ("scripts/e.js", "export function rows() {\n}\nrows()\n", False), ("scripts/e.sh", "rows() {\n  ls\n}\nrows\n", False), ("docs/e.md", "The rows.\n", True)])
def test_another_file_with_the_name_ends_no_search(repo, name, text, reported):
    write(repo, {"scripts/c.py": ROWS, "scripts/d.py": USES, name: text})
    found = {row["file"]: row for row in search(repo, [{"outputs": [edit("scripts/c.py")], "changes": [change("remove", "rows", None)]}])}
    assert set(found) == {"scripts/d.py", *([name] if reported else [])}
    assert "two definitions" not in found["scripts/d.py"]["message"]


def test_a_plain_name_that_a_workflow_uses_as_a_key_is_still_searched(repo):
    write(repo, {"scripts/c.py": "def run():\n    pass\n", "scripts/d.py": "from c import run\n", ".github/workflows/ci.yml": "jobs:\n  one:\n    run: make\n"})
    assert "scripts/d.py" in files_of(search(repo, [{"outputs": [edit("scripts/c.py")], "changes": [change("remove", "run", None)]}]))


def test_a_use_that_can_mean_two_definitions_is_reported_with_both(repo):
    write(repo, {"scripts/c.py": ROWS, "scripts/other.py": ROWS, "scripts/d.py": USES, "scripts/f.py": "from other import rows\n\nrows(1)\n", "scripts/g.py": "import other\n\nother.rows(1)\n", "docs/u.md": "Call rows.\n",
                 "scripts/h.py": "from tools import *\n\nrows(1)\n", "scripts/k.py": "from other import rows\nimport c\n\nc.rows(1)\n"})
    found = {row["file"]: row["message"] for row in search(repo, [{"outputs": [edit("scripts/c.py")], "changes": [change("remove", "rows", None)]}])}
    assert set(found) == {"scripts/d.py", "docs/u.md", "scripts/h.py", "scripts/k.py"}
    told = {name for name, text in found.items() if "`rows` has two definitions" in text}
    assert told == {"docs/u.md", "scripts/h.py"} and all("scripts/c.py" in found[name] and "scripts/other.py" in found[name] for name in told)


@pytest.mark.parametrize(("home", "old", "name", "user"), [
    ("LIMIT = 3\n\n\ndef f():\n    return LIMIT\n", "LIMIT", "LIMIT", "from a import LIMIT\n"), ("LIMIT_ROWS = 3\n\n\ndef f():\n    return LIMIT_ROWS\n", "LIMIT_ROWS = 3", "LIMIT_ROWS", "from a import LIMIT_ROWS\n"),
    ("rows = 3\nB = rows\n", "rows = 3", "rows", "import a\n\na.rows\n"), ("A, LIMIT = 1, 3\nB = LIMIT\n", "A, LIMIT = 1, 3", "LIMIT", "from a import LIMIT\n"), ("LIMIT: int = 3\nB = LIMIT\n", "`LIMIT: int = 3`", "LIMIT", "from a import LIMIT\n"),
    ("if True:\n    LIMIT = 3\nB = 'LIMIT'\n", "LIMIT = 3", "LIMIT", "from a import LIMIT\n"), ("def rows():\n    pass\n\n\nrows()\n", "def rows():\n    pass", "rows", "from a import rows\n"),
    ("class Table:\n    pass\n\n\nTable()\n", "class Table:", "Table", "from a import Table\n"), ("def rows():\n    pass\n\n\nrows()\n", "a.rows", "rows", "from a import rows\n")])
@pytest.mark.parametrize("kind", ["remove", "change text"])
def test_the_users_of_each_removed_definition_are_found_while_its_file_still_uses_it(repo, home, old, name, user, kind):
    write(repo, {"scripts/a.py": home, "scripts/b.py": user, "scripts/z.py": "def f():\n    pass\n"})
    assert files_of(search(repo, [{"outputs": [edit("scripts/a.py")], "changes": [change(kind, old, "pass" if kind == "change text" else None)]}])) == ["scripts/b.py"]


@pytest.mark.parametrize(("old", "new"), [("LIMIT = 3", "LIMIT = 4"), ("    LIMIT = 3", "    MAX = 3"), ("    return LIMIT", "    return 3"), ("def f():", "def f(a):")])
def test_a_definition_that_stays_is_not_searched(repo, old, new):
    write(repo, {"scripts/a.py": "LIMIT = 3\n\n\ndef f():\n    return LIMIT\n\n\ndef g():\n    LIMIT = 3\n", "scripts/b.py": "from a import LIMIT, f\n"})
    if old.startswith("    LIMIT"):
        write(repo, {"scripts/a.py": "def g():\n    LIMIT = 3\n\n\nLIMIT = 3\n"})
    assert search(repo, [{"outputs": [edit("scripts/a.py")], "changes": [change("change text", old, new)]}]) == []


TABLE = "class Table:\n    def load(self):\n        return 1\n\n    def again(self):\n        return self.load()\n"


@pytest.mark.parametrize("old", ["Table.load", "`Table.load`", "Table.load()", "Table::load", "    def load(self):\n        return 1", "a.Table.load"])
def test_a_removed_method_is_searched_behind_a_dot(repo, old):
    write(repo, {"scripts/a.py": TABLE, "scripts/b.py": "from a import Table\n\nTable().load()\nTable.load(1)\n", "scripts/c.py": "def f(table):\n    return table.load()\n", "scripts/d.py": "import json\n\nload = json.load('x')\n",
                 "scripts/e.py": "class Index:\n    def load(self):\n        return self.load()\n", "scripts/f.py": "from e import Index\n\nIndex().load()\n", "docs/u.md": "Call Table.load, or load it.\n", "docs/v.md": "Then load it.\n"})
    found = {row["file"]: row for row in search(repo, [{"outputs": [edit("scripts/a.py")], "changes": [change("remove", old, None)]}])}
    assert set(found) == {"docs/u.md", "scripts/b.py", "scripts/c.py"}
    assert "3: Table().load()" in found["scripts/b.py"]["message"] and "4: Table.load(1)" in found["scripts/b.py"]["message"] and "two definitions" in found["scripts/c.py"]["message"]


SHELF = "class Shelf:\n    def load(self):\n        return {}\n"


@pytest.mark.parametrize(("text", "lines"), [
    (SHELF.format("self.table.load()"), [3]), ("class Shelf:\n    def load(self): return self.table.load()\n", [2]), (SHELF.format("[self.load(), self.table.load()]"), [3]), ("class Shelf:\n    load = 1\n\n    def f(self):\n        return self.table.load()\n", [5]),
    (SHELF.format("1") + "\n\nclass Box:\n    def f(self):\n        return self.load()\n", [8]), (SHELF.format("1") + "\n    class Box:\n        def f(self):\n            return self.load()\n", [7]),
    ("def load():\n    pass\n\n\ndef f(table):\n    return table.load()\n", [6]),
    (SHELF.format("self.load()"), []), (SHELF.format("1") + "\n    @classmethod\n    def f(cls):\n        return cls.load(1)\n", []), (SHELF.format("1") + "\n    class Box:\n        def load(self):\n            return self.load()\n", [])])
def test_an_own_definition_of_a_method_hides_only_its_own_uses(repo, text, lines):
    write(repo, {"scripts/a.py": TABLE, "scripts/b.py": text})
    found = search(repo, [{"outputs": [edit("scripts/a.py")], "changes": [change("remove", "Table.load", None)]}])
    assert [row["line"] for row in found] == lines and files_of(found) == ["scripts/b.py"] * len(lines)
    rows = text.split("\n")
    assert all(f"{line}: {rows[line - 1].strip()}" in found[0]["message"] and found[0]["message"].count(f"{line}: ") == 1 for line in lines)


def test_an_own_function_of_a_script_hides_no_method_of_another_object(repo):
    write(repo, {"scripts/a.py": TABLE, "scripts/b.js": "function load() {\n}\ntable.load()\n"})
    row, = search(repo, [{"outputs": [edit("scripts/a.py")], "changes": [change("remove", "Table.load", None)]}])
    assert (row["file"], row["line"]) == ("scripts/b.js", 3)


def test_a_script_that_takes_the_old_function_under_its_name_is_a_user(repo):
    write(repo, {"scripts/a.js": "export function load() {\n}\n", "scripts/b.js": "const load = require('./a.js')\n"})
    row, = search(repo, [{"outputs": [edit("scripts/a.js")], "changes": [change("remove", "load", None)]}])
    assert (row["file"], row["line"]) == ("scripts/b.js", 1)


@pytest.mark.parametrize(("text", "reported"), [
    ("from pkg import load\n\n\n" + SHELF.format("1") + "\n\nload(1)\n", True), ("from pkg import load\n\n\n" + SHELF.format("load(1)"), True), ("try:\n    from pkg import load\nexcept ImportError:\n    def load(n):\n        return n\nload(1)\n", True),
    ("from pkg import load\nprint 1\nclass Shelf:\n    def load(self):\n        pass\nload(1)\n", True), ("def load(n):\n    return n\n\n\nload(1)\n", False), ("print 1\ndef load(n):\n    return n\nload(1)\n", False), (SHELF.format("self.load()"), False)])
def test_only_a_definition_of_the_module_hides_the_uses_of_a_function(repo, text, reported):
    write(repo, {"pkg/a.py": "def load(n):\n    return n\n", "pkg/__init__.py": "from .a import load\n", "c.py": text})
    found = {row["file"]: row["message"] for row in search(repo, [{"outputs": [edit("pkg/a.py")], "changes": [change("remove", "load", None)]}])}
    assert set(found) == {"pkg/__init__.py", *(["c.py"] if reported else [])}
    assert not reported or "load(1)" in found["c.py"]


@pytest.mark.parametrize("home", ["class A:\n    LIMIT = 3\n", "class A:\n    LIMIT: int = 3\n", "class A:\n    LIMIT: int\n", "from enum import Enum\n\n\nclass A(Enum):\n    LIMIT = 3\n", "class A:\n    LOW, LIMIT = 1, 3\n"])
@pytest.mark.parametrize("old", ["A.LIMIT", "the line"])
def test_the_users_of_a_removed_member_of_a_class_are_found(repo, home, old):
    write(repo, {"scripts/a.py": home, "scripts/b.py": "from a import A\n\nprint(A.LIMIT)\n", "scripts/c.py": "class B:\n    LIMIT = 4\n\n    def f(self):\n        return self.LIMIT\n", "scripts/d.py": "LIMIT = 5\nprint(LIMIT)\n"})
    row, = search(repo, [{"outputs": [edit("scripts/a.py")], "changes": [change("remove", old if "." in old else home.split("\n")[-2], None)]}])
    assert (row["file"], row["line"]) == ("scripts/b.py", 3)


@pytest.mark.parametrize("home", ["class A:\n    def f(self):\n        LIMIT = 3\n        return LIMIT\n", "class A:\n    def f(self):\n        self.LIMIT = 3\n"])
def test_a_name_that_a_method_sets_is_no_member_of_its_class(repo, home):
    write(repo, {"scripts/a.py": home, "scripts/b.py": "from a import A\n\nprint(A.LIMIT)\n"})
    assert search(repo, [{"outputs": [edit("scripts/a.py")], "changes": [change("remove", "A.LIMIT", None)]}]) == []


def test_a_file_with_the_name_count_is_a_file_like_each_other_one(repo):
    write(repo, {"scripts/a.py": CODE, "bin/count": "#!/bin/sh\nls\n", "tests/test_b.py": "P = 'bin/count'\n", "tests/test_c.py": CALLER})
    assert pairs(read(repo, "scripts/a.py")) == [("tests/test_c.py", "imports")]
    assert pairs(read(repo, "bin/count")) == [("tests/test_b.py", "names")]
    assert search(repo, [{"outputs": [edit("bin/counter", "create")]}]) == []


@pytest.mark.parametrize("old", ["parse", "`parse`", "parse()"])
@pytest.mark.parametrize("kind", ["remove", "repair"])
def test_a_plain_word_that_goes_is_searched_as_a_whole_word_in_all_files(repo, old, kind):
    write(repo, {"scripts/c.py": "def parse(x):\n    return parse(x)\n" if kind == "remove" else "def parse(x):\n    return x\n", "scripts/d.py": "from c import parse\n",
                 "docs/u.md": "Then parse the row.\n", "docs/v.md": "The parser parses.\n", "tests/test_c.py": "from c import parse\n"})
    task = {"outputs": [edit("scripts/c.py")], "changes": [change(kind, old, "read" if kind == "repair" else None)]}
    assert files_of(search(repo, [task])) == ["docs/u.md", "scripts/d.py", "tests/test_c.py"]


def test_a_plain_word_in_a_sentence_and_a_value_are_no_names(repo):
    write(repo, {"docs/page.md": "Weigh pears.\nstrict: true\n", "docs/list.md": "pears\ntrue\n"})
    for old, new in (("Weigh pears.", "Weigh plums."), ("true", "false")):
        assert search(repo, [{"outputs": [edit("docs/page.md")], "changes": [change("change text", old, new)]}]) == [], old


SLOW = "import sys, test_impact_search as t\nfrom pathlib import Path\nold = 'import os\\n\\n\\n\\ndef load_x(p):\\n\\n\\n\\n    return p'\n" \
       "found = t.search(Path(sys.argv[1]), [{'outputs': [t.edit('scripts/a.py')], 'changes': [t.change('change text', old, 'pass', search='no such line')]}])\nprint(len(found))\n"


def test_a_long_run_of_blank_lines_does_not_slow_down_the_search_for_a_text(repo):
    write(repo, {"scripts/a.py": "import os\n\n\n\ndef load_x(p):\n\n\n\n    return p\n", "tests/test_gap.py": "import os" + "\n" * 4000 + "x = 1\n" + ("import os" + "\n \"" * 300) * 5 + "\n"})
    done = subprocess.run([sys.executable, "-B", "-c", SLOW, str(repo)], cwd=Path(__file__).parent, timeout=30, capture_output=True, text=True, check=True)
    assert done.stdout.strip() == "0"


@pytest.mark.parametrize(("pin", "hit"), [
    ("PIN = 'one\\n\\ntwo'\n", True), ("PIN = 'one\\n'\\\n    '\\n'\\\n    'two'\n".replace("\\\n", "\n"), True), ('PIN = """one\n\n\n    two"""\n', True), ("PIN = 'one'\nX = 'two'\n", False),
    ("PIN = 'one two'\n", False)])
def test_blank_lines_of_the_old_text_match_each_spelling_of_a_line_end(repo, pin, hit):
    write(repo, {"docs/page.md": "one\n\ntwo\n", "tests/test_page.py": pin})
    found = search(repo, [{"outputs": [edit("docs/page.md")], "changes": [change("change text", "one\n\ntwo", "three", search="no such line")]}])
    assert files_of(found) == (["tests/test_page.py"] if hit else [])


# --- a text that the change takes out ---

SENTENCE = "Weigh the pears before noon."


@pytest.mark.parametrize(("page", "wanted", "new", "refused"), [
    (f"{SENTENCE}\n", "'the pears before' in", "Weigh the plums at noon.", True), (f"{SENTENCE}\n", "'the pears before' in", "Weigh all the pears before noon.", False),
    (f"{SENTENCE}\nBuy the pears before May.\n", "'the pears before' in", "Weigh the plums at noon.", False), (f"{SENTENCE} Rest.\n", "'noon. Rest' in", "Weigh the plums at noon.", False),
    (f"{SENTENCE} Rest.\n", "'noon. Rest' in", "Weigh the plums.", True), (f"{SENTENCE}\n", "'the pears before' not in", "Weigh the plums at noon.", False)])
def test_a_test_that_pins_a_part_of_the_text_which_goes_is_refused(repo, page, wanted, new, refused):
    write(repo, {"docs/page.md": page, "tests/test_page.py": PINS.format(wanted)})
    task = {"outputs": [edit("docs/page.md")], "changes": [change("change text", SENTENCE, new, search="no such line")]}
    found = search(repo, [task])
    assert files_of(found) == (["tests/test_page.py"] if refused else [])
    if refused:
        assert (found[0]["check"], found[0]["line"], found[0]["field"]) == ("edited-test", 8, "task[0].changes[0]")
        assert "takes" in found[0]["message"] and '{"path": "tests/test_page.py", "action": "edit"}' in found[0]["message"]
        task["changes"][0]["dismiss"] = [{"path": "tests/", "why": "it stays"}]
        assert search(repo, [task]) == []


def test_a_text_that_an_earlier_task_writes_can_go_and_a_later_one_can_bring_it_back(repo):
    write(repo, {"docs/page.md": "# Page\n", "tests/test_page.py": PINS.format("'the pears before' in")})
    adds = {"outputs": [edit("docs/page.md")], "changes": [change("add", None, SENTENCE)]}
    takes = {"outputs": [edit("docs/page.md")], "changes": [change("change text", SENTENCE, "Weigh the plums.", search="no such line")]}
    assert files_of(search(repo, [adds], [takes], at=1)) == ["tests/test_page.py"]
    write(repo, {"docs/page.md": f"{SENTENCE}\n"})
    assert search(repo, [takes], [adds]) == []


def test_a_change_that_names_a_place_takes_no_text_out(repo):
    write(repo, {"docs/page.md": "See docs/page.md for the rows of the page.\n", "tests/test_page.py": PINS.format("'page.md for the rows of' in")})
    for old in ("docs/page.md", "rows"):
        found = search(repo, [{"outputs": [edit("docs/page.md")], "changes": [change("remove", old, None, search="no such line")]}])
        assert [row for row in found if row["check"] == "edited-test"] == [], old


@pytest.mark.parametrize(("page", "old", "refused"), [
    ("Weigh the pears\nbefore noon.\n", SENTENCE, True), ("> Weigh the pears\n> before  noon.\n", SENTENCE, True), ("Weigh the pears\r\nbefore noon.\r\n", SENTENCE, True), ("Weigh the pears before noon.\n", "Weigh the pears\nbefore noon.", True),
    ("# Page\n\n## Old rows\n\nWeigh the pears before noon.\n\n### Deep\n\nx\n\n## New\n", "## Old rows", True), ("# Page\n\n## Old rows\n\nx\n\n### Deep\n\nWeigh the pears before noon.\n", "## Old rows", True),
    ("# Page\n\n## Old rows\n\nx\n\n## New\n\nWeigh the pears before noon.\n", "## Old rows", False), ("# Page\n\n### Old rows\n\nWeigh the pears before noon.\n", "## Old rows", False),
    ("```\n## Old rows\n```\n\nWeigh the pears before noon.\n", "## Old rows", False)])
def test_a_text_is_taken_out_as_the_plan_finds_it(repo, page, old, refused):
    write(repo, {"docs/page.md": page, "tests/test_page.py": PINS.format("'the pears' in")})
    found = search(repo, [{"outputs": [edit("docs/page.md")], "changes": [change("remove", old, None)]}])
    assert files_of(found) == (["tests/test_page.py"] if refused else [])


@pytest.mark.parametrize(("kind", "new", "refused"), [
    ("move", "below ## Rows", False), ("move", "docs/page.md, below ## Rows", False), ("move", "page.md", False), ("move", "docs/other.md", True), ("move", "docs/other.md below ## Rows", True), ("split", "two sentences", False),
    ("split", "Weigh the plums now. Weigh the pears.", False), ("split", "Weigh pears before May. Rest until noon.", True), ("merge", "into the first sentence", False), ("merge", "docs/other.md", True), ("change text", "two sentences", True)])
def test_a_text_that_only_moves_inside_its_file_breaks_no_test(repo, kind, new, refused):
    write(repo, {"docs/page.md": f"{SENTENCE}\n", "docs/other.md": "## Rows\n", "tests/test_page.py": PINS.format("'the pears' in"), "tests/test_whole.py": PINS.format(f"'{SENTENCE}' in")})
    outputs = [edit("docs/page.md"), *([edit("docs/other.md")] if "other" in new else [])]
    found = search(repo, [{"outputs": outputs, "changes": [change(kind, SENTENCE, new, home=["docs/page.md"])]}])
    whole = refused or new.startswith("Weigh the plums")
    assert files_of(found) == [*(["tests/test_page.py"] if refused else []), *(["tests/test_whole.py"] if whole else [])]


def test_a_move_between_two_homes_takes_the_text_from_one_and_brings_it_to_the_other(repo):
    write(repo, {"docs/page.md": f"{SENTENCE}\n", "docs/other.md": "## Rows\n", "tests/test_page.py": PINS.format("'the pears' in"), "tests/test_other.py": PINS.replace("page.md", "other.md").format("'the pears' in")})
    task = {"outputs": [edit("docs/page.md"), edit("docs/other.md")], "changes": [change("move", SENTENCE, "below ## Rows", home=["docs/page.md", "docs/other.md"])]}
    assert files_of(search(repo, [task])) == ["tests/test_page.py"]


@pytest.mark.parametrize(("new", "files"), [("below read_x", []), ("scripts/b.py", ["tests/test_b.py"])])
def test_a_function_that_moves_inside_its_file_keeps_its_users(repo, new, files):
    write(repo, {"scripts/a.py": CODE, "scripts/b.py": "x = 1\n", "tests/test_b.py": CALLER})
    task = {"outputs": [edit("scripts/a.py"), edit("scripts/b.py")], "changes": [change("move", "load_x", new, home=["scripts/a.py"])]}
    assert files_of(search(repo, [task])) == files


# --- the users of a file that goes ---

def test_the_users_of_a_deleted_file_are_refused(repo):
    write(repo, {"scripts/a.py": CODE, "scripts/b.py": "from a import load_x\n", "scripts/c.py": "import b\n", "tests/test_b.py": CALLER, "tests/test_n.py": "P = 'scripts/a.py'\n"})
    task = {"outputs": [edit("scripts/a.py", "delete")]}
    found = search(repo, [task])
    assert files_of(found) == ["scripts/b.py", "tests/test_b.py", "tests/test_n.py"]
    assert {(row["check"], row["severity"]) for row in found} == {("old-name", "ERROR")} and "deletes" in found[0]["message"] and '"path": "scripts/b.py"' in found[0]["message"]
    for old in ("the whole file", "scripts/a.py"):
        gone = {**task, "changes": [change("remove", old, None)]}
        assert files_of(search(repo, [gone])) == ["scripts/b.py", "tests/test_b.py", "tests/test_n.py"], old
        gone["changes"][0]["dismiss"] = [{"path": "tests", "why": "they go later"}]
        assert files_of(search(repo, [gone])) == ["scripts/b.py"], old
    assert files_of(search(repo, [{"outputs": [*task["outputs"], edit("scripts/b.py"), edit("tests/test_b.py")]}])) == ["tests/test_n.py"]
    assert search(repo, [{"outputs": [edit("scripts/a.py")]}]) == [], "an edited file keeps its users"


def test_a_script_that_another_task_updates_gives_a_note_and_a_test_does_not(repo):
    write(repo, {"scripts/a.py": CODE, "scripts/b.py": "from a import load_x\n", "tests/test_b.py": CALLER})
    notes = []
    found = search(repo, [{"outputs": [edit("scripts/a.py", "delete")]}, {"outputs": [edit("scripts/b.py"), edit("tests/test_b.py")]}], notes=notes)
    assert files_of(found) == ["tests/test_b.py"] and len(notes) == 1 and "scripts/b.py" in notes[0] and "QZX-S01-01-02" in notes[0]


def test_the_users_of_a_moved_file_are_those_of_its_old_place(repo):
    write(repo, {"lib/b.py": CODE, "tests/test_old.py": "P = 'lib/b.py'\n", "tests/test_new.py": "P = 'core/b.py'\n"})
    row, = search(repo, [{"outputs": [edit("core/b.py", "move", moved_from="lib/b.py")]}])
    assert row["file"] == "tests/test_old.py" and "moves" in row["message"] and "lib/b.py" in row["message"]


def test_the_users_of_each_file_below_a_deleted_folder_are_refused(repo):
    write(repo, {"lib/b.py": CODE, "lib/c.py": "import b\n", "scripts/d.py": "P = 'lib/b.py'\n", "tests/test_w.py": "WORD = 'lib'\n"})
    assert files_of(search(repo, [{"outputs": [edit("lib", "delete")]}])) == ["scripts/d.py"]


# --- code that nobody can read to its end ---

def test_two_scripts_that_import_one_name_from_each_other_end_no_search(repo):
    for own, other in (("one", "two"), ("two", "one")):
        write(repo, {f"scripts/{own}.py": f"from {other} import PLACE\n\nROWS = list(PLACE.iterdir())\n"})
    assert read(repo, "docs/page.md") == []


def test_a_folder_with_too_many_places_gives_a_note(repo):
    names = ", ".join(f"'d{k}'" for k in range(9))
    write(repo, {"docs/page.md": "x\n", "tests/test_many.py": f"from pathlib import Path\n\nfor a in ({names}):\n    for b in ({names}):\n        ROWS = list((Path(a) / b).glob('*.md'))\n"})
    notes = []
    assert read(repo, "docs/page.md", notes=notes) == []
    assert len(notes) == 1 and "tests/test_many.py:5" in notes[0]


# --- the documents that name a file which goes ---

NAMING = {".github/workflows/ci.yml": "run: python scripts/a.py\n", "docs/index.md": "Run `python scripts/a.py`.\n", "docs/win.txt": "scripts\\a.py\n", "docs/far.md": "other/a.py and data.py\n", "tests/test_a.py": "P = 'scripts/a.py'\n",
          "other/a.py": "x = 1\n"}


@pytest.mark.parametrize("out", [edit("scripts/a.py", "delete"), edit("core/a.py", "move", moved_from="scripts/a.py")])
def test_each_file_that_names_a_file_which_goes_is_refused(repo, out):
    write(repo, {"scripts/a.py": CODE, **NAMING, "docs/new.md": "core/a.py\n"})
    found = search(repo, [{"outputs": [out]}])
    assert files_of(found) == [".github/workflows/ci.yml", "docs/index.md", "docs/win.txt", "tests/test_a.py"]
    assert all(row["check"] == "old-name" and "scripts/a.py" in row["message"] and f'"path": "{row["file"]}"' in row["message"] for row in found)
    notes = []
    found = search(repo, [{"outputs": [out, edit("docs/index.md")], "changes": [change("remove", "the whole file", None, home=["scripts/a.py"], dismiss=[{"path": ".github", "why": "it goes later"}])]},
                          {"outputs": [edit("docs/win.txt")]}], notes=notes)
    assert files_of(found) == ["tests/test_a.py"] and len(notes) == 1 and "docs/win.txt" in notes[0]


@pytest.mark.parametrize(("old", "new", "silent"), [
    ("src/scripts/a.py", "scripts/a.py", "scripts/a.py"), ("scripts/a.py", "a.py", "a.py"), ("scripts/a.py", "a.py", "./a.py"), ("scripts/a.py", "tools/a.py", "tools/a.py"), ("a.py", "scripts/a.py", "scripts/a.py"),
    ("a.py", "scripts/a.py", "./scripts/a.py"), ("scripts/data.py", "a.py", "a.py"), ("src/scripts/a.py", "a.py", "a.py")])
def test_a_move_finds_the_users_of_the_old_path_beside_those_of_the_new_one(repo, old, new, silent):
    write(repo, {old: CODE, ".github/workflows/ci.yml": f"run: python {old}\n", "README.md": f"Run `{old}`.\n", "docs/win.txt": old.replace("/", "\\") + "\n", "docs/new.md": f"Run {silent} now.\n", "docs/both.md": f"{new}\n{old}\n"})
    found = search(repo, [{"outputs": [edit(new, "move", moved_from=old)]}])
    assert files_of(found) == [".github/workflows/ci.yml", "README.md", "docs/both.md", "docs/win.txt"]
    assert found[2]["line"] == 2


def test_a_move_finds_a_user_that_names_only_the_last_folder_of_the_old_path(repo):
    write(repo, {"src/scripts/a.py": CODE, "src/README.md": "Run scripts/a.py.\n", "docs/new.md": "Run a.py.\n"})
    assert files_of(search(repo, [{"outputs": [edit("a.py", "move", moved_from="src/scripts/a.py")]}])) == ["src/README.md"]


def test_a_file_that_names_and_changes_give_one_message(repo):
    write(repo, {"scripts/a.py": CODE, "docs/index.md": "Run scripts/a.py, then scripts/a.py again.\n"})
    row, = search(repo, [{"outputs": [edit("scripts/a.py", "delete")], "changes": [change("remove", "scripts/a.py", None)]}])
    assert row["message"].count("then scripts/a.py again") == 1


def test_a_file_that_no_parser_reads_ends_no_search(repo):
    write(repo, {"scripts/a.py": "LIMIT = 3\nprint LIMIT\n", "scripts/b.py": "from a import LIMIT\n", "scripts/bad.py": "def (:\n  LIMIT\n", "scripts/null.py": "x = '\\0'\nLIMIT\n"})
    assert files_of(search(repo, [{"outputs": [edit("scripts/a.py")], "changes": [change("remove", "LIMIT", None)]}])) == ["scripts/b.py", "scripts/bad.py", "scripts/null.py"]


# --- a method that goes with a rewritten class ---

@pytest.mark.parametrize(("new", "files"), [
    ("class Shelf:\n    def fetch(self, path):\n        return path", ["src/user.py"]), ("class Shelf:\n    size = 1", ["src/user.py"]),
    ("class Shelf:\n    def load(self, path):\n        return [path]", []), ("class Rack:\n    def load(self, path):\n        return path", ["src/user.py"])], ids=["renamed", "removed", "kept", "other class"])
def test_a_rewritten_class_that_drops_a_method_finds_the_users_of_the_method(repo, new, files):
    old = "class Shelf:\n    def load(self, path):\n        return path"
    write(repo, {"src/shelf.py": f"{old}\n", "src/user.py": "from shelf import Shelf\n\nShelf().load(2)\n", "src/other.py": "import json\n\nROWS = json.load(open('a'))\n", "docs/guide.md": "We load the truck.\n"})
    assert files_of(search(repo, [{"outputs": [edit("src/shelf.py")], "changes": [change("change text", old, new)]}])) == files


# --- a use of a renamed member without a dot ---

LIMITS = "from dataclasses import dataclass\n\n\n@dataclass\nclass Limits:\n    row_limit: int = 3\n"
METHOD = "class M:\n    def row_limit(self):\n        return 1\n"


@pytest.mark.parametrize(("home", "user", "hit"), [
    (LIMITS, "from m import Limits\n\nLimits(row_limit=5)\n", True), (LIMITS, "from m import Limits\n\nLimits(\n    row_limit=5,\n)\n", True), (LIMITS, "def f(row_limit):\n    from m import Limits\n    return Limits(row_limit=row_limit)\n", True),
    (LIMITS, "from m import Limits\n\n\nclass Small(Limits):\n    row_limit: int = 2\n", True), (LIMITS, "def f(x):\n    return getattr(x, 'row_limit')\n", True),
    (METHOD, "from m import M\n\n\nclass K(M):\n    def row_limit(self):\n        return 2\n", True), (METHOD, "import m\n\n\nclass J(m.M):\n    pass\n\n\nclass K(J):\n    def row_limit(self):\n        return 2\n", True),
    (METHOD, "class K:\n    def row_limit(self):\n        return 2\n", False), (METHOD, "class K:\n    row_limit = 2\n", False), (LIMITS, "row_limit = 5\nprint(row_limit)\n", False), (LIMITS, "def f(row_limit=5):\n    return row_limit\n", False),
    (LIMITS, "# the row_limit of a page\n", False)])
@pytest.mark.parametrize("old", ["row_limit", "qualified"])
def test_a_renamed_member_is_found_without_a_dot_too(repo, home, user, hit, old):
    write(repo, {"src/m.py": home, "src/a.py": user, "docs/guide.md": "The 'row_limit' of a page.\n", "docs/rows.json": '{"row_limit": 3}\n', "tools/rows.sh": "row_limit=3\n"})
    typed = old if old == "row_limit" else f"{'M' if home is METHOD else 'Limits'}.row_limit"
    assert files_of(search(repo, [{"outputs": [edit("src/m.py")], "changes": [change("rename", typed, "max_rows")]}])) == (["src/a.py"] if hit else [])


BOX = "from dataclasses import dataclass\n\n\n@dataclass\nclass Box:\n    row_limit: int = 1\n\n    @classmethod\n    def make(cls):\n        return cls(row_limit=2)\n\n    def f(self, row_limit):\n        return self.f(row_limit=3)\n\n\nBox(row_limit=2)\n"


@pytest.mark.parametrize(("user", "hit"), [
    (BOX, False), (f"from m import Limits\n{BOX}", False), ("import requests\n\nrequests.get('u', row_limit=3)\n", False), ("from httpx import Client\n\nClient(row_limit=3)\n", False), ("from n import fetch\n\nfetch('u', row_limit=3)\n", False),
    ("from m import Limits\nfrom n import fetch\nfrom httpx import Client\n\nfetch('u', row_limit=3)\nClient(row_limit=3).get(row_limit=2)\nprint(Limits)\n", False), ("from httpx import Limits\n\nLimits(row_limit=3)\n", False),
    ("ROW = {'row_limit': 3}\n", False), ("ROW = {'row_limit': 3}  # the row_limit of a page\n", False), ("from m import Limits\n\nROW = {'row_limit': 3}\n", False), ("def f(make):\n    return make(row_limit=3)  # row_limit=3\n", False),
    ("from k import Small\n\nSmall(row_limit=3)\n", True), ("import m as x\n\nx.Limits(row_limit=3)\n", True), ("from m import Limits as L\n\nL(row_limit=3)\n", True), ("from m import *\n\nmake()(row_limit=3)\n", True),
    ("from m import Limits\n\n\ndef f(kind: type[Limits]):\n    return kind(row_limit=3)\n", True), ("from dataclasses import replace\n\nfrom m import Limits\n\nreplace(Limits(), row_limit=3)\n", True),
    ("from m import Limits\n\n\nclass Own(Limits):\n    @classmethod\n    def make(cls):\n        return cls(row_limit=3)\n", True), ("from unittest.mock import patch\n\npatch.object(\n    x,\n    'row_limit', 3)\n", True),
    ("from m import Limits\n\n\nclass A:\n    limits = Limits()\n\n    def f(self):\n        return self.limits._replace(row_limit=3)\n", True), ("from m import Limits\n\nLIMITS = Limits()\nLIMITS.client.get(row_limit=3)\ndict(row_limit=3)\n", False),
    ("from operator import attrgetter\n\nattrgetter('row_limit')(x)\n", True)])
def test_a_keyword_counts_only_in_a_call_that_can_be_of_the_class(repo, user, hit):
    write(repo, {"src/m.py": LIMITS, "src/n.py": "def fetch(url, row_limit=1):\n    return url\n", "src/k.py": "from m import Limits\n\n\nclass Small(Limits):\n    pass\n", "src/a.py": user})
    assert files_of(search(repo, [{"outputs": [edit("src/m.py")], "changes": [change("rename", "Limits.row_limit", "Limits.max_rows")]}])) == (["src/a.py"] if hit else [])


def test_a_removed_member_is_searched_in_a_text_as_before(repo):
    write(repo, {"src/m.py": LIMITS, "src/a.py": "def f(row):\n    return row['row_limit']\n", "src/b.py": "def f(row):\n    return row._replace(row_limit=3)\n"})
    assert files_of(search(repo, [{"outputs": [edit("src/m.py")], "changes": [change("remove", "row_limit", None)]}])) == ["src/a.py", "src/b.py"]


@pytest.mark.parametrize(("user", "hit"), [("window.addEventListener('load', f)\n", False), ("load = 3\n", False), ("class Rack extends Shelf {\n  load = () => 3\n}\n", True), ("new Shelf().load()\n", True)])
def test_a_word_of_a_script_is_no_use_of_a_renamed_method(repo, user, hit):
    write(repo, {"src/shelf.js": "export class Shelf {\n  load() {\n    return 1\n  }\n}\n", "src/a.js": user})
    assert files_of(search(repo, [{"outputs": [edit("src/shelf.js")], "changes": [change("rename", "Shelf.load", "Shelf.fetch")]}])) == (["src/a.js"] if hit else [])


@pytest.mark.parametrize("more", [{"new": "def max_rows(self):"}, {"kind": "change signature", "new": "def row_limit(self, a):"}])
def test_the_users_of_an_override_are_users_of_the_renamed_method(repo, more):
    write(repo, {"src/m.py": METHOD, "src/k.py": "from m import M\n\n\nclass K(M):\n    def row_limit(self):\n        return 2\n", "tests/test_k.py": "from k import K\n\nassert K().row_limit() == 2\n",
                 "src/own.py": "class Own:\n    def row_limit(self):\n        return 3\n", "tests/test_own.py": "from own import Own\n\nassert Own().row_limit() == 3\n"})
    task = {"outputs": [edit("src/m.py")], "changes": [change(old="def row_limit(self):", **more)]}
    assert files_of(search(repo, [task])) == ["src/k.py", "tests/test_k.py"]


@pytest.mark.parametrize(("text", "told"), [
    ("class Later:\n    def row_limit(self):\n        return 4", False), ("row_limit = 4", False), ("from m import M\n\nROWS = getattr(M(), 'row_limit')", True), ("class K(M):\n    def row_limit(self):\n        return 4", True),
    ("import requests\n\nrequests.get(row_limit=4)", False), ("from k import K\n\nK(row_limit=4)", True)])
def test_a_text_of_another_task_is_read_like_a_file(repo, text, told):
    write(repo, {"src/m.py": METHOD, "src/k.py": "from m import M\n\n\nclass K(M):\n    pass\n"})
    task, notes = {"outputs": [edit("src/m.py")], "changes": [change(old="M.row_limit", new="M.max_rows")]}, []
    later = {"outputs": [edit("src/n.py", "create")], "changes": [change("add", None, text, home=["src/n.py"])]}
    assert search(repo, [task, later], notes=notes) == [] and any("src/n.py" in note for note in notes) == told
