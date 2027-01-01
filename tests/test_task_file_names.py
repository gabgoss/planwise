"""Which files of a session folder are task files for the token scan and the write-back, and what the scan says about a task file that it cannot measure."""

import contextlib
import io
import json
import re
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import spawn_lists
import token_saver_derived as tsd
import token_saver_scan as tss
import token_saver_writeback as tsw
from test_plan_fields import Sample
from test_plan_fields_command import Fields
from test_render_rows import INDEX, PARSE, make_meta
from test_token_saver_typed import Stand

ID = "QZX-S01-01"
# Each name that a person or a tool can give a file beside the task files.
OTHERS = [
    f"{ID}-01-Review-Notes.md", f"{ID}-01-Notes.md", f"{ID}-02-Opus-Notes.md", f"{ID}-01-Sonnet-ParseRows (1).md", f"{ID}-01-Sonnet-ParseRows.bak.md",
    f"{ID}-01-Sonnet-ParseRows - Copy.md", f"{ID}-01-Opus-ParseRows.md", f"{ID}-01-Sonnet-ParseRows-v2.md", f"{ID}-03-Sonnet-Extra.md", f"{ID}-1-Sonnet-ParseRows.md",
    f"Copy of {ID}-01-Sonnet-ParseRows.md", f"old-{ID}-01-Sonnet-ParseRows.md", f"{ID}-Notes.md", f"{ID}-Summary.md", "notes.md", "README.md", "QZX-S01-02-01-Sonnet-ReportRows.md",
]


@pytest.fixture
def stand(tmp_path):
    return Stand(Sample(tmp_path))


def both_answers(stand):
    """The names of the task files in the folder of the first session, after the scan and the write-back gave one answer."""
    folder = (stand.plan / PARSE).parent
    scan = [path.name for path in tss.find_task_files(stand.plan) if path.parent == folder]
    assert scan == [path.name for path, _text in tsd._surface_tasks(tsw._Buffers(), folder)]
    return scan


def old_answer(text):
    """The rule of the scan from before the fields copies. Only the text counts."""
    return bool(re.search(r"^\*\*Agent:\*\*", text, re.MULTILINE) and re.search(r"^##+\s*Required Context", text, re.MULTILINE))


def main(stand, with_err=False):
    config = stand.root / "planwise/config.yaml"
    text = config.read_text(encoding="utf-8")
    if "token_saver: true" not in text:
        config.write_text(f"{text.rstrip()}\ncontext:\n  token_saver: true\n", encoding="utf-8")
    with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()) as err:
        code = tss.main(["--scan", "--plan", str(stand.plan), "--config", str(config)])
    return (code, out.getvalue(), err.getvalue()) if with_err else (code, out.getvalue())


# ---- the names

@pytest.mark.parametrize("is_task_text", [True, False])
def test_only_a_name_of_the_render_is_a_task_file_beside_a_copy(stand, is_task_text):
    planned = [Path(PARSE).name, Path(INDEX).name]
    text = (stand.plan / PARSE).read_text(encoding="utf-8") if is_task_text else "# Notes\n\nThe rows read well.\n"
    for name in OTHERS:
        path = (stand.plan / PARSE).with_name(name)
        path.write_text(text, encoding="utf-8", newline="\n")
        assert both_answers(stand) == planned, name
        path.unlink()


def test_a_folder_without_a_copy_keeps_the_answer_of_the_text(stand):
    stand.drop_copies()
    folder, text = (stand.plan / PARSE).parent, (stand.plan / PARSE).read_text(encoding="utf-8")
    for k, name in enumerate(OTHERS):
        (folder / name).write_text((text, "# Notes\n", text.replace("**Agent:**", "**Model:**"), text.replace("## Required Context", "## Context"))[k % 4],
                                   encoding="utf-8", newline="\n")
    texts = {path.name: path.read_text(encoding="utf-8") for path in sorted(folder.glob("*.md"))}
    found = both_answers(stand)
    assert found == [name for name, held in texts.items() if old_answer(held)]
    assert 2 < len(found) < len(texts)
    assert not {"incomplete_tasks", "lost_tasks"} & set(stand.scan())


