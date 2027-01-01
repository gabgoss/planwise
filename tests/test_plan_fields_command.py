"""Tests for scripts/plan_fields_command.py: `scaffold_plan.py fields` over a built plan of version 2, one case for each state of its matrix."""

import hashlib
import json
import re
import shutil
import sys
from decimal import Decimal
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import atomic_replace
import plan_build as pb
import plan_fields as pf
import plan_fields_command as fc
import plan_owed as owed
import plan_questions
import scaffold_plan as sp
import scaffold_render
import token_saver_writeback as tsw
from simulated_error import simulated_errors
from test_plan_build import make_spec
from test_render_rows import (
    INDEX,
    ORCHESTRATION,
    PARSE,
    READ_PATH,
    REPORT,
    SPRINT_PLAN,
    make_meta,
)
from test_token_saver_typed import HEADER_RE
from test_typed_build import ANSWERS, COPIES, MASTER, RECORD, SIGNOFF, Plan

RECOVERY = f"{READ_PATH}/QZX-S01-01-Recovery.md"
OTHER_RECOVERY = f"{REPORT.rpartition('/')[0]}/QZX-S01-02-Recovery.md"
OTHER_ORCHESTRATION = OTHER_RECOVERY.replace("Recovery", "Orchestration")
OBJECTIVE = "Read the ledger and count its rows"
ANSWER = {"full-list": "one thing because the sample holds one row", "absent-fields": "none holds", "unknown-command": "nothing"}
NEW_STEP = "Write the parser, its notes and one sample."


class Fields(Plan):
    """The built sample, and the command over it. Each question of a task has an answer, whose reason follows the texts, as an author would type it again."""

    renews = True

    def store(self):
        for name, data in self.files.items() if self.renews else ():
            for task in data["tasks"] if isinstance(data, dict) else ():
                texts = json.dumps([self.spec, {key: value for key, value in task.items() if key != "answers"}], sort_keys=True)
                for answer in task.get("answers", ()):
                    answer["reason"] = f"The sample is small, as text {hashlib.sha256(texts.encode()).hexdigest()[:12]} shows"
        super().store()

    def answer_all(self):
        """Answer each open question of a task, also one that an answer opens."""
        for _round in range(5):
            spec, errors = self.derived()
            assert errors == []
            with sp._work_folder(self.root):
                asks = [ask for ask in plan_questions.owed(spec, "tasks", config=self.config) if ".task[" in ask.about]
            for ask in asks:
                session, task = map(int, re.match(r"sprint\[0\]\.session\[(\d)\]\.task\[(\d)\]", ask.about).groups())
                self.files[f"S01-0{session + 1}"]["tasks"][task].setdefault("answers", []).append(
                    {"ask": ask.id, "about": ask.about, "answer": ANSWER.get(ask.id, "none, because the sample is small"), "reason": "The sample is small"})
            if not asks:
                return
        raise AssertionError(asks)

    def fields(self, session="S01-01", *extra):
        self.store()
        self.capsys.readouterr()
        code = sp.main(["fields", "--spec", str(self.spec_path), "--bodies-dir", str(self.bodies), "--session", session, "--out", str(self.out),
                        "--config", str(self.config_path), *extra])
        return code, self.capsys.readouterr().out

    def change(self):
        """A new field of the author and a new one of the planner, which reach the task file, the Orchestration and the fields copy."""
        self.task["steps"][0]["text"] = NEW_STEP
        self.spec["sprints"][0]["sessions"][0]["objective"] = OBJECTIVE

    def edit(self, rel, *pairs, crlf=False):
        path = self.out / rel
        text = path.read_bytes().decode("utf-8")
        for old, new in pairs:
            assert text.count(old) >= 1, old
            text = text.replace(old, new, 1)
        path.write_bytes((text.replace("\n", "\r\n") if crlf else text).encode("utf-8"))

    def refused(self, *parts, code=2, session="S01-01"):
        """The command exits with `code`, prints each part, and changes no byte below the project."""
        self.store()
        before = self.tree()
        got, out = self.fields(session)
        assert got == code, out
        for part in parts:
            assert part in out, out
        assert self.tree() == before
        return out

    def hashes_hold(self):
        held = pb.read_manifest(self.manifest)
        return [rel for rel, digest in held.items() if pb.file_hash(self.out / rel) != digest]


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    """One built plan, which each test copies."""
    class Quiet:
        def readouterr(self):
            return type("Text", (), {"out": ""})

    folder = tmp_path_factory.mktemp("fields")
    one = Fields(folder, Quiet())
    one.answer_all()
    one.fill()
    assert one.run("build")[0] in (0, 1)  # 1: a question of the planner is open
    assert (one.out / PARSE).is_file()
    return folder


def copied(built, tmp_path, capsys, kind=Fields):
    """A plan of its own from the built one: its files below `tmp_path`, and the object that holds its spec and its fields."""
    shutil.copytree(built, tmp_path, dirs_exist_ok=True)
    one = kind.__new__(kind)
    source = Fields(tmp_path / "other", capsys)  # the spec and the fields of the sample
    one.__dict__.update(source.__dict__)
    one.spec = json.loads((tmp_path / "orchard" / "planwise" / "bodies" / "spec.json").read_text(encoding="utf-8"))
    one.files = {name: json.loads((tmp_path / "orchard" / "planwise" / "bodies" / f"QZX-fields-{name}.json").read_text(encoding="utf-8")) for name in source.files}
    one.task, one.index = one.files["S01-01"]["tasks"]
    one.report = one.files["S01-02"]["tasks"][0]
    one.root = tmp_path / "orchard"
    one.bodies = one.root / "planwise" / "bodies"
    one.config = {"_plans_dir": one.root / "planwise" / "Plans", "_planwise_root": one.root / "planwise"}
    one.spec_path, one.config_path = one.bodies / "spec.json", one.root / "planwise" / "config.yaml"
    one.out, one.manifest = one.root / "planwise" / "Plans" / "OrchardLedger", one.bodies / "QZX-build-manifest.json"
    return one


@pytest.fixture
def plan(built, tmp_path, capsys):
    return copied(built, tmp_path, capsys)


def between(text, name):
    return text.split(f"<!-- from: {name} -->\n", 1)[1].split(f"<!-- /from: {name} -->", 1)[0]


