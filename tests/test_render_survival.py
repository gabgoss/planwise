"""Tests for scripts/render_survival.py: the size of each output beside its limit, and the statements that a change must keep."""

import json
import re
import shutil
import subprocess
import sys
import uuid
from itertools import pairwise
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
SCRIPTS = Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import plan_fields as pf
import scaffold_plan as sp
from check_identifier_leaks import git_env
from temp_tree import remove_tree
from test_plan_fields import Sample, _commit, _git, _recovery, _write
from test_render_checks import after, blocks, ran, render
from test_render_rows import INDEX, PARSE, PLAN, READ_PATH, REPORT, make_meta
from test_scaffold_plan import TEMPLATES, make_spec

NOTES, GUIDE, KEYS = "docs/index-notes.md", "docs/orchard-guide.md", "docs/key-rules.md"
BIG = "".join(f"Row {k} holds a crate and its key.\n" for k in range(3000))
RULES = [f"- Rule {k}: a crate of kind {k} takes one line." for k in range(1, 12)]
WITH_RULES = "# Notes\n\n## Rules\n\n" + "\n".join(RULES) + "\n"


@pytest.fixture
def sample(tmp_path):
    made = Sample(tmp_path)
    yield made
    remove_tree(made.root)


def write(sample, path, text, newline="\n"):
    (sample.root / path).parent.mkdir(parents=True, exist_ok=True)
    (sample.root / path).write_text(text, encoding="utf-8", newline=newline)


def commit(sample):
    _commit(sample)
    done = subprocess.run(["git", "-C", str(sample.root), "rev-parse", "HEAD"], capture_output=True, text=True, env=git_env(), check=True)
    return done.stdout.strip()


def rows_of(sample, start, rel=INDEX, config=None):
    """({id: command} of the Before block, {id: (command, comment)} of the After block) for the ids that begin with a word."""
    files = render(sample, config)
    early = {comment[2:].split(" · ")[0]: (command, comment) for command, comment in blocks(files, rel)["Before"]}
    return tuple({name: row for name, row in found.items() if name.startswith(start)} for found in (early, after(files, rel)))


class Shell:
    """Runs a command as printed, with a folder of its own in place of `/tmp`."""

    def __init__(self, sample, **names):
        self.sample, self.names = sample, names
        self.folder = sample.root.parent / f"saved-{uuid.uuid4().hex[:8]}"
        self.folder.mkdir()

    def __call__(self, command):
        return ran(self.sample, command.replace("/tmp/", f"{self.folder.as_posix()}/"), **self.names)


def copy_fields(sample):
    """Write the fields copy of the first session, as the build does."""
    spec, _errors = sample.derived()
    text = pf.session_copy(spec, spec["sprints"][0]["sessions"][0], root=sample.root)
    name = next(line for line in (after(render(sample), INDEX)["kept 1"][0]).split('"') if line.endswith("-Fields.json"))
    write(sample, name.replace("{run:plan_root}", PLAN.as_posix()), text if isinstance(text, str) else json.dumps(text))


def output(sample, out, author=None, task=1):
    """Give a task of the first session one more output."""
    sample.spec["sprints"][0]["sessions"][0]["tasks"][task]["outputs"].append(out)
    sample.files["S01-01"]["tasks"][task]["outputs"].append({"path": out["path"], **(author or {})})


# ---- the size of an output

def test_a_file_that_no_cap_names_has_one_size_command(sample):
    sample.index["outputs"][0]["adds_bytes"] = "300 lines"
    early, late = rows_of(sample, "size")
    command, comment = late["size 1"]
    assert early == {} and list(late) == ["size 1"]
    assert command == f'python -B "{{plugin_root}}/scripts/measure_files.py" --max-tokens 22000 "{NOTES}"'
    assert "limit: 22000 tokens" in comment and comment.endswith("over the limit: HALT")
    assert ran(sample, command)[0] == 0
    write(sample, NOTES, BIG)
    assert ran(sample, command)[0] == 3


def test_a_created_file_has_its_command_in_the_after_block_only(sample):
    early, late = rows_of(sample, "size", PARSE)
    assert early == {} and [row[0].split(" ")[-1] for row in late.values()] == ['"src/orchard/parse.py"', '"docs/parse-notes.md"']


@pytest.mark.parametrize(("cap", "fits", "over"), [("40 bytes", "a\n" * 20, "a\n" * 21), ("3 lines", "a\n" * 3, "a\n" * 4)])
def test_a_cap_is_the_limit(sample, cap, fits, over):
    sample.index["outputs"][0]["cap"] = cap
    command, comment = rows_of(sample, "size")[1]["size 1"]
    number, unit = cap.split()
    assert f"--max-{unit} {number} " in command and f"limit: {cap}" in comment
    for text, code in ((fits, 0), (over, 3)):
        write(sample, NOTES, text)
        assert ran(sample, command)[0] == code


def test_a_file_over_the_limit_before_the_work_may_grow_by_its_amount(sample):
    write(sample, NOTES, BIG)
    early, late = rows_of(sample, "size")
    shell = Shell(sample)
    (before, saves), (command, comment) = early["size 1"], late["size 1"]
    assert before.endswith("> /tmp/QZX-S01-01-02-size-1.txt") and "saves: the size before the work" in saves
    assert "--max-bytes +500 --before /tmp/QZX-S01-01-02-size-1.txt" in command
    assert "limit: <= the Before value + 500 bytes" in comment
    assert shell(command)[0] == 2  # nobody saved the size
    assert shell(before)[0] == 0
    write(sample, NOTES, BIG + "a" * 500)
    assert shell(command)[0] == 0
    write(sample, NOTES, BIG + "a" * 501)
    assert shell(command)[0] == 3


