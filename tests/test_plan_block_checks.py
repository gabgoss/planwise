"""Tests for scripts/plan_block_checks.py: the checks `stale-block` and `required-element` over a built plan of version 2."""

import json
import re
import shutil
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import closeout_session as cs
import plan_block_checks as bc
import plan_checks as pc
import plan_fields_pairs as fp
import scaffold_plan as sp
import token_saver_writeback as tsw
from plan_fields_command import mask_figures
from test_plan_fields_command import (
    OTHER_ORCHESTRATION,
    OTHER_RECOVERY,
    RECOVERY,
    copied,
)
from test_plan_fields_levels import PROMISE, Levels, Printed, from_template
from test_plan_run_places import told_in
from test_render_handovers import hand_on
from test_render_rows import (
    INDEX,
    ORCHESTRATION,
    PARSE,
    REPORT,
    SPRINT_PLAN,
    make_meta,
)
from test_typed_build import CONFIG, COPIES, MASTER, SIGNOFF

LEDGER = f"{ORCHESTRATION.rpartition('/')[0]}"
COMMANDS = "build_commands:\n  lint: \"ruff check .\"\n  test: \"pytest -q\"\n"
EACH = ("QZX-S01-01-01", "QZX-S01-01-02", "QZX-S01-02-01")
IDS = ("stale-block", "required-element", "item-cover")
SAFE, FLAT = "No row of the ledger is lost.", "The ledger holds text alone."


class Checked(Levels):
    """The built sample with an exit criterion, a guardrail, a constraint, a delegated first session, and a lint and a test command."""

    def found(self, *ids, at="review", bodies=True, notes=None, **more):
        rows = pc.run_checks(self.out, project_root=self.root, bodies_dir=self.bodies if bodies else None, at=at, notes=notes, **more)
        return [row for row in rows if row["check"] in (ids or IDS)]

    def one(self, check, *parts, **more):
        rows = self.found(**more)
        assert [row["check"] for row in rows] == [check], rows
        assert rows[0]["severity"] == "ERROR"
        for part in parts:
            assert part in rows[0]["message"], rows[0]["message"]
        return rows[0]

    def cut(self, rel, start, end=None):
        """Remove the text from `start` up to `end`, or only `start`."""
        text = self.text(rel)
        assert text.count(start) >= 1, start
        at = text.index(start)
        to = text.index(end, at + 1) if end else at + len(start)
        (self.out / rel).write_bytes((text[:at] + text[to:]).encode("utf-8"))

    def line(self, rel, part):
        return next(line for line in self.text(rel).split("\n") if part in line)


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    folder = tmp_path_factory.mktemp("blocks")
    one = Checked(folder, Printed())
    one.config_path.write_text(CONFIG + COMMANDS, encoding="utf-8")
    one.config["build_commands"] = {"lint": "ruff check .", "test": "pytest -q"}
    one.spec["items"] += [{"id": "E1", "kind": "exit criterion", "statement": PROMISE, "tasks": ["QZX-S01-01-01"]},
                          {"id": "G1", "kind": "guardrail", "statement": SAFE, "tasks": [*EACH]},
                          {"id": "K1", "kind": "constraint", "statement": FLAT, "tasks": [*EACH]}]
    one.spec["sprints"][0]["sessions"][0].update(mode="DELEGATED", mode_reason="Two tasks of one size")
    one.task["criteria"][0]["covers"] = ["E1", "G1", "K1"]
    for task in (one.index, one.report):
        task["criteria"][0]["covers"] = ["G1", "K1"]
    one.answer_all()
    one.answer_planner()
    one.answer_all()
    one.fill()
    code, lines = one.run("build")
    assert code in (0, 1) and (one.out / SIGNOFF).is_file(), "\n".join(lines)
    return folder


@pytest.fixture
def plan(built, tmp_path, capsys):
    return copied(built, tmp_path, capsys, Checked)


# ---- a plan that nobody edited

@pytest.mark.parametrize("moment", bc.MOMENTS)
def test_a_built_plan_gives_no_finding_at_each_moment(plan, moment):
    for bodies in (True, False):
        assert plan.found(at=moment, bodies=bodies) == []


def test_a_built_meta_plan_gives_no_finding(tmp_path, capsys):
    plan = Checked(tmp_path, capsys)
    make_meta(plan)
    plan.out = plan.root / "planwise" / "Plans" / "OrchardLedger"
    plan.fill()
    _code, lines = plan.run("build")
    plan.out = next(path.parent for path in plan.out.rglob("*-Master-Plan.md"))
    assert next(plan.out.rglob("*-Fields.json"), None), "\n".join(lines)
    assert plan.found() == []
    rel = next(path.relative_to(plan.out).as_posix() for path in plan.out.rglob("*-ParseRows.md"))
    plan.edit(rel, ("**Agent:** Sonnet", "**Agent:** Opus"), crlf=True)
    assert plan.one("stale-block")["file"].endswith(rel)


