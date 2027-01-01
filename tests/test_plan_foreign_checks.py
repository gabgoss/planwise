"""Tests for scripts/plan_foreign_checks.py: the checks on ids of another plan, names of this machine and letters of another script."""

import json
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import check_identifier_leaks as leaks
import plan_checks as pc
import plan_foreign_checks as pfc
import test_plan_checks
from test_plan_checks import one, run, tree

root = test_plan_checks.root  # the fixture
NAMES = ("foreign-id", "private-name", "foreign-script")
TASK = "Sprint-01-Ledger/Session-01-Rows/QZX-S01-01-01-Sonnet-Task1.md"
AWAY = {"path": "../orchard-public/docs/rows.md", "action": "edit"}
CYRILLIC_O = "\u043e"


@pytest.fixture(autouse=True)
def machine(root, monkeypatch):
    """The names of an invented user in place of those of this machine. The project is a repository, so a path beside it lies in another one."""
    (root / ".git").mkdir()
    monkeypatch.setattr(leaks, "system_user", lambda: "orlaquince")
    monkeypatch.setattr(leaks, "git_value", lambda folder, key: {"user.name": "Orla Quince", "user.email": "orla.q@example.com"}[key])


def step(text, **more):
    return tree([{"steps": [{"text": text}], **more}])


def with_plan(files, **more):
    name = next(name for name in files if name.endswith("-Fields.json"))
    data = json.loads(files[name])
    data["plan"].update(more)
    return {**files, name: json.dumps(data, indent=1)}


def reported(files, root, name):
    return [row["command"] for row in run(files, root, name, at="lint")]


def test_the_entries_are_in_the_list_with_their_moments():
    assert tuple(row["id"] for row in pfc.CHECKS) == NAMES and set(NAMES) < {row["id"] for row in pc.CHECKS}
    for row in pfc.CHECKS:
        assert (row["versions"], row["moments"], row["severity"]) == ((2,), ("lint", "build", "review"), "WARNING")


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("moment", ["lint", "build", "review", "dispatch", "close"])
def test_each_entry_reports_its_faulty_sample_and_passes_its_good_one(root, name, moment):
    held = next(row for row in pfc.CHECKS if row["id"] == name)
    assert len(run(held["bad"]["tree"], root, name, at=moment)) == (moment in held["moments"])
    assert run(held["good"]["tree"], root, name, at=moment) == []


def test_a_session_of_version_1_gives_no_hit(root):
    old = {**tree([{}], version=1), TASK: f"# Task\n\n## Notes for Agent\n\nSort the r{CYRILLIC_O}ws as ABC-S04-02-01 did.\n"}
    assert [row for row in run(old, root) if row["check"] in NAMES] == []


def test_odd_values_end_in_no_crash(root):
    odd = {"outputs": [AWAY, {"path": 3}], "changes": [{"new": 4, "cases": ["x", {"given": ["C:/Users/orlaquince/x", None]}]}, 5], "criteria": [{"checks": [{"passes_on": {"a": 1}}, 2]}]}
    for files in (tree([odd]), with_plan(tree([{}]), items=["x", {"id": 3, "source": 4, "owed_to": None}], dependencies="none"), {**tree([{}]), TASK: ""},
                  {**tree([{}]), TASK: "# Task\n\n## Notes for Agent\n\n- One.\n| ABC-S04-02 | \u0436 |\n- Two.\n"}):
        assert [row for row in run(files, root) if "crashed" in row["message"]] == []


# ---- foreign-id

@pytest.mark.parametrize(("text", "name"), [
    ("Sort the rows as ABC-S04-02-01 did.", "ABC-S04-02-01"), ("The order of ABC-S04-02 counts.", "ABC-S04-02"), ("ABC-META-S01-01-02 chose the key.", "ABC-META-S01-01-02"), ("Lesson LL-214 names the trap.", "LL-214"),
    ("Close `BB-31` with it.", "BB-31")])
