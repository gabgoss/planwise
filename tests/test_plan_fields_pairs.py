"""Tests for scripts/plan_fields_pairs.py: how a plan file splits into pairs and typed text, and its new text."""

import re
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import plan_fields_pairs as fp
import scaffold_plan as sp
from scaffold_render import TEMPLATE_FILES, extract_body, strip_plain_comments
from test_render_rows import (
    ORCHESTRATION,
    PARSE,
    SPRINT_PLAN,
    render_2,
    sample,  # noqa: F401  -- a fixture
)
from test_scaffold_plan import TEMPLATES

TEMPLATE = """# Task: {Name}

**Task ID:** {Id}
**Review:** not reviewed
**Status:** PLANNED
**Agent:** {Agent}
**Blind To:** {tasks}
<!-- from: links -->
**Orchestration:** {file}
<!-- /from: links -->

---

## Goal <!-- REQUIRED -->

{Specific goal}

## Steps <!-- REQUIRED -->

<!-- from: steps -->
{steps}
<!-- /from: steps -->

> [!constraint] One Rule <!-- REQUIRED -->
> Text.

Update `{Abbrev}-S{XX}-Recovery.md` after EACH task.
- [ ] **Write the summary** in `Outputs/{Abbrev}-S{XX}-Summary.md`, for {who reads it}

## Claims <!-- REQUIRED when: claims has any -->

<!-- from: claims -->
<!-- /from: claims -->
"""
SKELETON = """# Task: ParseRows

**Task ID:** T-1
**Review:** not reviewed
**Status:** PLANNED
**Agent:** Opus
<!-- from: links -->
**Orchestration:** [a](a.md)
<!-- /from: links -->

---

## Goal <!-- REQUIRED -->

<!-- FILL: {Specific goal} -->

## Steps <!-- REQUIRED -->

<!-- from: steps -->
1. New step.
2. Kept step.
<!-- /from: steps -->

> [!constraint] One Rule <!-- REQUIRED -->
> Text.

Update `QZX-S01-Recovery.md` after EACH task.
- [ ] **Write the summary** in `Outputs/QZX-S01-Summary.md`, for <!-- FILL: {who reads it} -->
"""
DISK = SKELETON.replace("<!-- FILL: {Specific goal} -->", "A goal.\n\nMore prose.").replace("<!-- FILL: {who reads it} -->", "the team").replace("1. New step.", "1. Old step.")
CURRENT = DISK.replace("Old step", "New step")


def made(old=DISK, skeleton=SKELETON, filled=None, template=TEMPLATE, **more):
    result = fp.new_text(old, skeleton, filled or skeleton, template, **more)
    assert result.faults == []
    return result.text


def faults(old, **more):
    result = fp.new_text(old, SKELETON, SKELETON, TEMPLATE, **more)
    assert result.text is None
    return " | ".join(result.faults)


def test_only_the_pair_changes():
    assert made() == CURRENT
    assert made(CURRENT) == CURRENT


# ---------------------------------------------------------------- the pairs

@pytest.mark.parametrize("prose", [
    "```\n<!-- from: steps -->\n<!-- /from: steps -->\n```", "````markdown\n<!-- from: steps -->\n````", "```markdown\n<!-- from: steps -->\n```",
    "The comment `<!-- from: steps -->` opens it.", "<!-- from: steps --> opens the block.", "    <!-- from: steps -->", "> <!-- from: steps -->",
    "<!-- from: something -->", "<!-- /from: something -->", "- <!-- from: steps -->"])
def test_a_text_that_only_looks_like_a_pair_stays(prose):
    old = DISK.replace("More prose.", prose)
    assert made(old) == old.replace("Old step", "New step")


