"""Tests for scripts/render_landed.py: the checks that stop a task whose input has not landed."""

import copy
import re
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import render_landed as rl
import scaffold_plan as sp
from plan_part_rules import find_part
from temp_tree import remove_tree
from test_plan_fields import Sample, _commit, _git, _write
from test_render_checks import after, bash, blocks, ran
from test_render_claims import add_sprint
from test_render_rows import INDEX, PARSE, PLAN, REPORT, make_meta, pairs_of, render_2
from test_scaffold_plan import TEMPLATES, make_spec

NOTES, FIRST = "docs/parse-notes.md", "QZX-S01-01-01"
LATE = "Sprint-02-LedgerPrint/Session-01-Close/QZX-S02-01-01-Sonnet-ReportRows.md"
RECOVERY = "Sprint-01-LedgerCore/Session-01-ReadPath/QZX-S01-01-Recovery.md"


@pytest.fixture
def sample(tmp_path):
    yield Sample(tmp_path)
    remove_tree(tmp_path / "orchard")


def front(text):
    """The items in front of step 1."""
    lines = dict(pairs_of(text))["steps"]
    return [line for line in lines[:next(k for k, line in enumerate(lines) if line.startswith("1. "))] if line.startswith("- ")]


def item(text, start):
    (found,) = [line for line in front(text) if line.startswith(f"- {start}")]
    return found


def command_of(line):
    """The first command of an item that stands in front of an arrow, or of a sentence behind it."""
    return re.search(r"(?<!`)(`+)(?!`) ?((?:(?!`).|(?!\1)`)+?) ?\1(?!`)(?: \u2192| shows| from)", line)[2]


def early(files, rel):
    """{id: (command, comment)} of the Before block."""
    return {comment[2:].split(" · ")[0]: (command, comment) for command, comment in blocks(files, rel)["Before"]}


def put(sample, path, text):
    _write(sample.root, path)
    (sample.root / path).write_text(text, encoding="utf-8", newline="")


@pytest.mark.parametrize(("name", "beside"), [("load_rows.py", "parse.py"), ("config.yaml", "press.yaml"), ("docs/key-rules.md", "notes.md")])
def test_the_name_of_a_file_is_searched_whole(sample, name, beside):
    put(sample, "docs/a.md", f"Read {beside} first.\n")
    assert ran(sample, rl.search(['"docs/a.md"'], [name]))[0] == 1
    put(sample, "docs/a.md", f"Read `{name}` first.\n")
    assert ran(sample, rl.search(['"docs/a.md"'], [name]))[0] == 0
    put(sample, "docs/a.md", "def load(self):\n")
    assert ran(sample, rl.search(['"docs/a.md"'], ["Table.load"]))[0] == 0


# ---- a read of an earlier task

def test_a_read_searches_its_part_and_names_the_producer(sample):
    _spec, files = render_2(sample)
    line = item(files[REPORT], f"Step 1 reads `{NOTES}`")
    assert line.endswith(f"\u2192 expect exit 0. Else HALT: {FIRST} has not written `## Row Format`.")
    command = command_of(line)
    assert ran(sample, command)[0] != 0  # the producer ended before it wrote the file
    for text, code in (("# Notes\n", 1), ("### Row Format\n", 1), ("## Row Format by Crate\n", 1), ("# Notes\r\n\r\n## Row Format \r\n", 0)):
        put(sample, NOTES, text)
        assert ran(sample, command)[0] == code, text


def test_a_read_without_a_part_searches_each_text_that_the_producer_owes(sample):
    del sample.report["steps"][0]["reads"][0]["part"]
    sample.report["steps"][0]["reads"][0]["use"] = "search"
    sample.task["outputs"][1]["holds"].append({"name": "Owner's \"key\" (a|b)", "kind": "column", "from": "step 1", "criterion": "C2"})
    _spec, files = render_2(sample)
    command = command_of(item(files[REPORT], f"Step 1 reads `{NOTES}`"))
    put(sample, NOTES, "## Row Format\n")
    assert ran(sample, command)[0] == 1
    put(sample, NOTES, "## Row Format\n\nThe Owner's \"key\"\n(a|b) stands here.\n")
    assert ran(sample, command)[0] == 0


def test_the_bare_name_of_a_symbol_is_searched(sample):
    sample.report["steps"][0]["reads"].append({"path": "./src/orchard/parse.py", "part": "parse_rows", "for": "The call"})
    _spec, files = render_2(sample)
    line = item(files[REPORT], "Step 1 reads `./src/orchard/parse.py`")
    put(sample, "src/orchard/parse.py", "def old_parse_rows():\n    pass\n")
    assert ran(sample, command_of(line))[0] == 1
    put(sample, "src/orchard/parse.py", "def parse_rows(text: str) -> list:\n    pass\n")
    assert ran(sample, command_of(line))[0] == 0
    assert "`parse_rows(text)`" in line