def test_a_cut_of_a_large_file_must_really_make_it_smaller(sample):
    write(sample, NOTES, BIG)
    sample.index["outputs"][0]["adds_bytes"] = -400
    early, late = rows_of(sample, "size")
    command, comment = late["size 1"]
    assert "--max-bytes -300 --before" in command and "limit: <= the Before value - 300 bytes" in comment
    shell = Shell(sample)
    assert (shell(early["size 1"][0])[0], shell(command)[0]) == (0, 3)
    write(sample, NOTES, BIG[:-300])
    assert shell(command)[0] == 0


def test_two_large_outputs_save_two_files(sample):
    for path in (NOTES, KEYS):
        write(sample, path, BIG)
    output(sample, {"path": KEYS, "action": "edit"}, {"adds_bytes": 800})
    early, late = rows_of(sample, "size")
    assert [re.search(r"/tmp/\S+", command)[0] for command, _note in early.values()] == [f"/tmp/QZX-S01-01-02-size-{k}.txt" for k in (1, 2)]
    shell = Shell(sample)
    for command, _note in early.values():
        assert shell(command)[0] == 0
    write(sample, KEYS, BIG + "a" * 900)
    assert [shell(command)[0] for command, _note in late.values()] == [0, 0]
    write(sample, NOTES, BIG + "a" * 900)
    assert [shell(command)[0] for command, _note in late.values()] == [3, 0]


def test_two_outputs_with_one_limit_have_a_command_each(sample):
    output(sample, {"path": KEYS, "action": "create"}, {"adds_bytes": 40})
    late = rows_of(sample, "size")[1]
    assert [command.split(" ")[-1] for command, _note in late.values()] == [f'"{NOTES}"', f'"{KEYS}"']


def test_a_split_names_its_parts_and_each_part_has_the_limit(sample):
    sample.spec["sprints"][0]["sessions"][0]["tasks"][1]["outputs"][0]["split"] = ["index-notes-1.md", "index-notes-2.md"]
    whole, parts = rows_of(sample, "size")[1].values()
    assert whole[1].endswith("over the limit: write docs/index-notes-1.md, docs/index-notes-2.md")
    assert "when: the task does not split the file" in whole[1] and "when: the task splits the file" in parts[1]
    write(sample, "docs/index-notes-1.md", "a\n")
    write(sample, "docs/index-notes-2.md", "b\n")
    assert ran(sample, parts[0])[0] == 0
    write(sample, "docs/index-notes-2.md", BIG)
    assert ran(sample, parts[0])[0] == 3


@pytest.mark.parametrize("listing", ["ls docs/cards", "ls -d docs/cards/*", "ls -d ./docs/cards/*"])
def test_the_names_of_a_folder_come_from_its_fact(sample, listing):
    sample.spec["facts"].append({"id": "cards", "kind": "measured", "command": listing, "counted": "Each card"})
    output(sample, {"path": "docs/cards/", "action": "create", "endings": [".md"], "names_from": "cards"}, {"adds_bytes": "9 lines"})
    command, _comment = rows_of(sample, "size")[1]["size 2"]
    shell = Shell(sample)
    assert shell(command)[0] == 2  # the folder holds no file
    write(sample, "docs/cards/a.md", "a\n")
    write(sample, "docs/cards/b c.md", "b\n")
    assert shell(command)[0] == 0
    write(sample, "docs/cards/b c.md", BIG)
    code, told = shell(command)
    assert code == 3 and "docs/cards/b c.md" in told


def test_a_typed_list_of_names_stands_in_the_command(sample):
    sample.spec["facts"].append({"id": "cards", "kind": "set", "value": ["a.md", "docs/cards/b.md"], "from": "assumption"})
    output(sample, {"path": "docs/cards/", "action": "create", "endings": [".md"], "names_from": "{fact:cards}"}, {"adds_bytes": "9 lines"})
    assert rows_of(sample, "size")[1]["size 2"][0].endswith('--max-tokens 22000 "docs/cards/a.md" "docs/cards/b.md"')


@pytest.mark.parametrize("typed", [True, False])
def test_a_picture_in_a_folder_counts_only_with_a_cap(sample, typed):
    fact = {"kind": "set", "value": ["a.md", "docs/shots/b.PNG"], "from": "assumption"} if typed else {"kind": "measured", "command": "ls docs/shots", "counted": "Each file"}
    sample.spec["facts"].append({"id": "shots", **fact})
    output(sample, {"path": "docs/shots/", "action": "create", "endings": [".md", ".png"], "names_from": "shots"}, {"adds_bytes": "9 lines"})
    command, shell = rows_of(sample, "size")[1]["size 2"][0], Shell(sample)
    assert shell(command)[0] in (1, 2)  # the folder holds no file
    write(sample, "docs/shots/b.PNG", BIG)
    if not typed:
        assert shell(command)[0] == 0  # only a picture
    write(sample, "docs/shots/a.md", "a\n")
    code, told = shell(command)
    assert code == 0 and "a.md" in told and "b.PNG" not in told
    write(sample, "docs/shots/a.md", BIG)
    assert shell(command)[0] == 3
    write(sample, "docs/shots/a.md", "a\n")
    sample.index["outputs"][-1]["cap"] = "90 bytes"
    code, told = shell(rows_of(sample, "size")[1]["size 2"][0])
    assert code == 3 and "b.PNG" in told