@pytest.mark.parametrize(("old", "new", "said"), [
    ("<!-- /from: steps -->\n", "", "the pair `steps` opens in line 19 and is not closed"),
    ("<!-- from: steps -->\n", "", "the pair `steps` closes in line 21, and nothing opens it there"),
    ("More prose.", "<!-- from: steps -->\nx\n<!-- /from: steps -->", "the pair `steps` is doubled, in the lines 17, 23"),
    ("1. Old step.", "<!-- from: links -->\n<!-- /from: links -->", "the pair `steps` of line 21 holds a comment of the pair `links`"),
    ("1. Old step.", "<!-- from: steps -->", "the pair `steps` of line 21 holds a comment of the pair `steps`"),
    ("<!-- from: steps -->\n1. Old step.\n2. Kept step.\n<!-- /from: steps -->\n", "", "the pair `steps` is absent"),
    ("More prose.", "```\nnever closed", "the pair `steps`"),
    ("## Steps <!-- REQUIRED -->\n", "", "the heading 'Steps' of the render is absent"),
    ("> [!constraint] One Rule", "> One Rule", "the callout 'One Rule' of the render is absent"),
])
def test_each_broken_shape_is_named(old, new, said):
    text = DISK.replace(old, new, 1)
    assert text != DISK
    found = faults(text)
    assert re.sub(r"line \d+|lines [\d, ]+", "N", said) in re.sub(r"line \d+|lines [\d, ]+", "N", found), found


def test_a_fault_gives_the_line_of_the_file():
    lines = DISK.split("\n")
    at = lines.index("<!-- from: steps -->") + 1
    assert f"opens in line {at} and" in faults(DISK.replace("<!-- /from: steps -->\n", ""))


def test_a_code_block_inside_of_a_pair_says_nothing_about_the_lines_behind_it():
    new = SKELETON.replace("1. New step.", "1. New step.\n```\nan open block\n<!-- from: links -->")
    assert made(skeleton=new) == DISK.replace("1. Old step.", "1. New step.\n```\nan open block\n<!-- from: links -->")
    assert made(made(skeleton=new), skeleton=new) == made(skeleton=new)


def test_a_new_text_that_closes_its_own_pair_is_refused():
    new = SKELETON.replace("1. New step.", "<!-- /from: steps -->")
    result = fp.new_text(DISK, new, new, TEMPLATE)
    assert result.text is None
    assert "the new text is no valid plan file" in result.faults[0]


def test_a_section_body_takes_the_place_of_a_callout_and_a_pair_keeps_its_field():
    filled = SKELETON.replace("> [!constraint] One Rule <!-- REQUIRED -->\n> Text.", "A body.")
    old = DISK.replace("> [!constraint] One Rule <!-- REQUIRED -->\n> Text.", "A body.")
    assert made(old, filled=filled) == old.replace("Old step", "New step")


def test_equal_names_belong_to_the_heading_of_their_session():
    form = "# Sprint\n\n## Details\n\n### Session 01: {Name} ({ID}-S{XX}-01)\n\n<!-- from: tasks -->\n<!-- /from: tasks -->\n"
    part = "### Session {0}: {1} (QZX-S01-{0})\n\n<!-- from: tasks -->\n{2}\n<!-- /from: tasks -->\n"
    new = "# Sprint\n\n## Details\n\n" + part.format("01", "ReadAll", "one") + "\n" + part.format("02", "Write", "two")
    old = "# Sprint\n\n## Details\n\n" + part.format("02", "Write", "x") + "\nProse.\n" + part.format("01", "Read", "y")
    assert made(old, new, template=form) == "# Sprint\n\n## Details\n\n" + part.format("02", "Write", "two") + "\nProse.\n" + part.format("01", "ReadAll", "one")
    in_order = "# Sprint\n\n## Details\n\n" + part.format("01", "Read", "y") + "\nProse.\n" + part.format("02", "Write", "x")
    assert made(in_order, new, template=form) == in_order.replace("Read ", "ReadAll ").replace("y\n", "one\n").replace("x\n", "two\n")
    renamed = new.replace("Write", "WriteAll")
    assert "### Session 02: WriteAll (QZX-S01-02)" in made(in_order, renamed, template=form)
    twice = in_order + part.format("02", "Write", "x")
    assert "below the heading 'S01-02' is doubled" in fp.new_text(twice, new, new, form).faults[0]


# ---------------------------------------------------------------- the lines outside of a pair

