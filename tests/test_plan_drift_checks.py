"""Tests for scripts/plan_drift_checks.py: names and values of the last build that a text still holds."""

import json
import sys
from itertools import pairwise
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import plan_checks as pc
import plan_drift_checks as dc
import test_plan_checks
from plan_sample_runs import check_failures
from test_plan_checks import one, run, write
from test_plan_design_checks import DESIGN, planned

root = test_plan_checks.root  # the fixture
FOLDER = "Sprint-01-Ledger/Session-01-Rows"
TASK = f"{FOLDER}/QZX-S01-01-01-Sonnet-Task1.md"
GONE = f"{FOLDER}/QZX-S01-01-03-Sonnet-Task3.md"
HASH = "0" * 64


@pytest.fixture
def bodies(root):
    folder = root / "bodies"
    folder.mkdir()
    return folder


def note(text, *sessions, head="Notes for Agent", **plan):
    return {**planned(*sessions, **plan), TASK: f"# Task\n\n## {head}\n\n{text}\n"}


def manifest(bodies, files=(), stale=(GONE,), size=None, name="QZX-build-manifest.json", **more):
    data = {"files": dict.fromkeys(files, HASH), "stale": dict.fromkeys(stale, HASH), **({"plan_size": size} if size else {}), **more}
    (bodies / name).write_text(json.dumps(data), encoding="utf-8")


def record(bodies, *rows):
    (bodies / "QZX-value-changes.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")


def test_the_entries_have_their_moments_and_both_samples():
    held = {row["id"]: row for row in dc.CHECKS}
    assert set(held) == {"old-form", "stale-copy"} < {row["id"] for row in pc.CHECKS}
    assert (held["old-form"]["moments"], held["old-form"]["severity"]) == (("lint", "build"), "ERROR")
    assert (held["stale-copy"]["moments"], held["stale-copy"]["severity"]) == (("build",), "WARNING")
    for row in dc.CHECKS:
        assert row["versions"] == (2,) and row["reads_notes"] and check_failures(row) == []


# ---- old-form: a task id and a file name

@pytest.mark.parametrize("text", ["Start after S01-01-03.", "S01-01-03 hands over the rows.", "Read `QZX-S01-01-03-Sonnet-Task3.md` first.", "| QZX-S01-01-03 | rows |", "Nothing waits for `S01-01-03`"])
@pytest.mark.parametrize("table", ["files", "stale"])
def test_an_old_id_or_file_name_is_refused(root, bodies, text, table):
    manifest(bodies, **{"files": [TASK], "stale": [], table: [GONE]})
    row = one(run(note(text), root, "old-form", bodies_dir=bodies), "ERROR", "S01-01-03", "last build")
    assert (row["file"], row["line"], row["session"], row["command"]) == (TASK, 5, "S01-01", text)


@pytest.mark.parametrize("text", ["Start after S01-01-01.", "Start after S01-01-031.", "The plan ABX-S01-01-03 stays.", "QZX-S01-01-03-Opus-Rows.md is another file.", "S01-01-03 became S01-01-01.",
                                  "This task was formerly S01-01-03.", "Read x-S01-01-03."])
def test_a_name_of_today_a_longer_name_and_a_rename_pass(root, bodies, text):
    manifest(bodies)
    assert run(note(text), root, "old-form", bodies_dir=bodies) == []


def test_a_renamed_file_of_a_task_that_stands_is_refused_by_its_name_only(root, bodies):
    manifest(bodies, stale=[TASK.replace("Sonnet-Task1", "Opus-Old one")])
    one(run(note("Read `QZX-S01-01-01-Opus-Old one.md`."), root, "old-form", bodies_dir=bodies), "ERROR", "Opus-Old one")
    assert run(note("See QZX-S01-01-01 for the rows."), root, "old-form", bodies_dir=bodies) == []


def test_a_file_that_came_back_and_an_old_name_inside_a_new_one_pass(root, bodies):
    manifest(bodies, stale=[TASK, f"{FOLDER}/QZX-S01-01-02-Sonnet-New.md"])
    files = {**note("Read QZX-S01-01-01-Sonnet-Task1.md and QZX-S01-01-02-Sonnet-New rows.md."), f"{FOLDER}/QZX-S01-01-02-Sonnet-New rows.md": "# Task\n"}
    assert run(files, root, "old-form", bodies_dir=bodies) == []


