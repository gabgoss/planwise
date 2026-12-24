#!/usr/bin/env python3
"""Unit tests for parse_lessons.py: the single ID-cell regex (bare, bold,
linked, any digit count), both on-disk index shapes (legacy Master Table
and generated hub/leaf/shard family), duplicate-id reporting (on disk and
inside the index, always by id with every path — never last-wins), and the
`--next-id` allocation union across disk, the generated family, and a
legacy Master Table.

Every fixture is built from explicit bytes (`write_bytes`), never
`write_text`, so a bare CR embedded mid-cell survives byte-exact into the
row-splitting test below rather than being translated away by the fixture
itself.

Run with:  python -m pytest tests/test_parse_lessons.py -q
"""

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

# Allow imports whether pytest is launched from the repo root or tests/.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import config_loader
import parse_lessons
from parse_lessons import (
    collect_all_known_ids,
    compute_next_id,
    parse_index,
    parse_legacy_master_table,
)
from temp_tree import remove_tree

MASTER_TABLE_HEADER = (
    b"| ID | Title | Category | Severity | Language | Technology | Domain | Source | Status |\n"
    b"|----|-------|----------|----------|----------|------------|--------|--------|--------|\n"
)

# A Rule Promotion Log row carries a lesson id in its SECOND cell and lives
# in a different section. It must never be read as a Master-Table entry.
PROMOTION_LOG = (
    b"\n---\n\n## Rule Promotion Log\n\n"
    b"| Date | Lesson ID | Artifact Created | File |\n"
    b"|------|-----------|-----------------|------|\n"
    b"| 2026-01-01 | LL-999 | fixture-artifact | references/fixture.md |\n"
)


def _row(id_cell: bytes, n: int) -> bytes:
    """One 9-cell fixture row, matching MASTER_TABLE_HEADER's column count."""
    return (
        b"| " + id_cell + b" | Fixture lesson " + str(n).encode("ascii")
        + b" | process | medium | - | - | PROC | fixture | documented |\n"
    )


class _ParseLessonsFixtureBase(unittest.TestCase):
    """Builds an isolated temp planwise tree (config.yaml + lessons index +
    lesson files) so parse_lessons functions run against a hermetic copy
    instead of the live project's lessons index. Fixtures are written with
    `write_bytes` throughout.
    """

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="parse_lessons_test_"))
        self.addCleanup(remove_tree, self.tmp)

        self.planwise_dir = self.tmp / "planwise"
        self.lessons_dir = self.planwise_dir / "LessonsLearned"
        self.archive_dir = self.lessons_dir / "Archive"
        self.lessons_dir.mkdir(parents=True, exist_ok=True)
        self.index_path = self.lessons_dir / "00-Index-LessonsLearned.md"

        (self.planwise_dir / "config.yaml").write_bytes(
            b'project:\n'
            b'  name: "ParseLessonsFixtureProject"\n'
            b'  lessons_dir: "LessonsLearned"\n'
            b'  index_files:\n'
            b'    lessons: "00-Index-LessonsLearned.md"\n'
        )

        # load_config() reads --config from sys.argv; inject it for the test.
        saved_argv = sys.argv
        self.addCleanup(lambda: setattr(sys, "argv", saved_argv))
        sys.argv = [
            "test_parse_lessons",
            "--config",
            str(self.planwise_dir / "config.yaml"),
        ]
        self.config = config_loader.load_config()

    def write_legacy_index(self, body: bytes) -> Path:
        content = (
            b"# Lessons Learned Index\n\n"
            b"**Purpose:** Fixture index.\n\n"
            b"---\n\n"
            b"## Master Table\n\n"
            + MASTER_TABLE_HEADER
            + body
            + PROMOTION_LOG
        )
        self.index_path.write_bytes(content)
        return self.index_path

    def write_generated_family(
        self, hub_rows: bytes, leaf_range: tuple, leaf_rows: bytes,
        shard_range: tuple, shard_rows: bytes,
    ) -> None:
        hub_content = (
            b"# Lessons Learned Index\n\n"
            b"**Purpose:** Fixture index.\n\n"
            b"Generated: 2026-09-24\n\n"
            + MASTER_TABLE_HEADER
            + hub_rows
        )
        self.index_path.write_bytes(hub_content)

        leaf_name = f"00-Index-LessonsLearned-{leaf_range[0]:03d}-{leaf_range[1]:03d}.md"
        leaf_content = b"Generated: 2026-09-24\n\n" + MASTER_TABLE_HEADER + leaf_rows
        (self.lessons_dir / leaf_name).write_bytes(leaf_content)

        self.archive_dir.mkdir(parents=True, exist_ok=True)
        shard_name = f"Index-LessonsLearned-{shard_range[0]:03d}-{shard_range[1]:03d}.md"
        shard_content = b"Generated: 2026-09-24\n\n" + MASTER_TABLE_HEADER + shard_rows
        (self.archive_dir / shard_name).write_bytes(shard_content)

    def write_lesson(self, number: int, directory=None, suffix: str = "") -> Path:
        target_dir = directory if directory is not None else self.lessons_dir
        target_dir.mkdir(parents=True, exist_ok=True)
        path = target_dir / f"LL-{number:03d}-PROC-Fixture{number}{suffix}.md"
        path.write_bytes(
            (
                f"---\nid: LL-{number:03d}\nstatus: documented\n---\n\n"
                f"# LL-{number:03d}-PROC: Fixture lesson {number}\n"
            ).encode()
        )
        return path


