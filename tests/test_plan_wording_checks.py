"""Tests for scripts/plan_wording_checks.py: the checks on vague, open, unbound and cut wording, and on a sentence that names its result."""

import json
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import plan_checks as pc
import plan_wording_checks as wc
import test_plan_checks
from simulated_error import simulated_errors
from test_plan_checks import one, run, tree, write

root = test_plan_checks.root  # the fixture
TASK = "Sprint-01-Ledger/Session-01-Rows/QZX-S01-01-01-Sonnet-Task1.md"
NAMES = ("vague-bound", "open-option", "loose-mandate", "cut-sentence", "premise-phrase")
BLOCK = "Fix the callers near the parser, either in place or in a helper."


def step(text, **more):
    return tree([{"steps": [{"text": text, **more.pop("step", {})}], **more}])


def note(text):
    return {**tree([{}]), TASK: f"# Task\n\n## Notes for Agent\n\n{text}\n"}


def reported(files, root, name):
    return [row["command"] for row in run(files, root, name, at="lint")]


def test_the_entries_are_in_the_list_with_their_moments():
    assert tuple(row["id"] for row in wc.CHECKS) == NAMES and set(NAMES) < {row["id"] for row in pc.CHECKS}
    for row in wc.CHECKS:
        assert (row["versions"], row["moments"], row["severity"]) == ((2,), ("lint", "build", "review"), "WARNING")


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("moment", ["lint", "build", "review", "dispatch", "close"])
def test_each_entry_reports_its_faulty_sample_and_passes_its_good_one(root, name, moment):
    held = next(row for row in wc.CHECKS if row["id"] == name)
    assert len(run(held["bad"]["tree"], root, name, at=moment)) == (moment in held["moments"])
    assert run(held["good"]["tree"], root, name, at=moment) == []


def test_one_sentence_can_be_vague_and_open(root):
    files = step(f"{BLOCK} Then stop the count.")
    for name, word in (("vague-bound", "'near'"), ("open-option", "'either'")):
        row = one(run(files, root, name), "WARNING", word)
        assert (row["command"], row["field"], row["session"]) == (BLOCK, "task[0].steps[0].text", "S01-01")
        assert BLOCK in files[row["file"]].split("\n")[row["line"] - 1]


def test_a_session_of_version_1_gives_no_hit(root):
    old = {**tree([{}], version=1), TASK: f"# Task\n\n## Notes for Agent\n\n{BLOCK} You must stop. Any failure is old and\n"}
    assert [row for row in run(old, root) if row["check"] in NAMES] == []


# ---- vague-bound

@pytest.mark.parametrize("text", [
    "Fix the callers near the parser.", "Read several files.", "Repeat the run as\nneeded.", "Nearby rows count too.", "Take the recent runs.", "Read enough of the file.",
    "Copy the rows, the keys etc.", "In step 2 read a few files.", "Do not touch the lines near the parser.", "Read S01-02 and various notes."])
def test_a_word_without_a_limit_is_reported(root, text):
    assert reported(step(text), root, "vague-bound") == [" ".join(text.split())]


@pytest.mark.parametrize("text", [
    "Fix the callers within 10 lines near the parser.", "Read several files, at most 4.", "Take the recent runs, the last three.", "Take the most recent run.", "Search for `near` first.",
    "The heading reads \"Several rows\".", "Remove the near-duplicate rows.", "Compute the linear sum of the nearest row.", "Write one file, not several.", "One run is enough.",
    "Read the last {fact:rows} recent rows.", "The count alone is not enough.", "A local review is enough here."])
def test_a_word_with_a_limit_or_as_a_name_is_none(root, text):
    assert reported(step(text), root, "vague-bound") == []


def test_a_reason_and_the_input_of_a_case_are_left_out(root):
    change = {"kind": "repair", "defect": "Several rows are lost.", "cases": [{"given": "several rows", "result": "Three rows."}]}
    assert reported(tree([{"agent_reason": "Several files.", "depends_on": [{"task": "QZX-S01-01-02", "why": "Several rows."}], "changes": [change]}]), root, "vague-bound") == []
    assert reported(tree([{"changes": [{**change, "cases": [{"given": "x", "result": "Several rows."}]}]}]), root, "vague-bound") == ["Several rows."]


def test_the_design_files_are_read_at_lint_only(root):
    (root / "docs" / "design.md").write_text("# Design\n\n## Rows\n\nRead several files.\n", encoding="utf-8")
    for held in ("./docs/design.md", ["docs\\design.md", "docs/design.md", "docs/absent.md", 4]):
        files = with_plan(tree([{}]), design=held)
        row = one(run(files, root, "vague-bound", at="lint"), "WARNING", "'several'")
        assert (row["file"], row["line"], row["field"], row["session"], row["command"]) == ("docs/design.md", 5, "Rows", "", "Read several files.")
        assert run(files, root, "vague-bound", at="build") == []
    assert run(with_plan(tree([{}]), design="none because a repair needs none"), root, "vague-bound", at="lint") == []


