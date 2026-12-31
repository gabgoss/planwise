"""Tests for scripts/plan_design_checks.py: a design that says something else than the plan."""

import json
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import plan_checks as pc
import plan_design_checks as dc
import test_plan_checks
from plan_sample_runs import check_failures
from test_plan_checks import one, run, tree

root = test_plan_checks.root  # the fixture
NAME = "design-agree"
DESIGN = "docs/design.md"
GATES = {"id": "gates", "kind": "set", "value": ["lint", "types", "unit", "docs"]}
LIMIT = {"id": "row_limit", "kind": "value", "value": 4000}
FOUR = ([{}], [{}], [{}], [{"outputs": [{"path": "tests/test_rows.py", "action": "create"}], "steps": [{"text": "Write the test."}]}])


def planned(*sessions, facts=(), **plan):
    """A plan in memory whose copies name one design file."""
    files = tree(*(sessions or ([{}],)), facts=facts)
    for name in [name for name in files if name.endswith("-Fields.json")]:
        data = json.loads(files[name])
        data["plan"].update({"design": [DESIGN], **plan})
        files[name] = json.dumps(data, indent=1)
    return files


def told(root, text, files=None, at="lint", newline="\n", **more):
    (root / DESIGN).write_text(f"# Rows\n\n## Work\n\n{text}\n", encoding="utf-8", newline=newline)
    return [row for row in run(files or planned(**more), root, NAME, at=at)]


def test_the_entry_has_its_moments_and_both_samples():
    held = {row["id"]: row for row in dc.CHECKS}
    assert set(held) == {NAME} and NAME in {row["id"] for row in pc.CHECKS}
    assert (held[NAME]["versions"], held[NAME]["moments"], held[NAME]["severity"]) == ((2,), ("lint", "build", "review"), "WARNING")
    assert check_failures(held[NAME]) == []


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_an_old_number_of_sessions_and_a_moved_test_are_two_hits(root, newline):
    text = "The plan has three sessions.\nSession 03 writes `tests/test_rows.py`."
    found = told(root, text, planned(*FOUR), newline=newline)
    assert len(found) == 2, found
    assert "has 4 sessions" in found[0]["message"] and "QZX-S01-04-01" in found[1]["message"]
    assert [(row["file"], row["line"], row["field"], row["session"]) for row in found] == [(DESIGN, 5, "Work", ""), (DESIGN, 6, "Work", "")]
    assert found[1]["command"] == "Session 03 writes `tests/test_rows.py`." and "names the item" in found[0]["message"]
    assert (root / DESIGN).read_bytes().count(b"\r\n") == (6 if newline == "\r\n" else 0)


# ---- 1. a number of sprints, sessions or tasks

@pytest.mark.parametrize("text", ["The work is split into 3 sessions.", "This is a three-session plan.", "Sessions: 3", "| Sessions | 3 |", "In all, 2 sprints and 4 tasks.",
                                  "Sprint 1 has five sessions.", "Three sessions build the importer."])
def test_a_number_that_the_plan_does_not_have_is_a_hit(root, text):
    one(told(root, text, planned(*FOUR)), "WARNING", "the plan has" if "Sprint 1" not in text else "sprint 1 has 4 sessions")


@pytest.mark.parametrize("text", ["The plan has four sessions.", "The plan has 1 sprint and 4 tasks.", "Two tasks write the same file.", "At most three sessions run at the same time.",
                                  "Each session has two tasks.", "The first three sessions need no key.", "The plan grew from three sessions to four.", "Session 03 has one task.",
                                  "Run `make 3 sessions` in the plan.", "The user keeps three sessions open.", "The plan has about three sessions.", "The plan writes twelve task files.",
                                  "The fixture has 1 sprint, 9 sessions and 34 tasks.", "It was measured on a 9-session, 34-task plan.", "| Shape | 9 sessions / 34 tasks |", "Tasks: 0 failed.",
                                  "The plan is written by two tasks in Sprint 1, one after the other."])
