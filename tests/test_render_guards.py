"""Tests for scripts/render_guards.py: the hash of the protected paths and the line ends of the files that a task writes.

Each command runs in the repository of the sample, once on correct work and once on a fault.
"""

import re
import subprocess
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
SCRIPTS = Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import render_guards as rg
from temp_tree import remove_tree
from test_plan_fields import Sample, _commit, _git, _write
from test_render_checks import blocks, planned, ran, render, section
from test_render_rows import INDEX, PARSE, PLAN, REPORT, make_meta
from test_scaffold_plan import TEMPLATES, make_spec

GUIDE = "docs/orchard-guide.md"
DIGEST = 'python -B "{plugin_root}/scripts/tree_pin.py" digest --repo '
CLASS = 'python -B "{plugin_root}/scripts/byte_tally.py" --class-only '
LIST = f"| xargs -0 {CLASS.strip()}"


@pytest.fixture
def sample(tmp_path):
    made = Sample(tmp_path)
    yield made
    remove_tree(made.root)


def guard(files, name, rel=PARSE):
    """{"Before": [(command, comment)], "After": [...]} of the rows whose id starts with a name."""
    return {block: [row for row in rows if row[1].startswith(f"# {name} ")] for block, rows in blocks(files, rel).items()}


def pair(files, name, rel=PARSE):
    """The commands and the comments of the one row in each block."""
    found = guard(files, name, rel)
    (before, early), = found["Before"]
    (after, late), = found["After"]
    return before, after, early, late


def notes(files, rel=PARSE):
    return [line for line in section(files, rel) if line.startswith("Protected: ")]


def protect(sample, *paths, task=None):
    (sample.task if task is None else task)["untouched"] = [{"path": path, "why": "It is frozen"} for path in paths]
    return sample


def edits(sample, *outputs):
    """The first task with one more output for each entry, committed as they stand on the disk."""
    planned(sample).extend(outputs)
    entry = sample.task["outputs"]
    entry.extend({"path": out["path"], "adds_bytes": 10, **({"line_ends": out.pop("line_ends")} if "line_ends" in out else {})} for out in outputs)
    return sample


def put(sample, path, data):
    (sample.root / path).parent.mkdir(parents=True, exist_ok=True)
    (sample.root / path).write_bytes(data)


# ---- the protected paths

def test_a_dirty_neighbor_leaves_the_check_of_a_protected_file_green(sample):
    _commit(sample)
    put(sample, "docs/index-notes.md", b"# Notes\n\nan open edit\n")
    before, after, early, late = pair(render(protect(sample, GUIDE)), "protected")
    assert before == after == f'{DIGEST}. -- "{GUIDE}"'
    assert "exit 0" in early and "the lines of the Before block" in late and "fails on a file that changed" in late
    old = ran(sample, before)
    assert old[0] == 0 and old[1].endswith(f"files=1 {GUIDE}\n")
    put(sample, "docs/index-notes.md", b"# Notes\n\nanother open edit\n")
    assert ran(sample, after) == old
    put(sample, GUIDE, b"# Notes\n\nedited\n")
    _git(sample.root, "add", GUIDE)
    _git(sample.root, "-c", "user.name=a", "-c", "user.email=a@b.c", "commit", "-qm", "edit")
    assert ran(sample, after) != old


def test_one_command_per_repository_holds_all_its_protected_paths(sample):
    press = sample.root / "vendor/press"
    put(sample, "vendor/press/Outputs/a b.md", b"a\n")
    _git(press, "init", "-q")
    files = render(protect(sample, "./docs/index-notes.md", "vendor/press/Outputs/a b.md", "docs\\index-notes.md", "src/orchard/", "docs/later.md"))
    rows = [command for command, _note in guard(files, "protected")["After"]]
    assert rows == [f'{DIGEST}. -- "docs/index-notes.md" "src/orchard" "docs/later.md"', f"{DIGEST}vendor/press -- 'Outputs/a b.md'"]
    first, second = (ran(sample, command) for command in rows)
    assert (first[0], first[1].count("files=1"), "absent docs/later.md" in first[1]) == (0, 2, True)
    assert (second[0], "files=1 Outputs/a b.md" in second[1]) == (0, True)
    put(sample, "vendor/press/Outputs/a b.md", b"b\n")
    assert ran(sample, rows[1]) != second and ran(sample, rows[0]) == first


