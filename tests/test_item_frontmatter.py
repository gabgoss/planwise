#!/usr/bin/env python3
"""Unit tests for item_frontmatter.py, the frontmatter readers score_backlog re-exports.

Each moved name must be the same object through both modules, so every
`from score_backlog import X` keeps working. One round trip reads the same
fixture through both modules and expects the same dict.

Run with:  python -m pytest tests/test_item_frontmatter.py -q
"""

import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

# Allow imports whether pytest is launched from the repo root or scripts/.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import item_frontmatter
import score_backlog

MOVED_NAMES = ("read_item_frontmatter", "_text_level_scoring_fields", "_strip_inline_comment")


class TestReExportIdentity(unittest.TestCase):
    def test_each_moved_name_is_the_same_object_in_both_modules(self):
        for name in MOVED_NAMES:
            with self.subTest(name=name):
                self.assertIs(getattr(item_frontmatter, name), getattr(score_backlog, name))


class TestRoundTrip(unittest.TestCase):
    def test_same_fixture_reads_the_same_dict_through_both_modules(self):
        tmp = Path(tempfile.mkdtemp(prefix="item_frontmatter_test_"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        path = tmp / "item.md"
        path.write_text(
            "---\nid: 081\ncreated: 2026-08-12  # filed\nblocks: [007, 009]  # two\n"
            "refined: true\n---\n\n# Body\n",
            encoding="utf-8",
        )

        via_module = item_frontmatter.read_item_frontmatter(path)
        via_router = score_backlog.read_item_frontmatter(path)

        self.assertEqual(via_module, via_router)
        self.assertEqual(via_module["blocks"], ["007", "009"])
        self.assertIn("# Body", via_module["_body"])


class TestYamlErrorFallback(unittest.TestCase):
    """A block YAML cannot load is read at the text level, with its body."""

    COLON_TITLE = (
        "---\n"
        "id: 081\n"
        "title: Fix route: colon\n"
        "status: NOT_STARTED\n"
        "created: 2026-08-12  # filed\n"
        "blocks: [007, 009]  # two\n"
        "refined: true  # by the author\n"
        "---\n"
        "\n"
        "# Body\n"
    )

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="item_frontmatter_fallback_test_"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def _read(self, content: str) -> dict:
        path = self.tmp / "item.md"
        path.write_text(content, encoding="utf-8")
        return item_frontmatter.read_item_frontmatter(path)

    @unittest.skipUnless(item_frontmatter.HAS_YAML, "PyYAML is absent, so no block fails to load")
    def test_an_unquoted_colon_title_keeps_the_fields_and_the_body(self):
        fm = self._read(self.COLON_TITLE)

        self.assertEqual(fm["title"], "Fix route: colon")
        self.assertEqual(fm["id"], "081")
        self.assertEqual(fm["status"], "NOT_STARTED")
        self.assertEqual(fm["created"], "2026-08-12")
        self.assertEqual(fm["blocks"], ["007", "009"])
        self.assertEqual(fm["refined"], "true")
        self.assertEqual(fm["_body"], "\n# Body\n")
        self.assertEqual(fm["_line_count"], 10)
        # Line 3 of the file holds the title.
        self.assertIn("at line 3, column ", fm["_frontmatter_error"])
        self.assertNotIn("\n", fm["_frontmatter_error"])

    @unittest.skipUnless(item_frontmatter.HAS_YAML, "PyYAML is absent, so no block fails to load")
    def test_a_date_that_does_not_exist_takes_the_same_fallback(self):
        fm = self._read("---\nid: 081\ncreated: 2026-02-30\n---\n\n# Body\n")

        self.assertEqual(fm["created"], "2026-02-30")
        self.assertEqual(fm["_body"], "\n# Body\n")
        self.assertIn("day is out of range", fm["_frontmatter_error"])

    @unittest.skipUnless(item_frontmatter.HAS_YAML, "PyYAML is absent, so no block fails to load")
    def test_comments_stay_out_of_the_values_the_fallback_reads(self):
        fm = self._read(
            "---\n"
            "# imported from the old tracker\n"
            "id: 081\n"
            "title: Fix route: handle #5\n"
            "status: NOT_STARTED  # filed\n"
            'abbrev: "BUG"  # a defect\n'
            "  # an indented comment\n"
            "route_hint: C  # large\n"
            "route_dated: 2026-01-01  # by the author\n"
            "blocks: [007]\n"
            "---\n"
            "\n"
            "# Body\n"
        )

        self.assertEqual(fm["status"], "NOT_STARTED")
        self.assertEqual(fm["abbrev"], "BUG")
        self.assertEqual(fm["route_hint"], "C")
        self.assertEqual(fm["route_dated"], "2026-01-01")
        self.assertEqual(fm["id"], "081")
        self.assertEqual(fm["blocks"], ["007"])
        # A title can hold ` #` as text.
        self.assertEqual(fm["title"], "Fix route: handle #5")

    def test_a_leading_comment_does_not_hide_the_blocks_list(self):
        fm = self._read("---\n# filed\nid: 081\nblocks: [007]\n---\n\n# Body\n")

        self.assertEqual(fm["blocks"], ["007"])

    @unittest.skipUnless(item_frontmatter.HAS_YAML, "PyYAML is absent, so no block fails to load")
    def test_a_value_that_is_only_a_comment_reads_empty(self):
        fm = self._read(
            "---\nid: 081\ntitle: Fix route: colon\nstatus: # tbd\nabbrev: #x\n---\n\n# Body\n"
        )

        self.assertEqual(fm["status"], "")
        self.assertEqual(fm["abbrev"], "")

    def test_a_file_that_is_not_utf8_raises_and_has_a_reason(self):
        path = self.tmp / "item.md"
        path.write_bytes(b'---\nid: 081\ntitle: "caf\xe9"\n---\n\n# Body\n')

        # A reader that decides something from the item must not see "no data".
        with self.assertRaises(UnicodeDecodeError):
            item_frontmatter.read_item_frontmatter(path)
        self.assertEqual(item_frontmatter.unreadable_reason(path), "item.md is not valid UTF-8")

    @unittest.skipUnless(item_frontmatter.HAS_YAML, "PyYAML is absent, so no block fails to load")
    def test_the_reason_names_the_yaml_error_when_nothing_can_be_read(self):
        self._read("---\n[unclosed\n---\n\n# Body\n")

        reason = item_frontmatter.unreadable_reason(self.tmp / "item.md")

        self.assertIn("item.md has frontmatter that is not valid YAML (", reason)

    def test_a_block_with_no_key_to_read_still_returns_empty_dict(self):
        for content in ("---\n- one\n- two\n---\n\n# Body\n", "---\n[unclosed\n---\n\n# Body\n"):
            with self.subTest(content=content):
                self.assertEqual(self._read(content), {})

    def test_without_pyyaml_the_read_is_unchanged_and_names_no_error(self):
        with mock.patch.object(item_frontmatter, "HAS_YAML", False):
            fm = self._read(self.COLON_TITLE)
            error = item_frontmatter.frontmatter_yaml_error("title: Fix route: colon")

        self.assertEqual(
            sorted(fm), ["_body", "_line_count", "blocks", "created", "refined"]
        )
        self.assertIsNone(error)

    @unittest.skipUnless(item_frontmatter.HAS_YAML, "PyYAML is absent, so no block fails to load")
    def test_frontmatter_yaml_error_is_none_on_a_clean_block(self):
        self.assertIsNone(item_frontmatter.frontmatter_yaml_error('title: "Fix route: colon"'))
        self.assertIn(
            "mapping values", item_frontmatter.frontmatter_yaml_error("title: Fix route: colon")
        )


if __name__ == "__main__":
    unittest.main()
