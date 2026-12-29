"""`release_review.py`: the requirements copy, the reviewer's packet and the report check.

Every fixture project is a real git repository under a temporary folder, and each command runs
through `main()`, so a test reads the lines and the exit code that a handler reads.
"""

import contextlib
import errno
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
PLUGIN = Path(__file__).resolve().parent.parent / "plugins" / "planwise"
sys.path.insert(0, str(PLUGIN / "scripts"))

import auto_run
import release_review as rr
from plan_register import PLAN_MODE_FIRST_LINE
from simulated_error import locked_folder, simulated_errors

BEGIN = b"<!-- requirements:begin -->\n"
EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"  # git's name for a tree with no file
REQUEST = "- The parser reads tabs\n- The parser reads spaces\n- The help text names both\n- Old files still load\n"
ITEMS = ["The parser reads tabs", "The parser reads spaces", "The help text names both", "Old files still load"]
GOOD_ROWS = [
    "| 1 | Reads tabs | DONE | src/app.py | parse | - |",
    "| 2 | Reads spaces | PARTIAL | `b/src/app.py:3` | parse | only leading spaces |",
    "| 3 | Help text | MISSING | none | none | the help text is unchanged |",
    "| 4 | Old files | N/A | - | - | no old file format exists |",
]
SEPARATOR = "|---|---|---|---|---|---|"


def report(rows, header=rr.REPORT_HEADER):
    return "\n".join(["# Review", "", header, SEPARATOR, *rows, "", "Overall: mostly complete.", ""])


def link_folder(target: Path, link: Path) -> None:
    """A folder link this account may create: a junction on Windows, else a symlink."""
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        os.symlink(target, link, target_is_directory=True)


def master_plan(requirements=None):
    """The header of the shipped Master Plan template, with the requirements line filled in."""
    template = (PLUGIN / "templates" / "master-plan.md").read_text(encoding="utf-8").splitlines()
    start = template.index("```markdown") + 1
    header = template[start:template.index("---", start)]
    header = [line for line in header if not line.startswith("**Requirements:**")]
    if requirements is not None:
        at = next(i for i, line in enumerate(header) if line.startswith("**Resolves:**"))
        header.insert(at + 1, f"**Requirements:** {requirements}")
    return "\n".join(header) + "\n---\n\n## Vision\n\n**Requirements:** not this line\n"


class Project:
    """A project with one commit, a planwise folder and a plan `ABC`."""

    def __init__(self, top: Path, nested=False):
        self.root = top / "project"
        self.planwise = self.root / "planwise"
        self.plan = self.planwise / "Plans" / "Sample"
        self.temp = top / "temp"
        self.temp.mkdir(parents=True)
        self.plan.mkdir(parents=True)
        self.config = self.planwise / "config.yaml"
        self.config.write_text("project:\n  name: sample\n", encoding="utf-8")
        self.set_master("ABC-Requirements.md")
        self.write("src/app.py", "one\n")
        self.write("src/old.py", "old\n")
        self.write(".gitignore", "ignored.txt\nlibs/\n")
        self.request = top / "request.md"
        self.request.write_bytes(REQUEST.encode())
        self.init(self.root)
        self.nested = self.root / "libs" / "engine"
        if nested:
            self.write("libs/engine/core.py", "core\n")
            self.init(self.nested)
            self.age(self.nested)  # it is older than the plan, and git counts whole seconds

    @property
    def requirements(self):
        return self.plan / "ABC-Requirements.md"

    @property
    def review(self):
        return self.plan / "ABC-Release-Review.md"

    def set_master(self, value):
        (self.plan / "ABC-Master-Plan.md").write_text(master_plan(value), encoding="utf-8")

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode())
        return path

    def git(self, *args, repo=None):
        done = subprocess.run(["git", *args], cwd=repo or self.root, capture_output=True, text=True, check=True)
        return done.stdout.strip()

    def init(self, repo):
        self.git("init", "-q", repo=repo)
        with open(Path(repo) / ".git" / "config", "a", encoding="utf-8", newline="\n") as config:
            # One write in place of four git calls, because each test makes several repositories.
            config.write("[user]\n\tname = t\n\temail = t@t\n[commit]\n\tgpgsign = false\n[core]\n\tautocrlf = false\n")
        self.commit(repo)

    def commit(self, repo=None):
        self.git("add", "--all", repo=repo)
        self.git("commit", "-q", "-m", "step", repo=repo)

    def age(self, repo):
        """Give the one commit of `repo` an old date, as a repository from before the plan has it."""
        with mock.patch.dict(os.environ, {"GIT_COMMITTER_DATE": "2020-01-01T00:00:00Z"}):
            self.git("commit", "-q", "--amend", "--no-edit", repo=repo)
        return self.git("rev-parse", "HEAD", repo=repo)

    def start(self):
        """The plan runs."""
        master = self.plan / "ABC-Master-Plan.md"
        text, count = re.subn(r"\*\*Status:\*\* [^\r\n]*", "**Status:** IN_PROGRESS", master.read_text(encoding="utf-8"), count=1)
        assert count == 1
        master.write_text(text, encoding="utf-8")

    def run(self, *args):
        """(exit code, printed lines) of one command."""
        argv = ["release_review.py", *map(str, args), "--config", str(self.config)]
        out = io.StringIO()
        with mock.patch.object(sys, "argv", argv), mock.patch.object(tempfile, "tempdir", str(self.temp)), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            try:
                code = rr.main()
            except SystemExit as exc:
                code = exc.code
        return code, out.getvalue().splitlines()

    def capture(self, *extra, source=None):
        source = source or ("--request-file", self.request)
        return self.run("capture", "--plan-dir", self.plan, "--abbrev", "ABC", *source, *extra)

    def packet(self):
        return self.run("packet", "--plan", self.plan)

    def ready(self):
        """Capture, then change one file."""
        code, lines = self.capture()
        assert code == 0, lines
        self.write("src/app.py", "two\n")
        return self

    def packed(self):
        code, lines = self.packet()
        assert code == 0, lines
        return Path(lines[0].removeprefix("packet: "))

    def check(self, folder, *extra):
        return self.run("check", "--plan", self.plan, "--packet", folder, "--source", "Orchestration ABC", *extra)

    def set_base(self, value, label="."):
        text = self.requirements.read_text(encoding="utf-8")
        text = re.sub(r"\*\*Base commit:\*\* [^\r\n]*", f"**Base commit:** `{label}` {value}", text, count=1)
        self.requirements.write_bytes(text.encode())


class ReviewCase(unittest.TestCase):
    maxDiff = None

    def project(self, **options):
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        return Project(Path(holder.name).resolve(), **options)


# ------------------------------------------------------------- capture


class CaptureTest(ReviewCase):
    def test_source_bytes_are_unchanged(self):
        for name, data in (("LF", b"- a\n- b\n"), ("CRLF", b"- a\r\n- b\r\n"), ("no last line end", "- a\n- \u00e9 b".encode())):
            with self.subTest(name):
                project = self.project()
                project.request.write_bytes(data)
                code, lines = project.capture()
                head = project.git("rev-parse", "HEAD")
                self.assertEqual((code, lines), (0, [f"wrote: {project.requirements.as_posix()}", "items: 2", f"base: . {head}"]))
                header, body = project.requirements.read_bytes().split(BEGIN)
                self.assertEqual(body, data)
                self.assertNotIn(b"\r", header)
                self.assertRegex(header.decode(), (
                    r"\A# Requirements\n\n\*\*Captured:\*\* \d{4}-\d\d-\d\d \d\d:\d\d:\d\d [+-]\d{4}\n\*\*Kind:\*\* request\n"
                    r"\*\*Source:\*\* request `request\.md`\n"
                    rf"\*\*Base commit:\*\* `\.` {head}\n\n\Z"))

    def test_byte_order_mark_is_dropped(self):
        project = self.project()
        project.request.write_bytes(b"\xef\xbb\xbf- a\n")
        self.assertEqual(project.capture()[0], 0)
        self.assertEqual(project.requirements.read_bytes().split(BEGIN)[1], b"- a\n")

    def test_second_capture_changes_no_byte(self):
        project = self.project(nested=True)
        _code, first = project.capture()
        before = project.requirements.read_bytes()
        path = project.requirements.as_posix()
        project.write("src/app.py", "two\n")
        project.commit()  # the copy keeps the base it has
        self.assertEqual(project.capture(), (0, [f"exists: {path}", *first[1:]]))
        self.assertEqual(project.capture("--folder", project.nested), (0, [
            f"exists: {path}", *first[1:], "note: the copy holds no base of libs/engine, so run add-repo"]))
        refused = (1, [(f"refused: {path} already exists with another text and belongs to another plan, "  # a Master Plan names it
                        "so choose another plan name")])
        self.assertEqual(project.capture(source=("--item-file", project.request)), refused)  # read in another way
        project.request.write_bytes(REQUEST.encode() + b"\n")
        self.assertEqual(project.capture(), refused)
        self.assertEqual(project.requirements.read_bytes(), before)
        project.requirements.write_bytes(b"kept\n")
        self.assertEqual(project.capture(), refused)

    def test_item_files_each_get_a_begin_line(self):
        project = self.project()
        first, second = project.write("one.md", "- a"), project.write("two.md", "- b\n")
        code, lines = project.capture(source=("--item-file", first, "--item-file", second))
        self.assertEqual((code, lines[1]), (0, "items: 2"))
        self.assertTrue(project.requirements.read_bytes().endswith(BEGIN + b"- a\n" + BEGIN + b"- b\n"))

    def test_base_line_per_repo(self):
        project = self.project(nested=True)
        plain = project.root.parent / "plain"
        empty = project.root.parent / "empty"
        plain.mkdir()
        empty.mkdir()
        project.git("init", "-q", repo=empty)
        code, lines = project.capture("--repo", project.root, "--repo", project.nested, "--repo", plain, "--repo", empty)
        self.assertEqual(code, 0)
        self.assertEqual(lines[2:], [
            f"base: . {project.git('rev-parse', 'HEAD')}",
            f"base: libs/engine {project.git('rev-parse', 'HEAD', repo=project.nested)}",
            f"base: {plain.as_posix()} none (not a git repository)",
            f"base: {empty.as_posix()} {EMPTY_TREE}"])
        self.assertIn("**Base commit:** `libs/engine` ", project.requirements.read_text(encoding="utf-8"))

    def test_no_item_prints_a_note(self):
        project = self.project()
        project.request.write_bytes(b"# Only a heading\n")
        self.assertEqual(project.capture()[1][-1], "note: no requirement item was found, so the release review will skip")

    def test_plan_folder_is_created(self):
        project = self.project()
        project.plan = project.plan / "deep" / "er"
        self.assertEqual(project.capture()[0], 0)
        self.assertTrue(project.requirements.is_file())

    def test_refusals_write_nothing(self):
        project = self.project()
        source = project.request.as_posix()
        gone = project.root / "gone"
        for name, data, reason in (
                ("missing", None, "it does not exist"), ("empty", b" \r\n\n", "it holds no text"),
                ("encoding", b"\xff\xfe-\x00", "it is not UTF-8 text"),
                ("begin line", b"- a\r\n<!-- requirements:begin -->\r\n- b", "it holds a requirements:begin line")):
            with self.subTest(name):
                project.request.unlink(missing_ok=True)
                if data is not None:
                    project.request.write_bytes(data)
                self.assertEqual(project.capture(), (1, [
                    f"refused source: {source}: {reason}", f"refused: no source can be used ({source})"]))
                self.assertFalse(project.requirements.exists())
        project.request.write_bytes(b"- a\n")
        self.assertEqual(project.capture("--repo", gone), (1, [f"refused: {gone.as_posix()} is not a folder"]))
        self.assertFalse(project.requirements.exists())

    def test_every_bad_source_is_named_at_once(self):
        project = self.project()
        binary = project.write("shot.png", "")
        binary.write_bytes(b"\x89PNG\xff")
        design = project.write(".claude/plans/mine.md", "The design.\n")
        gone = project.root / "gone.md"
        sources = ("--request-file", project.request, "--request-file", binary, "--item-file", project.root / "src",
                   "--design-file", gone, "--design-file", design)
        names = [path.as_posix() for path in (project.root / "src", gone, design, binary)]  # in the order of the copy
        reasons = ("it is a folder", "it does not exist",
                   "it is a design that a session wrote, so pass the person's own text", "it is not UTF-8 text")
        self.assertEqual(project.capture(source=sources), (1, [
            *(f"refused source: {name}: {reason}" for name, reason in zip(names, reasons)),
            f"refused: 4 of 5 sources cannot be used ({', '.join(names)}). Run again without them"]))
        self.assertFalse(project.requirements.exists())
        self.assertEqual(project.capture()[0], 0)
        before = project.requirements.read_bytes()
        code, lines = project.run("add-request", "--copy", project.requirements, "--item-file", gone, "--request-file", project.request)
        self.assertEqual((code, lines[0]), (1, f"refused source: {gone.as_posix()}: it does not exist"))
        self.assertEqual(project.requirements.read_bytes(), before)
        with simulated_errors() as sim, mock.patch.object(Path, "read_bytes", sim.side_effect(OSError("held"))), \
                self.assertRaises(rr.CaptureRefused) as stopped:
            rr.capture(project.plan, "ABD", "request", [project.request], rr.load_config(config_path=project.config))
        self.assertEqual(stopped.exception.details, [f"refused source: {project.request.as_posix()}: it cannot be read (held)"])

    def test_failed_write_leaves_no_file(self):
        project = self.project()
        real = open

        def half(path, mode="r", *args, **kwargs):
            handle = real(path, mode, *args, **kwargs)
            if mode == "xb":
                def write(data):
                    handle.raw.write(data[:5])
                    raise sim.error(OSError("disk full"))
                broken = mock.MagicMock(wraps=handle)
                broken.__enter__.return_value = broken
                broken.__exit__.side_effect = lambda *_: handle.close()
                broken.write = write
                return broken
            return handle

        with simulated_errors() as sim, mock.patch.object(rr, "open", half, create=True):
            result = project.capture()
        self.assertEqual(result, (1, [f"refused: could not write {project.requirements.as_posix()}: disk full"]))
        self.assertFalse(project.requirements.exists())

    def test_copy_that_appears_after_the_check_is_kept(self):
        project = self.project()

        def late(_repo):
            project.requirements.write_bytes(b"theirs")
            return "none (no commit)"

        with mock.patch.object(rr, "_head_commit", late):
            code, lines = project.capture()
        self.assertEqual(code, 1)
        self.assertIn("already exists", lines[0])
        self.assertEqual(project.requirements.read_bytes(), b"theirs")

    def test_usage_errors_exit_2(self):
        project = self.project()
        base = ("capture", "--plan-dir", project.plan)
        source = ("--request-file", project.request)
        for name, args in (("no source", (*base, "--abbrev", "ABC")),
                           ("standard input twice", (*base, "--abbrev", "ABC", "--request-file", "-", "--request-file", "-")),
                           ("one letter", (*base, "--abbrev", "A", *source)),
                           ("digit first", (*base, "--abbrev", "1AB", *source)),
                           ("too long", (*base, "--abbrev", "ABCDEFG", *source))):
            with self.subTest(name):
                self.assertEqual(project.run(*args)[0], 2)
        project.config = project.root / "none.yaml"
        self.assertEqual(project.capture()[0], 2)

    def test_git_that_does_not_start_is_a_reason(self):
        project = self.project()
        with simulated_errors() as sim, mock.patch.object(
                rr.subprocess, "run", side_effect=sim.side_effect(OSError("no git here"))):
            code, lines = project.capture()
        self.assertEqual((code, lines[2]), (0, "base: . none (git failed: no git here)"))


class CaptureSourcesTest(ReviewCase):
    ITEM = "# Item\n\n## Summary\n\nIt fails.\n\n## Proposed Solution\n\nSecret.\n\n## Acceptance Criteria\n\n- Reads tabs\n"
    DESIGN = "# Design\n\n## Proposed Solution\n\n- Keep the flag\n"

    def test_mixed_sources_are_read_each_by_its_own_kind(self):
        project = self.project()
        item = project.write("docs/item.md", self.ITEM)
        design = project.root.parent / "design.md"
        design.write_bytes(self.DESIGN.encode())
        code, lines = project.capture(source=(
            "--item-file", item, "--request-file", project.request, "--design-file", design, "--request-file", item))
        self.assertEqual((code, lines[1]), (0, "items: 9"))
        text = project.requirements.read_bytes().decode()
        header = text.split(BEGIN.decode())[0].splitlines()
        self.assertEqual([line for line in header if line.startswith(("**Kind", "**Source"))], [
            "**Kind:** mixed", "**Source:** item `docs/item.md`", "**Source:** design `design.md`",
            "**Source:** request `request.md`", "**Source:** request `docs/item.md`"])
        self.assertNotIn(project.root.parent.as_posix(), text)
        items = ["Reads tabs", "Keep the flag", *ITEMS, "It fails.", "Secret.", "Reads tabs"]
        self.assertEqual(rr.requirement_items("mixed", text), items)
        project.write("src/app.py", "two\n")
        folder = project.packed()
        self.assertEqual((folder / "items.txt").read_text(encoding="utf-8"),
                         "".join(f"{n}. {text}\n" for n, text in enumerate(items, start=1)))
        self.assertEqual((folder / "task-statement.txt").read_bytes().decode(), (
            "# Item\n\n## Summary\n\nIt fails.\n\n## Acceptance Criteria\n\n- Reads tabs\n" + self.DESIGN + REQUEST + self.ITEM))

    def test_typed_text_stands_last_in_any_flag_order(self):
        project = self.project()
        config = rr.load_config(config_path=project.config)
        two = project.write("two.md", "- second item\n")
        one, design = project.write("one.md", "- first item\n"), project.write("design.md", "- a design\n")
        typed = ("request", b"- but skip the JSON export\n")
        given = [typed, ("item", one), ("design", design), ("item", two), ("request", b"- and hurry\n")]
        path, _lines = rr.capture(project.plan, "ABC", None, given, config)
        expected = ["first item", "second item", "a design", "but skip the JSON export", "and hurry"]
        self.assertEqual(rr.requirement_items("mixed", path.read_text(encoding="utf-8")), expected)
        with self.assertRaises(rr.CaptureRefused):  # the other request last is another decision
            rr.capture(project.plan, "ABC", None, [given[-1], *given[1:-1], typed], config)
        path.unlink()
        project.capture(source=("--request-file", project.request, "--item-file", one))
        text = path.read_text(encoding="utf-8")
        self.assertEqual(rr.requirement_items("mixed", text), ["first item", *ITEMS])
        # A copy from before this rule keeps its order, and the same call still finds it.
        header, item, request = text.split(BEGIN.decode())
        lines = header.splitlines(keepends=True)
        at = next(i for i, line in enumerate(lines) if line.startswith("**Source:**"))
        lines[at], lines[at + 1] = lines[at + 1], lines[at]
        old = BEGIN.decode().join(["".join(lines), request, item])
        path.write_bytes(old.encode())
        code, printed = project.capture(source=("--request-file", project.request, "--item-file", one))
        self.assertEqual((code, printed[0]), (0, f"exists: {path.as_posix()}"))
        self.assertEqual(path.read_bytes(), old.encode())

    def test_copy_with_other_line_ends_is_the_same_copy(self):
        for end in (b"\r\n", b"\r"):
            with self.subTest(end):
                project = self.project()
                project.capture()
                stored = project.requirements.read_bytes().replace(b"\n", end)
                project.requirements.write_bytes(stored)
                code, lines = project.capture()
                self.assertEqual((code, lines[0]), (0, f"exists: {project.requirements.as_posix()}"))
                self.assertEqual(project.run("add-request", "--copy", project.requirements, "--request-file", project.request),
                                 (0, ["nothing to add"]))
                self.assertEqual(project.requirements.read_bytes(), stored)
                project.request.write_bytes(REQUEST.replace("\n", "\r\n").encode())  # the source changed its line ends
                self.assertEqual(project.capture()[0], 0)
                self.assertEqual(project.requirements.read_bytes(), stored)

    def test_copy_in_the_old_format(self):
        old = "# Requirements\n\n**Kind:** {}\n**Base commit:** `.` none (no commit)\n\n" + BEGIN.decode() + self.ITEM
        self.assertEqual(rr.requirement_items("item", old.format("item")), ["Reads tabs"])
        self.assertEqual(rr.requirement_items("request", old.format("request")), ["It fails.", "Secret.", "Reads tabs"])

    def test_capture_in_process(self):
        project = self.project()
        config = rr.load_config(config_path=project.config)
        item = project.write("item.md", self.ITEM)
        path, lines = rr.capture(project.plan, "ABC", None, [("request", b"- typed\n"), ("item", item)], config, date="2026-01-02")
        self.assertEqual((path, lines[1]), (project.requirements, "items: 2"))
        self.assertIn("**Source:** request `typed request`\n", path.read_text(encoding="utf-8"))
        for kind, sources in (("mixed", [item]), (None, []), (None, [("other", item)])):
            with self.subTest(kind), self.assertRaises(ValueError):
                rr.capture(project.plan, "ABD", kind, sources, config)

    def test_design_of_the_session_is_refused(self):
        project = self.project()
        home = project.root.parent / "home"
        hidden = [home / ".claude" / "plans" / "deep" / "design.md", project.root / ".claude" / "plans" / "design.md",
                  home / "config" / "plans" / "design.md"]
        for path in hidden:
            path.parent.mkdir(parents=True)
            path.write_bytes(self.DESIGN.encode())
        chain = project.root.parent / "chain.md"
        chain.write_bytes(b"\xef\xbb\xbf\r\n" + PLAN_MODE_FIRST_LINE.format(chain="abc-1").encode() + b"\r\n\r\nThe design.\r\n")
        with mock.patch.object(Path, "home", return_value=home), \
                mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(home / "config")}):
            for path in (*hidden, chain):
                for flag in ("--design-file", "--request-file"):
                    with self.subTest(path.name, flag=flag):
                        self.assertEqual(project.capture(source=(flag, path))[1][0], (
                            f"refused source: {path.as_posix()}: it is a design that a session wrote, "
                            "so pass the person's own text"))
        self.assertFalse(project.requirements.exists())
        near = project.root.parent / ".claude" / "plans" / "theirs.md"  # another folder, and the chain line further down
        near.parent.mkdir(parents=True)
        near.write_bytes(self.DESIGN.encode() + PLAN_MODE_FIRST_LINE.format(chain="abc-1").encode())
        self.assertEqual(project.capture(source=("--design-file", near))[0], 0)

    def test_planwise_folder_named_claude_holds_no_session_design(self):
        project = self.project()
        shutil.move(project.planwise, project.root / ".claude")
        project.planwise = project.root / ".claude"
        project.config = project.planwise / "config.yaml"
        project.plan = project.planwise / "Plans" / "Sample"
        request = project.write(".claude/Plans/Sample/request.md", REQUEST)
        self.assertEqual(project.capture(source=("--design-file", request))[0], 0)

    def test_request_from_standard_input(self):
        project = self.project()
        body = "- L\u00e4dt \u20ac\r\n- zwei\n- letzte".encode()
        command = [sys.executable, "-B", str(PLUGIN / "scripts" / "release_review.py"), "capture", "--config", str(project.config),
                   "--plan-dir", str(project.plan), "--abbrev", "ABC", "--request-file", "-"]
        done = subprocess.run(command, input=b"\xef\xbb\xbf" + body, capture_output=True, check=False)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        header, text = project.requirements.read_bytes().split(BEGIN)
        self.assertEqual(text, body)
        self.assertIn(b"**Source:** request `typed request`\n", header)
        empty = subprocess.run([*command[:-3], "ABD", *command[-2:]], input=b"\r\n", capture_output=True, check=False)
        self.assertEqual((empty.returncode, empty.stdout.decode().replace("\r\n", "\n").strip()),(
            1, "refused source: typed request: it holds no text\nrefused: no source can be used (typed request)"))

    def test_switched_off(self):
        project = self.project()
        project.config.write_text("project:\n  name: sample\ncontext:\n  release_review: off\n", encoding="utf-8")
        self.assertEqual(project.capture(), (3, ["skipped: context.release_review is off"]))
        self.assertFalse(project.requirements.exists())
        config = rr.load_config(config_path=project.config)
        self.assertEqual(rr.capture(project.plan, "ABC", "request", [project.request], config),
                         (None, ["skipped: context.release_review is off"]))


