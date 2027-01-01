"""Tests for scripts/plan_project_checks.py: the checks and questions that a project adds, and the vague words of a design."""

import json
import re
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import config_loader
import plan_checks as pc
import plan_project_checks as ppc
import plan_question_types as pqt
import plan_questions as pq
import test_plan_checks
import test_plan_questions
from test_plan_checks import one, run, tree, write

root = test_plan_checks.root  # the fixture
project = test_plan_questions.project  # the fixture
TEMPLATE = Path(pc.__file__).parent.parent / "config.yaml.template"
FOLDER = "Sprint-01-Ledger/Session-01-Rows"
TASK = f"{FOLDER}/QZX-S01-01-01-Sonnet-Task1.md"
NOTES = "# Task\n\n## Notes for Agent\n\n"
OPEN = {"id": "open-word", "kind": "check", "command": "grep -w TBD {file}", "bad": "The owner is TBD.", "good": "The owner is Ann."}
TOLD = {"id": "who-is-told", "kind": "question", "words": "Who is told before the change goes live?", "bad": "TBD", "good": "The support team."}


def config(*entries, block=None):
    return {"plan_checks": list(entries) if block is None else block}


def settle(root, *entries, text=None):
    """Write a config that holds these entries. JSON strings are YAML strings too."""
    lines = [line for entry in entries for k, (key, value) in enumerate(entry.items()) for line in [f"{'  - ' if k == 0 else '    '}{key}: {json.dumps(value)}"]]
    write(root, {"planwise/config.yaml": text or "project:\n  name: Orchard\nplan_checks:\n" + "\n".join(lines) + "\n"})


def noted(text, **more):
    return {**tree([{}], **more), TASK: NOTES + text}


def refused(*entries, block=None):
    """The one error, and nothing that would run."""
    held = ppc.load_project_checks(config(*entries, block=block))
    assert (held.checks, held.questions) == ((), ()) and len(held.errors) == 1, held
    return held.errors[0]


# --- the block ---

@pytest.mark.parametrize("held", [None, {}, {"plan_checks": None}, {"plan_checks": []}, []])
def test_a_config_without_the_block_adds_nothing(held):
    assert ppc.load_project_checks(held) == ((), (), ())
    assert ppc.project_questions(held) == ()


def test_a_check_and_a_question_take_the_form_of_the_two_lists():
    held = ppc.load_project_checks(config(OPEN, TOLD))
    assert held.errors == () and [row["id"] for row in held.checks] == ["open-word"] and [row.id for row in held.questions] == ["who-is-told"]
    check = held.checks[0]
    assert (check["versions"], check["moments"], check["severity"]) == ((2,), ("lint", "build", "review"), "WARNING")
    assert set(check) == {"id", "versions", "moments", "severity", "run", "bad", "good"}
    question = held.questions[0]
    assert (question.moment, question.who, question.goes_to, question.words) == ("spec", "planner", "`plan.answers`", TOLD["words"])


def test_the_samples_of_a_loaded_check_are_plans_that_it_reports_and_passes(root, monkeypatch):
    settle(root, OPEN)
    check = ppc.load_project_checks(config(OPEN)).checks[0]
    assert len(run(check["bad"]["tree"], root, "open-word")) == 1
    assert run(check["good"]["tree"], root, "open-word") == []