def test_a_right_number_and_a_number_of_a_part_pass(root, text):
    assert told(root, text, planned(*FOUR)) == []


# ---- 2. an id beside an item, a backlog id or a test of another task

ITEMS = [{"id": "G1", "kind": "decision", "statement": "The importer keeps each row.", "tasks": ["QZX-S01-04-01"], "source": {"path": "backlog/BB-012-rows.md"}}]


@pytest.mark.parametrize(("text", "part"), [("S01-02 settles G1.", "G1"), ("| QZX-S01-02-01 | G1 |", "G1"), ("Sprint 1, session 2 closes BB-12.", "BB-12"),
                                            ("Sessions 1 and 2 write `test_rows.py`.", "test_rows.py"), ("S01-07 writes the summary.", "S01-07"), ("Session 9 writes the summary.", "ession 9")])
def test_an_id_beside_the_work_of_another_task_is_a_hit(root, text, part):
    one(told(root, text, planned(*FOUR, items=ITEMS)), "WARNING", part)


@pytest.mark.parametrize("text", ["S01-04 settles G1.", "Session 4 closes BB-012 and writes `test_rows.py`.", "After session 02, the runner settles G1.", "S01-02 hands its rows to S01-04, which settles G1.",
                                  "Session 02 does not settle G1.", "The plan ABX-S01-07 stays closed.", "The planning session 2026-09-09 chose G1.", "Sessions 1 to 4 keep G1.", "S01-02 writes the summary."])
def test_an_id_beside_its_own_work_passes(root, text):
    assert told(root, text, planned(*FOUR, items=ITEMS)) == []


def test_a_title_of_another_session_is_a_hit(root):
    files = planned([{"title": "Read the rows"}], [{"title": "Write the summary"}])
    one(told(root, "QZX-S01-01-01 (Write the summary) comes first.", files), "WARNING", "Read the rows")


# ---- 3. a signature, a name or a command

RENAME = {"outputs": [{"path": "tools/rows.py", "action": "edit"}], "changes": [
    {"kind": "rename", "old": "fetch_rows", "new": "load_rows"}, {"kind": "change signature", "old": "def save(rows)", "new": "def save(rows, target)"}]}
COMMAND = {"id": "row_count", "kind": "measured", "command": "wc -l docs/rows.md"}
SIGNATURE = {"id": "loader", "kind": "name", "value": "load(path, strict)"}


@pytest.mark.parametrize(("text", "part"), [("The row_limit is 5000.", "4000"), ("The task renames `fetch_rows` to `read_rows`.", "load_rows"), ("The tool calls `save(rows, folder)`.", "save(rows, target)"),
                                            ("The loader is `load(path)`.", "load(path, strict)"), ("The fact `row_count` comes from `wc -c docs/rows.md`.", "wc -l docs/rows.md")])
def test_another_text_of_a_name_or_a_command_is_a_hit(root, text, part):
    one(told(root, text, planned([RENAME], facts=[LIMIT, COMMAND, SIGNATURE])), "WARNING", part)


@pytest.mark.parametrize("text", ["The row_limit is 4000.", "Stop at 4000 rows.", "The task renames `fetch_rows` to `load_rows`.", "Today `save(rows)` writes one file.", "The tool calls `save(rows, target)`.",
                                  "The loader is `load(path,  strict)`.", "Call `load()` first.", "The fact `row_count` comes from `wc  -l docs/rows.md`.", "Run `wc -c docs/rows.md` too."])
def test_the_same_text_and_another_thing_pass(root, text):
    assert told(root, text, planned([RENAME], facts=[LIMIT, COMMAND, SIGNATURE])) == []


# ---- 4. a list

@pytest.mark.parametrize("text", ["The gates are lint, types and docs.", "The gates are `lint`, `types`, `unit`, `docs` and `spell`.", "The gates run in this order: types, lint, unit, docs.",
                                  "1. lint\n2. types\n3. docs\n4. unit"])