def test_the_title_and_the_header_follow_the_render():
    old = DISK.replace("# Task: ParseRows", "\ufeff# Task: Old").replace("**Agent:** Opus", "**Agent:** Haiku (cheap)").replace("**Task ID:** T-1\n", "**Task ID:** T-1\nA line of a person.\n")
    assert made(old) == CURRENT.replace("# Task", "\ufeff# Task").replace("**Task ID:** T-1\n", "**Task ID:** T-1\nA line of a person.\n")


def test_a_header_line_comes_in_behind_its_neighbour_and_a_dropped_one_stays():
    new = SKELETON.replace("**Agent:** Opus\n", "**Agent:** Opus\n**Blind To:** 02\n")
    text = made(skeleton=new)
    assert "**Agent:** Opus\n**Blind To:** 02\n<!-- from: links -->" in text
    result = fp.new_text(text, SKELETON, SKELETON, TEMPLATE)
    assert result.text == text
    assert result.notes == ["the line `**Blind To:**` stays, and the render no longer has it"]


def test_a_name_changes_and_a_changed_sentence_stays():
    old = DISK.replace("QZX-S01-Recovery.md", "ABC-S07-Recovery.md").replace("QZX-S01-Summary.md", "ABC-S07-Summary.md").replace("- [ ] **Write", "- [x] **Write")
    assert made(old) == CURRENT.replace("- [ ] **Write", "- [x] **Write")
    own = DISK.replace("Update `QZX-S01-Recovery.md` after EACH task.", "Update `ABC-S07-Recovery.md` after some tasks.")
    assert made(own) == own.replace("Old step", "New step")


def test_two_lines_that_read_alike_stay_with_a_note():
    old = DISK.replace("More prose.", "Update `ABC-S07-Recovery.md` after EACH task.")
    result = fp.new_text(old, SKELETON, SKELETON, TEMPLATE)
    assert result.text == old.replace("Old step", "New step")
    [note] = result.notes
    assert "nobody can tell" in note


def test_a_dropped_block_stays_with_one_note_and_an_own_heading_with_none():
    old = DISK + "\n## Claims\n\n<!-- from: claims -->\nK1\n<!-- /from: claims -->\n\n## My own heading\n\nText.\n"
    result = fp.new_text(old, SKELETON, SKELETON, TEMPLATE)
    assert result.text == old.replace("Old step", "New step")
    assert result.notes == ["the heading 'Claims' stays, and the render no longer has it"]


def test_a_dropped_pair_without_a_heading_stays_with_a_note():
    old = DISK + "\n<!-- from: claims -->\nK1\n<!-- /from: claims -->\n"
    result = fp.new_text(old, SKELETON, SKELETON, TEMPLATE)
    assert result == (old.replace("Old step", "New step"), [], ["the pair `claims` stays, and the render no longer has it"])


def test_the_reason_of_an_omission_changes():
    line = "<!-- OMITTED: Claims: {0} -->"
    assert made(DISK + line.format("old one"), SKELETON + line.format("new: one")) == CURRENT + line.format("new: one")


# ---------------------------------------------------------------- what a run wrote

def pair(text):
    return SKELETON.replace("1. New step.\n2. Kept step.", text), DISK.replace("1. Old step.\n2. Kept step.", text)


@pytest.mark.parametrize(("new", "old", "wanted"), [
    ("- [ ] C1 (must): New words.\n- [ ] C2: b", "- [x] C1 (must): Old words.\n- [ ] C2: b", "- [x] C1 (must): New words.\n- [ ] C2: b"),
    ("- [ ] C2: b\n- [ ] C1: a", "- [x] C1: a\n- [ ] C2: b", "- [ ] C2: b\n- [x] C1: a"),
    ("- [ ] **Accept A**. New\n  - [ ] Output `x`: 1\n- [ ] **Accept B**. New\n  - [ ] Output `x`: 1",
     "- [ ] **Accept A**. Old\n  - [ ] Output `x`: 0\n- [ ] **Accept B**. Old\n  - [X] Output `x`: 0",
     "- [ ] **Accept A**. New\n  - [ ] Output `x`: 1\n- [ ] **Accept B**. New\n  - [X] Output `x`: 1"),
    ("- [ ] C1: a", "- [x] C10: b", "- [ ] C1: a"),
    ("- [ ] C1: a", "- [x] C10: a", "- [x] C1: a"),
])
def test_a_tick_finds_its_box(new, old, wanted):
    assert made(pair(old)[1], pair(new)[0]) == pair(wanted)[1]