def test_notes_of_a_person_stop_no_total(stand):
    """The Sprint Plan shows the windows of the session, and the headers of its task files give them."""
    stand.write_back()
    before = stand.bytes()
    for name in OTHERS[:4]:
        (stand.plan / PARSE).with_name(name).write_text("# Notes\n", encoding="utf-8")
    report = stand.write_back()
    assert (report["unreadable"], report["errors"]) == ([], [])
    after = stand.bytes()
    assert {path: after[path] for path in before} == before


@pytest.mark.parametrize("change", [None, make_meta])
def test_the_names_of_the_copy_are_the_names_on_the_disk(tmp_path, change):
    """The render writes the files, and `planned_names` gives their names again."""
    from test_render_rows import render_2
    sample = Sample(tmp_path)
    if change:
        change(sample)
    import plan_fields as pf
    spec, files = render_2(sample)
    for session in spec["sprints"][0]["sessions"]:
        folder = tmp_path / f"copy-{session['number']}"
        folder.mkdir()
        (folder / f"{spec['abbrev']}-S01-{session['number']:02d}-Fields.json").write_text(pf.session_copy(spec, session, root=sample.root), encoding="utf-8")
        rendered = {Path(rel).name for rel in files if f"Session-{session['number']:02d}-" in rel and not rel.endswith(("-Orchestration.md", "-Recovery.md", ".json", ".gitkeep"))}
        assert rendered and set(spawn_lists.planned_names(folder)) == rendered


def test_a_renamed_task_file_is_told_with_the_name_it_needs(stand):
    path = stand.plan / PARSE
    path.rename(path.with_name(OTHERS[6]))
    code, out = main(stand)
    assert code == 1 and f"Its name is `{path.name}`" in out
    path.with_name(OTHERS[6]).rename(path)
    assert "Its name is" not in main(stand)[1]


@pytest.mark.parametrize("damage", ["{", "[]", '{"plan": {}}', "no tasks", "no name"])
def test_beside_a_copy_that_gives_no_names_the_text_decides(stand, damage):
    """Nobody knows the names then, so no file with the text of a task is left out, and the scan fails."""
    copy = next((stand.plan / PARSE).parent.glob("*-Fields.json"))
    if damage.startswith("no "):
        data = json.loads(copy.read_text(encoding="utf-8"))
        for task in data["session"]["tasks"]:
            del task["name"]
        if damage == "no tasks":
            data["session"]["tasks"] = []
        damage = json.dumps(data)
    copy.write_text(damage, encoding="utf-8")
    assert both_answers(stand) == [Path(PARSE).name, Path(INDEX).name]


# ---- the names that the build cuts

LONG = "ParseEachRowOfTheLedgerAndWriteTheNotesAboutItsFormatForReaders"
AT_CAP = LONG[:53] + "For"  # with the front and the ending it has 80 characters, the cap of a file name
CAPS = "plan_names:\n  path_max: 400\n"


def built_plan(tmp_path, capsys, *, task="ParseRows", agent="Sonnet", sprint="LedgerCore", session="ReadPath", caps=CAPS, is_meta=False):
    """A plan that the build wrote. The scan is a gate of the build, and it is clean there too."""
    plan = Fields(tmp_path, capsys)
    if is_meta:
        make_meta(plan)
        plan.manifest = plan.bodies / "QZX-META-build-manifest.json"
    plan.config_path.write_text(plan.config_path.read_text(encoding="utf-8") + "context:\n  token_saver: true\n" + caps, encoding="utf-8")
    first = plan.spec["sprints"][0]
    first["name"], first["sessions"][0]["name"] = sprint, session
    first["sessions"][0]["tasks"][0].update(name=task, agent=agent)
    plan.fill()
    _code, lines = plan.run("build")
    assert any(line.startswith("built ") for line in lines), lines
    for gate in ("estimates", "scan"):
        assert any(line.startswith(f"gate={gate} status=ok ") for line in lines), lines
    return plan


def scan_of(plan):
    with contextlib.redirect_stdout(io.StringIO()) as out:
        code = tss.main(["--scan", "--plan", str(plan.out), "--config", str(plan.config_path)])
    return code, out.getvalue()


