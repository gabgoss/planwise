"""Tests for scripts/plan_citation_checks.py: citations of a section, a step, a line and a name, and labelled quotes."""

import json
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import plan_checks as pc
import plan_citation_checks as cc
import plan_part_rules
import test_plan_checks
import test_typed_build
from simulated_error import simulated_errors
from test_plan_checks import one, run, tree, write

root = test_plan_checks.root  # the fixtures
plan = test_typed_build.plan
NAMES = ("text-citation", "bare-line", "text-symbol", "source-words", "quoted-block")
FOLDER = "Sprint-01-Ledger/Session-01-Rows"
TASK = f"{FOLDER}/QZX-S01-01-01-Sonnet-Task1.md"
INPUT = "Sprint-01-Ledger/QZX-S01-Execution-Input.md"
HANDLER = "# Run\n\n## Phase 4\n\n### Step 4.3: Close\n\n1. Read it.\n2. Write it.\n\n### Step 4.4: End\n\nText.\n"
RULES = "# Rules\n\n## 4.1 Rows\n\nEach row has an id.\nNo row is lost.\nThe last row is a total.\n"


def step(text, **more):
    return tree([{"steps": [{"text": text}], **more}])


def note(text, files=None, **task):
    return {**(files or tree([task])), TASK: f"# Task\n\n## Notes for Agent\n\n{text}\n"}


def reported(files, root, name):
    return [row["command"] for row in run(files, root, name, at="lint")]


def plugin(folder, rules=RULES, handler=HANDLER):
    return write(folder, {".claude-plugin/plugin.json": json.dumps({"name": "planwise"}), "references/x.md": rules, "handlers/run.md": handler,
                          "handlers/run-Part-2-Auto.md": "# Auto\n\n## Step 9.1: Auto\n"})


@pytest.fixture
def installed(tmp_path, monkeypatch):
    folder = plugin(tmp_path / "installed")
    monkeypatch.setattr(cc, "PLUGIN", folder)
    monkeypatch.setattr(plan_part_rules, "PLUGIN", folder)
    return folder


def test_the_entries_are_in_the_list_with_their_moments():
    assert tuple(row["id"] for row in cc.CHECKS) == NAMES and set(NAMES) < {row["id"] for row in pc.CHECKS}
    for row in cc.CHECKS:
        assert (row["versions"], row["moments"], row["severity"]) == ((2,), ("lint", "build", "review"), "WARNING")


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("moment", ["lint", "build", "review", "dispatch", "close"])
def test_each_entry_reports_its_faulty_sample_and_passes_its_good_one(root, name, moment):
    held = next(row for row in cc.CHECKS if row["id"] == name)
    write(root, held["bad"].get("files", {}))
    assert len(run(held["bad"]["tree"], root, name, at=moment)) == (moment in held["moments"])
    assert run(held["good"]["tree"], root, name, at=moment) == []


def test_a_session_of_version_1_gives_no_hit(root, installed):
    old = {**tree([{}], version=1), TASK: "# Task\n\n## Notes for Agent\n\nRead `references/x.md` § 9.9 and `handlers/run.md` Step 8.8.\n\nVerbatim from x.md:\n\n> No.\n"}
    assert [row for row in run(old, root) if row["check"] in NAMES] == []


@pytest.mark.parametrize("text", ["", "| a | b |\n|---|---|\n| `x.md:3` | § 4 |\n- one\n| c", "§", "```\nx", "> `x.md` §", "Verbatim:\n\n>"])
def test_an_odd_text_crashes_no_check(root, installed, text):
    for files in (note(text), {**tree([{}]), TASK: text, INPUT: text}):
        assert not [row for row in run(files, root) if row["check"] in NAMES and "crashed" in row["message"]]


def test_a_correct_plan_of_version_2_gives_no_hit(plan):
    plan.fill()
    _code, lines = plan.run("build")
    assert next(plan.out.rglob("*-Fields.json"), None), lines
    assert [row for row in pc.run_checks(plan.out, project_root=plan.root, at="lint") if row["check"] in NAMES] == []


# ---- text-citation

