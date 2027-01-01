#!/usr/bin/env python3
"""Run-state writer for `/planwise run --auto-run`.

An auto run chains plan sessions with no person present. Each session files
the bugs and errors it found as backlog items at close, and the backlog loop
then works exactly those items before the run returns to the plan. This
script owns the run state file `{plans_dir}/Plan-Runs/{YYYYMMDD-HHMMSS}.json`,
one file per run, and is its only writer. The hooks module reads the marker
line this script prints and starts the next step.

Subcommands, each printing short human lines and then ONE final line that is a
single-line JSON object:

  --init            create the run, resolve the first session, print the
                    preflight warnings and the marker. Refuses while an open
                    run exists for the same plan, and prints its resume command
  --enter           reconcile a finished backlog loop, check the caps and the
                    blocking items, then resume the current session's open
                    attempt, or resolve the next session and open a new attempt
                    with a backlog snapshot. Issues the owner token
                    `auto-run:<run-id>` and prints `Filing: done` or
                    `Filing: pending`. On a finished run it exits 0 on the
                    `done` marker and writes nothing. Exit 4 while a finished
                    backlog phase left paths uncommitted
  --admit           check the item caps before the backlog author is dispatched
  --boundary        close a session: check the candidate counts and each filed
                    item's source line, apply `context.auto_run_questions` to
                    an item whose questions nobody answered, start the backlog
                    loop over the filed ids, resolve the next session, print
                    the marker
  --loop-candidate  record a candidate found during the backlog phase
  --stop            record a stop reason, print the stop summary and the marker
  --status          print one run, or list every run, in plain lines; never
                    prints a marker line
  --land            at phase `done`, push the working directory's branch onto
                    the default branch of `origin`, fast-forward only. A refused
                    push prints the branch and the merge command. Exit 0 on
                    every outcome, 1 before phase `done`

The marker is the last text line before the JSON line of --init, --boundary,
--stop and --land, from MARKER_FORMAT. `seq` is the length of the state's history.

Exit codes: 0 ok; 1 usage error, refusal (a refusal on a live run writes the
stop into the state and prints the stop summary), a refused write, or an
unreadable file other than the state file; 2 state file missing, unreadable or
unparseable (the file is never touched on this path); 4 a finished backlog
phase left uncommitted paths, which --enter lists.

`Plan-Runs/` holds `.json` files only, so no plan reader that globs `*.md`
ever reads it as a plan file.
"""

import argparse
import contextlib
import hashlib
import itertools
import json
import os
import re
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

# Import shared helpers from the sibling scripts
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__
from atomic_replace import remove_retrying, write_text_atomic
from backlog_loop import RUNS_DIRNAME as LOOP_RUNS_DIRNAME
from backlog_loop import (
    LoopExit,
    allocate_run_path,
    emit,
    load_run,
    now_iso,
    state_text,
)
from backlog_questions import QuestionError, answer_question, unanswered_questions
from config_loader import (
    CONFIG_READ_ERRORS,
    configs_at,
    get_auto_run_land,
    get_auto_run_questions,
    get_auto_run_session_cap,
    get_launch_config,
    get_token_saver_extension_config,
    load_config,
)
from constants import PLAN_BUILD_DIRNAME
from install_check import (
    default_config_dir,
    main_checkout_root,
    state_file,
    state_files,
)
from item_frontmatter import read_item_frontmatter
from item_shape import compute_item_shape
from markdown_parser import normalize_id
from plan_copies import DoubleFolder
from resolve_next_session import first_open_session, is_complete

MARKER_FORMAT = "PLANWISE AUTO RUN: run={run} seq={seq} phase={phase} state={state}"
MARKER_PREFIX = MARKER_FORMAT.split("run=", 1)[0]

SCHEMA_VERSION = 1
RUNS_DIRNAME = "Plan-Runs"
EXIT_OK = 0
EXIT_USAGE = 1
EXIT_STATE_FILE = 2
EXIT_UNCOMMITTED = 4

PHASES = ("run", "backlog", "done", "stopped")
# Older versions stored this number in every run that had no --max-sessions flag.
UNFLAGGED_MAX_SESSIONS = 10
SESSION_FLAG = "--max-sessions"
CONFIG_SOURCE = "config"
OUTCOMES = ("COMPLETE", "INCOMPLETE", "CHECKPOINT")
DEFAULT_MAX_ITEMS = 20
MAX_ITEMS_PER_SESSION = 8
OWNER_TOKEN_PREFIX = "auto-run:"
RESUME_COMMAND = "/planwise run --auto-resume {run}"
BUILD_PLAN_TOOL = "mcp__planwise__build_plan"
BUILD_PLAN_ALLOW_ENTRIES = (BUILD_PLAN_TOOL, "mcp__planwise", "mcp__planwise__*")
LOOP_CLOSED_OUTCOMES = ("COMPLETE", "CLOSED")
LOOP_NO_ELIGIBLE = "No eligible items for the loop."

# The settings key that makes the host deny a call that would otherwise wait on a
# prompt. Only user settings, managed settings and --settings can set it; a project
# file cannot. --init reads the user settings file. For a --settings launch the handler
# passes --prompts-denied, because the launched session offers no plan-mode tools.
DENY_PROMPTS_KEY = "denyInsteadOfPrompting"
# The launch line of an unattended run. --init fills {model} and {effort} from
# context.launch_model and context.launch_effort, and {plan} with the Master Plan.
LAUNCH_LINE = (
    'claude --bg --permission-mode auto --model {model} --effort {effort} '
    '--settings <settings file> "/planwise run @{plan} --auto-run"'
)
# A template: --init fills {path} with the user settings file it read, and the launch line's fields.
PROMPTING_MODE_WARNING = (
    f"WARNING: {{path}} does not set permissions.{DENY_PROMPTS_KEY} to true, so a prompt in this run "
    "can wait for an answer. Start the run with this launch line: " + LAUNCH_LINE
)
# Printed in place of the warning when the handler passes --prompts-denied, with the same
# fields. The handler's report is an inference, so the note keeps the launch line. It must
# not name the settings key, so a reader of the warning lines does not count it as one.
PROMPTS_DENIED_NOTE = (
    "NOTE: {path} does not set the deny-prompts key, and the handler reports no plan-mode tools. "
    "A launch that passes the key with --settings removes those tools. If this run did not start "
    "that way, a prompt can wait for an answer: start it with this launch line: " + LAUNCH_LINE
)
ALLOW_RULE_WARNING = (
    f"WARNING: no settings file holds an allow entry for {BUILD_PLAN_TOOL}. "
    "The tool asks a permission dialog even in auto mode, and an unattended run cannot answer it. "
    f'Add "{BUILD_PLAN_TOOL}" to permissions.allow in .claude/settings.json.'
)
# The rule needs the plugin-qualified name. Measured on Claude Code 2.1.358 with the built-in guard
# loaded: this rule, `Workflow(*)` and a bare `Workflow` let the launch through. `Workflow(planwise:*)`
# did not. hooks/workflow-approval/names.ts holds the same name.
PLAN_BODIES_WORKFLOW = "planwise:plan-bodies"
WORKFLOW_ALLOW_RULE = f"Workflow({PLAN_BODIES_WORKFLOW})"
WORKFLOW_ALLOW_ENTRIES = (WORKFLOW_ALLOW_RULE, "Workflow", "Workflow(*)")
WORKFLOW_RULE_WARNING = (
    "WARNING: the user, project and local settings files hold no allow entry for the "
    f"{PLAN_BODIES_WORKFLOW} workflow. Where Claude Code's built-in guard cc-plugin-sec-default loads, its launch "
    "opens a permission prompt in default permission mode, and an unattended run cannot answer it. Start the run "
    f'with --permission-mode auto, or add "{WORKFLOW_ALLOW_RULE}" to permissions.allow in .claude/settings.json. '
    "A rule in managed settings or in a --settings file also works, and this check does not read those."
)
# The host checks a deny rule first, then an ask rule, then an allow rule, so the order here is the
# order of the search. --init fills {path} and {entry}.
WORKFLOW_BLOCKED_WARNINGS = {
    "deny": ("WARNING: {path} holds \"{entry}\" in permissions.deny, so Claude Code refuses the launch of the "
             f"{PLAN_BODIES_WORKFLOW} workflow. Plan sessions are then authored by one agent dispatch each. "
             "Remove the rule to use the workflow."),
    "ask": ("WARNING: {path} holds \"{entry}\" in permissions.ask, so the launch of the "
            f"{PLAN_BODIES_WORKFLOW} workflow can open a permission prompt that an unattended run cannot answer. "
            "An allow rule does not override it. Remove the rule before the run."),
}
# The host protects every folder named .claude, and no allow rule pre-approves an edit there.
PROTECTED_FOLDER_SEGMENT = ".claude"
WORKTREES_SEGMENT = "worktrees"
PROTECTED_FOLDER_WARNING = (
    f"WARNING: the project path holds a {PROTECTED_FOLDER_SEGMENT} folder. {PROTECTED_FOLDER_SEGMENT} is a "
    "protected folder, and no allow rule pre-approves an edit there. An unattended run in this project "
    "may stop at its first plan-file edit. Run it from a checkout outside any .claude folder."
)