def test_a_picture_does_not_stand_in_for_a_text_file_of_a_folder(sample):
    sample.spec["facts"].append({"id": "cards", "kind": "measured", "command": "ls docs/cards", "counted": "Each card"})
    output(sample, {"path": "docs/cards/", "action": "create", "endings": [".md"], "names_from": "cards"}, {"adds_bytes": "9 lines"})
    command, shell = rows_of(sample, "size")[1]["size 2"][0], Shell(sample)
    write(sample, "docs/cards/old.png", BIG)
    assert shell(command)[0] == 2
    write(sample, "docs/cards/a.md", "a\n")
    assert shell(command)[0] == 0


def test_a_list_of_pictures_only_has_no_size_command(sample):
    sample.spec["facts"].append({"id": "shots", "kind": "set", "value": ["a.png"], "from": "assumption"})
    output(sample, {"path": "docs/shots/", "action": "create", "endings": [".md", ".png"], "names_from": "shots"}, {"adds_bytes": "9 lines"})
    assert "size 2" not in render(sample)[INDEX]


def test_a_picture_in_a_list_of_output_files_has_no_size_command(sample):
    sample.spec["facts"].append({"id": "both", "kind": "set", "value": [NOTES, "docs/tree.png"], "from": "assumption"})
    sample.spec["sprints"][0]["sessions"][0]["tasks"][1]["outputs"][0]["path"] = sample.index["outputs"][0]["path"] = "{fact:both}"
    assert "docs/tree.png" not in rows_of(sample, "size")[1]["size 1"][0]


def test_a_folder_that_holds_a_large_file_is_measured_by_hand(sample):
    write(sample, "docs/cards/a.md", BIG)
    sample.spec["facts"].append({"id": "cards", "kind": "measured", "command": "ls docs/cards", "counted": "Each card"})
    output(sample, {"path": "docs/cards/", "action": "edit", "endings": [".md"], "names_from": "cards"}, {"adds_bytes": "9 lines"})
    text = render(sample)[INDEX]
    assert "- size 2 · runner · invariant: Measure each file that the task writes in `docs/cards/`" in text and "size 2" not in after(render(sample), INDEX)


def test_a_deleted_file_and_a_picture_have_no_size_command_and_a_picture_with_a_cap_has_one(sample):
    write(sample, "docs/tree.png", "x")
    write(sample, "docs/old.md", "x")
    output(sample, {"path": "docs/old.md", "action": "delete"})
    output(sample, {"path": "docs/tree.png", "action": "edit"}, {"adds_bytes": 40})
    assert list(rows_of(sample, "size")[1]) == ["size 1"]
    sample.index["outputs"][-1]["cap"] = "90 bytes"
    assert rows_of(sample, "size")[1]["size 2"][0].endswith('--max-bytes 90 "docs/tree.png"')


def test_a_file_of_the_session_is_measured_below_the_plan(sample):
    command = rows_of(sample, "size", REPORT)[1]["size 1"][0]
    assert command.endswith('"{run:plan_root}/Sprint-01-LedgerCore/Session-02-WriteReport/Outputs/report.md"')
    write(sample, f"{PLAN.as_posix()}/Sprint-01-LedgerCore/Session-02-WriteReport/Outputs/report.md", "a\n")
    assert ran(sample, command)[0] == 0


def test_a_conditional_output_says_when_it_is_measured(sample):
    sample.spec["sprints"][0]["sessions"][0]["tasks"][1]["outputs"][0]["when"] = "the order changes"
    assert "; when: the order changes; " in rows_of(sample, "size")[1]["size 1"][1]


# ---- the statements that `keeps` lists

def change(sample, **fields):
    sample.index["changes"][0] = {"search": "rows", **fields}


def move_rules(sample, keeps, source=WITH_RULES):
    write(sample, NOTES, source)
    output(sample, {"path": KEYS, "action": "create"}, {"adds_bytes": "14 lines", "holds": [{"name": "## Rules", "from": "step 1"}]})
    change(sample, kind="move", old="## Rules", new="docs/key-rules.md ## Rules", keeps=keeps, keeps_from=f"{NOTES} ## Rules at base", home=[NOTES, KEYS])


def test_a_moved_section_that_lost_one_of_its_eleven_rules_fails(sample):
    move_rules(sample, RULES)
    early, late = rows_of(sample, "kept")
    command, comment = late["kept 1"]
    assert early == {} and list(late) == ["kept 1"]
    assert "same as items" in comment and "items: the 11 statements of the command" in comment
    write(sample, NOTES, "# Notes\n")
    write(sample, KEYS, "## Rules\n\n" + "\n".join(RULES) + "\n")
    assert ran(sample, command) == (0, "".join(f"{rule}\n" for rule in RULES))
    write(sample, KEYS, "## Rules\n\n" + "\n".join(RULES[:4] + RULES[5:]) + "\n")
    code, told = ran(sample, command)
    assert code == 1 and told.splitlines() == RULES[:4] + RULES[5:]


def test_an_arrow_says_which_file_must_hold_the_statement(sample):
    move_rules(sample, [f"{RULES[0]} -> {KEYS}", f"{RULES[1]} -> stays"])
    command = rows_of(sample, "kept")[1]["kept 1"][0]
    for old, new, code in ((RULES[1], RULES[0], 0), (RULES[0], RULES[1], 1), (f"{RULES[0]}\n{RULES[1]}", "", 1)):
        write(sample, NOTES, f"{old}\n")
        write(sample, KEYS, f"{new}\n")
        assert ran(sample, command)[0] == code


@pytest.mark.parametrize(("keeps", "is_early"), [
    ([f"{RULES[0]} -> {KEYS}", f"{RULES[1]} -> stays"], False), ([f"{RULES[0]} -> stays", f"{RULES[1]} -> stays"], True), (RULES[:2], False)])