def test_a_task_of_the_same_layer_owns_a_path_that_it_writes(sample):
    planned(sample, 1)[0]["path"] = sample.index["outputs"][0]["path"] = "docs/keys/index.md"
    _write(sample.root, "docs/keys/index.md")
    del sample.spec["sprints"][0]["sessions"][0]["tasks"][1]["depends_on"]
    sample.index["steps"][0]["reads"][0]["path"] = "docs/keys/index.md"
    layers = {"docs/keys/": 1, "docs/keys/index.md": 1, GUIDE: 0}
    files = render(protect(sample, *layers))
    assert notes(files) == [f"Protected: `{path}` has no check here, because QZX-S01-01-02 writes there in the same layer. That task owns the change."
                            for path in ("docs/keys/", "docs/keys/index.md")]
    assert pair(files, "protected")[0] == f'{DIGEST}. -- "{GUIDE}"'


def peers(sample, monkeypatch, *outputs):
    """The protected paths of the first task against peers of its layer with these outputs."""
    monkeypatch.setattr(rg, "_peers", lambda env, up: [{**up, "task": {"number": n, "outputs": [out]}} for n, out in enumerate(outputs, 2)])
    return render(sample)


def test_two_owners_of_one_folder_both_stand_on_the_line(sample, monkeypatch):
    files = peers(protect(sample, "docs/keys/"), monkeypatch, {"path": "docs/keys/a.md", "action": "create"}, {"path": "docs/keys/b.md", "action": "delete"})
    assert notes(files) == ["Protected: `docs/keys/` has no check here, because QZX-S01-01-02 and QZX-S01-01-03 write there in the same layer. Those tasks own the change."]
    assert guard(files, "protected") == {"Before": [], "After": []}


def test_a_folder_of_a_peer_owns_only_the_files_with_its_endings(sample, monkeypatch):
    out = {"path": "docs/", "action": "edit", "endings": [".md"], "names_from": "x"}
    files = peers(protect(sample, GUIDE, "docs/table.csv"), monkeypatch, out)
    assert len(notes(files)) == 1 and GUIDE in notes(files)[0]
    assert pair(files, "protected")[0] == f'{DIGEST}. -- "docs/table.csv"'


def test_the_old_place_of_a_file_that_a_peer_moves_is_owned_too(sample, monkeypatch):
    files = peers(protect(sample, GUIDE), monkeypatch, {"path": "docs/guide.md", "action": "move", "moved_from": GUIDE})
    assert len(notes(files)) == 1


def test_a_task_of_another_layer_leaves_the_check(sample):
    files = render(protect(sample, "docs/index-notes.md"))  # the second task edits it later
    assert notes(files) == [] and "docs/index-notes.md" in pair(files, "protected")[0]


def test_the_members_of_a_list_fact_are_protected_each(sample):
    sample.spec["facts"].append({"id": "frozen", "kind": "set", "value": [GUIDE, "tests/test_parse.py"], "from": "assumption"})
    files = render(protect(sample, "{fact:frozen}"))
    assert pair(files, "protected")[0] == f'{DIGEST}. -- "{GUIDE}" "tests/test_parse.py"'


@pytest.mark.parametrize("path, held", [("build/", "build/deep/a b.txt"), ("build/a.txt", "build/a.txt"), ("cache/", "cache/a.log"), (".git/hooks/", ".git/hooks/x")])
def test_a_path_that_git_does_not_list_gets_a_check_sum(sample, path, held):
    with (sample.root / ".gitignore").open("a", encoding="utf-8") as handle:
        handle.write("*.log\n")
    put(sample, held, b"one\n")
    before, after, _early, late = pair(render(protect(sample, path)), "protected")
    assert before == after and "tree_pin" not in before and "the lines of the Before block" in late
    old = ran(sample, before)
    assert old[0] == 0 and held in old[1]
    assert ran(sample, after) == old
    put(sample, held, b"two\n")
    assert ran(sample, after) != old


def test_a_path_outside_each_repository_gets_a_check_sum(sample):
    outside = sample.root.parent / "settings.json"
    outside.write_bytes(b"{}\n")
    before, _after, _early, _late = pair(render(protect(sample, "../settings.json")), "protected")
    assert "tree_pin" not in before
    old = ran(sample, before)
    outside.write_bytes(b"[]\n")
    assert old[0] == 0 and "../settings.json" in old[1] and ran(sample, before) != old


def test_a_path_below_the_home_folder_keeps_its_variable(sample, monkeypatch):
    monkeypatch.setattr("plan_fields.repository_of", lambda path: None)
    assert pair(render(protect(sample, "~/.orchard/settings.json")), "protected")[0].startswith('find -H "$HOME/.orchard/settings.json" -type f')