# Stop and refusal literals. Each names one stop row of the auto-run design or
# one refusal of a subcommand. A stop ends the run in phase `stopped`.
STOP_PLAN_COMPLETE = "plan-complete"
STOP_PLAN_COMPLETE_OPEN = "plan-complete-open-items"
STOP_UNANSWERED_QUESTION = "unanswered-question"
STOP_PLAN_AWAITING_USER = "plan-awaiting-user-action"
STOP_NEXT_UNSCAFFOLDED = "next-session-unscaffolded"
STOP_SESSION_CAP = "session-cap-reached"
STOP_ITEM_CAP = "item-cap-reached"
STOP_SESSION_ITEM_CAP = "session-item-cap-reached"
STOP_INCOMPLETE_TWICE = "session-incomplete-twice"
STOP_ITEM_FAILED_TWICE = "item-failed-twice"
# How `release_review.py check` starts the label of each gap. An open item can cover such a gap
# already, and that is no fix that failed.
RELEASE_REVIEW_LABEL = "release-review-"
STOP_BLOCKING_ITEM_OPEN = "blocking-item-open"
STOP_CRITICAL_QUESTION = "critical-question"
STOP_PUSH_REFUSED = "push-refused"
STOP_OTHER = "other"
STOP_COUNT_MISMATCH = "candidate-count-mismatch"
STOP_SOURCE_MISSING = "filed-item-names-no-session"
STOP_LOOP_START_FAILED = "loop-start-failed"
STOP_MASTER_PLAN_MISSING = "master-plan-missing"
REFUSE_OPEN_RUN = "open-run-exists"
REFUSE_UNCOMMITTED = "backlog-phase-uncommitted"
MANUAL_STOP_REASONS = (STOP_CRITICAL_QUESTION, STOP_PUSH_REFUSED, STOP_OTHER)
# A --boundary run may be repeated after one of these, once the cause is fixed.
BOUNDARY_RETRY_STOPS = (STOP_COUNT_MISMATCH, STOP_SOURCE_MISSING, STOP_UNANSWERED_QUESTION,
                        STOP_LOOP_START_FAILED)

ACTIONS = ("init", "enter", "admit", "boundary", "loop_candidate", "stop", "status", "land")
# The outcomes of --land. Each is the first word of its `land` history row.
LAND_LANDED = "landed"
LAND_REFUSED = "refused"
LAND_SKIPPED = "skipped"
LAND_DISABLED = "disabled"
# --land runs git as GIT_COMMAND, and stops a call that outlives GIT_TIMEOUT_SECONDS.
GIT_COMMAND = ("git",)
GIT_TIMEOUT_SECONDS = 60

REQUIRED_KEYS = {
    "schema_version": int,
    "run_id": str,
    "plan": str,
    "created": str,
    "phase": str,
    "seq": int,
    "caps": dict,
    "counters": dict,
    "current": dict,
    "sessions": dict,
    "items": dict,
    "loop_candidates": list,
    "history": list,
}

SESSION_CAP_LINE_RE = re.compile(rb"^[ \t]+auto_run_(?:session_cap|max_sessions)[ \t]*:")
_ORCH_NAME_RE = re.compile(r"^(?P<abbrev>.+)-S(?P<sprint>\d+)-(?P<session>\d+)-Orchestration\.md$")
_FRONTMATTER_ID_RE = re.compile(r"^id:[ \t]*[\"']?([^\"'\s]+)", re.MULTILINE)
_STATUS_LINE_RE = re.compile(r"^\*\*Status:\*\*[ \t]*([^\r\n]*)", re.MULTILINE)
_CANDIDATE_LINE_RE = re.compile(r"^[ \t]*(?:[-*][ \t]+)?(?:\*\*)?label(?:\*\*)?[ \t]*:(?:\*\*)?", re.IGNORECASE | re.MULTILINE)
_FACT_FIELD_RE = re.compile(r"^[ \t]*(?:[-*][ \t]+)?([A-Z_]+):[ \t]*([^\r\n]*)")
_ID_TOKEN_RE = re.compile(r"[A-Za-z0-9-]+")
# A backlog id as evidence cites it: digits, or a letter prefix and digits (`{NNN}`, `{PREFIX}-{NNN}`).
_BACKLOG_ID_TOKEN_RE = re.compile(r"^(?:[A-Za-z]+-)?\d+$")


class AutoRunStop(Exception):
    """A stop on a live run: the literal, the detail, extra JSON keys."""

    def __init__(self, literal: str, detail: str, **extra):
        super().__init__(detail)
        self.literal = literal
        self.detail = detail
        self.extra = extra


# ---------------------------------------------------------------------------
# State file I/O
# ---------------------------------------------------------------------------


def runs_dir_of(config: dict) -> Path:
    return Path(config["_plans_dir"]) / RUNS_DIRNAME


def resolve_state_path(config: dict, run: str | None) -> Path:
    """A `--run` value is a file stem or a path to the state file.

    A run that started in the main checkout keeps its state file there after the session enters
    a linked worktree. A stem that names no file in the worktree resolves to that one.
    """
    if not run:
        raise LoopExit(EXIT_USAGE, "--run is required for this subcommand")
    if "/" in run or "\\" in run or Path(run).is_absolute():
        return Path(run)
    name = run if run.endswith(".json") else f"{run}.json"
    return state_file(runs_dir_of(config), name)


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
    missing = [key for key, kind in REQUIRED_KEYS.items() if not isinstance(data.get(key), kind)]
    if missing:
        raise LoopExit(
            EXIT_STATE_FILE,
            f"state file lacks required keys {', '.join(missing)}: {state_text(path)}",
        )
    if data["phase"] not in PHASES:
        raise LoopExit(EXIT_STATE_FILE, f"state file has an unknown phase {data['phase']!r}: {state_text(path)}")
    # A state written before the dirty-path baseline existed has none: every dirty path then counts.
    if not isinstance(data.get("git_baseline"), dict):
        data["git_baseline"] = {}
    return data


def save_state(path: Path, state: dict) -> None:
    """The one writer: a temporary sibling first, then an atomic replace that retries a refusal."""
    state["seq"] = len(state["history"])
    write_text_atomic(path, json.dumps(state, indent=2, ensure_ascii=False) + "\n")


def add_history(state: dict, event: str, detail: str) -> None:
    """One history row per subcommand that writes. `seq` is the history length."""
    state["history"].append({"at": now_iso(), "event": event, "detail": detail})
    state["seq"] = len(state["history"])


def marker(state: dict, path: Path) -> str:
    return MARKER_FORMAT.format(run=state["run_id"], seq=state["seq"], phase=state["phase"], state=state_text(path))


def run_config(config: dict, path: Path) -> dict:
    """The config of the checkout that holds the run's state file: the one source of the session cap.

    A run that started in the main checkout keeps its state file there while its sessions work
    in a linked worktree, and a worktree has a config file of its own. Reading the cap beside
    the state file gives `--init`, each `--enter` and a resume from any folder the same answer.
    A plans folder outside the checkouts belongs to all of them, and the main checkout's config
    then counts. A config that is not readable is an error, never a reason to read another one.
    """
    folder = path.resolve().parent
    holds = folder == runs_dir_of(config).resolve()
    if holds and folder.is_relative_to(checkout_root(Path(config["_project_root"]).resolve())):
        return config
    own = Path(config["_config_path"])
    main_root = main_checkout_root(own.parent)
    twins = [] if main_root is None else [main_root / own.name]
    if not holds:
        # The same project in the checkout that holds the state file.
        twins.append(checkout_root(folder) / own.relative_to(checkout_root(own.parent)))
    unreadable = None
    for found in itertools.chain(filter(Path.is_file, twins), [] if holds else configs_above(folder)):
        try:
            beside = load_config(Path(__file__), config_path=found)
        except CONFIG_READ_ERRORS as exc:
            unreadable = unreadable or f"config.yaml cannot be read: {state_text(found)}: {' '.join(str(exc).split())}"
            continue
        if folder == runs_dir_of(beside).resolve():
            return beside
    if holds and unreadable is None:
        return config
    reason = unreadable or (f"no readable planwise config.yaml names {state_text(folder)}, "
                            "which holds the run's state file")
    raise LoopExit(EXIT_USAGE, f"{reason}. Repair it, or add {SESSION_FLAG} <n> to set the session cap of this run")


def checkout_root(folder: Path) -> Path:
    """The nearest folder at or above `folder` that holds a `.git`, or `folder` outside git."""
    return next((level for level in (folder, *folder.parents) if (level / ".git").exists()), folder)


def configs_above(folder: Path) -> Iterator[Path]:
    """Every planwise config of each level from `folder` up to the checkout root, nearest first.

    A plan folder or a sample folder can hold a config too, so the first one need not be the project's.
    """
    for level in (folder, *folder.parents):
        yield from configs_at(level)
        if (level / ".git").exists():
            return


def session_cap(config: dict, state: dict, path: Path) -> tuple[int | None, str]:
    """The session cap that applies now, None for no cap, and the setting it comes from.

    A number that `--max-sessions` gave holds for this run. Without one the run follows
    its run_config, which is read again on each call, so a changed key frees a run that
    stopped at the cap. A state file of an older version names no
    source: any number but its default came from the flag there.
    """
    caps = state["caps"]
    fixed = caps.get("max_sessions")
    unnamed = "source" not in caps and fixed not in (None, UNFLAGGED_MAX_SESSIONS)
    if caps.get("source") == SESSION_FLAG or unnamed:
        return fixed, SESSION_FLAG
    cap = get_auto_run_session_cap(run_config(config, path))
    return cap, "context.auto_run_session_cap" if cap is None else "context.auto_run_max_sessions"


def session_cap_detail(config: dict, path: Path, entered: int, cap: int, source: str) -> str:
    """The detail of a session-cap stop: the cap, its source, how to raise it, and the file read."""
    if source == SESSION_FLAG:
        how = f"add {SESSION_FLAG} <n> to the resume command"
    else:
        file = state_text(run_config(config, path)["_config_path"])
        how = f"raise that key or set context.auto_run_session_cap to off in {file}, then resume"
    return f"{entered} sessions entered, cap {cap} from {source}; to go on, {how}"


def require_session_flag(args) -> None:
    if args.max_sessions is not None and args.max_sessions < 1:
        raise LoopExit(EXIT_USAGE, "--max-sessions must be at least 1")


def resume_command(state: dict) -> str:
    return RESUME_COMMAND.format(run=state["run_id"])


def base_payload(state: dict, path: Path) -> dict:
    return {"run": state["run_id"], "seq": state["seq"], "phase": state["phase"], "state": state_text(path)}


def write_stop(state: dict, path: Path, subcommand: str, literal: str, detail: str) -> list[str]:
    """Record a stop, save the state, and return the stop summary lines."""
    state["phase"] = "stopped"
    state["ended"] = now_iso()
    state["stop"] = {"reason": literal, "detail": detail, "subcommand": subcommand, "at": state["ended"]}
    add_history(state, f"stop:{subcommand}", f"{literal}: {detail}")
    save_state(path, state)
    return stop_summary(state, path)


