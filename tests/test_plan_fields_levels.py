"""Tests for `scaffold_plan.py fields` over a sprint and over the plan, for `--bodies-dir` of `lint-spec` and `render`, and for the way of the scaffold path."""

import contextlib
import hashlib
import io
import json
import re
import shutil
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import plan_questions
import scaffold_plan as sp
import scaffold_render as sr
from plan_fields_command import mask_figures
from render_links import _without_figures
from test_plan_build import make_spec
from test_plan_fields_command import (
    NEW_STEP,
    OBJECTIVE,
    RECOVERY,
    Fields,
    between,
    copied,
)
from test_render_rows import ORCHESTRATION, PARSE, SPRINT_PLAN, make_meta
from test_typed_build import ANSWERS, COPIES, MASTER, RECORD, SIGNOFF

SPRINT = SPRINT_PLAN.rpartition("/")[0]
INPUT = f"{SPRINT}/QZX-S01-Execution-Input.md"
REPORT_RECOVERY = f"{SPRINT}/Session-02-WriteReport/QZX-S01-02-Recovery.md"
PLANNER = {"absent-fields": "none holds", "described-where": "none", "left-open": "none", "unknown-command": "nothing"}
PROMISE = "The ledger is readable."


class Levels(Fields):
    """The built sample with an exit criterion, whose planner answered each question too."""

    def store(self):
        if self.renews and self.spec.get("answers"):
            held = [{key: value for key, value in self.spec.items() if key != "answers"},
                    {name: data for name, data in self.files.items() if isinstance(data, dict)}]
            texts = re.sub(r'"reason": "The sample is small, as text \w+ shows"', "", json.dumps(held, sort_keys=True))
            for answer in self.spec["answers"]:
                answer["reason"] = f"The owner said so about text {hashlib.sha256(texts.encode()).hexdigest()[:12]}"
        super().store()

    def answer_planner(self):
        for _round in range(4):
            spec, errors = self.derived()
            assert errors == []
            with sp._work_folder(self.root):
                asks = [ask for moment in plan_questions.MOMENTS for ask in plan_questions.owed(spec, moment, config=self.config) if ".task[" not in ask.about or ask.who == "planner"]
            if not asks:
                return
            self.spec.setdefault("answers", []).extend(
                {"ask": ask.id, "about": ask.about, "reason": "The owner said so",
                 "answer": PLANNER.get(ask.id, "one thing because the owner of the ledger reads it and `docs/orchard-guide.md` names it")} for ask in asks)
        raise AssertionError(asks)

    def again(self, *levels):
        """Run the command for each level and require exit 0. The result holds the printed lines."""
        out = ""
        for level in levels:
            code, text = self.fields(level)
            assert code == 0, text
            out += text
        return out


def prepared(folder, capsys):
    one = Levels(folder, capsys)
    one.spec["items"].append({"id": "E1", "kind": "exit criterion", "statement": PROMISE, "tasks": ["QZX-S01-01-01"]})
    one.task["criteria"][0]["covers"] = ["E1"]
    one.answer_all()
    one.answer_planner()
    one.answer_all()
    return one


class Printed:
    """What `capsys` does, for a fixture of the module."""

    def __init__(self):
        self.text = io.StringIO()

    def readouterr(self):
        held = self.text.getvalue()
        self.text.truncate(0)
        self.text.seek(0)
        return type("Text", (), {"out": held})


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    folder = tmp_path_factory.mktemp("levels")
    one = prepared(folder, Printed())
    one.fill()
    assert one.run("build")[0] in (0, 1)
    assert (one.out / SIGNOFF).is_file()
    with contextlib.redirect_stdout(one.capsys.text):  # the build measures the finished files, and this command prints the sizes of the render
        one.again("S01-01", "S01-02", "S01", "PLAN", "S01")
    return folder


@pytest.fixture
def plan(built, tmp_path, capsys):
    return copied(built, tmp_path, capsys, Levels)


def with_bodies(plan):
    """A bodies file where the questions look for it. Without one they read the plan files as prose."""
    folder = plan.out.parent / "Plan-Build" / "OrchardLedger"
    folder.mkdir(parents=True)
    (folder / "QZX-bodies-plan.md").write_text("<!-- doc: MASTER -->\n", encoding="utf-8")


def changed(plan, before):
    after = plan.tree()
    return {rel.partition("OrchardLedger/")[2] for rel in after.keys() | before if after.get(rel) != before.get(rel) and "/OrchardLedger/" in rel}


# ---------------------------------------------------------------- what each level writes

def test_a_built_plan_is_its_own_new_text(plan):
    before = plan.tree()
    out = plan.again("S01-01", "S01-02", "S01", "PLAN")
    assert out.count("changed=0") == 4, out
    assert changed(plan, before) == set()