def test_a_statement_that_moves_into_an_existing_file_is_searched_after_the_work_only(sample, keeps, is_early):
    write(sample, NOTES, WITH_RULES)
    write(sample, KEYS, "# Keys\n")
    output(sample, {"path": KEYS, "action": "edit"}, {"adds_bytes": "14 lines"})
    change(sample, kind="move", old="## Rules", new=f"{KEYS} ## Rules", keeps=keeps, keeps_from=f"{NOTES} ## Rules at base", home=[NOTES, KEYS])
    early, late = rows_of(sample, "kept")
    assert ("kept 1" in early) == is_early
    for command, _note in early.values():
        assert ran(sample, command)[0] == 0  # each search of the Before block passes on the tree that the task receives
    write(sample, NOTES, f"# Notes\n\n{RULES[1]}\n" + (f"{RULES[0]}\n" if is_early else ""))
    write(sample, KEYS, f"# Keys\n\n## Rules\n\n{RULES[0]}\n")
    assert ran(sample, late["kept 1"][0])[0] == 0
    write(sample, NOTES, "# Notes\n")
    assert ran(sample, late["kept 1"][0])[0] == 1


def test_a_statement_from_a_file_that_the_task_does_not_search_is_searched_after_the_work_only(sample):
    write(sample, GUIDE, WITH_RULES)
    write(sample, NOTES, "# Notes\n\nIt holds rows.\n")
    change(sample, kind="shorten", old="It holds rows.", new="It is short.", keeps=RULES[:1], keeps_from=f"{GUIDE} at base")
    assert "kept 1" not in rows_of(sample, "kept")[0]


@pytest.mark.parametrize("statement", [
    "It's a `row` of \"two\" cells", "- a | b costs $HOME and $(ls)", "a\\nb \\ c", "-e is an option", "The rows\nstay sorted\nby key.",
    "| Key | `a|b` |", "Größe – 5 €", "100% of 'all' !rows", "ends in a sign ("])
def test_a_statement_with_a_sign_of_the_shell_is_found_as_it_stands(sample, statement):
    write(sample, NOTES, f"# Notes\n\n{statement}\n\nIt holds rows.\n")
    change(sample, kind="shorten", old="It holds rows.", new="It is short.", keeps=[statement], keeps_from=f"{NOTES} at base")
    early, late = rows_of(sample, "kept")
    command = late["kept 1"][0]
    assert early["kept 1"][0] == command  # the edited file holds each statement before the work too
    assert ran(sample, command) == (0, " ".join(statement.split()) + "\n")
    write(sample, NOTES, f"# Notes\n\n{statement}\n\nIt is short.\n", newline="\r\n")
    assert ran(sample, command)[0] == 0
    write(sample, NOTES, f"# Notes\n\n{statement[:-2]}\n\nIt is short.\n")
    assert ran(sample, command) == (1, "")
    (sample.root / NOTES).unlink()
    assert ran(sample, command)[0] == 1


def shortened(sample, keeps, source):
    """The search for the entries of `keeps` that stay in the notes. The rules on `keeps` accept each entry."""
    write(sample, NOTES, f"{source}\nIt holds rows.\n")
    change(sample, kind="shorten", old="It holds rows.", new="It is short.", keeps=keeps, keeps_from=f"{NOTES} at base")
    command = rows_of(sample, "kept")[1]["kept 1"][0]
    faults = [error for error in sample.derived()[1] if "'keeps'" in error]
    assert faults == []
    return command


@pytest.mark.parametrize(("entry", "source", "right", "wrong"), [
    ("Never delete the log.", "- **Never** delete the `log`.", "* **Never** delete the `log`.", "- **Never** delete the `logs`."),
    ("never delete the \"log\"", "Never delete the log.", "Never delete the log.", "Never delete a log."),
    ("Never delete the log.", "- Never delete the log", "- Never delete the log", "- Never delete it"),
    ("1. Sort the rows", "1. Sort the rows", "3. Sort the rows", "3. We sort the rows"),
    ("2. Row Format", "## 2. Row Format", "### 2. Row Format", "### 2. Row Formats"),
    ("## Row Format", "## Row Format", "### Row Format", "The row format."),
    ("- parse", "- parse", "+ parse", "They parse."),
    ("* one * two", "* one\n* two", "- one\n- two", "- one\n- three"),
    ("It takes 2 * 3 rows", "It takes 2 * 3 rows", "It takes 2 * 3\nrows", "It takes 2 rows"),
    ("They began in 2024. Then", "They began in 2024. Then", "They began in\n2024. Then", "They began in 2025. Then"),
    ("words of a long quote", "> the first words of a\n> long quote here", "> the first words\n> of a long quote here", "> the first words of a\n> quote here"),
    ("It holds a key and a row", "It holds a key and a row", "> [!note] Keys\n> It holds a key\n> - and a row", "> It holds a key\n> - or a row"),
    ("the \u00c4rger of rows", "the \u00c4rger of rows", "The **\u00c4rger** of\r\nrows", "The Arger of rows")])
def test_a_statement_is_compared_without_its_marks_as_the_rules_compare_it(sample, entry, source, right, wrong):
    command = shortened(sample, [entry], source)
    for text, code in ((source, 0), (right, 0), (wrong, 1)):
        write(sample, NOTES, f"# Notes\n\n{text}\n")
        found, told = ran(sample, command)
        assert (found, told.rstrip(".\n")) == (code, "" if code else entry.rstrip(".")), text


