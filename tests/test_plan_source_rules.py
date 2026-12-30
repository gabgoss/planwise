"""Tests for scripts/plan_source_rules.py: the copied words of a source, a changed quote, and the right file of a split document."""

import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import plan_fields as pf
import test_plan_fields as base
from test_plan_fields import _one, _read, _recovery
from test_plan_part_rules import INDEX, LATE, _file

# pytest finds a fixture by its name in the module of the test.
sample = base.sample


# ---- the copied words of a source, and a changed quote

RULES = """# Rules

## Crates

Each row names one crate, except in tests,
and no row is empty.
A crate has a label.

- A label is short,
  unless the crate is old.
  - Old crates keep theirs.
- A label is unique.

| Id | Meaning |
|---|---|
| R1 | A row may hold a blank |

> [!note] Rows
> The rows end
> with a line feed.

## Boxes

A box holds {{two}} crates.
A box is red. A box is red.
"""


def _sourced(sample, part, newline="\n", **more):
    """The first item takes its statement from a part of a file."""
    _file(sample, "docs/rules.md", RULES, newline)
    item = sample.spec["items"][0]
    item.update(source={"path": "docs/rules.md", "part": part}, **more)
    if "statement" not in more:
        item.pop("statement", None)
    return item


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
@pytest.mark.parametrize(("part", "statement"), [
    ('"names one crate"', "Each row names one crate, except in tests, and no row is empty. A crate has a label."),
    ('"tests, and no row"', "Each row names one crate, except in tests, and no row is empty. A crate has a label."),
    ("names one crate", "Each row names one crate, except in tests, and no row is empty. A crate has a label."),
    ('"label is short"', "A label is short, unless the crate is old. - Old crates keep theirs."),
    ('"unless the crate"', "A label is short, unless the crate is old. - Old crates keep theirs."),
    ('"Old crates"', "Old crates keep theirs."), ('"label is unique"', "A label is unique."),
    ('"may hold a blank"', "| R1 | A row may hold a blank |"), ('"rows end with"', "The rows end with a line feed."),
    ('"crates. A box"', "A box holds {{{{two}}}} crates. A box is red. A box is red.")])
def test_the_unit_around_quoted_words_becomes_the_statement(sample, part, statement, newline):
    _sourced(sample, part, newline)
    spec, errors = sample.derived()
    assert errors == [] and spec["items"][0]["statement"] == statement
    assert pf.derive(spec, sample.root, config=sample.config) == [] and spec["items"][0]["statement"] == statement
    assert sample.errors() == []


def test_a_source_of_code_gives_its_comment_or_its_line(sample):
    _file(sample, "src/orchard/index.py", "def index_rows(rows):\n    # Rows keep their order,\n    # unless a key repeats.\n    limit = 40  # crates\n    return sorted(rows)\n")
    item = sample.spec["items"][0]
    del item["statement"]
    for part, statement in (('"keep their order"', "Rows keep their order, unless a key repeats."), ('"limit = 40"', "limit = 40  # crates")):
        item["source"] = {"path": "src/orchard/index.py", "part": part}
        assert sample.derived()[0]["items"][0]["statement"] == statement


def test_a_typed_statement_stays_and_no_statement_comes_from_a_missing_or_double_quote(sample):
    _sourced(sample, '"names one crate"', statement="One crate for each row.")
    assert sample.derived()[0]["items"][0]["statement"] == "One crate for each row." and sample.errors() == []
    for part, said in (('"A box is red"', "stands 2 times"), ('"names two crates"', "does not hold")):
        _sourced(sample, part)
        assert "statement" not in sample.derived()[0]["items"][0]
        _one(sample.errors(), "'part' names", said)


def test_quoted_words_of_a_heading_give_no_statement(sample):
    _sourced(sample, '"Boxes"')
    _one(sample.errors(), "plan.items[0]", "'statement' is missing", "heading")


def test_a_statement_beside_a_heading_stands_in_its_section(sample):
    for statement, part in (("A label is short, unless the crate is old.", "## Crates"), ("and no row is empty.\nA crate", "## Crates"), ("A row may hold a blank", "# Rules"),
                            ("The rows end with a line feed.", "## Crates"), ("A box holds {{{{two}}}} crates.", "## Boxes")):
        _sourced(sample, part, "\r\n", statement=statement)
        assert sample.errors() == [], statement
    _sourced(sample, "## Crates", statement="Each row names one crate, and no row is empty.")
    _one(sample.errors(), "plan.items[0]: 'statement'", "docs/rules.md ## Crates", "line 5", "except in tests")
    _sourced(sample, "## Boxes", statement="A label is unique.")
    _one(sample.errors(), "'statement'", "docs/rules.md ## Boxes")


