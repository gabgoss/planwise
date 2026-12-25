"""Tests for the requirements capture of both authoring routes.

A standard plan runs `release_review.py capture` before its first `build`. A plan chain captures
inside `plan_build.py register`. Each project is a real git repository, and each capture, register
and build is the real one. A sentence of a handler that no test can run gets a pin on its text.
"""

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.dont_write_bytecode = True
PLUGIN = Path(__file__).resolve().parent.parent / "plugins" / "planwise"
HANDLERS = PLUGIN / "handlers"
POLICY = PLUGIN / "references" / "auto-mode-policy.md"
sys.path.insert(0, str(PLUGIN / "scripts"))

import plan_build as pb
import scaffold_plan as sp
from test_plan_build import _write_spec, bodies_set, make_spec
from test_plan_build_register import (
    ABBREV,
    COPY_NAME,
    DATE,
    PLAN,
    SOURCE,
    STUB_NAME,
    Tree,
    first_line,
    refused_once,
)

BEGIN = b"<!-- requirements:begin -->\n"
REQUIREMENTS_NAME = f"{ABBREV}-Requirements.md"
VALUE = f"../Plan-Build/{PLAN}/{REQUIREMENTS_NAME}"
REQUEST = b"Load the rows.\r\n\nPrint the total.\n"  # mixed line endings stay as they are
ITEM_ONE = b"# Load rows\n\n## Summary\n\nRows are lost.\n\n## Acceptance Criteria\n\n- Every row loads.\n- A bad row is named.\n"
ITEM_TWO = b"# Print totals\n\n## Acceptance Criteria\n\n- The total prints last.\n"
NOTES = b"Keep the old command name.\n"
NO_SOURCE_LINE = "requirements: none, because the call names no source"
OFF_LINE = "skipped: context.release_review is off"


def git(folder, *args):
    done = subprocess.run(["git", *args], cwd=folder, stdin=subprocess.DEVNULL, capture_output=True, text=True, check=True)
    return done.stdout.strip()