A, B, C = "The parser reads a row.", "The notes state the order.", "The new one."


@pytest.mark.parametrize(("old", "new", "ticked", "told"), [
    ([("x", A), (" ", B)], [C, A, B], [A], []), ([("x", A), (" ", B)], [B], [], ["is gone"]), ([("x", A), ("x", B)], [B, C], [B], ["is gone"]),
    ([("x", A), (" ", B)], ["The parser reads two rows.", B], ["The parser reads two rows."], ["its words changed"]), ([("x", A), (" ", B)], [B, A], [A], []),
    ([("x", A), (" ", A)], [A, A], [A], [])])
def test_a_tick_follows_the_words_of_its_criterion_and_not_its_number(old, new, ticked, told):
    render = pair("\n".join(f"- [ ] **C{k}**: {text}" for k, text in enumerate(new, 1)))[0]
    held = pair("\n".join(f"- [{mark}] **C{k}**: {text}" for k, (mark, text) in enumerate(old, 1)))[1]
    result = fp.new_text(held, render, render, TEMPLATE)
    assert [line.partition("**: ")[2] for line in result.text.split("\n") if line.startswith("- [x] **C")] == ticked
    assert len(result.notes) == len(told) and all(word in note for word, note in zip(told, result.notes, strict=True)), result.notes


def test_a_tick_without_a_box_gives_a_note():
    result = fp.new_text(pair("- [x] C9: gone")[1], pair("- [ ] C1: a")[0], pair("- [ ] C1: a")[0], TEMPLATE)
    assert result.notes == ["the pair `steps`: the ticked box 'C9: gone' is gone, because the render has no such place"]


TABLE = "| ID | Name | Status | Completed |\n|---|---|---|---|\n| 1 | {} | {} | {} |\n| 2 | b | {} | - |"


@pytest.mark.parametrize(("started", "wanted"), [
    (True, ("new", "DONE", "2030-01-02", "STARTED")), (False, ("new", "PENDING", "2030-01-02", "PENDING")),
    (lambda row: row.get("ID") == "2", ("new", "PENDING", "2030-01-02", "STARTED"))])
def test_the_cells_of_a_run_stay(started, wanted):
    new, old = pair(TABLE.format("new", "PENDING", "-", "PENDING"))[0], pair(TABLE.format("old", "DONE", "2030-01-02", "STARTED"))[1]
    assert made(old, new, started=started) == pair(TABLE.format(*wanted))[1]


def test_a_status_line_stays_only_in_a_started_session_and_the_review_always():
    old = DISK.replace("**Status:** PLANNED", "**Status:** COMPLETE (done)").replace("**Review:** not reviewed", "**Review:** clean")
    assert "**Status:** COMPLETE (done)" in made(old, started=True)
    assert "**Status:** PLANNED\n" in made(old)
    assert "**Review:** clean" in made(old)


def test_a_status_line_inside_of_a_pair_follows_the_same_rule():
    new, old = pair("**Status:** PLANNED\nNew")[0], pair("**Status:** COMPLETE\nOld")[1]
    assert made(old, new, started=True) == pair("**Status:** COMPLETE\nNew")[1]
    assert made(old, new) == pair("**Status:** PLANNED\nNew")[1]


def test_the_day_moves_only_with_another_text():
    form, new, old = (text.replace("**Review:** not reviewed", f"**Review:** not reviewed\n**Last Updated:** {day}")
                      for text, day in ((TEMPLATE, "{date}"), (SKELETON, "2031-02-03"), (CURRENT, "2030-01-01")))
    assert made(old, new, template=form) == old
    assert made(old.replace("New step", "Old step"), new, template=form) == old.replace("2030-01-01", "2031-02-03")


