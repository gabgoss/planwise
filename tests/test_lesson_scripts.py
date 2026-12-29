#!/usr/bin/env python3
"""`lesson_scripts.py` attaches and detaches the session scripts a lesson carries. The tests of
`--check` and of the folder spellings are in `test_lesson_scripts_check.py`.

`--detach` deletes a folder of the user's files, so each cell of its interaction matrix has a
test here, and every refusal is asserted to leave each file on disk with its bytes. Each guard
is reached through a real folder, a real link and a real lesson file.

Run from the project root:
    python -B -m pytest -q -c cloned-repos/planwise/pytest.ini cloned-repos/planwise/tests/test_lesson_scripts.py
"""

import contextlib
import hashlib
import io
import itertools
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import ClassVar
from unittest import mock

sys.dont_write_bytecode = True
SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from simulated_error import simulated_errors

SCRIPT = SCRIPTS_DIR / "lesson_scripts.py"

# The comment lines a lesson template carries at the end of its frontmatter.
COMMENTED_KEYS = [
    (
        "# promoted-to:                                                  "
        "# owning backlog item id(s), e.g. BB-{NNN}; set at capture-archive"
    ),
    (
        "# superseded-by:                                                "
        "# the newer lesson's id, LL-{NNN}; set when a newer lesson replaces this one"
    ),
    (
        "# rule-as:                                                      "
        "# DEPRECATED alias for applied-as \u2014 read for back-compat, never written"
    ),
]

LANDED = ("rule", "applied", "superseded", "discarded")
TWO_SCRIPTS = {"first.py": b"print(1)\r\n", "second.sh": b"echo 2\n"}


def record_lines(*sources):
    """The `captured-scripts:` record of an attach of `sources`, as the lines of a lesson file. The
    digests are computed here again, so a change of the format in the script fails a test."""
    lines = ["captured-scripts:"]
    for source in map(Path, sources):
        content = hashlib.sha256(source.read_bytes().replace(b"\r\n", b"\n")).hexdigest()[:16]
        folder = os.path.normcase(os.path.realpath(source.parent))
        place = hashlib.sha256(os.fsencode(os.path.join(folder, os.path.normcase(source.name)))).hexdigest()[:16]
        lines.append(f"  - {content} {place} {source.name}")
    return lines


def lesson_text(lesson="LL-001", status="open", scripts=(), inline=False, newline="\n", record=()):
    """The bytes of one lesson file. `status=None` leaves the status key out, and `record` holds
    lines of `record_lines`."""
    lines = ["---", f"id: {lesson}", "title: Sample lesson"]
    if status is not None:
        lines.append(f"status: {status}")
    if inline:
        lines.append("scripts: [" + ", ".join(scripts) + "]")
        lines += COMMENTED_KEYS
    elif scripts:
        lines.append("scripts:")
        lines += [f"  - {entry}" for entry in scripts]
    lines += [*record, "---", "", "# Sample lesson", "", "Body text.", ""]
    return newline.join(lines).encode("utf-8")


def entries(names, lesson="LL-001"):
    return [f"Scripts/{lesson}/{name}" for name in names]


def unreadable_lessons(lesson="LL-001"):
    """The bytes of a lesson file for each reason why it cannot be read."""
    lid = lesson.encode()
    head = b"---\nid: " + lid + b"\n"
    listed = "\n".join(f"  - {entry}" for entry in entries(TWO_SCRIPTS, lesson))
    landed = lesson_text(lesson, status="rule", scripts=entries(TWO_SCRIPTS, lesson))
    block = b"scripts:\n" + listed.encode() + b"\n"
    # Each of these holds a landed status that a looser reader would accept.
    looks_landed = {
        "not utf-8, landed": landed.replace(b"Sample lesson\n", b"Caf\xe9\n", 1),
        "byte order mark": b"\xef\xbb\xbf" + landed,
        "no closing fence, status in the body": (
            head + block + b"title: Sample\n\n# Body\nstatus: rule\n\n---\n"
        ),
        "no closing fence, no blank line": (
            head + block + b"title: Sample\nThe target used\nstatus: rule\n---\n"
        ),
        "id of another lesson": landed.replace(b"id: " + lid, b"id: LL-003"),
        "status twice": landed.replace(b"status: rule", b"status: open\nstatus: rule"),
        "scripts twice": landed.replace(block, block + block),
        "scripts is a scalar": landed.replace(block, b"scripts: Scripts/" + lid + b"/first.py\n"),
        "scripts is a mapping": landed.replace(block, b"scripts:\n  first: Scripts/" + lid + b"/first.py\n"),
    }
    return looks_landed | {
        "no status key": lesson_text(lesson, status=None, scripts=entries(TWO_SCRIPTS, lesson)),
        "empty value": lesson_text(lesson, status="", scripts=entries(TWO_SCRIPTS, lesson)),
        "no frontmatter": b"# Sample lesson\n\nstatus: applied\n",
        "status only in the body": (
            lesson_text(lesson, status=None, scripts=entries(TWO_SCRIPTS, lesson)) + b"status: applied\n"
        ),
        "not utf-8": (
            head + b"title: \xff\xfe\nscripts:\n" + listed.encode() + b"\n---\n"
        ),
    }


class _Tree(unittest.TestCase):
    def setUp(self):
        holder = tempfile.TemporaryDirectory(prefix="lesson_scripts_test_")
        self.addCleanup(holder.cleanup)
        self.tmp = Path(holder.name).resolve()
        planwise = self.tmp / "planwise"
        self.lessons = planwise / "LessonsLearned"
        self.scripts = self.lessons / "Scripts"
        self.folder = self.scripts / "LL-001"
        self.sources = self.tmp / "sources"
        (self.lessons / "Archive").mkdir(parents=True)
        self.sources.mkdir()
        self.config = planwise / "config.yaml"
        self.config.write_bytes(
            b"project:\n  planwise_root: planwise\n  lessons_dir: LessonsLearned\n"
        )

    # -- fixtures
    def lesson(self, lesson="LL-001", status="open", scripts=(), *, archived=False,
               name="Sample", data=None, **kwargs):
        parent = self.lessons / "Archive" if archived else self.lessons
        path = parent / f"{lesson}-{name}.md"
        if data is None:
            kwargs.setdefault("record", self.record_of(lesson, scripts))
            data = lesson_text(lesson, status, scripts, **kwargs)
            self.record = kwargs["record"]
        path.write_bytes(data)
        return path

    def record_of(self, lesson, scripts):
        """The capture record of the files on disk that `scripts` lists, in any spelling."""
        folder = self.scripts / lesson
        listed = [path for path in sorted(folder.iterdir()) if path.is_file()
                  and any(entry.endswith(path.name) for entry in scripts)] if folder.is_dir() else []
        return record_lines(*listed) if listed else []

    def fill(self, lesson="LL-001", files=None):
        folder = self.scripts / lesson
        folder.mkdir(parents=True)
        for name, data in (TWO_SCRIPTS if files is None else files).items():
            (folder / name).write_bytes(data)
        return folder

    def standard(self, status="open", files=None, **kwargs):
        """One lesson that lists exactly the files of its folder."""
        files = TWO_SCRIPTS if files is None else files
        self.fill(files=files)
        return self.lesson(status=status, scripts=entries(files), **kwargs)

    def source(self, name, data=b"print('source')\n", sub=""):
        parent = self.sources / sub
        parent.mkdir(parents=True, exist_ok=True)
        path = parent / name
        path.write_bytes(data)
        return path

    def link_dir(self, link, target):
        """A directory link that needs no admin right: a junction on Windows, else a symlink."""
        if os.name == "nt":
            made = subprocess.run(
                ["cmd", "/c", "mklink", "/J", str(link), str(target)],
                capture_output=True, check=False,
            )
            if made.returncode != 0:
                self.skipTest("the platform refuses to make a junction")
            self.addCleanup(lambda: os.path.lexists(link) and os.rmdir(link))
        else:
            try:
                os.symlink(target, link, target_is_directory=True)
            except (OSError, NotImplementedError):
                self.skipTest("the platform refuses to make a symbolic link")
            self.addCleanup(lambda: os.path.islink(link) and os.unlink(link))

    # -- running and reading
    def run_script(self, *args):
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        return subprocess.run(
            [sys.executable, "-B", str(SCRIPT), "--config", str(self.config), *args],
            cwd=self.tmp,
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )

    def attach(self, *sources, lesson="LL-001", extra=()):
        return self.run_script("--lesson", lesson, "--attach", *map(str, sources), *extra)

    def detach(self, *extra, lesson="LL-001"):
        return self.run_script("--lesson", lesson, "--detach", *extra)

    def snapshot(self):
        """Every file and folder under the tree, with the bytes of each file."""
        seen = {}
        for path in sorted(self.tmp.rglob("*")):
            seen[path.relative_to(self.tmp).as_posix()] = (
                path.read_bytes() if path.is_file() else None
            )
        return seen

    def context(self, result):
        return f"exit {result.returncode}\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}"

    def lines(self, result, prefix):
        both = result.stdout.splitlines() + result.stderr.splitlines()
        return [line for line in both if line.startswith(prefix)]

    def assert_refused(self, result, before, code=1):
        self.assertEqual(result.returncode, code, self.context(result))
        self.assertEqual(len(self.lines(result, "REFUSED:")), 1, self.context(result))
        self.assertEqual(self.lines(result, "DETACHED:"), [], self.context(result))
        self.assertEqual(self.snapshot(), before)

    def assert_detached(self, result, names=tuple(TWO_SCRIPTS)):
        self.assertEqual(result.returncode, 0, self.context(result))
        self.assertFalse(os.path.lexists(self.folder), self.context(result))
        self.assertEqual(self.lines(result, "REFUSED:"), [], self.context(result))
        out = result.stdout.splitlines()
        done = [i for i, line in enumerate(out) if line.startswith("DETACHED: ")]
        self.assertEqual(len(done), 1, self.context(result))
        self.assertIn("LL-001", out[done[0]])
        self.assertTrue(out[done[0]].endswith(f"({len(names)} files)"), out[done[0]])
        for name in names:
            self.assertIn(name, "\n".join(out[: done[0]]), self.context(result))