def cli(script, *args, stdin=b""):
    """(exit code, output lines) of one command with `stdin` on its standard input."""
    done = subprocess.run([sys.executable, "-B", str(PLUGIN / "scripts" / script), *map(str, args)], input=stdin,
                          capture_output=True, env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"), check=False, timeout=120)
    return done.returncode, (done.stdout + done.stderr).decode("utf-8").splitlines()


def make_repo(folder):
    """A repository with one commit of everything in `folder`. Returns the commit."""
    git(folder, "init", "-q")
    for key, value in (("user.name", "t"), ("user.email", "t@t"), ("commit.gpgsign", "false"), ("core.autocrlf", "false")):
        git(folder, "config", key, value)
    git(folder, "add", "-A")
    git(folder, "commit", "-q", "-m", "start")
    return git(folder, "rev-parse", "HEAD")


class Project(Tree):
    """The register tree as a git repository, with one tracked source file and the request files."""

    def __init__(self, tmp_path, capsys, config_extra=""):
        super().__init__(tmp_path, capsys, config_extra=config_extra)
        self.app = self.root / "src" / "app.py"
        self.app.parent.mkdir()
        self.app.write_bytes(b"one\n")
        (self.root / ".gitignore").write_bytes(b"vendor/\n")
        self.head = make_repo(self.root)
        self.request = self.source("request.md", REQUEST)
        self.copy = self.bodies / REQUIREMENTS_NAME

    def source(self, name, data):
        path = self.base / name
        path.write_bytes(data)
        return path

    def items(self):
        return [self.source("item-1.md", ITEM_ONE), self.source("item-2.md", ITEM_TWO)]

    def nested(self):
        """(folder, commit) of a repository inside the project that the project's git ignores."""
        kit = self.root / "vendor" / "kit"
        kit.mkdir(parents=True)
        (kit / "core.py").write_bytes(b"core\n")
        return kit, make_repo(kit)

    def commit(self):
        """A new commit of the project, as finished work leaves one."""
        self.app.write_bytes(b"two\n")
        git(self.root, "commit", "-q", "-am", "work")
        return git(self.root, "rev-parse", "HEAD")

    def capture(self, *flags, plan_dir=None, stdin=b""):
        return cli("release_review.py", "capture", "--config", self.config, "--plan-dir", plan_dir or self.bodies,
                   "--abbrev", ABBREV, *flags, stdin=stdin)

    def captured(self, *flags, **options):
        code, lines = self.capture(*flags, **options)
        assert code == 0, lines
        return lines

    def add_repo(self, *flags):
        code, lines = cli("release_review.py", "add-repo", "--config", self.config, "--copy", self.copy, *flags)
        assert code == 0, lines
        return lines

    def header(self, field):
        """The value of each `**{field}:**` line in the header of the copy."""
        head = self.copy.read_bytes().split(BEGIN, 1)[0].decode().splitlines()
        return [line.split(":** ", 1)[1] for line in head if line.startswith(f"**{field}:**")]

    def blocks(self):
        return self.copy.read_bytes().split(BEGIN)[1:]

    def build(self, requirements):
        """The `build` of the sample spec with the key `requirements`. Returns (exit code, output)."""
        spec = {**make_spec(), "requirements": requirements}
        self.bodies.mkdir(parents=True, exist_ok=True)
        rendered = sp.render_all(spec, sp.DEFAULT_TEMPLATES)[0]
        for name, text in bodies_set(pb.doc_index(rendered, sp.DEFAULT_TEMPLATES)).items():
            (self.bodies / name).write_bytes(text.encode("utf-8"))
        code = pb.main(["build", "--spec", str(_write_spec(self.bodies, spec)), "--bodies-dir", str(self.bodies),
                        "--out", str(self.folder), "--config", str(self.config), "--skip-index"])
        return code, self.capsys.readouterr().out

    def built(self, requirements):
        code, out = self.build(requirements)
        assert code in (0, 1), out
        assert "REFUSED" not in out and "CHANGED" not in out, out

    def named_copy(self):
        """The file that the `**Requirements:**` line of the Master Plan names, from the plan folder."""
        text = (self.folder / STUB_NAME).read_text(encoding="utf-8")
        values = re.findall(r"^\*\*Requirements:\*\* (\S+)", text, re.MULTILINE)
        assert len(values) == 1, text
        return (self.folder / values[0]).resolve()

    def packet(self):
        return cli("release_review.py", "packet", "--config", self.config, "--plan", self.folder)


@pytest.fixture
def project(tmp_path, capsys):
    return Project(tmp_path, capsys)


@pytest.fixture
def packets(tmp_path, monkeypatch):
    """The packet folders go below tmp_path, so pytest removes them."""
    folder = tmp_path / "packets"
    folder.mkdir()
    for name in ("TMPDIR", "TEMP", "TMP"):
        monkeypatch.setenv(name, str(folder))


# ---- the standard route: capture, then the first build


def test_standard_capture_into_the_bodies_folder_then_the_first_build(project):
    project.captured("--request-file", project.request)
    before = project.copy.read_bytes()
    project.built(VALUE)
    assert project.copy.read_bytes() == before
    assert project.named_copy() == project.copy.resolve()


def test_standard_capture_into_the_plan_folder_stops_the_first_build(project):
    project.captured("--request-file", project.request, plan_dir=project.folder)
    code, out = project.build(REQUIREMENTS_NAME)
    assert code == 2, out
    assert "holds files and" in out
    assert [path.name for path in project.folder.iterdir()] == [REQUIREMENTS_NAME]


def test_standard_file_plus_typed_text_keeps_both(project):
    notes = project.source("notes.md", NOTES)
    project.captured("--design-file", notes, "--request-file", "-", stdin=REQUEST)
    assert project.blocks() == [NOTES, REQUEST]
    assert project.header("Source") == ["design `notes.md`", "request `typed request`"]


def test_standard_item_plus_design_document_keeps_the_requirements_of_both(project):
    item, notes = project.items()[0], project.source("notes.md", NOTES)
    lines = project.captured("--item-file", item, "--design-file", notes)
    assert project.blocks() == [ITEM_ONE, NOTES]
    assert "items: 3" in lines  # two acceptance criteria and the sentence of the design


def test_typed_text_stands_last_whatever_the_order_of_the_flags(project):
    item, notes = project.items()[0], project.source("notes.md", NOTES)
    project.captured("--request-file", "-", "--design-file", notes, "--item-file", item, stdin=REQUEST)
    assert project.blocks() == [ITEM_ONE, NOTES, REQUEST]
    assert [value.split(" ", 1)[0] for value in project.header("Source")] == ["item", "design", "request"]


def test_a_question_and_its_answer_are_one_item_after_a_list(project, packets):
    """The form that item 1 of the step asks for: a blank line between two texts."""
    typed = b"Build these:\n- a loader\n- a printer\n\nShould the loader write files?\nNo.\n"
    project.captured("--request-file", "-", stdin=typed)
    project.built(VALUE)
    project.app.write_bytes(b"two\n")
    code, lines = project.packet()
    assert code == 0, lines
    folder = Path(next(line for line in lines if line.startswith("packet: ")).removeprefix("packet: "))
    items = (folder / "items.txt").read_text(encoding="utf-8").splitlines()
    assert items[-1] == f"{len(items)}. Should the loader write files? No."
    assert not any("printer" in line and "write files" in line for line in items)


def test_second_plan_with_the_same_name_keeps_the_first_copy(project):
    project.captured("--request-file", "-", stdin=REQUEST)
    project.built(VALUE)
    before = project.copy.read_bytes()
    for extra in ([], ["--supersede"]):
        code, lines = project.capture("--request-file", "-", *extra, stdin=NOTES)
        assert code == 1
        assert "belongs to another plan, so choose another plan name" in lines[-1]
        assert project.copy.read_bytes() == before
    assert project.captured("--request-file", "-", stdin=REQUEST)[0].startswith("exists: ")
    assert project.copy.read_bytes() == before


def test_a_plan_that_was_never_built_keeps_its_copy(project):
    """A capture and a spec with no plan folder: the same plan goes on with `add-request`."""
    project.captured("--request-file", "-", stdin=REQUEST)
    _write_spec(project.bodies, make_spec())
    before = project.copy.read_bytes()
    for extra in ([], ["--supersede"]):
        code, lines = project.capture("--request-file", "-", *extra, stdin=NOTES)
        assert code == 1, lines
        assert "beside the spec of a plan that was never built" in lines[-1]
        assert "add-request" in lines[-1] and "choose another plan name" in lines[-1]
        assert project.copy.read_bytes() == before
    (row,) = [line for line in capture_step().splitlines() if "never built" in line]
    assert "The same: bind it, then item 4 with the new words" in row and "Another: the next row" in row
    code, lines = cli("release_review.py", "add-request", "--config", project.config, "--copy", project.copy,
                      "--request-file", "-", stdin=NOTES)
    assert (code, project.blocks()) == (0, [REQUEST, NOTES]), lines


def test_a_repository_is_filled_in_with_no_folder_named(project):
    project.captured("--request-file", project.request)
    assert project.add_repo() == ["nothing was missing"]


def superseded(project):
    """The bytes of each copy that was set aside in the bodies folder."""
    return [path.read_bytes() for path in sorted(project.bodies.glob("*superseded*"))]


def test_unfinished_attempt_is_replaced_and_its_copy_stays(project):
    project.captured("--request-file", "-", stdin=REQUEST)
    before = project.copy.read_bytes()
    code, lines = project.capture("--request-file", "-", stdin=NOTES)
    assert code == 1
    assert "unfinished attempt" in lines[-1] and "--supersede" in lines[-1]
    assert project.copy.read_bytes() == before
    project.captured("--request-file", "-", "--supersede", stdin=NOTES)
    assert project.blocks() == [NOTES]
    assert superseded(project) == [before]


def test_refused_source_is_named_and_the_others_go_on(project):
    notes, broken = project.source("notes.md", NOTES), project.source("scan.pdf", b"%PDF-1.7\n\xff\xfe\x00")
    code, lines = project.capture("--design-file", notes, "--design-file", broken)
    assert code == 1
    assert [line for line in lines if line.startswith("refused source: ")] == [
        f"refused source: {broken.as_posix()}: it is not UTF-8 text"]
    assert not project.copy.exists()
    project.captured("--design-file", notes)
    assert project.blocks() == [NOTES]


def test_later_words_of_the_person_are_added_to_the_copy(project):
    project.captured("--request-file", "-", stdin=REQUEST)
    project.built(VALUE)
    flags = ["release_review.py", "add-request", "--config", project.config, "--copy", project.copy, "--request-file", "-"]
    assert cli(*flags, stdin=NOTES) == (0, ["added: request typed request"])
    assert project.blocks() == [REQUEST, NOTES]
    assert project.header("Base commit") == [f"`.` {project.head}"]
    data = project.copy.read_bytes()
    assert cli(*flags, stdin=NOTES) == (0, ["nothing to add"])
    assert project.copy.read_bytes() == data


@pytest.mark.parametrize("date", [None, "2020-01-01T00:00:00Z"], ids=["made-after-the-capture", "older"])
def test_later_folder_in_a_nested_repository_keeps_the_first_base(project, monkeypatch, date):
    """The plan may have made a repository that is younger than the capture, so all of it is a change."""
    project.captured("--request-file", project.request, "--folder", project.root / "src")
    project.commit()  # a finished sprint
    if date:
        monkeypatch.setenv("GIT_COMMITTER_DATE", date)
    kit, head = project.nested()
    base = head if date else git(kit, "hash-object", "-t", "tree", "--stdin")  # standard input is empty
    assert project.add_repo("--folder", kit / "new" / "part") == [f"added: vendor/kit {base}"]
    assert project.header("Base commit") == [f"`.` {project.head}", f"`vendor/kit` {base}"]
    assert project.blocks() == [REQUEST]


def test_discovery_copy_moves_its_bases_at_scaffolding(project):
    project.captured("--request-file", project.request)
    now = project.commit()
    kit, head = project.nested()
    lines = project.add_repo("--refresh", "--folder", project.root / "src", "--folder", kit)
    assert lines == [f"moved: . {project.head} -> {now}", f"added: vendor/kit {head}"]
    assert project.header("Base commit") == [f"`.` {now}", f"`vendor/kit` {head}"]
    assert project.blocks() == [REQUEST]


# ---- the chain route: register captures, then the later build


def source_flags(project, kind):
    """(flags of register, the block of each source, the `**Source:**` values, the `**Kind:**`)."""
    request = ["--request-file", str(project.request)]
    named = ["--design-file", str(project.source("notes.md", NOTES))]
    one, two = (["--item-file", str(item)] for item in project.items())
    return {
        "request": (request, [REQUEST], ["request `request.md`"], "request"),
        "design": (["--design-is-request"], [SOURCE], ["design `design.md`"], "design"),
        "items": ([*one, *two], [ITEM_ONE, ITEM_TWO], ["item `item-1.md`", "item `item-2.md`"], "item"),
        "prompt-that-names-a-file": ([*request, *named], [NOTES, REQUEST],
                                     ["design `notes.md`", "request `request.md`"], "mixed"),
        "item-design-and-comment": ([*request, "--design-is-request", *one], [ITEM_ONE, SOURCE, REQUEST],
                                    ["item `item-1.md`", "design `design.md`", "request `request.md`"], "mixed"),
    }[kind]


@pytest.mark.parametrize("kind", ["request", "design", "items", "prompt-that-names-a-file", "item-design-and-comment"])
def test_chain_register_captures_and_the_later_build_keeps_the_copy(project, kind):
    flags, blocks, sources, word = source_flags(project, kind)
    code, out = project.run("--skip-index", *flags)
    assert code == 0, out
    data = project.copy.read_bytes()
    assert project.blocks() == blocks
    assert project.header("Source") == sources
    assert project.header("Kind") == [word] and project.header("Captured") == [DATE]
    assert project.header("Base commit") == [f"`.` {project.head}"]
    assert f"requirements: wrote: {project.copy.as_posix()}" in out and NO_SOURCE_LINE not in out

    stub = (project.folder / STUB_NAME).read_text(encoding="utf-8")
    assert f"**Last Updated:** {DATE}\n**Requirements:** {VALUE}\n\n" in stub
    assert project.named_copy() == project.copy.resolve()
    assert list(json.loads(project.manifest.read_text(encoding="utf-8"))["files"]) == [STUB_NAME]

    project.built(VALUE)
    assert (project.folder / STUB_NAME).read_text(encoding="utf-8") != stub
    assert project.copy.read_bytes() == data
    assert project.named_copy() == project.copy.resolve()


def test_chain_register_reads_later_typed_text_from_standard_input(project, monkeypatch):
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(buffer=SimpleNamespace(read=lambda: NOTES)))
    code, out = project.run("--skip-index", "--request-file", str(project.request), "--request-file", "-")
    assert code == 0, out
    assert project.blocks() == [REQUEST, NOTES]
    assert project.header("Source") == ["request `request.md`", "request `typed request`"]