def assert_clean(plan):
    code, out = scan_of(plan)
    assert code == 0 and "Not counted" not in out and "Its name is" not in out and "lack a part" not in out and "Scanned 3 task(s)" in out, out
    copies = list(plan.out.rglob("*-Fields.json"))
    assert len(copies) == 2
    for folder in (copy.parent for copy in copies):
        on_disk = {path.name for path in folder.glob("*.md")} - {path.name for end in ("Orchestration", "Recovery") for path in folder.glob(f"*-{end}.md")}
        assert set(spawn_lists.planned_names(folder)) == on_disk == {path.name for path, _text in tsd._surface_tasks(tsw._Buffers(), folder)}


def first_file(plan, number=1):
    return next(path for path in plan.out.rglob(f"*-S01-01-{number:02d}-*.md") if path.parent.name.startswith("Session"))


@pytest.mark.parametrize("more, length", [
    ({"task": AT_CAP}, 80), ({"task": AT_CAP + "A"}, 80), ({"task": LONG}, 80), ({"task": LONG * 3}, 80), ({"task": "Parse" + "x" * 90}, 29),
    ({"task": "P" + "x" * 90}, 80),
    ({"task": LONG, "agent": "Opus"}, None), ({"task": LONG, "agent": "Haiku"}, None),
    ({"task": LONG, "caps": CAPS + "  file_max: 40\n"}, None), ({"task": LONG, "caps": CAPS + "  file_max: 200\n"}, 87),
    ({"sprint": LONG}, None), ({"session": LONG}, None), ({"sprint": LONG, "session": LONG, "caps": CAPS + "  folder_max: 20\n  file_max: 30\n"}, None),
    ({"task": LONG, "is_meta": True}, 80), ({"session": LONG, "is_meta": True}, None),
])
def test_a_freshly_built_plan_is_clean_whatever_the_caps_cut(tmp_path, capsys, more, length):
    plan = built_plan(tmp_path, capsys, **more)
    if length and len(more.get("task", "")) < 91:
        assert len(first_file(plan).name) == length
    assert_clean(plan)


def test_a_changed_agent_followed_by_fields_is_clean(tmp_path, capsys):
    """`fields` asks for the file under its new name, so somebody renames it first."""
    plan = built_plan(tmp_path, capsys, task=LONG)
    plan.answer_all()
    plan.spec["sprints"][0]["sessions"][0]["tasks"][0]["agent"] = "Haiku"
    path = first_file(plan)
    code, out = plan.fields()
    assert code == 2 and path.name.replace("Sonnet", "Haiku") in out
    path.rename(path.with_name(path.name.replace("Sonnet", "Haiku")))
    code, out = plan.fields()
    assert code in (0, 1) and "REFUSED" not in out, out
    assert_clean(plan)


def test_the_file_on_the_disk_gives_the_name_when_the_caps_changed_since_the_build(tmp_path, capsys):
    plan = built_plan(tmp_path, capsys, task=LONG)
    config = plan.config_path.read_text(encoding="utf-8")
    for cap in (50, 200):
        plan.config_path.write_text(f"{config}  file_max: {cap}\n", encoding="utf-8")
        assert_clean(plan)
    path = first_file(plan)
    note = path.with_name("QZX-S01-01-01-Sonnet-ParseEachRow.md")  # another cut of the name, and no task file
    note.write_text("# Notes\n", encoding="utf-8")
    assert scan_of(plan)[0] == 0 and note.name not in spawn_lists.planned_names(note.parent)
    path.rename(path.with_name("QZX-S01-01-01-Sonnet-Abacus.md"))  # no cut of the name
    code, out = scan_of(plan)
    assert code == 1 and f"Its name is `QZX-S01-01-01-Sonnet-{LONG}.md`" in out


# ---- one plan through the whole chain