# ---------------------------------------------------------------- what the command refuses

def test_a_session_of_version_1_is_refused(plan):
    plan.spec["sprints"][0]["sessions"][0]["spec_version"] = 1
    plan.refused("the session S01-01 is of version 1")


def test_a_plan_of_version_1_is_refused(tmp_path, capsys):
    spec, out = tmp_path / "spec.json", tmp_path / "Plan"
    spec.write_text(json.dumps(make_spec()), encoding="utf-8")
    out.mkdir()
    assert sp.main(["fields", "--spec", str(spec), "--bodies-dir", str(tmp_path), "--session", "S01-01", "--out", str(out)]) == 2
    assert "is of version 1" in capsys.readouterr().out
    assert list(out.iterdir()) == []


@pytest.mark.parametrize("session", ["S1", "S01-01-01", "plan", "S01-01 ", "S01,S02"])
def test_a_level_that_nobody_knows_is_refused(plan, session):
    plan.refused(f"--session {session} names no session", session=session)


def test_a_session_that_the_spec_lacks_is_refused(plan):
    plan.refused("S07-01 is not in the spec", session="S07-01")


def test_a_wrong_field_is_refused_with_its_line(plan):
    plan.task["criteria"][0]["checks"][0]["gives"] = "perhaps"
    out = plan.refused("LINT: sprint[0].session[0].task[0]", "REFUSED: ")
    assert out.count("LINT: ") >= 1


def test_a_fields_file_that_no_parser_reads_is_refused(plan):
    plan.files["S01-01"] = "{"
    plan.refused("LINT: QZX-fields-S01-01.json")


def test_a_missing_fields_file_of_the_session_is_refused(plan):
    plan.store()
    (plan.bodies / "QZX-fields-S01-01.json").unlink()
    del plan.files["S01-01"]
    plan.refused("FIELDS-MISSING: S01-01 QZX-fields-S01-01.json: ", code=1)


def test_a_missing_field_exits_1(plan):
    del plan.task["criteria"], plan.task["answers"]
    plan.change()
    out = plan.refused("FIELDS-MISSING: S01-01 task[0].criteria: ", "1 missing field(s) and ", code=1)
    assert "LINT: " not in out


def test_a_missing_field_exits_1_without_an_open_question_too(plan, monkeypatch):
    monkeypatch.setattr(owed, "open_questions", lambda *_args: [])
    del plan.task["criteria"], plan.task["answers"]
    plan.refused("FIELDS-MISSING: S01-01 task[0].criteria: ", "1 missing field(s) and 0 open question(s)", code=1)


def test_an_error_beside_a_missing_field_exits_2(plan):
    del plan.task["criteria"], plan.task["answers"]
    plan.index["criteria"][0]["checks"][0]["gives"] = "perhaps"
    plan.refused("FIELDS-MISSING: S01-01 task[0].criteria: ", "LINT: ")


def test_a_missing_field_of_another_session_refuses_nothing(plan):
    del plan.report["criteria"], plan.report["answers"]
    plan.change()
    code, out = plan.fields()
    assert code == 0, out
    assert NEW_STEP in plan.text(PARSE)


def test_an_open_question_exits_1(plan, monkeypatch):
    asks = [owed.Open("S01-01", "QZX-S01-01-01", "ASK: QZX-S01-01-01 who-reads: Who reads it?", False),
            owed.Open("S01-02", "QZX-S01-02-01", "ASK: QZX-S01-02-01 who-reads: Who else?", False), owed.Open("PLAN", "PLAN", "ASK: PLAN goal: Why?", True)]
    monkeypatch.setattr(owed, "open_questions", lambda *_args: asks)
    plan.change()
    out = plan.refused("ASK: QZX-S01-01-01 who-reads: Who reads it?", "1 open question(s)", code=1)
    assert out.count("ASK: ") == 1


def test_an_answer_to_a_changed_text_is_asked_again_and_another_session_does_not_matter(plan):
    plan.renews = False
    assert plan.fields("S01-02")[0] == 0
    held = (plan.bodies / ANSWERS).read_bytes()
    assert b"The owner of the ledger" in held
    plan.report["outputs"][0]["adds_bytes"] = "21 lines"
    plan.refused("LINT: ", "changed since the answer to who-reads", session="S01-02")
    assert plan.fields()[0] == 0
    assert (plan.bodies / ANSWERS).read_bytes() == held


@pytest.mark.parametrize("rel", [PARSE, ORCHESTRATION, RECOVERY])
def test_an_absent_file_is_refused(plan, rel):
    (plan.out / rel).unlink()
    plan.change()
    plan.refused(f"LINT: {rel}: this file of the render is absent")


@pytest.mark.parametrize("folder", [READ_PATH, f"{READ_PATH}/Outputs"])
def test_an_absent_folder_is_refused(plan, folder):
    shutil.rmtree(plan.out / folder)
    plan.refused(f"LINT: {folder}: this folder of the render is absent")


@pytest.mark.parametrize(("old", "new", "said"), [
    ("## Required Context <!-- REQUIRED -->\n", "", "the heading 'Required Context' of the render is absent"),
    ("## Required Context", "### Required Context", "the heading 'Required Context' of the render is absent"),
    ("> [!constraint] A Brief That Prescribes", "> A Brief That Prescribes", "the callout 'A Brief That Prescribes"),
    ("<!-- from: steps -->\n", "", "the pair `steps` closes in line"),
    ("<!-- /from: steps -->\n", "", "the pair `steps`"),
    ("<!-- from: steps -->\n", "<!-- from: steps -->\n<!-- /from: steps -->\n<!-- from: steps -->\n", "the pair `steps` is doubled"),
    ("<!-- from: criteria -->\n", "<!-- from: criteria -->\n<!-- from: parts -->\n<!-- /from: parts -->\n", "the pair `criteria`"),
    ("# Task: Sonnet-ParseRows\n", "", "the title '# Task: Sonnet-ParseRows' of the render is absent"),
])
def test_a_broken_file_is_refused_and_named(plan, old, new, said):
    plan.edit(PARSE, (old, new))
    plan.change()
    plan.refused(f"LINT: {PARSE}: ", said)