class RepositoriesTest(ReviewCase):
    """The repositories that `--folder` finds, and the bases that `add-repo` adds."""

    def bases(self, project):
        text = project.requirements.read_text(encoding="utf-8")
        return [line.split("`")[1] for line in text.splitlines() if line.startswith("**Base commit:**")]

    def add(self, project, *args):
        return project.run("add-repo", "--copy", project.requirements, *args)

    def outside(self, project, name):
        folder = project.root.parent / name
        folder.mkdir()
        (folder / "x.py").write_text("x\n", encoding="utf-8")
        project.init(folder)
        return folder

    def test_folders_name_their_repositories(self):
        project = self.project(nested=True)
        kit = self.outside(project, "kit")
        lost = project.root.parent / "lost" / "deep"
        code, lines = project.capture(
            "--folder", project.root / "src", "--folder", project.root / "new" / "part", "--folder", project.root / "src/app.py",
            "--folder", project.nested / "sub" / "new.py", "--folder", project.nested, "--folder", kit / "x.py",
            "--folder", lost, "--folder", project.root / "ignored.txt")
        self.assertEqual((code, self.bases(project)), (0, [".", "libs/engine", "../kit", "../lost/deep", "ignored.txt"]), lines)
        self.assertEqual(lines[5], "base: ../lost/deep none (not a git repository)")
        self.assertEqual(lines[-2:], [
            f"note: {lost.as_posix()} is in no git repository, so the review cannot see it",
            f"note: {(project.root / 'ignored.txt').as_posix()} is ignored by git, so the review cannot see it"])
        self.assertEqual(self.add(project, "--folder", project.root / "ignored.txt"), (0, ["nothing was missing", lines[-1]]))
        (kit / "x.py").write_text("y\n", encoding="utf-8")
        self.assertIn("repo skipped: ignored.txt: no base commit was recorded (ignored by git)", project.packet()[1])
        folder = project.packed()
        self.assertEqual(json.loads((folder / "packet.json").read_text(encoding="utf-8"))["files"], ["kit/x.py"])
        self.assertNotIn("../", (folder / "packet.json").read_text(encoding="utf-8"))

    def test_project_in_a_larger_repository(self):
        project = self.project()
        top = project.root.parent
        shutil.rmtree(project.root / ".git", onexc=lambda _call, path, _exc: (Path(path).chmod(0o700), Path(path).unlink()))
        for name in ("shared/part/a.py", "shared/b.py", "other/c.py"):
            (top / name).parent.mkdir(parents=True, exist_ok=True)
            (top / name).write_text("one\n", encoding="utf-8")
        project.init(top)
        project.capture("--folder", project.root / "src", "--folder", top / "shared" / "part", "--folder", top / "shared")
        self.assertEqual(self.bases(project), [".", "../shared"])
        for name in ("shared/part/a.py", "shared/b.py", "other/c.py", "project/src/app.py"):
            (top / name).write_text("two\n", encoding="utf-8")
        files = json.loads((project.packed() / "packet.json").read_text(encoding="utf-8"))["files"]
        self.assertEqual(sorted(files), ["shared/b.py", "shared/part/a.py", "src/app.py"])

    def test_folder_beside_repo(self):
        project = self.project(nested=True)
        project.capture("--repo", project.nested, "--folder", project.nested / "core.py")
        self.assertEqual(self.bases(project), [".", "libs/engine"])

    def test_add_repo_changes_no_other_byte(self):
        for end in (b"\n", b"\r\n"):
            with self.subTest(end):
                project = self.project(nested=True)
                project.capture()
                before = project.requirements.read_bytes().replace(b"\n", end)
                project.requirements.write_bytes(before)
                project.write("src/app.py", "two\n")
                project.commit()
                head = project.age(project.nested)
                self.assertEqual(self.add(project, "--folder", project.nested / "core.py", "--folder", project.root / "src"),
                                 (0, [f"added: libs/engine {head}"]))
                line = f"**Base commit:** `libs/engine` {head}".encode() + end
                after = project.requirements.read_bytes()
                self.assertEqual(after.count(line), 1)
                self.assertEqual(after.replace(line, b""), before)
                self.assertEqual(self.bases(project), [".", "libs/engine"])
                self.assertEqual(self.add(project, "--folder", project.nested), (0, ["nothing was missing"]))
                self.assertEqual(project.requirements.read_bytes(), after)

    def test_add_repo_refuses_what_is_no_copy(self):
        project = self.project()
        name = project.requirements.as_posix()
        for data in (None, b"no begin line\n", b"\xff\xfe"):
            with self.subTest(data):
                if data is not None:
                    project.requirements.write_bytes(data)
                self.assertEqual(self.add(project, "--folder", project.root), (
                    1, [f"refused: {name} cannot be read as a requirements copy"]))

    def test_failed_write_keeps_the_copy(self):
        project = self.project(nested=True)
        project.capture()
        before = project.requirements.read_bytes()
        with simulated_errors() as sim, mock.patch.object(rr, "write_text_atomic", side_effect=sim.side_effect(OSError("held"))):
            self.assertEqual(self.add(project, "--folder", project.nested), (
                1, [f"refused: could not write {project.requirements.as_posix()}: held"]))
        self.assertEqual(project.requirements.read_bytes(), before)

    def test_refresh_moves_each_base(self):
        project = self.project(nested=True)
        project.capture("--folder", project.nested)
        gone = project.root.parent / "gone"
        text = project.requirements.read_text(encoding="utf-8")
        project.requirements.write_bytes(text.replace("\n\n<!--", f"\n**Base commit:** `../gone` {'1' * 40}\n\n<!--").encode())
        old = project.git("rev-parse", "HEAD")
        project.write("src/app.py", "two\n")
        project.commit()
        new = project.git("rev-parse", "HEAD")
        kit = self.outside(project, "kit")
        code, lines = self.add(project, "--refresh", "--folder", kit)
        self.assertEqual((code, lines), (0, [
            f"moved: . {old} -> {new}", f"added: ../kit {project.git('rev-parse', 'HEAD', repo=kit)}",
            "note: ../gone keeps its base, because the folder does not exist"]))
        self.assertFalse(gone.exists())
        self.assertEqual(self.bases(project), [".", "libs/engine", "../gone", "../kit"])
        self.assertEqual(self.add(project, "--refresh"), (0, [
            "nothing was missing", "note: ../gone keeps its base, because the folder does not exist"]))

    def packet_files(self, project):
        return sorted(json.loads((project.packed() / "packet.json").read_text(encoding="utf-8"))["files"])

    def larger(self, project):
        """The project as a part of a larger repository. Returns the top folder."""
        shutil.rmtree(project.root / ".git", onexc=lambda _call, path, _exc: (Path(path).chmod(0o700), Path(path).unlink()))
        top = project.root.parent
        for name in ("package.json", "other.json", "shared/b.py"):
            (top / name).parent.mkdir(exist_ok=True)
            (top / name).write_text("one\n", encoding="utf-8")
        project.init(top)
        return top

    def test_repository_without_a_commit_is_reviewed_whole(self):
        project = self.project()
        young = project.root.parent / "young"
        young.mkdir()
        project.git("init", "-q", repo=young)
        code, lines = project.capture("--folder", young)
        self.assertEqual((code, lines[3]), (0, f"base: ../young {EMPTY_TREE}"))
        (young / "a.py").write_text("a\n", encoding="utf-8")
        self.assertEqual(self.packet_files(project), ["young/a.py"])  # still no commit
        project.init(young)
        (young / "b.py").write_text("b\n", encoding="utf-8")
        self.assertEqual(self.packet_files(project), ["young/a.py", "young/b.py"])

    def test_project_without_a_commit_is_reviewed_whole(self):
        project = self.project()
        shutil.rmtree(project.root / ".git", onexc=lambda _call, path, _exc: (Path(path).chmod(0o700), Path(path).unlink()))
        project.git("init", "-q")
        project.capture()
        self.assertEqual(self.packet_files(project), [".gitignore", "src/app.py", "src/old.py"])

    def test_known_names_of_the_empty_tree(self):
        project = self.project()
        for name, value in zip(("sha1", "sha256"), rr.EMPTY_TREES, strict=True):
            repo = project.root.parent / name
            repo.mkdir()
            project.git("init", "-q", f"--object-format={name}", repo=repo)
            self.assertEqual(rr._head_commit(repo), value)

    def test_add_repo_fills_a_base_that_was_none(self):
        for name, date in (("made after the capture", None), ("older", "2020-01-01T00:00:00Z")):
            with self.subTest(name):
                project = self.project()
                new = project.root.parent / "new"
                project.capture("--folder", new)
                project.start()
                before =project.requirements.read_bytes()
                self.assertEqual(self.add(project, "--folder", new)[1][0], "nothing was missing")
                new.mkdir()
                (new / "a.py").write_text("a\n", encoding="utf-8")
                with mock.patch.dict(os.environ, {"GIT_COMMITTER_DATE": date} if date else {}):
                    project.init(new)
                head = project.git("rev-parse", "HEAD", repo=new)
                base = head if date else EMPTY_TREE
                notes = [("note: ../new holds commits from before the capture, so its base is the current commit, "
                          "and work done before now is not reviewed")] if date else []
                self.assertEqual(self.add(project, "--folder", new), (0, [f"filled: ../new {base}", *notes]))
                recorded = f"{base} (guessed: {rr.ADDED_LATE})" if date else base  # so that the packet can say it too
                self.assertEqual(project.requirements.read_bytes(), before.replace(b"none (not a git repository)", recorded.encode()))
                (new / "b.py").write_text("b\n", encoding="utf-8")
                self.assertEqual(self.packet_files(project), ["new/b.py"] if date else ["new/a.py", "new/b.py"])

    def test_labels_from_a_worktree_lead_from_the_main_checkout(self):
        project = self.project()
        kit = self.outside(project, "kit")
        tree = project.root / ".claude" / "worktrees" / "one"
        project.git("worktree", "add", "-q", str(tree))
        main, project.root = project.root, tree
        project.planwise = tree / "planwise"
        project.plan, project.config = project.planwise / "Plans" / "Sample", project.planwise / "config.yaml"
        code, lines = project.capture("--folder", kit, "--folder", main / "src")
        self.assertEqual((code, self.bases(project)), (0, [".", "../kit"]), lines)
        (kit / "x.py").write_text("y\n", encoding="utf-8")
        project.write("src/app.py", "two\n")
        self.assertEqual(self.packet_files(project), ["kit/x.py", "src/app.py"])
        # A label that leads from the worktree itself, as an older copy can hold it.
        text = project.requirements.read_text(encoding="utf-8")
        wrong = Path(os.path.relpath(kit, tree)).as_posix()
        project.requirements.write_bytes(text.replace("`../kit`", f"`{wrong}`").encode())
        dead = f"note: {wrong} leads to no folder, so the review cannot see it. add-repo --refresh --folder corrects it"
        self.assertEqual(self.add(project, "--folder", tree)[1], ["nothing was missing", dead])
        self.assertEqual(self.add(project, "--refresh"), (0, [
            f"relabeled: {wrong} -> ../kit",
            "note: . holds uncommitted changes, and the review counts them as the plan's work: src/app.py",
            "note: ../kit holds uncommitted changes, and the review counts them as the plan's work: x.py"]))
        self.assertEqual(self.bases(project), [".", "../kit"])

    def test_refresh_corrects_a_dead_label_by_its_folder(self):
        project = self.project()
        project.capture()
        kit = self.outside(project, "kit")
        head = project.git("rev-parse", "HEAD", repo=kit)
        text = project.requirements.read_text(encoding="utf-8")
        project.requirements.write_bytes(text.replace("\n\n<!--", f"\n**Base commit:** `../../gone/kit` {head}\n\n<!--").encode())
        self.assertEqual(self.add(project, "--refresh", "--folder", kit), (0, ["relabeled: ../../gone/kit -> ../kit"]))
        self.assertEqual(self.bases(project), [".", "../kit"])

    def test_planned_folder_in_a_larger_repository(self):
        project = self.project()
        top = self.larger(project)
        head = project.git("rev-parse", "HEAD", repo=top)
        code, lines = project.capture("--folder", top / "newpkg", "--folder", top / "shared")
        self.assertEqual((code, lines[2:]), (0, [f"base: {label} {head}" for label in (".", "../newpkg", "../shared")]))
        project.write("src/app.py", "two\n")
        code, lines = project.packet()  # nobody built the folder yet
        self.assertEqual((code, lines[2], [line for line in lines if "skipped" in line]), (0, "files: 1", []))
        (top / "newpkg").mkdir()
        (top / "newpkg" / "a.py").write_text("a\n", encoding="utf-8")
        shutil.rmtree(top / "shared")
        self.assertEqual(self.packet_files(project), ["newpkg/a.py", "src/app.py", "top/shared/b.py"]
                         if top.name == "top" else ["newpkg/a.py", "src/app.py", f"{top.name}/shared/b.py"])

    def test_one_file_of_a_larger_repository(self):
        project = self.project()
        top = self.larger(project)
        project.capture("--folder", top / "package.json", "--folder", top / "planned.toml")
        self.assertEqual(self.bases(project), [".", "../package.json", "../planned.toml"])
        for name in ("package.json", "other.json", "shared/b.py", "loose.txt", "planned.toml"):
            (top / name).write_text("two\n", encoding="utf-8")
        folder = project.packed()
        manifest = json.loads((folder / "packet.json").read_text(encoding="utf-8"))
        self.assertEqual(sorted(name.rsplit("/", 1)[1] for name in manifest["files"]), ["package.json", "planned.toml"])
        cell = next(name for name in manifest["files"] if name.endswith("package.json"))
        rows = [f"| {n} | need | PARTIAL | {cell} | json | a gap |" for n in range(1, 5)]
        (folder / "review.md").write_text(report(rows), encoding="utf-8")
        self.assertIn("  paths: ../package.json", project.check(folder)[1])

    def test_repository_that_git_refuses_to_open(self):
        project = self.project()
        broken = project.root.parent / "broken"
        (broken / "src").mkdir(parents=True)
        (broken / ".git").write_text("garbage\n", encoding="utf-8")
        code, lines = project.capture("--folder", broken / "src")
        self.assertEqual((code, lines[3]), (0, "base: ../broken none (git failed: fatal: invalid gitfile format)"))
        self.assertIn(f"note: git cannot open the repository of {(broken / 'src').as_posix()} (fatal: invalid gitfile format: ", lines[4])
        self.assertNotIn(project.root.parent.as_posix(), project.requirements.read_text(encoding="utf-8"))
        project.write("src/app.py", "two\n")
        self.assertIn("repo skipped: ../broken: no base commit was recorded (git failed: fatal: invalid gitfile format)",
                      project.packet()[1])

    def test_folder_on_a_drive_that_does_not_exist(self):
        project = self.project()
        project.capture()
        gone = project.root.parent / "drive" / "x"
        if sys.platform == "win32":
            letter = next(letter for letter in "QRTUVWXYZ" if not Path(f"{letter}:/").exists())
            gone = Path(f"{letter}:/x")
        note = f"note: {gone.as_posix()} leads to no existing folder, so the review cannot see it"
        real = rr._near
        with mock.patch.object(rr, "_near", lambda path: None if path == gone else real(path)):
            self.assertEqual(self.add(project, "--folder", gone), (0, ["nothing was missing", note]))
            project.requirements.unlink()
            code, lines = project.capture("--folder", gone)
        self.assertEqual((code, lines[-1], self.bases(project)), (0, note, ["."]))
        self.assertIsNone(rr._near(gone) if sys.platform == "win32" else None)

    def test_git_that_fails_midway_is_no_crash(self):
        project = self.project(nested=True)
        new = project.root.parent / "new"
        project.capture("--folder", new)
        project.start()
        new.mkdir()
        (new / "a.py").write_text("a\n", encoding="utf-8")
        project.init(new)
        before = project.requirements.read_bytes()
        real = rr._git

        def failing(cwd, *args, **options):
            if args[0] in ("log", "check-ignore"):
                raise rr.GitFailed(f"git {args[0]} did not finish in 60 s")
            return real(cwd, *args, **options)

        with mock.patch.object(rr, "_git", failing):
            code, lines = self.add(project, "--folder", new / "a.py", "--folder", project.nested / "core.py")
        self.assertEqual((code, lines), (0, [
            f"added: libs/engine {project.git('rev-parse', 'HEAD', repo=project.nested)}",
            "note: ../new keeps its base, because git log did not finish in 60 s",
            "note: libs/engine has its current commit as base, and work done before now is not reviewed"]))
        with mock.patch.object(rr, "_git", failing):
            self.assertIn("repo skipped: ../new: git failed: git log did not finish in 60 s", project.packet()[1])
        self.assertIn(b"`../new` none (not a git repository)", project.requirements.read_bytes())
        self.assertNotEqual(project.requirements.read_bytes(), before)

    def add_request(self, project, *args):
        return project.run("add-request", "--copy", project.requirements, *args)

    def test_add_request_appends_blocks(self):
        today = rr._today()
        old = "# Requirements\n\n**Captured:** 2026-01-02\n**Kind:** request\n**Base commit:** `.` none (no commit)\n\n"
        for name, end in (("LF", "\n"), ("CRLF", "\r\n"), ("old format", "\n")):
            with self.subTest(name):
                project = self.project()
                project.capture()
                if name == "old format":
                    project.requirements.write_bytes(old.encode() + BEGIN + REQUEST.encode())
                before = project.requirements.read_bytes().replace(b"\n", end.encode())
                if name == "CRLF":
                    before = before.rstrip(b"\r\n")  # a source with no last line end
                project.requirements.write_bytes(before)
                item = project.write("item.md", "# Item\n\n## Summary\n\nno\n\n## Acceptance Criteria\n\n- Drop XML\n")
                late = project.root.parent / "late.md"
                late.write_bytes(b"- Add JSON\r\n")
                self.assertEqual(self.add_request(project, "--item-file", item, "--request-file", late), (
                    0, ["added: item item.md", "added: request late.md"]))
                after = project.requirements.read_bytes()
                for kind, source in (("item", "item.md"), ("request", "late.md")):
                    line = f"**Source:** {kind} `{source}` (added {today}){end}".encode()
                    self.assertEqual(after.count(line), 1)
                    after = after.replace(line, b"")
                gap = b"\n" if name == "CRLF" else b""
                self.assertEqual(after, before + gap + BEGIN + item.read_bytes() + BEGIN + late.read_bytes())
                again = project.requirements.read_bytes()
                self.assertEqual(self.add_request(project, "--request-file", late, "--item-file", item), (0, ["nothing to add"]))
                self.assertEqual(project.requirements.read_bytes(), again)
                text = again.decode()
                self.assertEqual(rr.requirement_items("request", text), [*ITEMS, "Drop XML", "Add JSON"])
                self.assertEqual(self.add_request(project, "--design-file", late)[1], ["added: design late.md"])

    def test_decision_taken_back_is_added_again(self):
        project = self.project()
        first, second = project.write("first.md", "- Use SQLite.\n"), project.write("second.md", "- Use Postgres.\n")
        project.capture(source=("--request-file", first))
        self.assertEqual(self.add_request(project, "--request-file", first), (0, ["nothing to add"]))
        for source in (second, first):
            self.assertEqual(self.add_request(project, "--request-file", source), (0, [f"added: request {source.name}"]))
            self.assertEqual(self.add_request(project, "--request-file", source), (0, ["nothing to add"]))

        def items():
            return rr.requirement_items("request", project.requirements.read_text(encoding="utf-8"))

        self.assertEqual(items(), ["Use SQLite.", "Use Postgres.", "Use SQLite."])
        # A call that starts with the last block adds the rest, and one that ends with it adds both.
        self.assertEqual(self.add_request(project, "--request-file", first, "--request-file", second)[1], ["added: request second.md"])
        self.assertEqual(self.add_request(project, "--request-file", first, "--request-file", second)[1], ["nothing to add"])
        self.assertEqual(self.add_request(project, "--request-file", second, "--request-file", first)[1], ["added: request first.md"])
        self.assertEqual(items()[-3:], ["Use SQLite.", "Use Postgres.", "Use SQLite."])

    def test_repository_that_the_plan_creates_is_reviewed_whole(self):
        for name, date in (("made after the capture", None), ("older", "2020-01-01T00:00:00Z")):
            with self.subTest(name):
                project = self.project()
                tool = project.root.parent / "tool"
                project.capture("--folder", tool / "src")
                project.start()
                self.assertEqual(self.bases(project), [".", "../tool/src"])
                for part in ("src", "docs"):
                    (tool / part).mkdir(parents=True)
                    (tool / part / "a.txt").write_text("a\n", encoding="utf-8")
                with mock.patch.dict(os.environ, {"GIT_COMMITTER_DATE": date} if date else {}):
                    project.init(tool)
                base = project.git("rev-parse", "HEAD", repo=tool) if date else EMPTY_TREE
                notes = [f"note: {label} holds commits from before the capture, so its base is the current commit, "
                         "and work done before now is not reviewed" for label in ("../tool/src", "../tool")] if date else []
                self.assertEqual(self.add(project, "--folder", tool / "src", "--folder", tool / "docs"), (0, [
                    f"filled: ../tool/src {base}", f"added: ../tool {base}", *notes]))
                for part in ("src", "docs"):
                    (tool / part / "b.txt").write_text("b\n", encoding="utf-8")
                folder = project.packed()
                parts = [name.split("/", 1)[1] for name in json.loads((folder / "packet.json").read_text(encoding="utf-8"))["files"]]
                expected = ["b.txt", "docs/b.txt"] if date else ["a.txt", "b.txt", "docs/a.txt", "docs/b.txt"]
                self.assertEqual(sorted(parts), expected)  # each file once, those of `src` below their own label

    def test_add_request_refusals(self):
        project = self.project()
        extra = project.write("extra.md", "- more\n")
        name = project.requirements.as_posix()
        self.assertEqual(self.add_request(project, "--request-file", extra), (
            1, [f"refused: {name} cannot be read as a requirements copy"]))
        project.capture()
        before = project.requirements.read_bytes()
        self.assertEqual(self.add_request(project)[0], 2)
        project.review.write_bytes(b"# Release Review\n\n**Counts:** DONE 4\n")
        self.assertEqual(self.add_request(project, "--request-file", extra), (
            1, [f"refused: {project.review.as_posix()} holds a finished review of the plan, so nothing can be added"]))
        project.review.unlink()
        with simulated_errors() as sim, mock.patch.object(rr, "write_text_atomic", side_effect=sim.side_effect(OSError("held"))):
            self.assertEqual(self.add_request(project, "--request-file", extra), (1, [f"refused: could not write {name}: held"]))
        self.assertEqual(project.requirements.read_bytes(), before)

    def test_supersede_an_unfinished_attempt(self):
        project = self.project()
        project.set_master(None)
        project.plan = project.planwise / "Plans" / "Plan-Build" / "Sample"
        path = project.requirements
        project.capture()
        for number in (1, 2):
            before = path.read_bytes()
            project.request.write_bytes(f"- text {number}\n".encode())
            old = project.plan / f"ABC-Requirements.superseded-{number}.md"
            code, lines = project.capture("--supersede")
            self.assertEqual((code, lines[0], lines[-1]), (0, f"wrote: {path.as_posix()}", f"superseded: {old.as_posix()}"))
            self.assertEqual(old.read_bytes(), before)
            self.assertTrue(path.read_bytes().endswith(project.request.read_bytes()))
        self.assertEqual(project.capture("--supersede")[1][0], f"exists: {path.as_posix()}")  # the same text needs no way
        project.request.write_bytes(b"- text 3\n")
        before = path.read_bytes()
        self.assertEqual(project.capture(), (1, [(
            f"refused: {path.as_posix()} already exists with another text and is an unfinished attempt, "
            "so run again with --supersede")]))
        with simulated_errors() as sim, self.assertRaises(OSError), \
                mock.patch.object(rr, "_create", side_effect=sim.side_effect(OSError("disk full"))):
            project.capture("--supersede")
        self.assertEqual(path.read_bytes(), before)
        other = (1, [(f"refused: {path.as_posix()} already exists with another text and belongs to another plan, "
                      "so choose another plan name")])
        broken_off = (1, [(
            f"refused: {path.as_posix()} already exists with another text beside the spec of a plan that was never built. "
            "For the same plan, keep the copy and add the new words with add-request. For another plan, choose another plan name")])
        for name, expected in (("ABC-build-manifest.json", other), ("spec.json", broken_off),
                               ("ABC-bodies-plan.md", broken_off), ("ABC-Master-Plan.md", other)):
            with self.subTest(name):
                (project.plan / name).write_text("{}", encoding="utf-8")
                self.assertEqual(project.capture("--supersede"), expected)
                self.assertEqual(project.capture(), expected)
                (project.plan / name).unlink()
        (project.planwise / "Plans" / "Sample" / "ABC-Master-Plan.md").write_text(
            master_plan("../Plan-Build/Sample/ABC-Requirements.md"), encoding="utf-8")
        self.assertEqual(project.capture("--supersede"), other)
        self.assertEqual(path.read_bytes(), before)

    def rendered(self, project):
        """The files of a plan that no session has started, as the plan build writes them."""
        from scaffold_plan import DEFAULT_TEMPLATES, render_all
        from test_plan_build import make_spec
        folder = project.planwise / "Plans" / "Orchard" / "Execution"
        for name, text in render_all(make_spec(), DEFAULT_TEMPLATES)[0].items():
            path = folder / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        return folder

    def test_refresh_refuses_a_plan_that_has_started(self):
        project = self.project()
        project.capture()
        project.set_master(None)  # the Discovery plan names no copy, so its state does not count
        folder = self.rendered(project)
        master = folder / "QZX-Master-Plan.md"
        text = master.read_text(encoding="utf-8")
        self.assertIn("\n**Requirements:** none", text)
        named = text.replace("\n**Requirements:** none", "\n**Requirements:** ../../Sample/ABC-Requirements.md", 1)
        master.write_text(named, encoding="utf-8")
        self.assertEqual(self.add(project, "--refresh"), (0, ["nothing was missing"]))
        for word in ("PLANNING", "REVIEWED", "APPROVED", "NEEDS_FIXES"):  # /planwise review writes the last three
            with self.subTest(word):
                master.write_text(named.replace("**Status:** READY_TO_EXECUTE", f"**Status:** {word}", 1), encoding="utf-8")
                self.assertEqual(self.add(project, "--refresh"), (0, ["nothing was missing"]))
        master.write_text(named, encoding="utf-8")
        recovery, orchestration = (min(folder.glob(f"*/*/*-{name}.md")) for name in ("Recovery", "Orchestration"))
        cases = (
            (master, "| \u23f3 NOT STARTED | - | - |", "| \u2705 COMPLETE | - | - |"),
            (recovery, "**Session Status:** NOT_STARTED", "**Session Status:** IN_PROGRESS"),
            (orchestration, "**Status:** PLANNED", "**Status:** BLOCKED"))
        for path, old, new in cases:
            with self.subTest(new):
                clean = path.read_text(encoding="utf-8")
                self.assertIn(old, clean)
                path.write_text(clean.replace(old, new, 1), encoding="utf-8")
                before = project.requirements.read_bytes()
                code, lines = self.add(project, "--refresh")
                self.assertEqual(code, 1, lines)
                self.assertTrue(lines[0].startswith(f"refused: the plan {master.as_posix()} has started ({path.name}: "), lines)
                self.assertEqual(project.requirements.read_bytes(), before)
                self.assertEqual(self.add(project, "--folder", project.root)[0], 0)  # adding stays allowed
                path.write_text(clean, encoding="utf-8")

    def test_status_of_the_master_plan_decides_only_without_session_files(self):
        """A planning that scaffolds sprint by sprint sets the Master Plan to IN_PROGRESS."""
        project = self.project()
        project.capture()
        project.set_master(None)
        folder = self.rendered(project)
        master = folder / "QZX-Master-Plan.md"
        text = master.read_text(encoding="utf-8")
        text = text.replace("\n**Requirements:** none", "\n**Requirements:** ../../Sample/ABC-Requirements.md", 1)
        text = text.replace("**Status:** READY_TO_EXECUTE",
                            "**Status:** IN_PROGRESS \u2014 Sprint-01 scaffolded; awaiting user review", 1)
        master.write_text(text, encoding="utf-8")
        self.assertEqual(self.add(project, "--refresh"), (0, ["nothing was missing"]))
        for path in folder.glob("Sprint-*"):  # a plan of one file has no other place
            shutil.rmtree(path)
        master.write_text(text.split("\n## ", 1)[0] + "\n", encoding="utf-8")
        before = project.requirements.read_bytes()
        code, lines = self.add(project, "--refresh")
        self.assertEqual((code, len(lines)), (1, 1), lines)
        self.assertIn("has started (QZX-Master-Plan.md: IN_PROGRESS", lines[0])
        self.assertEqual(project.requirements.read_bytes(), before)

    def test_repository_that_the_plan_created_gets_no_later_base(self):
        """Wherever it stands, and also when the copy named nothing near it."""
        for name in ("inside the project", "beside it", "in an ignored folder"):
            for date in (None, "2020-01-01T00:00:00Z"):
                with self.subTest(name, date=date):
                    project = self.project()
                    tool = {"inside the project": project.root / "tool", "beside it": project.root.parent / "tool",
                            "in an ignored folder": project.root / "libs" / "tool"}[name]
                    project.capture()
                    tool.mkdir(parents=True)
                    (tool / "a.py").write_text("a\n", encoding="utf-8")
                    project.init(tool)
                    head = project.age(tool) if date else project.git("rev-parse", "HEAD", repo=tool)
                    before = project.requirements.read_bytes()
                    label = "../tool" if name == "beside it" else tool.relative_to(project.root).as_posix()
                    self.assertEqual(self.add(project, "--folder", tool), (0, [f"added: {label} {head if date else EMPTY_TREE}"]))
                    if not date:
                        self.assertEqual(self.packet_files(project), ["tool/a.py" if name == "beside it" else f"{label}/a.py"])
                    project.requirements.write_bytes(before)
                    project.start()
                    self.assertEqual(self.add(project, "--folder", tool)[1][1:], [
                        f"note: {label} {rr.HEAD_AS_BASE}"] if date else [])

    def test_folder_beside_the_project_takes_the_start_commit_of_its_repository(self):
        project = self.project()
        top = self.larger(project)
        start = project.age(top)
        project.capture()
        (top / "shared/b.py").write_text("the work\n", encoding="utf-8")
        project.commit(top)
        project.start()
        self.assertEqual(self.add(project, "--folder", top / "shared", "--folder", top / "planned"),
                         (0, [f"added: ../shared {start}", f"added: ../planned {start}"]))
        self.assertEqual([name.split("/", 1)[1] for name in self.packet_files(project)], ["b.py"])

    def test_add_repo_without_flags_fills_what_is_none(self):
        project = self.project()
        shutil.move(project.root / ".git", project.root.parent / "old-git")
        code, lines = project.capture("--folder", project.root / "src")
        self.assertEqual((code, lines[2]), (0, "base: . none (not a git repository)"))
        self.assertEqual(self.add(project), (0, ["nothing was missing"]))
        project.init(project.root)
        before = project.requirements.read_bytes()
        code, lines = project.packet()  # the packet looks again, and leaves the copy alone
        self.assertEqual(code, 0, lines)
        self.assertIn(f"base: . {EMPTY_TREE} (the requirements file records none)", lines)
        self.assertEqual(self.packet_files(project), [".gitignore", "src/app.py", "src/old.py"])
        self.assertEqual(project.requirements.read_bytes(), before)
        self.assertEqual(self.add(project)[1][0], f"filled: . {EMPTY_TREE}")
        self.assertEqual(self.add(project), (0, ["nothing was missing"]))

    def test_nested_repository_that_only_the_main_checkout_holds(self):
        """Its label leads from a worktree to the main checkout, where the repository is."""
        project = self.project(nested=True)
        main, kit = project.root, project.nested
        tree = main / ".claude" / "worktrees" / "one"
        project.git("worktree", "add", "-q", str(tree))
        project.root, project.planwise = tree, tree / "planwise"
        project.plan, project.config = project.planwise / "Plans" / "Sample", project.planwise / "config.yaml"
        code, lines = project.capture("--folder", kit)
        self.assertEqual((code, self.bases(project)), (0, [".", "libs/engine"]), lines)
        self.assertEqual(self.add(project, "--folder", kit), (0, ["nothing was missing"]))
        (kit / "core.py").write_text("work\n", encoding="utf-8")
        self.assertEqual(self.packet_files(project), ["engine/core.py"])
        # A repository of the worktree itself wins, and so does a folder that the worktree deleted.
        layout = rr._Layout(tree)
        self.assertEqual(layout.folder("src"), tree / "src")
        shutil.rmtree(tree / "src")
        self.assertEqual(layout.folder("src"), tree / "src")
        (tree / "libs" / "engine").mkdir(parents=True)
        self.assertEqual(layout.folder("libs/engine"), tree / "libs" / "engine")

    def test_work_between_the_capture_and_the_start_is_no_work_of_the_plan(self):
        """The refresh at the start of the plan is the moment that later lookups compare with."""
        project = self.project(nested=True)
        project.capture()
        text = project.requirements.read_text(encoding="utf-8")
        text = re.sub(r"\*\*Captured:\*\* [^\r\n]*", "**Captured:** 2026-03-02 09:00:00 +0000", text)
        project.requirements.write_bytes(text.encode())
        with mock.patch.dict(os.environ, {"GIT_COMMITTER_DATE": "2026-03-03T09:00:00Z"}):
            kit = self.outside(project, "kit")
            project.write("libs/engine/core.py", "committed before the start\n")
            project.commit(project.nested)
        self.assertEqual(self.add(project, "--refresh"), (0, ["nothing was missing"]))
        head = project.git("rev-parse", "HEAD", repo=kit)
        project.start()
        project.write("src/app.py", "two\n")
        self.assertNotIn("libs/engine", "\n".join(project.packet()[1]))
        self.assertEqual(self.add(project, "--folder", kit)[1], [
            f"added: ../kit {head}", f"note: ../kit {rr.HEAD_AS_BASE}"])

    def test_second_refresh_moves_the_time_of_the_first(self):
        project = self.project()
        project.capture()
        for moment in ("2026-03-02 09:00:00 +0000", "2026-03-04 09:00:00 +0000"):
            with mock.patch.object(rr, "_now", return_value=moment):
                self.assertEqual(self.add(project, "--refresh"), (0, ["nothing was missing"]))
            times = [line for line in project.requirements.read_text(encoding="utf-8").splitlines() if line.startswith("**Refreshed:**")]
            self.assertEqual(times, [f"**Refreshed:** {moment}"])

    def test_refresh_of_a_folder_whose_first_file_is_a_submodule(self):
        project = self.project()
        top = self.larger(project)
        inner = top / "shared" / "aaa"
        inner.mkdir()
        (inner / "x.py").write_text("x\n", encoding="utf-8")
        project.init(inner)
        project.commit(top)  # git records the nested repository as a commit, as it does a submodule
        project.capture("--folder", top / "shared")
        old = project.git("rev-parse", "HEAD", repo=top)
        (top / "shared" / "b.py").write_text("somebody else\n", encoding="utf-8")
        project.commit(top)
        new = project.git("rev-parse", "HEAD", repo=top)
        self.assertEqual(self.add(project, "--refresh")[1][:2], [f"moved: {label} {old} -> {new}" for label in (".", "../shared")])

    def test_new_repository_with_a_second_worktree_is_compared_once(self):
        for name in ("libs", "vendor"):  # git ignores the first one
            with self.subTest(name):
                project = self.project()
                project.capture()
                kit = project.root / name / "z-kit"
                project.write(f"{name}/z-kit/a.py", "a\n")
                project.init(kit)
                project.git("worktree", "add", "-q", str(project.root / name / "a-tree"), repo=kit)
                files = self.packet_files(project)
                self.assertEqual([file for file in files if file.endswith("a.py")], [f"{name}/z-kit/a.py"], files)
                # Git shows a folder that it does not ignore as a nested repository, with a line of its own.
                self.assertEqual(len(files), 1 if name == "libs" else 2, files)

    def test_new_repository_behind_a_folder_link_has_its_real_path(self):
        """The search enters a Windows junction. It enters no symlink, so elsewhere it finds nothing."""
        for name in ("the main checkout", "a worktree"):
            with self.subTest(name):
                project = self.project()
                if name == "a worktree":
                    tree = project.root / ".claude" / "worktrees" / "one"
                    project.git("worktree", "add", "-q", str(tree))
                    project.root, project.planwise = tree, tree / "planwise"
                    project.plan, project.config = project.planwise / "Plans" / "Sample", project.planwise / "config.yaml"
                project.capture()
                text = re.sub(r"\*\*Captured:\*\* [^\r\n]*", "**Captured:** 2026-03-02 09:00:00 +0000",
                              project.requirements.read_text(encoding="utf-8"))
                project.requirements.write_bytes(text.encode())
                kit = project.temp.parent / "kit"
                kit.mkdir()
                (kit / "x.py").write_text("x\n", encoding="utf-8")
                project.init(kit)
                (project.root / "libs").mkdir()
                link_folder(kit, project.root / "libs" / "linked")
                found = os.name == "nt"
                expected = [*(["kit/x.py"] if found else []), "src/app.py"]
                project.write("src/app.py", "two\n")  # so the packet is never empty
                self.assertEqual(self.packet_files(project), expected)
                project.write("src/app.py", "one\n")
                self.assertEqual(self.add(project, "--refresh"), (0, [
                    f"added: ../kit {project.git('rev-parse', 'HEAD', repo=kit)}" if found else "nothing was missing"]))
                self.assertEqual(self.bases(project), [".", "../kit"] if found else ["."])
                (kit / "x.py").write_text("work\n", encoding="utf-8")
                project.write("src/app.py", "two\n")
                self.assertEqual(self.packet_files(project), expected)
                os.unlink(project.root / "libs" / "linked")  # the link only, before the cleanup walks the folder

    def test_link_to_a_compared_repository_is_no_change_of_the_project(self):
        project = self.project()
        project.capture()
        text = re.sub(r"\*\*Captured:\*\* [^\r\n]*", "**Captured:** 2026-03-02 09:00:00 +0000",
                      project.requirements.read_text(encoding="utf-8"))
        project.requirements.write_bytes(text.encode())
        kit = self.outside(project, "kit")
        (project.root / "vendor").mkdir()  # git does not ignore this one
        link_folder(kit, project.root / "vendor" / "linked")
        project.write("src/app.py", "two\n")
        if os.name == "nt":  # elsewhere the link is a symlink, which is a file of the project
            for name in ("the first packet", "after a refresh"):
                with self.subTest(name):
                    code, lines = project.packet()
                    self.assertEqual(code, 0, lines)
                    self.assertNotIn("vendor/linked", "\n".join(lines))
                    self.assertEqual(self.packet_files(project), ["kit/x.py", "src/app.py"])
                    self.assertNotIn("vendor/linked", "\n".join(self.add(project, "--refresh")[1]))
                    (kit / "x.py").write_text("work\n", encoding="utf-8")
        else:
            self.assertEqual(self.packet_files(project), ["src/app.py", "vendor/linked"])
        os.unlink(project.root / "vendor" / "linked")

    def test_link_in_the_place_of_tracked_files_hides_no_deletion(self):
        project = self.project()
        project.write("vendor/lib/core.py", "core\n")
        project.write("vendor/lib/gone.py", "gone\n")
        project.commit()
        project.capture()
        text = re.sub(r"\*\*Captured:\*\* [^\r\n]*", "**Captured:** 2026-03-02 09:00:00 +0000",
                      project.requirements.read_text(encoding="utf-8"))
        project.requirements.write_bytes(text.encode())
        kit = self.outside(project, "kit")
        project.git("rm", "-q", "-r", "vendor/lib")
        project.git("commit", "-q", "-m", "move the library out")
        (project.root / "vendor").mkdir(exist_ok=True)
        link = project.root / "vendor" / "lib"
        link_folder(kit, link)
        files = self.packet_files(project)
        os.unlink(link)
        self.assertLessEqual({"vendor/lib/core.py", "vendor/lib/gone.py"}, set(files))
        self.assertEqual("kit/x.py" in files, os.name == "nt")

    def test_two_links_to_one_changed_repository_give_one_line(self):
        project = self.project()
        kit = self.outside(project, "kit")
        project.age(kit)
        project.capture()
        (kit / "x.py").write_text("work\n", encoding="utf-8")
        project.write("src/app.py", "two\n")
        (project.root / "libs").mkdir()
        links = [project.root / "libs" / name for name in "ab"]
        for link in links:
            link_folder(kit, link)
        code, lines = project.packet()
        for link in links:
            os.unlink(link)
        self.assertEqual(code, 0, lines)
        self.assertEqual(len([line for line in lines if rr.IGNORED_REPO in line]), 1 if os.name == "nt" else 0, lines)

    def test_label_of_a_main_repository_that_the_worktree_has_too(self):
        """The short label would lead to the repository of the worktree."""
        project = self.project(nested=True)
        tree = project.root / ".claude" / "worktrees" / "one"
        project.git("worktree", "add", "-q", str(tree))
        layout = rr._Layout(tree)
        self.assertEqual(layout.label(project.nested), "libs/engine")
        (tree / "libs" / "engine").mkdir(parents=True)
        project.git("init", "-q", repo=tree / "libs" / "engine")
        layout = rr._Layout(tree)
        self.assertEqual(layout.label(tree / "libs" / "engine"), "libs/engine")
        self.assertEqual(layout.label(project.nested), project.nested.as_posix())
        self.assertEqual(layout.folder(layout.label(project.nested)), project.nested)

    def test_folder_that_nobody_may_enter_stops_nothing(self):
        """A container can own a folder below an ignored one, and a stat in it is refused."""
        for name in ("a repository", "no repository yet"):
            with self.subTest(name):
                project = self.project()
                if name == "no repository yet":
                    shutil.move(project.root / ".git", project.root.parent / "old-git")
                project.write("libs/data/pg/base.db", "rows\n")
                project.capture()
                with locked_folder(project.root / "libs" / "data" / "pg"):
                    self.assertEqual(self.add(project, "--refresh")[0], 0)
                    if name == "a repository":
                        project.write("src/app.py", "two\n")
                        self.assertEqual(self.packet_files(project), ["src/app.py"])

    def test_refresh_in_a_worktree_without_the_nested_repository(self):
        for name in ("no folder", "an empty folder"):
            with self.subTest(name):
                project = self.project(nested=True)
                project.capture("--folder", project.nested)
                kit, old = (project.git("rev-parse", "HEAD", repo=repo) for repo in (project.nested, project.root))
                project.commit()
                tree = project.root / ".claude" / "worktrees" / "one"
                project.git("worktree", "add", "-q", str(tree))
                new = project.git("rev-parse", "HEAD")
                project.root, project.planwise = tree, tree / "planwise"
                project.plan, project.config = project.planwise / "Plans" / "Sample", project.planwise / "config.yaml"
                if name == "an empty folder":
                    (tree / "libs" / "engine").mkdir(parents=True)
                # Without a folder of its own, the label leads to the repository of the main checkout.
                self.assertEqual(self.add(project, "--refresh"), (0, [f"moved: . {old} -> {new}", *(
                    ["note: libs/engine keeps its base, because git finds another repository there"] if name == "an empty folder" else [])]))
                self.assertIn(f"**Base commit:** `libs/engine` {kit}", project.requirements.read_text(encoding="utf-8"))

    def test_refresh_moves_a_part_of_a_larger_repository(self):
        project = self.project()
        top = self.larger(project)
        project.capture("--folder", top / "shared")
        old = project.git("rev-parse", "HEAD", repo=top)
        (top / "shared/b.py").write_text("two\n", encoding="utf-8")
        project.commit(top)
        new = project.git("rev-parse", "HEAD", repo=top)
        self.assertEqual(self.add(project, "--refresh")[1][:2], [f"moved: {label} {old} -> {new}" for label in (".", "../shared")])

    def test_ignored_folders(self):
        project = self.project()
        project.write("build/kept.py", "one\n")
        project.commit()
        project.write(".gitignore", "libs/\nbuild/\n")
        project.commit()
        head = project.git("rev-parse", "HEAD")
        code, lines = project.capture("--folder", project.root / "libs", "--folder", project.root / "libs/deep",
                                      "--folder", project.root / "build")
        self.assertEqual((code, lines[2:4]), (0, [f"base: . {head}", "base: libs none (ignored by git)"]))
        self.assertEqual(lines[4:], [  # `libs` does not exist yet, and git tracks a file in `build`
            *(f"note: {(project.root / name).as_posix()} is ignored by git, so the review cannot see it" for name in ("libs", "libs/deep")),
            f"note: git ignores new files in {(project.root / 'build').as_posix()}, so the review cannot see them"])
        project.write("libs/a.py", "a\n")
        project.write("build/kept.py", "two\n")
        self.assertEqual(self.add(project), (0, ["nothing was missing"]))
        code, lines = project.packet()
        self.assertEqual((code, lines[4:]), (0, ["repo skipped: libs: no base commit was recorded (ignored by git)"]))
        self.assertEqual(self.packet_files(project), ["build/kept.py"])
        project.git("add", "-f", "libs/a.py")  # tracked after all, so its diff must not get lost
        self.assertEqual(self.packet_files(project), ["build/kept.py", "libs/a.py"])

    def test_ignored_folder_with_a_tracked_file_in_a_larger_repository(self):
        project = self.project()
        top = self.larger(project)
        (top / ".gitignore").write_text("shared/\n", encoding="utf-8")  # git tracks shared/b.py already
        project.commit(top)
        code, lines = project.capture("--folder", top / "shared")
        head = project.git("rev-parse", "HEAD", repo=top)
        self.assertEqual((code, lines[2:4]), (0, [f"base: . {head}", f"base: ../shared {head}"]))
        (top / "shared/b.py").write_text("two\n", encoding="utf-8")
        project.write("src/app.py", "two\n")
        code, lines = project.packet()
        self.assertEqual((code, [line for line in lines if "skipped" in line]), (0, []), lines)
        self.assertEqual(self.packet_files(project), ["shared/b.py", "src/app.py"])

    def test_refresh_names_the_uncommitted_changes(self):
        project = self.project(nested=True)
        project.capture("--folder", project.nested)
        project.write("planwise/Plans/Sample/notes.md", "a plan file\n")
        project.write("ignored.txt", "ignored\n")
        self.assertEqual(self.add(project, "--refresh"), (0, ["nothing was missing"]))
        project.write("libs/engine/core.py", "two\n")
        for number in range(6):
            project.write(f"src/new{number}.py", "new\n")
        project.write("src/app.py", "two\n")
        index = (project.root / ".git" / "index").read_bytes()
        text = "holds uncommitted changes, and the review counts them as the plan's work:"
        self.assertEqual(self.add(project, "--refresh"), (0, [
            "nothing was missing",
            f"note: . {text} src/app.py, src/new0.py, src/new1.py, src/new2.py, src/new3.py and 2 more",
            f"note: libs/engine {text} core.py"]))
        self.assertEqual((project.root / ".git" / "index").read_bytes(), index)
        self.assertEqual(self.add(project), (0, ["nothing was missing"]))
        with simulated_errors() as sim, mock.patch.object(
                rr.tempfile, "TemporaryDirectory", side_effect=sim.side_effect(OSError("disk full"))):
            self.assertEqual(self.add(project, "--refresh")[1][-1],
                             "note: the uncommitted changes cannot be read, because disk full")