def test_a_dropped_file_that_still_stands_in_the_folder_is_an_old_name(root, bodies):
    folder = write(root / "Ledger", {**note("Start after S01-01-03."), GONE: "# Task\n"}, newline="\r\n")
    manifest(bodies, files=[TASK])
    assert one(run(folder, root, "old-form", bodies_dir=bodies), "ERROR")["line"] == 5
    manifest(bodies, files=[TASK, GONE], stale=[])
    assert run(folder, root, "old-form", bodies_dir=bodies) == []


def test_a_change_log_and_a_recovery_file_are_left_out(root, bodies):
    manifest(bodies)
    files = {**note("### Week one\n\nStart after S01-01-03.", head="Change Log"), f"{FOLDER}/QZX-S01-01-Recovery.md": "# State\n\n## Rows\n\nS01-01-03 ends.\n"}
    assert run(files, root, "old-form", bodies_dir=bodies) == []


def test_a_design_a_field_a_command_and_a_fence_are_read(root, bodies):
    manifest(bodies)
    (root / DESIGN).write_text("# Rows\n\nS01-01-03 ends the work.\n", encoding="utf-8")
    task = {"steps": [{"text": "Wait for S01-01-03.", "runs": [{"command": "cat QZX-S01-01-03-Sonnet-Task3.md"}, {"command": "grep -c S01-01-03 docs/rows.md"}]}]}
    found = run(note("```\nwc -l QZX-S01-01-03-Sonnet-Task3.md\n```", [task]), root, "old-form", bodies_dir=bodies)
    assert {row["file"] for row in found} == {DESIGN, TASK, f"{FOLDER}/QZX-S01-01-Fields.json"} and len(found) == 4
    assert "task[0].steps[0].runs[0].command" in {row["field"] for row in found}


@pytest.mark.parametrize("status", ["IN_PROGRESS", "COMPLETE", "NOT_STARTED"])
def test_a_started_sprint_is_left_out(root, bodies, status):
    manifest(bodies, stale=[GONE.replace("-03-", "-04-")])
    files = note("Start after S01-01-04.", items=[{"id": "G1", "kind": "decision", "statement": "It waits for S01-01-04."}])
    files[f"{FOLDER}/QZX-S01-01-Recovery.md"] = f"# State\n\n**Session Status:** {status}\n"
    found = run(files, root, "old-form", bodies_dir=bodies)
    assert {row["field"].split("[")[0] for row in found} == ({"items"} if status != "NOT_STARTED" else {"items", "S01-01-01 Notes for Agent"})


# ---- old-form: the old size of the plan

OLD = {"sessions": 3, "tasks": 3, "route": "inline"}


@pytest.mark.parametrize("text", ["The plan has three sessions.", "The work is split into 3 sessions.", "A three-session plan builds the ledger.", "Total sessions: 3"])
def test_an_old_number_of_sessions_is_refused_at_lint_only(root, bodies, text):
    manifest(bodies, stale=[], size=OLD)
    (root / DESIGN).write_text(f"# Rows\n\n{text}\n", encoding="utf-8")
    files = planned([{}], [{}], [{}], [{}])
    assert one(run(files, root, "old-form", bodies_dir=bodies, at="lint"), "ERROR", "4 sessions")["file"] == DESIGN
    assert run(files, root, "old-form", bodies_dir=bodies) == []


@pytest.mark.parametrize("text", ["The plan has four sessions.", "The user opens three sessions.", "Each plan reads at most three sessions.", "The plan grew from three sessions to four.", "Three tasks of the plan write the same file.",
                                  "The plan keeps the last three sessions.", "The plan has 3 rows."])
def test_another_number_and_a_number_of_something_else_pass(root, bodies, text):
    manifest(bodies, stale=[], size=OLD)
    (root / DESIGN).write_text(f"# Rows\n\n{text}\n", encoding="utf-8")
    assert run(planned([{}], [{}], [{}], [{}]), root, "old-form", bodies_dir=bodies, at="lint") == []