def test_a_file_that_may_stay_away_counts_only_when_it_exists(sample):
    sample.report["steps"][0]["reads"][0]["if_absent"] = "Write `no notes`"
    _spec, files = render_2(sample)
    command = command_of(item(files[REPORT], f"Step 1 reads `{NOTES}`"))
    assert ran(sample, command)[0] == 0
    put(sample, NOTES, "# Notes\n")
    assert ran(sample, command)[0] == 1


def test_a_producer_that_names_no_text_leaves_the_file(sample):
    sample.task["criteria"][1]["checks"] = [{"id": "C2.1", "method": "Read the notes", "reads": [NOTES], "expect": ['seen "the rows"'], "fails_on": "today"}]
    del sample.task["outputs"][1]["holds"], sample.report["steps"][0]["reads"][0]["part"]
    _spec, files = render_2(sample)
    line = item(files[REPORT], f"Step 1 reads `{NOTES}`")
    assert command_of(line) == f'test -e "{NOTES}"' and "has not written the file" in line


def test_a_text_that_a_later_task_takes_out_is_not_searched(sample):
    sample.index["steps"][0]["reads"].append({"path": "docs/index-notes.md", "part": "## Keys", "for": "x"})
    late = add_sprint(sample)
    late["steps"][0]["reads"] = [{"path": "docs/index-notes.md", "use": "search", "for": "x"}]
    session = sample.spec["sprints"][0]["sessions"][1]["tasks"][0]
    session["outputs"].append({"path": "docs/index-notes.md", "action": "edit"})
    sample.report["outputs"].append({"path": "docs/index-notes.md", "adds_bytes": "1 lines", "holds": [{"name": "## Tail", "from": "step 1"}]})
    sample.index["changes"][0]["new"] = '"Keys keep the file order."'
    sample.report["changes"] = [{"kind": "remove", "old": "Keys keep the file order.", "home": ["docs/index-notes.md"], "step": 1}]
    _spec, files = render_2(sample)
    line = item(files[LATE], "Step 1 reads `docs/index-notes.md`")
    assert "## Key Order" in line and "## Tail" in line and "Keys keep" not in line


def test_a_read_of_a_file_that_no_task_writes_gets_no_item(sample):
    _spec, files = render_2(sample)
    assert front(files[PARSE]) == []
    assert "Before step 1" not in files[PARSE]


def test_the_report_of_another_session_is_searched_in_its_folder(sample):
    late = add_sprint(sample)
    folder = "Sprint-01-LedgerCore/Session-02-WriteReport/Outputs"
    late["steps"][0]["reads"] = [{"path": f"{PLAN.as_posix()}/{folder}/report.md", "part": "## Rows", "for": "x"}]
    _spec, files = render_2(sample, config=sample.config)
    command = command_of(item(files[LATE], "Step 1 reads"))
    put(sample, f"{PLAN.as_posix()}/{folder}/report.md", "## Rows\n")
    assert ran(sample, command)[0] == 0


# ---- the values with which a task goes on

def test_the_runner_compares_the_part_with_the_values(sample):
    sample.report["steps"][0]["reads"][0]["only_if"] = ["PASS", "PARTIAL"]
    _spec, files = render_2(sample)
    line = item(files[REPORT], "Step 1 goes on")
    assert line == (f"- Step 1 goes on only with `PASS` or `PARTIAL`: read ## Row Format in `{NOTES}`. Another value, more than one of them, a template line or no value: "
                    f"HALT, and report the value of {FIRST}.")


# ---- a clean file

def test_an_edited_file_must_hold_no_open_edit(sample):
    _spec, files = render_2(sample)
    line = item(files[INDEX], "`docs/index-notes.md` is clean")
    command = command_of(line)
    assert command == 'test -e "docs/index-notes.md" && git status --porcelain -- docs/index-notes.md' and "expect exit 0 and no output. Else HALT" in line
    # A dispatch that goes on behind a stop or a reload finds its own edits.
    assert "A later dispatch of this task finds the open edits" in files[INDEX] and "A later dispatch" not in files[REPORT]
    sample.hold_parts()
    _commit(sample)
    assert ran(sample, command) == (0, "")
    put(sample, "docs/index-notes.md", "# Notes\n\nAnother session\n")
    assert ran(sample, command) == (0, " M docs/index-notes.md\n")
    (sample.root / "docs/index-notes.md").unlink()
    assert ran(sample, command)[0] == 1


