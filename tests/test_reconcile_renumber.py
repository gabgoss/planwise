"""Tests for the anchored-write helper and the `--renumber` mode.

Four groups:
  - `TestAnchoredWriteHelper`: `reconcile_common.apply_anchored_edits` refuses a
    bad anchor, a failed pre-state, a failed invariant and an existing rename
    target. Each refusal leaves every byte unchanged and no `.tmp-` file.
  - `TestRenumberLesson`: `reconcile_lessons.py --renumber`.
  - `TestRenumberMovesScripts`: the scripts folder and the `scripts:` entries of
    the renumbered lesson.
  - `TestRenumberBacklog`: `reconcile_backlog.py --renumber`.

The lesson files, item files and indexes are built the way the producers
build them. The files follow the template frontmatter shape, and each index
comes from the real generator (`generate_lessons_index.py`,
`generate_backlog_index.py`), not from a hand-typed table.
"""

import contextlib
import io
import itertools
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import capture_record
import config_loader
import lesson_scripts
import reconcile_backlog
import reconcile_common
import reconcile_lessons
from reconcile_common import (
    AnchoredEdit,
    AnchoredWriteError,
    Rename,
    apply_anchored_edits,
    prose_mentions,
    regenerate_index,
    rename_retrying,
    write_text_preserving_newlines,
)
from simulated_error import simulated_errors
from test_lesson_scripts import unreadable_lessons
from test_lesson_scripts_check import FOLDER_SPELLINGS, OTHER_FOLDERS

CONFIG_YAML = """project:
  name: "RenumberFixtureProject"
  backlog_dir: "Backlog"
  lessons_dir: "LessonsLearned"
  index_files:
    backlog: "00-Index-Backlog.md"
    lessons: "00-Index-LessonsLearned.md"
"""


def _snapshot(root: Path) -> dict:
    """Every file under `root` as {relative path: bytes}."""
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


class _TmpBase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="reconcile_renumber_test_"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def link_file(self, link: Path, target: Path):
        try:
            os.symlink(target, link)
        except (OSError, NotImplementedError):
            self.skipTest("the platform refuses to make a symbolic link")

    def no_temp_files(self, root: Path):
        leftovers = [p.name for p in root.rglob("*") if ".tmp-" in p.name]
        self.assertEqual(leftovers, [], "a refused or rolled-back write left a temp file")