# ---- no earlier build

def notes_of(files, root, **more):
    notes = []
    assert run(files, root, notes=notes, **more) == [] or True
    return "\n".join(notes)


@pytest.mark.parametrize("text", [None, "", "{", "[]", '{"files": 7}', '{"files": {}}', '{"files": {"a.md": 1}, "stale": null}'])
def test_a_manifest_that_is_absent_broken_or_old_gives_no_hit(root, bodies, text):
    if text is not None:
        (bodies / "QZX-build-manifest.json").write_text(text, encoding="utf-8")
    assert run(note("Start after S01-01-03."), root, "old-form", bodies_dir=bodies) == []
    said = notes_of(note("Start."), root, bodies_dir=bodies)
    assert ("old-form: no earlier build" in said) == (text is None or '"files": {' not in text), said


def test_a_call_without_a_bodies_folder_and_a_plan_without_a_record_say_so(root, bodies):
    assert "old-form, stale-copy" in notes_of(note("Start."), root)
    assert "stale-copy: no earlier build" in notes_of(note("Start."), root, bodies_dir=bodies)
    ran = {}
    pc.run_checks(note("Start."), project_root=root, bodies_dir=bodies, at="build", ran=ran)
    assert "stale-copy" not in ran, "a lost record closes no older hit"
    record(bodies)
    pc.run_checks(note("Start."), project_root=root, bodies_dir=bodies, at="build", ran=ran)
    assert ran["stale-copy"] == set()


def test_the_manifest_of_a_meta_plan_has_its_own_name(root, bodies):
    manifest(bodies, stale=[GONE.replace("QZX-", "QZX-META-")], name="QZX-META-build-manifest.json")
    one(run(note("Start after QZX-META-S01-01-03.", meta=True), root, "old-form", bodies_dir=bodies), "ERROR")


# ---- stale-copy

LIMIT = {"id": "row_limit", "kind": "value", "value": 5000}
MOVED = {"field": "plan.facts[row_limit].value", "old": 4000, "new": 5000}


@pytest.mark.parametrize("text", ["Stop the import at 4000 rows.", "The import ends at 4,000.", "`4000` is the limit."])
def test_an_old_value_in_a_text_is_a_warning(root, bodies, text):
    record(bodies, MOVED)
    row = one(run(note(text, facts=[LIMIT]), root, "stale-copy", bodies_dir=bodies), "WARNING", "4000", "5000", "row_limit")
    assert (row["file"], row["line"], row["command"]) == (TASK, 5, text)
    assert run(note(text, facts=[LIMIT]), root, "stale-copy", bodies_dir=bodies, at="lint") == []


def test_a_line_separator_inside_an_entry_cuts_no_line(root, bodies):
    lines = [json.dumps({**MOVED, "said": f"a{sign}b"}, ensure_ascii=False) for sign in ("\u2028", "\u2029", "\x85")]
    for line in lines:
        (bodies / "QZX-value-changes.jsonl").write_bytes(f"{line}\r\n".encode())
        assert len(run(note("Stop at 4000 rows.", facts=[LIMIT]), root, "stale-copy", bodies_dir=bodies)) == 1


@pytest.mark.parametrize("text", ["Stop the import at 5000 rows.", "Raise the limit from 4000 to 5000.", "The table has 14000 rows.", "Read rows-4000.md.", "The port is 4000.5."])
def test_a_text_that_only_looks_like_the_old_value_passes(root, bodies, text):
    record(bodies, MOVED)
    assert run(note(text, facts=[LIMIT]), root, "stale-copy", bodies_dir=bodies) == []


@pytest.mark.parametrize(("text", "hits"), [("Print 14 rows.", 1), ("Print page 14.", 0), ("Print 14.", 0)])
def test_a_short_value_counts_with_its_unit_only(root, bodies, text, hits):
    record(bodies, {"field": "plan.facts[rows].value", "old": 14, "new": 15})
    assert len(run(note(text, facts=[{"id": "rows", "kind": "value", "value": 15}]), root, "stale-copy", bodies_dir=bodies)) == hits