@pytest.mark.parametrize(("level", "files"), [("S01", {SPRINT_PLAN}), ("PLAN", {MASTER})])
def test_a_level_writes_its_own_files_and_no_fields_copy(plan, level, files):
    plan.spec["sprints"][0]["purpose"] = "Build the core of the ledger"
    plan.spec["sprints"][0]["sessions"][0]["objective"] = OBJECTIVE
    before, texts = plan.tree(), {path.relative_to(plan.out).as_posix(): path.read_text(encoding="utf-8") for path in plan.out.rglob("*.md")}
    plan.again(level)
    assert {rel for rel in changed(plan, before) if mask_figures(plan.text(rel)) != mask_figures(texts[rel])} == files  # other files show the new sizes of these
    assert not (plan.bodies / RECORD).exists()  # the run of the session records its values
    assert plan.hashes_hold() == []
    middle = plan.tree()
    assert "changed=0" in plan.again(level)
    assert changed(plan, middle) == set()


def test_a_value_reaches_the_sprint_plan_the_signoff_and_the_master_plan(plan):
    plan.edit(MASTER, ("## Vision <!-- REQUIRED -->\n\n", "## Vision <!-- REQUIRED -->\n\nA person wrote this.\n\n"))
    plan.edit(SPRINT_PLAN, ("## Prerequisites <!-- REQUIRED -->\n\n", "## Prerequisites <!-- REQUIRED -->\n\nA person wrote that.\n\n"))
    new = "The ledger is easy to read."
    with_bodies(plan)
    plan.spec["items"][2]["statement"] = new
    assert PROMISE in plan.text(SIGNOFF)
    plan.again("S01", "PLAN")
    for rel in (SPRINT_PLAN, SIGNOFF, MASTER):
        assert new in between(plan.text(rel), "criteria")
        assert PROMISE not in plan.text(rel)
    assert "\n\nA person wrote this.\n\nBody for MASTER." in plan.text(MASTER)
    assert "\n\nA person wrote that.\n\n<!-- from: prerequisites -->" in plan.text(SPRINT_PLAN)


@pytest.mark.parametrize("rel", [MASTER, SPRINT_PLAN, SIGNOFF, ORCHESTRATION, RECOVERY, PARSE])
def test_each_pair_of_each_kind_comes_back(plan, rel):
    level = "PLAN" if rel == MASTER else "S01" if rel.count("/") == 1 else "S01-01"
    plan.again(level)
    before = plan.text(rel)
    lines, names = before.split("\n"), re.findall(r"^<!-- from: (\S+) -->$", before, re.MULTILINE)
    seen = 0
    for k, line in enumerate(lines):
        if re.fullmatch(r"<!-- from: (?!change_log)\S+ -->", line) and not lines[k + 1].startswith("<!-- /from: "):
            at = next(j for j in range(k + 1, len(lines)) if re.search(r"[a-z]{3}", lines[j]) or lines[j].startswith("<!-- /from: "))
            word = "| Zebra " if lines[at].startswith("|") else "Zebra "
            lines[at] = word + lines[at]
            seen += 1
    assert seen >= 4
    assert seen > len(names) / 2
    (plan.out / rel).write_bytes("\n".join(lines).encode("utf-8"))
    if rel == RECOVERY:  # a run writes into this file, so what no build wrote stays
        assert plan.again(level).count("stays as it is: ") == seen
        assert plan.text(rel) == "\n".join(lines)
        held = json.loads(plan.manifest.read_text(encoding="utf-8"))
        held["files"][rel] = hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()  # an older build wrote it
        plan.manifest.write_text(json.dumps(held), encoding="utf-8")
    plan.again(level)
    logs = [re.sub(r"(<!-- from: change_log -->\n).*?(?=<!-- /from: change_log)", r"\1", text, flags=re.DOTALL) for text in (plan.text(rel), before)]
    if rel == SPRINT_PLAN:  # the new row of the log moves the size of the file, which the file shows
        logs = [_without_figures(text.split("\n")) for text in logs]
    assert logs[0] == logs[1]


def test_the_kinds_of_the_test_above_are_all_kinds_of_the_renderer():
    assert set(sr.KIND_HANDLERS) == {"master", "sprint", "signoff", "orchestration", "recovery", "task"}


def test_equal_pairs_of_two_sessions_are_no_doubled_pair_and_a_third_one_is(plan):
    text = plan.text(SPRINT_PLAN)
    assert text.count("<!-- from: tasks -->") == 2
    plan.spec["sprints"][0]["sessions"][1]["objective"] = "Report each row"
    plan.again("S01")
    first, second = plan.text(SPRINT_PLAN).split("### Session 02: ")
    assert "**Objective:** Report each row" in second
    assert "Report each row" not in first.partition("## Session Details")[2]
    plan.edit(SPRINT_PLAN, ("### Session 02: ", "<!-- from: tasks -->\nx\n<!-- /from: tasks -->\n\n### Session 02: "))
    plan.refused(f"LINT: {SPRINT_PLAN}: the pair `tasks` below the heading 'S01-01' is doubled", session="S01")