def test_a_folder_that_holds_the_session_has_no_hash_because_the_run_writes_there(sample):
    files = render(protect(sample, "planwise/Plans/", "planwise/config.yaml"), config=sample.config)
    assert notes(files) == ["Protected: `planwise/Plans/` has no check here, because the run writes its own files there. Compare the other files below it by hand."]
    assert "planwise/config.yaml" in pair(files, "protected")[0]


def test_an_output_folder_of_the_session_starts_at_the_plan_root(sample):
    command = pair(render(protect(sample, "Outputs/old.md")), "protected")[0]
    assert command == f'{DIGEST}. -- "{{run:plan_root}}/Sprint-01-LedgerCore/Session-01-ReadPath/Outputs/old.md"'
    path = f"{PLAN.as_posix()}/Sprint-01-LedgerCore/Session-01-ReadPath/Outputs/old.md"
    put(sample, path, b"a\n")
    code, text = ran(sample, command)
    assert code == 0 and text.endswith(f"files=1 {path}\n")


def test_a_task_in_another_folder_and_shell_is_told_where_the_checks_run(sample):
    sample.task.update(folder="src", shell="powershell")
    late = pair(render(protect(sample, GUIDE)), "protected")[3]
    assert "folder: ." in late and "shell: bash" in late


def test_the_owner_in_a_meta_plan_reads_as_the_plan_prints_it(sample, monkeypatch):
    make_meta(sample)
    sample.task = sample.files["S01-01"]["tasks"][0]
    files = peers(protect(sample, GUIDE), monkeypatch, {"path": GUIDE, "action": "edit"})
    assert "because QZX-S01-01-02 writes" in notes(files)[0]


# ---- the line ends

def test_a_whole_file_written_again_with_lf_fails_while_git_shows_no_difference(sample):
    path = "docs/index-notes.md"
    _git(sample.root, "config", "core.autocrlf", "true")
    put(sample, path, b"# Notes\r\n\r\n## Keys\r\n")
    _commit(sample)
    before, after, _early, late = pair(render(sample), "line ends", INDEX)
    assert before == after == f'{CLASS}"{path}"'
    assert "the lines of the Before block" in late and "fails on a file with other line ends" in late
    old = ran(sample, before)
    assert old == (0, f"{path} crlf\n")
    put(sample, path, b"# Notes\r\n\r\n## Keys\r\n\r\nMore.\r\n")
    assert ran(sample, after) == old
    put(sample, path, b"# Notes\n\n## Keys\n")
    done = subprocess.run(["git", "-C", str(sample.root), "diff", "--numstat"], capture_output=True, text=True, check=True)
    assert done.stdout == ""
    assert ran(sample, after) == (0, f"{path} lf\n")


def test_a_created_file_is_checked_behind_the_work_only(sample):
    found = guard(render(sample), "line ends")
    (command, note), = found["After"]
    assert found["Before"] == [] and command == f'{CLASS}"src/orchard/parse.py" "docs/parse-notes.md"'
    assert "expect exit 0" in note
    put(sample, "src/orchard/parse.py", b"a\r\nb\r\n")
    put(sample, "docs/parse-notes.md", b"a\n")
    assert ran(sample, command)[0] == 0
    put(sample, "docs/parse-notes.md", b"a\nb\r\n")
    assert ran(sample, command)[0] == 1


def test_three_edited_files_share_one_command_and_a_typed_class_is_expected(sample):
    paths = [GUIDE, "src/orchard/index.py", "tests/test_parse.py"]
    edits(sample, *({"path": path, "action": "edit"} for path in paths))
    sample.task["outputs"][-1]["line_ends"] = "crlf"
    before, after, early, late = pair(render(sample), "line ends 1")
    assert before == after == CLASS + " ".join(f'"{path}"' for path in paths)
    assert "but `tests/test_parse.py crlf`" in late and "but `" not in early
    put(sample, GUIDE, b"a\n")
    put(sample, paths[1], b"a\n")
    put(sample, paths[2], b"a\r\n")
    assert ran(sample, after) == (0, f"{paths[0]} lf\n{paths[1]} lf\n{paths[2]} crlf\n")


def test_a_task_that_converts_all_its_files_expects_the_class_alone(sample):
    sample.index["outputs"][0]["line_ends"] = "lf"
    late = pair(render(sample), "line ends", INDEX)[3]
    assert "expect `docs/index-notes.md lf`;" in late and "the Before block" not in late


