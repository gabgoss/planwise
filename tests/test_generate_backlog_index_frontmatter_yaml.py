#!/usr/bin/env python3
"""An item whose frontmatter does not load as YAML still renders in the index,
because the scan reads each value at the text level. An unquoted `title:` that
holds `: ` is the common case.

The generator reports such an item as an anomaly, the same way it reports an
inverted `blocks:` edge: `--check` and the default report mode exit 1, and
`--write` prints the anomaly and still writes. An upgrade step that wrote the
index therefore counts the finding as one to fix by hand, never as a failed
write.

The fixtures reuse the generator suite's isolated temp planwise tree, and the
item repair suite's project builder for the upgrade case.

Run with:  python -m pytest -q -c pytest.ini tests/test_generate_backlog_index_frontmatter_yaml.py
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

# Allow imports whether pytest is launched from the repo root or tests/.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # tests/ itself, for the sibling imports below

import backlog_item_shape
import backlog_migration as bm
import generate_backlog_index as gbi
import generate_backlog_index_fixtures as tgb
import item_frontmatter
import reconcile_backlog
import test_migrate_backlog_items as items_suite

COLON_TITLE = "Fix the route: it prints no body"
QUOTED_TITLE = f'"{COLON_TITLE}"'
NEEDS_YAML = unittest.skipUnless(item_frontmatter.HAS_YAML, "PyYAML is absent, so no block fails to load")


class TestTextLevelReading(unittest.TestCase):
    """What the text-level readers make of one value."""

    def test_a_wrapped_or_block_value_reads_as_one_value(self):
        cases = (
            ("status", ">-\n  OPEN", "OPEN"),
            ("route_evidence", "|\n  one\n  two", "one\ntwo"),
            ("title", '"A long\n  title" # note', "A long title"),
            ("title", "Fix: this\n  and that", "Fix: this and that"),
            ("blocks", "\n  - 007\n  - 009", "\n  - 007\n  - 009"),
        )
        for key, value, expected in cases:
            with self.subTest(value=value):
                self.assertEqual(item_frontmatter.text_level_value(key, value), expected)

    def test_a_comment_after_a_quote_closes_is_dropped(self):
        cases = (
            ('title: "Fix the crash\n  on exit"\n  # note\n', 'title: "Fix the crash\n  on exit"\n'),
            ('title:\n  "Fix crash\n  #123"\n', 'title:\n  "Fix crash\n  #123"\n'),
            ("title: 'it''s\n  # kept'\n# gone\n", "title: 'it''s\n  # kept'\n"),
        )
        for raw, expected in cases:
            with self.subTest(raw=raw):
                self.assertEqual(item_frontmatter.strip_comment_lines(raw), expected)


class TestOtherReadersAgreeOnStatus(unittest.TestCase):
    """A comment after `status:` leaves every reader with the status alone."""

    def test_a_closed_item_with_a_comment_reads_as_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "BB-001-01-INFRA-Fixture.md"
            path.write_bytes(items_suite.item_text(1, status="COMPLETE # shipped"))

            graded, unreadable = backlog_item_shape.graded_items(tmp)
            _display, _key, status, _closed = reconcile_backlog._read_item(path)

        self.assertEqual((graded, unreadable, status), ([], 0, "COMPLETE"))


class TestFrontmatterYamlEntries(unittest.TestCase):
    """The pure check over already-scanned item dicts."""

    def test_an_item_with_a_recorded_error_is_flagged(self):
        broken = tgb._make_item(1)
        broken["_frontmatter_error"] = "mapping values are not allowed here at line 3, column 12"

        (entry,) = gbi._frontmatter_yaml_anomalies([broken, tgb._make_item(2)])

        self.assertEqual(entry["id"], "001")
        self.assertIn("frontmatter YAML -- 001", entry["reason"])
        self.assertIn("does not load as YAML (mapping values are not allowed here", entry["reason"])

    def test_an_item_with_no_recorded_error_is_not_flagged(self):
        self.assertEqual(gbi._frontmatter_yaml_anomalies([tgb._make_item(1)]), [])


@NEEDS_YAML
class TestFrontmatterYamlCli(tgb._GeneratorFixtureBase):
    """The check wired into the default mode, `--check` and `--write`."""

    def test_the_scan_records_the_error_and_keeps_the_authored_value(self):
        fields = gbi._scan_one_file(self.write_item("041", title=COLON_TITLE))

        self.assertEqual(fields["title"], COLON_TITLE)
        self.assertIn("line 3", fields["_frontmatter_error"])

    def test_a_value_that_breaks_its_tag_is_reported_and_stops_nothing(self):
        # PyYAML raises KeyError and AttributeError on these two, not YAMLError.
        self.write_item("041", extra_frontmatter="route_hint: !!bool maybe\n")
        self.write_item("042", extra_frontmatter="route_dated: !!timestamp soon\n")

        code, _out, err = self.run_main("--write")

        self.assertEqual(code, 0)
        self.assertIn("KeyError: 'maybe' in `route_hint:` at line 9", err)
        self.assertIn("in `route_dated:` at line 9", err)

    def test_a_date_that_does_not_exist_names_its_line_and_asks_for_a_correction(self):
        self.write_item("041", created="2026-02-30")

        _code, _out, err = self.run_main("--dry-run")

        self.assertIn("day is out of range for month in `created:` at line 7", err)
        self.assertIn('To fix it, correct that line, and quote a value that holds ": "', err)

    def test_a_comment_line_stays_out_of_the_value_above_it(self):
        path = self.write_item("041", title="Fix x", priority="High # raised",
                               extra_frontmatter="# a note\n")
        path.write_text(path.read_text(encoding="utf-8").replace("title: Fix x\n", "title: Fix x\n# a note\n"),
                        encoding="utf-8")

        fields = gbi._scan_one_file(path)

        self.assertEqual((fields["title"], fields["priority"], fields["blocks"]), ("Fix x", "High", []))

    def test_a_title_keeps_its_hash(self):
        fields = gbi._scan_one_file(self.write_item("041", title='"Close issue # 3"'))

        self.assertEqual(fields["title"], "Close issue # 3")

    def test_the_named_line_is_the_bad_one_not_a_value_that_wraps(self):
        error = item_frontmatter.frontmatter_yaml_error(
            'id: 041\ntitle: "A long title that\n  wraps"\ncreated: 2026-02-30\n')

        self.assertEqual(error, "day is out of range for month in `created:` at line 5")

    def test_an_unclosed_quote_also_names_the_line_that_opens_it(self):
        error = item_frontmatter.frontmatter_yaml_error('id: 041\ntitle: "Fix x\nblocks: []\n')

        self.assertIn("in the value that opens at line 3", error)

    def test_a_hash_line_inside_a_value_stays(self):
        raw = 'title: "Fix the crash from\n  #123"\nevidence: |\n  # heading\n# gone\nstatus: OPEN\n  # gone too\n'

        self.assertEqual(
            item_frontmatter.strip_comment_lines(raw),
            'title: "Fix the crash from\n  #123"\nevidence: |\n  # heading\nstatus: OPEN\n',
        )

    def test_a_comment_after_a_quoted_title_is_dropped(self):
        fields = gbi._scan_one_file(self.write_item("041", title='"Fix x" # note'))

        self.assertEqual(fields["title"], "Fix x")

    def test_a_value_that_is_only_a_comment_is_empty(self):
        path = self.write_item("041", status="# later")

        with self.assertRaisesRegex(gbi.GeneratorError, "frontmatter key 'status' is empty"):
            gbi._scan_one_file(path)

    def test_a_clean_item_gains_no_key(self):
        fields = gbi._scan_one_file(self.write_item("042", title=QUOTED_TITLE))

        self.assertNotIn("_frontmatter_error", fields)

    def test_dry_run_exits_one_and_names_only_the_broken_item(self):
        self.write_item("041", title=COLON_TITLE)
        self.write_item("042", title="An ordinary item")

        code, _out, err = self.run_main("--dry-run")

        self.assertEqual(code, 1)
        self.assertIn("Anomaly: frontmatter YAML -- 041", err)
        self.assertNotIn("-- 042", err)

    def test_write_reports_the_item_and_still_writes_its_row(self):
        self.write_item("041", title=COLON_TITLE)

        code, _out, err = self.run_main("--write")

        self.assertEqual(code, 0)
        self.assertIn("Anomaly: frontmatter YAML -- 041", err)
        index = (self.backlog_dir / "00-Index-Backlog.md").read_text(encoding="utf-8")
        self.assertIn(COLON_TITLE, index)

    def test_check_exits_one_after_a_clean_write_and_lists_it_in_json(self):
        self.write_item("041", title=COLON_TITLE)
        self.run_main("--write")

        code, out, err = self.run_main("--check", "--json")

        self.assertEqual(code, 1)
        self.assertIn("frontmatter YAML -- 041", err)
        self.assertIn("041", [entry["id"] for entry in json.loads(out)["anomaly"]])

    def test_a_quoted_title_passes_every_mode(self):
        self.write_item("041", title=QUOTED_TITLE)

        dry_code, _out, dry_err = self.run_main("--dry-run")
        write_code, _out, write_err = self.run_main("--write")
        check_code, _out, check_err = self.run_main("--check")

        self.assertEqual((dry_code, write_code, check_code), (0, 0, 0))
        for err in (dry_err, write_err, check_err):
            self.assertNotIn("frontmatter YAML", err)

    def test_without_pyyaml_nothing_is_reported(self):
        self.write_item("041", title=COLON_TITLE)

        with mock.patch.object(item_frontmatter, "HAS_YAML", False):
            code, _out, err = self.run_main("--dry-run")

        self.assertEqual(code, 0)
        self.assertNotIn("frontmatter YAML", err)

    def _checked_item_only(self) -> list:
        """Run `--check` in process and return what it names as item findings alone."""
        naming = gbi._index_naming(self.backlog_dir / "00-Index-Backlog.md")
        config = gbi.load_config(Path(gbi.__file__), config_path=self.config_path)
        found: list = []
        with mock.patch("sys.stdout"), mock.patch("sys.stderr"):
            code = gbi._cmd_check(self.backlog_dir, self.archive_dir, config["_index_path"], naming, config,
                                  json_out=False, item_only=found)
        self.assertEqual(code, 1)
        return [entry["id"] for entry in found]

    def test_check_names_the_finding_when_it_is_the_only_one(self):
        self.write_item("041", title=COLON_TITLE)
        self.run_main("--write")

        self.assertEqual(self._checked_item_only(), ["041"])

    def test_check_names_nothing_when_the_index_has_drifted_too(self):
        self.write_item("041", title=COLON_TITLE)
        self.run_main("--write")
        self.write_item("042", title="Filed after the write")

        self.assertEqual(self._checked_item_only(), [])


@NEEDS_YAML
class TestUpgradeStepWithABrokenTitle(unittest.TestCase):
    """An upgrade step that wrote the index does not fail on a title it never touched."""

    def test_the_item_repair_ends_migrated_and_lists_the_finding(self):
        repairable = items_suite.item_text(1, footer=None)
        broken = items_suite.item_text(2).replace(b'title: "A fixture item"', f"title: {COLON_TITLE}".encode())
        with tempfile.TemporaryDirectory() as tmp:
            cfg, _backlog = items_suite._project(Path(tmp), {1: repairable, 2: broken})

            report = items_suite._run(cfg)

        self.assertEqual(report.state, "migrated", report.detail)
        self.assertEqual((report.generator_write_exit, report.generator_check_exit), (0, 1))
        (finding,) = report.item_findings
        self.assertIn("frontmatter YAML -- 002", finding)
        lines = items_suite.mbi._banner_lines(report)
        self.assertIn("  generator --check: clean apart from item findings", lines)
        self.assertIn(f"  fix by hand: {finding}", lines)

    def test_the_item_repair_reads_the_keys_under_a_leading_comment(self):
        item = items_suite.item_text(1, extra_fm=("blocked_by: 007",)).replace(b"---\n", b"---\n# note\n", 1)
        with tempfile.TemporaryDirectory() as tmp:
            cfg, backlog = items_suite._project(Path(tmp), {1: item})

            report = items_suite._run(cfg)
            repaired = items_suite._item_path(backlog, 1).read_text(encoding="utf-8")

        self.assertEqual(report.state, "migrated", report.detail)
        self.assertIn("- `blocked_by`: 007", repaired)

    def test_the_index_migration_banner_names_the_finding(self):
        report = bm.BacklogMigrationReport(state="migrated", index_path=Path("Backlog") / "00-Index-Backlog.md",
                                           generator_write_exit=0, generator_check_exit=1, git_dirty=False,
                                           item_findings=["frontmatter YAML -- 002 does not load"])

        lines = bm._banner_lines(report)

        self.assertIn("    generator --check:      clean apart from item findings", lines)
        self.assertIn("    fix by hand: frontmatter YAML -- 002 does not load", lines)

    def test_a_check_with_no_item_finding_still_asks_for_a_second_run(self):
        report = bm.BacklogMigrationReport(state="migrated", index_path=Path("Backlog") / "00-Index-Backlog.md",
                                           generator_write_exit=0, generator_check_exit=1, git_dirty=False)

        self.assertIsNone(bm.check_verdict(report))


if __name__ == "__main__":
    unittest.main()