def test_chain_register_records_the_repository_of_each_folder(project):
    kit, head = project.nested()
    code, out = project.run("--skip-index", "--request-file", str(project.request), "--folder", str(project.root / "src"),
                            "--folder", str(kit / "new"))
    assert code == 0, out
    assert project.header("Base commit") == [f"`.` {project.head}", f"`vendor/kit` {head}"]


def assert_no_copy(project, out, line):
    assert out.splitlines().count(line) == 1
    assert "**Requirements:** none\n" in (project.folder / STUB_NAME).read_text(encoding="utf-8")
    assert [path.name for path in project.bodies.iterdir()] == [project.manifest.name]


def test_chain_register_with_no_source_flag_says_so(project):
    code, out = project.run("--skip-index")
    assert code == 0, out
    assert_no_copy(project, out, NO_SOURCE_LINE)


def test_the_setting_off_captures_nothing_on_both_routes(tmp_path, capsys):
    project = Project(tmp_path, capsys, config_extra='context:\n  release_review: "off"\n')
    assert project.capture("--request-file", project.request) == (3, [OFF_LINE])
    assert not project.bodies.exists()
    code, out = project.run("--skip-index", "--request-file", str(project.request))
    assert code == 0, out
    assert_no_copy(project, out, f"requirements: {OFF_LINE}")


