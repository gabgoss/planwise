#!/usr/bin/env python3
"""Unit tests for markdown_parser's escape-aware table splitting.

Markdown table rows used to be split on the literal `|` character. A cell
containing an escaped pipe — `` `git diff --name-only \\| grep dir` ``, the
correct way to write a shell pipeline inside a table cell — produced one extra
field and shifted every subsequent column right by one. The two code paths then
failed differently and silently:

  - readers handed 8 cells to a processor expecting 7, so the row was dropped
    with no warning and no distinguishing signal between "N items exist" and
    "N+1 exist and one was unreadable";
  - writers mutated a positional index, so a status write landed on the Priority
    cell and a score write landed on the Abbrev cell.

These tests pin the fix on both halves: the raw view must round-trip verbatim so
`"|".join(...)` stays byte-for-byte faithful for writers, and the cell view must
assign an escaped row's columns identically to a clean row's for readers. They
also pin the guard that makes a short read loud rather than silent.

Run with:  python -m pytest tests/test_markdown_parser.py -q
"""

import contextlib
import io
import sys
import unittest
from pathlib import Path
from typing import ClassVar

# Allow imports whether pytest is launched from the repo root or scripts/.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

from markdown_parser import (
    ESTIMATE_MARKER_RE,
    PLAN_TIME_FLAG,
    Heading,
    count_cells,
    extract_headings,
    find_row_by_id,
    is_section_boundary,
    numbered_heading_index,
    pad_cell,
    parse_markdown_table,
    split_row_cells,
    split_row_raw,
    warn_on_unparsed_rows,
)

CLEAN_ROW = (
    "| 062 | Diff-scoped gates must name a reason "
    "| High | NOT_STARTED | DOC | 45 | [01](BB-062.md) |"
)
ESCAPED_ROW = (
    r"| 062 | Use `git diff --name-only \| grep dir` here "
    r"| High | NOT_STARTED | DOC | 45 | [01](BB-062.md) |"
)


class TestSplitRowRaw(unittest.TestCase):
    """The writers' view: segments verbatim, join round-trips byte-for-byte."""

    def test_clean_row_round_trips(self):
        self.assertEqual("|".join(split_row_raw(CLEAN_ROW)), CLEAN_ROW)

    def test_escaped_row_round_trips(self):
        # The critical property for every write-back loop: mutating one segment
        # and rejoining must not rewrite the author's escaping.
        self.assertEqual("|".join(split_row_raw(ESCAPED_ROW)), ESCAPED_ROW)

    def test_escaped_row_has_same_segment_count_as_clean(self):
        self.assertEqual(len(split_row_raw(ESCAPED_ROW)), len(split_row_raw(CLEAN_ROW)))

    def test_escape_is_preserved_not_unescaped(self):
        segments = split_row_raw(ESCAPED_ROW)
        self.assertIn(r"\|", segments[2])

    def test_write_into_status_segment_leaves_other_columns_intact(self):
        # Cell 3 (Status) is raw segment 4. Under the old naive split this index
        # held the Priority cell on an escaped row.
        parts = split_row_raw(ESCAPED_ROW)
        parts[4] = " COMPLETE "
        rewritten = "|".join(parts)
        cells = split_row_cells(rewritten)
        self.assertEqual(cells[2], "High")        # Priority untouched
        self.assertEqual(cells[3], "COMPLETE")    # Status written
        self.assertEqual(cells[4], "DOC")         # Abbrev untouched
        self.assertEqual(cells[6], "[01](BB-062.md)")


