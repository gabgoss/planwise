"""Tests for scripts/plan_value_checks.py: a figure, a value and a list that a text repeats in place of the field."""

import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import plan_checks as pc
import plan_texts as pt
import plan_value_checks as vc
import test_plan_checks
from simulated_error import simulated_errors
from test_plan_checks import one, run, tree

root = test_plan_checks.root  # the fixture
TASK = "Sprint-01-Ledger/Session-01-Rows/QZX-S01-01-01-Sonnet-Task1.md"
NAMES = ("typed-figure", "typed-copy", "typed-list")
GATES = {"id": "gates", "kind": "set", "value": [f"gate-{n}" for n in range(15)]}
CLASSES = ["TestAdd", "TestCut", "TestMove", "TestRead", "TestSort"]


def value(name, held, kind="value", **more):
    return {"id": name, "kind": kind, "value": held, **more}


def step(text, facts=(), **more):
    return tree([{"steps": [{"text": text}], **more}], facts=facts)


def note(text, facts=(), **more):
    return {**tree([more], facts=facts), TASK: f"# Task\n\n## Notes for Agent\n\n{text}\n"}


def reported(files, root, name):
    return [row["message"] for row in run(files, root, name, at="lint")]


def test_the_entries_are_in_the_list_with_their_moments():
    assert tuple(row["id"] for row in vc.CHECKS) == NAMES and set(NAMES) < {row["id"] for row in pc.CHECKS}
    for row in vc.CHECKS:
        assert (row["versions"], row["moments"], row["severity"]) == ((2,), ("lint", "build", "review"), "WARNING")


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("moment", ["lint", "build", "review", "dispatch", "close"])
def test_each_entry_reports_its_faulty_sample_and_passes_its_good_one(root, name, moment):
    held = next(row for row in vc.CHECKS if row["id"] == name)
    assert len(run(held["bad"]["tree"], root, name, at=moment)) == (moment in held["moments"])
    assert run(held["good"]["tree"], root, name, at=moment) == []


def test_a_session_of_version_1_gives_no_hit(root):
    old = {**tree([{}], version=1), TASK: "# Task\n\n## Notes for Agent\n\nRun all 14 gates at a1b2c3d.\n"}
    assert [row for row in run(old, root) if row["check"] in NAMES] == []


# ---- typed-figure

def test_a_count_that_differs_from_a_fact_names_the_reference(root):
    text = "The run passes all 14 gates."
    files = tree([{"criteria": [{"id": "C1", "text": text, "checks": []}]}], facts=[GATES])
    row = one(run(files, root, "typed-figure"), "WARNING", "'14 gates'", "lists 15", "{count:members of gates}")
    assert (row["command"], row["field"], row["session"]) == (text, "task[0].criteria[0].text", "S01-01")
    assert text in files[row["file"]].split("\n")[row["line"] - 1]
    assert "lists 15" in reported(step("Run all twelve gates.", [GATES]), root, "typed-figure")[0]


@pytest.mark.parametrize("text", [
    "Sort the 217 rows.", "The folder holds 14 test files.", "The report has 1,200 lines.", "The page is 45.9 KiB.", "Compare the 14 old names.", "Read 22K tokens of it.", "**14 rules** stay.", "Never touch the 9 pins or the 12 cases."])
def test_a_figure_that_nothing_gives_is_reported(root, text):
    assert len(reported(step(text), root, "typed-figure")) == 1 == len(reported(note(text), root, "typed-figure"))


@pytest.mark.parametrize("text", [
    "Read at most 40 rows.", "Take 5 rows or fewer.", "Add 3 rows.", "Step 2 rows stay.", "Read the first 20 lines.", "Read steps 2 and 3 cases aside.", "The search gives 0 hits.", "Keep one file.", "The two files stay.",
    "Wait 5 minutes.", "Search for `14 gates`.", "The heading reads \"14 gates\".", "Read {fact:rows} rows.", "Release 2.14 files the report.", "Read about 40 lines.", "S01-02 tasks stay.", "Sprints 03-04 edited files.",
    "Read lines 40-60.", "Use at most the old size + 640 tokens.", "Copy hooks 9 and 11 rows.", "Read 40 lines around it.", "It grows by 40\u201360 lines.", "Write between 200 and 450 lines.", "The file has under 900 lines."])
def test_a_limit_a_name_and_a_new_thing_are_no_figure(root, text):
    assert reported(step(text), root, "typed-figure") == []