def test_crlf_stays_at_each_level(plan):
    for rel in (MASTER, SPRINT_PLAN, SIGNOFF):
        plan.edit(rel, crlf=True)
    plan.again("S01", "PLAN")  # the longer files have other sizes
    before = plan.tree()
    assert plan.again("S01", "PLAN").count("changed=0") == 2
    assert changed(plan, before) == set()
    with_bodies(plan)
    plan.spec["items"][2]["statement"] = "The ledger is easy to read."
    plan.again("S01", "PLAN")
    for rel in (MASTER, SPRINT_PLAN, SIGNOFF):
        data = (plan.out / rel).read_bytes()
        assert b"The ledger is easy to read." in data
        assert data.count(b"\n") == data.count(b"\r\n") > 50


def test_a_meta_plan_gets_its_sprint_and_its_plan(tmp_path, capsys):
    plan = prepared(tmp_path, capsys)
    make_meta(plan)
    plan.task, plan.index = plan.files["S01-01"]["tasks"]
    plan.answer_all()
    plan.answer_planner()
    plan.fill()
    plan.run("build")
    plan.spec["sprints"][0]["sessions"][0]["objective"] = OBJECTIVE
    plan.again("S01", "PLAN")
    assert OBJECTIVE in plan.text("Meta-QZX/Sprint-01-LedgerCore/QZX-META-S01-Sprint-Plan.md")
    assert "[QZX-META-Master-Plan.md](../QZX-META-Master-Plan.md)" in plan.text("Meta-QZX/Sprint-01-LedgerCore/QZX-META-S01-Sprint-Plan.md")
    assert plan.again("S01", "PLAN").count("changed=0") == 2


# ---------------------------------------------------------------- the change log and the dates

def test_the_log_gets_one_row_for_one_change_and_none_without(plan, monkeypatch):
    monkeypatch.setattr(sr, "_today", lambda: "2031-02-03")
    before = plan.tree()
    plan.again("S01", "PLAN")
    assert changed(plan, before) == set()
    plan.edit(SPRINT_PLAN, ("| Sprint plan created | Claude |\n", "| Sprint plan created | Claude |\n| 2030-05-05 | A row of a person | Ada |\n"))
    plan.spec["sprints"][0]["sessions"][0]["objective"] = OBJECTIVE
    plan.again("S01")
    rows = [line for line in between(plan.text(SPRINT_PLAN), "change_log").split("\n") if line.startswith("| 20")]
    assert len(rows) == 3
    assert rows[1] == "| 2030-05-05 | A row of a person | Ada |"
    assert rows[2].startswith("| 2031-02-03 | ")
    assert "S01-01: `objective` changed" in rows[2]
    monkeypatch.setattr(sr, "_today", lambda: "2031-02-04")
    assert "changed=0" in plan.again("S01")
    assert "2031" not in plan.text(MASTER)
    plan.spec["sprints"][0]["purpose"] = "Build the core of the ledger"
    plan.again("PLAN")
    text = plan.text(MASTER)
    assert re.fullmatch(r"\*Last Updated: 2031-02-04 \(.+\)\*\n", between(text, "change_log"))
    assert "\nrecomputed: 2031-02-04.\n" in text
    monkeypatch.setattr(sr, "_today", lambda: "2031-02-05")
    assert "changed=0" in plan.again("PLAN")
    plan.edit(MASTER, ("*Last Updated: ", "Last Updated: "))
    plan.again("PLAN")
    assert re.fullmatch(r"\*Last Updated: 2031-02-05\b.*\*\n", between(plan.text(MASTER), "change_log"))


# ---------------------------------------------------------------- what a run and the close wrote

def started(plan):
    """The plan while its first session runs and the second one waits."""
    plan.edit(RECOVERY, ("**Session Status:** NOT_STARTED", "**Session Status:** IN_PROGRESS"))
    plan.edit(MASTER, ("**Status:** ", "**Status:** IN_PROGRESS, was "), ("| 2 | ⏳ NOT STARTED |", "| 1 / 2 | 🔄 IN PROGRESS |"),
              ("| Session-01-ReadPath | ⏳ NOT STARTED | - | - |", "| Session-01-ReadPath | 🔄 IN PROGRESS | `Outputs/s.md` | 2030-02-01 |"),
              ("| Session-02-WriteReport | ⏳ NOT STARTED |", "| Session-02-WriteReport | ⛔ BLOCKED |"), ("- [ ] All sprints complete", "- [x] All sprints complete"),
              ("**Review:** not reviewed", "**Review:** clean, 2030-01-16"))
    plan.edit(SPRINT_PLAN, ("**Status:** PLANNED", "**Status:** IN_PROGRESS"), ("**Review:** not reviewed", "**Review:** clean, 2030-01-16"))


