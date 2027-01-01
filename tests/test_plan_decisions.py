#!/usr/bin/env python3
"""Tests of the decision ledger script, `plan_decisions.py`.

`test_record_*` covers what the ledger stores and lists, `test_refuse_*` the refusals,
`test_answer_*` the answers and `test_writer_*` the lock and the save. `test_search_*` covers the
checkouts of a real repository, `test_hold_*` what a gate holds, `test_apply_*`, `test_withdraw_*`
and `test_affected_*` what follows an answer, and `test_summary_*` the final message. `test_policy_*`
compares the policy section on real user gates with the script. The run and chain state files and the
plan trees come from their real writers.

Run with:  python -m pytest tests/test_plan_decisions.py -q
"""

import contextlib
import errno
import io
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import NamedTuple
from unittest import mock

import pytest

SCRIPTS = Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import atomic_replace
import auto_run
import plan_chain
import plan_decisions
import scaffold_plan as sp
from backlog_questions import parse_question_blocks
from config_loader import load_config
from simulated_error import simulated_errors
from test_plan_dependencies import ENDS, TASKS, Plan, pantry_spec

CONFIG = """project:
  name: "PantryProject"
  planwise_root: planwise
  plans_dir: Plans
  backlog_dir: Backlog
context:
  auto_run_decisions: recommend
"""
MASTER = (
    "# PNT Master Plan\n\n**Status:** IN_PROGRESS\n\n"
    "## Session Completion Tracking\n\n"
    "| Sprint | Session | Status | Summary File | Completed |\n"
    "|--------|---------|--------|--------------|-----------|\n"
    "| Sprint-01 | Session-01-Shelves | IN PROGRESS | - | - |\n"
)
MASTER_REL = "planwise/Plans/Pantry/PNT-Master-Plan.md"
CHOICES = [{"letter": "A", "text": "Oak"}, {"letter": "B", "text": "Pine"}]
CLASSES = ("money", "person-act", "person-fact", "permission", "irreversible", "accept-failure")
LEDGER_KEYS = {"schema_version", "plan", "created", "records", "history"}


def decision(**changes) -> dict:
    return {"question": "Which wood?", "choices": CHOICES, "recommended": "A", "reason": "It lasts.", **changes}


def gate(**changes) -> dict:
    return {"question": "May the run buy wood?", "gate_class": "money", "blocks": ["plan"], **changes}


def call(module, *argv) -> "tuple[int, list[str], dict]":
    """Run the `main` of a script. Returns the exit code, the text lines and the JSON object."""
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = module.main([str(arg) for arg in argv])
    lines = out.getvalue().rstrip("\n").split("\n")
    return code, lines[:-1], json.loads(lines[-1])


class Project:
    def __init__(self, root: Path, scratch: Path, plan: bool = True):
        self.root, self.scratch = root, scratch
        self.plans = root / "planwise" / "Plans"
        self.plans.mkdir(parents=True, exist_ok=True)
        (root / "planwise" / "Backlog").mkdir(exist_ok=True)
        self.config = root / "planwise" / "config.yaml"
        self.config.write_text(CONFIG, encoding="utf-8")
        if plan:
            self.add_plan()

    def add_plan(self) -> None:
        session = self.plans / "Pantry" / "Sprint-01-Build" / "Session-01-Shelves"
        session.mkdir(parents=True)
        (self.root / MASTER_REL).write_text(MASTER, encoding="utf-8")
        (session / "PNT-S01-01-Orchestration.md").write_text("# O\n\n**Status:** IN_PROGRESS\n", encoding="utf-8")

    def ledger(self, plan: str = "Pantry") -> Path:
        return self.plans / "Plan-Decisions" / f"{plan}.json"

    def read(self, plan: str = "Pantry") -> dict:
        return json.loads(self.ledger(plan).read_text(encoding="utf-8"))

    def record(self, record_id: str, plan: str = "Pantry") -> dict:
        return next(record for record in self.read(plan)["records"] if record["id"] == record_id)

    def edit(self, record_id: str, plan: str = "Pantry", **changes) -> None:
        """Set keys of a record by hand, for a state that takes several commands."""
        ledger = self.read(plan)
        next(record for record in ledger["records"] if record["id"] == record_id).update(changes)
        self.ledger(plan).write_text(json.dumps(ledger, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    def file(self, content) -> Path:
        path = self.scratch / "input.txt"
        path.write_bytes((content if isinstance(content, str) else json.dumps(content)).encode("utf-8"))
        return path

    def run(self, *argv):
        return call(plan_decisions, "--config", self.config, *argv)

    def add(self, command: str, record, plan: str = "Pantry"):
        return self.run(command, "--plan", plan, "--record-file", self.file(record))

    def assume(self, plan: str = "Pantry", **changes) -> str:
        code, _, payload = self.add("assume", decision(**changes), plan)
        assert code == 0, payload
        return payload["id"]

    def park(self, plan: str = "Pantry", **changes) -> str:
        code, _, payload = self.add("park", gate(**changes), plan)
        assert code == 0, payload
        return payload["id"]

    def answer(self, *argv, text: str = "Take it.", plan: str = "Pantry"):
        return self.run("answer", "--plan", plan, "--text-file", self.file(text), *argv)

    def answered(self, *argv, **options) -> dict:
        code, _, payload = self.answer(*argv, **options)
        assert code == 0, payload
        return payload

    def entries(self, *argv) -> "list[dict]":
        code, lines, payload = self.run("list", "--json", *argv)
        assert (code, lines) == (0, []), payload
        return payload["questions"]

    def start_run(self) -> str:
        home = self.scratch / "home"
        home.mkdir(exist_ok=True)
        with mock.patch.object(Path, "home", return_value=home):
            code, _, payload = call(auto_run, "--config", self.config, "--init", "--plan", MASTER_REL)
        assert code == 0, payload
        return payload["run"]

    def start_chain(self, *argv) -> str:
        code, _, payload = call(plan_chain, "--config", self.config, "--init", "--input", "prompt",
                                "--mode", "unattended", *argv)
        assert code == 0, payload
        return payload["run"]

    def refused(self, act, *needles: str, code: int = 1, plan: str = "Pantry") -> None:
        """`act` is refused, its message holds each of `needles`, and the ledger keeps its bytes."""
        before = self.ledger(plan).read_bytes()
        found, _, payload = act()
        assert found == code, payload
        for needle in needles:
            assert needle in payload["error"]
        assert self.ledger(plan).read_bytes() == before
        assert [path.name for path in self.ledger(plan).parent.iterdir()] == [f"{plan}.json"]


@pytest.fixture
def project(tmp_path):
    return Project(tmp_path / "project", tmp_path)


@pytest.mark.parametrize("name", ["Pantry", "Pantry Shelves", "v1.2", "F" * 41])
def test_is_plan_name_takes_a_folder_name(name):
    assert plan_decisions.is_plan_name(name) is True


@pytest.mark.parametrize("name", ["", " ", ".", "..", " Pantry", "Pantry ", "Pantry.", "a/Pantry", "a\\Pantry", "Pan:try",
                                  "Pan*try", "Pan\ntry"])
def test_is_plan_name_refuses_what_no_folder_can_have(name):
    assert plan_decisions.is_plan_name(name) is False


READ_AS_ANOTHER_FORM = ["Notes.md", "NOTES.MD", "Data.json", "20261230-120000", "20261230-120000-2"]


@pytest.mark.parametrize("name", READ_AS_ANOTHER_FORM)
def test_is_plan_name_refuses_what_the_plan_flag_reads_as_another_form(name):
    assert plan_decisions.is_plan_name(name) is False


@pytest.mark.parametrize("name", READ_AS_ANOTHER_FORM)
def test_an_existing_plan_with_such_a_name_is_reached_by_its_master_plan(project, name):
    master = project.plans / name / "PNT-Master-Plan.md"
    master.parent.mkdir()
    master.write_text(MASTER, encoding="utf-8")
    assert plan_decisions.resolve_plan(load_config(config_path=project.config), str(master)).plan == name


# ------------------------------------------------------------------ the records


def test_record_assume_writes_the_ledger(project):
    first = project.assume(question="Which room?")
    given = decision(evidence="shelf.md:4", context="Two walls.", effect="It sets the wood.",
                     source={"run": None, "where": "PNT-S01-01", "task": "PNT-S01-01-02"}, based_on=[first],
                     used_by=["PNT-S01-01-03"], refused_tool_call=False)
    code, lines, payload = project.add("assume", given)
    assert (code, payload["id"], payload["kind"], payload["status"]) == (0, "D2", "assumed", "assumed")
    assert any("D2" in line for line in lines)
    ledger = project.read()
    assert set(ledger) == LEDGER_KEYS
    assert (ledger["schema_version"], ledger["plan"]) == (1, "Pantry")
    record = ledger["records"][1]
    assert set(record) == set(plan_decisions.RECORD_KEYS)
    del given["refused_tool_call"]
    assert {key: record[key] for key in given} == given
    empty = {"gate_class": None, "blocks": [], "dependents": [], "held_paths": [], "answer": None, "applied": None,
             "reason_withdrawn": None}
    assert {key: record[key] for key in empty} == empty


def test_record_ids_count_up_and_none_is_used_twice(project):
    assert [project.assume(), project.park(), project.assume()] == ["D1", "D2", "D3"]
    project.edit("D3", status="withdrawn")
    assert project.assume() == "D4"


def test_record_question_comes_back_unchanged(project):
    question = 'Take "oak" | \'pine\'?\n  The Küche needs → wood.'
    project.assume(question=question)
    assert project.record("D1")["question"] == question
    assert project.entries("--plan", "Pantry")[0]["question"] == question


def test_record_each_form_of_plan_gives_one_ledger(tmp_path):
    project = Project(tmp_path / "project", tmp_path, plan=False)
    chain = project.start_chain("--plan-name", "Pantry", "--abbrev", "PNT")
    project.add_plan()
    run = project.start_run()
    project.assume()
    expected = project.entries("--plan", "Pantry")
    assert len(expected) == 1
    for form in (MASTER_REL, project.root / MASTER_REL, run, chain, project.ledger()):
        assert project.entries("--plan", form) == expected, form
        assert project.assume(plan=str(form))
        expected = project.entries("--plan", "Pantry")
    assert [entry["id"] for entry in expected] == ["D1", "D2", "D3", "D4", "D5", "D6"]
    assert [path.name for path in project.ledger().parent.iterdir()] == ["Pantry.json"]


def test_record_chain_id_of_a_chain_that_recorded_its_master_plan_alone(tmp_path):
    project = Project(tmp_path / "project", tmp_path, plan=False)
    chain = project.start_chain()
    project.add_plan()
    design = project.file("# Design\n")
    code, _, payload = call(plan_chain, "--config", project.config, "--boundary", "--run", chain, "--stage", "design",
                            "--plan", MASTER_REL, "--design", design)
    assert code == 0, payload
    state = json.loads((project.plans / "Plan-Chains" / f"{chain}.json").read_text(encoding="utf-8"))
    assert (state["plan"], state["plan_name"]) == (MASTER_REL, None)
    project.assume()
    assert project.entries("--plan", chain) == project.entries("--plan", "Pantry")


def _same_second(tmp_path, chain_plan: "str | None") -> "tuple[Project, str]":
    """A run of the plan Pantry and a chain of `chain_plan` that share one id."""
    project = Project(tmp_path / "project", tmp_path, plan=False)
    chain = project.start_chain(*(("--plan-name", chain_plan, "--abbrev", "PNT") if chain_plan else ()))
    project.add_plan()
    run = project.start_run()
    chains = project.plans / "Plan-Chains"
    (chains / f"{chain}.json").replace(chains / f"{run}.json")
    return project, run


@pytest.mark.parametrize("chain_plan", ["Pantry", None])
def test_record_shared_id_of_a_run_and_a_chain_of_one_plan(tmp_path, chain_plan):
    project, run = _same_second(tmp_path, chain_plan)
    assert project.assume(plan=run) == "D1"
    assert project.read()["plan"] == "Pantry"


def _git(folder: Path, *argv) -> None:
    subprocess.run(["git", "-C", str(folder), "-c", "user.name=t", "-c", "user.email=t@t", *map(str, argv)],
                   check=True, capture_output=True)


def _head(project) -> str:
    return subprocess.run(["git", "-C", str(project.root), "rev-parse", "HEAD"], check=True, capture_output=True,
                          text=True).stdout.strip()


def test_record_new_ledger_lands_beside_the_state_file_of_its_run(project):
    _git(project.root, "init", "-q")
    _git(project.root, "add", "-A")
    _git(project.root, "commit", "-q", "-m", "start")
    linked = project.root / ".claude" / "worktrees" / "w1"
    _git(project.root, "worktree", "add", "-q", linked)
    run = project.start_run()
    peer = Project(linked, project.scratch, plan=False)
    # Without a run the new ledger stays in the linked checkout.
    assert peer.assume(plan="Attic") == "D1"
    assert peer.ledger("Attic").is_file()
    peer.assume(source={"run": run})
    assert project.ledger().is_file()
    assert not peer.ledger().exists()
    # The ledger that exists wins from now on, and `--plan <run id>` alone finds the folder too.
    assert peer.assume() == "D2"
    project.ledger().unlink()
    assert peer.assume(plan=run) == "D1"
    assert project.ledger().is_file()
    assert not peer.ledger().exists()


def test_record_file_on_standard_input(project, monkeypatch):
    def typed(text: str) -> None:
        monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(text.encode("utf-8")), encoding="ascii"))

    typed(json.dumps(decision(question="Küche?"), ensure_ascii=False))
    assert project.run("assume", "--plan", "Pantry", "--record-file", "-")[0] == 0
    assert project.record("D1")["question"] == "Küche?"
    typed("Jawohl, schön.")
    assert project.run("answer", "--plan", "Pantry", "--id", "D1", "--text-file", "-")[0] == 0
    assert project.record("D1")["answer"]["text"] == "Jawohl, schön."


def test_record_list_chooses_ledgers_and_records(project):
    kinds = {}
    for status in ("assumed", "confirmed", "overturned", "stale", "withdrawn"):
        kinds[project.assume()] = status
    for status in ("open", "answered", "rejected", "withdrawn"):
        kinds[project.park()] = status
    for record_id, status in kinds.items():
        project.edit(record_id, status=status)
    assert {entry["id"]: entry["status"] for entry in project.entries("--plan", "Pantry")} == kinds
    _, lines, _ = project.run("list", "--plan", "Pantry")
    for record_id, status in kinds.items():
        assert any(re.match(rf"{record_id} (gate \(money\)|decision) {status}: ", line) for line in lines)
    waiting = {record_id for record_id, status in kinds.items() if status in ("assumed", "stale", "open")}
    assert {entry["id"] for entry in project.entries("--plan", "Pantry", "--open")} == waiting

    project.assume(plan="Attic")
    project.answered("--id", "D1", "--letter", "A", plan="Attic")
    assert {entry["plan"] for entry in project.entries()} == {"Pantry"}
    assert len(project.entries()) == len(kinds)
    assert [entry["status"] for entry in project.entries("--plan", "Attic")] == ["confirmed"]


def test_record_list_names_a_ledger_with_an_answer_not_applied(project):
    project.park(plan="Attic")
    project.answered("--id", "D1", plan="Attic")
    project.assume(plan="Cellar")
    project.answered("--id", "D1", "--letter", "B", plan="Cellar")
    project.park(plan="Garage")
    project.answered("--id", "D1", "--reject", plan="Garage")
    assert {entry["plan"]: entry["status"] for entry in project.entries()} == {
        "Attic": "answered", "Cellar": "overturned", "Garage": "rejected"}
    assert project.entries("--open") == []
    # Once applied, nothing is due any more.
    project.edit("D1", plan="Attic", applied={"where": "PNT-S01-01", "at": "2030-01-15T10:00:00+00:00"})
    assert {entry["plan"] for entry in project.entries()} == {"Cellar", "Garage"}