def test_a_hit_in_a_design_file_is_not_repaired_by_a_build(root, capsys):
    folder, bodies, design = root / "plans" / "Ledger", root / "bodies", root / "docs" / "design.md"
    bodies.mkdir()
    write(folder, with_plan(tree([{}]), design="docs/design.md"))
    write(root, {"planwise/config.yaml": "project:\n  name: Orchard\n", "docs/design.md": "# Design\n\n## Rows\n\nFix several callers.\n"})

    def after(moment):
        pc.main(["--plan", str(folder), "--bodies-dir", str(bodies), "--at", moment])
        return [json.loads(line)["state"] for line in (bodies / "QZX-outcomes.jsonl").read_text(encoding="utf-8").splitlines() if "vague-bound" in line]
    assert after("lint") == ["open"] == after("build") == after("review")
    assert "vague-bound" in capsys.readouterr().out
    design.write_text("# Design\n\nFix 3 callers.\n", encoding="utf-8")
    assert after("build") == ["open"] and after("lint") == ["open", "fixed"]


def test_vague_bound_ran_when_it_read_each_design_file(root):
    def ran(moment, **more):
        done = {}
        run(with_plan(tree([{}]), **more), root, at=moment, ran=done)
        return "vague-bound" in done
    write(root, {"docs/design.md": "# Design\n", "docs/odd.md": "x"})
    (root / "docs" / "odd.md").write_bytes(b"\xff\xfe\x00")
    assert ran("lint", design="docs/design.md") and ran("build") and ran("build", design="none because a repair needs none")
    assert not ran("build", design="docs/design.md") and not ran("lint", design=["docs/design.md", "docs/odd.md"])


def test_a_design_file_in_the_home_folder_is_read(root, monkeypatch, tmp_path):
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(tmp_path / "home"))
    write(tmp_path / "home", {"notes/design.md": "Fix several callers.\n"})
    row = one(run(with_plan(tree([{}]), design="~/notes/design.md"), root, "vague-bound", at="lint"), "WARNING", "'several'")
    assert row["file"] == "~/notes/design.md"


def test_a_design_file_that_the_system_refuses_leaves_the_check_incomplete(root, monkeypatch):
    write(root, {"docs/design.md": "Fix several callers.\n"})
    real, notes, done = Path.read_bytes, [], {}
    with simulated_errors() as sim:
        def flaky(path):
            if path.name == "design.md":
                raise sim.error(PermissionError("denied"))
            return real(path)
        monkeypatch.setattr(Path, "read_bytes", flaky)
        found = run(with_plan(tree([{}]), design="docs/design.md"), root, at="lint", ran=done, notes=notes)
    assert "vague-bound" not in done and any("vague-bound" in note and "docs/design.md" in note for note in notes)
    assert "design-agree" not in done and any("design-agree" in note and "docs/design.md, a file of `design`, cannot be read" in note for note in notes)
    assert not [row for row in found if "PermissionError" in row["message"]], "each check goes on with the other texts"


def with_plan(files, **more):
    for name, text in files.items():
        if name.endswith("-Fields.json"):
            data = json.loads(text)
            data["plan"].update(more)
            files[name] = json.dumps(data, indent=1)
    return files


def test_a_sentence_and_a_file_are_read_without_a_plan():
    assert wc.vague_words("Read several rows, as needed.") == ["several", "as needed"] and wc.vague_words("") == []
    (record, found), = wc.vague_lines("docs/a.md", "## A\r\n\r\nGo. Read several rows.\r\n\r\n> several\r\n\r\n    ```\r\n")
    assert (record.line, record.text, found) == (3, "Read several rows.", ["several"]) and wc.vague_lines("a.md", "") == []


# ---- open-option

@pytest.mark.parametrize("text", [
    "Fix the callers, either in place or in a helper.", "Fix the callers or rewrite the parser.", "Sort the rows, or drop them.", "Optionally sort the rows.", "Write the rows and optionally sort them.",
    "The limit is TBD.", "Sort the rows if preferred.", "Then write either a list or a table.", "Either rename the file or delete it.", "In each file, either rename the key or delete it.",
    "Either run pytest or skip it.", "Sort the rows, then either keep the key or its value."])
def test_an_open_choice_in_a_step_is_reported(root, text):
    assert reported(step(text), root, "open-option") == [text]


