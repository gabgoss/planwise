"""Tests for scripts/diff_hunk_census.py: exit contract 0 / 1 / 2."""

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = (
    Path(__file__).resolve().parent.parent
    / "plugins"
    / "planwise"
    / "scripts"
    / "diff_hunk_census.py"
)


def run(*args):
    return subprocess.run(
        [sys.executable, "-B", str(SCRIPT), *map(str, args)],
        capture_output=True,
        text=True,
        check=False,
    )


def write(path, data):
    path.write_bytes(data)
    return path


def test_extended_copy_exits_zero(tmp_path):
    control = write(tmp_path / "c.txt", b"one\ntwo\nthree\n")
    cand = write(tmp_path / "x.txt", b"one\ntwo\nthree\nfour\n")
    result = run(control, cand)
    assert result.returncode == 0
    assert result.stdout.strip().splitlines()[-1] == "d=0 c=0 a=1"


def test_deleted_line_exits_one(tmp_path):
    control = write(tmp_path / "c.txt", b"one\ntwo\nthree\n")
    cand = write(tmp_path / "x.txt", b"one\nthree\n")
    result = run(control, cand)
    assert result.returncode == 1
    lines = result.stdout.strip().splitlines()
    assert lines[0].startswith("d ")
    assert lines[-1] == "d=1 c=0 a=0"


def test_crlf_control_against_lf_candidate_is_one_changed_hunk(tmp_path):
    control = write(tmp_path / "c.txt", b"one\r\ntwo\r\nthree\r\n")
    cand = write(tmp_path / "x.txt", b"one\ntwo\nthree\n")
    result = run(control, cand)
    assert result.returncode == 0
    lines = result.stdout.strip().splitlines()
    assert lines[0].startswith("c ")
    assert lines[-1] == "d=0 c=1 a=0"


def test_usage_and_missing_path_exit_two(tmp_path):
    assert run().returncode == 2
    present = write(tmp_path / "c.txt", b"x\n")
    assert run(present, tmp_path / "absent.txt").returncode == 2


# ---- --allowed

def copy_of(tmp_path, *changes, **more):
    data = {"plan": {"abbrev": "QZX", "facts": [{"id": "limit", "value": 5}], **more.get("plan", {})}, "sprint": {"number": 1},
            "session": {"number": 2, "tasks": [{"number": 1, "changes": list(changes)}, {"number": 2}]}}
    path = tmp_path / "QZX-S01-02-Fields.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def allowed(tmp_path, old, new, *changes, task="QZX-S01-02-01", **more):
    control = write(tmp_path / "c.md", old.encode("utf-8"))
    cand = write(tmp_path / "x.md", new.encode("utf-8"))
    return run("--allowed", copy_of(tmp_path, *changes, **more), "--task", task, control, cand)


def lost(result):
    lines = result.stdout.splitlines()
    assert lines[-1] == f"lost={len(lines) - 1}", result.stderr
    assert result.returncode == (1 if len(lines) > 1 else 0)
    return [line.split(" ", 2)[2] for line in lines[:-1]]


COUNT = {"kind": "change text", "old": "5 rows", "new": "6 rows"}


def test_allowed_accepts_a_line_that_old_and_new_explain(tmp_path):
    assert lost(allowed(tmp_path, "# T\nThe limit is 5 rows.\nCount them.\n", "# T\nThe limit is 6 rows.\nCount them.\n", COUNT)) == []


def test_allowed_prints_the_sentence_dropped_beside_a_corrected_count(tmp_path):
    result = allowed(tmp_path, "# T\nThe limit is 5 rows.\nCount them.\n", "# T\nThe limit is 6 rows.\n", COUNT)
    assert result.stdout.splitlines() == ["lost control:3 Count them.", "lost=1"]
    assert result.returncode == 1
    one_line = allowed(tmp_path, "The limit is 5 rows. Count them.\n", "The limit is 6 rows.\n", COUNT)
    assert lost(one_line) == ["The limit is 5 rows. Count them."]