def test_a_value_that_moved_back_or_on_is_left_to_its_last_entry(root, bodies):
    record(bodies, MOVED, {**MOVED, "old": 5000, "new": 4000})
    back = [{**LIMIT, "value": 4000}]
    assert run(note("Stop at 4000 rows.", facts=back), root, "stale-copy", bodies_dir=bodies) == []
    one(run(note("Stop at 5000 rows.", facts=back), root, "stale-copy", bodies_dir=bodies), "WARNING")


@pytest.mark.parametrize(("moves", "today", "hits"), [
    ((1400, 1500, 1600), 1600, {1400, 1500}), ((1400, 1500, 1600, 1700), 1700, {1400, 1500, 1600}), ((1400, 1500, 1400), 1400, {1500}), ((1400, 1500, 1600, 1400), 1400, {1500, 1600}),
    ((1500, 1400, 1500, 1600), 1600, {1400, 1500}), (("1400", 1500, 1400), 1400, {1500})])
def test_each_earlier_value_of_a_fact_is_an_old_one(root, bodies, moves, today, hits):
    record(bodies, *({"field": "plan.facts[rows].value", "old": old, "new": new} for old, new in pairwise(moves)))
    facts = [{"id": "rows", "kind": "value", "value": today}]
    for number in (1400, 1500, 1600, 1700):
        found = run(note(f"Stop at {number} rows.", facts=facts), root, "stale-copy", bodies_dir=bodies)
        assert len(found) == (number in hits), number
        assert all(f"was {number} and is {today} today" in row["message"] for row in found)


def test_an_earlier_statement_and_an_earlier_list_are_old_too(root, bodies):
    held = ["The importer keeps rows for thirty days.", "The importer keeps rows for forty days.", "The importer keeps rows for sixty days."]
    gates = [["lint", "types"], ["lint", "unit"], ["lint", "docs"]]
    record(bodies, *({"field": field, "old": old, "new": new} for field, rows in (("plan.items[G1].statement", held), ("plan.facts[gates].value", gates)) for old, new in pairwise(rows)))
    more = {"items": [{"id": "G1", "kind": "decision", "statement": held[-1]}], "facts": [{"id": "gates", "kind": "set", "value": gates[-1]}]}
    for text in (*held[:2], "Run lint and types.", "Run lint and unit."):
        one(run(note(text, **more), root, "stale-copy", bodies_dir=bodies), "WARNING", "today")
    for text in (held[-1], "Run lint and docs."):
        assert run(note(text, **more), root, "stale-copy", bodies_dir=bodies) == []


STATUSES = [("NOT_STARTED", False), ("PENDING", False), ("-", False), ("IN_PROGRESS", True), ("COMPLETE (2020-01-02)", True), ("\N{WHITE HEAVY CHECK MARK} COMPLETE", True), ("in_progress", True)]