class AttachTests(_Tree):
    def test_crlf_source_is_copied_byte_for_byte_and_its_entry_is_written(self):
        lesson = self.lesson()
        data = b"print('a')\r\nprint('b')\r\n\xff"
        src = self.source("probe.py", data)
        result = self.attach(src)
        self.assertEqual(result.returncode, 0, self.context(result))
        self.assertEqual((self.folder / "probe.py").read_bytes(), data)
        self.assertEqual(src.read_bytes(), data)
        self.assertEqual(lesson.read_bytes(), lesson_text(scripts=entries(["probe.py"]), record=record_lines(src)))
        out = result.stdout.splitlines()
        self.assertEqual(out[0], f"copied: {src} -> Scripts/LL-001/probe.py")
        self.assertEqual(out[1:], ["LISTED: 1 entries added to LL-001-Sample.md"])

    def test_two_sources_are_both_copied_and_listed(self):
        lesson = self.lesson()
        sources = [self.source("first.py"), self.source("second.sh")]
        result = self.attach(*sources)
        self.assertEqual(result.returncode, 0, self.context(result))
        self.assertEqual(sorted(p.name for p in self.folder.iterdir()), ["first.py", "second.sh"])
        self.assertEqual(
            lesson.read_bytes(),
            lesson_text(scripts=entries(["first.py", "second.sh"]), record=record_lines(*sources)),
        )

    def test_archived_lesson_is_found(self):
        self.lesson(status="orphaned", archived=True)
        result = self.attach(self.source("probe.py"))
        self.assertEqual(result.returncode, 0, self.context(result))
        self.assertTrue((self.folder / "probe.py").is_file())

    def test_dry_run_writes_nothing_and_prints_the_entries(self):
        self.lesson()
        src = self.source("probe.py")
        before = self.snapshot()
        result = self.attach(src, extra=["--dry-run"])
        self.assertEqual(result.returncode, 0, self.context(result))
        self.assertEqual(
            result.stdout.splitlines()[:2],
            [f"would copy: {src} -> Scripts/LL-001/probe.py", "would list: Scripts/LL-001/probe.py"],
        )
        self.assertEqual(self.snapshot(), before)

    def test_refuses_missing_lesson(self):
        self.lesson()
        self.fill("LL-009", {"kept.py": b"kept\n"})
        src = self.source("probe.py")
        before = self.snapshot()
        result = self.attach(src, lesson="LL-009")
        self.assert_refused(result, before)
        line = self.lines(result, "REFUSED:")[0]
        self.assertTrue(line.startswith("REFUSED: lesson LL-009 not found in "), line)
        self.assertTrue(line.endswith(" or Archive/"), line)

    def test_refuses_two_lesson_files_with_one_id(self):
        self.lesson()
        self.lesson(name="Twin", archived=True)
        src = self.source("probe.py")
        before = self.snapshot()
        self.assert_refused(self.attach(src), before)

    def _refuses_beside_a_good_source(self, bad):
        """One bad source refuses the whole call, so the good one is not copied either."""
        self.lesson()
        self.fill(files={"kept.py": b"kept\n"})
        good = self.source("good.py")
        before = self.snapshot()
        self.assert_refused(self.attach(good, bad), before)

    def test_refuses_missing_source(self):
        self._refuses_beside_a_good_source(self.sources / "absent.py")

    def test_refuses_lesson_id_basename(self):
        self._refuses_beside_a_good_source(self.source("LL-002-helper.py"))

    def test_refuses_markdown_basename(self):
        self._refuses_beside_a_good_source(self.source("notes.md"))

    def test_refuses_existing_destination(self):
        self._refuses_beside_a_good_source(self.source("kept.py", b"replacement\n"))

    def test_refuses_two_sources_with_one_basename(self):
        self.lesson()
        self.fill(files={"kept.py": b"kept\n"})
        one = self.source("same.py", b"one\n", sub="a")
        two = self.source("same.py", b"two\n", sub="b")
        before = self.snapshot()
        self.assert_refused(self.attach(one, two), before)