def test_record_list_gives_each_answer_word_for_word(project):
    refusal, change = 'No, "oak" | costs too much.\n\n  Wait for März.', "Take pine.\nIt is lighter."
    project.park()
    project.assume()
    project.park(question="Who signs?", gate_class="person-act")
    project.answered("--id", "D1", "--reject", text=refusal)
    project.answered("--id", "D2", text=change)
    entries = {entry["id"]: entry for entry in project.entries("--plan", "Pantry")}
    _, lines, _ = project.run("list", "--plan", "Pantry")
    text = "\n".join(lines)
    for record_id, words in (("D1", refusal), ("D2", change)):
        date = project.record(record_id)["answer"]["date"]
        assert re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", date)
        assert entries[record_id]["answer"] == {"date": date, "text": words, "letter": None}
        block = "\n".join([f"answer of {date}, not applied:", *(f"  | {line}" for line in words.split("\n"))])
        assert block in text
    assert entries["D3"]["answer"] is None
    assert [entry["id"] for entry in project.entries("--plan", "Pantry", "--open")] == ["D3"]


def test_record_list_entry_holds_the_keys_of_a_question_block(project):
    block = ("### Q1. Which wood?\nThe room is dry.\nOptions: (A) Oak (B) Pine\nRecommendation: A. It lasts.\n"
             "Evidence: shelf.md:4\n")
    parsed = parse_question_blocks(block)[0]
    assert len(parsed) == 9
    same = {"evidence": "shelf.md:4", "context": "The room is dry."}
    assert project.assume(plan="Attic", **same) == "D1"
    project.park(plan="Attic", choices=CHOICES)
    project.park(plan="Attic", blocks=[])
    entries = project.entries("--plan", "Attic")
    assert {key: entries[0][key] for key in parsed} == parsed
    extra = {"plan", "ledger", "id", "kind", "status", "gate_class", "effect", "used_by", "based_on", "blocks",
             "dependents", "answer", "applied"}
    for entry in entries:
        assert set(parsed) | extra <= set(entry)
        assert (entry["dependents"], entry["applied"]) == ([], None)
    _, lines, _ = project.run("list", "--plan", "Attic")
    assert [line for line in lines if line.startswith("waits")] == ["waits: plan", "waits: nothing"]
    assert next(n for n, line in enumerate(lines) if line.startswith("waits")) > next(
        n for n, line in enumerate(lines) if line.startswith("D2 "))
    # A stored list of dependents goes before the blocks.
    project.edit("D2", plan="Attic", dependents=["PNT-S01-01-02", "PNT-S01-02"])
    assert "waits: PNT-S01-01-02, PNT-S01-02" in project.run("list", "--plan", "Attic")[1]


def test_record_list_entry_holds_based_on(project):
    project.assume()
    project.assume()
    project.assume(based_on=["D1", "D2"])
    assert [entry["based_on"] for entry in project.entries("--plan", "Pantry")] == [[], [], ["D1", "D2"]]


@pytest.mark.parametrize("command, make", [("assume", decision), ("park", gate)])
def test_record_based_on_a_decision_that_no_longer_stands_gets_a_note(project, command, make):
    project.assume()                    # D1, overturned below
    project.assume()                    # D2, withdrawn
    project.assume(based_on=["D1"])     # D3, stale through D1
    project.assume()                    # D4 stands
    project.answered("--id", "D1", "--letter", "B")
    _withdraw(project, "D2")
    assert project.record("D3")["status"] == "stale"

    def notes(*based_on) -> "list[str]":
        code, lines, payload = project.add(command, make(based_on=list(based_on)))
        assert (code, project.record(payload["id"])["based_on"]) == (0, list(based_on))
        assert [line for line in lines if line.startswith("note: ")] == payload["notes"]
        return payload["notes"]

    (note,) = notes("D1", "D2", "D3", "D4", "D1")
    for words in ("D1 (overturned), D2 (withdrawn)", "replaced", "list --plan Pantry"):
        assert words in note
    assert not re.search(r"D[34]", note)
    (note,) = notes("D2")
    assert "D2 (withdrawn)" in note
    assert "replaced" not in note
    assert notes("D3", "D4") == []


def test_record_history_row_holds_the_question(project):
    project.assume(question="Which wood?")
    project.assume(question="Which nail?")
    rows = project.read()["history"]
    assert [(row["id"], row["detail"]) for row in rows] == [("D1", "Which wood?"), ("D2", "Which nail?")]
    assert all(set(row) == {"at", "event", "id", "detail"} for row in rows)


def test_record_missing_ledger_lists_nothing(project):
    assert project.entries() == []
    assert project.entries("--plan", "Pantry") == []
    assert project.run("list")[0] == 0
    assert not project.ledger().parent.exists()


def test_record_plan_without_a_folder_gets_a_note(project):
    code, lines, _ = project.add("assume", decision(), plan="Attic")
    assert code == 0
    assert lines[0].startswith("note: ")
    assert "Attic" in lines[0]
    assert not any(line.startswith("note: ") for line in project.add("assume", decision())[1])


# ------------------------------------------------------------------ the refusals


@pytest.fixture
def held(project):
    """A project whose ledger holds one record, so a refusal has bytes to keep."""
    project.assume()
    return project


def test_refuse_assume_with_a_gate_class(held):
    assert plan_decisions.GATE_CLASSES == CLASSES
    for name in CLASSES:
        held.refused(lambda name=name: held.add("assume", decision(gate_class=name)), "gate_class", "park")
    held.refused(lambda: held.add("assume", decision(blocks=[])), "blocks")
    held.refused(lambda: held.add("assume", decision(held_paths=[])), "held_paths")


def test_refuse_assume_of_a_refused_tool_call(held):
    held.refused(lambda: held.add("assume", decision(refused_tool_call=True)),
                 "refused tool call stays with the user", "park", "permission")


def test_refuse_assume_without_a_listed_recommendation(held):
    record = decision()
    del record["recommended"]
    held.refused(lambda: held.add("assume", record), "recommended")
    held.refused(lambda: held.add("assume", decision(recommended="C")), "recommended")


@pytest.mark.parametrize("empty", ["", " \n "])
@pytest.mark.parametrize("keys", [{}, {"choices": []}])
def test_record_park_reads_an_empty_recommendation_without_choices_as_absent(project, empty, keys):
    project.park(**keys)
    project.park(recommended=empty, **keys)
    absent, given = project.record("D1"), project.record("D2")
    assert given["recommended"] is None
    assert {**given, "id": "D1", "at": absent["at"]} == absent


@pytest.mark.parametrize("empty", ["", " \n "])
def test_refuse_an_empty_recommendation_beside_choices_or_in_assume(held, empty):
    held.refused(lambda: held.add("park", gate(choices=CHOICES, recommended=empty)), "recommended")
    held.refused(lambda: held.add("assume", decision(recommended=empty)), "recommended")
    held.refused(lambda: held.add("assume", decision(choices=[], recommended=empty)), "recommended")


def test_refuse_park_with_a_recommendation_that_names_no_choice(held):
    for value in ("A", "none", 0, False, []):
        held.refused(lambda value=value: held.add("park", gate(recommended=value)), "recommended")


def test_refuse_park_without_a_known_class(held):
    record = gate()
    del record["gate_class"]
    held.refused(lambda: held.add("park", record), "gate_class")
    held.refused(lambda: held.add("park", gate(gate_class="weather")), "gate_class", "weather")


def test_refuse_park_of_a_refused_tool_call_under_another_class(held):
    held.refused(lambda: held.add("park", gate(refused_tool_call=True)), "refused_tool_call", "permission")
    assert held.park(refused_tool_call=True, gate_class="permission") == "D2"


def test_refuse_park_without_blocks(held):
    record = gate()
    del record["blocks"]
    held.refused(lambda: held.add("park", record), "blocks")
    code, lines, payload = held.add("park", gate(blocks=[]))
    assert (code, payload["blocks"]) == (0, [])
    assert "blocks nothing" in lines[-1]


def test_refuse_park_at_session_end_without_a_session(held):
    held.refused(lambda: held.add("park", gate(blocks=["session end"])), "source.where")
    held.refused(lambda: held.add("park", gate(blocks=["session end"], source={"where": "review"})), "source.where")
    held.refused(lambda: held.add("park", gate(held_paths=["docs/a.md"])), "held_paths")
    held.park(blocks=["session end"], source={"where": "PNT-S01-01"}, held_paths=["docs/a.md"])
    assert held.record("D2")["held_paths"] == ["docs/a.md"]


def test_refuse_park_with_a_block_of_no_known_form(held):
    for block in ("Sprint-01", "PNT", "PNT-S01", "the plan", "PNT-S01-01-Orchestration", "PNT-S01-01, PNT-S01-02",
                  "after PNT-S01-01"):
        held.refused(lambda block=block: held.add("park", gate(blocks=["plan", block])), "blocks", block)
        code, _, payload = held.add("park", gate(blocks=["plan", block]), plan="Attic")   # it is not built
        assert (code, held.ledger("Attic").exists()) == (1, False)
        assert repr(block) in payload["error"]
    # A plan that is not built takes every block of a known form.
    forms = ["PNT-S01-01-02", "PNT-S01-02", "META-PNT-S01-01", "plan"]
    code, _, payload = held.add("park", gate(blocks=forms), plan="Attic")
    assert (code, payload["blocks"]) == (0, forms)


@pytest.mark.parametrize("command, make", [("assume", decision), ("park", gate)])
def test_refuse_based_on_an_unknown_id(held, command, make):
    held.refused(lambda: held.add(command, make(based_on=["D1", "D7"])), "based_on", "D7")


@pytest.mark.parametrize("command, make", [("assume", decision), ("park", gate)])
def test_refuse_two_choices_of_one_letter(held, command, make):
    double = [*CHOICES, {"letter": "A", "text": "Ash"}]
    held.refused(lambda: held.add(command, make(choices=double)), "choices", "A")


@pytest.mark.parametrize("command, make", [("assume", decision), ("park", gate)])
def test_refuse_a_missing_or_empty_question(held, command, make):
    record = make()
    del record["question"]
    held.refused(lambda: held.add(command, record), "question")
    for empty in ("", " \n "):
        held.refused(lambda empty=empty: held.add(command, make(question=empty)), "question")


@pytest.mark.parametrize("command, make", [("assume", decision), ("park", gate)])
def test_refuse_a_record_file_of_another_shape(held, command, make):
    held.refused(lambda: held.add(command, make(colour="red")), "colour")
    for text in ("[1]", "no json", '"text"', ""):
        held.refused(lambda text=text: held.add(command, text), "record file")
    held.refused(lambda: held.run(command, "--plan", "Pantry", "--record-file", held.scratch / "gone.json"),
                 "--record-file")


def test_refuse_an_unknown_flag(held):
    held.refused(lambda: held.run("list", "--colour"), "--colour")
    held.refused(lambda: held.run("assume", "--plan", "Pantry", "--record", held.file(decision())), "record")


def test_refuse_an_unreadable_ledger(held):
    good = held.read()
    lacking = {key: value for key, value in good.items() if key != "history"}
    for content in ("no json", "[]", json.dumps({**good, "schema_version": 2}), json.dumps(lacking)):
        held.ledger().write_text(content, encoding="utf-8")
        for act in (lambda: held.add("assume", decision()), lambda: held.add("park", gate()),
                    lambda: held.answer("--id", "D1"), lambda: held.run("list", "--plan", "Pantry"),
                    lambda: held.run("list")):
            held.refused(act, "Pantry.json", code=2)


def test_refuse_a_plan_value_that_names_no_ledger(held):
    for value in ("../Pantry", "a/b", "a\\b", "20300115-101500", "planwise/Plans/Pantry/Gone-Master-Plan.md"):
        held.refused(lambda value=value: held.add("assume", decision(), plan=value), "--plan")
    chain = held.start_chain()
    held.refused(lambda: held.add("assume", decision(), plan=chain), "pass the plan name")


def test_refuse_a_shared_id_of_a_run_and_a_chain_of_two_plans(tmp_path):
    project, run = _same_second(tmp_path, "Larder")
    project.assume()
    project.refused(lambda: project.add("assume", decision(), plan=run), run, "pass the plan name")


def test_refuse_a_config_that_does_not_load(held):
    code, lines, payload = call(plan_decisions, "--config", held.scratch / "gone.yaml", "list")
    assert (code, len(lines)) == (1, 1)
    assert "config" in payload["error"]


def test_refuse_leaves_no_folder_behind(project):
    assert project.add("assume", decision(based_on=["D1"]))[0] == 1
    assert project.answer("--id", "D1")[0] == 1
    assert not project.ledger().parent.exists()


# ------------------------------------------------------------------ the answers


def test_answer_comes_back_as_typed(project):
    project.park()
    words = 'Yes, "oak" | but\n  only für 20 €.'
    project.answered("--id", "D1", text=f"\n{words}\n")
    answer = project.record("D1")["answer"]
    assert answer["text"] == words
    assert answer["date"] == time.strftime("%Y-%m-%d") or answer["date"] in project.read()["history"][-1]["at"]
    assert words in project.read()["history"][-1]["detail"]


def test_answer_keeps_the_letter(project):
    project.assume()
    project.assume()
    project.assume()
    project.park(choices=CHOICES)
    project.answered("--id", "D1", "--letter", "b", text="Pine then.")
    project.answered("--id", "D2", text="Neither.")
    project.answered("--keep", "D3", text="Fine.")
    project.answered("--id", "D4", "--letter", "A", text="Buy.")
    expected = {"D1": ("Pine then.", "B"), "D2": ("Neither.", None), "D3": ("Fine.", None), "D4": ("Buy.", "A")}
    for entry in project.entries("--plan", "Pantry"):
        text, letter = expected[entry["id"]]
        date = project.record(entry["id"])["answer"]["date"]
        assert project.record(entry["id"])["answer"] == {"date": date, "text": text, "letter": letter}
        assert entry["answer"] == {"date": date, "text": text, "letter": letter}
    _, lines, _ = project.run("list", "--plan", "Pantry")
    assert [line for line in lines if line.startswith("answer of ")] == [
        f"answer of {date}, choice B, not applied:", f"answer of {date}, not applied:", f"answer of {date}:",
        f"answer of {date}, choice A, not applied:"]


def test_answer_gives_a_gate_its_status(project):
    project.park()
    project.park()
    assert project.answered("--id", "D1")["answered"] == [{"id": "D1", "kind": "gate", "status": "answered"}]
    project.answered("--id", "D2", "--reject")
    assert [record["status"] for record in project.read()["records"]] == ["answered", "rejected"]


def test_answer_confirms_or_overturns_a_decision(project):
    for _ in range(3):
        project.assume()
    project.answered("--id", "D1", "--letter", "A")
    project.answered("--id", "D2", "--letter", "B")
    project.answered("--id", "D3", text="Use A, but later.")
    assert [record["status"] for record in project.read()["records"]] == ["confirmed", "overturned", "overturned"]


def test_answer_overturn_makes_the_decisions_behind_it_stale(project):
    project.assume()                    # D1, overturned below
    project.assume(based_on=["D1"])     # D2
    project.assume(based_on=["D2"])     # D3, the second level
    project.assume()                    # D4 rests on nothing
    project.assume(based_on=["D1"])     # D5, withdrawn
    project.park(based_on=["D2"])       # D6, a gate
    project.answered("--id", "D2", "--letter", "A")
    project.edit("D5", status="withdrawn")
    code, lines, payload = project.answer("--id", "D1", "--letter", "B")
    assert (code, payload["stale"], payload["keeps_status"]) == (0, ["D2", "D3"], ["D6"])
    assert [record["status"] for record in project.read()["records"]] == [
        "overturned", "stale", "stale", "assumed", "withdrawn", "open"]
    assert project.record("D1")["recommended"] == "A"
    assert project.record("D1")["choices"] == CHOICES
    assert len([line for line in lines if "D6" in line and "keeps its status" in line]) == 1
    # A stale decision can be answered again.
    project.answered("--id", "D3", "--letter", "A")
    assert project.record("D3")["status"] == "confirmed"