def test_a_whole_section_that_somebody_deleted_stops_every_file(plan):
    text = plan.text(PARSE)
    start = text.index("## Required Context <!--")
    (plan.out / PARSE).write_bytes((text[:start] + text[text.index("## Execution Steps"):]).encode("utf-8"))
    plan.change()
    out = plan.refused("the heading 'Required Context'")
    assert "exit=0" not in out


def test_a_file_that_is_no_utf_8_is_refused(plan):
    (plan.out / PARSE).write_bytes((plan.out / PARSE).read_bytes() + b"\xff\n")
    plan.refused(f"LINT: {PARSE}: this file is not UTF-8")


def test_a_broken_bodies_file_of_the_session_is_refused(plan):
    path = next(path for path in plan.bodies.glob("QZX-bodies-S01-0*.md") if "<!-- doc: S01-02-01 -->" in path.read_text(encoding="utf-8"))
    path.write_text(path.read_text(encoding="utf-8") + "\n## A heading\n", encoding="utf-8")
    plan.refused("LINT: doc=S01-02", "H2 line outside a fence", session="S01-02")
    assert plan.fields("S01-01")[0] == 0


def test_a_manifest_that_nobody_can_read_is_refused(plan):
    plan.manifest.write_text("{", encoding="utf-8")
    plan.change()
    plan.refused("cannot read QZX-build-manifest.json")


# ---------------------------------------------------------------- what the command writes

def test_a_changed_field_reaches_each_block_and_the_prose_stays(plan):
    plan.edit(PARSE, ("## Objective <!-- REQUIRED -->\n\n", "## Objective <!-- REQUIRED -->\n\nOne more sentence of a person.\n\n"))
    plan.change()
    code, out = plan.fields()
    assert code == 0, out
    assert NEW_STEP in between(plan.text(PARSE), "steps")
    assert OBJECTIVE in between(plan.text(ORCHESTRATION), "objective")
    assert "One more sentence of a person.\n\nBody for S01-01-01." in plan.text(PARSE)
    assert json.loads(plan.text(COPIES[0]))["session"]["tasks"][0]["steps"][0]["text"] == NEW_STEP
    rows = [json.loads(line)["field"] for line in (plan.bodies / RECORD).read_text(encoding="utf-8").splitlines()]
    assert "S01-01.objective" in rows


def test_only_figures_change_in_a_file_of_another_session_or_above_the_session(plan):
    before = {rel: plan.text(rel) for rel in FILES}
    plan.change()
    larger(plan)
    assert plan.fields()[0] == 0
    moved = [rel for rel in FILES if plan.text(rel) != before[rel]]
    assert {PARSE, ORCHESTRATION, SPRINT_PLAN, MASTER} <= set(moved)
    for rel in moved:
        same = fc.mask_figures(plan.text(rel)) == fc.mask_figures(before[rel])
        assert same is (rel not in (PARSE, ORCHESTRATION)), rel


def test_the_fields_copy_keeps_the_limits_of_the_build(plan):
    limits = re.findall(r'"limit": \{', plan.text(COPIES[0]))
    assert limits
    plan.change()
    assert plan.fields()[0] == 0
    assert re.findall(r'"limit": \{', plan.text(COPIES[0])) == limits


def test_a_second_run_changes_no_byte_and_no_time(plan):
    plan.change()
    assert plan.fields()[0] == 0
    plan.store()
    paths = [path for path in plan.root.rglob("*") if path.is_file() and ".git" not in path.parts]
    before, times = plan.tree(), {path: path.stat().st_mtime_ns for path in paths if "-fields-" not in path.name and path.name != "spec.json"}
    code, out = plan.fields()
    assert (code, "changed=0" in out) == (0, True), out
    assert plan.tree() == before
    assert {path: path.stat().st_mtime_ns for path in times} == times


def test_the_date_moves_only_with_another_text(plan, monkeypatch):
    plan.change()
    monkeypatch.setattr(scaffold_render, "_today", lambda: "2031-02-03")
    assert plan.fields()[0] == 0
    before = plan.tree()
    assert "2031-02-03" not in plan.text(RECOVERY)  # no text of this file moved
    monkeypatch.setattr(scaffold_render, "_today", lambda: "2031-02-04")
    assert plan.fields()[0] == 0
    assert plan.tree() == before
    plan.edit(RECOVERY, ("| 1 | ParseRows |", "| 1 | Old |"))
    held = json.loads(plan.manifest.read_text(encoding="utf-8"))
    held["files"][RECOVERY] = pb.file_hash(plan.out / RECOVERY)  # an older build wrote this name
    plan.manifest.write_text(json.dumps(held), encoding="utf-8")
    assert plan.fields()[0] == 0
    assert "| 1 | ParseRows |" in plan.text(RECOVERY)
    assert "**Last Updated:** 2031-02-04" in plan.text(RECOVERY)


def test_a_hand_edit_inside_of_a_pair_goes(plan):
    plan.fields()
    before = plan.text(PARSE)
    plan.edit(PARSE, ("1. Write the parser and its notes.", "1. Write something else."))
    assert plan.fields()[0] == 0
    assert plan.text(PARSE) == before


def test_an_edited_title_and_an_edited_header_line_stay_with_a_note_and_a_name_of_the_text_follows_the_render(plan):
    plan.spec["sprints"][0]["sessions"][0]["tasks"][0]["title"] = "Read each row"
    plan.edit(PARSE, ("# Task: Sonnet-ParseRows", "# Task: something"), ("**Agent:** Sonnet", "**Agent:** Haiku"))
    plan.edit(ORCHESTRATION, ("**Sprint:** 01 - LedgerCore", "**Sprint:** 01 - Other"), ("`Outputs/QZX-S01-01-Summary.md`", "`Outputs/Old-Summary.md`"))
    code, out = plan.fields()
    assert code == 0, out
    text, orchestration = plan.text(PARSE), plan.text(ORCHESTRATION)
    assert text.startswith("# Task: something\n")
    assert "\n**Agent:** Haiku\n" in text
    assert "\n**Sprint:** 01 - Other\n" in orchestration
    assert out.count("No recorded value of its field gives that") == 3
    assert "`Outputs/QZX-S01-01-Summary.md`" in orchestration
    assert "Read each row" in between(orchestration, "tasks")