# ---- refusals and a failed write


def refused(project, *flags):
    before = project.listing()
    code, out = project.run("--skip-index", *flags)
    assert code == 2, out
    assert out.rstrip().endswith("exit=2")
    assert project.listing() == before
    (line,) = refused_once(out)
    return line


def test_refuses_a_missing_request_file(project):
    line = refused(project, "--request-file", str(project.base / "absent.md"), "--design-is-request")
    assert line.startswith("REFUSED: the requirements capture refused: ") and "absent.md" in line
    assert "correct a wrong path" in line


def test_register_names_each_refused_source(project):
    code, out = project.run("--skip-index", "--request-file", str(project.base / "absent.md"), "--design-is-request")
    assert code == 2, out
    assert f"refused source: {(project.base / 'absent.md').as_posix()}: it does not exist" in out.splitlines()


def test_register_replaces_an_unfinished_attempt_with_supersede_only(project):
    project.captured("--request-file", "-", stdin=NOTES)
    before = project.copy.read_bytes()
    line = refused(project, "--request-file", str(project.request))
    assert "unfinished attempt" in line and "--supersede" in line
    assert project.copy.read_bytes() == before
    code, out = project.run("--skip-index", "--request-file", str(project.request), "--supersede")
    assert code == 0, out
    assert project.blocks() == [REQUEST] and superseded(project) == [before]
    assert project.named_copy() == project.copy.resolve()