class DetachMatrixTests(_Tree):
    def test_lesson_value_not_ll_digits_exits_2(self):
        self.standard(status="applied")
        before = self.snapshot()
        values = ("LL-", "001", "ll-001", "LL-00a", "LL-001x", "LL-001\n",
                  "LL-001/..", "../LL-001", "LL-../LL-001")
        for value in values:
            for extra in ((), ("--discard",)):
                with self.subTest(value=value, extra=extra):
                    self.assert_refused(self.detach(*extra, lesson=value), before, code=2)

    def test_folder_absent_refuses(self):
        self.lesson(status="applied")
        before = self.snapshot()
        for extra in ((), ("--discard",)):
            with self.subTest(extra=extra):
                self.assert_refused(self.detach(*extra), before)

    def test_folder_resolving_outside_scripts_refuses(self):
        outside = self.tmp / "outside"
        outside.mkdir()
        (outside / "precious.py").write_bytes(b"precious\n")
        self.scripts.mkdir()
        self.link_dir(self.folder, outside)
        self.lesson(status="applied", scripts=entries(["precious.py"]))
        before = self.snapshot()
        for extra in ((), ("--discard",)):
            with self.subTest(extra=extra):
                self.assert_refused(self.detach(*extra), before)
                self.assertEqual((outside / "precious.py").read_bytes(), b"precious\n")
                self.assertTrue(os.path.lexists(self.folder))

    def test_folder_holding_a_subfolder_refuses(self):
        self.standard(status="applied")
        (self.folder / "sub").mkdir()
        (self.folder / "sub" / "deep.py").write_bytes(b"deep\n")
        before = self.snapshot()
        self.assert_refused(self.detach(), before)

    def test_folder_holding_a_subfolder_refuses_even_with_discard(self):
        for status in ("applied", "open"):
            with self.subTest(status=status):
                shutil.rmtree(self.scripts, ignore_errors=True)
                self.standard(status=status)
                (self.folder / "sub").mkdir()
                before = self.snapshot()
                self.assert_refused(self.detach("--discard"), before)

    def test_folder_holding_a_link_refuses(self):
        self.standard(status="applied")
        outside = self.tmp / "outside"
        outside.mkdir()
        (outside / "precious.py").write_bytes(b"precious\n")
        self.link_dir(self.folder / "linked", outside)
        before = self.snapshot()
        for extra in ((), ("--discard",)):
            with self.subTest(extra=extra):
                self.assert_refused(self.detach(*extra), before)
                self.assertEqual((outside / "precious.py").read_bytes(), b"precious\n")
                self.assertTrue(os.path.lexists(self.folder / "linked"))

    def test_folder_holding_a_file_link_refuses(self):
        self.standard(status="applied")
        target = self.source("target.py")
        try:
            os.symlink(target, self.folder / "linked.py")
        except (OSError, NotImplementedError):
            self.skipTest("the platform refuses to make a symbolic link to a file")
        before = self.snapshot()
        for extra in ((), ("--discard",)):
            with self.subTest(extra=extra):
                self.assert_refused(self.detach(*extra), before)
                self.assertTrue((self.folder / "linked.py").is_symlink())

    def test_landed_status_proceeds(self):
        for status in LANDED:
            for archived in (False, True):
                with self.subTest(status=status, archived=archived):
                    for old in self.lessons.rglob("LL-001-*.md"):
                        old.unlink()
                    lesson = self.standard(status=status, archived=archived)
                    result = self.detach()
                    self.assert_detached(result)
                    self.assertEqual(lesson.read_bytes(), lesson_text(status=status, record=self.record))
                    after = result.stdout[result.stdout.index("DETACHED: "):].splitlines()
                    self.assertEqual(after[1:], ["UNLISTED: 2 entries removed from LL-001-Sample.md"])

    def test_detach_leaves_other_folders(self):
        self.standard(status="applied")
        other = self.fill("LL-002", {"other.py": b"other\n"})
        self.assert_detached(self.detach())
        self.assertEqual((other / "other.py").read_bytes(), b"other\n")

    def test_crlf_lesson_status_is_read(self):
        self.standard(status="applied", newline="\r\n")
        self.assert_detached(self.detach())

    def test_other_status_refuses_without_discard(self):
        for status in ("open", "orphaned", "archived", "not-applied", "captured", "promoted", "documented"):
            with self.subTest(status=status):
                shutil.rmtree(self.scripts, ignore_errors=True)
                self.standard(status=status)
                before = self.snapshot()
                self.assert_refused(self.detach(), before)

    def test_other_status_deletes_with_discard(self):
        for status in ("open", "orphaned"):
            with self.subTest(status=status):
                self.standard(status=status)
                self.assert_detached(self.detach("--discard"))

    def test_unreadable_lesson_refuses_without_discard(self):
        self.fill()
        for case, data in unreadable_lessons().items():
            with self.subTest(case=case):
                self.lesson(data=data)
                before = self.snapshot()
                self.assert_refused(self.detach(), before)

    def test_unreadable_lesson_deletes_with_discard(self):
        for case, data in unreadable_lessons().items():
            with self.subTest(case=case):
                shutil.rmtree(self.scripts, ignore_errors=True)
                self.fill()
                lesson = self.lesson(data=data)
                result = self.detach("--discard")
                self.assert_detached(result)
                self.assertEqual(lesson.read_bytes(), data)
                self.assertEqual(len(self.lines(result, "No list was edited: ")), 1, self.context(result))

    def test_orphan_folder_refuses_without_discard(self):
        self.fill()
        self.lesson("LL-002", status="applied")
        before = self.snapshot()
        self.assert_refused(self.detach(), before)

    def test_orphan_folder_deletes_with_discard(self):
        self.fill()
        self.assert_detached(self.detach("--discard"))

    def test_two_lesson_files_refuse(self):
        self.standard(status="applied")
        self.lesson(status="applied", name="Twin", archived=True)
        before = self.snapshot()
        self.assert_refused(self.detach(), before)

    def test_two_lesson_files_refuse_even_with_discard(self):
        self.standard(status="applied")
        for where, archived in (("archive", True), ("same directory", False)):
            with self.subTest(where=where):
                twin = self.lesson(status="open", name="Twin", archived=archived)
                before = self.snapshot()
                self.assert_refused(self.detach("--discard"), before)
                twin.unlink()

    def test_dry_run_of_an_allowed_detach_lists_and_keeps_files(self):
        for status, extra in (("applied", ()), ("open", ("--discard",))):
            with self.subTest(status=status):
                shutil.rmtree(self.scripts, ignore_errors=True)
                self.standard(status=status)
                before = self.snapshot()
                result = self.detach("--dry-run", *extra)
                self.assertEqual(result.returncode, 0, self.context(result))
                for name in TWO_SCRIPTS:
                    self.assertIn(name, result.stdout)
                self.assertEqual(self.lines(result, "DETACHED:"), [], self.context(result))
                self.assertEqual(self.lines(result, "REFUSED:"), [], self.context(result))
                self.assertEqual(self.snapshot(), before)

    def test_dry_run_of_a_refused_detach_refuses(self):
        self.standard(status="open")
        before = self.snapshot()
        with self.subTest(refusal="status"):
            self.assert_refused(self.detach("--dry-run"), before)
        with self.subTest(refusal="bad lesson value"):
            self.assert_refused(self.detach("--dry-run", lesson="LL-x"), before, code=2)
        with self.subTest(refusal="folder absent"):
            self.assert_refused(self.detach("--dry-run", lesson="LL-002"), before)
        (self.folder / "sub").mkdir()
        before = self.snapshot()
        with self.subTest(refusal="subfolder"):
            self.assert_refused(self.detach("--dry-run", "--discard"), before)

    def test_discard_is_rejected_without_detach(self):
        self.standard(status="open")
        src = self.source("probe.py")
        before = self.snapshot()
        for mode in (["--lesson", "LL-001", "--attach", str(src)], ["--check"]):
            with self.subTest(mode=mode[-1]):
                result = self.run_script(*mode, "--discard")
                self.assertNotEqual(result.returncode, 0, self.context(result))
                self.assertEqual(self.snapshot(), before)


class DetachListTests(_Tree):
    """`--detach` against the `scripts:` lists: of its own lesson, and of every other one."""

    def test_an_unlisted_file_refuses_without_discard(self):
        self.standard(status="rule")
        (self.folder / "notes.py").write_bytes(b"notes\n")
        before = self.snapshot()
        for extra in ((), ("--dry-run",)):
            with self.subTest(extra=extra):
                result = self.detach(*extra)
                self.assert_refused(result, before)
                line = self.lines(result, "REFUSED:")[0]
                self.assertIn("Scripts/LL-001/notes.py", line)
                self.assertNotIn("first.py", line)

    def test_an_open_status_and_an_unlisted_file_are_named_in_one_line(self):
        self.standard(status="open")
        (self.folder / "notes.py").write_bytes(b"notes\n")
        before = self.snapshot()
        result = self.detach()
        self.assert_refused(result, before)
        self.assertIn("'open'", self.lines(result, "REFUSED:")[0])
        self.assertIn("notes.py", self.lines(result, "REFUSED:")[0])

    def test_an_unlisted_file_is_deleted_with_discard(self):
        self.standard(status="rule")
        (self.folder / "notes.py").write_bytes(b"notes\n")
        self.assert_detached(self.detach("--discard"), ("first.py", "second.sh", "notes.py"))

    def _refuses_for_the_other_lesson(self):
        before = self.snapshot()
        for extra in ((), ("--discard",), ("--discard", "--dry-run")):
            with self.subTest(extra=extra):
                result = self.detach(*extra)
                self.assert_refused(result, before)
                self.assertIn("LL-002", self.lines(result, "REFUSED:")[0])

    def test_a_file_that_another_lesson_lists_refuses_even_with_discard(self):
        self.standard(status="rule")
        spellings = ("Scripts/LL-001/first.py", "./scripts/ll-001/first.py", "Scripts\\LL-001\\first.py")
        for archived in (False, True):
            for entry in spellings:
                with self.subTest(archived=archived, entry=entry):
                    other = self.lesson("LL-002", scripts=[entry], archived=archived)
                    self._refuses_for_the_other_lesson()
                    other.unlink()

    def test_another_lesson_refuses_for_an_orphan_folder_too(self):
        self.fill()
        self.lesson("LL-002", scripts=entries(["first.py"]))
        self._refuses_for_the_other_lesson()

    def test_an_absent_folder_with_entries_finishes_the_list_edit(self):
        lesson = self.lesson(status="rule", scripts=entries(TWO_SCRIPTS))
        before = self.snapshot()
        dry = self.detach("--dry-run")
        self.assertEqual(dry.returncode, 0, self.context(dry))
        self.assertEqual(self.snapshot(), before)
        result = self.detach()
        self.assertEqual(result.returncode, 0, self.context(result))
        gone = [f"already gone: {entry}" for entry in entries(TWO_SCRIPTS)]
        self.assertEqual(self.lines(dry, "already gone:"), gone)
        self.assertEqual(self.lines(result, "already gone:"), gone)
        self.assertEqual(self.lines(result, "delete:"), [])
        self.assertEqual(lesson.read_bytes(), lesson_text(status="rule"))

    def test_an_absent_folder_keeps_the_status_refusal(self):
        self.lesson(status="open", scripts=entries(TWO_SCRIPTS))
        before = self.snapshot()
        self.assert_refused(self.detach(), before)
        result = self.detach("--discard")
        self.assertEqual(result.returncode, 0, self.context(result))

    def test_a_listed_file_that_is_gone_is_named_and_unlisted(self):
        self.fill(files={"first.py": b"1\n"})
        lesson = self.lesson(status="rule", scripts=entries(["first.py", "lost.py"]))
        result = self.detach()
        self.assert_detached(result, ("first.py",))
        self.assertEqual(self.lines(result, "already gone:"), ["already gone: Scripts/LL-001/lost.py"])
        self.assertEqual(lesson.read_bytes(), lesson_text(status="rule", record=self.record))

    def test_an_entry_of_another_folder_stays(self):
        self.fill()
        listed = entries(TWO_SCRIPTS)
        lesson = self.lesson(status="rule", scripts=[listed[0], "Scripts/LL-009/kept.py", listed[1]])
        self.assert_detached(self.detach())
        self.assertEqual(lesson.read_bytes(), lesson_text(status="rule", scripts=["Scripts/LL-009/kept.py"], record=self.record))

    def test_scripts_itself_a_link_refuses(self):
        outside = self.tmp / "outside"
        (outside / "LL-001").mkdir(parents=True)
        (outside / "LL-001" / "first.py").write_bytes(b"precious\n")
        self.link_dir(self.scripts, outside)
        self.lesson(status="applied", scripts=entries(["first.py"]))
        before = self.snapshot()
        for extra in ((), ("--discard",)):
            with self.subTest(extra=extra):
                self.assert_refused(self.detach(*extra), before)
                self.assertEqual((outside / "LL-001" / "first.py").read_bytes(), b"precious\n")
        with self.subTest(action="attach"):
            self.lesson(status="open")
            src = self.source("probe.py")
            before = self.snapshot()
            self.assert_refused(self.attach(src), before)

    def test_a_read_only_lesson_is_refused_before_the_first_delete(self):
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            self.skipTest("a root user writes a read-only file")
        lesson = self.standard(status="rule")
        self.addCleanup(os.chmod, lesson, stat.S_IREAD | stat.S_IWRITE)
        os.chmod(lesson, stat.S_IREAD)
        before = self.snapshot()
        self.assert_refused(self.detach(), before)