class TestSplitRowCells(unittest.TestCase):
    """The readers' view: escaped and clean rows agree column for column."""

    def test_clean_row_cell_count(self):
        self.assertEqual(len(split_row_cells(CLEAN_ROW)), 7)

    def test_escaped_row_has_same_cell_count(self):
        self.assertEqual(len(split_row_cells(ESCAPED_ROW)), 7)

    def test_escaped_row_column_assignment_matches_clean(self):
        clean, escaped = split_row_cells(CLEAN_ROW), split_row_cells(ESCAPED_ROW)
        # Demonstrably correct, not merely different: every column except the
        # Feature cell that carries the pipe must be identical.
        for idx in (0, 2, 3, 4, 5, 6):
            self.assertEqual(clean[idx], escaped[idx], f"column {idx} diverged")
        self.assertEqual(escaped[2], "High")
        self.assertEqual(escaped[3], "NOT_STARTED")
        self.assertEqual(escaped[4], "DOC")
        self.assertEqual(escaped[6], "[01](BB-062.md)")

    def test_escaped_pipe_is_unescaped_in_the_cell_value(self):
        # The reader gets the value the author meant; escaping is an artifact of
        # the table format, not part of the data.
        feature = split_row_cells(ESCAPED_ROW)[1]
        self.assertEqual(feature, "Use `git diff --name-only | grep dir` here")
        self.assertNotIn("\\", feature)

    def test_multiple_escaped_pipes_in_one_cell(self):
        row = r"| 001 | a \| b \| c | High | NOT_STARTED | DOC | 5 | [01](x.md) |"
        cells = split_row_cells(row)
        self.assertEqual(len(cells), 7)
        self.assertEqual(cells[1], "a | b | c")
        self.assertEqual(cells[3], "NOT_STARTED")

    def test_escaped_pipes_in_two_different_cells(self):
        row = r"| 001 | a \| b | High | NOT_STARTED | DOC | 5 | [01](x \| y.md) |"
        cells = split_row_cells(row)
        self.assertEqual(len(cells), 7)
        self.assertEqual(cells[1], "a | b")
        self.assertEqual(cells[6], "[01](x | y.md)")

    def test_leading_whitespace_row(self):
        cells = split_row_cells("   " + CLEAN_ROW)
        self.assertEqual(len(cells), 7)
        self.assertEqual(cells[0], "062")

    def test_count_cells_agrees_with_split(self):
        self.assertEqual(count_cells(ESCAPED_ROW), len(split_row_cells(ESCAPED_ROW)))


class TestWritePathContract(unittest.TestCase):
    """The module docstring's contract: a write-back loop must rebuild a row
    from `split_row_raw`, never from `split_row_cells`. Rejoining the cells
    view is NOT round-trip-safe -- it silently drops the author's escaping
    and reflows the row's padding."""

    def test_raw_round_trips_but_cells_do_not_for_an_escaped_row(self):
        self.assertEqual("|".join(split_row_raw(ESCAPED_ROW)), ESCAPED_ROW)
        self.assertNotEqual("|".join(split_row_cells(ESCAPED_ROW)), ESCAPED_ROW)