def test_a_started_plan_keeps_its_statuses_and_takes_each_new_value(plan):
    started(plan)
    plan.spec["sprints"][0]["purpose"] = "Build the core of the ledger"
    plan.again("PLAN", "S01")
    text = plan.text(MASTER)
    assert "| Build the core of the ledger | 1 / 2 | 🔄 IN PROGRESS |" in between(text, "sprints")
    tracking = between(text, "tracking")
    assert "| Session-01-ReadPath | 🔄 IN PROGRESS | `Outputs/s.md` | 2030-02-01 |" in tracking
    assert "| Session-02-WriteReport | ⛔ BLOCKED | - | - |" in tracking  # nobody started it, and somebody blocked it
    assert "\n**Status:** IN_PROGRESS, was " in text
    assert "\n**Review:** clean, 2030-01-16\n" in text
    assert "- [x] All sprints complete" in text
    assert "\n**Status:** IN_PROGRESS\n" in plan.text(SPRINT_PLAN)
    assert "\n**Review:** clean, 2030-01-16\n" in plan.text(SPRINT_PLAN)


def test_a_done_count_takes_a_new_total(plan):
    plan.edit(MASTER, ("| 2 | ⏳ NOT STARTED |", "| 1 / 7 | ⏳ NOT STARTED |"))
    plan.again("PLAN")
    assert "| 1 / 2 | ⏳ NOT STARTED |" in plan.text(MASTER)


def test_a_status_column_of_the_sessions_follows_the_id(plan, monkeypatch):
    """The template has no such column today."""
    import plan_fields_command as fc
    plan.edit(RECOVERY, ("**Session Status:** NOT_STARTED", "**Session Status:** COMPLETE"))
    has_started = fc.status_rule([RECOVERY, REPORT_RECOVERY], plan.out)
    assert has_started({"ID": "QZX-S01-01", "Status": "x"}) is True
    assert has_started({"ID": "QZX-S01-02", "Status": "x"}) is False
    assert has_started({}) is True
    assert has_started({"Dependency": "a", "Status": "✅ COMPLETE"}) is True
    assert has_started({"Dependency": "a", "Status": "⏳ Pending"}) is False
    (plan.out / REPORT_RECOVERY).unlink()
    assert fc.status_rule([RECOVERY, REPORT_RECOVERY], plan.out)({"ID": "QZX-S01-02", "Status": "x"}) is True


def test_a_filled_signoff_keeps_the_words_of_the_close(plan):
    notes = plan.text(SIGNOFF).partition("## Sign-off Notes <!-- REQUIRED when: spec version is 2 -->\n\n")[2]
    plan.edit(SIGNOFF, ("{YYYY-MM-DD}", "2030-02-02"), ("{agent or user name}", "Ada"), ("**Status:** NOT STARTED", "**Status:** COMPLETE"),
              ("**Review:** not reviewed", "**Review:** clean"), ("**Verdict:** {PASS \\| PARTIAL \\| FAIL}", "**Verdict:** PASS"),
              ("| not run | {1-line note} |", "| PASS | Two rows more |"), (" | not run |\n", " | 3 of 3 pass |\n"), ("{measured}", "7"), (notes, "All is well.\n"))
    before = plan.text(SIGNOFF)
    row = next(line for line in before.split("\n") if "3 of 3 pass" in line)
    assert "changed=0" in plan.again("S01")
    assert plan.text(SIGNOFF) == before
    new = "The ledger is easy to read."
    plan.spec["items"][2]["statement"] = new
    plan.again("S01")
    assert plan.text(SIGNOFF) == before.replace(PROMISE, new)
    assert row.replace(PROMISE, new) in plan.text(SIGNOFF)


def test_a_result_follows_its_check_and_not_the_number_of_its_row(plan):
    plan.edit(SIGNOFF, (" | not run |\n", " | 3 of 3 pass |\n"))
    [old] = [line for line in between(plan.text(SIGNOFF), "anchors").split("\n") if "3 of 3 pass" in line]
    plan.spec["items"].insert(2, {"id": "E0", "kind": "exit criterion", "statement": "The notes are short.", "tasks": ["QZX-S01-01-01"]})
    plan.task["criteria"][1]["covers"] = ["E0"]
    plan.again("S01")
    rows = [line for line in between(plan.text(SIGNOFF), "anchors").split("\n") if line.startswith("| ") and "Criterion" not in line]
    assert len(rows) == 2
    assert "E0" in rows[0]
    assert rows[0].endswith(" | not run |")
    assert rows[1].partition(" | ")[2] == old.partition(" | ")[2]