@pytest.mark.parametrize(("change", "words"), [
    ({"bad": "The owner is open."}, ["`bad`", "reports nothing"]),
    ({"good": "The owner is not TBD."}, ["`good`", "The owner is not TBD."]),
    ({"command": "grep -w TBD docs/a.md"}, ["{file}", "once"]),
    ({"command": "grep -w TBD {file} {file}"}, ["{file}", "once"]),
    ({"command": "grep -w TBD docs/{file}"}, ["{file}", "word of its own"]),
    ({"command": "Grep pattern='TBD' path='{file}'"}, ["{file}", "word of its own"]),
    ({"command": "python tools/a.py {file}"}, ["python", "allowlist"]),
    ({"command": "grep TBD {file} | wc -l"}, ["metacharacters"]),
    ({"command": "grep 'TBD {file}"}, ["unterminated quote"]),
    ({"command": "grep -E '(TBD' {file}"}, ["grep: "]),
    ({"command": "grep '\bTBD' {file}"}, ["control character", "single quotes"]),
    ({"command": "wc -l {file}"}, ["`good`"]),
    ({"command": "grep -c TBD {file}"}, ["`good`"]),
    ({"command": "   "}, ["`command`", "text"]),
    ({"command": ["grep", "TBD", "{file}"]}, ["`command`", "text"]),
    ({"id": "doubles"}, ["doubles", "already"]),
    ({"id": "vague-bound"}, ["vague-bound", "already"]),
    ({"id": "cases"}, ["cases", "already"]),
    ({"id": "Open Word"}, ["`id`", "small letters"]),
    ({"id": 12}, ["`id`", "text"]),
    ({"kind": "rule"}, ["`kind`", "check or question"]),
    ({"kind": ["check"]}, ["`kind`"]),
    ({"bad": None}, ["`bad`", "text"]),
    ({"good": 12}, ["`good`", "text"]),
    ({"words": "Who?"}, ["`words`", "check"]),
    ({"owner": "Ann"}, ["`owner`"]),
])
def test_a_wrong_check_is_refused_with_its_place(change, words):
    field, message = refused({**OPEN, **change})
    assert field == "plan_checks[0]" and all(word in message for word in words), message


@pytest.mark.parametrize("key", ["id", "kind", "command", "bad", "good"])
def test_a_check_that_lacks_a_key_is_refused(key):
    assert f"`{key}`" in refused({name: value for name, value in OPEN.items() if name != key})[1]


@pytest.mark.parametrize(("change", "words"), [
    ({"bad": "The support team."}, ["`bad`"]), ({"good": "TBD"}, ["`good`"]), ({"good": "who is told before the change goes live"}, ["`good`"]),
    ({"words": ""}, ["`words`", "text"]), ({"id": "source-says"}, ["already"]), ({"id": "typed-pin", "command": "grep a {file}"}, ["`command`", "question"])])
def test_a_wrong_question_is_refused(change, words):
    message = refused({**TOLD, **change})[1]
    assert all(word in message for word in words), message


@pytest.mark.parametrize("bad", ["", "TBD", "Who is told before the change goes live?", "WHO IS TOLD before the change\ngoes live"])
def test_an_empty_answer_and_the_words_of_the_question_leave_it_open(bad):
    assert ppc.load_project_checks(config({**TOLD, "bad": bad})).errors == ()


@pytest.mark.parametrize(("block", "field"), [("TBD", "plan_checks"), ({"id": "a"}, "plan_checks"), (7, "plan_checks"), (["TBD"], "plan_checks[0]"), ([None], "plan_checks[0]")])
def test_a_block_or_an_entry_of_another_type_is_refused(block, field):
    assert refused(block=block)[0] == field


def test_a_wrong_entry_stops_no_other_one_and_a_second_id_is_refused():
    held = ppc.load_project_checks(config({**OPEN, "id": "broken", "bad": "None."}, OPEN, TOLD, {**TOLD, "id": "open-word"}))
    assert [field for field, _message in held.errors] == ["plan_checks[0]", "plan_checks[3]"]
    assert len(held.checks) == len(held.questions) == 1


# --- the run of the checks ---