def test_another_member_or_order_is_a_hit(root, text):
    one(told(root, text, facts=[GATES]), "WARNING", "gates")


@pytest.mark.parametrize("text", ["The gates are lint, types, unit and docs.", "The gates are docs, unit, types and lint.", "Gates such as lint, types and docs are quick.", "- lint\n- types\n- docs\n- unit",
                                  "The colors are red, green and blue."])
def test_the_same_members_pass(root, text):
    assert told(root, text, facts=[GATES]) == []


# ---- 5. two values for one thing

@pytest.mark.parametrize("text", ["The batch_size is 40.\n\nSet `batch_size` to 60.", "The timeout is 30 seconds.\n\nThe timeout is 60 seconds.", "| batch_size | 40 |\n|---|---|\n| page_size | 9 |\n\n`batch_size` = 60",
                                  "The cache folder is `out/cache`.\n\nThe cache folder is `tmp/cache`."])
def test_two_values_for_one_thing_are_a_hit(root, text):
    one(told(root, text), "WARNING", "two values", "in line ")


@pytest.mark.parametrize("text", ["The batch_size is 40.\n\nSet `batch_size` to 40.", "The timeout is 30 seconds.\n\nIn a test the timeout is 60 seconds.", "The timeout is 30 seconds.\n\nThe old timeout is 60 seconds.",
                                  "The timeout is 60 seconds.\n\nThe timeout is 1 minute.", "The batch_size is 40.\n\nThe page_size is 60.", "The timeout was 30 seconds.\n\nThe timeout is 60 seconds."])
def test_one_value_or_another_condition_passes(root, text):
    assert told(root, text) == []


# ---- 6. a folder, a commit or a next id

BASE = {"id": "base", "kind": "value", "value": "a1b2c3d4e5f60718293a4b5c6d7e8f9012345678"}
FREE = {"id": "free", "kind": "value", "value": "BB-140"}


@pytest.mark.parametrize(("text", "part"), [("The script is `scripts/gen.py`.", "tools/gen.py"), ("The base is the commit 9f8e7d6c5b4a.", "a1b2c3d4"), ("The next free id is BB-138.", "BB-140"),
                                            ("QZX-S01-01-01 writes `docs/other.md`.", "`outputs` of QZX-S01-01-01")])
def test_another_folder_commit_or_next_id_is_a_hit(root, text, part):
    files = planned([{"outputs": [{"path": "tools/gen.py", "action": "create"}]}], facts=[BASE, FREE])
    one(told(root, text, files), "WARNING", part)


@pytest.mark.parametrize("text", ["The script is `tools/gen.py`.", "The script is `./tools/gen.py`.", "The script is `tools\\gen.py`.", "The script is `gen.py`.", "The base is a1b2c3d.",
                                  "The base is a1b2c3d4e5f60718293a4b5c6d7e8f9012345678.", "The next free id is BB-140.", "The old script `docs/gen.py` stays."])
def test_the_folder_commit_and_next_id_of_the_plan_pass(root, text):
    (root / "docs" / "gen.py").write_text("", encoding="utf-8")
    files = planned([{"outputs": [{"path": "tools/gen.py", "action": "create"}]}], facts=[BASE, FREE])
    assert told(root, text, files) == []


def test_a_commit_without_a_fact_has_nothing_to_differ_from(root):
    assert told(root, "Measured at the commit 9f8e7d6c5b4a. The next free id is BB-138.") == []


# ---- the design files

@pytest.mark.parametrize("text", ["The importer keeps rows for thirty days.", "A decision holds 40 rows and 7 files.", "Follow rule 3 of the style guide."])
def test_a_text_that_no_fact_and_no_item_holds_passes(root, text):
    assert told(root, text, planned(*FOUR, facts=[GATES, LIMIT], items=ITEMS)) == []