def test_an_id_that_nothing_names_is_reported(root, text, name):
    row = one(run(step(text), root, "foreign-id"), "WARNING", f"{name} is no id of this plan")
    assert (row["command"], row["field"]) == (text, "task[0].steps[0].text")
    named = [{"items": [{"id": "D1", "source": {"path": "docs/a.md", "part": f"\"as {name} says\""}}]}, {"items": [{"id": "D1", "owed_to": name}]}, {"dependencies": [{"plan": "Other", "artifact": f"the rows of {name}"}]},
             {"items": [{"id": "D1", "resolves": [name]}]}]
    for more in named:
        assert reported(with_plan(step(text), **more), root, "foreign-id") == []
    assert reported(step(text, claims=[{"id": "K1", "kind": "status", "statement": f"{name} is closed."}]), root, "foreign-id") == []
    other = tree([{"steps": [{"text": text}]}, {"claims": [{"id": "K1", "kind": "status", "statement": f"{name} is closed."}]}])
    assert reported(other, root, "foreign-id") == [text]


def test_a_longer_id_is_another_id(root):
    files = with_plan(step("Close BB-31 with it."), items=[{"id": "D1", "owed_to": "BB-310"}])
    assert reported(files, root, "foreign-id") == ["Close BB-31 with it."]


@pytest.mark.parametrize("text", ["Sort the rows as QZX-S01-01-02 did.", "Task S01-01-02 runs first.", "Item D-3 and UTF-8 count.", "Session-01 and Sprint-01 are done.", "Use the form ABC-S{NN}.", "The key is X-S1."])
def test_an_id_of_this_plan_and_a_form_pass(root, text):
    assert reported(step(text), root, "foreign-id") == []


def test_a_dependency_and_a_read_path_name_the_ids(root):
    assert reported(with_plan(step("Wait for ABC-S04-02-01."), dependencies=[{"plan": "ABC"}]), root, "foreign-id") == []
    held = tree([{"steps": [{"text": "Read BB-31.", "reads": [{"path": "planwise/Backlog/BB-31-Rows.md", "for": "x"}]}]}])
    assert reported(held, root, "foreign-id") == []


def test_a_command_in_a_folder_of_another_sprint_needs_a_read(root):
    folder = "planwise/Plans/Ledger/Sprint-02-Keys"
    command = f"grep -c x {folder}/Session-01-Rows/Outputs/rows.md"
    for key, field in (({"steps": [{"text": "Go.", "runs": [{"command": command}]}]}, "task[0].steps[0].runs[0].command"),
                       ({"criteria": [{"id": "C1", "text": "It holds.", "checks": [{"command": command}]}]}, "task[0].criteria[0].checks[0].command")):
        row = one(run(tree([key]), root, "foreign-id"), "WARNING", "of another sprint", folder)
        assert (row["command"], row["field"], row["session"]) == (command, field, "S01-01")
        key["steps"] = [{**key.get("steps", [{"text": "Go."}])[0], "reads": [{"path": f"{folder}/", "for": "x"}]}]
        # The words of the command itself are no read.
        assert run(tree([key]), root, "foreign-id") == []
    own = "grep -c x planwise/Plans/Ledger/Sprint-01-Ledger/Session-01-Rows/a.md"
    assert run(tree([{"steps": [{"text": "Go.", "runs": [{"command": own}, {"command": "grep -c 'Sprint-02' docs/a.md"}]}]}]), root, "foreign-id") == []


# ---- private-name

def shipped(output=AWAY, **more):
    return tree([{"outputs": [output], **more}])


def case(given):
    return {"changes": [{"kind": "repair", "new": "x", "cases": [{"given": given, "result": "One."}]}]}


@pytest.mark.parametrize(("text", "what"), [
    ("C:/Users/orlaquince/x.md", "a user folder and the user name"), ("C:\\Users\\someone\\x.md", "a user folder"), ("/home/someone/x.md", "a user folder"), ("Written by Orla Quince.", "the user name"),
    ("ORLAQUINCE wrote it", "the user name")])
def test_a_name_of_this_machine_in_a_case_is_reported_when_the_output_lies_elsewhere(root, text, what):
    row = one(run(shipped(**case(text)), root, "private-name"), "WARNING", what, "another repository")
    assert (row["command"], row["field"], row["session"]) == (text, "task[0].changes[0].cases[0].given", "S01-01")
    assert "orla" not in row["message"].casefold() and row["line"] > 1
    assert run(shipped({"path": "docs/rows.md", "action": "edit"}, **case(text)), root, "private-name") == []


@pytest.mark.parametrize("text", ["C:/Users/<user>/x.md", "/home/user/x.md", "See https://github.com/orlaquince/orchard.", "git@github.com:orlaquince/orchard.git", "The orlaquinces grow.", "docs/home/x.md"])
def test_a_placeholder_and_a_public_account_pass(root, text):
    assert run(shipped(**case(text)), root, "private-name") == []


