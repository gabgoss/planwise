#!/usr/bin/env python3
"""`lesson_scripts.py --check` names each disagreement between lessons and their script folders.

One cause gives one line, and a check that could not read its subject never prints `clean.`.
`--check` and `--detach` read a folder name in the same spellings, so those tests are here too.

Run from the project root:
    python -B -m pytest -q -c cloned-repos/planwise/pytest.ini cloned-repos/planwise/tests/test_lesson_scripts_check.py
"""

import contextlib
import io
import os
import re
import shutil
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

from simulated_error import simulated_errors
from test_lesson_scripts import (
    LANDED,
    TWO_SCRIPTS,
    _InProcess,
    _Tree,
    entries,
    lesson_text,
    record_lines,
    unreadable_lessons,
)

# Entries that name the scripts folder of lesson `{n}`, a digit. Every reader of an entry must
# know each of them: the tests of --detach, --check and --renumber share this table.
FOLDER_SPELLINGS = (
    "Scripts/LL-00{n}/a.py",
    "Scripts/LL-00{n}",
    # letter case, backslashes, runs of slashes, `./` and `../` parts
    "sCRIPTS/ll-00{n}/a.py",
    "Scripts\\LL-00{n}\\a.py",
    "Scripts//LL-00{n}///a.py",
    "./Scripts/./LL-00{n}/a.py",
    "Scripts/LL-777/../LL-00{n}/a.py",
    "Scripts/x/../../Scripts/LL-00{n}/a.py",
    "Scripts/LL-00{n}/sub/../a.py",
    # zero padding
    "Scripts/LL-{n}/a.py",
    "Scripts/LL-000{n}/a.py",
    # dots and spaces at the end of a folder name
    "Scripts/LL-00{n}./a.py",
    "Scripts/LL-00{n} /a.py",
    "Scripts/LL-00{n}. . /a.py",
    "Scripts./LL-00{n}/a.py",
    "Scripts /LL-00{n}/a.py",
    "Scripts/LL-777./../LL-00{n}/a.py",
    # a stream suffix
    "Scripts/LL-00{n}::$INDEX_ALLOCATION/a.py",
    "Scripts/LL-00{n}:$I30:$INDEX_ALLOCATION/a.py",
    "Scripts::$INDEX_ALLOCATION/LL-00{n}/a.py",
    "Scripts:a-b c/LL-00{n}/a.py",
    "Scripts/LL-777::$INDEX_ALLOCATION/../LL-00{n}/a.py",
    # a longer or an absolute path
    "LessonsLearned/Scripts/LL-00{n}/a.py",
    "../my lessons/Scripts/LL-00{n}/a.py",
    "/srv/lessons/Scripts/LL-00{n}/a.py",
    "C:\\lessons\\Scripts\\LL-00{n}\\a.py",
    # a drive with no slash behind it
    "C:Scripts/LL-00{n}/a.py",
    "C:./Scripts/LL-00{n}/a.py",
    # combined
    "c:..\\Scripts.\\LL-{n}\\a.py",
    "C:SCRIPTS::$INDEX_ALLOCATION/x/../ll-000{n}./a.py",
    "Scripts./ll-{n}. ./a.py",
    "C:\\x\\.\\SCRIPTS.::$INDEX_ALLOCATION\\\\LL-777 \\..\\ll-0{n}. ::$INDEX_ALLOCATION\\a.py",
)
# Entries that look like it and name another folder.
OTHER_FOLDERS = (
    "Scripts/LL-0{n}0/a.py",
    "Scripts/LL-00{n}1/a.py",
    "Scripts/LL-00{n}-old/a.py",
    "Scripts-old/LL-00{n}/a.py",
    "Scripts/x/LL-00{n}/a.py",
    "Scripts/LL-777/LL-00{n}.py",
    "LL-00{n}/a.py",
    "MyScripts/LL-00{n}/a.py",
    "C:MyScripts/LL-00{n}/a.py",
    "Scripts/LL-00{n}.old/a.py",
    "Scripts/LL-00{n}/../LL-777/a.py",
    "Scripts/LL-00{n}./../LL-777/a.py",
    "Scripts/LL-00{n}/sub/../../LL-777/a.py",
)