class TestAnchoredWriteHelper(_TmpBase):
    def write(self, name: str, text: str, newline: str = "\n") -> Path:
        path = self.tmp / name
        path.write_bytes(text.replace("\n", newline).encode("utf-8"))
        return path

    def assert_refused(self, edits, renames=(), invariant=None, message=None):
        before = _snapshot(self.tmp)
        with self.assertRaises(AnchoredWriteError) as ctx:
            apply_anchored_edits(edits, renames, invariant)
        if message:
            self.assertIn(message, str(ctx.exception))
        self.assertEqual(_snapshot(self.tmp), before, "a refusal changed a byte")
        self.no_temp_files(self.tmp)

    def test_single_match_applies_once(self):
        path = self.write("a.md", "alpha\nbeta\n")
        report = apply_anchored_edits([AnchoredEdit(path, "beta", "gamma")])
        self.assertEqual(path.read_text(encoding="utf-8"), "alpha\ngamma\n")
        self.assertEqual(len(report), 1)

    def test_zero_and_multiple_matches_are_refused(self):
        path = self.write("a.md", "dup\nx\ndup\n")
        cases = {
            "zero": (AnchoredEdit(path, "absent", "y"), "matches 0 times"),
            "two": (AnchoredEdit(path, "dup", "y"), "matches 2 times"),
            "empty anchor": (AnchoredEdit(path, "", "y"), "empty anchor"),
        }
        for key, (edit, message) in cases.items():
            with self.subTest(case=key):
                self.assert_refused([edit], message=message)

    def test_pinned_anchor_allows_a_repeated_line_and_refuses_a_wrong_offset(self):
        path = self.write("a.md", "dup\nx\ndup\n")
        self.assert_refused([AnchoredEdit(path, "dup", "y", at=1)], message="not at offset 1")
        apply_anchored_edits([AnchoredEdit(path, "dup\n", "", at=6)])
        self.assertEqual(path.read_text(encoding="utf-8"), "dup\nx\n")

    def test_pre_state_and_invariant_failures_are_refused(self):
        path = self.write("a.md", "one\ntwo\n")
        self.assert_refused(
            [AnchoredEdit(path, "two", "2", expect_pre=lambda text: text.startswith("zero"))],
            message="pre-state check failed",
        )
        self.assert_refused(
            [AnchoredEdit(path, "two", "2")],
            invariant=lambda planned: "two must survive" if "two" not in planned[path] else None,
            message="two must survive",
        )

    def test_overlapping_edits_are_refused(self):
        path = self.write("a.md", "abcdef\n")
        self.assert_refused(
            [AnchoredEdit(path, "abcd", "x", at=0), AnchoredEdit(path, "cdef", "y", at=2)],
            message="overlap",
        )

    def test_existing_rename_target_is_refused_after_planning_every_edit(self):
        src = self.write("a.md", "one\n")
        dst = self.write("b.md", "taken\n")
        self.assert_refused([AnchoredEdit(src, "one", "1")], [Rename(src, dst)], message="already exists")

    def test_missing_rename_source_and_shared_target_are_refused(self):
        src = self.write("a.md", "one\n")
        other = self.write("c.md", "two\n")
        free = self.tmp / "free.md"
        self.assert_refused([], [Rename(self.tmp / "gone.md", free)], message="does not exist")
        self.assert_refused([], [Rename(src, free), Rename(other, free)], message="share this target")

    def test_write_failure_rolls_back_files_and_renames(self):
        first = self.write("a.md", "one\n")
        second = self.write("b.md", "two\n")
        moved = self.write("c.md", "three\n")
        renamed = self.tmp / "c-new.md"
        before = _snapshot(self.tmp)
        real = reconcile_common.write_text_preserving_newlines
        calls = []
        sim = self.enterContext(simulated_errors())

        def flaky(path, content):
            calls.append(path)
            if len(calls) == 2:
                raise sim.error(OSError("injected write failure"))
            real(path, content)

        with patch.object(reconcile_common, "write_text_preserving_newlines", flaky), self.assertRaises(OSError):
            apply_anchored_edits(
                [AnchoredEdit(first, "one", "1"), AnchoredEdit(second, "two", "2")],
                [Rename(moved, renamed)],
            )
        self.assertEqual(_snapshot(self.tmp), before)
        self.assertFalse(renamed.exists())
        self.no_temp_files(self.tmp)

    def test_rename_failure_rolls_back_the_written_files(self):
        path = self.write("a.md", "one\n")
        src = self.write("b.md", "two\n")
        before = _snapshot(self.tmp)
        sim = self.enterContext(simulated_errors())
        rename_fails = patch.object(
            reconcile_common.os, "rename", side_effect=sim.side_effect(OSError("injected rename failure"))
        )
        with rename_fails, self.assertRaises(OSError):
            apply_anchored_edits([AnchoredEdit(path, "one", "1")], [Rename(src, self.tmp / "x.md")])
        self.assertEqual(_snapshot(self.tmp), before)

    # -- one file behind two paths, and links
    def test_two_paths_of_one_file_are_refused(self):
        path = self.write("a.md", "one\ntwo\n")
        (self.tmp / "sub").mkdir()
        again = self.tmp / "sub" / ".." / "a.md"
        self.assert_refused([AnchoredEdit(path, "one", "1"), AnchoredEdit(again, "two", "2")], message="are the same file")

    def test_a_link_and_its_file_are_refused(self):
        path = self.write("a.md", "one\ntwo\n")
        link = self.tmp / "link.md"
        self.link_file(link, path)
        self.assert_refused([AnchoredEdit(link, "one", "1"), AnchoredEdit(path, "two", "2")], message="are the same file")
        self.assertTrue(link.is_symlink())

    def test_a_link_stays_a_link_after_a_write(self):
        (self.tmp / "real").mkdir()
        path = self.write("real/a.md", "one\n")
        link = self.tmp / "link.md"
        self.link_file(link, Path("real") / "a.md")
        seen = []
        report = apply_anchored_edits([AnchoredEdit(link, "one", "1")], invariant=lambda planned: seen.extend(planned))
        self.assertEqual((seen, report), ([link], [f"{link}: edited"]), "the caller sees its own path")
        self.assertTrue(link.is_symlink())
        self.assertEqual(path.read_bytes(), b"1\n")
        self.no_temp_files(self.tmp)

    def test_a_link_stays_a_link_after_an_undo(self):
        (self.tmp / "real").mkdir()
        path = self.write("real/a.md", "one\n")
        link = self.tmp / "link.md"
        self.link_file(link, path)
        other = self.write("b.md", "two\n")
        for number in (1, 2):
            with self.subTest(step=number):
                with self.stopping({number: lambda: None}), self.assertRaises(KeyboardInterrupt) as raised:
                    apply_anchored_edits([AnchoredEdit(link, "one", "1")], [Rename(other, self.tmp / "c.md")])
                self.assertEqual(reconcile_common.not_undone(raised.exception), [])
                self.assertTrue(link.is_symlink())
                self.assertEqual((path.read_bytes(), other.read_bytes()), (b"one\n", b"two\n"))

    # -- the undo
    def transaction(self):
        """Two edits and two renames, one of them of a folder, and the call that runs them."""
        first, second = self.write("a.md", "one\n", newline="\r\n"), self.write("b.md", "two\n")
        folder = self.tmp / "folder"
        folder.mkdir()
        (folder / "script.py").write_bytes(b"script\n")
        renames = [Rename(folder, self.tmp / "moved"), Rename(first, self.tmp / "a-new.md")]
        edits = [AnchoredEdit(first, "one", "1"), AnchoredEdit(second, "two", "2")]
        return lambda: apply_anchored_edits(edits, renames)

    @contextlib.contextmanager
    def stopping(self, stops: dict, error=KeyboardInterrupt):
        """Patch the writes and renames of the helper. Call number `n` runs, then `stops[n]()`
        runs, and then `error` is raised."""
        calls = []

        def after(real):
            def step(*args):
                real(*args)
                calls.append(args)
                if len(calls) in stops:
                    stops[len(calls)]()
                    raise error
            return step

        with patch.object(reconcile_common, "write_text_preserving_newlines", after(write_text_preserving_newlines)), \
                patch.object(reconcile_common, "rename_retrying", after(rename_retrying)):
            yield calls

    def test_an_interrupt_right_after_any_step_is_undone(self):
        run = self.transaction()
        before = _snapshot(self.tmp)
        for number in (1, 2, 3, 4):
            with self.subTest(step=number):
                with self.stopping({number: lambda: None}) as calls, self.assertRaises(KeyboardInterrupt):
                    run()
                self.assertGreaterEqual(len(calls), number)
                self.assertEqual(_snapshot(self.tmp), before)
                self.no_temp_files(self.tmp)

    def test_an_interrupt_during_the_undo_does_not_stop_the_undo(self):
        run = self.transaction()
        before = _snapshot(self.tmp)
        # Calls 1 to 4 are the steps. Each call after them is a step of the undo.
        stops = dict.fromkeys((4, 5, 6, 7), lambda: None)
        with self.stopping(stops) as calls, self.assertRaises(KeyboardInterrupt) as raised:
            run()
        self.assertGreaterEqual(len(calls), 7)
        self.assertEqual(_snapshot(self.tmp), before)
        self.assertEqual(reconcile_common.not_undone(raised.exception), [])

    def test_the_undo_keeps_what_came_from_somewhere_else(self):
        run = self.transaction()
        theirs = {"b.md": b"theirs\n", "a.md": b"new\n"}

        def arrive():
            for name, data in theirs.items():
                (self.tmp / name).write_bytes(data)

        with self.stopping({4: arrive}), self.assertRaises(KeyboardInterrupt) as raised:
            run()
        after = _snapshot(self.tmp)
        self.assertEqual({name: after[name] for name in theirs}, theirs)
        self.assertEqual(after["a-new.md"], b"1\r\n", "the moved file is kept too")
        self.assertEqual(after["folder/script.py"], b"script\n")
        left = "\n".join(reconcile_common.not_undone(raised.exception))
        for name in ("a-new.md did not go back to", "a.md does not hold", "b.md does not hold"):
            self.assertIn(name, left)
        self.assertNotIn("folder", left)

    def test_an_error_is_raised_as_itself_and_names_no_path_when_all_is_back(self):
        run = self.transaction()
        before = _snapshot(self.tmp)
        sim = self.enterContext(simulated_errors())
        error = sim.error(OSError("injected"))
        with self.stopping({3: lambda: None}, error), self.assertRaises(OSError) as raised:
            run()
        self.assertIs(raised.exception, error)
        self.assertEqual(reconcile_common.not_undone(error), [])
        self.assertEqual(_snapshot(self.tmp), before)

    @contextlib.contextmanager
    def interrupt_at(self, number: int, armed):
        """One interrupt at the traced line `number` of the helper, counted from the moment
        `armed()` is true. Yield a list that takes the line."""
        seen, at = [], []

        def trace(frame, event, _arg):
            if Path(frame.f_code.co_filename).name != "reconcile_common.py":
                return None
            if event == "line" and not at and armed():
                seen.append(frame.f_lineno)
                if len(seen) == number:
                    at.append(frame.f_lineno)
                    raise KeyboardInterrupt
            return trace

        before = sys.gettrace()
        sys.settrace(trace)
        try:
            yield at
        finally:
            sys.settrace(before)

    def test_a_write_error_and_an_interrupt_at_any_line_after_it_are_undone(self):
        run = self.transaction()
        before = _snapshot(self.tmp)
        for name in ("replace_retrying", "rename_retrying"):
            real = getattr(reconcile_common, name)
            for number in itertools.count(1):
                with simulated_errors() as sim:

                    def fails_once(src, dst, real=real, sim=sim, calls=[]):  # noqa: B006 - one list for each run
                        calls.append(src)
                        if len(calls) == 2:
                            raise sim.error(OSError("injected"))
                        real(src, dst)

                    with patch.object(reconcile_common, name, fails_once), \
                            self.assertRaises((OSError, KeyboardInterrupt)) as raised, \
                            self.interrupt_at(number, lambda sim=sim: sim.raised) as at:
                        run()
                if not at:
                    break
                with self.subTest(error=name, line=at[0], number=number):
                    self.assertIsInstance(raised.exception, KeyboardInterrupt)
                    self.assertEqual(_snapshot(self.tmp), before)
                    self.assertEqual(reconcile_common.not_undone(raised.exception), [])
            self.assertGreater(number, 20)

    def test_an_interrupt_at_any_line_of_a_write_leaves_no_temp_file(self):
        path = self.write("a.md", "one\n")
        for fails in (False, True):
            texts = set()
            for number in itertools.count(1):
                path.write_bytes(b"one\n")
                with simulated_errors(expect=None if fails else 0) as sim, contextlib.ExitStack() as stack:
                    if fails:
                        stack.enter_context(patch.object(
                            reconcile_common, "replace_retrying", side_effect=sim.side_effect(OSError("injected"))))
                    stack.enter_context(contextlib.suppress(OSError, KeyboardInterrupt))
                    at = stack.enter_context(self.interrupt_at(number, lambda sim=sim, fails=fails: sim.raised or not fails))
                    write_text_preserving_newlines(path, "two\n")
                if not at:
                    break
                with self.subTest(fails=fails, line=at[0]):
                    self.no_temp_files(self.tmp)
                    texts.add(path.read_bytes())
            self.assertEqual(texts, {b"one\n"} if fails else {b"one\n", b"two\n"})

    def test_crlf_lines_the_edit_never_touches_round_trip(self):
        path = self.write("a.md", "keep one\nchange me\nkeep two\n", newline="\r\n")
        apply_anchored_edits([AnchoredEdit(path, "change me", "changed")])
        data = path.read_bytes()
        self.assertEqual(data, b"keep one\r\nchanged\r\nkeep two\r\n")

    def test_prose_mentions_match_the_whole_token(self):
        (self.tmp / "sub").mkdir()
        (self.tmp / "sub" / "p.md").write_text("see BB-12 here\nBB-123 is other\nXBB-12 no\nBB-12-01 yes\n", encoding="utf-8")
        rows = prose_mentions(self.tmp, "BB-12")
        self.assertEqual(rows, ["sub/p.md:1", "sub/p.md:4"])


