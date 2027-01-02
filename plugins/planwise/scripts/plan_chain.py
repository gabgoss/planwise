"""Chain-state writer for an unattended `/planwise plan` chain.

A plan chain carries one `/planwise plan` call from the design through the
authoring sprints, an optional review and one fix pass, into the auto run.
This script owns the chain state file `{plans_dir}/Plan-Chains/{YYYYMMDD-HHMMSS}.json`,
one file per chain, and is its only writer. The hooks module reads the marker
line this script prints and the `gate` record in the state file, and starts the
next turn.

Actions, each printing short human lines and then ONE final line that is a
single-line JSON object:

  --init      create the chain: record the input class, the mode, the two
              chain keys and the first gate, and print the marker with
              stage=design
  --boundary  record the end of one stage (--stage names it, and it must be
              the state's stage), write the next gate and print the next
              marker. The last-sprint author boundary checks the build
              manifest, the Master Plan status, the first open session and
              the lint exit code. When the chain hands off to the run, the
              script runs `auto_run.py --init` and prints the child's marker
              as its own last line
  --stop      record a stop reason and the stage it stopped from, set
              stage=stopped and print the marker
  --resume    move a stopped chain back to the stage it stopped from, write
              that stage's gate and print its marker; refuses any other stage
  --status    print one chain, or list every chain, in plain lines; never
              prints a marker line and writes nothing

The marker is the last text line before the JSON line of --init, --boundary,
--stop and --resume, from MARKER_FORMAT. `seq` is the length of the state's history.
The close boundary ends the chain at stage `done` with no marker line.

A question that only the user can answer waits as a gate in the decision ledger of
the plan, which `plan_decisions.py` writes. This script changes no record of the ledger. The plan
is the recorded `plan`, else the recorded `plan_name`, and a chain with neither has no ledger:

  --parked <ids>  names open or rejected gates, as in `D1,D2`. It goes with
                  --boundary --stage review --verdict clean or findings, and
                  --stop --reason parked-gates needs it. Any other id is refused
  --plan-name     goes with --init, and also with --stop and --boundary --stage
                  design. There it records the plan name of a chain that has
                  none, so that its ledger can be found. A recorded name is
                  never replaced
  parked-gates    the stop reason of a chain that waits for an answer. The
                  hand-off also stops with it, when `auto_run.py --init` finds
                  every open session held
  gate-names-no-task
                  the refusal of a gate whose `blocks` name no task and no
                  session of the built plan. The last-sprint boundary, the
                  verdict clean and the fix boundary check it before a run
                  starts. The state file keeps its bytes, apart from the new id
                  of a gate that was asked again
  gate-not-in-ledger
                  the refusal of a chain whose recorded gate stands in no copy of
                  the ledger. A ledger never deletes a record, so the file is lost
                  or is another one. --resume checks stop.gates, and the fix
                  boundary checks review.parked. The question and the blocks
                  decide, and a gate that was asked again counts under its new
                  id while it waits, and with any status when it was parked after
                  the recorded one. The state file keeps its bytes. The next
                  --stop writes the new id into the state. So does the next
                  --resume or fix boundary that misses no gate, also when it
                  then refuses an open gate or one that names no task
  review.parked   the optional state key with the gates of --parked at the review.
                  Each gate holds its id, its question, its blocks and the time
                  at which it was parked. A list of ids, as an older script wrote
                  it, still loads. Then the id decides
  stop.gates      the optional state key with the gates of a parked-gates stop,
                  in the same two forms.
                  --resume is refused while each of them is still open
  Decisions:      the line of --init and --status --run that prints the config
                  value of context.auto_run_decisions, recommend or stop

A chain can enter a linked worktree after --init. Its state file then stays in the main checkout,
and its plan and its commits lie in the worktree. The rule on the two is the one of `auto_run.py`:

  checkout        the optional state key with the folder that holds the work. --init, --boundary,
                  --stop and --resume record it when the work lies in a linked worktree
  work-in-other-checkout
                  the refusal of --resume and --boundary in another checkout. The state file
                  keeps its bytes. --stop and the verdict needs-user are never refused so
  --here          goes with --resume, after a person merged the branch of the work into this
                  checkout. It records this checkout, and it needs the Master Plan here. A state
                  file that lies in another linked worktree moves to this checkout, and the line
                  `State file moved to <path>` names its new place. Before that, the furthest copy
                  of the decision ledger is copied here when it lies in another linked worktree, and
                  the line `Decision ledger copied to <path>` names it. The old copy stays. One in an
                  ordinary checkout stays there and is not copied. A boundary
                  from a linked worktree is not refused after --here, because the work went on
                  there, and the key then names that worktree
  Checkout:       the line of --status --run that names the folder of the work

A state file can have copies in several checkouts, after a commit and a merge. Each action that
takes --run goes on with the copy whose history went furthest. A known limit: the key appears with
the first saving call in the worktree. A session that dies between its entry into the worktree and
that call leaves no key, and `Checkout:` still names the main checkout.

Every stop, the hand-off, the close boundary, --status --run and a --resume refused on open gates
print what the ledger leaves for the user, and their JSON line carries `parked` and
`assumed_decisions`. An unreadable ledger never loses a stop, except for parked-gates. The failed
read prints one line and sets `ledger_error`. A stop at the hand-off of a clean
review or a fix resumes at stage `fix`, because the review is done.

Exit codes: 0 ok; 1 usage error, refusal (a stop on a live chain writes the
stop into the state and prints the marker), a refused write, or an unreadable
file other than the state file and the ledger; 2 state file missing, unreadable or fails
validation (the file is never touched on this path), or an unreadable ledger that the
call needs before it writes. --status --run prints the chain before it exits 2.
Exit 2 also covers a copy of the state file in another checkout that stays unreadable,
because that copy may have gone further. This holds for each call with --run and a config,
--stop included.

A `--run` that is a path to the state file needs no readable config for --stop
and for --boundary --stage review --verdict needs-user, so a chain stops even
when config.yaml is missing or malformed. Such a stop prints that the ledger was not read. It opens
the named file, looks for no other copy and leaves the key `checkout` as it stands.
--stop --reason parked-gates checks its ids in the ledger, so it always needs the config.
Any other call prints one error line when the config cannot load.

`Plan-Chains/` holds `.json` files only, so no plan reader that globs `*.md`
ever reads it as a plan file.
"""

import argparse
import contextlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

try:
    import yaml

    HAS_YAML = True
except ImportError:  # the script runs without PyYAML, as config_loader does
    HAS_YAML = False

# Import shared helpers from the sibling scripts
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__
from atomic_replace import remove_retrying, write_text_atomic
from backlog_loop import LoopExit, allocate_run_path, emit, now_iso, state_text
from config_loader import (
    get_auto_run_decisions,
    get_plan_chain_config,
    get_plan_names_config,
    load_config,
)
from install_check import state_file, state_files
from parse_plans import normalize_status
from plan_copies import DoubleFolder
from resolve_next_session import first_open_session

MARKER_FORMAT = "PLANWISE PLAN CHAIN: run={run} seq={seq} stage={stage} state={state}"
STAGES = ("design", "author", "review", "fix", "close", "done", "stopped")
RESUME_COMMAND = "/planwise plan --auto-resume {run}"
REVIEW_RESUME_COMMAND = "/planwise review --chain {run}"
CHAINS_DIRNAME = "Plan-Chains"