class CheckTests(_Tree):
    def check(self, *extra):
        return self.run_script("--check", *extra)

    def assert_clean(self, result, folders=1, files=2):
        self.assertEqual(result.returncode, 0, self.context(result))
        self.assertEqual(self.lines(result, "DRIFT "), [], self.context(result))
        self.assertIn(
            f"Lesson scripts: {folders} folders, {files} files, clean.", result.stdout.splitlines()
        )

    def assert_one_drift(self, result, pattern):
        self.assertEqual(result.returncode, 1, self.context(result))
        drift = self.lines(result, "DRIFT ")
        self.assertEqual(len(drift), 1, self.context(result))
        self.assertRegex(drift[0], pattern)
        summary = self.lines(result, "Lesson scripts: ")
        self.assertEqual(len(summary), 1, self.context(result))
        self.assertTrue(summary[0].endswith(", 1 drift line(s)."), summary[0])
        out = result.stdout.splitlines()
        self.assertLess(out.index(drift[0]), out.index(summary[0]))

    def test_clean_tree(self):
        self.standard()
        self.lesson("LL-002", status="applied")
        before = self.snapshot()
        self.assert_clean(self.check())
        self.assertEqual(self.snapshot(), before)

    def test_missing_file_drift(self):
        self.fill()
        self.lesson(scripts=entries([*TWO_SCRIPTS, "gone.py"]))
        self.assert_one_drift(
            self.check(),
            "^" + re.escape("DRIFT missing-file: LL-001 lists Scripts/LL-001/gone.py; not on disk")
            + "$",
        )

    def test_missing_folder_yields_missing_file_lines(self):
        self.lesson(scripts=entries(TWO_SCRIPTS))
        result = self.check()
        self.assertEqual(result.returncode, 1, self.context(result))
        self.assertEqual(
            sorted(self.lines(result, "DRIFT ")),
            [f"DRIFT missing-file: LL-001 lists {entry}; not on disk"
             for entry in sorted(entries(TWO_SCRIPTS))],
            self.context(result),
        )
        self.assertTrue(result.stdout.rstrip().endswith("2 drift line(s)."), self.context(result))
        self.assertEqual(result.stderr, "")

    def test_unlisted_file_drift(self):
        self.standard()
        (self.folder / "extra.py").write_bytes(b"extra\n")
        self.assert_one_drift(
            self.check(),
            r"^DRIFT unlisted-file: .*Scripts[/\\]LL-001[/\\]extra\.py not listed by LL-001$",
        )

    def test_orphan_folder_drift(self):
        self.fill("LL-002", {"lost.py": b"lost\n"})
        self.assert_one_drift(
            self.check(),
            r"^DRIFT orphan-folder: .*Scripts[/\\]LL-002[/\\]? has no lesson LL-002$",
        )

    def test_landed_folder_present_drift(self):
        for status in LANDED:
            for archived in (False, True):
                with self.subTest(status=status, archived=archived):
                    shutil.rmtree(self.scripts, ignore_errors=True)
                    lesson = self.standard(status=status, archived=archived)
                    self.assert_one_drift(
                        self.check(),
                        "^" + re.escape(
                            f"DRIFT landed-folder-present: LL-001 is {status}; run --detach"
                        ) + "$",
                    )
                    lesson.unlink()

    def test_orphaned_lesson_with_folder_stays_clean(self):
        self.standard(status="orphaned")
        self.assert_clean(self.check())

    def test_lesson_option_narrows_both_sides(self):
        self.standard()
        self.fill("LL-002", {"lost.py": b"lost\n"})
        self.lesson("LL-003", scripts=entries(["gone.py"], "LL-003"))
        self.assert_clean(self.check("--lesson", "LL-001"))
        with self.subTest(side="folder"):
            self.assert_one_drift(self.check("--lesson", "LL-002"), "^DRIFT orphan-folder: ")
        with self.subTest(side="lesson"):
            self.assert_one_drift(self.check("--lesson", "LL-003"), "^DRIFT missing-file: LL-003 ")


class ParsingTests(_Tree):
    def _parses(self, **kwargs):
        lesson = self.standard(**kwargs)
        before = lesson.read_bytes()
        result = self.run_script("--check")
        self.assertEqual(result.returncode, 0, self.context(result))
        self.assertIn("Lesson scripts: 1 folders, 2 files, clean.", result.stdout.splitlines())
        self.assertEqual(lesson.read_bytes(), before)

    def test_crlf_lesson_block_list_parses(self):
        self._parses(newline="\r\n")

    def test_block_list_parses(self):
        self._parses()

    def test_inline_list_before_commented_keys_parses(self):
        self._parses(inline=True)

    def test_crlf_inline_list_before_commented_keys_parses(self):
        self._parses(inline=True, newline="\r\n")


class _Lines(_Tree):
    def check(self, *extra):
        return self.run_script("--check", *extra)

    def expect(self, result, *patterns):
        """The run prints exactly these drift lines, in any order, and then its summary."""
        self.assertEqual(result.stderr, "", self.context(result))
        *found, summary = result.stdout.splitlines()
        self.assertEqual(len(found), len(patterns), self.context(result))
        for pattern in patterns:
            self.assertEqual(sum(re.search(pattern, line) is not None for line in found), 1,
                             f"{pattern}\n{self.context(result)}")
        ending = f"{len(patterns)} drift line(s)." if patterns else "clean."
        self.assertTrue(summary.startswith("Lesson scripts: ") and summary.endswith(ending), summary)
        self.assertEqual(result.returncode, 1 if patterns else 0, self.context(result))

    def outside(self, *names):
        folder = self.tmp / "outside"
        folder.mkdir()
        for name in names:
            (folder / name).write_bytes(b"outside\n")
        return folder