def chain_refusal(phrase):
    """The bullet of the chain section that names a refusal."""
    (line,) = [line for line in chain_step().splitlines() if line.startswith("- ") and phrase in line]
    return line


def test_a_chain_repeats_register_after_a_lock(project, monkeypatch):
    import release_review as rr
    monkeypatch.setattr(rr, "LOCK_WAIT", 0.1)
    flags = ("--request-file", str(project.request))
    with rr._locked(project.copy):
        code, out = project.run("--skip-index", *flags)
    assert code == 2, out
    (line,) = refused_once(out)
    assert "another command works on" in line
    rule = chain_refusal("`another command works on`")
    assert "same `register` call" in rule and "drop none" in rule
    assert "A lock that stays stops the chain" in rule and "saved request file" in rule
    (last,) = [line for line in chain_step().splitlines() if line.startswith("When no source is left")]
    assert "neither a lock nor a taken name" in last
    (row,) = [line for line in section(handler("plan-chaining.md"), "## Stops").splitlines()
              if line.startswith("| The requirements copy of another plan")]
    assert "a lock on the copy stays" in row
    code, out = project.run("--skip-index", *flags)
    assert code == 0, out
    assert project.blocks() == [REQUEST]


def test_a_chain_stops_when_another_plan_holds_the_name(project):
    """The chain state fixes the name, and a plan with no copy would drop the request."""
    project.captured("--request-file", "-", stdin=NOTES)
    _write_spec(project.bodies, make_spec())
    for extra in ([], ["--supersede"]):
        assert "beside the spec of a plan that was never built" in refused(project, "--request-file", str(project.request), *extra)
    rule = chain_refusal("beside the spec of a plan that was never built")
    for words in ("belongs to another plan", "Never pass `--supersede`", "Stop the chain with reason `other`", "saved request file"):
        assert words in rule, words
    stops = section(handler("plan-chaining.md"), "## Stops")
    (row,) = [line for line in stops.splitlines() if line.startswith("| The requirements copy of another plan")]
    assert "| critical |" in row and "--reason other" in row
    policy = section(POLICY.read_text(encoding="utf-8"), "## § Inference Defaults")
    (row,) = [line for line in policy.splitlines() if line.startswith("| Unfinished capture (plan.md capture) |")]
    assert "never pass `--supersede`" in row and "a plan chain stops" in row


@pytest.mark.parametrize("flags", [["--design-is-request"], ["--design-is-request", "--plan-mode-file"]])
def test_refuses_a_session_design_as_the_request(project, flags):
    project.design.write_text(first_line() + "\n\nThe design.\n", encoding="utf-8")
    assert refused(project, *flags).startswith("REFUSED: the requirements capture refused: no source can be used ")