def test_allowed_accepts_a_line_that_old_holds(tmp_path):
    remove = {"kind": "remove", "old": "First line.\nSecond line."}
    text = "Head.\n- First line.\n  Second line.\nTail.\n"
    assert lost(allowed(tmp_path, text, "Head.\nTail.\n", remove)) == []
    assert lost(allowed(tmp_path, text, "Head.\n", remove)) == ["Tail."]
    assert lost(allowed(tmp_path, "One. Two.\n", "Two.\n", {"kind": "remove", "old": "One."})) == []


def test_allowed_reads_a_change_over_a_line_break(tmp_path):
    change = {"kind": "change text", "old": "the old rule", "new": "a new rule\nwith two lines"}
    assert lost(allowed(tmp_path, "Read the\nold rule now.\n", "Read a new rule\nwith two lines now.\n", change)) == []


def test_allowed_counts_a_line_that_stood_twice(tmp_path):
    assert lost(allowed(tmp_path, "same\nmid\nsame\n", "same\nmid\n")) == ["same"]
    assert lost(allowed(tmp_path, "5 rows\nmid\n5 rows\n", "6 rows\nmid\n",
                        {"kind": "change text", "old": "The 5 rows", "new": "6 rows"})) == ["5 rows", "5 rows"]
    # The line that stood there before does not answer for a line that went.
    assert lost(allowed(tmp_path, "at 5 rows now\nat 6 rows now\n", "at 6 rows now\n", COUNT)) == ["at 5 rows now"]


def test_allowed_counts_no_line_end_and_no_blank_line(tmp_path):
    assert lost(allowed(tmp_path, "a\r\n\r\nb", "a\nb\n")) == []
    assert lost(allowed(tmp_path, "", "a\n")) == []
    assert lost(allowed(tmp_path, "b\na\n", "a\nb\n")) == []


def test_allowed_joins_two_changes_of_one_line_and_lets_one_wait(tmp_path):
    other = {"kind": "rename", "old": "`load_rows`", "new": "`read_rows`"}
    old = "`load_rows` reads 5 rows, then load_rows ends.\n"
    assert lost(allowed(tmp_path, old, "`read_rows` reads 6 rows, then load_rows ends.\n", COUNT, other)) == []
    assert lost(allowed(tmp_path, old, "`load_rows` reads 6 rows, then load_rows ends.\n", COUNT, other)) == []
    assert lost(allowed(tmp_path, "x = load_rows()\n", "x = read_rows()\n", other)) == []
    assert lost(allowed(tmp_path, "x = load_rows_2()\n", "x = read_rows_2()\n", other)) == ["x = load_rows_2()"]


def test_allowed_reads_facts_and_doubled_braces(tmp_path):
    fact = {"kind": "change text", "old": "{fact:limit} rows of {{name}}", "new": "6 rows of {{name}}"}
    assert lost(allowed(tmp_path, "see 5 rows of {name}\n", "see 6 rows of {name}\n", fact)) == []


def test_allowed_takes_the_section_and_the_function_that_a_remove_names(tmp_path):
    text = "# T\n\n## Rows\n\nOne.\n\n### Deep\n\nTwo.\n\n## Next\n\nThree.\n"
    remove = {"kind": "remove", "old": "## Rows"}
    assert lost(allowed(tmp_path, text, "# T\n\n## Next\n\nThree.\n", remove)) == []
    assert lost(allowed(tmp_path, text, "# T\n\n## Next\n", remove)) == ["Three."]
    assert lost(allowed(tmp_path, text, "# T\n\n## Next\n\nThree.\n", {**remove, "kind": "shorten"})) == ["One.", "### Deep", "Two."]
    code = "def load():\n    return 1\n\n\ndef keep():\n    return 2\n"
    control, cand = write(tmp_path / "c.py", code.encode()), write(tmp_path / "x.py", b"def keep():\n    return 2\n")
    assert lost(run("--allowed", copy_of(tmp_path, {"kind": "remove", "old": "load"}), "--task", "QZX-S01-02-01", control, cand)) == []