class _RenumberBase(_TmpBase):
    """A planwise tree with a config, lesson files and item files."""

    def setUp(self):
        super().setUp()
        self.planwise = self.tmp / "planwise"
        self.lessons = self.planwise / "LessonsLearned"
        self.backlog = self.planwise / "Backlog"
        for folder in (self.lessons / "Archive", self.backlog / "Archive"):
            folder.mkdir(parents=True)
        self.config_path = self.planwise / "config.yaml"
        self.config_path.write_text(CONFIG_YAML, encoding="utf-8")
        saved_argv = sys.argv
        self.addCleanup(lambda: setattr(sys, "argv", saved_argv))
        sys.argv = ["test_reconcile_renumber", "--config", str(self.config_path)]
        self.config = config_loader.load_config()

    def lesson(self, number: int, name: str = "Fixture", promoted_to: str | None = None, newline: str = "\n") -> Path:
        owner = f"promoted-to: {promoted_to}\n" if promoted_to else ""
        text = (
            f"---\nid: LL-{number:03d}\ntitle: Fixture lesson {number}\ndate: 2026-01-01\nsource: fixture\n"
            "category: pattern\nseverity: medium\nlanguage: [python]\ntechnology: [fixture]\ndomain: [PROC]\n"
            f"status: documented\napplied-as: null\n{owner}---\n\n"
            f"# LL-{number:03d}-PROC: Fixture lesson {number}\n\n## Context\n\nBody line.\n"
        )
        path = self.lessons / f"LL-{number:03d}-PROC-{name}.md"
        path.write_bytes(text.replace("\n", newline).encode("utf-8"))
        return path

    def item(self, number: int, name: str = "Fixture", blocks: str = "[]", archived: bool = False, status: str = "NOT_STARTED") -> Path:
        text = (
            f"---\nid: {number:03d}\ntitle: \"Fixture item {number}\"\npriority: Medium\nstatus: {status}\n"
            f"abbrev: INFRA\ncreated: 2026-01-01\nblocks: {blocks}\nrefined: false\n---\n\n"
            f"# BB-{number:03d}-01-INFRA: Fixture item {number}\n\n## Summary\n\nBody line.\n"
        )
        path = (self.backlog / "Archive" if archived else self.backlog) / f"BB-{number:03d}-01-INFRA-{name}.md"
        path.write_bytes(text.encode("utf-8"))  # bytes: write_text would turn each LF into CRLF on Windows
        return path

    def generate(self):
        self.assertEqual(regenerate_index("generate_lessons_index.py", self.config), 0)
        self.assertEqual(regenerate_index("generate_backlog_index.py", self.config), 0)

    def cli(self, script: str, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, "-B", str(SCRIPTS / script), "--config", str(self.config_path), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )

    def index_family_text(self, folder: Path) -> str:
        return "\n".join(p.read_text(encoding="utf-8") for p in sorted(folder.rglob("*.md")) if p.name.startswith(("00-", "Index-")))

    def quiet(self, func, *args):
        with contextlib.redirect_stdout(io.StringIO()):
            return func(*args)