@pytest.mark.parametrize("lines", [1, 2])
def test_a_result_of_a_changed_command_goes_with_a_note(plan, lines):
    """A command of one line stands in the row, and one of several lines in the fence below the table."""
    check = plan.task["criteria"][0]["checks"][0]
    check["command"] = "\n".join([check["command"]] * lines)
    plan.again("S01-01", "S01")
    plan.edit(SIGNOFF, (" | not run |\n", " | 3 of 3 pass |\n"))
    before = plan.text(SIGNOFF)
    assert "changed=0" in plan.again("S01") and plan.text(SIGNOFF) == before
    plan.edit(SIGNOFF, ("{measured}", "7"))
    check["command"] += " -q"
    out = plan.again("S01")
    table = between(plan.text(SIGNOFF), "anchors")
    assert "3 of 3 pass" not in table and "| 7 |" not in table
    assert "{measured} |" in table and " | not run |\n" in table and " -q" in table
    assert "7, 3 of 3 pass' of QZX-S01-01-01 C1, check C1.1 is gone, because the text of its check changed" in out
    assert "check changed" not in plan.again("S01")


def test_an_absent_signoff_is_skipped_and_none_is_made(plan):
    (plan.out / SIGNOFF).unlink()
    plan.spec["sprints"][0]["sessions"][0]["objective"] = OBJECTIVE
    plan.again("S01")
    assert not (plan.out / SIGNOFF).exists()


# ---------------------------------------------------------------- what each level refuses

@pytest.mark.parametrize("level", ["S01", "PLAN"])
def test_a_plan_of_version_1_is_refused_at_each_level(plan, tmp_path, capsys, level):
    plan.spec["spec_version"] = 1
    for session in plan.spec["sprints"][0]["sessions"]:
        session["spec_version"] = 2
    plan.refused("is of version 1", session=level)
    spec, out = tmp_path / "old.json", tmp_path / "Old"
    spec.write_text(json.dumps(make_spec()), encoding="utf-8")
    out.mkdir()
    assert sp.main(["fields", "--spec", str(spec), "--bodies-dir", str(tmp_path), "--session", level, "--out", str(out)]) == 2
    assert "is of version 1" in capsys.readouterr().out
    assert list(out.iterdir()) == []


def test_a_sprint_that_the_spec_lacks_is_refused(plan):
    plan.refused("S07 is not in the spec", session="S07")


@pytest.mark.parametrize(("level", "rel"), [("PLAN", MASTER), ("S01", SPRINT_PLAN)])
def test_an_absent_file_and_an_absent_heading_are_refused(plan, level, rel):
    text = plan.text(rel)
    plan.edit(rel, ("## Success Criteria <!-- REQUIRED -->\n", ""))
    plan.refused(f"LINT: {rel}: the heading 'Success Criteria' of the render is absent", session=level)
    (plan.out / rel).write_bytes(text.replace("<!-- /from: criteria -->\n", "").encode("utf-8"))
    plan.refused(f"LINT: {rel}: the pair `criteria`", session=level)
    (plan.out / rel).write_bytes(b"\xff" + text.encode("utf-8"))
    plan.refused(f"LINT: {rel}: this file is not UTF-8", session=level)
    (plan.out / rel).unlink()
    plan.refused(f"LINT: {rel}: this file of the render is absent", session=level)


def test_an_absent_sprint_folder_is_refused(plan):
    shutil.rmtree(plan.out / SPRINT)
    plan.refused(f"LINT: {SPRINT}: this folder of the render is absent", session="S01")


def test_a_broken_signoff_stops_the_sprint_plan_too(plan):
    plan.edit(SIGNOFF, ("## Verdict", "## Result"))
    plan.spec["sprints"][0]["sessions"][0]["objective"] = OBJECTIVE
    plan.refused(f"LINT: {SIGNOFF}: the heading 'Verdict' of the render is absent", session="S01")


def test_only_the_plan_refuses_a_missing_fields_file(plan):
    plan.store()
    (plan.bodies / "QZX-fields-S01-02.json").unlink()
    del plan.files["S01-02"]
    plan.refused("FIELDS-MISSING: S01-02 QZX-fields-S01-02.json: ", code=1, session="PLAN")
    plan.spec["sprints"][0]["sessions"][0]["objective"] = OBJECTIVE
    before = plan.text(SPRINT_PLAN).partition("### Session 02: ")[2].partition("## Change Log")[0]
    out = plan.again("S01")
    assert "NOTE: QZX-fields-S01-02.json does not exist yet" in out
    assert OBJECTIVE in plan.text(SPRINT_PLAN)
    assert before.count("ReportRows") == 1