def test_answer_overturn_keeps_the_status_of_an_applied_decision(project):
    applied = {"where": "PNT-S01-01", "at": "2030-01-15T10:00:00+00:00"}
    project.assume()
    project.assume(based_on=["D1"])     # D2, applied
    project.assume(based_on=["D2"])     # D3, behind the applied one
    project.park(based_on=["D1"])       # D4
    project.answered("--id", "D2", "--letter", "A")
    project.edit("D2", applied=applied)
    rows = len(project.read()["history"])
    code, lines, payload = project.answer("--id", "D1", "--letter", "B")
    assert (code, payload["stale"], payload["keeps_status"]) == (0, ["D3"], ["D2", "D4"])
    assert "gates" not in payload
    assert [record["status"] for record in project.read()["records"]] == ["overturned", "confirmed", "stale", "open"]
    assert project.record("D2")["applied"] == applied
    assert [line for line in lines if "keeps its status" in line] == ["rests on D1 and keeps its status: D2, D4"]
    assert [row["id"] for row in project.read()["history"][rows:]] == ["D1", "D3"]


@pytest.mark.parametrize("order", [("D1", "D2"), ("D2", "D1")])
def test_answer_overturn_keeps_an_answer_that_is_still_due(project, order):
    project.assume()
    project.assume(based_on=["D1"])     # D2, overturned as well
    project.assume(based_on=["D2"])     # D3, confirmed, behind both
    project.assume(based_on=["D1"])     # D4, still assumed
    project.answered("--id", "D3", "--letter", "A")
    for record_id in order:
        payload = project.answered("--id", record_id, "--letter", "B", text=f"Pine for {record_id}.")
        if record_id == "D1":
            assert ("D2" in payload["keeps_status"]) == (order[0] == "D2")
    assert [record["status"] for record in project.read()["records"]] == ["overturned", "overturned", "stale", "stale"]
    due = plan_decisions.pending_answers(_ledger(project))
    assert [(record["id"], record["answer"]["text"]) for record in due] == [
        ("D1", "Pine for D1."), ("D2", "Pine for D2.")]
    lines = project.run("list", "--plan", "Pantry")[1]
    assert len([line for line in lines if "not applied" in line]) == 2


def test_answer_keep_confirms_all_or_none(project):
    project.assume()
    project.assume()
    project.park()
    project.refused(lambda: project.answer("--keep", "D1,D2,D3"), "D3")
    project.refused(lambda: project.answer("--keep", "D1,D9"), "D9")
    assert project.answered("--keep", "D1, D2", text="Both fine.")["stale"] == []
    records = project.read()["records"]
    assert [record["status"] for record in records] == ["confirmed", "confirmed", "open"]
    assert [record["answer"]["text"] for record in records[:2]] == ["Both fine."] * 2


def test_answer_second_time(project):
    project.park()
    project.answered("--id", "D1")
    project.refused(lambda: project.answer("--id", "D1"), "D1", "answered")
    project.assume()
    project.answered("--id", "D2", "--letter", "A", text="First words.")
    project.answered("--id", "D2", "--letter", "B", text="Second words.")
    assert (project.record("D2")["status"], project.record("D2")["answer"]["text"]) == ("overturned", "Second words.")
    details = " ".join(row["detail"] for row in project.read()["history"] if row["id"] == "D2")
    assert "First words." in details
    assert "Second words." in details
    project.edit("D2", applied={"where": "PNT-S01-01", "at": "2030-01-15T10:00:00+00:00"})
    project.refused(lambda: project.answer("--id", "D2", "--letter", "A"), "D2", "applied")
    project.refused(lambda: project.answer("--keep", "D2"), "D2", "applied")


def test_answer_refuses_an_unlisted_letter(project):
    project.park(choices=CHOICES)
    project.assume()
    project.park()
    for record_id in ("D1", "D2", "D3"):
        project.refused(lambda record_id=record_id: project.answer("--id", record_id, "--letter", "C"), "--letter")


def test_answer_refuses_reject_on_a_decision(project):
    project.assume()
    project.refused(lambda: project.answer("--id", "D1", "--reject"), "--reject")


def test_answer_refuses_a_closed_record(project):
    project.park()
    project.park()
    project.assume()
    project.answered("--id", "D1", "--reject")
    project.edit("D2", status="withdrawn")
    project.edit("D3", status="withdrawn")
    project.refused(lambda: project.answer("--id", "D1"), "rejected")
    project.refused(lambda: project.answer("--id", "D2"), "withdrawn")
    project.refused(lambda: project.answer("--id", "D3", "--letter", "A"), "withdrawn")


def test_answer_refuses_a_text_that_breaks_a_section(project):
    project.assume()
    for text in ("", "# Title\nwords", "one\n\n---\n\ntwo", "```\nopen"):
        project.refused(lambda text=text: project.answer("--id", "D1", text=text), "answer text")


def test_answer_refuses_flags_that_do_not_fit(project):
    project.assume()
    for flags in ((), ("--id", "D1", "--keep", "D1"), ("--keep", "D1", "--letter", "A"), ("--keep", "D1", "--reject"),
                  ("--id", "D1", "--letter", "A", "--reject")):
        project.refused(lambda flags=flags: project.answer(*flags), "usage error")
    project.refused(lambda: project.answer("--id", "D9"), "D9")
    project.refused(lambda: project.answer("--id", "wood"), "wood")


# ------------------------------------------------------------------ the writers

# Each writer waits for the file `go`, so both start together. The pause before each save widens the
# gap between a read and its save, so two writers without a lock lose a record every time.
WRITER = """
import sys, time
from pathlib import Path
scripts, config, record, ready, go = sys.argv[1:]
sys.path.insert(0, scripts)
import plan_decisions
save = plan_decisions._save
def slow_save(path, ledger):
    time.sleep(0.03)
    save(path, ledger)
plan_decisions._save = slow_save
plan_decisions.LOCK_WAIT = 60
Path(ready).touch()
while not Path(go).exists():
    time.sleep(0.01)
codes = [plan_decisions.main(["--config", config, "park", "--plan", "Pantry", "--record-file", record]) for _ in range(5)]
sys.exit(max(codes))
"""
HOLDER = """
import os, sys, time
sys.path.insert(0, sys.argv[1])
from file_lock import try_lock
handle = os.open(sys.argv[2], os.O_CREAT | os.O_RDWR, 0o666)
print("held" if try_lock(handle) else "free", flush=True)
time.sleep(120)
"""


def _child(source: str, *argv, **options) -> subprocess.Popen:
    return subprocess.Popen([sys.executable, "-B", "-c", source, *map(str, argv)], text=True, encoding="utf-8",
                            env=dict(os.environ, PYTHONIOENCODING="utf-8"), **options)


def _git_lock(project) -> Path:
    """The lock file of the ledger Pantry in a repository, as `project` of the main checkout has it."""
    return project.root / ".git" / "planwise-decisions-Pantry.lock"


@contextlib.contextmanager
def _lock_holder(project):
    """A real process that holds the lock of the ledger. In a repository, `project` is the main checkout."""
    lock = _git_lock(project)
    if not lock.parent.is_dir():
        lock = project.ledger().with_name("Pantry.json.lock")
        lock.parent.mkdir(exist_ok=True)
    child = _child(HOLDER, SCRIPTS, lock, stdout=subprocess.PIPE)
    try:
        assert child.stdout.readline().strip() == "held"
        yield child, lock
    finally:
        child.kill()
        child.wait()
        child.stdout.close()


def _write_at_once(record: Path, *projects) -> None:
    """One writer for each of `projects`, started together. Each one parks five records."""
    scratch = record.parent
    go, ready = scratch / "go", [scratch / f"ready-{number}" for number, _ in enumerate(projects)]
    children = [_child(WRITER, SCRIPTS, project.config, record, path, go, stdout=subprocess.PIPE,
                       stderr=subprocess.STDOUT) for project, path in zip(projects, ready, strict=True)]
    try:
        deadline = time.monotonic() + 60
        while not all(path.exists() for path in ready) and time.monotonic() < deadline:
            time.sleep(0.01)
        go.touch()
        outputs = [child.communicate(timeout=120)[0] for child in children]
    finally:
        for child in children:
            child.kill()
            child.wait()
    assert [child.returncode for child in children] == [0] * len(children), outputs


def test_writer_two_processes_lose_no_record(project):
    _write_at_once(project.file(gate()), project, project)
    ledger = project.read()
    assert sorted(int(entry["id"][1:]) for entry in ledger["records"]) == list(range(1, 11))
    assert len(ledger["history"]) == 10
    assert [path.name for path in project.ledger().parent.iterdir()] == ["Pantry.json"]


def _one_history(repo, count: int) -> None:
    """Every checkout finds one ledger with `count` records, and no lock file is left."""
    for project in repo:
        (ledger,) = _find(project, "Pantry")
        assert [record["id"] for record in ledger.data["records"]] == [f"D{number}" for number in range(1, count + 1)]
        assert len(ledger.data["history"]) == count
        assert list(project.plans.glob("Plan-Decisions/*.lock")) == []
    assert list((repo.main.root / ".git").rglob("planwise*")) == []


def test_writer_two_worktrees_with_no_ledger_make_one_history(repo):
    _write_at_once(repo.main.file(gate()), repo.linked, repo.second)
    _one_history(repo, 10)
    assert [project.ledger().exists() for project in repo].count(True) == 1


def test_writer_two_worktrees_with_one_committed_copy_keep_one_history(own_repo):
    main, linked, second = own_repo
    main.assume()
    _git(main.root, "add", "-A")
    _git(main.root, "commit", "-q", "-m", "ledger")
    for project in (linked, second):
        _git(project.root, "merge", "-q", "--ff-only", _head(main))
        assert project.ledger().is_file()
    _write_at_once(main.file(gate()), linked, second)
    _one_history(own_repo, 11)


def test_writer_waits_for_the_lock_of_the_main_checkout(repo, monkeypatch):
    repo.linked.assume()
    before = repo.linked.ledger().read_bytes()
    assert not repo.main.ledger().parent.exists()
    monkeypatch.setattr(plan_decisions, "LOCK_WAIT", 0.2)
    with _lock_holder(repo.main) as (_, lock):
        for project in repo:
            code, _, payload = project.add("assume", decision())
            assert code == 1
            assert plan_decisions.state_text(lock) in payload["error"]
    assert repo.linked.ledger().read_bytes() == before
    # The dead holder left its lock file, which stops nobody.
    assert repo.second.assume() == "D2"
    assert not lock.exists()


def _lock_place(project, plan="Pantry") -> str:
    """The lock file that a write to the ledger Pantry takes. `plan` is the text of `--plan`."""
    target = plan_decisions.resolve_plan(_config(project), str(plan))
    return _real(plan_decisions._lock_place(target.path().parent, target.plan))


def _link(place: Path, folder: Path) -> None:
    """Make `place` a link to `folder`. A junction needs no right on Windows, and a symbolic link does."""
    try:
        if os.name == "nt":
            import _winapi

            _winapi.CreateJunction(str(folder), str(place))
        else:
            place.symlink_to(folder, target_is_directory=True)
    except OSError as exc:
        pytest.skip(f"this system makes no link to a folder: {exc}")


def _real(path: Path) -> str:
    return os.path.normcase(os.path.realpath(path))


def test_writer_lock_stands_in_the_git_folder_of_the_main_checkout(repo, monkeypatch):
    assert [_lock_place(project) for project in repo] == [_real(_git_lock(repo.main))] * 3
    save, seen = plan_decisions._save, []

    def spy(path, ledger):
        seen.append((_git_lock(repo.main).is_file(), [project.ledger().parent.exists() for project in repo]))
        save(path, ledger)

    monkeypatch.setattr(plan_decisions, "_save", spy)
    assert repo.linked.assume() == "D1"
    assert repo.linked.add("assume", decision(based_on=["D9"]))[0] == 1
    # Only the checkout that gets the ledger gets a folder, and only the save makes it.
    assert seen == [(True, [False, False, False])]
    assert [project.ledger().parent.exists() for project in repo] == [False, True, False]
    assert list((repo.main.root / ".git").rglob("planwise*")) == []


def test_writer_lock_is_one_file_when_a_worktree_links_to_the_plans_of_the_main_checkout(own_repo):
    main, linked, _second = own_repo
    linked.plans.rename(linked.scratch / "away")
    _link(linked.plans, main.plans)
    assert [_lock_place(project) for project in own_repo] == [_real(_git_lock(main))] * 3
    linked.assume()
    assert main.record("D1")["status"] == "assumed"


def _clones(tmp_path, linked: str) -> "tuple[Project, Project, Path]":
    """Two repositories whose folder `linked` is a link to one shared folder outside both of them."""
    shared = tmp_path / "shared" / Path(linked).name
    shared.mkdir(parents=True)
    clones = [Project(tmp_path / name, tmp_path, plan=False) for name in ("one", "two")]
    for clone in clones:
        _git(clone.root, "init", "-q")
        place = clone.plans.parent / linked
        if place.exists():
            place.rmdir()
        _link(place, shared)
    return (*clones, shared)


@pytest.mark.parametrize("linked", ["Plans", "Plans/Plan-Decisions"])
def test_writer_two_repositories_with_one_shared_folder_lose_no_record(tmp_path, linked):
    one, two, shared = _clones(tmp_path, linked)
    folder = shared if shared.name == "Plan-Decisions" else shared / "Plan-Decisions"
    beside = _real(folder / "Pantry.json.lock")
    assert [_lock_place(clone) for clone in (one, two)] == [beside] * 2
    _write_at_once(one.file(gate()), one, two)
    ledger = json.loads((folder / "Pantry.json").read_text(encoding="utf-8"))
    assert [record["id"] for record in ledger["records"]] == [f"D{number}" for number in range(1, 11)]
    assert len(ledger["history"]) == 10
    assert [path.name for path in folder.iterdir()] == ["Pantry.json"]
    # The path of the ledger file, given from a third project, comes to the same lock.
    third = Project(tmp_path / "third", tmp_path)
    assert _lock_place(third, folder / "Pantry.json") == beside


@pytest.fixture
def outside(own_repo, tmp_path):
    """A repository whose first worktree links its plans to a folder outside it, and that folder."""
    shared = tmp_path / "shared"
    own_repo.linked.plans.rename(shared)
    _link(own_repo.linked.plans, shared)
    return own_repo, shared


def test_writer_main_checkout_and_clone_share_one_ledger_outside_the_repository(outside, tmp_path):
    (main, linked, second), shared = outside
    clone = Project(tmp_path / "clone", tmp_path, plan=False)
    _git(clone.root, "init", "-q")
    clone.plans.rmdir()
    _link(clone.plans, shared)
    assert linked.assume() == "D1"
    beside = _real(shared / "Plan-Decisions" / "Pantry.json.lock")
    assert [_lock_place(project) for project in (main, linked, second, clone)] == [beside] * 4
    _write_at_once(main.file(gate()), main, clone)
    assert [record["id"] for record in linked.read()["records"]] == [f"D{number}" for number in range(1, 12)]
    assert not main.ledger().exists()
    assert [path.name for path in (shared / "Plan-Decisions").iterdir()] == ["Pantry.json"]
    assert list((main.root / ".git").rglob("planwise*")) == []


def test_writer_needs_no_right_where_another_checkout_links(outside, monkeypatch):
    (main, _linked, second), _shared = outside
    real = os.open
    monkeypatch.setattr(plan_decisions, "LOCK_WAIT", 0.2)
    with simulated_errors(expect=0) as sim:
        def refuse(path, *args, **kwargs):
            if str(path).endswith("Pantry.json.lock"):   # the lock file beside the linked ledger
                raise sim.error(PermissionError(errno.EACCES, "not in this sandbox"))
            return real(path, *args, **kwargs)

        monkeypatch.setattr(plan_decisions.os, "open", refuse)
        assert [main.assume(), second.assume(), main.assume()] == ["D1", "D2", "D3"]
    assert len(main.read()["records"]) == 3