def test_a_hit_is_a_warning_with_its_place(root):
    settle(root, OPEN)
    files = noted("Ask Ann.\n\n- The owner is TBD.\n")
    for moment in ("lint", "build", "review", "dispatch", "close"):
        found = run(files, root, "open-word", at=moment)
        if moment in ("dispatch", "close"):
            assert found == []
            continue
        row = one(found, "WARNING", "open-word", "The owner is Ann.")
        assert (row["file"], row["line"], row["session"], row["field"], row["command"]) == (TASK, 7, "S01-01", "S01-01-01 Notes for Agent", "- The owner is TBD.")


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_a_plan_folder_with_odd_names_gives_the_same_hits(root, newline):
    settle(root, OPEN)
    folder = "Sprint-01-Ledger/Session-01-Rows \u00e4 b/QZX-S01-01-01-Sonnet-Task1.md"
    files = {name.replace("Session-01-Rows", "Session-01-Rows \u00e4 b"): text for name, text in noted("Caf\u00e9 is TBD.\n").items()}
    write(root / "plans" / "My Plan", files, newline)
    row = one(run(root / "plans" / "My Plan", root, "open-word"), "WARNING")
    assert (row["file"], row["line"], row["command"]) == (f"plans/My Plan/{folder}", 5, "Caf\u00e9 is TBD.")


@pytest.mark.parametrize("options", ["-w", "-nw", "-ow", "-now", "-Hw", "-hw", "-Hnw", "-w -A1", "-w --"])
def test_each_option_keeps_the_line_of_a_hit(root, options):
    settle(root, {**OPEN, "command": f"grep {options} TBD {{file}}"})
    found = run(noted("A TBDs row.\n\nTBD\n\nThe TBD is TBD.\n\nTBD\n\n12:TBD\n\nEnd.\n"), root, "open-word")
    assert [(row["line"], row["command"]) for row in found] == [(7, "TBD"), (9, "The TBD is TBD."), (11, "TBD"), (13, "12:TBD")]


def test_a_command_that_names_only_the_file_reports_the_file(root):
    settle(root, {**OPEN, "id": "no-owner", "command": "grep -L Owner {file}", "bad": "Rows.", "good": "Owner: Ann."})
    found = run({**noted("Owner: Ann.\n"), f"{FOLDER}/QZX-S01-01-Orchestration.md": "# One\n"}, root, "no-owner")
    assert [(row["file"].rsplit("/", 1)[-1], row["line"], row["command"]) for row in found] == [("QZX-Master-Plan.md", 1, ""), ("QZX-S01-01-Orchestration.md", 1, "")]


def test_the_files_that_no_author_writes_are_not_read(root):
    settle(root, OPEN)
    text = "# One\n\nTBD\n"
    files = {**tree([{"steps": [{"text": "TBD"}]}]), f"{FOLDER}/QZX-S01-01-Recovery.md": text, f"{FOLDER}/Outputs/QZX-Report.md": text, "Notes.md": text}
    assert run(files, root, "open-word") == []
    assert {row["file"] for row in run({**files, "QZX-Master-Plan.md": text, "Sprint-01-Ledger/QZX-S01-Sprint-Plan.md": text}, root, "open-word")} == {
        "QZX-Master-Plan.md", "Sprint-01-Ledger/QZX-S01-Sprint-Plan.md"}


def test_a_plan_of_version_1_gets_no_check_and_no_error_of_the_project(root):
    settle(root, OPEN, {**OPEN, "id": "broken", "bad": "None."})
    files = {**noted("TBD\n", version=1)}
    assert [row for row in run(files, root) if row["check"] in ("open-word", "project-checks")] == []


def test_one_session_is_checked_alone(root):
    settle(root, OPEN)
    second = "Sprint-01-Ledger/Session-02-Rows/QZX-S01-02-01-Sonnet-Task1.md"
    files = {**tree([{}], [{}]), TASK: "# Task\n\nTBD\n", second: "# Task\n\nTBD\n"}
    assert [row["file"] for row in run(files, root, "open-word")] == [TASK, second]
    assert [row["file"] for row in run(files, root, "open-word", sessions=["S01-02"])] == [second]


def test_a_refused_entry_is_an_error_with_its_line_in_the_config(root):
    settle(root, OPEN, {**OPEN, "id": "broken", "bad": "None."})
    found = run(noted("TBD\n"), root)
    assert len([row for row in found if row["check"] == "open-word"]) == 1
    row = one([row for row in found if row["check"] == "project-checks"], "ERROR", "`bad`")
    assert (row["field"], row["file"], row["session"]) == ("plan_checks[1]", "planwise/config.yaml", "")
    assert (root / row["file"]).read_text(encoding="utf-8").split("\n")[row["line"] - 1] == '  - id: "broken"'
    assert not [row for row in run(noted("TBD\n"), root, at="dispatch") if row["check"] == "project-checks"]