def test_the_new_text_a_part_and_a_passing_input_are_read(root):
    name = "Orla Quince"
    for more, field in (({"changes": [{"kind": "new", "new": name}]}, "task[0].changes[0].new"), ({"criteria": [{"id": "C1", "text": "x", "checks": [{"command": "x", "passes_on": name}]}]}, "task[0].criteria[0].checks[0].passes_on")):
        assert one(run(shipped(**more), root, "private-name"), "WARNING")["field"] == field
    assert one(run(shipped({**AWAY, "holds": [{"name": f"## {name}"}]}), root, "private-name"), "WARNING")["field"] == "task[0].outputs[0].holds[0].name"


def test_only_the_output_elsewhere_counts(root):
    here = {"path": "docs/rows.md", "action": "edit"}
    changes = [{"kind": "repair", "home": [path], "new": "Orla Quince"} for path in (here["path"], AWAY["path"])]
    assert one(run(tree([{"outputs": [here, AWAY], "changes": changes}]), root, "private-name"), "WARNING")["field"] == "task[0].changes[1].new"
    assert run(tree([{"outputs": [{**here, "holds": [{"name": "Orla Quince"}]}, AWAY]}]), root, "private-name") == []


def test_a_name_that_is_too_short_leaves_a_note(root, monkeypatch):
    monkeypatch.setattr(leaks, "system_user", lambda: "abc")
    plan = pc.Plan(shipped(**case("abc")), root)
    plan.check = pfc.CHECKS[1]
    assert list(plan.check["run"](plan)) == [] and any("under 4 characters" in note for note in plan.notes)


# ---- foreign-script

@pytest.mark.parametrize(("text", "name"), [
    (f"Sort the r{CYRILLIC_O}ws.", "CYRILLIC SMALL LETTER O"), ("Sort the rows \u043f\u043e \u043a\u043b\u044e\u0447\u0443.", "CYRILLIC SMALL LETTER PE"), ("The key is \u03b1\u03b2.", "GREEK SMALL LETTER ALPHA"),
    ("Sort the \u884c now.", "CJK UNIFIED IDEOGRAPH")])
def test_a_letter_of_another_script_is_reported(root, text, name):
    row = one(run(step(text), root, "foreign-script"), "WARNING", name)
    assert (row["command"], row["field"]) == (text, "task[0].steps[0].text")


@pytest.mark.parametrize("text", [
    f"Sort the letter `{CYRILLIC_O}` last.", f"Sort the word \"r{CYRILLIC_O}ws\" last.", "The caf\u00e9 na\u00efvely sorts \u0141\u00f3d\u017a.", "Allow 5 \u00b5s and \u0394 = 3.", "The angle \u03b1 is small.", "Go \u2192 there \u2026 \u2713.",
    "The 1\u00aa row counts."])
def test_a_letter_in_code_marks_and_a_symbol_pass(root, text):
    assert reported(step(text), root, "foreign-script") == []


def test_a_fence_and_a_callout_are_read_with_their_line(root):
    files = {**tree([{}]), TASK: f"# Task\n\n## Notes for Agent\n\nSort the rows.\n\n> [!note] One\n> The r{CYRILLIC_O}ws.\n\n```\nsort r{CYRILLIC_O}ws\n```\n"}
    assert [(row["file"], row["line"]) for row in run(files, root, "foreign-script")] == [(TASK, 8), (TASK, 11)]


def test_the_rest_of_the_file_decides_which_script_is_foreign(root):
    greek = "\u03a4\u03b1\u03be\u03b9\u03bd\u03cc\u03bc\u03b7\u03c3\u03b5 \u03c4\u03b9\u03c2 \u03b3\u03c1\u03b1\u03bc\u03bc\u03ad\u03c2 \u03c4\u03bf\u03c5 \u03b1\u03c1\u03c7\u03b5\u03af\u03bf\u03c5."
    files = {**tree([{}]), TASK: f"# Task\n\n## Notes for Agent\n\n{greek}\n\n{greek[:-1]} \u0436.\n"}
    assert [row["line"] for row in run(files, root, "foreign-script")] == [7]
    asian = {**tree([{}]), TASK: "# Task\n\n## Notes for Agent\n\n\u884c\u3092\u4e26\u3079\u308b\u30ad\u30fc\u3002\n"}
    assert run(asian, root, "foreign-script") == []