class UnreadableLessonTests(_Lines):
    def _cases(self):
        text = lesson_text(scripts=entries(["lost.py"]))
        block = b"scripts:\n  - Scripts/LL-001/lost.py\n"
        return {
            "byte order mark": (b"\xef\xbb\xbf" + text, "byte order mark"),
            "not utf-8": (text.replace(b"Sample", b"Caf\xe9", 1), "not UTF-8"),
            "utf-16": (text.decode().encode("utf-16"), "not UTF-8"),
            "scripts is a scalar": (text.replace(block, b"scripts: Scripts/LL-001/lost.py\n"), "not a list"),
            "scripts twice": (text.replace(block, block + b"scripts:\n  - Scripts/LL-001/first.py\n"), "more than one"),
            "no closing fence": (text.replace(b"\n---\n", b"\n"), "closing fence"),
            "id of another lesson": (text.replace(b"id: LL-001", b"id: LL-003"), "LL-003"),
            "crlf, no status": (lesson_text(status=None, scripts=["x"], newline="\r\n"), "status:"),
        }

    def test_an_unreadable_lesson_with_a_scripts_line_is_named(self):
        for case, (data, reason) in self._cases().items():
            for folder in (False, True):
                with self.subTest(case=case, folder=folder):
                    shutil.rmtree(self.scripts, ignore_errors=True)
                    if folder:
                        self.fill()
                    self.lesson(data=data)
                    line = "^UNREADABLE: LL-001-Sample\\.md: .*" + re.escape(reason)
                    self.expect(self.check(), line)
                    self.expect(self.check("--lesson", "LL-001"), line)

    def test_a_damaged_record_in_a_file_that_is_not_utf_8_is_named(self):
        record = ['"captured-scripts":', "  - 0123456789abcdef fedcba9876543210 a.py"]
        good, bad = lesson_text(), lesson_text(record=record)
        for case, encode in (("one byte", lambda text: text.replace(b"Sample", b"Caf\xe9", 1)),
                             ("utf-16", lambda text: text.decode().encode("utf-16"))):
            with self.subTest(case):
                self.lesson(data=encode(bad))
                self.expect(self.check(), "^UNREADABLE: LL-001-Sample\\.md: it is not UTF-8$")
                self.lesson(data=encode(good))
                self.expect(self.check())

    def test_an_unreadable_lesson_with_a_folder_is_named(self):
        self.lesson(data=b"# Old lesson\n")
        self.fill()
        self.expect(self.check(), "^UNREADABLE: LL-001-Sample\\.md: it has no frontmatter$")

    def test_an_old_lesson_that_carries_no_script_gives_no_line(self):
        self.lesson(data=b"# Old lesson\n\nThe scripts: of this lesson\n")
        self.lesson("LL-002", data=b"\xef\xbb\xbf" + lesson_text("LL-002"))
        self.standard_of("LL-003")
        self.expect(self.check())

    def standard_of(self, lesson):
        self.fill(lesson)
        self.lesson(lesson, scripts=entries(TWO_SCRIPTS, lesson))


class BadEntryTests(_Lines):
    def test_an_entry_outside_the_own_folder_is_named_and_not_looked_up(self):
        self.fill()
        (self.lessons / "Scripts" / "loose.py").write_bytes(b"loose\n")
        (self.lessons / "Archive" / "a.py").write_bytes(b"a\n")
        bad = (
            "../config.yaml", "Archive/a.py", "Scripts/loose.py", "Scripts/LL-002/a.py", "Scripts/LL-1/a.py",
            "Scripts/LL-001", "Scripts/LL-001/", "Scripts/LL-001/..", "Scripts/LL-001/../loose.py",
            "Scripts/LL-001/sub/a.py", "./Scripts/LL-001/a.py", "/Scripts/a.py", "C:/Scripts/a.py", "C:a.py",
            self.config.as_posix(),
        )
        for entry in bad:
            with self.subTest(entry=entry):
                self.lesson(scripts=[*entries(TWO_SCRIPTS), entry])
                self.expect(self.check(), "^" + re.escape(
                    f"DRIFT bad-entry: LL-001 lists {entry}; not a Scripts/LL-001/{{name}} path") + "(;|$)")

    def test_a_wrong_spelling_of_an_own_file_gives_one_line(self):
        self.fill()
        for entry in ("Scripts\\LL-001\\first.py", (self.folder / "first.py").as_posix()):
            with self.subTest(entry=entry):
                self.lesson(scripts=[entry, "Scripts/LL-001/second.sh"])
                self.expect(self.check(), "^DRIFT bad-entry: LL-001 lists " + re.escape(entry))

    def test_each_odd_spelling_of_the_own_folder_gives_one_line(self):
        self.fill()
        odd = [entry.format(n=1).replace("a.py", "first.py") for entry in FOLDER_SPELLINGS if entry.endswith("a.py")][1:]
        for entry in odd:
            # Windows ignores letter case, so there this one is an own entry.
            if os.name == "nt" and entry.casefold() == "scripts/ll-001/first.py":
                continue
            with self.subTest(entry=entry):
                self.lesson(scripts=[entry, "Scripts/LL-001/second.sh"])
                self.expect(self.check(), "^DRIFT bad-entry: LL-001 lists " + re.escape(entry))

    def test_the_lesson_option_narrows_the_line(self):
        self.lesson(scripts=["../config.yaml"])
        self.lesson("LL-002")
        self.expect(self.check("--lesson", "LL-001"), "^DRIFT bad-entry: LL-001 ")
        self.expect(self.check("--lesson", "LL-002"))