def test_a_step_of_a_built_plan_is_reported_at_its_field(plan, installed):
    plan.fill()
    _code, lines = plan.run("build")
    assert next(plan.out.rglob("*-Fields.json"), None), lines
    copy = plan.out / test_typed_build.COPIES[0]
    data = json.loads(copy.read_text(encoding="utf-8"))
    old = data["session"]["tasks"][0]["steps"][0]["text"]
    new = f"{old} The rule is `references/x.md` § 7.7."
    changed = copy.read_text(encoding="utf-8").replace(json.dumps(old, ensure_ascii=False), json.dumps(new, ensure_ascii=False))
    copy.write_text(changed, encoding="utf-8", newline="\n")
    file = next(path for path in copy.parent.glob("*-01-*.md") if " ".join(old.split()) in " ".join(path.read_text(encoding="utf-8").split()))
    text = file.read_text(encoding="utf-8")
    assert old in text
    file.write_text(text.replace(old, new), encoding="utf-8", newline="\n")
    row = one([row for row in pc.run_checks(plan.out, project_root=plan.root, at="lint") if row["check"] == "text-citation"], "WARNING", "references/x.md § 7.7", "no such section")
    assert row["field"] == "task[0].steps[0].text" and row["file"].endswith("Fields.json") and row["command"].endswith("§ 7.7.")


@pytest.mark.parametrize("text", ["Follow `references/x.md` § 4.2.", "Follow references/x.md §4.2 there.", "See § 4.2 of `x.md`."])
def test_a_section_that_the_file_lacks_is_reported(root, installed, text):
    row = one(run(note(text), root, "text-citation"), "WARNING", "§", "4.2", "the installed plugin: no such section")
    assert (row["command"], row["file"], row["line"], row["session"]) == (text, TASK, 5, "S01-01")


@pytest.mark.parametrize("text", ["Follow `references/x.md` § 4.1.", "Follow `references/x.md` § 4.1 Rows.", "Section 4.2 of the law holds.", "The mark § alone is no citation.",
                                  "Write `references/{name}.md` § 4.2.", "Read `docs/plot.md` § 2 first.", "The file is `docs/plot.md`. Its § 2 holds the rows."])
def test_a_citation_that_resolves_is_none(root, installed, text):
    write(root, {"docs/plot.md": "# Plot\n\n## 2. Rows\n"})
    assert reported(note(text), root, "text-citation") == []


def test_a_section_of_a_project_file_is_compared_with_that_file(root, installed):
    write(root, {"docs/plot.md": "# Plot\n\n## 2. Rows\n"})
    one(run(note("Read `docs/plot.md` § 3 first."), root, "text-citation"), "WARNING", "docs/plot.md § 3")
    one(run(note("Read `docs/gone.md` § 3 first."), root, "text-citation"), "WARNING", "no file of this name")


@pytest.mark.parametrize("source, installed_rules, only", [(RULES.replace("4.1", "4.7"), RULES, "Only the installed plugin holds it"),
                                                         (RULES, RULES.replace("4.1", "4.7"), "Only the source tree farm/plug holds it")])
def test_a_citation_that_resolves_in_one_tree_only_is_reported(root, tmp_path, installed, source, installed_rules, only):
    plugin(tmp_path / "installed", installed_rules)
    plugin(root / "farm/plug", source)
    edits = {"outputs": [{"path": "farm/plug/references/x.md", "action": "edit", "adds_bytes": 9}]}
    one(run(note("Follow `references/x.md` § 4.1.", **edits), root, "text-citation"), "WARNING", only)
    plugin(tmp_path / "installed")
    plugin(root / "farm/plug")
    assert reported(note("Follow `references/x.md` § 4.1.", **edits), root, "text-citation") == []


def test_a_section_or_a_file_that_a_task_writes_is_none(root, installed):
    held = {"outputs": [{"path": "references/x.md", "action": "edit", "adds_bytes": 9, "holds": [{"name": "### 4.2 Totals", "kind": "heading"}]},
                        {"path": "docs/new.md", "action": "create", "adds_bytes": 9}]}
    assert reported(note("Follow `references/x.md` § 4.2 and `docs/new.md` § 1.", **held), root, "text-citation") == []