def edit_notes(sample, path=NOTES, **more):
    """The second task of the first session edits a file of the first one too."""
    sample.spec["sprints"][0]["sessions"][0]["tasks"][1]["outputs"].append({"path": path, "action": "edit", **more})
    sample.index["outputs"].append({"path": path, "adds_bytes": "2 lines", "holds": [{"name": "## Second", "from": "step 1"}]})
    sample.index["changes"][0]["home"] = ["docs/index-notes.md"]


def test_the_open_edits_of_the_own_session_are_expected(sample):
    edit_notes(sample, "docs\\parse-notes.md")
    _spec, files = render_2(sample)
    line = item(files[INDEX], "`docs\\parse-notes.md` holds open edits")
    assert f"holds open edits of {FIRST}, because no task commits in a session: `git diff HEAD -- {NOTES}` shows them." in line
    assert not [row for row in front(files[INDEX]) if "status --porcelain" in row and NOTES in row]


def test_a_folder_leaves_out_what_the_session_writes_in_it(sample):
    edit_notes(sample, "docs/", endings=[".md"])
    _spec, files = render_2(sample)
    command = command_of(item(files[INDEX], "`docs/` is clean"))
    sample.hold_parts()
    _commit(sample)
    put(sample, NOTES, "## Row Format\n")
    assert ran(sample, command) == (0, "")
    put(sample, "docs/other.md", "x\n")
    assert ran(sample, command) == (0, "?? docs/other.md\n")


def test_the_repository_that_holds_the_file_answers(sample):
    press = sample.root / "vendor/press"
    _write(press, "docs/list.md")
    _git(press, "init", "-q")
    edit_notes(sample, "vendor/press/docs/list.md")
    _spec, files = render_2(sample, config={**sample.config, "repos": [{"path": "vendor/press"}]})
    command = command_of(item(files[INDEX], "`vendor/press/docs/list.md` is clean"))
    assert ran(sample, command) == (0, "?? docs/list.md\n")
    assert "git -C vendor/press status --porcelain -- docs/list.md" in command


def test_a_file_outside_each_repository_gets_no_clean_test(sample, tmp_path):
    (tmp_path / "loose").mkdir()
    (tmp_path / "loose" / "list.md").write_text("x\n", encoding="utf-8")
    edit_notes(sample, (tmp_path / "loose" / "list.md").as_posix())
    _spec, files = render_2(sample)
    assert not [line for line in front(files[INDEX]) if "list.md" in line]


# ---- a file that an earlier sprint writes too

def share(sample, **change):
    late = add_sprint(sample)
    sample.spec["sprints"][1]["sessions"][0]["tasks"][0]["outputs"].append({"path": "docs/index-notes.md", "action": "edit"})
    late["outputs"].append({"path": "docs/index-notes.md", "adds_bytes": "2 lines", "holds": [{"name": "## Print Order", "from": "step 1"}]})
    if change:
        late["changes"] = [{"home": ["docs/index-notes.md"], "step": 1, **change}]
    return late


def test_the_marker_of_a_co_writer_stands_before_and_after(sample):
    share(sample)
    sample.index["changes"][0]["new"] = '"Keys keep the file order."'
    _spec, files = render_2(sample)
    line = item(files[LATE], "QZX-S01-01-02 writes `docs/index-notes.md` first")
    command, note = after(files, LATE)["co-writer 1"]
    assert command_of(line) == command and "co-writer 1" not in early(files, LATE)
    assert "expect exit 0" in note and "file: docs/index-notes.md" in note
    put(sample, "docs/index-notes.md", "## Key Order\n\nKeys keep the\nfile order.\n")
    assert ran(sample, command)[0] == 0
    put(sample, "docs/index-notes.md", "## Key Order\n\n## Print Order\n")
    assert ran(sample, command)[0] == 1
    assert "co-writer" not in files[INDEX]


def test_a_marker_that_the_task_itself_takes_out_stands_only_before(sample):
    share(sample, kind="change text", old="Keys keep the file order.", new="Keys keep no order.")
    sample.index["changes"][0]["new"] = '"Keys keep the file order."'
    _spec, files = render_2(sample)
    assert "Keys keep the file order." in item(files[LATE], "QZX-S01-01-02 writes")
    command = after(files, LATE)["co-writer 1"][0]
    assert "Keys keep" not in command and "## Key Order" in command


def test_two_sprints_without_an_order_get_no_marker_check(sample):
    share(sample)
    sample.spec["parallel_pairs"] = [[1, 2]]
    _spec, files = render_2(sample)
    assert "co-writer 1" not in after(files, LATE)
    assert not [line for line in front(files[LATE]) if "writes `docs/index-notes.md` first" in line]


