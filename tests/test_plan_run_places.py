"""Tests for scripts/plan_run_places.py: which places of a plan file a run or a person filled, and that `scaffold_plan.py fields` keeps, refuses or names each of them."""

import itertools
import json
import re
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import plan_fields_command as fc
import plan_fields_pairs as fp
import plan_fields_write as fw
import plan_run_places as rp
import scaffold_plan as sp
import token_saver_writeback as tsw
from test_plan_fields_command import RECOVERY, between
from test_plan_fields_levels import (
    REPORT_RECOVERY,
    built,  # noqa: F401  -- a fixture
    plan,  # noqa: F401  -- a fixture
    prepared,
)
from test_plan_fields_pairs import CLOSE, DISK, SKELETON, TEMPLATE, pair
from test_render_rows import INDEX, ORCHESTRATION, PARSE, REPORT, SPRINT_PLAN
from test_typed_build import MASTER, SIGNOFF

WAITS, BLOCKED = "\u23f3 NOT STARTED", "\u26d4 BLOCKED - waits for the \u201cguide\u201d"
FIRST, SECOND = "| Session-01-ReadPath |", "| Session-02-WriteReport |"
TRACKING = ("| Sprint | Session | Status | Summary File | Completed |\n|---|---|---|---|---|\n"
            "| Sprint-01 | Session-01-Read | {} |\n| Sprint-01 | Session-02-Write | {} |")
START, DONE = f"{WAITS} | - | -", "\u2705 COMPLETE | `Outputs/s.md` | 2030-02-01"
BUILT = {"S01", "S01-01", "S01-02", "S01-01-01", "S01-01-02"}
IDS = rp.Ids(BUILT, BUILT)


def run(old, new, *last, older=(), started=False, ids=IDS, template=TEMPLATE):
    """`new_text` as the command calls it. `last` holds the texts of the last build, which is the new one when it has none."""
    return fp.new_text(old, new, new, template, started=started, former=rp.Former([*last] or [new], [*older]), ids=ids)


def rows(old, new, *last, **more):
    """`run` for the text of the pair `steps`."""
    return run(pair(old)[1], pair(new)[0], *(pair(text)[0] for text in last or (new,)), **more)


def body(result):
    assert result.faults == [], result.faults
    return between(result.text, "steps").rstrip("\n")


def refused(result, *words):
    assert result.text is None, result.text
    assert all(word in " | ".join(result.faults) for word in words), result.faults


# ---------------------------------------------------------------- a header line, the title and the lines in front of it

def test_an_edited_header_line_stays_and_its_note_names_it():
    old = DISK.replace("**Agent:** Opus", "**Agent:** Haiku (cheap)")
    result = run(old, SKELETON)
    assert "\n**Agent:** Haiku (cheap)\n" in result.text
    [note] = result.notes
    assert note.startswith("the line `**Agent:**` stays: '**Agent:** Haiku (cheap)'. No recorded value of its field gives that")
    assert note.endswith("the field of today gives '**Agent:** Opus'. Give both places one value")


def test_a_header_line_of_the_last_build_follows_its_field():
    new = SKELETON.replace("**Agent:** Opus", "**Agent:** Sonnet")
    for more in ({}, {"older": [SKELETON]}):
        last = [new] if more else [SKELETON]
        result = run(DISK, new, *last, **more)
        assert "\n**Agent:** Sonnet\n" in result.text
        assert result.notes == []


def test_an_edited_line_with_a_changed_field_is_refused_with_both_values():
    old, new = DISK.replace("**Agent:** Opus", "**Agent:** Haiku"), SKELETON.replace("**Agent:** Opus", "**Agent:** Sonnet")
    refused(run(old, new, SKELETON), "the line `**Agent:**`", "Haiku", "Sonnet")
    assert "**Agent:** Sonnet" in run(new, new, SKELETON).text  # the person typed the new value in both places


def test_a_line_without_a_last_build_follows_the_field_and_its_old_words_are_told():
    result = fp.new_text(DISK.replace("**Agent:** Opus", "**Agent:** Haiku"), SKELETON, SKELETON, TEMPLATE, former=rp.Former([], []), ids=IDS)
    assert "**Agent:** Opus" in result.text
    [note] = result.notes
    assert "**Agent:** Haiku" in note


def test_a_header_line_that_somebody_took_out_stays_out():
    result = run(DISK.replace("**Agent:** Opus\n", ""), SKELETON)
    assert "**Agent:**" not in result.text
    assert "`**Agent:**` stays: nothing" in result.notes[0]
    blind = SKELETON.replace("**Agent:** Opus\n", "**Agent:** Opus\n**Blind To:** 02\n")
    assert "**Agent:** Opus\n**Blind To:** 02\n" in run(DISK, blind, SKELETON).text


def test_a_moved_figure_is_no_edit():
    line = "**Agent:** Opus\n**Estimated Tokens:** ~{}K"
    old, new = (text.replace("**Agent:** Opus", line.format(size)) for text, size in ((DISK, "12.0"), (SKELETON, "4.5")))
    assert run(old, new).notes == []
    assert run(old.replace("12.0K", "12.0K, at most two windows"), new).notes != []


@pytest.mark.parametrize("above", ["# DO NOT RUN before May 5\n\n", "# DO NOT RUN before May 5\n**Agent:** nobody\n\n", "**Agent:** nobody\n\n", "```\n# a comment\n```\n"])
def test_a_line_in_front_of_the_title_stays(above):
    new = SKELETON.replace("# Task: ParseRows", "# Task: ReadRows").replace("**Agent:** Opus", "**Agent:** Sonnet")
    result = run(above + DISK, new, SKELETON)
    assert result.text.startswith(f"{above}# Task: ReadRows\n")
    assert "\n**Agent:** Sonnet\n" in result.text


def test_two_lines_that_can_each_be_the_title_are_refused():
    refused(run("# Task: One\n# Task: Two\n" + DISK.partition("\n")[2], SKELETON), "nobody can tell which one it is")


def test_an_own_line_with_the_label_of_a_generated_one_stays():
    old = DISK.replace("**Task ID:** T-1", "**Agent:** ask Ada first\n**Task ID:** T-1")
    result = run(old, SKELETON.replace("**Agent:** Opus", "**Agent:** Sonnet"), SKELETON)
    assert "**Agent:** ask Ada first\n**Task ID:** T-1\n" in result.text
    assert "\n**Agent:** Sonnet\n" in result.text


def test_a_status_with_its_reason_stays_before_the_session_starts():
    result = run(DISK.replace("**Status:** PLANNED", "**Status:** COMPLETE (superseded by the guide)"), SKELETON)
    assert "\n**Status:** COMPLETE (superseded by the guide)\n" in result.text
    assert "superseded by the guide" in result.notes[0]
    assert run(DISK, SKELETON).notes == []


# ---------------------------------------------------------------- the rows of a tracking table

@pytest.mark.parametrize("change", [
    lambda text: text.replace("| Session |", "| Session | Owner |").replace("|---|---|---|---|---|", "|---|---|---|---|---|---|").replace("-Read |", "-Read | Ada |").replace("-Write |", "-Write | - |"),
    lambda text: text.replace("| Session |", "| Session | Owner |").replace("|---|---|---|---|---|", "|---|---|---|---|---|---|").replace("-Write |", "-Write | Ada |"),
    lambda text: text.replace("| Session-01-Read |", "| [Session-01-Read](Sprint-01/Session-01-Read/o.md) |"), lambda text: text.replace("Session-01-Read", "Session-01-OldName"),
    lambda text: text.replace("| Sprint-01 | Session-01-Read |", "| 1 | 1 |"), lambda text: text.replace("| Session |", "| **Session** |"),
    lambda text: text.replace("| Completed |", "|").replace("|---|---|---|---|---|", "|---|---|---|---|").replace(" | 2030-02-01 |", " |").replace("- | - |", "- |")])