@pytest.mark.parametrize("flags", [["--folder", "src"], ["--supersede"]])
def test_refuses_a_folder_or_supersede_with_no_source(project, flags):
    assert refused(project, *flags).startswith(f"REFUSED: {flags[0]} needs a source ")


@pytest.mark.parametrize("flags", [["--design-file", "-"], ["--request-file", "-", "--request-file", "-"]])
def test_refuses_standard_input_for_anything_but_one_request(project, flags):
    assert refused(project, *flags).startswith("REFUSED: `-` stands for one typed request.")


@pytest.mark.parametrize("stage, text, left", [
    ("mkdir", "the registration wrote no file but the requirements copy", []),
    ("manifest", "the registration stopped after a file write", [COPY_NAME, STUB_NAME])])
def test_a_failed_write_keeps_the_copy_and_the_next_run_takes_it(project, monkeypatch, simulated, stage, text, left):
    real_mkdir = Path.mkdir

    def refuse_manifest(*_args, **_kwargs):
        raise simulated.error(OSError("disk full"))

    def refuse_plan_folder(self, *args, **kwargs):
        if self == project.folder:
            raise simulated.error(PermissionError("denied"))
        return real_mkdir(self, *args, **kwargs)

    flags = ["--skip-index", "--request-file", str(project.request)]
    with monkeypatch.context() as patch:
        if stage == "manifest":
            patch.setattr(pb, "store_manifest", refuse_manifest)
        else:
            patch.setattr(Path, "mkdir", refuse_plan_folder)
        code, out = project.run(*flags)
    assert code == 3, out
    (line,) = [line for line in out.splitlines() if line.startswith("FAILED:")]
    assert text in line and f"Keep the requirements copy {project.copy}" in line
    partial = sorted(project.folder.glob("*"))
    assert [path.name for path in partial] == left
    data = project.copy.read_bytes()

    for path in partial:
        path.unlink()
    code, out = project.run(*flags)
    assert code == 0, out
    assert f"requirements: exists: {project.copy.as_posix()}" in out
    assert project.copy.read_bytes() == data
    assert project.named_copy() == project.copy.resolve()


# ---- the reader of the copy


def test_packet_reads_the_copy_of_a_built_plan(project, packets):
    flags = [part for path in project.items() for part in ("--item-file", str(path))]
    code, out = project.run("--skip-index", *flags, "--design-file", str(project.source("notes.md", NOTES)))
    assert code == 0, out
    project.built(VALUE)
    project.app.write_bytes(b"two\n")
    code, lines = project.packet()
    assert code == 0, lines
    folder = Path(next(line for line in lines if line.startswith("packet: ")).removeprefix("packet: "))
    assert (folder / "items.txt").read_text(encoding="utf-8").splitlines() == [
        "1. Every row loads.", "2. A bad row is named.", "3. The total prints last.", "4. Keep the old command name."]
    assert json.loads((folder / "packet.json").read_text(encoding="utf-8"))["files"] == ["src/app.py"]


@pytest.mark.parametrize("with_line", [True, False])
def test_packet_skips_a_plan_that_names_no_copy(project, packets, with_line):
    project.built("none")
    project.app.write_bytes(b"two\n")
    master = project.folder / STUB_NAME
    text = master.read_text(encoding="utf-8")
    assert text.count("\n**Requirements:** none") == 1
    if not with_line:
        master.write_text(re.sub(r"\n\*\*Requirements:\*\*[^\n]*", "", text, count=1), encoding="utf-8")
    code, lines = project.packet()
    assert code == 3, lines
    assert "skipped: the Master Plan names no requirements file" in lines


# ---- the handler text


def handler(name):
    return (HANDLERS / name).read_text(encoding="utf-8")


def section(text, heading):
    """The text below `heading`, up to the next heading or rule."""
    assert text.count(f"\n{heading}\n") == 1, heading
    return re.split(r"\n(?:#{1,6} |---\n)", text.split(f"\n{heading}\n", 1)[1], maxsplit=1)[0]


def capture_step():
    return section(handler("plan.md"), "#### Requirements Capture Step")


def chain_step():
    return section(handler("plan-chaining.md"), "### The Requirements Source")


def discovery_step():
    text = section(handler("plan-discovery.md"), "## Discovery Step 2: Validate and Design")
    (line,) = [line for line in text.splitlines() if "**Freeze the request, " in line]
    return line


def scaffolding_step():
    text = section(handler("plan-scaffolding.md"), "## Scaffolding Step 5: Generate Plan Files")
    return text[text.index("**Requirements line.**"):text.index("\nUse standard templates for all other files")]