# ---------------------------------------------------------------- lock


class LockTest(ReviewCase):
    """Commands on one copy, in processes of their own."""

    HOLDER = ("import sys, time; from pathlib import Path; sys.path.insert(0, sys.argv[1]); sys.dont_write_bytecode = True\n"
              "import release_review as rr\n"
              "with rr._locked(Path(sys.argv[2])):\n"
              "    print('held', flush=True)\n"
              "    time.sleep(120)\n")

    def command(self, project, name, *args):
        return [sys.executable, "-B", str(PLUGIN / "scripts" / "release_review.py"), name, "--config", str(project.config),
                *map(str, args)]

    def spawn(self, command):
        child = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.addCleanup(child.stdout.close)
        self.addCleanup(child.wait)
        self.addCleanup(child.kill)
        return child

    def outputs(self, commands):
        """The output of each command. They all start before one is awaited."""
        outputs = []
        for child in [self.spawn(command) for command in commands]:
            outputs.append(child.communicate(timeout=100)[0].decode())
            self.assertEqual(child.returncode, 0, outputs[-1])
        return outputs

    def names(self, project):
        return sorted(path.name for path in project.plan.iterdir())

    def test_additions_at_the_same_time_lose_nothing(self):
        project = self.project()
        project.capture()
        before = self.names(project)
        words = [f"Word number {number}" for number in range(6)]
        commands = []
        for number, text in enumerate(words):
            source = project.root.parent / f"late{number}.md"
            source.write_text(f"- {text}\n", encoding="utf-8")
            commands.append(self.command(project, "add-request", "--copy", project.requirements, "--request-file", source))
            folder = project.root.parent / f"new{number}"
            commands.append(self.command(project, "add-repo", "--copy", project.requirements, "--folder", folder))
        self.outputs(commands)
        text = project.requirements.read_text(encoding="utf-8")
        self.assertEqual(sorted(rr.requirement_items("request", text)[4:]), words)
        self.assertEqual(sorted(re.findall(r"`\.\./(new[0-9])`", text)), [f"new{number}" for number in range(6)])
        self.assertEqual(self.names(project), before)

    def test_captures_at_the_same_time_write_one_copy(self):
        project = self.project()
        project.plan = project.plan / "new"  # no call finds the folder
        call = self.command(project, "capture", "--plan-dir", project.plan, "--abbrev", "ABC", "--request-file", project.request)
        verbs = sorted(output.split(":", 1)[0] for output in self.outputs([call] * 6))
        self.assertEqual(verbs, ["exists"] * 5 + ["wrote"])
        self.assertEqual(self.names(project), ["ABC-Requirements.md"])

    def test_wait_ends_with_a_refusal_and_a_crash_frees_the_lock(self):
        project = self.project()
        project.capture()
        extra = project.write("extra.md", "- more\n")
        before = project.requirements.read_bytes()
        child = self.spawn([sys.executable, "-B", "-c", self.HOLDER, str(PLUGIN / "scripts"), str(project.requirements)])
        self.assertEqual(child.stdout.readline().strip(), b"held")
        refused = (1, [(f"refused: another command works on {project.requirements.as_posix()} and did not end in 1 s, "
                        "so nothing was written. Run again")])
        with mock.patch.object(rr, "LOCK_WAIT", 1):
            for args in (("add-request", "--copy", project.requirements, "--request-file", extra),
                         ("add-repo", "--copy", project.requirements, "--folder", project.root),
                         ("capture", "--plan-dir", project.plan, "--abbrev", "ABC", "--request-file", extra)):
                with self.subTest(args[0]):
                    self.assertEqual(project.run(*args), refused)
        self.assertEqual(project.requirements.read_bytes(), before)
        child.kill()
        child.wait()
        self.assertIn("ABC-Requirements.md.lock", self.names(project))
        with mock.patch.object(rr, "LOCK_WAIT", 5):  # the system can need a moment after the end of a process
            self.assertEqual(project.run("add-request", "--copy", project.requirements, "--request-file", extra),
                             (0, ["added: request extra.md"]))
        self.assertNotIn("ABC-Requirements.md.lock", self.names(project))

    def test_lock_that_cannot_be_taken_leaves_nothing(self):
        project = self.project()
        project.plan = project.plan / "new" / "deep"
        name = project.requirements.as_posix()
        for error, count in ((OSError("broken disk"), 1), (PermissionError("denied"), rr.LOCK_REFUSALS)):
            with self.subTest(error), simulated_errors(expect=count) as sim, mock.patch.object(rr, "LOCK_PAUSE", 0), \
                    mock.patch.object(rr, "_try_lock", side_effect=sim.side_effect(error)):
                self.assertEqual(project.capture(), (1, [f"refused: could not lock {name}: {error}"]))
                self.assertFalse(project.plan.parent.exists())