class TestRaggedRowGuard(unittest.TestCase):
    """A row whose width disagrees with the header must never parse to shifted
    values — it is reported, and the caller can see the shortfall."""

    DOC = (
        "## Backlog Items\n\n"
        "| ID  | Feature | Priority |\n"
        "|-----|---------|----------|\n"
        "| 001 | fine | High |\n"
        "| 002 | too | many | cells |\n"
        "| 003 | fine too | Low |\n"
    )

    def _parse(self, doc, **kwargs):
        stats: dict = {}
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            rows = parse_markdown_table(
                doc, "## Backlog Items",
                lambda cells, ln, hi: {"id": cells[0], "priority": cells[2]},
                stats=stats, **kwargs,
            )
        return rows, stats, err.getvalue()

    def test_ragged_row_is_excluded_not_shifted(self):
        rows, _, _ = self._parse(self.DOC)
        self.assertEqual([r["id"] for r in rows], ["001", "003"])
        # The well-formed rows still read correctly.
        self.assertEqual(rows[0]["priority"], "High")
        self.assertEqual(rows[1]["priority"], "Low")

    def test_stats_expose_the_shortfall(self):
        _, stats, _ = self._parse(self.DOC)
        self.assertEqual(stats["rows_present"], 3)
        self.assertEqual(stats["rows_parsed"], 2)
        self.assertEqual(stats["rows_malformed"], 1)
        self.assertEqual(stats["malformed"][0]["expected"], 3)
        self.assertEqual(stats["malformed"][0]["found"], 4)

    def test_ragged_row_warns_on_stderr(self):
        _, _, err = self._parse(self.DOC)
        self.assertIn("malformed table row", err)
        self.assertIn("expected 3 cells, found 4", err)

    def test_strict_mode_exits(self):
        with self.assertRaises(SystemExit):
            self._parse(self.DOC, strict=True)

    def test_escaped_pipe_row_is_not_flagged_as_ragged(self):
        # The whole point: a legitimately-escaped pipe is no longer a width
        # violation, so the row parses instead of being dropped.
        doc = (
            "## Backlog Items\n\n"
            "| ID  | Feature | Priority |\n"
            "|-----|---------|----------|\n"
            r"| 001 | a \| b | High |" + "\n"
        )
        rows, stats, err = self._parse(doc)
        self.assertEqual(stats["rows_malformed"], 0)
        self.assertEqual(rows[0]["priority"], "High")
        self.assertEqual(err, "")

    def test_clean_table_produces_no_warning(self):
        stats = {"rows_present": 3, "rows_parsed": 3, "rows_malformed": 0}
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(warn_on_unparsed_rows(stats, "Backlog Items"), 0)
        self.assertEqual(err.getvalue(), "")

    def test_warn_helper_reports_counts(self):
        stats = {"rows_present": 14, "rows_parsed": 13, "rows_malformed": 1}
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(warn_on_unparsed_rows(stats, "Backlog Items"), 1)
        message = err.getvalue()
        self.assertIn("1 of 14", message)
        self.assertIn("13 row(s) reported", message)


class TestParseMarkdownTableCallbackContract(unittest.TestCase):
    """The processor contract: what a row_processor callback receives, when it
    is called, and how faithfully its return value passes through to the
    caller. Complements TestRaggedRowGuard, which pins the malformed-row
    exclusion machinery itself rather than the callback's calling contract."""

    HEADER = "| ID  | Feature | Priority |\n|-----|---------|----------|\n"

    def test_happy_path_invokes_processor_per_data_row(self):
        doc = (
            "## Items\n\n" + self.HEADER +
            "| 001 | first | High |\n"
            "| 002 | second | Low |\n"
        )
        calls = []

        def processor(cells, line_number, header_info):
            calls.append(cells)
            return {"id": cells[0], "feature": cells[1]}

        items = parse_markdown_table(doc, "## Items", processor)

        self.assertEqual(
            items,
            [
                {"id": "001", "feature": "first"},
                {"id": "002", "feature": "second"},
            ],
        )
        self.assertEqual(len(calls), 2)

    def test_processor_receives_header_info_and_line_number(self):
        doc = "## Items\n\n" + self.HEADER + "| 001 | first | High |\n"
        received = {}

        def processor(cells, line_number, header_info):
            received["header_info"] = header_info
            received["line_number"] = line_number
            return {"id": cells[0]}

        parse_markdown_table(doc, "## Items", processor)

        self.assertFalse(received["header_info"]["has_score_column"])
        self.assertEqual(received["header_info"]["cell_count"], 3)
        self.assertIn("ID", received["header_info"]["header_text"])
        # line_number indexes the whole document, not just the section.
        row_line = doc.split("\n")[received["line_number"]]
        self.assertEqual(row_line.strip(), "| 001 | first | High |")

    def test_section_header_scoping_ignores_rows_outside_target_section(self):
        doc = (
            "## Other Items\n\n" + self.HEADER +
            "| 900 | wrong section | Low |\n\n"
            "## Target Items\n\n" + self.HEADER +
            "| 001 | right section | High |\n"
        )
        items = parse_markdown_table(
            doc, "## Target Items", lambda cells, ln, hi: {"id": cells[0]}
        )
        self.assertEqual(items, [{"id": "001"}])

    def test_non_table_lines_between_rows_are_skipped_not_processed(self):
        doc = (
            "## Items\n\n" + self.HEADER +
            "\n"
            "Some prose describing the table that is not itself a row.\n"
            "| 001 | fine | High |\n"
        )
        calls = []
        items = parse_markdown_table(
            doc, "## Items",
            lambda cells, ln, hi: calls.append(cells) or {"id": cells[0]},
        )
        self.assertEqual(items, [{"id": "001"}])
        # The blank line and the prose line never reached the processor.
        self.assertEqual(len(calls), 1)

    def test_empty_table_returns_empty_list(self):
        doc = "## Items\n\n" + self.HEADER
        items = parse_markdown_table(
            doc, "## Items", lambda cells, ln, hi: {"id": cells[0]}
        )
        self.assertEqual(items, [])

    def test_malformed_row_is_never_handed_to_the_processor(self):
        doc = (
            "## Items\n\n" + self.HEADER +
            "| 001 | fine | High |\n"
            "| 002 | too | many | cells |\n"
            "| 003 | fine too | Low |\n"
        )
        calls = []
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            items = parse_markdown_table(
                doc, "## Items",
                lambda cells, ln, hi: calls.append(cells) or {"id": cells[0]},
            )
        # The processor is invoked for the two well-formed rows only — the
        # malformed row is filtered out before it ever reaches the callback.
        self.assertEqual([c[0] for c in calls], ["001", "003"])
        self.assertEqual(items, [{"id": "001"}, {"id": "003"}])

    def test_callback_return_shape_passes_through_unchanged(self):
        # parse_markdown_table imposes no schema on the returned dict — the
        # processor's return value reaches the caller verbatim.
        doc = "## Items\n\n" + self.HEADER + "| 001 | first | High |\n"

        def processor(cells, line_number, header_info):
            return {
                "nested": {"id": cells[0]},
                "computed": len(cells),
                "extra": ("a", "b"),
            }

        items = parse_markdown_table(doc, "## Items", processor)
        self.assertEqual(
            items,
            [{"nested": {"id": "001"}, "computed": 3, "extra": ("a", "b")}],
        )

    def test_processor_returning_none_skips_the_row(self):
        doc = (
            "## Items\n\n" + self.HEADER +
            "| 001 | keep | High |\n"
            "| 002 | drop | Low |\n"
        )
        items = parse_markdown_table(
            doc, "## Items",
            lambda cells, ln, hi: {"id": cells[0]} if cells[1] == "keep" else None,
        )
        self.assertEqual(items, [{"id": "001"}])