def test_a_filled_row_is_found_by_its_numbers(change):
    old = change(TRACKING.format(DONE, START))
    result = rows(old, TRACKING.format(START, START), started=True)
    wanted = DONE if "| Completed |" in old else DONE.replace("2030-02-01", "-")
    assert body(result) == TRACKING.format(wanted, START)
    assert len(result.notes) == ("Owner" in old)
    assert "Ada" in "".join(result.notes) or "Owner" not in old


def test_a_filled_row_without_a_partner_is_refused_and_a_plain_one_goes():
    new = TRACKING.format(START, START)
    for row, words in ((f"| Sprint-01 | Session-02-Write | {DONE} |", "S01-02"), ("| Sprint-01 | Session-02-Write | x | y | z | more | cells |", "another number of cells"),
                       ("| Sprint-01 | Session-02-Write | \u2705 COMPLETE |", "another number of cells")):
        refused(rows(f"{TRACKING.format(START, START)}\n{row}", new), words)
    assert body(rows(f"{new}\n| Sprint-01 | Session-02-Write | {START} |", new)) == new
    other = TRACKING.format(DONE, START).replace("| Session |", "| Part |")
    refused(rows(other, new), "COMPLETE")


def test_the_row_of_a_session_that_left_goes_with_a_note():
    new = TRACKING.format(DONE, START).rpartition("\n")[0]
    result = rows(TRACKING.format(DONE, BLOCKED + " | - | -"), new, ids=rp.Ids(BUILT - {"S01-02"}, BUILT))
    assert body(result) == new
    assert BLOCKED in result.notes[-1] and "its task or session left the fields" in result.notes[-1]


NEEDS = "| Dependency | Required For | Status |\n|---|---|---|\n| {} |"


def test_the_status_of_a_dependency_follows_its_field_until_somebody_edits_it():
    first, second = (NEEDS.format(f"the guide | S01-01 | {text}") for text in ("COMPLETE since March", "COMPLETE since April"))
    assert body(rows(first, second, first)) == second
    edited = NEEDS.format("the guide | S01-01 | \u2705 COMPLETE")
    result = rows(edited, first)
    assert body(result) == edited
    assert "the cell `Status` of the guide stays" in result.notes[0]
    refused(rows(edited, second, first), "since April", "COMPLETE'")


def test_two_dependencies_with_one_first_cell_each_keep_their_status():
    new = NEEDS.format("the guide | S01-01 | wait |\n| the guide | S01-02 | wait")
    old = NEEDS.format("the guide | S01-01 | wait |\n| the guide | S01-02 | \u2705 COMPLETE")
    assert body(rows(old, new)) == old
    one = old.replace("S01-02", "all")
    assert body(rows(one, new)) == old  # one row is left on each side
    refused(rows(one.replace("S01-01", "some"), new), "the guide")


@pytest.mark.parametrize(("old", "new", "wanted"), [
    ("1 / 2 (one deferred)", "3", "1 / 3 (one deferred)"), ("1 of 2", "3", "1 of 3"), ("1 / 2", "3", "1 / 3"), ("2", "3", "3"), ("1 / 2x", "3", "3")])
def test_a_done_count_keeps_its_words(old, new, wanted):
    table = "| Sprint | Sessions |\n|---|---|\n| 01 | {} |"
    result = rows(table.format(old), table.format(new), table.format("2"))
    assert body(result) == table.format(wanted)
    assert bool(result.notes) == (old == "1 / 2x")


# ---------------------------------------------------------------- the results of a Signoff

ANCHORS = ("| # | Exit Criterion | Mechanical Anchor | Folder | Expect | Phase | Pre-Change | Branches | Result |\n" + "|---" * 9 + "|\n"
           "| 1 | E1: words | `run {}` (must: QZX-S01-01-01 C1, check C1.1) | `{}` | {} | {} | {} | 1/1 | {} |")
OPEN = ("a", ".", "exit 0", "task", "invariant: {measured}", "not run")


def anchors(**cells):
    names = ("run", "folder", "expect", "phase", "before", "result")
    return ANCHORS.format(*(cells.get(name, value) for name, value in zip(names, OPEN, strict=True)))


@pytest.mark.parametrize(("change", "keeps"), [({"expect": "exit 1"}, "7"), ({"folder": "src"}, None), ({"run": "b"}, None)])
def test_a_result_goes_back_when_what_it_proved_changes(change, keeps):
    result = rows(anchors(before="invariant: 7", result="PASS"), anchors(**change), anchors())
    assert body(result) == anchors(**change, before=f"invariant: {keeps or '{measured}'}")
    [note] = result.notes
    assert "PASS" in note and "check C1.1 is gone" in note


def test_a_result_stays_with_new_words_of_its_criterion():
    old = anchors(before="invariant: 7", result="PASS")
    assert body(rows(old, anchors().replace("E1: words", "E1: other"))) == old.replace("E1: words", "E1: other")


def test_the_form_of_the_open_cell_follows_the_field():
    plain = anchors(before="{measured}")
    assert body(rows(plain, anchors(), plain)) == anchors()
    assert body(rows(anchors(), plain, anchors())) == plain
    assert body(rows(anchors(before="7"), anchors(), plain)) == anchors(before="invariant: 7")
    assert body(rows(anchors(before="invariant: 7"), plain, anchors())) == anchors(before="7")


def test_the_phase_that_the_closer_wrote_stays():
    old = anchors(phase="closeout (post-verdict)", result="PASS")
    result = rows(old, anchors())
    assert body(result) == old
    assert "the cell `Phase`" in result.notes[0]


def test_a_result_of_a_check_that_left_is_refused():
    new = pair(CLOSE.format(1, "E1: a", "run a", "{measured}", "not run"))[0]
    old = pair(CLOSE.format(1, "E1: a", "run a", "{measured}", "PASS").replace("C1.1", "C1.2").replace("run a", "run b"))[1]
    refused(run(old, new, ids={"S01"}), "PASS")


# ---------------------------------------------------------------- the boxes

ACCEPT = "- [{}] **Accept QZX-S01-01-0{}**. Do these steps:\n  - [{}] Output `x`: Measure it"


def test_a_tick_never_moves_to_another_task():
    old, new = ACCEPT.format(" ", 1, " ") + "\n" + ACCEPT.format("x", 2, "x"), ACCEPT.format(" ", 1, " ")
    result = rows(old, new, old, ids=rp.Ids(BUILT - {"S01-01-02"}, BUILT))
    assert body(result) == new
    assert len(result.notes) == 2
    assert all("S01-01-02" in note or "Output" in note for note in result.notes)
    assert body(rows(old, old.replace("x]", " ]").replace("[ ] Output `x`: Measure", "[ ] Output `x`: Weigh"))).count("[x]") == 2


def test_a_ticked_box_that_no_field_gives_is_refused():
    refused(rows("- [x] C1: a\n- [ ] C2: b", "- [ ] C1: b"), "the ticked box 'C1: a'", "Take its mark out")
    assert body(rows("- [ ] C1: a\n- [ ] C2: b", "- [ ] C1: b")) == "- [ ] C1: b"  # what the sentence says
    assert body(rows("- [ ] C1: a\n- [x] C2: b", "- [ ] C1: b")) == "- [x] C1: b"


MARKS = ["\u2713", "~", "X", "-", "\u2714\ufe0f", " x", "x ", " x ", "xx", "OK", "done", "1", "12", "?", "x, by Ada", "[x]", "2030-02-01", "\U0001f44d", "n/a", "\u00e4", "*", "|"]