SCHEMA_VERSION = 1
EXIT_OK = 0
EXIT_USAGE = 1
EXIT_STATE_FILE = 2

MODES = ("attended", "unattended")
# The input classes of the start turn: a bare prompt, a design file, or inline design text.
INPUTS = ("prompt", "design-file", "design-text")
BOUNDARY_STAGES = ("design", "author", "review", "fix", "close")
VERDICTS = ("clean", "findings", "needs-user")
GATE_TOKENS = "tokens"
GATE_ALWAYS = "always"
READY_STATUS = "READY_TO_EXECUTE"
# The bodies folder that `plan_build.py register` writes the build manifest into.
BODIES_DIRNAME = "Plan-Build"
AUTO_RUN_MARKER_PREFIX = "PLANWISE AUTO RUN: run="

# Stop literals. Each names one stop row of an unattended chain. `other` covers every stop
# with no literal of its own: a session BLOCKED or PARTIAL after one re-dispatch (the cause
# goes in --detail) and a refused hand-off (the child's message goes in stop.detail).
# `parked-gates` is the stop on gates of the decision ledger, which go in stop.gates: a stop call
# names their ids with --parked, and a hand-off takes the ids from the child's refusal.
STOP_BUILD_FAILED = "build-failed"
STOP_CRITICAL_QUESTION = "critical-question"
STOP_REVIEW_NEEDS_USER = "review-needs-user"
STOP_OTHER = "other"
STOP_PARKED_GATES = "parked-gates"
STOP_REASONS = (STOP_BUILD_FAILED, STOP_CRITICAL_QUESTION, STOP_REVIEW_NEEDS_USER, STOP_OTHER, STOP_PARKED_GATES)
# The refusal of a gate that blocks nothing in the built plan. It writes nothing, so it is no stop literal.
REFUSE_UNPLACED_GATE = "gate-names-no-task"
# The line of a stop that no config served, so nothing could find the ledger.
LEDGER_NEEDS_CONFIG = "Decision ledger not read: the config did not load"
# The keys of the `review` record that the fix boundary reads and writes.
REVIEW_KEYS = ("verdict", "at", "fix")
# The gate each live stage takes when --resume moves a stopped chain back to it.
RESUME_GATES = {"design": GATE_TOKENS, "author": GATE_TOKENS, "review": GATE_ALWAYS, "fix": GATE_ALWAYS,
                "close": GATE_ALWAYS}

ACTIONS = ("init", "boundary", "stop", "resume", "status")

# A key maps to the types its value may hold. `None` is valid until the stage that sets it.
REQUIRED_KEYS = {
    "schema_version": (int,),
    "run_id": (str,),
    "created": (str,),
    "seq": (int,),
    "stage": (str,),
    "mode": (str,),
    "chain": (dict,),
    "input": (str,),
    "plan": (str, type(None)),
    "design": (str, type(None)),
    "gate": (dict, type(None)),
    "sprints": (dict,),
    "review": (dict, type(None)),
    "handoff": (dict, type(None)),
    "stop": (dict, type(None)),
    "history": (list,),
}
# Keys that a state file may lack. --init always writes the first three, and an older --init did not. `checkout`
# is present only while a linked worktree holds the work, or after --resume --here. A present key must hold these types.
OPTIONAL_KEYS = {
    "plan_name": (str, type(None)),
    "abbrev": (str, type(None)),
    "session": (str, type(None)),
    "checkout": (str, type(None)),
}

_STATUS_LINE_RE = re.compile(r"^\*\*Status:\*\*[ \t]*([^\r\n]*)", re.MULTILINE)
_MASTER_SUFFIX = "-Master-Plan.md"
_DESIGN_SUFFIX = "-Design-Document.md"
# A quoted header line of a Design Document that names its chain, as `Chain: <chain id>` at the line end.
_CHAIN_LINE_RE = re.compile(r"(?m)^>[^\r\n]*\bChain: (\S+)[ \t]*\r?$")


# ---------------------------------------------------------------------------
# State file I/O
# ---------------------------------------------------------------------------


def chains_dir_of(config: dict) -> Path:
    return Path(config["_plans_dir"]) / CHAINS_DIRNAME


def is_state_path(run: str | None) -> bool:
    return bool(run) and ("/" in run or "\\" in run or Path(run).is_absolute())


def resolve_state_path(config: dict | None, run: str | None) -> Path:
    """A `--run` value is a file stem or a path to the state file.

    A chain that started in the main checkout keeps its state file there after the session enters
    a linked worktree. A stem that names no file in the worktree resolves to that one.
    """
    if not run:
        raise LoopExit(EXIT_USAGE, "--run is required for this action")
    if is_state_path(run):
        return Path(run)
    if config is None:
        raise LoopExit(EXIT_USAGE, "the config did not load: give --run the state file path")
    name = run if run.endswith(".json") else f"{run}.json"
    return state_file(chains_dir_of(config), name)


def is_gate_list(value) -> bool:
    """A list of gate entries, as `timed_gate_entry` of `auto_run.py` makes them, or of ids only, as an older script wrote it."""
    if not isinstance(value, list):
        return False
    if all(isinstance(gate, str) for gate in value):
        return True
    from auto_run import is_gate_entry

    return all(is_gate_entry(gate) for gate in value)


def load_state(path: Path) -> dict:
    """Read and validate a state file. Any failure is exit 2, before any write."""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        raise LoopExit(EXIT_STATE_FILE, f"state file missing or unreadable: {state_text(path)}")
    try:
        data = json.loads(text)
    except ValueError:
        raise LoopExit(EXIT_STATE_FILE, f"state file is not valid JSON: {state_text(path)}")
    if not isinstance(data, dict):
        raise LoopExit(EXIT_STATE_FILE, f"state file has an unexpected shape: {state_text(path)}")
    if data.get("schema_version") != SCHEMA_VERSION:
        raise LoopExit(
            EXIT_STATE_FILE,
            f"state file schema_version {data.get('schema_version')!r} is not {SCHEMA_VERSION}: {state_text(path)}",
        )
    missing = [key for key, kinds in REQUIRED_KEYS.items() if key not in data or not isinstance(data[key], kinds)]
    if missing:
        raise LoopExit(EXIT_STATE_FILE, f"state file lacks required keys {', '.join(missing)}: {state_text(path)}")
    for key, kinds in OPTIONAL_KEYS.items():
        if key in data and not isinstance(data[key], kinds):
            raise LoopExit(EXIT_STATE_FILE, f"state file key {key} must be a string or null: {state_text(path)}")
    if data["stage"] not in STAGES:
        raise LoopExit(EXIT_STATE_FILE, f"state file has an unknown stage {data['stage']!r}: {state_text(path)}")
    for key, allowed in (("mode", MODES), ("input", INPUTS)):
        if data[key] not in allowed:
            raise LoopExit(EXIT_STATE_FILE, f"state file has an unknown {key} {data[key]!r}: {state_text(path)}")
    chain = data["chain"]
    if not all(isinstance(chain.get(key), bool) for key in ("run", "review")):
        raise LoopExit(EXIT_STATE_FILE, f"state file chain record needs boolean run and review: {state_text(path)}")
    stop = data["stop"]
    if stop is not None and not isinstance(stop.get("from"), (str, type(None))):
        raise LoopExit(EXIT_STATE_FILE, f"state file stop record needs a string or null from: {state_text(path)}")
    if not is_gate_list((stop or {}).get("gates", [])):
        raise LoopExit(EXIT_STATE_FILE, f"state file stop record needs a list of gates in gates: {state_text(path)}")
    review = data["review"]
    if review is not None and any(key not in review for key in REVIEW_KEYS):
        raise LoopExit(EXIT_STATE_FILE,
                       f"state file review record needs keys {', '.join(REVIEW_KEYS)}: {state_text(path)}")
    if not is_gate_list((review or {}).get("parked", [])):
        raise LoopExit(EXIT_STATE_FILE, f"state file review record needs a list of gates in parked: {state_text(path)}")
    return data