class BadFolderTests(_Lines):
    MISNAMED = ("LL-1", "LL-0001", "ll-001", "Ll-01")

    def test_a_misnamed_folder_gives_one_line_with_the_right_name(self):
        for status in ("open", "rule"):
            for name in self.MISNAMED:
                with self.subTest(status=status, name=name):
                    shutil.rmtree(self.scripts, ignore_errors=True)
                    self.fill(name, {"extra.py": b"1\n"})
                    self.lesson(status=status, scripts=entries(TWO_SCRIPTS))
                    line = f"^DRIFT bad-folder: Scripts/{name}: .*Scripts/LL-001.*rename"
                    self.expect(self.check(), line)
                    self.expect(self.check("--lesson", "LL-001"), line)

    def test_a_misnamed_folder_with_no_lesson_gives_the_same_line(self):
        self.lesson("LL-002")
        for name in self.MISNAMED:
            with self.subTest(name=name):
                shutil.rmtree(self.scripts, ignore_errors=True)
                self.fill(name)
                self.expect(self.check(), f"^DRIFT bad-folder: Scripts/{name}: ")
                self.expect(self.check("--lesson", "LL-001"), f"^DRIFT bad-folder: Scripts/{name}: ")
                self.expect(self.check("--lesson", "LL-002"))

    def test_a_misnamed_folder_beside_the_right_one(self):
        """Where the file system tells letter case apart, `ll-001` stands beside `LL-001` too."""
        self.standard()
        beside = [name for name in self.MISNAMED if not (self.scripts / name).exists()]
        for name in beside:
            self.fill(name, {"extra.py": b"1\n"})
        self.assertIn("LL-1", beside)
        lines = [f"^DRIFT bad-folder: Scripts/{name}: .*LL-001 exists too" for name in beside]
        self.expect(self.check(), *lines)
        (self.folder / "first.py").unlink()
        self.expect(self.check(), "^DRIFT missing-file: LL-001 ", *lines)

    def test_a_folder_with_no_lesson_id_stays_an_orphan(self):
        self.lesson("LL-008")
        for name in ("LL-7x", "LL-008-old"):
            with self.subTest(name=name):
                shutil.rmtree(self.scripts, ignore_errors=True)
                self.fill(name)
                self.expect(self.check(), f"^DRIFT orphan-folder: Scripts/{name} has no lesson {name}$")

    def test_scripts_itself_a_link_gives_one_line(self):
        outside = self.outside()
        for lesson in ("LL-001", "ll-002", "LL-009"):
            (outside / lesson).mkdir()
            (outside / lesson / "first.py").write_bytes(b"1\n")
        self.link_dir(self.scripts, outside)
        for status in ("open", "rule"):
            with self.subTest(status=status):
                self.lesson(status=status, scripts=entries(TWO_SCRIPTS))
                line = "^DRIFT bad-folder: Scripts: .*is a link or a junction.*by hand"
                self.expect(self.check(), line)
                self.expect(self.check("--lesson", "LL-001"), line)

    def test_a_linked_lesson_folder_gives_one_line(self):
        outside = self.outside("first.py", "extra.py")
        self.scripts.mkdir()
        self.link_dir(self.folder, outside)
        line = "^DRIFT bad-folder: Scripts/LL-001: .*is a link or a junction.*by hand"
        for status in ("open", "rule"):
            with self.subTest(status=status):
                self.lesson(status=status, scripts=entries(TWO_SCRIPTS))
                self.expect(self.check(), line)
        with self.subTest(case="the target is gone"):
            shutil.rmtree(outside)
            self.expect(self.check(), line)

    def test_a_file_in_the_place_of_a_folder_gives_one_line(self):
        self.lesson(scripts=entries(["first.py"]))
        self.scripts.mkdir()
        self.folder.write_bytes(b"no folder\n")
        self.expect(self.check(), "^DRIFT bad-folder: Scripts/LL-001: .*is not a folder")
        self.folder.unlink()
        self.scripts.rmdir()
        self.scripts.write_bytes(b"no folder\n")
        self.expect(self.check(), "^DRIFT bad-folder: Scripts: .*is not a folder")

    def test_a_subfolder_and_a_link_are_named_in_one_line(self):
        self.standard()
        (self.folder / "__pycache__").mkdir()
        (self.folder / "__pycache__" / "deep.pyc").write_bytes(b"1\n")
        one = "^DRIFT bad-folder: Scripts/LL-001: .*__pycache__.*blocks --attach and --detach"
        self.expect(self.check(), one)
        self.link_dir(self.folder / "linked", self.outside("precious.py"))
        both = "^DRIFT bad-folder: Scripts/LL-001: .*__pycache__.*linked.*blocks --attach and --detach"
        self.expect(self.check(), both)
        with self.subTest(case="the plain files are still compared"):
            (self.folder / "extra.py").write_bytes(b"1\n")
            (self.folder / "first.py").unlink()
            self.expect(self.check(), both, "^DRIFT unlisted-file: Scripts/LL-001/extra.py ",
                        "^DRIFT missing-file: LL-001 lists Scripts/LL-001/first.py; not on disk$")
        with self.subTest(case="landed"):
            (self.folder / "extra.py").unlink()
            self.lesson(status="rule", scripts=entries(["second.sh"]))
            self.expect(self.check(), both, "^DRIFT landed-folder-present: LL-001 is rule")

    def test_a_folder_in_the_place_of_a_listed_file_is_not_the_file(self):
        self.standard()
        (self.folder / "first.py").unlink()
        (self.folder / "first.py").mkdir()
        self.expect(self.check(), "^DRIFT bad-folder: Scripts/LL-001: ",
                    "^DRIFT missing-file: LL-001 lists Scripts/LL-001/first.py; not on disk$")


