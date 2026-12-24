"""Tests for scripts/flag_subject_diff.py: carried flags matched by subject."""

import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import flag_subject_diff as fsd

PLAN = """# Plan

## Carried-Forward Coordination Flags

| Flag | Observation | Consuming session | Action |
|---|---|---|---|
| G-06 | The   Lint module is OVER the page cap | ABC-02 | split it |
| G-07 | Ledger keys move with inserted lines | abc-02 | re-key |
| G-08 | Unrelated flag for another session | ABC-05 | none |

## Next Section
"""

ORCH_ID_COLLISION = """# Orchestration

## Pre-Known Cross-Task Coordination Flags

| # | Source | Observation | Action in this task |
|---|---|---|---|
| G-06 | sender | the lint module is over the page cap | split it |
| G-07 | sender | An unrelated flag that reuses the id | none |
"""

ORCH_REPAIRED = ORCH_ID_COLLISION.replace(
    "| G-07 | sender | An unrelated flag that reuses the id | none |",
    "| G-07 | sender | An unrelated flag that reuses the id | none |\n"
    "| G-07b | sender | Ledger keys move with inserted lines | re-key |",
)


def _write(tmp_path, plan, orch):
    p = tmp_path / "plan.md"
    o = tmp_path / "orch.md"
    p.write_text(plan, encoding="utf-8")
    o.write_text(orch, encoding="utf-8")
    return ["--sprint-plan", str(p), "--orchestration", str(o), "--session", "ABC-02"]


def test_id_collision_hides_nothing_known_bad_fires(tmp_path, capsys):
    """The destination carries id G-07 for another subject: the subject match still fires."""
    assert fsd.main(_write(tmp_path, PLAN, ORCH_ID_COLLISION)) == 1
    out = capsys.readouterr().out
    assert "carried rows for session ABC-02: 2" in out
    assert "G-07: Ledger keys move with inserted lines" in out
    assert "G-06" not in out.split("unmatched carried rows")[1]


def test_repaired_destination_matches(tmp_path, capsys):
    assert fsd.main(_write(tmp_path, PLAN, ORCH_REPAIRED)) == 0
    assert "all carried rows matched by subject" in capsys.readouterr().out


def test_case_and_whitespace_are_normalised():
    assert fsd.normalise("The   Lint  module\tIS") == "the lint module is"


def test_missing_destination_section_is_an_empty_source(tmp_path, capsys):
    """An absent optional section is a note: carried rows then read as unmatched."""
    assert fsd.main(_write(tmp_path, PLAN, "# Orchestration\n")) == 1
    out = capsys.readouterr().out
    assert "note: no '## Pre-Known Cross-Task Coordination Flags' heading" in out
    assert "unmatched carried rows: 2" in out
    args = _write(tmp_path, PLAN, "# Orchestration\n")
    args[-1] = "XYZ-09"
    assert fsd.main(args) == 0


def test_missing_carried_section_is_an_empty_source(tmp_path, capsys):
    plan = "# Plan\n\n## Other\n"
    assert fsd.main(_write(tmp_path, plan, ORCH_REPAIRED)) == 0
    out = capsys.readouterr().out
    assert "note: no '## Carried-Forward Coordination Flags' heading" in out
    assert "carried rows for session ABC-02: 0" in out


def test_unreadable_file_still_exits_2(tmp_path, capsys):
    args = _write(tmp_path, PLAN, ORCH_REPAIRED)
    args[1] = str(tmp_path / "absent.md")
    assert fsd.main(args) == 2
    assert capsys.readouterr().out.startswith("error:")


def test_no_carried_rows_prints_zero_count(tmp_path, capsys):
    args = _write(tmp_path, PLAN, ORCH_REPAIRED)
    args[-1] = "XYZ-09"
    assert fsd.main(args) == 0
    assert "carried rows for session XYZ-09: 0" in capsys.readouterr().out


def test_session_matches_as_whole_token_only():
    assert not fsd.names_session("S04-10, S04-12", "S04-1")
    assert not fsd.names_session("S04-1-02", "S04-1")
    assert fsd.names_session("S04-1 and S04-10", "S04-1")
    assert fsd.names_session("ABC-S04-1", "s04-1")


def test_short_session_form_selects_the_full_id_and_nothing_longer():
    """Case a: S06-02 names RFH-S06-02, while a longer or foreign form does not."""
    assert fsd.names_session("S06-02", "RFH-S06-02")
    assert fsd.names_session("RFH-S06-02", "RFH-S06-02")
    assert not fsd.names_session("XYZ-S06-02", "RFH-S06-02")
    assert not fsd.names_session("S06-020", "RFH-S06-02")
    assert not fsd.names_session("S06-02-01", "RFH-S06-02")