def walked(folder, capsys, monkeypatch, sprint, sessions, task):
    """What each step of a plan says, from its build to the close-out of its first session: {step: its result without the names and the sizes}."""
    import closeout_session
    import dispatch_preflight
    import plan_checks
    import spawn_prompt
    plan, out = Fields(folder, capsys), {}
    plan.config_path.write_text("plan_statuses:\n- NOT_STARTED\n- IN_PROGRESS\n- COMPLETE\n" + plan.config_path.read_text(encoding="utf-8")
                                + "context:\n  token_saver: true\n" + CAPS, encoding="utf-8")
    top = plan.spec["sprints"][0]
    top["name"], top["sessions"][0]["tasks"][0]["name"] = sprint, task
    for session, name in zip(top["sessions"], sessions, strict=True):
        session.update(name=name, mode="DELEGATED", mode_reason="The user wants runners")
    plan.answer_all()
    plan.fill()
    _code, lines = plan.run("build")
    out["build"] = [line for line in lines if line.startswith(("gate=", "REFUSED", "LINT"))]
    plan.change()
    for level in ("S01-01", "S01-02", "S01"):
        code, text = plan.fields(level)
        assert code == 0 and "REFUSED" not in text, text
        out[f"fields {level}"] = code, [line for line in text.splitlines() if line.startswith(("fields ", "REFUSED", "LINT"))]
    for moment in plan_checks.MOMENTS:
        out[f"checks {moment}"] = sorted((row["check"], row["severity"], row["field"]) for row in plan_checks.run_checks(
            plan.out, project_root=plan.root, bodies_dir=plan.bodies, at=moment, notes=[]))
    assert_clean(plan)

    def main(script, *words):
        capsys.readouterr()
        monkeypatch.setattr(sys, "argv", [script.__name__, *map(str, words)])
        code = script.main() if script is closeout_session else script.main([str(word) for word in words])
        said = capsys.readouterr()
        return code, said.out, said.err

    first, second = first_file(plan, 1), first_file(plan, 2)
    recovery = next(first.parent.glob("*-Recovery.md"))
    text = re.sub(r"(?m)^- `QZX_S01_BASE` = [^\r\n]*", "- `QZX_S01_BASE` = " + "0123456789" * 4, recovery.read_text(encoding="utf-8"))
    text = text.replace("<!-- from: census -->", "<!-- from: census -->\n- CENSUS `row_size` = 30 (scaffold 40; the notes at abc; 2030-01-15)")
    row = f"| 1 | QZX-S01-01-01 | QZX-S01-02-01 | See ./{first.name} for the rows. | Read it first. |"
    head, line, rest = text.partition("## Cross-Task Coordination Flags")
    assert line and "| - | - | - | - | - |" in rest
    recovery.write_text(head + line + rest.replace("| - | - | - | - | - |", row, 1), encoding="utf-8")
    for file in (first, second):
        words = ("--task", file, "--project-root", plan.root, "--recovery", recovery, "--with", "none")
        code, said, error = main(spawn_prompt, *words)
        assert (code, error) == (0, "") and file.name in said
        code, said, error = main(spawn_prompt, *words, "--lists")
        lists = json.loads(said)
        plan_reads = [entry["path"] for entry in lists["read"] if entry["path"].startswith("planwise/Plans/")]
        assert code == 0 and plan_reads and all((plan.root / path).exists() for path in plan_reads), error
        out[f"lists {file.name[:13]}"] = len(lists["read"]), [entry["path"] for entry in lists["write"] if not entry["path"].startswith("planwise/")]
    code, said, _error = main(dispatch_preflight, "overlap", "--candidate", first, "--running", second)
    out["overlap"] = code, said
    for turn in ("first", "second"):
        code, said, _error = main(closeout_session, "--config", plan.config_path, "--session", "QZX-S01-01", "--apply", "--date", "2030-01-15")
        target = next(plan.out.rglob("QZX-S01-02-Orchestration.md")).read_text(encoding="utf-8")
        assert target.count("for the rows. | Read it first. |") == 1 and f"/{first.parent.name}/{first.name} for the rows" in target, said
        out[f"close-out, {turn}"] = code, [line.rpartition(": ")[2] for line in said.splitlines()[1:6]]
    master = next(plan.out.glob("*-Master-Plan.md")).read_text(encoding="utf-8")
    assert f"{first.parent.parent.name}/{first.parent.name}/Outputs/QZX-S01-01-Summary.md" in master
    assert_clean(plan)
    return plan, out