def test_allowed_reads_only_the_changes_of_its_task(tmp_path):
    result = allowed(tmp_path, "5 rows\n", "6 rows\n", COUNT, task="QZX-S01-02-02")
    assert lost(result) == ["5 rows"]
    unknown = allowed(tmp_path, "5 rows\n", "6 rows\n", COUNT, task="QZX-S01-02-09")
    assert unknown.returncode == 2
    assert "QZX-S01-02-01, QZX-S01-02-02" in unknown.stderr
    for name in ("QZX-META-S01-02-01", "QZX-S01-02-01"):  # the id of the copy, and the one that a task file prints
        assert lost(allowed(tmp_path, "5 rows\n", "6 rows\n", COUNT, task=name, plan={"meta": True})) == []


def test_allowed_survives_values_of_the_wrong_type(tmp_path):
    odd = [7, None, {"kind": "remove"}, {"kind": "remove", "old": 5}, {"kind": ["x"], "old": " "}, {"kind": "rename", "old": "a", "new": 3},
           {"kind": "design", "old": "5 rows", "new": "6 rows"}]
    assert lost(allowed(tmp_path, "5 rows\n", "6 rows\n", *odd)) == ["5 rows"]
    present = write(tmp_path / "c.md", b"x\n")
    for text in ("[]", "{", '{"session": 3}', '{"plan": {}, "sprint": {}, "session": {"tasks": 4}}'):
        bad = write(tmp_path / "bad.json", text.encode())
        result = run("--allowed", bad, "--task", "QZX-S01-02-01", present, present)
        assert result.returncode == 2, text
        assert "Traceback" not in result.stderr


def test_a_lost_line_prints_in_any_console_encoding(tmp_path):
    control, cand = write(tmp_path / "\u0436 a.md", "\u0436\n".encode() + b"\xff\n"), write(tmp_path / "x.md", b"")
    done = subprocess.run([sys.executable, "-B", str(SCRIPT), "--allowed", str(copy_of(tmp_path)), "--task", "QZX-S01-02-01",
                           str(control), str(cand)], capture_output=True, check=False)
    assert done.stdout == "lost control:1 \u0436\nlost control:2 ".encode() + b"\xff\nlost=2\n"


# ---- --part

DOC = "# T\n\n## Rows\n\nOne.\n```\n## Next\n```\nTwo.\n\n### Deep\n\nThree.\n\n## Next\n\nFour.\n"


def part(tmp_path, heading, new, old=DOC):
    return run("--part", heading, write(tmp_path / "c.md", old.encode()), write(tmp_path / "x.md", new.encode()))


MOVED = "# Other\r\n\r\n## Rows\r\nOne.\r\n```\r\n## Next\r\n```\r\nTwo.\r\n### Deep\r\nThree."


def test_part_accepts_a_section_that_moved_whole(tmp_path):
    assert lost(part(tmp_path, "## Rows", MOVED)) == []
    assert lost(part(tmp_path, "Rows", MOVED)) == []


def test_part_prints_the_line_that_a_moved_section_lost(tmp_path):
    result = part(tmp_path, "## Rows", MOVED.replace("Two.\r\n", ""))
    assert result.stdout.splitlines() == ["lost control:9 Two.", "lost=1"]
    assert lost(part(tmp_path, "## Rows", MOVED.replace("Two.", "Two"))) == ["Two."]


def test_part_counts_a_line_out_of_its_order(tmp_path):
    moved = MOVED.replace("One.\r\n", "") + "\r\nOne.\r\n"
    assert lost(part(tmp_path, "## Rows", moved)) == ["One."]


def test_part_needs_one_heading(tmp_path):
    none = part(tmp_path, "## Gone", MOVED)
    assert none.returncode == 2 and "no heading" in none.stderr
    twice = part(tmp_path, "Rows", MOVED, old=DOC + "\n### Rows\n\nFive.\n")
    assert twice.returncode == 2 and "lines 3, 19" in twice.stderr
    assert lost(part(tmp_path, "## Rows", MOVED, old=DOC + "\n### Rows\n\nFive.\n")) == []
    assert part(tmp_path, " ", MOVED).returncode == 2