class _InProcess(_Tree):
    """Runs `main()` in this process, because a child process cannot see a patch."""

    def main(self, *args, out=None, err=None):
        import lesson_scripts

        out, err = io.StringIO() if out is None else out, io.StringIO() if err is None else err
        raised = code = None
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = lesson_scripts.main(["--config", str(self.config), "--lesson", "LL-001", *map(str, args)])
            except KeyboardInterrupt as exc:
                raised = exc
        return code, out.getvalue() + err.getvalue(), raised

    def interrupted(self, number, armed, *args):
        """`main()` with an interrupt at one traced line of the script: the line `number` from
        the moment `armed(output)` is true. Return what `main()` returns, and then the files of
        the folder and the output at the interrupt, or None when that line never came."""
        out, err, seen, at = io.StringIO(), io.StringIO(), itertools.count(1), []

        def trace(frame, event, _arg):
            if Path(frame.f_code.co_filename).name not in ("lesson_scripts.py", "reconcile_common.py"):
                return None
            if event == "line" and armed(out.getvalue()) and next(seen) == number:
                at.extend((self.files(), out.getvalue() + err.getvalue()))
                raise KeyboardInterrupt
            return trace

        before = sys.gettrace()
        sys.settrace(trace)
        try:
            result = self.main(*args, out=out, err=err)
        finally:
            sys.settrace(before)
        return *result, at or None

    def files(self):
        """The names in the folder of LL-001, or None without the folder."""
        return sorted(os.listdir(self.folder)) if self.folder.is_dir() else None

    def refused(self, text):
        found = [line for line in text.splitlines() if line.startswith("REFUSED:")]
        self.assertEqual(len(found), 1, text)
        self.assertNotIn("DETACHED:", text)
        self.assertNotIn("copied:", text)
        return found[0]

    @contextlib.contextmanager
    def delete_that(self, stops):
        """Every delete of a file goes through `stops(path)` first."""
        real = {name: getattr(os, name) for name in ("remove", "unlink")}

        def fake(name):
            def delete(path, *args, **kwargs):
                stops(Path(path).name)
                return real[name](path, *args, **kwargs)
            return delete

        with mock.patch("os.remove", fake("remove")), mock.patch("os.unlink", fake("unlink")):
            yield

    @contextlib.contextmanager
    def copy_that(self, stops):
        """Every copy goes through `stops(name)`. When that raises, half the bytes are written."""
        real_copy, real_pump = shutil.copy2, shutil.copyfileobj

        def copy2(source, target, **kwargs):
            try:
                stops(Path(target).name)
            except BaseException:
                Path(target).write_bytes(Path(source).read_bytes()[:3])
                raise
            return real_copy(source, target, **kwargs)

        def pump(reader, writer, *args):
            try:
                stops(Path(writer.name).name)
            except BaseException:
                writer.write(reader.read(3))
                raise
            return real_pump(reader, writer, *args)

        with mock.patch("shutil.copy2", copy2), mock.patch("shutil.copyfileobj", pump):
            yield


class DetachPartialFailureTests(_InProcess):
    def test_delete_that_fails_part_way_names_the_files_left(self):
        lesson = self.standard(status="applied")
        with simulated_errors() as sim:

            def stops(name):
                if name == "second.sh":
                    raise sim.error(PermissionError("simulated locked file"))

            with self.delete_that(stops):
                code, text, _raised = self.main("--detach")
        self.assertEqual(code, 1, text)
        line = self.refused(text)
        self.assertIn("second.sh", line)
        self.assertNotIn("first.py", line)
        self.assertEqual((self.folder / "second.sh").read_bytes(), TWO_SCRIPTS["second.sh"])
        self.assertEqual(lesson.read_bytes(), lesson_text(
            status="applied", scripts=entries(["second.sh"]), record=self.record))
        again = self.detach()
        self.assert_detached(again, ("second.sh",))
        self.assertEqual(lesson.read_bytes(), lesson_text(status="applied", record=self.record))

    def test_an_interrupted_delete_names_the_files_left_and_raises_again(self):
        lesson = self.standard(status="applied")

        def stops(name):
            if name == "second.sh":
                raise KeyboardInterrupt

        with self.delete_that(stops):
            _code, text, raised = self.main("--detach")
        self.assertIsInstance(raised, KeyboardInterrupt, text)
        line = self.refused(text)
        self.assertIn("second.sh", line)
        self.assertNotIn("first.py", line)
        self.assertEqual(lesson.read_bytes(), lesson_text(
            status="applied", scripts=entries(["second.sh"]), record=self.record))

    def test_no_delete_starts_after_an_interrupt(self):
        """One interrupt at each line from the `delete:` lines to the `DETACHED:` line."""
        moments = set()
        for number in itertools.count(1):
            shutil.rmtree(self.scripts, ignore_errors=True)
            lesson = self.standard(status="applied")
            before = lesson.read_bytes()
            _code, text, raised, at = self.interrupted(number, lambda out: "delete: " in out, "--detach")
            files, printed = at
            if "DETACHED:" in printed:
                break
            with self.subTest(line=number, files=files):
                self.assertIsInstance(raised, KeyboardInterrupt)
                self.assertEqual(self.files(), files, "a delete ran after the interrupt")
                moments.add(None if files is None else len(files))
                if files is None:
                    self.assertIn("DETACHED: Scripts/LL-001 (2 files)", text)
                    self.assertIn("UNLISTED: 2 entries", text)
                    self.assertEqual(lesson.read_bytes(), lesson_text(status="applied", record=self.record))
                    continue
                self.assertNotIn("DETACHED:", text)
                if len(files) == 2:
                    self.assertEqual(lesson.read_bytes(), before)
                else:
                    self.assertIn("still on disk: ", self.refused(text))
                    self.assertEqual(lesson.read_bytes(), lesson_text(
                        status="applied", scripts=entries(files), record=self.record))
        self.assertEqual(moments, {2, 1, 0, None})

    def test_a_second_interrupt_loses_neither_a_message_nor_the_list_edit(self):
        """One interrupt can stop the delete. Another one comes at the first line that starts
        with `at`, or at the call of the list edit."""
        import lesson_scripts

        real_say, real_edit = lesson_scripts._say, lesson_scripts.apply_list_edit
        rest = entries(["second.sh"])
        cases = {  # stops the delete, second interrupt, the entries left (None: no edit), the last message
            "at the report": (True, "REFUSED:", rest, "UNLISTED: 1 entries"),
            "at the message of the list": (True, "UNLISTED:", rest, "UNLISTED: 1 entries"),
            "at the list edit": (True, "edit", None, "LIST NOT EDITED: LL-001-Sample.md: KeyboardInterrupt;"),
            "at the report of a finished delete": (False, "DETACHED:", [], "UNLISTED: 2 entries"),
        }
        for case, (stopped, at, listed, message) in cases.items():
            with self.subTest(case=case):
                shutil.rmtree(self.scripts, ignore_errors=True)
                lesson = self.standard(status="applied")
                before, seen, deletes = lesson.read_bytes(), [], []

                def interrupt_once(here, at=at, seen=seen):
                    if here.startswith(at) and not seen:
                        seen.append(here)
                        raise KeyboardInterrupt

                def say(text, stream=None):
                    interrupt_once(text)
                    return real_say(text, stream)

                def edit(plan):
                    interrupt_once("edit")
                    return real_edit(plan)

                def stops(name, stopped=stopped, deletes=deletes):
                    deletes.append(name)
                    if stopped and name == "second.sh":
                        raise KeyboardInterrupt

                with self.delete_that(stops), mock.patch.object(lesson_scripts, "_say", say), \
                        mock.patch.object(lesson_scripts, "apply_list_edit", edit):
                    _code, text, raised = self.main("--detach")
                self.assertEqual(len(seen), 1)
                self.assertIsInstance(raised, KeyboardInterrupt)
                self.assertEqual(deletes, ["first.py", "second.sh"], "no delete starts after an interrupt")
                self.assertEqual(lesson.read_bytes(), before if listed is None else lesson_text(
                    status="applied", scripts=listed, record=self.record))
                self.assertIn(message, text)
                if stopped:
                    self.assertIn("still on disk: second.sh", self.refused(text))
                    self.assertTrue((self.folder / "second.sh").is_file())
                else:
                    self.assertIn("DETACHED: Scripts/LL-001 (2 files)", text)
                    self.assertNotIn("REFUSED:", text)

    def test_a_write_error_and_an_interrupt_lose_neither_the_message_nor_the_list_edit(self):
        """One write error, and one interrupt at each line from there to the `REFUSED:` line."""
        for failing, moments in (("second.sh", ["second.sh"]), ("the folder", [])):
            for number in itertools.count(1):
                shutil.rmtree(self.scripts, ignore_errors=True)
                lesson = self.standard(status="applied")
                with simulated_errors() as sim:

                    def stops(name, sim=sim, failing=failing):
                        if name == failing:
                            raise sim.error(OSError("simulated lock"))

                    rmdir = mock.patch("os.rmdir", lambda path, stops=stops: stops("the folder"))
                    with self.delete_that(stops), rmdir if failing == "the folder" else contextlib.nullcontext():
                        _code, text, raised, at = self.interrupted(number, lambda _out, sim=sim: sim.raised, "--detach")
                if at is None or "REFUSED:" in at[1]:
                    break
                with self.subTest(failing=failing, line=number):
                    self.assertIsInstance(raised, KeyboardInterrupt)
                    self.assertEqual((at[0], self.files()), (moments, moments))
                    self.assertIn(f"still on disk: {', '.join(moments) or 'none'}", self.refused(text))
                    self.assertEqual(lesson.read_bytes(), lesson_text(
                        status="applied", scripts=entries(moments), record=self.record))
            self.assertGreater(number, 5)

    def test_a_file_that_arrives_after_the_listing_is_kept_and_named(self):
        for late in ("late.py", "sub"):
            with self.subTest(late=late):
                shutil.rmtree(self.scripts, ignore_errors=True)
                self.standard(status="rule")
                target = self.folder / late

                class Arrives(io.StringIO):
                    def flush(self, target=target):
                        if target.parent.is_dir() and not target.exists():
                            target.mkdir() if target.suffix == "" else target.write_bytes(b"late\n")

                code, text, _raised = self.main("--detach", out=Arrives())
                self.assertTrue(target.exists(), text)
                self.assertEqual(code, 1, text)
                self.assertIn(late, self.refused(text))

    def test_a_list_edit_that_fails_after_the_delete_says_so(self):
        lesson = self.standard(status="rule")
        before = lesson.read_bytes()
        import lesson_scripts

        with simulated_errors() as sim, mock.patch.object(
            lesson_scripts, "apply_list_edit", side_effect=sim.side_effect(PermissionError("simulated lock"))
        ):
            code, text, _raised = self.main("--detach")
        self.assertEqual(code, 1, text)
        self.assertFalse(self.folder.exists())
        self.assertIn("DETACHED: Scripts/LL-001 (2 files)", text)
        self.assertNotIn("REFUSED:", text)
        (line,) = [line for line in text.splitlines() if line.startswith("LIST NOT EDITED:")]
        for part in ("simulated lock", *entries(TWO_SCRIPTS)):
            self.assertIn(part, line)
        self.assertEqual(lesson.read_bytes(), before)

    def test_read_only_files_are_deleted(self):
        self.standard(status="rule")
        for name in TWO_SCRIPTS:
            os.chmod(self.folder / name, stat.S_IREAD)
        self.assert_detached(self.detach())