def test_a_change_log_and_a_fence_are_left_out(root):
    assert told(root, "```\nThe plan has three sessions.\n```\n\n## Change Log\n\n### First week\n\nThe plan has three sessions.", planned(*FOUR)) == []


@pytest.mark.parametrize("heading", ["Order history page", "History of an order", "Version history page", "The change log reader", "Revision marks", "Search in the history", "Document revisions screen", "3. Order history"])
def test_a_section_about_a_feature_with_history_in_its_name_is_compared(root, heading):
    one(told(root, f"Text.\n\n## {heading}\n\nThe plan has three sessions.", planned(*FOUR)), "WARNING", "4 sessions")


@pytest.mark.parametrize("heading", ["Change Log", "Changelog", "Revision history", "Version history", "History", "Revisions", "Earlier versions", "7. Change Log", "7.2 Revision history", "A. History", "**Change log**", "Change-Log ##",
                                     "Change Log (newest first)", "Document history", "History of this document", "History of changes", "Change log <!-- OPTIONAL -->", "Appendix B: Version history", "Design history:",
                                     "Changelog and revision history", "F. Revision record, 2020-01-02"])
def test_a_heading_that_is_a_change_log_as_a_whole_is_left_out(root, heading):
    assert told(root, f"Text.\n\n## {heading}\n\nThe plan has three sessions.", planned(*FOUR)) == []


def test_a_heading_inside_a_fence_with_tildes_opens_no_change_log(root):
    one(told(root, "~~~\n## Change Log\n~~~\n\nThe plan has three sessions.", planned(*FOUR)), "WARNING")
    assert told(root, "## Change Log\n\n~~~\n# Rows\n~~~\n\nThe plan has three sessions.", planned(*FOUR)) == []


@pytest.mark.parametrize("design", ["none because the request says all", ["docs/lost.md"], [], None, 7, [7, {"a": 1}]])
def test_a_plan_without_a_readable_design_gives_no_hit(root, design):
    assert run(planned(design=design), root, NAME, at="lint") == []


def test_a_design_that_cannot_be_read_is_named_in_the_notes(root):
    notes = []
    (root / DESIGN).write_bytes(b"\xff\xfe\x00 The plan")
    run(planned(design=[DESIGN, "docs/lost.md"]), root, NAME, at="lint", notes=notes)
    assert any(DESIGN in line for line in notes) and any("docs/lost.md" in line for line in notes)


def test_a_heading_behind_a_path_and_a_blank_in_a_name_are_read(root):
    (root / "docs/the d\u00e9sign.md").write_text("# Rows\n\nThe plan has three sessions.\n", encoding="utf-8")
    found = run(planned(*FOUR, design=["./docs\\the d\u00e9sign.md#rows", "docs/the d\u00e9sign.md"]), root, NAME, at="lint")
    assert one(found, "WARNING")["file"] == "docs/the d\u00e9sign.md"


def test_old_sessions_count_and_the_moments_hold(root):
    files = {**planned([{}]), "Sprint-01-Ledger/Session-02-Old/QZX-S01-02-01-Sonnet-Task1.md": "# Task\n"}
    files = {name: text.replace('"spec_version": 2', '"spec_version": 1').replace('"session": {', '"session": {"spec_version": 2, ') for name, text in files.items()}
    assert told(root, "The plan has two sessions.", files) == []
    one(told(root, "The plan has three sessions.", files), "WARNING", "2 sessions")
    assert told(root, "The plan has three sessions.", files, at="dispatch") == []


def test_a_design_that_cannot_be_read_leaves_the_check_undone(root):
    (root / DESIGN).write_bytes(b"\xff\xfe\x00")
    ran, notes = {}, []
    pc.run_checks(planned(), project_root=root, at="build", ran=ran, notes=notes)
    assert NAME not in ran and any(note.startswith(NAME) and DESIGN in note for note in notes), notes
