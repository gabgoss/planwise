#!/usr/bin/env python3
"""A replay of one measured auto run that stopped five times to ask a question.

The replay walks a plan of the real renderer from its first session to its end. It does what the run
handler orders a turn to do, and it drives `auto_run.py`, `plan_decisions.py` and `plan_chain.py`
through their command lines, each call as a child process. The same questions now stand in the
decision ledger, and the run stops only when nothing else can run.

One module-scoped fixture walks the run once and stores the result of each call. Each test reads the
stored results. The replay itself asserts nothing, so a broken script turns tests red and not the fixture.

`PLANWISE_MEASURED_CASE_ROOT` points the replay at another copy of the plugin folder.

Run with:  python -m pytest tests/test_decisions_measured_case.py -q
"""

import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import NamedTuple

import pytest

PLUGIN = Path(
    os.environ.get("PLANWISE_MEASURED_CASE_ROOT")
    or Path(__file__).resolve().parent.parent / "plugins" / "planwise"
)
SCRIPTS = PLUGIN / "scripts"
sys.path.insert(0, str(SCRIPTS))

import scaffold_plan
from temp_tree import remove_tree

CONFIG_YAML = """project:
  name: "MeasuredCaseProject"
  planwise_root: planwise
  plans_dir: Plans
  backlog_dir: Backlog
  index_files:
    backlog: "00-Index-Backlog.md"
context:
  auto_run_land: off
"""
CHAIN_KEYS = "  plan_auto_run: true\n  skip_review: false\n"
HUB_HEADER = (
    "| ID | Title | Priority | Status | Domain | Created | Blocks | Score | File |\n"
    "|----|-------|----------|--------|--------|---------|--------|-------|------|\n"
)
PLAN_ARG = "planwise/Plans/Pantry/PNT-Master-Plan.md"
FIRST = "PNT-S01-01"
SECOND = "PNT-S02-01"
REVIEW, RECORD, VERDICT, NOTE = (f"{SECOND}-{number:02d}" for number in (2, 3, 4, 5))
GATE_ROW_START = "| <!-- FILL: {gate id}"
GATE_ROW = (
    f"| G-S02-01 | {RECORD} | The run sheet of the paid lab session | done, not done | "
    "Task 3 records the session | The gate stays `OPEN` and the task does not proceed |"
)
RUN_MARKER_RE = re.compile(r"PLANWISE AUTO RUN: run=\S+ seq=[0-9]+ phase=(?P<phase>[a-z]+) state=\S+")
OVERTURNED_LABEL = "decision-overturned-D3"
CANDIDATE_BLOCK = """- label: {label}
  class: bug
  claim: {claim}
  paths: src/review.py
  acceptance: the file holds what the user chose
  source: {session}-Orchestration.md {session}
  blocks-session: no

"""
FACTSHEET = f"""### {OVERTURNED_LABEL}
DISPOSITION:   RESOLVED
EVIDENCE:      the user accepted the fixes that stand, so nothing is left to repair
"""


def choices(*texts: str) -> list[dict]:
    return [{"letter": letter, "text": text} for letter, text in zip("ABC", texts, strict=False)]