def end_plan_complete(state: dict, subcommand: str) -> str:
    """End the run normally on a finished plan: phase done, a stop record.

    The run's own record decides the literal. A filed item that is still open, or a last
    verification verdict of FAIL, ends the run as plan-complete-open-items. Any other end
    stays plan-complete. Both ends store the open item ids and the last verdict.
    The caller adds its history row, saves, and exits 0. Returns the line to print.
    """
    open_items = sorted(item for item, rec in state["items"].items() if not rec.get("closed"))
    last_verdict = state.get("last_verdict")
    literal = STOP_PLAN_COMPLETE_OPEN if open_items or last_verdict == "FAIL" else STOP_PLAN_COMPLETE
    state["phase"] = "done"
    state["ended"] = now_iso()
    state["stop"] = {"reason": literal, "detail": f"{state['plan']} is complete",
                     "subcommand": subcommand, "at": state["ended"],
                     "open_items": open_items, "last_verdict": last_verdict}
    return f"Plan complete: {state['plan']}"


def stop_summary(state: dict, path: Path, resume: bool = True) -> list[str]:
    stop = state.get("stop") or {}
    lines = [f"STOPPED: {stop.get('reason')}: {stop.get('detail')}"]
    open_items = stop.get("open_items")
    if open_items:
        shown = ", ".join(
            f"{item} (loop outcome {(state['items'].get(item) or {}).get('loop_outcome') or 'not run'})"
            for item in open_items)
        lines.append(f"Open items: {shown}")
    if stop.get("last_verdict"):
        lines.append(f"Last verdict: {stop['last_verdict']}")
    lines.append(f"State file: {state_text(path)}")
    if resume:
        lines.append(f"Resume: {resume_command(state)}")
    return lines


def refuse(state: dict, path: Path, subcommand: str, stop: AutoRunStop) -> int:
    """Print the stop summary, the marker and the JSON line; exit 1."""
    lines = write_stop(state, path, subcommand, stop.literal, stop.detail)
    emit(
        [*lines, marker(state, path)],
        {**base_payload(state, path), "error": stop.detail, "stop": stop.literal, "resume": resume_command(state),
         **stop.extra},
    )
    return EXIT_USAGE


# ---------------------------------------------------------------------------
# Plan, backlog and settings readers
# ---------------------------------------------------------------------------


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


def session_id_of(orchestration: Path) -> str | None:
    """`ABC-S01-02` from `ABC-S01-02-Orchestration.md`, or None."""
    match = _ORCH_NAME_RE.match(orchestration.name)
    if match is None:
        return None
    return f"{match['abbrev']}-S{match['sprint']}-{match['session']}"


def master_status(master: Path) -> str:
    """The Master Plan's `**Status:**` value, or an empty string."""
    try:
        text = master.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    match = _STATUS_LINE_RE.search(text)
    return match.group(1).strip() if match else ""


def awaits_user(status: str) -> bool:
    lower = status.lower()
    return "awaiting" in lower or "gate_pending" in lower


def backlog_items(config: dict) -> dict[str, Path]:
    """Map each top-level backlog item id (frontmatter `id:`) to its file."""
    found: dict[str, Path] = {}
    backlog_dir = Path(config["_backlog_dir"])
    for path in sorted(backlog_dir.glob("*.md")):
        if path.name.startswith("00-"):
            continue
        try:
            head = path.read_text(encoding="utf-8", errors="replace")[:2000]
        except OSError:
            continue
        if not head.startswith("---"):
            continue
        match = _FRONTMATTER_ID_RE.search(head)
        if match:
            found[match.group(1)] = path
    return found


def count_candidates(path: Path | None) -> int:
    """Count candidate blocks: each block opens with a `label:` line."""
    if path is None or not path.is_file():
        return 0
    return len(_CANDIDATE_LINE_RE.findall(path.read_text(encoding="utf-8", errors="replace")))


def read_factsheet(path: Path | None) -> list[dict[str, str]]:
    """Blocks of `KEY: value` lines, each opened by a `### {label}` heading or a `LABEL:` line.

    The preflight agent writes the heading form; its text after `### ` is the block's LABEL.
    A heading block that never gets a `DISPOSITION:` line is a plain section heading, not a
    block, and is dropped. A block opened by a `LABEL:` line is always kept.
    """
    if path is None:
        return []
    if not path.is_file():
        raise LoopExit(EXIT_USAGE, f"--factsheet file not found: {path.as_posix()}")
    blocks: list[dict[str, str]] = []
    from_heading: list[bool] = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith("### "):
            blocks.append({"LABEL": line[4:].strip()})
            from_heading.append(True)
            continue
        match = _FACT_FIELD_RE.match(line)
        if match is None:
            continue
        key, value = match.group(1), match.group(2).strip()
        if key == "LABEL":
            blocks.append({"LABEL": value})
            from_heading.append(False)
        elif blocks:
            blocks[-1].setdefault(key, value)
    return [block for block, heading in zip(blocks, from_heading) if not heading or "DISPOSITION" in block]


def user_settings_path() -> Path:
    """The user settings file: under CLAUDE_CONFIG_DIR when it is set, else under ~/.claude."""
    return default_config_dir() / "settings.json"


def read_settings_permissions(path: Path) -> dict | None:
    """The `permissions` block of one settings file, or None when the file cannot be read as JSON.

    `utf-8-sig` also reads a file that starts with a byte order mark.
    """
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    permissions = data.get("permissions") if isinstance(data, dict) else None
    return permissions if isinstance(permissions, dict) else {}


def settings_allow_entries(config: dict) -> tuple[list, list[str]]:
    """Every `permissions.allow` entry of the user, project and local settings files, and the files read.

    In a linked worktree the project files are the worktree's own, as they are for the host. Measured on
    Claude Code 2.1.358: its worktree gets a copy of the main checkout's settings.local.json, and an
    allow rule in an uncommitted settings.json of the main checkout does not count there.
    """
    entries: list = []
    read: list[str] = []
    for path in settings_paths(config):
        permissions = read_settings_permissions(path)
        if permissions is None:
            continue
        read.append(path.as_posix())
        allow = permissions.get("allow")
        if isinstance(allow, list):
            entries += allow
    return entries, read


def settings_paths(config: dict) -> list[Path]:
    """The user, project and local settings files."""
    folder = Path(config["_project_root"]) / ".claude"
    return [user_settings_path(), folder / "settings.json", folder / "settings.local.json"]


def workflow_block_warnings(config: dict) -> list[str]:
    """The first deny rule that stops the plan-bodies workflow, or else the first ask rule."""
    found = [(path, read_settings_permissions(path) or {}) for path in settings_paths(config)]
    for key, warning in WORKFLOW_BLOCKED_WARNINGS.items():
        for path, permissions in found:
            rules = permissions.get(key)
            entry = next((rule for rule in rules if rule in WORKFLOW_ALLOW_ENTRIES), None) if isinstance(rules, list) else None
            if entry is not None:
                return [warning.format(path=path.as_posix(), entry=entry)]
    return []


def workflow_rule_warnings(config: dict, allowed: list) -> list[str]:
    """What the settings files say against the plan-bodies workflow, only in the authoring mode that
    launches it. No allow rule helps beside a deny or an ask rule, so only the blocking rule is named."""
    if get_token_saver_extension_config(config)["plan_authoring"] != "workflow":
        return []
    blocked = workflow_block_warnings(config)
    if blocked:
        return blocked
    return [] if any(entry in WORKFLOW_ALLOW_ENTRIES for entry in allowed) else [WORKFLOW_RULE_WARNING]


def user_settings_deny_prompts() -> bool:
    """True when the user settings file sets the deny-prompts key to true."""
    permissions = read_settings_permissions(user_settings_path())
    return permissions is not None and permissions.get(DENY_PROMPTS_KEY) is True


def in_protected_folder(root: Path) -> bool:
    """True when the project root's resolved path holds a `.claude` segment, in any case.

    A `.claude` segment followed by `worktrees` is the host's own worktree layout, where edits
    succeeded in a live run, so it does not count.
    """
    parts = [part.lower() for part in root.resolve().parts]
    return any(part == PROTECTED_FOLDER_SEGMENT and (i + 1 == len(parts) or parts[i + 1] != WORKTREES_SEGMENT)
               for i, part in enumerate(parts))


def same_id(left: str, right: str) -> bool:
    try:
        return normalize_id(str(left)) == normalize_id(str(right))
    except (TypeError, ValueError):
        return str(left) == str(right)


def cites_item(token: str, item_id: str) -> bool:
    """True when an evidence token names the item: its exact id, or a backlog-id-shaped token.

    A session id or a date ends in digits too, so neither shape counts.
    """
    return token == item_id or (_BACKLOG_ID_TOKEN_RE.match(token) is not None and same_id(token, item_id))


def git_in_project(config: dict, *args: str) -> subprocess.CompletedProcess:
    root = Path(config["_project_root"])
    try:
        return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, encoding="utf-8",
                              errors="replace", check=False)
    except OSError as exc:
        raise LoopExit(EXIT_USAGE, f"git {args[0]} could not start: {exc}")


def uncommitted_paths(config: dict) -> list[str]:
    """Every path `git status` reports in the project; raises on a git failure."""
    done = git_in_project(config, "status", "--porcelain", "--untracked-files=all")
    if done.returncode != 0:
        raise LoopExit(EXIT_USAGE, f"git status failed in {Path(config['_project_root']).as_posix()}: "
                                   f"{done.stderr.strip()}")
    paths = []
    for line in done.stdout.splitlines():
        if line.strip():
            entry = line[3:]
            paths.append(entry.split(" -> ", 1)[-1].strip('"'))
    return paths


def path_digest(config: dict, rel: str) -> str:
    """The sha256 of a project file's bytes, or `absent` for a deleted path."""
    try:
        return hashlib.sha256((Path(config["_project_root"]) / rel).read_bytes()).hexdigest()
    except OSError:
        return "absent"


def cap_free_digest(data: bytes) -> str:
    """The digest of a config.yaml without its two session-cap lines and without its line endings."""
    kept = [line for line in data.splitlines() if not SESSION_CAP_LINE_RE.match(line)]
    return hashlib.sha256(b"\n".join(kept)).hexdigest()


def config_digest(config: dict) -> str | None:
    try:
        return cap_free_digest(Path(config["_config_path"]).read_bytes())
    except OSError:
        return None