# ---- a file that a step picks

def pick(sample, path="docs/{fact:choice}.md"):
    sample.spec["facts"] += [{"id": "choice", "kind": "measured", "counted": "The open item", "command": "ls docs", "made_by": "QZX-S01-01-02 step 1"}]
    edit_notes(sample, path)
    sample.index["steps"].append({"number": 2, "text": "Edit the item."})


def test_the_clean_test_of_a_choice_stands_behind_its_step(sample):
    pick(sample)
    _spec, files = render_2(sample)
    lines = dict(pairs_of(files[INDEX]))["steps"]
    (at,) = [k for k, line in enumerate(lines) if "**Test the choice:**" in line]
    assert lines[at].startswith("   - ") and at < next(k for k, line in enumerate(lines) if line.startswith("2. "))
    assert at > next(k for k, line in enumerate(lines) if line.startswith("1. "))
    assert "leave it out and report it" in lines[at] and f"An edit that {FIRST} made in this session does not count." in lines[at]
    assert not [line for line in front(files[INDEX]) if "choice" in line]
    command = command_of(lines[at]).replace("<each file that the step picked>", "docs/index-notes.md docs/orchard-guide.md")
    sample.hold_parts()
    _commit(sample)
    assert ran(sample, command) == (0, "")
    put(sample, "docs/orchard-guide.md", "Another session\n")
    assert ran(sample, command) == (0, " M docs/orchard-guide.md\n")


# ---- the producers of another session

def recover(sample, status, old=""):
    put(sample, f"{PLAN.as_posix()}/{RECOVERY}",
        f"## Step Completion Status\n\n| Step | Task | Agent | Status | Completed |\n|---|---|---|---|---|\n| 1 | Rows | Sonnet | {status} | - |\n{old}")


@pytest.mark.parametrize("meta", [False, True])
def test_the_recovery_row_of_a_producer_decides(sample, meta):
    if meta:
        make_meta(sample)
    _spec, files = render_2(sample)
    (rel,) = [name for name in files if name.endswith("-01-Sonnet-ReportRows.md")]
    command, note = early(files, rel)["producer 1"]
    assert f"on a miss: HALT, because {FIRST} is not complete" in note and "expect == 1" in note
    assert "producer 1" not in after(files, rel)
    put(sample, f"{PLAN.as_posix()}/{rel}", files[rel])
    recovery = next(name for name in files if name.endswith("S01-01-Recovery.md"))
    for status, code in (("COMPLETE", 0), ("IN_PROGRESS", 1), ("PENDING", 1)):
        recover(sample, status)
        if recovery != RECOVERY:
            put(sample, f"{PLAN.as_posix()}/{recovery}", (sample.root / PLAN / RECOVERY).read_text(encoding="utf-8"))
            (sample.root / PLAN / RECOVERY).unlink()
        assert ran(sample, command)[0] == code, (status, ran(sample, command.partition(" | ")[0]))


def test_an_edge_inside_the_session_gets_no_check(sample):
    _spec, files = render_2(sample)
    assert not [name for name in early(files, INDEX) if name.startswith(("producer", "verdict"))]


def judged(sample, words=("PASS", "FAIL"), **out):
    """A second sprint that needs the report of the first one, which owes a verdict line."""
    late = add_sprint(sample)
    sample.spec["sprints"][1]["sessions"][0]["tasks"][0]["depends_on"] = [{"task": "QZX-S01-02-01", "why": "The verdict"}]
    path = f"{PLAN.as_posix()}/Sprint-01-LedgerCore/Session-02-WriteReport/Outputs/report.md"
    late["steps"][0]["reads"] = [{"path": path, "part": "**Verdict:**", "for": "x", "only_if": ["PASS"]}]
    sample.report["outputs"][0]["holds"].append({"name": "**Verdict:**", "kind": "status", "from": "step 1"})
    sample.report["outputs"][0].update(out)
    sample.files["S01-02"]["facts"].append({"id": "words", "kind": "words", "outcomes": [{"value": word, "then": "go on"} for word in words]})
    sample.report["verdicts"] = [{"name": "Verdict", "words": "words", "evidence": ["Rows"], "recompute": "x"}]
    return late, path