def test_the_two_entries_do_not_run_at_the_moment_lint(plan):
    plan.cut(PARSE, "## Execution Steps", "<!-- from: steps -->")
    assert plan.found("stale-block", "required-element", at="lint") == []


def finished(plan, folder, recovery, status="COMPLETE"):
    plan.edit(recovery, ("**Session Status:** NOT_STARTED", f"**Session Status:** {status}"))
    assert (plan.out / folder).is_dir()


@pytest.mark.parametrize("moment", ["review", "dispatch", "close"])
def test_what_a_run_and_the_disk_move_gives_no_finding(plan, moment):
    finished(plan, LEDGER, RECOVERY)
    plan.edit(ORCHESTRATION, ("PLANNED", "COMPLETE"))
    plan.edit(MASTER, ("⏳ NOT STARTED", "✅ COMPLETE"))
    plan.edit(PARSE, ("**Review:** not reviewed", "**Review:** passed on 2030-02-02"))
    plan.edit(RECOVERY, ("## Key Findings", "Text of the run.\n\n## Key Findings"))
    (plan.root / "src/orchard").mkdir(parents=True, exist_ok=True)
    (plan.root / "src/orchard/parse.py").write_text("def parse_rows(text):\n    return text\n", encoding="utf-8")
    (plan.root / "docs/parse-notes.md").write_text("# Notes\n\n## Row Format\n\nThree cells.\n", encoding="utf-8")
    assert plan.found(at=moment) == []
    plan.edit(ORCHESTRATION, ("| `src/orchard/parse.py` |", "| `src/orchard/other.py` |") if "| `src/orchard/parse.py` |" in plan.text(ORCHESTRATION) else ("| `docs/orchard-guide.md` |", "| `docs/other.md` |"))
    assert plan.one("stale-block", at=moment)["field"] == "tasks"


def test_a_figure_that_the_write_back_moved_gives_no_finding(plan):
    before = plan.text(PARSE)
    with (plan.root / "docs/orchard-guide.md").open("a", encoding="utf-8") as file:
        file.write("More about the ledger.\n" * 400)
    for old in re.findall(r"~\d+\.\d+K total", before):
        plan.edit(PARSE, (old, "~99.9K total"))
    plan.edit(PARSE, ("**Estimated Tokens:** ~", "**Estimated Tokens:** ~9"))
    assert mask_figures(plan.text(PARSE)) == mask_figures(before)
    assert plan.found() == []


# ---- stale-block

def test_a_changed_expected_number_of_a_check_is_refused_and_names_its_field(plan):
    plan.edit(PARSE, ("→ expect == 1;", "→ expect == 2;"))
    row = plan.one("stale-block", "→ expect == 2;", "→ expect == 1;", "scaffold_plan.py fields --session S01-01")
    assert (row["field"], row["session"]) == ("task[0].criteria[1].checks[0].expect", "S01-01")
    assert row["file"].endswith(PARSE) and "expect == 2" in plan.text(PARSE).split("\n")[row["line"] - 1]
    assert plan.fields()[0] == 0 and plan.found() == []


@pytest.mark.parametrize(("rel", "old", "new", "field", "session"), [
    (PARSE, "**Agent:** Sonnet", "**Agent:** Opus", "task[0].agent", "S01-01"),
    (PARSE, "# Task: Sonnet-ParseRows", "# Task: Sonnet-ReadRows", "task[0].name", "S01-01"),
    (PARSE, "ruff check .", "ruff check src", "config.repos", "S01-01"),
    (PARSE, "The parser reads a row of three cells.", "The parser reads a row.", "task[0].criteria", "S01-01"),
    (INDEX, "**Depends On:** ", "**Depends On:** x, ", "task[1].depends_on", "S01-01"),
    (ORCHESTRATION, "Read the ledger\n", "Read each ledger\n", "objective", "S01-01"),
    (RECOVERY, "**Session Status:** NOT_STARTED", "**Session Status:** NOT STARTED", "Session Status", "S01-01"),
    (SPRINT_PLAN, "### Session 01: ReadPath", "### Session 01: ReadRows", "sprint[0].sessions[S01-01].name", ""),
    (MASTER, "The ledger stays flat.", "The ledger is flat.", "plan.items", ""),
    (SIGNOFF, PROMISE, "The ledger is fine.", "plan.items", "")])