class CaptureRecordTests(_Lines):
    """The `captured-scripts:` record against the stored files."""

    REMEDY = ("; copy every file of Scripts/LL-001 to a scratch folder, run --detach --discard, and attach the "
              "copies again$")
    UNRECORDED = "^DRIFT unrecorded-file: Scripts/LL-001/first.py has no entry .* record of LL-001" + REMEDY
    MISMATCH = "^DRIFT record-mismatch: Scripts/LL-001/first.py differs from .* record of LL-001" + REMEDY

    def attached(self):
        """A lesson with the two scripts, as --attach writes it, and the lines of its record."""
        shutil.rmtree(self.scripts, ignore_errors=True)
        lesson = self.lesson()
        sources = [self.source(name, data) for name, data in TWO_SCRIPTS.items()]
        self.assertEqual(self.attach(*sources).returncode, 0)
        return lesson, record_lines(*sources)

    def test_a_record_that_disagrees_is_drift(self):
        lesson, (key, first, second) = self.attached()
        self.expect(self.check())
        good = lesson.read_bytes()
        cases = {
            "bad-record": (good.replace(first.encode(), first.replace("- ", "- 0").encode()),
                           "^DRIFT bad-record: the captured-scripts: record of LL-001 holds the line '  - 0"),
            "unrecorded-file": (good.replace(f"{first}\n".encode(), b""), self.UNRECORDED),
            "unrecorded-file, no record": (
                good.replace(f"{key}\n{first}\n{second}\n".encode(), b""),
                self.UNRECORDED, self.UNRECORDED.replace("first.py", "second.sh")),
            "record-mismatch": (good.replace(first.encode(), second.replace("second.sh", "first.py").encode()),
                                self.MISMATCH),
        }
        for case, (data, *lines) in cases.items():
            with self.subTest(case=case):
                self.assertNotEqual(data, good)
                lesson.write_bytes(data)
                self.expect(self.check(), *lines)
                self.expect(self.check("--lesson", "LL-001"), *lines)
                self.assertEqual(lesson.read_bytes(), data)

    def test_the_remedy_makes_the_check_clean_and_keeps_every_file(self):
        self.attached()
        (self.folder / "first.py").write_bytes(b"edited\n")
        self.expect(self.check(), self.MISMATCH)
        copies = [self.source(path.name, path.read_bytes(), sub="copy") for path in sorted(self.folder.iterdir())]
        self.assertEqual(self.detach("--discard").returncode, 0)
        self.assertEqual(self.attach(*copies).returncode, 0)
        self.expect(self.check())
        self.assertEqual((self.folder / "first.py").read_bytes(), b"edited\n")

    def test_a_record_with_no_folder_is_read_too(self):
        lesson, (_key, first, _second) = self.attached()
        self.assertEqual(self.detach("--discard").returncode, 0)
        self.expect(self.check())
        good = lesson.read_bytes()
        for status in ("open", "rule"):
            with self.subTest(status=status):
                data = good.replace(b"status: open", f"status: {status}".encode())
                lesson.write_bytes(data.replace(first.encode(), f"{first} # note".encode()))
                self.expect(self.check(), "^DRIFT bad-record: .*LL-001 .* # note', which --attach does not write")
        bad = good.replace(first.encode(), f"{first} # note".encode())
        with self.subTest(case="two files with the same bad line"):
            lesson.write_bytes(bad)
            twin = self.lesson(name="Twin", data=bad)
            self.expect(self.check(), "^DRIFT bad-record: ")
            twin.unlink()
        for case, data in (("a good record", good), ("a bad record", bad)):
            with self.subTest(case=f"a lesson that cannot be read, {case}"):
                lesson.write_bytes(b"\xef\xbb\xbf" + data)
                self.expect(self.check(), "^UNREADABLE: LL-001-Sample.md: ")

    def test_line_endings_and_an_older_entry_of_the_name_are_no_drift(self):
        lesson, (_key, first, second) = self.attached()
        stored = self.folder / "first.py"
        stored.write_bytes(stored.read_bytes().replace(b"\r\n", b"\n"))
        older = second.replace("second.sh", "first.py")
        lesson.write_bytes(lesson.read_bytes().replace(first.encode(), f"{older}\n{first}\n{older}".encode()))
        self.expect(self.check())

    def test_an_unlisted_file_and_a_landed_folder_keep_their_one_line(self):
        self.fill()
        self.lesson(scripts=entries(["second.sh"]))
        self.expect(self.check(), "^DRIFT unlisted-file: Scripts/LL-001/first.py ")
        self.lesson(status="rule", scripts=entries(TWO_SCRIPTS), record=())
        self.expect(self.check(), "^DRIFT landed-folder-present: LL-001 is rule")


class DuplicateLessonTests(_Lines):
    def test_two_lesson_files_with_a_folder_give_one_line(self):
        self.standard()
        for first, second in (("open", "rule"), ("rule", "rule"), ("rule", "open")):
            with self.subTest(first=first, second=second):
                self.lesson(status=first, scripts=entries(TWO_SCRIPTS))
                self.lesson(status=second, scripts=entries(TWO_SCRIPTS), archived=True)
                line = ("^DRIFT duplicate-lesson: LL-001 has 2 files: "
                        "(LL-001-Sample.md, Archive/LL-001-Sample.md|Archive/LL-001-Sample.md, LL-001-Sample.md)"
                        ".*resolve")
                self.expect(self.check(), line)
                self.expect(self.check("--lesson", "LL-001"), line)

    def test_a_list_with_no_folder_is_enough(self):
        self.lesson(scripts=entries(["lost.py"]))
        self.lesson(scripts=entries(["lost.py"]), name="Twin")
        self.expect(self.check(), "^DRIFT duplicate-lesson: LL-001 has 2 files: LL-001-Sample.md, LL-001-Twin.md",
                    "^DRIFT missing-file: LL-001 lists Scripts/LL-001/lost.py; not on disk$")

    def test_two_files_that_carry_no_script_give_no_line(self):
        self.lesson()
        self.lesson(name="Twin")
        self.expect(self.check())

    def test_an_unreadable_twin_keeps_its_list_unknown(self):
        self.fill()
        self.lesson(scripts=entries(["first.py"]))
        self.lesson(name="Twin", data=b"\xef\xbb\xbf" + lesson_text(scripts=entries(["second.sh"])))
        self.expect(self.check(), "^DRIFT duplicate-lesson: ", "^UNREADABLE: LL-001-Twin.md: ")