def test_a_field_that_gives_the_number_settles_it(root):
    text = "Sort the 14 rows."
    assert reported(step(text), root, "typed-figure") != []
    assert reported(step(text, [value("rows", 14)]), root, "typed-figure") == []
    assert reported(step(text, [value("names", list("abcdefghijklmn"), "set")]), root, "typed-figure") == []
    assert reported(step(text, claims=[{"id": "K1", "kind": "count", "statement": "x", "value": "14"}]), root, "typed-figure") == []
    assert reported(step(text, outputs=[{"path": "docs/a.md", "action": "edit", "cap": "<= 14 lines"}]), root, "typed-figure") == []
    assert reported(step(text, criteria=[{"id": "C1", "text": "x", "checks": [], "items": [str(n) for n in range(14)]}]), root, "typed-figure") == []
    assert "{fact:rows}" in reported(step(text, [value("rows", 15)]), root, "typed-figure")[0]
    assert reported(step(text, [value("S01-02.rows", 14)]), root, "typed-figure") != []  # another session has this fact


def test_a_measured_fact_without_a_value_is_named_in_the_message(root):
    assert "{fact:ledger_rows}" in reported(step("Sort the 14 rows.", [{"id": "ledger_rows", "kind": "measured", "command": "wc -l a"}]), root, "typed-figure")[0]


def test_the_counts_of_the_plan_have_their_own_reference(root):
    steps = [{"text": "Run all 3 steps again."}, {"text": "Sort the rows."}]
    assert "holds 2. Write {count:steps}" in reported(tree([{"steps": steps}]), root, "typed-figure")[0]
    steps[0]["text"] = "Run all 2 steps again."
    assert reported(tree([{"steps": steps}]), root, "typed-figure") == []


def test_a_count_beside_a_list_equals_its_length(root):
    for text, listed in (("Keep three files: `a.py`, `b.py`.", 2), ("Keep the four keys (`a`, `b`, `c`).", 3), ("Fill three columns: name, key, state and owner.", 4)):
        assert f"a list of {listed}" in reported(step(text), root, "typed-figure")[0]
    for text in ("Keep two files: `a.py`, `b.py`.", "Fill four columns: name, key, state and owner.", "Keep two files: sort them and stop."):
        assert reported(step(text), root, "typed-figure") == []
    assert "a list of 2" in reported(note("Keep three files:\n\n- a\n- b\n"), root, "typed-figure")[0]
    assert reported(note("Keep three files:\n\n- a\n- b\n- c\n"), root, "typed-figure") == []


def test_a_size_beside_a_path_is_measured(root):
    (root / "docs" / "ledger.md").write_bytes(b"row\r\n" * 106)
    message = reported(step("Read `docs/ledger.md`, 100 lines."), root, "typed-figure")[0]
    assert message.startswith("docs/ledger.md has 106 lines today") and "{lines:docs/ledger.md}" in message
    assert "has 530 bytes today" in reported(step("Read ./docs/ledger.md (400 bytes)."), root, "typed-figure")[0]
    near = reported(step("Read docs\\ledger.md, 104 lines."), root, "typed-figure")[0]
    assert "today" not in near and "{lines:docs/ledger.md}" in near
    # A difference also counts for a rough figure, and for one that a fact gives.
    assert "106 lines" in reported(step("Read `docs/ledger.md`, about 50 lines.", [value("rows", 50)]), root, "typed-figure")[0]
    assert reported(step("Read `docs/ledger.md`, about 104 lines."), root, "typed-figure") == []
    assert "today" not in reported(step("Read `docs/absent.md`, 100 lines."), root, "typed-figure")[0]


def test_the_home_of_a_value_and_a_case_are_left_out(root):
    change = {"kind": "repair", "cases": [{"given": "14 rows", "result": "14 rows"}]}
    task = {"claims": [{"id": "K1", "kind": "count", "statement": "The file has 14 rows.", "counted": "14 rows of the file"}], "changes": [change]}
    assert reported(tree([task]), root, "typed-figure") == []


# ---- typed-copy

@pytest.mark.parametrize(("held", "text"), [
    ("load_rows", "Call `load_rows` once."), ("load_rows", "Call load_rows() once."), ("Ledger v2", "Write \"Ledger v2\" on top."), ("src/orchard", "Look below src/orchard."), (4000, "Stop at 4,000 rows."), (4000, "Stop at 4000."),
    ("open", "The state is `open`."), (40, "Stop at 40 rows.")])
def test_a_text_that_equals_a_value_names_the_fact(root, held, text):
    assert "Write {fact:row_name}" in reported(step(text, [value("row_name", held)]), root, "typed-copy")[0]