def test_a_header_line_that_a_field_adds_comes_in_at_its_place(plan):
    assert "**Blind To:**" not in plan.text(PARSE)
    plan.edit(PARSE, ("**Agent:** Sonnet\n", ""))
    data = (plan.out / PARSE).read_bytes()
    held = json.loads(plan.manifest.read_text(encoding="utf-8"))
    held["files"][PARSE] = hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest()  # the last build wrote no such line
    plan.manifest.write_text(json.dumps(held), encoding="utf-8")
    assert plan.fields()[0] == 0
    assert "**Review:** not reviewed\n**Agent:** Sonnet\n**Estimated Tokens:**" in plan.text(PARSE)
    plan.edit(PARSE, ("**Agent:** Sonnet\n", ""))
    assert "`**Agent:**` stays: nothing" in plan.fields()[1]
    assert "**Agent:**" not in plan.text(PARSE)


def start(plan, *more):
    """The first session as a run leaves it: its status lines, a step row and a ticked criterion."""
    plan.edit(RECOVERY, ("**Session Status:** NOT_STARTED", "**Session Status:** IN_PROGRESS"), ("| PENDING | - |", "| COMPLETE | 2030-01-16 |"))
    plan.edit(ORCHESTRATION, ("**Status:** PLANNED", "**Status:** IN_PROGRESS"), ("**Review:** not reviewed", "**Review:** clean, 2030-01-16"), *more)
    plan.edit(PARSE, ("- [ ] C1 (must)", "- [x] C1 (must)"), ("**Review:** not reviewed", "**Review:** 2 findings, both fixed"))


def test_a_started_session_keeps_what_the_run_wrote(plan):
    start(plan, ("- [ ] **Accept QZX-S01-01-01", "- [x] **Accept QZX-S01-01-01"), ("- [ ] **Update plan status**", "- [x] **Update plan status**"),
          ("- [ ] **Verify outputs**", "- [x] **Verify outputs**"))
    recovery = (plan.out / RECOVERY).read_bytes()
    plan.change()
    code, out = plan.fields()
    assert code == 0, out
    text, orchestration = plan.text(PARSE), plan.text(ORCHESTRATION)
    assert "- [x] C1 (must)" in text
    assert "- [ ] C2 (must)" in text
    assert "**Review:** 2 findings, both fixed" in text
    for line in ("**Status:** IN_PROGRESS", "**Review:** clean, 2030-01-16", "- [x] **Accept QZX-S01-01-01", "- [x] **Update plan status**", "- [x] **Verify outputs**"):
        assert line in orchestration
    assert OBJECTIVE in orchestration
    assert (plan.out / RECOVERY).read_bytes() == recovery


def test_no_test_reads_a_started_recovery_file(plan):
    for text in ("# Recovery\r\n\r\n**Session Status:** COMPLETE \r\n\xff", "# Recovery\n\n**Session Status:** COMPLETE\n"):
        before = text.encode("latin-1")
        (plan.out / RECOVERY).write_bytes(before)
        plan.change()
        assert plan.fields()[0] == 0
        assert (plan.out / RECOVERY).read_bytes() == before


def test_a_status_and_a_filled_step_stay_in_a_session_that_has_not_started(plan):
    plan.edit(ORCHESTRATION, ("**Status:** PLANNED", "**Status:** COMPLETE"))
    plan.edit(RECOVERY, ("| PENDING |", "| BLOCKED |"), ("**Orchestrator:** - (last write -)", "**Orchestrator:** 2030-01-16T08:00 (last write 08:01)"),
              ("**Next Dispatch:** none", "**Next Dispatch:** task 02"))
    before = plan.text(RECOVERY)
    code, out = plan.fields()
    assert code == 0, out
    assert "**Status:** COMPLETE\n" in plan.text(ORCHESTRATION)
    recovery = plan.text(RECOVERY)
    assert recovery == before
    assert "| BLOCKED |" in between(recovery, "steps")
    assert "the pair `steps` stays as it is: '| 1 | ParseRows | Sonnet | BLOCKED | - | - | - |'" in out
    assert "**Orchestrator:** 2030-01-16T08:00 (last write 08:01)" in recovery
    assert "**Next Dispatch:** task 02" in recovery


@pytest.mark.parametrize(("text", "started"), [
    ("**Session Status:** NOT_STARTED\n", False), ("**Session Status:** NOT_STARTED (waits)\r\n", False), ("**Session Status:** NOT STARTED", False),
    ("**Session Status:** IN_PROGRESS\n", True), ("**Session Status:** \n**Next:** NOT_STARTED", True), ("no line", True),
    ("# R\n\n## Notes\n**Session Status:** NOT_STARTED\n", True), ("**Session Status:** NOT_STARTED_YET\n", True)])
def test_which_recovery_text_says_started(text, started):
    assert fc.is_started(text) is started


def test_a_block_that_the_render_drops_stays_with_one_note(plan):
    block = "### Claims <!-- REQUIRED when: claims has any -->"
    assert block in plan.text(PARSE)
    del plan.task["claims"]
    code, out = plan.fields()
    assert code == 0, out
    assert block in plan.text(PARSE)
    assert out.count("the heading 'Claims' stays, and the render no longer has it") == 1
    assert "the pair `claims`" not in out


def test_a_task_file_that_the_render_drops_stays_with_one_note(plan):
    old = plan.out / INDEX.replace("01-02-Opus", "01-07-Opus")
    shutil.copy2(plan.out / INDEX, old)
    code, out = plan.fields()
    assert code == 0, out
    assert out.count(f"NOTE: {READ_PATH}/{old.name}: this task file stays") == 1
    assert old.is_file()


# ---------------------------------------------------------------- the line ends

def test_a_file_with_crlf_keeps_it(plan):
    plan.edit(PARSE, crlf=True)
    plan.change()
    assert plan.fields()[0] == 0
    data = (plan.out / PARSE).read_bytes()
    assert NEW_STEP.encode() in data
    assert data.count(b"\n") == data.count(b"\r\n")
    assert plan.hashes_hold() == []