@pytest.mark.parametrize("before", ["no ledger", "a shorter copy"])
def test_writer_goes_where_the_ledger_moved_before_the_lock(outside, monkeypatch, before):
    """Another writer makes or extends the ledger in another place between the search and the lock."""
    (main, linked, _second), shared = outside
    count = 0
    if before == "a shorter copy":
        main.assume()
        _copy_ledger(main, linked)
        count = 1
    kept = main.ledger().read_bytes() if count else None
    copy = shared / "Plan-Decisions" / "Pantry.json"
    locked, save, places, held = plan_decisions._locked, plan_decisions._save, [], []

    @contextlib.contextmanager
    def late(lock, *args):
        places.append(_real(lock))
        if len(places) == 1:
            # This writer takes the linked copy, and the lock beside it.
            assert linked.run("assume", "--plan", copy, "--record-file", linked.file(decision()))[0] == 0
        with locked(lock, *args):
            yield

    def spy(path, ledger):
        held.append((_git_lock(main).exists(), copy.with_name("Pantry.json.lock").exists()))
        save(path, ledger)

    monkeypatch.setattr(plan_decisions, "_locked", late)
    monkeypatch.setattr(plan_decisions, "_save", spy)
    code, _, payload = main.add("assume", decision(question="Which nail?"))
    assert (code, payload["id"]) == (0, f"D{count + 2}")
    assert payload["ledger"] == plan_decisions.state_text(linked.ledger())
    assert len([line for line in payload["notes"] if "another checkout" in line]) == 1
    assert held[-1] == (False, True)
    assert (main.ledger().read_bytes() if main.ledger().exists() else None) == kept
    assert [path.name for path in copy.parent.iterdir()] == ["Pantry.json"]
    assert list((main.root / ".git").rglob("planwise*")) == []


def test_writer_gives_up_when_the_ledger_keeps_moving(project, monkeypatch):
    real, places = plan_decisions._lock_place, []

    def moving(folder, plan):
        places.append(real(folder, f"{plan}-{len(places)}"))
        return places[-1]

    monkeypatch.setattr(plan_decisions, "_lock_place", moving)
    monkeypatch.setattr(plan_decisions, "LOCK_WAIT", 0.2)
    code, _, payload = project.add("assume", decision())
    assert (code, "nothing was written" in payload["error"]) == (1, True)
    assert len(places) > 2
    assert not project.ledger().parent.exists()


def test_writer_makes_no_folder_behind_a_link_that_leads_nowhere(tmp_path):
    one, _two, shared = _clones(tmp_path, "Plans")
    shared.rename(tmp_path / "away")
    code, _, payload = one.add("assume", decision())
    assert (code, "leads nowhere" in payload["error"]) == (2, True)
    assert not shared.exists()
    assert os.path.lexists(one.plans)
    (tmp_path / "away").rename(shared)
    assert one.assume() == "D1"


def test_writer_takes_a_folder_that_goes_away_for_no_dead_link(project, monkeypatch):
    real, looks = os.path.lexists, []

    def look(path):
        if Path(path).name == "Plan-Decisions" and not looks:
            looks.append(path)   # it stood there, and the next look finds nothing
            return True
        return real(path)

    monkeypatch.setattr(plan_decisions.os.path, "lexists", look)
    assert project.assume() == "D1"
    assert len(looks) == 1


MODES_BIND = pytest.mark.skipif(os.name == "nt" or not hasattr(os, "geteuid") or os.geteuid() == 0,
                                reason="only POSIX has these modes, and they do not bind the user root")


@MODES_BIND
@pytest.mark.parametrize("folder_mode", [0o755, 0o555])
def test_writer_takes_a_lock_file_that_it_may_only_read(repo, folder_mode):
    lock = _git_lock(repo.main)
    lock.touch()
    lock.chmod(0o444)
    mode = lock.parent.stat().st_mode
    try:
        lock.parent.chmod(folder_mode)
        assert repo.linked.assume() == "D1"
        # The folder that takes no change keeps the file, and the file stops nobody.
        assert lock.exists() == (folder_mode == 0o555)
        if lock.exists():
            assert lock.stat().st_mode & 0o777 == 0o444
        assert repo.second.assume() == "D2"
    finally:
        lock.parent.chmod(mode)
        lock.unlink(missing_ok=True)


FOREIGN = ("could not be taken", "Another user's file stands there", "may not write", "Remove it when no run is live",
           "nothing was written")


def _read_only_open(lock: Path) -> "tuple[int, bool]":
    """What `_open_lock_file` gives for the file of another user on POSIX, also on Windows."""
    return os.open(lock, os.O_RDONLY), True


def test_writer_names_a_foreign_lock_file_that_a_network_mount_does_not_lock(repo, monkeypatch):
    lock = _git_lock(repo.main)
    lock.touch()
    monkeypatch.setattr(plan_decisions, "LOCK_WAIT", 0.2)
    monkeypatch.setattr(plan_decisions, "_open_lock_file", _read_only_open)
    try:
        with simulated_errors() as sim:
            monkeypatch.setattr(plan_decisions, "try_lock", sim.side_effect(OSError(errno.EBADF, "bad descriptor")))
            code, _, payload = repo.linked.add("assume", decision())
            assert sim.raised > 1   # it tried until the deadline
        assert code == 1
        for words in (plan_decisions.state_text(lock), *FOREIGN):
            assert words in payload["error"]
        assert "bad descriptor" not in payload["error"]
        assert lock.exists()
        assert not any(project.ledger().parent.exists() for project in repo)
    finally:
        lock.unlink(missing_ok=True)


def test_writer_tries_a_foreign_lock_file_again_on_a_network_mount(repo, monkeypatch):
    lock, real = _git_lock(repo.main), plan_decisions.try_lock
    lock.touch()
    monkeypatch.setattr(plan_decisions, "_open_lock_file", _read_only_open)
    try:
        with simulated_errors(expect=2) as sim:
            def flaky(handle):
                if sim.raised < 2:
                    raise sim.error(OSError(errno.EBADF, "bad descriptor"))
                return real(handle)

            monkeypatch.setattr(plan_decisions, "try_lock", flaky)
            assert repo.linked.assume() == "D1"
    finally:
        lock.unlink(missing_ok=True)


def test_writer_refuses_a_bad_handle_that_is_open_for_writing_at_once(project, monkeypatch):
    with simulated_errors(expect=1) as sim:
        monkeypatch.setattr(plan_decisions, "try_lock", sim.side_effect(OSError(errno.EBADF, "bad descriptor")))
        code, _, payload = project.add("assume", decision())
    assert (code, "bad descriptor" in payload["error"], "Another user" in payload["error"]) == (1, True, False)


@MODES_BIND
def test_writer_opens_a_foreign_lock_file_to_read_on_a_network_mount(repo, monkeypatch):
    lock = _git_lock(repo.main)
    lock.touch()
    lock.chmod(0o444)
    monkeypatch.setattr(plan_decisions, "LOCK_WAIT", 0.2)
    try:
        with simulated_errors() as sim:
            monkeypatch.setattr(plan_decisions, "try_lock", sim.side_effect(OSError(errno.EBADF, "bad descriptor")))
            code, _, payload = repo.linked.add("assume", decision())
        assert (code, all(words in payload["error"] for words in FOREIGN)) == (1, True), payload
        assert lock.stat().st_mode & 0o777 == 0o444
    finally:
        lock.unlink(missing_ok=True)


# A writer that dies in its save, so the lock file stays behind.
CRASH = """
import os, sys
sys.path.insert(0, sys.argv[1])
import plan_decisions
plan_decisions._save = lambda *_: os._exit(7)
plan_decisions.main(["--config", sys.argv[2], "assume", "--plan", "Pantry", "--record-file", sys.argv[3]])
"""


@pytest.mark.skipif(os.name == "nt", reason="only POSIX has a umask that binds")
def test_writer_with_a_narrow_umask_leaves_a_lock_file_for_every_user(repo):
    lock = _git_lock(repo.main)
    try:
        child = _child(CRASH, SCRIPTS, repo.linked.config, repo.linked.file(decision()), umask=0o077)
        assert child.wait(timeout=60) == 7
        assert lock.stat().st_mode & 0o777 == 0o666
        assert repo.second.assume() == "D1"
        assert not lock.exists()
    finally:
        lock.unlink(missing_ok=True)


@MODES_BIND
def test_writer_keeps_the_mode_of_a_lock_file_that_another_process_left(repo, monkeypatch):
    lock, save, modes = _git_lock(repo.main), plan_decisions._save, []
    child = _child(HOLDER, SCRIPTS, lock, stdout=subprocess.PIPE, umask=0o077)
    try:
        assert child.stdout.readline().strip() == "held"
    finally:
        child.kill()
        child.wait()
        child.stdout.close()

    def spy(path, ledger):
        modes.append(lock.stat().st_mode & 0o777)
        save(path, ledger)

    monkeypatch.setattr(plan_decisions, "_save", spy)
    try:
        assert lock.stat().st_mode & 0o777 == 0o600
        assert repo.linked.assume() == "D1"
        assert modes == [0o600]
    finally:
        lock.unlink(missing_ok=True)


@pytest.mark.skipif(os.name == "nt", reason="Windows gets no change of the mode")
def test_writer_goes_on_when_the_mode_of_its_lock_file_cannot_change(project, monkeypatch):
    with simulated_errors(expect=1) as sim:
        monkeypatch.setattr(plan_decisions.os, "fchmod", sim.side_effect(PermissionError(errno.EPERM, "no modes")))
        assert project.assume() == "D1"


def test_writer_names_no_other_checkout_for_a_ledger_folder_that_two_share(own_repo):
    main, linked, _second = own_repo
    main.assume()
    _link(linked.ledger().parent, main.ledger().parent)
    for project in (main, linked):
        assert _lock_place(project) == _real(_git_lock(main))
        code, _, payload = project.add("assume", decision())
        assert (code, payload["notes"]) == (0, [])
    assert [record["id"] for record in main.read()["records"]] == ["D1", "D2", "D3"]


def test_writer_lock_stands_beside_the_ledger_without_a_main_checkout(project, tmp_path):
    beside = project.ledger().with_name("Pantry.json.lock")
    assert _lock_place(project) == _real(beside)       # no git folder
    (project.root / ".git").write_text("gitdir: ../elsewhere/modules/x\n", encoding="utf-8")
    assert _lock_place(project) == _real(beside)       # a submodule
    assert project.assume() == "D1"
    assert [path.name for path in beside.parent.iterdir()] == ["Pantry.json"]
    assert (project.root / ".git").is_file()

    source = Project(tmp_path / "source", tmp_path)
    _git(source.root, "init", "-q")
    _git(source.root, "add", "-A")
    _git(source.root, "commit", "-q", "-m", "start")
    _git(tmp_path, "clone", "-q", "--bare", source.root, tmp_path / "bare.git")
    _git(tmp_path / "bare.git", "worktree", "add", "-q", tmp_path / "tree")
    tree = Project(tmp_path / "tree", tmp_path, plan=False)
    assert _lock_place(tree) == _real(tree.ledger().with_name("Pantry.json.lock"))
    assert tree.assume() == "D1"


def test_writer_refusal_names_both_causes_and_the_words_of_the_system(repo, monkeypatch):
    real = os.open
    monkeypatch.setattr(plan_decisions, "LOCK_WAIT", 0.2)
    with simulated_errors() as sim:
        def refuse(path, *args, **kwargs):
            if str(path).endswith(".lock"):
                raise sim.error(PermissionError(errno.EACCES, "not in this sandbox"))
            return real(path, *args, **kwargs)

        monkeypatch.setattr(plan_decisions.os, "open", refuse)
        code, _, payload = repo.linked.add("assume", decision())
    assert code == 1
    for words in (plan_decisions.state_text(_git_lock(repo.main)), "another writer holds", "may not write",
                  "not in this sandbox", "nothing was written"):
        assert words in payload["error"]
    assert not any(project.ledger().parent.exists() for project in repo)


def test_writer_tries_again_when_the_folder_of_the_lock_goes_away(project, monkeypatch):
    real = Path.mkdir
    with simulated_errors(expect=1) as sim:
        def flaky(path, *args, **kwargs):
            if path.name == "Plan-Decisions" and sim.raised < 1:
                raise sim.error(FileExistsError(errno.EEXIST, "it stood there a moment ago"))
            return real(path, *args, **kwargs)

        monkeypatch.setattr(Path, "mkdir", flaky)
        assert project.assume() == "D1"


def test_writer_failed_first_save_leaves_no_folder(repo, monkeypatch):
    monkeypatch.setattr(atomic_replace, "REPLACE_PAUSE", 0)
    with simulated_errors() as sim:
        monkeypatch.setattr(atomic_replace.os, "replace", sim.side_effect(PermissionError(errno.EACCES, "in use")))
        assert repo.linked.add("assume", decision())[0] == 1
    assert not any(project.ledger().parent.exists() for project in repo)


@pytest.mark.parametrize("times", [1, 2])
def test_writer_makes_its_folder_again_when_another_writer_removes_it(repo, monkeypatch, times):
    real = plan_decisions.write_text_atomic
    with simulated_errors(expect=times) as sim:
        def save(path, text):
            if sim.raised < times:
                path.parent.rmdir()   # as the failed first save of another plan does
                raise sim.error(FileNotFoundError(errno.ENOENT, "the folder went away"))
            real(path, text)

        monkeypatch.setattr(plan_decisions, "write_text_atomic", save)
        code, _, payload = repo.linked.add("assume", decision())
    if times == 1:
        assert (code, len(repo.linked.read()["records"])) == (0, 1)
    else:
        assert code == 1
        assert "the folder went away" in payload["error"]
        assert "nothing was written" in payload["error"]
        assert not repo.linked.ledger().parent.exists()


def test_writer_after_a_dead_holder(project):
    project.assume()
    with _lock_holder(project) as (child, lock):
        child.kill()
        child.wait()
        assert lock.exists()
        assert project.assume() == "D2"
        assert not lock.exists()


def test_writer_gives_up_at_the_deadline(project, monkeypatch):
    project.assume()
    before = project.ledger().read_bytes()
    monkeypatch.setattr(plan_decisions, "LOCK_WAIT", 0.2)
    with _lock_holder(project) as (_, lock):
        code, _, payload = project.add("assume", decision())
        assert code == 1
        assert "nothing was written" in payload["error"]
        assert project.ledger().read_bytes() == before
        assert lock.exists()


def test_writer_tries_a_refused_open_again(project, monkeypatch):
    real = os.open
    with simulated_errors(expect=2) as sim:
        def flaky(path, *args, **kwargs):
            if str(path).endswith(".lock") and sim.raised < 2:
                raise sim.error(PermissionError(errno.EACCES, "being removed"))
            return real(path, *args, **kwargs)

        monkeypatch.setattr(plan_decisions.os, "open", flaky)
        assert project.assume() == "D1"
    assert len(project.read()["records"]) == 1


def test_writer_takes_the_lock_file_of_another_user_through_a_reading_handle(project, monkeypatch):
    """POSIX locks a file that is open to read only. Windows does not, so there the write is refused."""
    project.assume()
    lock, real = project.ledger().with_name("Pantry.json.lock"), os.open
    lock.touch()
    monkeypatch.setattr(plan_decisions, "LOCK_WAIT", 0.2)
    with simulated_errors() as sim:
        def foreign(path, flags, *args, **kwargs):
            if Path(path).name == lock.name and flags & os.O_RDWR:
                raise sim.error(PermissionError(errno.EACCES, "another user made it"))
            return real(path, flags, *args, **kwargs)

        monkeypatch.setattr(plan_decisions.os, "open", foreign)
        code, _, payload = project.add("assume", decision())
    assert code == (1 if os.name == "nt" else 0), payload
    assert len(project.read()["records"]) == (1 if os.name == "nt" else 2)


def test_writer_leaves_a_lock_file_that_was_replaced(project, monkeypatch):
    real, answers = plan_decisions._is_file_at, [False]
    monkeypatch.setattr(plan_decisions, "_is_file_at", lambda *args: answers.pop() if answers else real(*args))
    assert project.assume() == "D1"
    assert answers == []


def test_writer_goes_on_where_the_system_has_no_locks(project, monkeypatch):
    with simulated_errors(expect=1) as sim:
        monkeypatch.setattr(plan_decisions, "try_lock", sim.side_effect(OSError(errno.ENOLCK, "no locks")))
        code, lines, _ = project.add("assume", decision())
    assert code == 0
    assert len([line for line in lines if line.startswith("note: ") and "no lock" in line]) == 1
    assert len(project.read()["records"]) == 1


def test_writer_failed_save_keeps_the_old_ledger(project, monkeypatch):
    project.assume()
    monkeypatch.setattr(atomic_replace, "REPLACE_PAUSE", 0)
    with simulated_errors() as sim:
        monkeypatch.setattr(atomic_replace.os, "replace", sim.side_effect(PermissionError(errno.EACCES, "in use")))
        project.refused(lambda: project.add("assume", decision()), "could not be saved", "nothing was written")