class LaterBaseTest(ReviewCase):
    """What a packet holds of a repository whose base the capture could not record."""

    def add(self, project, *args):
        return project.run("add-repo", "--copy", project.requirements, *args)

    def manifest(self, project):
        return json.loads((project.packed() / "packet.json").read_text(encoding="utf-8"))

    def test_planned_part_of_a_new_repository_brings_the_whole_one(self):
        for name in ("beside the project", "below an ignored folder"):
            with self.subTest(name):
                project = self.project()
                tool = project.root.parent / "tool" if name == "beside the project" else project.root / "libs" / "tool"
                label, place = ("../tool", "tool") if name == "beside the project" else ("libs/tool", "libs/tool")
                project.capture("--folder", tool / "src")
                (tool / "src").mkdir(parents=True)
                for file in ("src/a.py", "README.md"):
                    (tool / file).write_text("new\n", encoding="utf-8")
                project.init(tool)
                code, lines = project.packet()
                self.assertEqual(code, 0, lines)
                self.assertIn(f"base: {label} {EMPTY_TREE} (the requirements file records none)", lines)
                self.assertEqual(self.manifest(project)["files"], [f"{place}/README.md", f"{place}/src/a.py"])
                self.assertEqual(self.add(project), (0, [f"filled: {label}/src {EMPTY_TREE}", f"added: {label} {EMPTY_TREE}"]))
                self.assertEqual(sorted(path.rsplit("/", 1)[1] for path in self.manifest(project)["files"]), ["README.md", "a.py"])

    def test_refresh_when_the_recorded_commit_of_the_project_is_gone(self):
        project = self.project()
        top = project.root.parent
        shutil.move(project.root / ".git", top / ".git")  # the project is a part of its repository
        project.git("add", "--all", repo=project.root)
        project.git("commit", "-q", "-m", "moved", repo=project.root)
        project.capture()
        project.set_base("1" * 40)
        head = project.git("rev-parse", "HEAD")
        self.assertEqual(self.add(project, "--refresh")[1][0], f"moved: . {'1' * 40} -> {head}")
        project.write("src/app.py", "two\n")
        self.assertEqual(project.packet()[0], 0)

    def test_refresh_moves_each_part_of_a_repository_that_had_no_commit(self):
        project = self.project()
        top = project.root.parent
        shutil.move(project.root / ".git", top / "old-git")
        (top / "shared").mkdir()
        (top / "shared" / "b.py").write_text("old code\n", encoding="utf-8")
        project.git("init", "-q", repo=top)
        project.capture("--folder", top / "shared")
        project.init(top)
        head = project.git("rev-parse", "HEAD", repo=top)
        self.assertEqual(self.add(project, "--refresh")[1][:2], [
            f"moved: . {EMPTY_TREE} -> {head}", f"moved: ../shared {EMPTY_TREE} -> {head}"])

    def test_candidate_block_holds_the_fenced_words(self):
        project = self.project()
        project.request.write_bytes(b"The output is:\n\n```\nname: x\n  size: 2\n```\n\n~~~\n" + b"long " * 400 + b"\n~~~\n")
        project.ready()
        folder = project.packed()
        self.assertEqual((folder / "items.txt").read_text(encoding="utf-8"),
                         f"1. The output is: {FENCE.format(2)} {FENCE.format(1)}\n")
        (folder / "review.md").write_text(report(["| 1 | Output | MISSING | - | - | nothing prints |"]), encoding="utf-8")
        code, lines = project.check(folder)
        self.assertEqual(code, 0, lines)
        cut = "(cut here, the whole text is in planwise/Plans/Sample/ABC-Requirements.md)]"
        claim, acceptance = (next(line for line in lines if line.startswith(f"  {key}: ")) for key in ("claim", "acceptance"))
        self.assertTrue(claim.startswith(
            "  claim: Requirement 1 is MISSING: nothing prints (it asks for [fenced text: name: x size: 2] [fenced text: long "), claim)
        self.assertTrue(acceptance.startswith(
            "  acceptance: (1) Requirement 1 holds: The output is: [fenced text: name: x size: 2] [fenced text: long "), acceptance)
        for line in (claim, acceptance):
            self.assertTrue(line.endswith((cut, f"{cut})")), line)
            self.assertLess(len(line), 2 * rr.FENCE_SHOWN)
            self.assertNotIn("task-statement.txt", line)

    def test_words_in_a_fence_bind_the_packet(self):
        project = self.project()
        project.request.write_bytes(b"It prints:\n```\nyes\n```\n")
        folder = project.ready().packed()
        project.requirements.write_bytes(project.requirements.read_bytes().replace(b"yes", b"no!"))
        self.assertEqual(project.check(folder)[1][0], "refused: the packet was built for another plan or for other requirements")

    def test_system_without_locks_runs_with_a_note(self):
        project = self.project()
        extra = project.write("extra.md", "- more\n")
        note = f"note: this system offers no lock for {project.requirements.as_posix()}, so run no other command on it at the same time"
        for code in (errno.ENOLCK, errno.ENOSYS, errno.EOPNOTSUPP, errno.EINVAL):
            with self.subTest(errno.errorcode[code]), simulated_errors(expect=3) as sim, mock.patch.object(
                    rr, "_try_lock", side_effect=sim.side_effect(OSError(code, "no locks"))):
                project.requirements.unlink(missing_ok=True)
                for result in (project.capture(), self.add(project, "--folder", project.root),
                               project.run("add-request", "--copy", project.requirements, "--request-file", extra)):
                    self.assertEqual((result[0], result[1].count(note), result[1][-1]), (0, 1, note), result)
                self.assertEqual(sorted(path.name for path in project.plan.iterdir()), ["ABC-Master-Plan.md", "ABC-Requirements.md"])

    def test_guessed_base_is_no_skipped_repository(self):
        project = self.project()
        tool = project.root.parent / "tool"
        project.capture("--folder", tool)
        tool.mkdir()
        (tool / "a.py").write_text("a\n", encoding="utf-8")
        project.init(tool)
        project.age(tool)
        (tool / "a.py").write_text("b\n", encoding="utf-8")
        why = ("it holds commits from before the capture, so its base is the current commit, "
               "and work done before now is not reviewed")
        code, lines = project.packet()
        self.assertEqual((code, lines[-1]), (0, f"base guessed: tool: {why}"), lines)
        folder = Path(lines[0].removeprefix("packet: "))
        manifest = json.loads((folder / "packet.json").read_text(encoding="utf-8"))
        self.assertEqual((manifest["guessed_bases"], manifest["skipped_repos"]), ([{"repo": "tool", "why": why}], []))
        rows = [f"| {n} | need | PARTIAL | - | - | earlier commits of `tool` are not seen |" for n in range(1, 5)]
        (folder / "review.md").write_text(report(rows), encoding="utf-8")
        real = rr._git

        def failing(cwd, *args, **options):
            if args[0] == "log":
                raise rr.GitFailed("git log did not finish in 60 s")
            return real(cwd, *args, **options)

        with mock.patch.object(rr, "_git", failing):
            code, lines = project.check(folder)
        self.assertEqual((code, lines[0]), (4, (
            "refused: the change could not be compared again (../tool: git failed: git log did not finish in 60 s), "
            "so run check again on the same packet")))
        project.commit(tool)  # the current commit moves, and the content stays
        code, lines = project.check(folder)
        self.assertEqual(code, 0, lines)
        self.assertIn("  paths: ../tool", lines)
        self.assertIn(f"**Base guessed:** tool: {why}\n", project.review.read_text(encoding="utf-8"))

    def part_of_a_larger_repository(self):
        """(the project, the top folder of the repository that holds it and `shared` and `other`)."""
        project = self.project()
        top = project.root.parent
        shutil.move(project.root / ".git", top / ".git")
        for name in ("shared", "other"):
            (top / name).mkdir()
            (top / name / "a.py").write_text("one\n", encoding="utf-8")
        (top / ".gitignore").write_text("*.log\n", encoding="utf-8")
        project.commit()
        return project, top

    def test_change_outside_the_named_folders_is_a_skipped_repository(self):
        project, top = self.part_of_a_larger_repository()
        project.capture()
        project.write("src/app.py", "two\n")
        project.write("planwise/Plans/Sample/notes.md", "a plan file\n")
        (top / "other" / "a.py").write_text("committed by somebody\n", encoding="utf-8")
        project.git("commit", "-q", "-m", "other work", "--", "../other/a.py")
        for number in range(5):
            (top / "shared" / f"new{number}.py").write_text("new\n", encoding="utf-8")
        (top / "shared" / "run.log").write_text("ignored\n", encoding="utf-8")
        code, lines = project.packet()
        reason = "1 files changed there since the base, such as other/a.py, and 5 untracked files may be older"
        self.assertEqual((code, lines[2], lines[4:]), (0, "files: 1", [f"repo skipped: .. outside the named folders: {reason}"]))
        folder = Path(lines[0].removeprefix("packet: "))
        name = f"{top.name} outside the named folders"
        manifest = json.loads((folder / "packet.json").read_text(encoding="utf-8"))
        self.assertEqual((manifest["files"], manifest["skipped_repos"]), (["src/app.py"], [{"label": name, "reason": reason}]))
        self.assertNotIn("somebody", (folder / "candidate.diff").read_text(encoding="utf-8"))
        rows = [f"| {n} | need | PARTIAL | - | - | may be in `{name}` |" for n in range(1, 5)]
        (folder / "review.md").write_text(report(rows), encoding="utf-8")
        (top / "other" / "later.py").write_text("later\n", encoding="utf-8")  # outdates nothing
        code, lines = project.check(folder)
        self.assertEqual(code, 0, lines)
        self.assertIn(f"(not reviewed in {name})", "\n".join(lines))

    def test_no_change_outside_the_named_folders_adds_no_line(self):
        project, top = self.part_of_a_larger_repository()
        project.capture()
        project.write("src/app.py", "two\n")
        code, lines = project.packet()
        self.assertEqual((code, lines[2], lines[4:]), (0, "files: 1", []))
        (top / "other" / "mine.txt").write_text("old notes\n", encoding="utf-8")  # untracked, which proves no change
        code, lines = project.packet()
        self.assertEqual((code, lines[2], lines[4:]), (0, "files: 1", []))
        (top / "other" / "mine.txt").unlink()
        (top / "other" / "a.py").write_text("two\n", encoding="utf-8")
        self.assertEqual(project.packet()[1][4:], [
            ("repo skipped: .. outside the named folders: 1 files changed there since the base, such as other/a.py, "
             "and no folder named them")])

    def test_folder_with_its_own_base_is_not_outside(self):
        project, top = self.part_of_a_larger_repository()
        project.capture("--folder", top / "shared")
        (top / "shared" / "a.py").write_text("two\n", encoding="utf-8")
        code, lines = project.packet()
        self.assertEqual((code, lines[2], lines[5:]), (0, "files: 1", []))

    def test_git_failure_outside_the_named_folders_is_a_reason(self):
        project, top = self.part_of_a_larger_repository()
        project.capture()
        project.write("src/app.py", "two\n")
        real = rr._git

        def failing(cwd, *args, **options):
            if cwd == top and args[0] == "add":
                raise rr.GitFailed("git add did not finish in 60 s")
            return real(cwd, *args, **options)

        with mock.patch.object(rr, "_git", failing):
            code, lines = project.packet()
        self.assertEqual((code, lines[4:]), (0, [
            ("repo skipped: .. outside the named folders: nobody knows what changed there since the base "
             "(git failed: git add did not finish in 60 s)")]))

    IGNORED_REPO = "git ignores this nested repository, it changed since the capture, and no folder named it"

    def test_ignored_nested_repository_that_changed_has_a_line(self):
        project = self.project(nested=True)
        deep, deeper = project.root / "libs" / "a" / "b" / "c", project.root / "libs" / "a" / "b" / "d" / "e"
        for repo in (deep, deeper):
            repo.mkdir(parents=True)
            (repo / "x.py").write_text("x\n", encoding="utf-8")
            project.init(repo)
            project.age(repo)
        project.git("worktree", "add", "-q", str(project.root / "libs" / "tree"))  # the project itself, once more
        project.capture()
        project.write("src/app.py", "two\n")
        self.assertEqual(project.packet()[1][4:], [])  # nothing changed in them
        project.write("libs/engine/core.py", "work\n")
        project.commit(project.nested)
        for repo in (deep, deeper):  # three and four levels below `libs`
            (repo / "x.py").write_text("work\n", encoding="utf-8")
        code, lines = project.packet()
        self.assertEqual((code, lines[4:]), (0, [f"repo skipped: {name}: {self.IGNORED_REPO}" for name in ("libs/engine", "libs/a/b/c")]))
        manifest = json.loads((Path(lines[0].removeprefix("packet: ")) / "packet.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["skipped_repos"][0], {"label": "libs/engine", "reason": self.IGNORED_REPO})
        self.add(project, "--folder", project.nested)  # a base covers it now
        self.assertNotIn("libs/engine: git ignores", "\n".join(project.packet()[1]))
        with mock.patch.object(rr, "NESTED_ENTRIES", 2):
            self.assertEqual(project.packet()[1][-1], (
                "note: the search for nested repositories in the ignored folders of . stopped after 2 entries, "
                "so one can be missing here"))

    def test_unnamed_repository_that_the_plan_created_is_compared(self):
        project = self.project()
        project.capture("--folder", project.root / "svc" / "api" / "src")  # planned inside the project
        for place in ("svc/api", "libs/tool"):
            project.write(f"{place}/src/a.py", "new\n")
            project.init(project.root / place)
        code, lines = project.packet()
        self.assertEqual((code, lines[2], lines[4:]), (0, "files: 2", [
            f"base: {place} {EMPTY_TREE} (the requirements file records none)" for place in ("svc/api", "libs/tool")]))
        folder = Path(lines[0].removeprefix("packet: "))
        self.assertEqual(json.loads((folder / "packet.json").read_text(encoding="utf-8"))["files"],
                         ["svc/api/src/a.py", "libs/tool/src/a.py"])
        (folder / "review.md").write_text(report([f"| {n} | need | MISSING | - | - | nothing |" for n in range(1, 5)]), encoding="utf-8")
        self.assertEqual(project.check(folder)[0], 0)

    def test_folder_that_held_files_before_it_had_a_repository(self):
        project = self.project()
        shutil.move(project.root / ".git", project.root.parent / "old-git")
        project.capture()
        note = "note: . is no git repository yet and holds 3 files, and the review counts them as the plan's work"
        for _call in range(2):
            self.assertEqual(self.add(project, "--refresh"), (0, ["nothing was missing", note]))
        self.assertIn("**Base commit:** `.` none (not a git repository; it held 3 files at the start)\n",
                      project.requirements.read_text(encoding="utf-8"))
        project.start()
        project.init(project.root)
        why = "was no git repository at the start and held 3 files, and the review counts them as the plan's work"
        self.assertEqual(project.packet()[1][-1], f"base guessed: .: it {why}")
        self.assertEqual(self.add(project), (0, [f"filled: . {EMPTY_TREE}", f"note: . {why}"]))
        code, lines = project.packet()
        self.assertEqual((code, lines[-2:]), (0, [f"base: . {EMPTY_TREE}", f"base guessed: .: it {why}"]))

    def test_time_of_the_capture_decides_what_is_older(self):
        """A copy with a date alone cannot tell for a commit of that day."""
        for captured, moment, expected in (
                ("2026-03-05 12:00:00 +0000", "2026-03-05T11:59:00Z", "HEAD"),
                ("2026-03-05 12:00:00 +0000", "2026-03-05T12:00:00Z", "new"),
                ("2026-03-05 12:00:00 +0200", "2026-03-05T10:01:00Z", "new"),
                ("2026-03-05", "2026-03-04T12:00:00", "HEAD"), ("2026-03-05", "2026-03-05T12:00:00", "same day"),
                ("2026-03-05", "2026-03-06T12:00:00", "new")):
            with self.subTest(captured, commit=moment):
                project = self.project()
                tool = project.root.parent / "tool"
                project.capture("--folder", tool)
                text = re.sub(r"\*\*Captured:\*\* [^\r\n]*", f"**Captured:** {captured}", project.requirements.read_text(encoding="utf-8"))
                project.requirements.write_bytes(text.encode())
                project.start()
                tool.mkdir()
                (tool / "a.py").write_text("a\n", encoding="utf-8")
                with mock.patch.dict(os.environ, {"GIT_COMMITTER_DATE": moment}):
                    project.init(tool)
                base = project.git("rev-parse", "HEAD", repo=tool) if expected == "HEAD" else EMPTY_TREE
                why = {"HEAD": rr.HEAD_AS_BASE, "same day": (
                    "holds commits from the day of the capture, so nobody knows whether they are older than the plan, "
                    "and all of it counts as its work")}.get(expected)
                self.assertEqual(self.add(project), (0, [f"filled: ../tool {base}", *([f"note: ../tool {why}"] if why else [])]))

    def test_claim_ends_with_the_repository_that_was_not_reviewed(self):
        project = self.project()
        project.request.write_bytes(b"It prints:\n```\nyes\n```\n")
        project.capture("--folder", project.root / "libs")
        project.write("src/app.py", "two\n")
        folder = project.packed()
        (folder / "review.md").write_text(report(["| 1 | need | PARTIAL | - | - | may be in `libs` |"]), encoding="utf-8")
        self.assertIn("  claim: Requirement 1 is PARTIAL: may be in `libs` (it asks for [fenced text: yes]) (not reviewed in libs)",
                      project.check(folder)[1])

    # Every order of calls, at each of three places. One test per pair, so that they run side by side.
    ORDERS = ((), ("add",), ("refresh",), ("refresh", "add"), ("add", "refresh"))
    PLACES = ("in", "beside", "ignored")

    def assert_same_base(self, place, order):
        """A new and an older repository at one place, and each named whole or in part."""
        project = self.project()
        parent = {"in": project.root / "svc", "beside": project.root.parent, "ignored": project.root / "libs"}[place]
        names = [f"{place}-{age}-{named}" for age in ("new", "old") for named in ("whole", "part")]
        repos = {name: parent / name for name in names}
        flags = [part for name, repo in repos.items() for part in ("--folder", repo / "src" if name.endswith("part") else repo)]
        project.capture(*flags)
        heads = {}
        for name, repo in repos.items():
            (repo / "src").mkdir(parents=True)
            for file in ("README", "src/a"):
                (repo / f"{file}-{name}.py").write_text("one\n", encoding="utf-8")
            with mock.patch.dict(os.environ, {"GIT_COMMITTER_DATE": "2020-01-01T00:00:00Z"} if "-old-" in name else {}):
                project.init(repo)
            heads[name] = project.git("rev-parse", "HEAD", repo=repo)
        for step in order:
            # The first session of a plan refreshes without a folder.
            self.assertEqual(self.add(project, *(["--refresh"] if step == "refresh" else flags))[0], 0)
        for name, repo in repos.items():
            (repo / f"README-{name}.py").write_text("two\n", encoding="utf-8")
            (repo / "src" / f"b-{name}.py").write_text("new\n", encoding="utf-8")
        code, lines = project.packet()
        self.assertEqual(code, 0, lines)
        files = json.loads((Path(lines[0].removeprefix("packet: ")) / "packet.json").read_text(encoding="utf-8"))["files"]
        for name in repos:
            with self.subTest(name, order=order):
                bases = {line.split()[2] for line in lines if line.startswith("base: ") and name in line}
                shown = sorted(path.rsplit("/", 1)[1].split("-", 1)[0] for path in files if path.endswith(f"-{name}.py"))
                if name.startswith("in-old") and "add" not in order:  # planned inside the project, and cloned later
                    self.assertEqual((bases, shown), (set(), []))
                    self.assertIn(f"not copied: svc/{name}: {rr.UNNAMED_REPO}", lines)
                elif "-new-" in name and "refresh" not in order:
                    self.assertEqual((bases, shown), ({EMPTY_TREE}, ["README", "a", "b"]))
                else:
                    self.assertEqual((bases, shown), ({heads[name]}, ["README", "b"]))

    def test_packet_names_a_base_that_add_repo_guessed(self):
        project = self.project(nested=True)
        project.age(project.nested)
        project.capture()
        project.start()
        project.write("libs/engine/core.py", "work that is committed before the call\n")
        project.commit(project.nested)
        head = project.git("rev-parse", "HEAD", repo=project.nested)
        self.assertEqual(self.add(project, "--folder", project.nested)[1][0], f"added: libs/engine {head}")
        project.write("src/app.py", "two\n")
        self.assertEqual(project.packet()[1][-1], (
            "base guessed: libs/engine: it was added after the plan started, so its base is the commit of that moment, "
            "and work done before that is not reviewed"))


def _same_base_test(place, order):
    return lambda self: self.assert_same_base(place, order)


for _order in LaterBaseTest.ORDERS:
    for _place in LaterBaseTest.PLACES:
        setattr(LaterBaseTest, f"test_same_base_after_{'_and_'.join(_order) or 'the_packet_alone'}_{_place}",
                _same_base_test(_place, _order))


# --------------------------------------------------- requirement items


FENCE = "[fenced text, {} lines, in task-statement.txt]"
ITEM_CASES = [
    ("1 frontmatter, comments, headings and rules", "request",
     "---\ntitle: x\n---\n# Head\n\nKeep this <!-- not\nthis --> text\n\n***\n\n<!-- gone -->\nTitle\n=====\n\nAnd this\n",
     ["Keep this text", "And this"]),
    ("1 a rule at the start is no frontmatter", "request", "---\nDo the work\n---\n", ["Do the work"]),
    ("1 a comment in a code span is text", "request", "Drop `<!-- x -->` marks\n\nNever closed <!-- here\n",
     ["Drop `<!-- x -->` marks", "Never closed <!-- here"]),
    ("2 a fence is never an item", "request",
     "- Run it\n  ```\n  - not an item\n  ```\n  and read it\n\nPlain\n~~~\ncode\n~~~\n- Last\n",
     [f"Run it and read it {FENCE.format(1)}", f"Plain {FENCE.format(1)}", "Last"]),
    ("2 a fence of a backlog item is an example", "item", "- Run it\n```\n- no item\n```\n- Last\n\n# H\n\n```\nx\n```\n",
     ["Run it", "Last"]),
    ("2 a fence after a colon", "request", "It prints:\n```\nx\n```\n- Next\n", [f"It prints: {FENCE.format(1)}", "Next"]),
    ("2 a fence with nothing before it", "design",
     "```\none\n\ntwo\n```\n\nText\n\n# Head\n\n~~~\nthree\n~~~\n\n***\n```\nfour\n```\n```\n\n```\n",
     [FENCE.format(3), "Text", FENCE.format(1), FENCE.format(1)]),
    ("2 two fences and a table", "request",
     "- a\n  ```\n  x\n  ```\n\n  ~~~\n  y\n  z\n  ~~~\n\n| H |\n|---|\n| r |\n\n```\nq\n```\n",
     [f"a {FENCE.format(1)} {FENCE.format(2)}", f"r {FENCE.format(1)}"]),
    ("2 a fence inside a lead-in", "request", "- Config\n  ```\n  x\n  ```\n  gives:\n  - b\n",
     [f"Config gives: {FENCE.format(1)}", "Config gives: b"]),
    ("3 list items at any depth", "request",
     "- one\n  wrapped\n  * two\n    1. three\n\n  more of one\n2) four\n- [ ] five\n- [x] six\n-\n",
     ["one wrapped more of one", "two", "three", "four", "five", "six"]),
    ("3 a number inside a paragraph is text", "request", "It shipped in\n2024. Then it broke\n",
     ["It shipped in 2024. Then it broke"]),
    ("3 a wrapped line of an item that starts with a number", "request",
     "- It shipped in\n  2024. Then it broke\n- Next\n\n1. one\n 2. two\n3. three\n",
     ["It shipped in 2024. Then it broke", "Next", "one", "two", "three"]),
    ("3 other list marks", "request",
     "\u2022 bullet\n\u2022\ttab\n\n(1) one\n(2) two\n\na) first\nb) second\n\nPlan\nb) is text\n",
     ["bullet", "tab", "one", "two", "first", "second", "Plan b) is text"]),
    ("2 a code span of three marks opens no fence", "request",
     "```foo``` must work\n\n- a\n- b\n\n```\ncode\n```\n", ["```foo``` must work", "a", f"b {FENCE.format(1)}"]),
    ("2 a fence closes with its own mark", "request",
     "~~~\n```\ncode\n~~~\n- a\n\n````\n```\ncode\n````\n- b\n\n> ~~~\n> ```\n> ~~~\n> - c\n",
     [FENCE.format(2), f"a {FENCE.format(2)}", f"b {FENCE.format(1)}", "c"]),
    ("4 table rows", "request", "| A | B |\n|---|:-:|\n| 1 | x \\| y |\n| 2 | z |\n\nAfter\n",
     ["1 / x | y", "2 / z", "After"]),
    ("5 paragraphs and quotes", "request", "One\nline\n\n> quoted\n> text\n\nPlain\n> - in a quote\n",
     ["One line", "quoted text", "Plain", "in a quote"]),
    ("6 lead-ins", "request",
     "Do these:\n\n- a:\n  - b\n- c:\n- d\n\n**The table:**\n| H |\n|---|\n| r |\n\nEnds here:\n",
     ["Do these: a: b", "Do these: c:", "Do these: d", "**The table:** r", "Ends here:"]),
    ("6 the sentences before a lead-in", "request",
     ("Rename the command to `export`. It must also:\n- keep the alias\n\n- print a note\n\n## Next\n\n"
      "- Drop the flag; the tool must not:\n  - ask\n- Read formats, e.g. these:\n  - JSON\n"),
     ["Rename the command to `export`.", "It must also: keep the alias", "It must also: print a note",
      "Drop the flag;", "the tool must not: ask", "Read formats, e.g. these: JSON"]),
    ("6 a full stop inside a code span ends no sentence", "request", "Keep `a. B` in:\n- x\n", ["Keep `a. B` in: x"]),
    ("6 a new list has no context", "request", "Do these:\n- a\n\nThen stop.\n\n- b\n", ["Do these: a", "Then stop.", "b"]),
    ("7 the acceptance criteria of an item", "item",
     "---\nid: 1\n---\n# Item\n\nProblem\n\n## ACCEPTANCE criteria\n\n- a\n\n### Sub\n\n- b\n\n## Notes\n\n- c\n", ["a", "b"]),
    ("7 no such heading", "item", "# Item\n\n- a\n- b\n", ["a", "b"]),
    ("7 the summary and the problem stand in", "item",
     "# Item\n\n## Summary\n\nIt fails\n\n## Proposed Solution\n\nRewrite it\n", ["It fails"]),
    ("7 another kind reads the whole text", "design", "Intro\n\n## Acceptance Criteria\n\n- a\n", ["Intro", "a"]),
    ("7 each block on its own", "item",
     ("# Requirements\n\n**Kind:** item\n\n<!-- requirements:begin -->\nX\n\n## Acceptance Criteria\n- a\n"
     "<!-- requirements:begin -->\nTyped text\n"), ["a", "Typed text"]),
]


class RequirementItemsTest(unittest.TestCase):
    def test_rules(self):
        for name, kind, text, expected in ITEM_CASES:
            for end in ("\n", "\r\n"):
                with self.subTest(name, end=end):
                    self.assertEqual(rr.requirement_items(kind, text.replace("\n", end)), expected)


# -------------------------------------------------------------- packet


class PacketTest(ReviewCase):
    def test_every_kind_of_change_is_in_the_packet(self):
        project = self.project()
        project.capture()
        base = project.git("rev-parse", "HEAD")
        project.write("src/committed.py", "committed\n")
        project.commit()
        project.write("src/app.py", "two\n")
        project.write("src/new file \u00e9.py", "untracked\n")
        (project.root / "src/old.py").unlink()
        project.write("ignored.txt", "ignored\n")
        project.write("planwise/Plans/Sample/notes.md", "the plan's own claims\n")
        index = (project.root / ".git" / "index").read_bytes()

        code, lines = project.packet()

        folder = Path(lines[0].removeprefix("packet: "))
        self.assertEqual((code, lines[1:]), (0, ["items: 4", "files: 4", f"base: . {base}"]))
        self.assertTrue(folder.name.startswith("planwise-release-review-"))
        changed = ["src/app.py", "src/committed.py", "src/new file \u00e9.py", "src/old.py"]
        manifest = json.loads((folder / "packet.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["schema_version"], 1)
        self.assertEqual(manifest["items"], 4)
        self.assertEqual(sorted(manifest["files"]), changed)
        self.assertEqual(manifest["bases"], [{"label": ".", "commit": base, "recorded": base}])
        self.assertEqual(manifest["skipped_repos"], [])
        diff = (folder / "candidate.diff").read_text(encoding="utf-8")
        for line in ("+two", "-one", "+committed", "+untracked", "-old", "+++ b/src/app.py"):
            self.assertIn(line, diff.splitlines())
        self.assertNotIn("ignored.txt", diff)
        copies = sorted(path.relative_to(folder / "files").as_posix() for path in (folder / "files").rglob("*") if path.is_file())
        self.assertEqual(copies, changed[:3])
        self.assertEqual((folder / "task-statement.txt").read_bytes(), REQUEST.encode())
        self.assertEqual((folder / "items.txt").read_text(encoding="utf-8"),
                         "".join(f"{n}. {item}\n" for n, item in enumerate(ITEMS, start=1)))
        for path in folder.rglob("*"):
            if path.is_file():
                text = path.read_text(encoding="utf-8")
                for name in ("planwise", "Sample", "ABC", "claims"):
                    self.assertNotIn(name, text, path)
        self.assertEqual((project.root / ".git" / "index").read_bytes(), index)
        self.assertEqual([path.name for path in project.temp.iterdir()], [folder.name])
        self.assertFalse(project.review.exists())

    def test_edit_in_the_second_of_the_commit_is_seen(self):
        """Git compares size and time first, and rereads a file only when it is not older than the index."""
        project = self.project()
        app, index = project.root / "src/app.py", project.root / ".git" / "index"
        project.git("config", "core.trustctime", "false")  # the change time cannot be set back
        moment = 1_600_000_000 * 10**9
        os.utime(app, ns=(moment, moment))
        project.git("update-index", "--refresh")
        project.capture()
        app.write_bytes(b"two\n")  # the size of the committed text
        os.utime(app, ns=(moment, moment))
        os.utime(index, ns=(moment, moment))
        self.assertEqual(project.packet()[0], 0)

    def test_script_writes_no_plan_name_into_the_packet(self):
        project = self.project(nested=True)
        plain = project.root.parent / "plain"
        plain.mkdir()
        project.capture("--repo", project.root, "--repo", project.nested, "--repo", plain)
        project.write("src/app.py", "# ABC, Sample\n")  # the change itself may name the plan
        folder = project.packed()
        written = [path for path in folder.iterdir() if path.name not in ("candidate.diff", "files", "base")]
        self.assertEqual(sorted(path.name for path in written), ["items.txt", "packet.json", "task-statement.txt"])
        for path in written:
            for name in ("ABC", "Sample"):
                with self.subTest(path.name, name=name):
                    # A hash can hold the letters `abc` by chance.
                    text = re.sub(r"\b[0-9a-f]{40,64}\b", "", path.read_text(encoding="utf-8"))
                    self.assertNotIn(name.lower(), text.lower())

    def test_nested_repo_carries_its_label(self):
        project = self.project(nested=True)
        project.capture("--repo", project.root, "--repo", project.nested)
        project.write("libs/engine/core.py", "changed core\n")
        folder = project.packed()
        self.assertIn("+++ b/libs/engine/core.py", (folder / "candidate.diff").read_text(encoding="utf-8").splitlines())
        self.assertEqual((folder / "files/libs/engine/core.py").read_bytes(), b"changed core\n")
        self.assertEqual(json.loads((folder / "packet.json").read_text(encoding="utf-8"))["files"], ["libs/engine/core.py"])

    def test_ignored_folder_that_is_left_out_does_not_stop_the_outer_repo(self):
        for name, ignored in (("nested repo", "libs/\n"), ("planwise folder", "libs/\nplanwise/\n")):
            with self.subTest(name):
                project = self.project(nested=True)
                project.write(".gitignore", ignored)
                project.git("rm", "-r", "-q", "--cached", "planwise")
                if name == "nested repo":
                    project.git("add", "planwise")
                project.commit()
                project.capture("--repo", project.root, "--repo", project.nested)
                project.write("src/app.py", "two\n")
                project.write("src/new.py", "new\n")
                project.write("libs/engine/core.py", "changed core\n")
                code, lines = project.packet()
                self.assertEqual((code, [line for line in lines if "skipped" in line]), (0, []), lines)
                folder = Path(lines[0].removeprefix("packet: "))
                self.assertEqual(json.loads((folder / "packet.json").read_text(encoding="utf-8"))["files"],
                                 ["src/app.py", "src/new.py", "libs/engine/core.py"])

    def test_ignore_rule_that_matches_the_top_folder_hides_no_new_file(self):
        for name, rules in (("blank line with CRLF", "ignored.txt\r\n\r\nlibs/\r\n"),
                            ("everything but the code", "*\n!*/\n!*.py\nlibs/\n")):
            with self.subTest(name):
                project = self.project()
                project.write(".gitignore", rules)
                project.commit()
                self.assertEqual(project.git("check-ignore", "--no-index", "--", "."), ".")
                project.ready()
                project.write("src/new.py", "new\n")
                code, lines = project.packet()
                self.assertEqual((code, lines[2], lines[4:]), (0, "files: 2", []), lines)
                folder = Path(lines[0].removeprefix("packet: "))
                self.assertEqual(self.manifest(folder)["files"], ["src/app.py", "src/new.py"])
                self.assertEqual((folder / "files/src/new.py").read_bytes(), b"new\n")

    def test_new_file_in_an_ignored_folder_with_a_tracked_file_is_named(self):
        project = self.project()
        project.write("libs/kept/k.py", "one\n")
        project.git("add", "-f", "libs/kept/k.py")
        project.commit()
        project.capture("--repo", project.root / "libs/kept")
        project.write("libs/kept/k.py", "two\n")
        code, lines = project.packet()
        self.assertEqual((code, [line for line in lines if line.startswith("not copied")]), (0, []), lines)
        project.write("libs/kept/new.py", "new\n")
        reason = "git ignores new files in libs/kept, so the diff lacks it"
        code, lines = project.packet()
        self.assertEqual((code, [line for line in lines if line.startswith("not copied")]),
                         (0, [f"not copied: libs/kept/new.py: {reason}"]), lines)
        folder = Path(lines[0].removeprefix("packet: "))
        # The packet holds the folder itself, so only the file is named as not seen.
        self.assertEqual(self.manifest(folder)["skipped_repos"], [{"label": "libs/kept/new.py", "reason": reason}])

        listing = rr._git
        with simulated_errors() as sim:
            def fail(cwd, *args, **options):
                if "--exclude-standard" in args and "--others" in args:
                    raise sim.error(rr.GitFailed("git ls-files did not finish in 60 s"))
                return listing(cwd, *args, **options)
            with mock.patch.object(rr, "_git", fail):
                code, lines = project.packet()
        self.assertEqual((code, lines[2], [line for line in lines if line.startswith("not copied")]), (0, "files: 1", [
            "not copied: libs/kept/new files: git cannot list them (git ls-files did not finish in 60 s)"]), lines)

    def test_file_that_a_rule_names_is_no_missing_file(self):
        caches = [f"__pycache__/{number}.pyc" for number in range(6)]
        libs, both = "libs/\n__pycache__/\n", "libs/\nkept/\n__pycache__/\n"
        new = {"new.py": "it"}
        for name, rules, folder, untracked, missed in (
                ("only caches", {".gitignore": libs}, "libs/kept", caches, {}),
                ("caches and work", {".gitignore": libs}, "libs/kept", [*caches, "new.py"], new),
                ("rule for another folder", {".gitignore": "libs/\n/out/\n"}, "libs/kept", ["out/new.py"], {"out": "out/new.py"}),
                ("rule for the full path", {".gitignore": "libs/\n/libs/kept/out/\n"}, "libs/kept", ["out/x", "new.py"], new),
                ("rules below the top", {"pkg/.gitignore": "libs/\n*.log\n"}, "pkg/libs/kept", ["a.log", "new.py"], new),
                ("rules in the folder", {".gitignore": "libs/\n", "libs/kept/.gitignore": "*.log\ncache/\n"}, "libs/kept",
                 ["a.log", "cache/x", "new.py"], new),
                ("rules in an ignored folder above", {".gitignore": "libs/\n", "libs/.gitignore": "*.log\n"}, "libs/kept",
                 ["a.log", "new.py"], new),
                ("rule for every folder", {".gitignore": "libs/*/\n"}, "libs/kept", ["new.py"], new),
                ("rule for the lower folder too", {".gitignore": both}, "libs/kept", [*caches, "new.py"], new),
                ("folder name with a pattern sign", {".gitignore": "libs/\n"}, "libs/[k]", ["new.py"], new),
                ("rule for every file", {".gitignore": "*\n"}, "libs/kept", ["new.py"], new),
                *((f"rule for all below: {rule}", {".gitignore": f"{rule}\n"}, "libs/kept", ["new.py", "gen/a"], {"gen": "gen/a", **new})
                  for rule in ("libs/**", "libs/**/*", "**/*", "**", "/**")),
                ("a new folder", {".gitignore": "libs/\n"}, "libs/kept", ["gen/a", "gen/b/c", "new.py"],
                 {"gen": "gen/a, gen/b/c", **new})):
            why = "a rule for every file ignores" if name.startswith(("rule for every file", "rule for all")) else "git ignores new files in"
            with self.subTest(name):
                project = self.project()
                for path, text in rules.items():
                    project.write(path, text)
                project.write(f"{folder}/k.py", "one\n")
                project.git("--literal-pathspecs", "add", "-f", *rules, f"{folder}/k.py")
                project.commit()
                project.capture("--repo", project.root / folder)
                project.write(f"{folder}/k.py", "two\n")
                for path in untracked:
                    project.write(f"{folder}/{path}", "new\n")
                code, lines = project.packet()
                self.assertEqual((code, lines[2], lines[4:]), (0, "files: 1", [
                    f"not copied: {folder}/{path}: {why} {folder}, so the diff lacks {what}"
                    for path, what in missed.items()]), lines)

    def test_new_folder_beside_no_tracked_file_has_one_line(self):
        project = self.project()
        project.write("libs/kept/k.py", "one\n")
        project.git("add", "-f", "libs/kept/k.py")
        project.commit()
        project.capture("--repo", project.root / "libs/kept")
        project.git("rm", "-q", "--cached", "libs/kept/k.py")
        for name in "abc":
            project.write(f"libs/kept/gen/{name}", "new\n")
        code, lines = project.packet()
        self.assertEqual((code, [line for line in lines if line.startswith("not copied")]), (0, [
            f"not copied: libs/kept/{path}: git ignores new files in libs/kept, so the diff lacks {what}"
            for path, what in (("gen", "gen/a, gen/b, gen/c"), ("k.py", "it"))]), lines)

    def unignored_repo(self, project):
        """A repo inside the project that no ignore rule covers."""
        project.write("vendor/kit/core.py", "core\n")
        kit = project.root / "vendor" / "kit"
        project.init(kit)
        return kit

    def assert_only_the_nested_change(self, project, kit):
        indexes = [repo / ".git" / "index" for repo in (project.root, kit)]
        before = [index.read_bytes() for index in indexes]
        code, lines = project.packet()
        self.assertEqual((code, lines[2]), (0, "files: 1"), lines)
        self.assertEqual([line for line in lines if line.startswith("not copied")], [])
        folder = Path(lines[0].removeprefix("packet: "))
        self.assertEqual(json.loads((folder / "packet.json").read_text(encoding="utf-8"))["files"], ["vendor/kit/core.py"])
        diff = (folder / "candidate.diff").read_text(encoding="utf-8").splitlines()
        self.assertEqual([line for line in diff if line.startswith("diff --git")],
                         ["diff --git a/vendor/kit/core.py b/vendor/kit/core.py"])
        self.assertEqual(diff.count("+changed core"), 1)
        self.assertEqual([index.read_bytes() for index in indexes], before)

    def test_named_nested_repo_is_no_change_of_the_outer_repo(self):
        project = self.project()
        kit = self.unignored_repo(project)
        project.capture("--repo", project.root, "--repo", kit)
        self.assertEqual(project.packet()[1][0], "skipped: the diff is empty")
        project.write("vendor/kit/core.py", "changed core\n")
        self.assert_only_the_nested_change(project, kit)

    def test_named_nested_repo_that_the_outer_repo_tracks(self):
        project = self.project()
        kit = self.unignored_repo(project)
        project.commit()  # the outer repo now records the commit of the nested one
        project.capture("--repo", project.root, "--repo", kit)
        project.write("vendor/kit/core.py", "changed core\n")
        project.commit(kit)
        self.assert_only_the_nested_change(project, kit)

    def test_named_repo_inside_a_named_submodule(self):
        project = self.project()
        kit = self.unignored_repo(project)
        project.write("vendor/kit/deep/x.py", "x\n")
        project.init(kit / "deep")
        project.commit(kit)
        project.commit()
        project.capture("--repo", project.root, "--repo", kit, "--repo", kit / "deep")
        project.write("vendor/kit/deep/x.py", "y\n")
        project.write("src/app.py", "two\n")
        code, lines = project.packet()
        self.assertEqual((code, lines[2], [line for line in lines if "skipped" in line]), (0, "files: 2", []), lines)

    def test_skipped_nested_repo_is_no_change_of_the_outer_repo(self):
        project = self.project()
        kit = project.root / "vendor" / "kit"
        kit.mkdir(parents=True)
        project.git("init", "-q", repo=kit)  # git refuses to add a repo with no commit
        project.capture("--repo", project.root, "--repo", kit)
        text = project.requirements.read_text(encoding="utf-8")
        project.write("vendor/kit/core.py", "core\n")
        project.requirements.write_bytes(text.replace(EMPTY_TREE, "none (no commit)").encode())  # as an older copy records it
        self.assertEqual(project.packet()[1][2:], [
            "files: 1", f"base: . {project.git('rev-parse', 'HEAD')}",
            f"base: vendor/kit {EMPTY_TREE} (the requirements file records none)"])
        project.requirements.write_bytes(text.replace(EMPTY_TREE, "1" * 40).encode())
        line = f"repo skipped: vendor/kit: the base commit {'1' * 40} is not in the repository"
        self.assertEqual(project.packet()[1][:2], [line, f"skipped: the diff is empty ({line})"])
        project.write("src/app.py", "two\n")
        code, lines = project.packet()
        self.assertEqual((code, lines[2], lines[4:]), (0, "files: 1", [line]))

    def test_nested_repo_that_the_copy_does_not_name_is_reported(self):
        project = self.project()
        project.capture()
        project.age(self.unignored_repo(project))  # a clone, and nobody knows what of it is new
        code, lines = project.packet()
        self.assertEqual((code, lines[2], lines[4:]), (0, "files: 1", [
            "not copied: vendor/kit: it is a nested repo that the requirements file does not name"]))

    def manifest(self, folder):
        return json.loads((folder / "packet.json").read_text(encoding="utf-8"))

    def test_configured_folders_and_the_plan_folder_stay_out(self):
        project = self.project()
        project.config.write_text(
            "project:\n  name: sample\n  plans_dir: ../docs/[plans]\n  backlog_dir: ../docs/backlog\n"
            "  lessons_dir: ../docs/lessons\n  feedback_dir: ../docs/feedback\n", encoding="utf-8")
        for folder in ("[plans]/Other", "backlog", "lessons", "feedback"):
            project.write(f"docs/{folder}/secret.md", "the plan's own claims\n")
        moved = project.root / "work" / "Sample"  # a plan folder that no key names
        moved.parent.mkdir()
        shutil.move(project.plan, moved)
        project.plan = moved
        project.git("rm", "-r", "-q", "--cached", "planwise")
        project.commit()
        project.ready()
        for folder in ("[plans]/Other", "backlog", "lessons", "feedback"):
            project.write(f"docs/{folder}/secret.md", "more claims\n")
        project.write("work/Sample/notes.md", "claims\n")
        project.write("docs/guide.md", "a real change\n")
        folder = project.packed()
        self.assertEqual(self.manifest(folder)["files"], ["docs/guide.md", "src/app.py"])
        self.assertNotIn("claims", (folder / "candidate.diff").read_text(encoding="utf-8"))

    ITEM = (
        "---\nid: 1\ntitle: \"The parser\"\n---\n{title}## Summary\n\nIt fails.\n\n## Problem\r\n\r\nTabs.\r\n\n"
        "### Detail\n\nOne.\n\n## Proposed Solution\n\nSecret plan.\n\n## Acceptance Criteria\n\n- [ ] Reads tabs\n\n"
        "## Resolution\n\nSecret.\n\n## Verification\n\nSecret.\n\n## Files Touched\n\nSecret.\n")
    STATEMENT = (
        "\n\n## Summary\n\nIt fails.\n\n## Problem\r\n\r\nTabs.\r\n\n### Detail\n\nOne.\n\n"
        "## Acceptance Criteria\n\n- [ ] Reads tabs\n\n")

    def test_statement_of_an_item_leaves_the_solution_out(self):
        for name, title, expected in (("heading", "# ITM-1: The parser\n\n", "# ITM-1: The parser"),
                                      ("frontmatter", "", "# The parser")):
            with self.subTest(name):
                project = self.project()
                item, typed = project.root.parent / "item.md", project.root.parent / "typed.md"
                item.write_bytes(self.ITEM.replace("{title}", title).encode())
                typed.write_bytes(b"Typed text\n\n## Notes\n\nAll of it\n")
                project.capture(source=("--item-file", item, "--item-file", typed))
                self.assertIn(b"Secret plan.", project.requirements.read_bytes())
                project.write("src/app.py", "two\n")
                folder = project.packed()
                self.assertEqual((folder / "task-statement.txt").read_bytes().decode(),
                                 expected + self.STATEMENT + typed.read_text(encoding="utf-8"))
                self.assertEqual((folder / "items.txt").read_text(encoding="utf-8"),
                                 "1. Reads tabs\n2. Typed text\n3. All of it\n")

    def test_flagged_files_are_compared(self):
        project = self.project()
        project.write("src/gone.py", "gone\n")
        project.commit()
        project.capture()
        project.git("update-index", "--assume-unchanged", "src/app.py")
        project.git("update-index", "--skip-worktree", "src/old.py", "src/gone.py")
        project.write("src/app.py", "assumed\n")
        project.write("src/old.py", "skipped\n")
        (project.root / "src/gone.py").unlink()  # what a sparse checkout looks like
        index = (project.root / ".git" / "index").read_bytes()
        self.assertEqual(self.manifest(project.packed())["files"], ["src/app.py", "src/old.py"])
        self.assertEqual((project.root / ".git" / "index").read_bytes(), index)

    def test_sparse_checkout_shows_no_false_deletion(self):
        project = self.project()
        project.write("other/far.py", "far\n")
        project.commit()
        project.git("sparse-checkout", "set", "src", "planwise")
        project.ready()
        project.write("other/new.py", "outside the sparse folders\n")
        self.assertFalse((project.root / "other/far.py").exists())
        self.assertEqual(self.manifest(project.packed())["files"], ["other/new.py", "src/app.py"])

    def test_text_conversion_hides_nothing(self):
        project = self.project()
        project.write(".gitattributes", "*.py diff=same\n")
        project.git("config", "diff.same.textconv", "echo same #")
        project.commit()
        diff = (project.ready().packed() / "candidate.diff").read_text(encoding="utf-8")
        self.assertIn("+two", diff.splitlines())

    def test_line_ends_reach_the_diff(self):
        project = self.project()
        project.write("ends.txt", "a\r\nb\rc\n")
        project.commit()
        project.capture()
        project.write("ends.txt", "a\nb\rd\n")
        lines = (project.packed() / "candidate.diff").read_bytes().split(b"\n")
        self.assertEqual(lines[-5:], [b"-a\r", b"-b\rc", b"+a", b"+b\rd", b""])

    def test_unnamed_nested_repo_with_no_commit(self):
        project = self.project()
        project.capture()
        kits = [project.root / "vendor" / name for name in ("kit", "o'kit")]
        for kit in kits:
            kit.mkdir(parents=True)
            project.git("init", "-q", repo=kit)
        notes = [f"not copied: vendor/{kit.name}: it is a nested repo with no commit, and the requirements file does "
                 "not name it" for kit in kits]
        self.assertEqual(project.packet()[1][:3], [*notes, f"skipped: the diff is empty ({'; '.join(notes)})"])
        project.write("src/app.py", "two\n")
        code, lines = project.packet()
        self.assertEqual((code, lines[2], lines[4:]), (0, "files: 1", notes))

    def test_too_many_nested_repos_with_no_commit(self):
        project = self.project().ready()
        for name in ("one", "two"):
            (project.root / name).mkdir()
            project.git("init", "-q", repo=project.root / name)
        with mock.patch.object(rr, "NESTED_LIMIT", 1):
            code, lines = project.packet()
        self.assertEqual(code, 3)
        self.assertIn("git failed: error: 'two", lines[0])

    def test_file_name_that_is_not_utf_8(self):
        project = self.project()
        blob = project.git("rev-parse", "HEAD:src/app.py")
        entry = f"100644 {blob}\t".encode() + b"caf\xe9.py\0"
        subprocess.run(["git", "update-index", "-z", "--index-info"], cwd=project.root, input=entry, check=True)
        project.git("commit", "-q", "-m", "name")
        project.capture()
        if sys.platform == "linux":  # another system cannot hold the name on disk
            (project.root / os.fsdecode(b"caf\xe9.py")).write_bytes(b"two\n")
        folder = project.packed()
        self.assertEqual(self.manifest(folder)["files"], ["caf\ufffd.py"])
        copies = [os.fsencode(path.name) for path in (folder / "files").iterdir()]
        self.assertEqual(copies, [b"caf\xe9.py"] if sys.platform == "linux" else [])

    def test_changed_file_that_is_missing_is_reported(self):
        project = self.project().ready()
        real = rr._compare_all

        def late(*args):
            found = real(*args)
            (project.root / "src/app.py").unlink()
            return found

        with mock.patch.object(rr, "_compare_all", late):
            code, lines = project.packet()
        self.assertEqual((code, lines[-1].split(": ")[:2]), (0, ["not copied", "src/app.py"]))

    def test_binary_files_bring_their_base_version(self):
        project = self.project()
        project.write(".gitattributes", "*.dat -diff\n")
        project.write("a.dat", "old text\n")
        utf16 = project.write("wide.txt", "")
        utf16.write_bytes("old".encode("utf-16"))
        project.write("gone.bin", "x\0y")
        project.commit()
        project.capture()
        project.write("a.dat", "new text\n")
        utf16.write_bytes("new".encode("utf-16"))
        (project.root / "gone.bin").unlink()
        project.write("new.bin", "n\0")
        code, lines = project.packet()
        self.assertEqual((code, lines[4:]), (0, [
            "no text diff: a.dat: git reads it as binary, so compare files/a.dat with base/a.dat",
            "no text diff: gone.bin: git reads it as binary, and it is deleted, so read base/gone.bin",
            "no text diff: new.bin: git reads it as binary, and it is new, so read files/new.bin",
            "no text diff: wide.txt: git reads it as binary, so compare files/wide.txt with base/wide.txt"]))
        folder = Path(lines[0].removeprefix("packet: "))
        self.assertEqual({path.name: path.read_bytes() for path in (folder / "base").iterdir()}, {
            "a.dat": b"old text\n", "gone.bin": b"x\0y", "wide.txt": "old".encode("utf-16")})
        self.assertEqual((folder / "files/a.dat").read_bytes(), b"new text\n")
        self.assertEqual(self.manifest(folder)["binary_files"], ["a.dat", "gone.bin", "new.bin", "wide.txt"])

    def test_repo_outside_the_project_goes_by_its_folder_name(self):
        project = self.project()
        outside = project.root.parent / "src"  # the project holds a `src` folder too
        outside.mkdir()
        (outside / "x.py").write_text("x\n", encoding="utf-8")
        project.init(outside)
        project.capture("--repo", outside)
        (outside / "x.py").write_text("y\n", encoding="utf-8")
        folder = project.packed()
        self.assertTrue((folder / "files/src-2/x.py").is_file())
        self.assertNotIn(outside.as_posix(), (folder / "packet.json").read_text(encoding="utf-8"))

    def test_project_in_a_subfolder_of_its_repository(self):
        project = self.project()
        shutil.rmtree(project.root / ".git", onexc=lambda _call, path, _exc: (Path(path).chmod(0o700), Path(path).unlink()))
        project.init(project.root.parent)
        project.ready()
        (project.root.parent / "sibling.txt").write_text("outside\n", encoding="utf-8")
        folder = project.packed()
        self.assertEqual(json.loads((folder / "packet.json").read_text(encoding="utf-8"))["files"], ["src/app.py"])

    def test_flat_layout_leaves_the_planwise_folders_out(self):
        project = self.project()
        project.config = project.root / "config.yaml"
        project.config.write_text("project:\n  name: sample\n  plans_dir: planwise/Plans\n", encoding="utf-8")
        project.commit()
        project.ready()
        self.assertEqual(json.loads((project.packed() / "packet.json").read_text(encoding="utf-8"))["files"], ["src/app.py"])

    def test_base_on_another_branch_uses_the_merge_base(self):
        project = self.project()
        shared = project.git("rev-parse", "HEAD")
        project.git("checkout", "-q", "-b", "side")
        project.write("side.txt", "side\n")
        project.commit()
        project.capture()
        recorded = project.git("rev-parse", "HEAD")
        project.git("checkout", "-q", "-b", "work", shared)
        project.write("src/app.py", "two\n")
        code, lines = project.packet()
        self.assertEqual((code, lines[2:]), (0, ["files: 1", f"base: . {shared} (merge base of {recorded})"]))

    def test_file_that_cannot_be_copied_stays_in_the_diff(self):
        project = self.project().ready()
        real = shutil.copyfile

        def flaky(source, target, **options):
            if Path(target).name == "app.py":
                raise sim.error(OSError("held"))
            return real(source, target, **options)

        with simulated_errors() as sim, mock.patch.object(rr.shutil, "copyfile", flaky):
            code, lines = project.packet()
        self.assertEqual((code, lines[-1]), (0, "not copied: src/app.py: held"))
        folder = Path(lines[0].removeprefix("packet: "))
        self.assertFalse((folder / "files/src/app.py").exists())
        self.assertIn("+two", (folder / "candidate.diff").read_text(encoding="utf-8"))

    def test_requirements_value_forms(self):
        project = self.project().ready()
        relative = project.requirements.relative_to(project.root).as_posix()
        for value in ("ABC-Requirements.md   <!-- a note -->", "`ABC-Requirements.md`", "[copy](ABC-Requirements.md)",
                      relative, project.requirements.as_posix()):
            with self.subTest(value):
                project.set_master(value)
                self.assertEqual(project.packet()[0], 0)

    def test_wrong_plan_path_is_a_usage_error(self):
        project = self.project().ready()
        master = project.plan / "ABC-Master-Plan.md"
        self.assertEqual(project.run("packet", "--plan", master)[0], 0)
        (project.plan / "XYZ-Master-Plan.md").write_text("# Other\n", encoding="utf-8")
        for path, count in ((project.plan, 2), (project.root / "src", 0), (project.root / "gone", 0)):
            with self.subTest(path.name):
                self.assertEqual(project.run("packet", "--plan", path), (
                    2, [f"error: {path.as_posix()} holds {count} Master Plan files, expected 1"]))


class SkipTest(ReviewCase):
    FINISHED = b"# Release Review\r\n\r\n**Counts:** DONE 1\r\n"

    def assert_skips(self, project, reason, before=()):
        code, lines = project.packet()
        self.assertEqual((code, lines), (3, [*before, f"skipped: {reason}", f"record: {project.review.as_posix()}"]))
        self.assertRegex(project.review.read_text(encoding="utf-8"), (
            r"\A# Release Review\n\n\*\*Recorded:\*\* \d{4}-\d\d-\d\d\n\nskipped: " + re.escape(reason) + r"\n\Z"))
        self.assertEqual(list(project.temp.iterdir()), [])

    @staticmethod
    def kept(project):
        return f"record kept: {project.review.as_posix()} is no skip record, so it stays as it is"

    def test_file_that_is_no_skip_record_is_kept(self):
        project = self.project()
        project.capture()
        record = b"# Release Review\n\n**Recorded:** 2026-01-02\n\nskipped: a reason\n"
        for data in (b"my own notes\n", b"", record + b"\nand my notes\n", b"\xff\xfe"):
            with self.subTest(data):
                project.review.write_bytes(data)
                self.assertEqual(project.packet(), (3, ["skipped: the diff is empty", self.kept(project)]))
                self.assertEqual(project.review.read_bytes(), data)
        project.review.write_bytes(record.replace(b"\n", b"\r\n"))  # as a checkout can write it
        self.assert_skips(project, "the diff is empty")

    def off(self, project):
        project.config.write_text("project:\n  name: sample\ncontext:\n  release_review: off\n", encoding="utf-8")

    def test_1_switched_off(self):
        project = self.project().ready()
        self.off(project)
        self.assert_skips(project, "context.release_review is off")
        project.review.write_bytes(self.FINISHED)
        self.assertEqual(project.packet(), (3, ["skipped: context.release_review is off", self.kept(project)]))
        self.assertEqual(project.review.read_bytes(), self.FINISHED)

    def test_2_finished_review(self):
        project = self.project().ready()
        project.review.write_bytes(self.FINISHED)
        self.assertEqual(project.packet(), (3, [
            f"skipped: {project.review.as_posix()} holds a finished review. Delete it to run the review again",
            self.kept(project)]))
        self.assertEqual(project.review.read_bytes(), self.FINISHED)

    def test_3_to_5_requirements(self):
        project = self.project().ready()
        gone = (project.plan / "gone.md").as_posix()
        plain = project.plan / "plain.md"
        plain.write_text("- no begin line\n", encoding="utf-8")
        nothing = project.plan / "nothing.md"
        nothing.write_bytes(b"**Kind:** request\n" + BEGIN + b"# Heading\n")
        unnamed = "the Master Plan names no requirements file"
        for name, value, reason in (
                ("3 no line", None, unnamed), ("3 empty", "", unnamed), ("3 none", "none   <!-- why -->", unnamed),
                ("4 missing", "gone.md", f"the requirements file {gone} cannot be read"),
                ("4 no begin line", "plain.md", f"the requirements file {plain.as_posix()} cannot be read"),
                ("5 no item", "nothing.md", "the requirements file holds no requirement")):
            with self.subTest(name):
                project.set_master(value)
                self.assert_skips(project, reason)  # each one replaces the record before it

    def test_6_repo_reasons(self):
        project = self.project().ready()
        orphan = project.git("commit-tree", "HEAD^{tree}", "-m", "orphan")
        head, absent = project.git("rev-parse", "HEAD"), "1" * 40
        for label, base, reason in (
                ("ignored.txt", "none (ignored by git)", "no base commit was recorded (ignored by git)"),
                ("gone", head, "the folder does not exist"),
                (".", absent, f"the base commit {absent} is not in the repository"),
                (".", orphan, f"the base commit {orphan} and HEAD share no history")):
            with self.subTest(reason):
                project.set_base(base, label)
                line = f"{label}: {reason}"
                self.assert_skips(project, f"no repo could be compared: {line}", [f"repo skipped: {line}"])

    def test_6_git_failed(self):
        project = self.project().ready()
        with simulated_errors() as sim, mock.patch.object(
                rr.subprocess, "run", side_effect=sim.side_effect(OSError("no git here"))):
            self.assert_skips(project, "no repo could be compared: .: git failed: no git here",
                              ["repo skipped: .: git failed: no git here"])
        plain = project.root.parent / "plain"
        plain.mkdir()
        project.set_base("1" * 40, plain.as_posix())
        code, lines = project.packet()
        self.assertEqual(code, 3)
        self.assertIn("git failed: fatal: not a git repository", lines[0])

    def test_6_git_that_does_not_finish(self):
        project = self.project().ready()
        with mock.patch.object(rr.subprocess, "run", side_effect=subprocess.TimeoutExpired("git", 60)):
            line = ".: git failed: git cat-file did not finish in 60 s"
            self.assert_skips(project, f"no repo could be compared: {line}", [f"repo skipped: {line}"])

    def test_7_empty_diff(self):
        project = self.project()
        project.capture()
        self.assert_skips(project, "the diff is empty")

    def test_7_empty_diff_beside_a_skipped_repo(self):
        project = self.project()
        plain = project.root.parent / "plain"
        plain.mkdir()
        project.capture("--repo", project.root, "--repo", plain)
        line = f"repo skipped: {plain.as_posix()}: no base commit was recorded (not a git repository)"
        self.assert_skips(project, f"the diff is empty ({line})", [line])
        project.write("src/app.py", "two\n")
        code, lines = project.packet()
        self.assertEqual((code, lines[-1]), (0, line))

    def test_8_temporary_folder_inside_the_project(self):
        project = self.project().ready()
        project.temp = project.root / "temp"
        project.temp.mkdir()
        self.assert_skips(project, f"the temporary folder {project.temp.as_posix()} is inside the project")

    def test_9_packet_folder_cannot_be_written(self):
        project = self.project().ready()
        real = tempfile.mkdtemp

        def full(suffix=None, prefix=None, dir=None):
            if prefix == rr.PACKET_PREFIX:
                raise sim.error(OSError("disk full"))
            return real(suffix, prefix, dir)

        with simulated_errors() as sim, mock.patch.object(tempfile, "mkdtemp", full):
            self.assert_skips(project, "the packet folder could not be written: disk full")
        with simulated_errors() as sim, mock.patch.object(
                rr.json, "dumps", side_effect=sim.side_effect(OSError("disk full"))):
            self.assert_skips(project, "the packet folder could not be written: disk full")  # and the folder is gone

    def test_record_that_cannot_be_written(self):
        project = self.project()
        project.capture()
        with simulated_errors() as sim, mock.patch.object(
                rr, "write_text_atomic", side_effect=sim.side_effect(OSError("read-only"))):
            self.assertEqual(project.packet(), (3, ["skipped: the diff is empty", "record failed: read-only"]))


# --------------------------------------------------------------- check


class IgnoredFolderCheckTest(ReviewCase):
    def test_cache_below_a_rule_for_every_file_does_not_outdate_the_packet(self):
        """Such a rule hides which files another rule names, so a cache looks like a new file."""
        project = self.project()
        project.write(".gitignore", "*\n!*.py\n__pycache__/\n")
        project.write("lib/k.py", "one\n")
        project.git("add", "-f", ".gitignore", "lib/k.py")
        project.commit()
        project.capture("--repo", project.root / "lib")
        project.write("lib/k.py", "two\n")
        project.write("lib/new.py", "in the packet\n")
        code, lines = project.packet()
        self.assertEqual((code, lines[4:]), (0, [
            "not copied: lib/new.py: a rule for every file ignores lib, so the diff lacks it"]), lines)
        folder = Path(lines[0].removeprefix("packet: "))
        rows = [row.replace("src/app.py", "lib/k.py") for row in GOOD_ROWS]
        (folder / "review.md").write_text(report(rows), encoding="utf-8")
        project.write("lib/__pycache__/k.pyc", "a cache\n")
        self.assertEqual(project.check(folder)[0], 0)

    def test_new_file_after_the_packet_makes_it_outdated(self):
        project = self.project()
        project.write("libs/kept/k.py", "one\n")
        project.git("add", "-f", "libs/kept/k.py")
        project.commit()
        project.capture("--repo", project.root / "libs/kept")
        project.write("libs/kept/k.py", "two\n")
        project.write("libs/kept/old.py", "in the packet\n")
        folder = project.packed()
        rows = [row.replace("src/app.py", "libs/kept/k.py") for row in GOOD_ROWS]
        (folder / "review.md").write_text(report(rows), encoding="utf-8")
        self.assertEqual(project.check(folder)[0], 0)
        project.review.unlink()
        project.write("libs/kept/late.py", "after the packet\n")
        code, lines = project.check(folder)
        reason = "the change is not the one that the packet holds, so build a new packet"
        self.assertEqual((code, lines[0]), (4, f"refused: {reason} (different now: libs/kept/late.py)"), lines)


class CheckTest(ReviewCase):
    @classmethod
    def setUpClass(cls):
        holder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(holder.cleanup)
        cls.shared = Project(Path(holder.name).resolve()).ready()
        cls.folder = cls.shared.packed()

    def check_report(self, text, *extra):
        self.shared.review.unlink(missing_ok=True)
        path = self.folder / "review.md"
        path.unlink(missing_ok=True)
        if text is not None:
            path.write_bytes(text if isinstance(text, bytes) else text.encode())
        return self.shared.check(self.folder, *extra)

    def test_good_report(self):
        data = report(GOOD_ROWS).replace("\n", "\r\n").encode() + b"\xff"
        code, lines = self.check_report(data)
        self.assertEqual((code, lines), (0, [
            "counts: DONE 1, PARTIAL 1, MISSING 1, N/A 1 (4 requirements)",
            f"report: {self.shared.review.as_posix()}",
            "candidates: 2 (2 gaps)",
            "- label: release-review-requirement-2", "  class: bug",
            "  claim: Requirement 2 is PARTIAL: only leading spaces",
            "  paths: src/app.py","  acceptance: (1) Requirement 2 holds: The parser reads spaces",
            "  source: Orchestration ABC", "  blocks-session: no",
            "- label: release-review-requirement-3", "  class: bug",
            "  claim: Requirement 3 is MISSING: the help text is unchanged",
            "  paths: none", "  acceptance: (1) Requirement 3 holds: The help text names both",
            "  source: Orchestration ABC", "  blocks-session: no"]))
        header, body = self.shared.review.read_bytes().split(b"\n---\n\n", 1)
        self.assertEqual(body, data)
        self.assertRegex(header.decode(), (
            r"\A# Release Review\n\n\*\*Reviewed:\*\* \d{4}-\d\d-\d\d\n"
            r"\*\*Counts:\*\* DONE 1, PARTIAL 1, MISSING 1, N/A 1 \(4 requirements\)\n"
            rf"\*\*Packet:\*\* {re.escape(self.folder.as_posix())}\n\*\*Repos not reviewed:\*\* none\n\Z"))

    def test_defects(self):
        one, two, three, four = GOOD_ROWS
        good = [one, two, three, four]
        cases = [
            ("1", None, "the reviewer wrote no report"),
            ("2", "All done.\n", "the report holds no verdict table"),
            ("2 in a fence", f"```\n{report(good)}```\n", "the report holds no verdict table"),
            ("3", report([one, two, three]), "requirement 4 has no row"),
            ("4", report([*good, four]), "requirement 4 has 2 rows"),
            ("5", report([*good, "| 5 | More | N/A | - | - | why |"]), 'row "5" names no requirement'),
            ("5 text", report([*good, "| x | More | N/A | - | - | why |"]), 'row "x" names no requirement'),
            ("6", report([one, two, three, "| 4 | Old files | N/A | - | no old file format exists |"]), 'row "4" has 5 cells, expected 6'),
            ("7", report([one, two, three, four.replace("N/A", "OK")]), 'requirement 4: unknown verdict "OK"'),
            ("8", report([one.replace("src/app.py", "n/a"), two, three, four]), "requirement 1: DONE names no file"),
            ("9", report([one, two.replace("parse", "-"), three, four]), "requirement 2: PARTIAL names no function"),
            ("10", report([one.replace("src/app.py", "src/app.py, `src/none.py`"), two, three, four]),
             "requirement 1: src/none.py is not in the diff"),
            ("11", report([one, two, three.replace("the help text is unchanged", "None"), four]),
             "requirement 3: MISSING states no difference"),
        ]
        for name, text, defect in cases:
            with self.subTest(name):
                self.assertEqual(self.check_report(text), (
                    1, [f"refused: {defect}", f"record: {self.shared.review.as_posix()}"]))
                self.assertTrue(self.shared.review.read_text(encoding="utf-8").endswith(
                    f"\nskipped: the review was refused: {defect}\n"))
        self.assertEqual(self.check_report(report(good))[0], 0)

    def refusals(self, text):
        code, lines = self.check_report(text)
        self.assertEqual(code, 1, lines)
        return [line for line in lines if line.startswith("refused: ")]

    def test_cell_without_evidence_is_empty(self):
        for cell in ("\u2014", "\u2013", "none.", "**none**", "n/a", "`-`", "?", "_None_"):
            with self.subTest(cell):
                row = f"| 1 | Reads tabs | PARTIAL | {cell} | {cell} | {cell} |"
                self.assertEqual(self.refusals(report([row, *GOOD_ROWS[1:]])), [
                    "refused: requirement 1: PARTIAL names no file", "refused: requirement 1: PARTIAL names no function",
                    "refused: requirement 1: PARTIAL states no difference"])

    def test_not_applicable_needs_a_reason(self):
        bare = GOOD_ROWS[3].replace("no old file format exists", "n/a")
        self.assertEqual(self.refusals(report([*GOOD_ROWS[:3], bare])), ["refused: requirement 4: N/A states no reason"])
        rows = [f"| {n} | need | N/A | - | - | not needed |" for n in range(1, 5)]
        self.assertEqual(self.refusals(report(rows)), ["refused: every requirement is N/A"])

    def test_verdict_rows_of_the_whole_report_count(self):
        repeated = "refused: requirement 2 has 2 rows"
        changed = GOOD_ROWS[1].replace("PARTIAL", "DONE")
        good = report(GOOD_ROWS)
        for name, extra, expected in (
                ("second table", f"\n{rr.REPORT_HEADER}\n{SEPARATOR}\n{changed}\n",
                 ["refused: the report holds 2 verdict tables", repeated]),
                ("loose row", f"\n{changed}\n", [repeated]),
                ("another header", f"\n| No | What | Verdict |\n|---|---|---|\n{'| 2 | Reads spaces | DONE |'}\n",
                 [repeated, 'refused: row "2" has 3 cells, expected 6'])):
            with self.subTest(name):
                self.assertEqual(self.refusals(good + extra), expected)
                self.assertEqual(self.refusals(extra + good), expected)
        harmless = f"\n| File | Defect |\n|---|---|\n| 2 | a bug |\n\n~~~\n{changed}\n~~~\n"
        self.assertEqual(self.check_report(good + harmless)[0], 0)

    def test_packet_of_another_plan_or_another_text(self):
        project = self.project().ready()
        folder = project.packed()
        (folder / "review.md").write_text(report(GOOD_ROWS), encoding="utf-8")
        self.assertEqual(project.check(folder)[0], 0)
        project.review.unlink()
        copy = project.requirements.read_bytes()
        project.requirements.write_bytes(copy.replace(b"reads tabs", b"reads dots"))
        reason = "the packet was built for another plan or for other requirements"
        self.assertEqual(project.check(folder), (4, [f"refused: {reason}", f"record: {project.review.as_posix()}"]))
        project.requirements.write_bytes(copy)
        (project.plan / "ABC-Master-Plan.md").rename(project.plan / "XYZ-Master-Plan.md")
        code, lines = project.check(folder)
        self.assertEqual((code, lines[0]), (4, f"refused: {reason}"))

    def test_every_defect_is_printed_and_a_later_pass_replaces_the_record(self):
        code, lines = self.check_report(report([GOOD_ROWS[0].replace("parse", ""), *GOOD_ROWS[1:3]]))
        self.assertEqual((code, lines[:2]), (1, [
            "refused: requirement 4 has no row", "refused: requirement 1: DONE names no function"]))
        self.assertIn("refused: requirement 4 has no row (+1 more)", self.shared.review.read_text(encoding="utf-8"))
        (self.folder / "review.md").write_text(report(GOOD_ROWS), encoding="utf-8")
        self.assertEqual(self.shared.check(self.folder)[0], 0)
        finished = self.shared.review.read_bytes()
        self.assertIn(b"**Counts:**", finished)
        (self.folder / "review.md").unlink()
        self.assertEqual(self.shared.check(self.folder), (1, [
            "refused: the reviewer wrote no report",
            f"record kept: {self.shared.review.as_posix()} is no skip record, so it stays as it is"]))
        self.assertEqual(self.shared.review.read_bytes(), finished)

    def test_file_cell_forms(self):
        files = {"src/app.py", "a/deep.py", "odd, name.py"}
        for cell in ("src/app.py", "`src\\app.py`", "a/src/app.py", "b/src/app.py:12", "`files/src/app.py`:3-9",
                     "a/deep.py", "odd, name.py", "src/app.py, a/a/deep.py"):
            with self.subTest(cell):
                self.assertTrue(all(found in files for _name, found in rr._named_files(cell, files)))
        self.assertEqual(rr._named_files("src/other.py", files), [("src/other.py", None)])

    def test_requirements_added_after_the_start_are_named(self):
        """Both additions are of the same day, so only the state of the plan tells them apart."""
        today, mark = rr._today(), ", after the plan started"
        for name, early, late, line in (
                ("none", False, None, None),
                ("early", True, None, None),
                ("late", False, "--request-file", "added after the start: 2 of 6 requirements (5, 6)"),
                ("early and late", True, "--item-file", "added after the start: 2 of 7 requirements (6, 7)")):
            with self.subTest(name):
                project = self.project()
                self.assertEqual(project.capture()[0], 0)
                sources = []
                if early:
                    source = project.write("planwise/early.md", "- Early need\n")
                    self.assertEqual(project.run("add-request", "--copy", project.requirements, "--request-file", source)[0], 0)
                    sources.append(f"**Source:** request `planwise/early.md` (added {today})")
                project.start()
                if late:
                    source = project.write("planwise/late.md", "# Late\n\n## Acceptance Criteria\n\n- Late need\n- Later need\n")
                    self.assertEqual(project.run("add-request", "--copy", project.requirements, late, source)[0], 0)
                    kind = late.removeprefix("--").removesuffix("-file")
                    sources.append(f"**Source:** {kind} `planwise/late.md` (added {today}{mark})")
                header = project.requirements.read_text(encoding="utf-8").splitlines()
                self.assertEqual([text for text in header if "(added " in text], sources)

                project.write("src/app.py", "two\n")
                folder = project.packed()
                for file in ("items.txt", "task-statement.txt", "packet.json"):
                    text = (folder / file).read_text(encoding="utf-8")
                    self.assertNotIn("after the plan started", text)
                    self.assertNotIn("added after the start", text.lower())
                count = 4 + early + 2 * bool(late)
                rows = [*GOOD_ROWS, *(f"| {n} | Need | MISSING | none | none | searched the diff |" for n in range(5, count + 1))]
                (folder / "review.md").write_text(report(rows), encoding="utf-8")
                code, lines = project.check(folder)
                self.assertEqual(code, 0, lines)
                self.assertEqual(lines[0], f"counts: DONE 1, PARTIAL 1, MISSING {count - 3}, N/A 1 ({count} requirements)")
                self.assertEqual([text for text in lines if "after the start" in text], [line] if line else [])
                filed = project.review.read_text(encoding="utf-8").split("\n---\n", 1)[0]
                if line:
                    self.assertEqual(lines[1], line)
                    self.assertTrue(filed.endswith(f"\n**Repos not reviewed:** none\n**A{line[1:].replace(':', ':**', 1)}\n"), filed)
                else:
                    self.assertNotIn("after the start", filed)

    def test_report_that_cannot_be_filed(self):
        with simulated_errors() as sim, mock.patch.object(
                rr, "replace_retrying", side_effect=sim.side_effect(OSError("held"))):
            code, lines = self.check_report(report(GOOD_ROWS))
        self.assertEqual((code, lines), (4, [f"refused: could not write {self.shared.review.as_posix()}: held"]))
        self.assertEqual([path.name for path in self.shared.plan.glob("*.tmp")], [])

    def test_wrong_packet_folder(self):
        for folder in (self.shared.root, self.shared.temp / "gone", self.shared.temp / "planwise-release-review-gone"):
            with self.subTest(folder.name):
                self.assertEqual(self.shared.check(folder), (2, [f"error: {folder.as_posix()} is not a packet folder"]))

    def test_unusable_packet(self):
        self.shared.review.unlink(missing_ok=True)
        with tempfile.TemporaryDirectory(prefix="planwise-release-review-", dir=self.shared.temp) as name:
            folder = Path(name).resolve()
            for text in (None, "{", "[]", "{}", '{"files": 3}'):
                with self.subTest(text):
                    if text is not None:
                        (folder / "packet.json").write_text(text, encoding="utf-8")
                    self.assertEqual(self.shared.check(folder), (4, [
                        f"refused: the packet {folder.as_posix()} cannot be used, so build a new packet",
                        f"record: {self.shared.review.as_posix()}"]))

    def test_requirements_copy_that_is_gone(self):
        project = self.project().ready()
        folder = project.packed()
        project.requirements.unlink()
        self.assertEqual(project.check(folder), (
            2, [f"error: the requirements file {project.requirements.as_posix()} cannot be read"]))


class ItemSectionsTest(ReviewCase):
    """Which part of a backlog item the reviewer gets."""

    CASES = (
        ("a quoted heading ends no section",
         "## Acceptance Criteria\n\n- a\n\n> ## Note\n> text\n\n- b\n\n## Resolution\n\n- no\n", ["a", "text", "b"]),
        ("a quoted asking heading opens none", "## Notes\n\n> ## Summary\n>\n> - no\n\n## Problem\n\n- a\n", ["a"]),
        ("a suffix", "## Summary\n\nno\n\n## Acceptance Criteria (v2)\n\n- a\n\n## Notes\n\n- no\n", ["a"]),
        ("a date suffix", "## Summary (as filed 2026-10-07)\n\na\n\n## Proposed Solution\n\nno\n", ["a"]),
        ("a number and code marks", "## 1. Notes\n\nno\n\n## 2.1 `Acceptance  Criteria`:\n\n- a\n", ["a"]),
        ("a longer word is another title", "## Problem-solving\n\nno\n\n## Problems\n\nno\n\n## Problem\n\na\n", ["a"]),
        ("below a heading that does not ask",
         "# Title\n\n## Proposed Solution\n\n### Summary\n\nno\n\n#### Acceptance Criteria\n\n- no\n\n## Problem\n\na\n", ["a"]),
        ("below one that asks", "## Problem\n\nno\n\n### Acceptance Criteria\n\n- a\n\n## Resolution\n\nno\n", ["a"]),
        ("a title at the second level", "## The parser\n\n### Summary\n\na\n\n### Proposed Solution\n\nno\n", ["a"]),
        ("a solution inside an asking section",
         "## Problem\n\na\n\n### Proposed Solution\n\nno\n\n#### Step\n\nno\n\n### Impact\n\nb\n", ["a", "b"]),
        ("underlined headings",
         "The parser\n==========\n\nSummary\n-------\n\na\n\nProposed Solution\n-----------------\n\nno\n", ["a"]),
        ("criteria that hold only a comment",
         "## Summary\n\na\n\n## Proposed Solution\n\nno\n\n## Acceptance Criteria\n\n<!-- to do -->\n", ["a"]),
        ("no asking section with an item", "## Summary\n\n<!-- to do -->\n\n## Notes\n\na\n", ["a"]),
        ("below a neutral heading",
         "# Title\n\n## Requirements\n\nno\n\n### Acceptance Criteria\n\n- a\n\n## Details\n\nno\n\n### Acceptance Criteria\n\n- b\n",
         ["a", "b"]),
        ("below other headings that carry no requirement",
         ("## Verification\n\n### Acceptance Criteria\n\n- no\n\n## Notes (old)\n\n### Summary\n\nno\n\n## Open Questions\n\n"
          "### Problem\n\nno\n\n## Problem\n\na\n"), ["a"]),
        ("a title that starts like a solution",
         "# Resolution of names fails\n\n## Summary\n\na\n\n## Proposed Solution\n\nno\n\n## Verification\n\nno\n", ["a"]),
        ("a title that starts like a question",
         "# Problem with tabs\n\n## Summary\n\na\n\n## Proposed Solution\n\nno\n\n## Verification\n\nno\n", ["a"]),
        ("a title that is a section name", "# Problem\n\n## Summary\n\na\n\n## Resolution\n\nno\n", ["a"]),
        ("sections at the first level", "# Summary\n\na\n\n# Proposed Solution\n\nno\n", ["a"]),
        ("a suffix in words", "## Summary of the solution\n\nno\n\n## Problem Statement\n\nb\n\n## Problem\n\na\n", ["b", "a"]),
        ("suffixes after a mark or a number",
         "## Summary: details\n\na\n\n## Notes\n\nno\n\n## Problem 2\n\nb\n\n## Summary - v2\n\nc\n", ["a", "b", "c"]),
        ("criteria with any suffix", "## Problem\n\nno\n\n## Acceptance Criteria for the parser\n\n- a\n", ["a"]),
    )

    def test_sections(self):
        for name, text, expected in self.CASES:
            with self.subTest(name):
                self.assertEqual(rr.requirement_items("item", text), expected)
                statement = rr._item_statement(text)
                for item in expected:
                    self.assertIn(item, statement)
                if name not in ("a suffix", "below one that asks", "no asking section with an item", "criteria with any suffix"):
                    self.assertNotRegex(statement, r"\bno\b")

    def test_item_file_that_yields_nothing_is_named(self):
        project = self.project()
        empty, full = project.root.parent / "empty.md", project.root.parent / "full.md"
        empty.write_text("# Title\n\n## Summary\n\n<!-- to do -->\n", encoding="utf-8")
        full.write_text("# Title\n\n## Summary\n\nIt fails\n", encoding="utf-8")
        code, lines = project.capture(source=("--item-file", empty, "--item-file", full))
        self.assertEqual((code, lines[1], lines[-1]), (0, "items: 1", f"note: {empty.as_posix()} yields no requirement"))


class LayoutTest(ReviewCase):
    """Folders and git settings that decide what the packet holds."""

    def files(self, folder):
        return json.loads((folder / "packet.json").read_text(encoding="utf-8"))["files"]

    def drop_git(self, repo):
        shutil.rmtree(repo / ".git", onexc=lambda _call, path, _exc: (Path(path).chmod(0o700), Path(path).unlink()))

    def nested(self, project, name="vendor/kit"):
        project.write(f"{name}/core.py", "core\n")
        project.init(project.root / name)
        project.age(project.root / name)
        return project.root / name

    UNNAMED = "it is a nested repo that the requirements file does not name"

    def test_plan_files_inside_an_unnamed_nested_repo(self):
        for name in ("untracked", "tracked", "ignored"):
            with self.subTest(name):
                project = self.project()
                project.config.write_text("project:\n  name: sample\n  plans_dir: ../tools/deep/plans\n", encoding="utf-8")
                moved = project.root / "tools" / "deep" / "plans" / "Sample"
                moved.parent.mkdir(parents=True)
                shutil.move(project.plan, moved)
                project.plan = moved
                project.init(project.root / "tools")
                project.age(project.root / "tools")
                if name == "tracked":
                    project.commit()
                if name == "ignored":
                    project.write(".gitignore", "libs/\ntools/\n")
                    project.commit()
                project.ready()
                project.write("tools/deep/plans/Sample/notes.md", "claims\n")
                code, lines = project.packet()
                notes = [] if name == "ignored" else [f"not copied: tools: {self.UNNAMED}"]
                self.assertEqual((code, lines[2], lines[4:]), (0, "files: 1", notes), lines)
                folder = Path(lines[0].removeprefix("packet: "))
                self.assertEqual(self.files(folder), ["src/app.py"])

    def test_path_that_git_refuses_is_left_out_alone(self):
        project = self.project().ready()
        project.write("src/git~1", "x\n")  # git takes no name that Windows can read as `.git`
        notes = ["not copied: src/git~1: git cannot take it (error: invalid path 'src/git~1')"]
        if sys.platform == "win32":
            device = "\\\\?\\" + str(project.root / "nul")
            with open(device, "w", encoding="utf-8") as handle:
                handle.write("x")
            self.addCleanup(os.remove, device)
            notes.insert(0, "not copied: nul: git cannot take it (error: invalid path 'nul')")
        code, lines = project.packet()
        self.assertEqual((code, lines[2], lines[4:]), (0, "files: 1", notes))

    def test_file_that_git_cannot_read_is_left_out_alone(self):
        project = self.project().ready()
        shut = project.write("src/old.py", "changed\n")
        shut.chmod(0)
        self.addCleanup(shut.chmod, 0o600)
        try:
            shut.read_bytes()
            files, notes = 2, 0  # Windows and a root user can read every file here
        except PermissionError:
            files, notes = 1, 1
        code, lines = project.packet()
        left_out = [line for line in lines if line.startswith("not copied: src/old.py: git cannot take it")]
        self.assertEqual((code, lines[2], len(left_out)), (0, f"files: {files}", notes), lines)

    def test_error_texts_that_name_a_path(self):
        for text, path in (("error: open(\"sub/a b.txt\"): Permission denied\nfatal: cannot hash sub/a b.txt", "a b.txt"),
                           ("warning: x\nerror: unable to index file 'sub/c'\nfatal: adding files failed", "c"),
                           ("fatal: cannot hash sub/d", "d"), ("fatal: bad index file", None), ("", None)):
            with self.subTest(text):
                self.assertEqual(rr._refused_path(text, "sub/"), path)

    def test_folder_that_git_cannot_open_is_reported(self):
        project = self.project().ready()
        project.write("closed/x.py", "x\n")
        with locked_folder(project.root / "closed") as held:
            _code, lines = project.packet()
        if held:  # a root user can open every folder
            self.assertTrue([line for line in lines if line.startswith("not copied: closed: git cannot open it")], lines)

    def test_nested_repos_that_nobody_reviewed_are_in_the_report(self):
        project = self.project()
        project.capture()
        self.nested(project)
        unborn = project.root / "vendor" / "new"
        unborn.mkdir()
        project.git("init", "-q", repo=unborn)
        project.write("src/app.py", "two\n")
        folder = project.packed()
        reasons = {"vendor/new": "it is a nested repo with no commit, and the requirements file does not name it",
                   "vendor/kit": self.UNNAMED}
        manifest = json.loads((folder / "packet.json").read_text(encoding="utf-8"))
        self.assertEqual({repo["label"]: repo["reason"] for repo in manifest["skipped_repos"]}, reasons)
        (folder / "review.md").write_text(report(GOOD_ROWS), encoding="utf-8")
        self.assertEqual(project.check(folder)[0], 0)
        written = project.review.read_text(encoding="utf-8")
        line = next(line for line in written.splitlines() if line.startswith("**Repos not reviewed:**"))
        for label, reason in reasons.items():
            self.assertIn(f"{label}: {reason}", line)

    def test_no_user_setting_changes_the_diff(self):
        project = self.project()
        kit = self.nested(project)
        project.write("src/long.py", "1\n2\n3\n4\n5\n")
        project.commit()
        project.capture()
        project.write("vendor/kit/core.py", "changed\n")
        project.commit(kit)
        project.write("src/long.py", "1\n2\nthree\n4\n5\n")
        plain = (project.packed() / "candidate.diff").read_bytes()
        self.assertIn(b"+Subproject commit ", plain)
        self.assertIn(b"\n 1\n 2\n-3\n+three\n 4\n 5\n", plain)
        for key, value in (("diff.ignoreSubmodules", "all"), ("diff.submodule", "log"), ("diff.context", "0"),
                           ("diff.interHunkContext", "9"), ("diff.noprefix", "true"), ("diff.mnemonicPrefix", "true"),
                           ("diff.algorithm", "patience"), ("diff.suppressBlankEmpty", "true"), ("core.abbrev", "20"),
                           ("diff.indentHeuristic", "false"), ("diff.renames", "copies"), ("color.ui", "always"),
                           ("diff.autoRefreshIndex", "false")):
            project.git("config", key, value)
        os.utime(project.root / "src/old.py", (1_600_000_000, 1_600_000_000))  # touched, and not changed
        order = project.root.parent / "order"
        order.write_text("vendor/*\nsrc/*\n", encoding="utf-8")
        project.git("config", "diff.orderFile", order.as_posix())
        with mock.patch.dict(os.environ, {"GIT_DIFF_OPTS": "-u0", "GIT_LITERAL_PATHSPECS": "1", "GIT_EXTERNAL_DIFF": "false"}):
            self.assertEqual((project.packed() / "candidate.diff").read_bytes(), plain)

    def test_planwise_folder_that_is_its_own_repository(self):
        project = self.project()
        project.git("rm", "-r", "-q", "--cached", "planwise")
        project.git("commit", "-q", "-m", "the planwise folder moves out")
        project.init(project.planwise)
        bases = [f"base: . {project.git('rev-parse', 'HEAD')}",
                 f"base: planwise {project.git('rev-parse', 'HEAD', repo=project.planwise)}"]
        self.assertEqual(project.capture()[1][2:], bases)
        project.write("src/app.py", "two\n")
        project.write("planwise/notes.md", "claims\n")
        code, lines = project.packet()
        self.assertEqual((code, lines[2:]), (0, [
            "files: 1", bases[0], "repo skipped: planwise: it holds planwise files only"]))

    def test_config_at_the_root_of_a_project_in_a_larger_repository(self):
        for name, settings, plans in (("default folders", "", "Plans"), ("one planwise folder", (
                "  plans_dir: pw/Plans\n  backlog_dir: pw/Backlog\n  lessons_dir: pw/Lessons\n"), "pw/Plans")):
            with self.subTest(name):
                project = self.project()
                self.drop_git(project.root)
                shutil.move(project.planwise / "Plans", project.root / "moved")
                shutil.rmtree(project.planwise)
                (project.root / plans).parent.mkdir(exist_ok=True)
                (project.root / "moved").rename(project.root / plans)
                project.plan = project.root / plans / "Sample"
                project.config = project.root / "config.yaml"
                project.config.write_text(f"project:\n  name: sample\n{settings}", encoding="utf-8")
                big = project.root.parent
                project.init(big)
                self.assertEqual(project.capture()[1][2], f"base: . {project.git('rev-parse', 'HEAD', repo=big)}")
                project.write("src/app.py", "two\n")
                project.write("config.yaml", project.config.read_text(encoding="utf-8") + "# claims\n")
                project.write(f"{plans}/Sample/notes.md", "claims\n")
                self.assertEqual(self.files(project.packed()), ["src/app.py"])

    def test_check_of_an_outdated_packet(self):
        project = self.project().ready()
        folder = project.packed()
        (folder / "review.md").write_text(report(GOOD_ROWS), encoding="utf-8")
        project.write("planwise/Plans/Sample/notes.md", "written after the packet\n")
        project.commit()  # the same content, now committed
        self.assertEqual(project.check(folder)[0], 0)
        project.review.unlink()
        for name, path in (("changed", "src/app.py"), ("new", "src/late.py")):
            with self.subTest(name):
                project.write(path, "three\n")
                names = "src/app.py" if name == "changed" else "src/app.py, src/late.py"
                self.assertEqual(project.check(folder), (4, [
                    f"refused: the change is not the one that the packet holds, so build a new packet (different now: {names})",
                    f"record: {project.review.as_posix()}"]))
        project.write("src/app.py", "two\n")
        for n in range(6):
            project.write(f"src/more{n}.py", "more\n")
        self.assertIn("(different now: src/late.py, src/more0.py, src/more1.py, src/more2.py, src/more3.py and 2 more)",
                      project.check(folder)[1][0])

    def test_git_failure_in_the_second_comparison(self):
        project = self.project(nested=True)
        project.capture("--repo", project.root, "--repo", project.nested)
        project.write("src/app.py", "two\n")  # the nested repo has no change, so the diff alone tells nothing
        folder = project.packed()
        (folder / "review.md").write_text(report(GOOD_ROWS), encoding="utf-8")
        real = subprocess.run

        def failing(command, *args, **options):
            if Path(options["cwd"]) == project.nested:
                raise sim.error(OSError("no git here"))
            return real(command, *args, **options)

        with simulated_errors() as sim, mock.patch.object(rr.subprocess, "run", failing):
            self.assertEqual(project.check(folder), (4, [
                ("refused: the change could not be compared again (libs/engine: git failed: no git here), "
                 "so run check again on the same packet"), f"record: {project.review.as_posix()}"]))
        self.assertEqual(project.check(folder)[0], 0)

    def test_path_that_git_refuses_only_in_the_second_comparison(self):
        project = self.project().ready()
        project.write("src/new.py", "new\n")
        folder = project.packed()
        real = rr._read_change

        def refusing(folder, base, name, excluded, *args):
            if "src/new.py" not in excluded:
                raise rr.GitFailed("fatal: cannot hash src/new.py", "fatal: cannot hash src/new.py")
            return real(folder, base, name, excluded, *args)

        with mock.patch.object(rr, "_read_change", refusing):
            code, lines = project.check(folder)
        self.assertEqual((code, lines[0]), (4, (
            "refused: the change could not be compared again (src/new.py: git cannot take it "
            "(fatal: cannot hash src/new.py)), so run check again on the same packet")))

    def test_planwise_root_key_decides_the_layout(self):
        for value, folder, flat in ((".", "planwise", True), ("./", "app", True), ("pm", "pm", False),
                                    ("planwise", "Planwise", False)):
            with self.subTest(value, folder=folder), tempfile.TemporaryDirectory() as name:
                root = Path(name).resolve() / folder
                (root / "src").mkdir(parents=True)
                if not flat:  # a sign that a guess reads as a flat layout
                    (root / ".claude" / "rules" / "planwise").mkdir(parents=True)
                config = {"_planwise_root": root, "_project_root": root.parent, "project": {"planwise_root": value}}
                self.assertEqual(rr._project_root(config), root if flat else root.parent)

    def test_nested_repo_with_uncommitted_changes_starts_no_review(self):
        project = self.project()
        self.nested(project)
        self.nested(project, "vendor/two")
        project.commit()
        project.capture()
        project.write("vendor/kit/new.py", "untracked\n")
        project.write("vendor/two/core.py", "edited\n")
        reason = "it is a nested repo with uncommitted changes, and the requirements file does not name it"
        notes = [f"not copied: vendor/{name}: {reason}" for name in ("kit", "two")]
        self.assertEqual(project.packet()[1][:3], [*notes, f"skipped: the diff is empty ({'; '.join(notes)})"])
        project.write("src/app.py", "two\n")
        self.assertEqual(self.files(project.packed()), ["src/app.py"])

    def test_installed_rules_stay_out(self):
        project = self.project()
        project.write(".claude/rules/planwise/style.md", "old\n")
        project.commit()
        project.ready()
        project.write(".claude/rules/planwise/style.md", "new\n")
        project.write(".claude/rules/planwise/more.md", "new\n")
        project.write(".claude/rules/mine.md", "new\n")
        self.assertEqual(self.files(project.packed()), [".claude/rules/mine.md", "src/app.py"])

    def test_partial_verdict_on_a_repo_that_the_packet_does_not_hold(self):
        project = self.project()
        plain = project.root.parent / "kit"
        plain.mkdir()
        project.capture("--repo", project.root, "--repo", plain)
        project.write("src/app.py", "two\n")
        folder = project.packed()

        def check(cells, *extra):
            rows = [GOOD_ROWS[0], f"| 2 | Reads spaces | PARTIAL | {cells} |", *GOOD_ROWS[2:]]
            (folder / "review.md").write_text(report(rows), encoding="utf-8")
            project.review.unlink(missing_ok=True)
            return project.check(folder, *extra)

        for text in ("may be met in kit", "see `kit`.", "kit/src may hold it", "(kit)"):
            with self.subTest(text):
                code, lines = check(f"- | none | {text}")
                self.assertEqual(code, 0, lines)
                self.assertIn(f"  claim: Requirement 2 is PARTIAL: {text} (not reviewed in {plain.as_posix()})", lines)
                self.assertIn(f"  paths: {plain.as_posix()}", lines)
        refused = [f"refused: requirement 2: PARTIAL names no {what}" for what in ("file", "function")]
        for text in ("may be met elsewhere", "see the toolkit", "see kit-tools", "see vendor/kit", "see kit.py"):
            with self.subTest(text):
                code, lines = check(f"- | none | {text}")
                self.assertEqual((code, lines[:2]), (1, refused))
        self.assertEqual(check("src/app.py | - | may be met in kit")[1][0], refused[1])
        _code, lines = check("- | - | may be met in kit", "--free-slots", 1)
        self.assertIn(f"Requirement 2 is PARTIAL: may be met in kit (not reviewed in {plain.as_posix()}); Requirement 3", lines[5])
        self.assertEqual(lines[6], f"  paths: {plain.as_posix()}")

    def test_label_of_the_project_root_counts_in_code_marks_only(self):
        self.assertEqual(rr._named_labels("may be in `.`", {".", "kit"}), ["."])
        self.assertEqual(rr._named_labels("may be there. Or not.", {"."}), [])
        self.assertEqual(rr._named_labels("in vendor/kit", {"vendor", "vendor/kit"}), ["vendor/kit"])

    def test_good_report_overwrites_no_other_file(self):
        project = self.project().ready()
        folder = project.packed()
        (folder / "review.md").write_text(report(GOOD_ROWS), encoding="utf-8")
        for data in (b"my own notes\n", b"# Release Review\n\n**Counts:** DONE 4\n"):
            with self.subTest(data):
                project.review.write_bytes(data)
                self.assertEqual(project.check(folder), (4, [
                    f"refused: {project.review.as_posix()} is no skip record, so the review is not filed over it"]))
                self.assertEqual(project.review.read_bytes(), data)

    def test_paths_of_a_repo_outside_the_project(self):
        project = self.project()
        outside = project.root.parent / "src"
        outside.mkdir()
        (outside / "x.py").write_text("x\n", encoding="utf-8")
        project.init(outside)
        project.capture("--repo", project.root, "--repo", outside)
        (outside / "x.py").write_text("y\n", encoding="utf-8")
        project.write("src/app.py", "two\n")
        folder = project.packed()
        cell = "src-2/x.py:4, `b/src/app.py`"
        rows = [f"| {n} | need | PARTIAL | {cell} | parse | a gap |" for n in range(1, 5)]
        (folder / "review.md").write_text(report(rows), encoding="utf-8")
        for slots in (1, 8):
            with self.subTest(slots):
                project.review.unlink(missing_ok=True)
                paths = [line for line in project.check(folder, "--free-slots", slots)[1] if line.startswith("  paths: ")]
                self.assertEqual(paths, [f"  paths: {outside.as_posix()}/x.py, src/app.py"] * (1 if slots == 1 else 4))


class FoldingTest(ReviewCase):
    MISSING = frozenset({5, 14, 22, 33})
    PARTIAL = frozenset({2, 7, 9, 11, 17, 20, 25, 28, 30})
    GAPS = frozenset({2, 5, 7, 9, 11, 14, 17, 20, 22, 25, 28, 30, 33})
    NOT_APPLICABLE = frozenset({1, 34})

    @classmethod
    def setUpClass(cls):
        holder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(holder.cleanup)
        cls.shared = Project(Path(holder.name).resolve())
        cls.shared.request.write_text("".join(f"- need {n}\n" for n in range(1, 35)), encoding="utf-8")
        cls.shared.ready()
        cls.folder = cls.shared.packed()

    def candidates(self, gaps, *extra):
        """(the `candidates:` line, the block lines, how many blocks the run driver counts)."""
        rows = []
        for n in range(1, 35):
            verdict = "DONE"
            if n in gaps:
                verdict = "MISSING" if n in self.MISSING else "PARTIAL"
            elif n in self.NOT_APPLICABLE:
                verdict = "N/A"
            where = "- | -" if verdict in ("MISSING", "N/A") else "src/app.py | parse"
            rows.append(f"| {n} | need | {verdict} | {where} | {f'gap {n}' if n in gaps else 'a reason'} |")
        (self.folder / "review.md").write_text(report(rows), encoding="utf-8")
        self.shared.review.unlink(missing_ok=True)
        code, lines = self.shared.check(self.folder, *extra)
        self.assertEqual(code, 0, lines)
        self.counts = lines[0]
        printed = self.shared.root.parent / "candidates.md"
        printed.write_text("\n".join(lines[3:]) + "\n", encoding="utf-8")
        return lines[2], lines[3:], auto_run.count_candidates(printed)

    def claimed(self, blocks):
        claims = [line for line in blocks if line.startswith("  claim: ")]
        return [int(n) for line in claims for n in re.findall(r"Requirement ([0-9]+) is", line)]

    def test_13_gaps_in_8_slots(self):
        summary, blocks, count = self.candidates(self.GAPS)
        self.assertEqual(self.counts, "counts: DONE 19, PARTIAL 9, MISSING 4, N/A 2 (34 requirements)")
        self.assertEqual((summary, count), ("candidates: 8 (13 gaps)", 8))
        self.assertEqual(self.claimed(blocks), sorted(self.GAPS))
        last = blocks[-7:]
        self.assertEqual(last[0], "- label: release-review-remaining-6")
        self.assertIn("Requirement 20 is PARTIAL: gap 20; Requirement 22 is MISSING: gap 22", last[2])
        self.assertEqual(last[3], "  paths: src/app.py")
        self.assertEqual(last[4], "  acceptance: " + " ".join(
            f"({k}) Requirement {n} holds: need {n}" for k, n in enumerate((20, 22, 25, 28, 30, 33), start=1)))

    def test_as_many_gaps_as_slots(self):
        eight = set(sorted(self.GAPS)[:8])
        summary, blocks, count = self.candidates(eight, "--free-slots", 8)
        self.assertEqual((summary, count), ("candidates: 8 (8 gaps)", 8))
        self.assertNotIn("remaining", "\n".join(blocks))

    def test_one_slot_takes_every_gap(self):
        summary, blocks, count = self.candidates(self.GAPS, "--free-slots", 1)
        self.assertEqual((summary, count), ("candidates: 1 (13 gaps)", 1))
        self.assertEqual(self.claimed(blocks), sorted(self.GAPS))

    def test_no_slot(self):
        for slots in (0, -3):
            with self.subTest(slots):
                self.assertEqual(self.candidates(self.GAPS, "--free-slots", slots), (
                    "candidates: 0 (13 gaps, no free slot)", [], 0))
        self.assertEqual(self.candidates(set(), "--free-slots", 0), ("candidates: 0 (0 gaps)", [], 0))

    def test_default_is_the_session_cap(self):
        self.assertEqual(rr.DEFAULT_FREE_SLOTS, auto_run.MAX_ITEMS_PER_SESSION)


if __name__ == "__main__":
    unittest.main()