@pytest.mark.parametrize("gap", [" ", "  ", ""])
def test_any_mark_of_a_box_stays(gap):
    """Whatever stands between the brackets and is not blank."""
    assert len(MARKS) >= 15
    for mark in MARKS:
        assert body(rows(f"- [{mark}]{gap}C1: a", "- [ ] C1: a")) == f"- [{mark}] C1: a", mark
        assert mark == "1" or mark == "12" or body(rows(f"- [{mark}] C1: a", "- [ ] C1: b")) == f"- [{mark}] C1: b", mark
    for mark in ("", " ", "  "):
        assert body(rows(f"- [{mark}]{gap}C1: a", "- [ ] C1: a")) == "- [ ] C1: a"


@pytest.mark.parametrize("item", ["* [x] C1: a", "  - [x] C1: a", "1. [x] C1: a", "-  [x] C1: a", "- [x](done) C1: a"])
def test_another_form_of_the_item_hides_no_mark(item):
    assert body(rows(item, "- [ ] C1: a")) == "- [x] C1: a"


def test_a_link_in_a_list_is_no_box():
    assert body(rows("- [abc](x.md) words", "- [ ] C1: b")) == "- [ ] C1: b"
    assert body(rows("- [abc](x.md) words", "- [ ] C2: words")) == "- [ ] C2: words"
    assert body(rows("- [the guide](x.md)", "- [ ] C1: read [the guide](x.md)")) == "- [ ] C1: read [the guide](x.md)"


# ---------------------------------------------------------------- the Recovery file

RECOVERED = """# Recovery

**Session Status:** NOT_STARTED

| Step | Task | Agent | Status | Completed |
|---|---|---|---|---|
| 1 | Parse | Opus | PENDING | - |

## Key Findings

- `QZX_S01_BASE` = (the repository of this plan; pending)
- BASE `fact:a=b` = (check C1.1; pending)
- CENSUS `rows` = (scaffold 12; pending)
- RELOAD `a.md` = (restart; pending)

| Gate | Status | Date Asked | Answer | Approved Caps |
|---|---|---|---|---|
| G1 | OPEN | {run:gate_opened_date} | {run:gate_answer_summary} | - |

| Repository | Session commit | Push state |
|---|---|---|
| the repository of this plan | - | not pushed |

| Date | Step | Status | Notes |
|---|---|---|---|
| 2030-01-15 | - | CREATED | Recovery file initialized |
"""


def recovery(tmp_path, text, *last, new, older=(), strict=True):
    """(the new text of a Recovery file, the faults, the notes), by the way of the command. `last` holds the texts of the last build."""
    path = tmp_path / RECOVERY
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))

    def known(one):
        return re.sub(r"(Last Updated:\*\* |placement grant )\d{4}-\d{2}-\d{2}", rf"\g<1>{rp.DAY_SLOT}", one)

    def former(_rel):
        return rp.Former([*map(known, last)], [*map(known, older)])
    former.ids, former.cut, former.now, former.carried = BUILT, lambda: False, lambda _rel: known(new), {}
    files, faults, notes = fc.new_files({RECOVERY: new}, {RECOVERY: new}, "S01-01", tmp_path, sp.DEFAULT_TEMPLATES, former=former if strict else None, ids=BUILT)
    return files[RECOVERY][1].decode("utf-8") if RECOVERY in files else None if faults else text, faults, notes


@pytest.fixture(scope="module")
def recovered(built):  # noqa: F811
    """The Recovery file of the sample as a build writes it, with a census, a handover and a gate."""
    text = next(built.rglob("QZX-S01-01-Recovery.md")).read_text(encoding="utf-8")
    gates = ("## User-Action Gate <!-- REQUIRED when: gates has any -->\n\n<!-- from: gates -->\n| Gate | Status | Date Asked | Answer | Approved Caps |\n|---|---|---|---|---|\n"
             "| G1 | OPEN | {run:gate_opened_date} | {run:gate_answer_summary} | - |\n<!-- /from: gates -->\n\n---\n\n")
    for name, lines in (("census", "- CENSUS `rows` = (scaffold 12; pending)\n- RELOAD `a.md` = (restart; pending)\n"), ("consumes", "- CONSUMES `limit` = (QZX-S01-01-02; pending)\n")):
        assert f"<!-- from: {name} -->\n<!-- /" in text
        text = text.replace(f"<!-- from: {name} -->\n", f"<!-- from: {name} -->\n{lines}")
    return text.replace("## Task List Map", f"{gates}## Task List Map", 1)


def other_fields(text):
    """The render behind a changed field in each pair that holds one."""
    for old, new in (("| 1 | ParseRows | Sonnet |", "| 1 | ReadRows | Opus |"), ("scaffold 12", "scaffold 13"), ("| G1 | OPEN |", "| G2 | OPEN |"), ("(QZX-S01-01-02; pending)", "(QZX-S01-01-01; pending)")):
        assert text.count(old) == 1
        text = text.replace(old, new)
    return text


def changes(line):
    """A line of a file as somebody can change it: a word more, a line more, another cell, a filled slot."""
    yield from (f"{line} Ada", f"Ada {line}", f"{line}\nAda was here", f"Ada was here\n{line}")
    cells = line.split("|")
    for k in range(1, len(cells) - 1) if line.startswith("|") else ():
        yield "|".join([*cells[:k], " Ada ", *cells[k + 1:]])
    if "pending)" in line:
        yield re.sub(r"= \(.*\)", "= 1234567 by Ada", line)
        yield re.sub(r"`\w+_BASE`", "`QZX_SERIES_BASE`", line).replace("= (", "= 1234567 by Ada (")


def test_no_change_of_a_recovery_file_is_lost(tmp_path, recovered):
    """Each line of the file changes once in each way, then the fields change. The change stays, or the call refuses."""
    lines, new, seen, stopped = recovered.split("\n"), other_fields(recovered), 0, 0
    pairs = [(pair.start, pair.end) for pair in fp.find_pairs(lines, fp._names(lines))[0]]
    assert len(pairs) >= 7
    for k, line in enumerate(lines):
        for change in [*changes(line)][:None if any(start <= k <= end for start, end in pairs) else 1 + k % 2]:
            old = "\n".join([*lines[:k], change, *lines[k + 1:]])
            text, faults, notes = recovery(tmp_path, old, recovered, new=new)
            seen += 1
            if faults:
                stopped += 1
                continue
            assert text.count("Ada") == change.count("Ada"), change
            assert all(row in text.split("\n") for row in change.split("\n") if "Ada" in row), change
            at = k + change.split("\n").index(next(row for row in change.split("\n") if "Ada" in row))
            inside = any(start < at < end + change.count("\n") for start, end in pairs)
            assert any("stays as it is: " in note and "counts as started" in note for note in notes) == inside, change
    assert seen > 250 and stopped < seen / 5, (seen, stopped)


def test_a_recovery_file_of_nobody_follows_its_fields(tmp_path, recovered):
    new = other_fields(recovered)
    day = recovered.replace("**Last Updated:** ", "**Last Updated:** 2029-01-01 ", 1)
    for old, last, older in ((recovered, [recovered], []), (recovered, ["x"], [recovered]), (re.sub(r"(Last Updated:\*\* )\S+ \S+", r"\g<1>2029-01-01", day), [recovered], []),
                             (recovered.replace("\n", "\r\n"), [recovered], [])):
        text, faults, notes = recovery(tmp_path, old, *last, new=new, older=older)
        assert (faults, notes) == ([], [])
        assert other_fields(recovered).partition("## Step")[2] == text.replace("\r\n", "\n").partition("## Step")[2]