class TestRenumberLesson(_RenumberBase):
    def setUp(self):
        super().setUp()
        for number in (1, 2, 3):
            self.lesson(number)
        self.generate()

    def test_renumber_one_lesson(self):
        old = self.lessons / "LL-002-PROC-Fixture.md"
        (self.planwise / "notes.md").write_text("A note about LL-002 and LL-0020.\n", encoding="utf-8")
        lines = self.quiet(reconcile_lessons.renumber, self.config, 2, 9)
        new = self.lessons / "LL-009-PROC-Fixture.md"
        self.assertFalse(old.exists())
        text = new.read_text(encoding="utf-8")
        self.assertIn("id: LL-009\n", text)
        self.assertIn("# LL-009-PROC: Fixture lesson 2\n", text)
        index = self.index_family_text(self.lessons)
        self.assertIn("LL-009-PROC-Fixture.md", index)
        self.assertNotIn("LL-002-PROC-Fixture.md", index)
        report = "\n".join(lines)
        self.assertIn("id: LL-002 -> LL-009", report)
        self.assertIn("notes.md:1", report, "the prose mention is reported by path:line")
        self.assertIn("LL-002 and", (self.planwise / "notes.md").read_text(encoding="utf-8"), "prose stays unchanged")

    def test_refuses_renumber_on_duplicate_anchor(self):
        twin = self.lessons / "LL-002-PROC-Twin.md"
        twin.write_text(self.lesson(2).read_text(encoding="utf-8"), encoding="utf-8")
        before = _snapshot(self.tmp)
        done = self.cli("reconcile_lessons.py", "--renumber", "LL-002", "LL-009")
        self.assertEqual(done.returncode, 2, done.stderr)
        self.assertIn("LL-002-PROC-Fixture.md", done.stderr)
        self.assertIn("LL-002-PROC-Twin.md", done.stderr)
        self.assertEqual(_snapshot(self.tmp), before)
        self.no_temp_files(self.tmp)

    def test_file_selector_moves_one_of_two_claimants(self):
        twin = self.lessons / "LL-002-PROC-Twin.md"
        twin.write_text(self.lesson(2).read_text(encoding="utf-8"), encoding="utf-8")
        done = self.cli("reconcile_lessons.py", "--renumber", "2", "9", "--file", "LL-002-PROC-Twin.md")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue((self.lessons / "LL-009-PROC-Twin.md").exists())
        self.assertTrue((self.lessons / "LL-002-PROC-Fixture.md").exists())

    def test_refusals_exit_2_and_write_nothing(self):
        cases = {
            "new below the floor": (("--renumber", "2", "3"), "below the next free id"),
            "new claimed by a file": (("--renumber", "2", "1"), "below the next free id"),
            "old unclaimed": (("--renumber", "50", "60"), "no lesson file claims"),
            "not an id": (("--renumber", "two", "60"), "not a lesson id"),
        }
        for key, (args, message) in cases.items():
            with self.subTest(case=key):
                before = _snapshot(self.tmp)
                done = self.cli("reconcile_lessons.py", *args)
                self.assertEqual(done.returncode, 2, done.stderr)
                self.assertIn(message, done.stderr)
                self.assertEqual(_snapshot(self.tmp), before)

    def test_refuses_renumber_with_write_flag(self):
        done = self.cli("reconcile_lessons.py", "--renumber", "2", "9", "--write")
        self.assertEqual(done.returncode, 2)

    def test_legacy_index_shape_is_refused(self):
        index = self.lessons / "00-Index-LessonsLearned.md"
        index.write_text("# Lessons\n\n## Master Table\n\n| ID | Title |\n|----|-------|\n| LL-001 | x |\n", encoding="utf-8")
        before = _snapshot(self.tmp)
        done = self.cli("reconcile_lessons.py", "--renumber", "2", "9")
        self.assertEqual(done.returncode, 2, done.stderr)
        self.assertIn("/planwise upgrade", done.stderr)
        self.assertEqual(_snapshot(self.tmp), before)

    def test_crlf_lines_the_renumber_never_touches_round_trip(self):
        path = self.lesson(5, name="Crlf", newline="\r\n")
        self.generate()
        before = path.read_bytes()
        self.quiet(reconcile_lessons.renumber, self.config, 5, 9)
        after = (self.lessons / "LL-009-PROC-Crlf.md").read_bytes()
        self.assertEqual(after.count(b"\r\n"), before.count(b"\r\n"))
        self.assertEqual(after.count(b"\n"), after.count(b"\r\n"), "a bare LF appeared")
        self.assertEqual(after.replace(b"LL-009", b"LL-005"), before)