def test_a_pair_that_no_field_fills_belongs_to_the_author():
    new, old = pair("| Name | Why |\n|---|---|\n| <!-- FILL: {name} --> | x |")[0], pair("| Name | Why |\n|---|---|\n| Ada | she asked |")[1]
    assert made(old, new) == old
    assert made(old, pair("| Name | Why |\n|---|---|\n| Bob | y |")[0]) == pair("| Name | Why |\n|---|---|\n| Bob | y |")[1]


CLOSE = "| # | Exit Criterion | Mechanical Anchor | Pre-Change | Result |\n|---|---|---|---|---|\n| {} | {} | `{}` (must: T-1 C1, check C1.1) | {} | {} |"


def test_the_cells_of_the_close_stay_with_their_check():
    new, old = pair(CLOSE.format(2, "E1: new", "run a", "invariant: {measured}", "not run"))[0], pair(CLOSE.format(1, "E1: old", "run a", "invariant: 7", "PASS"))[1]
    assert made(old, new) == pair(CLOSE.format(2, "E1: new", "run a", "invariant: 7", "PASS"))[1]
    moved = pair(CLOSE.format(2, "E1: new", "run b", "{measured}", "not run"))[0]
    result = fp.new_text(old, moved, moved, TEMPLATE)
    assert result.text == pair(CLOSE.format(2, "E1: new", "run b", "{measured}", "not run"))[1]
    assert result.notes == ["the pair `steps`: the result '7, PASS' of T-1 C1, check C1.1 is gone, because the text of its check changed, so run the new one"]
    other = pair(CLOSE.format(1, "E2: other", "run a", "{measured}", "not run"))[0]
    assert made(old, other) == pair(CLOSE.format(1, "E2: other", "run a", "{measured}", "not run"))[1]


CLAIM_HEAD = "| Id | Claim | Value | Commit | Date |\n|---|---|---|---|---|\n"
CENSUS_HEAD = "| Name | Artifact | Scaffold Value | Commit | Date |\n|---|---|---|---|---|\n"
OPEN, RUN = ("not run yet",) * 3, ("42", "abc1234", "2030-01-02")


def measured(*rows, head=CLAIM_HEAD):
    """A table as the renderer writes it: (id, words, its three cells, its command) for each row, with the commands in the fence below."""
    code = "`{}`" if head == CENSUS_HEAD else "{}"
    lines = [f"| {code.format(name)} | {words} | {' | '.join(cells)} |" for name, words, cells, _command in rows]
    fence = [line for name, _words, _cells, command in rows if command for line in (f"# id: {name}", command)]
    return head + "\n".join(lines) + ("\n\n```\n" + "\n".join(fence) + "\n```" if fence else "")


def after(old, new):
    disk, skeleton = pair(old)[1], pair(new)[0]
    result = fp.new_text(disk, skeleton, skeleton, TEMPLATE)
    assert result.faults == []
    return result


@pytest.mark.parametrize("head", [CLAIM_HEAD, CENSUS_HEAD], ids=["claims", "census"])
def test_a_changed_command_takes_its_result_back_and_the_row_beside_it_keeps_one(head):
    old = measured(("K1", "Rows", RUN, "wc -l a.md"), ("K2", "Keys", ("7", "abc", "2030-01-03"), "wc -l k.md"), head=head)
    new = measured(("K1", "Rows", OPEN, "wc -l b.md"), ("K2", "Keys", OPEN, "wc -l k.md"), head=head)
    result = after(old, new)
    assert result.text == pair(measured(("K1", "Rows", OPEN, "wc -l b.md"), ("K2", "Keys", ("7", "abc", "2030-01-03"), "wc -l k.md"), head=head))[1]
    name = "K1" if head == CLAIM_HEAD else "`K1`"
    assert result.notes == [f"the pair `steps`: the result '42, abc1234, 2030-01-02' of {name} is gone, because its command changed, so run the new one"]


