"""Haiku keeps lookups, counts and file search. Opus grades work against its requirements.

Pins the agent-assignment tables and the Haiku naming examples of the shipped plugin.
"""

import re
import unittest
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parent.parent / "plugins" / "planwise"
TABLE_FILES = {
    "references/session-context-budget.md",
    "references/session-planning-protocol.md",
    "templates/task-file.md",
}
NAMING_FILES = ("handlers/plan.md", "references/session-planning-protocol.md")
GRADING = "grading work against its requirements"
GRADING_WORDS = re.compile(r"\b(validat|verif|grad|review|audit)\w*", re.IGNORECASE)
BAD_NAME_START = ("Verif", "Validat", "Review", "Grade", "Audit")
HAIKU_NAME = re.compile(r"\bHaiku-([A-Za-z]+)")  # in a file name, and as a bare task name

# The texts before the change, typed as literals for the known-bad arm.
OLD_HAIKU_ROWS = (
    "| Lookups, validation | **Haiku** | Counts, find files, verify |",
    "> | Lookups, validation, counts | **Haiku** | File search, FK validation, list columns |",
    "| **Haiku** | Lookups, validation, counts, file search |",
)
OLD_OPUS_ROWS = (
    "| Architecture/decisions | **Opus** | Design, trade-offs, analysis |",
    "> | Architecture, complex decisions | **Opus** | Data model design, trade-offs, analysis |",
    "| **Opus** | Architecture decisions, trade-offs, complex analysis |",
)
OLD_EXAMPLE_NAMES = (
    "PI-S01-01-01-Haiku-Verify.md",
    "MPW-S01-01-01-Haiku-ValidatePartContent.md",
    "> Last Completed: PRJ-S01-02-01 (Haiku-ValidateInputs)",
    "> | 1    | Haiku-ValidateInputs        | COMPLETE | 2026-02-17 13:45 |",
)


def row_cells(line):
    """Return the cells of a table row, also behind a quote mark, else None."""
    text = re.sub(r"^(>\s*)+", "", line.strip())
    if not text.startswith("|"):
        return None
    return [cell.strip() for cell in text.strip("|").split("|")]


def haiku_row_problems(line):
    """Name what is wrong with a row that holds a Haiku cell."""
    cells = row_cells(line)
    if cells is None or "**Haiku**" not in cells:
        return []
    others = [cell for cell in cells if cell != "**Haiku**"]
    problems = []
    if any(GRADING_WORDS.search(cell) for cell in others):
        problems.append("Haiku row names validation, verification, grading, review or audit")
    lowered = " ".join(others).lower()
    if "lookups" not in lowered or "counts" not in lowered:
        problems.append("Haiku row does not name lookups and counts")
    return problems


def opus_row_problems(line):
    """Name what is wrong with a row that holds an Opus cell."""
    cells = row_cells(line)
    if cells is None or "**Opus**" not in cells:
        return []
    if GRADING not in line:
        return ["Opus row does not name grading work against its requirements"]
    return []


def example_name_problems(name):
    """Name what is wrong with each Haiku task name of a text."""
    return [f"{stem} is a verification task" for stem in HAIKU_NAME.findall(name) if stem.startswith(BAD_NAME_START)]


def read_lines(relative):
    return (PLUGIN_ROOT / relative).read_text(encoding="utf-8-sig").splitlines()


def shipped_markdown():
    yield from sorted(PLUGIN_ROOT.rglob("*.md"))


def rows_with_cell(cell):
    """Yield (relative path, line) for each table row that holds the cell."""
    for path in shipped_markdown():
        relative = path.relative_to(PLUGIN_ROOT).as_posix()
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            cells = row_cells(line)
            if cells is not None and cell in cells:
                yield relative, line


class TestHaikuRows(unittest.TestCase):
    def test_every_haiku_row_keeps_lookups_and_counts_only(self):
        rows = list(rows_with_cell("**Haiku**"))
        self.assertGreaterEqual(len(rows), 3)
        self.assertLessEqual(TABLE_FILES, {relative for relative, _ in rows})
        for relative, line in rows:
            with self.subTest(file=relative, row=line):
                self.assertEqual(haiku_row_problems(line), [])


class TestOpusRows(unittest.TestCase):
    def test_the_opus_row_of_each_table_names_grading(self):
        for relative in sorted(TABLE_FILES):
            with self.subTest(file=relative):
                lines = read_lines(relative)
                opus = [ln for ln in lines if "**Opus**" in (row_cells(ln) or [])]
                self.assertEqual(len(opus), 1)
                self.assertEqual(opus_row_problems(opus[0]), [])
                others = [
                    ln
                    for ln in lines
                    if {"**Haiku**", "**Sonnet**"} & set(row_cells(ln) or [])
                ]
                self.assertTrue(others)
                for line in others:
                    self.assertNotIn(GRADING, line)


class TestNamingExamples(unittest.TestCase):
    def test_both_files_show_the_same_lookup_example(self):
        names = []
        for relative in NAMING_FILES:
            with self.subTest(file=relative):
                rows = [ln for ln in read_lines(relative) if ln.startswith("| Task (Haiku) |")]
                self.assertEqual(len(rows), 1)
                cells = row_cells(rows[0])
                self.assertEqual(len(cells), 3)
                names.append(cells[2])
        self.assertEqual(len(set(names)), 1)

    def test_no_haiku_task_name_is_a_verification_task(self):
        named = set()
        for path in shipped_markdown():
            relative = path.relative_to(PLUGIN_ROOT).as_posix()
            text = path.read_text(encoding="utf-8-sig")
            if HAIKU_NAME.search(text):
                named.add(relative)
            with self.subTest(file=relative):
                self.assertEqual(example_name_problems(text), [])
        self.assertLessEqual({*NAMING_FILES, "examples/sample-scaffolding-output.md", "references/read-confirm-act-protocol.md",
                              "references/session-execution-protocol.md"}, named)


class TestKnownBadArm(unittest.TestCase):
    def test_old_haiku_rows_fail(self):
        for row in OLD_HAIKU_ROWS:
            with self.subTest(row=row):
                self.assertTrue(haiku_row_problems(row))

    def test_old_opus_rows_fail(self):
        for row in OLD_OPUS_ROWS:
            with self.subTest(row=row):
                self.assertTrue(opus_row_problems(row))

    def test_old_example_names_fail(self):
        for name in OLD_EXAMPLE_NAMES:
            with self.subTest(name=name):
                self.assertTrue(example_name_problems(name))


if __name__ == "__main__":
    unittest.main()