def test_new_heading_leaves_out_the_heading_of_the_section_and_the_level_of_those_below(tmp_path):
    def renamed(new):
        return run("--part", "## Rows", "--new-heading", write(tmp_path / "c.md", DOC.encode()), write(tmp_path / "x.md", new.encode()))
    other = MOVED.replace("## Rows", "### Crates").replace("### Deep", "#### Deep")
    assert lost(renamed(other)) == []
    assert lost(part(tmp_path, "## Rows", other)) == ["## Rows", "### Deep"]
    for line, text in (("One.\r\n", "One."), ("#### Deep\r\n", "### Deep"), ("Two.\r\n", "Two."), ("## Next\r\n", "## Next")):
        assert lost(renamed(other.replace(line, ""))) == [text]
    assert lost(renamed(other.replace("```\r\n## Next", "```\r\n# Next"))) == ["## Next"]  # no heading, because it stands in a fence


def test_allowed_finds_a_heading_that_carries_marks(tmp_path):
    rename = {"kind": "rename", "old": "## Cols", "new": "## Keys"}
    assert lost(allowed(tmp_path, "## `Cols`\n\nOne.\n", "## Keys\n\nOne.\n", rename)) == []
    assert lost(allowed(tmp_path, "## `Cols`\n\nOne.\n", "## Keys\n", rename)) == ["One."]
    assert lost(allowed(tmp_path, "### `Cols`\n", "", rename)) == ["### `Cols`"]


def test_option_pairs_that_do_not_fit_are_usage_errors(tmp_path):
    f, copy = write(tmp_path / "c.md", b"## Rows\n"), copy_of(tmp_path)
    for args, reason in ((("--allowed", copy, f, f), "--allowed needs --task"), (("--task", "QZX-S01-02-01", f, f), "--task needs --allowed"),
                         (("--allowed", copy, "--task", "QZX-S01-02-01", "--new-heading", f, f), "--new-heading needs --part"), (("--new-heading", f, f), "--new-heading needs --part"),
                         (("--part", "## Rows", "--allowed", copy, "--task", "QZX-S01-02-01", f, f), "--part accepts no changed line"),
                         (("--part", "## Rows", "--part", "## Next", f, f), "--part stands twice"), (("--part", "## Rows", f), "required")):
        result = run(*args)
        assert (result.returncode, result.stdout) == (2, ""), args
        assert reason in result.stderr, args
    assert run("--part", "## Rows", f, tmp_path / "absent.md").returncode == 2
    assert run("--part", "## Rows", f, tmp_path).returncode == 2


# ---- the two forms that an insertion gives to an untouched line

ADD = {"kind": "add", "new": "check"}
TABLE = "| Key | Row |\n|---|---|\n| a | 1 |\n| b | |\n| b | 2 |\n"


def both(tmp_path, old, new):
    """The lost lines of a file, and those of the section `## S` that holds the same text."""
    first = lost(allowed(tmp_path, old, new, ADD))
    assert lost(part(tmp_path, "## S", f"## S\n\n{new}", old=f"## S\n\n{old}")) == first
    return first


def test_an_entry_with_another_number_is_not_lost(tmp_path):
    old = "1. open\n2. read\n3. close\n"
    assert both(tmp_path, old, "1. open\n2. check\n3. read\n4. close\n") == []
    assert both(tmp_path, old, "1. open\n2. check\n3. close\n") == ["2. read"]
    assert both(tmp_path, old, "1. open\n2. check\n3. read it\n4. close\n") == ["2. read"]
    assert len(lost(allowed(tmp_path, "1. same\n2. same\n", "1. check\n3. same\n", ADD))) == 1  # one entry answers for one
    assert both(tmp_path, "> 1. open\n> 2. read\n", "> 1. check\n> 2. open\n> 3. read\n") == []
    assert both(tmp_path, "1. a\n   1. b\n   2. c\n2. d\n", "1. x\n2. a\n   1. y\n   2. b\n   3. c\n3. d\n") == []