class TestFindRowById(unittest.TestCase):
    """The shared row-locate helper `update_backlog`'s three ID-scans each used
    to duplicate: skip non-row/header/separator lines, match an ID with
    leading zeros stripped, and hand back the first match's index and cell
    view."""

    LINES: ClassVar[list[str]] = ["## Backlog Items", "", "| ID  | Feature | Priority | Status | Abbrev | Files |", "|-----|---------|----------|--------|--------|-------|", "| 001 | first | High | NOT_STARTED | DOC | [01](BB-001.md) |", "| 002 | second | Low | COMPLETE | DOC | [01](BB-002.md) |", ""]

    def test_found_row_returns_index_and_cells(self):
        result = find_row_by_id(self.LINES, "002")
        self.assertIsNotNone(result)
        index, cells = result
        self.assertEqual(
            self.LINES[index].strip(),
            "| 002 | second | Low | COMPLETE | DOC | [01](BB-002.md) |",
        )
        self.assertEqual(cells[0], "002")
        self.assertEqual(cells[1], "second")

    def test_leading_zeros_normalize_on_both_sides(self):
        # A caller passing "02" must still match a row whose own ID cell reads
        # "002" — both sides are compared with leading zeros stripped.
        _index, cells = find_row_by_id(self.LINES, "02")
        self.assertEqual(cells[0], "002")

    def test_not_found_returns_none(self):
        self.assertIsNone(find_row_by_id(self.LINES, "999"))

    def test_header_row_is_never_matched(self):
        # The literal ID-column header text must not itself be treated as a
        # match, even though it starts with "|" like every data row.
        self.assertIsNone(find_row_by_id(self.LINES, "ID"))

    def test_malformed_row_with_too_few_cells_is_skipped(self):
        lines = [
            "| ID | Feature | Priority | Status | Abbrev | Files |",
            "|----|---------|----------|--------|--------|-------|",
            "| 001 | only three |",
            "| 002 | fine | High | NOT_STARTED | DOC | [01](x.md) |",
        ]
        index, cells = find_row_by_id(lines, "002")
        self.assertEqual(cells[0], "002")
        self.assertEqual(index, 3)

    def test_non_row_lines_are_skipped(self):
        lines = [
            "Some prose above the table.",
            "",
            "| 001 | fine | High | NOT_STARTED | DOC | [01](x.md) |",
        ]
        index, _cells = find_row_by_id(lines, "001")
        self.assertEqual(index, 2)

    def test_escaped_pipe_row_is_found_with_cells_correctly_aligned(self):
        # The row-locate helper must sit on top of split_row_cells, not a
        # naive split, or an escaped-pipe row would misalign every column
        # past the escape and never match by ID at all.
        index, cells = find_row_by_id([ESCAPED_ROW], "062")
        self.assertEqual(index, 0)
        self.assertEqual(cells[3], "NOT_STARTED")
        self.assertEqual(cells[4], "DOC")

    def test_prefixed_row_matches_a_bare_lookup(self):
        # normalize_id reduces both forms to the same numeric key: a caller
        # passing the bare form must still match a row stored in prefixed form.
        lines = [
            "| ID  | Feature | Priority | Status | Abbrev | Files |",
            "|-----|---------|----------|--------|--------|-------|",
            "| PFX-002 | second | Low | COMPLETE | DOC | [01](BB-002.md) |",
        ]
        index, cells = find_row_by_id(lines, "002")
        self.assertEqual(index, 2)
        self.assertEqual(cells[0], "PFX-002")

    def test_bare_row_matches_a_prefixed_lookup(self):
        # And the reverse: a bare-form row must match a prefixed --id lookup.
        lines = [
            "| ID  | Feature | Priority | Status | Abbrev | Files |",
            "|-----|---------|----------|--------|--------|-------|",
            "| 002 | second | Low | COMPLETE | DOC | [01](BB-002.md) |",
        ]
        index, cells = find_row_by_id(lines, "PFX-002")
        self.assertEqual(index, 2)
        self.assertEqual(cells[0], "002")