def test_a_moved_file_is_compared_without_its_name(sample):
    edits(sample, {"path": GUIDE, "action": "edit"}, {"path": "../apart/page x.md", "action": "move", "moved_from": "docs/index-notes.md"})
    before, after, _early, _late = pair(render(sample), "line ends 1")
    assert before != after and '"docs/index-notes.md"' in before and '"../apart/page x.md"' in after
    put(sample, GUIDE, b"a\n")
    put(sample, "docs/index-notes.md", b"a\r\n")
    old = ran(sample, before)
    assert old == (0, "1:lf\n2:crlf\n")
    put(sample, "../apart/page x.md", b"a\r\nb\r\n")
    (sample.root / "docs/index-notes.md").unlink()
    assert ran(sample, after) == old
    put(sample, "../apart/page x.md", b"a\nb\n")
    assert ran(sample, after) == (0, "1:lf\n2:lf\n")


def test_a_typed_class_of_a_moved_file_stands_with_its_number(sample):
    edits(sample, {"path": GUIDE, "action": "edit"}, {"path": "docs/page.md", "action": "move", "moved_from": "docs/index-notes.md", "line_ends": "lf"})
    assert "but `2:lf` for docs/page.md" in pair(render(sample), "line ends 1")[3]


def test_a_mixed_file_and_a_file_without_a_line_end_have_a_rule_in_the_comment(sample):
    path = "docs/index-notes.md"
    put(sample, path, b"a\r\nb\n")
    before, after, _early, late = pair(render(sample), "line ends", INDEX)
    old = ran(sample, before)
    put(sample, path, b"a\r\nb\nc\n")
    assert old == (1, f"{path} mixed\n") and ran(sample, after) == old
    assert "also with exit 1" in late and "`none` may become `crlf` or `lf`" in late


def test_a_file_that_no_text_tool_reads_has_no_check(sample):
    put(sample, "data/rows.dat", b"\0\1\r\n\n")
    edits(sample, {"path": "data/rows.dat", "action": "edit"}, {"path": "docs/tree.png", "action": "create"}, {"path": "data/rows.zip", "action": "create"},
          {"path": "docs/index-notes.md", "action": "delete"})
    commands = [command for rows in guard(render(sample), "line ends").values() for command, _note in rows]
    assert commands == [f'{CLASS}"src/orchard/parse.py" "docs/parse-notes.md"']


@pytest.mark.parametrize("action", ["edit", "create"])
def test_the_files_of_a_folder_are_found_by_their_endings(sample, action):
    sample.spec["facts"].append({"id": "pick", "kind": "set", "value": ["a.md", "b c.md"], "from": "assumption"})
    edits(sample, {"path": "docs/cards/", "action": action, "endings": [".md", ".png", "none"], "names_from": "pick"})
    found = guard(render(sample), "line ends")
    (command, note), = [row for row in found["After"] if "docs/cards" in row[0]]
    assert LIST in command and ".png" not in command and "files: a.md, b c.md" in note
    assert any("docs/cards" in row[0] for row in found["Before"]) == (action == "edit")
    for name in ("a.md", "b c.md", "LICENSE"):
        put(sample, f"docs/cards/{name}", b"a\n")
    put(sample, "docs/cards/x.png", b"a\nb\r")
    code, text = ran(sample, command)
    assert code == 0 and sorted(text.splitlines()) == ["docs/cards/LICENSE lf", "docs/cards/a.md lf", "docs/cards/b c.md lf"]
    put(sample, "docs/cards/a.md", b"a\nb\r\n")
    changed = ran(sample, command)
    assert "docs/cards/a.md mixed" in changed[1] and (action == "edit" or changed[0] != 0)


def test_a_moved_folder_is_compared_by_the_names_of_its_files(sample):
    edits(sample, {"path": "docs/new/", "action": "move", "moved_from": "docs/old/"})
    put(sample, "docs/old/a.md", b"a\n")
    put(sample, "docs/old/deep/b c.md", b"a\r\n")
    before, after, _early, _late = pair(render(sample), "line ends 2")
    old = ran(sample, before)
    assert old == (0, "a.md lf\nb c.md crlf\n")
    (sample.root / "docs/old").rename(sample.root / "docs/new")
    assert ran(sample, after) == old
    put(sample, "docs/new/a.md", b"a\r\n")
    assert ran(sample, after) != old