def test_the_lines_below_an_entry_move_with_the_width_of_its_number(tmp_path):
    old = "".join(f"{k}. step {k}\n" for k in range(1, 9)) + "9. last\n   more\n   ```\n   x:\n     y\n   ```\n"
    new = "1. check\n" + "".join(f"{k + 1}. step {k}\n" for k in range(1, 9)) + "10. last\n    more\n    ```\n    x:\n      y\n    ```\n"
    assert both(tmp_path, old, new) == []
    assert both(tmp_path, old, new.replace("    more\n", "")) == ["   more"]
    assert both(tmp_path, old, new.replace("      y\n", "    y\n")) == ["     y"]


def test_a_number_that_is_no_entry_counts(tmp_path):
    for old, new in (("They began in\n2024. Then more.\n", "They began in\n2025. Then more.\n"),
                     ("```\n2. read\n```\n", "```\n3. read\n```\n"), ("Read 2. read\n", "Read 3. read\n"),
                     ("1. They began in\n   2024. Then more.\n", "1. They began in\n   2025. Then more.\n")):
        assert len(both(tmp_path, old, new)) == 1, old


def test_a_heading_with_another_number_is_not_lost(tmp_path):
    old = "### 1. Open\n\n### 2.1 Read\n"
    assert both(tmp_path, old, "### 1. Open\n\n### 2. Check\n\n### 3.1 Read\n") == []
    assert both(tmp_path, old, "### 1. Open\n\n### 3.1 Write\n") == ["### 2.1 Read"]
    assert both(tmp_path, old, "### 1. Open\n\n#### 3.1 Read\n") == ["### 2.1 Read"]
    assert both(tmp_path, "### 2024 in short\n", "### 2025 in short\n") == ["### 2024 in short"]  # a year is no number of a heading


def test_a_line_that_takes_the_words_of_an_add_is_not_lost(tmp_path):
    add = {"kind": "add", "new": "`--dry` prints only"}
    old = "Use `--all`.\nCount them.\n"
    assert lost(allowed(tmp_path, old, "Use `--all`, `--dry` prints only.\nCount them.\n", {**add, "new": ", `--dry` prints only"})) == []
    assert lost(allowed(tmp_path, old, "`--dry` prints only Use `--all`.\nCount them.\n", add)) == []
    # The words of the `add` explain nothing else, and one new line answers for one old line.
    assert lost(allowed(tmp_path, old, "Use `--dry` prints only.\nCount them.\n", add)) == ["Use `--all`."]
    assert lost(allowed(tmp_path, "Use it.\nUse it.\n", "Use it. `--dry` prints only\n", add)) == ["Use it."]


@pytest.mark.parametrize(("old", "new", "changes"), [
    ("a b\n", "a X b Y\n", [{"kind": "add", "new": "X"}, {"kind": "add", "new": "Y"}]),
    ("1. a b\n", "1. z\n2. a X b\n", [{"kind": "add", "new": "X"}]),
    ("old foo tail\n", "new foo tail EXTRA\n", [{"kind": "change text", "old": "old foo", "new": "new foo"}, {"kind": "add", "new": "EXTRA"}]),
    ("Call it\n", "Call it with {name}\n", [{"kind": "add", "new": "with {{name}}"}]),
    ("a X b\n", "a X b X\n", [{"kind": "add", "new": "X"}]),
    ("Use a mode.\nCheck it now.\n", "Use a strict mode.\nCheck it in strict mode now.\n",
     [{"kind": "add", "new": "strict"}, {"kind": "change text", "old": "it", "new": "it in strict mode"}]),
    ("1. Check strict rows.\n2. a b\n", "1. z\n2. Check strict rows.\n3. a strict b\n", [{"kind": "add", "new": "strict"}]),
    ("def f():\n    return a\nreturn a\n", "def f():\n    return a  # n\nreturn a\n", [{"kind": "add", "new": "# n"}]),
    ("Run a\n1. Run a\n", "Run a\n1. Run a now\n", [{"kind": "add", "new": "now"}]), ("1. Run a\nRun a\n", "1. Run a\nRun a now\n", [{"kind": "add", "new": "now"}]),
    ("- Read a\n  - Read a\n", "- Read a now\n  - Read a\n", [{"kind": "add", "new": "now"}])])