@pytest.mark.parametrize(("status", "begun"), STATUSES)
def test_an_open_hit_of_a_started_sprint_does_not_turn_fixed(root, bodies, status, begun):
    from plan_settle import settle
    record(bodies, MOVED)
    (root / DESIGN).write_text("# Rows\n", encoding="utf-8")
    second = "Sprint-02-Ledger/Session-01-Rows"
    files = note("Stop at 4000 rows.", facts=[LIMIT])
    files["Sprint-01-Ledger/QZX-S01-Sprint-Plan.md"] = "# Sprint\n\n## Goal\n\nIt stops at `4000`.\n"
    data = json.loads(files[f"{FOLDER}/QZX-S01-01-Fields.json"])
    data["sprint"]["number"] = 2
    files.update({f"{second}/QZX-S02-01-Fields.json": json.dumps(data), f"{second}/QZX-S02-01-01-Sonnet-Task1.md": "# Task\n\n## Notes for Agent\n\nWait for 4000 rows.\n"})

    def after():
        notes, ran = [], {}
        found = [row for row in pc.run_checks(files, project_root=root, bodies_dir=bodies, ran=ran, notes=notes, checks=dc.CHECKS) if row["severity"] == "WARNING"]
        settle(found, [], ran=ran, sessions=None, bodies_dir=bodies, abbrev="QZX")
        held = {row["id"]: row for row in map(json.loads, (bodies / "QZX-outcomes.jsonl").read_text(encoding="utf-8").splitlines()) if row["check"] == "stale-copy"}
        assert not any("did not do its whole work" in line for line in notes)
        return sorted((row["session"], row["state"]) for row in held.values()), ran
    states, ran = after()
    assert states == [("", "open"), ("S01-01", "open"), ("S02-01", "open")] and ran["stale-copy"] == set()
    files[f"{FOLDER}/QZX-S01-01-Recovery.md"] = f"# State\n\n**Session Status:** {status}\n"
    states, ran = after()
    assert states == [("", "open"), ("S01-01", "open"), ("S02-01", "open")] and ran["stale-copy"] == ({"S01-01"} if begun else set())
    files[TASK] = files[f"{second}/QZX-S02-01-01-Sonnet-Task1.md"] = "# Task\n"
    files["Sprint-01-Ledger/QZX-S01-Sprint-Plan.md"] = "# Sprint\n"
    assert after()[0] == [("", "open" if begun else "fixed"), ("S01-01", "open" if begun else "fixed"), ("S02-01", "fixed")]


def test_an_old_statement_and_an_old_claim_are_found_over_a_line_break(root, bodies):
    items = [{"id": "G1", "kind": "decision", "statement": "The importer keeps rows for sixty days."}]
    record(bodies, {"field": "plan.items[G1].statement", "old": "The importer keeps rows for thirty days.", "new": items[0]["statement"]},
           {"field": "S01-01.tasks[1].claims[K1].value", "old": "north barn", "new": "south barn"})
    files = note("We agreed: the importer keeps\nrows for thirty days.\n\nThe rows stand in the north barn.", [{"claims": [{"id": "K1", "kind": "status", "statement": "Rows.", "value": "south barn"}]}], items=items)
    found = run(files, root, "stale-copy", bodies_dir=bodies)
    assert [row["line"] for row in found] == [5, 8] and "{claim:K1}" in found[1]["message"]


def test_an_old_list_is_found_and_a_new_one_passes(root, bodies):
    record(bodies, {"field": "plan.facts[gates].value", "old": ["lint", "types", "unit"], "new": ["lint", "types", "unit", "docs"]})
    facts = [{"id": "gates", "kind": "set", "value": ["lint", "types", "unit", "docs"]}]
    one(run(note("Run lint, types and unit.", facts=facts), root, "stale-copy", bodies_dir=bodies), "WARNING", "gates")
    assert run(note("Run lint, types, unit and docs. Then lint the types.", facts=facts), root, "stale-copy", bodies_dir=bodies) == []


def test_the_design_a_command_and_the_backlog_items_are_read(root, bodies):
    (root / "planwise/Backlog").mkdir(parents=True)
    (root / "planwise/config.yaml").write_text("project:\n  name: \"Barn\"\n", encoding="utf-8")
    for number in (12, 13):
        (root / f"planwise/Backlog/BB-0{number}-rows.md").write_text(f"---\nid: BB-0{number}\n---\n\n# Rows\n\nThe limit is 4000 rows.\n", encoding="utf-8")
    (root / DESIGN).write_text("# Rows\n\nStop at 4000 rows.\n", encoding="utf-8")
    record(bodies, MOVED)
    items = [{"id": "G1", "kind": "deferral", "statement": "Later.", "owed_to": "BB-13"}]
    files = planned([{"steps": [{"text": "Run.", "runs": [{"command": "head -n 4000 docs/rows.md"}]}]}], facts=[LIMIT], resolves=["BB-012"], items=items)
    found = run(files, root, "stale-copy", bodies_dir=bodies)
    assert {row["file"] for row in found} == {DESIGN, f"{FOLDER}/QZX-S01-01-Fields.json", "planwise/Backlog/BB-012-rows.md", "planwise/Backlog/BB-013-rows.md"}