class AttachSafetyTests(_InProcess):
    def test_a_name_that_windows_reads_as_another_file_is_refused(self):
        self.lesson()
        good = self.source("a.py", b"ONE", sub="one")
        self.source("a.py", b"TWO", sub="two")
        self.source("n.md", b"notes\n")
        two = os.path.join(self.sources, "two")
        for bad in (f"{two}{os.sep}a.py.", f"{two}{os.sep}a.py ", f"{two}{os.sep}a.py::$DATA",
                    f"{self.sources}{os.sep}n.md::$DATA"):
            with self.subTest(bad=bad):
                before = self.snapshot()
                self.assert_refused(self.attach(good, bad), before)

    def test_refuses_a_landed_lesson(self):
        src = self.source("probe.py")
        for status in LANDED:
            with self.subTest(status=status):
                self.lesson(status=status)
                before = self.snapshot()
                self.assert_refused(self.attach(src), before)

    def test_refuses_a_lesson_that_cannot_be_read(self):
        src = self.source("probe.py")
        for case, data in {
            "no frontmatter": b"# Sample\n",
            "scripts is a scalar": lesson_text().replace(b"status:", b"scripts: x.py\nstatus:"),
            "byte order mark": b"\xef\xbb\xbf" + lesson_text(),
        }.items():
            with self.subTest(case=case):
                self.lesson(data=data)
                before = self.snapshot()
                result = self.attach(src)
                self.assert_refused(result, before)
                self.assertIn("cannot be read", self.lines(result, "REFUSED:")[0])

    def test_refuses_a_folder_that_holds_a_subfolder(self):
        self.standard()
        (self.folder / "__pycache__").mkdir()
        src = self.source("probe.py")
        before = self.snapshot()
        self.assert_refused(self.attach(src), before)

    def test_refuses_two_names_that_differ_only_in_case(self):
        self.lesson()
        one, two = self.source("Same.py", b"1", sub="a"), self.source("same.py", b"2", sub="b")
        before = self.snapshot()
        for extra in ([], ["--dry-run"]):
            with self.subTest(extra=extra):
                result = self.attach(one, two, extra=extra)
                self.assert_refused(result, before)
                self.assertIn("shares its name", self.lines(result, "REFUSED:")[0])

    def test_a_dry_run_keeps_the_source_refusals(self):
        self.lesson()
        src = self.source("notes.md")
        before = self.snapshot()
        self.assert_refused(self.attach(src, extra=["--dry-run"]), before)

    def test_an_existing_file_that_no_lesson_lists_names_a_stopped_attach(self):
        self.standard()
        (self.folder / "stray.py").write_bytes(b"stray\n")
        for name, stopped in (("stray.py", True), ("first.py", False)):
            with self.subTest(name=name):
                src = self.source(name)
                before = self.snapshot()
                result = self.attach(src)
                self.assert_refused(result, before)
                self.assertEqual("stopped" in self.lines(result, "REFUSED:")[0], stopped)

    def test_a_source_that_is_its_own_target_is_kept(self):
        self.standard()
        before = self.snapshot()
        self.assert_refused(self.attach(self.folder / "first.py"), before)

    def test_the_copy_keeps_the_time_and_is_never_read_only(self):
        self.lesson()
        src = self.source("probe.py")
        os.utime(src, ns=(10**18, 10**18))
        os.chmod(src, stat.S_IREAD)
        self.addCleanup(os.chmod, src, stat.S_IREAD | stat.S_IWRITE)
        result = self.attach(src)
        self.assertEqual(result.returncode, 0, self.context(result))
        info = os.stat(self.folder / "probe.py")
        self.assertEqual(info.st_mtime_ns, 10**18)
        self.assertTrue(info.st_mode & stat.S_IWRITE)

    def _undone(self, stops, before):
        with self.copy_that(stops):
            code, text, raised = self.main("--attach", self.sources / "a.py", self.sources / "b.py")
        self.assertEqual(self.snapshot(), before, text)
        self.assertIn("no copy was kept", self.refused(text))
        return code, raised

    def test_a_failed_copy_is_undone(self):
        for folder in ("absent", "empty"):
            with self.subTest(folder=folder), simulated_errors() as sim:
                self.lesson()
                if folder == "empty":
                    self.folder.mkdir(parents=True)
                os.chmod(self.source("a.py", b"aaaaaa"), stat.S_IREAD)
                self.addCleanup(os.chmod, self.sources / "a.py", stat.S_IREAD | stat.S_IWRITE)
                self.source("b.py", b"bbbbbb")

                def stops(name, sim=sim):
                    if name == "b.py":
                        raise sim.error(OSError("simulated full disk"))

                self.assertEqual(self._undone(stops, self.snapshot()), (1, None))
                os.chmod(self.sources / "a.py", stat.S_IREAD | stat.S_IWRITE)

    def test_an_interrupted_copy_is_undone_and_raises_again(self):
        self.lesson()
        self.source("a.py", b"aaaaaa")
        self.source("b.py", b"bbbbbb")

        def stops(name):
            if name == "b.py":
                raise KeyboardInterrupt

        _code, raised = self._undone(stops, self.snapshot())
        self.assertIsInstance(raised, KeyboardInterrupt)

    def _stopped_after_the_second_copy(self, *patches, stop=KeyboardInterrupt):
        """An attach of two files that `stop` ends after the second copy, with `patches` active."""
        self.lesson()
        self.source("a.py", b"aaaaaa")
        self.source("b.py", b"bbbbbb")
        before = self.snapshot()
        real = shutil.copyfileobj
        copies = []

        def pump(reader, writer, *args):
            real(reader, writer, *args)
            copies.append(writer.name)
            if len(copies) == 2:
                raise stop

        with contextlib.ExitStack() as stack:
            stack.enter_context(mock.patch("shutil.copyfileobj", pump))
            for patch in patches:
                stack.enter_context(patch)
            code, text, raised = self.main("--attach", self.sources / "a.py", self.sources / "b.py")
        self.assertEqual(len(copies), 2)
        return before, code, text, raised

    @staticmethod
    def _interrupts(name, calls, after=False):
        """Patch `name` of the script: an interrupt comes at each call number in `calls`."""
        import lesson_scripts

        real, seen = getattr(lesson_scripts, name), []

        def stops(*args):
            seen.append(args)
            if after:
                real(*args)
            if len(seen) in calls:
                raise KeyboardInterrupt
            return None if after else real(*args)

        return mock.patch.object(lesson_scripts, name, stops)

    def test_an_interrupt_during_the_undo_stops_neither_the_undo_nor_the_message(self):
        cases = {
            "when the undo starts": ("_edit_landed", (1,), False),
            "before each delete": ("discard_temp", (1, 3), False),
            "after each delete": ("discard_temp", (1, 3), True),
            "before the message": ("_refuse", (1,), False),
        }
        for case, stops in cases.items():
            with self.subTest(case=case):
                before, _code, text, raised = self._stopped_after_the_second_copy(self._interrupts(*stops))
                self.assertIsInstance(raised, KeyboardInterrupt)
                self.assertIn("no copy was kept", self.refused(text))
                self.assertEqual(self.snapshot(), before)

    def test_an_undo_that_is_stopped_again_and_again_names_what_is_left(self):
        _before, _code, text, raised = self._stopped_after_the_second_copy(
            self._interrupts("discard_temp", range(1, 100)))
        self.assertIsInstance(raised, KeyboardInterrupt)
        line = self.refused(text)
        for path in (self.folder, self.folder / "a.py", self.folder / "b.py"):
            self.assertIn(str(path), line)
            self.assertTrue(path.exists())

    def test_an_interrupt_after_the_list_edit_leaves_no_copy_without_a_message(self):
        """One interrupt at each line from the list edit to the end of the run."""
        self.source("a.py")
        self.source("b.py")
        kept = set()
        for number in itertools.count(1):
            shutil.rmtree(self.scripts, ignore_errors=True)
            lesson = self.lesson()
            before = lesson.read_bytes()
            _code, text, raised, at = self.interrupted(
                number, lambda _out, lesson=lesson, before=before: lesson.read_bytes() != before,
                "--attach", self.sources / "a.py", self.sources / "b.py")
            if at is None:
                break
            with self.subTest(line=number):
                self.assertIsInstance(raised, KeyboardInterrupt)
                kept.add(self.files() is not None)
                if self.files() is None:
                    self.assertIn("no copy was kept", self.refused(text))
                    self.assertEqual(lesson.read_bytes(), before)
                else:
                    for name in ("a.py", "b.py"):
                        self.assertIn(f"-> Scripts/LL-001/{name}", text)
                    self.assertIn("LISTED: 2 entries", text)
                    self.assertNotIn("REFUSED:", text)
        self.assertEqual(kept, {True, False})

    def test_an_interrupt_during_the_undo_of_an_error_is_raised(self):
        with simulated_errors() as sim:
            before, _code, text, raised = self._stopped_after_the_second_copy(
                self._interrupts("_edit_landed", (1,)), stop=sim.error(OSError("simulated full disk")))
        self.assertIsInstance(raised, KeyboardInterrupt)
        self.assertIn("simulated full disk", self.refused(text))
        self.assertEqual(self.snapshot(), before)

    def test_a_write_error_and_an_interrupt_leave_no_copy_without_a_message(self):
        """One write error, and one interrupt at each line from there to the `REFUSED:` line."""
        import lesson_scripts

        self.source("a.py", b"aaaaaa")
        self.source("b.py", b"bbbbbb")
        before = self.lesson().read_bytes()
        real = os.utime
        for failing in ("the time of the second copy", "the list edit"):
            for number in itertools.count(1):
                shutil.rmtree(self.scripts, ignore_errors=True)
                lesson = self.lesson()
                with simulated_errors() as sim:

                    def utime(path, sim=sim, **times):
                        if Path(path).name == "b.py":
                            raise sim.error(OSError("simulated full disk"))
                        real(path, **times)

                    edit = mock.patch.object(lesson_scripts, "apply_list_edit",
                                             side_effect=sim.side_effect(OSError("simulated full disk")))
                    with edit if failing == "the list edit" else mock.patch("os.utime", utime):
                        _code, text, raised, at = self.interrupted(
                            number, lambda _out, sim=sim: sim.raised,
                            "--attach", self.sources / "a.py", self.sources / "b.py")
                if at is None or "REFUSED:" in at[1]:
                    break
                with self.subTest(failing=failing, line=number):
                    self.assertIsInstance(raised, KeyboardInterrupt)
                    self.assertIn("no copy was kept", self.refused(text))
                    self.assertFalse(self.scripts.exists())
                    self.assertEqual(lesson.read_bytes(), before)
            self.assertGreater(number, 5)

    def test_a_file_of_another_process_is_neither_overwritten_nor_deleted(self):
        self.lesson()
        self.source("a.py", b"mine\n")
        self.source("b.py", b"mine\n")
        real = os.mkdir

        def mkdir(path, *args, **kwargs):
            real(path, *args, **kwargs)
            if Path(path) == self.folder:
                (self.folder / "b.py").write_bytes(b"theirs\n")

        with mock.patch("os.mkdir", mkdir):
            code, text, _raised = self.main("--attach", self.sources / "a.py", self.sources / "b.py")
        self.assertEqual({p.name: p.read_bytes() for p in self.folder.iterdir()}, {"b.py": b"theirs\n"}, text)
        self.assertEqual(code, 1, text)
        self.refused(text)

    def test_a_list_edit_that_fails_or_is_interrupted_undoes_the_copy(self):
        import lesson_scripts

        self.lesson()
        src = self.source("a.py")
        before = self.snapshot()
        real = lesson_scripts.apply_list_edit
        with self.subTest(stop="error"), simulated_errors() as sim, mock.patch.object(
            lesson_scripts, "apply_list_edit", side_effect=sim.side_effect(PermissionError("simulated lock"))
        ):
            code, text, _raised = self.main("--attach", src)
            self.assertEqual(code, 1, text)
            self.refused(text)
            self.assertEqual(self.snapshot(), before)

        def lands_then_stops(plan):
            real(plan)
            raise KeyboardInterrupt

        with self.subTest(stop="interrupt after the write"), mock.patch.object(
            lesson_scripts, "apply_list_edit", lands_then_stops
        ):
            _code, text, raised = self.main("--attach", src)
            self.assertIsInstance(raised, KeyboardInterrupt)
            self.refused(text)
            self.assertEqual(self.snapshot(), before)

    def test_a_lesson_that_changes_during_the_copy_is_not_overwritten(self):
        lesson = self.lesson()
        self.source("a.py", b"aaaaaa")
        changed = lesson_text(status="rule")
        with self.copy_that(lambda _name: lesson.write_bytes(changed)):
            code, text, _raised = self.main("--attach", self.sources / "a.py")
        self.assertEqual(code, 1, text)
        self.assertEqual(lesson.read_bytes(), changed)
        self.assertFalse(self.scripts.exists(), text)