def only_the_cap_changed(config: dict, state: dict, dirty_then: bool) -> bool:
    """True when config.yaml differs in its session-cap lines only, from its commit or, when it was
    dirty at the baseline already (`dirty_then`), from its text at that time.

    A person may change the session cap while a run goes on, and the run must not commit that. Any
    other change of the file counts, because a backlog item may have made it.
    """
    now = config_digest(config)
    if now is None:
        return False
    if dirty_then and now == state.get("config_baseline"):
        return True
    committed = git_in_project(config, "show", f"HEAD:./{rel_text(config, Path(config['_config_path']))}")
    return committed.returncode == 0 and now == cap_free_digest(committed.stdout.encode("utf-8"))


def run_file_prefixes(config: dict) -> tuple[str, ...]:
    """The project-relative folders of the run state files and the loop run files."""
    return (rel_text(config, runs_dir_of(config)) + "/",
            rel_text(config, Path(config["_backlog_dir"]) / LOOP_RUNS_DIRNAME) + "/")


def dirty_baseline(config: dict) -> dict[str, str] | None:
    """Each dirty path with the digest of its bytes, or None when git cannot run."""
    try:
        dirty = uncommitted_paths(config)
    except LoopExit:
        return None
    prefixes = run_file_prefixes(config)
    return {rel: path_digest(config, rel) for rel in dirty if not rel.startswith(prefixes)}


def new_dirty_paths(config: dict, state: dict) -> list[str]:
    """Dirty paths that are new since the baseline, or whose bytes changed since it.

    The run state files and the loop run files never count. Raises on a git failure.
    """
    baseline = state.get("git_baseline") or {}
    prefixes = run_file_prefixes(config)
    return [rel for rel in uncommitted_paths(config)
            if not rel.startswith(prefixes) and baseline.get(rel) != path_digest(config, rel)]


def cap_edit_path(config: dict, state: dict, path: Path, dirty: list[str]) -> str | None:
    """The path of config.yaml in `dirty` when only the session cap changed there, else None.

    Only the config that the run reads its cap from counts, because a person changes the cap there.
    The same change in the config of another checkout is a backlog item's.
    """
    try:
        if not dirty or run_config(config, path)["_config_path"] != config["_config_path"]:
            return None
    except LoopExit:  # no cap can be read, so nothing shows that the change is a person's
        return None
    # git names each path from the repository root, and a project can be a folder below it.
    prefix = git_in_project(config, "rev-parse", "--show-prefix").stdout.strip()
    own = prefix + rel_text(config, Path(config["_config_path"]))
    dirty_then = own in (state.get("git_baseline") or {})
    return own if own in dirty and only_the_cap_changed(config, state, dirty_then) else None


def open_session_lines(config: dict, master: Path) -> list[str]:
    """`first_open_session`, with a stop for a plan that has two folders or two files for one number."""
    try:
        return first_open_session(master, Path(config["_project_root"]))
    except DoubleFolder as exc:
        raise AutoRunStop(STOP_PLAN_AWAITING_USER, str(exc)) from exc


def require_master(config: dict, state: dict) -> Path:
    """The run's Master Plan; a missing file is a stop, never a finished plan."""
    master = project_path(config, state["plan"])
    if not master.is_file():
        raise AutoRunStop(STOP_MASTER_PLAN_MISSING, f"Master Plan not found: {state['plan']}")
    return master


def first_line(lines: list[str]) -> str:
    return lines[0] if lines else "NEXT: none"


def orchestration_from_next(config: dict, line: str) -> Path | None:
    prefix = "NEXT: /planwise:planwise run @"
    if not line.startswith(prefix):
        return None
    return project_path(config, line[len(prefix):].strip())


# ---------------------------------------------------------------------------
# Subcommands
# ---------------------------------------------------------------------------


def open_runs_for(config: dict, plan: str) -> list[tuple[Path, dict]]:
    found = []
    for path in state_files(runs_dir_of(config)):
        try:
            state = load_state(path)
        except LoopExit:
            continue
        if state["plan"] == plan and (state["phase"] in ("run", "backlog") or resumable(state)):
            found.append((path, state))
    return found


def resumable(state: dict) -> bool:
    """A stopped run whose stop is not the plan-complete end: `--enter` can resume it."""
    return state["phase"] == "stopped" and (state.get("stop") or {}).get("reason") != STOP_PLAN_COMPLETE


def built_plan_size(config: dict, master: Path) -> dict | None:
    """The plan size record of the plan's build manifest, or None when no manifest or no record exists.

    A meta plan's Master Plan sits in `{PlanName}/Meta-{Abbrev}/` and its name carries `-META`,
    and its manifest sits in the bodies folder of `{PlanName}`.
    """
    from plan_build import read_plan_size

    abbrev = master.name.removesuffix("-Master-Plan.md")
    meta = master.parent.name == f"Meta-{abbrev.removesuffix('-META')}"
    plan_folder = master.parent.parent if meta else master.parent
    return read_plan_size(Path(config["_plans_dir"]) / PLAN_BUILD_DIRNAME / plan_folder.name
                          / f"{abbrev}-build-manifest.json")


def cmd_init(args, config: dict) -> int:
    if not args.plan:
        raise LoopExit(EXIT_USAGE, "--init needs --plan <Master Plan file>")
    master = project_path(config, args.plan)
    if not master.is_file():
        raise LoopExit(EXIT_USAGE, f"Master Plan not found: {master.as_posix()}")
    plan = rel_text(config, master)
    for path, state in open_runs_for(config, plan):
        message = (f"{REFUSE_OPEN_RUN}: run {state['run_id']} is open or resumable for {plan} "
                   f"(phase {state['phase']}); resume it with {resume_command(state)}")
        raise LoopExit(EXIT_USAGE, message, refusal=REFUSE_OPEN_RUN, run=state["run_id"],
                       state=state_text(path), resume=resume_command(state))
    try:
        resolved = open_session_lines(config, master)
    except AutoRunStop as stop:
        raise LoopExit(EXIT_USAGE, f"{stop.literal}: {stop.detail}", refusal=stop.literal) from stop
    head = first_line(resolved)
    if head == "NEXT: none":
        raise LoopExit(EXIT_USAGE, f"{STOP_PLAN_COMPLETE}: {plan} has no open session", refusal=STOP_PLAN_COMPLETE)
    if head.startswith("NEXT_UNSCAFFOLDED:"):
        raise LoopExit(EXIT_USAGE, f"{STOP_NEXT_UNSCAFFOLDED}: {head}", refusal=STOP_NEXT_UNSCAFFOLDED)
    require_session_flag(args)
    if args.max_items < 0:
        raise LoopExit(EXIT_USAGE, "--max-items must be at least 0")

    warnings: list[str] = []
    notes: list[str] = []
    if not user_settings_deny_prompts():
        launch = get_launch_config(config)
        fields = {"path": user_settings_path().as_posix(), "model": launch["launch_model"],
                  "effort": launch["launch_effort"], "plan": plan}
        if args.prompts_denied:
            notes.append(PROMPTS_DENIED_NOTE.format(**fields))
        else:
            warnings.append(PROMPTING_MODE_WARNING.format(**fields))
    allowed, settings_read = settings_allow_entries(config)
    if not any(entry in BUILD_PLAN_ALLOW_ENTRIES for entry in allowed):
        warnings.append(ALLOW_RULE_WARNING)
    warnings += workflow_rule_warnings(config, allowed)
    if in_protected_folder(Path(config["_project_root"])):
        warnings.append(PROTECTED_FOLDER_WARNING)

    size = built_plan_size(config, master)
    runs_dir = runs_dir_of(config)
    # Before the run file exists: a cap that cannot be read must leave no run behind.
    caps = {"max_sessions": args.max_sessions, "max_items": args.max_items,
            "source": CONFIG_SOURCE if args.max_sessions is None else SESSION_FLAG}
    cap, cap_source = session_cap(config, {"caps": caps}, runs_dir / "new.json")
    # An older version reads this number and knows no source, so it is a number in every run.
    caps["max_sessions"] = cap or UNFLAGGED_MAX_SESSIONS
    runs_dir.mkdir(parents=True, exist_ok=True)
    run_id, path = allocate_run_path(runs_dir)
    state = {
        "schema_version": SCHEMA_VERSION,
        "run_id": run_id,
        "plan": plan,
        "plan_size": size,  # optional: a run file from before the key has none
        "created": now_iso(),
        "ended": None,
        "phase": "run",
        "seq": 0,
        "caps": caps,
        "counters": {"sessions_closed": 0, "items_filed": 0, "items_closed": 0},
        "current": {"session": None, "orchestration": None, "owner_token": None, "next": head},
        "sessions": {},
        "items": {},
        "loop_candidates": [],
        "stop": None,
        "git_baseline": dirty_baseline(config) or {},
        "config_baseline": config_digest(config),
        "history": [],
    }
    add_history(state, "init", head)
    try:
        save_state(path, state)
    except BaseException:
        # allocate_run_path claimed an empty file. Remove it, so --status never lists it as unreadable.
        with contextlib.suppress(OSError):
            remove_retrying(path)
        raise
    land_setting = get_auto_run_land(config)
    questions_setting = get_auto_run_questions(config)
    lines = [f"Auto run {run_id} for {plan}", *resolved, *warnings, *notes,
             f"Session cap: {'off' if cap is None else cap} ({cap_source})",
             f"Land at done: context.auto_run_land is {land_setting}",
             f"Unattended questions: {questions_setting}",
             "Plan size: " + ("not recorded" if size is None else
                              f"{size['sessions']} sessions, {size['tasks']} tasks, route {size['route']}"),
             marker(state, path)]
    emit(lines, {**base_payload(state, path), "next": head, "warnings": warnings, "settings_read": settings_read,
                 "notes": notes, "prompts_denied": bool(args.prompts_denied), "auto_run_land": land_setting,
                 "questions": questions_setting, "plan_size": size, "session_cap": cap,
                 "session_cap_source": cap_source})
    return EXIT_OK