def test_an_entry_that_is_only_marks_is_searched_as_it_stands(sample):
    command = shortened(sample, ["Rows stay.", "`*`"], "Rows stay.\n\nThe sign `*` stays.")
    assert ran(sample, command)[0] == 0
    write(sample, NOTES, "Rows stay.\n")
    assert ran(sample, command) == (1, "Rows stay.\n")


def test_a_final_point_that_the_source_holds_must_stay(sample):
    command = shortened(sample, ["Keys are sorted."], "Keys are sorted.")
    write(sample, NOTES, "Keys are sorted only at night.\n")
    assert ran(sample, command)[0] == 1


def test_a_sign_of_code_counts_in_a_code_file(sample):
    path = "src/orchard/index.py"
    write(sample, path, "def index_rows(*rows):\n    return `rows`\n")
    sample.spec["sprints"][0]["sessions"][0]["tasks"][1]["outputs"][0]["path"] = sample.index["outputs"][0]["path"] = path
    change(sample, kind="shorten", old="return `rows`", new="return rows", keeps=["`index_rows`", "def index_rows(*rows):"], keeps_from=f"{path} at base")
    command = rows_of(sample, "kept")[1]["kept 1"][0]
    assert ran(sample, command)[0] == 0
    for text in ("def index_rows(rows):\n", "def Index_rows(*rows):\n"):
        write(sample, path, text)
        assert ran(sample, command)[0] == 1


def test_a_statement_may_go_to_a_page_or_to_a_code_file(sample):
    path = "src/orchard/keys.py"
    write(sample, NOTES, "# Notes\n\n- Keep `a*b` rows.\n")
    output(sample, {"path": path, "action": "create"}, {"adds_bytes": "14 lines"})
    change(sample, kind="merge", old="Keep `a*b` rows.", new="Moved.", keeps=["Keep `a*b` rows."], keeps_from=f"{NOTES} at base", home=[NOTES, path])
    command = rows_of(sample, "kept")[1]["kept 1"][0]
    for page, script, code in (("Keep a*b rows.", "", 0), ("", "# Keep `a*b` rows.", 0), ("", "# Keep ab rows.", 1), ("", "", 1)):
        write(sample, NOTES, f"{page}\n")
        write(sample, path, f"{script}\n")
        assert ran(sample, command)[0] == code, (page, script)


@pytest.mark.parametrize(("endings", "path"), [
    ([".md"], "docs/cards/a.md"), ([".md"], "docs/cards/sub/deep er/n.md"), ([".txt", ".md"], "docs/cards/sub/n.md"), ([".txt", ".md"], "docs/cards/n.txt"),
    (["none", ".py"], "docs/cards/sub/LICENSE"), (["none", ".py"], "docs/cards/sub/n.py")])
def test_a_statement_may_stand_in_each_file_of_a_folder_output(sample, endings, path):
    write(sample, NOTES, WITH_RULES)
    output(sample, {"path": "docs/cards/", "action": "create", "endings": endings}, {"adds_bytes": "14 lines"})
    change(sample, kind="move", old="## Rules", new="docs/cards/", keeps=RULES[:2], keeps_from=f"{NOTES} ## Rules at base", home=[NOTES, "docs/cards/"])
    command = rows_of(sample, "kept")[1]["kept 1"][0]
    write(sample, NOTES, "# Notes\n")
    write(sample, "docs/cards/other.csv", "\n".join(RULES))  # no file of the output
    assert ran(sample, command)[0] == 1
    write(sample, path, f"{RULES[0]}\n{RULES[1]}\n")
    assert ran(sample, command)[0] == 0
    write(sample, path, f"{RULES[0]}\n")
    assert ran(sample, command) == (1, f"{RULES[0]}\n")


def test_a_heading_that_is_the_start_of_another_one_is_not_that_one(sample):
    write(sample, NOTES, "## Row\n\n## Rows\n\nIt holds rows.\n")
    change(sample, kind="shorten", old="It holds rows.", new="It is short.", keeps=["## Row", "## Rows"], keeps_from=f"{NOTES} at base")
    command = rows_of(sample, "kept")[1]["kept 1"][0]
    assert ran(sample, command)[0] == 0
    write(sample, NOTES, "## Rows\n\nIt is short.\n")
    assert ran(sample, command) == (1, "## Rows\n")


@pytest.mark.parametrize(("entry", "right", "wrong"), [
    ("## Rows", "## Rows\n\n## Rows by crate", "## Rows by crate"),
    ("## Rows", "### `Rows` ##", "All ## Rows"),
    ("`## Rows`", "## **Rows** <!-- the key -->", "## Rows <!-- the key --> \n## Rows by crate".replace("## Rows <", "## Row <")),
    ("## Rows and keys", "## rows  and keys", "text # Rows and keys"),
    ("## 2. Rows", "### 2. Rows", "## 3. Rows"),
    ("## Is it C#?", "## Is it C#?", "## Is it C#? No")])
def test_a_kept_heading_is_searched_as_a_whole_line(sample, entry, right, wrong):
    command = shortened(sample, [entry], entry.strip("`"))
    for newline in ("\n", "\r\n"):
        for text, code in ((right, 0), (wrong, 1)):
            write(sample, NOTES, f"\ufeff{text}\n\nIt is short.", newline)
            assert ran(sample, command)[0] == code, text


