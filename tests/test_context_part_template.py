#!/usr/bin/env python3
"""Shape tests for templates/consolidated-context-part.md.

The template fixes the file in which a Discovery plan hands one sprint, or one
set of shared decisions, to a later plan. A lint and a handler read its exact
headings and header lines, so this module holds them as literal tables. The
work item sections share their names with the backlog item template, and the
tests read both files, so neither can drift alone.

The sprint body holds a three-backtick fence inside a four-backtick one. The
headings are therefore read with `markdown_parser.fenced_lines`, which keeps a
fence stack.

Run with:  python -m pytest tests/test_context_part_template.py -q
"""

import re
import sys
import unittest
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parent.parent / "plugins" / "planwise"
sys.path.insert(0, str(PLUGIN_ROOT / "scripts"))

from markdown_parser import (
    data_rows,
    extract_headings,
    fenced_lines,
    section_span,
    split_row_cells_code_aware,
)
from score_backlog import ROUTE_B_MAX_STEPS

PART_TEMPLATE = PLUGIN_ROOT / "templates" / "consolidated-context-part.md"
BACKLOG_TEMPLATE = PLUGIN_ROOT / "templates" / "backlog-item.md"

SPRINT_H2 = [
    "What This Enables", "Sessions", "Work Items", "Decisions",
    "Open Questions", "Deferred and Out of Scope",
]
REFERENCE_H2 = [
    "What This Enables", "Decisions", "Conventions",
    "Open Questions", "Deferred and Out of Scope",
]
SPRINT_HEADER = ["Scope", "Sprint", "Purpose", "Depends On Parts", "Sources"]
REFERENCE_HEADER = ["Scope", "Purpose", "Depends On Parts", "Sources"]
ITEM_HEADER = [
    "Agent", "Session", "Depends On", "Output Estimate", "Working Estimate", "Source",
]
ITEM_H4 = [
    "Summary", "Problem", "Resolution", "Files Touched", "Verification",
    "Acceptance Criteria",
]
DECISION_COLUMNS = ["ID", "Decision", "Rationale", "Source"]
DEFERRED_COLUMNS = ["Source", "Finding", "Target", "Reason"]
FILES_COLUMNS = ["Path", "Role", "Size"]
SPRINT_TABLES = [
    ["#", "Name", "Objective", "Mode", "Work Items"],
    FILES_COLUMNS, DECISION_COLUMNS, DEFERRED_COLUMNS,
]
REFERENCE_TABLES = [DECISION_COLUMNS, DEFERRED_COLUMNS]
ROLES = ["READ", "EDIT", "CREATE"]
QUESTION_LABELS = ["Options:", "Recommendation:", "Answer:"]
RULE_LABELS = [
    "Kinds.", "File.", "One work item, one task.", "Self-contained.", "Steps.",
    "Citation form.", "Source lines.", "A home for every section.", "A whole file.",
    "A decision of the user.", "Questions.", "Size.", "Empty sections.", "Two passes.",
]

_HEADING = re.compile(r"(#{1,6}) (.+)")
_HEADER_LINE = re.compile(r"\*\*([^*:]+):\*\* (.+)")


def read_lines(path):
    return path.read_text(encoding="utf-8").splitlines()


def fence_after(lines, heading):
    """The text lines of the first fenced block that follows the heading line `heading`."""
    fenced = fenced_lines(lines)
    at = next(i for i, line in enumerate(lines) if i not in fenced and line == heading)
    start = next(i for i in range(at, len(lines)) if i in fenced)
    end = start
    while end + 1 < len(lines) and end + 1 in fenced:
        end += 1
    return lines[start + 1:end]


def headings(lines, level):
    """Heading texts of one level, outside every fence of `lines`."""
    fenced = fenced_lines(lines)
    found = (_HEADING.fullmatch(line) for i, line in enumerate(lines) if i not in fenced)
    return [m.group(2) for m in found if m and len(m.group(1)) == level]


def header_lines(lines, stop):
    """(label, value) of each bold-label line before the first line that starts with `stop`."""
    end = next(i for i, line in enumerate(lines) if line.startswith(stop))
    return [m.groups() for m in map(_HEADER_LINE.fullmatch, lines[:end]) if m]


def table_headers(lines):
    """The header cells of every table: the row above each separator row."""
    return [
        split_row_cells_code_aware(lines[i - 1])
        for i, line in enumerate(lines)
        if i and re.fullmatch(r"\|(?:-+\|)+", line)
    ]


def question_labels(block):
    """The label that opens each non-heading line of a question block."""
    return [line.split(":")[0] + ":" for line in block if line and not line.startswith("#")]


class PartTemplateCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lines = read_lines(PART_TEMPLATE)
        cls.backlog = read_lines(BACKLOG_TEMPLATE)
        cls.sprint = fence_after(cls.lines, "## Sprint Part")
        cls.reference = fence_after(cls.lines, "## Reference Part")
        cls.item = cls.sprint[cls.sprint.index("### W01: {Title}") + 1:]
        cls.rules_span = section_span(cls.lines, "## Rules")
        cls.rules = cls.lines[slice(*cls.rules_span)]