@pytest.mark.parametrize("text, step_name", [("Do `handlers/run.md` Step 4.3.5.", "4.3.5"), ("Do Step 4.3.5 of `run.md`.", "4.3.5"), ("As in run.md, Steps 4.3 and 4.5.", "4.5"),
                                             ("Do `run.md` (Step 7).", "7")])
def test_a_step_that_the_handler_lacks_is_reported(root, installed, text, step_name):
    row = one(run(step(text), root, "text-citation", at="lint"), "WARNING", f"run.md Step {step_name} ", "no such step")
    assert row["command"] == text and row["field"] == "task[0].steps[0].text"


@pytest.mark.parametrize("text", ["Do `handlers/run.md` Step 4.3.2.", "Do `run.md` Step 4.4.", "Do Step 9.1 of `run.md`.", "Edit `run.md`, step 7 needs it.", "Edit `run.md` in step 7.",
                                  "Do Step 7.1 of `docs/plot.md`.", "The step 7 days later reads `run.md`.", "Do `run.md` Step {n}."])
def test_a_step_that_stands_there_or_of_another_file_is_none(root, installed, text):
    assert reported(step(text), root, "text-citation") == []


def test_a_step_is_compared_with_the_source_tree_too(root, installed):
    plugin(root / "farm/plug", handler=HANDLER.replace("4.4", "4.8"))
    files = step("Do `run.md` Step 4.4.", outputs=[{"path": "farm/plug/handlers/run.md", "action": "edit", "adds_bytes": 9}])
    one(run(files, root, "text-citation"), "WARNING", "the source tree farm/plug: no such step", "Only the installed plugin holds it")


# ---- bare-line

@pytest.fixture
def docs(root):
    write(root, {"docs/x.md": RULES, "tools/rows.py": "def list_rows():\n    pass\n", "docs/caf\u00e9 plot.md": RULES})
    return root


@pytest.mark.parametrize("text, part", [
    ("Read `docs/x.md:5` first.", "no quoted text"), ("Read `docs/x.md` line 5 first.", "no quoted text"), ("Read lines 5 to 6 of `docs/x.md`.", "docs/x.md:5-6 has no quoted text"),
    ("Keep \"No row is lost\" at `docs/x.md:1`.", "is on line 6"), ("Keep \"No cow is lost\" at `docs/x.md:5`.", "the file does not hold"), ("Keep \"No row is lost\" at `docs/x.md:99`.", "it has 7 lines")])
def test_a_line_number_that_nothing_holds_is_reported(docs, text, part):
    row = one(run(step(text), docs, "bare-line"), "WARNING", part)
    assert row["command"] == text


@pytest.mark.parametrize("text", ["Keep \"No row is lost\" at `docs/x.md:6`.", "Keep `Each row has an id` at `docs/x.md` line 5.", "The file `docs/x.md` has 5 lines.", "Read `docs/gone.md:5`.",
                                  "Start at 12:30.", "Read `docs/{name}.md:5`.", "Use port `localhost:80`."])
def test_a_line_number_with_its_text_is_none(docs, text):
    assert reported(step(text), docs, "bare-line") == []


# ---- text-symbol

@pytest.mark.parametrize("text", ["Read `count_rows()` of `tools/rows.py`.", "In `tools/rows.py` the function `rows.count_rows` sorts.", "Check that `count_rows()` in tools/rows.py ends."])
def test_a_name_that_the_named_file_lacks_is_reported(docs, text):
    assert one(run(step(text), docs, "text-symbol"), "WARNING", "count_rows", "rows.py")["command"] == text


@pytest.mark.parametrize("text", ["Read `list_rows()` of `tools/rows.py`.", "Add `count_rows()` to `tools/rows.py`.", "Read `count_rows()` first.", "The file `tools/rows.py` has no `count_rows()`.",
                                  "Read `count_rows()` of `tools/gone.py`.", "Read `count_rows()` as `docs/x.md` says.", "Read `count_rows` of `tools/rows.py`."])
def test_a_name_that_stands_there_or_is_new_is_none(docs, text):
    assert reported(step(text), docs, "text-symbol") == []


def test_a_name_that_another_step_adds_is_none(docs):
    files = tree([{"steps": [{"text": "Add `count_rows()` to the module."}, {"text": "Read `count_rows()` of `tools/rows.py`."}]}])
    assert reported(files, docs, "text-symbol") == []