def test_short_session_cells_are_selected_by_the_full_id(tmp_path, capsys):
    """Case b: a table that writes the short form is no longer read as empty."""
    plan = PLAN.replace("| ABC-02 |", "| S01-02 |").replace("| abc-02 |", "| s01-02 |")
    args = _write(tmp_path, plan, ORCH_ID_COLLISION)
    args[-1] = "ABC-S01-02"
    fsd.main(args)
    assert "carried rows for session ABC-S01-02: 2" in capsys.readouterr().out


def test_zero_selected_beside_a_non_empty_table_warns(tmp_path, capsys):
    """Case c: a blind zero prints a warning, not the all-matched line, and exits 0."""
    args = _write(tmp_path, PLAN, ORCH_REPAIRED)
    args[-1] = "XYZ-09"
    assert fsd.main(args) == 0
    out = capsys.readouterr().out
    assert "warning: 0 of 3 carried rows name session XYZ-09" in out
    assert "all carried rows matched by subject" not in out


def test_no_carried_section_prints_no_warning(tmp_path, capsys):
    """Case d: an absent section holds no rows, so there is nothing to warn about."""
    assert fsd.main(_write(tmp_path, "# Plan\n\n## Other\n", ORCH_REPAIRED)) == 0
    out = capsys.readouterr().out
    assert "warning:" not in out
    assert "all carried rows matched" not in out
    assert "no carried rows name session ABC-02; nothing to match" in out


def test_header_only_table_prints_the_empty_selection_line(tmp_path, capsys):
    """A carried table with a header and no body row holds nothing to match."""
    plan = PLAN.split("| G-06")[0] + "\n## Next Section\n"
    assert fsd.main(_write(tmp_path, plan, ORCH_REPAIRED)) == 0
    out = capsys.readouterr().out
    assert "warning:" not in out
    assert "all carried rows matched" not in out
    assert "no carried rows name session ABC-02; nothing to match" in out


def test_prose_only_section_prints_the_empty_selection_line(tmp_path, capsys):
    """A carried section with prose and no table holds nothing to match."""
    plan = "# Plan\n\n## Carried-Forward Coordination Flags\n\nNo flags are carried.\n\n## Next Section\n"
    assert fsd.main(_write(tmp_path, plan, ORCH_REPAIRED)) == 0
    out = capsys.readouterr().out
    assert "warning:" not in out
    assert "all carried rows matched" not in out
    assert "no carried rows name session ABC-02; nothing to match" in out


def test_rows_in_a_skipped_table_warn_with_their_count(tmp_path, capsys):
    """Rows in a table with no consuming-session column were never compared, so the script says so."""
    plan = "# Plan\n\n## Carried-Forward Coordination Flags\n\n| Flag | Note |\n|---|---|\n| X | y |\n| Z | w |\n\n## Next Section\n"
    assert fsd.main(_write(tmp_path, plan, ORCH_REPAIRED)) == 0
    out = capsys.readouterr().out
    assert "carried tables skipped (no consuming-session column): 1" in out
    assert "warning: 0 carried rows name session ABC-02; 2 rows sit in carried tables" in out
    assert "all carried rows matched" not in out


def test_session_prefix_selects_no_longer_ids(tmp_path, capsys):
    plan = PLAN.replace("| ABC-02 |", "| ABC-020 |").replace("| abc-02 |", "| ABC-021 |")
    assert fsd.main(_write(tmp_path, plan, ORCH_ID_COLLISION)) == 0
    assert "carried rows for session ABC-02: 0" in capsys.readouterr().out


def test_heading_inside_a_fence_is_not_the_section(tmp_path, capsys):
    """A fenced example heading, with a tilde run inside a backtick fence, is skipped."""
    fenced = "```\n~~~\n## Pre-Known Cross-Task Coordination Flags\n~~~\n```\n\n"
    assert fsd.main(_write(tmp_path, PLAN, "# Orchestration\n\n" + fenced)) == 1
    assert "note: no '## Pre-Known" in capsys.readouterr().out
    assert fsd.main(_write(tmp_path, PLAN, "# Orchestration\n\n" + fenced + ORCH_REPAIRED)) == 0