def reconcile_loop(config: dict, state: dict) -> list[str]:
    """Copy each item's loop outcome from the finished loop run file into the state."""
    loop_id = state["current"].get("loop_run")
    if not loop_id:
        return []
    # As resolve_state_path does: a loop that started in the main checkout keeps its file there.
    loop_path = state_file(Path(config["_backlog_dir"]) / LOOP_RUNS_DIRNAME, f"{loop_id}.json")
    loop = load_run(loop_path)
    if loop.get("ended") is None:
        raise LoopExit(EXIT_USAGE, f"loop run {loop_id} has not ended: finish the backlog loop first",
                       loop_state=state_text(loop_path))
    notes = []
    for item_id, record in state["items"].items():
        if record.get("loop_run") != loop_id or record.get("closed"):
            continue
        outcome = next((rec.get("outcome") for key, rec in loop["items"].items()
                        if isinstance(rec, dict) and same_id(key, item_id)), None)
        record["loop_outcome"] = outcome
        if outcome in LOOP_CLOSED_OUTCOMES:
            record["closed"] = True
            state["counters"]["items_closed"] += 1
        notes.append(f"item {item_id}: loop outcome {outcome}")
    state["current"]["loop_run"] = None
    return notes


def cmd_enter(args, config: dict) -> int:
    require_session_flag(args)
    path = resolve_state_path(config, args.run)
    state = load_state(path)
    if state["phase"] == "done":
        # A finished run is the normal end, not a stop: exit 0 on the done marker, write nothing.
        emit([f"Run {state['run_id']} has ended: {state['plan']} is complete", marker(state, path)],
             {**base_payload(state, path), "stop": (state.get("stop") or {}).get("reason")})
        return EXIT_OK
    notes: list[str] = []
    # A run stopped during its backlog phase still holds the loop: reconcile it first.
    if state["phase"] == "backlog" or state["current"].get("loop_run"):
        dirty = new_dirty_paths(config, state)
        cap_edit = cap_edit_path(config, state, path, dirty)
        if cap_edit:
            dirty.remove(cap_edit)
        if dirty:
            lines = [f"{REFUSE_UNCOMMITTED}: commit the backlog phase's changes, then run --enter again", *dirty]
            emit(lines, {**base_payload(state, path), "error": REFUSE_UNCOMMITTED, "paths": dirty})
            return EXIT_UNCOMMITTED
        notes = reconcile_loop(config, state)
        if cap_edit:
            notes.append(f"{cap_edit}: only the session cap changed, so the run leaves the change uncommitted")
    if state["phase"] == "stopped":
        notes.append(f"resuming after stop {(state.get('stop') or {}).get('reason')}")
        state["stop"] = None
        state["ended"] = None
    state["phase"] = "run"
    if args.max_sessions is not None:
        state["caps"].update(max_sessions=args.max_sessions, source=SESSION_FLAG)
        notes.append(f"Session cap: {args.max_sessions} (--max-sessions)")
    # An open attempt of the current session resumes before the resolver runs: the closeout
    # may already have marked the plan row COMPLETE, and the attempt's items are not yet filed.
    open_session = state["current"].get("session")
    resuming = bool(open_session) and attempt_is_open(state, open_session)

    try:
        blocking = [item for item, rec in state["items"].items() if rec.get("blocks_session") and not rec.get("closed")]
        if blocking:
            raise AutoRunStop(STOP_BLOCKING_ITEM_OPEN,
                              f"blocking item(s) {', '.join(blocking)} left open by the backlog loop", items=blocking)
        if state["counters"]["items_filed"] >= state["caps"]["max_items"] and state["caps"]["max_items"] > 0:
            raise AutoRunStop(STOP_ITEM_CAP, f"{state['counters']['items_filed']} items filed, cap "
                                             f"{state['caps']['max_items']}")
        if resuming:
            open_session_lines(config, project_path(config, state["plan"]))
            return resume_attempt(state, path, open_session, notes)
        master = require_master(config, state)
        resolved = open_session_lines(config, master)
        head = first_line(resolved)
        if head == "NEXT: none" or is_complete(master_status(master)):
            # A finished plan is the run's normal end, as in --boundary: phase done, exit 0.
            lines = [*notes, end_plan_complete(state, "enter")]
            add_history(state, "enter", f"plan complete: {state['plan']}")
            land, land_lines = land_at_done(config, state)
            save_state(path, state)
            emit([*lines, *stop_summary(state, path, resume=False), *land_lines, marker(state, path)],
                 {**base_payload(state, path), "stop": state["stop"]["reason"],
                  "open_items": state["stop"]["open_items"], "land": land, "next": head})
            return EXIT_OK
        if awaits_user(master_status(master)):
            raise AutoRunStop(STOP_PLAN_AWAITING_USER, f"Master Plan status: {master_status(master)}")
        orchestration = orchestration_from_next(config, head)
        if orchestration is None:
            raise AutoRunStop(STOP_NEXT_UNSCAFFOLDED, head)
        session = session_id_of(orchestration) or orchestration.stem
        resume = session in state["sessions"]
        # A session that the run already entered is no new one, so no cap applies and none is read.
        cap, cap_source = (None, "") if resume else session_cap(config, state, path)
        if not resume and "source" not in state["caps"] and state["caps"].get("max_sessions") != cap:
            notes.append(f"Session cap: {'off' if cap is None else cap} ({cap_source}). This run file of an older "
                         f"version holds {state['caps'].get('max_sessions')}, its default. "
                         f"{SESSION_FLAG} <n> on the resume command sets another cap")
        if cap is not None and len(state["sessions"]) >= cap:
            raise AutoRunStop(STOP_SESSION_CAP, session_cap_detail(
                config, path, len(state["sessions"]), cap, cap_source))
    except AutoRunStop as stop:
        return refuse(state, path, "enter", stop)

    record = state["sessions"].setdefault(session, {
        "attempts": 0, "incomplete": 0, "outcome": None, "candidates": 0, "admitted": 0,
        "filed": [], "retired": [], "loop_run": None,
    })
    # A new attempt: a fresh number, a fresh backlog snapshot, and no pending admissions.
    record["attempts"] += 1
    record["outcome"] = None
    snapshot = sorted(backlog_items(config))
    state["current"] = {
        "session": session,
        "orchestration": rel_text(config, orchestration),
        "owner_token": f"{OWNER_TOKEN_PREFIX}{state['run_id']}",
        "backlog_snapshot": snapshot,
        "loop_run": None,
        "next": None,
    }
    add_history(state, "enter", f"{session} attempt {record['attempts']}")
    return finish_enter(state, path, session, notes, resume)


def resume_attempt(state: dict, path: Path, session: str, notes: list[str]) -> int:
    """Resume the open attempt of `session` after a stop or a CHECKPOINT.

    The attempt keeps its number, its backlog snapshot and its pending admissions: the history
    row says "resume", so admitted_this_attempt still counts back to the attempt's opening row.
    After a CHECKPOINT the attempt that --boundary took back is added back.
    """
    record = state["sessions"][session]
    if checkpointed_since_entry(state, session):
        record["attempts"] += 1
    record["outcome"] = None
    state["current"]["owner_token"] = f"{OWNER_TOKEN_PREFIX}{state['run_id']}"
    state["current"]["loop_run"] = None
    state["current"]["next"] = None
    add_history(state, "enter", f"{session} resume attempt {record['attempts']}")
    return finish_enter(state, path, session, notes, True)


def finish_enter(state: dict, path: Path, session: str, notes: list[str], resume: bool) -> int:
    """Save the entered attempt and print its lines, the Filing status and the JSON line."""
    save_state(path, state)
    record = state["sessions"][session]
    current = state["current"]
    filing = "done" if filing_ran(state, session) else "pending"
    lines = [*notes, f"Orchestration: {current['orchestration']}", f"Owner token: {current['owner_token']}",
             f"Resume: {'yes' if resume else 'no'}", f"Attempt: {record['attempts']}", f"Filing: {filing}"]
    emit(lines, {**base_payload(state, path), "session": session, "orchestration": current["orchestration"],
                 "owner_token": current["owner_token"], "resume": resume, "attempt": record["attempts"],
                 "backlog_snapshot": len(current.get("backlog_snapshot") or []), "filing": filing})
    return EXIT_OK


def _opens(row: dict, session: str) -> bool:
    """An --enter row of the session: a new attempt or a resume."""
    detail = str(row.get("detail", ""))
    return row.get("event") == "enter" and detail.startswith((f"{session} attempt ", f"{session} resume attempt "))


def _closes(row: dict, session: str) -> bool:
    """A --boundary row that closes the session's attempt: COMPLETE or INCOMPLETE only."""
    detail = str(row.get("detail", ""))
    return row.get("event") == "boundary" and detail.startswith((f"{session} COMPLETE ", f"{session} INCOMPLETE "))


def attempt_opening_row(state: dict, session: str) -> int | None:
    """The history index of the row that opened the session's open attempt, or None.

    An attempt is open when the history holds an --enter row of the session after the last
    closing --boundary row of the session. A CHECKPOINT row and a stop row never close it.
    The history is the record: the session's `outcome` field is not read, because an older
    state file may hold a closed attempt's outcome while the next attempt runs.
    """
    opening = None
    for index, row in enumerate(state["history"]):
        if _closes(row, session):
            opening = None
        elif opening is None and _opens(row, session):
            opening = index
    return opening


def attempt_is_open(state: dict, session: str) -> bool:
    """True when the session has an open attempt, so --enter resumes it."""
    return attempt_opening_row(state, session) is not None


def checkpointed_since_entry(state: dict, session: str) -> bool:
    """True when a CHECKPOINT row of the session follows its last --enter row."""
    for row in reversed(state["history"]):
        if _opens(row, session):
            return False
        if row.get("event") == "boundary" and str(row.get("detail", "")) == f"{session} CHECKPOINT":
            return True
    return False


def close_counted(state: dict, session: str, outcome: str) -> bool:
    """True when an earlier --boundary of the open attempt already counted its close.

    A --boundary that stops behind the counters has already added the close to
    `sessions_closed` or `incomplete`. Its stop row stays in the history after a resuming
    --enter clears the stop record, so the retry counts the close once.

    An INCOMPLETE behind a counted INCOMPLETE is a second one: only --enter goes on from
    those stops, so the session ran again. A failed loop start allows the retry itself.
    """
    opening = attempt_opening_row(state, session)
    if opening is None:
        return False
    last = next((str(row["detail"]) for row in reversed(state["history"][opening + 1:]) if _stop_counted(row)), None)
    return last is not None and not (outcome == "INCOMPLETE" and last.endswith("(counted INCOMPLETE)")
                                     and not last.startswith(f"{STOP_LOOP_START_FAILED}: "))