@pytest.mark.parametrize("level", ["S01", "PLAN"])
def test_a_missing_field_of_any_session_exits_1(plan, level):
    del plan.report["criteria"], plan.report["answers"]
    plan.refused("FIELDS-MISSING: S01-02 task[0].criteria: ", code=1, session=level)


def test_only_the_plan_waits_for_the_answers_of_the_planner(plan):
    del plan.spec["answers"]
    out = plan.refused("ASK: PLAN ", "open question(s)", code=1, session="PLAN")
    assert "FIELDS-MISSING" not in out
    assert "ASK: " not in plan.again("S01")


def test_only_the_plan_refuses_a_design_part_that_nobody_names(plan):
    (plan.root / "docs" / "design.md").write_text("# Design\n\n## Design Parts\n\n### Purge job\n\n**Kind:** code\n\nIt deletes rows.\n", encoding="utf-8")
    plan.spec["design"] = ["docs/design.md"]
    said = "docs/design.md#Purge job: no item names this part"
    plan.refused("LINT: plan.design: ", said, session="PLAN")
    for level in ("S01", "S01-01"):
        assert said.lower() not in plan.fields(level)[1].lower()


def test_the_answers_of_the_planner_are_stored_with_the_plan_alone(plan):
    held = (plan.bodies / ANSWERS).read_bytes()
    plan.spec["answers"][0]["answer"] += " again"
    plan.again("S01", "S01-01")
    assert (plan.bodies / ANSWERS).read_bytes().count(b" again") == 0
    plan.again("PLAN")
    assert (plan.bodies / ANSWERS).read_bytes().count(b" again") == 1
    assert len((plan.bodies / ANSWERS).read_bytes().splitlines()) == len(held.splitlines())


# ---------------------------------------------------------------- the files that nobody renders

def from_template(kind, **slots):
    """A file as an author fills it from its template: each block, the pairs with rows of the author."""
    import scaffold_deviations as sd
    text = sd._owed_body(Path(sp.DEFAULT_TEMPLATES), kind)
    for name, value in slots.items():
        text = text.replace(f"{{{name}}}", value)
    return text


def put(plan, rel, text):
    (plan.out / rel).write_bytes(text.encode("utf-8"))


def test_an_execution_input_that_exists_is_compared_and_not_written(plan):
    text = from_template("ei", XX="01", ABBREV="QZX", Topic="Rows").replace("| 1 | Spec", "| 1 | A row of the author, Spec")
    put(plan, INPUT, text)
    plan.again("S01")
    assert plan.text(INPUT) == text
    put(plan, INPUT, text.replace("## Items of This Sprint", "## My Items").replace("<!-- OPTIONAL -->", "<!-- OPTIONAL: x -->"))
    plan.refused(f"LINT: {INPUT}: the heading 'Items of This Sprint' of the template is absent", session="S01")
    put(plan, INPUT, text.replace("## Section 2: ", "## Other 2: ").replace("## Section N: ", "## Own "))
    plan.again("S01")
    put(plan, INPUT, text.replace("<!-- from: cross_references -->\n", "<!-- from: cross_references -->\n<!-- /from: cross_references -->\n<!-- from: cross_references -->\n"))
    plan.refused(f"LINT: {INPUT}: the pair `cross_references` is doubled", session="S01")
    start, end = text.index("<!-- from: links -->"), text.index("<!-- from: sprint.sources -->")
    put(plan, INPUT, text[:start] + text[end:])
    plan.refused(f"LINT: {INPUT}: the pair `links` is absent", session="S01")
    plan.again("S01-01", "PLAN")  # the file belongs to the sprint


def test_the_parts_of_an_execution_input_are_one_text(plan):
    text = from_template("ei", XX="01", ABBREV="QZX", Topic="Rows")
    front, items, rest = text.partition("## Items of This Sprint")
    first, second = (f"{SPRINT}/QZX-S01-Execution-Input-Part-{n}-Rows.md" for n in (1, 2))
    put(plan, first, front)
    plan.refused(f"LINT: {first}: the heading 'Items of This Sprint' of the template is absent", session="S01")
    put(plan, second, front.partition("## ")[0] + items + rest)
    plan.again("S01")
    assert plan.text(first) == front


def scaffolded(plan):
    text = from_template("scaffolding-master", ABBREV="QZX", PlanName="OrchardLedger")
    put(plan, MASTER, text)
    return text