# ---- source-words

def test_below_is_reported_in_a_quoted_block_and_not_outside_one(root):
    assert reported(note("Use the table below."), root, "source-words") == []
    row = one(run(note("Verbatim from `docs/x.md`:\n\n> Use the table below."), root, "source-words"), "WARNING", "'below' in a pasted text")
    assert (row["command"], row["line"]) == ("Use the table below.", 7)


@pytest.mark.parametrize("text", ["See above.", "As this Part says, stop.", "Part 2 holds the rows.", "The rule above binds."])
def test_a_pointer_in_a_pasted_text_an_input_and_a_claim_is_reported(root, text):
    for files in (note(f"The rule of `docs/x.md`:\n\n```\n{text}\n```"), {**tree([{}]), INPUT: f"# Input\n\n## Rows\n\n{text}\n"},
                  tree([{"claims": [{"id": "K1", "kind": "quote", "statement": text, "source": {"path": "docs/x.md", "part": "Rows"}}]}])):
        assert reported(files, root, "source-words") == [text]


@pytest.mark.parametrize("text", ["Keep it above 95 percent.", "Python 3.10 or above runs it.", "Put it below the heading.", "See the word `below`.", "Read `x.md` Part 2.", "Aboveground pipes stay.", "Part of it stays."])
def test_a_limit_or_a_place_is_no_pointer(root, text):
    assert reported({**tree([{}]), INPUT: f"# Input\n\n## Rows\n\n{text}\n"}, root, "source-words") == []


def test_a_pointer_inside_its_own_text_is_none(root):
    assert reported({**tree([{}]), INPUT: "# Input\n\n## Rows\n\nUse the list below.\n\n- one\n\nThe list above ends.\n"}, root, "source-words") == []
    parts = {f"Sprint-01-Ledger/QZX-S01-Execution-Input-Part-{n}-Rows.md": "# Input\n\nPart 2 holds the rows, and Part 7 none.\n" for n in (1, 2)}
    found = run({**tree([{}]), **parts}, root, "source-words")
    assert len(found) == 2 and all("'Part 7'" in row["message"] and "Part 2'" not in row["message"] for row in found)


# ---- quoted-block

def test_one_changed_word_is_reported_with_the_first_line_that_differs(docs):
    row = one(run(note("Verbatim from `docs/x.md`:\n\n> Each row has an id.\n> No cow is lost."), docs, "quoted-block"), "WARNING", "`No cow is lost.`", "The source has `No row is lost.`")
    assert (row["command"], row["line"]) == ("Each row has an id.", 7)


@pytest.mark.parametrize("block", ["```quote\nNo cow is lost.\n```", "The row (verbatim):\n\n```\nNo cow is lost.\n```", "Quoted from docs/x.md:\n\n> No cow is lost."])
def test_each_form_of_a_label_counts(docs, block):
    one(run(note(f"The rules stand in `docs/x.md`.\n\n{block}"), docs, "quoted-block"), "WARNING", "No cow is lost.")


@pytest.mark.parametrize("text", ["Verbatim from `docs/x.md`:\n\n> Each row has an id.\n> No row is lost.", "From `docs/x.md`:\n\n> No cow is lost.", "Quote the row as here:\n\n```\nNo cow is lost.\n```",
                                  "Verbatim from `docs/caf\u00e9.md` and `docs/x.md`:\n\n> No row is lost.", "| Row | Output (verbatim) |\n|---|---|\n| 1 | No cow is lost. |"])
def test_a_quote_that_stands_there_or_no_quote_is_none(docs, text):
    assert reported(note(text), docs, "quoted-block") == []


def test_a_callout_of_the_source_can_be_quoted_without_its_marks(docs):
    write(docs, {"docs/y.md": "# Y\n\n> [!note] Rows\n> No row is lost.\n"})
    assert reported(note("Verbatim from `docs/y.md`:\n\n> [!note] Rows\n> No row is lost."), docs, "quoted-block") == []