@pytest.mark.parametrize("text", [
    "The row holds either a name or a path.", "Stop if either the count or the size differs.", "Do not add or remove a row.", "Write a function that can add or remove a row.", "Read the name or the path.",
    "Search for `either` or `TBD`.", "Replace each TBD with its value.", "Find the functions that read or write the file.", "Halt when two rows match or differ.", "The optional column stays.", "Add a case for a missing lint or test command.",
    "Refuse a cut or move that loses a row.", "Either test or lint reports it.", "Either check fails or both pass.", "Either way, sort the rows.", "If the file is missing, either create it or stop.",
    "Either file can hold the key."])
def test_an_or_that_leaves_no_choice_is_none(root, text):
    assert reported(step(text), root, "open-option") == []


def test_an_ending_or_an_outcome_that_names_an_option_settles_it(root):
    def ends(text):
        return step(BLOCK, step={"if_fails": text})
    assert reported(ends("Move the fix into a helper."), root, "open-option") == []
    assert reported(ends("Restore the files and report the error."), root, "open-option") == [BLOCK]

    def closes(**outcome):
        return step(BLOCK, criteria=[{"id": "C1", "text": "The callers work.", "checks": [], "outcomes": [outcome]}])
    assert reported(closes(value="in place", then="Go on."), root, "open-option") == []
    assert reported(closes(value="fixed", then="Use the `helper` in the next task."), root, "open-option") == []
    assert reported(closes(value="refuted", then="Go on."), root, "open-option") == [BLOCK]
    assert reported(step("The limit is TBD.", step={"if_fails": "The limit is TBD."}), root, "open-option") == ["The limit is TBD."]


NAMED = "Use either `load_alpha` or `load_beta`."


@pytest.mark.parametrize(("text", "ending"), [
    (NAMED, "Use `load_beta`."), (NAMED, "Take load_alpha and report it."), ("Use either `a.py` or `b.py`.", "Use `b.py`."), ("Optionally run `sort_keys`.", "Leave `sort_keys` out."),
    ("Call `load_alpha` or call `load_beta`.", "Call `load_alpha`."), ("Use either \"Late\" or \"Lost\" as the title.", "Take \"Late\".")])
def test_an_ending_that_names_an_option_in_code_marks_settles_it(root, text, ending):
    assert reported(step(text, step={"if_fails": ending}), root, "open-option") == []


@pytest.mark.parametrize(("text", "ending"), [
    (NAMED, "Load the rows again."), (NAMED, "Stop and report the error."), (NAMED, "Use `load_betas`."), ("Use either `a.py` or `b.py`.", "Use `c.py`."), (NAMED, None)])
def test_an_ending_that_names_no_option_in_code_marks_settles_nothing(root, text, ending):
    assert reported(step(text, step={"if_fails": ending}), root, "open-option") == [text]


def test_the_text_below_a_step_is_read_and_a_note_is_no_step(root):
    files = {**step("Fix the callers."), TASK: f"# Task\n\n## Execution Steps\n\n<!-- from: steps -->\n1. Fix the callers.\n   - **If it fails:** Sort or drop them.\n\n   {BLOCK}\n<!-- /from: steps -->\n"}
    row = one(run(files, root, "open-option"), "WARNING")
    assert (row["file"], row["line"], row["command"]) == (TASK, 9, BLOCK)
    assert reported(note(BLOCK), root, "open-option") == []


# ---- loose-mandate

@pytest.mark.parametrize("text", ["The rows must keep their order.", "Never edit the ledger.", "Read the file and stop if a row is lost.", "Halt.", "Sort the rows, then STOP.",
                                  "The rows must match v2.", "Never edit the s3 bucket.", "The page must have one h1 heading.", "The tasks must stay."])
def test_a_mandate_without_an_id_is_reported(root, text):
    assert reported(step(text), root, "loose-mandate") == [text]


@pytest.mark.parametrize("text", [
    "The rows must keep their order, as G1 says.", "Never edit the ledger before step 2.", "Stop the server.", "Remove the stop words.", "The old name is never used.", "Search for `must`.",
    "The heading reads \"Never edit\".", "End each line with a full stop.", "The rows must match {fact:rows}.", "Never touch a file of S01-02.", "The module never imports the renderer.",
    "Never edit the ledger before STEP 2.", "Gate G2 must pass on v2.", "The rows must match Item D3.", "The rows must stay, says D1.2."])
def test_a_mandate_with_an_id_and_another_use_of_the_word_are_none(root, text):
    assert reported(step(text), root, "loose-mandate") == []