class TestRenumberMovesScripts(_RenumberBase):
    """`--renumber 2 9` on a lesson with session scripts. The folders and the entries come
    from the real writer, `lesson_scripts.py --attach`, except where a case needs a list
    that the writer never makes."""

    def setUp(self):
        super().setUp()
        self.first = self.lesson(1)
        self.path = self.lesson(2)
        self.new_path = self.lessons / "LL-009-PROC-Fixture.md"
        self.folder = self.lessons / "Scripts" / "LL-002"
        self.new_folder = self.lessons / "Scripts" / "LL-009"
        self.generate()

    # -- fixtures
    def attach(self, *names: str, lesson: str = "LL-002"):
        sources = self.tmp / "sources"
        sources.mkdir(exist_ok=True)
        for name in names:
            (sources / name).write_bytes(f"print('{name}')\r\n".encode())
        done = self.cli("lesson_scripts.py", "--lesson", lesson, "--attach", *(str(sources / name) for name in names))
        self.assertEqual(done.returncode, 0, done.stderr)

    def edit(self, path: Path, old: str, new: str):
        data = path.read_bytes()
        self.assertEqual(data.count(old.encode()), 1, (path, old))
        path.write_bytes(data.replace(old.encode(), new.encode()))

    def with_list(self, path: Path, block: str):
        """Put `block` in the frontmatter of `path`, below its `applied-as:` line."""
        self.edit(path, "applied-as: null\n", f"applied-as: null\n{block}")

    def twin(self, block: str = "") -> Path:
        path = self.lessons / "Archive" / "LL-002-PROC-Twin.md"
        path.write_bytes(self.path.read_bytes())
        text = path.read_text(encoding="utf-8")
        if "scripts:" in text:
            start = text.index("scripts:")
            path.write_bytes((text[:start] + text[text.index("---\n", start):]).encode())
        if block:
            self.with_list(path, block)
        return path

    def link_dir(self, link: Path, target: Path):
        """A folder link that needs no admin right: a junction on Windows, else a symlink."""
        if os.name == "nt":
            subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True, check=True)
            self.addCleanup(lambda: os.path.lexists(link) and os.rmdir(link))
        else:
            os.symlink(target, link, target_is_directory=True)
            self.addCleanup(lambda: os.path.islink(link) and os.unlink(link))

    # -- running and reading
    def tree(self) -> tuple:
        return _snapshot(self.tmp), sorted(p.relative_to(self.tmp).as_posix() for p in self.tmp.rglob("*"))

    def renumber(self, *args: str) -> str:
        done = self.cli("reconcile_lessons.py", "--renumber", "2", "9", *args)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.no_temp_files(self.tmp)
        return done.stdout

    def assert_refused(self, *messages: str, args: tuple = ()):
        before = self.tree()
        done = self.cli("reconcile_lessons.py", "--renumber", "2", "9", *args)
        self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
        self.assertTrue(done.stderr.startswith("Refused: "), done.stderr)
        for message in messages:
            self.assertIn(message, done.stderr)
        self.assertEqual(self.tree(), before, "a refusal changed the disk")

    def check(self) -> tuple:
        done = self.cli("lesson_scripts.py", "--check")
        return done.returncode, done.stdout

    # -- the folder and the entries move
    def test_the_folder_and_the_entries_move(self):
        for newline in ("\n", "\r\n"):
            with self.subTest(newline=newline):
                self.path = self.lesson(2, newline=newline)
                self.attach("a.py", "b.py")
                before = self.path.read_bytes()
                files = {p.name: p.read_bytes() for p in self.folder.iterdir()}
                report = self.renumber()
                self.assertFalse(os.path.lexists(self.folder))
                self.assertEqual({p.name: p.read_bytes() for p in self.new_folder.iterdir()}, files)
                self.assertEqual(self.new_path.read_bytes(), before.replace(b"LL-002", b"LL-009"))
                self.assertEqual(before.count(b"Scripts/LL-002/"), 2)
                self.assertIn("Scripts/LL-002 -> Scripts/LL-009: scripts folder\n", report)
                self.assertIn("LL-009-PROC-Fixture.md: 2 scripts: entries LL-002 -> LL-009\n", report)
                self.assertNotIn("Prose still naming", report)
                code, out = self.check()
                self.assertEqual(code, 0, out)
                self.assertTrue(out.rstrip().endswith("1 folders, 2 files, clean."), out)
                self.new_path.unlink()
                shutil.rmtree(self.new_folder)
                self.generate()

    def test_the_capture_record_follows_the_new_id(self):
        self.attach("a.py", "b.py")
        data = self.path.read_bytes()
        block = data[data.index(b"captured-scripts:"):data.index(b"\n---", 4)]
        records, malformed = capture_record.read(data.decode())
        self.assertEqual(([record.name for record in records], malformed), (["a.py", "b.py"], []))
        self.renumber()
        moved = self.new_path.read_bytes()
        self.assertEqual(moved.count(block), 1)
        self.assertEqual(capture_record.read(moved.decode()), (records, []))
        code, out = self.check()
        self.assertEqual((code, out), (0, "Lesson scripts: 1 folders, 2 files, clean.\n"))

    def test_only_the_id_of_an_own_entry_changes(self):
        lists = {
            "block": "scripts:  # the helpers of LL-002\n  - Scripts/LL-002/a.py  # Scripts/LL-002/a.py\n"
                     "  # - Scripts/LL-002/old.py\n  - 'Scripts/LL-002/b.py'\n  - \"Scripts/LL-002/c d.py\"\n",
            "inline": "scripts: [Scripts/LL-002/a.py, 'Scripts/LL-002/b.py', \"Scripts/LL-002/c d.py\"]  # Scripts/LL-002/a.py\n",
            "inline over lines": "scripts: [Scripts/LL-002/a.py,  # then Scripts/LL-002/b.py\n  # Scripts/LL-002/b.py\n"
                                 "  Scripts/LL-002/b.py]\n",
            "listed twice": "scripts:\n  - Scripts/LL-002/a.py\n  - Scripts/LL-002/a.py\n",
            "beside another path": "scripts:\n  - tools/a.py\n  - Scripts/LL-002/a.py\n  - Scripts/LL-001/a.py\n",
        }
        first = self.path.read_bytes()
        for newline in ("\n", "\r\n"):
            for name, block in lists.items():
                with self.subTest(case=name, newline=newline):
                    self.path.write_bytes(first)
                    self.with_list(self.path, block)
                    text = self.path.read_text(encoding="utf-8")
                    self.path.write_bytes(text.replace("\n", newline).encode())
                    before = lesson_scripts.read_lesson(self.path)
                    self.renumber()
                    after = lesson_scripts.read_lesson(self.new_path)
                    self.assertIsNone(after.problem)
                    self.assertEqual(
                        [entry.replace("Scripts/LL-002/", "Scripts/LL-009/") for entry in before.entries],
                        list(after.entries),
                    )
                    # Every byte outside the entries stays, a comment that repeats one included.
                    expected = "\n".join(
                        line if line.lstrip().startswith("#") and not line.startswith("# LL-")
                        else line.partition("  #")[0].replace("LL-002", "LL-009") + "".join(line.partition("  #")[1:])
                        for line in text.split("\n")
                    )
                    self.assertEqual(self.new_path.read_bytes(), expected.replace("\n", newline).encode())
                    self.new_path.unlink()
                    self.path.write_bytes(first)
                    self.generate()  # the index gives the id 9 up again

    def test_an_entry_in_another_letter_case(self):
        self.attach("a.py")
        self.edit(self.path, "Scripts/LL-002/a.py", "scripts/ll-002/a.py")
        if os.name == "nt":  # one folder there, so the reader accepts the entry as an own one
            self.renumber()
            self.assertIn(b"  - scripts/LL-009/a.py\n", self.new_path.read_bytes())
            code, out = self.check()
            self.assertEqual(code, 0, out)
        else:
            self.assert_refused("scripts/ll-002/a.py")

    # -- no folder
    def test_no_folder_and_no_entry_is_as_before(self):
        cases = {  # each edit makes the lesson unreadable for the reader of the scripts list
            "a blank line in the frontmatter": ("applied-as: null\n", "applied-as: null\n\n", 0),
            # The index generator refuses this one after the move, with or without scripts.
            "no status": ("status: documented\n", "", 1),
        }
        for name, (old, new, code) in cases.items():
            with self.subTest(case=name):
                self.edit(self.path, old, new)
                self.assertIsNotNone(lesson_scripts.read_lesson(self.path).problem)
                before = self.path.read_bytes()
                done = self.cli("reconcile_lessons.py", "--renumber", "2", "9")
                self.assertEqual(done.returncode, code, done.stderr)
                self.assertEqual(self.new_path.read_bytes(), before.replace(b"LL-002", b"LL-009"))
                self.assertNotIn("scripts folder", done.stdout)
                self.assertNotIn("scripts: entries", done.stdout)
                self.assertFalse((self.lessons / "Scripts").exists())
                self.new_path.unlink()
                self.path = self.lesson(2)
                self.generate()

    def test_an_absent_folder_still_gets_its_entries_rewritten(self):
        self.attach("a.py")
        shutil.rmtree(self.folder)
        report = self.renumber()
        self.assertIn("1 scripts: entries LL-002 -> LL-009", report)
        self.assertNotIn("scripts folder", report)
        self.assertFalse(self.new_folder.exists())
        code, out = self.check()
        self.assertEqual(code, 1)
        self.assertIn("DRIFT missing-file: LL-009 lists Scripts/LL-009/a.py; not on disk", out)

    # -- refusals
    def test_refuses_an_existing_target_folder(self):
        self.new_folder.mkdir(parents=True)
        with self.subTest(case="no scripts to move"):
            self.assert_refused("LL-009 already exists")
        self.attach("a.py")
        with self.subTest(case="scripts to move"):
            self.assert_refused("LL-009 already exists")

    def test_refuses_a_linked_folder(self):
        self.attach("a.py")
        outside = self.tmp / "outside"
        shutil.move(self.folder, outside)
        self.link_dir(self.folder, outside)
        self.assert_refused("LL-002 is a link or a junction")
        self.assertTrue((outside / "a.py").is_file())

    def test_refuses_a_linked_scripts_root(self):
        self.attach("a.py")
        outside = self.tmp / "outside"
        shutil.move(self.folder.parent, outside)
        self.link_dir(self.folder.parent, outside)
        self.assert_refused("Scripts is a link or a junction")
        self.assertTrue((outside / "LL-002" / "a.py").is_file())

    def test_refuses_beside_an_archive_that_cannot_be_listed(self):
        self.attach("a.py")
        self.with_list(self.twin(), "scripts:\n  - Scripts/LL-002/a.py\n")
        archive = self.lessons / "Archive"
        away, target = archive.rename(self.tmp / "away"), self.tmp / "target"
        target.mkdir()
        # Made under another name, so the cleanup of the link never meets the real folder.
        self.link_dir(self.tmp / "link", target)
        (self.tmp / "link").rename(archive)
        target.rmdir()
        with self.subTest(archive="a link with a missing target"):
            self.assertTrue(os.path.lexists(archive))
            self.assert_refused(f"{archive} exists and is no folder")
            self.assertTrue((self.folder / "a.py").is_file())
        (os.rmdir if os.name == "nt" else os.unlink)(archive)
        archive.write_bytes(b"no folder\n")
        with self.subTest(archive="a file"):
            self.assert_refused(f"{archive} exists and is no folder")
        archive.unlink()
        away.rename(archive)
        with self.subTest(archive="a folder again"):
            self.assert_refused("more than one of them lists", args=("--file", self.path.name))

    def test_refuses_an_unreadable_lesson(self):
        self.attach("a.py")
        self.edit(self.path, "status: documented\n", "")
        with self.subTest(case="with its folder"):
            self.assert_refused("LL-002-PROC-Fixture.md cannot be read", "status:")
        shutil.rmtree(self.folder)
        with self.subTest(case="without its folder, and it lists a file"):
            self.assert_refused("LL-002-PROC-Fixture.md cannot be read", "status:")
        self.edit(self.path, "---\nid:", "---\n  x\nid:")
        self.assertEqual(lesson_scripts.read_lesson(self.path).entries, ())
        with self.subTest(case="without its folder, and no entry of it can be read"):
            self.assert_refused("LL-002-PROC-Fixture.md cannot be read", "does not start with a key")
        self.path = self.lesson(2)
        self.edit(self.path, "status: documented\n", "")
        self.folder.mkdir()
        with self.subTest(case="with a folder that it does not list"):
            self.assert_refused("LL-002-PROC-Fixture.md cannot be read", "status:")

    def test_refuses_when_another_lesson_lists_a_file(self):
        self.attach("a.py")
        first = self.first.read_bytes()
        self.with_list(self.first, "scripts:\n  - Scripts/LL-002/a.py\n")
        with self.subTest(case="readable"):
            self.assert_refused("LL-001 lists Scripts/LL-002/a.py")
        self.edit(self.first, "status: documented\n", "")
        with self.subTest(case="unreadable"):
            self.assert_refused("LL-001")
        self.first.write_bytes(first)
        self.renumber()

    def test_refuses_each_spelling_of_the_folder_in_another_lesson(self):
        self.attach("a.py")
        first = self.first.read_bytes()
        for template in FOLDER_SPELLINGS:
            entry = template.format(n=2)
            for case, mark in (("readable", b""), ("unreadable", b"\xef\xbb\xbf")):
                with self.subTest(entry=entry, case=case):
                    self.first.write_bytes(first)
                    self.with_list(self.first, f"scripts:\n  - {entry}\n")
                    self.first.write_bytes(mark + self.first.read_bytes())
                    before = self.tree()
                    with self.assertRaisesRegex(reconcile_lessons.RenumberRefused, "LL-001"):
                        self.quiet(reconcile_lessons.renumber, self.config, 2, 9)
                    self.assertEqual(self.tree(), before)
                    self.assertTrue((self.folder / "a.py").is_file())

    def test_a_lesson_that_lists_other_folders_is_no_obstacle(self):
        self.attach("a.py")
        others = [entry.format(n=2) for entry in OTHER_FOLDERS]
        self.with_list(self.first, "scripts:\n" + "".join(f"  - {entry}\n" for entry in others))
        self.renumber()
        self.assertTrue((self.new_folder / "a.py").is_file())

    def test_refuses_an_entry_that_is_not_an_own_one(self):
        self.attach("a.py")
        for entry in ("Scripts/LL-002/sub/a.py", "./Scripts/LL-002/a.py", "Scripts/LL-2/a.py", "scripts/ll-0002/a.py",
                      "Scripts/LL-002./a.py", "Scripts::$INDEX_ALLOCATION/LL-002/a.py"):
            with self.subTest(entry=entry):
                before = self.path.read_bytes()
                self.edit(self.path, "Scripts/LL-002/a.py", entry)
                self.assert_refused(f"lists {entry}, which is not a Scripts/LL-002/")
                self.path.write_bytes(before)

    def test_refuses_an_entry_written_with_an_escape(self):
        self.with_list(self.path, 'scripts:\n  - "Scripts\\\\LL-002\\\\a.py"\n')
        # An own entry on Windows, where a backslash separates too. Elsewhere it is none.
        self.assert_refused("written with an escape" if os.name == "nt" else "is not a Scripts/LL-002/")

    # -- several claimants
    def test_the_folder_goes_with_the_only_claimant_that_lists_it(self):
        self.attach("a.py")
        self.twin()
        self.renumber("--file", self.path.name)
        self.assertTrue((self.new_folder / "a.py").is_file())
        self.assertFalse(self.folder.exists())
        self.assertEqual(self.check()[0], 0)

    def test_the_folder_stays_with_the_other_claimant(self):
        self.attach("a.py")
        twin = self.twin()
        kept = self.path.read_bytes()
        report = self.renumber("--file", twin.name)
        self.assertNotIn("scripts folder", report)
        self.assertTrue((self.folder / "a.py").is_file())
        self.assertFalse(self.new_folder.exists())
        self.assertEqual(self.path.read_bytes(), kept)
        self.assertEqual(self.check()[0], 0)

    def test_refuses_claimants_that_leave_the_owner_open(self):
        entry = "scripts:\n  - Scripts/LL-002/a.py\n"
        self.attach("a.py")
        plain = self.twin().read_bytes()
        twin = self.lessons / "Archive" / "LL-002-PROC-Twin.md"
        names = ("LL-002-PROC-Fixture.md", "Archive/LL-002-PROC-Twin.md")
        for picked in (self.path, twin):
            with self.subTest(case="both list it", picked=picked.name):
                self.twin(entry)
                self.assert_refused("more than one of them lists", *names, args=("--file", picked.name))
        with self.subTest(case="two others list it"):
            picked = self.lessons / "LL-002-PROC-Third.md"
            self.twin(entry)
            picked.write_bytes(plain)
            self.assert_refused("more than one of them lists", *names, picked.name, args=("--file", picked.name))
            picked.unlink()
        with self.subTest(case="none lists it"):
            twin.write_bytes(plain)
            self.path.write_bytes(plain)
            self.assert_refused("none of them lists", *names, args=("--file", self.path.name))

    def test_refuses_beside_a_claimant_that_cannot_be_read(self):
        self.attach("a.py")
        listing = self.path.read_bytes()
        twin = self.twin()
        plain = twin.read_bytes()
        broken = unreadable_lessons("LL-002") | {
            "another path with the same end": plain.replace(b"status: documented\n", b"see: MyScripts/LL-002/a.py\n")}
        for case, data in broken.items():
            for picked, own in (("lists the script", listing), ("lists no script", plain)):
                with self.subTest(case=case, picked=picked):
                    self.path.write_bytes(own)
                    twin.write_bytes(data)
                    before = self.tree()
                    with self.assertRaises(reconcile_lessons.RenumberRefused) as refused:
                        self.quiet(reconcile_lessons.renumber, self.config, 2, 9, self.path.name)
                    self.assertIn(f"{twin} cannot be read (", str(refused.exception))
                    self.assertIn("repair that first", str(refused.exception))
                    self.assertEqual(self.tree(), before)
        with self.subTest(case="the picked file is in the archive"):
            self.path.write_bytes(b"\xef\xbb\xbf" + listing)
            twin.write_bytes(plain)
            self.assert_refused(f"{self.path} cannot be read (", args=("--file", twin.name))

    def test_refuses_beside_any_other_lesson_that_cannot_be_read(self):
        self.attach("a.py")
        archived = self.lessons / "Archive" / "LL-001-PROC-Other.md"
        for place in (self.first, archived):
            for case, data in unreadable_lessons("LL-001").items():
                with self.subTest(case=case, place=place.parent.name):
                    place.write_bytes(data)
                    before = self.tree()
                    with self.assertRaises(reconcile_lessons.RenumberRefused) as refused:
                        self.quiet(reconcile_lessons.renumber, self.config, 2, 9)
                    self.assertIn(f"{place} cannot be read (", str(refused.exception))
                    self.assertEqual(self.tree(), before)
            self.first = self.lesson(1)

    def test_without_a_folder_only_a_scripts_line_stops_an_unreadable_lesson(self):
        self.edit(self.path, "applied-as: null\n", "applied-as: null\n\n")
        self.edit(self.path, "Body line.", "See Scripts/LL-002/a.py.")
        self.first.write_bytes(b"\xef\xbb\xbf" + self.first.read_bytes())
        first = self.path.read_bytes()
        self.edit(self.path, "See ", "scripts: ")
        self.assert_refused("LL-002-PROC-Fixture.md cannot be read")
        self.path.write_bytes(first)
        done = self.cli("reconcile_lessons.py", "--renumber", "2", "9")
        self.assertEqual(self.new_path.read_bytes(), first.replace(b"id: LL-002", b"id: LL-009").replace(b"# LL-002", b"# LL-009"),
                         done.stderr)

    # -- a write that fails
    def failing_rename(self, number: int, error):
        """Patch the renames of the transaction: call `number` and each later one raise `error()`."""
        real = reconcile_common.rename_retrying
        calls = []

        def flaky(src, dst):
            calls.append(src)
            if len(calls) >= number:
                raise error()
            real(src, dst)

        return patch.object(reconcile_common, "rename_retrying", flaky)

    def test_a_folder_move_that_fails_puts_every_byte_back(self):
        self.attach("a.py")
        before = self.tree()
        sim = self.enterContext(simulated_errors())
        with self.failing_rename(1, lambda: sim.error(OSError("injected move failure"))), \
                self.assertRaisesRegex(RuntimeError, "every file is back as it was: injected move failure"):
            self.quiet(reconcile_lessons.renumber, self.config, 2, 9)
        self.assertEqual(self.tree(), before)
        if os.name == "nt":  # Windows refuses to move a folder that holds an open file
            with open(self.folder / "a.py", "rb"):
                done = self.cli("reconcile_lessons.py", "--renumber", "2", "9")
            self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
            self.assertIn("every file is back as it was", done.stderr)
            self.assertEqual(self.tree(), before)

    def test_a_linked_lesson_stays_a_link(self):
        self.attach("a.py")
        real = self.tmp / "real.md"
        shutil.move(self.path, real)
        self.link_file(self.path, real)
        before = self.tree()
        sim = self.enterContext(simulated_errors())
        with self.failing_rename(1, lambda: sim.error(OSError("injected"))), \
                self.assertRaisesRegex(RuntimeError, "every file is back as it was"):
            self.quiet(reconcile_lessons.renumber, self.config, 2, 9)
        self.assertEqual(self.tree(), before)
        self.assertTrue(self.path.is_symlink())
        self.renumber()
        self.assertTrue(self.new_path.is_symlink())
        self.assertIn(b"id: LL-009", real.read_bytes())

    def test_an_interrupt_between_the_two_renames_puts_every_byte_back(self):
        self.attach("a.py")
        before = self.tree()
        real = reconcile_common.rename_retrying
        seen = []

        def interrupted(src, dst):
            seen.append(Path(src).name)
            if len(seen) == 2:
                raise KeyboardInterrupt
            real(src, dst)

        with patch.object(reconcile_common, "rename_retrying", interrupted), self.assertRaises(KeyboardInterrupt):
            self.quiet(reconcile_lessons.renumber, self.config, 2, 9)
        self.assertEqual(seen, ["LL-002", "LL-002-PROC-Fixture.md", "LL-009"], "the folder moved and went back")
        self.assertEqual(self.tree(), before)

    def interrupted_after(self, number: int, undo_fails: bool = False) -> str:
        """Renumber with an interrupt right after rename `number`. Return what stderr says."""
        real = reconcile_common.rename_retrying
        calls = []

        def stops(src, dst):
            calls.append(src)
            if undo_fails and len(calls) > number:
                raise KeyboardInterrupt
            real(src, dst)
            if len(calls) == number:
                raise KeyboardInterrupt

        err = io.StringIO()
        with patch.object(reconcile_common, "rename_retrying", stops), contextlib.redirect_stderr(err), \
                self.assertRaises(KeyboardInterrupt):
            self.quiet(reconcile_lessons.renumber, self.config, 2, 9)
        return err.getvalue()

    def test_an_interrupt_right_after_a_rename_puts_every_byte_back_and_says_so(self):
        self.attach("a.py")
        before = self.tree()
        for number in (1, 2):
            with self.subTest(rename=number):
                text = self.interrupted_after(number)
                self.assertEqual(self.tree(), before)
                self.assertIn("every file is back as it was: KeyboardInterrupt", text)
        self.assertEqual(self.check()[0], 0)

    def test_an_interrupt_that_also_stops_the_undo_is_reported(self):
        self.attach("a.py")
        text = self.interrupted_after(1, undo_fails=True)
        self.assertIn("was not fully undone", text)
        self.assertTrue((self.new_folder / "a.py").is_file(), "no script is lost")

    def test_an_interrupt_during_the_index_run_says_that_the_files_moved(self):
        self.attach("a.py")
        err = io.StringIO()
        with patch.object(reconcile_lessons, "regenerate_index", side_effect=KeyboardInterrupt), \
                contextlib.redirect_stderr(err), self.assertRaises(KeyboardInterrupt):
            self.quiet(reconcile_lessons.renumber, self.config, 2, 9)
        self.assertIn("every file moved, and the index may be stale", err.getvalue())
        self.assertTrue(self.new_path.is_file())

    def test_an_undo_that_fails_is_reported(self):
        self.attach("a.py")
        sim = self.enterContext(simulated_errors())
        with self.failing_rename(2, lambda: sim.error(OSError("injected"))), \
                self.assertRaisesRegex(RuntimeError, "was not fully undone: .*LL-009 did not go back to .*LL-002"):
            self.quiet(reconcile_lessons.renumber, self.config, 2, 9)
        self.assertTrue((self.new_folder / "a.py").is_file(), "no script is lost")

    def test_a_lesson_that_changed_after_the_read_is_refused(self):
        self.attach("a.py")
        real = reconcile_lessons.apply_anchored_edits

        def late_change(*args):
            self.edit(self.path, "Body line.", "Body line, edited.")
            return real(*args)

        with patch.object(reconcile_lessons, "apply_anchored_edits", late_change), \
                self.assertRaisesRegex(reconcile_lessons.RenumberRefused, "pre-state check failed"):
            self.quiet(reconcile_lessons.renumber, self.config, 2, 9)
        self.assertIn(b"Body line, edited.", self.path.read_bytes())
        self.assertTrue((self.folder / "a.py").is_file())