# ------------------------------------------------------------------ a built plan and its checkouts


class Repo(NamedTuple):
    """A real repository that holds the built plan, and two real linked worktrees of it."""

    main: Project
    linked: Project
    second: Project


@pytest.fixture(scope="module")
def rendered():
    files, _rec = sp.render_all(pantry_spec(), sp.DEFAULT_TEMPLATES)
    return files


def _plan(project) -> Plan:
    return Plan(project.plans / "Pantry")


def _build(project, rendered) -> Plan:
    sp.write_tree(rendered, project.plans / "Pantry")
    return _plan(project)


def _repo(root: Path, rendered) -> "list[Path]":
    main = Project(root / "main", root, plan=False)
    _build(main, rendered)
    _git(main.root, "init", "-q")
    _git(main.root, "add", "-A")
    _git(main.root, "commit", "-q", "-m", "start")
    for name in ("w1", "w2"):
        _git(main.root, "worktree", "add", "-q", root / name)
    return [main.root, root / "w1", root / "w2"]


@pytest.fixture(scope="module")
def shared_roots(rendered, tmp_path_factory):
    return _repo(tmp_path_factory.mktemp("repo"), rendered)


@pytest.fixture
def repo(shared_roots, tmp_path):
    """The shared repository, for a test that changes only ledgers and state files."""
    yield Repo(*(Project(root, tmp_path, plan=False) for root in shared_roots))
    for root in shared_roots:
        for name in ("Plan-Decisions", "Plan-Runs", "Plan-Chains"):
            shutil.rmtree(root / "planwise" / "Plans" / name, ignore_errors=True)


@pytest.fixture
def own_repo(rendered, tmp_path):
    """A repository of its own, for a test that changes the plan files or the worktrees."""
    return Repo(*(Project(root, tmp_path, plan=False) for root in _repo(tmp_path, rendered)))


@pytest.fixture
def unbuilt(tmp_path):
    return Project(tmp_path / "project", tmp_path, plan=False)


@pytest.fixture
def built(unbuilt, rendered):
    _build(unbuilt, rendered)
    return unbuilt


@pytest.mark.parametrize("folder", ["Meta-PNT", "Exec-PNT"])
def test_hold_of_a_plan_inside_the_folder_of_another_plan(unbuilt, rendered, folder):
    """A scaffolded plan stands in `{PlanName}/Exec-{Abbrev}/`, and its Meta plan beside it."""
    master = unbuilt.plans / "Orchard" / folder / "PNT-Master-Plan.md"
    sp.write_tree(rendered, master.parent)
    for plan in (folder, str(master)):
        code, _, payload = unbuilt.run("runnable", "--plan", plan, "--session", "PNT-S01-01")
        assert code == 0, payload
        assert payload["runnable"] == ["PNT-S01-01-01", "PNT-S01-01-02"]
    code, _, payload = unbuilt.add("park", gate(blocks=["PNT-S09-09-09"]), folder)
    assert code == 1
    assert "PNT-S09-09-09" in payload["error"]
    unbuilt.park(folder, blocks=["PNT-S01-01-02"])
    assert unbuilt.record("D1", folder)["dependents"]
    _, _, payload = unbuilt.run("runnable", "--plan", folder, "--session", "PNT-S01-01")
    assert (payload["runnable"], payload["held"]) == (["PNT-S01-01-01"], ["PNT-S01-01-02"])


@pytest.mark.parametrize("folder", ["Meta-PNT", "Exec-PNT"])
def test_hold_refuses_two_plan_folders_of_one_name(unbuilt, rendered, folder):
    """A ledger has the name of the folder alone, so its gates could belong to either plan."""
    for plan in ("Orchard", "Orchard-old"):
        sp.write_tree(rendered, unbuilt.plans / plan / folder)
    code, _, payload = unbuilt.run("runnable", "--plan", folder, "--session", "PNT-S01-01")
    assert code == 1
    for part in ("two plan folders have the name", f"Orchard/{folder}", f"Orchard-old/{folder}"):
        assert part in payload["error"]


def _config(project) -> dict:
    return load_config(SCRIPTS / "plan_decisions.py", config_path=project.config)


def _find(project, plan=None, **options) -> list:
    return plan_decisions.find_ledgers(_config(project), plan, **options)


def _ledger(project, plan: str = "Pantry"):
    (ledger,) = _find(project, plan)
    return ledger


def _hold(project):
    return plan_decisions.held_state(project.plans / "Pantry", _config(project))


def _done(project, *argv) -> "tuple[list[str], dict]":
    code, lines, payload = project.run(*argv)
    assert code == 0, payload
    return lines, payload


def _apply(project, record_id: str, where: str = "PNT-S01-02"):
    return _done(project, "apply", "--plan", "Pantry", "--id", record_id, "--where", where)


def _withdraw(project, record_id: str, reason: str = "Not needed."):
    return _done(project, "withdraw", "--plan", "Pantry", "--id", record_id, "--reason", reason)


def _runnable(project, session: str) -> dict:
    lines, payload = _done(project, "runnable", "--plan", "Pantry", "--session", session, "--json")
    assert lines == []
    return payload


def _waits(project, plan: str = "Pantry") -> "list[str]":
    return [line for line in _done(project, "list", "--plan", plan)[0] if line.startswith("waits: ")]


def _warnings(lines) -> "list[str]":
    return [line for line in lines if line.startswith("warning: ")]


def _place(project) -> str:
    return plan_decisions.state_text(project.root)


def _copy_ledger(source, target) -> None:
    target.ledger().parent.mkdir(exist_ok=True)
    shutil.copy2(source.ledger(), target.ledger())


# ------------------------------------------------------------------ the search


def test_search_from_a_linked_worktree_finds_the_main_checkout(repo):
    repo.main.assume()
    (entry,) = repo.linked.entries("--plan", "Pantry")
    assert (entry["checkout"], entry["ledger"]) == (_place(repo.main), plan_decisions.state_text(repo.main.ledger()))
    code, lines, payload = repo.linked.add("assume", decision())
    assert (code, payload["id"]) == (0, "D2")
    assert any(line.startswith("note: ") and _place(repo.main) in line for line in lines)
    assert not repo.linked.ledger().exists()


def test_search_from_the_main_checkout_and_a_second_worktree_finds_a_linked_one(repo):
    repo.linked.assume()
    for peer in (repo.main, repo.second):
        (entry,) = peer.entries("--plan", "Pantry")
        assert entry["checkout"] == _place(repo.linked)
        assert [found["id"] for found in peer.entries()] == ["D1"]
    assert [repo.main.assume(), repo.second.assume()] == ["D2", "D3"]
    assert [project.ledger().exists() for project in repo] == [False, True, False]


def test_search_takes_the_longer_copy(repo):
    repo.main.assume()
    _copy_ledger(repo.main, repo.linked)
    before = repo.main.ledger().read_bytes()
    # Equal copies: each checkout writes to its own.
    repo.linked.assume()
    assert repo.main.ledger().read_bytes() == before
    assert [entry["checkout"] for entry in repo.main.entries()] == [_place(repo.linked)] * 2
    assert repo.main.assume() == "D3"
    assert repo.second.assume() == "D4"
    assert repo.main.ledger().read_bytes() == before
    assert len(repo.linked.read()["records"]) == 4


def _bring(project, plan=None):
    return plan_decisions.bring_ledger_here(_config(project), plan or project.plans / "Pantry" / "PNT-Master-Plan.md")


def _files_beside(project) -> "list[str]":
    folder = project.ledger().parent
    return sorted(path.name for path in folder.iterdir()) if folder.exists() else []


@pytest.mark.parametrize("plan", [None, "Pantry"])
def test_bring_copies_the_ledger_under_the_lock(repo, plan):
    repo.linked.assume()
    before = repo.linked.ledger().read_bytes()
    lock = plan_decisions._lock_place(repo.linked.ledger().parent, "Pantry")
    held = []

    def write(path, text):
        held.append(lock.exists())
        atomic_replace.write_text_atomic(path, text)

    with mock.patch.object(plan_decisions, "write_text_atomic", side_effect=write):
        assert _bring(repo.main, plan).samefile(repo.main.ledger())
    assert (held, lock.exists()) == ([True], False)
    assert repo.main.ledger().read_bytes() == repo.linked.ledger().read_bytes() == before
    assert _files_beside(repo.main) == ["Pantry.json"]


def test_bring_writes_nothing_when_the_newest_copy_is_here_or_none_exists(repo):
    assert _bring(repo.main) is None
    assert _files_beside(repo.main) == []
    repo.main.assume()
    assert _bring(repo.main) is None
    _copy_ledger(repo.main, repo.linked)
    assert _bring(repo.main) is None  # two equal copies
    repo.main.ledger().unlink()
    repo.linked.assume()
    _copy_ledger(repo.linked, repo.main)
    repo.main.assume(question="Which paint?")
    before = [project.ledger().read_bytes() for project in (repo.main, repo.linked)]
    assert _bring(repo.main) is None  # the copy here goes on from the other one
    assert [project.ledger().read_bytes() for project in (repo.main, repo.linked)] == before


def test_bring_replaces_an_older_copy(repo):
    repo.main.assume()
    _copy_ledger(repo.main, repo.linked)
    repo.linked.assume(question="Which nail?")
    assert _bring(repo.main).samefile(repo.main.ledger())
    assert repo.main.ledger().read_bytes() == repo.linked.ledger().read_bytes()
    assert len(repo.main.read()["records"]) == 2


def test_bring_leaves_a_ledger_in_the_main_checkout(repo):
    repo.main.park()
    assert _bring(repo.linked) is None
    assert _files_beside(repo.linked) == []
    repo.linked.answered("--id", "D1")
    assert repo.main.record("D1")["status"] == "answered"
    # An older copy in the worktree stays as it is, and a write from there still goes to the main checkout.
    _copy_ledger(repo.main, repo.linked)
    repo.main.assume()
    older = repo.linked.ledger().read_bytes()
    assert _bring(repo.linked) is None
    repo.linked.assume(question="Which nail?")
    assert repo.linked.ledger().read_bytes() == older
    assert len(repo.main.read()["records"]) == 3
    # Between two linked worktrees the copy is still made.
    repo.main.ledger().unlink()
    assert _bring(repo.second).samefile(repo.second.ledger())
    assert repo.second.ledger().read_bytes() == older


def test_bring_takes_the_ledger_of_a_worktree_that_lost_its_git_file(own_repo):
    # The main checkout still lists the folder, and a prune or a deletion by hand takes the ledger away.
    own_repo.linked.park()
    before = own_repo.linked.ledger().read_bytes()
    (own_repo.linked.root / ".git").unlink()
    assert _bring(own_repo.main).samefile(own_repo.main.ledger())
    assert own_repo.main.ledger().read_bytes() == before


def test_bring_takes_the_ledger_that_the_main_checkout_reaches_through_a_link(own_repo):
    # The file stands in the first worktree, so it goes away with it, whatever the main checkout shows.
    own_repo.linked.park()
    _link(own_repo.main.ledger().parent, own_repo.linked.ledger().parent)
    before = own_repo.linked.ledger().read_bytes()
    assert _bring(own_repo.second).samefile(own_repo.second.ledger())
    assert own_repo.second.ledger().read_bytes() == before


@pytest.mark.parametrize("case", ["moved by hand", "another repository"])
def test_bring_takes_a_linked_ledger_out_of_a_worktree_that_git_does_not_list(own_repo, tmp_path, case):
    away = tmp_path / "away"
    if case == "moved by hand":
        own_repo.linked.root.rename(away)
        away = away / "planwise" / "Plans"
    else:
        other = tmp_path / "other"
        other.mkdir()
        _git(other, "init", "-q")
        _git(other, "commit", "-q", "--allow-empty", "-m", "start")
        _git(other, "worktree", "add", "-q", away)
    place = own_repo.main.ledger()
    (away / place.parent.name).mkdir()
    _link(place.parent, away / place.parent.name)
    own_repo.main.park()
    before = place.read_bytes()
    assert _bring(own_repo.second).samefile(own_repo.second.ledger())
    assert own_repo.second.ledger().read_bytes() == before


def test_bring_refuses_diverged_copies(repo, tmp_path):
    repo.main.assume(question="Which wood?")
    start = repo.main.ledger().read_bytes()
    repo.main.assume(question="Which paint?")
    away = tmp_path / "away.json"
    repo.main.ledger().replace(away)
    repo.linked.ledger().parent.mkdir(exist_ok=True)
    repo.linked.ledger().write_bytes(start)
    repo.linked.assume(question="Which nail?")
    away.replace(repo.main.ledger())
    before = [project.ledger().read_bytes() for project in (repo.main, repo.linked)]
    for project in repo:
        with pytest.raises(plan_decisions.LoopExit) as caught:
            _bring(project)
        assert caught.value.code == 1
        for holder in (repo.main, repo.linked):
            assert plan_decisions.state_text(holder.ledger()) in caught.value.message
    assert [project.ledger().read_bytes() for project in (repo.main, repo.linked)] == before
    assert _files_beside(repo.second) == []


def test_bring_with_an_unreadable_copy_is_exit_2(repo):
    repo.linked.assume()
    repo.second.ledger().parent.mkdir(exist_ok=True)
    repo.second.ledger().write_text("no JSON", encoding="utf-8")
    with pytest.raises(plan_decisions.LoopExit) as caught:
        _bring(repo.main)
    assert caught.value.code == 2
    assert plan_decisions.state_text(repo.second.ledger()) in caught.value.message
    assert _files_beside(repo.main) == []


def test_bring_that_cannot_write_leaves_no_folder(repo):
    repo.linked.assume()
    with simulated_errors() as sim, \
            mock.patch.object(plan_decisions, "write_text_atomic", side_effect=sim.side_effect(OSError(28, "disk full"))), \
            pytest.raises(plan_decisions.LoopExit) as caught:
        _bring(repo.main)
    assert caught.value.code == 1
    assert "nothing was written" in caught.value.message
    assert not repo.main.ledger().parent.exists()


def test_search_lists_two_diverged_copies_and_refuses_a_write(repo, tmp_path):
    main, linked, second = repo
    away = tmp_path / "away.json"
    main.assume(question="Which wood?")
    _copy_ledger(main, linked)
    main.ledger().replace(away)
    linked.assume(question="Which nail?")
    away.replace(main.ledger())
    linked.ledger().replace(away)
    main.assume(question="Which paint?")
    away.replace(linked.ledger())

    for project in repo:
        for argv in ((), ("--plan", "Pantry")):
            entries = project.entries(*argv)
            assert {(entry["question"], entry["checkout"]) for entry in entries} == {
                ("Which wood?", _place(main)), ("Which paint?", _place(main)),
                ("Which wood?", _place(linked)), ("Which nail?", _place(linked))}
    names = [plan_decisions.state_text(project.ledger()) for project in (main, linked)]
    before = [project.ledger().read_bytes() for project in (main, linked)]
    where = ("--plan", "Pantry", "--id", "D1")
    for project in repo:
        for code, _, payload in (project.add("assume", decision()), project.add("park", gate()),
                                 project.answer("--id", "D1"), project.run("apply", *where, "--where", "x"),
                                 project.run("withdraw", *where, "--reason", "x"),
                                 project.add("assume", decision(), plan=str(linked.ledger()))):
            assert code == 1
            assert all(name in payload["error"] for name in names)
    assert [project.ledger().read_bytes() for project in (main, linked)] == before
    assert not second.ledger().exists()
    # The gates of both copies hold.
    assert any("diverged" in line for line in _hold(main).warnings)


def test_search_takes_a_plan_name_and_the_path_of_its_master_plan(repo):
    repo.main.assume()
    for project in repo:
        expected = _find(project, "Pantry")
        assert [(ledger.plan, ledger.checkout) for ledger in expected] == [("Pantry", expected[0].checkout)]
        assert plan_decisions.state_text(expected[0].checkout) == _place(repo.main)
        master = project.root / MASTER_REL
        assert master.is_file()
        for form in (master, str(master), Path(MASTER_REL), MASTER_REL):
            assert _find(project, form) == expected, form
        assert _find(project) == expected
        gone = project.plans / "Attic" / "ATC-Master-Plan.md"
        assert _find(project, gone) == _find(project, str(gone)) == _find(project, "Attic") == []