def open_chain(args, config: dict | None) -> tuple[Path, dict]:
    """The path and the state behind `--run`. Every action that takes the flag opens its chain here.

    With a config it is the copy of the state file that went furthest. The bare id would name a file in
    the folder of the runs there, so the call gets the path that the lookup of this script found.
    """
    path = resolve_state_path(config, args.run)
    if config is None:
        return path, load_state(path)
    from auto_run import open_state

    return open_state(config, state_text(path), load_state, here=args.here)


def save_state(path: Path, state: dict) -> None:
    """The one writer: a temporary sibling first, then an atomic replace that retries a refusal."""
    state["seq"] = len(state["history"])
    write_text_atomic(path, json.dumps(state, indent=2, ensure_ascii=False) + "\n")


def add_history(state: dict, event: str, detail: str) -> None:
    """One history row per action that writes. `seq` is the history length."""
    state["history"].append({"at": now_iso(), "event": event, "detail": detail})
    state["seq"] = len(state["history"])


def marker(state: dict, path: Path) -> str:
    return MARKER_FORMAT.format(run=state["run_id"], seq=state["seq"], stage=state["stage"], state=state_text(path))


def resume_command(state: dict) -> str:
    """The re-entry command: the review form at stage `review`, the plan form otherwise."""
    form = REVIEW_RESUME_COMMAND if state["stage"] == "review" else RESUME_COMMAND
    return form.format(run=state["run_id"])


def base_payload(state: dict, path: Path) -> dict:
    return {"run": state["run_id"], "seq": state["seq"], "stage": state["stage"], "state": state_text(path),
            "resume": resume_command(state)}


def gate_record(kind: str | None, config: dict | None) -> dict | None:
    """The gate the hooks module reads before it compacts. A tokens gate carries the limit."""
    if kind == GATE_TOKENS:
        return {"kind": GATE_TOKENS, "limit": get_plan_chain_config(config or {})["gate_limit"]}
    if kind == GATE_ALWAYS:
        return {"kind": GATE_ALWAYS, "limit": None}
    return None


def write_stop(state: dict, path: Path, action: str, literal: str, detail: str, *, config: dict | None,
               ledger: tuple[list[str], dict] | None = None, gates: list | None = None,
               resume_at: str | None = None) -> tuple[list[str], dict]:
    """Record a stop, save the state, and return the lines that end on the marker and the JSON values.

    `resume_at` is the stage that --resume returns to, when it is not the stage that the stop ended.
    Without `ledger` the decision ledger is read after the save, so an unreadable one never loses the stop.
    """
    stopped_from = resume_at or state["stage"]
    state["stage"] = "stopped"
    state["gate"] = None
    state["stop"] = {"reason": literal, "detail": detail, "action": action, "from": stopped_from, "at": now_iso()}
    if gates:
        state["stop"]["gates"] = gates
    add_history(state, f"stop:{action}", f"{literal}: {detail}")
    save_state(path, state)
    ledger_lines, values = read_ledger(config, state) if ledger is None else ledger
    return ([f"Plan chain {state['run_id']} stopped: {literal}: {detail}", *ledger_lines, marker(state, path)],
            {**base_payload(state, path), "stop": literal, **values})


def project_path(config: dict, raw: str) -> Path:
    """A relative path is read from the project root, never from the working directory."""
    path = Path(raw)
    if not path.is_absolute():
        path = Path(config["_project_root"]) / path
    return path.resolve()


def rel_text(config: dict, path: Path) -> str:
    try:
        return path.resolve().relative_to(Path(config["_project_root"]).resolve()).as_posix()
    except ValueError:
        return path.resolve().as_posix()


# ---------------------------------------------------------------------------
# The decision ledger
#
# The sibling scripts are imported inside the functions, because `plan_decisions.py` reads chain files
# and imports this script. A ledger reading is a pair: the text lines, and the JSON values `parked`,
# `assumed_decisions` and, after a failed read, `ledger_error`.
# ---------------------------------------------------------------------------


def plan_of(config: dict, state: dict) -> Path | str | None:
    """The plan whose ledger serves the chain: the recorded Master Plan, else the recorded plan name."""
    return project_path(config, state["plan"]) if state["plan"] else state.get("plan_name") or None


def read_ledger(config: dict | None, state: dict) -> tuple[list[str], dict]:
    """The ledger lines and the JSON values of the chain. A ledger that cannot be read raises nothing."""
    values = {"parked": [], "assumed_decisions": []}
    if config is None:
        return [LEDGER_NEEDS_CONFIG], {**values, "ledger_error": LEDGER_NEEDS_CONFIG}
    plan = plan_of(config, state)
    if plan is None:
        return [], values
    from auto_run import ledger_report

    report = ledger_report(config, plan)
    return report.lines, report.values


def require_ledger(config: dict, state: dict, path: Path) -> tuple[list[str], dict]:
    """The same reading for a call that needs it before it writes. An unreadable ledger is exit 2."""
    ledger = read_ledger(config, state)
    error = ledger[1].get("ledger_error")
    if error:
        raise LoopExit(EXIT_STATE_FILE, error, ledger_error=error, stage=state["stage"], state=state_text(path))
    return ledger


def parked_ids(args) -> list[str]:
    """The ids of --parked, each one once and in its order."""
    return list(dict.fromkeys(part.strip() for part in (args.parked or "").split(",") if part.strip()))


def check_parked_ids(config: dict, state: dict, path: Path, ids: list[str], values: dict) -> None:
    """Refuse an id of --parked that is no open and no rejected gate of the chain's ledger."""
    if ids and plan_of(config, state) is None:
        raise LoopExit(EXIT_USAGE, f"--parked {','.join(ids)}: the chain records no plan and no plan name, so it has no "
                                   "ledger. Give the name with --plan-name", state=state_text(path))
    known = {record["id"] for record in values["parked"]}
    wrong = [gate for gate in ids if gate not in known]
    if wrong:
        raise LoopExit(EXIT_USAGE, f"--parked names no open and no rejected gate of the ledger: {', '.join(wrong)}",
                       state=state_text(path))


@contextlib.contextmanager
def ledger_refusals(state: dict, path: Path):
    """Give a refusal of `plan_decisions.py` the JSON keys of this script. An unreadable ledger gets `ledger_error`."""
    try:
        yield
    except LoopExit as exc:
        error = {"ledger_error": exc.message} if exc.code == EXIT_STATE_FILE else {}
        raise LoopExit(exc.code, exc.message, **exc.extra, **error, stage=state["stage"], state=state_text(path))


def gate_entries(values: dict, ids: list[str]) -> list[dict]:
    """What the state records of the waiting gates `ids`: each entry holds the question, the blocks and the park time.

    Two copies of a ledger that differ can give one id to two gates. The first record counts, and that is the one of
    this checkout. An entry of the other copy would refuse the chain once a person moved that copy away.
    """
    from auto_run import timed_gate_entry

    first: dict[str, dict] = {}
    for record in values["parked"]:
        first.setdefault(record["id"], record)
    return [timed_gate_entry(first[gate]) for gate in ids if gate in first]