def test_a_pair_that_somebody_wrote_in_stays_beside_the_others(tmp_path, recovered):
    """A name of a slot that no pattern knows, and a prose line outside of the pairs."""
    new = other_fields(recovered)
    for name in ("QZX_SERIES_BASE", "SESSION_BASE", "BASE_OF_ADA", "x"):
        old = re.sub(r"- `\w+_BASE` = \(.*\)", f"- `{name}` = 1f56249", recovered)
        text, faults, notes = recovery(tmp_path, old, recovered, new=new)
        assert faults == []
        assert between(text, "base") == between(old, "base") and between(text, "steps") == between(new, "steps")
        [note] = notes
        assert f"the pair `base` stays as it is: '- `{name}` = 1f56249'" in note and "take the other text out" in note
        assert recovery(tmp_path, old.replace(between(old, "base"), between(recovered, "base")), recovered, new=new)[0::2] == (new, [])  # what the note says
    for line in ("- DATABASE_URL = postgres", "**Next:** wait for Ada"):
        text, faults, notes = recovery(tmp_path, recovered.replace("## Key Findings", f"{line}\n\n## Key Findings", 1), recovered, new=new)
        assert (faults, notes) == ([], []) and line in text
        assert between(text, "steps") == between(new, "steps")


def test_without_a_last_build_each_pair_that_differs_stays(tmp_path, recovered):
    new = other_fields(recovered)
    text, _faults, [note] = recovery(tmp_path, recovered, new=new)
    assert between(text, "steps") == between(recovered, "steps")
    assert "the pair `steps` stays as it is" in note and "the pair `census`" in note and "`links`" not in note
    assert recovery(tmp_path, recovered, new=new, strict=False)[0] == new  # the checks compare the whole file with the render


@pytest.mark.parametrize(("old", "new"), [
    ("PENDING |", "COMPLETE |"), ("PENDING | - |", "PENDING | 2030-01-16 |"), ("| OPEN |", "| RATIFIED |"), ("summary} | - |", "summary} | 5 USD |"), ("{run:gate_answer_summary}", "yes"),
    ("BASE` = (", "BASE` = 1234567 ("), ("(the repository of this plan; pending)", "1234567"), ("(scaffold 12; pending)", "14 (scaffold 12)"), ("plan | - | not", "plan | 1234567 | not"),
    ("| 1 | Parse", "| 1 |  Parse the"), ("- RELOAD `a.md` = (restart; pending)\n", "")])
def test_a_filled_place_is_what_no_build_wrote(old, new):
    def split(one):
        return one.split("\n")
    text = RECOVERED.replace(old, new, 1)
    assert text != RECOVERED
    for one in (text, text.replace("\n", "\r\n")):
        [(part, line)] = rp.unwritten(one, [RECOVERED], split).items()
        assert part == rp.REST and (new.strip() in line or not new)
        assert rp.unwritten(one, [RECOVERED, text], split) == {}
    assert rp.unwritten(text, [], split) == {rp.REST: ""}


def test_a_session_counts_as_started_by_a_pair_and_by_its_status_alone(tmp_path, recovered):
    def filled(text):
        return fc.is_filled("x", text, {"x": recovered}, None, ())
    assert not filled(recovered) and not filled(recovered + "\nA note of Ada\n")
    assert filled(recovered.replace("| PENDING |", "| COMPLETE |", 1))
    assert not fc.is_started(recovered.replace("| PENDING |", "| COMPLETE |", 1))  # only the status line says it here
    path = tmp_path / RECOVERY
    path.parent.mkdir(parents=True)
    path.write_text(recovered, encoding="utf-8")
    row = {"ID": "QZX-S01-01", "Status": "x"}
    assert [fc.status_rule([RECOVERY], tmp_path, lambda _rel, _text, said=said: said)(row) for said in (True, False)] == [True, False]


# ---------------------------------------------------------------- the older fields

def older_plan():
    spec = {"token_saver": "on", "resolves": "A", "facts": [], "sprints": [{"number": 1, "name": "New", "sessions": [{"number": n, "name": f"N{n}", "tasks": []} for n in (1, 2)]}]}
    copies = [{"plan": {"token_saver": value, "resolves": "A"}, "sprint": {"number": 1, "name": name}, "session": {"number": n, "name": f"O{n}", "tasks": []}}
              for n, value, name in ((1, "on", "New"), (2, "off", "Old"))]
    return spec, copies


def test_the_last_fields_come_from_the_copies():
    spec, copies = older_plan()
    last = rp.former_fields(spec, copies)
    assert [(one["token_saver"], one["sprints"][0]["name"], [row["name"] for row in one["sprints"][0]["sessions"]]) for one in last] == [("on", "New", ["O1", "O2"]), ("off", "Old", ["O1", "O2"])]
    assert rp.former_fields(spec, []) == []
    assert spec["token_saver"] == "on"


def shown(calls, checked=()):
    """A render of two fields into one line and of one into another, which counts its calls and refuses a slot in a field of `checked`."""
    def render(one):
        calls.append(1)
        if any(rp.SLOT_RE.search(str(one.get(key))) for key in checked):
            raise ValueError("no such value")
        return {"x": f"{one.get('token_saver', 'inherit')} / {one['sprints'][0]['name']}|{one.get('resolves', 'none')}"}
    return render


@pytest.mark.parametrize("length", [4, 300])
def test_each_recorded_value_is_known_at_the_cost_of_a_few_renders(length):
    """A text can hold two fields whose values are of different ages, and the record can be long."""
    spec, copies = older_plan()
    changes = [{"field": "plan.token_saver", "old": f"t{k}", "new": f"t{k + 1}"} for k in range(length)]
    changes += [{"field": "S01.name", "old": f"n{k}", "new": f"n{k + 1}"} for k in range(length)]
    changes += [{"field": "plan.resolves", "old": None, "new": "A"}, {"field": "S01.gone[3].x", "old": 1, "new": 2}, {"field": "plan.items[E1].statement", "old": "a", "new": "b"}, 7]
    calls = []
    texts = [one["x"].partition("|") for one in rp.older_texts(rp.former_fields(spec, copies)[0], rp._recorded(spec, copies, changes), shown(calls))]
    assert len(calls) <= rp.OLDER_RENDERS
    heads = rp.Former([], [text[0] for text in texts]).every
    assert all(text in heads for text in ("t0 / n2", f"t{length} / n0", "off / Old", "t1 / New"))
    assert "t0 / Ada" not in heads and "x t0 / n0" not in heads
    assert "none" in [text[2] for text in texts]


def test_a_value_that_the_render_checks_does_not_hide_the_others():
    spec, copies = older_plan()
    changes = [{"field": "plan.token_saver", "old": "off", "new": "on"}, {"field": "S01.name", "old": "First", "new": "New"}]
    texts = rp.older_texts(rp.former_fields(spec, copies)[0], rp._recorded(spec, copies, changes), shown([], ("token_saver",)))
    assert any("on / First" in rp.Former([], [one["x"].partition("|")[0]]).every for one in texts)
    assert any("off / First" in rp.Former([], [one["x"].partition("|")[0]]).every for one in texts) and not texts.cut


@pytest.mark.parametrize(("length", "cut"), [(5, False), (40, True)])
def test_a_field_without_a_slot_is_rendered_with_its_recorded_values(length, cut):
    """One field refuses the slot, and the render prints another one in other words. The limit of the renders holds, and the result says when it left a value out."""
    spec, copies = older_plan()
    copies = copies[:1]
    changes = [{"field": "plan.token_saver", "old": f"t{k}", "new": f"t{k + 1}"} for k in range(length)] + [{"field": "plan.resolves", "old": "one", "new": "A"}]
    calls = []

    def render(one):
        calls.append(1)
        if rp.SLOT_RE.search(one["token_saver"]):
            raise ValueError("no such value")
        return {"x": f"{one['token_saver']} / {len(one['resolves'])}"}
    texts = rp.older_texts(rp.former_fields(spec, copies)[0], rp._recorded(spec, copies, changes), render)
    found = [one["x"] for one in texts]
    assert len(calls) <= rp.OLDER_RENDERS and texts.cut is cut
    assert found[0] == "on / 10" and f"t{length} / 3" in found and f"t{length - 1} / 1" in found
    assert all(any(text.startswith(f"t{k} ") for text in found) for k in range(length)) is not cut


