#!/usr/bin/env python3
"""Text pins for the `scripts:` frontmatter field and the session-script folder.

`references/lessons-schema.md` defines the field once, in its Pointer Fields
table, and describes the `Scripts/` folder in `## Session Scripts`.
`templates/lesson.md` carries the matching commented key and the optional
`## Session Script` section inside its fence.

Run with:  python -m pytest tests/test_session_script_schema_surfaces.py -q
"""

import unittest
from pathlib import Path

_PLUGIN = Path(__file__).resolve().parent.parent / "plugins" / "planwise"

SCHEMA_REF = _PLUGIN / "references" / "lessons-schema.md"
LESSON_TEMPLATE = _PLUGIN / "templates" / "lesson.md"

POINTER_HEADING = "## Pointer Fields — Authoritative Definition"


def _span_between(text: str, start_marker: str, end_marker: str) -> str:
    start = text.index(start_marker)
    end = text.index(end_marker, start)
    return text[start:end]


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8-sig")


class TestSchemaReference(unittest.TestCase):
    def test_pointer_fields_say_four_and_hold_one_scripts_row(self):
        span = _span_between(_read(SCHEMA_REF), "\n" + POINTER_HEADING + "\n", "\n## Promotion Target")
        self.assertIn("Four frontmatter fields answer four different questions.", span)
        rows = [line for line in span.splitlines() if line.startswith("| `scripts:` |")]
        self.assertEqual(len(rows), 1)

    def test_session_scripts_section_stands_once_before_title_cap(self):
        text = _read(SCHEMA_REF)
        self.assertEqual(text.splitlines().count("## Session Scripts"), 1)
        self.assertLess(text.index("\n## Session Scripts\n"), text.index("\n## Title Cap\n"))
        span = _span_between(text, "\n## Session Scripts\n", "\n## Title Cap\n")
        for flag in ("--attach", "--check", "--detach"):
            with self.subTest(flag=flag):
                self.assertIn(flag, span)

    def test_session_scripts_section_names_the_writers_of_the_field(self):
        span = _span_between(_read(SCHEMA_REF), "\n## Session Scripts\n", "\n## Title Cap\n")
        for sentence in (
            "`--attach` and `--detach` edit the `scripts:` field themselves, and nobody edits it by hand.",
            "`scripts/reconcile_lessons.py --renumber` gives a lesson a new id",
            "it moves the folder and rewrites the entries with it.",
        ):
            with self.subTest(sentence=sentence):
                self.assertIn(sentence, span)

    def test_archive_section_says_the_folder_stays(self):
        span = _span_between(_read(SCHEMA_REF), "\n## Archive\n", "\n" + POINTER_HEADING + "\n")
        self.assertIn("does not move with the lesson", span)


class TestLessonTemplate(unittest.TestCase):
    def test_scripts_key_stands_between_superseded_by_and_rule_as(self):
        lines = _read(LESSON_TEMPLATE).splitlines()
        starts = [
            next((i for i, line in enumerate(lines) if line.startswith(key)), None)
            for key in ("# superseded-by:", "# scripts:", "# rule-as:")
        ]
        self.assertNotIn(None, starts)
        self.assertEqual(starts, sorted(starts))

    def test_session_script_section_stands_in_the_fence_after_applies_to(self):
        fence = _span_between(_read(LESSON_TEMPLATE), "```yaml\n", "\n```\n")
        self.assertIn("\n## Session Script\n", fence)
        self.assertLess(fence.index("\n## Applies To\n"), fence.index("\n## Session Script\n"))


if __name__ == "__main__":
    unittest.main()