def test_search_with_no_plan_names_a_rejected_gate_of_a_worktree(repo):
    repo.linked.park()
    repo.linked.answered("--id", "D1", "--reject")
    (entry,) = repo.main.entries()
    assert (entry["status"], entry["applied"], entry["checkout"]) == ("rejected", None, _place(repo.linked))
    _apply(repo.main, "D1")
    assert repo.main.entries() == []
    assert [found["status"] for found in repo.main.entries("--plan", "Pantry")] == ["rejected"]


def test_search_with_no_plan_gives_a_note_for_a_hidden_gate(repo):
    for plan in ("Attic", "Cellar", "Garage"):
        repo.linked.park(plan=plan, blocks=[] if plan == "Garage" else ["plan"])
        repo.linked.park(plan=plan)
        repo.linked.answered("--id", "D1", "--reject", plan=plan)
        repo.linked.answered("--id", "D2", "--reject", plan=plan)
        for record_id in ("D1", "D2"):
            _done(repo.linked, "apply", "--plan", plan, "--id", record_id, "--where", "x")
        _done(repo.linked, "withdraw", "--plan", plan, "--id", "D2", "--reason", "x")
    repo.linked.assume(plan="Cellar")   # this ledger is listed, so it shows its gate itself
    for argv, plans in (((), ["Attic"]), (("--open",), ["Attic", "Cellar"])):   # --open drops the gate of Cellar
        lines, payload = _done(repo.main, "list", *argv)
        assert {entry["plan"] for entry in payload["questions"]} == {"Cellar"}
        # A gate that blocks nothing holds no work, so Garage has no note.
        assert [line for line in lines if line.startswith("note: ")] == payload["notes"]
        for plan, note in zip(plans, payload["notes"], strict=True):
            for word in (plan, "D1", "still holds work", "needs a change", "withdraw"):
                assert word in note
            assert "D2" not in note
        assert _done(repo.main, "list", "--json", *argv) == ([], payload)
    lines, payload = _done(repo.main, "list", "--plan", "Attic")
    assert any(line.startswith("D1 gate (money) rejected") for line in lines)
    assert not any("still holds" in line for line in payload["notes"])
    _done(repo.main, "withdraw", "--plan", "Attic", "--id", "D1", "--reason", "The plan changed.")
    assert _done(repo.main, "list")[1]["notes"] == []


@pytest.mark.parametrize("applied", [True, False])
@pytest.mark.parametrize("other", ["answered gate", "assumed decision"])
def test_search_open_gives_a_note_for_a_gate_that_it_drops(built, applied, other):
    built.park()
    built.answered("--id", "D1", "--reject")
    if applied:
        _apply(built, "D1")
    if other == "answered gate":
        built.park()
        built.answered("--id", "D2")
    else:
        built.assume()
    for argv in (("--open",), ("--open", "--plan", "Pantry")):
        lines, payload = _done(built, "list", *argv)
        assert [entry["id"] for entry in payload["questions"]] == ([] if other == "answered gate" else ["D2"])
        (note,) = payload["notes"]
        assert note in lines
        for word in ("Pantry", "D1", "still holds work", "withdraw"):
            assert word in note
    # Without --open the record itself is printed.
    for argv in ((), ("--plan", "Pantry")):
        _, payload = _done(built, "list", *argv)
        assert ([entry["id"] for entry in payload["questions"]], payload["notes"]) == (["D1", "D2"], [])


def test_search_tries_a_refused_listing_again(project, monkeypatch):
    project.assume()
    real = os.listdir

    def refuse(sim, times: int):
        def listdir(path="."):
            if Path(path).name == "Plan-Decisions" and sim.raised < times:
                raise sim.error(PermissionError(errno.EACCES, "being removed"))
            return real(path)

        return listdir

    with simulated_errors(expect=2) as sim:
        monkeypatch.setattr(plan_decisions.os, "listdir", refuse(sim, 2))
        assert [entry["id"] for entry in project.entries()] == ["D1"]
    monkeypatch.setattr(plan_decisions, "READ_WAIT", 0.1)
    with simulated_errors() as sim:
        monkeypatch.setattr(plan_decisions.os, "listdir", refuse(sim, 10**6))
        code, _, payload = project.run("list")
    assert (code, len(payload["unreadable"])) == (2, 1)
    assert "being removed" in payload["unreadable"][0]["reason"]


def test_search_names_a_gate_that_another_copy_shows_as_withdrawn(repo, tmp_path):
    main, linked, _second = repo
    away = tmp_path / "away.json"
    main.park()
    _copy_ledger(main, linked)
    main.ledger().replace(away)
    _withdraw(linked, "D1")
    linked.assume()
    away.replace(main.ledger())
    linked.ledger().replace(away)
    main.answered("--id", "D1", "--reject")
    _apply(main, "D1")
    away.replace(linked.ledger())
    for project in repo:
        lines, payload = _done(project, "list")
        assert [(entry["id"], entry["status"]) for entry in payload["questions"]] == [("D1", "withdrawn"), ("D2", "assumed")]
        (note,) = [line for line in payload["notes"] if "still holds work" in line]
        assert "D1" in note
        assert note in lines
        # The whole plan prints the rejected gate itself.
        assert not any("still holds" in line for line in _done(project, "list", "--plan", "Pantry")[1]["notes"])


def test_search_names_a_gate_at_the_end_of_another_session(repo, tmp_path):
    main, linked, _second = repo
    away = tmp_path / "away.json"
    main.park(blocks=["session end"], source={"where": "PNT-S01-01"})
    main.assume()   # so no history starts with the whole other one
    main.ledger().replace(away)
    linked.park(blocks=["session end"], source={"where": "PNT-S01-02"})
    linked.answered("--id", "D1", "--reject")
    _apply(linked, "D1")
    away.replace(main.ledger())
    for project in repo:
        lines, payload = _done(project, "list")
        assert [(entry["id"], entry["status"]) for entry in payload["questions"]] == [("D1", "open"), ("D2", "assumed")]
        (note,) = [line for line in payload["notes"] if "still holds work" in line]
        assert "D1" in note
        assert note in lines


@pytest.mark.parametrize("kind", ["run", "chain"])
def test_search_tries_a_refused_state_file_again(unbuilt, monkeypatch, kind):
    project = unbuilt
    chain = project.start_chain("--plan-name", "Pantry", "--abbrev", "PNT")
    project.add_plan()
    # The two may start in one second, and then they share an id.
    place = project.plans / "Plan-Chains"
    (place / f"{chain}.json").replace(place / "20300115-101500.json")
    plan = project.start_run() if kind == "run" else "20300115-101500"
    real = Path.read_bytes

    def refuse(sim, times: int):
        def read_bytes(path):
            if path.name == f"{plan}.json" and sim.raised < times:
                raise sim.error(PermissionError(errno.EACCES, "being replaced"))
            return real(path)

        return read_bytes

    with simulated_errors(expect=2) as sim:
        monkeypatch.setattr(Path, "read_bytes", refuse(sim, 2))
        assert project.assume(plan=plan) == "D1"
    monkeypatch.setattr(plan_decisions, "READ_WAIT", 0.1)
    with simulated_errors() as sim:
        monkeypatch.setattr(Path, "read_bytes", refuse(sim, 10**6))
        code, _, payload = project.run("list", "--plan", plan)
    assert code == 1
    for word in (kind, plan, "cannot be read", "being replaced"):
        assert word in payload["error"]


def test_search_with_a_copy_that_cannot_be_read(repo):
    repo.main.assume()
    _copy_ledger(repo.main, repo.linked)
    repo.linked.ledger().write_text("no json", encoding="utf-8")
    broken = plan_decisions.state_text(repo.linked.ledger())
    for plan in ("Pantry", None):
        with pytest.raises(plan_decisions.LedgerError) as caught:
            _find(repo.main, plan)
        reason = caught.value.reason
        assert (caught.value.code, plan_decisions.state_text(caught.value.path)) == (2, broken)
        assert reason
        assert broken in caught.value.message
        assert reason in caught.value.message
        unreadable = []
        assert [ledger.plan for ledger in _find(repo.main, plan, unreadable=unreadable)] == ["Pantry"]
        assert [(plan_decisions.state_text(path), why) for path, why in unreadable] == [(broken, reason)]
    for argv in ((), ("--plan", "Pantry")):
        code, lines, payload = repo.main.run("list", *argv)
        assert (code, [entry["id"] for entry in payload["questions"]]) == (2, ["D1"])
        assert payload["unreadable"] == [{"path": broken, "reason": reason}]
        assert _warnings(lines) == lines[-1:]
        assert broken in lines[-1]
        assert any(line.startswith("D1 decision assumed") for line in lines[:-1])
        code, lines, same = repo.main.run("list", "--json", *argv)
        assert (code, lines, same) == (2, [], payload)
    repo.linked.ledger().unlink()
    assert _done(repo.main, "list")[1]["unreadable"] == []


def test_search_starts_no_process(repo, monkeypatch):
    repo.linked.park(blocks=["PNT-S01-01-01"])
    with simulated_errors(expect=0) as sim:
        tripwire = sim.side_effect(OSError("a process was started"))
        monkeypatch.setattr(subprocess, "run", tripwire)
        monkeypatch.setattr(subprocess, "Popen", tripwire)
        for project in repo:
            assert len(_find(project)) == 1
            assert len(project.entries()) == 1
            assert _runnable(project, "PNT-S01-01")["held"] == ["PNT-S01-01-01"]
            assert "PNT-S01-01-01" in _hold(project).nodes
        assert repo.main.assume() == "D2"


@pytest.mark.parametrize("linked", ["Plans", "Plan-Decisions"])
def test_search_refuses_a_checkout_whose_link_leads_nowhere(own_repo, tmp_path, linked):
    main, tree, second = own_repo
    main.park(blocks=["PNT-S01-01-01"])
    place, target = tree.plans if linked == "Plans" else tree.ledger().parent, tmp_path / "target"
    if place.exists():
        place.rename(tmp_path / "away")
    target.mkdir()
    _link(place, target)
    target.rmdir()
    before = main.ledger().read_bytes()
    dead = plan_decisions.state_text(tree.ledger().parent)
    for project in (main, second):
        for argv in ((), ("--plan", "Pantry")):
            code, lines, payload = project.run("list", *argv)
            assert (code, [entry["id"] for entry in payload["questions"]]) == (2, ["D1"])
            (found,) = payload["unreadable"]
            assert (found["path"], "leads nowhere" in found["reason"]) == (dead, True)
            assert plan_decisions.state_text(place) in found["reason"]
            assert _warnings(lines) == lines[-1:]
    for project in own_repo:
        for code, _, payload in (project.run("runnable", "--plan", "Pantry", "--session", "PNT-S01-01"),
                                 project.add("park", gate()), project.add("assume", decision(), plan="Attic")):
            assert code == 2, payload
            assert dead in payload["error"]
        with pytest.raises(plan_decisions.LedgerError):
            _hold(project)
    assert main.ledger().read_bytes() == before
    assert [path.name for path in main.ledger().parent.iterdir()] == ["Pantry.json"]
    assert not target.exists()


class Depths(NamedTuple):
    """The main checkout reaches its plans by a relative link. In the worktree `deep`, which sits one
    folder deeper, the same link text leads to `dead`, where nothing stands."""

    main: Project
    deep: Project
    second: Project
    shared: Path
    dead: Path


TEXT = os.path.join("..", "..", "shared")


@pytest.fixture(params=["real link", "patched link text"])
def depths(request, own_repo, tmp_path, monkeypatch):
    main, _linked, second = own_repo
    shared, dead, root = tmp_path / "shared", tmp_path / "deep" / "shared", tmp_path / "deep" / "w3"
    main.plans.rename(shared)
    if request.param == "real link":
        try:
            main.plans.symlink_to(TEXT, target_is_directory=True)
        except OSError as exc:   # Windows gives this right to few accounts
            pytest.skip(f"this system makes no symbolic link: {exc}")
        _git(main.root, "config", "core.symlinks", "true")
        _git(main.root, "add", "-A")
        _git(main.root, "commit", "-q", "-m", "link")
    else:
        _link(main.plans, shared)
    # `Project` looks for the plans folder. It stands before the checkout, because git on Windows
    # makes a link to a file when the target is missing, and nothing can enter a folder through that.
    dead.mkdir(parents=True)
    _git(main.root, "worktree", "add", "-q", root)
    if request.param != "real link":
        shutil.rmtree(root / "planwise" / "Plans")
        _link(root / "planwise" / "Plans", dead)
    deep = Project(root, tmp_path, plan=False)
    dead.rmdir()
    if request.param != "real link":
        real = plan_decisions._link_text
        monkeypatch.setattr(plan_decisions, "_link_text",
                            lambda place: TEXT if place in (main.plans, deep.plans) else real(place))
    assert (main.plans.is_dir(), os.path.lexists(deep.plans), deep.plans.exists()) == (True, True, False)
    return Depths(main, deep, second, shared, dead)


def _link_notes(payload: dict) -> "list[str]":
    return [line for line in payload["notes"] if "is left out" in line]


def test_search_skips_a_worktree_whose_relative_link_is_dead_by_its_text(depths):
    main, deep, second, shared, dead = depths
    assert main.park(blocks=["PNT-S01-01-01"]) == "D1"
    for project in (main, deep, second):
        for argv in ((), ("--plan", "Pantry")):
            lines, payload = _done(project, "list", *argv)
            assert ([entry["id"] for entry in payload["questions"]], payload["unreadable"]) == (["D1"], [])
            (note,) = _link_notes(payload)
            assert note in lines
            for word in ("note: ", _place(deep), plan_decisions.state_text(deep.plans)):
                assert word in note
    for project in (main, second):
        assert "PNT-S01-01-01" in _hold(project).nodes
        payload = _runnable(project, "PNT-S01-01")
        assert (payload["held"], len(_link_notes(payload))) == (["PNT-S01-01-01"], 1)
    for number, project in enumerate((main, deep, second), start=2):
        code, lines, payload = project.add("assume", decision())
        assert (code, payload["id"]) == (0, f"D{number}")
        (note,) = _link_notes(payload)
        assert note in lines
    assert [path.name for path in (shared / "Plan-Decisions").iterdir()] == ["Pantry.json"]
    assert not dead.exists()


def test_search_gives_a_first_ledger_no_place_behind_a_dead_link(depths):
    main, deep, _second, shared, dead = depths
    assert deep.entries() == []
    code, _, payload = deep.add("assume", decision())
    assert (code, "leads nowhere" in payload["error"]) == (2, True)
    assert not dead.exists()
    assert not (shared / "Plan-Decisions").exists()
    assert main.assume() == "D1"
    assert deep.assume() == "D2"


@pytest.mark.parametrize("case", ["another text", "an absolute text", "no checkout where it resolves",
                                  "the main checkout"])
def test_search_refuses_every_other_dead_link(depths, monkeypatch, case):
    main, deep, second, shared, dead = depths
    broken = deep
    if case == "no checkout where it resolves":
        shared.rename(shared.with_name("away"))
    elif case == "the main checkout":
        shared.rename(shared.with_name("away"))
        dead.mkdir()
        broken = main
    else:
        real, other = plan_decisions._link_text, "elsewhere" if case == "another text" else str(dead)
        same = other if case == "an absolute text" else TEXT
        monkeypatch.setattr(plan_decisions, "_link_text",
                            lambda place: {deep.plans: other, main.plans: same}.get(place) or real(place))
    for project in (main, deep, second):
        code, _, payload = project.run("list")
        assert (code, _link_notes(payload)) == (2, [])
        assert plan_decisions.state_text(broken.ledger().parent) in [found["path"] for found in payload["unreadable"]]
        assert project.add("assume", decision())[0] == 2