def test_table_without_consumer_column_is_counted_as_skipped(tmp_path, capsys):
    plan = PLAN.replace("## Next Section", "| Flag | Note |\n|---|---|\n| X | y |\n\n## Next Section")
    fsd.main(_write(tmp_path, plan, ORCH_REPAIRED))
    assert "carried tables skipped (no consuming-session column): 1" in capsys.readouterr().out


# -- second hop: orchestration Pre-Known rows against each task file --------

NO_CARRIED_PLAN = "# Plan\n\n## Other\n"

ORCH_TASK_ROWS = """# Orchestration

## Pre-Known Cross-Task Coordination Flags

### From ABC-S01-01 - recorded 2026-11-14

| Flag # | Source Task | Consuming Task | Observation | Recommended Action | Routed |
|--------|-------------|----------------|-------------|--------------------|--------|
| 1 | up-01 | Task 01 | The split part is OVER the page cap | read the parts | pending |
"""

TASK_NAME_01 = "ABC-S01-02-01-Sonnet-First.md"
TASK_NAME_03 = "ABC-S01-02-03-Sonnet-Third.md"
TASK_WITHOUT_FLAGS = "# Task\n\n## Execution Steps\n\nDo it.\n"
TASK_WITH_FLAG = (
    TASK_WITHOUT_FLAGS
    + "\n## Pre-Known Cross-Task Coordination Flags\n\n"
    "- **Flag 1 from up-01** (routed 2026-11-14): the   split part is OVER the page cap"
    " -> read the parts\n"
)


def _task_run(tmp_path, orch, tasks):
    """Write plan, orchestration and the named task files into ``tmp_path``."""
    (tmp_path / "plan.md").write_text(NO_CARRIED_PLAN, encoding="utf-8")
    (tmp_path / "ABC-S01-02-Orchestration.md").write_text(orch, encoding="utf-8")
    for name, text in tasks.items():
        (tmp_path / name).write_text(text, encoding="utf-8")
    return [
        "--sprint-plan", str(tmp_path / "plan.md"),
        "--orchestration", str(tmp_path / "ABC-S01-02-Orchestration.md"),
        "--session", "ABC-S01-02",
    ]


def test_task_file_without_the_flag_is_listed_under_its_task_id(tmp_path, capsys):
    args = _task_run(tmp_path, ORCH_TASK_ROWS, {TASK_NAME_01: TASK_WITHOUT_FLAGS})
    assert fsd.main(args) == 1
    out = capsys.readouterr().out
    assert "note: no '## Carried-Forward Coordination Flags' heading" in out
    assert "note: no '## Pre-Known Cross-Task Coordination Flags' heading" not in out
    assert "task files: 1" in out
    assert "unrouted task flags: 1" in out
    assert "  ABC-S01-02-01: 1: The split part is OVER the page cap" in out


def test_task_file_carrying_the_flag_bullet_passes(tmp_path, capsys):
    args = _task_run(tmp_path, ORCH_TASK_ROWS, {TASK_NAME_01: TASK_WITH_FLAG})
    assert fsd.main(args) == 0
    assert "unrouted task flags: 0" in capsys.readouterr().out


def test_full_task_id_consumer_selects_that_task_only(tmp_path, capsys):
    orch = ORCH_TASK_ROWS.replace("| Task 01 |", "| ABC-S01-02-03 |")
    args = _task_run(tmp_path, orch, {TASK_NAME_01: TASK_WITHOUT_FLAGS, TASK_NAME_03: TASK_WITHOUT_FLAGS})
    assert fsd.main(args) == 1
    out = capsys.readouterr().out
    assert "task files: 2" in out
    assert "unrouted task flags: 1" in out
    assert "  ABC-S01-02-03: 1:" in out
    assert "  ABC-S01-02-01: 1:" not in out


def test_session_consumer_row_is_listed_for_hand_routing_and_keeps_exit_0(tmp_path, capsys):
    orch = ORCH_TASK_ROWS.replace("| Task 01 |", "| session |")
    args = _task_run(tmp_path, orch, {TASK_NAME_01: TASK_WITHOUT_FLAGS})
    assert fsd.main(args) == 0
    out = capsys.readouterr().out
    assert "rows naming no task (route by hand): 1" in out
    assert "  1: The split part is OVER the page cap" in out
    assert "unrouted task flags: 0" in out


def test_task_ordinal_does_not_match_a_longer_number():
    assert fsd.names_task("Task 01", "ABC-S01-02-01", 1)
    assert fsd.names_task("tasks 1", "ABC-S01-02-01", 1)
    assert not fsd.names_task("Task 10", "ABC-S01-02-01", 1)
    assert not fsd.names_task("Task 01", "ABC-S01-02-03", 3)


