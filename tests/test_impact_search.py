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


def search(repo, *sprints, at=0, notes=None, version=2):
    spec = plan(*sprints, version=version)
    found = im.search_changes(spec, spec["sprints"][at]["sessions"][0], root=repo, notes=notes)
    assert isinstance(found, list) and all(set(row) == KEYS for row in found)
    assert found == sorted(found, key=lambda row: (row["file"], row["line"]))
    return found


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