@pytest.mark.parametrize(("held", "text"), [
    ("load_rows", "Call load_rows_twice."), ("src/orchard", "Edit src/orchard/index.py."), ("open", "Keep the file open."), (40, "Stop after 40 minutes."), (40, "Stop at 40."), (4000, "Stop at 14,000 or 4000.5."), ("abc", "Take abc."),
    ("load_rows", "Call {fact:row_name}."), (True, "The value is True."), (None, "The value is None.")])
def test_a_text_that_only_looks_like_a_value_passes(root, held, text):
    assert reported(step(text, [value("row_name", held)]), root, "typed-copy") == []


def test_the_name_of_a_number_beside_another_number_is_reported(root):
    facts = [value("row_limit", 40)]
    for text in ("The `row_limit` is 50.", "Set row_limit = 50.", "Keep a row limit of 50."):
        assert "differs from {fact:row_limit}, which is 40" in reported(step(text, facts), root, "typed-copy")[0]
    for text in ("The `row_limit` is {fact:row_limit}.", "Raise the row limit in 3 files.", "The rows are 50."):
        assert reported(step(text, facts), root, "typed-copy") == []


def test_a_claim_counts_in_its_own_task_only(root):
    claim = {"id": "K1", "kind": "name", "statement": "The loader is load_rows.", "value": "load_rows"}
    text = [{"text": "Call load_rows."}]
    assert "{claim:K1}" in reported(tree([{"claims": [claim], "steps": text}]), root, "typed-copy")[0]
    assert reported(tree([{"claims": [claim]}, {"steps": text}]), root, "typed-copy") == []


def test_all_members_of_a_list_are_a_copy(root):
    facts = [value("kinds", ["add", "cut", "move"], "set")]
    assert "{fact:kinds}" in reported(step("Sort by add, cut and move.", facts), root, "typed-copy")[0]
    assert reported(step("Sort by add and cut.", facts), root, "typed-copy") == []


def test_a_commit_id_and_a_next_free_id_need_a_fact(root):
    for text in ("Compare with commit a1b2c3d.", "Read `git show a1b2c3d4e5:docs/a.md`.", "The base is 191093dc78fc43da30185a61aa24666bd1a8ae94."):
        assert "gives the commit" in reported(step(text), root, "typed-copy")[0]
    assert reported(step("Compare with a1b2c3d.", [value("base_commit", "a1b2c3d4e5f6")]), root, "typed-copy") == []
    for text in ("Read page 1234567.", "The word defaced stays.", "The colour is #a1b2c3.", "Read docs/a1b2c3d.md.", "Keep 0xa1b2c3d."):
        assert reported(step(text), root, "typed-copy") == []
    assert "E-045 as the next free id" in reported(step("The next free id is E-045."), root, "typed-copy")[0]
    assert reported(step("The next free id is E-045.", [value("free", "E-045")]), root, "typed-copy") != []  # now it repeats the fact
    assert reported(step("Take the next free id of the list."), root, "typed-copy") == []


# ---- typed-list

def test_a_list_with_one_member_left_out_or_added_is_reported(root):
    facts = [value("kinds", ["add", "cut", "move", "sort"], "set")]
    row = one(run(step("Read add, cut and sort.", facts), root, "typed-list"), "WARNING", "leaves out move", "{fact:kinds}")
    assert row["command"] == "Read add, cut and sort."
    assert "adds `drop`".replace("`", "") in reported(step("Read `add`, `cut`, `move`, `sort` and `drop`.", facts), root, "typed-list")[0]
    for text in ("Read add, cut, move and sort.", "Read add and cut.", "Read kinds such as add, cut and sort.", "Read add, cut and sort. Then move them.", "Read add, cut, move, sort and then stop.", "Read all but move: add, cut, sort."):
        assert reported(step(text, facts), root, "typed-list") == [], text


def test_the_items_of_a_criterion_and_the_kept_members_are_declared_lists(root):
    items = ["add", "cut", "move", "sort"]
    files = tree([{"criteria": [{"id": "C1", "text": "It knows add, cut and move.", "checks": [], "items": items}]}])
    assert "leaves out sort" in reported(files, root, "typed-list")[0]
    files = note("Keep `add`, `cut` and `move`.", changes=[{"kind": "split", "keeps": [f"{name} -> docs/a.md" for name in items]}])
    assert "`keeps` of the change 1" in reported(files, root, "typed-list")[0]
    files = note("Leave `docs/a.md`, `docs/b.md` and `docs/c.md`.", untouched=[{"path": f"docs/{name}.md", "why": "x"} for name in "abcd"])
    assert "leaves out docs/d.md" in reported(files, root, "typed-list")[0]