class TestIsSectionBoundary(unittest.TestCase):
    """The shared boundary predicate a table-walking parser terminates a
    table section on, exercised here directly against `parse_markdown_table`."""

    def test_blank_line_is_not_a_boundary(self):
        self.assertFalse(is_section_boundary(""))

    def test_heading_is_always_a_boundary(self):
        self.assertTrue(is_section_boundary("## Dependencies"))

    def test_dashes_are_a_boundary_once_the_table_separator_has_been_seen(self):
        self.assertTrue(is_section_boundary("---", separator_seen=True))

    def test_dashes_are_not_a_boundary_before_the_table_separator_row(self):
        # separator_seen=False means the table's own header separator row
        # ("|---|---|") has not been consumed yet -- a "---" text line before
        # that point must not be mistaken for a section-ending rule.
        self.assertFalse(is_section_boundary("---", separator_seen=False))

    def test_ordinary_table_row_is_not_a_boundary(self):
        self.assertFalse(is_section_boundary("| 001 | Feature | High |"))


class TestPadCell(unittest.TestCase):
    """The shared padding-preserving cell replacement `update_backlog` and
    `reconcile_plans` each used to compute inline: keep a cell's surrounding
    whitespace so a rewritten value doesn't reflow the table's alignment."""

    def test_preserves_leading_and_trailing_padding(self):
        self.assertEqual(pad_cell(" NOT_STARTED ", "COMPLETE"), " COMPLETE ")

    def test_preserves_padding_wider_than_the_new_value(self):
        self.assertEqual(pad_cell("   OLD   ", "X"), "   X   ")

    def test_no_trailing_whitespace_yields_no_trailing_whitespace(self):
        # trailing == 0 is a distinct branch in the implementation, taken when
        # the old cell sits at the row's raw edge segment with the closing
        # pipe immediately after it.
        self.assertEqual(pad_cell(" OLD", "NEW"), " NEW")

    def test_no_leading_whitespace_yields_no_leading_whitespace(self):
        self.assertEqual(pad_cell("OLD ", "NEW"), "NEW ")

    def test_empty_old_cell_produces_bare_value(self):
        self.assertEqual(pad_cell("", "NEW"), "NEW")

    def test_all_whitespace_old_cell_is_split_between_leading_and_trailing(self):
        # An all-whitespace old cell must not double-count or drop padding:
        # lstrip and rstrip both consume the whole string, so leading and
        # trailing both equal its full length.
        self.assertEqual(pad_cell("    ", "X"), "    X    ")

    def test_new_value_wider_than_old_padding_still_keeps_both_sides(self):
        self.assertEqual(pad_cell(" a ", "MUCH_LONGER_VALUE"), " MUCH_LONGER_VALUE ")