def test_a_config_that_nobody_can_read_leaves_a_note(root):
    settle(root, text="project:\n  name: Orchard\nplan_checks:\n  - id: a\n    command: grep 'a: b' {file}\n")
    notes = []
    run(noted("TBD\n"), root, notes=notes)
    assert len([note for note in notes if "planwise/config.yaml" in note and "checks of the project did not run" in note and "\n" not in note]) == 1, notes


def test_a_command_reads_a_file_of_the_project_from_its_root(root, monkeypatch, tmp_path):
    write(root, {"docs/words.txt": "TBD\n"})
    settle(root, {**OPEN, "command": "grep -wf docs/words.txt {file}"})
    monkeypatch.chdir(tmp_path)
    assert len(run(noted("TBD\n"), root, "open-word")) == 1


def test_a_temporary_folder_with_a_blank_is_quoted(root, monkeypatch, tmp_path):
    settle(root, OPEN, {**OPEN, "id": "quoted", "command": "grep -w TBD \"{file}\""})
    (tmp_path / "a temp folder").mkdir()
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path / "a temp folder"))
    found = run(noted("TBD\n"), root)
    assert [row["check"] for row in found if row["check"] in ("open-word", "quoted", "project-checks")] == ["open-word", "quoted"]
    assert list((tmp_path / "a temp folder").iterdir()) == []


# --- the two readers of the config ---

FORMS = [
    ("""'grep -nE "TBD|TK{1,2}: [a-z]#" {file}'""", 'grep -nE "TBD|TK{1,2}: [a-z]#" {file}'),
    ("""'grep -nE "\\bTBD\\b" {file}'""", 'grep -nE "\\bTBD\\b" {file}'),
    ("""'grep -nE ''it: x'' {file}'""", "grep -nE 'it: x' {file}"),
    (""""grep -nE 'TBD\\\\b' {file}\"""", "grep -nE 'TBD\\b' {file}"),
    ("grep -w TBD {file}", "grep -w TBD {file}"),
    (">-\n      grep -nE 'a: b|c #d'\n      {file}", "grep -nE 'a: b|c #d' {file}"),
]


@pytest.mark.parametrize("with_yaml", [True, False])
@pytest.mark.parametrize(("typed", "read"), FORMS)
def test_both_readers_give_one_command(root, monkeypatch, with_yaml, typed, read):
    if with_yaml:
        pytest.importorskip("yaml")
    monkeypatch.setattr(config_loader, "HAS_YAML", with_yaml)
    settle(root, text=f"project:\n  name: Orchard\nplan_checks:\n  - id: a\n    command: {typed}\n")
    held = config_loader.load_config(config_path=root / "planwise/config.yaml")
    assert held["plan_checks"] == [{"id": "a", "command": read}]


@pytest.mark.parametrize("with_yaml", [True, False])
def test_a_command_that_a_comment_sign_cuts_is_refused(root, monkeypatch, with_yaml):
    if with_yaml:
        pytest.importorskip("yaml")
    monkeypatch.setattr(config_loader, "HAS_YAML", with_yaml)
    settle(root, text="project:\n  name: Orchard\nplan_checks:\n  - id: a\n    kind: check\n    command: grep -w TBD #x {file}\n    bad: TBD\n    good: x\n")
    held = ppc.load_project_checks(config_loader.load_config(config_path=root / "planwise/config.yaml"))
    assert "{file}" in held.errors[0][1] and "single quotes" in held.errors[0][1]