class TestRenumberBacklog(_RenumberBase):
    def setUp(self):
        super().setUp()
        self.target = self.item(10, "Target")
        self.blocker = self.item(11, "Blocker", blocks="[010, 013]")
        self.block_form = self.item(12, "BlockForm", blocks="\n  - 010\n  - 013")
        self.archived = self.item(13, "Done", blocks="[10]", archived=True, status="COMPLETE")
        self.owner_lesson = self.lesson(1, promoted_to="BB-010, BLI-010, BB-011")
        self.generate()

    def test_renumber_one_backlog_item(self):
        (self.planwise / "plan.md").write_text("Item BB-010 and BB-0100.\n", encoding="utf-8")
        lines = self.quiet(reconcile_backlog.renumber, self.config, 10, 20)
        moved = self.backlog / "BB-020-01-INFRA-Target.md"
        self.assertFalse(self.target.exists())
        text = moved.read_text(encoding="utf-8")
        self.assertIn("id: 020\n", text)
        self.assertIn("# BB-020-01-INFRA: Fixture item 10\n", text)
        self.assertIn("blocks: [020, 013]", self.blocker.read_text(encoding="utf-8"))
        self.assertIn("blocks: \n  - 020\n  - 013\n", self.block_form.read_text(encoding="utf-8"))
        self.assertIn("blocks: [20]", self.archived.read_text(encoding="utf-8"), "an entry keeps its own width")
        self.assertIn("promoted-to: BB-020, BLI-020, BB-011", self.owner_lesson.read_text(encoding="utf-8"))
        self.assertIn("BB-020-01-INFRA-Target.md", self.index_family_text(self.backlog))
        report = "\n".join(lines)
        self.assertIn("plan.md:1", report)
        self.assertIn("BB-010 and", (self.planwise / "plan.md").read_text(encoding="utf-8"), "prose stays unchanged")

    def test_refuses_renumber_on_duplicate_anchor(self):
        twin = self.item(10, "Twin")
        before = _snapshot(self.tmp)
        done = self.cli("reconcile_backlog.py", "--renumber", "10", "20")
        self.assertEqual(done.returncode, 2, done.stderr)
        self.assertIn(self.target.name, done.stderr)
        self.assertIn(twin.name, done.stderr)
        self.assertEqual(_snapshot(self.tmp), before)
        self.no_temp_files(self.tmp)

    def test_duplicate_with_file_selector_leaves_the_ambiguous_references(self):
        self.item(10, "Twin")
        blocker_before = self.blocker.read_bytes()
        done = self.cli("reconcile_backlog.py", "--renumber", "10", "20", "--file", "BB-010-01-INFRA-Twin.md")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue((self.backlog / "BB-020-01-INFRA-Twin.md").exists())
        self.assertTrue(self.target.exists())
        self.assertEqual(self.blocker.read_bytes(), blocker_before)
        self.assertIn("ambiguous", done.stdout)

    def test_refusals_exit_2_and_write_nothing(self):
        cases = {
            "new below the floor": (("--renumber", "10", "12"), "below the next free id"),
            "new is claimed": (("--renumber", "10", "13"), "below the next free id"),
            "old unclaimed": (("--renumber", "99", "100"), "no item file claims"),
            "not an id": (("--renumber", "ten", "100"), "not a backlog id"),
        }
        for key, (args, message) in cases.items():
            with self.subTest(case=key):
                before = _snapshot(self.tmp)
                done = self.cli("reconcile_backlog.py", *args)
                self.assertEqual(done.returncode, 2, done.stderr)
                self.assertIn(message, done.stderr)
                self.assertEqual(_snapshot(self.tmp), before)

    def test_combining_with_body_status_exits_2(self):
        done = self.cli("reconcile_backlog.py", "--renumber", "10", "20", "--body-status")
        self.assertEqual(done.returncode, 2, done.stderr)

    def test_unknown_body_status_form_still_falls_through(self):
        done = self.cli("reconcile_backlog.py", "--body-status=1")
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("unrecognized arguments", done.stderr)

    def test_crlf_lines_the_renumber_never_touches_round_trip(self):
        crlf = self.item(14, "Crlf")
        crlf.write_bytes(crlf.read_bytes().replace(b"\n", b"\r\n"))
        self.generate()
        before = crlf.read_bytes()
        self.quiet(reconcile_backlog.renumber, self.config, 14, 30)
        after = (self.backlog / "BB-030-01-INFRA-Crlf.md").read_bytes()
        self.assertEqual(after.count(b"\n"), after.count(b"\r\n"), "a bare LF appeared")
        self.assertEqual(after.replace(b"030", b"014"), before)


if __name__ == "__main__":
    unittest.main()