def test_a_text_that_belongs_to_an_item_a_criterion_or_an_ending_is_bound(root):
    text = "The rows must stay."
    bound = {"steps": [{"text": text, "covers": ["G1"], "if_fails": "Stop.", "reads": [{"path": "docs/a.md", "for": "The rows", "if_absent": "Stop."}]}], "criteria": [{"id": "C1", "text": text, "checks": []}]}
    assert reported(with_plan(tree([bound]), items=[{"id": "G1", "statement": text}]), root, "loose-mandate") == []
    named = with_plan(step("The rows must stay, by order-kept."), items=[{"id": "S01-01.order-kept", "statement": "x"}])
    assert reported(named, root, "loose-mandate") == [] and reported(step("The rows must stay, by order-kept."), root, "loose-mandate") != []
    assert reported(note("You must sort the rows."), root, "loose-mandate") == ["You must sort the rows."]


# ---- cut-sentence

def criterion(text):
    return tree([{"criteria": [{"id": "C1", "text": text, "checks": []}]}])


@pytest.mark.parametrize("text", ["Each row has a key", "Each row has a key...", "Each row has a key \u2026 and a state.", "Each row has a key or", "Each row has a key, and.", "Each row has either",
                                  "The page says \"No row is lost\"", "The page says \"No row is lost...\"", "The page says \u201cNo row\u201d", "The pattern is `a.`", "Run `git add .`", "The page says `No row is lost`"])
def test_a_cut_criterion_and_a_cut_note_are_reported(root, text):
    assert reported(criterion(text), root, "cut-sentence") == [text] == reported(note(text), root, "cut-sentence")


@pytest.mark.parametrize("text", ["Each row has a key.", "The file ends in `...`.", "The program prints \"wait...\" once.", "The key is `a`.", "The folder `docs/...` stays. It holds rows (two).", "Read these:",
                                  "The page says \"No row is lost.\"", "The page says \u201cNo row is lost.\u201d", "The page says \u2018Is a row lost?\u2019", "The page says `No row is lost.`",
                                  "The page says 'Done!'", "The page holds one line (\"No row is lost.\")"])
def test_a_whole_criterion_and_a_whole_note_pass(root, text):
    assert reported(criterion(text), root, "cut-sentence") == [] == reported(note(text), root, "cut-sentence")


def test_a_list_item_of_the_notes_and_a_step_may_lack_the_full_stop(root):
    assert reported(note("- the rows\n- the keys\n\n| a | b |"), root, "cut-sentence") == [] == reported(step("Write the rows"), root, "cut-sentence")
    assert reported(note("- the rows and"), root, "cut-sentence") == ["the rows and"]
    assert reported(criterion("The rows stand. They are sorted and"), root, "cut-sentence") == ["They are sorted and"]


# ---- premise-phrase

@pytest.mark.parametrize("text", [
    "You will probably find a lost row.", "Run the tests. Any failure is an old one.", "One test is known to fail.", "Ignore the failing tests.", "The errors are unrelated.", "A red test can be ignored.", "This is a known failure."])
def test_a_phrase_that_names_or_excuses_the_result_is_reported(root, text):
    assert len(reported(step(text), root, "premise-phrase")) == 1 == len(reported(note(text), root, "premise-phrase"))


@pytest.mark.parametrize("text", [
    "Any failure is reported with its test.", "Any failure is a halt.", "No test is known to fail.", "Do not ignore a failure.", "Search for `known to fail`.", "The table lists \"known failures\".",
    "The check fails before the work.", "The three known failures are gone."])
def test_a_sentence_that_looks_like_an_excuse_passes(root, text):
    assert reported(step(text), root, "premise-phrase") == []


# ---- odd input

@pytest.mark.parametrize("task", [
    {"steps": [{"text": BLOCK, "if_fails": 4}], "criteria": [{"outcomes": [{"value": 3}, 4]}]}, {"steps": "either"}, {"steps": [3, {"text": BLOCK}], "criteria": 5}, {"claims": [{"statement": "Never."}]}])
def test_a_wrong_type_and_an_empty_file_end_in_no_crash(root, task):
    for text in ("", "| Never | near |\n- | either or |\n"):
        found = run({**tree([task]), TASK: text}, root, at="lint")
        assert not [row for row in found if "crashed" in row["message"]], found


def test_the_statement_of_a_quote_is_not_judged(root):
    assert [row for row in run(tree([{"claims": [{"kind": "quote", "statement": "Read several files, either way."}]}]), root) if row["check"] in NAMES] == []


def test_the_correct_sample_plan_gives_no_finding(tmp_path):
    from test_typed_surfaces import _build
    built = _build(tmp_path)
    found = [row for row in run(built / "planwise" / "Plans" / "OrchardLedger", built, at="lint") if row["check"] in NAMES]
    assert found == []