def test_no_task_files_skips_the_second_hop(tmp_path, capsys):
    args = _task_run(tmp_path, ORCH_TASK_ROWS, {})
    assert fsd.main(args) == 0
    out = capsys.readouterr().out
    assert "task files: 0" in out
    assert "unrouted task flags" not in out


# -- reworded hits: the sender is named, the subject text is not ----------------

REWORDED_TEXT = "the split segment exceeds its page limit -> read the parts"


def _reworded_task(lead):
    return TASK_WITHOUT_FLAGS + "\n## Pre-Known Cross-Task Coordination Flags\n\n- " + lead + REWORDED_TEXT + "\n"


def test_reworded_task_flag_with_the_reference_lead_counts_as_routed(tmp_path, capsys):
    task = _reworded_task("**Flag 1 from up-01** (routed 2026-11-14): ")
    args = _task_run(tmp_path, ORCH_TASK_ROWS, {TASK_NAME_01: task})
    assert fsd.main(args) == 0
    out = capsys.readouterr().out
    assert "unrouted task flags: 0" in out
    assert "task flags routed by reference, subject reworded (confirm by hand): 1" in out
    assert "  ABC-S01-02-01: 1: The split part is OVER the page cap" in out


def test_reworded_task_flag_without_the_lead_is_no_hit(tmp_path, capsys):
    task = _reworded_task("Scaffold (Orchestration flag 1): ")
    args = _task_run(tmp_path, ORCH_TASK_ROWS, {TASK_NAME_01: task})
    assert fsd.main(args) == 1
    out = capsys.readouterr().out
    assert "unrouted task flags: 1" in out
    assert "task flags routed by reference, subject reworded (confirm by hand): 0" in out


def test_reworded_task_flag_with_the_wrong_source_is_no_hit(tmp_path, capsys):
    task = _reworded_task("**Flag 1 from up-02** (routed 2026-11-14): ")
    args = _task_run(tmp_path, ORCH_TASK_ROWS, {TASK_NAME_01: task})
    assert fsd.main(args) == 1
    out = capsys.readouterr().out
    assert "unrouted task flags: 1" in out
    assert "task flags routed by reference, subject reworded (confirm by hand): 0" in out


def test_reference_matches_whole_tokens_only():
    text = fsd.normalise("- **Flag 11 from up-010** (routed): x")
    assert not fsd.names_reference(text, "1", "up-01")
    assert not fsd.names_reference(text, "11", "up-01")
    assert fsd.names_reference(text, "11", "up-010")


PLAN_WITH_SOURCE = """# Plan

## Carried-Forward Coordination Flags

| Flag # | Source | Observation | Consuming session | Action |
|---|---|---|---|---|
| 4 | up-01 | The Lint module is OVER the page cap | ABC-02 | split it |
"""

ORCH_REWORDED_SUBJECT = """# Orchestration

## Pre-Known Cross-Task Coordination Flags

| Flag # | Source | Observation | Action |
|---|---|---|---|
| 4 | up-01 | Lint module exceeds the page limit | split it |
"""


def test_reworded_carried_row_with_the_same_id_and_source_counts_as_routed(tmp_path, capsys):
    assert fsd.main(_write(tmp_path, PLAN_WITH_SOURCE, ORCH_REWORDED_SUBJECT)) == 0
    out = capsys.readouterr().out
    assert "unmatched carried rows" not in out
    assert "all carried rows matched\n" in out
    assert "carried rows matched by reference, subject reworded (confirm by hand): 1" in out
    assert "  4: The Lint module is OVER the page cap" in out


def test_reworded_carried_row_with_a_different_source_is_no_hit(tmp_path, capsys):
    orch = ORCH_REWORDED_SUBJECT.replace("| 4 | up-01 |", "| 4 | up-09 |")
    assert fsd.main(_write(tmp_path, PLAN_WITH_SOURCE, orch)) == 1
    out = capsys.readouterr().out
    assert "unmatched carried rows: 1" in out
    assert "carried rows matched by reference, subject reworded (confirm by hand): 0" in out


def test_subject_hit_stays_a_plain_match_beside_a_source_column(tmp_path, capsys):
    orch = ORCH_REWORDED_SUBJECT.replace("Lint module exceeds the page limit", "the lint module is over the page cap")
    assert fsd.main(_write(tmp_path, PLAN_WITH_SOURCE, orch)) == 0
    out = capsys.readouterr().out
    assert "all carried rows matched by subject" in out
    assert "subject reworded (confirm by hand): 0" in out