_COUNTED_AS_RE = re.compile(r" \(counted (COMPLETE|INCOMPLETE)\)\Z")


def _stop_counted(row: dict) -> bool:
    """A --boundary stop row behind the counters. An older one with no counted outcome is known by its failed loop start only."""
    detail = str(row.get("detail", ""))
    return row.get("event") == "stop:boundary" and (
        detail.startswith(f"{STOP_LOOP_START_FAILED}: ") or _COUNTED_AS_RE.search(detail) is not None)


def counted_as(state: dict, session: str) -> str | None:
    """The outcome that the last counted stop of the open attempt names, or None.

    The stop row's detail ends "(counted COMPLETE)" or "(counted INCOMPLETE)". A row written
    before the outcome was recorded has no such ending, and reads None: the retry then counts
    the close once and moves nothing.
    """
    opening = attempt_opening_row(state, session)
    if opening is None:
        return None
    for row in reversed(state["history"][opening + 1:]):
        if _stop_counted(row):
            found = _COUNTED_AS_RE.search(str(row.get("detail", "")))
            return found.group(1) if found else None
    return None


def filing_ran(state: dict, session: str) -> bool:
    """True when an --admit row of the session follows the open attempt's opening row."""
    opening = attempt_opening_row(state, session)
    if opening is None:
        return False
    return any(row.get("event") == "admit" and str(row.get("detail", "")).startswith(f"{session} count ")
               for row in state["history"][opening + 1:])


def admitted_this_attempt(state: dict, session: str) -> int:
    """The --admit counts recorded in history since this session's last --enter."""
    total = 0
    for row in reversed(state["history"]):
        detail = str(row.get("detail", ""))
        if row.get("event") == "enter" and detail.startswith(f"{session} attempt "):
            break
        if row.get("event") == "admit" and detail.startswith(f"{session} count "):
            count = detail.rsplit(" ", 1)[-1]
            total += int(count) if count.isdigit() else 0
    return total


def cmd_admit(args, config: dict) -> int:
    path = resolve_state_path(config, args.run)
    state = load_state(path)
    if args.count is None or args.count < 0:
        raise LoopExit(EXIT_USAGE, "--admit needs --count N (N at least 0)")
    session = state["current"].get("session")
    if state["phase"] != "run" or not session:
        raise LoopExit(EXIT_USAGE, "--admit needs an entered session in phase run: run --enter first")
    record = state["sessions"][session]
    try:
        # Items admitted earlier in this attempt count against both caps until --boundary
        # files them. An earlier attempt's admissions were settled at its boundary: filed ids
        # are in items, and retired labels never become items.
        pending = admitted_this_attempt(state, session)
        earlier = sum(1 for item in state["items"].values() if item.get("session") == session)
        if earlier + pending + args.count > MAX_ITEMS_PER_SESSION:
            raise AutoRunStop(STOP_SESSION_ITEM_CAP, f"{earlier + pending + args.count} items for {session}, "
                                                     f"limit {MAX_ITEMS_PER_SESSION} per session")
        total = state["counters"]["items_filed"] + pending + args.count
        if state["caps"]["max_items"] > 0 and total > state["caps"]["max_items"]:
            raise AutoRunStop(STOP_ITEM_CAP, f"{total} items for the run, cap {state['caps']['max_items']}")
    except AutoRunStop as stop:
        return refuse(state, path, "admit", stop)
    record["admitted"] += args.count
    add_history(state, "admit", f"{session} count {args.count}")
    save_state(path, state)
    emit([f"Admitted {args.count} item(s) for {session}"],
         {**base_payload(state, path), "session": session, "admitted": record["admitted"]})
    return EXIT_OK


def items_with_unanswered_questions(items: dict[str, Path], filed: list[str]) -> list[str]:
    """The filed ids whose `## Open Questions` section holds a question nobody answered.

    The reading is the backlog loop's own (`compute_item_shape`), so an item this lists is an
    item the loop would leave out as `open questions unanswered`.
    """
    return [item_id for item_id in filed
            if compute_item_shape(read_item_frontmatter(items[item_id]))["open_questions"] == "unanswered"]


def assume_recommended_options(path: Path) -> tuple[list[tuple[str, str]], list[str]]:
    """Answer each unanswered question of one item with its recommended option.

    Returns the (`Q<n>`, letter) pairs it answered and one reason for each block it left open.
    A block with no recommended letter, a letter that names no listed option, and a block that
    `answer_question` refuses stay open. So does an item whose questions are not in `### Q`
    blocks, and an item file that cannot be read or written. The answer text starts `Assumed:`,
    so a reader sees that no person chose it.
    """
    answered: list[tuple[str, str]] = []
    left_open: list[str] = []
    try:
        text = path.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")
    except OSError as error:
        return answered, [f"the item file could not be read: {error}"]
    blocks = unanswered_questions(text)
    if not blocks:
        return answered, ["its open questions are not in `### Q` blocks"]
    for block in blocks:
        label = f"Q{block['q']}"
        letter = block["recommended"]
        option = next((choice["text"] for choice in block["choices"] if choice["letter"] == letter), None)
        if letter is None or option is None:
            left_open.append(f"{label} names no recommended option")
            continue
        answer = (f"Assumed: ({letter}) {option.rstrip('.')}. No person answered. The auto run took the "
                  f"recommended option, because context.auto_run_questions is assume.")
        try:
            answer_question(path, block["q"], answer)
        except (QuestionError, OSError) as error:
            left_open.append(f"{label}: {error}")
            continue
        answered.append((label, letter))
    return answered, left_open


def start_loop(config: dict, args, state: dict, filed: list[str]) -> tuple[str | None, dict]:
    """Run `backlog_loop.py --init` over the filed ids; return (loop run id or None, its JSON)."""
    loop_script = Path(__file__).resolve().parent / "backlog_loop.py"
    command = [sys.executable, "-B", str(loop_script), "--init", "--mode", "specific", "--items", ",".join(filed),
               "--plan-exit", "--auto-run", state["run_id"]]
    if args.config is not None:
        command += ["--config", str(args.config)]
    done = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
    lines = [line for line in done.stdout.splitlines() if line.strip()]
    try:
        payload = json.loads(lines[-1]) if lines else {}
    except ValueError:
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    if done.returncode == 0 and payload.get("run"):
        return str(payload["run"]), payload
    if payload.get("error") == LOOP_NO_ELIGIBLE:
        return None, payload
    detail = payload.get("error") or done.stderr.strip() or f"exit {done.returncode}"
    raise AutoRunStop(STOP_LOOP_START_FAILED, f"backlog_loop.py --init failed: {detail}")