def test_a_file_with_a_condition_has_a_command_of_its_own(sample):
    planned(sample)[1]["when"] = "the parser needs notes"
    found = guard(render(sample), "line ends")["After"]
    assert [command for command, _note in found] == [f'{CLASS}"src/orchard/parse.py"', f'{CLASS}"docs/parse-notes.md"']
    assert "when:" not in found[0][1] and "when: the parser needs notes" in found[1][1]


def test_the_parts_of_a_split_file_take_its_class(sample):
    planned(sample, 1)[0]["split"] = ["index-a.md", "index-b.md"]
    found = guard(render(sample), "line ends", INDEX)
    (_before, early), = found["Before"]
    (whole, note), (parts, told) = found["After"]
    assert whole == f'{CLASS}"docs/index-notes.md"' and "when: the task does not split docs/index-notes.md" in note
    assert "when" not in early
    assert parts == f'{CLASS}"docs/index-a.md" "docs/index-b.md"'
    assert "the class that the Before block shows for docs/index-notes.md, in each line" in told and "when: the task splits the file" in told


def test_a_file_that_two_outputs_name_counts_once(sample):
    sample.spec["facts"].append({"id": "pages", "kind": "set", "value": [f"./{GUIDE}", "tests/test_parse.py"], "from": "assumption"})
    edits(sample, {"path": GUIDE, "action": "edit"}, {"path": "{fact:pages}", "action": "edit", "line_ends": "lf"})
    before, _after, _early, late = pair(render(sample), "line ends 1")
    assert before == f'{CLASS}"{GUIDE}" "tests/test_parse.py"' and f"expect `{GUIDE} lf`, `tests/test_parse.py lf`" in late


def test_a_list_that_the_session_measures_stands_as_the_runner_fills_it(sample):
    sample.spec["facts"].append({"id": "pages", "kind": "set", "command": "ls docs", "counted": "The pages below docs"})
    edits(protect(sample, "{fact:pages}"), {"path": "{fact:pages}", "action": "edit"})
    files = render(sample)
    assert pair(files, "protected")[0] == f"{DIGEST}. -- {{census:pages}}"
    assert pair(files, "line ends 1")[0] == f"{CLASS}{{census:pages}}"


def test_a_path_with_a_sign_of_the_shell_stays_one_word(sample):
    path = "docs/a $HOME 'b.md"
    put(sample, path, b"a\n")
    edits(protect(sample, path.replace("a ", "c ")), {"path": path, "action": "edit"})
    files = render(sample)
    assert ran(sample, pair(files, "line ends 1")[0]) == (0, f"{path} lf\n")
    assert ran(sample, pair(files, "protected")[0]) == (0, f"absent {path.replace('a ', 'c ')}\n")


def test_a_whole_page_passes_the_gate_linter(sample):
    out = sample.root / PLAN / "x"
    edits(protect(sample, GUIDE, "build/"), {"path": "docs/index-notes.md", "action": "edit"}, {"path": "docs/new.md", "action": "move", "moved_from": "docs/old.md"})
    for name, text in render(sample).items():
        (out / name).parent.mkdir(parents=True, exist_ok=True)
        (out / name).write_text(text, encoding="utf-8")
    done = subprocess.run([sys.executable, "-B", str(SCRIPTS / "lint_verification_gates.py"), str(out)], capture_output=True, text=True, encoding="utf-8", check=False)
    lines = (out / PARSE).read_text(encoding="utf-8").split("\n")
    flagged = [(lines[int(m[2]) - 1], m[0]) for m in re.finditer(r"\[(?:ERROR|WARNING|UNCERTAIN)\] (Check \d+): \S*ParseRows\.md:(\d+) .*", done.stdout)]
    assert flagged  # the linter reads the page
    # Check 2 asks for a measured value beside each command, and here the runner measures it.
    assert not [row for row in flagged if "Check 2:" not in row[1] and re.search(r"tree_pin|cksum|index-notes.*--class-only|--class-only.*index-notes", row[0])]


def test_a_report_of_the_session_is_checked_below_the_plan_root(sample):
    (command, _note), = guard(render(sample), "line ends", REPORT)["After"]
    assert command.startswith(f'{CLASS}"{{run:plan_root}}/Sprint-01-LedgerCore/Session-02-')


def test_a_plan_of_version_1_has_no_new_row():
    import scaffold_plan as sp
    files, _rec = sp.render_all(make_spec(), TEMPLATES)
    assert not any("--class-only" in text or "tree_pin.py" in text for text in files.values())