# The questions of the measured run. A record with a gate class is parked, and any other one is assumed.
RECORDS = {
    "D1": {"question": "The 13th review round of the checker found seven gaps. How does the checker go on?",
           "choices": choices("Replace the text rules with a script", "Repair three findings and accept four",
                              "Keep all of it as text"),
           "recommended": "A", "reason": "A script ends the rounds", "effect": "the checker becomes a script",
           "used_by": ["PNT-S01-01-01"]},
    "D2": {"question": "The 3rd review round of the kit found a wrong match. What happens to the matching?",
           "choices": choices("Drop the automatic matching", "Keep it and fix it", "Accept it and check by hand"),
           "recommended": "A", "reason": "The matching saves little", "effect": "the kit matches nothing by itself",
           "used_by": [REVIEW]},
    "D3": {"question": "Does the review go on?",
           "choices": choices("Review on until no finding is left, with at most 3 rounds", "Accept the fixes"),
           "recommended": "A", "reason": "The criterion asks for a clean round", "effect": "up to 3 more rounds",
           "used_by": [REVIEW]},
    "D4": {"question": "Run the paid lab session, then say done.", "gate_class": "person-act", "blocks": [RECORD],
           "context": "G-S02-01: a person runs the paid lab session by hand."},
    "D5": {"question": "The verdict is FAIL. Is the first defect fixed?",
           "choices": choices("Fix the first defect in one change", "Leave it"),
           "recommended": "A", "reason": "The defect is known", "effect": "one change to the module",
           "used_by": [VERDICT]},
    "D6": {"question": "The verdict is FAIL. Is the recorded run graded again?",
           "choices": choices("Grade the recorded run again for free", "Leave it"),
           "recommended": "A", "reason": "The grading costs nothing", "effect": "a second grade of the same run",
           "used_by": [VERDICT]},
    "D7": {"question": "The verdict is FAIL. Is the failed claim accepted?", "gate_class": "accept-failure",
           "choices": choices("Accept the failed claim", "Keep the criterion open"), "recommended": "A",
           "blocks": ["session end"], "held_paths": ["src/verdict.py"], "source": {"where": SECOND}},
    "D8": {"question": "Does the paid session run a second time?", "gate_class": "money",
           "choices": choices("Run it a second time", "Do not run it again"), "recommended": "B",
           "blocks": [], "source": {"where": SECOND}},
    "D9": {"question": "Who posted the three issues?", "gate_class": "person-fact", "blocks": [],
           "source": {"where": SECOND}},
}
ANSWERS = {"D1": "A", "D2": "A", "D3": "B", "D4": "done", "D7": "A", "D8": "None",
           "D9": "I did post issues on gh, all good on other answers"}
LETTERS = {"D1": "A", "D2": "A", "D3": "B", "D7": "A"}


class Call(NamedTuple):
    """The result of one child process: its exit code, its text lines, its last JSON object and its stderr."""

    code: int
    lines: list[str]
    payload: dict
    err: str


def by_id(listing: Call) -> dict[str, dict]:
    """The entries of a `list --json` call by their record id."""
    return {entry["id"]: entry for entry in listing.payload.get("questions", [])}


def marker_phase(call: Call) -> "str | None":
    """The phase of the auto-run marker when the last text line of the call is one, else None."""
    match = RUN_MARKER_RE.fullmatch(call.lines[-1]) if call.lines else None
    return match["phase"] if match else None


def plan_spec() -> dict:
    def task(n, name, deps, out):
        return {"number": n, "name": name, "title": name, "agent": "Sonnet", "estimate_k": 20,
                "depends_on": deps, "outputs": [out],
                "required_context": [{"priority": 1, "path": "src/readme.py", "kib": 1.0,
                                      "tokens_k": 0.4, "purpose": "the module"}]}

    def session(n, name, prerequisite, tasks, **extra):
        return {"number": n, "name": name, "objective": name, "mode": "DIRECT",
                "prerequisite": prerequisite, "tasks": tasks, **extra}

    return {"plan_name": "Pantry", "abbrev": "PNT", "created": "2030-01-15", "ordering": "none",
            "resolves": "none", "dependencies": [], "decisions": [],
            "sprints": [
                {"number": 1, "name": "Build", "purpose": "Build", "sessions": [
                    session(1, "Tool", "None", [task(1, "Checker", [], "src/checker.py")])]},
                {"number": 2, "name": "Proof", "purpose": "Proof", "sessions": [
                    session(1, "LiveRun", "PNT-S01-01 COMPLETE", [
                        task(1, "Kit", [], "src/kit.py"),
                        task(2, "Review", [1], "src/review.py"),
                        task(3, "Record", [2], "src/record.py"),
                        task(4, "Verdict", [3], "src/verdict.py"),
                        task(5, "Note", [2], "src/note.py")],
                        optional_sections=["User-Action Gate"])]}]}


