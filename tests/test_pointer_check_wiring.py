#!/usr/bin/env python3
"""Text-pin tests for the pointer check at the three promotion-log writers.

`parse_lessons.py --pointer-check` reports a landed lesson with no promotion-log
row and a newly added `rule-as:` key. It runs only where a writer step names it.
Three steps write a promotion-log row: the curate workflow's section 4.3, the
harvest handler's Stage 4 and the lessons handler's Stage 7. Each must name the
check once, after its own writes, and say what exit 1 and exit 3 mean there.
Harvest never halts, so its exit 1 joins the run-end report; the other two stop.

Run with:  python -m pytest tests/test_pointer_check_wiring.py -q
"""

import re
import unittest
from pathlib import Path

PLUGIN = Path(__file__).resolve().parent.parent / "plugins" / "planwise"
CURATE = PLUGIN / "references" / "lessons-curate-workflow.md"
HARVEST = PLUGIN / "handlers" / "harvest.md"
LESSONS = PLUGIN / "handlers" / "lessons.md"

COMMAND = re.compile(r"parse_lessons\.py --config \S+ --pointer-check")

# (file, section start, section end, the last write the check must follow).
# Curate sets `applied-as:` and drops `rule-as:` in the frontmatter list that
# closes section 4.3, so the check follows that list, not the status flip.
WRITERS = (
    (CURATE, "### 4.3 Update the Rule Promotion Log, then flip the lesson",
     "### 4.4 Archive move", "Write the log row before the frontmatter flip"),
    (HARVEST, "#### Stage 4: Land", "### Step 5: Failure Classification",
     "**Writes:**"),
    (LESSONS, "### Stage 7: Log", "### Promotion Error Handling",
     "scripts/promotion_log.py"),
)


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _span_between(text: str, start_marker: str, end_marker: str) -> str:
    start = text.index(start_marker)
    return text[start:text.index(end_marker, start)]


class PointerCheckWiringTests(unittest.TestCase):
    def _tail(self, section: str) -> str:
        """The section text from the pointer-check command on."""
        match = COMMAND.search(section)
        if match is None:
            self.fail("no pointer-check command in the section")
        return section[match.start():]

    def test_each_writer_file_names_the_check_once(self):
        for path, *_ in WRITERS:
            with self.subTest(file=path.name):
                self.assertEqual(len(COMMAND.findall(_read(path))), 1)

    def test_the_check_sits_in_the_writer_step_after_its_writes(self):
        for path, start, end, writer in WRITERS:
            with self.subTest(file=path.name):
                section = _span_between(_read(path), start, end)
                tail = self._tail(section)
                self.assertLess(section.index(writer), len(section) - len(tail))

    def test_each_writer_says_what_exit_3_means(self):
        for path, start, end, _ in WRITERS:
            with self.subTest(file=path.name):
                tail = self._tail(_span_between(_read(path), start, end))
                self.assertIn("exit 3", tail)
                self.assertIn("not-run line", tail)

    def test_finding_lines_are_read_on_exit_3_too(self):
        # The script exits 3 when one clause did not run, even after the other
        # clause printed finding lines.
        for path, start, end, _ in WRITERS:
            with self.subTest(file=path.name):
                tail = self._tail(_span_between(_read(path), start, end))
                self.assertIn("on exit 1 and on exit 3", tail)

    def test_an_unreadable_file_error_is_reported(self):
        # Exit 1 with no finding line means an unreadable lesson or log file,
        # and the script then prints only an `Error:` line on stderr.
        for path, start, end, _ in WRITERS:
            with self.subTest(file=path.name):
                tail = self._tail(_span_between(_read(path), start, end))
                self.assertIn("exit 1 with no finding line", tail)
                self.assertIn("`Error:` line", tail)

    def test_curate_and_lessons_stop_only_on_their_own_lessons(self):
        # The check reads every lesson, so a finding on an older lesson is
        # reported as pre-existing and never stops the run.
        for path, start, end, _ in (WRITERS[0], WRITERS[2]):
            with self.subTest(file=path.name):
                tail = self._tail(_span_between(_read(path), start, end))
                self.assertRegex(tail, r"stops the run")
                self.assertIn("pre-existing", tail)

    def test_harvest_reports_a_finding_and_never_halts(self):
        path, start, end, _ = WRITERS[1]
        tail = self._tail(_span_between(_read(path), start, end))
        self.assertIn("each one joins the run-end report as a finding", tail)
        self.assertIn("never halts", tail)


if __name__ == "__main__":
    unittest.main()