def test_mixed_line_ends_and_a_last_line_without_an_end_stay(plan):
    path = plan.out / PARSE
    lines = path.read_bytes().rstrip(b"\n").split(b"\n")
    path.write_bytes(b"\n".join(line + (b"\r" if k % 3 == 0 and k < len(lines) - 1 else b"") for k, line in enumerate(lines)))
    before = path.read_bytes().split(b"\n")
    plan.change()
    assert plan.fields()[0] == 0
    after = path.read_bytes().split(b"\n")
    assert not after[-1].endswith(b"\r")
    assert after[-1] == before[-1] != b""
    same = {line.rstrip(b"\r") for line in before} & {line.rstrip(b"\r") for line in after}
    at = before.index(next(line for line in before if line.startswith(b"## Notes for Agent")))
    assert before[at:] == after[after.index(before[at]):]
    assert len(same) > 100


# ---------------------------------------------------------------- the manifest and a failed write

def test_the_manifest_holds_each_new_hash_and_the_next_build_is_no_hand_edit(plan):
    plan.change()
    before = json.loads(plan.manifest.read_text(encoding="utf-8"))
    assert plan.fields()[0] == 0
    after = json.loads(plan.manifest.read_text(encoding="utf-8"))
    assert plan.hashes_hold() == []
    assert after["files"] != before.pop("files")
    after.pop("files")
    assert after == before
    code, lines = plan.run("build")
    assert code in (0, 1), "\n".join(lines)
    assert not [line for line in lines if line.startswith("CHANGED: ")]
    assert NEW_STEP in plan.text(PARSE)


def test_an_edited_file_keeps_its_old_hash_with_one_note(plan):
    plan.edit(PARSE, ("Body for S01-01-01.", "A text of a person."))
    old = pb.read_manifest(plan.manifest)
    plan.change()
    code, out = plan.fields()
    assert code == 0, out
    new = pb.read_manifest(plan.manifest)
    assert new[PARSE] == old[PARSE]
    assert new[ORCHESTRATION] != old[ORCHESTRATION]
    assert out.count(f"NOTE: {PARSE}: somebody edited this file") == 1
    assert "A text of a person." in plan.text(PARSE)
    assert plan.hashes_hold() == [PARSE]


def test_a_folder_without_a_manifest_gets_none(plan):
    plan.manifest.unlink()
    plan.change()
    assert plan.fields()[0] == 0
    assert NEW_STEP in plan.text(PARSE)
    assert not plan.manifest.exists()


def test_a_missing_fields_copy_is_written_and_recorded(plan):
    (plan.out / COPIES[0]).unlink()
    assert plan.fields()[0] == 0
    assert (plan.out / COPIES[0]).is_file()
    assert plan.hashes_hold() == []