class Project:
    """A throwaway project with the plan Pantry, and the calls and edits of a turn."""

    def __init__(self, base: Path, extra_keys: str = ""):
        self.root = base / "project"
        self.home = base / "home"
        self.inputs = base / "inputs"
        self.plans = self.root / "planwise" / "Plans"
        backlog = self.root / "planwise" / "Backlog"
        for folder in (self.home, self.inputs, self.plans, backlog, self.root / "src"):
            folder.mkdir(parents=True)
        self.config = self.root / "planwise" / "config.yaml"
        self.config.write_text(CONFIG_YAML + extra_keys, encoding="utf-8")
        (backlog / "00-Index-Backlog.md").write_text(HUB_HEADER, encoding="utf-8")
        files, _notes = scaffold_plan.render_all(plan_spec(), scaffold_plan.DEFAULT_TEMPLATES)
        scaffold_plan.write_tree(files, self.plans / "Pantry")
        self.ledger = self.plans / "Plan-Decisions" / "Pantry.json"
        self._replace(f"{SECOND}-Orchestration.md", GATE_ROW_START, None, GATE_ROW)

    # The scripts -----------------------------------------------------------

    def call(self, script: str, *argv: str) -> Call:
        env = dict(os.environ, HOME=str(self.home), USERPROFILE=str(self.home), CLAUDE_CONFIG_DIR=str(self.home),
                   PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1")
        done = subprocess.run([sys.executable, "-B", str(SCRIPTS / script), "--config", str(self.config), *argv],
                              cwd=self.root, env=env, capture_output=True, text=True, encoding="utf-8", check=False)
        lines = done.stdout.strip().splitlines()
        try:
            payload = json.loads(lines[-1])
        except (IndexError, ValueError):  # a traceback: the tests then read the exit code and stderr
            return Call(done.returncode, lines, {}, done.stderr)
        return Call(done.returncode, lines[:-1], payload, done.stderr)

    def auto(self, *argv: str) -> Call:
        return self.call("auto_run.py", *argv)

    def decide(self, command: str, *argv: str) -> Call:
        return self.call("plan_decisions.py", command, "--plan", "Pantry", *argv)

    def add(self, record_id: str, command: "str | None" = None) -> Call:
        """Record one question of RECORDS, with the command that its class asks for."""
        record = RECORDS[record_id]
        path = self.inputs / f"{record_id}.json"
        path.write_text(json.dumps(record), encoding="utf-8")
        command = command or ("park" if "gate_class" in record else "assume")
        return self.decide(command, "--record-file", str(path))

    def answer(self, record_id: str) -> Call:
        path = self.inputs / f"{record_id}-answer.txt"
        path.write_bytes(ANSWERS[record_id].encode("utf-8"))
        letter = ["--letter", LETTERS[record_id]] if record_id in LETTERS else []
        return self.decide("answer", "--id", record_id, "--text-file", str(path), *letter)

    def apply(self, record_id: str) -> Call:
        return self.decide("apply", "--id", record_id, "--where", SECOND)

    # The files of the turn ---------------------------------------------------

    def find(self, name: str) -> Path:
        return next((self.plans / "Pantry").rglob(name))

    def _replace(self, name: str, start: str, old: "str | None", new: str) -> None:
        """Replace `old`, or with None the whole line, in the one line of a plan file that begins with `start`."""
        path = self.find(name)
        lines = path.read_bytes().decode("utf-8").split("\n")
        hits = [index for index, line in enumerate(lines) if line.startswith(start) and (old is None or old in line)]
        assert len(hits) == 1, f"{start!r} with {old!r} in {name}: {len(hits)} lines"
        line = lines[hits[0]]
        end = "\r" if line.endswith("\r") else ""
        lines[hits[0]] = new + end if old is None else line.replace(old, new, 1)
        path.write_bytes("\n".join(lines).encode("utf-8"))

    def finish_task(self, session: str, number: int, output: str) -> None:
        """Write the output of a task and set its row of the Recovery table."""
        (self.root / "src" / output).write_bytes(f"DONE = {number}\n".encode())
        self._replace(f"{session}-Recovery.md", f"| {number} |", "PENDING", "COMPLETE")

    def finish_session(self, sprint: int) -> None:
        self._replace("PNT-Master-Plan.md", f"| Sprint-{sprint:02d} | Session-", "⏳ NOT STARTED", "✅ COMPLETE")

    def candidates(self, session: str, attempt: int, *blocks: tuple[str, str]) -> Path:
        folder = self.find(f"{session}-Orchestration.md").parent / "Outputs"
        folder.mkdir(exist_ok=True)
        path = folder / f"{session}-Candidates-{attempt}.md"
        path.write_text("".join(CANDIDATE_BLOCK.format(label=label, claim=claim, session=session)
                                for label, claim in blocks), encoding="utf-8")
        return path


class Walk:
    """The stored results of the replay: `calls` by name, and the facts read between two calls."""

    def __init__(self, project: Project):
        self.project = project
        self.calls: dict[str, Call] = {}
        self.expected: dict[str, int] = {}  # the exit code that each call must give
        self.unchanged: dict[str, tuple[bytes, bytes]] = {}  # a file before and after a refused call
        self._replay()

    def _do(self, name: str, call: Call, code: int = 0) -> Call:
        self.calls[name], self.expected[name] = call, code
        return call

    def _refused(self, name: str, path: Path, run) -> None:
        before = path.read_bytes()
        self._do(name, run(), 1)
        self.unchanged[name] = (before, path.read_bytes())

    def _replay(self) -> None:
        p, do = self.project, self._do
        # The first session: one assumed decision.
        run = do("init", p.auto("--init", "--plan", PLAN_ARG)).payload["run"]
        self.run = run
        state = p.plans / "Plan-Runs" / f"{run}.json"
        ran = ("--run", run)
        parked = ("--boundary", *ran, "--outcome", "PARKED")
        complete = ("--boundary", *ran, "--outcome", "COMPLETE")
        do("enter first", p.auto("--enter", *ran))
        do("add D1", p.add("D1"))
        p.finish_task(FIRST, 1, "checker.py")
        p.finish_session(1)
        do("close first", p.auto(*complete))

        # The second session up to its declared gate.
        do("enter attempt 1", p.auto("--enter", *ran))
        p.finish_task(SECOND, 1, "kit.py")
        do("add D2", p.add("D2"))
        do("add D3", p.add("D3"))
        p.finish_task(SECOND, 2, "review.py")
        do("runnable before", p.decide("runnable", "--session", SECOND))
        do("add D4", p.add("D4"))
        do("runnable after", p.decide("runnable", "--session", SECOND))
        self._refused("park early", state, lambda: p.auto(*parked))
        p.finish_task(SECOND, 5, "note.py")
        do("first stop", p.auto(*parked), 1)

        # The user answers, and the run goes on.
        self._refused("resume early", state, lambda: p.auto("--resume", *ran))
        for record_id in ("D1", "D2", "D3", "D4"):
            do(f"answer {record_id}", p.answer(record_id))
        self.listed_midway = by_id(do("list midway", p.decide("list", "--json")))
        do("resume 1", p.auto("--resume", *ran))
        do("enter attempt 2", p.auto("--enter", *ran))
        do("apply D4", p.apply("D4"))
        candidates = p.candidates(SECOND, 2, (OVERTURNED_LABEL, f"The user chose {ANSWERS['D3']} on D3"))
        factsheet = p.inputs / "factsheet.md"
        factsheet.write_text(FACTSHEET, encoding="utf-8")
        do("admit", p.auto("--admit", *ran, "--count", "1"))
        do("apply D3", p.apply("D3"))

        # The FAIL verdict: two decisions to settle, and three gates of the user.
        p.finish_task(SECOND, 3, "record.py")
        p.finish_task(SECOND, 4, "verdict.py")
        do("add D5", p.add("D5"))
        do("add D6", p.add("D6"))
        for record_id in ("D7", "D8", "D9"):
            self._refused(f"assume {record_id}", p.ledger, lambda name=record_id: p.add(name, "assume"))
        for record_id in ("D7", "D8", "D9"):
            do(f"add {record_id}", p.add(record_id))
        do("second stop", p.auto(*parked, "--candidates-file", str(candidates), "--factsheet", str(factsheet),
                                 "--verdict", "FAIL"), 1)
        for record_id in ("D7", "D8", "D9"):
            do(f"answer {record_id}", p.answer(record_id))
        do("resume 2", p.auto("--resume", *ran))
        do("enter attempt 3", p.auto("--enter", *ran))
        for record_id in ("D7", "D8", "D9"):
            do(f"apply {record_id}", p.apply(record_id))
        p.finish_session(2)
        do("close second", p.auto(*complete))

        self.state = json.loads(state.read_text(encoding="utf-8"))
        self.listed = by_id(do("list at the end", p.decide("list", "--json")))


@pytest.fixture
def folder():
    path = Path(tempfile.mkdtemp(prefix="measured_case_"))
    yield path
    remove_tree(path)


@pytest.fixture(scope="module")
def walk():
    path = Path(tempfile.mkdtemp(prefix="measured_walk_"))
    try:
        yield Walk(Project(path))
    finally:
        remove_tree(path)


def stop_reasons(walk: Walk) -> list[str]:
    """The reason of each stop in the state history. The normal end of the plan writes no stop row."""
    return [row["detail"].split(":")[0] for row in walk.state["history"] if row["event"].startswith("stop")]


def waiting_ids(call: Call) -> list[str]:
    """The records that a final message names, in its order, whatever the message says about them."""
    return re.findall(r"^(?:Parked gate|Rejected gate|Assumed|Answer not applied:) (D[0-9]+)\b",
                      "\n".join(call.lines), re.MULTILINE)


def assert_answer_command(walk: Walk, call: Call) -> None:
    assert call.lines.count("Answer: /planwise run --answer Pantry") == 1, call.lines
    assert call.lines.count(f"Ledger: {walk.project.ledger.resolve().as_posix()}") == 1, call.lines


def assert_entered(call: Call, attempt: int, *answered: str) -> None:
    """The call opened the held session again and printed the answer of each named record, as typed."""
    assert call.code == 0, call
    assert (call.payload["session"], call.payload["attempt"]) == (SECOND, attempt)
    heads = [index for index, line in enumerate(call.lines) if line.startswith("New answer: ")]
    blocks = [(call.lines[index].split()[2], call.lines[index + 1]) for index in heads]
    assert blocks == [(record_id, f"  | {ANSWERS[record_id]}") for record_id in answered]


def test_measured_each_call_gives_the_expected_exit_code(walk):
    wrong = {name: call for name, call in walk.calls.items() if call.code != walk.expected[name]}
    assert not wrong


def test_measured_no_question_stops_the_run(walk):
    assert "Decisions: recommend" in walk.calls["enter first"].lines  # the config does not name the key
    for record_id in RECORDS:  # neither `assume` nor `park` stops the run or prints a marker
        call = walk.calls[f"add {record_id}"]
        assert (call.code, marker_phase(call)) == (0, None), call
    kinds = {record_id: entry["kind"] for record_id, entry in walk.listed.items()}
    assert kinds == {record_id: "gate" if "gate_class" in record else "assumed"
                     for record_id, record in RECORDS.items()}
    assert {record_id: entry["question"] for record_id, entry in walk.listed.items()} == {
        record_id: record["question"] for record_id, record in RECORDS.items()}


def test_measured_the_run_stops_twice_on_parked_gates(walk):
    assert stop_reasons(walk) == ["parked-gates", "parked-gates"]
    for name in ("first stop", "second stop"):
        call = walk.calls[name]
        assert (call.code, call.payload.get("stop"), marker_phase(call)) == (1, "parked-gates", "stopped"), name


def test_measured_the_task_with_no_tie_to_the_gate_can_run(walk):
    before, after = walk.calls["runnable before"].payload, walk.calls["runnable after"].payload
    assert (before["runnable"], before["held"]) == ([RECORD, NOTE], [])
    assert (after["runnable"], after["waiting"], after["held"]) == ([NOTE], [], [RECORD, VERDICT])
    assert after["gates"] == {RECORD: ["D4"], VERDICT: ["D4"]}


def test_measured_parked_is_refused_while_a_task_can_run(walk):
    call = walk.calls["park early"]
    assert (call.code, call.payload.get("refusal"), call.payload.get("runnable")) == (
        1, "parked-work-can-run", [NOTE])
    assert "PLANWISE AUTO RUN:" not in "\n".join(call.lines)
    before, after = walk.unchanged["park early"]
    assert before == after


def test_measured_the_first_stop_names_what_waits(walk):
    call = walk.calls["first stop"]
    assert waiting_ids(call) == ["D4", "D1", "D2", "D3"]
    assert_answer_command(walk, call)


def test_measured_the_second_stop_names_no_answered_record(walk):
    call = walk.calls["second stop"]
    assert waiting_ids(call) == ["D7", "D8", "D9", "D5", "D6"]
    assert_answer_command(walk, call)


def test_measured_a_resume_needs_an_answer(walk):
    early = walk.calls["resume early"]
    assert (early.code, early.payload.get("refusal"), marker_phase(early)) == (1, "parked-gates", None)
    before, after = walk.unchanged["resume early"]
    assert before == after
    for name in ("resume 1", "resume 2"):
        assert (walk.calls[name].code, marker_phase(walk.calls[name])) == (0, "run"), walk.calls[name]


def test_measured_each_answer_opens_the_held_session(walk):
    assert walk.calls["enter attempt 1"].payload["session"] == SECOND
    assert_entered(walk.calls["enter attempt 2"], 2, "D3", "D4")
    assert_entered(walk.calls["enter attempt 3"], 3, "D7", "D8", "D9")


def test_measured_each_answer_is_stored_as_typed(walk):
    stored = {record_id: entry["answer"] for record_id, entry in walk.listed.items() if entry["answer"]}
    assert {record_id: answer["text"] for record_id, answer in stored.items()} == ANSWERS
    assert {record_id: answer["letter"] for record_id, answer in stored.items() if answer["letter"]} == LETTERS
    for record_id, answer in stored.items():
        assert re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", answer["date"]), record_id


def test_measured_an_overturned_decision_names_the_finished_work(walk):
    entry = walk.listed_midway["D3"]
    assert (entry["status"], entry["recommended"], entry["answer"]["letter"]) == ("overturned", "A", "B")
    assert entry["choices"] == RECORDS["D3"]["choices"]
    assert REVIEW in entry["affected"]["complete"]
    assert walk.calls["answer D3"].payload["affected"] == entry["affected"]


def test_measured_the_gates_of_a_failed_verdict_are_never_assumed(walk):
    for record_id in ("D7", "D8", "D9"):
        call = walk.calls[f"assume {record_id}"]
        assert call.code == 1, call
        assert "a question of a gate class stays with the user" in call.payload["error"]
        before, after = walk.unchanged[f"assume {record_id}"]
        assert before == after, record_id
        assert walk.calls[f"add {record_id}"].code == 0, record_id
        assert walk.listed[record_id]["gate_class"] == RECORDS[record_id]["gate_class"]


def test_measured_the_run_ends_with_two_unreviewed_decisions(walk):
    # The verdict stays FAIL after the user accepted the open claim, so the end is not a plain `plan-complete`.
    assert walk.state["last_verdict"] == "FAIL"
    assert (walk.state["phase"], walk.state["stop"]["reason"]) == ("done", "plan-complete-open-items")
    assert walk.state["stop"]["open_items"] == [] and "open_gates" not in walk.state["stop"]
    assert marker_phase(walk.calls["close second"]) == "done"
    assert walk.state["items"] == {}  # the overturned decision left nothing to repair, so no item was filed
    statuses = {record_id: entry["status"] for record_id, entry in walk.listed.items()}
    assert statuses == {"D1": "confirmed", "D2": "confirmed", "D3": "overturned", "D4": "answered",
                        "D5": "assumed", "D6": "assumed", "D7": "answered", "D8": "answered", "D9": "answered"}


def test_measured_a_candidate_count_mismatch_still_stops(folder):
    p = Project(folder)
    run = p.auto("--init", "--plan", PLAN_ARG).payload["run"]
    assert p.auto("--enter", "--run", run).payload["session"] == FIRST
    p.finish_task(FIRST, 1, "checker.py")
    p.finish_session(1)
    path = p.candidates(FIRST, 1, ("miscount", "the checker counts one row twice"),
                        ("lost-row", "the checker skips the last row"))
    call = p.auto("--boundary", "--run", run, "--outcome", "COMPLETE", "--candidates-file", str(path))
    assert (call.code, call.payload.get("stop"), marker_phase(call)) == (1, "candidate-count-mismatch", "stopped"), call


def test_measured_a_plan_chain_goes_on_with_an_open_gate(folder):
    p = Project(folder, CHAIN_KEYS)
    design = p.plans / "Pantry" / "PNT-Design-Document.md"
    design.write_text("# Pantry design\n\nBuild the pantry.\n", encoding="utf-8")
    manifest = p.plans / "Plan-Build" / "Pantry" / "PNT-build-manifest.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_text("{}", encoding="utf-8")
    parked = p.add("D4")  # the first record of this ledger, so its id is D1
    assert (parked.code, list(by_id(p.decide("list", "--json")))) == (0, ["D1"]), parked
    started = p.call("plan_chain.py", "--init", "--input", "prompt", "--mode", "unattended")
    assert started.code == 0, started

    def boundary(stage: str, *argv: str) -> Call:
        return p.call("plan_chain.py", "--boundary", "--run", started.payload["run"], "--stage", stage, *argv)

    call = boundary("design", "--plan", str(p.find("PNT-Master-Plan.md")), "--design", str(design))
    assert call.code == 0, call
    call = boundary("author", "--sprint", "2", "--last-sprint", "--lint-exit", "0")
    assert call.code == 0, call
    call = boundary("review", "--verdict", "clean", "--parked", "D1")
    assert (call.code, marker_phase(call)) == (0, "run"), call
    assert waiting_ids(call) == ["D1"], call.lines
    assert "Answer: /planwise run --answer Pantry" in call.lines