class TestThreeFormFixture(_ParseLessonsFixtureBase):
    """The single regex: bare, bold, and linked ID cells all parse."""

    def test_bare_bold_and_linked_id_cells_all_parse(self):
        body = (
            _row(b"LL-101", 101)
            + _row(b"**LL-102**", 102)
            + _row(b"[LL-103](Archive/LL-103-x.md)", 103)
        )
        self.write_legacy_index(body)

        content = self.index_path.read_bytes().decode("utf-8")
        rows = parse_legacy_master_table(content)

        self.assertEqual({row.id for row in rows if not row.malformed}, {101, 102, 103})

    def test_five_digit_id_parses(self):
        body = _row(b"LL-10001", 10001)
        self.write_legacy_index(body)

        content = self.index_path.read_bytes().decode("utf-8")
        rows = parse_legacy_master_table(content)

        self.assertEqual([row.id for row in rows if not row.malformed], [10001])


class TestLegacyBoundaryAndBlankLine(_ParseLessonsFixtureBase):
    """A blank line inside the table body does not end the walk; the Rule
    Promotion Log's rows are never counted as Master Table rows."""

    def test_blank_line_inside_table_survives_and_log_rows_excluded(self):
        body = _row(b"LL-101", 101) + b"\n" + _row(b"LL-102", 102)
        self.write_legacy_index(body)

        content = self.index_path.read_bytes().decode("utf-8")
        rows = parse_legacy_master_table(content)

        self.assertEqual({row.id for row in rows if not row.malformed}, {101, 102})
        self.assertNotIn(999, {row.id for row in rows})


class TestRowLineIsOneBased(unittest.TestCase):
    """Code-review fix 9: `Row.line` is 1-based (the file's own first line
    is line 1), matching every editor and every `{source}:{line}` display
    this project prints -- not the walker's internal 0-based offset."""

    def test_legacy_row_line_matches_its_1_based_position_in_the_file(self):
        content = (
            "# Header\n"
            "\n"
            "## Master Table\n"
            "\n"
            "| ID | Title | Category | Severity | Language | Technology | Domain | Source | Status |\n"
            "|----|-------|----------|----------|----------|------------|--------|--------|--------|\n"
            "| LL-001 | Fixture lesson 1 | process | medium | - | - | PROC | fixture | documented |\n"
        )
        rows = parse_legacy_master_table(content)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].line, 7)


class TestBareCRInsideCell(_ParseLessonsFixtureBase):
    """A lone CR (0x0d) inside a cell is content, not a line terminator —
    row splitting is "\\n" only, never str.splitlines()."""

    def test_bare_cr_mid_cell_does_not_split_the_row(self):
        title_with_cr = b"Title with a bare CR\r inside it"
        row = (
            b"| LL-050 | " + title_with_cr
            + b" | process | medium | - | - | PROC | fixture | documented |\n"
        )
        self.write_legacy_index(row)

        content = self.index_path.read_bytes().decode("utf-8")
        rows = parse_legacy_master_table(content)

        matching = [r for r in rows if r.id == 50]
        self.assertEqual(len(matching), 1)
        self.assertFalse(matching[0].malformed)
        self.assertEqual(len(matching[0].cells), 9)


class TestPipeInsideBackticks(_ParseLessonsFixtureBase):
    """A pipe inside a closed backtick span is retried as literal and accepted
    only on an exact header-count match; an unbalanced backtick stays malformed."""

    def test_title_with_piped_code_parses_as_nine_cells(self):
        row = (
            b"| LL-060 | Fixture Lesson One `a | b` "
            b"| process | medium | - | - | PROC | fixture | documented |\n"
        )
        self.write_legacy_index(row)

        content = self.index_path.read_bytes().decode("utf-8")
        rows = parse_legacy_master_table(content)

        self.assertEqual(len(rows), 1)
        self.assertFalse(rows[0].malformed)
        self.assertEqual(len(rows[0].cells), 9)
        self.assertEqual(rows[0].cells[1], "Fixture Lesson One `a | b`")

    def test_unbalanced_backtick_title_still_malformed_and_names_the_pipe(self):
        row = (
            b"| LL-061 | Fixture Lesson `a | b "
            b"| process | medium | - | - | PROC | fixture | documented |\n"
        )
        self.write_legacy_index(row)

        content = self.index_path.read_bytes().decode("utf-8")
        rows = parse_legacy_master_table(content)

        self.assertEqual(len(rows), 1)
        self.assertTrue(rows[0].malformed)
        self.assertIn("expected 9 cells, found 10", rows[0].reason)
        self.assertIn("a | inside backticks", rows[0].reason)