def gate_copies_of(config: dict, state: dict) -> list[list[dict]]:
    """The gates of the chain's ledger, whatever their status, as one list for each copy that differs.

    The copy of this checkout comes first. A ledger that cannot be read raises, with exit code 2.
    """
    from auto_run import gate_records
    from plan_decisions import find_ledgers

    plan = plan_of(config, state)
    return [] if plan is None else [gate_records([ledger]) for ledger in find_ledgers(config, plan)]


def records_of(gate: dict | str, copies: list[list[dict]]) -> list[dict]:
    """The records that are the recorded gate: the ones under its own id, else each one that asks it again.

    Of the ones that ask it again, those that still wait go before the closed ones, so an open question is never left
    for a closed one. The first one is the one to follow: the newest of the first copy that holds one.
    """
    from auto_run import is_kept, still_waits

    own_id = gate if isinstance(gate, str) else gate["id"]
    kept = [record for copy in copies for record in reversed(copy) if is_kept(gate, [record])]
    return ([record for record in kept if record["id"] == own_id]
            or [record for record in kept if still_waits(record)] or kept)


def follow_gates(config: dict, state: dict) -> str:
    """Give each gate of `review.parked` and `stop.gates` the id and the park time under which its question stands now.

    This changes the memory only. The time goes with the id: with the old time, a closed gate between the two could
    count for the new one. A lost gate stays as it is, and the check refuses it. A ledger that cannot be read changes
    nothing. Returns each id that changed, as one line, or "".
    """
    from auto_run import timed_gate_entry

    lists = [(record, key) for record, key in ((state["review"], "parked"), (state["stop"], "gates")) if (record or {}).get(key)]
    if not lists:
        return ""
    try:
        copies = gate_copies_of(config, state)
    except (LoopExit, OSError):
        return ""
    changes: list[str] = []
    for record, key in lists:
        followed: list = []
        for gate in record[key]:
            found = [] if isinstance(gate, str) else records_of(gate, copies)
            entry = timed_gate_entry(found[0]) if found else gate
            if found and entry["id"] != gate["id"]:
                changes.append(f"{gate['id']} asked again as {entry['id']}")
            if entry not in followed:
                followed.append(entry)
        record[key] = followed
    return ", ".join(dict.fromkeys(changes))


def save_new_ids(state: dict, path: Path, changes: str) -> None:
    """Save what `follow_gates` changed, before a refusal that leaves the rest of the state as it was."""
    if changes:
        add_history(state, "gates", changes)
        save_state(path, state)


def check_gates_kept(config: dict, state: dict, path: Path, gates: list) -> None:
    """Refuse when a gate that the chain recorded stands in no copy of its ledger. The rule is the one of `auto_run.py`."""
    from auto_run import check_gates_kept as check

    with ledger_refusals(state, path):  # the file can break after the first reading of the caller
        check(config, plan_of(config, state), gates, "chain")


def bring_ledger(config: dict, state: dict, path: Path) -> list[str]:
    """Copy the ledger of the chain to this checkout for --resume --here, and return the line that says so."""
    plan = plan_of(config, state)
    if plan is None:
        return []
    from plan_decisions import bring_ledger_here

    with ledger_refusals(state, path):
        place = bring_ledger_here(config, plan)
    return [] if place is None else [f"Decision ledger copied to {state_text(place)}"]


def check_gates_placed(config: dict, state: dict, path: Path, values: dict) -> None:
    """Refuse a gate whose blocks name nothing in the built plan, because the auto run would hold the whole plan for it.

    Two folders or two files for one number raise `DoubleFolder`, and `cmd_boundary` records the stop.
    """
    if not values["parked"]:
        return
    from plan_decisions import unknown_blocks
    from plan_dependencies import load_graph

    graph = load_graph(project_path(config, state["plan"]).parent)
    unplaced: dict[str, list[str]] = {}
    for record in values["parked"]:
        blocks = unknown_blocks(graph, record)
        if blocks:  # two copies of a ledger can hold one gate twice
            unplaced[record["id"]] = list(dict.fromkeys([*unplaced.get(record["id"], []), *blocks]))
    if unplaced:
        named = "; ".join(f"{gate} blocks {', '.join(blocks)}" for gate, blocks in unplaced.items())
        raise LoopExit(EXIT_USAGE, f"{REFUSE_UNPLACED_GATE}: the built plan has no such task or session: {named}. "
                                   "Park each question again with an id of the plan, or with the block `plan` when its "
                                   "work left the plan, and then withdraw the old gate",
                       refusal=REFUSE_UNPLACED_GATE, gates=list(unplaced), stage=state["stage"], state=state_text(path))


def check_name_form(name: str) -> None:
    """Refuse a --plan-name that no folder can have, or that `plan_decisions.py --plan` reads as a path or a run id.

    A recorded name is never replaced, so with a bad one the chain could never reach its ledger.
    """
    from plan_decisions import is_plan_name

    if not is_plan_name(name):
        raise LoopExit(EXIT_USAGE, f"--plan-name {name!r} is no plan name: give the name of the plan folder")


def check_new_name(args, config: dict, state: dict, path: Path) -> None:
    """Refuse a reserved or too long --plan-name of a stop, when the chain records no plan to compare it with."""
    if args.plan_name is None or state["plan"] or state.get("plan_name"):
        return
    from plan_register import plan_name_refusal

    refused = plan_name_refusal(args.plan_name, Path(config["_plans_dir"]), get_plan_names_config(config))
    if refused:
        raise LoopExit(EXIT_USAGE, refused, state=state_text(path))


def take_plan_name(args, state: dict, path: Path, *, folder: str | None = None) -> None:
    """Record the name of --plan-name in memory, or refuse one that is not the name of the chain's plan.

    `folder` is the plan folder of a design boundary, whose name must be the same.
    """
    given = args.plan_name
    if given is None:
        return
    plan_folder = Path(state["plan"].replace("\\", "/")).parent.name if state["plan"] else None
    for expected, what in ((state.get("plan_name"), "the recorded plan name"),
                           (plan_folder, "the folder of the recorded plan"), (folder, "the folder of --plan")):
        if expected and expected != given:
            raise LoopExit(EXIT_USAGE, f"--plan-name {given} is not {what} {expected}", state=state_text(path))
    state["plan_name"] = given


# ---------------------------------------------------------------------------
# Actions
# ---------------------------------------------------------------------------


def name_refusal(args, config: dict) -> str | None:
    """The REFUSED line `plan_build.py register` would print for this plan name and abbreviation, or None.

    The rules live in plan_register.py. It is imported here, so only a call that takes a new name loads the build modules.
    The caps and the project root come from the config this call already loaded, the file `register` reads
    through its --config, so the two apply the same caps with or without --config here. The collision check
    refuses a plan folder that holds files and a build manifest that exists, so any registration found later
    at the recorded name was made after this chain claimed it.
    """
    import plan_register

    plans_dir = Path(config["_plans_dir"])
    caps = get_plan_names_config(config)
    root = plan_register.sp.config_project_root(config)
    manifest = plans_dir / BODIES_DIRNAME / args.plan_name / f"{args.abbrev}-build-manifest.json"
    return (plan_register.name_refusal(args, plans_dir, caps, root)
            or plan_register.collision_refusal(plans_dir / args.plan_name, manifest))


