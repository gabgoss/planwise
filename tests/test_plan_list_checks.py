"""Tests for scripts/plan_list_checks.py: lists and generated files that a change makes stale."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import plan_checks as pc
import plan_list_checks as lc
import test_plan_checks
from plan_sample_runs import check_failures
from simulated_error import simulated_errors
from test_plan_checks import one, run, tree, write

root = test_plan_checks.root  # the fixture
OLD = ["lint", "types", "unit", "docs", "links", "spell", "size", "names"]
LISTED = ", ".join(f"`{name}`" for name in OLD)
CODE = f"GATES = ({', '.join(json.dumps(name) for name in OLD)})\n"
CHANGE = {"kind": "change member list", "old": CODE.strip(), "new": f"{CODE.strip()[:-1]}, \"licenses\")", "keeps": OLD, "keeps_from": "tools/gates.py GATES"}
EDIT = {"outputs": [{"path": "tools/gates.py", "action": "edit"}], "changes": [CHANGE]}


@pytest.fixture
def repo(root):
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    write(root, {"tools/gates.py": CODE})
    return root


def with_change(**more):
    return {**EDIT, "changes": [{**CHANGE, **more}]}


def hits(root, *tasks, check="member-list", files=None, **more):
    write(root, files or {})
    return run(tree(list(tasks or (EDIT,)), **more), root, check, at="lint")


def test_the_entries_have_their_moments_and_both_samples():
    held = {row["id"]: row for row in lc.CHECKS}
    assert set(held) == {"member-list", "unlisted-generator"} < {row["id"] for row in pc.CHECKS}
    for row in lc.CHECKS:
        assert (row["versions"], row["moments"], row["severity"]) == ((2,), ("lint", "build"), "WARNING") and check_failures(row) == []


# ---- member-list

LISTS = {
    "a sentence": f"# Build\n\nThe gates are {LISTED}.\n", "list items": "# Build\n\n" + "".join(f"- **{name}**: a gate\n" for name in OLD),
    "a table": "# Build\n\n| Gate | Why |\n|---|---|\n" + "".join(f"| `{name}` | a gate |\n" for name in OLD), "six members": "# Build\n\nRun lint, types, unit, docs, links and size.\n",
    "code": f"names = [{', '.join(map(repr, OLD))}]\n", "one a line": "gates:\n" + "".join(f"  - {name}\n" for name in OLD), "keys": "".join(f"{name}: yes\n" for name in OLD),
}


@pytest.mark.parametrize("text", LISTS.values(), ids=LISTS)
def test_a_list_without_the_new_member_is_reported(repo, text):
    row = one(hits(repo, files={"docs/build.md": text}), "WARNING", "docs/build.md", "licenses", '"path": "docs/build.md"')
    assert (row["file"], row["session"], row["field"]) == ("docs/build.md", "S01-01", "task[0].changes[0]")
    assert "lint" in text.split("\n")[row["line"] - 1] and row["command"] == text.split("\n")[row["line"] - 1].strip()


@pytest.mark.parametrize("text", ["There are eight gates.\n", "All 8 build gates pass.\n", "Eight gates run.\n"])
def test_the_old_number_beside_the_name_of_the_set_is_reported(repo, text):
    one(hits(repo, files={"docs/build.md": text}), "WARNING", "9")


@pytest.mark.parametrize("text", [f"The gates are {LISTED} and `licenses`.\n", "The gates are lint and types.\n", "We lint the code. The types help. A unit is small. Read the docs.\n", "There are nine gates.\n",
                                  "There are eight rows.\n", "They are 8 and gates help.\n", "lint, a, types, b, unit, c, docs, d, links, e, spell, f, size\n", "The community, prototypes and linting.\n", "| lint | a |\n" + "x\n" * 40 + "| types | b |\n" + "x\n" * 40 + "| unit | c |\n"])
def test_a_list_of_today_and_words_that_are_no_list_pass(repo, text):
    assert hits(repo, files={"docs/build.md": text}) == []


def test_three_members_make_a_list_and_two_do_not(repo):
    one(hits(repo, files={"docs/build.md": "Run lint, types and unit first.\n"}), "WARNING", "licenses")
    assert hits(repo, files={"docs/build.md": "Run lint and types first.\n"}) == []


def test_a_removed_member_that_a_list_still_holds_is_reported(repo):
    task = with_change(new=CODE.replace(', "names"', "").strip(), keeps=OLD[:-1])
    one(hits(repo, task, files={"docs/build.md": f"{LISTED}\n"}), "WARNING", "names")
    assert hits(repo, task, files={"docs/build.md": f"{', '.join(OLD[:-1])}\n"}) == []


@pytest.mark.parametrize("path", ["docs/build.md", "./docs/build.md", "docs\\build.md", "docs", "docs/"])
def test_a_dismiss_entry_settles_a_file_or_a_folder(repo, path):
    task = with_change(dismiss=[{"path": path, "why": "It lists the gates of the old build."}])
    assert hits(repo, task, files={"docs/build.md": f"{LISTED}\n"}) == []


def test_an_output_of_the_task_an_ignored_file_and_a_history_are_left_out(repo):
    task = {**EDIT, "outputs": [*EDIT["outputs"], {"path": "docs/build.md", "action": "edit"}], "changes": [{**CHANGE, "home": ["tools/gates.py"]}]}
    assert hits(repo, task, files={"docs/build.md": f"{LISTED}\n", ".gitignore": "out/\n", "out/a.md": f"{LISTED}\n", "CHANGELOG.md": f"{LISTED}\n"}) == []


def test_another_kind_of_change_and_two_members_give_no_hit(repo):
    files = {"docs/build.md": f"{LISTED}\n"}
    assert hits(repo, with_change(kind="change text"), files=files) == [] == hits(repo, with_change(keeps=OLD[:2]), files=files)
    for keeps in (None, "lint", [7, None, "", "`"], ["(", "[a", "*"]):
        assert hits(repo, with_change(keeps=keeps), files=files) == []


def test_two_tasks_that_edit_the_files_of_one_list_need_an_order_and_a_fact(repo):
    fact = {"id": "gates", "kind": "set", "value": OLD}
    docs = {"outputs": [{"path": "docs/build.md", "action": "edit"}], "steps": [{"text": "List the gates."}]}
    files = {"docs/build.md": f"{LISTED}\n"}
    one(hits(repo, EDIT, docs, files=files), "WARNING", "QZX-S01-01-02 writes it", "depends_on", "{fact:<id>}")
    later = {**docs, "depends_on": [{"task": "QZX-S01-01-01", "why": "It adds the gate."}]}
    assert "depends_on" not in one(hits(repo, EDIT, later, files=files), "WARNING", "{fact:<id>}")["message"]
    citing = [{**task, "steps": [{"text": "Write {fact:gates}."}]} for task in (EDIT, docs)]
    assert "one fact" not in one(hits(repo, *citing, files=files, facts=[fact]), "WARNING", "depends_on")["message"]
    assert hits(repo, citing[0], {**citing[1], "depends_on": later["depends_on"]}, files=files, facts=[fact]) == []


# ---- unlisted-generator

@pytest.mark.parametrize("head", ["<!-- Generated from tools/gates.py. -->", "# Do not edit. Change `gates.py` and run make.", "// This file is auto-generated by tools/*", "Do not edit this file by hand: the source is in `tools/`."])
def test_a_generated_file_that_names_an_edited_source_is_reported(repo, head):
    row = one(hits(repo, check="unlisted-generator", files={"docs/gates.md": f"\n{head}\n\nrows\n"}), "WARNING", "docs/gates.md", "made_by")
    assert (row["line"], row["command"], row["field"], row["session"]) == (2, head, "task[0].outputs[0]", "S01-01")


@pytest.mark.parametrize("text", ["Generated from tools/other.py.\n", "This page names tools/gates.py.\n", "\n" * 30 + "Generated from tools/gates.py.\n", "Generated from src/tools/gates.pyx.\n",
                                  "This page is not generated from tools/gates.py.\n", "Generated from tools of the shop.\n"])
def test_another_source_and_a_plain_page_pass(repo, text):
    assert hits(repo, check="unlisted-generator", files={"docs/gates.md": text}) == []


def test_an_output_a_dismissal_and_the_config_settle_a_generated_file(repo):
    files = {"docs/gates.md": "Generated from tools/gates.py.\n"}
    made = {"path": "docs/gates.md", "action": "edit", "made_by": "python tools/gates.py"}
    assert hits(repo, EDIT, {"outputs": [made]}, check="unlisted-generator", files=files) == []
    assert hits(repo, with_change(dismiss=[{"path": "docs", "why": "The next release writes it."}]), check="unlisted-generator", files=files) == []


def test_a_generated_entry_of_the_config_settles_its_file(repo):
    files = {"docs/gates.md": "Generated from tools/gates.py.\n", "planwise/config.yaml": (
        "project:\n  name: \"Barn\"\nrepos:\n  - path: .\n    generated:\n      - from: [tools/gates.py]\n        writes: [docs/gates.md]\n        command: python tools/gates.py\n")}
    assert hits(repo, check="unlisted-generator", files=files) == []
    files["planwise/config.yaml"] = files["planwise/config.yaml"].replace("docs/gates.md", "docs/other.md")
    one(hits(repo, check="unlisted-generator", files=files), "WARNING", "docs/gates.md")


def test_a_tracked_file_and_a_new_one_are_both_read(repo):
    write(repo, {"docs/old.md": f"{LISTED}\n", "docs/new.csv": f"{LISTED}\n", "docs/.x/deep page.md": f"{LISTED}\n"})
    subprocess.run(["git", "add", "docs/old.md"], cwd=repo, check=True)
    assert [row["file"] for row in hits(repo)] == ["docs/old.md", "docs/.x/deep page.md"]
    (repo / "docs/old.md").write_text("Changed on the disk only.\n", encoding="utf-8")
    assert [row["file"] for row in hits(repo)] == ["docs/.x/deep page.md"]


def test_a_project_without_git_says_that_nobody_searched(root):
    notes = []
    run(tree([EDIT]), root, at="lint", notes=notes)
    assert any("member-list" in line and "git" in line for line in notes)


BOTH = {"member-list", "unlisted-generator"}


def _ran(root):
    done, notes = {}, []
    run(tree([EDIT]), root, at="lint", ran=done, notes=notes)
    return BOTH & set(done), [note for note in notes if note.startswith(tuple(BOTH))]


def test_each_check_that_git_did_not_serve_is_incomplete(root, monkeypatch):
    done, notes = _ran(root)
    assert done == set() and {note.split()[0] for note in notes} == BOTH and all("git" in note for note in notes)
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    assert _ran(root) == (BOTH, [])
    monkeypatch.setattr(lc, "_git", lambda *_words, **_more: None)
    assert _ran(root)[0] == set()


def test_a_new_file_that_nobody_can_read_leaves_both_checks_incomplete(repo, monkeypatch):
    write(repo, {"docs/shut.md": f"{LISTED}\n"})
    real = Path.read_bytes
    with simulated_errors() as sim:
        def flaky(path):
            if path.name == "shut.md":
                raise sim.error(PermissionError("denied"))
            return real(path)
        monkeypatch.setattr(Path, "read_bytes", flaky)
        done, notes = _ran(repo)
    assert done == set() and len(notes) == 2 and all("docs/shut.md" in note for note in notes)


def test_a_tracked_file_that_git_cannot_read_leaves_both_checks_incomplete(repo, monkeypatch):
    real = subprocess.run

    def told(command, **more):
        done = real(command, **more)
        if "grep" in command:
            done.stderr = b"error: 'docs/shut.md': Permission denied\n"
        return done
    monkeypatch.setattr(lc.subprocess, "run", told)
    done, notes = _ran(repo)
    assert done == set() and all("docs/shut.md" in note for note in notes)


def test_a_binary_file_and_a_deleted_one_leave_nothing_open(repo):
    write(repo, {"docs/old.md": f"{LISTED}\n"})
    subprocess.run(["git", "add", "docs/old.md"], cwd=repo, check=True)
    (repo / "docs/old.md").unlink()
    (repo / "docs/new.bin").write_bytes(b"\0\1" + LISTED.encode())
    assert _ran(repo) == (BOTH, [])


@pytest.mark.parametrize(("name", "past"), [
    ("src/newsletter.py", False), ("src/history.py", False), ("docs/historydb/keys.md", False), ("src/news.ts", False), ("docs/history-of-gates.md", False), ("tools/changelogger.md", False),
    ("tools/changelog.py", False), ("docs/history/rows.py", False), ("docs/newsroom.md", False), ("docs/build.md", False),
    ("CHANGELOG.md", True), ("CHANGELOG", True), ("docs/changelog-2024.md", True), ("changelogs/unreleased/a.yml", True), ("release-notes/1.0.15.md", True), ("RELEASE_NOTES.txt", True),
    ("HISTORY.rst", True), ("NEWS", True), ("news.txt", True), ("docs/history/2024.md", True), ("docs/history-2024.md", True), ("docs/archive/a.md", True), ("Archives/a.py", True), ("change-log.html", True)])
def test_a_history_is_left_out_and_an_ordinary_file_is_read(repo, name, past):
    assert [row["file"] for row in hits(repo, files={name: f"gates: {LISTED}\n"})] == ([] if past else [name])
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    assert [row["file"] for row in hits(repo)] == ([] if past else [name])


def test_a_repository_inside_the_project_has_its_own_paths(repo):
    (repo / "tools/gates.py").unlink()
    inner = repo / "inner"
    inner.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=inner, check=True)
    write(repo, {".gitignore": "inner/\n", "inner/tools/gates.py": CODE, "inner/docs/d\u00e9 build.md": f"Generated from tools/gates.py.\n\n{LISTED}\n"})
    task = {**EDIT, "outputs": [{"path": "inner/tools/gates.py", "action": "edit"}]}
    assert one(hits(repo, task), "WARNING")["file"] == "inner/docs/d\u00e9 build.md" == one(hits(repo, task, check="unlisted-generator"), "WARNING")["file"]