class ReadErrorTests(_Lines):
    """Runs the function in this process, because a child process cannot see a patch."""

    def lines_of(self, lesson_id=None):
        import lesson_scripts

        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            lines, drift = lesson_scripts.check_lesson_scripts({"_lessons_dir": self.lessons}, lesson_id)
        self.assertEqual(out.getvalue(), "")
        self.assertEqual(drift, len(lines) - 1)
        self.assertNotIn("clean.", lines[-1])
        return lines[:-1]

    @contextlib.contextmanager
    def unlistable(self, folder):
        real = os.scandir
        with simulated_errors() as sim:

            def scandir(path="."):
                if Path(path) == folder:
                    raise sim.error(PermissionError("simulated denial"))
                return real(path)

            with mock.patch("os.scandir", scandir), mock.patch("os.listdir", lambda path=".": [
                    item.name for item in scandir(path)]):
                yield

    def test_a_folder_that_cannot_be_listed_does_not_end_the_check(self):
        self.standard()
        self.fill("LL-002")
        with self.unlistable(self.folder):
            first, second = self.lines_of()
        self.assertRegex(first, "^UNREADABLE: Scripts/LL-001 cannot be listed .*simulated denial")
        self.assertEqual(second, "DRIFT orphan-folder: Scripts/LL-002 has no lesson LL-002")

    def test_a_stored_file_that_cannot_be_read_does_not_end_the_check(self):
        self.standard()
        self.fill("LL-002")
        real, locked = Path.read_bytes, self.folder / "first.py"
        with simulated_errors() as sim:

            def data(path):
                if path == locked:
                    raise sim.error(PermissionError("simulated lock"))
                return real(path)

            with mock.patch.object(Path, "read_bytes", data):
                first, second = self.lines_of()
        self.assertEqual(first, "UNREADABLE: Scripts/LL-001/first.py cannot be read (simulated lock)")
        self.assertEqual(second, "DRIFT orphan-folder: Scripts/LL-002 has no lesson LL-002")

    def test_scripts_that_cannot_be_listed_does_not_end_the_check_of_the_lessons(self):
        self.lesson(scripts=[*entries(["first.py"]), "../config.yaml"])
        self.scripts.mkdir()
        with self.unlistable(self.scripts):
            first, second = self.lines_of()
        self.assertRegex(first, "^UNREADABLE: Scripts cannot be listed .*simulated denial")
        self.assertRegex(second, "^DRIFT bad-entry: ")

    def test_a_lesson_that_does_not_open_is_named(self):
        import lesson_scripts

        closed = self.lesson()
        self.lesson("LL-002", scripts=["../config.yaml"])
        real_text, real_bytes = lesson_scripts.read_text_preserving_newlines, Path.read_bytes
        with simulated_errors() as sim:

            def stops(path):
                if Path(path) == closed:
                    raise sim.error(PermissionError("simulated lock"))

            def text(path):
                stops(path)
                return real_text(path)

            def data(path):
                stops(path)
                return real_bytes(path)

            with mock.patch.object(lesson_scripts, "read_text_preserving_newlines", text), \
                    mock.patch.object(Path, "read_bytes", data):
                first, second = self.lines_of()
        self.assertRegex(first, "^UNREADABLE: LL-001-Sample.md: it does not open .*simulated lock")
        self.assertRegex(second, "^DRIFT bad-entry: LL-002 ")