@pytest.mark.parametrize("cut", [False, True])
def test_the_sentence_says_when_not_each_value_was_compared(cut):
    old, new = DISK.replace("**Agent:** Opus", "**Agent:** Haiku"), SKELETON.replace("**Agent:** Opus", "**Agent:** Sonnet")
    ids = rp.Ids(BUILT, BUILT, cut=lambda: cut)
    for told in (run(old, SKELETON, ids=ids).notes, run(old, new, SKELETON, ids=ids).faults):
        [line] = told
        assert ("did not compare each recorded value" in line) is cut
        assert ("o recorded value of" in line) is not cut


# ---------------------------------------------------------------- the command

def test_a_closed_session_stays_closed_behind_a_new_column(plan):  # noqa: F811  -- the fixture
    plan.edit(MASTER, ("| Sprint | Session | Status |", "| Sprint | Session | Owner | Status |"), ("|--------|---------|--------|--------------|", "|--------|---------|-----|--------|--------------|"),
              (f"{FIRST} {WAITS} | - | - |", f"{FIRST} Ada | \u2705 COMPLETE | [s](Outputs/s.md) | 2030-02-01 |"), (f"{SECOND} {WAITS}", f"{SECOND} - | {WAITS}"))
    plan.edit(RECOVERY, ("**Session Status:** NOT_STARTED", "**Session Status:** COMPLETE"))
    out = plan.again("PLAN")
    assert f"{FIRST} \u2705 COMPLETE | [s](Outputs/s.md) | 2030-02-01 |" in plan.text(MASTER)
    assert "Ada" in out


def test_the_lines_that_the_handlers_tell_people_to_edit_stay(plan):  # noqa: F811
    plan.edit(MASTER, ("**Token Saver:** inherit", "**Token Saver:** off"), ("**Resolves:** none", "**Resolves:** ITEM-7"))
    out = plan.again("PLAN")
    text = plan.text(MASTER)
    assert "\n**Token Saver:** off\n**Resolves:** ITEM-7\n" in text
    assert out.count("No recorded value of its field gives that") == 2
    plan.spec["token_saver"] = "on"
    plan.refused("the line `**Token Saver:**`", "'**Token Saver:** off'", "'**Token Saver:** on'", session="PLAN")
    plan.edit(MASTER, ("**Token Saver:** off", "**Token Saver:** on"))
    plan.again("PLAN")


def test_a_new_field_reaches_a_master_plan_that_a_run_touched(plan):  # noqa: F811
    """The hash of the file does not match, so the last fields copies say what the last build wrote."""
    plan.edit(MASTER, (f"{FIRST} {WAITS}", f"{FIRST} \U0001f504 IN PROGRESS"))
    plan.edit(SPRINT_PLAN, ("**Review:** not reviewed", "**Review:** clean"))
    plan.edit(RECOVERY, ("**Session Status:** NOT_STARTED", "**Session Status:** IN_PROGRESS"))
    plan.spec["token_saver"] = "off"
    out = plan.again("S01-01", "S01-02", "S01", "PLAN")  # each fields copy holds the new value before the Master Plan is read
    assert "\n**Token Saver:** off\n" in plan.text(MASTER)
    assert "No recorded value" not in out


def test_a_blocked_session_that_never_ran_keeps_its_reason(plan):  # noqa: F811
    plan.edit(MASTER, (f"{SECOND} {WAITS}", f"{SECOND} {BLOCKED}"))
    plan.edit(ORCHESTRATION, ("**Status:** PLANNED", "**Status:** COMPLETE (superseded)"))
    out = plan.again("PLAN", "S01-01")
    assert f"{SECOND} {BLOCKED} |" in plan.text(MASTER)
    assert "\n**Status:** COMPLETE (superseded)\n" in plan.text(ORCHESTRATION)
    assert out.count("although") == 2


@pytest.mark.parametrize("change", [("| PENDING | - |", "| COMPLETE | 2030-01-16 |"), ("_BASE` = (", "_BASE` = 1234567 (")])
def test_a_recovery_file_that_a_run_filled_stays_whole(plan, change):  # noqa: F811
    plan.edit(RECOVERY, change)
    before = (plan.out / RECOVERY).read_bytes()
    plan.spec["sprints"][0]["sessions"][0]["objective"] = "Read the ledger again"
    out = plan.again("S01-01")
    assert (plan.out / RECOVERY).read_bytes() == before
    assert "stays as it is: " in out and "the session counts as started, although its status says" in out


def test_a_replacement_character_is_valid_text(plan):  # noqa: F811
    plan.edit(RECOVERY, ("None yet", "The guide shows \ufffd in line 3"))
    plan.again("S01-01")
    assert "The guide shows \ufffd in line 3" in plan.text(RECOVERY)
    path = plan.out / RECOVERY
    path.write_bytes(path.read_bytes().replace("\ufffd".encode(), b"\xff"))
    plan.refused("this file is not UTF-8")


def test_a_ticked_task_that_leaves_takes_its_tick_along(plan):  # noqa: F811
    held = plan.text(ORCHESTRATION)
    assert "- [ ] **Accept QZX-S01-01-02" in held
    plan.edit(ORCHESTRATION, ("- [ ] **Accept QZX-S01-01-02", "- [x] **Accept QZX-S01-01-02"))
    result = fp.new_text(plan.text(ORCHESTRATION), *[re.sub(r"(?ms)^- \[ \] \*\*Accept QZX-S01-01-02.*?(?=^(?:- |<!--))", "", held)] * 2, held,
                         former=rp.Former([held], []), ids=rp.Ids(BUILT - {"S01-01-02"}, BUILT))
    assert "- [ ] **Accept QZX-S01-01-01" in result.text
    assert "[x]" not in result.text
    assert any("Accept QZX-S01-01-02" in note and "left the fields" in note for note in result.notes)


def test_a_changed_expected_value_takes_the_result_back(plan):  # noqa: F811
    plan.edit(SIGNOFF, (" | not run |\n", " | PASS |\n"), ("| task |", "| closeout (post-verdict) |"))
    plan.again("S01")
    assert " | PASS |\n" in plan.text(SIGNOFF)
    check = plan.task["criteria"][0]["checks"][0]
    check["expect"] = ["exit 5"] if isinstance(check["expect"], list) else "exit 5"
    out = plan.again("S01-01", "S01")
    [row] = [line for line in between(plan.text(SIGNOFF), "anchors").split("\n") if "exit 5" in line]
    assert row.endswith(" | not run |")
    assert "| closeout (post-verdict) |" in row
    assert "the result 'PASS'" in out


@pytest.mark.parametrize("left", [1, 2])
def test_a_sprint_that_loses_a_session_names_the_block_that_stays(tmp_path, capsys, left):
    one = prepared(tmp_path, capsys)
    one.fill()
    assert one.run("build")[0] in (0, 1)
    text = one.text(SPRINT_PLAN)
    start = text.index("### Session 02")
    end = text.index("## Change Log")
    block = text[start:end]
    third = block.replace("Session 02", "Session 03").replace("S01-02", "S01-03")
    new = text[:start] + (block if left == 2 else "") + text[end:]
    old = text[:end] + (third if left == 2 else "") + text[end:]
    result = fp.new_text(old, new, new, text, former=rp.Former([text], []), ids=IDS)
    assert result.faults == []
    assert result.text.count("### Session") == left + 1
    name = "03" if left == 2 else "02"
    assert [note for note in result.notes if "heading" in note] == [f"the heading 'Session {name}: WriteReport (QZX-S01-{name})' stays, and the render no longer has it"]
    refused(fp.new_text(text.replace(block, block + block), text, text, text), "doubled")


# ---------------------------------------------------------------- the change log