def test_a_report_with_the_line_of_the_template_fails(sample):
    _late, path = judged(sample)
    _spec, files = render_2(sample, config=sample.config)
    command, note = early(files, LATE)["verdict 1"]
    assert "HALT, because the report of QZX-S01-02-01 does not say PASS" in note
    for text, code in ((r"**Verdict:** {PASS \| PARTIAL \| FAIL}", 1), ("**Verdict:** PASS", 0), ("**Verdict:** PASS\r", 0), ("**Verdict:** FAIL, no PASS", 1),
                       ("The line **Verdict:** PASS is owed", 1)):
        put(sample, path, f"# Report\n\n{text}\n")
        assert ran(sample, command)[0] == code, text


def test_a_verdict_with_other_words_or_other_allowed_values_owes_no_pass(sample):
    late, _path = judged(sample, ("GO", "STOP"))
    _spec, files = render_2(sample, config=sample.config)
    assert "verdict 1" not in early(files, LATE) and "producer 1" in early(files, LATE)
    sample.files["S01-02"]["facts"][-1]["outcomes"].append({"value": "PASS", "then": "go on"})
    late["steps"][0]["reads"][0]["only_if"] = ["PASS", "GO"]
    _spec, files = render_2(sample, config=sample.config)
    assert "verdict 1" not in early(files, LATE)


def test_a_producer_that_is_a_whole_session_gets_an_item_to_read(sample):
    sample.spec["sprints"][0]["sessions"][1]["tasks"][0]["depends_on"] = [{"task": "S01-01", "why": "All of it"}]
    _spec, files = render_2(sample)
    (line,) = [line for line in files[REPORT].split("\n") if "Else HALT, because QZX-S01-01 is not complete" in line]
    assert "`QZX-S01-01-Recovery.md`" in line


# ---- the search itself, and old plans

@pytest.mark.parametrize(("text", "file", "found"), [
    ("$HOME `x` 'y'", "a $HOME `x` 'y' b", True), ("a.c", "abc", False), ("--flag", "use --flag here", True), ("--flag", "x", False), ("a\\nb", "a\\nb", True),
    ("Caf\u00e9 rows", "the Caf\u00e9\r\nrows", True), ("Row", "Rows", False), ("## Rows [a]", "## Rows [a]", True), ('"## Rows"', "see ## Rows here", True)])
def test_a_text_is_searched_as_it_stands(sample, text, file, found):
    put(sample, "docs/x y.md", f"{file}\n")
    assert (ran(sample, rl.search(['"docs/x y.md"'], [text]))[0] == 0) == found
    assert (ran(sample, rl.search(['"docs/x y.md"', '"docs/none.md"'], [text]))[0] == 0) == found
    if "\r" not in file:
        assert (ran(sample, rl.search(["docs"], [text], True))[0] == 0) == found


WRAPPED = "# T\n\n> [!note] Rows\n> the first words of a\n> long quote here\n"


@pytest.mark.parametrize(("text", "file"), [
    ("## Rows", "# T\n\n## Rows <!-- REQUIRED -->\n"), ("## Rows", "## `Rows`\n"), ("## Rows", "## **Rows** ##\r\n"), ("## Rows by  Key", "##  Rows   by Key #\n"),
    ("## Rows <!-- new -->", "## Rows\n"), ("## `Rows`", "## Rows\n"), ("# Rows", "\ufeff# Rows\n"), ("## A `b` c", "## A `b` c <!-- x -->\n"),
    ("## Rows", "### Rows\n"), ("## Rows", "## Rows by Key\n"), ("## Rows", "See ## Rows here\n"), ("## Rows", "> ## Rows\n"), ("## Rows", "## Crates <!-- ## Rows -->\n"),
    ('"words of a long quote"', WRAPPED), ('"words of a long quote"', WRAPPED.replace("\n", "\r\n")), ('"words of a long quote"', "> > words of\n> > a long quote\n"),
    ('"words of a long quote"', WRAPPED.replace("long", "short")), ('"words of a long quote"', "- words of a\n  long quote\n"),
    ('"- Never delete it"', "> - Never\n>   delete it\n"), ('"- one - two"', "- one\n- two\n"), ('"a > b"', "when a\n> b\n"), ('"> Note that"', "> Note\n> that\n"),
    ('"## Rows"', "## `Rows`\n"), ("**Verdict:**", "> **Verdict:** PASS\n"), ("1.5.0", "version 0\n"), ("1.5.0", "version 1.5.0\n")])
def test_a_search_accepts_what_the_plan_accepts(sample, text, file):
    put(sample, "docs/a.md", file)
    found = bool(find_part(sample.root / "docs/a.md", text))
    for command in (rl.search(['"docs/a.md"'], [text]), rl.search(['"docs/a.md"', '"docs/none.md"'], [text]), rl.search(['"docs"'], [text], True)):
        assert (ran(sample, command)[0] == 0) == found, command