def test_a_changed_generated_text_is_one_finding_with_its_field(plan, rel, old, new, field, session):
    plan.edit(rel, (old, new))
    row = plan.one("stale-block")
    assert (row["field"], row["session"]) == (field, session)
    assert row["file"].endswith(rel) and new.split("\n")[0] in plan.text(rel).split("\n")[row["line"] - 1]


@pytest.mark.parametrize(("rel", "old", "new", "field"), [
    (PARSE, "**Agent:** Sonnet\n", "**Agent:** Opus\n", "task[0].agent"), (PARSE, "**Agent:** Sonnet\n", "", "task[0].agent"),
    (PARSE, "# Task: Sonnet-ParseRows", "# Task: Sonnet-ReadRows", "task[0].name")])
def test_a_line_that_the_command_keeps_is_told_with_a_way_that_works(plan, rel, old, new, field):
    plan.edit(rel, (old, new))
    held = plan.text(rel)
    row = plan.one("stale-block", "`fields` keeps this place, because no recorded value of its field gives that", "a generated text differs from the fields", f"type its value into {field}", "write their text into the file")
    assert "which writes the text of the fields" not in row["message"]
    assert "somebody" not in row["message"]  # the script does not know who wrote the line
    assert plan.fields()[0] == 0
    assert mask_figures(plan.text(rel)) == mask_figures(held)
    if new:
        assert "`fields` keeps this place" in plan.one("stale-block", bodies=False)["message"]
        plan.edit(rel, (new, old))
        assert plan.found() == []


def test_a_text_that_the_command_replaces_is_told_with_the_command(plan):
    plan.edit(PARSE, ("The parser reads a row of three cells.", "The parser reads a row."))
    assert "keeps this place" not in plan.one("stale-block", "which writes the text of the fields")["message"]


def test_a_status_that_a_session_starts_with_is_its_own_until_the_run_begins(plan):
    status = plan.line(OTHER_ORCHESTRATION, "**Status:**")
    plan.edit(OTHER_ORCHESTRATION, (status, "**Status:** COMPLETE"))
    assert plan.one("stale-block")["field"] == "Status"
    finished(plan, REPORT.rpartition("/")[0], OTHER_RECOVERY, "IN_PROGRESS")
    assert plan.found() == []


def test_a_line_that_somebody_removed_or_added_inside_of_a_pair_is_told(plan):
    plan.cut(PARSE, "   - **Reads:** ", "   - **Defines:**")
    row = plan.one("stale-block", "The file lacks the line")
    assert row["field"] == "task[0].steps"
    assert plan.fields()[0] == 0
    plan.edit(PARSE, ("<!-- /from: steps -->", "3. Delete the ledger.\n<!-- /from: steps -->"))
    assert "Delete the ledger" in plan.one("stale-block", "the fields give no such line")["command"]


def test_two_places_are_two_findings_and_prose_and_crlf_are_none(plan):
    plan.edit(PARSE, ("**Agent:** Sonnet", "**Agent:** Opus"), ("→ expect == 1;", "→ expect == 2;"), ("Body for S01-01-01.", "Another prose of the author."), crlf=True)
    assert [row["field"] for row in plan.found()] == ["task[0].agent", "task[0].criteria[1].checks[0].expect"]


def test_an_edit_above_the_sessions_gives_no_finding_about_its_date_and_its_log(plan):
    plan.edit(SPRINT_PLAN, ("| QZX-S01-01 |", "| QZX-S01-09 |"))
    assert plan.one("stale-block")["field"] == "sprint[0].sessions"


def change_copy(plan, number, change):
    path = plan.out / COPIES[number]
    data = json.loads(path.read_text(encoding="utf-8"))
    change(data)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")


@pytest.mark.parametrize(("change", "field"), [
    (lambda data: data["plan"].update(ordering="Another order"), "plan.ordering"),
    (lambda data: data["plan"].pop("ordering"), "plan.ordering"),
    (lambda data: next(row for row in data["plan"]["items"] if row["id"] == "D1").update(statement="Another."), "plan.items[D1]"),
    (lambda data: data["sprint"].update(purpose="Another"), "S01.purpose")])
def test_two_copies_that_differ_in_one_key_are_one_finding_with_both_sessions(plan, change, field):
    change_copy(plan, 1, change)
    row = plan.one("stale-block", field, "S01-01, S01-02", "--session S01-01", "--session S01-02")
    assert (row["field"], row["session"]) == (field, "S01-02")
    assert plan.found(sessions=["S01-01"]) == [row]
    plan.edit(PARSE, ("**Agent:** Sonnet", "**Agent:** Opus"))  # nobody knows which copy is right, so no text is compared
    assert plan.found() == [row]