def test_a_log_that_is_a_list_stays_with_a_note(plan):  # noqa: F811
    table = between(plan.text(SPRINT_PLAN), "change_log")
    own = "- 2030-05-05: Ada moved the guide\n- 2030-05-06: and back\n"
    plan.edit(SPRINT_PLAN, (table, own))
    plan.spec["sprints"][0]["sessions"][0]["objective"] = "Read the ledger again"
    out = plan.again("S01")
    assert between(plan.text(SPRINT_PLAN), "change_log") == own
    assert "Read the ledger again" in plan.text(SPRINT_PLAN)
    assert "the change log stays as somebody wrote it" in out
    plan.edit(SPRINT_PLAN, (own, ""))
    plan.again("S01")
    assert "| Date | Change | Author |" in between(plan.text(SPRINT_PLAN), "change_log")


def test_an_own_log_in_the_master_plan_stops_no_date(plan, monkeypatch):  # noqa: F811
    import scaffold_render as sr
    own = "## Change Log\n\n| Date | Change |\n|---|---|\n| 2030-05-05 | A row of a person |\n\n"
    plan.edit(MASTER, ("## References", f"{own}## References"))
    monkeypatch.setattr(sr, "_today", lambda: "2031-02-04")
    plan.spec["sprints"][0]["purpose"] = "Build the core of the ledger"
    plan.again("PLAN")
    text = plan.text(MASTER)
    assert own in text
    assert between(text, "change_log").startswith("*Last Updated: 2031-02-04")
    monkeypatch.setattr(sr, "_today", lambda: "2031-02-05")
    assert "changed=0" in plan.again("PLAN")


def test_the_record_and_the_copies_are_read_only_for_a_touched_file(plan, monkeypatch):  # noqa: F811
    seen = []
    real = rp.former_fields
    monkeypatch.setattr(rp, "former_fields", lambda *given: seen.append(1) or real(*given))
    plan.again("PLAN", "S01-01")
    assert seen == []
    (plan.bodies / "QZX-value-changes.jsonl").write_text(json.dumps({"field": "plan.token_saver", "old": "off", "new": "inherit"}) + "\ncut {\n", encoding="utf-8")
    plan.edit(MASTER, ("**Token Saver:** inherit", "**Token Saver:** off"))
    out = plan.again("PLAN")
    assert seen == [1]
    assert "**Token Saver:** inherit" in plan.text(MASTER) and "No recorded value" not in out  # an older value of the field is no edit


def test_the_files_of_the_sample_are_what_the_tests_expect(plan):  # noqa: F811
    assert all((plan.out / rel).is_file() for rel in (PARSE, INDEX, REPORT_RECOVERY))


# ---------------------------------------------------------------- what only looks like a pattern