class TestBodies(PartTemplateCase):
    def test_template_sections(self):
        names = [h.title for h in extract_headings("\n".join(self.lines)) if h.level == 2]
        self.assertEqual(names, ["Sprint Part", "Reference Part", "Rules"])

    def test_sprint_h2_order(self):
        self.assertEqual(headings(self.sprint, 2), SPRINT_H2)

    def test_reference_h2_order(self):
        found = headings(self.reference, 2)
        self.assertNotIn("Sessions", found)
        self.assertNotIn("Work Items", found)
        self.assertEqual(found, REFERENCE_H2)

    def test_sprint_header_lines(self):
        found = header_lines(self.sprint, "---")
        self.assertEqual([label for label, _ in found], SPRINT_HEADER)
        self.assertEqual(found[0], ("Scope", "sprint"))

    def test_reference_header_lines(self):
        found = header_lines(self.reference, "---")
        self.assertEqual([label for label, _ in found], REFERENCE_HEADER)
        self.assertEqual(found[0], ("Scope", "reference"))

    def test_table_columns(self):
        self.assertEqual(table_headers(self.sprint), SPRINT_TABLES)
        self.assertEqual(table_headers(self.reference), REFERENCE_TABLES)


class TestWorkItem(PartTemplateCase):
    def test_item_header_lines(self):
        found = header_lines(self.item, "#### ")
        self.assertEqual([label for label, _ in found], ITEM_HEADER)

    def test_item_sections(self):
        self.assertEqual(headings(self.sprint, 4), ITEM_H4)

    def test_heading_after_the_inner_fence_is_read(self):
        """Positive control: the reader leaves the inner fence, and skips what is in it."""
        inner = fenced_lines(self.sprint)
        after = self.sprint.index("#### Acceptance Criteria")
        self.assertTrue(inner)
        self.assertGreater(after, max(inner))
        self.assertIn("Acceptance Criteria", headings(self.sprint, 4))
        self.assertIn("# expect: {expected output}", self.sprint)
        self.assertEqual(len(headings(self.sprint, 1)), 1)


class TestBacklogItemParity(PartTemplateCase):
    def test_item_sections_exist_in_the_backlog_item(self):
        body = fence_after(self.backlog, "## Body Structure")
        files = fence_after(self.backlog, "### Files Touched (Optional)")
        for name in headings(self.sprint, 4):
            with self.subTest(section=name):
                self.assertIn(f"## {name}", files if name == "Files Touched" else body)

    def test_files_touched_columns_and_roles(self):
        files = fence_after(self.backlog, "### Files Touched (Optional)")
        self.assertEqual(table_headers(files), [FILES_COLUMNS])
        self.assertIn(FILES_COLUMNS, table_headers(self.sprint))
        role_line = next(line for line in self.backlog if "`Role` is one of" in line)
        role_text = role_line.split("`Role` is one of")[1].split(".")[0]
        self.assertEqual(re.findall(r"`([A-Z]+)`", role_text), ROLES)
        row = self.sprint[self.sprint.index("| Path | Role | Size |") + 2]
        self.assertEqual(re.findall(r"[A-Z]{2,}", split_row_cells_code_aware(row)[1]), ROLES)

    def test_question_block_labels(self):
        ours = fence_after(self.lines, "## Rules")
        theirs = fence_after(self.backlog, "### Executable shape")
        self.assertEqual(question_labels(theirs), QUESTION_LABELS)
        self.assertEqual(question_labels(ours), QUESTION_LABELS)


class TestRules(PartTemplateCase):
    def test_one_bullet_per_rule(self):
        bullets = [line for line in self.rules if line.startswith("- ")]
        labels = [re.match(r"- \*\*(.+?)\*\* \S", line) for line in bullets]
        self.assertEqual([m and m.group(1) for m in labels], RULE_LABELS)

    def rule(self, label):
        """The text of the one bullet that opens with the bold `label`."""
        opener = f"- **{label}** "
        texts = [line[len(opener):] for line in self.rules if line.startswith(opener)]
        self.assertEqual(len(texts), 1, label)
        return texts[0]

    def test_file_rule_names_the_kind_that_holds_conventions(self):
        self.assertIn("Conventions", headings(self.reference, 2))
        self.assertNotIn("Conventions", headings(self.sprint, 2))
        text = self.rule("File.")
        self.assertIn("In a reference part, `Conventions` is the one optional section.", text)
        self.assertIn("A sprint part holds no Conventions section.", text)

    def test_steps_rule_states_what_the_lint_asks(self):
        expect = next(line for line in self.item if line.startswith("# expect:"))
        text = self.rule("Steps.")
        for sentence in (
            "Each file that a step opens with has a Files Touched row with the same path.",
            (
                "A Path cell holds one path from the project root, with no line number, "
                "and a Role cell holds one of the three words alone."
            ),
            (
                "The Verification fence holds a command and states its expected result, "
                f"on a line such as `{expect}`."
            ),
        ):
            with self.subTest(sentence=sentence):
                self.assertIn(sentence, text)

    def test_step_cap_is_the_route_b_cap(self):
        caps = re.findall(r"at most (\d+) numbered steps", "\n".join(self.rules))
        self.assertEqual(caps, [str(ROUTE_B_MAX_STEPS)])

    def test_mapping_table_rows(self):
        first, end = data_rows(self.lines, self.rules_span)
        rows = [split_row_cells_code_aware(line) for line in self.lines[first:end]]
        self.assertEqual([row[0] for row in rows], ["header lines", *ITEM_H4])
        self.assertTrue(all(len(row) == 2 and row[1] for row in rows), rows)
        self.assertEqual(table_headers(self.rules), [["Work item field", "Task file section"]])


if __name__ == "__main__":
    unittest.main()