# -- flags inlined in the task file, with no Pre-Known section ------------------

TASK_INLINED_NOTES = "# Task\n\n## Notes for Agent\n\nThe   split part is over the page cap, so read the parts.\n"


def test_flag_inlined_in_notes_without_the_heading_counts_as_routed(tmp_path, capsys):
    args = _task_run(tmp_path, ORCH_TASK_ROWS, {TASK_NAME_01: TASK_INLINED_NOTES})
    assert fsd.main(args) == 0
    out = capsys.readouterr().out
    assert "unrouted task flags: 0" in out
    assert "note: no '## Pre-Known" not in out


def test_reference_lead_inlined_in_a_gate_counts_as_reworded(tmp_path, capsys):
    task = TASK_WITHOUT_FLAGS + "\n> **After:** Flag 1 from up-01: " + REWORDED_TEXT + "\n"
    args = _task_run(tmp_path, ORCH_TASK_ROWS, {TASK_NAME_01: task})
    assert fsd.main(args) == 0
    out = capsys.readouterr().out
    assert "unrouted task flags: 0" in out
    assert "task flags routed by reference, subject reworded (confirm by hand): 1" in out


# -- rows the script did not read, and a Destination column -----------------------

SUBJECT = "The split part is OVER the page cap"


def _carried_table(header, rows):
    """One carried-forward table; each row is (consuming cell, subject)."""
    lines = [f"| Flag | Observation | {header} |", "|---|---|---|"]
    lines += [f"| {i} | {subject} | {cell} |" for i, (cell, subject) in enumerate(rows, start=1)]
    return "\n".join(lines) + "\n"


def _carried_plan(*tables):
    return "# Plan\n\n## Carried-Forward Coordination Flags\n\n" + "\n".join(tables) + "\n## Next Section\n"


def _hop_run(tmp_path, plan, orch=ORCH_TASK_ROWS, tasks=None):
    args = _task_run(tmp_path, orch, tasks or {})
    (tmp_path / "plan.md").write_text(plan, encoding="utf-8")
    return args


def test_destination_column_selects_carried_rows(tmp_path, capsys):
    table = _carried_table("Destination", [("ABC-S01-02", SUBJECT), ("ABC-S01-03", "Another session's row")])
    assert fsd.main(_hop_run(tmp_path, _carried_plan(table))) == 0
    out = capsys.readouterr().out
    assert "carried rows for session ABC-S01-02: 1 of 2 in tables with a consuming-session column" in out
    assert "carried tables skipped (no consuming-session column): 0" in out
    assert "warning:" not in out
    table = _carried_table("Destination", [("ABC-S01-02", "A subject the orchestration lacks")])
    assert fsd.main(_hop_run(tmp_path, _carried_plan(table))) == 1
    assert "unmatched carried rows: 1" in capsys.readouterr().out


def test_destination_column_names_the_task(tmp_path, capsys):
    orch = ORCH_TASK_ROWS.replace("Consuming Task", "Destination")
    assert fsd.main(_hop_run(tmp_path, NO_CARRIED_PLAN, orch, {TASK_NAME_01: TASK_WITHOUT_FLAGS})) == 1
    out = capsys.readouterr().out
    assert "unrouted task flags: 1" in out
    assert "warning:" not in out
    assert fsd.main(_hop_run(tmp_path, NO_CARRIED_PLAN, orch, {TASK_NAME_01: TASK_WITH_FLAG})) == 0
    assert "unrouted task flags: 0" in capsys.readouterr().out


def test_consuming_header_wins_over_destination():
    assert fsd.consumer_index(["Flag", "Destination", "Consuming Task"]) == 2
    assert fsd.consumer_index(["Flag", "Destination"]) == 1
    assert fsd.consumer_index(["Flag", "Routed to"]) is None


def test_unread_pre_known_rows_warn_before_the_hand_routing_list(tmp_path, capsys):
    orch = ORCH_TASK_ROWS.replace("Consuming Task", "Routed to")
    assert fsd.main(_hop_run(tmp_path, NO_CARRIED_PLAN, orch, {TASK_NAME_01: TASK_WITHOUT_FLAGS})) == 0
    lines = capsys.readouterr().out.splitlines()
    warning = "warning: 1 rows sit in Pre-Known tables with no consuming-task column; route them by hand"
    assert lines[lines.index(warning) + 1] == "rows naming no task (route by hand): 0"