def test_an_add_may_meet_another_edit_on_its_line(tmp_path, old, new, changes):
    assert lost(allowed(tmp_path, old, new, *changes)) == []
    assert lost(allowed(tmp_path, old, re.sub(r"\ba\b|tail|Call", "c", new), *changes))


def test_an_add_never_hides_a_line_that_went(tmp_path):
    assert len(lost(allowed(tmp_path, "1. foo bar\n2. foo\n", "2. foo bar\n", {"kind": "add", "new": "bar"}))) == 1


def test_a_row_with_one_more_cell_is_not_lost(tmp_path):
    front = "| N | Key | Row |\n|---|---|---|\n| 7 | a | 1 |\n| 8 | b | |\n| 9 | b | 2 |\n"
    middle = "| Key | N | Row |\n|:--|:-:|---|\n| a | | 1 |\n| b | 2 | 2 |\n| b | | |\n"
    assert both(tmp_path, TABLE, front) == []
    assert lost(allowed(tmp_path, TABLE, middle, ADD)) == []  # the first fit of the row with the empty cell belongs to the other row
    assert both(tmp_path, TABLE, front.replace("| 7 | a | 1 |\n", "")) == ["| a | 1 |"]
    assert both(tmp_path, TABLE, front.replace("| 7 | a | 1 |", "| 7 | 1 | a |")) == ["| a | 1 |"]
    assert both(tmp_path, TABLE, front.replace("| 9 | b | 2 |\n", "")) == ["| b | 2 |"]
    assert both(tmp_path, "| K |\n|---|\n| a |\n| a |\n", "| K | N |\n|---|---|\n| a | a |\n") == ["| a |"]


def test_a_pipe_outside_a_table_counts(tmp_path):
    for old, new in (("```\nls | wc\n```\n", "```\nls | sort | wc\n```\n"), ("Run a | b\n", "Run a | c | b\n")):
        assert len(both(tmp_path, old, new)) == 1, old


def test_the_separator_of_a_table_never_counts(tmp_path):
    assert both(tmp_path, TABLE, TABLE.replace("|---|---|", "| :--- | ---: |")) == []
    assert both(tmp_path, "One.\n\n---\n\nTwo.\n", "One.\n\nTwo.\n") == ["---"]  # a rule is no separator


def test_a_changed_entry_and_a_changed_row_may_move_too(tmp_path):
    assert lost(allowed(tmp_path, "1. open\n2. take 5 rows\n", "1. open\n2. check\n3. take 6 rows\n", COUNT, ADD)) == []
    assert lost(allowed(tmp_path, "1. open\n2. take 5 rows\n", "1. open\n2. check\n3. take 7 rows\n", COUNT, ADD)) == ["2. take 5 rows"]
    assert lost(allowed(tmp_path, "| K |\n|---|\n| 5 rows |\n", "| K | N |\n|---|---|\n| 6 rows | x |\n", COUNT, ADD)) == []


def test_part_wants_the_order_of_the_moved_entries_and_rows(tmp_path):
    assert lost(part(tmp_path, "## S", "## S\n1. b\n2. a\n", old="## S\n1. a\n2. b\n")) == ["1. a"]
    assert lost(part(tmp_path, "## S", "## S\n| K | N |\n|---|---|\n| b | 1 |\n| a | 2 |\n", old="## S\n| K |\n|---|\n| a |\n| b |\n")) == ["| a |"]


def test_a_long_table_of_equal_rows_is_compared(tmp_path):
    head, wide = "| K |\n|---|\n", "| K | N |\n|---|---|\n"
    assert lost(allowed(tmp_path, head + "| a |\n" * 1500, wide + "| a | 1 |\n" * 1499, ADD)) == ["| a |"]