def init_warnings(args, config: dict) -> list[str]:
    """A missing workflow allow rule, or a rule that blocks the workflow, for an unattended chain.

    The chain launches the plan-bodies workflow before its hand-off runs `auto_run.py --init`,
    so the warning of that call comes too late for this launch.
    """
    if args.mode != "unattended":
        return []
    from auto_run import settings_allow_entries, workflow_rule_warnings

    return workflow_rule_warnings(config, settings_allow_entries(config)[0])


def cmd_init(args, config: dict) -> int:
    if args.input is None or args.mode is None:
        raise LoopExit(EXIT_USAGE, f"--init needs --input ({', '.join(INPUTS)}) and --mode ({', '.join(MODES)})")
    if (args.plan_name is None) != (args.abbrev is None):
        raise LoopExit(EXIT_USAGE, "--init needs --plan-name and --abbrev together, or neither")
    refused = name_refusal(args, config) if args.plan_name is not None else None
    if refused:
        raise LoopExit(EXIT_USAGE, refused)
    if args.plan_name is not None:
        check_name_form(args.plan_name)
    keys = get_plan_chain_config(config)
    warnings = init_warnings(args, config)
    chains_dir = chains_dir_of(config)
    chains_dir.mkdir(parents=True, exist_ok=True)
    run_id, path = allocate_run_path(chains_dir)
    state = {
        "schema_version": SCHEMA_VERSION,
        "run_id": run_id,
        "created": now_iso(),
        "seq": 0,
        "stage": "design",
        "mode": args.mode,
        "chain": {"run": keys["plan_auto_run"], "review": not keys["skip_review"]},
        "input": args.input,
        "plan_name": args.plan_name,
        "abbrev": args.abbrev,
        # The host sets this variable for each shell call. The hooks module goes on with a chain only in the session that owns it.
        "session": os.environ.get("CLAUDE_CODE_SESSION_ID") or None,
        "plan": None,
        "design": None,
        "gate": gate_record(GATE_TOKENS, config),
        "sprints": {},
        "review": None,
        "handoff": None,
        "stop": None,
        "history": [],
    }
    add_history(state, "init", f"input {args.input}, mode {args.mode}")
    try:
        from auto_run import record_checkout

        record_checkout(config, state, path)
        save_state(path, state)
    except BaseException as exc:
        # allocate_run_path claimed an empty file. Remove it, so --status never lists it as unreadable.
        with contextlib.suppress(OSError):  # what refused the save may refuse this too
            remove_retrying(path)
        if not isinstance(exc, OSError):
            raise
        raise LoopExit(EXIT_USAGE, f"could not write the chain state file {state_text(path)}: {exc}")
    decisions = get_auto_run_decisions(config)
    emit([f"Plan chain {run_id} ({args.mode}, input {args.input})", f"Decisions: {decisions}", *warnings,
          marker(state, path)],
         {**base_payload(state, path), "chain": state["chain"], "gate": state["gate"], "warnings": warnings,
          "decisions": decisions})
    return EXIT_OK


def advance(state: dict, path: Path, config: dict | None, stage: str, gate_kind: str | None, event: str,
            detail: str, *, here: bool = False, notes: list[str] | None = None) -> int:
    """Move to the next stage, write its gate, save, and print the marker.

    With `here` a state file of another linked worktree moves to this checkout, and the output names its new place.
    `notes` are lines on what the caller did before the save.
    """
    state["stage"] = stage
    state["gate"] = gate_record(gate_kind, config)
    add_history(state, event, detail)
    lines, place = [f"Plan chain {state['run_id']}: {detail}", *(notes or [])], path
    if here:
        from auto_run import move_state_here

        place = move_state_here(config, state, path)
    if place == path:
        save_state(path, state)
    else:  # the moved file holds the state already
        path = place
        lines.append(f"State file moved to {state_text(path)}")
    emit([*lines, marker(state, path)],
         {**base_payload(state, path), "gate": state["gate"]})
    return EXIT_OK


def last_sprint_failures(config: dict, state: dict, lint_exit: int) -> list[str]:
    """The four facts the last-sprint boundary checks. Each failure is one line."""
    failures = []
    master = project_path(config, state["plan"])
    abbrev = master.name[: -len(_MASTER_SUFFIX)] if master.name.endswith(_MASTER_SUFFIX) else master.stem
    manifest = Path(config["_plans_dir"]) / BODIES_DIRNAME / master.parent.name / f"{abbrev}-build-manifest.json"
    if not manifest.is_file():
        failures.append(f"build manifest not found: {manifest.as_posix()}")
    try:
        text = master.read_text(encoding="utf-8")
    except OSError:
        text = ""
    found = _STATUS_LINE_RE.search(text)
    status = found.group(1).strip() if found else "none"
    if normalize_status(status) != READY_STATUS:
        failures.append(f"Master Plan status is {status}, not {READY_STATUS}")
    try:
        head = (first_open_session(master, Path(config["_project_root"])) or ["NEXT: none"])[0]
    except DoubleFolder as exc:
        head = str(exc)
    if not head.startswith("NEXT: /"):
        failures.append(f"the first session does not resolve: {head}")
    if lint_exit != 0:
        failures.append(f"lint exit {lint_exit}, not 0")
    return failures


def hand_off(args, config: dict, state: dict, path: Path, event: str, detail: str,
             sprint: tuple[str, dict] | None = None, *, ledger: tuple[list[str], dict]) -> int:
    """Run `auto_run.py --init` and relay its marker, or stop the chain on any other result.

    `sprint` is the last sprint's record, written only when the hand-off succeeds. `ledger` is the reading
    that the caller took. Once the child ran, nothing here may read the ledger or import a module: a
    failure there would lose the marker of a run that exists.
    """
    ledger_lines, values = ledger
    script = Path(__file__).resolve().parent / "auto_run.py"
    command = [sys.executable, "-B", str(script), "--init", "--plan", str(project_path(config, state["plan"]))]
    if args.config is not None:
        command += ["--config", str(args.config)]
    if args.prompts_denied:
        # Only the caller knows the session offers no plan-mode tools, so the chain never infers it.
        command.append("--prompts-denied")
    done = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
    lines = [line for line in done.stdout.splitlines() if line.strip()]
    try:
        payload = json.loads(lines[-1]) if lines else {}
    except ValueError:
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    human = lines[:-1]
    child_marker = human[-1] if human and human[-1].startswith(AUTO_RUN_MARKER_PREFIX) else None
    add_history(state, event, detail)
    if done.returncode == 0 and child_marker and payload.get("run"):
        if sprint is not None:
            state["sprints"][sprint[0]] = sprint[1]
        state["stage"] = "done"
        state["gate"] = None
        state["handoff"] = {"run": str(payload["run"]), "state": payload.get("state"), "marker": child_marker,
                            "at": now_iso()}
        add_history(state, "handoff", f"auto run {payload['run']}")
        try:
            save_state(path, state)
        except OSError as exc:
            # The auto run exists now, so its marker must reach the caller though the chain cannot record it.
            message = (f"could not record the hand-off in {state_text(path)}: {exc}. "
                       f"Auto run {payload['run']} is started.")
            emit([message, *ledger_lines, *human],
                 {"error": message, "run": state["run_id"], "handoff": state["handoff"], **values})
            return EXIT_USAGE
        emit([f"Plan chain {state['run_id']}: {detail}; handed off to auto run {payload['run']}", *ledger_lines, *human],
             {**base_payload(state, path), "handoff": state["handoff"], **values})
        return EXIT_OK
    message = payload.get("error") or done.stderr.strip() or f"exit {done.returncode}"
    if payload.get("refusal") == STOP_PARKED_GATES:
        # The review is done at `review` and `fix`, and the fix turn is the one that applies an answer. The
        # child's line starts with its refusal, which is also the stop literal, so the detail leaves it out.
        # The child read the ledger last, so its records can hold a gate that the reading of the caller lacks.
        records = [*payload.get("parked", []), *values["parked"]]
        lines, stopped = write_stop(state, path, "boundary", STOP_PARKED_GATES,
                                    message.removeprefix(f"{STOP_PARKED_GATES}: "), config=config, ledger=ledger,
                                    gates=gate_entries({"parked": records}, payload.get("gates", [])),
                                    resume_at="author" if state["stage"] == "author" else "fix")
    else:
        lines, stopped = write_stop(state, path, "boundary", STOP_OTHER, f"auto_run.py --init failed: {message}",
                                    config=config, ledger=ledger)
    emit(lines, {**stopped, "child_exit": done.returncode})
    return EXIT_USAGE