class ClosedPipeTests(_Tree):
    """The reader of stdout goes away. The exit code still reports the state of the disk."""

    def test_a_finished_attach_exits_0(self):
        lesson = self.lesson()
        src = self.source("probe.py")
        read, write = os.pipe()
        os.close(read)
        try:
            result = subprocess.run(
                [sys.executable, "-B", str(SCRIPT), "--config", str(self.config),
                 "--lesson", "LL-001", "--attach", str(src)],
                stdout=write, stderr=subprocess.PIPE, text=True, timeout=60, check=False,
            )
        finally:
            os.close(write)
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertTrue((self.folder / "probe.py").is_file())
        self.assertEqual(lesson.read_bytes(), lesson_text(scripts=entries(["probe.py"]), record=record_lines(src)))

    def test_a_finished_detach_exits_0(self):
        """The child holds both ends of the pipe, and closes the reader once the folder is gone."""
        lesson = self.standard(status="rule")
        child = (
            "import os, runpy, sys\n"
            "read, write = os.pipe()\n"
            "os.dup2(write, 1)\n"
            "os.close(write)\n"
            "real = os.rmdir\n"
            "def rmdir(*args, **kwargs):\n"
            "    real(*args, **kwargs)\n"
            "    os.close(read)\n"
            "os.rmdir = rmdir\n"
            "sys.argv = sys.argv[1:]\n"
            "runpy.run_path(sys.argv[0], run_name='__main__')\n"
        )
        result = subprocess.run(
            [sys.executable, "-B", "-c", child, str(SCRIPT), "--config", str(self.config),
             "--lesson", "LL-001", "--detach"],
            capture_output=True, text=True, timeout=60, check=False,
        )
        self.assertFalse(self.folder.exists(), self.context(result))
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertEqual(lesson.read_bytes(), lesson_text(status="rule", record=self.record))

    def test_a_detach_that_cannot_name_its_files_deletes_nothing(self):
        self.standard(status="rule")
        before = self.snapshot()
        read, write = os.pipe()
        os.close(read)
        try:
            result = subprocess.run(
                [sys.executable, "-B", str(SCRIPT), "--config", str(self.config), "--lesson", "LL-001", "--detach"],
                stdout=write, stderr=subprocess.PIPE, text=True, timeout=60, check=False,
            )
        finally:
            os.close(write)
        self.assertEqual(result.returncode, 1)
        self.assertTrue(result.stderr.startswith("REFUSED: "), result.stderr)
        self.assertEqual(self.snapshot(), before)