def test_count_line_names_the_rows_it_could_not_select(tmp_path, capsys):
    table = _carried_table(
        "Consuming session",
        [("ABC-S01-02", SUBJECT), ("Session 02 of sprint 1", SUBJECT), ("S1-2", SUBJECT)],
    )
    assert fsd.main(_hop_run(tmp_path, _carried_plan(table))) == 0
    out = capsys.readouterr().out
    assert "carried rows for session ABC-S01-02: 1 of 3 in tables with a consuming-session column" in out


def test_unread_carried_table_beside_a_selected_row_warns(tmp_path, capsys):
    warning = "warning: 2 more rows sit in carried tables with no consuming-session column; route them by hand"
    read = _carried_table("Consuming session", [("ABC-S01-02", SUBJECT)])
    unread = _carried_table("Routed to", [("Task 01", SUBJECT), ("Task 02", SUBJECT)])
    assert fsd.main(_hop_run(tmp_path, _carried_plan(read, unread))) == 0
    assert warning in capsys.readouterr().out
    read = _carried_table("Consuming session", [("ABC-S01-02", "A subject the orchestration lacks")])
    assert fsd.main(_hop_run(tmp_path, _carried_plan(read, unread))) == 1
    assert warning in capsys.readouterr().out


def test_subject_column_is_never_the_source_or_consuming_column():
    assert fsd.subject_index(["Flag", "Source", "Destination", "Content"]) == 3
    assert fsd.subject_index(["Flag", "Source", "Destination", "Note"]) == 3


def test_source_task_id_drops_the_note_and_the_trailing_clause():
    assert fsd.source_task_id("AB-S00-01-02 (closeout), user decision 2026-11-30") == "AB-S00-01-02"
    assert fsd.source_task_id("up-01") == "up-01"


ORCH_FOUR_COLUMNS = """# Orchestration

## Pre-Known Cross-Task Coordination Flags

| Flag | Source | Destination | Content |
|------|--------|-------------|---------|
| 1 | ABC-S00-01-02 | the gate (Q15), and task 01 in a `more evidence` round | Re-check the key |
"""


def test_four_column_row_missing_from_its_task_file_is_unrouted(tmp_path, capsys):
    """The task file names the source task alone, which routes nothing."""
    task = TASK_WITHOUT_FLAGS + "\nDepends on ABC-S00-01-02.\n"
    args = _task_run(tmp_path, ORCH_FOUR_COLUMNS, {TASK_NAME_01: task})
    assert fsd.main(args) == 1
    assert "unrouted task flags: 1" in capsys.readouterr().out


def test_annotated_source_cell_is_routed_by_its_short_reference(tmp_path, capsys):
    orch = ORCH_TASK_ROWS.replace("| up-01 |", "| ABC-S00-01-02 (closeout), user decision 2026-11-30 |")
    task = _reworded_task("**Flag 1 from ABC-S00-01-02** (routed 2026-11-14): ")
    args = _task_run(tmp_path, orch, {TASK_NAME_01: task})
    assert fsd.main(args) == 0
    out = capsys.readouterr().out
    assert "task flags routed by reference, subject reworded (confirm by hand): 1" in out


def test_unrouted_row_prints_the_reference_it_accepts(tmp_path, capsys):
    args = _task_run(tmp_path, ORCH_TASK_ROWS, {TASK_NAME_01: TASK_WITHOUT_FLAGS})
    assert fsd.main(args) == 1
    line = '  ABC-S01-02-01: 1: The split part is OVER the page cap (reference: "Flag 1 from up-01")'
    assert line in capsys.readouterr().out.splitlines()


def test_two_senders_with_no_task_id_stay_apart(tmp_path, capsys):
    """A reference to review round R1 never routes the flag that round R2 sent."""
    orch = ORCH_TASK_ROWS.replace("| up-01 |", "| ABC-S00-01 review round (R2) |")
    task = _reworded_task("**Flag 1 from ABC-S00-01 review round (R1)**: ")
    args = _task_run(tmp_path, orch, {TASK_NAME_01: task})
    assert fsd.main(args) == 1
    assert '(reference: "Flag 1 from ABC-S00-01 review round (R2)")' in capsys.readouterr().out


def test_source_wrapped_in_backticks_still_matches(tmp_path, capsys):
    orch = ORCH_TASK_ROWS.replace("| up-01 |", "| `ABC-S00-01-02` |")
    task = _reworded_task("**Flag 1 from `ABC-S00-01-02`** (routed 2026-11-14): ")
    args = _task_run(tmp_path, orch, {TASK_NAME_01: task})
    assert fsd.main(args) == 0
    assert "unrouted task flags: 0" in capsys.readouterr().out


