"""What a command wrote, the comparison of the real things, and the run record of a session."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import run_records
from run_copies import listing, open_copies, restore_copies
from run_records import (
    RealChange,
    changed_things,
    read_runs,
    real_texts,
    real_things,
    store,
    tree_of,
    written_paths,
)
from run_samples import (
    git,
    guard,  # noqa: F401  -- the fixture runs for every test here
    link_folder,
    repository,
    write,
)

FILES = {"docs/a.md": "# A\n", "docs/index.md": "old\n", "gone.md": "g\n", "src/a b.py": "x = 1\n", ".gitignore": "*.log\nbuild/\n"}


@pytest.fixture
def repo(tmp_path):
    return repository(tmp_path / "project", FILES)


@pytest.fixture
def home(tmp_path, monkeypatch):
    """The settings folder of a user with a settings file and a plugin cache."""
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "home"))
    write(tmp_path / "home", {"settings.json": "{}\n", "plugins/cache/shop/tool/1.0/a.py": "a\n"})
    return tmp_path / "home"


# ---- what a command wrote

def test_each_written_file_has_its_path_from_the_project_root(repo):
    with open_copies([repo], root=repo / "docs") as copies:
        copy = copies[repo]
        assert written_paths(copies) == []
        write(copy, {"docs/index.md": "new\n", "docs/new.md": "n\n", "src/a b.py": "y = 1\n"})
        (copy / "gone.md").unlink()
        assert written_paths(copies) == ["../gone.md", "../src/a b.py", "index.md", "new.md"]
        restore_copies(copies)
        assert written_paths(copies) == []


def test_a_file_that_a_git_ignore_rule_covers_does_not_count(repo):
    with open_copies([repo], root=repo) as copies:
        write(copies[repo], {"run.log": "l\n", "build/out/x.txt": "x\n", ".own_cache/.gitignore": "# made by a tool\n*\n", ".own_cache/v/x": "x\n", "kept/.gitignore": "*.tmp\n"})
        assert written_paths(copies) == ["kept/.gitignore"]


def test_a_tracked_file_counts_although_a_rule_covers_it(repo):
    write(repo, {"old.log": "o\n"})
    git(repo, "add", "-f", "old.log")
    with open_copies([repo], root=repo) as copies:
        write(copies[repo], {"old.log": "other\n"})
        assert written_paths(copies) == ["old.log"]


def test_the_same_bytes_are_no_change(repo):
    with open_copies([repo], root=repo) as copies:
        (copies[repo] / "docs/index.md").unlink()
        write(copies[repo], {"docs/index.md": "old\n"})
        os.utime(copies[repo] / "docs/index.md", (1, 1))
        assert written_paths(copies) == []


def test_a_reading_in_between_shows_only_the_later_writes(repo):
    with open_copies([repo], root=repo) as copies:
        write(copies[repo], {"one.md": "1\n"})
        before = listing(copies)
        write(copies[repo], {"two.md": "2\n"})
        assert written_paths(copies, before) == ["two.md"]
        (copies[repo] / "one.md").unlink()
        assert written_paths(copies, before) == ["one.md", "two.md"]


def test_a_changed_git_folder_of_the_copy_leads_to_no_other_repository(repo, tmp_path):
    other = repository(tmp_path / "other", {".gitignore": "*.md\n"})
    with open_copies([repo], root=repo) as copies:
        git(copies[repo], "config", "core.worktree", other.as_posix())
        write(copies[repo], {"new.md": "n\n"})
        link_folder(copies[repo] / "link", other)
        assert written_paths(copies) == ["link", "new.md"]


# ---- the real things

def test_nothing_changed(repo, home):
    assert changed_things(real_things([repo]), real_things([repo])) == []


@pytest.mark.parametrize(("where", "name"), [("repo", "docs/a.md"), ("repo", "new/deep.md"), ("home", "settings.json"), ("home", "plugins/cache/shop/tool/1.0/b.py")])
def test_a_change_of_a_real_thing_is_named(repo, home, where, name):
    place, before = {"repo": repo, "home": home}[where], real_things([repo])
    write(place, {name: "other\n"})
    assert changed_things(before, real_things([repo])) == [(Path(os.path.abspath(place)) / name).as_posix()]


def test_a_missing_settings_file_and_a_missing_cache_are_a_state_too(repo, tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "absent"))
    before = real_things([repo])
    write(tmp_path, {"absent/settings.json": "{}"})
    assert [Path(name).name for name in changed_things(before, real_things([repo]))] == ["settings.json"]


def test_the_files_of_the_authors_do_not_count(repo, home):
    write(repo, {"plans/bodies/ABC-fields-S01-01.json": "{}"})
    ways = {"bodies_dir": repo / "plans/bodies", "abbrev": "ABC"}
    before, tree = real_things([repo], **ways), tree_of([repo], **ways)
    write(repo, {"plans/bodies/ABC-fields-S01-01.json": "{ }", "plans/bodies/ABC-bodies-plan.md": "b\n"})
    assert changed_things(before, real_things([repo], **ways)) == []
    assert tree_of([repo], **ways) == tree
    write(repo, {"plans/bodies/XYZ-fields.json": "{}", "plans/bodies/ABC-sub/in.md": "i\n"})
    assert len(changed_things(before, real_things([repo], **ways))) == 2
    assert tree_of([repo], **ways) != tree


def test_the_error_names_each_path():
    assert "a.md, b.md" in str(RealChange(["a.md", "b.md"]))
    assert RealChange(["a.md"]).paths == ["a.md"]


def test_the_hash_of_the_tree_moves_with_each_change(repo):
    seen = {tree_of([repo])}
    assert tree_of([repo]) in seen
    steps = [lambda: write(repo, {"docs/a.md": "two\n"}), lambda: write(repo, {"docs/a.md": "six\n"}), lambda: write(repo, {"new.md": "n\n"}),
             lambda: git(repo, "add", "docs/a.md"), lambda: write(repo, {"docs/a.md": "ten\n"}), lambda: git(repo, "add", "docs/a.md"),
             lambda: (repo / "gone.md").unlink(), lambda: git(repo, "commit", "-q", "-m", "second")]
    for step in steps:
        step()
        seen.add(tree_of([repo]))
    assert len(seen) == len(steps) + 1


def test_a_repository_without_a_commit_has_a_hash(tmp_path):
    repo = repository(tmp_path / "empty", {"a.md": "a\n"}, commit=False)
    first = tree_of([repo])
    git(repo, "add", "-A")
    assert tree_of([repo]) != first


# ---- the names in a text

def test_the_path_of_the_copy_becomes_the_real_one_in_each_spelling(repo):
    with open_copies([repo], root=repo) as copies:
        copy = copies[repo]
        assert real_texts(f"at {copy.as_posix()}/docs/a.md:3", copies) == f"at {repo.as_posix()}/docs/a.md:3"
        assert real_texts(str(copy), copies) == str(repo)
        assert real_texts(f"{copy}-2 {copy}2", copies) == f"{copy}-2 {copy}2"
        if os.name == "nt":
            assert real_texts(json.dumps(str(copy / "docs")), copies) == json.dumps(str(repo / "docs"))
            drive = copy.as_posix()
            assert real_texts(f"/{drive[0].lower()}{drive[2:]}/x", copies) == f"/{repo.drive[0].lower()}{repo.as_posix()[2:]}/x"
            assert real_texts(str(copy).lower(), copies) == str(repo)


# ---- the record

ROW = {"field": "f", "command": "c", "output": "3\n", "errors": "", "bytes": 2, "states": {"today": "passed"}, "not_run": None}


def test_a_record_comes_back_and_its_counts_add_up(tmp_path):
    rows = [ROW, {**ROW, "states": {"today": "failed: x"}}, {**ROW, "not_run": "it is paid", "states": {}}]
    path = store("S01-02", rows, folder=tmp_path, abbrev="ABC", repositories={".": "1234"})
    assert path.name == "ABC-S01-02-Runs.json"
    data = path.read_bytes()
    assert b"\r" not in data
    assert data.endswith(b"}\n")
    found = read_runs(tmp_path, "ABC", "S01-02")
    assert found["counts"] == {"typed": 3, "ran": 2, "not_run": 1, "passed": 1}
    assert (found["records"], found["repositories"], found["session"]) == (rows, {".": "1234"}, "S01-02")
    assert list(found) == sorted(found)


def test_an_absent_a_broken_and_an_older_record_are_none(tmp_path):
    assert read_runs(tmp_path, "ABC", "S01-01") is None
    for text in ("", "{", "[]", "3", '{"version": 0, "records": []}', '{"version": 1}', '{"version": 1, "records": [3]}', b"\xff\xfe"):
        write(tmp_path, {"ABC-S01-01-Runs.json": text})
        assert read_runs(tmp_path, "ABC", "S01-01") is None


def test_a_long_output_is_cut_and_its_size_stays(tmp_path):
    long = "ä" * run_records.MOST_KEPT
    store("S01-01", [{**ROW, "output": long, "bytes": len(long.encode())}], folder=tmp_path, abbrev="ABC")
    row = read_runs(tmp_path, "ABC", "S01-01")["records"][0]
    assert row["cut"] is True
    assert row["bytes"] == 2 * run_records.MOST_KEPT
    assert row["output"] == "ä" * (run_records.MOST_KEPT // 2)


def test_a_key_of_a_later_writer_stays_behind_the_build_only(tmp_path):
    store("S01-01", [ROW], folder=tmp_path, abbrev="ABC")
    path = tmp_path / "ABC-S01-01-Runs.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), "refusals": [1]}))
    store("S01-01", [], folder=tmp_path, abbrev="ABC", at="start")
    assert read_runs(tmp_path, "ABC", "S01-01")["refusals"] == [1]
    assert read_runs(tmp_path, "ABC", "S01-01")["counts"]["typed"] == 0
    store("S01-01", [], folder=tmp_path, abbrev="ABC")
    assert "refusals" not in read_runs(tmp_path, "ABC", "S01-01")


def test_the_script_writes_no_bytecode(tmp_path):
    done = subprocess.run([sys.executable, "-c", "import sys, run_records; print(sys.dont_write_bytecode)"], capture_output=True, text=True, check=True, timeout=60,
                          cwd=Path(run_records.__file__).parent, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "", "PYTHONPYCACHEPREFIX": str(tmp_path)}, stdin=subprocess.DEVNULL)
    assert done.stdout.strip() == "True"