@pytest.mark.parametrize(("pair", "one", "other", "is_same"), [
    ("decisions", "| D1 | Flat. | `docs/notes.md`, lines 3 and 9 |", "| D1 | Flat. | `docs/notes.md`, line 12 |", True),
    ("items", "| G1 | Kept. | `docs/notes.md`, not found today |", "| G1 | Kept. | `docs/notes.md`, lines 3 and 9 |", True),
    ("items", "| G1 | Kept. | `docs/notes.md`, lines 3 and 9 |", "| G1 | Kept. | `docs/other.md`, lines 3 and 9 |", False),
    ("steps", "Read `docs/notes.md`, lines 3 and 9", "Read `docs/notes.md`, line 12", False),
    ("reads", "| 1 | `docs/a.md` | READ | the rows; written by Task 1 |", "| 1 | `docs/a.md` | READ | the rows |", True),
    ("reads", "| 1 | `docs/a.md` | READ | the rows; written by Task 1 |", "| 1 | `docs/a.md` | READ | the lines |", False)])
def test_a_line_is_compared_without_the_words_that_the_disk_gives_it(pair, one, other, is_same):
    assert (bc._settled(bc.Row(3, one, pair)) == bc._settled(bc.Row(7, other, pair))) is is_same


def test_a_call_without_the_bodies_folder_skips_the_pairs_that_print_a_body_text(plan):
    long = "Write each row of the ledger. " * 12
    plan.edit(SIGNOFF, ("<!-- from: objective -->\nBody for S01.", f"<!-- from: objective -->\n{long}"))
    notes = []
    assert plan.found(bodies=False, notes=notes) == []
    assert [line for line in notes if line.startswith("stale-block did not compare ") and "names no bodies folder" in line], notes
    notes = []
    assert plan.one("stale-block", notes=notes)["field"] == "sprint[0].purpose"
    assert not [line for line in notes if "bodies folder" in line]


def test_a_plan_of_version_1_gives_no_finding_and_one_count(tmp_path, capsys):
    from test_plan_build import make_spec
    files = {rel: text for rel, text in sp.render_all(make_spec(), sp.DEFAULT_TEMPLATES)[0].items() if not rel.startswith("Scaffold-")}
    files = {rel: text.replace("NOT_STARTED", "STARTED") for rel, text in files.items()}
    notes = []
    rows = pc.run_checks(files, project_root=tmp_path, at="dispatch", notes=notes)
    assert [row for row in rows if row["check"] in IDS] == []
    assert len([line for line in notes if "of version 1 left out" in line]) == 1


def test_a_session_of_version_2_beside_one_of_version_1_is_compared(tmp_path, capsys):
    from test_plan_build import make_spec
    plan = Checked(tmp_path, capsys)
    old = json.loads(json.dumps(make_spec()["sprints"][0]["sessions"][1]))
    plan.spec["sprints"][0]["sessions"].insert(0, {**old, "number": 1, "name": "OldWay", "spec_version": 1})
    text = json.dumps([plan.spec, plan.files]).replace("S01-02", "S01-03").replace("S01-01", "S01-02")
    plan.spec, plan.files = json.loads(text)
    for session in plan.spec["sprints"][0]["sessions"][1:]:
        session["number"] += 1
    plan.task, plan.index = plan.files["S01-02"]["tasks"]
    plan.store()
    plan.fill()
    _code, lines = plan.run("build")
    assert len(list(plan.out.rglob("*-Fields.json"))) == 2, "\n".join(lines)
    assert [row["message"] for row in plan.found()] == []
    rel = next(path.relative_to(plan.out).as_posix() for path in plan.out.rglob("*-ParseRows.md"))
    plan.edit(rel, ("**Agent:** Sonnet", "**Agent:** Opus"))
    assert plan.one("stale-block")["session"] == "S01-02"


def test_a_plan_in_memory_gives_the_findings_of_the_folder(plan):
    plan.edit(PARSE, ("→ expect == 1;", "→ expect == 2;"))
    plan.cut(INDEX, "## Required Context", "## Execution Steps")
    files = {path.relative_to(plan.out).as_posix(): path.read_text(encoding="utf-8") for path in plan.out.rglob("*") if path.is_file()}
    rows = [row for row in pc.run_checks(files, project_root=plan.root, bodies_dir=plan.bodies, at="build") if row["check"] in IDS]
    assert [(row["check"], row["field"], row["message"], row["line"]) for row in rows] == [(row["check"], row["field"], row["message"], row["line"]) for row in plan.found(at="build")]
    assert len(rows) == 2


# ---- required-element