def test_a_list_of_symbols_is_compared_with_the_named_file(root):
    (root / "tests").mkdir()
    (root / "tests" / "test_rows.py").write_text("import os\n\nLIMIT = 3\n\n\nclass Helper:\n    pass\n\n\n" + "\n\n".join(f"class {name}:\n    def test_a(self):\n        pass\n" for name in CLASSES), encoding="utf-8")
    inline = "These classes of `tests/test_rows.py` must stay: `TestAdd`, `TestCut`, `TestMove` and `TestSort`."
    assert "leaves out TestRead, compared with the test classes of tests/test_rows.py, which holds 5" in reported(note(inline), root, "typed-list")[0]
    listed = "Keep these:\n\n" + "\n".join(f"- `{name}` of `tests/test_rows.py`" for name in CLASSES if name != "TestCut")
    assert "leaves out TestCut" in reported(note(listed), root, "typed-list")[0]
    for text in (inline.replace(" and `TestSort`", ", `TestRead` and `TestSort`"), inline.replace("tests/test_rows.py", "tests/absent.py"), inline.replace(", `TestMove` and `TestSort`", ", `TestMove`")):
        assert reported(note(text), root, "typed-list") == []


# ---- a file that is no plan file, and odd input

def test_the_functions_read_a_design_file(root):
    texts = pt.texts_of("docs/design.md", "# Design\r\n\r\n## Rows\r\n\r\nSort the 217 rows by load_rows.\r\n\r\nRead add, cut and sort.\r\n")
    spec = {"facts": [value("loader", "load_rows"), value("S01-02.kinds", ["add", "cut", "move", "sort"], "set")]}
    (record, _message), = vc.typed_figures(texts, spec)
    assert (record.file, record.line) == ("docs/design.md", 5)
    assert "{fact:loader}" in vc.typed_copies(texts, spec)[0][1] and "{fact:S01-02.kinds}" in vc.typed_lists(texts, spec, root=root)[0][1]
    for empty in ([], pt.texts_of("a.md", "")):
        assert vc.typed_figures(empty, {}) == vc.typed_copies(empty, {}) == vc.typed_lists(empty, {}) == vc.enumerations(empty) == []


@pytest.mark.parametrize("facts", [[{"id": 4, "kind": "set", "value": [1, None, {}]}], [{"value": "14"}], [value("rows", {"a": 1})], [value("rows", [])], [value("...", 14)], [value("rows", "", "words", outcomes=[3, {"value": 4}])]])
def test_a_wrong_type_and_an_empty_file_end_in_no_crash(root, facts):
    task = {"steps": [{"text": "Sort the 14 rows: a, b and 1."}, 4], "claims": "x", "criteria": [{"items": [1, {}]}, 3], "changes": [{"keeps": [4]}], "untouched": [{"path": 5}], "outputs": [{"path": "a.md", "cap": 5}]}
    for text in ("", "| 14 rows | a, b, c |\n- a, b and c\n| x |\n"):
        found = run({**tree([task], facts=facts), TASK: text}, root, at="lint")
        assert not [row for row in found if "crashed" in row["message"] and row["check"] in NAMES], found


def test_a_named_file_that_nobody_can_read_as_code_gives_no_crash(root):
    (root / "docs" / "a.py").write_bytes(b"class \xff:\n")
    (root / "docs" / "sp\u00e4t rows.py").write_text("class A:\n  pass", encoding="utf-8")
    assert reported(note("Keep `A`, `B` and `C` of `docs/a.py`."), root, "typed-list") == [] == reported(note("Keep `A`, `B` and `C` of `docs/sp\u00e4t rows.py`."), root, "typed-list")


def test_the_correct_sample_plan_gives_no_finding(tmp_path):
    from test_typed_surfaces import _build
    built = _build(tmp_path)
    found = [row for row in run(built / "planwise" / "Plans" / "OrchardLedger", built, at="lint") if row["check"] in NAMES]
    assert found == []


def shut(monkeypatch, sim, *names):
    """Each reading of a file with one of these names fails, though the file exists."""
    real = Path.read_bytes

    def read(path):
        if path.name in names:
            raise sim.error(PermissionError(13, "denied"))
        return real(path)
    monkeypatch.setattr(Path, "read_bytes", read)


def outcome(files, root, name):
    """(the check did its whole work, its notes, its messages)."""
    done, notes = {}, []
    found = [row["message"] for row in run(files, root, name, at="lint", ran=done, notes=notes)]
    return name in done, [note for note in notes if note.startswith(name)], found


# ---- the words of a number