def cmd_boundary(args, config: dict) -> int:
    path = resolve_state_path(config, args.run)
    state = load_state(path)
    if args.outcome is None:
        raise LoopExit(EXIT_USAGE, "--boundary needs --outcome=COMPLETE, --outcome=INCOMPLETE or --outcome=CHECKPOINT")
    session = state["current"].get("session")
    retry = state["phase"] == "stopped" and (state.get("stop") or {}).get("reason") in BOUNDARY_RETRY_STOPS
    if not session or (state["phase"] != "run" and not retry):
        raise LoopExit(EXIT_USAGE, "--boundary needs an entered session in phase run: run --enter first")
    # A stop can come after the session was counted. Read it from the attempt's history, not
    # from the stop record, which a resuming --enter clears.
    counted = close_counted(state, session, args.outcome)
    earlier = counted_as(state, session) if counted else None
    if retry:
        state["phase"], state["stop"], state["ended"] = "run", None, None
    record = state["sessions"][session]
    lines = [f"Closing session {session}: {state['current'].get('orchestration')}"]
    assumed: dict[str, list[str]] = {}
    not_assumed: dict[str, str] = {}
    is_counted = False

    if args.outcome == "CHECKPOINT":
        record["attempts"] = max(0, record["attempts"] - 1)
        record["outcome"] = "CHECKPOINT"
        add_history(state, "boundary", f"{session} CHECKPOINT")
        save_state(path, state)
        emit([*lines, "Checkpoint: the same session resumes", marker(state, path)],
             {**base_payload(state, path), "session": session, "outcome": "CHECKPOINT", "filed": []})
        return EXIT_OK

    try:
        items = backlog_items(config)
        snapshot = set(state["current"].get("backlog_snapshot") or [])
        filed = sorted(item for item in items if item not in snapshot)
        facts = read_factsheet(args.factsheet)
        retired = [block["LABEL"] for block in facts
                   if block.get("DISPOSITION", "").split()[:1] in (["RESOLVED"], ["DUPLICATE"])]
        candidates = count_candidates(args.candidates_file)
        if candidates != len(filed) + len(retired):
            raise AutoRunStop(STOP_COUNT_MISMATCH,
                              f"{candidates} candidates, {len(filed)} filed + {len(retired)} retired",
                              candidates=candidates, filed=filed, retired=retired)
        unnamed = [item for item in filed
                   if session not in items[item].read_text(encoding="utf-8", errors="replace")]
        if unnamed:
            raise AutoRunStop(STOP_SOURCE_MISSING, f"filed item(s) {', '.join(unnamed)} do not name session {session}",
                              items=unnamed)
        repeats = []
        for block in facts:
            if block.get("DISPOSITION", "").split()[:1] != ["DUPLICATE"]:
                continue
            if block["LABEL"].startswith(RELEASE_REVIEW_LABEL):
                continue
            for token in _ID_TOKEN_RE.findall(block.get("EVIDENCE", "")):
                for item_id, item in state["items"].items():
                    if not item.get("closed") and cites_item(token, item_id):
                        item["repeats"] = item.get("repeats", 0) + 1
                        repeats.append(item_id)
        if repeats:
            raise AutoRunStop(STOP_ITEM_FAILED_TWICE,
                              f"a candidate duplicates open item(s) {', '.join(sorted(set(repeats)))} this run filed",
                              items=sorted(set(repeats)))
        blocking = {part.strip() for part in (args.blocking or "").split(",") if part.strip()}
        unknown = sorted(b for b in blocking if not any(same_id(b, f) for f in filed))
        if unknown:
            raise LoopExit(EXIT_USAGE, f"--blocking names id(s) this session did not file: {', '.join(unknown)}")
        refused = {part.strip() for part in (args.refused or "").split(",") if part.strip()}
        unfiled = sorted(r for r in refused if not any(same_id(r, f) for f in filed))
        if unfiled:
            raise LoopExit(EXIT_USAGE, f"--refused names id(s) this session did not file: {', '.join(unfiled)}")
        questions_setting = get_auto_run_questions(config)
        unanswered = [] if questions_setting == "leave-open" else items_with_unanswered_questions(items, filed)
        if questions_setting == "stop" and unanswered:
            # Before the counters, so a retried boundary counts the session once.
            raise AutoRunStop(STOP_UNANSWERED_QUESTION,
                              f"filed item(s) {', '.join(unanswered)} hold unanswered questions; "
                              f"answer them, then resume", items=unanswered)
        # A retry that names the outcome the earlier boundary counted adds 0. A retry that
        # names the other outcome takes the earlier count back and counts its own.
        moved = earlier is not None and earlier != args.outcome
        if moved and earlier == "COMPLETE":
            state["counters"]["sessions_closed"] = max(0, state["counters"]["sessions_closed"] - 1)
        if moved and earlier == "INCOMPLETE":
            record["incomplete"] = max(0, record["incomplete"] - 1)
        adds = 0 if counted and not moved else 1
        is_counted = True  # from here to the end no stop leaves the close uncounted
        # The second INCOMPLETE stops before the session's items are recorded, so no
        # item the loop never ran can block every resume.
        if args.outcome != "COMPLETE":
            record["incomplete"] += adds
            if record["incomplete"] >= 2:
                raise AutoRunStop(STOP_INCOMPLETE_TWICE, f"{session} closed INCOMPLETE twice")

        record["outcome"] = args.outcome
        if args.verdict is not None:
            record["verdict"] = args.verdict
            state["last_verdict"] = args.verdict
        record["candidates"] = candidates
        record["filed"] = filed
        record["retired"] = retired
        new_ids = [item_id for item_id in filed if item_id not in state["items"]]
        for item_id in new_ids:
            state["items"][item_id] = {
                "session": session, "blocks_session": any(same_id(b, item_id) for b in blocking),
                "loop_outcome": None, "loop_run": None, "closed": False, "repeats": 0,
            }
        # A retried --boundary counts the session and its items once.
        state["counters"]["items_filed"] += len(new_ids)
        if args.outcome == "COMPLETE":
            state["counters"]["sessions_closed"] += adds
        if filed:
            lines.append(f"Filed: {', '.join(filed)}")

        if questions_setting == "assume":
            for item_id in unanswered:
                if any(same_id(item_id, r) for r in refused):
                    not_assumed[item_id] = "a refused tool call: its answers are never assumed"
                    lines.append(f"Not assumed: {item_id}: {not_assumed[item_id]}")
                    continue
                answered, left_open = assume_recommended_options(items[item_id])
                if answered:
                    assumed[item_id] = [label for label, _letter in answered]
                    state["items"][item_id]["assumed"] = assumed[item_id]
                    lines.append(f"Assumed: {item_id} " + ", ".join(f"{label} ({letter})" for label, letter in answered))
                if left_open:
                    not_assumed[item_id] = "; ".join(left_open)
                    lines.append(f"Not assumed: {item_id}: {not_assumed[item_id]}")

        loop_id = None
        if filed:
            loop_id, _loop_payload = start_loop(config, args, state, filed)
            if loop_id is None:
                lines.append(f"Loop: {LOOP_NO_ELIGIBLE} The filed items stay open.")
        if loop_id:
            record["loop_run"] = loop_id
            state["current"]["loop_run"] = loop_id
            for item_id in filed:
                state["items"][item_id]["loop_run"] = loop_id
            state["phase"] = "backlog"
            # The backlog phase is judged against the tree as it stood when the loop started.
            baseline = dirty_baseline(config)
            if baseline is not None:
                state["git_baseline"] = baseline
                state["config_baseline"] = config_digest(config)
            lines.append(f"Loop run {loop_id} started over {len(filed)} item(s)")
            next_line = None
        else:
            master = require_master(config, state)
            status = master_status(master)
            next_line = first_line(open_session_lines(config, master))
            if is_complete(status) or next_line == "NEXT: none":
                lines.append(end_plan_complete(state, "boundary"))
            elif awaits_user(status):
                raise AutoRunStop(STOP_PLAN_AWAITING_USER, f"Master Plan status: {status}")
            elif next_line.startswith("NEXT_UNSCAFFOLDED:"):
                raise AutoRunStop(STOP_NEXT_UNSCAFFOLDED, next_line)
            else:
                lines.append(next_line)
        state["current"]["next"] = next_line
    except AutoRunStop as stop:
        if is_counted:  # the stop row records the outcome this boundary counted, for the retry to read
            stop.detail = f"{stop.detail} (counted {args.outcome})"
        return refuse(state, path, "boundary", stop)

    add_history(state, "boundary", f"{session} {args.outcome} filed {len(filed)} retired {len(retired)}")
    land, land_lines = land_at_done(config, state) if state["phase"] == "done" else (None, [])
    save_state(path, state)
    payload = {**base_payload(state, path), "session": session, "outcome": args.outcome, "filed": filed,
               "retired": retired, "candidates": candidates, "loop_run": loop_id, "next": next_line,
               "assumed": assumed, "not_assumed": not_assumed}
    if state["phase"] == "done":
        lines += [*stop_summary(state, path, resume=False), *land_lines]
        payload["open_items"] = state["stop"]["open_items"]
        payload["land"] = land
    emit([*lines, marker(state, path)], payload)
    return EXIT_OK


def cmd_loop_candidate(args, config: dict) -> int:
    path = resolve_state_path(config, args.run)
    state = load_state(path)
    if state["phase"] != "backlog":
        raise LoopExit(EXIT_USAGE, "--loop-candidate applies in phase backlog only")
    if not args.label or args.kind not in ("bug", "error"):
        raise LoopExit(EXIT_USAGE, "--loop-candidate needs --label TEXT and --class bug|error")
    entry = {"at": now_iso(), "label": args.label, "class": args.kind, "claim": args.claim,
             "source": args.source, "loop_run": state["current"].get("loop_run")}
    state["loop_candidates"].append(entry)
    add_history(state, "loop-candidate", args.label)
    save_state(path, state)
    emit([f"Recorded loop candidate {len(state['loop_candidates'])}: {args.label}"],
         {**base_payload(state, path), "loop_candidates": len(state["loop_candidates"])})
    return EXIT_OK


def cmd_stop(args, config: dict) -> int:
    path = resolve_state_path(config, args.run)
    state = load_state(path)
    if args.reason is None:
        raise LoopExit(EXIT_USAGE, f"--stop needs --reason {'|'.join(MANUAL_STOP_REASONS)}")
    if state["phase"] in ("done", "stopped"):
        raise LoopExit(EXIT_USAGE, f"run {state['run_id']} has already ended (phase {state['phase']})")
    lines = write_stop(state, path, "stop", args.reason, args.detail or args.reason)
    emit([*lines, marker(state, path)],
         {**base_payload(state, path), "stop": args.reason, "resume": resume_command(state)})
    return EXIT_OK


def status_lines(config: dict, state: dict, path: Path) -> list[str]:
    counters = state["counters"]
    try:
        cap, _source = session_cap(config, state, path)
        shown = "with no cap" if cap is None else f"of {cap}"
    except LoopExit as exc:
        shown = f"with an unknown cap ({exc.message})"
    lines = [
        f"Auto run {state['run_id']}: phase {state['phase']}, seq {state['seq']}, plan {state['plan']}",
        (
            f"sessions entered {len(state['sessions'])} {shown} "
            f"(closed {counters['sessions_closed']}), "
            f"items filed {counters['items_filed']} of {state['caps']['max_items']}, "
            f"items closed {counters['items_closed']}"
        ),
        f"current session: {state['current'].get('session')}",
        f"state file: {state_text(path)}",
    ]
    if state.get("stop"):
        lines.append(f"stop: {state['stop'].get('reason')}: {state['stop'].get('detail')}")
    return [line for line in lines if not line.startswith(MARKER_PREFIX)]


def cmd_status(args, config: dict) -> int:
    if args.run:
        path = resolve_state_path(config, args.run)
        state = load_state(path)
        emit(status_lines(config, state, path), {**base_payload(state, path), "record": state})
        return EXIT_OK
    overviews, lines = [], []
    for path in state_files(runs_dir_of(config)):
        try:
            state = load_state(path)
        except LoopExit as exc:
            lines.append(f"{path.stem}: unreadable: {exc.message}")
            continue
        lines.append(f"{state['run_id']}: phase {state['phase']}, plan {state['plan']}")
        overviews.append(base_payload(state, path))
    if not overviews and not lines:
        lines.append("No auto runs.")
    emit(lines, {"runs": overviews})
    return EXIT_OK


class GitUnavailable(Exception):
    """A git call that could not start or did not finish in time."""