@pytest.mark.parametrize("line", ["{", "7", "[]", '{"field": 7}', '{"field": "plan.facts[row_limit].value"}', '{"field": "plan.facts[row_limit].value", "old": {"a": 1}, "new": 5000}',
                                  '{"field": "plan.facts[lost].value", "old": 4000, "new": 5000}', '{"field": "plan.facts[row_limit]", "old": null, "new": {"id": "row_limit"}}'])
def test_a_broken_line_of_the_record_says_nothing(root, bodies, line):
    (bodies / "QZX-value-changes.jsonl").write_text(f"{line}\n", encoding="utf-8")
    assert run(note("Stop at 4000 rows.", facts=[LIMIT]), root, "stale-copy", bodies_dir=bodies) == []


@pytest.mark.parametrize(("text", "hits"), [
    ("The limit was formerly 4000 rows.", 0), ("Stop at the old 4000 rows.", 0), ("The importer no longer stops there, and it dropped `4000`.", 0), ("4000 became the limit of the page.", 0),
    ("The old reader stops at 4000 rows.", 1), ("It was formerly 4000, and the import stops at 4000 rows.", 1), ("The importer was renamed. It stops at 4000 rows.", 1)])
def test_a_value_that_the_sentence_calls_old_passes(root, bodies, text, hits):
    record(bodies, MOVED)
    assert len(run(note(text, facts=[LIMIT]), root, "stale-copy", bodies_dir=bodies)) == hits


@pytest.mark.parametrize(("text", "hits"), [("The gates were formerly lint, types and unit.", 0), ("Replace nothing: run lint, types and unit.", 1), ("The old runner starts lint, types and unit.", 1),
                                            ("Formerly, the importer keeps rows\nfor thirty days.", 0), ("The importer keeps rows\nfor thirty days.", 1)])
def test_a_list_and_a_statement_that_the_sentence_calls_old_pass(root, bodies, text, hits):
    items = [{"id": "G1", "kind": "decision", "statement": "The importer keeps rows for sixty days."}]
    record(bodies, {"field": "plan.facts[gates].value", "old": ["lint", "types", "unit"], "new": ["lint", "types", "unit", "docs"]},
           {"field": "plan.items[G1].statement", "old": "The importer keeps rows for thirty days.", "new": items[0]["statement"]})
    facts = [{"id": "gates", "kind": "set", "value": ["lint", "types", "unit", "docs"]}]
    assert len(run(note(text, facts=facts, items=items), root, "stale-copy", bodies_dir=bodies)) == hits


def test_an_old_value_that_another_fact_has_today_passes(root, bodies):
    record(bodies, MOVED)
    assert run(note("Stop at 4000 rows.", facts=[LIMIT, {"id": "page", "kind": "value", "value": 4000}]), root, "stale-copy", bodies_dir=bodies) == []


@pytest.mark.parametrize("lost", ["design", "record", "item"])
def test_a_source_that_cannot_be_read_leaves_the_check_undone(root, bodies, monkeypatch, lost):
    record(bodies, {"field": "facts[rows].value", "old": 1400, "new": 1500})
    (root / DESIGN).write_text("# Rows\n", encoding="utf-8")
    plan = {"facts": [{"id": "rows", "kind": "value", "value": 1500}]}
    if lost == "design":
        (root / DESIGN).write_bytes(b"\xff\xfe\x00")
    elif lost == "record":
        (bodies / "QZX-value-changes.jsonl").unlink()
        (bodies / "QZX-value-changes.jsonl").mkdir()
    else:
        import parse_backlog
        write(root, {"planwise/config.yaml": "project:\n  name: \"Ledger\"\n", "planwise/Backlog/item.md": ""})
        (root / "planwise/Backlog/item.md").write_bytes(b"\xff\xfe\x00")
        monkeypatch.setattr(parse_backlog, "find_item_file", lambda *_: str(root / "planwise/Backlog/item.md"))
        plan["resolves"] = ["BB-7"]
    ran, notes = {}, []
    pc.run_checks(note("Read the rows.", **plan), project_root=root, bodies_dir=bodies, at="build", ran=ran, notes=notes)
    assert "stale-copy" not in ran and any(line.startswith("stale-copy did not do its whole work") for line in notes), notes