def test_a_mark_of_a_list_in_front_of_a_wrapped_line_does_not_count(sample):
    put(sample, "docs/a.md", "> - words of\n> - a quote\n")
    assert ran(sample, rl.search(['"docs/a.md"'], ['"words of a quote"']))[0] == 0


def test_a_heading_in_a_code_file_is_a_text(sample):
    put(sample, "src/a.py", "    ## Rows of the ledger\n")
    assert find_part(sample.root / "src/a.py", "## Rows") and ran(sample, rl.search(['"src/a.py"'], ["## Rows"]))[0] == 0
    assert ran(sample, rl.search(['"src/a.py"'], ["## Crates"]))[0] == 1


# ---- which text a producer leaves word for word

def test_the_heading_that_a_producer_writes_can_carry_marks(sample):
    _spec, files = render_2(sample)
    command = command_of(item(files[REPORT], f"Step 1 reads `{NOTES}`"))
    for text, code in (("## Row Format <!-- REQUIRED -->\n", 0), ("## `Row Format` ##\n", 0), ("## Row `Format`\n", 1), ("## Rows\n", 1)):
        put(sample, NOTES, text)
        assert ran(sample, command)[0] == code, text


@pytest.mark.parametrize("part", ["Row Format", "the Row Format section", "Row"])
def test_a_part_without_a_level_accepts_each_level(sample, part):
    sample.report["steps"][0]["reads"][0]["part"] = part
    _spec, files = render_2(sample)
    command = command_of(item(files[REPORT], f"Step 1 reads `{NOTES}`"))
    for text, code in (("### Row Format <!-- x -->\n", 0), ("## Crates\n", 1)):
        put(sample, NOTES, text)
        assert ran(sample, command)[0] == code, text


@pytest.mark.parametrize("part", ["Step 4", "step 4"])
def test_a_numbered_heading_is_found_by_its_number(sample, part):
    by_hand(sample)
    sample.task["outputs"][1]["holds"][0]["name"] = "### Step 4: Commit"
    sample.report["steps"][0]["reads"][0]["part"] = part
    _spec, files = render_2(sample)
    command = command_of(item(files[REPORT], f"Step 1 reads `{NOTES}`"))
    for text, code in (("### Step 4: Commit\n", 0), ("## `Step 4. Commit it`\n", 0), ("## Step 4\n", 0), ("### Step 41: Commit\n", 1), ("# Notes\n", 1)):
        put(sample, NOTES, text)
        assert ran(sample, command)[0] == code, text
        assert bool(find_part(sample.root / NOTES, part)) == (code == 0)


def by_hand(sample, path=NOTES):
    """The second check of the first task reads its file by hand, so it asks for no text of it."""
    sample.task["criteria"][1]["checks"] = [{"id": "C2.1", "method": "Read the notes", "reads": [path], "expect": ['seen "the rows"'], "fails_on": "today"}]


def change_notes(sample, path=NOTES, **change):
    """The first task writes a file by a change, and the report reads it without a part."""
    if path != NOTES:
        sample.spec["sprints"][0]["sessions"][0]["tasks"][0]["outputs"][1]["path"] = path
        sample.task["outputs"][1]["path"] = path
    by_hand(sample, path)
    sample.task["outputs"][1]["holds"] = []
    sample.task["changes"].append({"home": [path], "step": 1, **change})
    read = sample.report["steps"][0]["reads"][0]
    del read["part"]
    read.update(path=path, use="search")
    _spec, files = render_2(sample)
    return [line for line in front(files[REPORT]) if line.startswith(f"- Step 1 reads `{path}`")]


@pytest.mark.parametrize("change", [
    {"kind": "design", "new": "a page that explains the key order to a new reader"}, {"kind": "add", "new": "a page that explains the key order"},
    {"kind": "add", "new": "page with the key order"}, {"kind": "change setting", "old": "limit: 5", "new": "limit: 9"},
    {"kind": "change member list", "old": "a, b", "new": "a, b, c"}, {"kind": "split", "old": "## Keys", "new": "the rows without their keys"},
    {"kind": "shorten", "old": "x", "new": "one sentence that says who writes a row"}, {"kind": "repair", "old": "x", "new": "the loop starts at row 0 and keeps the last row"},
    {"kind": "change text", "old": "x", "new": "keys in order"}, {"kind": "change text", "old": "x", "new": "shorter"}, {"kind": "rename", "old": "a", "new": "one name for all rows"},
    {"kind": "add", "new": "A section that explains the key order to a new reader."}, {"kind": "add", "new": "two rows for the crates (sorted by key)"},
    {"kind": "add", "new": "limit = 5"}, {"kind": "change setting", "old": "1.4.0", "new": "1.5.0"}, {"kind": "rename", "old": "a", "new": "old_rows -> new_rows"},
    {"kind": "change signature", "old": "a", "new": "the loader takes one more argument (a path)"}])