def test_readable_tables_print_no_new_warning(tmp_path, capsys):
    first = _carried_table("Consuming session", [("ABC-S01-02", SUBJECT), ("S01-02", SUBJECT)])
    second = _carried_table("Consuming session", [("ABC-S01-02", SUBJECT)])
    args = _hop_run(tmp_path, _carried_plan(first, second), tasks={TASK_NAME_01: TASK_WITH_FLAG})
    assert fsd.main(args) == 0
    out = capsys.readouterr().out
    assert "3 of 3 in tables with a consuming-session column" in out
    assert "warning:" not in out


# -- the Master Plan as a second carried source ---------------------------------

# The table shape of templates/master-plan.md, one H3 block per source session.
MASTER_PLAN = """# ABC Master Plan

## Carried-Forward Coordination Flags <!-- OPTIONAL -->

### From ABC-S01-07 — recorded 2026-11-14

| Flag # | Source Task | Destination | Observation | Recommended Action |
|---|---|---|---|---|
| 1 | ABC-S01-07-02 | ABC-S02-01-01 | The export step drops the header row | add the header |

## Next Section
"""

ORCH_EMPTY_FLAGS = "# Orchestration\n\n## Pre-Known Cross-Task Coordination Flags\n\n"

ORCH_WITH_MASTER_FLAG = ORCH_EMPTY_FLAGS + (
    "| Flag # | Source Task | Consuming Task | Observation | Recommended Action |\n"
    "|---|---|---|---|---|\n"
    "| 1 | ABC-S01-07-02 | Task 01 | The export step drops the header row | add the header |\n"
)


def _master_run(tmp_path, master, orch, parts=None):
    """A sprint plan with no carried section, a Master Plan and an orchestration."""
    files = {"plan.md": NO_CARRIED_PLAN, "ABC-S02-01-Orchestration.md": orch, "ABC-Master-Plan.md": master}
    files.update(parts or {})
    for name, text in files.items():
        (tmp_path / name).write_text(text, encoding="utf-8")
    return [
        "--sprint-plan", str(tmp_path / "plan.md"),
        "--master-plan", str(tmp_path / "ABC-Master-Plan.md"),
        "--orchestration", str(tmp_path / "ABC-S02-01-Orchestration.md"),
        "--session", "ABC-S02-01",
    ]


def test_master_plan_row_naming_a_session_task_is_diffed(tmp_path, capsys):
    assert fsd.main(_master_run(tmp_path, MASTER_PLAN, ORCH_EMPTY_FLAGS)) == 1
    out = capsys.readouterr().out
    assert "carried rows for session ABC-S02-01: 1 of 1 in tables with a consuming-session column" in out
    assert "carried rows from the Master Plan: 1 of 1" in out
    assert "unmatched carried rows: 1" in out
    assert "  1: The export step drops the header row" in out
    assert fsd.main(_master_run(tmp_path, MASTER_PLAN, ORCH_WITH_MASTER_FLAG)) == 0
    assert "unmatched carried rows" not in capsys.readouterr().out


def test_master_plan_part_file_section_is_read(tmp_path, capsys):
    part = {"ABC-Master-Plan-Part-1-Flags.md": MASTER_PLAN}
    args = _master_run(tmp_path, "# ABC Master Plan\n", ORCH_EMPTY_FLAGS, part)
    assert fsd.main(args) == 1
    out = capsys.readouterr().out
    assert "carried rows from the Master Plan: 1 of 1" in out
    assert "no '## Carried-Forward Coordination Flags' heading in " + str(tmp_path / "ABC-Master-Plan.md") not in out


def test_master_plan_without_the_section_prints_one_note(tmp_path, capsys):
    part = {"ABC-Master-Plan-Part-1-Flags.md": "# Part\n"}
    assert fsd.main(_master_run(tmp_path, "# ABC Master Plan\n", ORCH_EMPTY_FLAGS, part)) == 0
    out = capsys.readouterr().out
    master = tmp_path / "ABC-Master-Plan.md"
    note = f"note: no '## Carried-Forward Coordination Flags' heading in {master} or its Part files"
    assert out.count(note) == 1
    assert "carried rows from the Master Plan: 0 of 0" in out


def test_master_plan_rows_for_another_session_warn(tmp_path, capsys):
    master = MASTER_PLAN.replace("| ABC-S02-01-01 |", "| ABC-S03-01 |")
    assert fsd.main(_master_run(tmp_path, master, ORCH_EMPTY_FLAGS)) == 0
    out = capsys.readouterr().out
    assert "carried rows from the Master Plan: 0 of 1" in out
    assert "warning: 0 of 1 carried rows name session ABC-S02-01" in out