def test_a_started_task_that_writes_the_source_keeps_the_statement_of_the_last_copy(sample):
    _sourced(sample, '"Notes"')
    sample.spec["items"][0]["source"] = {"path": "docs/index-notes.md", "part": '"Keys are sorted."'}
    sample.hold_parts()
    first, errors = sample.derived()
    assert errors == [] and first["items"][0]["statement"] == "Keys are sorted."
    (sample.root / "docs/index-notes.md").write_text("Keys keep the file order.\n", encoding="utf-8")
    assert sample.derived(last=[{"plan": first}])[0]["items"][0]["statement"] == "Keys are sorted."
    assert "statement" not in sample.derived()[0]["items"][0]


def _quotes(sample, statement, newline="\n", **source):
    _file(sample, "docs/rules.md", RULES, newline)
    sample.index["claims"] = [{"kind": "quote", "statement": statement, "source": {"path": "docs/rules.md", **source}}]
    return sample.errors()


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_a_quote_that_drops_words_of_its_source_is_refused_with_the_first_line_that_differs(sample, newline):
    assert _quotes(sample, "Each row names one crate, except in tests,\nand no row is empty.", newline) == []
    assert _quotes(sample, "Each row names one crate, except in tests, and no row is empty.", newline) == []
    assert _quotes(sample, "\"A crate has a label.\"", newline) == []
    _one(_quotes(sample, "Each row names one crate, and no row is empty.", newline), f"{INDEX}.claims[0]: 'statement'", "line 5 of docs/rules.md",
         "Each row names one crate, except in tests,")


@pytest.mark.parametrize(("statement", "said"), [
    ("A box is red.", "stands 2 times"), ("Each row names one crate, except in tests, or no row is empty.", "line 6"), ("Every label is unique.", "line 12"),
    ("Pears are sweet.", "no line of it"), ("Each row names one crat", "line 5"), ("each row names one crate", "line 5")])
def test_a_quote_that_is_absent_or_double_is_refused(sample, statement, said):
    _one(_quotes(sample, statement), "claims[0]: 'statement'", said)


def test_a_claim_of_another_kind_and_a_quote_without_a_file_are_left_alone(sample):
    sample.index["claims"] = [{"kind": "behavior", "statement": "Rows are sorted.", "source": {"path": "src/orchard/index.py", "part": "index_rows"}}]
    assert sample.errors() == []
    sample.index["claims"] = [{"kind": "quote", "statement": "Rows are sorted.", "source": {"path": "docs/no-notes.md"}}]
    assert not [error for error in sample.errors() if "'statement'" in error]


def test_a_quote_of_a_file_that_an_earlier_task_writes_can_stand_in_what_it_promises(sample):
    sample.index["claims"] = [{"kind": "quote", "statement": "## Row Format", "source": {"path": "docs/parse-notes.md"}}]
    assert sample.errors() == []
    sample.index["claims"][0]["statement"] = "The rows go on."
    _one(sample.errors(), "claims[0]: 'statement'", "QZX-S01-01-01 writes the file and promises")


def test_a_quote_of_a_task_that_has_started_is_not_tested(sample):
    _recovery(sample, "COMPLETE", "IN_PROGRESS")
    assert _quotes(sample, "Pears are sweet.") == []


# ---- the right file of a split document

def _split_guide(sample, line="**Split index:** big-Part-1.md (crates; boxes); big-Part-2.md (the rest)", **texts):
    _file(sample, "docs/big.md", texts.get("index", f"# Big\n\n{line}\n"))
    _file(sample, "docs/big-Part-1.md", texts.get("one", "# Big 1\n\n## Crates\n\nx\n"))
    _file(sample, "docs/big-Part-2.md", texts.get("two", "# Big 2\n\n## Limits\n\ny\n"))


def _split_read(sample, **read):
    """(the path of the read behind `derive`, the errors)."""
    sample.report["steps"][0]["reads"] = [_read("docs/big.md", **read)]
    spec, errors = sample.derived()
    return spec["sprints"][0]["sessions"][1]["tasks"][0]["steps"][0]["reads"][0]["path"], errors