def boundary_design(args, config: dict, state: dict, path: Path) -> int:
    if not args.plan or not args.design:
        raise LoopExit(EXIT_USAGE, "--boundary --stage design needs --plan <Master Plan> and --design <Design Document>")
    master, design = project_path(config, args.plan), project_path(config, args.design)
    for label, file in (("Master Plan", master), ("Design Document", design)):
        if not file.is_file():
            raise LoopExit(EXIT_USAGE, f"{label} not found: {file.as_posix()}")
    take_plan_name(args, state, path, folder=master.parent.name)
    name, abbrev = state.get("plan_name"), state.get("abbrev")
    if name and not abbrev and master.parent.name != name:
        raise LoopExit(EXIT_USAGE, f"--plan {rel_text(config, master)} is not in the folder of the recorded plan {name}")
    if name and abbrev and (master.parent.name, master.name) != (name, f"{abbrev}{_MASTER_SUFFIX}"):
        raise LoopExit(EXIT_USAGE, f"--plan {rel_text(config, master)} is not the recorded plan "
                                   f"{name}/{abbrev}{_MASTER_SUFFIX}")
    if name and abbrev and (design.parent, design.name) != (master.parent, f"{abbrev}{_DESIGN_SUFFIX}"):
        raise LoopExit(EXIT_USAGE, f"--design {rel_text(config, design)} is not the recorded plan's Design Document "
                                   f"{name}/{abbrev}{_DESIGN_SUFFIX}")
    state["plan"], state["design"] = rel_text(config, master), rel_text(config, design)
    return advance(state, path, config, "author", GATE_TOKENS, "boundary:design", f"registered {state['plan']}")


def boundary_author(args, config: dict, state: dict, path: Path) -> int:
    if args.sprint is None or args.sprint < 1:
        raise LoopExit(EXIT_USAGE, "--boundary --stage author needs --sprint <n>, at least 1")
    if args.last_sprint and args.lint_exit is None:
        raise LoopExit(EXIT_USAGE, "--last-sprint needs --lint-exit <the exit code of the last lint>")
    if state["plan"] is None:
        raise LoopExit(EXIT_USAGE, "the chain records no Master Plan: run the design boundary first")
    # The sprint record is written only once the boundary succeeds, so a stopped boundary leaves the
    # sprint unrecorded and the resumed author turn runs that sprint's boundary again.
    record = (str(args.sprint), {"at": now_iso(), "last": bool(args.last_sprint), "lint_exit": args.lint_exit})
    detail = f"sprint {args.sprint} authored"
    if not args.last_sprint:
        state["sprints"][record[0]] = record[1]
        return advance(state, path, config, "author", GATE_TOKENS, "boundary:author", detail)
    failures = last_sprint_failures(config, state, args.lint_exit)
    if failures:
        add_history(state, "boundary:author", detail)
        lines, stopped = write_stop(state, path, "boundary", STOP_BUILD_FAILED, "; ".join(failures), config=config)
        emit(lines, {**stopped, "failures": failures})
        return EXIT_USAGE
    ledger = require_ledger(config, state, path)
    check_gates_placed(config, state, path, ledger[1])
    if state["chain"]["run"] and not state["chain"]["review"]:
        return hand_off(args, config, state, path, "boundary:author", f"{detail}, the last sprint", sprint=record,
                        ledger=ledger)
    state["sprints"][record[0]] = record[1]
    next_stage = "review" if state["chain"]["run"] else "close"
    return advance(state, path, config, next_stage, GATE_ALWAYS, "boundary:author", f"{detail}, the last sprint")


def boundary_review(args, config: dict, state: dict, path: Path) -> int:
    if args.verdict is None:
        raise LoopExit(EXIT_USAGE, f"--boundary --stage review needs --verdict ({', '.join(VERDICTS)})")
    review = {"verdict": args.verdict, "at": now_iso(), "fix": None}
    if args.verdict == "needs-user":
        state["review"] = review
        add_history(state, "boundary:review", "verdict needs-user")
        detail = args.detail or "a review finding needs a user decision"
        emit(*write_stop(state, path, "boundary", STOP_REVIEW_NEEDS_USER, detail, config=config))
        return EXIT_USAGE
    parked = parked_ids(args)
    clean = args.verdict == "clean"
    # The fix turn can still place a gate, so `findings` reads the ledger only to prove the ids of --parked.
    ledger = require_ledger(config, state, path) if parked or clean else ([], {"parked": []})
    if parked:
        check_parked_ids(config, state, path, parked, ledger[1])
        review["parked"] = gate_entries(ledger[1], parked)
    if clean:
        check_gates_placed(config, state, path, ledger[1])
    state["review"] = review
    if not clean:
        return advance(state, path, config, "fix", GATE_ALWAYS, "boundary:review", "verdict findings")
    return hand_off(args, config, state, path, "boundary:review", "verdict clean", ledger=ledger)


def boundary_fix(args, config: dict, state: dict, path: Path) -> int:
    if state["review"] is None:
        raise LoopExit(EXIT_USAGE, "the chain records no review: a fix follows the review boundary")
    ledger = require_ledger(config, state, path)
    check_gates_kept(config, state, path, state["review"].get("parked", []))
    save_new_ids(state, path, follow_gates(config, state))
    check_gates_placed(config, state, path, ledger[1])
    state["review"]["fix"] = {"at": now_iso()}
    return hand_off(args, config, state, path, "boundary:fix", "fix applied", ledger=ledger)


def boundary_close(args, config: dict, state: dict, path: Path) -> int:
    state["stage"] = "done"
    state["gate"] = None
    add_history(state, "boundary:close", "chain closed")
    save_state(path, state)
    ledger_lines, values = read_ledger(config, state)
    emit([f"Plan chain {state['run_id']} closed", *ledger_lines], {**base_payload(state, path), **values})
    return EXIT_OK