class TestGeneratedFamily(_ParseLessonsFixtureBase):
    """Rows are collected across the hub, an overflow leaf, and an Archive
    shard, resolved through the naming function."""

    def test_rows_collected_across_hub_leaf_and_shard(self):
        self.write_generated_family(
            hub_rows=_row(b"LL-101", 101),
            leaf_range=(102, 102),
            leaf_rows=_row(b"LL-102", 102),
            shard_range=(201, 300),
            shard_rows=_row(b"LL-201", 201),
        )

        parsed = parse_index(self.config)

        self.assertEqual(parsed.shape, "generated")
        ids = {row.id for row in parsed.rows if not row.malformed}
        self.assertEqual(ids, {101, 102, 201})
        self.assertEqual(len(parsed.per_file_row_counts), 3)


class TestDuplicates(_ParseLessonsFixtureBase):
    """A duplicate is reported by id, with every path — never last-wins —
    both on disk and inside the index, and --next-id still computes."""

    def test_duplicate_on_disk_and_in_index_both_reported_next_id_still_computes(self):
        self.write_lesson(5)
        self.write_lesson(5, suffix="B")
        body = _row(b"LL-010", 10) + _row(b"LL-010", 10)
        self.write_legacy_index(body)

        known = collect_all_known_ids(self.config)

        self.assertIn(5, known["duplicates_on_disk"])
        self.assertEqual(len(known["duplicates_on_disk"][5]), 2)
        self.assertIn(10, known["duplicates_in_index"])
        self.assertEqual(len(known["duplicates_in_index"][10]), 2)

        result = compute_next_id(self.config)
        self.assertEqual(result["next_id"], "LL-011")


def _is_file_false_for(name_prefix: str, *, only_plain_form: bool):
    """A stand-in for `Path.is_file` that answers False for one lesson file,
    the way Windows does for a path of 260 characters or more while long
    paths are off. With `only_plain_form`, the same file read through the
    `\\\\?\\` extended-length path answers True, as it does on Windows."""
    real = Path.is_file

    def fake(self, *args, **kwargs):
        if self.name.startswith(name_prefix):
            if only_plain_form and str(self).startswith("\\\\?\\"):
                return real(self, *args, **kwargs)
            return False
        return real(self, *args, **kwargs)

    return fake


class TestLongPathLessonFiles(_ParseLessonsFixtureBase):
    """A lesson file `Path.is_file()` cannot see is found through the
    extended-length path on Windows, else reported by name -- never dropped
    with no trace. A stand-in for `is_file` simulates the Windows limit, so no
    260-character path is needed on disk."""

    def test_unreadable_file_is_reported_by_name_not_dropped_silently(self):
        self.write_lesson(6)
        seven = self.write_lesson(7)
        with unittest.mock.patch.object(Path, "is_file", _is_file_false_for("LL-007", only_plain_form=False)):
            found = [lesson_id for lesson_id, _path in parse_lessons.lesson_files(self.lessons_dir, None)]
            unreadable = parse_lessons.unreadable_lesson_files(self.lessons_dir, None)
        self.assertEqual(found, [6])
        self.assertEqual(unreadable, [(7, seven)])
        self.assertIn(seven.name, parse_lessons.describe_unreadable(seven))

    def test_directory_named_like_a_lesson_is_not_called_unreadable(self):
        self.write_lesson(6)
        (self.lessons_dir / "LL-009-PROC-NotAFile.md").mkdir()
        self.assertEqual(parse_lessons.unreadable_lesson_files(self.lessons_dir, None), [])
        self.assertEqual([i for i, _p in parse_lessons.lesson_files(self.lessons_dir, None)], [6])

    def test_description_names_the_windows_limit_only_when_the_path_reaches_it(self):
        entry = self.write_lesson(7)
        self.assertNotIn("LongPathsEnabled", parse_lessons.describe_unreadable(entry))
        with unittest.mock.patch.object(parse_lessons, "WINDOWS_MAX_PATH", 1):
            self.assertIn("LongPathsEnabled", parse_lessons.describe_unreadable(entry))

    @unittest.skipUnless(sys.platform == "win32", "the extended-length prefix exists only on Windows")
    def test_long_path_file_is_discovered_through_the_extended_prefix(self):
        self.write_lesson(6)
        self.write_lesson(7)
        with unittest.mock.patch.object(Path, "is_file", _is_file_false_for("LL-007", only_plain_form=True)):
            pairs = parse_lessons.lesson_files(self.lessons_dir, None)
            unreadable = parse_lessons.unreadable_lesson_files(self.lessons_dir, None)
        self.assertEqual([i for i, _p in pairs], [6, 7])
        self.assertTrue(str(dict(pairs)[7]).startswith("\\\\?\\"))
        self.assertIn(b"LL-007", dict(pairs)[7].read_bytes())
        self.assertEqual(unreadable, [])