def test_a_scaffolded_master_plan_is_compared_and_not_written(plan):
    text = scaffolded(plan)
    before = plan.tree()
    plan.again("PLAN")
    assert plan.text(MASTER) == text
    assert MASTER not in changed(plan, before)  # other files show its new size
    put(plan, MASTER, text + "\n### A heading of the author\n\nText.\n")
    plan.again("PLAN")
    start, end = text.index("## Contract Keys"), text.index("## References")
    put(plan, MASTER, text[:start] + text[end:])  # an optional section
    plan.again("PLAN")
    for old, new, said in (("## Execution Ordering <!-- REQUIRED -->\n", "", "the heading 'Execution Ordering' of the template is absent"),
                           ("## Global Source Map", "## Sources", "the heading 'Global Source Map' of the template is absent"),
                           ("<!-- from: tracking -->\n", "", "the pair `tracking` closes in line"),
                           ("*Scaffolded from", "<!-- from: sprints -->\n<!-- /from: sprints -->\n*Scaffolded from", "the pair `sprints` is doubled")):
        assert old in text
        put(plan, MASTER, text.replace(old, new, 1))
        plan.refused(f"LINT: {MASTER}: ", said, session="PLAN")
    at, end = text.index("<!-- from: change_log -->"), text.index("<!-- /from: change_log -->")
    put(plan, MASTER, text[:at] + text[end + len("<!-- /from: change_log -->\n"):])
    plan.refused(f"LINT: {MASTER}: the pair `change_log` is absent", session="PLAN")
    own, foot = text.index("## Plan-Specific Sections"), text.index("*Scaffolded from")
    put(plan, MASTER, text[:own] + text[foot:])
    plan.again("PLAN")
    put(plan, MASTER, text[:own] + text[foot:at])  # the last pair stands in the footer, and not in the optional section above it
    plan.refused(f"LINT: {MASTER}: the pair `change_log` is absent", session="PLAN")


def test_a_block_whose_condition_does_not_hold_is_not_owed(plan):
    text = scaffolded(plan)
    start, end = text.index("## Requirement Traceability"), text.index("## Success Criteria")
    put(plan, MASTER, text[:start] + text[end:])
    plan.refused(f"LINT: {MASTER}: the heading 'Requirement Traceability' of the template is absent", session="PLAN")


# ---------------------------------------------------------------- `--bodies-dir` of `lint-spec` and `render`

def call(plan, command, *extra):
    plan.store()
    plan.capsys.readouterr()
    code = sp.main([command, "--spec", str(plan.spec_path), "--config", str(plan.config_path), *map(str, extra)])
    return code, plan.capsys.readouterr().out


def test_lint_spec_reads_the_fields_files(plan):
    code, out = call(plan, "lint-spec", "--bodies-dir", plan.bodies)
    assert (code, out.splitlines()[-1]) == (0, "lint=clean"), out
    assert "is read as version 1" not in out
    assert call(plan, "lint-spec")[0] == 1  # the spec alone holds no steps
    plan.task["criteria"][0]["checks"][0]["gives"] = "perhaps"
    code, out = call(plan, "lint-spec", "--bodies-dir", plan.bodies)
    assert code == 1
    assert "LINT: sprint[0].session[0].task[0]" in out
    plan.files["S01-01"] = "{"
    code, out = call(plan, "lint-spec", "--bodies-dir", plan.bodies)
    assert code == 1
    assert "LINT: QZX-fields-S01-01.json" in out


@pytest.mark.parametrize("command", ["lint-spec", "render"])
def test_a_bodies_folder_that_is_none_is_refused(plan, command, tmp_path):
    out = tmp_path / "new"
    code, text = call(plan, command, "--bodies-dir", plan.bodies / "nowhere", *(["--out", out] if command == "render" else []))
    assert code == (1 if command == "lint-spec" else 2)
    assert "nowhere is no folder" in text
    assert not out.exists()


def test_version_1_prints_the_same_with_and_without_the_option(tmp_path, capsys):
    spec = tmp_path / "spec.json"
    spec.write_text(json.dumps(make_spec()), encoding="utf-8")
    for command in ("lint-spec", "render"):
        got = []
        for name, extra in (("a", []), ("b", ["--bodies-dir", str(tmp_path)])):
            where = ["--out", str(tmp_path / name)] if command == "render" else []
            code = sp.main([command, "--spec", str(spec), *where, *extra])
            got.append((code, capsys.readouterr().out.replace(str(tmp_path / name), "OUT")))
        assert got[0] == got[1]
    trees = [{path.relative_to(tmp_path / name).as_posix(): path.read_bytes() for path in (tmp_path / name).rglob("*") if path.is_file()} for name in ("a", "b")]
    assert trees[0] == trees[1]
    assert trees[0]