@pytest.mark.parametrize("at", ["first", "middle", "last"])
def test_a_failed_write_names_what_landed_and_a_second_run_finishes(plan, monkeypatch, at):
    plan.change()
    twin = plan.root.parent / "twin"
    shutil.copytree(plan.out, twin)
    order, real = [], atomic_replace.write_text_atomic
    held, manifest = plan.tree(), plan.manifest.read_bytes()
    monkeypatch.setattr(atomic_replace, "write_text_atomic", lambda path, text: (order.append(Path(path).name), real(path, text)))
    assert plan.fields()[0] == 0
    names = [name for name in order if name.startswith("QZX-S01-01")]
    assert len(names) >= 3
    assert names[-1].endswith("-Fields.json")
    whole = plan.tree()
    for rel, data in held.items():  # back to the state before the write
        (plan.root / rel).write_bytes(data)
    plan.manifest.write_bytes(manifest)
    (plan.bodies / RECORD).unlink()
    stop = names[{"first": 0, "middle": len(names) // 2, "last": -1}[at]]
    with simulated_errors() as sim:
        def flaky(path, text):
            if Path(path).name == stop:
                raise sim.error(PermissionError("the file is held"))
            real(path, text)

        monkeypatch.setattr(atomic_replace, "write_text_atomic", flaky)
        code, out = plan.fields()
    assert code == 3, out
    assert out.endswith("exit=3\n")
    landed = names[:names.index(stop)]
    assert f"the write stopped after {len(landed)} of {len(names)} files" in out
    assert all(name in out for name in landed)
    assert plan.hashes_hold() == []
    monkeypatch.setattr(atomic_replace, "write_text_atomic", real)
    assert plan.fields()[0] == 0
    assert plan.hashes_hold() == []
    after = plan.tree()
    assert {rel for rel in whole if after.get(rel) != whole[rel]} == set()
    assert not [path for path in plan.root.rglob("*.tmp")]


def test_a_manifest_that_cannot_be_written_exits_3(plan, monkeypatch):
    plan.change()
    with simulated_errors() as sim:
        monkeypatch.setattr(pb, "write_text_atomic", sim.side_effect(PermissionError("held")))
        code, out = plan.fields()
    assert code == 3
    assert "does not hold the new hash of" in out


# ---------------------------------------------------------------- the rest of the plan

def test_a_check_that_stops_refuses_the_call_although_another_session_lacks_a_field(plan, monkeypatch):
    real = sp.lint_spec
    del plan.files["S01-02"]["tasks"][0]["steps"][0]["text"]

    def stop(*_args, **_more):
        raise KeyError("rows")
    monkeypatch.setattr(pf, "resolve", stop)
    monkeypatch.setattr(sp, "lint_spec", lambda *args, **more: [one for one in real(*args, **more) if isinstance(one, owed.MissingField)])
    plan.refused("KeyError: 'rows'", "S01-02")


def test_a_session_waits_for_no_fields_file_of_another_one(plan):
    plan.store()
    (plan.bodies / "QZX-fields-S01-02.json").unlink()
    del plan.files["S01-02"]
    others = [line for line in (plan.bodies / ANSWERS).read_text(encoding="utf-8").splitlines() if "session[1]" in line]
    assert others
    plan.change()
    code, out = plan.fields()
    assert code == 0, out
    assert NEW_STEP in plan.text(PARSE)
    assert [line for line in (plan.bodies / ANSWERS).read_text(encoding="utf-8").splitlines() if "session[1]" in line] == others


def test_the_folder_of_a_meta_plan_is_found_from_both_paths(tmp_path, capsys):
    plan = Fields(tmp_path, capsys)
    make_meta(plan)
    plan.answer_all()
    plan.task, plan.index = plan.files["S01-01"]["tasks"]
    plan.fill()
    plan.run("build")
    assert (plan.out / "Meta-QZX" / PARSE).is_file()
    plan.change()
    larger(plan)
    code, out = plan.fields()
    assert code == 0, out
    assert NEW_STEP in plan.text(f"Meta-QZX/{PARSE}")
    assert header(plan, f"Meta-QZX/{PARSE}") > 19
    master, = (plan.out / "Meta-QZX").glob("*-Master-Plan.md")
    assert re.search(r"\*\*Write-set total:\*\* ~2\d\.", master.read_text(encoding="utf-8"))
    plan.manifest, = plan.bodies.glob("*-build-manifest.json")
    plan.out = plan.out / "Meta-QZX"
    assert plan.hashes_hold() == []
    code, out = plan.fields()
    assert (code, "changed=0" in out) == (0, True), out


def test_a_path_with_a_blank_and_an_umlaut_works(plan):
    root = plan.root.with_name("Orchard Bücher")
    plan.root.rename(root)
    plan.root, plan.bodies, plan.out = root, root / "planwise" / "bodies", root / "planwise" / "Plans" / "OrchardLedger"
    plan.spec_path, plan.config_path, plan.manifest = plan.bodies / "spec.json", root / "planwise" / "config.yaml", plan.bodies / "QZX-build-manifest.json"
    plan.change()
    code, text = plan.fields()
    assert code == 0, text
    assert NEW_STEP in plan.text(PARSE)


def test_a_plan_with_a_session_of_each_version_fills_only_the_new_one(tmp_path, capsys):
    plan = Fields(tmp_path, capsys)
    old = json.loads(json.dumps(make_spec()["sprints"][0]["sessions"][1]))
    plan.spec["sprints"][0]["sessions"].append({**old, "number": 3, "name": "OldWay", "spec_version": 1})
    plan.answer_all()
    plan.fill()
    _code, lines = plan.run("build")
    assert (plan.out / PARSE).is_file(), "\n".join(lines)
    plan.change()
    code, out = plan.fields()
    assert code == 0, out
    assert NEW_STEP in plan.text(PARSE)
    assert "changed=0" in plan.fields()[1]
    plan.refused("the session S01-03 is of version 1", session="S01-03")


def test_each_pair_of_an_orchestration_comes_back(plan):
    plan.fields()
    before = plan.text(ORCHESTRATION)
    names = re.findall(r"^<!-- from: (\S+) -->$", before, re.MULTILINE)
    assert len(names) > 10
    lines = before.split("\n")
    for name in names:
        lines[lines.index(f"<!-- from: {name} -->") + 1:lines.index(f"<!-- /from: {name} -->")] = ["changed by hand"]
    (plan.out / ORCHESTRATION).write_bytes("\n".join(lines).encode("utf-8"))
    assert plan.fields()[0] == 0
    assert plan.text(ORCHESTRATION) == before


# ---------------------------------------------------------------- the sizes and the totals at the end of the command

FILES = (MASTER, SPRINT_PLAN, SIGNOFF, ORCHESTRATION, RECOVERY, PARSE, INDEX, OTHER_ORCHESTRATION, OTHER_RECOVERY, REPORT)


@pytest.fixture
def asks_nothing(monkeypatch):
    """The planner of the sample leaves questions open, and `PLAN` waits for them."""
    monkeypatch.setattr(owed, "open_questions", lambda *_args: [])


def larger(plan, tokens=20_000):
    """Repair a field: the first task writes this many tokens, in lines as long as those of the notes in the sample. A line is longer on Windows."""
    notes = [path.read_bytes() for path in (plan.root / "docs").glob("*.md")]
    mean = sum(map(len, notes)) / sum(text.count(b"\n") for text in notes)
    plan.task["outputs"][1]["adds_bytes"] = f"{round(tokens * 2.6 / mean)} lines"


def header(plan, rel):
    return Decimal(HEADER_RE.search(plan.text(rel))[1])


def figure(plan, rel, form):
    """The one figure behind a text of a plan file."""
    found, = re.findall(rf"{form}[^\r\n]*?~([\d.]+)K", plan.text(rel))
    return Decimal(found)


def test_a_larger_output_reaches_the_four_places_in_one_call(plan):
    def shown():
        return (header(plan, PARSE), figure(plan, ORCHESTRATION, r"\*\*Total Estimated:\*\*"), figure(plan, SPRINT_PLAN, r"\| QZX-S01-01 \|"),
                figure(plan, MASTER, r"\*\*Write-set total:\*\*"))
    old, sprint = shown(), header(plan, SPRINT_PLAN)
    larger(plan)
    code, out = plan.fields()
    assert code == 0, out
    new = shown()
    for before, after in zip(old, new, strict=True):
        assert Decimal(19) < after - before < Decimal(21), (old, new)
    assert new[1] == header(plan, PARSE) + header(plan, INDEX)
    assert f"| Sonnet | ~{new[0]}K |" in plan.text(ORCHESTRATION)
    assert header(plan, SPRINT_PLAN) == new[1] + header(plan, REPORT) > sprint + 19
    assert re.search(rf"^\| Sprint-\d+ \|.*\| ~{new[3]}K \|$", plan.text(MASTER), re.MULTILINE)
    assert plan.hashes_hold() == []


@pytest.mark.parametrize("level", ["S01-01", "S01", "PLAN"])
def test_a_second_call_on_another_day_changes_no_byte(plan, monkeypatch, asks_nothing, level):
    plan.spec["sprints"][0]["purpose"] = "Build the core of the ledger with {size:S01} tokens"
    plan.task["steps"][0]["text"] = "Write the parser within {size:S01-01-01} of the window."
    larger(plan)
    monkeypatch.setattr(scaffold_render, "_today", lambda: "2031-02-03")
    for one in ("S01-01", "S01", level):
        assert plan.fields(one)[0] == 0
    before = plan.tree()
    assert "**Measured:** 2031-02-03 by" in plan.text(PARSE)
    assert f"Write the parser within ~{header(plan, PARSE):.0f}K of the window." in plan.text(PARSE)
    monkeypatch.setattr(scaffold_render, "_today", lambda: "2031-02-04")
    code, out = plan.fields(level)
    assert (code, "changed=0" in out) == (0, True), out
    assert plan.tree() == before


def test_an_edited_file_keeps_its_old_hash_when_only_its_figures_move(plan):
    plan.edit(REPORT, ("Body for S01-02-01.", "A text of a person."))
    plan.edit(SPRINT_PLAN, ("Body for S01.", "A text of a person."))
    old, before = pb.read_manifest(plan.manifest), plan.text(REPORT)
    larger(plan)
    code, out = plan.fields()
    assert code == 0, out
    assert plan.text(REPORT) != before
    assert plan.hashes_hold() == sorted([REPORT, SPRINT_PLAN])
    new = pb.read_manifest(plan.manifest)
    assert [new[rel] for rel in (REPORT, SPRINT_PLAN)] == [old[rel] for rel in (REPORT, SPRINT_PLAN)]
    assert new[MASTER] != old[MASTER]
    assert out.count("somebody edited this file") == 2


def test_a_failed_write_of_the_sizes_exits_3_and_the_next_call_finishes(plan, monkeypatch):
    larger(plan)
    before, real = {rel: plan.text(rel) for rel in FILES}, tsw.replace_retrying
    with simulated_errors() as sim:
        def held(source, target):
            if Path(target).name == Path(SPRINT_PLAN).name:
                raise sim.error(PermissionError("the file is held"))
            real(source, target)
        monkeypatch.setattr(tsw, "replace_retrying", held)
        code, out = plan.fields()
    assert (code, out.endswith("exit=3\n")) == (3, True), out
    line, = [line for line in out.splitlines() if line.startswith("FAILED: ")]
    assert "the file is held" in line and Path(PARSE).name in line and COPIES[0] in line
    assert plan.text(PARSE) != before[PARSE] and all(plan.text(rel) == before[rel] for rel in (SPRINT_PLAN, MASTER, REPORT))
    assert plan.hashes_hold() == []
    monkeypatch.setattr(tsw, "replace_retrying", real)
    assert plan.fields()[0] == 0
    assert header(plan, SPRINT_PLAN) == header(plan, PARSE) + header(plan, INDEX) + header(plan, REPORT)
    assert plan.text(MASTER) != before[MASTER]
    assert plan.hashes_hold() == []


def test_a_write_of_the_sizes_that_stops_records_what_landed(plan, monkeypatch):
    larger(plan)

    def stops(*_given, **_more):
        raise ValueError("no figure")
    monkeypatch.setattr(tsw, "write_estimates", stops)
    code, out = plan.fields()
    assert code == 3 and "ValueError: no figure" in out
    assert plan.hashes_hold() == []


def test_the_statuses_and_a_started_recovery_file_stay_beside_the_new_totals(plan, asks_nothing):
    start(plan)
    name = Path(READ_PATH).name
    plan.edit(MASTER, ("| 2 | \u23f3 NOT STARTED |", "| 1 / 2 | \U0001f504 IN PROGRESS |"),
              (f"| {name} | \u23f3 NOT STARTED | - | - |", f"| {name} | \U0001f504 IN PROGRESS | - | 2030-02-01 |"))
    plan.edit(SPRINT_PLAN, ("**Status:** PLANNED", "**Status:** IN_PROGRESS"))
    plan.edit(RECOVERY, ("## ", "Leave room for ~1K in the window.\n\n## "))
    recovery, before = (plan.out / RECOVERY).read_bytes(), {rel: plan.text(rel) for rel in (MASTER, SPRINT_PLAN, ORCHESTRATION)}
    plan.index["steps"][0]["text"] = "Leave room for {size:S01-01-01} in the window."
    larger(plan)
    code, out = plan.fields()
    assert code == 0, out
    assert (plan.out / RECOVERY).read_bytes() == recovery
    assert header(plan, PARSE) > 19  # the call names this session
    for rel, words in ((MASTER, ("| 1 / 2 | \U0001f504 IN PROGRESS |", "| \U0001f504 IN PROGRESS | - | 2030-02-01 |")), (SPRINT_PLAN, ("**Status:** IN_PROGRESS\n",)),
                       (ORCHESTRATION, ("**Status:** IN_PROGRESS\n", "**Review:** clean, 2030-01-16\n"))):
        assert plan.text(rel) != before[rel]
        assert all(word in plan.text(rel) for word in words)


@pytest.mark.parametrize("filled", [("**Session Status:** NOT_STARTED", "**Session Status:** IN_PROGRESS"), ("**Session Status:** NOT_STARTED", "**Session Status:** COMPLETE"),
                                    ("- `QZX_S01_BASE` = (the repository of this plan; pending)", "- `QZX_SERIES_BASE` = 1f56249")])
def test_a_started_session_that_the_call_does_not_name_keeps_its_figures(plan, asks_nothing, filled):
    plan.edit(OTHER_RECOVERY, filled)
    held = {rel: (plan.out / rel).read_bytes() for rel in (REPORT, OTHER_ORCHESTRATION, OTHER_RECOVERY)}
    own, row = header(plan, REPORT), "| QZX-S01-02 |"
    larger(plan)
    plan.spec["sprints"][0]["sessions"][1]["objective"] = "Report each row of the ledger"
    for level in ("S01-01", "S01", "PLAN"):
        code, out = plan.fields(level)
        assert code == 0, out
        assert {rel: (plan.out / rel).read_bytes() for rel in held} == held, level
        line = next(line for line in plan.text(SPRINT_PLAN).splitlines() if row in line)
        assert line.endswith(f"| ~{own}K |")
    assert "| Report each row of the ledger |" in line
    assert header(plan, SPRINT_PLAN) == header(plan, PARSE) + header(plan, INDEX) + own
    assert plan.fields("S01-02")[0] == 0  # the call that names it moves them
    assert header(plan, REPORT) > own + 19


def test_two_repairs_in_one_process_each_write_their_own_total(plan):
    sizes = []
    for tokens in (8_000, 18_000):
        larger(plan, tokens)
        assert plan.fields()[0] == 0
        sizes.append((header(plan, PARSE), figure(plan, ORCHESTRATION, r"\*\*Total Estimated:\*\*"), figure(plan, MASTER, r"\*\*Write-set total:\*\*")))
    for first, second in zip(*sizes, strict=True):
        assert Decimal(9) < second - first < Decimal(11), sizes


def test_a_size_in_the_prose_of_a_person_stays(plan, asks_nothing):
    plan.spec["sprints"][0]["purpose"] = "Build the core of the ledger with {size:S01} tokens"
    for level in ("S01", "PLAN"):
        assert plan.fields(level)[0] == 0
    line = "Build the core of the ledger with ~1K tokens"
    for rel in (SIGNOFF, MASTER, OTHER_RECOVERY, ORCHESTRATION):
        path = plan.out / rel
        path.write_bytes(path.read_bytes() + f"\n{line}\n".encode())
    larger(plan)
    assert plan.fields()[0] == 0
    size = f"with ~{header(plan, SPRINT_PLAN):.0f}K tokens"
    for rel in (SIGNOFF, MASTER, OTHER_RECOVERY, ORCHESTRATION):
        assert plan.text(rel).endswith(f"\n{line}\n"), rel
    assert size in between(plan.text(MASTER), "sprints")


def test_a_file_that_nobody_renders_keeps_its_sizes(plan):
    plan.spec["sprints"][0]["purpose"] = "Build the core of the ledger with {size:S01} tokens"
    plan.edit(MASTER, ("**Created:**", "**Type:** Execution Plan (scaffolded from Discovery)\n**Created:**"), ("Build the ledger core", "Build the core of the ledger with ~1K tokens"))
    given = f"{SPRINT_PLAN.rpartition('/')[0]}/QZX-S01-Execution-Input.md"
    (plan.out / given).write_text("# Input\n\n<!-- from: links -->\nBuild the core of the ledger with ~1K tokens\n<!-- /from: links -->\n", encoding="utf-8")
    before = [(plan.out / rel).read_bytes() for rel in (MASTER, given)]
    larger(plan)
    code, out = plan.fields()
    assert code == 0, out
    assert header(plan, PARSE) > 19
    assert [(plan.out / rel).read_bytes() for rel in (MASTER, given)] == before


def test_a_task_file_that_the_render_drops_keeps_its_figures(plan):
    old = plan.out / INDEX.replace("01-02-Opus", "01-07-Opus")
    old.write_bytes((plan.out / INDEX).read_bytes().replace(b"S01-01-02", b"S01-01-07").replace(b"**Estimated Tokens:** ~", b"**Estimated Tokens:** ~9"))
    before = old.read_bytes()
    larger(plan)
    assert plan.fields()[0] == 0
    assert old.read_bytes() == before
    tree = plan.tree()
    assert "changed=0" in plan.fields()[1] and plan.tree() == tree


def test_a_session_without_a_fields_copy_keeps_its_figures(plan):
    (plan.out / COPIES[1]).unlink()
    held = {rel: (plan.out / rel).read_bytes() for rel in (REPORT, OTHER_ORCHESTRATION)}
    larger(plan)
    code, out = plan.fields()
    assert code == 0, out
    assert header(plan, PARSE) > 19
    assert {rel: (plan.out / rel).read_bytes() for rel in held} == held


def test_a_total_that_nobody_can_add_up_stays_with_a_note(plan):
    plan.edit(OTHER_ORCHESTRATION, ("**Total Estimated:** ~", "**Total Estimated:** about "))
    before = between(plan.text(OTHER_ORCHESTRATION), "tasks")
    larger(plan)
    code, out = plan.fields()
    assert code == 0, out
    assert out.count(f"NOTE: {OTHER_ORCHESTRATION}: Total Estimated: line not found") == 1
    assert between(plan.text(OTHER_ORCHESTRATION), "tasks") == before


@pytest.mark.parametrize(("rel", "old", "new", "same"), [
    (PARSE, "| 12.", "| 99.", True), (PARSE, ", lines 3 to 5", ", lines 7 to 9", True), (PARSE, "(output)", "(output, by hand)", True),
    (PARSE, "| The row format", "| Another reason", False), (PARSE, "## Ledger, lines", "## Other, lines", False),
    (ORCHESTRATION, "| Sonnet | ~", "| Sonnet | ~9", True), (ORCHESTRATION, "| Sonnet | ~", "| Opus | ~", False), (ORCHESTRATION, "(Recovery)", "(Notes)", False),
    (SPRINT_PLAN, "windows, the largest ~", "windows, the largest ~9", True), (SPRINT_PLAN, "| 400 bytes |", "| 40 bytes |", False),
    (MASTER, "tokens over 3 distinct", "tokens over 4 distinct", True), (MASTER, "Body for MASTER", "Body with ~5K for MASTER", False)])
def test_which_text_is_a_figure_of_the_write_back(plan, rel, old, new, same):
    text = plan.text(rel)
    assert old in text
    assert (fc.mask_figures(text.replace(old, new, 1)) == fc.mask_figures(text)) is same


ADVICE = " \u26a0 PAGED \u226525K sonnet-tok Read it in `offset`/`limit` pages, or Grep for the section you need. For a core or to-be-edited file, consider a split or refactor."
WHOLE = ADVICE.replace("Read it in", "\u26a0 REFACTOR \u2265256 KiB Read it whole with `allow_large: true` (Claude Code v2.1.296 or later), in")
CHOICE = " Choice for this file: paged read, because One table"


@pytest.mark.parametrize(("was", "now", "stays"), [
    ("", ADVICE, True), (ADVICE, "", True), (ADVICE, WHOLE, True), ("", ADVICE + CHOICE, True), (ADVICE + CHOICE, "", True),
    (ADVICE, ADVICE + CHOICE, False), (ADVICE + CHOICE, ADVICE + CHOICE.replace("One", "Two"), False)])
def test_a_file_that_crossed_a_read_limit_keeps_its_row_and_a_new_choice_moves_it(plan, was, now, stays):
    text, purpose = plan.text(PARSE), "| The row format; check C2.1: the expected value"
    assert purpose in text
    old, new = (text.replace(purpose, purpose + more, 1) for more in (was, now))
    assert fc.keep_figures(new, old) == (old if stays else new)
    other = new.replace("| The row format", "| Another reason", 1)
    assert "| Another reason" in fc.keep_figures(other, old)