@pytest.mark.parametrize(("rel", "start", "end", "said"), [
    (PARSE, "## Required Context", "## Execution Steps", "Required Context"),
    (PARSE, "## Required Context <!-- REQUIRED -->\n", None, "Required Context"),
    (PARSE, "## Notes for Agent", "**DELEGATED retry", "Notes for Agent"),
    (PARSE, "> [!constraint] A Brief That Prescribes", "\n---", "A Brief That Prescribes"),
    (ORCHESTRATION, "## Dispatch Layers", "## Success Criteria", "Dispatch Layers"),
    (ORCHESTRATION, "- [ ] **Verify outputs**", "- [ ] **Finalize", "Verify outputs"),
    (SPRINT_PLAN, "### Session 02: WriteReport", "## Change Log", "S01-02"),
    (SIGNOFF, "## Verdict", "## Round-Trip Evidence", "Verdict"),
    (RECOVERY, "## Files Modified", "## Session Commit Pin", "Files Modified"),
    (MASTER, "## Risk Mitigation", "## References", "Risk Mitigation")])
def test_a_missing_block_is_one_finding(plan, rel, start, end, said):
    plan.cut(rel, start, end)
    row = plan.one("required-element", said)
    assert row["file"].endswith(rel) and row["session"] == ("S01-01" if "Session-" in rel else "")


def test_a_deleted_pair_is_one_finding_and_one_lost_comment_too(plan):
    plan.cut(PARSE, "<!-- from: reads -->", "**Measured:**")
    row = plan.one("required-element", "the pair `reads`")
    assert row["field"] == "task[0].steps"


@pytest.mark.parametrize("line", ["<!-- from: checks -->\n", "<!-- /from: checks -->\n"])
def test_a_pair_with_one_comment_is_one_finding(plan, line):
    plan.cut(PARSE, line)
    plan.one("required-element", "the pair `checks`")


def test_another_file_is_still_compared_beside_a_missing_block(plan):
    plan.cut(PARSE, "## Required Context", "## Execution Steps")
    plan.edit(INDEX, ("**Agent:** Opus", "**Agent:** Sonnet"))
    assert sorted((row["check"], row["file"].rpartition("/")[2]) for row in plan.found()) == [
        ("required-element", PARSE.rpartition("/")[2]), ("stale-block", INDEX.rpartition("/")[2])]


def without_check(plan, name, *, command=True):
    """Remove a check from both blocks of the task file."""
    lines = plan.text(PARSE).split("\n")
    for k in reversed([k for k, line in enumerate(lines) if line.startswith(f"> # {name} · ")]):
        del lines[k - command:k + 1]
    (plan.out / PARSE).write_bytes("\n".join(lines).encode("utf-8"))


@pytest.mark.parametrize(("name", "said", "field"), [
    ("size 1", "lacks the size check `size 1`", "task[0].outputs"), ("lint 1", "lacks the lint command `lint 1`", "config.repos"),
    ("test 1", "lacks the test command `test 1`", "config.repos"), ("C2.1", "lacks the check `C2.1`", "task[0].criteria[1].checks[0]")])
def test_a_missing_check_of_a_task_is_one_finding(plan, name, said, field):
    without_check(plan, name)
    row = plan.one("required-element", said)
    assert row["field"] == field
    assert plan.fields()[0] == 0 and plan.found() == []


def test_a_check_that_lost_only_its_command_is_owed(plan):
    lines = plan.text(PARSE).split("\n")
    comments = [k for k, line in enumerate(lines) if line.startswith("> # size 1 · ")]
    assert comments
    for k in reversed(comments):
        del lines[k - 1]
    (plan.out / PARSE).write_bytes("\n".join(lines).encode("utf-8"))
    assert "> # size 1 · " in plan.text(PARSE)
    plan.one("required-element", "lacks the size check `size 1`")


def test_the_line_about_an_absent_lint_command_is_owed(plan):
    row = "> Lint gate: not applicable, because"
    assert row not in plan.text(PARSE)  # the config gives a command
    made = bc.Compared("S01-01", f"<!-- from: checks -->\n> A\n<!-- /from: checks -->\n{'x' * 3}", f"<!-- from: checks -->\n> A\n{row} x\n<!-- /from: checks -->\n{'x' * 3}", set())
    held = pc.Plan(plan.out, plan.root, plan.bodies, at="review")
    whole = bc.comparison(held)
    whole.files[PARSE] = made
    (one,), old, new = bc._elements(held, PARSE)
    assert "lacks the line about the lint command" in one.message and [line.text for line in old] == [line.text for line in new]
    held.disk.close()