def test_render_writes_a_plan_of_version_2_only_into_an_empty_folder(plan):
    before = plan.tree()
    code, out = call(plan, "render", "--bodies-dir", plan.bodies, "--out", plan.out)
    assert code == 2
    assert "exists and is not an empty folder" in out
    plan.task["criteria"][0]["checks"][0]["gives"] = "perhaps"
    code, out = call(plan, "render", "--bodies-dir", plan.bodies, "--out", plan.out.with_name("New"))
    assert code == 2
    assert "LINT: sprint[0].session[0].task[0]" in out
    assert not plan.out.with_name("New").exists()
    assert changed(plan, before) == set()


def test_render_of_a_meta_plan_uses_the_folder_that_the_other_commands_read(tmp_path, capsys):
    plan = prepared(tmp_path, capsys)
    make_meta(plan)
    plan.task, plan.index = plan.files["S01-01"]["tasks"]
    plan.answer_all()
    plan.answer_planner()
    code, out = call(plan, "render", "--bodies-dir", plan.bodies, "--out", plan.out)
    assert code == 0, out
    assert (plan.out / "Meta-QZX" / "QZX-META-Master-Plan.md").is_file()
    plan.again("S01-01", "S01", "PLAN")


# ---------------------------------------------------------------- the way of the scaffold path

ORDERS = [("S01-01", "S01-02", "S01", "PLAN"), ("PLAN", "S01", "S01-02", "S01-01")]


def bare(text):
    """The text without what the command writes: the inside of each pair, and the day of the last count."""
    text = re.sub(r"(<!-- from: (\S+) -->\n).*?(<!-- /from: \2 -->)", r"\1\3", text, flags=re.DOTALL)
    return re.sub(r"^\*\*Estimated Tokens:\*\*[^\r\n]*|^recomputed: [^\r\n]*", "", text, flags=re.MULTILINE)


@pytest.mark.parametrize("order", ORDERS, ids=["session first", "plan first"])
def test_the_way_of_the_scaffold_path(tmp_path, capsys, order):
    plan = prepared(tmp_path, capsys)
    code, out = call(plan, "render", "--bodies-dir", plan.bodies, "--out", plan.out)
    assert code == 0, out
    assert "surviving_placeholders=0" in out
    assert all((plan.out / rel).is_file() for rel in (MASTER, SPRINT_PLAN, SIGNOFF, PARSE, *COPIES))
    # The author writes prose behind a heading of a task file and of the Master Plan, and fills a row that no field holds.
    objective, vision = "The parser turns each line into a row.\n\n- One rule: `a | b`.", "A ledger that each keeper can read."
    texts = {}
    for rel, heading, prose in ((PARSE, "## Objective <!-- REQUIRED -->", objective), (MASTER, "## Vision <!-- REQUIRED -->", vision)):
        text = plan.text(rel)
        assert re.search(rf"{re.escape(heading)}\n\n<!-- FILL: .*? -->\n", text)
        put(plan, rel, re.sub(rf"({re.escape(heading)}\n\n)<!-- FILL: .*? -->\n", lambda m, prose=prose: f"{m[1]}{prose}\n", text, count=1))
    row = "| The guide moves | Late rows | Read it again |"
    put(plan, MASTER, re.sub(r"^\| <!-- FILL: \{Project-specific risk[^\r\n]*", row, plan.text(MASTER), count=1, flags=re.MULTILINE))
    assert row in plan.text(MASTER)
    plan.again(*order)
    files = [path.relative_to(plan.out).as_posix() for path in plan.out.rglob("*.md")]
    texts = {rel: plan.text(rel) for rel in files}
    # The Signoff and the Master Plan show the purpose of the sprint, the Orchestration and the Sprint Plan the objective of the session.
    new = "Build the core of the ledger"
    plan.spec["sprints"][0]["purpose"], plan.spec["sprints"][0]["sessions"][0]["objective"] = new, OBJECTIVE
    plan.task["steps"][0]["text"] = NEW_STEP
    plan.again(*order)
    for rel in files:
        assert bare(plan.text(rel)).replace(OBJECTIVE, "Read the ledger") == bare(texts[rel]), rel
    assert new in between(plan.text(SIGNOFF), "objective")
    assert new in between(plan.text(MASTER), "sprints")
    assert NEW_STEP in between(plan.text(PARSE), "steps")
    assert OBJECTIVE in plan.text(ORCHESTRATION)
    assert OBJECTIVE in plan.text(SPRINT_PLAN)
    assert objective in plan.text(PARSE)
    assert vision in plan.text(MASTER)
    assert row in plan.text(MASTER)
    assert not (plan.manifest).exists()
    plan.again("S01", "PLAN", *order)  # a Sprint Plan and an Orchestration show the sizes of files that a later call wrote
    before = plan.tree()
    assert plan.again(*order).count("changed=0") == 4
    assert plan.again(*reversed(order)).count("changed=0") == 4
    assert changed(plan, before) == set()