class TestDuplicateRowIdCli(_ParseLessonsFixtureBase):
    """The CLI names a repeated row id and exits non-zero. Both copies stay
    in the parsed rows, so no copy wins silently. The rows come from the
    module's own `_row` builder."""

    def _run_main(self) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = parse_lessons.main()
        return code, out.getvalue(), err.getvalue()

    def test_repeated_row_id_in_legacy_table_is_named_and_exits_non_zero(self):
        self.write_legacy_index(_row(b"LL-010", 10) + _row(b"LL-011", 11) + _row(b"**LL-010**", 99))
        code, out, _ = self._run_main()
        self.assertEqual(code, 1)
        self.assertIn("Duplicate row ids in the index:", out)
        self.assertIn("LL-010", out)
        self.assertNotIn("LL-011", out)
        # One id with two index rows: --renumber would move the only claimant.
        self.assertNotIn("--renumber", out)
        parsed = parse_index(self.config)
        self.assertEqual([row.cells[1] for row in parsed.rows if row.id == 10],
                         ["Fixture lesson 10", "Fixture lesson 99"])

    def test_repeated_row_id_across_generated_files_exits_non_zero(self):
        self.write_generated_family(
            hub_rows=_row(b"LL-101", 101),
            leaf_range=(102, 102),
            leaf_rows=_row(b"LL-102", 102),
            shard_range=(101, 200),
            shard_rows=_row(b"LL-101", 101),
        )
        code, out, _ = self._run_main()
        self.assertEqual(code, 1)
        self.assertIn("LL-101", out)
        self.assertNotIn("LL-102", out)

    def test_next_id_mode_also_exits_non_zero_and_names_the_id_on_stderr(self):
        self.write_legacy_index(_row(b"LL-010", 10) + _row(b"LL-010", 10))
        sys.argv = [*sys.argv, "--next-id"]
        code, out, err = self._run_main()
        self.assertEqual(code, 1)
        self.assertEqual(out.strip(), "LL-011")
        self.assertIn("LL-010", err)

    def test_two_files_claiming_one_id_name_the_renumber_fix(self):
        self.write_lesson(5)
        self.write_lesson(5, suffix="B")
        self.write_legacy_index(_row(b"LL-005", 5))
        fix = 'reconcile_lessons.py" --renumber LL-005 <next free id> --file LL-005-PROC-Fixture5'
        code, out, _ = self._run_main()
        self.assertEqual(code, 1)
        self.assertIn("Duplicate lesson ids on disk:", out)
        self.assertIn(fix, out)
        # The same report reaches stderr under --next-id.
        sys.argv = [*sys.argv, "--next-id"]
        code, _out, err = self._run_main()
        self.assertEqual(code, 1)
        self.assertIn(fix, err)

    def test_unique_row_ids_exit_zero(self):
        # Positive control: the same fixture shape without the repeat.
        self.write_legacy_index(_row(b"LL-010", 10) + _row(b"LL-011", 11))
        code, out, _ = self._run_main()
        self.assertEqual(code, 0)
        self.assertEqual(out.strip(), "No duplicate lesson ids found.")


class TestNextIdSourceIsolation(_ParseLessonsFixtureBase):
    """--next-id = max(disk ∪ generated family ∪ legacy table) + 1, with the
    max living in only one source at a time."""

    def test_next_id_when_max_lives_only_on_disk(self):
        self.write_lesson(50)
        body = _row(b"LL-010", 10)
        self.write_legacy_index(body)

        result = compute_next_id(self.config)

        self.assertEqual(result["next_id"], "LL-051")
        self.assertIn("working directory", result["found_in"])

    def test_next_id_when_max_lives_only_in_index(self):
        self.write_lesson(5)
        body = _row(b"LL-050", 50)
        self.write_legacy_index(body)

        result = compute_next_id(self.config)

        self.assertEqual(result["next_id"], "LL-051")
        self.assertIn("master table", result["found_in"])

    def test_next_id_when_max_lives_only_in_generated_family(self):
        self.write_lesson(5)
        self.write_generated_family(
            hub_rows=_row(b"LL-010", 10),
            leaf_range=(11, 11),
            leaf_rows=_row(b"LL-011", 11),
            shard_range=(200, 250),
            shard_rows=_row(b"LL-230", 230),
        )

        result = compute_next_id(self.config)

        self.assertEqual(result["next_id"], "LL-231")
        self.assertIn("generated index", result["found_in"])


