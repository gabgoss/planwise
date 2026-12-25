"""`release_review.py`: the requirements copy, the reviewer's packet and the report check.

Every fixture project is a real git repository under a temporary folder, and each command runs
through `main()`, so a test reads the lines and the exit code that a handler reads.
"""

import contextlib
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
from simulated_error import locked_folder, simulated_errors

BEGIN = b"<!-- requirements:begin -->\n"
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
        for key, value in (("user.name", "t"), ("user.email", "t@t"), ("commit.gpgsign", "false"),
                           ("core.autocrlf", "false")):
            self.git("config", key, value, repo=repo)
        self.commit(repo)

    def commit(self, repo=None):
        self.git("add", "--all", repo=repo)
        self.git("commit", "-q", "-m", "step", repo=repo)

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
                    r"\A# Requirements\n\n\*\*Captured:\*\* \d{4}-\d\d-\d\d\n\*\*Kind:\*\* request\n"
                    rf"\*\*Base commit:\*\* `\.` {head}\n\n\Z"))

    def test_byte_order_mark_is_dropped(self):
        project = self.project()
        project.request.write_bytes(b"\xef\xbb\xbf- a\n")
        self.assertEqual(project.capture()[0], 0)
        self.assertEqual(project.requirements.read_bytes().split(BEGIN)[1], b"- a\n")

    def test_second_capture_changes_no_byte(self):
        project = self.project()
        project.capture()
        before = project.requirements.read_bytes()
        project.request.write_bytes(b"- other\n")
        path = project.requirements.as_posix()
        self.assertEqual(project.capture(), (
            1, [f"refused: {path} already exists, and a requirements copy is never overwritten"]))
        self.assertEqual(project.requirements.read_bytes(), before)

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
            f"base: {empty.as_posix()} none (no commit)"])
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
        cases = [
            ("missing", None, (), f"{source} does not exist or cannot be read"),
            ("empty", b" \r\n\n", (), f"{source} holds no text"),
            ("encoding", b"\xff\xfe-\x00", (), f"{source} is not UTF-8"),
            ("begin line", b"- a\r\n<!-- requirements:begin -->\r\n- b", (), f"{source} holds a requirements:begin line"),
            ("repo", b"- a\n", ("--repo", gone), f"{gone.as_posix()} is not a folder"),
        ]
        for name, data, extra, reason in cases:
            with self.subTest(name):
                project.request.unlink(missing_ok=True)
                if data is not None:
                    project.request.write_bytes(data)
                self.assertEqual(project.capture(*extra), (1, [f"refused: {reason}"]))
                self.assertFalse(project.requirements.exists())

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
                           ("two kinds", (*base, "--abbrev", "ABC", *source, "--design-file", project.request)),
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


# --------------------------------------------------- requirement items


ITEM_CASES = [
    ("1 frontmatter, comments, headings and rules", "request",
     "---\ntitle: x\n---\n# Head\n\nKeep this <!-- not\nthis --> text\n\n***\n\n<!-- gone -->\nTitle\n=====\n\nAnd this\n",
     ["Keep this text", "And this"]),
    ("1 a rule at the start is no frontmatter", "request", "---\nDo the work\n---\n", ["Do the work"]),
    ("1 a comment in a code span is text", "request", "Drop `<!-- x -->` marks\n\nNever closed <!-- here\n",
     ["Drop `<!-- x -->` marks", "Never closed <!-- here"]),
    ("2 a fence is never an item", "request",
     "- Run it\n  ```\n  - not an item\n  ```\n  and read it\n\nPlain\n~~~\ncode\n~~~\n- Last\n",
     ["Run it and read it", "Plain", "Last"]),
    ("2 a fence after a colon", "request", "It prints:\n```\nx\n```\n- Next\n", ["It prints:", "Next"]),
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
     "```foo``` must work\n\n- a\n- b\n\n```\ncode\n```\n", ["```foo``` must work", "a", "b"]),
    ("2 a fence closes with its own mark", "request",
     "~~~\n```\ncode\n~~~\n- a\n\n````\n```\ncode\n````\n- b\n\n> ~~~\n> ```\n> ~~~\n> - c\n", ["a", "b", "c"]),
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
        project.write("vendor/kit/core.py", "core\n")
        line = "repo skipped: vendor/kit: no base commit was recorded (no commit)"
        self.assertEqual(project.packet()[1][:2], [line, f"skipped: the diff is empty ({line})"])
        project.write("src/app.py", "two\n")
        code, lines = project.packet()
        self.assertEqual((code, lines[2], lines[4:]), (0, "files: 1", [line]))

    def test_nested_repo_that_the_copy_does_not_name_is_reported(self):
        project = self.project()
        project.capture()
        self.unignored_repo(project)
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
                (".", "none (no commit)", "no base commit was recorded (no commit)"),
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