class TestExtractHeadings(unittest.TestCase):
    """The heading extractor: every live heading form, number tokens kept
    whole, and the literal fence rule (a line whose first non-space characters
    are three backticks toggles; a `> ` callout line never does)."""

    def _one(self, line):
        headings = extract_headings(line + "\n")
        self.assertEqual(len(headings), 1, headings)
        return headings[0]

    def test_dotted_top_level_number(self):
        h = self._one("## 15. Title")
        self.assertEqual((h.level, h.number, h.title), (2, "15", "Title"))

    def test_dotted_subsection_number_without_trailing_dot(self):
        h = self._one("### 15.1 Title")
        self.assertEqual((h.level, h.number, h.title), (3, "15.1", "Title"))

    def test_letter_series_number(self):
        h = self._one("## 9.B Title")
        self.assertEqual((h.number, h.title), ("9.B", "Title"))

    def test_three_level_letter_series_number(self):
        h = self._one("### 9.B.12 Title")
        self.assertEqual((h.number, h.title), ("9.B.12", "Title"))

    def test_letter_suffixed_number_with_dot(self):
        h = self._one("### 3a. Title")
        self.assertEqual((h.number, h.title), ("3a", "Title"))

    def test_letter_suffixed_dotted_number(self):
        h = self._one("### 3a.2 Title")
        self.assertEqual((h.number, h.title), ("3a.2", "Title"))

    def test_dotted_name_segment(self):
        h = self._one("### 3b.archive Title")
        self.assertEqual((h.number, h.title), ("3b.archive", "Title"))

    def test_letter_suffix_is_never_stripped(self):
        h = self._one("### 3k. A Declared API Drifts Between Builds")
        self.assertEqual(h.number, "3k")

    def test_stage_heading_with_letter_suffix(self):
        h = self._one("### Stage 8b: Title")
        self.assertEqual((h.level, h.number, h.title), (3, "Stage 8b", "Title"))

    def test_step_heading(self):
        h = self._one("### Step 5: Read-gate scan")
        self.assertEqual((h.number, h.title), ("Step 5", "Read-gate scan"))

    def test_unnumbered_heading(self):
        h = self._one("### File Size Limits")
        self.assertIsNone(h.number)
        self.assertEqual(h.title, "File Size Limits")

    def test_numbering_may_start_above_one(self):
        h = self._one("## 5. Token Budget")
        self.assertEqual((h.number, h.title), ("5", "Token Budget"))

    def test_colon_after_number(self):
        h = self._one("## 15: Title")
        self.assertEqual((h.number, h.title), ("15", "Title"))

    def test_word_glued_to_plain_number_is_the_title(self):
        h = self._one("## 1.Introduction")
        self.assertEqual((h.number, h.title), ("1", "Introduction"))

    def test_glued_name_segments_after_letter_suffix_stay_whole(self):
        self.assertEqual(self._one("## 3b.archive Old").number, "3b.archive")
        self.assertEqual(self._one("### 3h.untested-axes Axes").number, "3h.untested-axes")

    def test_letter_series_keys_stay_whole(self):
        self.assertEqual(self._one("## 9.B.12 X").number, "9.B.12")
        self.assertEqual(self._one("### 9.A.16 Y").number, "9.A.16")
        self.assertEqual(self._one("### 5.A Z").number, "5.A")

    def test_closing_hash_sequence_is_dropped(self):
        h = self._one("## Read Limits ##")
        self.assertEqual((h.number, h.title), (None, "Read Limits"))
        self.assertEqual(self._one("## 15. Title ###").title, "Title")

    def test_hash_glued_to_a_word_stays(self):
        self.assertEqual(self._one("## C# notes").title, "C# notes")
        self.assertEqual(self._one("## Learn C#").title, "Learn C#")

    def test_date_like_heading_is_unnumbered(self):
        self.assertIsNone(self._one("## 2026-10-20 Notes").number)

    def test_raw_level_and_line_number(self):
        headings = extract_headings("intro\n\n# Top\ntext\n###### Deep  \n")
        self.assertEqual(
            [(h.level, h.raw, h.line) for h in headings],
            [(1, "# Top", 3), (6, "###### Deep", 5)],
        )

    def test_non_headings_are_skipped(self):
        doc = "####### seven\n#tag\n ## indented\n> ## quoted\ntext ## mid\n"
        self.assertEqual(extract_headings(doc), [])

    def test_heading_inside_backtick_fence_is_skipped(self):
        doc = "## A\n```\n## Not a heading\n```\n## B\n"
        self.assertEqual([h.raw for h in extract_headings(doc)], ["## A", "## B"])

    def test_indented_and_language_tagged_fence_toggles(self):
        doc = "  ```python\n# comment, not a heading\n  ```\n## After\n"
        self.assertEqual([h.raw for h in extract_headings(doc)], ["## After"])

    def test_heading_shaped_line_in_callout_fence_is_not_a_heading(self):
        # The callout fence lines start with "> ", so they never toggle, and the
        # heading-shaped line inside starts with ">" so it is not a heading.
        doc = "> ```\n> ## Inside callout\n> ```\n## After\n"
        self.assertEqual([h.raw for h in extract_headings(doc)], ["## After"])

    def test_callout_fence_does_not_toggle_the_fence_state(self):
        # Had the "> ```" line opened a fence, the real fence below would close
        # it and "## Hidden" would be indexed.
        doc = "> ```\n## Visible\n```\n## Hidden\n```\n## Last\n"
        self.assertEqual([h.raw for h in extract_headings(doc)], ["## Visible", "## Last"])

    def test_unclosed_fence_skips_the_rest(self):
        doc = "## A\n```\n## B\n"
        self.assertEqual([h.raw for h in extract_headings(doc)], ["## A"])

    def test_crlf_lf_and_cr_inputs_give_equal_results(self):
        lf = "# T\n\n## 15. A\n```\n## x\n```\n### 15.1 B\n"
        crlf = lf.replace("\n", "\r\n")
        cr = lf.replace("\n", "\r")
        self.assertEqual(extract_headings(crlf), extract_headings(lf))
        self.assertEqual(extract_headings(cr), extract_headings(lf))
        self.assertNotIn("\r", extract_headings(crlf)[1].raw)

    def test_real_lines_from_gate_old_home_citation_sweep(self):
        # Copied verbatim from references/gate-old-home-citation-sweep.md :21 and :31.
        doc = (
            "## 15. An Old-Home Citation Sweep Is a Substring Match — Order the "
            "Content, Classify the Hits, Never Tighten the Pattern\n"
            "\n"
            "### 15.1 The dual-citation false match — write the sibling citation first\n"
        )
        first, second = extract_headings(doc)
        self.assertEqual((first.level, first.number), (2, "15"))
        self.assertTrue(first.title.startswith("An Old-Home Citation Sweep"))
        self.assertEqual((second.level, second.number), (3, "15.1"))
        self.assertEqual(
            second.title, "The dual-citation false match — write the sibling citation first"
        )