class TestStatusAndOwnersViews(_ParseLessonsFixtureBase):
    """`--status VALUE` and `--owners`: the two read views the curate workflow
    names. Each lesson is a full-frontmatter file, because the views read through
    the same scanner the index generator uses."""

    def _lesson(self, number: int, status: str, promoted=None, directory=None, newline: str = "\n") -> Path:
        target_dir = directory if directory is not None else self.lessons_dir
        target_dir.mkdir(parents=True, exist_ok=True)
        lines = [
            "---",
            f"id: LL-{number:03d}",
            "title: Fixture lesson",
            "category: process",
            "severity: medium",
            "language: [python]",
            "technology: []",
            "domain: []",
            "source: fixture",
            f"status: {status}",
        ]
        if promoted is not None:
            lines.append(f"promoted-to: {promoted}")
        lines += ["---", "", f"# LL-{number:03d}-PROC: Fixture lesson", ""]
        path = target_dir / f"LL-{number:03d}-PROC-Fixture{number}.md"
        path.write_bytes(newline.join(lines).encode())
        return path

    def _item(self, number: int, status: str, directory=None) -> Path:
        target_dir = directory if directory is not None else self.config["_backlog_dir"]
        target_dir.mkdir(parents=True, exist_ok=True)
        path = target_dir / f"BB-{number:03d}-01-Fixture.md"
        path.write_bytes(f'---\nid: {number}\ntitle: "Fixture item"\nstatus: {status}\n---\n\n# Item\n'.encode())
        return path

    def _run(self, *flags: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with (
            unittest.mock.patch.object(sys, "argv", [*sys.argv[:3], *flags]),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(err),
        ):
            code = parse_lessons.main()
        return code, out.getvalue(), err.getvalue()

    def test_status_lists_exactly_the_matching_lessons_across_working_dir_and_archive(self):
        self._lesson(1, "promoted", "BB-153")
        self._lesson(2, "documented")
        self._lesson(3, "promoted", "BB-020", directory=self.archive_dir)
        self._lesson(4, "applied", directory=self.archive_dir)
        code, out, _ = self._run("--status", "promoted")
        self.assertEqual(code, 0)
        lines = out.strip().split("\n")
        self.assertEqual([line.split("\t")[0] for line in lines], ["LL-001", "LL-003"])
        self.assertTrue(all(line.split("\t")[1] == "promoted" for line in lines))
        self.assertTrue(lines[1].split("\t")[2].endswith("Archive/LL-003-PROC-Fixture3.md"))

    def test_status_lists_a_lesson_whose_file_has_crlf_line_endings(self):
        self._lesson(1, "promoted", "BB-153", newline="\r\n")
        self._lesson(2, "promoted", "BB-154")
        self.assertIn(b"\r\n", (self.lessons_dir / "LL-001-PROC-Fixture1.md").read_bytes())
        code, out, _ = self._run("--status", "promoted")
        self.assertEqual(code, 0)
        self.assertEqual([line.split("\t")[0] for line in out.strip().split("\n")], ["LL-001", "LL-002"])

    def test_status_with_no_match_prints_one_line_and_exits_zero(self):
        self._lesson(1, "documented")
        code, out, _ = self._run("--status", "orphaned")
        self.assertEqual(code, 0)
        self.assertEqual(out.strip(), "No lessons with status orphaned.")

    def test_undeclared_status_exits_two_and_names_the_value(self):
        self._lesson(1, "documented")
        code, out, err = self._run("--status", "nonsense")
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("'nonsense'", err)

    def test_unreadable_lesson_frontmatter_exits_one_and_names_the_file(self):
        self.write_lesson(7)  # frontmatter holds only id and status
        code, _, err = self._run("--status", "documented")
        self.assertEqual(code, 1)
        self.assertIn("LL-007-PROC-Fixture7.md", err)

    def test_owners_resolves_by_id_prefix_in_backlog_and_archive_and_reports_missing(self):
        self._lesson(1, "promoted", "BB-153")
        self._lesson(2, "promoted", "BB-020", directory=self.archive_dir)
        self._lesson(3, "promoted", "BB-999")
        self._item(153, "NOT_STARTED")
        self._item(20, "COMPLETE", directory=self.config["_archive_dir"])
        code, out, _ = self._run("--status", "promoted", "--owners")
        self.assertEqual(code, 0)
        rows = [line.split("\t") for line in out.strip().split("\n")]
        self.assertEqual([row[:3] for row in rows], [
            ["LL-001", "BB-153", "NOT_STARTED"],
            ["LL-002", "BB-020", "COMPLETE"],
            ["LL-003", "BB-999", "MISSING"],
        ])
        self.assertTrue(rows[0][3].endswith("BB-153-01-Fixture.md"))
        self.assertTrue(rows[1][3].endswith("Archive/BB-020-01-Fixture.md"))
        self.assertEqual(rows[2][3], "-")

    def test_owners_reads_a_comma_joined_value_and_an_empty_value(self):
        self._lesson(1, "promoted", "BB-153, BB-154")
        self._lesson(2, "promoted")
        self._item(153, "NOT_STARTED")
        self._item(154, "IN_PROGRESS")
        code, out, _ = self._run("--status", "promoted", "--owners")
        self.assertEqual(code, 0)
        rows = [line.split("\t") for line in out.strip().split("\n")]
        self.assertEqual([row[:3] for row in rows], [
            ["LL-001", "BB-153", "NOT_STARTED"],
            ["LL-001", "BB-154", "IN_PROGRESS"],
            ["LL-002", "(none)"],
        ])

    def test_owners_alone_covers_every_status(self):
        self._lesson(1, "promoted", "BB-153")
        self._lesson(2, "documented")
        self._item(153, "NOT_STARTED")
        code, out, _ = self._run("--owners")
        self.assertEqual(code, 0)
        self.assertEqual([line.split("\t")[0] for line in out.strip().split("\n")], ["LL-001", "LL-002"])

    def test_json_writes_the_records_with_their_owners(self):
        self._lesson(1, "promoted", "BB-153")
        self._item(153, "NOT_STARTED")
        code, out, _ = self._run("--status", "promoted", "--owners", "--json")
        self.assertEqual(code, 0)
        json_line = [line for line in out.split("\n") if line.startswith("JSON: ")]
        self.assertEqual(len(json_line), 1)
        report_path = Path(json_line[0][len("JSON: "):])
        self.addCleanup(shutil.rmtree, report_path.parent, ignore_errors=True)
        report = json.loads(report_path.read_text(encoding="utf-8"))
        self.assertEqual(report["status"], "promoted")
        self.assertEqual(report["lessons"][0]["promoted_to"], ["BB-153"])
        self.assertEqual(report["owners"][0]["owners"][0]["status"], "NOT_STARTED")


class TestPointerCheck(_ParseLessonsFixtureBase):
    """`--pointer-check [--base REV]`: (a) every landed lesson has a row in the
    promotion-log file `log_destination` names, and (b) no lesson gained a
    `rule-as:` key since the base revision.

    The log family comes from its real producers: the shipped seed file is
    copied in, the lessons index is written by `generate_lessons_index.py
    --write`, and every row is appended by `promotion_log.main`. The base
    revision is a real `git commit` in the temp folder.
    """

    SEED_LOG = (Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "seed"
                / "00-PromotionLog-LessonsLearned.md")

    def setUp(self):
        super().setUp()
        # Stop git discovery at the temp folder, so a repo above it never counts.
        ceiling = unittest.mock.patch.dict(os.environ, {"GIT_CEILING_DIRECTORIES": str(self.tmp.parent)})
        ceiling.start()
        self.addCleanup(ceiling.stop)

    def _lesson(self, number: int, status: str, *, applied_as=None, rule_as=None, directory=None,
                body: str = "") -> Path:
        target_dir = directory if directory is not None else self.archive_dir
        target_dir.mkdir(parents=True, exist_ok=True)
        lines = [
            "---",
            f"id: LL-{number:03d}",
            "title: Fixture lesson",
            "category: process",
            "severity: medium",
            "language: [python]",
            "technology: []",
            "domain: []",
            "source: fixture",
            f"status: {status}",
        ]
        if isinstance(applied_as, list):
            lines.append("applied-as:")
            lines += [f"  - {value}" for value in applied_as]
        elif applied_as is not None:
            lines.append(f"applied-as: {applied_as}")
        if rule_as is not None:
            lines.append(f"rule-as: {rule_as}")
        lines += ["---", "", f"# LL-{number:03d}-PROC: Fixture lesson", "", body]
        path = target_dir / f"LL-{number:03d}-PROC-Fixture{number}.md"
        path.write_bytes("\n".join(lines).encode())
        return path

    def _family(self) -> None:
        """A generated lessons index and the seeded hub-side promotion log."""
        import generate_lessons_index

        out = io.StringIO()
        argv = ["generate_lessons_index", "--config", str(self.planwise_dir / "config.yaml"), "--write"]
        with unittest.mock.patch.object(sys, "argv", argv), contextlib.redirect_stdout(out):
            code = generate_lessons_index.main()
        self.assertEqual(code, 0, out.getvalue())
        shutil.copyfile(self.SEED_LOG, self.lessons_dir / "00-PromotionLog-LessonsLearned.md")

    def _log(self, lesson: str, artifact: str, file_: str) -> None:
        import promotion_log

        out = io.StringIO()
        argv = ["--config", str(self.planwise_dir / "config.yaml"), "--lesson", lesson,
                "--artifact", artifact, "--file", file_]
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = promotion_log.main(argv)
        self.assertEqual(code, 0, out.getvalue())

    def _git(self, *args: str) -> None:
        subprocess.run(
            ["git", "-c", "user.name=fixture", "-c", "user.email=fixture@example.invalid",
             "-c", "commit.gpgsign=false", "-c", "core.hooksPath=", *args],
            cwd=self.tmp, check=True, capture_output=True,
        )

    def _commit(self, *paths: str) -> None:
        if not (self.tmp / ".git").exists():
            self._git("init", "-q")
        self._git("add", *(paths or ("-A",)))
        self._git("commit", "-q", "-m", "fixture")

    def _run(self, *flags: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with (
            unittest.mock.patch.object(sys, "argv", [*sys.argv[:3], "--pointer-check", *flags]),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(err),
        ):
            code = parse_lessons.main()
        return code, out.getvalue(), err.getvalue()

    @staticmethod
    def _findings(out: str) -> list:
        return [line.split("\t") for line in out.strip().split("\n") if "\t" in line]

    def test_landed_lesson_without_a_log_row_is_reported(self):
        path = self._lesson(201, "applied", applied_as="references/fixture.md")
        self._family()
        self._commit()
        code, out, _ = self._run()
        self.assertEqual(code, 1)
        findings = self._findings(out)
        self.assertEqual([row[:2] for row in findings], [["LL-201", "no-log-row"]])
        self.assertTrue(findings[0][2].endswith(path.relative_to(self.tmp).as_posix()))
        self.assertTrue(out.strip().split("\n")[-1].startswith("Pointer check: 1 finding "))

    def test_landed_lesson_with_its_log_row_is_clean(self):
        self._lesson(201, "applied", applied_as="references/fixture.md")
        self._family()
        self._log("LL-201", "fixture rule", "references/fixture.md")
        self._commit()
        code, out, _ = self._run()
        self.assertEqual(code, 0, out)
        self.assertEqual(self._findings(out), [])
        self.assertEqual(
            out.strip().split("\n")[-1],
            "Pointer check: 0 findings (1 landed lessons checked, 0 rule-as: keys read, base HEAD)",
        )

    def test_row_is_read_from_the_century_file_the_id_routes_to(self):
        self._lesson(10, "rule", applied_as="references/fixture.md")
        self._lesson(60, "rule", applied_as="references/other.md")
        self._family()
        self._log("LL-010", "fixture rule", "references/fixture.md")
        self._commit()
        code, out, _ = self._run()
        self.assertEqual(code, 1)
        self.assertEqual([row[:2] for row in self._findings(out)], [["LL-060", "no-log-row"]])
        self.assertTrue((self.archive_dir / "PromotionLog-LessonsLearned-001-050.md").is_file())

    def test_list_valued_applied_as_is_landed(self):
        self._lesson(202, "rule", applied_as=["references/a.md", "references/b.md"])
        self._family()
        self._commit()
        code, out, _ = self._run()
        self.assertEqual(code, 1)
        self.assertEqual([row[:2] for row in self._findings(out)], [["LL-202", "no-log-row"]])

    def test_documented_lesson_with_applied_as_is_not_reported(self):
        self._lesson(201, "documented", applied_as="references/fixture.md")
        self._family()
        self._commit()
        code, out, _ = self._run()
        self.assertEqual(code, 0, out)
        self.assertIn("(0 landed lessons checked,", out)

    def test_promoted_lesson_with_only_a_pending_marker_is_not_reported(self):
        self._lesson(201, "promoted", applied_as="PENDING:BB-153")
        self._lesson(202, "promoted", applied_as="null")
        self._lesson(203, "promoted", applied_as=["PENDING:BB-154", "PENDING:BB-155"])
        self._family()
        self._commit()
        code, out, _ = self._run()
        self.assertEqual(code, 0, out)
        self.assertEqual(self._findings(out), [])

    def test_rule_as_key_added_after_the_base_is_reported(self):
        self._family()
        self._commit()
        path = self._lesson(203, "documented", rule_as="references/fixture.md")
        code, out, _ = self._run()
        self.assertEqual(code, 1)
        findings = self._findings(out)
        self.assertEqual([row[:2] for row in findings], [["LL-203", "adds-rule-as"]])
        self.assertTrue(findings[0][2].endswith(path.name))
        self.assertIn("1 rule-as: keys read", out)

    def test_legacy_rule_as_at_base_moved_to_archive_is_not_reported(self):
        working = self._lesson(204, "documented", rule_as="references/fixture.md", directory=self.lessons_dir)
        self._family()
        self._commit()
        self.archive_dir.mkdir(exist_ok=True)
        working.rename(self.archive_dir / working.name)
        code, out, _ = self._run()
        self.assertEqual(code, 0, out)
        self.assertEqual(self._findings(out), [])
        self.assertIn("1 rule-as: keys read", out)

    def test_rule_as_line_in_a_base_body_does_not_count_as_the_key(self):
        body = "```yaml\nrule-as: references/sample.md\n```"
        path = self._lesson(206, "documented", directory=self.lessons_dir, body=body)
        self._family()
        self._commit()
        self._lesson(206, "documented", rule_as="references/fixture.md", directory=self.lessons_dir, body=body)
        self.assertEqual(path.read_bytes().count(b"\nrule-as:"), 2)
        code, out, _ = self._run()
        self.assertEqual(code, 1)
        self.assertEqual([row[:2] for row in self._findings(out)], [["LL-206", "adds-rule-as"]])

    def test_lessons_folder_untracked_at_base_exits_three(self):
        self._lesson(207, "documented", rule_as="references/fixture.md", directory=self.lessons_dir)
        self._family()
        self._commit("planwise/config.yaml")
        code, out, _ = self._run()
        self.assertEqual(code, 3)
        self.assertIn("holds no tracked file at base HEAD", out)
        self.assertEqual(self._findings(out), [])

    def test_git_colour_and_quoting_config_does_not_change_the_base_ids(self):
        self._lesson(208, "documented", rule_as="references/fixture.md", directory=self.lessons_dir)
        self._family()
        self._commit()
        for key in ("color.ui", "color.grep"):
            self._git("config", key, "always")
        self._git("config", "core.quotePath", "true")
        code, out, _ = self._run()
        self.assertEqual(code, 0, out)
        self.assertIn("1 rule-as: keys read", out)

    def test_empty_base_is_refused(self):
        out, err = io.StringIO(), io.StringIO()
        with (
            unittest.mock.patch.object(sys, "argv", [*sys.argv[:3], "--pointer-check", "--base", " "]),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(err),
            self.assertRaises(SystemExit) as raised,
        ):
            parse_lessons.main()
        self.assertEqual(raised.exception.code, 2)
        self.assertIn("--base needs a revision", err.getvalue())

    def test_base_flag_moves_the_comparison_point(self):
        self._family()
        self._commit()
        self._lesson(205, "documented", rule_as="references/fixture.md")
        self._commit()
        code, out, _ = self._run()
        self.assertEqual(code, 0, out)
        code, out, _ = self._run("--base", "HEAD~1")
        self.assertEqual(code, 1)
        self.assertEqual([row[:2] for row in self._findings(out)], [["LL-205", "adds-rule-as"]])
        self.assertIn("base HEAD~1)", out)

    def test_base_that_does_not_resolve_exits_three(self):
        self._family()
        self._commit()
        code, out, _ = self._run("--base", "no-such-revision")
        self.assertEqual(code, 3)
        self.assertIn("rule-as clause did not run: base no-such-revision does not resolve to a commit", out)

    def test_lessons_folder_outside_a_git_tree_exits_three(self):
        self._lesson(201, "applied", applied_as="references/fixture.md")
        self._family()
        self._log("LL-201", "fixture rule", "references/fixture.md")
        code, out, _ = self._run()
        self.assertEqual(code, 3)
        self.assertIn("rule-as clause did not run", out)
        self.assertEqual(self._findings(out), [])

    def test_missing_hub_side_log_exits_three(self):
        self._lesson(201, "applied", applied_as="references/fixture.md")
        self._family()
        (self.lessons_dir / "00-PromotionLog-LessonsLearned.md").unlink()
        self._commit()
        code, out, _ = self._run()
        self.assertEqual(code, 3)
        self.assertIn("log clause did not run", out)
        self.assertEqual(self._findings(out), [])

    def test_unreadable_lesson_exits_one_and_names_the_file(self):
        self._family()
        self.write_lesson(7)  # frontmatter holds only id and status
        self._commit()
        code, _, err = self._run()
        self.assertEqual(code, 1)
        self.assertIn("LL-007-PROC-Fixture7.md", err)

    def test_base_without_pointer_check_is_refused(self):
        out, err = io.StringIO(), io.StringIO()
        with (
            unittest.mock.patch.object(sys, "argv", [*sys.argv[:3], "--base", "HEAD"]),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(err),
            self.assertRaises(SystemExit) as raised,
        ):
            parse_lessons.main()
        self.assertEqual(raised.exception.code, 2)
        self.assertIn("--base needs --pointer-check", err.getvalue())


if __name__ == "__main__":
    unittest.main()