def test_a_plan_with_cut_names_goes_through_the_whole_chain_as_one_with_short_names(tmp_path, capsys, monkeypatch):
    (tmp_path / "short").mkdir()
    (tmp_path / "long").mkdir()
    _plan, short = walked(tmp_path / "short", capsys, monkeypatch, "LedgerCore", ["ReadPath", "WriteReport"], "ParseRows")
    plan, cut = walked(tmp_path / "long", capsys, monkeypatch, "LedgerCoreWithEachRowAndEachColumnOfTheOrchard",
                       ["ReadPathOfEachLedgerInTheOrchardWithItsNotes", "WriteReportAboutEveryLedgerOfTheOrchardForReaders"], LONG)
    assert not [path for path in plan.out.rglob("*") if LONG in path.name or "OfTheOrchard" in path.as_posix().partition("OrchardLedger")[2]]
    assert cut == short
    assert short["close-out, second"][0] == 0 and short["overlap"][0] == 0


# ---- an old folder or an old task file beside the new one

@pytest.mark.parametrize("name", OTHERS)
def test_a_task_text_that_the_fields_do_not_hold_is_told_and_blocks_nothing(stand, name):
    before = stand.scan()
    path = (stand.plan / PARSE).with_name(name)
    path.write_text((stand.plan / PARSE).read_text(encoding="utf-8"), encoding="utf-8", newline="\n")
    if re.fullmatch(rf"{ID}-0[12]-(Opus|Sonnet|Haiku)-[A-Za-z]+\.md", name):  # a build gives such a name, so it can be the old file of a renamed task
        code, _out, err = main(stand, with_err=True)
        assert code == 2 and str(path) in err and "has 2 files, and no command works beside both" in err
        return
    after = stand.scan()
    [told] = after.pop("unplanned_files")
    assert Path(told).name == name and after == before  # no total and no finding moves
    code, out = main(stand)
    assert code == 0 and f"\n    - {told}\n" in out and "Add the task to the fields" in out
    path.rename(path.with_name(f"{name}.old"))  # the way out for a file that is no task
    assert "Not counted" not in main(stand)[1]


def test_a_note_with_the_name_of_a_task_goes_on_under_a_name_without_the_number(stand):
    before = main(stand)
    note = (stand.plan / PARSE).with_name(f"{ID}-02-Opus-Notes.md")
    note.write_text("# Notes\n\n**Agent:** Opus\n\n## Required Context\n\nThe rows read well.\n", encoding="utf-8")
    code, _out, err = main(stand, with_err=True)
    assert code == 2 and str(note) in err and str(stand.plan / INDEX) in err
    assert f"One of them is an old task file or a note, and a note needs a name without the task number, such as `{ID}-Notes.md`." in err
    with pytest.raises(ValueError, match="a note needs a name without the task number"):
        spawn_lists.open_task(stand.plan / INDEX, stand.root)
    note.rename(note.with_name(f"{ID}-Notes.md"))  # the name that the message gives
    code, out = main(stand)
    assert code == before[0] == 0 and both_answers(stand) == [Path(PARSE).name, Path(INDEX).name]
    assert f"{ID}-Notes.md" in out.partition("Not counted: files")[2]
    assert spawn_lists.open_task(stand.plan / INDEX, stand.root).file == stand.plan / INDEX


def test_notes_without_the_parts_of_a_task_are_not_told(stand):
    whole = (stand.plan / PARSE).read_text(encoding="utf-8")
    for name in OTHERS:
        for text in ("# Notes\n", "", "**Agent:** Opus\n", "## Required Context\n", whole.replace("**Agent:**", "**Model:**"), whole.replace("## Required Context", "## Context")):
            path = (stand.plan / PARSE).with_name(name)
            path.write_text(text, encoding="utf-8", newline="\n")
            assert "unplanned_files" not in stand.scan(), (name, text[:30])
            path.unlink()


def test_a_task_that_comes_into_the_fields_counts(stand):
    path = (stand.plan / PARSE).with_name(f"{ID}-03-Sonnet-Extra.md")
    path.write_text((stand.plan / PARSE).read_text(encoding="utf-8"), encoding="utf-8", newline="\n")
    assert path.name not in both_answers(stand) and "unplanned_files" in stand.scan()
    copy = next(path.parent.glob("*-Fields.json"))
    data = json.loads(copy.read_text(encoding="utf-8"))
    data["session"]["tasks"].append({**data["session"]["tasks"][0], "number": 3, "name": "Extra"})
    copy.write_text(json.dumps(data), encoding="utf-8")
    assert path.name in both_answers(stand) and "unplanned_files" not in stand.scan()