def test_a_check_without_an_owner_is_one_finding(plan):
    text = plan.text(PARSE).replace("# size 1 · runner · ", "# size 1 · ")
    (plan.out / PARSE).write_bytes(text.encode("utf-8"))
    row = plan.one("required-element", "names no owner for the size check `size 1`")
    assert row["file"].endswith(PARSE)
    plan.edit(PARSE, ("# C2.1 · runner · ", "# C2.1 · orchestrator · "))
    assert sorted(row["check"] for row in plan.found()) == ["required-element", "stale-block"]  # another owner is another text


def test_a_step_that_recomputes_is_owed(plan):
    line = plan.line(ORCHESTRATION, "Recompute TASK_STATUS")
    plan.cut(ORCHESTRATION, f"{line}\n")
    plan.one("required-element", "lacks the step", "Recompute TASK_STATUS")


def test_the_step_of_a_typed_verdict_is_owed_in_its_pair(plan):
    held = pc.Plan(plan.out, plan.root, plan.bodies, at="review")
    whole = bc.comparison(held)
    front, end = "<!-- from: acceptance -->\n- [ ] Read it\n", "<!-- /from: acceptance -->"
    whole.fields["sprints"][0]["sessions"][0]["tasks"][1]["verdicts"] = [{"name": "Layout"}]
    whole.files[ORCHESTRATION] = bc.Compared("S01-01", front + end, f"{front}  - [ ] Recompute the verdict `Layout` from the evidence.\n    More of it.\n{end}", set())
    (one,), old, new = bc._elements(held, ORCHESTRATION)
    assert one.field == "task[1].verdicts[0].recompute" and [row.text for row in old] == [row.text for row in new]
    held.disk.close()


def test_a_session_folder_without_the_file_that_keeps_its_outputs(plan):
    keep = plan.out / LEDGER / "Outputs" / ".gitkeep"
    keep.unlink()
    assert plan.one("required-element", "Outputs/.gitkeep")["session"] == "S01-01"
    keep.parent.rmdir()
    plan.one("required-element", "Outputs")


def test_a_session_folder_that_no_sprint_plan_lists(plan):
    source, folder = plan.out / LEDGER, LEDGER.replace("-01-ReadPath", "-07-ByHand")
    shutil.copytree(source, plan.out / folder, ignore=shutil.ignore_patterns("*-Fields.json"))
    for path in (plan.out / folder).glob("*.md"):
        path.write_text("# By hand\n", encoding="utf-8")
        path.rename(path.with_name(path.name.replace("S01-01", "S01-07")))
    row = plan.one("required-element", "no Sprint Plan lists the session folder", folder)
    assert row["file"].endswith(folder)
    plan.edit(SPRINT_PLAN, ("| QZX-S01-02 |", "| QZX-S01-09 |"))
    assert [row["check"] for row in plan.found()] == ["stale-block", "required-element"]


def test_an_orchestration_and_a_task_file_that_no_plan_file_lists(plan):
    (plan.out / LEDGER / "QZX-S01-01-Other-Orchestration.md").write_text("# By hand\n", encoding="utf-8")
    plan.one("required-element", "no Sprint Plan lists the Orchestration QZX-S01-01-Other-Orchestration.md")
    (plan.out / LEDGER / "QZX-S01-01-Other-Orchestration.md").unlink()
    (plan.out / LEDGER / "QZX-S01-01-09-Sonnet-ByHand.md").write_text(plan.text(PARSE), encoding="utf-8")
    assert plan.one("required-element", "no plan file lists the task file QZX-S01-01-09-Sonnet-ByHand.md", at="dispatch")["field"] == "tasks"


def test_a_summary_is_read_at_the_close_only(plan):
    path = plan.out / LEDGER / "Outputs" / "QZX-S01-01-Summary.md"
    text = from_template("summary", ABBREV="QZX")
    path.write_text(text, encoding="utf-8")
    assert plan.found("required-element", at="close") == []
    heading = next(line for line in text.split("\n") if line.startswith("## ") and "REQUIRED when" in line)
    path.write_text(text.replace(heading, ""), encoding="utf-8")
    for moment in ("build", "review", "dispatch"):
        assert plan.found(at=moment) == []
    assert plan.one("required-element", heading.split(" <!--")[0], at="close")["session"] == "S01-01"


def test_an_absent_plan_file_is_one_finding(plan):
    (plan.out / PARSE).unlink()
    assert plan.one("required-element", "this file of the render is absent")["session"] == "S01-01"
    shutil.copy(plan.out / INDEX, plan.out / PARSE)
    (plan.out / SPRINT_PLAN).unlink()
    assert "required-element" in {row["check"] for row in plan.found()}