class TestSectionWordHeading(unittest.TestCase):
    """`## Section 2: Title`, the form an Execution Input is written in, keys
    as the bare number, so that a `§2` citation names it."""

    def _read(self, line):
        (heading,) = extract_headings(line + "\n")
        return heading.number, heading.title

    def test_word_form_keys_as_the_bare_number(self):
        self.assertEqual(self._read("## Section 2: Topic (Tasks 1)"), ("2", "Topic (Tasks 1)"))
        self.assertEqual(self._read("## Section 12: X"), ("12", "X"))

    def test_the_word_without_a_number_stays_unnumbered(self):
        for line in ("Section Map", "Sections 3", "Section N: Cross-Sprint Conventions"):
            with self.subTest(line=line):
                self.assertEqual(self._read(f"## {line}"), (None, line))

    def test_prose_that_starts_with_the_word_stays_unnumbered(self):
        for line in ("Section 1 of the old report", "Section 3 Changes",
                     "Section 6 reference (see Part 1)", "Section 2.1 of the report"):
            with self.subTest(line=line):
                self.assertEqual(self._read(f"## {line}"), (None, line))

    def test_word_form_number_ends_in_a_colon_a_period_or_the_line(self):
        for line, number in (("Section 1.2: X", "1.2"), ("Section 2. X", "2"),
                             ("Section 2.", "2"), ("Section 2", "2"),
                             ("Section 2:X", "2")):
            with self.subTest(line=line):
                self.assertEqual(self._read(f"## {line}")[0], number)

    def test_a_plain_number_reads_as_before(self):
        self.assertEqual(self._read("## 4. Plain"), ("4", "Plain"))