@pytest.mark.parametrize("command", ["wc  -l   a.md", "wc -l a.md  ", "\twc -l a.md", "wc -l a.md\n"])
def test_other_blanks_make_no_new_command(command):
    new = measured(("K1", "Rows", OPEN, "wc -l a.md"))
    for old in (measured(("K1", "Rows", RUN, command)), measured(("K1", "Rows", RUN, command)).replace("\n", "\r\n")):
        result = after(old, new)
        assert "| K1 | Rows | 42 | abc1234 | 2030-01-02 |" in result.text
        assert result.notes == []


@pytest.mark.parametrize("command", ["wc -l a.md\nwc -l b.md", "wc -la.md", "wc -l a.md\n# with shell: bash"])
def test_another_line_or_another_place_is_a_new_command(command):
    result = after(measured(("K1", "Rows", RUN, "wc -l a.md")), measured(("K1", "Rows", OPEN, command)))
    assert "| K1 | Rows | not run yet | not run yet | not run yet |" in result.text
    assert len(result.notes) == 1


def test_a_row_that_moved_keeps_its_result_under_its_new_id():
    old = measured(("K1", "Rows", RUN, "wc -l a.md"), ("K2", "Keys", ("7", "x", "y"), "wc -l k.md"))
    new = [("K1", "New", OPEN, "wc -l n.md"), ("K2", "Rows", OPEN, "wc -l a.md"), ("K3", "Keys", OPEN, "wc -l k.md")]
    result = after(old, measured(*new))
    assert result.text == pair(measured(new[0], ("K2", "Rows", RUN, "wc -l a.md"), ("K3", "Keys", ("7", "x", "y"), "wc -l k.md")))[1]
    assert result.notes == []
    twice = measured(("K1", "Rows", RUN, "wc -l a.md"), ("K2", "Keys", ("7", "x", "y"), "wc -l a.md"))
    result = after(twice, measured(("K5", "Keys", OPEN, "wc -l a.md"), ("K6", "Rows", OPEN, "wc -l a.md")))
    assert "| K5 | Keys | 7 | x | y |\n| K6 | Rows | 42 |" in result.text


def test_a_result_without_a_command_in_the_file_is_no_result_of_the_new_one():
    result = after(measured(("K1", "Rows", RUN, None)), measured(("K1", "Rows", OPEN, "wc -l a.md")))
    assert "| K1 | Rows | not run yet |" in result.text
    assert len(result.notes) == 1
    empty = after(measured(("K1", "Rows", OPEN, "wc -l b.md")), measured(("K1", "Rows", OPEN, "wc -l a.md")))
    assert empty.notes == []
    typed = after(measured(("K1", "Rows", RUN, "wc -l a.md")), measured(("K1", "Rows", ("50", "def", "2031-01-01"), "wc -l b.md")))
    assert "| K1 | Rows | 50 | def | 2031-01-01 |" in typed.text
    assert typed.notes == []


def test_a_result_beside_a_source_stays_and_takes_the_new_source():
    new, old = ("not run yet; from `b.md` ## Rows", *OPEN[1:]), ("42; from `a.md` ## Rows", *RUN[1:])
    result = after(measured(("K1", "Rows", old, "wc -l a.md")), measured(("K1", "Rows", new, "wc -l a.md")))
    assert "| 42; from `b.md` ## Rows | abc1234 |" in result.text
    result = after(measured(("K1", "Rows", old, "wc -l a.md")), measured(("K1", "Rows", new, "wc -l b.md")))
    assert "| not run yet; from `b.md` ## Rows | not run yet |" in result.text
    assert "the result '42, abc1234, 2030-01-02' of K1 is gone" in result.notes[0]


@pytest.mark.parametrize(("new", "old", "wanted"), [
    ("3", "1 / 2", "1 / 3"), ("3", "1/2", "1/3"), ("3", "2", "3"), ("3", "all", "3"), ("0 / 3", "1 / 2", "0 / 3")])
def test_a_count_of_the_close_takes_the_new_total(new, old, wanted):
    table = "| Sprint | Sessions |\n|---|---|\n| 01 | {} |"
    assert made(pair(table.format(old))[1], pair(table.format(new))[0]) == pair(table.format(wanted))[1]