class ListEditTests(_InProcess):
    """The edit of the `scripts:` list, compared byte for byte."""

    NEW = "Scripts/LL-001/new.py"
    COMMENT = "# scripts:          # written by the attach writer"

    # start lines, lines after the attach, lines after the detach that follows
    CASES: ClassVar[dict] = {
        "no key": (["status: open"], ["status: open", "scripts:", f"  - {NEW}"], ["status: open"]),
        "template comment": (
            ["status: open", COMMENT, "# rule-as:"],
            ["status: open", COMMENT, "scripts:", f"  - {NEW}", "# rule-as:"],
            ["status: open", COMMENT, "# rule-as:"],
        ),
        "template comment inside another list": (
            ["status: open", "domain:", "  - a", COMMENT, "  - b"],
            ["status: open", "domain:", "  - a", COMMENT, "  - b", "scripts:", f"  - {NEW}"],
            ["status: open", "domain:", "  - a", COMMENT, "  - b"],
        ),
        "block list": (
            ["scripts:  # kept", "- Scripts/LL-009/a.py", "# between", '- "Scripts/LL-009/b #1.py"  # note', "# last",
             "status: open"],
            ["scripts:  # kept", "- Scripts/LL-009/a.py", "# between", '- "Scripts/LL-009/b #1.py"  # note',
             f"- {NEW}", "# last", "status: open"],
            ["scripts:  # kept", "- Scripts/LL-009/a.py", "# between", '- "Scripts/LL-009/b #1.py"  # note', "# last",
             "status: open"],
        ),
        "entry listed twice": (
            ["status: open", "scripts:", f"    - {NEW}", "    # between", f"    - '{NEW}'"],
            ["status: open", "scripts:", f"    - {NEW}", "    # between", f"    - '{NEW}'"],
            ["status: open", "# between"],  # column 0: an indented one could join a block scalar above
        ),
        "inline list": (
            ["scripts: ['Scripts/LL-009/a.py', Scripts/LL-009/b.py]  # note", "status: open"],
            ["scripts:  # note", "  - 'Scripts/LL-009/a.py'", "  - Scripts/LL-009/b.py", f"  - {NEW}", "status: open"],
            ["scripts:  # note", "  - 'Scripts/LL-009/a.py'", "  - Scripts/LL-009/b.py", "status: open"],
        ),
        "inline list over two lines": (
            ["scripts: [Scripts/LL-009/a.py,  # one", "  Scripts/LL-009/b.py]", "status: open"],
            ["scripts:  # one", "  - Scripts/LL-009/a.py", "  - Scripts/LL-009/b.py", f"  - {NEW}", "status: open"],
            ["scripts:  # one", "  - Scripts/LL-009/a.py", "  - Scripts/LL-009/b.py", "status: open"],
        ),
        "empty inline list": (["scripts: []", "status: open"],
                              ["scripts:", f"  - {NEW}", "status: open"], ["status: open"]),
        "empty value": (["scripts:", COMMENT, "status: open"],
                        ["scripts:", f"  - {NEW}", COMMENT, "status: open"], [COMMENT, "status: open"]),
        "null": (["scripts: null", "status: open"], ["scripts:", f"  - {NEW}", "status: open"], ["status: open"]),
    }

    def data(self, lines, newline, tail):
        return (newline.join(["---", "id: LL-001", *lines, "---"]) + tail.replace("\n", newline)).encode()

    def test_each_start_state_gives_the_expected_bytes(self):
        src = self.source("new.py")
        record = record_lines(src)  # in front of the closing fence, and there to stay
        for case, (start, attached, detached) in self.CASES.items():
            for newline in ("\n", "\r\n"):
                for tail in ("\n\n# Body\n\nscripts:\n  - body\n", "\n# No line end", ""):
                    with self.subTest(case=case, newline=newline, tail=tail):
                        shutil.rmtree(self.scripts, ignore_errors=True)
                        lesson = self.lesson(data=self.data(start, newline, tail))
                        code, text, _raised = self.main("--attach", src)
                        self.assertEqual(code, 0, text)
                        self.assertEqual(lesson.read_bytes(), self.data([*attached, *record], newline, tail))
                        code, text, _raised = self.main("--detach", "--discard")
                        self.assertEqual(code, 0, text)
                        self.assertEqual(lesson.read_bytes(), self.data([*detached, *record], newline, tail))

    def test_a_new_line_takes_the_line_ending_of_its_neighbour(self):
        lesson = self.lesson(data=b"---\nid: LL-001\nstatus: open\r\n---\n")
        src = self.source("new.py")
        result = self.attach(src)
        self.assertEqual(result.returncode, 0, self.context(result))
        record = "".join(f"{line}\r\n" for line in record_lines(src)).encode()
        self.assertEqual(
            lesson.read_bytes(),
            b"---\nid: LL-001\nstatus: open\r\nscripts:\r\n  - Scripts/LL-001/new.py\r\n" + record + b"---\n",
        )

    def test_a_name_that_needs_quotes_reads_back(self):
        lesson = self.lesson()
        src = self.source("run #1.py")
        result = self.attach(src)
        self.assertEqual(result.returncode, 0, self.context(result))
        self.assertIn(b'  - "Scripts/LL-001/run #1.py"\n', lesson.read_bytes())
        check = self.run_script("--check")
        self.assertEqual(check.returncode, 0, self.context(check))
        self.assert_detached(self.detach("--discard"), ("run #1.py",))
        key, item = record_lines(src)
        self.assertEqual(lesson.read_bytes(), lesson_text(record=[key, item.replace("- ", '- "') + '"']))