def test_a_kept_heading_is_found_in_each_file_of_a_folder(sample):
    write(sample, NOTES, WITH_RULES)
    output(sample, {"path": "docs/cards/", "action": "create", "endings": [".md"]}, {"adds_bytes": "14 lines"})
    change(sample, kind="move", old="## Rules", new="docs/cards/", keeps=["## Rules", RULES[0]], keeps_from=f"{NOTES} ## Rules at base", home=[NOTES, "docs/cards/"])
    command = rows_of(sample, "kept")[1]["kept 1"][0]
    write(sample, NOTES, "# Notes")  # no line end, and the next file starts with the heading
    write(sample, "docs/cards/a.md", f"## Rules\n\n{RULES[0]}")
    assert ran(sample, command) == (0, f"## Rules\n{RULES[0]}\n")
    write(sample, "docs/cards/a.md", f"## Rules of rows\n\n{RULES[0]}\n")
    assert ran(sample, command) == (1, f"{RULES[0]}\n")


def test_a_list_with_a_reason_and_no_member_gives_no_search(sample):
    change(sample, kind="remove", old="Keys are sorted.", keeps=["none, the file held one line"], keeps_from=f"{NOTES} at base")
    assert rows_of(sample, "kept")[1] == {}


# ---- a plain edit

EDITED = "# Notes\n\n## Keys\n\nKeys are sorted.\n\nA crate takes a line.\n"


@pytest.mark.parametrize("autocrlf", ["true", "false"])
@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_a_plain_edit_loses_only_the_text_that_its_change_names(sample, autocrlf, newline):
    _git(sample.root, "config", "core.autocrlf", autocrlf)
    write(sample, NOTES, EDITED, newline)
    base = commit(sample)
    early, late = rows_of(sample, "kept")
    command, comment = late["kept 1"]
    assert early == {} and "base: the base commit of the session" in comment
    assert command.startswith(f"git -C . cat-file --filters {{base}}:./{NOTES} > /tmp/QZX-S01-01-02-kept-1.md && ")
    copy_fields(sample)
    shell = Shell(sample, base=base)
    right = EDITED.replace("Keys are sorted.", "Keys keep the file order.") + "\n## Key Order\n\nNew.\n"
    write(sample, NOTES, right, newline)
    assert shell(command) == (0, "lost=0\n")
    write(sample, NOTES, right.replace("A crate takes a line.\n", ""), newline)
    assert shell(command) == (1, "lost control:7 A crate takes a line.\nlost=1\n")
    assert Shell(sample, base="0" * 40)(command)[0] not in (0, 1)  # no control, no verdict


def test_a_plain_edit_may_put_an_entry_into_a_numbered_list_and_a_column_into_a_table(sample):
    text = EDITED + "\n1. open\n2. read\n\n| Key |\n|---|\n| a |\n"
    write(sample, NOTES, text)
    base = commit(sample)
    command = rows_of(sample, "kept")[1]["kept 1"][0]
    copy_fields(sample)
    shell = Shell(sample, base=base)
    right = text.replace("Keys are sorted.", "Keys keep the file order.").replace("2. read", "2. check\n3. read")
    right = right.replace("| Key |\n|---|\n| a |", "| N | Key |\n|---|---|\n| 1 | a |")
    write(sample, NOTES, right)
    assert shell(command) == (0, "lost=0\n")
    write(sample, NOTES, right.replace("3. read\n", ""))
    assert shell(command) == (1, "lost control:10 2. read\nlost=1\n")


def test_a_file_that_an_earlier_task_of_the_session_changed_is_saved_before_the_work(sample):
    write(sample, NOTES, EDITED)
    commit(sample)
    output(sample, {"path": f"./{NOTES}", "action": "edit"}, {"adds_bytes": 20}, task=0)
    early, late = rows_of(sample, "kept")
    (before, saves), (command, _comment) = early["kept 1"], late["kept 1"]
    assert before == f'cp -- "{NOTES}" /tmp/QZX-S01-01-02-kept-1.md' and "once, before the first edit" in saves
    copy_fields(sample)
    shell = Shell(sample)
    write(sample, NOTES, EDITED.replace("A crate takes a line.", "A crate takes two lines."))  # the work of the earlier task
    assert shell(command)[0] == 2
    assert shell(before)[0] == 0
    write(sample, NOTES, "# Notes\n\n## Keys\n\nKeys keep the file order.\n\nA crate takes two lines.\n")
    assert shell(command) == (0, "lost=0\n")
    write(sample, NOTES, "# Notes\n\n## Keys\n\nKeys keep the file order.\n")
    assert shell(command)[0] == 1


@pytest.mark.parametrize("state", ["untracked", "ignored", "in the folder of a task"])
def test_a_file_that_no_commit_holds_as_it_stands_is_saved_before_the_work(sample, state):
    path = "build/notes.md" if state == "ignored" else NOTES
    if state == "in the folder of a task":
        write(sample, NOTES, EDITED)
        output(sample, {"path": "docs/", "action": "edit", "endings": [".md"]}, {"adds_bytes": 20}, task=0)
        commit(sample)
    else:
        sample.spec["sprints"][0]["sessions"][0]["tasks"][1]["outputs"][0]["path"] = sample.index["outputs"][0]["path"] = path
    early, late = rows_of(sample, "kept")
    assert early["kept 1"][0].startswith(f'cp -- "{path}" ') and "{base}" not in late["kept 1"][0]


@pytest.mark.parametrize("how", [["add"], ["add", "-N"]])
def test_a_staged_file_that_no_commit_holds_is_saved_before_the_work(sample, how):
    write(sample, "docs/fresh.md", EDITED)
    subprocess.run(["git", "-C", str(sample.root), *how, "--", "docs/fresh.md"], capture_output=True, env=git_env(), check=True)
    sample.spec["sprints"][0]["sessions"][0]["tasks"][1]["outputs"][0]["path"] = sample.index["outputs"][0]["path"] = "docs/fresh.md"
    early, late = rows_of(sample, "kept")
    assert early["kept 1"][0].startswith('cp -- "docs/fresh.md" ') and "{base}" not in late["kept 1"][0]