def test_only_the_pairs_change_on_request():
    old = DISK.replace("# Task: ParseRows", "# Task: Old").replace("QZX-S01-Recovery.md", "ABC-S07-Recovery.md").replace("**Agent:** Opus\n", "")
    assert made(old, only_pairs=True) == old.replace("Old step", "New step")


# ---------------------------------------------------------------- the real templates

def _template(rel):
    return strip_plain_comments(extract_body(Path(TEMPLATES) / TEMPLATE_FILES[sp.file_kind(rel.rpartition("/")[2])]), True)


@pytest.mark.parametrize("mode", ["DIRECT", "DELEGATED"])
def test_each_file_of_the_render_is_its_own_new_text(sample, mode):  # noqa: F811  -- the fixture
    def change(core):
        core["sprints"][0]["sessions"][0]["mode"] = mode

    _spec, files = render_2(sample, change)
    seen = 0
    for rel, text in files.items():
        if not rel.endswith(".md") or rel.endswith("-Signoff.md"):  # `level_files` compares the pairs of a Signoff alone
            continue
        lines, template = text.split("\n"), _template(rel)
        pairs, found = fp.find_pairs(lines, fp._names(lines))
        assert found == []
        assert [pair.name for pair in pairs] == [mark[2] for line in lines if (mark := fp.MARK_RE.fullmatch(line)) and not mark[1]], rel
        result = fp.new_text(text, text, text, template)
        assert result == (text, [], []), rel
        blank = lines[:]
        for one in reversed(pairs):
            if not fp.FILL_RE.search("\n".join(lines[one.start:one.end])):  # no field fills such a pair, so its text belongs to the author
                blank[one.start + 1:one.end] = ["something else"]
        assert fp.new_text("\n".join(blank), text, text, template).text == text, rel
        seen += len(pairs)
    assert seen > 60


@pytest.mark.parametrize("rel", [PARSE, ORCHESTRATION], ids=["claims", "census"])
def test_the_tables_of_the_render_take_a_result_back_with_their_command(sample, rel):  # noqa: F811  -- the fixture
    claim = sample.task["claims"][0]
    claim["on_drift"] = "halt because the count moves"
    sample.task["claims"].append({"kind": "figure", "statement": "The guide has rows.", "command": "wc -l docs/index-notes.md", "counted": "lines", "on_drift": "substitute"})
    files = render_2(sample)[1]
    old = files[rel].replace("| not run yet |", "| 42 |")
    assert old.count("| 42 |") >= 2
    same = fp.new_text(old, files[rel], files[rel], _template(rel))
    assert (same.text, same.notes) == (old, [])
    claim["command"] = "grep -rlc orchard src"
    new = render_2(sample)[1][rel]
    result = fp.new_text(old, new, new, _template(rel))
    rows = [line for line in result.text.split("\n") if re.match(r"\| `?(?:S01-01-01 )?K[12]`? \|", line)]
    assert ["42" in row for row in rows] == [False, True]
    assert ["not run yet" in row for row in rows] == [True, "not run yet" in next(line for line in old.split("\n") if line.startswith(rows[1][:20]))]
    assert len(result.notes) == 1
    assert "K1" in result.notes[0]


def test_each_generated_value_outside_of_a_pair_has_its_line(sample):  # noqa: F811  -- the fixture
    """A second plan with other names: the text of the first one becomes the text of the second, less the FILL markers."""
    _spec, first = render_2(sample)
    sample.spec["sprints"][0]["sessions"][0].update(name="ScanPath", objective="Scan it")
    sample.spec["sprints"][0]["name"] = "LedgerBase"
    _spec, second = render_2(sample)
    for rel in (PARSE, ORCHESTRATION, SPRINT_PLAN):
        other = next(name for name in second if name.rpartition("/")[2] == rel.rpartition("/")[2])
        result = fp.new_text(first[rel], second[other], second[other], _template(rel))
        assert (result.faults, result.text) == ([], second[other]), rel