def test_a_session_without_a_copy_gives_no_such_note(stand):
    stand.drop_copies()
    (stand.plan / PARSE).with_name(OTHERS[3]).write_text((stand.plan / PARSE).read_text(encoding="utf-8"), encoding="utf-8")
    assert "unplanned_files" not in stand.scan() and len(stand.scan()["tasks"]) == 4


# ---- the parts

def without_row(text, start):
    return "\n".join(line for line in text.split("\n") if not line.startswith(start))


def rows_of(text):
    """The lines of the reading list, the header first."""
    return [line for line in text.split("<!-- from: reads -->")[1].split("<!-- /from: reads -->")[0].split("\n") if line.startswith("|")]


PARTS = {
    "no agent line": (lambda t: without_row(t, "**Agent:**"), "`**Agent:**`"),
    "an empty agent": (lambda t: re.sub(r"(?m)^(\*\*Agent:\*\*)[^\r\n]*", r"\1", t), "`**Agent:**`"),
    "no estimate line": (lambda t: without_row(t, "**Estimated Tokens:**"), "`**Estimated Tokens:**`"),
    "an estimate without a figure": (lambda t: re.sub(r"(?m)^(\*\*Estimated Tokens:\*\*)[^\r\n]*", r"\1 open", t), "`**Estimated Tokens:**`"),
    "an empty estimate": (lambda t: re.sub(r"(?m)^(\*\*Estimated Tokens:\*\*)[^\r\n]*", r"\1", t), "`**Estimated Tokens:**`"),
    "no heading": (lambda t: t.replace("## Required Context", "## Context"), "the heading `## Required Context`"),
    "no section": (lambda t: re.sub(r"(?ms)^## Required Context.*?(?=^## )", "", t), "the heading `## Required Context`"),
    "no table": (lambda t: t.replace("\n".join(rows_of(t)), ""), "the column `File`"),
    "no header row": (lambda t: t.replace(rows_of(t)[0] + "\n", ""), "the column `File`"),
    "no column File": (lambda t: t.replace("| Priority | File |", "| Priority | Name |"), "the column `File`"),
    "no rows": (lambda t: t.replace("\n".join(rows_of(t)[2:]) + "\n", ""), "a row in the table"),
    "an empty path": (lambda t: t.replace(rows_of(t)[2], "| 1 |  | 0.0 | ~0.0K | READ | x |"), "a path in each row"),
    "a row cut short": (lambda t: t.replace(rows_of(t)[2], "| 1 |"), "a path in each row"),
    "nothing": (lambda t: "", "the heading `## Required Context`"),
}


@pytest.mark.parametrize("eol", ["\n", "\r\n"])
def test_each_part_that_the_measuring_needs_is_told_when_it_is_gone(stand, eol):
    path = stand.plan / PARSE
    whole = path.read_text(encoding="utf-8")
    path.write_text(whole, encoding="utf-8", newline=eol)
    code, out = main(stand)
    assert (code, "lack a part" in out) == (0, False), out
    for name, (take, words) in PARTS.items():
        text = take(whole)
        assert text != whole, name
        path.write_text(text, encoding="utf-8", newline=eol)
        code, out = main(stand)
        told = [line for line in out.split("\n") if line.startswith("  - without ") and line.endswith(path.name)]
        assert code == 1 and len(told) == 1 and words in told[0], (name, out)
        assert len(stand.scan()["tasks"]) == 3, name
        path.write_text(whole, encoding="utf-8", newline=eol)  # the way out that the message gives
        assert main(stand)[0] == 0, name


def test_an_empty_agent_line_never_takes_the_next_line_for_the_model(stand):
    path = stand.plan / PARSE
    path.write_text(PARTS["an empty agent"][0](path.read_text(encoding="utf-8")), encoding="utf-8")
    assert stand.scan()["tasks"][0]["model"] is None