def test_a_quote_without_a_source_is_reported_and_a_typed_source_counts(docs):
    text = "Verbatim:\n\n> No row is lost."
    one(run(note(text), docs, "quoted-block"), "WARNING", "nobody names the source")
    one(run(note("Verbatim from `docs/gone.md`:\n\n> No row is lost."), docs, "quoted-block"), "WARNING", "docs/gone.md: no such file")
    assert reported(note(text, claims=[{"id": "K1", "kind": "status", "statement": "Rows stay.", "source": {"path": "docs/x.md", "part": "Rows"}}]), docs, "quoted-block") == []


def test_a_plan_file_with_other_line_ends_gives_the_same_hit(docs):
    files = note("Verbatim from `docs/x.md`:\n\n> No cow is lost.")
    folder = write(docs / "planwise/Plans/Ledger", files, newline="\r\n")
    assert reported(folder, docs, "quoted-block") == reported(files, docs, "quoted-block") == ["No cow is lost."]


def test_the_first_difference_takes_the_source_with_the_longest_start():
    assert cc.first_difference(["a", "b", "x"], ["a\nq\n", "a\nb\nc\n"]) == ("x", "c")
    assert cc.first_difference(["a", "b"], ["a\n"]) == ("b", None)
    assert cc.first_difference(["zzz"], [""]) == ("zzz", None)


@pytest.mark.parametrize(("outer", "inner"), [("~~~", "```"), ("```", "~~~")])
def test_the_marks_inside_a_fence_of_the_other_kind_end_nothing(tmp_path, outer, inner):
    file = tmp_path / "run.md"
    file.write_text(f"## Step 1\n{outer}\n{inner}\n## Step 7\n{outer}\n## Step 2\n", encoding="utf-8")
    assert cc.step_names(file) == {"1", "2"}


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


# ---- a file that nobody can read

QUOTE = "Verbatim from `docs/x.md`:\n\n> No row is found.\n"


@pytest.mark.parametrize(("name", "files", "lost"), [
    ("quoted-block", note(QUOTE), "x.md"), ("bare-line", step("Read `docs/x.md:5` first."), "x.md"), ("text-symbol", step("Read `count_rows()` of `tools/rows.py`."), "rows.py"),
    ("text-citation", note("Read `docs/plot.md` \u00a7 9.9 first."), "plot.md"), ("text-citation", step("Do what `handlers/run.md` Step 8.8 says."), "run.md")])
def test_a_file_that_cannot_be_read_leaves_the_check_incomplete(docs, installed, monkeypatch, name, files, lost):
    write(docs, {"docs/plot.md": RULES})
    done, notes, found = outcome(files, docs, name)
    assert done and not notes and len(found) == 1
    with simulated_errors() as sim:
        shut(monkeypatch, sim, lost)
        done, notes, found = outcome(files, docs, name)
    assert not done and lost in notes[0] and "PermissionError" in notes[0] and found == []


def test_a_source_in_another_encoding_leaves_the_check_incomplete(docs):
    (docs / "docs" / "x.md").write_bytes("Caf\u00e9\n".encode("cp1252"))
    done, notes, found = outcome(note(QUOTE), docs, "quoted-block")
    assert not done and "UnicodeDecodeError" in notes[0] and found == []


def test_a_quote_that_a_second_source_holds_and_a_file_that_is_gone(docs, monkeypatch):
    held = "Verbatim from `docs/x.md` and `docs/y.md`:\n\n> No row is lost.\n"
    write(docs, {"docs/y.md": RULES})
    with simulated_errors() as sim:
        shut(monkeypatch, sim, "y.md")
        done, notes, found = outcome(note(held), docs, "quoted-block")
    assert not done and "docs/y.md" in notes[0] and found == []
    done, _notes, found = outcome(note(QUOTE.replace("x.md", "gone.md")), docs, "quoted-block")
    assert done and "no such file" in found[0]


def test_a_typed_path_below_the_home_folder_is_found(docs, tmp_path, monkeypatch):
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(tmp_path / "home"))
    write(tmp_path / "home", {"src/plot.py": "def list_rows():\n    pass\n"})
    files = tree([{"steps": [{"text": "Read `count_rows()` of `plot.py`.", "reads": [{"path": "~/src/plot.py", "for": "The rows"}]}]}])
    assert "count_rows" in one(run(files, docs, "text-symbol"), "WARNING")["message"]