def cmd_boundary(args, config: dict) -> int:
    path, state = open_chain(args, config)
    if args.stage is None:
        raise LoopExit(EXIT_USAGE, f"--boundary needs --stage ({', '.join(BOUNDARY_STAGES)})")
    if args.stage != state["stage"]:
        raise LoopExit(EXIT_USAGE, f"--stage {args.stage} does not match the chain's stage {state['stage']}",
                       stage=state["stage"], state=state_text(path))
    if config is not None:
        from auto_run import check_checkout, record_checkout

        # The record comes first: after --resume --here it names this ordinary checkout, and the work may go on in a new
        # worktree. Both calls work in memory, so a refusal saves nothing.
        record_checkout(config, state, path)
        if not (args.stage == "review" and args.verdict == "needs-user"):  # that verdict is a stop, which may not be lost
            check_checkout(config, state, path, repeat=f"plan_chain.py --boundary --run {state['run_id']} "
                                                       f"--stage {args.stage}, with the same flags")
    handler = {"design": boundary_design, "author": boundary_author, "review": boundary_review,
               "fix": boundary_fix, "close": boundary_close}[args.stage]
    try:
        return handler(args, config, state, path)
    except DoubleFolder as exc:  # only a person knows which folder counts, and the chain goes on from the same stage
        emit(*write_stop(state, path, "boundary", STOP_OTHER, str(exc), config=config))
        return EXIT_USAGE


def cmd_stop(args, config: dict | None) -> int:
    path, state = open_chain(args, config)
    if args.reason is None:
        raise LoopExit(EXIT_USAGE, f"--stop needs --reason ({', '.join(STOP_REASONS)})")
    if state["stage"] in ("done", "stopped"):
        raise LoopExit(EXIT_USAGE, f"chain {state['run_id']} has already ended at stage {state['stage']}",
                       stage=state["stage"], state=state_text(path))
    if config is not None:  # with no config there are no caps, so only the form of the name is checked
        check_new_name(args, config, state, path)
    take_plan_name(args, state, path)
    if config is not None:
        from auto_run import record_checkout

        record_checkout(config, state, path)
        follow_gates(config, state)
    ledger, gates, ids = None, None, parked_ids(args)
    if ids:  # only the reason parked-gates takes them, and each one is proved before the stop is written
        ledger = require_ledger(config, state, path)
        check_parked_ids(config, state, path, ids, ledger[1])
        gates = gate_entries(ledger[1], ids)
    emit(*write_stop(state, path, "stop", args.reason, args.detail or "no detail given", config=config, ledger=ledger,
                     gates=gates))
    return EXIT_OK


def cmd_resume(args, config: dict) -> int:
    path, state = open_chain(args, config)
    if state["stage"] != "stopped":
        raise LoopExit(EXIT_USAGE, f"chain {state['run_id']} is at stage {state['stage']}, not stopped: "
                                   "only a stopped chain resumes", stage=state["stage"], state=state_text(path))
    stopped_from = (state["stop"] or {}).get("from")
    if stopped_from not in RESUME_GATES:
        raise LoopExit(EXIT_USAGE, f"chain {state['run_id']} records no stage to resume", state=state_text(path))
    from auto_run import check_checkout, record_checkout

    if not args.here:
        check_checkout(config, state, path, repeat=f"plan_chain.py --resume --run {state['run_id']}")
    elif state["plan"] and not (master := project_path(config, state["plan"])).is_file():
        raise LoopExit(EXIT_USAGE, "--here needs the Master Plan of the chain in this checkout: "
                                   f"{state_text(master)} does not exist", state=state_text(path))
    changes = follow_gates(config, state)
    reason, gates = state["stop"].get("reason"), state["stop"].get("gates")
    if reason == STOP_PARKED_GATES and gates:
        ledger_lines, values = require_ledger(config, state, path)
        check_gates_kept(config, state, path, gates)
        # A rejected gate counts as answered here: the chain can still change its plan. Of two copies of a
        # ledger that differ, one that says `open` is enough.
        with ledger_refusals(state, path):
            copies = gate_copies_of(config, state)
        if all(any(record["status"] == "open" for record in records_of(gate, copies)) for gate in gates):
            save_new_ids(state, path, changes)
            ids = [gate if isinstance(gate, str) else gate["id"] for gate in gates]
            message = f"chain {state['run_id']} waits for an answer: each gate of its stop is open: {', '.join(ids)}"
            emit([*ledger_lines, message], {"error": message, "gates": ids, "stage": state["stage"],
                                            "state": state_text(path), **values})
            return EXIT_USAGE
    notes = []
    if args.here:
        from auto_run import state_target_here

        state_target_here(config, state, path)  # the last refusal of the move stands before the first write
        notes = bring_ledger(config, state, path)
        state["checkout"] = state_text(Path(config["_project_root"]))
    else:
        record_checkout(config, state, path)
    state["stop"] = None
    return advance(state, path, config, stopped_from, RESUME_GATES[stopped_from], "resume",
                   f"resumed at stage {stopped_from} after {reason}", here=args.here, notes=notes)


def registration(config: dict | None, state: dict) -> tuple[bool | None, str]:
    """Whether `plan_build.py register` already ran for the plan name and abbreviation --init recorded.

    The registration writes the Design Document, the stub Master Plan and the build manifest, so done needs all
    three. --init refused a plan folder or manifest that already existed, so the files were written after this
    chain claimed the name. A Design Document whose chain line names another chain still belongs to that chain,
    and reads foreign. Done prints the project-relative paths that `--boundary --stage design` takes as --plan
    and --design.
    """
    name, abbrev = state.get("plan_name"), state.get("abbrev")
    if not name:
        return None, "registration: unknown, the chain records no plan name"
    if not abbrev:
        return None, "registration: unknown, the chain records no abbreviation"
    if config is None:
        return None, "registration: unknown, the config did not load"
    plans_dir = Path(config["_plans_dir"])
    master = plans_dir / name / f"{abbrev}{_MASTER_SUFFIX}"
    design = plans_dir / name / f"{abbrev}{_DESIGN_SUFFIX}"
    manifest = plans_dir / BODIES_DIRNAME / name / f"{abbrev}-build-manifest.json"
    found = [path for path in (master, design, manifest) if path.is_file()]
    if not found:
        return False, "registration: not run"
    absent = [rel_text(config, path) for path in (master, design, manifest) if path not in found]
    if absent:
        return False, f"registration: incomplete, missing {', '.join(absent)}"
    chains = _CHAIN_LINE_RE.findall(design.read_text(encoding="utf-8-sig", errors="replace"))
    other = [chain for chain in chains if chain != state["run_id"]]
    if other:
        return False, f"registration: foreign, {rel_text(config, design)} names chain {other[0]}"
    return True, f"registration: done, plan {rel_text(config, master)}, design {rel_text(config, design)}"


def cmd_status(args, config: dict) -> int:
    if args.run:
        from auto_run import answer_blocks, work_checkout

        path, state = open_chain(args, config)
        checkout = work_checkout(config, state, path)
        registered, registered_line = registration(config, state)
        lines = [f"chain {state['run_id']}: stage {state['stage']}, mode {state['mode']}, plan {state['plan']}",
                 f"plan name: {state.get('plan_name')}, abbreviation {state.get('abbrev')}", registered_line,
                 f"state file: {state_text(path)}", f"Checkout: {checkout}"]
        if state.get("stop"):
            lines.append(f"stop: {state['stop'].get('reason')}: {state['stop'].get('detail')}")
        decisions, plan = get_auto_run_decisions(config), plan_of(config, state)
        ledger_lines, values = read_ledger(config, state)
        blocks, answers = [], []
        if plan is not None and "ledger_error" not in values:
            blocks, answers = answer_blocks(config, plan)
        emit([*lines, f"Decisions: {decisions}", *ledger_lines, *blocks],
             {**base_payload(state, path), "registered": registered, "checkout": checkout, "decisions": decisions,
              **values, "answers": answers, "record": state})
        return EXIT_STATE_FILE if "ledger_error" in values else EXIT_OK
    overviews, lines = [], []
    for path in state_files(chains_dir_of(config)):
        try:
            state = load_state(path)
        except LoopExit as exc:
            lines.append(f"{path.stem}: unreadable: {exc.message}")
            continue
        lines.append(f"{state['run_id']}: stage {state['stage']}, plan {state['plan']}")
        overviews.append(base_payload(state, path))
    if not overviews and not lines:
        lines.append("No plan chains.")
    emit(lines, {"chains": overviews})
    return EXIT_OK


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