@pytest.mark.parametrize("with_yaml", [True, False])
def test_the_example_of_the_template_loads(root, monkeypatch, with_yaml):
    if with_yaml:
        pytest.importorskip("yaml")
    block = re.search(r"^plan_checks: \[\]\n((?:#[^\n]*\n)+)", TEMPLATE.read_text(encoding="utf-8"), re.MULTILINE)
    monkeypatch.setattr(config_loader, "HAS_YAML", with_yaml)
    settle(root, text="project:\n  name: Orchard\nplan_checks:\n" + re.sub(r"^#", "", block[1], flags=re.MULTILINE))
    held = ppc.load_project_checks(config_loader.load_config(config_path=root / "planwise/config.yaml"))
    assert held.errors == () and len(held.checks) == len(held.questions) == 1


# --- the questions of the project ---

def answers(*texts, version=2, about="plan"):
    return {"spec_version": version, "answers": [{"ask": "who-is-told", "about": about, "answer": text} for text in texts]}


def asked(spec, moment="spec", held=None, **more):
    return [ask for ask in pq.owed(spec, moment, config=config(OPEN, TOLD) if held is None else held, **more) if ask.id == "who-is-told"]


def test_a_question_is_owed_once_per_plan_until_somebody_answers_it():
    ask, = asked({"spec_version": 2})
    assert (ask.who, ask.about, ask.words, ask.goes_to, ask.missing) == ("planner", "plan", TOLD["words"], "`plan.answers`", ("the answer",))
    assert ask.line().startswith("ASK: who-is-told | plan (")
    for text in ("", " TBD ", "Who is told before the change goes live"):
        assert len(asked(answers(text))) == 1
    assert asked(answers("The support team.")) == []
    assert asked(answers("The support team."), answered=True)[0].missing == ()


def test_a_question_needs_the_config_of_the_caller_its_moment_and_version_2():
    assert asked({"spec_version": 2}, held={}) == [] and asked({}) == [] and asked({"spec_version": 2}, "tasks") == []
    assert [ask for ask in pq.owed({"spec_version": 2}, "spec") if ask.id == "who-is-told"] == []


def test_the_list_of_the_plugin_stays_and_a_wrong_question_is_not_asked():
    before = tuple(question.id for question in pq.QUESTIONS)
    assert asked({"spec_version": 2}, held=config({**TOLD, "good": "TBD"})) == []
    asked({"spec_version": 2})
    assert tuple(question.id for question in pq.QUESTIONS) == before


def test_the_words_of_a_question_may_hold_braces():
    held = config({**TOLD, "words": "Who reads {name} and {found}?"})
    assert asked({"spec_version": 2}, held=held)[0].words == "Who reads {name} and {found}?"


def test_the_samples_of_a_question_owe_it_and_owe_it_not():
    question = ppc.project_questions(config(TOLD))[0]
    hit, = question.condition(question.owes)
    assert question.check(hit) == ["the answer"] and question.condition(question.owes_not) == []
    assert isinstance(question, pqt.Question)


# --- the vague words of a design ---

def test_the_design_option_notes_a_vague_word_and_keeps_its_exit_code(project, capsys):
    design = test_plan_questions.design
    texts = {"plain": "It adds two numbers.", "vague": "It adds several numbers."}
    for answers_given, code in ((test_plan_questions.FULL["code"], 0), ({}, 1)):
        printed = {}
        for name, text in texts.items():
            path = project(design(text=text, answers=answers_given, whole=test_plan_questions.WHOLE))
            assert pq.main(["--design", path, "--design", f"./{path}"]) == code
            printed[name] = [line for line in capsys.readouterr().out.splitlines() if line.startswith("NOTE: vague-bound")]
        assert printed["plain"] == [] and len(printed["vague"]) == 1
        assert "design.md:9 " in printed["vague"][0] and "It adds several numbers." in printed["vague"][0] and "'several' has no limit" in printed["vague"][0]


def test_a_heading_inside_a_fence_with_tildes_opens_no_section():
    text = "## One\n~~~\n## Two\n~~~\nThe text.\n"
    assert ppc._heading(text, 5) == ppc._heading("## One\n```\n## Two\n```\nThe text.\n", 5) == "One"