def test_a_text_that_describes_the_work_is_read_by_the_runner(sample, change):
    command, look = change_notes(sample, **change)
    assert command_of(command) == f'test -e "{NOTES}"'
    assert f"look for `{change['new']}`" in look and "no command searches them" in look and look.endswith(f"When you do not find it, report it with the name of {FIRST}.")
    assert "HALT" not in look


@pytest.mark.parametrize(("change", "file"), [
    ({"kind": "add", "new": '"Keys keep the file order."'}, "Keys keep\nthe file order.\n"), ({"kind": "change text", "old": "x", "new": "`keys in order`"}, "The keys in order.\n"),
    ({"kind": "change setting", "old": "a", "new": "`limit: 9`"}, "limit: 9\n"), ({"kind": "rename", "old": "a", "new": "`rows`"}, "The rows.\n"), ({"kind": "rename", "old": "a", "new": "Table.load"}, "def load():\n"),
    ({"kind": "design", "new": "x"}, None), ({"kind": "rename", "old": "a", "new": "find_rows(text)"}, "def find_rows(text: str):\n"),
    ({"kind": "change signature", "old": "a", "new": "find_rows(text) -> list"}, "def find_rows(text: str) -> list:\n"),
    ({"kind": "add", "new": '"a page of keys"'}, "This is a page of keys.\n"), ({"kind": "change setting", "old": "a", "new": "## Limits"}, "## Limits\n")])
def test_a_text_that_the_file_holds_is_searched(sample, change, file):
    lines = change_notes(sample, **change)
    if file is None:
        assert len(lines) == 2
        return
    (line,) = lines
    put(sample, NOTES, file)
    assert ran(sample, command_of(line))[0] == 0
    put(sample, NOTES, "# Notes\n")
    assert ran(sample, command_of(line))[0] == 1


@pytest.mark.parametrize(("path", "new"), [
    ("KEYS.md", "KEYS.md ## Rules"), ("KEYS.md", "`./KEYS.md`: ## Rules"), ("KEYS.md", 'KEYS.md "## Rules"'), ("KEYS.md", "## Rules in KEYS.md"), ("docs/key-rules.md", "docs/key-rules.md ## Rules"),
    ("docs/key-rules.md", "docs\\key-rules.md ## Rules"), ("docs/key-rules.md", "key-rules.md ## Rules"), ("docs/key-rules.md", "docs/key-rules.md ## Rules and src/orchard/parse.py"),
    ("docs/key rules.md", "docs/key rules.md ## Rules"), ("KEYS.md", "## Rules")])
def test_a_place_is_searched_by_the_heading_behind_its_path(sample, path, new):
    (line,) = change_notes(sample, path, kind="move", old="docs/orchard-guide.md ## Keys", new=new)
    put(sample, path, "# Keys\n\n## Rules <!-- moved -->\n")
    assert ran(sample, command_of(line))[0] == 0
    put(sample, path, "# Keys\n")
    assert ran(sample, command_of(line))[0] == 1


@pytest.mark.parametrize("new", ["KEYS.md", "KEYS.md and docs/order.md", "docs/order.md ## Rules"])
def test_a_place_without_a_text_leaves_the_file(sample, new):
    (line,) = change_notes(sample, "KEYS.md", kind="move", old="docs/orchard-guide.md ## Keys", new=new)
    assert command_of(line) == 'test -e "KEYS.md"'


def test_a_text_that_a_later_task_moves_away_is_not_searched(sample):
    late = share(sample, kind="move", old="docs/index-notes.md ## Key Order", new="docs/index-notes.md ## Print Order")
    sample.index["outputs"][0]["holds"].append({"name": "## Tail", "from": "step 1"})
    _spec, files = render_2(sample)
    command = after(files, LATE)["co-writer 1"][0]
    assert "Key Order" not in command and "## Tail" in command
    late["changes"][0].update(kind="copy", keeps=["none, x"])
    _spec, files = render_2(sample)
    assert "Key Order" in after(files, LATE)["co-writer 1"][0]