class CaptureRecordTests(_InProcess):
    """The `captured-scripts:` record: --attach writes it, and --detach leaves it."""

    def test_the_record_outlives_a_detach(self):
        for status, extra in (("applied", ()), ("open", ("--discard",))):
            with self.subTest(status=status):
                lesson = self.lesson()
                src = self.source("probe.py")
                result = self.attach(src)
                self.assertEqual(result.returncode, 0, self.context(result))
                lesson.write_bytes(lesson.read_bytes().replace(b"status: open", f"status: {status}".encode()))
                self.assert_detached(self.detach(*extra), ("probe.py",))
                self.assertEqual(lesson.read_bytes(), lesson_text(status=status, record=record_lines(src)))

    def test_a_second_attach_adds_only_what_the_record_lacks(self):
        lesson = self.lesson()
        src = self.source("probe.py")
        first = record_lines(src)
        for data, added in ((None, []), (b"print('edited')\n", ["edited"])):
            with self.subTest(data=data):
                self.assertEqual(self.main("--attach", src)[0], 0)
                self.assertEqual(self.main("--detach", "--discard")[0], 0)
                if data is not None:
                    src.write_bytes(data)
                self.assertEqual(self.main("--attach", src)[0], 0)
                record = [*first, *(record_lines(src)[1:] if added else [])]
                # The record stands above the list now, because the list went and came back.
                listed = ["scripts:", "  - Scripts/LL-001/probe.py"]
                self.assertEqual(lesson.read_bytes(), lesson_text(record=[*record, *listed]))
                self.assertEqual(self.main("--detach", "--discard")[0], 0)

    def test_a_malformed_record_refuses_the_attach(self):
        src = self.source("probe.py")
        key, item = record_lines(src)
        cases = {
            "a value behind the key": [f"{key} []"],
            "two keys": [key, item, key, item],
            "a short digest": [key, item.replace("- ", "- 0")],
            "no name": [key, item.removesuffix(" probe.py")],
            "single quotes": [key, item.replace("- ", "- '") + "'"],
            "a comment behind the entry": [key, f"{item} # note"],
            "a pair": [key, f"{item}: x"],
            "two indentations": [key, item, f"  {item}"],
            "a list in a list": [key, item.replace("- ", "- - ")],
        }
        for case, record in cases.items():
            with self.subTest(case=case):
                lesson = self.lesson(data=lesson_text(record=record))
                before = self.snapshot()
                for extra in ([], ["--dry-run"]):
                    code, text, _raised = self.main("--attach", src, *extra)
                    self.assertEqual(code, 1, text)
                    self.assertIn("captured-scripts: record holds the line", self.refused(text))
                    self.assertEqual(self.snapshot(), before)
                self.assertTrue(lesson.is_file())

    def test_a_malformed_record_does_not_stop_a_detach(self):
        self.fill()
        lesson = self.lesson(data=lesson_text(status="rule", scripts=entries(TWO_SCRIPTS), record=["captured-scripts: x"]))
        self.assert_detached(self.detach())
        self.assertEqual(lesson.read_bytes(), lesson_text(status="rule", record=["captured-scripts: x"]))

    def test_a_source_that_changes_before_its_copy_is_refused(self):
        """The record would name other bytes than the stored file holds."""
        self.lesson()
        src = self.source("a.py", b"one\n")
        before = self.snapshot()
        with self.copy_that(lambda _name: src.write_bytes(b"two\n")):
            code, text, _raised = self.main("--attach", src)
        self.assertEqual(code, 1, text)
        self.assertIn("changed while it was copied", self.refused(text))
        self.assertEqual(self.snapshot(), before | {"sources/a.py": b"two\n"})

    def test_the_body_holds_no_record_and_a_damaged_fence_is_named(self):
        import capture_record

        record = "\n".join(record_lines(self.source("probe.py")))
        for text in (f"---\nid: LL-001\n---\n{record}\n---\n", "# Title\n", ""):
            with self.subTest(text=text):
                self.assertEqual(capture_record.read(text), ([], []))
        for text in (f"# Title\n---\n{record}\n---\n", f"---\n{record}\n", f"---\n{record}\n--- \n",
                     f"\n---\n{record}\n---\n", f"---\n{record}\n---\n".replace("\n", "\r")):
            with self.subTest(text=text):
                self.assertEqual(capture_record.read(text), ([], record.split("\n")))

    def test_a_damaged_key_line_or_a_lost_entry_is_named(self):
        import capture_record

        key, entry = record_lines(self.source("probe.py"))
        for form in (" captured-scripts:", "captured-scripts :", '"captured-scripts":', "'captured-scripts': "):
            for eol in ("\n", "\r\n"):
                with self.subTest(form=form, eol=eol):
                    text = eol.join(["---", "id: LL-001", form, entry, "---", ""])
                    self.assertEqual(capture_record.read(text), ([], [form, entry]))
        with self.subTest("no key line"):
            self.assertEqual(capture_record.read(f"---\ntags:\n{entry}\n---\n"), ([], [entry]))
        with self.subTest("another key and a comment"):
            text = f"---\nid: LL-001\nabout: captured-scripts:\n# {key}\n#{entry}\n---\n"
            self.assertEqual(capture_record.read(text), ([], []))
        with self.subTest("text that names the key"):
            text = "---\nid: LL-001\nnotes: |\n  captured-scripts: the record of a lesson\n  - 0123456789abcdef probe.py\n---\n"
            self.assertEqual(capture_record.read(text), ([], []))

    def test_a_text_block_that_quotes_the_record_holds_no_record(self):
        import capture_record

        key, entry = record_lines(self.source("probe.py"))
        quoted = [f"  {key}", f"  {entry}"]
        for header in ("notes: |", "notes: >-", "notes: |2+  # why", '"notes": |', "notes : |", "notes: !!str |", "meta:\n notes: |"):
            for case, block in (("at the end", ["  The record:", *quoted]), ("alone", quoted), ("two entries", [*quoted, f"  {entry}"]),
                                ("text behind it", [*quoted, "", "  is the record."]), ("the key only", [f"  {key}"]),
                                ("a list behind it", [*quoted, "  - one point"]), ("a comment inside", [f"  {key}", "  # why", f"  {entry}"]),
                                ("an entry in a sentence", [entry, "  is one entry."])):
                for eol in ("\n", "\r\n"):
                    with self.subTest(header=header, case=case, eol=eol):
                        text = eol.join(["---", "id: LL-001", header, *block, "status: captured", "---", ""])
                        self.assertEqual(capture_record.read(text), ([], []))
                        good = text.replace("status: captured", eol.join([key, entry]))
                        records, malformed = capture_record.read(good)
                        self.assertEqual(([" ".join(record) for record in records], malformed), ([entry.strip().removeprefix("- ")], []))

    def test_a_damaged_record_behind_a_text_block_is_named(self):
        import capture_record

        key, entry = record_lines(self.source("probe.py"))
        for case, lines, named in (("key line lost", ["  Some text.", entry], [entry]),
                                   ("key line lost, no text", [entry, entry, ""], [entry, entry]),
                                   ("key line indented", ["  Some text.", f"  {key}", entry], [f"  {key}", entry]),
                                   ("key line indented by one", ["  Some text.", f" {key}", entry], [f" {key}", entry]),
                                   ("quoted key", ["  Some text.", '"captured-scripts":', entry], ['"captured-scripts":', entry]),
                                   ("a comment below", ["  Some text.", entry, "  # note"], [entry]),
                                   ("key line indented, a comment below", [f"  {key}", entry, "  # note"], [f"  {key}", entry]),
                                   ("a short digest below", ["  Some text.", entry, f"{entry[:4]}{entry[5:]}"], [entry]),
                                   ("an indented key over a short digest", [f"  {key}", "    - 0123456789abcde a.py"], [f"  {key}"]),
                                   ("an inline list", [f"  {key} [{entry.strip()[2:]}]"], [f"  {key} [{entry.strip()[2:]}]"]),
                                   ("a list over three lines", [f"  {key} [", f"  {entry.strip()[2:]}", "  ]"],
                                    [f"  {key} [", f"  {entry.strip()[2:]}"]),
                                   ("an example and a lost key line", [f"  {key}", f"  {entry}", "  Text.", entry], [entry])):
            with self.subTest(case):
                text = "\n".join(["---", "id: LL-001", "notes: |", *lines, "---", ""])
                self.assertEqual(capture_record.read(text), ([], named))

    def test_a_script_attaches_to_a_lesson_that_quotes_the_record(self):
        key, entry = record_lines(self.source("probe.py"))
        block = f"notes: |\n  {key}\n  {entry}\nstatus:".encode()
        lesson = self.lesson(data=lesson_text().replace(b"status:", block, 1))
        code, text, _raised = self.main("--attach", self.source("a.py"))
        self.assertEqual(code, 0, text)
        self.assertIn(block, lesson.read_bytes())

    def test_a_damaged_record_in_another_yaml_form_is_named(self):
        import capture_record

        item = record_lines(self.source("probe.py"))[1].strip().removeprefix("- ")
        for lines in ([f'"captured-scripts": [{item}]'], [f'captured-scripts : ["{item}"]'], [f"  captured-scripts: ['{item}']"],
                      [f"captured-script: [{item}]"], ["'captured-scripts': [", f"  {item}"],
                      ["captured-script:", f"  - '{item}'"], ["captured-script:", f'  -   "{item}"  # note'],
                      ["captured-scripts :  # note", f"  - {item}"], ['"captured-scripts": |', f"  {item}"]):
            with self.subTest(lines=lines):
                named = [line for line in lines if line != "captured-script:"]
                self.assertEqual(capture_record.read("\n".join(["---", "id: LL-001", *lines, "---", ""])), ([], named))


class ConfigTests(_Tree):
    def test_a_yaml_mistake_in_the_config_is_a_refusal(self):
        self.standard(status="rule")
        self.config.write_bytes(self.config.read_bytes() + b"lessons: [\n")
        before = self.snapshot()
        for args in (["--check"], ["--lesson", "LL-001", "--detach"]):
            with self.subTest(args=args):
                result = self.run_script(*args)
                self.assert_refused(result, before)
                self.assertNotIn("Traceback", result.stderr)


if __name__ == "__main__":
    unittest.main()