@pytest.mark.parametrize("word", ["fourteen", "sixteen", "sixty", "seventy", "tenant", "oneself", "twofold", "Tenfold"])
def test_the_front_of_a_longer_word_is_no_number(root, word):
    for text in (f"Run all {word} gates.", f"Keep the {word} keys (`a`, `b`, `c`).", f"Sort {word} rows."):
        assert reported(step(text, [GATES]), root, "typed-figure") == [], text


@pytest.mark.parametrize("text", ["The 2nd files stay.", "Sort the 5xx errors.", "Keep the 3D files.", "Read the 1990s records."])
def test_the_front_of_a_word_with_a_digit_is_no_number(root, text):
    assert reported(step(text), root, "typed-figure") == []


@pytest.mark.parametrize("text", ["Run all six gates.", "Run all Ten gates.", "Run all twelve old gates.", "Keep the four keys (`a`, `b`, `c`).", "The page is 45.9KiB.", "Sort the 14rows."])
def test_a_number_beside_its_noun_is_still_reported(root, text):
    assert len(reported(step(text, [GATES]), root, "typed-figure")) == 1


# ---- the groups of a number

@pytest.mark.parametrize(("held", "text"), [
    ("4,000", "Stop at 4000 rows."), ("4000", "Stop at 4,000 rows."), (4000, "Stop at 4,000 rows."), ("4,000", "Stop at 4,000 rows."), (4000.0, "Stop at 4,000 rows."), ("1,234,567", "Stop at 1234567."),
    ("4,000.5", "Stop at 4000.5."), (4000.5, "Stop at 4,000.5."), ("4,000", "The limit is 4000.")])
def test_a_value_in_another_grouping_is_a_copy(root, held, text):
    assert "Write {fact:limit}" in reported(step(text, [value("limit", held)]), root, "typed-copy")[0]


@pytest.mark.parametrize(("held", "text"), [
    ("4,000", "Stop at 14000 rows."), ("4,000", "Stop at 4000.5 rows."), ("4,000", "Stop at 4,000,000 rows."), ("4,000", "Stop at 400 rows."), ("0040", "Stop at 40."), ("4.00", "Stop at 4."), ("4,000", "Read docs/4000/a.md.")])
def test_another_number_is_no_copy(root, held, text):
    assert reported(step(text, [value("top_row", held)]), root, "typed-copy") == []


def test_the_members_of_a_list_count_in_each_grouping(root):
    steps = value("limits", ["1,000", 2000, "3000"], "set")
    assert "each member of a list" in reported(step("Try 1000 and 2,000 and 3,000.", [steps]), root, "typed-copy")[0]
    assert reported(step("Try 1000 and 2,000 and 5,000.", [steps]), root, "typed-copy") == []


# ---- a named file

def test_a_file_that_cannot_be_read_leaves_the_check_incomplete(root, monkeypatch):
    (root / "docs" / "ledger.md").write_bytes(b"row\n" * 106)
    figure, listed = step("Read `docs/ledger.md`, 100 lines."), step("Sort `docs/ledger.md`: one, two and three.")
    assert outcome(figure, root, "typed-figure")[0]
    for text in ("Read `docs/absent.md`, 100 lines.", "Read `docs/a.dir`, 100 lines."):
        (root / "docs" / "a.dir").mkdir(exist_ok=True)
        assert outcome(step(text), root, "typed-figure")[0]
    with simulated_errors() as sim:
        shut(monkeypatch, sim, "ledger.md")
        for name, files in (("typed-figure", figure), ("typed-list", listed)):
            done, notes, _found = outcome(files, root, name)
            assert not done and "docs/ledger.md" in notes[0] and "PermissionError" in notes[0]


def test_a_file_below_the_home_folder_is_measured(root, tmp_path, monkeypatch):
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(tmp_path / "home"))
    (tmp_path / "home" / "docs").mkdir(parents=True)
    (tmp_path / "home" / "docs" / "ledger.md").write_bytes(b"row\n" * 106)
    assert "has 106 lines today" in reported(step("Read `~/docs/ledger.md`, 50 lines."), root, "typed-figure")[0]


def test_the_reader_of_a_file_tells_an_absent_one_from_a_closed_one(tmp_path, monkeypatch):
    (tmp_path / "a.md").write_bytes(b"x")
    assert vc.file_bytes(tmp_path / "a.md") == (b"x", "")
    for name in ("b.md", "a.md/b.md", "", "a\0b", "x" * 5000):
        assert vc.file_bytes(tmp_path / name) == (None, ""), name[:9]
    with simulated_errors() as sim:
        shut(monkeypatch, sim, "a.md")
        assert vc.file_bytes(tmp_path / "a.md") == (None, "PermissionError")