class ChainParser(argparse.ArgumentParser):
    """argparse exits 2 on a usage error; here 2 means a bad state file, so use 1."""

    def error(self, message):
        raise LoopExit(EXIT_USAGE, f"usage error: {message}")


def build_parser() -> argparse.ArgumentParser:
    parser = ChainParser(description="Chain-state writer for an unattended /planwise plan chain.",
                         allow_abbrev=False)
    parser.add_argument("--config", type=Path, default=None, help="Path to config.yaml.")
    parser.add_argument("--init", action="store_true", help="Create the chain and print the design marker.")
    parser.add_argument("--boundary", action="store_true",
                        help="Record the end of a stage and print the next marker. Refused in a checkout that does not "
                             "hold the work.")
    parser.add_argument("--stop", action="store_true", help="Record a stop reason and end the chain.")
    parser.add_argument("--resume", action="store_true",
                        help="Move a stopped chain back to the stage it stopped from and print its marker. Refused in a "
                             "checkout that does not hold the work, unless --here goes with it.")
    parser.add_argument("--status", action="store_true", help="Print one chain with the line Checkout:, or list every chain.")
    parser.add_argument("--run", default=None, help="Chain id (file stem) or path to the state file.")
    parser.add_argument("--here", action="store_true",
                        help="With --resume: the branch of the work is merged into this checkout, so the chain goes on "
                             "here. A state file that lies in another linked worktree moves here.")
    parser.add_argument("--input", choices=list(INPUTS), default=None, help="With --init: the input class.")
    parser.add_argument("--mode", choices=list(MODES), default=None, help="With --init: attended or unattended.")
    parser.add_argument("--plan-name", default=None, dest="plan_name",
                        help="With --init: the plan name, as plan_build.py register takes it. With --stop or "
                             "--boundary --stage design: the plan name of a chain that records none.")
    parser.add_argument("--abbrev", default=None, help="With --init: the plan abbreviation, as plan_build.py register takes it.")
    parser.add_argument("--stage", choices=list(BOUNDARY_STAGES), default=None,
                        help="With --boundary: the stage that ends; it must be the chain's stage.")
    parser.add_argument("--plan", default=None, help="With --boundary --stage design: the Master Plan file.")
    parser.add_argument("--design", default=None, help="With --boundary --stage design: the Design Document file.")
    parser.add_argument("--sprint", type=int, default=None, help="With --boundary --stage author: the sprint number.")
    parser.add_argument("--last-sprint", action="store_true", dest="last_sprint",
                        help="With --boundary --stage author: the sprint is the plan's last.")
    parser.add_argument("--lint-exit", type=int, default=None, dest="lint_exit",
                        help="With --last-sprint: the exit code of the last lint.")
    parser.add_argument("--verdict", choices=list(VERDICTS), default=None,
                        help="With --boundary --stage review: the review verdict.")
    parser.add_argument("--parked", default=None, metavar="IDS",
                        help="Comma list of open or rejected gates of the decision ledger, such as D1,D2. Optional with "
                             "--verdict clean or findings, required with --stop --reason parked-gates.")
    parser.add_argument("--prompts-denied", action="store_true", dest="prompts_denied",
                        help="With --boundary: the session offers no plan-mode tools. A boundary that hands "
                             "off passes it to auto_run.py --init; any other boundary ignores it.")
    parser.add_argument("--reason", choices=list(STOP_REASONS), default=None,
                        help="With --stop: the reason. parked-gates needs --parked and a readable config.")
    parser.add_argument("--detail", default=None, help="With --stop or a needs-user verdict: one line of detail.")
    return parser


def check_flags(args, action: str) -> None:
    """Refuse --here, --parked and --plan-name with a call that does not take them, before anything is read."""
    if args.here and action != "resume":
        raise LoopExit(EXIT_USAGE, "--here goes with --resume only")
    parks = action == "stop" and args.reason == STOP_PARKED_GATES
    if parks and not parked_ids(args):
        raise LoopExit(EXIT_USAGE, f"--stop --reason {STOP_PARKED_GATES} needs --parked <gate ids>")
    reviews = action == "boundary" and args.stage == "review" and args.verdict in ("clean", "findings")
    if args.parked is not None and not (parks or reviews):
        raise LoopExit(EXIT_USAGE, "--parked goes with --boundary --stage review --verdict clean or findings, or with "
                                   f"--stop --reason {STOP_PARKED_GATES}")
    if args.plan_name is None or action == "init":  # --init first applies the rules of `plan_build.py register`
        return
    if action != "stop" and not (action == "boundary" and args.stage == "design"):
        raise LoopExit(EXIT_USAGE, "--plan-name goes with --init, --stop or --boundary --stage design")
    check_name_form(args.plan_name)


def stops_without_config(args, action: str) -> bool:
    """A stop needs no config when `--run` is the state file path, unless it must find its gates in the ledger."""
    if not is_state_path(args.run) or args.reason == STOP_PARKED_GATES:
        return False
    return action == "stop" or (action == "boundary" and args.stage == "review" and args.verdict == "needs-user")


def _fix_stdout() -> None:
    encoding = getattr(sys.stdout, "encoding", None)
    if encoding and encoding.lower() != "utf-8" and hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    _fix_stdout()
    try:
        args = build_parser().parse_args(argv)
        actions = [name for name in ACTIONS if getattr(args, name)]
        if len(actions) != 1:
            raise LoopExit(EXIT_USAGE, "give exactly one of --init, --boundary, --stop, --resume, --status")
        check_flags(args, actions[0])
        refusals = (OSError, ValueError, SystemExit) + ((yaml.YAMLError,) if HAS_YAML else ())
        try:
            config = load_config(Path(__file__), config_path=args.config)
        except refusals as exc:  # one line, never a traceback
            if isinstance(exc, SystemExit):
                # load_config exits with a bare status code, which reads as "1".
                message = "config.yaml not found or not loadable"
            else:
                message = (str(exc).strip().splitlines() or [type(exc).__name__])[0]
            if not stops_without_config(args, actions[0]):
                raise LoopExit(EXIT_USAGE, f"the config did not load: {message}")
            config = None
        handler = {"init": cmd_init, "boundary": cmd_boundary, "stop": cmd_stop, "resume": cmd_resume,
                   "status": cmd_status}[actions[0]]
        return handler(args, config)
    except LoopExit as exc:
        emit([exc.message], {"error": exc.message, **exc.extra})
        return exc.code
    except OSError as exc:  # a state file that cannot be written gets a line, never a traceback
        message = f"a file could not be read or written: {exc}"
        emit([message], {"error": message})
        return EXIT_USAGE


if __name__ == "__main__":
    sys.exit(main())