def test_search_refuses_a_ledger_file_that_is_a_link(project, tmp_path, monkeypatch):
    project.assume()
    away = tmp_path / "away.json"
    project.ledger().replace(away)
    try:
        project.ledger().symlink_to(away)
    except OSError:   # Windows gives this right to few accounts
        shutil.copy2(away, project.ledger())
        real = plan_decisions._is_link
        monkeypatch.setattr(plan_decisions, "_is_link", lambda place: place == project.ledger() or real(place))
    is_link, before = project.ledger().is_symlink(), away.read_bytes()
    for argv in (("list",), ("list", "--plan", "Pantry"), ("runnable", "--plan", "Pantry", "--session", "PNT-S01-01")):
        code, _, payload = project.run(*argv)
        assert (code, "link the folder" in payload["error"]) == (2, True)
    for act in (lambda: project.add("assume", decision()), lambda: project.add("park", gate()),
                lambda: project.answer("--id", "D1")):
        project.refused(act, plan_decisions.state_text(project.ledger()), "put the file itself there", code=2)
    assert (project.ledger().is_symlink(), away.read_bytes()) == (is_link, before)


def test_search_skips_a_removed_worktree(own_repo):
    main, linked, second = own_repo
    linked.assume()
    shutil.rmtree(linked.root)
    assert (main.root / ".git" / "worktrees" / "w1" / "gitdir").is_file()
    assert main.entries() == []
    assert second.assume() == "D1"
    assert [entry["checkout"] for entry in main.entries("--plan", "Pantry")] == [_place(second)]


def test_search_covers_the_run_and_chain_ids_of_every_checkout(repo):
    main, linked, second = repo
    chain, chains = linked.start_chain("--plan-name", "Larder", "--abbrev", "LRD"), linked.plans / "Plan-Chains"
    # The two may start in one second, and then they share an id.
    (chains / f"{chain}.json").replace(chains / "20300115-101500.json")
    for plan, run in (("Pantry", linked.start_run()), ("Larder", "20300115-101500")):
        # A plan with no ledger yet: the new one lands beside the state file.
        assert main.assume(plan=run) == "D1"
        assert linked.ledger(plan).is_file()
        assert second.assume(plan=run) == "D2"
        for project in repo:
            assert [entry["plan"] for entry in project.entries("--plan", run)] == [plan, plan]


def test_search_refuses_an_id_that_names_two_plans_in_two_checkouts(repo):
    run = repo.main.start_run()
    chain = repo.linked.start_chain("--plan-name", "Larder", "--abbrev", "LRD")
    chains = repo.linked.plans / "Plan-Chains"
    (chains / f"{chain}.json").replace(chains / f"{run}.json")
    repo.main.assume()
    for project in repo:
        code, _, payload = project.add("assume", decision(), plan=run)
        assert code == 1
        for word in (run, "Larder", "Pantry", "pass the plan name"):
            assert word in payload["error"]
    assert len(repo.main.read()["records"]) == 1
    assert not repo.linked.ledger("Larder").exists()


# ------------------------------------------------------------------ the holds


def test_hold_of_a_task_reaches_what_stands_behind_it(built):
    plan = _plan(built)
    plan.depends("PNT-S01-01-02", "01")
    plan.depends("PNT-S02-01-01", "cross-sprint: PNT-S01-01-02")
    behind = ["PNT-S01-01-01", "PNT-S01-01-02", "PNT-S01-01-END", "PNT-S02-01-01", "PNT-S02-01-END"]
    code, lines, payload = built.add("park", gate(blocks=["PNT-S01-01-01"]))
    assert (code, payload["dependents"]) == (0, behind)
    assert f"waits: {', '.join(behind)}" in lines
    assert built.entries("--plan", "Pantry")[0]["dependents"] == behind
    assert _waits(built) == [f"waits: {', '.join(behind)}"]
    held = _hold(built)
    assert (held.nodes, held.sessions, held.warnings) == ({nid: ["D1"] for nid in behind}, [(1, 1)], [])
    lists = _runnable(built, "PNT-S02-01")
    assert (lists["runnable"], lists["held"]) == (["PNT-S02-01-02"], ["PNT-S02-01-01"])
    assert lists["gates"] == {"PNT-S02-01-01": ["D1"]}
    lines, _ = _done(built, "runnable", "--plan", "Pantry", "--session", "PNT-S02-01")
    assert lines == ["runnable: PNT-S02-01-02", "waiting: none", "held: PNT-S02-01-01 (D1)", "complete: none"]


def test_hold_of_a_session_and_of_the_plan(built):
    built.park(blocks=["PNT-S01-02"])
    held = _hold(built)
    assert list(held.nodes) == ["PNT-S01-02-01", "PNT-S01-02-02", "PNT-S01-02-END"]
    assert held.sessions == [(1, 2)]
    _withdraw(built, "D1")
    _plan(built).status("PNT-S01-01-01", "COMPLETE")
    built.park(blocks=["plan"])
    held = _hold(built)
    assert set(held.nodes) == {*TASKS, *ENDS} - {"PNT-S01-01-01"}
    assert held.sessions == [(sprint, session) for sprint in (1, 2, 3) for session in (1, 2)]
    lists = _runnable(built, "PNT-S01-01")
    assert (lists["complete"], lists["runnable"], lists["held"]) == (["PNT-S01-01-01"], [], ["PNT-S01-01-02"])


def test_hold_at_session_end_leaves_the_tasks_of_the_session(built):
    plan = _plan(built)
    plan.prerequisite("PNT-S01-02", "PNT-S01-01")
    plan.reads("PNT-S02-01-01", "`src/pantry/label.py`")
    built.park(blocks=["session end"], source={"where": "PNT-S01-01"}, held_paths=["src/pantry/label.py"])
    held = _hold(built)
    assert list(held.nodes) == ["PNT-S01-01-END", "PNT-S01-02-01", "PNT-S01-02-02", "PNT-S01-02-END", "PNT-S02-01-01",
                                "PNT-S02-01-END"]
    assert (held.sessions, held.warnings) == ([(1, 2)], [])
    assert _runnable(built, "PNT-S01-01")["runnable"] == ["PNT-S01-01-01", "PNT-S01-01-02"]
    assert _runnable(built, "PNT-S02-01")["held"] == ["PNT-S02-01-01"]


def test_hold_ends_with_an_answer_or_a_withdrawal(built):
    def runnable() -> bool:
        lists = _runnable(built, "PNT-S01-01")
        assert ("PNT-S01-01-01" in lists["held"]) != ("PNT-S01-01-01" in lists["runnable"])
        assert bool(_hold(built).nodes) == ("PNT-S01-01-01" in lists["held"])
        return "PNT-S01-01-01" in lists["runnable"]

    built.park(blocks=["PNT-S01-01-01"])
    assert not runnable()
    built.answered("--id", "D1")
    assert runnable()
    built.park(blocks=["PNT-S01-01-01"])
    built.answered("--id", "D2", "--reject")
    assert not runnable()
    _withdraw(built, "D2")
    assert runnable()
    built.park(blocks=["PNT-S01-01-01"])
    assert not runnable()
    _withdraw(built, "D3")
    assert runnable()


def test_hold_of_two_gates_needs_two_answers(built):
    built.park(blocks=["PNT-S01-01-01"])
    built.park(blocks=["PNT-S01-01"])
    assert _hold(built).nodes == {"PNT-S01-01-01": ["D1", "D2"], "PNT-S01-01-02": ["D2"], "PNT-S01-01-END": ["D1", "D2"]}
    assert _runnable(built, "PNT-S01-01")["gates"] == {"PNT-S01-01-01": ["D1", "D2"], "PNT-S01-01-02": ["D2"]}
    built.answered("--id", "D2")
    lists = _runnable(built, "PNT-S01-01")
    assert (lists["gates"], lists["runnable"]) == ({"PNT-S01-01-01": ["D1"]}, ["PNT-S01-01-02"])
    built.answered("--id", "D1")
    assert _hold(built) == ({}, [], [])


def test_hold_unknown_blocks_names_what_the_plan_lacks(unbuilt, rendered):
    blocks = ["PNT-S09-01-01", "PNT-S01-01-01", "session end", "ZZZ-S01-01", "PNT-S01-02", "plan"]
    for where in ("PNT-S01-01", "PNT-S07-01"):
        unbuilt.park(blocks=blocks, source={"where": where})
    unbuilt.park(blocks=[])
    graph = _build(unbuilt, rendered).load()
    first, second, empty = unbuilt.read()["records"]
    assert plan_decisions.unknown_blocks(graph, first) == ["PNT-S09-01-01", "ZZZ-S01-01"]
    assert plan_decisions.unknown_blocks(graph, second) == ["PNT-S09-01-01", "session end", "ZZZ-S01-01"]
    assert plan_decisions.unknown_blocks(graph, empty) == []


def test_hold_at_the_end_of_an_unknown_session(unbuilt, rendered):
    record = gate(blocks=["session end"], source={"where": "PNT-S09-01"})
    assert unbuilt.add("park", record)[0] == 0
    _build(unbuilt, rendered)
    held = _hold(unbuilt)
    assert set(held.nodes) == {*TASKS, *ENDS}
    assert len(held.warnings) == 1
    assert all(word in held.warnings[0] for word in ("D1", "session end", "PNT-S09-01"))
    unbuilt.refused(lambda: unbuilt.add("park", record), "session end", "PNT-S09-01")


def test_hold_of_a_block_that_names_nothing(unbuilt, rendered):
    unbuilt.park(blocks=["PNT-S01-01-01", "PNT-S01-01-09"])
    _build(unbuilt, rendered)
    held = _hold(unbuilt)
    assert held.nodes == {nid: ["D1"] for nid in sorted(TASKS + ENDS)}
    assert len(held.warnings) == 1
    assert "D1" in held.warnings[0]
    assert "PNT-S01-01-09" in held.warnings[0]
    lines, payload = _done(unbuilt, "runnable", "--plan", "Pantry", "--session", "PNT-S03-02")
    assert (_warnings(lines), payload["runnable"]) == (held.warnings, [])


def test_hold_park_refuses_an_unknown_task_of_a_built_plan_only(unbuilt, rendered):
    record = gate(blocks=["PNT-S01-01-09"])
    code, lines, payload = unbuilt.add("park", record)
    assert (code, payload["dependents"]) == (0, [])
    assert len([line for line in lines if line.startswith("note: ") and "not checked" in line]) == 1
    assert unbuilt.entries("--plan", "Pantry")[0]["dependents"] == []
    assert _waits(unbuilt) == ["waits: PNT-S01-01-09"]
    _build(unbuilt, rendered)
    unbuilt.refused(lambda: unbuilt.add("park", record), "blocks", "PNT-S01-01-09")


@pytest.mark.parametrize("abbrev", ["3DP", "PNT-META", "META-PNT", "P_T", "P.T", "A B"])
def test_hold_takes_every_id_that_the_plan_holds(unbuilt, rendered, abbrev):
    session, task = f"{abbrev}-S01-01", f"{abbrev}-S01-01-02B"
    _build(unbuilt, {str(name).replace("PNT", abbrev): text.replace("PNT", abbrev) for name, text in rendered.items()})
    folder = next(unbuilt.plans.glob("Pantry/Sprint-01-*/Session-01-*"))
    recovery = folder / f"{session}-Recovery.md"
    text = recovery.read_text(encoding="utf-8")
    recovery.write_text(re.sub(r"(?m)^\| 2 \|", "| 2B |", text, count=1), encoding="utf-8")
    old = next(folder.glob(f"{session}-02-*.md"))
    text = old.read_text(encoding="utf-8").replace(f"{session}-02", task)
    old.unlink()
    (folder / old.name.replace(f"{session}-02", task)).write_text(text, encoding="utf-8")
    graph = _plan(unbuilt).load()
    if abbrev in ("3DP", "PNT-META"):
        assert task in graph.nodes
    # For another abbreviation the reader takes the step from the Recovery file, and writes its letter small.
    (task,) = [nid for nid in graph.nodes if nid.lower() == task.lower()]
    record = gate(blocks=[task, session, "session end"], source={"where": session, "task": task})
    if " " not in abbrev:       # only a built plan can tell an id with a space from free text
        assert unbuilt.add("park", record, plan="Attic")[0] == 0

    code, _, payload = unbuilt.add("park", record)
    assert code == 0, payload
    assert {task, f"{session}-01", f"{session}-END"} <= set(payload["dependents"])
    assert _hold(unbuilt).warnings == [f"warning: {line}" for line in graph.warnings]
    assert task in _runnable(unbuilt, session)["held"]
    known = f"{abbrev}-S01-01"
    lost = gate(blocks=[known, f"{abbrev}-S09-01", f"{abbrev}-S09-01-02B"])
    park = ("park", "--plan", "Pantry", "--lost-gate", "--record-file")
    before = unbuilt.ledger("Pantry").read_bytes()
    code, _, payload = unbuilt.run(*park, unbuilt.file({**lost, "blocks": [known, "the ninth session"]}))
    assert (code, "the ninth session" in payload["error"]) == (1, True), payload
    assert unbuilt.ledger("Pantry").read_bytes() == before
    code, _, payload = unbuilt.run(*park, unbuilt.file(lost))
    assert (code, payload["dependents"]) == (0, [node.id for node in graph.nodes.values() if not node.complete]), payload
    assert unbuilt.run("withdraw", "--plan", "Pantry", "--id", "D2", "--reason", "asked again")[0] == 0
    unbuilt.assume(used_by=[task])
    code, _, payload = unbuilt.answer("--id", "D3", "--letter", "B")
    assert (code, payload["notes"]) == (0, [])
    assert task in payload["affected"]["not_started"]


def test_hold_names_a_worktree_that_the_search_leaves_out(depths):
    main, deep, second, _shared, _dead = depths
    for project in (main, second):   # no ledger is found, and the only one may stand behind the dead link
        nodes, sessions, (note,) = _hold(project)
        assert (nodes, sessions, "is left out" in note, _place(deep) in note) == ({}, [], True, True)
    main.park(blocks=["PNT-S01-01-01"])
    main.edit("D1", blocks=["PNT-S01-01-01", "PNT-S09-09-09"])   # the plan lacks it, so the graph gives a line too
    for project in (main, second):
        first, *others = _hold(project).warnings
        for word in ("note: ", "is left out", _place(deep), plan_decisions.state_text(deep.plans)):
            assert word in first
        assert others
        assert not any("is left out" in line for line in others)
        argv = ("runnable", "--plan", "Pantry", "--session", "PNT-S01-01")
        lines, payload = _done(project, *argv)
        assert lines.count(first) == 1
        assert [*payload["notes"], *payload["warnings"]].count(first) == 1
        assert _done(project, *argv, "--json") == ([], payload)


def test_hold_without_a_ledger_is_empty(built, monkeypatch):
    def loaded(*_args, **_options):
        raise AssertionError("the graph was loaded")

    monkeypatch.setattr(plan_decisions, "load_graph", loaded)
    assert _hold(built) == ({}, [], [])


def test_hold_with_a_ledger_that_cannot_be_read(built):
    built.park()
    built.ledger().write_text("no json", encoding="utf-8")
    with pytest.raises(plan_decisions.LedgerError) as caught:
        _hold(built)
    assert caught.value.code == 2
    code, _, payload = built.run("runnable", "--plan", "Pantry", "--session", "PNT-S01-01")
    assert code == 2
    assert "Pantry.json" in payload["error"]


def test_hold_refuses_a_name_of_two_plan_folders(built):
    folders = [built.plans / plan / "Meta-PNT" for plan in ("Attic", "Cellar")]
    for folder in folders:
        folder.mkdir(parents=True)
    names = [plan_decisions.state_text(folder) for folder in folders]
    code, lines, payload = built.add("assume", decision(used_by=["PNT-S01-01"]), plan="Meta-PNT")
    assert code == 0
    (warning,) = _warnings(lines)
    assert all(name in warning for name in names)
    assert payload["notes"] == [warning]
    for act in (lambda: built.add("park", gate(), plan="Meta-PNT"),
                lambda: built.run("runnable", "--plan", "Meta-PNT", "--session", "PNT-S01-01")):
        built.refused(act, *names, plan="Meta-PNT")
    with pytest.raises(plan_decisions.LoopExit) as caught:
        plan_decisions.held_state(folders[0], _config(built))
    assert caught.value.code == 1
    payload = built.answered("--id", "D1", "--letter", "B", plan="Meta-PNT")
    assert payload["affected"] is None
    assert [entry["path"] for entry in payload["affected_unread"]] == names
    assert built.entries("--plan", "Meta-PNT")[0]["affected"] is None


