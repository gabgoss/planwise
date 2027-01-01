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

Exit codes: 0 ok; 1 usage error, refusal (a stop on a live chain writes the
stop into the state and prints the marker), a refused write, or an unreadable
file other than the state file; 2 state file missing, unreadable or fails
validation (the file is never touched on this path).

A `--run` that is a path to the state file needs no readable config for --stop
and for --boundary --stage review --verdict needs-user, so a chain stops even
when config.yaml is missing or malformed. Any other call prints one error line
when the config cannot load.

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
from config_loader import get_plan_chain_config, get_plan_names_config, load_config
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
STOP_BUILD_FAILED = "build-failed"
STOP_CRITICAL_QUESTION = "critical-question"
STOP_REVIEW_NEEDS_USER = "review-needs-user"
STOP_OTHER = "other"
STOP_REASONS = (STOP_BUILD_FAILED, STOP_CRITICAL_QUESTION, STOP_REVIEW_NEEDS_USER, STOP_OTHER)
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
# Keys that --init writes and a state file from an older --init lacks. A present key must hold these types.
OPTIONAL_KEYS = {
    "plan_name": (str, type(None)),
    "abbrev": (str, type(None)),
    "session": (str, type(None)),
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
    review = data["review"]
    if review is not None and any(key not in review for key in REVIEW_KEYS):
        raise LoopExit(EXIT_STATE_FILE,
                       f"state file review record needs keys {', '.join(REVIEW_KEYS)}: {state_text(path)}")
    return data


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


def write_stop(state: dict, path: Path, action: str, literal: str, detail: str) -> list[str]:
    """Record a stop and the stage it ended, save the state, and return the lines that end on the marker."""
    stopped_from = state["stage"]
    state["stage"] = "stopped"
    state["gate"] = None
    state["stop"] = {"reason": literal, "detail": detail, "action": action, "from": stopped_from, "at": now_iso()}
    add_history(state, f"stop:{action}", f"{literal}: {detail}")
    save_state(path, state)
    return [f"Plan chain {state['run_id']} stopped: {literal}: {detail}", marker(state, path)]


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
# Actions
# ---------------------------------------------------------------------------


def name_refusal(args, config: dict) -> str | None:
    """The REFUSED line `plan_build.py register` would print for this plan name and abbreviation, or None.

    The rules live in plan_register.py. It is imported here, so only an --init with a name loads the build modules.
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
        save_state(path, state)
    except BaseException as exc:
        # allocate_run_path claimed an empty file. Remove it, so --status never lists it as unreadable.
        with contextlib.suppress(OSError):  # what refused the save may refuse this too
            remove_retrying(path)
        if not isinstance(exc, OSError):
            raise
        raise LoopExit(EXIT_USAGE, f"could not write the chain state file {state_text(path)}: {exc}")
    emit([f"Plan chain {run_id} ({args.mode}, input {args.input})", *warnings, marker(state, path)],
         {**base_payload(state, path), "chain": state["chain"], "gate": state["gate"], "warnings": warnings})
    return EXIT_OK


def advance(state: dict, path: Path, config: dict | None, stage: str, gate_kind: str | None, event: str,
            detail: str) -> int:
    """Move to the next stage, write its gate, save, and print the marker."""
    state["stage"] = stage
    state["gate"] = gate_record(gate_kind, config)
    add_history(state, event, detail)
    save_state(path, state)
    emit([f"Plan chain {state['run_id']}: {detail}", marker(state, path)],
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
             sprint: tuple[str, dict] | None = None) -> int:
    """Run `auto_run.py --init` and relay its marker, or stop the chain on any other result.

    `sprint` is the last sprint's record, written only when the hand-off succeeds.
    """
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
            emit([message, *human], {"error": message, "run": state["run_id"], "handoff": state["handoff"]})
            return EXIT_USAGE
        emit([f"Plan chain {state['run_id']}: {detail}; handed off to auto run {payload['run']}", *human],
             {**base_payload(state, path), "handoff": state["handoff"]})
        return EXIT_OK
    message = payload.get("error") or done.stderr.strip() or f"exit {done.returncode}"
    lines = write_stop(state, path, "boundary", STOP_OTHER, f"auto_run.py --init failed: {message}")
    emit(lines, {**base_payload(state, path), "stop": STOP_OTHER, "child_exit": done.returncode})
    return EXIT_USAGE


def boundary_design(args, config: dict, state: dict, path: Path) -> int:
    if not args.plan or not args.design:
        raise LoopExit(EXIT_USAGE, "--boundary --stage design needs --plan <Master Plan> and --design <Design Document>")
    master, design = project_path(config, args.plan), project_path(config, args.design)
    for label, file in (("Master Plan", master), ("Design Document", design)):
        if not file.is_file():
            raise LoopExit(EXIT_USAGE, f"{label} not found: {file.as_posix()}")
    name, abbrev = state.get("plan_name"), state.get("abbrev")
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
        lines = write_stop(state, path, "boundary", STOP_BUILD_FAILED, "; ".join(failures))
        emit(lines, {**base_payload(state, path), "stop": STOP_BUILD_FAILED, "failures": failures})
        return EXIT_USAGE
    if state["chain"]["run"] and not state["chain"]["review"]:
        return hand_off(args, config, state, path, "boundary:author", f"{detail}, the last sprint", sprint=record)
    state["sprints"][record[0]] = record[1]
    next_stage = "review" if state["chain"]["run"] else "close"
    return advance(state, path, config, next_stage, GATE_ALWAYS, "boundary:author", f"{detail}, the last sprint")


def boundary_review(args, config: dict, state: dict, path: Path) -> int:
    if args.verdict is None:
        raise LoopExit(EXIT_USAGE, f"--boundary --stage review needs --verdict ({', '.join(VERDICTS)})")
    state["review"] = {"verdict": args.verdict, "at": now_iso(), "fix": None}
    if args.verdict == "needs-user":
        add_history(state, "boundary:review", "verdict needs-user")
        detail = args.detail or "a review finding needs a user decision"
        lines = write_stop(state, path, "boundary", STOP_REVIEW_NEEDS_USER, detail)
        emit(lines, {**base_payload(state, path), "stop": STOP_REVIEW_NEEDS_USER})
        return EXIT_USAGE
    if args.verdict == "findings":
        return advance(state, path, config, "fix", GATE_ALWAYS, "boundary:review", "verdict findings")
    return hand_off(args, config, state, path, "boundary:review", "verdict clean")


def boundary_fix(args, config: dict, state: dict, path: Path) -> int:
    if state["review"] is None:
        raise LoopExit(EXIT_USAGE, "the chain records no review: a fix follows the review boundary")
    state["review"]["fix"] = {"at": now_iso()}
    return hand_off(args, config, state, path, "boundary:fix", "fix applied")


def boundary_close(args, config: dict, state: dict, path: Path) -> int:
    state["stage"] = "done"
    state["gate"] = None
    add_history(state, "boundary:close", "chain closed")
    save_state(path, state)
    emit([f"Plan chain {state['run_id']} closed"], base_payload(state, path))
    return EXIT_OK


def cmd_boundary(args, config: dict) -> int:
    path = resolve_state_path(config, args.run)
    state = load_state(path)
    if args.stage is None:
        raise LoopExit(EXIT_USAGE, f"--boundary needs --stage ({', '.join(BOUNDARY_STAGES)})")
    if args.stage != state["stage"]:
        raise LoopExit(EXIT_USAGE, f"--stage {args.stage} does not match the chain's stage {state['stage']}",
                       stage=state["stage"], state=state_text(path))
    handler = {"design": boundary_design, "author": boundary_author, "review": boundary_review,
               "fix": boundary_fix, "close": boundary_close}[args.stage]
    return handler(args, config, state, path)


def cmd_stop(args, config: dict) -> int:
    path = resolve_state_path(config, args.run)
    state = load_state(path)
    if args.reason is None:
        raise LoopExit(EXIT_USAGE, f"--stop needs --reason ({', '.join(STOP_REASONS)})")
    if state["stage"] in ("done", "stopped"):
        raise LoopExit(EXIT_USAGE, f"chain {state['run_id']} has already ended at stage {state['stage']}",
                       stage=state["stage"], state=state_text(path))
    lines = write_stop(state, path, "stop", args.reason, args.detail or "no detail given")
    emit(lines, {**base_payload(state, path), "stop": args.reason})
    return EXIT_OK


def cmd_resume(args, config: dict | None) -> int:
    path = resolve_state_path(config, args.run)
    state = load_state(path)
    if state["stage"] != "stopped":
        raise LoopExit(EXIT_USAGE, f"chain {state['run_id']} is at stage {state['stage']}, not stopped: "
                                   "only a stopped chain resumes", stage=state["stage"], state=state_text(path))
    stopped_from = (state["stop"] or {}).get("from")
    if stopped_from not in RESUME_GATES:
        raise LoopExit(EXIT_USAGE, f"chain {state['run_id']} records no stage to resume", state=state_text(path))
    reason = state["stop"].get("reason")
    state["stop"] = None
    return advance(state, path, config, stopped_from, RESUME_GATES[stopped_from], "resume",
                   f"resumed at stage {stopped_from} after {reason}")


def registration(config: dict | None, state: dict) -> tuple[bool | None, str]:
    """Whether `plan_build.py register` already ran for the plan name and abbreviation --init recorded.

    The registration writes the Design Document, the stub Master Plan and the build manifest, so done needs all
    three. --init refused a plan folder or manifest that already existed, so the files were written after this
    chain claimed the name. A Design Document whose chain line names another chain still belongs to that chain,
    and reads foreign. Done prints the project-relative paths that `--boundary --stage design` takes as --plan
    and --design.
    """
    name, abbrev = state.get("plan_name"), state.get("abbrev")
    if not name or not abbrev:
        return None, "registration: unknown, the chain records no plan name"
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
        path = resolve_state_path(config, args.run)
        state = load_state(path)
        registered, registered_line = registration(config, state)
        lines = [f"chain {state['run_id']}: stage {state['stage']}, mode {state['mode']}, plan {state['plan']}",
                 f"plan name: {state.get('plan_name')}, abbreviation {state.get('abbrev')}", registered_line,
                 f"state file: {state_text(path)}"]
        if state.get("stop"):
            lines.append(f"stop: {state['stop'].get('reason')}: {state['stop'].get('detail')}")
        emit(lines, {**base_payload(state, path), "registered": registered, "record": state})
        return EXIT_OK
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
    parser.add_argument("--boundary", action="store_true", help="Record the end of a stage and print the next marker.")
    parser.add_argument("--stop", action="store_true", help="Record a stop reason and end the chain.")
    parser.add_argument("--resume", action="store_true",
                        help="Move a stopped chain back to the stage it stopped from and print its marker.")
    parser.add_argument("--status", action="store_true", help="Print one chain, or list every chain.")
    parser.add_argument("--run", default=None, help="Chain id (file stem) or path to the state file.")
    parser.add_argument("--input", choices=list(INPUTS), default=None, help="With --init: the input class.")
    parser.add_argument("--mode", choices=list(MODES), default=None, help="With --init: attended or unattended.")
    parser.add_argument("--plan-name", default=None, dest="plan_name",
                        help="With --init: the plan name, as plan_build.py register takes it.")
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
    parser.add_argument("--prompts-denied", action="store_true", dest="prompts_denied",
                        help="With --boundary: the session offers no plan-mode tools. A boundary that hands "
                             "off passes it to auto_run.py --init; any other boundary ignores it.")
    parser.add_argument("--reason", choices=list(STOP_REASONS), default=None, help="With --stop: the reason.")
    parser.add_argument("--detail", default=None, help="With --stop or a needs-user verdict: one line of detail.")
    return parser


def stops_without_config(args, action: str) -> bool:
    """A stop needs no config when `--run` is the state file path."""
    if not is_state_path(args.run):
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