def test_a_heading_that_a_body_may_replace_is_told_only_with_the_bodies_folder(plan):
    plan.cut(ORCHESTRATION, "### Context Boundary", "<!-- from: boundary -->")
    assert [row["check"] for row in plan.found(bodies=False)] == ["required-element"]  # the scan names it from its condition


def test_copies_that_give_no_plan_are_an_error(plan):
    change_copy(plan, 0, lambda data: data["session"]["tasks"][0]["steps"][0].update(text=""))
    plan.one("stale-block", "the fields copies give no plan")
    for number in (0, 1):
        change_copy(plan, number, lambda data: data["plan"].pop("created"))
    notes = []
    assert plan.found(notes=notes) == [] and any("hold no created, so no build wrote them" in line for line in notes)  # a copy that somebody typed


def test_a_flag_of_a_closeout_stays_through_the_command_and_gives_no_finding(tmp_path, capsys):
    """`closeout_session.py` adds rows to a built plan, also beside a generated block, and nobody may lose them."""
    plan = Checked(tmp_path, capsys)
    hand_on(plan, counted="number: rows of the guide, the working tree, lines")
    plan.answer_all()
    plan.answer_planner()
    plan.answer_all()
    plan.fill()
    _code, lines = plan.run("build")
    assert (plan.out / OTHER_ORCHESTRATION).is_file(), "\n".join(lines)
    heading, columns, before, intro = cs._BLOCK_SHAPES["orchestration"]
    source, row = "QZX-S01-01", ["1", "QZX-S01-01-02", "QZX-S01-02-01", "The ledger is slow.", "Measure it first.", "pending"]
    text = plan.text(OTHER_ORCHESTRATION)
    assert "<!-- from: flags -->" in text and f"### From {source} " in text
    flagged, added = cs.upsert_flag_block(text, heading, columns, source, "2030-01-20", [row], before=before, intro=intro)
    assert added == 1
    plan.edit(OTHER_ORCHESTRATION, (text, flagged))
    assert plan.found() == []
    for level in ("S01-02", "S01", "PLAN"):
        code, out = plan.fields(level)
        assert code == 0, out
        assert cs._row_text(row) in plan.text(OTHER_ORCHESTRATION), level


# ---- the Recovery file of a session that has not started

@pytest.mark.parametrize(("old", "new", "field"), [
    ("| 1 | ParseRows | Sonnet |", "| 1 | OldRows | Sonnet |", "tasks"), ("| 2 | IndexRows | Opus | PENDING |", "| 2 | IndexRows | Haiku | COMPLETE |", "tasks"),
    ("- `QZX_S01_BASE` = (", "- `QZX_S07_BASE` = (", "plan.facts"), ("plan; pending)", "project; pending)", "plan.facts"), ("| the repository of this plan | - |", "| another repository | 1f56249 |", "tasks"), ("**Orchestration:** [", "**Orchestration:** x [", "name")])
def test_a_wrong_generated_text_of_a_recovery_file_is_found(plan, old, new, field):
    """Also beside a cell that a run filled."""
    plan.edit(RECOVERY, (old, new))
    row = plan.one("stale-block")
    assert row["file"].endswith(RECOVERY) and row["field"] == field
    plan.edit(RECOVERY, ("- | - | - |", "2030-02-01 | d-1 | 7K |"))
    assert plan.one("stale-block")["field"] == field


@pytest.mark.parametrize("change", [
    ("| PENDING | - | - | - |", "| COMPLETE | 2030-02-01 | d-1 | 7K |"), ("= (the repository of this plan; pending)", "= 1f56249 (the repository of this plan)"),
    ("| the repository of this plan | - | not pushed | - |", "| the repository of this plan | 1f56249 | pushed | 2030-02-01 |"), ("None yet", "The guide is old")])
def test_what_a_run_fills_before_its_status_moves_is_no_finding(plan, change):
    plan.edit(RECOVERY, change)
    if "COMPLETE" in change[1]:  # the task left its outputs
        (plan.root / "src/orchard").mkdir(parents=True, exist_ok=True)
        (plan.root / "src/orchard/parse.py").write_text("def parse_rows(text):\n    return text\n", encoding="utf-8")
        (plan.root / "docs/parse-notes.md").write_text("# Notes\n\n## Row Format\n\nThree cells.\n", encoding="utf-8")
    for moment in bc.MOMENTS:
        assert plan.found(at=moment) == []


SLOTS = "<!-- from: base -->\n- `B` = (the first repository; pending)\n- `B` = (the second repository; pending)\n- `B` = (the third; pending)\n<!-- /from: base -->"