def test_missing_master_plan_argument_prints_a_note(tmp_path, capsys):
    assert fsd.main(_write(tmp_path, PLAN, ORCH_REPAIRED)) == 0
    out = capsys.readouterr().out
    assert "note: no --master-plan given; the Master Plan's Carried-Forward flags were not read" in out
    assert "carried rows from the Master Plan" not in out


def test_unreadable_master_plan_exits_2(tmp_path, capsys):
    args = _master_run(tmp_path, MASTER_PLAN, ORCH_EMPTY_FLAGS)
    args[args.index("--master-plan") + 1] = str(tmp_path / "absent-Master-Plan.md")
    assert fsd.main(args) == 2
    assert capsys.readouterr().out.startswith("error:")


def test_sprint_row_naming_a_session_task_is_selected(tmp_path, capsys):
    table = _carried_table("Destination", [("ABC-S01-02-01", "A subject the orchestration lacks")])
    assert fsd.main(_hop_run(tmp_path, _carried_plan(table))) == 1
    assert "carried rows for session ABC-S01-02: 1 of 1" in capsys.readouterr().out


def test_session_or_task_matches_the_session_and_its_task_ids_only():
    assert fsd.names_session_or_task("ABC-S02-01", "ABC-S02-01")
    assert fsd.names_session_or_task("ABC-S02-01-01", "ABC-S02-01")
    assert fsd.names_session_or_task("S02-01-01", "ABC-S02-01")
    assert fsd.names_session_or_task("tasks ABC-S02-01-03, later", "abc-s02-01")
    for other in ("XYZ-S02-01-01", "ABC-S02-01-011", "ABC-S02-01-01-02", "S02-01-0", "ABC-S02-02-01"):
        assert not fsd.names_session_or_task(other, "ABC-S02-01"), other
    assert not fsd.names_session_or_task("ABC-02-01", "ABC-02")


def test_short_task_id_consumer_names_that_task(tmp_path, capsys):
    """The second hop reads the short form S{XX}-{YY}-{##}, as the first hop does."""
    orch = ORCH_TASK_ROWS.replace("| Task 01 |", "| S01-02-01 |")
    args = _task_run(tmp_path, orch, {TASK_NAME_01: TASK_WITHOUT_FLAGS})
    assert fsd.main(args) == 1
    out = capsys.readouterr().out
    assert "rows naming no task (route by hand): 0" in out
    assert "  ABC-S01-02-01: 1:" in out
    for other in ("XYZ-S01-02-01", "S01-02-011", "S01-02-03", "S01-02-01-02"):
        assert not fsd.names_task(other, "ABC-S01-02-01", 1), other


def _two_notes(tmp_path, carried_source, destination_source):
    """One reworded carried row whose two Source cells are written as given."""
    plan = PLAN_WITH_SOURCE.replace("| up-01 |", f"| {carried_source} |")
    orch = ORCH_REWORDED_SUBJECT.replace("| 4 | up-01 |", f"| 4 | {destination_source} |")
    return fsd.main(_write(tmp_path, plan, orch))


def test_reworded_row_from_another_round_of_one_task_is_no_hit(tmp_path, capsys):
    """Two different notes under one task id are two senders, so the flag stays missing."""
    assert _two_notes(tmp_path, "ABC-S01-01-02 (review R2)", "ABC-S01-01-02 (review R1)") == 1
    assert "unmatched carried rows: 1" in capsys.readouterr().out
    assert _two_notes(tmp_path, "ABC-S01-01-02, ABC-S01-01-03", "ABC-S01-01-02, ABC-S01-01-04") == 1


def test_a_bare_or_equal_note_still_counts_as_reworded(tmp_path, capsys):
    pairs = (
        ("ABC-S01-01-02 (closeout), user decision 2026-11-30", "ABC-S01-01-02"),
        ("ABC-S01-01-02", "ABC-S01-01-02 (closeout)"),
        ("ABC-S01-01-02 (review R1)", "`ABC-S01-01-02` (review R1)"),
        ("[ABC-S01-01-02](../a.md) (closeout)", "[ABC-S01-01-02](../../b/a.md) (closeout)"),
    )
    for carried_source, destination_source in pairs:
        assert _two_notes(tmp_path, carried_source, destination_source) == 0, carried_source
        assert "subject reworded (confirm by hand): 1" in capsys.readouterr().out