# ------------------------------------------------------------------ apply and withdraw


def test_apply_stores_the_place_and_the_time(built):
    built.park()
    built.park()
    built.assume()
    built.answered("--id", "D1")
    built.answered("--id", "D3", "--letter", "A")
    assert [entry["applied"] for entry in built.entries("--plan", "Pantry")] == [None] * 3
    _, payload = _apply(built, "D1", "PNT-S01-02-01, step 2")
    applied = built.entries("--plan", "Pantry")[0]["applied"]
    assert applied == payload["applied"]
    assert applied == {"where": "PNT-S01-02-01, step 2", "at": built.read()["history"][-1]["at"]}
    assert built.record("D1")["status"] == "answered"

    def act(record_id: str, where: str = "x"):
        return lambda: built.run("apply", "--plan", "Pantry", "--id", record_id, "--where", where)

    built.refused(act("D1"), "D1", "applied already")
    built.refused(act("D2"), "D2", "open")
    built.refused(act("D3"), "D3", "confirmed")
    built.refused(act("D1", " "), "--where")
    _withdraw(built, "D2")
    built.refused(act("D2"), "D2", "withdrawn")


def test_apply_ends_a_pending_answer(built):
    built.park()
    built.assume()
    built.park()
    built.park()                                    # D4 stays open
    built.assume()
    built.answered("--id", "D1")
    built.answered("--id", "D2", "--letter", "B")
    built.answered("--id", "D3", "--reject")
    built.answered("--id", "D5", "--letter", "A")   # confirmed: it changes no work
    due = ["D1", "D2", "D3"]
    while due:
        assert plan_decisions.pending_answers(_ledger(built)) == [built.record(record_id) for record_id in due]
        _apply(built, due.pop(0))
    assert plan_decisions.pending_answers(_ledger(built)) == []
    assert plan_decisions.pending_answers(None) == []


def test_apply_keeps_a_rejected_gate_in_force(built):
    built.park(blocks=["PNT-S01-01"])
    built.answered("--id", "D1", "--reject")
    held, lines = _hold(built), plan_decisions.summary_lines(_ledger(built))
    assert held.nodes
    assert lines[0].startswith("Rejected gate D1 ")
    _apply(built, "D1")
    assert built.record("D1")["status"] == "rejected"
    assert _hold(built) == held
    assert plan_decisions.summary_lines(_ledger(built)) == lines


def test_withdraw_stores_the_reason_and_releases_a_rejected_gate(built):
    def act(record_id: str, reason: str = "x"):
        return lambda: built.run("withdraw", "--plan", "Pantry", "--id", record_id, "--reason", reason)

    built.assume()
    _withdraw(built, "D1", "Asked twice.")
    assert (built.record("D1")["status"], built.record("D1")["reason_withdrawn"]) == ("withdrawn", "Asked twice.")
    assert built.read()["history"][-1]["detail"] == "Asked twice."
    built.refused(act("D1"), "withdrawn already")

    built.park(blocks=["PNT-S01-01"])
    built.answered("--id", "D2", "--reject")
    _apply(built, "D2")
    assert _hold(built).nodes
    built.refused(act("D2", " "), "--reason")
    _withdraw(built, "D2")
    assert _hold(built) == ({}, [], [])

    built.park()
    built.assume()
    built.answered("--id", "D3")
    built.answered("--id", "D4", "--letter", "B")
    for record_id, status in (("D3", "answered"), ("D4", "overturned")):
        _apply(built, record_id)
        built.refused(act(record_id), record_id, status, "applied")


# ------------------------------------------------------------------ the affected work


def _group_lines(groups: dict) -> "list[str]":
    return [f"affected, {name}: {', '.join(groups[key]) or 'none'}" for name, key in (
        ("not started", "not_started"), ("in progress", "in_progress"), ("complete", "complete"))]


def _affected(lines) -> "list[str]":
    return [line for line in lines if line.startswith("affected")]


def test_affected_work_in_three_groups_over_two_sessions(built):
    plan = _plan(built)
    plan.depends("PNT-S01-01-02", "01")
    plan.depends("PNT-S01-02-02", "cross-session: PNT-S01-01-02")
    plan.status("PNT-S01-01-01", "COMPLETE")
    plan.status("PNT-S01-01-02", "IN_PROGRESS")
    built.assume(used_by=["PNT-S01-01-01"])
    built.assume()
    code, lines, payload = built.answer("--id", "D1", "--letter", "B")
    groups = {"not_started": ["PNT-S01-02-02"], "in_progress": ["PNT-S01-01-02"], "complete": ["PNT-S01-01-01"]}
    assert (code, payload["affected"], payload["affected_unread"], payload["notes"]) == (0, groups, [], [])
    assert _affected(lines) == _group_lines(groups)
    # An answer that overturns nothing has no groups.
    code, lines, payload = built.answer("--id", "D2", "--letter", "A")
    assert (code, payload["affected"], payload["affected_unread"], _affected(lines)) == (0, None, [], [])


def test_affected_work_of_list_follows_the_plan_files(built):
    plan = _plan(built)
    plan.depends("PNT-S01-01-02", "01")
    built.assume(used_by=["PNT-S01-01-01"])
    built.park()

    def listed() -> "tuple[dict, list[str]]":
        lines, payload = _done(built, "list", "--plan", "Pantry")
        first, second = payload["questions"]
        assert (second["affected"], second["affected_unread"]) == (None, [])
        assert built.entries("--plan", "Pantry") == [first, second]
        assert first["affected_unread"] == []
        return first["affected"], _affected(lines)

    assert listed() == (None, [])
    before = built.answered("--id", "D1", "--letter", "B")["affected"]
    assert before == {"not_started": ["PNT-S01-01-01", "PNT-S01-01-02"], "in_progress": [], "complete": []}
    assert listed() == (before, _group_lines(before))
    plan.status("PNT-S01-01-01", "COMPLETE")
    after = {"not_started": ["PNT-S01-01-02"], "in_progress": [], "complete": ["PNT-S01-01-01"]}
    assert listed() == (after, _group_lines(after))
    away = built.scratch / "away"
    plan.root.rename(away)
    affected, lines = listed()
    assert (affected, len(lines)) == (None, 1)
    assert "no checkout" in lines[0]
    away.rename(plan.root)
    assert listed() == (after, _group_lines(after))
    _apply(built, "D1")
    assert listed() == (None, [])


def test_affected_work_comes_from_every_checkout(own_repo):
    main, linked, _second = own_repo
    ahead = _plan(linked)
    ahead.status("PNT-S01-01-01", "COMPLETE")
    ahead.status("PNT-S01-01-02", "IN_PROGRESS")
    ahead.depends("PNT-S02-01-01", "cross-sprint: PNT-S01-01-01")
    main.assume(used_by=["PNT-S01-01-01", "PNT-S01-01-02"])
    groups = {"not_started": ["PNT-S02-01-01"], "in_progress": ["PNT-S01-01-02"], "complete": ["PNT-S01-01-01"]}
    assert main.answered("--id", "D1", "--letter", "B")["affected"] == groups
    assert main.ledger().is_file()
    assert not linked.ledger().exists()
    for project in (main, linked):
        lines, payload = _done(project, "list", "--plan", "Pantry")
        assert (payload["questions"][0]["affected"], payload["questions"][0]["affected_unread"]) == (groups, [])
        assert _affected(lines) == _group_lines(groups)

    ahead.root.rename(linked.scratch / "away")
    ahead.root.write_text("no folder", encoding="utf-8")
    behind = {"not_started": ["PNT-S01-01-01", "PNT-S01-01-02"], "in_progress": [], "complete": []}
    lines, payload = _done(main, "list", "--plan", "Pantry")
    (entry,) = payload["questions"]
    assert entry["affected"] == behind
    assert _affected(lines) == _group_lines(behind)
    (unread,) = entry["affected_unread"]
    assert unread["path"] == plan_decisions.state_text(ahead.root)
    assert unread["reason"]
    (warning,) = _warnings(lines)
    assert unread["path"] in warning
    assert unread["reason"] in warning


def test_affected_work_warns_of_a_user_that_is_in_no_plan(own_repo):
    main, linked, second = own_repo
    # The task stands in one checkout only, so it is known.
    for project in (main, second):
        _plan(project).task("PNT-S03-02-02").unlink()
        path = _plan(project).recovery("PNT-S03-02")
        text = path.read_text(encoding="utf-8")
        path.write_text(re.sub(r"(?m)^\| 2 \|.*\n", "", text, count=1), encoding="utf-8")
    main.assume(used_by=["PNT-S01-01-01", "PNT-S09-01-01", "the shelf note", "PNT-S03-02-02"])
    code, lines, payload = main.answer("--id", "D1", "--letter", "B")
    assert (code, payload["affected"]["not_started"]) == (0, ["PNT-S01-01-01", "PNT-S03-02-02"])

    def check(lines, payload) -> None:
        (warning,) = _warnings(lines)
        for word in ("D1", "used_by", "PNT-S09-01-01", "the shelf note"):
            assert word in warning
        assert "PNT-S01-01-01" not in warning
        assert "PNT-S03-02-02" not in warning
        assert payload["notes"] == [warning]

    check(lines, payload)
    for project in (main, linked):
        lines, payload = _done(project, "list", "--plan", "Pantry")
        check(lines, payload)
        assert set(payload["questions"][0]) == {*project.entries("--plan", "Pantry")[0]}
        assert not any("warn" in key or "unknown" in key for key in payload["questions"][0])
    _apply(main, "D1")
    lines, payload = _done(main, "list", "--plan", "Pantry")
    assert (_warnings(lines), payload["notes"]) == ([], [])


# ------------------------------------------------------------------ the final message


def test_summary_lines_are_exact(built):
    built.assume(question="Which\n  wood?", effect="It sets the wood.")
    built.assume(based_on=["D1"], recommended="B", question="Which nail?")
    built.park(blocks=["PNT-S01-01-02"], question="May the run\nbuy wood?")
    built.park(gate_class="accept-failure", question="Waive the\n\ncheck?")
    built.park(gate_class="person-act", question="Who signs?", blocks=[])
    built.assume(question="Which paint?", based_on=["D1"], effect="It sets the paint.")
    built.answered("--id", "D4", "--reject")
    ledger = plan_decisions.state_text(built.ledger())
    ending = ["Answer: /planwise run --answer Pantry", f"Ledger: {ledger}"]
    gates = ["Parked gate D3 (money): May the run buy wood? | holds: PNT-S01-01-02, PNT-S01-01-END",
             "Parked gate D5 (person-act): Who signs? | holds: nothing",
             "Rejected gate D4 (accept-failure): Waive the check? | the plan needs a change"]
    later = ["Assumed D2: (B) Pine | effect: not stated", "Assumed D6: (A) Oak | effect: It sets the paint."]
    assert plan_decisions.summary_lines(_ledger(built)) == [
        *gates, "Assumed D1: (A) Oak | effect: It sets the wood.", *later, *ending]
    built.answered("--id", "D1", "--letter", "B")
    assert [record["status"] for record in built.read()["records"] if record["based_on"]] == ["stale", "stale"]
    assert plan_decisions.summary_lines(_ledger(built)) == [*gates, *later, *ending]


def test_summary_of_a_plan_that_is_not_built_names_the_blocks(unbuilt):
    unbuilt.park(blocks=["plan"])
    unbuilt.park(blocks=["PNT-S01-01-02"])
    lines = plan_decisions.summary_lines(_ledger(unbuilt))
    assert [line.rsplit(" | ", 1)[1] for line in lines[:2]] == ["holds: plan", "holds: PNT-S01-01-02"]
    assert _waits(unbuilt) == ["waits: plan", "waits: PNT-S01-01-02"]


def test_summary_of_reviewed_records_is_empty(built):
    built.assume()
    built.assume()
    built.park()
    built.assume()
    built.answered("--id", "D1", "--letter", "A")
    built.answered("--id", "D2", "--letter", "B")
    built.answered("--id", "D3")
    _withdraw(built, "D4")
    assert plan_decisions.summary_lines(_ledger(built)) == []
    assert plan_decisions.summary_lines(None) == []


# ------------------------------------------------------------------ the policy section

PLUGIN = SCRIPTS.parent
POLICY = PLUGIN / "references" / "auto-mode-policy.md"
GATE_ROW = re.compile(r"(?m)^\| `([^`]+)` \|.*\n")


def _gate_section(text: str) -> str:
    """The section on real user gates alone, up to the next heading of its level."""
    parts = text.split("\n## § Real User Gates\n")
    assert len(parts) == 2, f"the policy holds {len(parts) - 1} sections on real user gates"
    return parts[1].split("\n## ", 1)[0]


def _policy_section() -> str:
    return _gate_section(POLICY.read_text(encoding="utf-8"))


def _folded_section() -> str:
    return " ".join(_policy_section().split())


def _check_classes(section: str) -> None:
    names = GATE_ROW.findall(section)
    missing = sorted(set(plan_decisions.GATE_CLASSES) - set(names))
    extra = sorted(set(names) - set(plan_decisions.GATE_CLASSES))
    assert not missing and not extra, f"missing in the table: {missing}, extra in the table: {extra}"
    assert len(names) == len(set(names)), f"a class stands twice: {names}"


def test_policy_classes_equal_the_constant():
    _check_classes(_policy_section())


def test_policy_comparison_fails_on_a_removed_and_on_an_added_row():
    section = _policy_section()
    rows = list(GATE_ROW.finditer(section))
    assert rows
    for row in rows:
        with pytest.raises(AssertionError, match=re.escape(f"missing in the table: ['{row[1]}'], extra in the table: []")):
            _check_classes(section.replace(row[0], ""))
    last = rows[-1][0]
    with pytest.raises(AssertionError, match=re.escape("missing in the table: [], extra in the table: ['taste']")):
        _check_classes(section.replace(last, last + "| `taste` | Only the user likes oak. |\n"))
    with pytest.raises(AssertionError, match="a class stands twice"):
        _check_classes(section.replace(last, last * 2))


def test_policy_table_has_one_home():
    spans = [f"`{name}`" for name in plan_decisions.GATE_CLASSES]
    texts = {path: path.read_text(encoding="utf-8") for path in PLUGIN.rglob("*.md")}
    homes = [path for path, text in texts.items() if all(span in text for span in spans)]
    assert homes == [POLICY]


def test_policy_reads_the_motto_before_it_settles_or_parks():
    section = _policy_section()
    motto = section.index("(do-the-hard-things.md)")
    for command in ("assume", "park"):
        assert motto < section.index(f"`scripts/plan_decisions.py {command}`"), command


def test_policy_declared_gate_and_refused_call_are_fixed():
    section = _folded_section()
    assert "A row of a `## User-Action Gate` table in an Orchestration is always a gate" in section
    assert f"**A refused tool call.** Its class is always `{plan_decisions.PERMISSION}`." in section


def test_policy_only_the_driving_turn_calls_the_script():
    section = _folded_section()
    assert "Only the turn that drives the chain or the run calls `scripts/plan_decisions.py`." in section
    assert "No subagent and no workflow agent calls the script." in section


# ------------------------------------------------------------------ the key set to stop


def test_stop_keeps_a_ledger_that_exists_in_use(built):
    built.park(blocks=["PNT-S01-01-01"])
    built.assume()
    before = _hold(built)
    assert "PNT-S01-01-01" in before.nodes
    built.config.write_text(CONFIG.replace("auto_run_decisions: recommend", "auto_run_decisions: stop"),
                            encoding="utf-8")
    assert _hold(built) == before
    built.refused(lambda: built.add("assume", decision()), "context.auto_run_decisions")
    built.refused(lambda: built.add("park", gate()), "context.auto_run_decisions")
    assert [entry["id"] for entry in built.entries("--plan", "Pantry")] == ["D1", "D2"]
    assert _runnable(built, "PNT-S01-01")["held"] == ["PNT-S01-01-01"]
    _withdraw(built, "D2")
    built.answered("--id", "D1")
    _apply(built, "D1")
    assert (built.record("D1")["status"], built.record("D2")["status"]) == ("answered", "withdrawn")


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))