@pytest.mark.parametrize(("old", "gone"), [("## Key Order", True), ('"## Key Order"', True), ("the Key Order section", True), ("## Tail", True), ("### Rows", False), ("x", False)])
def test_a_text_below_a_removed_heading_is_not_searched(sample, old, gone):
    share(sample, kind="remove", old=old)
    sample.index["changes"][0]["new"] = '"Keys keep the file order."'
    sample.index["outputs"][0]["holds"] += [{"name": "### Rows", "from": "step 1"}, {"name": "## Tail", "from": "step 1"}]
    _spec, files = render_2(sample)
    command = after(files, LATE)["co-writer 1"][0]
    assert ("Keys keep" in command) == (old in ("x",)) and ("### Rows" in command) == (not gone and old == "x")
    assert ("## Tail" in command) == (old != "## Tail")
    assert "Keys keep" in command_of(item(files[LATE], "QZX-S01-01-02 writes `docs/index-notes.md` first: `"))  # the own work comes behind this check


@pytest.mark.parametrize(("name", "kind", "sure"), [("a list of the crates", "item", False), ("Row owner", "column", True), ("limit", "key", True), ("load_rows", "item", True), ("the Owner column", "column", False)])
def test_a_part_that_an_output_holds_is_searched_when_it_is_a_name(sample, name, kind, sure):
    by_hand(sample)
    sample.task["outputs"][1]["holds"] = [{"name": name, "kind": kind, "from": "step 1", "criterion": "C2"}]
    del sample.report["steps"][0]["reads"][0]["part"]
    sample.report["steps"][0]["reads"][0]["use"] = "search"
    _spec, files = render_2(sample)
    command, *look = [line for line in front(files[REPORT]) if line.startswith(f"- Step 1 reads `{NOTES}`")]
    assert (name in command_of(command)) == sure and len(look) == (not sure)


@pytest.mark.parametrize(("part", "sure"), [("rows of the old crate", False), ("Crates", True), ('"rows of the old crate"', True)])
def test_a_part_that_only_stands_in_the_file_of_today_is_searched_when_it_is_a_name(sample, part, sure):
    put(sample, NOTES, "# Notes\n\n## Crates\n\nThe rows of the old crate stay.\n")
    sample.spec["sprints"][0]["sessions"][0]["tasks"][0]["outputs"][1]["action"] = "edit"
    sample.report["steps"][0]["reads"][0]["part"] = part
    _spec, files = render_2(sample)
    command, *look = [line for line in front(files[REPORT]) if line.startswith(f"- Step 1 reads `{NOTES}`")]
    assert (command_of(command) != f'test -e "{NOTES}"') == sure and len(look) == (not sure)


def test_a_co_writer_that_describes_its_text_is_read(sample):
    share(sample)
    sample.index["changes"][0].update(kind="design", new="a page that explains the key order")
    _spec, files = render_2(sample)
    assert "look for `a page that explains the key order`" in item(files[LATE], "QZX-S01-01-02 writes `docs/index-notes.md` first: open")
    assert "a page" not in after(files, LATE)["co-writer 1"][0]
    (line,) = [line for line in files[LATE].split("\n") if line.startswith("> - co-writer 2 ")]
    assert "Read `docs/index-notes.md`. Expect what QZX-S01-01-02 wrote there, described as `a page that explains the key order`" in line


def test_each_text_of_a_split_can_stand_in_any_part(sample):
    sample.spec["sprints"][0]["sessions"][0]["tasks"][0]["outputs"][1]["split"] = ["parse-notes-2.md"]
    del sample.report["steps"][0]["reads"][0]["part"]
    sample.report["steps"][0]["reads"][0]["use"] = "search"
    _spec, files = render_2(sample)
    command = command_of(item(files[REPORT], f"Step 1 reads `{NOTES}`"))
    put(sample, NOTES, "# Notes\n")
    assert ran(sample, command)[0] == 1
    put(sample, "docs/parse-notes-2.md", "## Row Format\n")
    assert ran(sample, command)[0] == 0


def test_a_plan_of_version_1_and_an_old_session_get_no_line(sample):
    files, _rec = sp.render_all(make_spec(), TEMPLATES)
    late = {**copy.deepcopy(sample.spec["sprints"][0]["sessions"][1]), "number": 3, "spec_version": 2}
    late["tasks"][0]["depends_on"] = [{"task": FIRST, "why": "The rows"}]
    old = make_spec()
    old["sprints"][0]["sessions"].append(late)
    sample.spec, sample.files = old, {"S01-03": sample.files["S01-02"]}
    sample.files["S01-03"]["items"][0]["tasks"] = ["QZX-S01-03-01"]
    _spec, mixed = render_2(sample)
    for name, text in files.items():
        if "/Session-" in name:
            assert mixed[name] == text
    (rel,) = [name for name in mixed if "QZX-S01-03-01" in name]
    assert "producer 1" in early(mixed, rel)
    assert bash()