@pytest.mark.parametrize("lines", [
    ("1f56249 (the first repository)", "2a67350 (the second repository)", "3b78461 (the third)"), ("1f56249", "2a67350", "3b78461"), (None, "2a67350 (the second repository)", None),
    ("1f56249 (the first repository)", "2a67350", None), (None, None, "3b78461 (the third)")])
def test_each_filled_slot_belongs_to_its_own_place(lines):
    """Two slots of one session can begin alike, and each filled line counts once."""
    old = SLOTS.split("\n")
    for k, value in enumerate(lines, 1):
        old[k] = f"- `B` = {value}" if value else old[k]
    assert fp.with_run_cells(SLOTS, "\n".join(old)) == "\n".join(old)


def test_a_slot_that_was_filled_twice_or_that_nobody_knows_is_a_difference():
    old = SLOTS.replace("(the first repository; pending)", "1f56249 (the first repository)")
    twice = old.replace("- `B` = (the second repository; pending)", "- `B` = 1f56249 (the first repository)")
    assert fp.with_run_cells(SLOTS, twice) == old
    rows = "<!-- from: commit_pin -->\n| Repository | Session commit |\n|---|---|\n| a | {} |\n| a | {} |\n<!-- /from: commit_pin -->"
    assert fp.with_run_cells(rows.format("-", "-"), rows.format("1f5", "2a6")) == rows.format("1f5", "2a6")


def test_a_gate_that_was_asked_twice_has_two_rows():
    head = "<!-- from: gates -->\n| Gate | Status | Answer |\n|---|---|---|\n"
    new = f"{head}| G1 | OPEN | {{run:gate_answer_summary}} |\n| G2 | OPEN | {{run:gate_answer_summary}} |\n<!-- /from: gates -->"
    old = f"{head}| G1 | REJECTED | no |\n| G1 | RATIFIED | yes |\n| G3 | OPEN | yes |\n<!-- /from: gates -->"
    wanted = f"{head}| G1 | REJECTED | no |\n| G1 | RATIFIED | yes |\n| G2 | OPEN | {{run:gate_answer_summary}} |\n<!-- /from: gates -->"
    for text in (old, old.replace("\n", "\r\n")):
        assert fp.with_run_cells(new, text) == wanted
    assert fp.with_run_cells(new, new) == new


def test_each_normal_step_of_a_run_is_silent(plan):
    """A plan that nobody touched: after each step the command says nothing about an edit, refuses nothing, and no generated text is stale."""
    def status(rel, old, new):
        return lambda: plan.edit(rel, (old, new))
    waits = "\u23f3 NOT STARTED"
    guide = plan.root / "docs/orchard-guide.md"

    def field(k):
        def change():
            sprint = plan.spec["sprints"][0]
            sprint["purpose"], sprint["sessions"][0]["objective"] = f"Build core {k}", f"Read the ledger for the {k}. time"
        return change

    def write_back():
        guide.write_text(guide.read_text(encoding="utf-8") + "More about the ledger.\n" * 900, encoding="utf-8", newline="\n")
        assert tsw.write_estimates([plan.out / rel for rel in (PARSE, INDEX, REPORT)], plan.out, plan.root)["errors"] == []
    steps = [
        field(1), write_back, field(2), status(RECOVERY, "**Session Status:** NOT_STARTED", "**Session Status:** IN_PROGRESS"), status(ORCHESTRATION, "**Status:** PLANNED", "**Status:** IN_PROGRESS"),
        status(RECOVERY, "| PENDING | - |", "| COMPLETE | 2030-02-01 |"), status(PARSE, "- [ ] C1", "- [x] C1"), status(PARSE, "- [ ] C2", "- [x] C2"),
        status(ORCHESTRATION, "- [ ] **Accept QZX-S01-01-01", "- [x] **Accept QZX-S01-01-01"), field(3), status(RECOVERY, "(the repository of this plan; pending)", "1f56249"),
        status(MASTER, f"| Session-01-ReadPath | {waits} | - | - |", "| Session-01-ReadPath | \u2705 COMPLETE | `Outputs/s.md` | 2030-02-01 |"), status(MASTER, f"| 2 | {waits} |", "| 1 / 2 | \U0001f504 IN PROGRESS |"),
        field(4), status(SIGNOFF, " | not run |\n", " | PASS |\n"), write_back, field(5)]
    for k, step in enumerate(steps):
        step()
        out = plan.again(*(("S01-01", "S01-02", "S01", "PLAN") if step.__name__ != "<lambda>" else ("S01-01", "S01") if k % 2 else ("PLAN", "S01-01")))
        told = [line for line in told_in(out) if "keeps its old hash" not in line]  # a run edited the file, and the manifest says that
        assert told == [], (k, told)
        assert plan.found("stale-block") == [], k