class TestNumberedHeadingIndex(unittest.TestCase):
    """The exact-token index the citation checker and the pair lint read."""

    DOC = (
        "## 3. Section\n"
        "### 3a. One\n"
        "### 3a.2 Two\n"
        "### 3b.archive Three\n"
        "### 3k. Four\n"
        "## 8. Eight\n"
        "### Stage 8b: Stage\n"
        "## 9.B Series\n"
        "### 9.B.1 First\n"
        "### File Size Limits\n"
    )

    def test_keys_are_whole_tokens(self):
        index = numbered_heading_index(extract_headings(self.DOC))
        self.assertEqual(
            set(index),
            {"3", "3a", "3a.2", "3b.archive", "3k", "8", "Stage 8b", "9.B", "9.B.1"},
        )
        self.assertEqual(index["3k"][0].title, "Four")

    def test_stage_heading_does_not_collide_with_section_number(self):
        index = numbered_heading_index(extract_headings(self.DOC))
        self.assertEqual([h.title for h in index["8"]], ["Eight"])
        self.assertEqual([h.title for h in index["Stage 8b"]], ["Stage"])
        self.assertNotIn("8b", index)

    def test_unnumbered_headings_are_left_out(self):
        index = numbered_heading_index(extract_headings(self.DOC))
        self.assertFalse(any(h.title == "File Size Limits" for v in index.values() for h in v))

    def test_duplicate_number_keeps_both_entries(self):
        index = numbered_heading_index(extract_headings("## 2. First\ntext\n## 2. Second\n"))
        self.assertEqual([(h.title, h.line) for h in index["2"]], [("First", 1), ("Second", 3)])

    def test_heading_record_is_immutable(self):
        h = Heading(2, "## 1. A", "1", "A", 1)
        with self.assertRaises(AttributeError):
            h.number = "2"


class TestEstimateMarker(unittest.TestCase):
    def test_matches_the_flag_and_the_older_word_in_any_case(self):
        for cell in (PLAN_TIME_FLAG, "READ (Plan-Time Estimate)", "projected, re-measure", "PROJECTED",
                     "`a/b.md` (projected)", "about 7K projected."):
            with self.subTest(cell=cell):
                self.assertTrue(ESTIMATE_MARKER_RE.search(cell))

    def test_does_not_match_a_longer_word_or_the_bare_phrase(self):
        for cell in ("unprojected", "projected_bytes", "projection", "a plan-time estimate", "READ",
                     "`Outputs/projected-sizes.md`", "`docs/projected.md`", "`projected.py`", "src/projected/a.py"):
            with self.subTest(cell=cell):
                self.assertIsNone(ESTIMATE_MARKER_RE.search(cell))


if __name__ == "__main__":
    unittest.main()