def test_a_line_that_no_build_wrote_for_many_changes_follows_its_field(plan):  # noqa: F811
    """Six changes of two fields. The line on the disk is the oldest one, and a run touched the file, so its hash says nothing."""
    values = [None, "off", "on", "auto-1", "auto-2", "auto-3", "inherit"]
    rows = [{"field": "plan.token_saver", "old": old, "new": new} for old, new in itertools.pairwise(values)]
    rows += [{"field": "plan.resolves", "old": f"ITEM-{k}", "new": f"ITEM-{k + 1}"} for k in range(6)]
    (plan.bodies / "QZX-value-changes.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    plan.edit(MASTER, ("**Token Saver:** inherit", "**Token Saver:** off"), ("**Resolves:** none", "**Resolves:** ITEM-0"))
    out = plan.again("PLAN")
    assert "\n**Token Saver:** inherit\n**Resolves:** none\n" in plan.text(MASTER)
    assert "No recorded value" not in out
    plan.edit(MASTER, ("**Resolves:** none", "**Resolves:** ITEM-99"))
    assert "No recorded value of its field gives that" in plan.again("PLAN")
    assert "\n**Resolves:** ITEM-99\n" in plan.text(MASTER)


@pytest.mark.parametrize("words", ["C1: the digest is an S256 one", "S256 digest: it fits", "**Follow S02 of the guide**. Do it", "C1: as soon as task 09 has ended", "C1: like OTHER-S09-01"])
def test_a_word_that_looks_like_an_id_makes_no_owner(words):
    refused(rows(f"- [x] {words}\n- [ ] C2: b", "- [ ] C2: b"), "has no partner in the new text")
    refused(rows(f"- [x] {words}\n- [ ] C2: b", "- [ ] C2: b", ids=rp.Ids({"S01"}, {"S01"})), "has no partner in the new text")


def test_only_an_id_that_a_build_wrote_can_leave():
    old, new = ACCEPT.format("x", 9, " "), "- [ ] C1: a"
    refused(rows(old, new), "S01-01-09")
    assert "left the fields" in rows(old, new, ids=rp.Ids(BUILT, BUILT | {"S01-01-09"})).notes[0]
    owned = "- [x] All sprints complete \u2014 Owner: QZX-S01-02"
    assert "left the fields" in rows(owned, new, ids=rp.Ids(BUILT - {"S01-02"}, BUILT)).notes[0]


@pytest.mark.parametrize("words", [
    "QZX-S01-01-02 gives the format: read it", "C1 as QZX-S01-01-02: a", "**Compare with QZX-S01-01-02**. Do it", "C1: Owner: QZX-S01-01-02 knows it", "Accept QZX-S01-01-02: a",
    "**Hand over QZX-S01-01-02** \u2014 file the text", "C1: see **Accept QZX-S01-01-02 (x)**. Do it"])
def test_an_id_in_the_words_of_a_box_is_no_owner(words):
    """The task left the fields, and the box does not belong to it."""
    gone = rp.Ids(BUILT - {"S01-01-02"}, BUILT)
    refused(rows(f"- [x] {words}\n- [ ] C2: b", "- [ ] C2: b", ids=gone), "the ticked box", "has no partner in the new text")
    assert body(rows(f"- [ ] {words}\n- [ ] C2: b", "- [ ] C2: b", ids=gone)) == "- [ ] C2: b"  # its mark is out
    refused(rows(f"- [ ] **Accept QZX-S01-01-01 (a)**. Do it:\n  - [x] {words}", "- [ ] C2: b", ids=gone), "the ticked box")


def test_an_id_in_the_command_of_a_check_is_no_owner():
    gone = rp.Ids(BUILT - {"S01-01-02"}, BUILT)
    old = anchors(result="PASS").replace("`run a` (must: QZX-S01-01-01 C1, check C1.1)", "`run QZX-S01-01-02`")
    refused(rows(old, anchors().replace("| 1 |", "| 2 |").replace("E1", "E2"), ids=gone), "PASS")
    plain = old.replace("PASS", "not run")
    assert "PASS" not in body(rows(plain, anchors().replace("E1", "E2"), ids=gone))


@pytest.mark.parametrize("item", ["- [1] a footnote", "- [^2] a footnote", "- [abc](x.md) words", "- [abc][ref] words", "- [abc]: x.md"])
def test_a_link_and_a_number_in_brackets_make_no_box(item):
    assert body(rows(f"{item}\n- [ ] C1: a", "- [ ] C1: a")) == "- [ ] C1: a"


@pytest.mark.parametrize("item", ["- [abc] words", "- [...] and so on", "1. [Optional] read it"])
def test_other_words_in_brackets_are_a_mark_until_a_build_wrote_them(item):
    new = "- [ ] C1: a"
    refused(rows(f"{item}\n{new}", new), "the ticked box", "Take its mark out")
    last = f"{pair(item)[0]}\n{new}"
    assert body(rows(f"{item}\n{new}", new, ids=rp.Ids(BUILT, BUILT, lambda: rp.Former([last], [])))) == new
    assert body(rows(f"{item}\n{new}", f"{item}\n{new}")) == f"{item}\n{new}"


@pytest.mark.parametrize(("name", "cell", "number"), [
    ("sprint", "Sprint-01", 1), ("sprint", "01", 1), ("sprint", "LedgerCore2", None), ("session", "Session-02-Read3", 2), ("session", "#2", 2), ("session", "QZX-S01-02", 2),
    ("sprint", "QZX-S01-02", 1), ("session", "Read3", None), ("session", "2.5", None), ("session", "S256", None)])
def test_a_digit_in_a_name_is_no_number_of_a_session(name, cell, number):
    assert rp._number(name, cell) == number


def test_a_dependency_whose_words_hold_an_id_that_left_is_refused():
    old = NEEDS.format("QZX-S01-02 of the other plan | all | wait |\n| the guide | S01-01 | \u2705 COMPLETE")
    refused(rows(old.replace("| wait |", "| \u2705 COMPLETE |"), NEEDS.format("the guide | S01-01 | wait"), ids=rp.Ids(BUILT - {"S01-02"}, BUILT)), "of the other plan")


def test_the_ids_of_a_build_come_from_the_copies_on_the_disk_and_the_manifest(plan):  # noqa: F811
    found = rp._built_ids([], plan.out, {"Sprint-07-Old/Session-02-X/QZX-S07-02-03-Opus-Y.md": "0"})
    assert BUILT <= found
    assert {"S07", "S07-02", "S07-02-03"} <= found


def test_the_surface_keeps_the_rows_of_a_task_without_its_agent_line(plan):  # noqa: F811
    held = between(plan.text(ORCHESTRATION), "surface")
    assert re.search(r"`docs/orchard-guide.md` \|.*\| 01 \|", held)
    plan.edit(PARSE, ("**Agent:** Sonnet\n", ""))
    out = plan.again("S01-01")
    assert "**Agent:**" not in plan.text(PARSE)
    assert "the line `**Agent:**` stays: nothing" in out
    now = between(plan.text(ORCHESTRATION), "surface")
    assert [row.split("|")[1] for row in now.split("\n") if row.startswith("| `")] == [row.split("|")[1] for row in held.split("\n") if row.startswith("| `")]
    assert re.search(r"`docs/orchard-guide.md` \|.*\| 01 \|", now)
    assert "changed=0" in plan.again("S01-01")


# ---------------------------------------------------------------- one change after the other

def with_record(one, *rows):
    (one.bodies / "QZX-value-changes.jsonl").write_text("".join(json.dumps(dict(zip(("field", "old", "new"), row, strict=True))) + "\n" for row in rows), encoding="utf-8")


def test_an_older_agent_of_a_task_is_known(plan):  # noqa: F811
    """The name of a task file holds the agent, so a slot for it stands in the name too."""
    with_record(plan, ("S01-01.tasks[1].agent", "Opus", "Haiku"), ("S01-01.tasks[1].agent", "Haiku", "Sonnet"))
    plan.edit(PARSE, ("**Agent:** Sonnet", "**Agent:** Haiku"))
    out = plan.again("S01-01")
    assert "\n**Agent:** Sonnet\n" in plan.text(PARSE) and "recorded value" not in out
    plan.edit(PARSE, ("**Agent:** Sonnet", "**Agent:** Ada"))
    assert "No recorded value of its field gives that" in plan.again("S01-01")
    assert "\n**Agent:** Ada\n" in plan.text(PARSE)


def told_in(out):
    """The lines of a run that speak of an edit, of a kept place or of an old hash."""
    return [line for line in out.split("\n") if re.search(r"by hand|stays|recorded|somebody|nobody|counts as started|written again", line) and not line.startswith(("NOTE: sprint[", "NOTE: plan.items["))]


def new_values(one, k):
    sprint = one.spec["sprints"][0]
    sprint["purpose"], sprint["sessions"][0]["objective"], sprint["sessions"][0]["tasks"][0]["title"] = f"Build core {k}", f"Read the ledger for the {k}. time", f"Read {k} rows"
    one.task["steps"][0]["text"], one.spec["items"][2]["statement"] = f"Write the parser for the {k}. time", f"The ledger is readable for the {k}. time."


def test_a_plan_that_nobody_touched_follows_each_change_without_a_word(plan):  # noqa: F811
    for k in range(6):
        new_values(plan, k)
        out = plan.again("S01-01", "S01", "PLAN")
        assert told_in(out) == []
        assert f"for the {k}. time" in plan.text(ORCHESTRATION) and f"Read {k} rows" in plan.text(ORCHESTRATION) and f"Write the parser for the {k}. time" in plan.text(PARSE)
    assert plan.hashes_hold() == []


def test_a_write_back_a_new_name_and_a_removed_task_are_no_edit(plan):  # noqa: F811
    """The write-back of its own leaves old hashes. The next run finds only its figures in the files, and gives them their hash."""
    guide = plan.root / "docs/orchard-guide.md"
    guide.write_text(guide.read_text(encoding="utf-8") + "More about the ledger.\n" * 900, encoding="utf-8", newline="\n")
    assert tsw.write_estimates([plan.out / rel for rel in (PARSE, INDEX, REPORT)], plan.out, plan.root)["errors"] == []
    assert {PARSE, ORCHESTRATION, SPRINT_PLAN} <= set(plan.hashes_hold())
    new_values(plan, 1)
    assert told_in(plan.again("S01-01", "S01-02", "S01", "PLAN")) == []
    assert plan.hashes_hold() == []
    first, second = plan.spec["sprints"][0]["sessions"]
    folder = next(plan.out.rglob("*-WriteReport"))
    folder.rename(folder.with_name(folder.name.replace("WriteReport", "TellReport")))
    second["name"] = "TellReport"
    assert told_in(plan.again("S01", "PLAN", "S01-02", "S01-01")) == []
    assert "### Session 02: TellReport" in plan.text(SPRINT_PLAN)
    first["tasks"].pop(1)
    plan.files["S01-01"]["tasks"].pop(1)
    plan.spec["items"] = [row for row in plan.spec["items"] if "QZX-S01-01-02" not in row.get("tasks", ())]
    [note] = told_in(plan.again("S01-01", "S01", "PLAN"))
    assert "this task file stays, and the render no longer has it" in note
    assert "IndexRows" not in between(plan.text(ORCHESTRATION), "tasks")


def compared(plan, monkeypatch, level):  # noqa: F811
    """(the comparison of a level as the command calls it, the `Call` of its write). Nothing is written."""
    held, real = {}, fc.files_of_level
    monkeypatch.setattr(fc, "files_of_level", lambda *args, **more: held.update(go=lambda: real(*args, **more)) or real(*args, **more))
    monkeypatch.setattr(fw, "run", lambda _files, _step, call: held.update(call=call) or 0)
    plan.again(level)
    monkeypatch.undo()
    return held["go"], held["call"]


@pytest.mark.parametrize(("level", "rel"), [("S01-01", PARSE), ("S01-01", ORCHESTRATION), ("S01", SPRINT_PLAN), ("S01", SIGNOFF), ("PLAN", MASTER)])
def test_each_changed_line_stays_or_refuses_or_is_quoted(plan, monkeypatch, level, rel):  # noqa: F811
    """One change for each line, another kind for each, and the fields change too."""
    new_values(plan, 7)
    go, call = compared(plan, monkeypatch, level)
    path, text = plan.out / rel, plan.text(rel)
    lines, count = text.split("\n"), {"stays": 0, "refused": 0, "quoted": 0}
    for k, line in enumerate(lines):
        kinds = [*changes(line)] if line.strip() else [f"{line}\nAda was here"]
        change = kinds[k % len(kinds)]
        if "Ada" not in change:
            continue
        path.write_bytes("\n".join([*lines[:k], change, *lines[k + 1:]]).encode("utf-8"))
        files, faults, notes = go()
        hand = [row for row in change.split("\n") if "Ada" in row]
        new = files[rel][1].decode("utf-8") if rel in files else ""
        quoted = [*notes, *(fw._quoted(call, rel, *files[rel]) if rel in files else ())]
        kind = "refused" if faults else "stays" if all(row in new.split("\n") for row in hand) else "quoted"
        assert kind != "quoted" or all(any(row in note for note in quoted) for row in hand) or new.count("Ada") == change.count("Ada"), change
        count[kind] += 1
    assert sum(count.values()) > 90 and count["stays"] and count["quoted"], count


def fp_template(rel):
    from scaffold_render import TEMPLATE_FILES, extract_body, strip_plain_comments
    return strip_plain_comments(extract_body(Path(sp.DEFAULT_TEMPLATES) / TEMPLATE_FILES[sp.file_kind(rel)]), True)


@pytest.mark.parametrize(("rel", "least"), [(PARSE, 2), (ORCHESTRATION, 6), (SPRINT_PLAN, 1), (MASTER, 4)])
def test_each_mark_and_each_filled_cell_in_a_pair_stays(plan, rel, least):  # noqa: F811
    text = plan.text(rel)
    template, seen = fp_template(rel), 0
    for at in re.finditer(r"- \[( )\]|(not run yet)|(\u23f3 NOT STARTED)(?= \|)", text):
        k = next(number for number in (1, 2, 3) if at[number])
        old = f"{text[:at.start(k)]}7 by Ada{text[at.end(k):]}"
        result = fp.new_text(old, text, text, template, former=rp.Former([text], []), ids=IDS)
        assert result.text == old, (at[0], result.faults)
        seen += 1
    assert seen >= least


REFUSALS = [
    ("- [x] C1: a\n- [ ] C2: b", "- [ ] C2: b", ("[x]", "[ ]"), "Take its mark out"),
    (TRACKING.format(DONE, START).replace("Session-02-Write", "Session-07-Old").replace(START, DONE), TRACKING.format(START, START), (f"| Sprint-01 | Session-07-Old | {DONE} |", ""), "Empty these cells"),
    (f"{TRACKING.format(START, START)}\n| Sprint-01 | Session-02-Write | {START} | more |", TRACKING.format(START, START), (" | more |", " |"), "Correct the row"),
    (NEEDS.format("the guide | S01-01 | Ada has it"), NEEDS.format("the guide | S01-01 | done"), ("Ada has it", "done"), "Give both places one value"),
]


@pytest.mark.parametrize(("old", "new", "action", "fix"), REFUSALS, ids=[row[3] for row in REFUSALS])
def test_each_refusal_ends_with_the_action_of_its_sentence(old, new, action, fix):
    last = new.replace("| done |", "| wait |")
    refused(rows(old, new, last), fix)
    assert old.count(action[0]) >= 1
    result = rows(old.replace(*action), new, last)
    assert result.faults == [] and result.text is not None


# ---------------------------------------------------------------- equal boxes, and lines in another order

EQUAL = "- [{}] C1: a\n- [{}] C1: a\n- [{}] **Do it**. Here:\n  - [{}] C1: a\n  - [{}] C1: a\n- [{}] C2: b"


@pytest.mark.parametrize("new", [EQUAL, EQUAL.replace("C2: b", "C2: c"), EQUAL.replace("- [{}] C1: a\n", "", 1), EQUAL.replace("  - [{}] C1: a\n", "", 1), "- [{}] C0: z\n" + EQUAL,
                                 "- [{}] C1: a", "- [{}] C2: b\n- [{}] C1: a\n- [{}] C1: a"])
def test_each_mark_stands_at_its_partner_or_a_sentence_names_it(new):
    """Each set of marks over six boxes, of which four have the same words: marks before = marks kept + marks told."""
    wanted = pair(new.replace("{}", " "))[0]
    for marks in itertools.product(" x", repeat=6):
        text = pair(EQUAL.format(*marks))[0].split("\n")
        made, said = wanted.split("\n"), rp.Said([], [], IDS)
        rp.keep_ticks(made, text, "here", said)
        told = [line for line in said.faults if "has no partner" in line]
        assert len(told) + "\n".join(made).count("[x]") == marks.count("x"), (marks, made, told)
        if new == EQUAL:
            assert made == text and told == []


def test_two_equal_boxes_keep_their_order():
    for old in ("- [ ] C1: a\n- [x] C1: a", "- [x] C1: a\n- [x] C1: a", "- [x] C1: a\n- [OK] C1: a"):
        assert body(rows(old, "- [ ] C1: a\n- [ ] C1: a")) == old
    refused(rows("- [ ] C1: a\n- [x] C1: a", "- [ ] C1: a"), "the ticked box 'C1: a'")  # the open one stands first, so nobody knows that the last one is done


@pytest.mark.parametrize(("level", "rel"), [("S01-01", PARSE), ("S01-01", ORCHESTRATION), ("S01-01", RECOVERY), ("S01", SPRINT_PLAN), ("S01", SIGNOFF), ("PLAN", MASTER)])
def test_a_swapped_a_repeated_and_a_ticked_line_never_go_without_a_word(plan, monkeypatch, level, rel):  # noqa: F811
    """A change went when the new text is that of a file which nobody touched."""
    new_values(plan, 7)
    go, call = compared(plan, monkeypatch, level)
    path, text = plan.out / rel, plan.text(rel)
    files, faults, _notes = go()
    assert faults == []
    lines, plain, went = text.split("\n"), files[rel][1], 0
    step = 1 if len(lines) < 120 else 2
    for k in range(0, len(lines) - 1, step):
        kinds = [[lines[k + 1], lines[k]], [lines[k], lines[k], lines[k + 1]], [f"{lines[k]}  ", lines[k + 1]]]
        kinds = [[lines[k].replace("[ ]", "[x]"), lines[k + 1]]] if "[ ]" in lines[k] else [kinds[(k // step) % 3]]
        for kind in kinds:
            if [row.rstrip() if not row.strip() else row for row in kind] == lines[k:k + 2] or not "".join(kind).strip():
                continue
            path.write_bytes("\n".join([*lines[:k], *kind, *lines[k + 2:]]).encode("utf-8"))
            files, faults, notes = go()
            if not faults and files.get(rel, (0, 0))[1] == plain:
                went += 1
                assert notes or fw._quoted(call, rel, *files[rel]), kind
    assert went or rel == RECOVERY


@pytest.mark.parametrize(("old", "new"), [("- `docs/orchard-guide.md`", None), ("Body for S01-01-01.", "Body for S01-01-01.  "), ("Body for S01-01-01.", "Body for S01-01-01.\n\nBody for S01-01-01.")])
def test_an_edit_of_the_order_gives_no_new_hash_and_the_next_build_sees_it(plan, old, new):  # noqa: F811
    """A build takes a file with a false hash for its own, and writes over the edit."""
    text = plan.text(PARSE)
    if new is None:  # two lines of the prose change their places
        lines = text.split("\n")
        at = next(k for k in range(lines.index("## Notes for Agent") if "## Notes for Agent" in lines else 0, len(lines) - 1) if lines[k].startswith("> ") and lines[k + 1].startswith("> ") and lines[k] != lines[k + 1])
        lines[at], lines[at + 1] = lines[at + 1], lines[at]
        edited = "\n".join(lines)
    else:
        assert old in text
        edited = text.replace(old, new, 1)
    (plan.out / PARSE).write_bytes(edited.encode("utf-8"))
    plan.spec["sprints"][0]["sessions"][0]["objective"] = "Read the ledger again"
    plan.again("S01-01")
    assert PARSE in plan.hashes_hold()
    held = plan.text(PARSE)
    code, lines = plan.run("build")
    assert plan.text(PARSE) == held and (code == 2 or any(PARSE in line for line in lines if "CHANGED" in line)), lines