def test_a_file_with_open_edits_is_saved_before_the_work(sample):
    write(sample, NOTES, EDITED)
    commit(sample)
    assert "{base}" in rows_of(sample, "kept")[1]["kept 1"][0]
    write(sample, NOTES, EDITED.replace("A crate takes a line.", ""))
    early, late = rows_of(sample, "kept")
    assert early["kept 1"][0].startswith("cp -- ") and "{base}" not in late["kept 1"][0]


def test_a_file_that_an_earlier_session_creates_is_compared_with_the_base(sample):
    output(sample, {"path": KEYS, "action": "edit"}, {"adds_bytes": 40})
    _write(sample.root, NOTES)
    assert "{base}:./docs/key-rules.md" in rows_of(sample, "kept")[1]["kept 2"][0]


def test_the_base_of_another_repository_is_its_own(sample):
    press = sample.root / "vendor/press"
    press.mkdir(parents=True)
    _git(press, "init", "-q")
    path = "vendor/press/docs/a b.md"
    write(sample, path, EDITED)
    _git(press, "add", "-A")
    _git(press, "-c", "user.name=Orchard", "-c", "user.email=orchard@example.org", "commit", "-q", "-m", "Rows")
    sample.spec["sprints"][0]["sessions"][0]["tasks"][1]["outputs"][0]["path"] = sample.index["outputs"][0]["path"] = path
    command, comment = rows_of(sample, "kept")[1]["kept 1"]
    assert command.startswith("git -C vendor/press cat-file --filters {base}:'./docs/a b.md' > ") and "base: the base commit of vendor/press" in comment
    copy_fields(sample)
    assert Shell(sample, base="HEAD")(command) == (0, "lost=0\n")


def test_a_code_file_a_file_that_a_command_writes_and_a_created_file_have_no_comparison(sample):
    assert rows_of(sample, "kept", PARSE)[1] == {}
    sample.index["outputs"][0]["made_by"] = "python tools/index.py"
    assert rows_of(sample, "kept")[1] == {}


# ---- a copy

def copy_part(sample, old, new="## Ledger", more=""):
    write(sample, GUIDE, "# Guide\n\n## Ledger\n\n" + "\n".join(RULES) + f"\n{more}\n## End\n\nIt ends here.\n")
    output(sample, {"path": KEYS, "action": "create"}, {"adds_bytes": "14 lines", "holds": [{"name": "## Ledger", "from": "step 1"}]})
    change(sample, kind="copy", old=old, new=new, keeps=["one line for each crate"], keeps_from=f"{GUIDE} ## Ledger", home=[KEYS])
    return commit(sample)


def test_a_copy_holds_each_line_of_its_section(sample):
    base = copy_part(sample, f"{GUIDE} ## Ledger")
    late = rows_of(sample, "kept")[1]
    command = late["kept 1"][0]
    assert "--part='## Ledger' /tmp/QZX-S01-01-02-kept-1.md" in command and list(late) == ["kept 1", "kept 2"]  # the second one is the plain edit
    shell = Shell(sample, base=base)
    write(sample, KEYS, "# Keys\n\n## Ledger\n\n" + "\n".join(RULES) + "\n")
    assert shell(command) == (0, "lost=0\n")
    write(sample, KEYS, "# Keys\n\n## Ledger\n\n" + "\n".join(RULES[1:]) + "\n")
    assert shell(command)[0] == 1


@pytest.mark.parametrize(("old", "new", "title"), [
    ("## Ledger", "## Crate rules", "## Crate rules"), ("Ledger", f"{KEYS} ## Crate rules", "## Crate rules"), ("Ledger", "### Ledger", "### Ledger"),
    ("`## Ledger`", "`Crate rules`", "## Crate rules")])
def test_a_copy_may_have_a_heading_of_its_own(sample, old, new, title):
    base = copy_part(sample, f"{GUIDE} {old}", new, "\n### Deep\n\nIt is deep.\n")
    command = rows_of(sample, "kept")[1]["kept 1"][0]
    shell = Shell(sample, base=base)
    text = f"# Keys\n\n{title}\n\n" + "\n".join(RULES) + "\n\n#### Deep\n\nIt is deep.\n"
    write(sample, KEYS, text)
    assert shell(command) == (0, "lost=0\n")
    for line in (RULES[4], "It is deep.", "#### Deep"):
        write(sample, KEYS, text.replace(f"{line}\n", ""))
        assert shell(command)[0] == 1, line


@pytest.mark.parametrize("new", ["## Ledger", KEYS, f"{KEYS} ## Ledger", "`Ledger`"])
def test_a_copy_that_keeps_its_heading_must_hold_it(sample, new):
    base = copy_part(sample, f"{GUIDE} ## Ledger", new)
    command = rows_of(sample, "kept")[1]["kept 1"][0]
    write(sample, KEYS, "# Keys\n\n" + "\n".join(RULES) + "\n")
    assert Shell(sample, base=base)(command) == (1, "lost control:3 ## Ledger\nlost=1\n")


def test_a_copied_quote_is_searched_as_a_statement(sample):
    copy_part(sample, f'{GUIDE} "It ends here."', "## End")
    assert [error for error in sample.derived()[1] if "'old'" in error] == []
    command, comment = rows_of(sample, "kept")[1]["kept 1"]
    assert "--part" not in command and "the one statement of the command" in comment
    write(sample, KEYS, "# Keys\n\n> It ends\n> here.\n")
    assert ran(sample, command) == (0, "It ends here.\n")
    write(sample, KEYS, "# Keys\n\nIt ends.\n")
    assert ran(sample, command)[0] == 1