@pytest.mark.parametrize("line", [
    "**Split index:** big-Part-1.md (crates; boxes); big-Part-2.md (the rest)", "**Split index:** `docs/big-Part-1.md`; `docs/big-Part-2.md`.",
    "> **Split index:** [one](big-Part-1.md) (crates (small)); [two](./big-Part-2.md)"])
def test_a_read_of_a_split_index_points_at_the_file_that_holds_the_heading(sample, line):
    _split_guide(sample, line)
    assert _split_read(sample, part="## Limits") == ("docs/big-Part-2.md", [])
    spec, _errors = sample.derived()
    assert pf.derive(spec, sample.root, config=sample.config) == []
    assert spec["sprints"][0]["sessions"][1]["tasks"][0]["steps"][0]["reads"][0]["path"] == "docs/big-Part-2.md"
    assert sample.errors() == []


@pytest.mark.parametrize("read", [{"part": "## Prices"}, {"part": "## Both"}, {}])
def test_a_read_of_a_split_index_with_no_single_match_is_refused_with_the_files(sample, read):
    _split_guide(sample, one="# Big 1\n\n## Both\n", two="# Big 2\n\n## Both\n")
    path, errors = _split_read(sample, **read)
    assert path == "docs/big.md"
    _one(errors, f"{LATE}.steps[0].reads[0]", "docs/big-Part-1.md", "docs/big-Part-2.md")


def test_a_part_that_the_index_itself_holds_stays_there(sample):
    _split_guide(sample, index="# Big\n\n**Split index:** big-Part-1.md; big-Part-2.md\n\n## Limits\n\n## Status\n")
    assert _split_read(sample, part="## Status") == ("docs/big.md", [])
    assert _split_read(sample, part="## Limits") == ("docs/big-Part-2.md", [])


def test_a_part_file_that_is_split_again_is_followed(sample):
    _split_guide(sample, two="# Big 2\n\n**Split index:** big-Part-2a.md; big.md\n\n## Limits\n")
    _file(sample, "docs/big-Part-2a.md", "## Limits\n")
    assert _split_read(sample, part="## Limits") == ("docs/big-Part-2a.md", [])


@pytest.mark.parametrize("index", ["# Big\n\nWrite one line, `**Split index:** a.md`.\n\n## Limits\n", "# Big\n\n```\n**Split index:** a.md\n```\n\n## Limits\n"])
def test_a_text_about_a_split_index_is_none(sample, index):
    _split_guide(sample, index=index)
    assert _split_read(sample) == ("docs/big.md", [])


def test_a_part_file_that_an_earlier_task_extends_or_that_is_missing(sample):
    _split_guide(sample, "**Split index:** big-Part-1.md; big-Part-3.md")
    _one(_split_read(sample, part="## Limits")[1], "docs/big-Part-3.md, which does not exist")
    sample.spec["sprints"][0]["sessions"][0]["tasks"][1]["outputs"].append({"path": "docs/big-Part-1.md", "action": "edit"})
    sample.index["outputs"].append({"path": "docs/big-Part-1.md", "adds_bytes": 200, "size_from": "docs/big.md", "holds": [{"name": "## Limits", "from": "step 1"}]})
    sample.index["changes"][0]["home"] = ["docs/index-notes.md"]
    path, errors = _split_read(sample, part="## Limits")
    assert path == "docs/big-Part-1.md" and not [error for error in errors if "split" in error]


def test_the_step_that_supplies_a_part_names_the_new_path_too(sample):
    _split_guide(sample)
    sample.report["outputs"][0]["holds"][0]["from"] = "step 1: docs/big.md"
    _split_read(sample, part="## Limits")
    assert sample.derived()[0]["sprints"][0]["sessions"][1]["tasks"][0]["outputs"][0]["holds"][0]["from"] == "step 1: docs/big-Part-2.md"
    assert not [error for error in base._lints(sample) if "'from'" in error]


def test_a_split_index_does_not_stop_a_task_that_has_started(sample):
    _split_guide(sample)
    folder = sample.config["_plans_dir"] / "OrchardLedger" / "Sprint-01-LedgerCore" / "Session-02-WriteReport"
    folder.mkdir(parents=True)
    (folder / "QZX-S01-02-Recovery.md").write_text("## Step Completion Status\n\n| Step | Task | Agent | Status | Completed |\n|---|---|---|---|---|\n| 1 | Rows | Sonnet | COMPLETE | - |\n", encoding="utf-8")
    assert _split_read(sample) == ("docs/big.md", [])