class FolderSpellingTests(_InProcess):
    """Another lesson can spell the folder in many ways, and each one keeps the files. A lesson
    that cannot be read keeps them whatever it holds."""

    MARK = b"\xef\xbb\xbf"  # a lesson that starts with it cannot be read

    def detach_beside(self, data, archived=False):
        """A new LL-001 with one file, a LL-002 with the bytes `data`, and then each detach."""
        shutil.rmtree(self.scripts, ignore_errors=True)
        self.standard(status="applied", files={"a.py": b"1\n"})
        other = self.lesson("LL-002", data=data, archived=archived)
        before = self.snapshot()
        extras = (["--dry-run"], ["--discard", "--dry-run"], ["--discard"], [])
        return other, before, [self.main("--detach", *extra) for extra in extras]

    def assert_kept(self, before, runs, *messages):
        """Every run was refused, and every byte is still on disk."""
        self.assertEqual(self.snapshot(), before, runs)
        self.assertEqual((self.folder / "a.py").read_bytes(), b"1\n")
        for code, text, _raised in runs:
            self.assertEqual(code, 1, text)
            line = self.refused(text)
            for message in messages:
                self.assertIn(message, line)

    def test_every_spelling_refuses_and_keeps_every_file(self):
        for template in FOLDER_SPELLINGS:
            entry = template.format(n=1)
            with self.subTest(entry=entry):
                _other, before, runs = self.detach_beside(lesson_text("LL-002", scripts=[entry]))
                self.assert_kept(before, runs, f"LL-002 lists {entry}; remove the entry from that lesson first")

    def test_another_folder_is_no_obstacle(self):
        for template in OTHER_FOLDERS:
            entry = template.format(n=1)
            with self.subTest(entry=entry):
                _other, _before, runs = self.detach_beside(lesson_text("LL-002", scripts=[entry]))
                self.assertEqual([code for code, *_rest in runs[:3]], [0, 0, 0], runs)
                self.assertFalse(self.folder.exists(), runs)

    def test_an_unreadable_lesson_refuses_whatever_it_lists(self):
        for template in FOLDER_SPELLINGS + OTHER_FOLDERS:
            entry = template.format(n=1)
            with self.subTest(entry=entry):
                data = self.MARK + lesson_text("LL-002", scripts=[entry])
                other, before, runs = self.detach_beside(data)
                self.assert_kept(before, runs, f"{other} cannot be read (it starts with a byte order mark); repair that first")

    def test_a_lesson_that_is_unreadable_for_any_reason_refuses(self):
        def listing(line):
            return lesson_text("LL-002").replace(b"\n---", b"\nscripts:\n" + line.encode() + b"\n---", 1)

        wide = listing("  - Scripts/\u4e0a/../LL-001/a.py").decode()
        cases = unreadable_lessons("LL-002") | {
            "no byte": b"",
            "no script at all": self.MARK + lesson_text("LL-002"),
            "an entry over two lines": listing("  - Scripts\n    /LL-001/a.py"),
            "an escaped tab": listing('  - "Scripts/a\\tb/../LL-001/a.py"'),
            "an escaped space": listing('  - "Scripts\\ /LL-001/a.py"'),
            "an escaped letter": listing('  - "\\x53cripts/LL-001/a.py"'),
            "utf-16": wide.encode("utf-16"),
            "utf-16 without a mark": wide.encode("utf-16-le"),
            "utf-32": wide.encode("utf-32"),
        } | {f"no space before the path: {start}": self.MARK + listing(f"{start}Scripts/LL-001/a.py")
             for start in ("  -", "  _", "x", "  - ../old-", "  - \u00e9")}
        for archived in (False, True):
            for case, data in cases.items():
                with self.subTest(case=case, archived=archived):
                    other, before, runs = self.detach_beside(data, archived)
                    self.assert_kept(before, runs, f"{other} cannot be read (", "repair that first")
                    other.unlink()

    def test_a_lesson_that_does_not_open_refuses(self):
        import lesson_scripts

        real = lesson_scripts.read_text_preserving_newlines
        with simulated_errors() as sim:

            def text(path):
                if Path(path).name.startswith("LL-002"):
                    raise sim.error(PermissionError("simulated lock"))
                return real(path)

            with mock.patch.object(lesson_scripts, "read_text_preserving_newlines", text):
                other, before, runs = self.detach_beside(lesson_text("LL-002"))
        self.assert_kept(before, runs, f"{other} cannot be read (it does not open (simulated lock)")

    def test_one_refusal_names_both_kinds_and_every_file(self):
        third = self.lesson("LL-003", data=b"")
        fourth = self.lesson("LL-004", data=b"\xff", archived=True)
        _other, before, runs = self.detach_beside(lesson_text("LL-002", scripts=["Scripts/LL-001/a.py"]))
        self.assert_kept(before, runs, "LL-002 lists Scripts/LL-001/a.py; remove the entry from that lesson first; ",
                         f"{third} cannot be read (it has no frontmatter); {fourth} cannot be read (it is not UTF-8); repair")

    def test_an_orphan_folder_stays_beside_an_unreadable_lesson(self):
        self.fill(files={"a.py": b"1\n"})
        self.lesson("LL-002", data=b"")
        before = self.snapshot()
        self.assert_kept(before, [self.main("--detach", *extra) for extra in ([], ["--discard"])], "LL-002")

    def test_without_the_folder_an_unreadable_lesson_is_no_obstacle(self):
        lesson = self.lesson(status="applied", scripts=entries(["a.py"]))
        self.lesson("LL-002", data=self.MARK + lesson_text("LL-002", scripts=entries(["a.py"])))
        code, text, _raised = self.main("--detach")
        self.assertEqual(code, 0, text)
        self.assertEqual(lesson.read_bytes(), lesson_text(status="applied"))

    def test_an_entry_names_the_folder_of_one_id(self):
        import lesson_scripts

        for table, names in ((FOLDER_SPELLINGS, True), (OTHER_FOLDERS, False)):
            for template in table:
                for number, lid in ((1, "LL-001"), (7, "LL-007")):
                    entry = template.format(n=number)
                    with self.subTest(entry=entry):
                        self.assertEqual(lesson_scripts._points_into(entry, lid), names)


class OwnSpellingTests(_InProcess):
    """The picked lesson can spell its own folder in another way. A detach would delete the file
    and keep the entry, so it refuses."""

    EXTRAS = (["--dry-run"], ["--discard", "--dry-run"], ["--discard"], [])

    def test_an_odd_spelling_of_the_own_folder_refuses(self):
        import lesson_scripts

        odd = [entry for entry in (template.format(n=1) for template in FOLDER_SPELLINGS)
               if lesson_scripts._own_name(entry, "LL-001") is None]
        self.assertGreaterEqual(len(odd), len(FOLDER_SPELLINGS) - 3)  # Windows reads two more as own
        for entry in odd:
            for listed in ([entry], [*entries(["a.py"]), entry]):
                for folder in (True, False):
                    with self.subTest(entry=entry, listed=len(listed), folder=folder):
                        shutil.rmtree(self.scripts, ignore_errors=True)
                        if folder:
                            self.fill(files={"a.py": b"1\n"})
                        self.lesson(status="applied", scripts=listed)
                        before = self.snapshot()
                        for extra in self.EXTRAS:
                            code, text, _raised = self.main("--detach", *extra)
                            self.assertEqual(self.snapshot(), before, text)
                            self.assertEqual(code, 1, text)
                            self.assertEqual(self.refused(text), f"REFUSED: LL-001 lists {entry}, which is not a "
                                             "Scripts/LL-001/{name} path; correct the entry first")

    def test_one_refusal_names_every_odd_entry(self):
        self.fill(files={"a.py": b"1\n"})
        self.lesson(status="applied", scripts=["./Scripts/LL-001/a.py", "Scripts/LL-002/b.py", "Scripts/LL-1/a.py"])
        self.assertIn("LL-001 lists ./Scripts/LL-001/a.py, Scripts/LL-1/a.py, which", self.refused(self.main("--detach")[1]))

    def test_an_entry_of_another_folder_changes_nothing(self):
        others = [template.format(n=1) for template in OTHER_FOLDERS]
        lesson = self.standard(status="applied", files={"a.py": b"1\n"})
        lesson.write_bytes(lesson_text(status="applied", scripts=[*entries(["a.py"]), *others]))
        code, text, _raised = self.main("--detach")
        self.assertEqual(code, 0, text)
        self.assertFalse(self.folder.exists())
        self.assertEqual(lesson.read_bytes(), lesson_text(status="applied", scripts=others))