def run_git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    """One git call in `repo`, with no credential prompt and a timeout.

    Raises GitUnavailable when git cannot start or outlives GIT_TIMEOUT_SECONDS.
    """
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never")
    try:
        return subprocess.run([*GIT_COMMAND, "-C", str(repo), *args], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", check=False, env=env,
                              timeout=GIT_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        raise GitUnavailable(f"git {args[0]} timed out after {GIT_TIMEOUT_SECONDS} s")
    except OSError as exc:
        raise GitUnavailable(f"git could not start: {exc}")


def push_refusal_reason(stderr: str) -> str:
    """The line of a refused push that says why: ` ! `, `rejected`, `error:` or `fatal:`, else the first line."""
    lines = [line.strip() for line in stderr.splitlines() if line.strip()]
    for line in lines:
        if line.startswith("!") or "rejected" in line or "error:" in line or "fatal:" in line:
            return line
    return lines[0] if lines else "push refused"


def origin_url(repo: Path) -> str | None:
    done = run_git(repo, "remote", "get-url", "origin")
    return done.stdout.strip() if done.returncode == 0 and done.stdout.strip() else None


def already_landed(state: dict) -> bool:
    return any(row.get("event") == "land" and str(row.get("detail", "")).startswith(LAND_LANDED + ":")
               for row in state["history"])


def remote_default_branch(repo: Path) -> str | None:
    """The branch `origin` names as its HEAD, from `git ls-remote --symref origin HEAD`."""
    done = run_git(repo, "ls-remote", "--symref", "origin", "HEAD")
    if done.returncode != 0:
        return None
    for line in done.stdout.splitlines():
        if line.startswith("ref: refs/heads/") and line.endswith("\tHEAD"):
            return line[len("ref: refs/heads/"):-len("\tHEAD")]
    return None


def land_outcome(repo: Path, project_root: Path) -> tuple[str, str, list[str]]:
    """Push the current branch onto the remote's default branch, fast-forward only.

    Returns (outcome, detail, lines). Never forces a push and never touches a
    local branch: the push names `HEAD` and the remote ref only. A git call that
    cannot start or times out pushes nothing.
    """
    try:
        return _land(repo, project_root)
    except GitUnavailable as exc:
        return LAND_SKIPPED, str(exc), [f"Land: pushed nothing: {exc}"]


def _land(repo: Path, project_root: Path) -> tuple[str, str, list[str]]:
    if run_git(repo, "rev-parse", "--git-dir").returncode != 0:
        detail = f"{repo.as_posix()} is not in a git repository"
        return LAND_SKIPPED, detail, [f"Land: pushed nothing: {detail}"]
    head = run_git(repo, "symbolic-ref", "--quiet", "--short", "HEAD")
    if head.returncode != 0:
        detail = "HEAD is detached"
        return LAND_SKIPPED, detail, [f"Land: pushed nothing: {detail}"]
    branch = head.stdout.strip()
    origin = origin_url(repo)
    if origin is None:
        detail = f"branch {branch} has no origin remote"
        return LAND_SKIPPED, detail, [f"Land: pushed nothing: {detail}"]
    # Under --bg the branch lives in the worktree and the project root is the main checkout:
    # both must be checkouts of one origin.
    if origin != origin_url(project_root):
        detail = "the working directory is not a checkout of this project"
        return LAND_SKIPPED, detail, [f"Land: pushed nothing: {detail}"]
    default = remote_default_branch(repo)
    if default is None:
        detail = f"origin names no default branch for {branch}"
        return LAND_SKIPPED, detail, [f"Land: pushed nothing: {detail}"]
    if branch == default:
        detail = f"branch {branch} is the default branch"
        return LAND_SKIPPED, detail, [f"Land: pushed nothing: {detail}"]
    push = run_git(repo, "push", "origin", f"HEAD:refs/heads/{default}")
    if push.returncode == 0:
        detail = f"branch {branch} onto {default}"
        return LAND_LANDED, detail, [f"Land: branch {branch} landed on {default} (a fast-forward push)"]
    detail = f"branch {branch} onto {default}: {push_refusal_reason(push.stderr)}"
    return LAND_REFUSED, detail, [
        f"Land: the push of branch {branch} onto {default} was refused, so {default} did not move.",
        f"Next step: in a checkout of {default}, run git merge {branch}, then push.",
    ]


def land_at_done(config: dict, state: dict) -> tuple[str, list[str]]:
    """Land a run that has just moved to phase done, and write its `land` history row.

    Runs in the same call that ends the run, before the save. The first rule that holds
    decides: the key is off (disabled), the run already landed (skipped), the stop reason
    is not plan-complete (skipped, plus the manual command), else land_outcome() decides
    in the working directory's repo. Returns (outcome, lines to print). `--land` stays
    the by-hand route and ignores the key.
    """
    run_id = state["run_id"]
    reason = (state.get("stop") or {}).get("reason")
    if get_auto_run_land(config) == "off":
        outcome, detail = LAND_DISABLED, "context.auto_run_land is off"
        lines = [f"Land: pushed nothing: {detail}"]
    elif already_landed(state):
        outcome, detail = LAND_SKIPPED, "already landed: an earlier land of this run landed its branch"
        lines = [f"Land: pushed nothing: {detail}"]
    elif reason != STOP_PLAN_COMPLETE:
        outcome, detail = LAND_SKIPPED, str(reason)
        lines = [f"Land: pushed nothing: the run ended as {reason}",
                 f"Land by hand once the cause is fixed: auto_run.py --land --run {run_id}"]
    else:
        outcome, detail, lines = land_outcome(Path.cwd(), Path(config["_project_root"]))
    add_history(state, "land", f"{outcome}: {detail}")
    return outcome, lines


def cmd_land(args, config: dict) -> int:
    """Land a finished run's branch on the remote's default branch, in the working directory's repo."""
    path = resolve_state_path(config, args.run)
    state = load_state(path)
    if state["phase"] != "done":
        raise LoopExit(EXIT_USAGE, f"--land needs a run in phase done; run {state['run_id']} is in phase "
                                   f"{state['phase']}")
    if already_landed(state):
        outcome, detail = LAND_SKIPPED, "already landed: an earlier --land of this run landed its branch"
        lines = [f"Land: pushed nothing: {detail}"]
    else:
        outcome, detail, lines = land_outcome(Path.cwd(), Path(config["_project_root"]))
    add_history(state, "land", f"{outcome}: {detail}")
    save_state(path, state)
    emit([*lines, marker(state, path)], {**base_payload(state, path), "land": outcome, "detail": detail})
    return EXIT_OK


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


class AutoRunParser(argparse.ArgumentParser):
    """argparse exits 2 on a usage error; here 2 means a bad state file, so use 1."""

    def error(self, message):
        raise LoopExit(EXIT_USAGE, f"usage error: {message}")


def build_parser() -> argparse.ArgumentParser:
    parser = AutoRunParser(description="Run-state writer for /planwise run --auto-run.", allow_abbrev=False)
    parser.add_argument("--config", type=Path, default=None, help="Path to config.yaml.")
    parser.add_argument("--init", action="store_true", help="Create the run and resolve the first session.")
    parser.add_argument("--enter", action="store_true", help="Enter the next session and issue the owner token.")
    parser.add_argument("--admit", action="store_true", help="Check the item caps before the author dispatch.")
    parser.add_argument("--boundary", action="store_true", help="Close a session and start the next step.")
    parser.add_argument("--loop-candidate", action="store_true", dest="loop_candidate",
                        help="Record a candidate found during the backlog phase.")
    parser.add_argument("--stop", action="store_true", help="Record a stop reason and end the run.")
    parser.add_argument("--status", action="store_true", help="Print one run, or list every run.")
    parser.add_argument("--land", action="store_true",
                        help="At phase done: push the current branch onto origin's default branch, "
                             "fast-forward only.")
    parser.add_argument("--run", default=None, help="Run id (file stem) or path to the state file.")
    parser.add_argument("--plan", default=None, help="With --init: the Master Plan file.")
    parser.add_argument("--max-sessions", type=int, default=None, dest="max_sessions",
                        help="With --init or --enter: the session cap of this run. Without it, the run follows "
                             "context.auto_run_session_cap and context.auto_run_max_sessions.")
    parser.add_argument("--max-items", type=int, default=DEFAULT_MAX_ITEMS, dest="max_items",
                        help=f"With --init: the filed-item cap (default {DEFAULT_MAX_ITEMS}).")
    parser.add_argument("--prompts-denied", action="store_true", dest="prompts_denied",
                        help="With --init: the session offers no plan-mode tools, so its launch denies prompts.")
    parser.add_argument("--count", type=int, default=None, help="With --admit: the number of items to file.")
    parser.add_argument("--outcome", choices=list(OUTCOMES), default=None, help="With --boundary: the outcome.")
    parser.add_argument("--verdict", choices=["PASS", "FAIL"], default=None,
                        help="With --boundary: the session's verification verdict.")
    parser.add_argument("--candidates-file", type=Path, default=None, dest="candidates_file",
                        help="With --boundary: the session's candidates file; each block opens with a label: line.")
    parser.add_argument("--factsheet", type=Path, default=None,
                        help="With --boundary: the preflight fact sheet; '### {label}' or LABEL: blocks with DISPOSITION/EVIDENCE.")
    parser.add_argument("--blocking", default=None,
                        help="With --boundary: comma-separated filed ids that block their session.")
    parser.add_argument("--refused", default=None,
                        help="With --boundary: comma-separated filed ids whose candidate is a refused tool call. "
                             "Their answers are never assumed.")
    parser.add_argument("--label", default=None, help="With --loop-candidate: the candidate label.")
    parser.add_argument("--class", default=None, dest="kind", help="With --loop-candidate: bug or error.")
    parser.add_argument("--claim", default=None, help="With --loop-candidate: the claim.")
    parser.add_argument("--source", default=None, help="With --loop-candidate: the source item or file.")
    parser.add_argument("--reason", choices=list(MANUAL_STOP_REASONS), default=None, help="With --stop: the reason.")
    parser.add_argument("--detail", default=None, help="With --stop: one line of detail.")
    return parser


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
            raise LoopExit(
                EXIT_USAGE,
                "give exactly one of --init, --enter, --admit, --boundary, --loop-candidate, --stop, --status, "
                "--land",
            )
        try:
            config = load_config(Path(__file__), config_path=args.config)
        except FileNotFoundError as exc:
            raise LoopExit(EXIT_USAGE, str(exc))
        handler = {
            "init": cmd_init, "enter": cmd_enter, "admit": cmd_admit, "boundary": cmd_boundary,
            "loop_candidate": cmd_loop_candidate, "stop": cmd_stop, "status": cmd_status, "land": cmd_land,
        }[actions[0]]
        return handler(args, config)
    except LoopExit as exc:
        emit([exc.message], {"error": exc.message, **exc.extra})
        return exc.code
    except OSError as exc:  # a state or item file that cannot be written gets a line, never a traceback
        message = f"a file could not be read or written: {exc}"
        emit([message], {"error": message})
        return EXIT_USAGE


if __name__ == "__main__":
    sys.exit(main())