STEPS = (capture_step, chain_step, discovery_step, scaffolding_step)


def flags_in(text):
    return set(re.findall(r"(?<![\w-])--[a-z][a-z-]*[a-z]", text))


def help_flags(script, *commands):
    flags = set()
    for command in commands:
        code, lines = cli(script, command, "--help")
        assert code == 0, lines
        flags |= flags_in("\n".join(lines))
    return flags


def test_each_flag_of_the_handler_text_exists():
    review = help_flags("release_review.py", "capture", "add-repo", "add-request")
    named = flags_in(capture_step())
    assert {"--request-file", "--design-file", "--item-file", "--folder", "--copy", "--supersede"} <= named <= review
    assert {"--refresh", "--folder", "--copy"} <= flags_in(scaffolding_step()) <= review
    named = flags_in(chain_step()) - {"--design"}  # the design source, which register requires anyway
    assert {"--request-file", "--design-is-request", "--design-file", "--item-file", "--folder", "--supersede"} <= named
    assert named <= help_flags("plan_build.py", "register")


def destructive(text):
    """The sentences that tell a session to delete, remove or replace something. `--supersede` keeps
    the old copy under another name, so a sentence with it loses nothing."""
    return [line for line in re.split(r"(?<=[.:])\s+|\n", text)
            if re.search(r"\b(?:delete|remove|overwrite|replace)", line, re.IGNORECASE)
            and not re.search(r"\bnever\b|--supersede", line, re.IGNORECASE)]


def test_no_handler_text_tells_a_session_to_delete_a_requirements_copy():
    assert destructive("Read the copy. With no manifest, delete it and run item 3 again.")  # the check sees one
    for step in STEPS:
        assert destructive(step()) == [], step.__name__
    for path in sorted(HANDLERS.glob("*.md")):
        lines = [line for line in destructive(path.read_text(encoding="utf-8"))
                 if "requirements copy" in line or "-Requirements.md" in line]
        assert lines == [], path.name
    for step in (capture_step, chain_step, scaffolding_step):
        assert re.search(r"never deleted? or edit", step(), re.IGNORECASE), step.__name__


@pytest.mark.parametrize("step, pins", [
    (capture_step, ["never one that the request only mentions", "also inside a typed prompt",
                    "Each message and answer of the person", "word for word, in order",
                    "such as a plan-mode file, is never a source", "<<'PLANWISE_REQUEST_END'",
                    "a scratch file outside the project", "also in a sprint authored later",
                    "`off` (exit 3), ask for nothing", "or file of a folder",
                    "For a PDF, a Word file or a URL, its exact words",
                    "else drop that source and name it in the final message. Repeat item 2",
                    "Typed text stands last and holds over a file or an item",
                    "each sentence that the person changed or added in it is typed text",
                    "Put a blank line between two, and the question on the line before its answer",
                    "When typed words or your own text to compare are gone, ask the person",
                    "Bind `none` only when no source is left",
                    "| The copy is of another plan | Take another plan name and repeat item 2 |",
                    "Ask whether to continue it (bind it, then item 4) or replace it (item 2 with `--supersede`)",
                    "Never rename the plan", "A plan has a copy when", "With no copy, skip this item",
                    "resolved from the Master Plan's folder", "`could not lock`", "twice at most, also in item 4",
                    "Ask which plan it is",
                    "when the person later changes what the plan must do, in the form of item 1",
                    "An answer about how to plan is no change"]),
    (chain_step, ["`--request-file {bodies_dir}/{chain id}-request.md`", "What the person typed after the Start Turn",
                  "never stops the chain", "each sentence that the person changed or added in the review file",
                  "Compare it with the text that you wrote", "that edits of the file are not in the copy",
                  "With no source, pass no source flag, no `--folder` and no `--supersede`.",
                  "run `register` with no source flag, no `--folder` and no `--supersede`.", "unless it is a plan-mode file or another design that a session wrote",
                  "name the dropped source in the turn's final message", "Run `register` again with `--supersede`",
                  "Never rename the plan"]),
    (discovery_step, ["what the person wants built", "Leave out every instruction on how to read or consolidate the sources",
                      "reads `**Requirements:** none`", "before the first write of the plan"]),
    (scaffolding_step, ["before you write the Master Plan's `**Requirements:**` line", "write-sets of the sprints",
                        "add it with `add-request`", "When there is no copy, run neither command"])])
def test_handler_text_keeps_each_rule_that_no_script_can_hold(step, pins):
    text = step()
    assert [pin for pin in pins if pin not in text] == []