class BrokenArchiveTests(_InProcess):
    """An `Archive/` that exists and cannot be listed hides its lessons, so nothing is deleted."""

    def setUp(self):
        super().setUp()
        self.archive = self.lessons / "Archive"
        self.target = self.tmp / "archive target"

    def broken(self):
        """Yield for each way in which `Archive/` exists and is no folder, and then put it back.
        An archived lesson lists a.py."""
        self.lesson("LL-002", scripts=entries(["a.py"]), archived=True)
        away = self.archive.rename(self.tmp / "away")
        self.target.mkdir()
        # Made under another name, so the cleanup of the link never meets the real folder.
        self.link_dir(self.tmp / "link", self.target)
        (self.tmp / "link").rename(self.archive)
        self.target.rmdir()
        yield "a link with a missing target"
        (os.rmdir if os.name == "nt" else os.unlink)(self.archive)
        self.archive.write_bytes(b"no folder\n")
        yield "a file"
        self.archive.unlink()
        away.rename(self.archive)

    def assert_refused_run(self, before, *args):
        code, text, _raised = self.main(*args)
        self.assertEqual(self.snapshot(), before, text)
        self.assertEqual(code, 1, text)
        self.assertIn(f"{self.archive} exists and is no folder", self.refused(text))

    def test_every_detach_refuses(self):
        self.standard(status="applied", files={"a.py": b"1\n"})
        extras = (["--dry-run"], ["--discard", "--dry-run"], ["--discard"], [])
        for case in self.broken():
            for extra in extras:
                with self.subTest(archive=case, extra=extra):
                    before = self.snapshot()
                    self.assertEqual(before["planwise/LessonsLearned/Scripts/LL-001/a.py"], b"1\n")
                    self.assert_refused_run(before, "--detach", *extra)
        with self.subTest(archive="a folder again"):
            self.assertIn("LL-002 lists Scripts/LL-001/a.py", self.refused(self.main("--detach")[1]))

    def test_attach_refuses(self):
        self.standard(files={"a.py": b"1\n"})
        source = self.source("b.py")
        for case in self.broken():
            for extra in (["--dry-run"], []):
                with self.subTest(archive=case, extra=extra):
                    self.assert_refused_run(self.snapshot(), "--attach", source, *extra)

    def test_the_check_is_never_clean(self):
        self.standard(files={"a.py": b"1\n"})
        for case in self.broken():
            for args in (["--check"], ["--check", "--lesson", "LL-001"], ["--check", "--lesson", "LL-002"]):
                with self.subTest(archive=case, args=args):
                    before = self.snapshot()
                    result = self.run_script(*args)
                    self.assertEqual(result.returncode, 1, self.context(result))
                    self.assertEqual(len(self.lines(result, "UNREADABLE: ")), 1, self.context(result))
                    self.assertIn(f"{self.archive} exists and is no folder", result.stdout)
                    self.assertTrue(result.stdout.rstrip().endswith("1 drift line(s)."), self.context(result))
                    self.assertNotIn("clean.", result.stdout)
                    self.assertEqual(self.snapshot(), before)

    def test_an_absent_archive_is_valid(self):
        self.archive.rmdir()
        lesson = self.lesson()
        src = self.source("a.py")
        code, text, _raised = self.main("--attach", src)
        self.assertEqual(code, 0, text)
        self.assertIn("clean.", self.run_script("--check").stdout)
        code, text, _raised = self.main("--detach", "--discard")
        self.assertEqual(code, 0, text)
        self.assertEqual(lesson.read_bytes(), lesson_text(record=record_lines(src)))


class RivalFileTests(_InProcess):
    """Another process can create a target after the refusals ran and before the copy starts."""

    def test_an_attach_leaves_a_file_that_it_did_not_create(self):
        self.lesson()
        sources = [self.source("a.py", b"a\n"), self.source("b.py", b"b\n")]
        rival = self.folder / "b.py"
        before = self.snapshot()
        with simulated_errors(expect=1) as sim:
            def rival_first(path, mode="r", *args, **kwargs):
                if mode == "xb" and Path(path) == rival:
                    rival.write_bytes(b"from another process\n")
                    raise sim.error(FileExistsError("simulated file of another process"))
                return open(path, mode, *args, **kwargs)

            with mock.patch("lesson_scripts.open", rival_first, create=True):
                code, text, _raised = self.main("--attach", *sources)
        self.assertEqual(code, 1, text)
        self.assertEqual(rival.read_bytes(), b"from another process\n")
        # The message names the two folders of this call, and not the file of the other process.
        self.assertEqual(self.refused(text), "REFUSED: the attach failed (simulated file of another process); "
                         f"still on disk: {self.scripts}, {self.folder}")
        rival.unlink()
        self.folder.rmdir()
        self.scripts.rmdir()
        self.assertEqual(self.snapshot(), before)


if __name__ == "__main__":
    unittest.main()