@pytest.mark.parametrize("part", ['"' + "a long quote " * 40 + '"', '"It ends ... here."', "Rule 1", "Gone"])
def test_a_copied_part_that_no_command_can_compare_goes_to_the_runner(sample, part):
    copy_part(sample, f"{GUIDE} {part}")
    text, late = render(sample)[INDEX], rows_of(sample, "kept")[1]
    assert "- kept 1 \u00b7 runner \u00b7 invariant: Compare " in text and list(late) == ["kept 2"]


def test_a_copy_of_a_whole_file_holds_each_line_of_it(sample):
    base = copy_part(sample, GUIDE)
    command = rows_of(sample, "kept")[1]["kept 1"][0]
    copy_fields(sample)
    shell = Shell(sample, base=base)
    shutil.copy(sample.root / GUIDE, sample.root / KEYS)
    assert shell(command) == (0, "lost=0\n")
    write(sample, KEYS, "# Guide\n")
    assert shell(command)[0] == 1


def test_a_copy_of_code_is_compared_by_the_runner(sample):
    output(sample, {"path": "src/orchard/keys.py", "action": "create"}, {"adds_bytes": "14 lines"})
    change(sample, kind="copy", old="src/orchard/index.py index_rows", new="index_rows(text)", keeps=["it sorts"], keeps_from="src/orchard/index.py index_rows",
           home=["src/orchard/keys.py"])
    text = render(sample)[INDEX]
    assert "- kept 1 · runner · invariant: Compare `index_rows` of `src/orchard/index.py` with its copy in `src/orchard/keys.py`" in text


# ---- the plan around it

def test_a_meta_plan_finds_the_task_in_its_fields_copy(sample):
    make_meta(sample)
    sample.index = sample.files["S01-01"]["tasks"][1]
    write(sample, NOTES, EDITED)
    base = commit(sample)
    command = rows_of(sample, "kept")[1]["kept 1"][0]
    assert "--task QZX-S01-01-02 " in command and f"{READ_PATH}/QZX-S01-01-Fields.json" in command
    copy_fields(sample)
    assert Shell(sample, base=base)(command) == (0, "lost=0\n")


def test_a_task_that_runs_elsewhere_runs_these_commands_from_the_project_root(sample):
    sample.index["folder"] = "docs"
    early, late = rows_of(sample, ("size", "kept"))
    assert early and all("; folder: ." in note for _command, note in (*early.values(), *late.values()))


def test_an_output_that_names_a_list_measures_and_compares_each_file(sample):
    sample.spec["facts"].append({"id": "both", "kind": "set", "value": [NOTES, KEYS], "from": "assumption"})
    sample.spec["sprints"][0]["sessions"][0]["tasks"][1]["outputs"][0]["path"] = sample.index["outputs"][0]["path"] = "{fact:both}"
    assert rows_of(sample, "size")[1]["size 1"][0].endswith(f'"{NOTES}" "{KEYS}"')
    assert [command.split(" ")[-1] for command, _note in rows_of(sample, "kept")[1].values()] == [f'"{NOTES}"', f'"{KEYS}"']


def test_a_large_file_in_a_list_of_outputs_may_grow_by_its_amount(sample):
    write(sample, NOTES, BIG)
    write(sample, KEYS, "# Keys\n")
    sample.spec["facts"].append({"id": "both", "kind": "set", "value": [NOTES, KEYS], "from": "assumption"})
    sample.spec["sprints"][0]["sessions"][0]["tasks"][1]["outputs"][0]["path"] = sample.index["outputs"][0]["path"] = "{fact:both}"
    early, late = rows_of(sample, "size")
    shell = Shell(sample)
    rows = {command.split('"')[-2]: (name, command) for name, (command, _note) in late.items()}
    assert set(rows) == {NOTES, KEYS} and len(late) == 2
    name, command = rows[NOTES]
    assert list(early) == [name] and "--max-bytes +500 --before" in command and "--max-tokens 22000" in rows[KEYS][1]
    assert shell(early[name][0])[0] == 0
    assert shell(command)[0] == shell(rows[KEYS][1])[0] == 0
    write(sample, NOTES, BIG + "a" * 501)
    assert shell(command)[0] == 3


def test_a_plan_that_has_started_keeps_its_commands(sample):
    write(sample, NOTES, WITH_RULES)
    commit(sample)
    move_rules(sample, [f"{RULES[0]} -> {KEYS}", f"{RULES[1]} -> stays"])
    first = rows_of(sample, ("size", "kept"))
    _recovery(sample, "COMPLETE", "IN_PROGRESS")
    assert rows_of(sample, ("size", "kept")) == first


def test_a_plan_of_version_1_has_no_such_check(sample):
    files, _rec = sp.render_all(make_spec(), TEMPLATES)
    assert not any("render_survival" in text or re.search(r"# (?:size|kept) \d", text) for text in files.values())


def test_the_gate_linter_finds_no_error_in_these_checks(sample, tmp_path):
    write(sample, NOTES, BIG)
    move_rules(sample, RULES, source=BIG + "## Rules\n" + "\n".join(RULES) + "\n")
    out = tmp_path / "built"
    sp.write_tree(render(sample), out)
    done = subprocess.run([sys.executable, "-B", str(SCRIPTS / "lint_verification_gates.py"), str(out)], capture_output=True, text=True, encoding="utf-8", check=False)
    lines = done.stdout.splitlines()
    assert lines, done.stderr
    assert [(head, line) for head, line in pairwise(lines) if head.startswith("[ERROR]") and re.search(r"measure_files|kept \d|size \d|grep -", line)] == []