def test_the_script_finds_the_repositories_and_not_the_handler():
    for step in STEPS:
        assert "rev-parse" not in step() and "--repo" not in flags_in(step()), step.__name__


def test_auto_mode_defaults_are_rows_of_the_policy_that_the_steps_cite():
    table = section(POLICY.read_text(encoding="utf-8"), "## § Inference Defaults").splitlines()
    for row, words, steps in (
            ("Exact request text (plan.md capture)",
             ["Capture the backlog items and files that remain", "say in the final message that the typed text is missing",
              "say that edits of the file are not in the copy",
              "Bind `{requirements}` to `none` only when no source is left"], [capture_step]),
            ("Unfinished capture (plan.md capture)", ["`--supersede`", "nothing is lost", "never built", "choose another plan name"],
             [capture_step, chain_step])):
        (line,) = [line for line in table if line.startswith(f"| {row} |")]
        assert [word for word in words if word not in line] == []
        for step in steps:
            assert f'"{row}" row' in step(), step.__name__


def test_no_handler_promises_that_every_base_stays():
    """The bases move until the first session of the plan starts."""
    for step in STEPS:
        assert "every base" not in step(), step.__name__


def test_discovery_freezes_the_request_before_it_writes_the_design():
    text = section(handler("plan-discovery.md"), "## Discovery Step 2: Validate and Design")
    assert text.index("**Freeze the request, before the first write of the plan:**") < text.index("**Adopt the design:**")


# Each place outside the step where a handler takes words of the person that can change the request.
ANSWER_SITES = (
    ("plan-Part-2-GatherAndGenerate.md", ("On every route, an answer that changes what the plan must do also goes into the "
                                         "requirements copy, by item 4 of the Requirements Capture Step.")),
    ("plan-Part-2-GatherAndGenerate.md", "a change of the request also in the requirements copy, and reset"),
    ("plan-chaining.md", ("When the person answers with words that change what the plan must do, add them to the "
                         "requirements copy first, by item 4 of the")),
    ("plan-scaffolding.md", ("When the person's own words change what the plan must do, also add them to the "
                            "requirements copy, by item 4 of the")),
    ("plan-scaffolding.md", ("When the person typed text with the scaffold command that changes what the plan must do, "
                            "add it with `add-request`, by item 4 of the")))


@pytest.mark.parametrize("name, sentence", ANSWER_SITES)
def test_each_place_that_takes_an_answer_points_at_the_copy(name, sentence):
    assert handler(name).count(sentence) == 1


def test_scaffolding_asks_the_one_test_of_a_copy():
    """Item 4 of the step says when a plan has a copy, so the scaffold text points there."""
    assert "When item 4 of the [Requirements Capture Step](plan.md#requirements-capture-step) finds a copy" in scaffolding_step()


def test_the_bodies_folder_is_bound_where_part_2_says():
    text = handler("plan-Part-2-GatherAndGenerate.md")
    assert "item 2 binds" not in text
    assert "`{bodies_dir}` of the Requirements Capture Step" in text
    assert "`{bodies_dir}` is `{planwise_root}/{plans_dir}/Plan-Build/{PlanName}`" in capture_step()


def test_the_fallback_writes_the_requirements_line_itself():
    text = handler("plan-Part-2-GatherAndGenerate.md")
    (row,) = [line for line in text.splitlines() if line.startswith("| `{requirements}` |")]
    assert "The per-template fallback writes the Master Plan's `**Requirements:**` line itself" in row


def test_part_2_captures_once_the_name_is_settled_and_before_step_3():
    text = handler("plan-Part-2-GatherAndGenerate.md")
    call = text.index("run the [Requirements Capture Step](plan.md#requirements-capture-step)")
    assert text.index("Abbreviation Validation Protocol") < call < text.index("\n### Step 3: Create Folder Structure")
    assert "In a chain turn, skip it" in text[call:call + 200]
    assert text.count("run item 4 of the Requirements Capture Step, also in a chain turn.") == 1
    assert "\n4. **Keep the copy current**" in capture_step()


def test_start_turn_takes_a_free_name_and_saves_the_request_under_the_chain_id():
    text = section(handler("plan-chaining.md"), "## Start Turn")
    free = text.index("When that folder already exists, derive another plan name")
    init = text.index("**Run `plan_chain.py --init")
    save, end = text.index("**Save the request.**"), text.index("**End the turn.**")
    assert free < init < save < end
    assert "`{bodies_dir}/{chain id}-request.md`" in text[save:end]
    assert "never write over an existing file" in text[save:end]
