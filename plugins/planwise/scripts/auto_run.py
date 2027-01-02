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
                    run exists for the same plan, and prints its resume command.
                    Refuses with `parked-gates` while open sessions exist and
                    each one is held by a gate of the plan's decision ledger
  --enter           reconcile a finished backlog loop, check the caps and the
                    blocking items, then resume the current session's open
                    attempt, or resolve the next session and open a new attempt
                    with a backlog snapshot. Issues the owner token
                    `auto-run:<run-id>` and prints `Filing: done` or
                    `Filing: pending`. Prints one `New answer:` block for each
                    answer of the user that no turn applied yet, until
                    `plan_decisions.py apply` marks it. With `pending` it also prints each
                    loop candidate that no session filed, as a candidate
                    block, within the free item slots. It passes over a held
                    session, and stops with `parked-gates` when each open
                    session is held. It prints one line
                    `Held path, not committed: <path>` for each uncommitted
                    path that an open or a rejected gate holds. The git of a
                    nested repository is asked too, also when the project
                    ignores that repository. On a finished
                    run it exits 0 on the `done` marker and writes nothing.
                    Exit 4 while a finished backlog phase left paths
                    uncommitted. A held path never counts there, and neither
                    does a nested repository whose only change is held work.
                    Refuses with
                    `work-in-other-checkout`, no marker line and no write, in a
                    checkout that does not hold the work of the run, and names
                    the folder that does. Refuses with `gate-not-in-ledger` in
                    the same way while the state records a gate that stands in
                    no copy of the ledger. The refusal of a loop that has not
                    ended writes nothing either, except a new baseline of the
                    uncommitted paths
  --admit           check the item caps before the backlog author is dispatched
  --boundary        close a session: check the candidate counts and each filed
                    item's source line, apply `context.auto_run_questions` to
                    an item whose questions nobody answered, start the backlog
                    loop over the filed ids, resolve the next session, print
                    the marker. Before it assumes an answer, it refuses a call
                    whose `--refused` names fewer ids than the candidates hold
                    refused tool calls, with no marker line and no write. The
                    outcome `PARKED` closes a session in which
                    only held tasks remain, and it counts as neither COMPLETE
                    nor INCOMPLETE. While a task of the session can run, it is
                    refused with `parked-work-can-run`, no marker line and no
                    write. Refuses with `gate-not-in-ledger` in the same way,
                    except on a CHECKPOINT. Stops with `parked-gates` when each
                    open session is held
  --loop-candidate  record a candidate found during the backlog phase
  --stop            record a stop reason, print the stop summary and the marker
  --resume          put a stopped run back into a live phase and print the live
                    marker: phase `backlog` while its backlog loop has not
                    ended, else phase `run`. It clears the stop and changes no
                    attempt, counter or item. Refuses, with no marker line and
                    no write, a run that is not stopped, a checkout that does
                    not hold the work (`work-in-other-checkout`), a run with a
                    lost ledger (`gate-not-in-ledger`), and a run that
                    stopped on `parked-gates` while each open session is still
                    held. With `--here`, for a person who has merged the branch
                    of the work into this checkout, it skips the check of the
                    checkout and moves the run here: the run file of a loop that
                    the run holds is copied, and a state file that lies in
                    another linked worktree moves to the same place in this
                    checkout (`State file moved to <path>`), while one in an
                    ordinary checkout stays there. Before both, the furthest
                    copy of the decision ledger is copied here when it lies in
                    another linked worktree (`Decision ledger copied to <path>`),
                    and the old copy stays. One in an ordinary checkout stays
                    there and is not copied. `--here` is refused when
                    this checkout lacks the Master Plan of the run, when no
                    checkout holds that run file, or when two copies of a file,
                    the ledger included, differ, so that neither history is the start of the other.
                    It is also refused while the checkout of the work holds an
                    uncommitted path of a gate that is not withdrawn, and the
                    path is missing here or has other bytes, because no merge
                    brings it. Outside Windows, another executable bit counts
                    as a difference. An answer commits nothing, so an answered
                    gate counts too. In a nested repository or a submodule, the
                    uncommitted files count, also when the project ignores it.
                    When the project lists it and a held path covers all of it,
                    each file counts that it does not ignore. A link is compared
                    by its target. The message and the JSON
                    key `held_paths` name each path. A folder that cannot be
                    listed refuses too, and the message names it
  --status          print one run, or list every run, in plain lines; never
                    prints a marker line. With `--run` it also prints
                    `Checkout: <path>`, the folder that holds the work
  --land            at phase `done`, push the working directory's branch onto
                    the default branch of `origin`, fast-forward only. A refused
                    push prints the branch and the merge command. Exit 0 on
                    every outcome, 1 before phase `done`

The optional state key `checkout` names the checkout that holds the work: a
linked worktree, also when the run was created in it, or, after `--resume
--here`, any checkout. The first saving call in a worktree writes the key, and
--init there writes it too, so a copy of the state file that a merge brings to
another checkout still names the worktree. A saving call from a linked worktree
replaces an ordinary checkout that holds the state file. A run whose work lies
in an ordinary checkout, beside its state file, has no such key. While the
work lies in another checkout than the state file, a final message prints
`Checkout: <path>` too: each stop, the end of a finished plan, --enter on a
finished run, and the refusal of --resume on held work.

The optional state key `baseline_checkout` names the project folder in which
`git_baseline` was taken. It is absent where that is the folder of the state
file in an ordinary checkout. A baseline of a linked worktree always names it.

The optional state key `gates` holds each gate that waits, with its id, its
question, its blocks and the time at which it was parked: each open or rejected
one, and each one whose answer no turn applied. Each stop, each --enter that
enters a session and each --boundary bring it up to date. A ledger never deletes
a record, so a recorded question that no copy holds as a gate means a lost
ledger. The id alone does not decide, because a new ledger counts from D1 again.
A gate with the same question and blocks under another id counts while it still
waits, and with any status when it was parked after the recorded one. An older
copy of the ledger can hold an earlier gate that was withdrawn or applied, and
that one does not count. An entry of an older version has no time, so there only
a gate that waits counts. A state with no such key reads a missing ledger as
empty.

A run state, a chain state and a loop run file each hold a `history` that only
grows. Of two copies in two checkouts, the one whose history goes on from the
other one is the further copy. Each subcommand with `--run` opens the furthest
copy of the state file, also when the value names an older one. Where that copy
lies in another linked worktree, --enter and a plain --resume refuse with
`work-in-other-checkout`, unless the key `checkout` names this checkout. A copy
that stays unreadable ends the call with exit code 2, because it may be the
furthest one.

A final message then names what waits for the user. The ledger lines name each
parked gate and each unreviewed decision with the command that answers them, and
one line `Answer not applied: D3 (<status>): ...` each answer that no turn
applied. One line `Assumed answers of item <id>: <labels>` names the answers that
--boundary assumed for a filed item. The refusal `parked-gates` of --init prints
the ledger lines too. A ledger that cannot be read gives the one line
`Decision ledger not read: <path>: <reason>` there and changes no stop.

A finished plan with an open or a rejected gate ends as
`plan-complete-open-items`, so it does not land. Its stop record then holds the
gate ids under the optional key `open_gates`.

The marker is the last text line before the JSON line of --init, --boundary,
--stop, --resume and --land, from MARKER_FORMAT. `seq` is the length of the
state's history.

Exit codes: 0 ok; 1 usage error, refusal (a refusal on a live run writes the
stop into the state and prints the stop summary), a refused write, or an
unreadable file other than the state file and the decision ledger; 2 state file
missing, unreadable or unparseable, or a decision ledger that cannot be read (no
file is touched on this path); 4 a finished backlog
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
import posixpath
import re
import stat
import subprocess
import sys
from collections.abc import Callable, Iterator
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import NamedTuple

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
    get_auto_run_decisions,
    get_auto_run_land,
    get_auto_run_questions,
    get_auto_run_session_cap,
    get_launch_config,
    get_token_saver_extension_config,
    load_config,
)
from constants import PLAN_BUILD_DIRNAME, PLAN_DECISIONS_DIRNAME
from install_check import (
    default_config_dir,
    linked_worktrees,
    main_checkout_root,
    state_file,
    state_files,
)
from item_frontmatter import read_item_frontmatter
from item_shape import compute_item_shape
from markdown_parser import normalize_id
from plan_copies import DoubleFolder
from plan_decisions import (
    _ID_RE,
    BLOCK_SESSION_END,
    GATE,
    HOLDING,
    UNREVIEWED,
    HeldState,
    Ledger,
    LedgerError,
    _one_line,
    _read_retrying,
    bring_ledger_here,
    find_ledgers,
    held_state,
    is_answer_due,
    is_holding,
    pending_answers,
    summary_lines,
)
from plan_dependencies import (
    covers,
    fixed_folder,
    load_graph,
    reaches,
    real_name_starts,
    runnable_tasks,
)
from recovery_surfaces import is_link
from resolve_next_session import first_open_session, is_complete

MARKER_FORMAT = "PLANWISE AUTO RUN: run={run} seq={seq} phase={phase} state={state}"
MARKER_PREFIX = MARKER_FORMAT.split("run=", 1)[0]

SCHEMA_VERSION = 1
RUNS_DIRNAME = "Plan-Runs"
EXIT_OK = 0
EXIT_USAGE = 1
EXIT_STATE_FILE = 2
EXIT_UNCOMMITTED = 4
EXECUTABLE_BIT = 0 if os.name == "nt" else stat.S_IXUSR  # the bit that git records; Windows has none

PHASES = ("run", "backlog", "done", "stopped")
# Older versions stored this number in every run that had no --max-sessions flag.
UNFLAGGED_MAX_SESSIONS = 10
SESSION_FLAG = "--max-sessions"
CONFIG_SOURCE = "config"
OUTCOMES = ("COMPLETE", "INCOMPLETE", "PARKED", "CHECKPOINT")
CLOSING_OUTCOMES = ("COMPLETE", "INCOMPLETE", "PARKED")  # a CHECKPOINT leaves the attempt open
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
# The label of the candidate for a decision that the user overturned after work on it was complete.
# An open item can cover that work already, and the user changed the decision, so no fix failed.
DECISION_OVERTURNED_LABEL = "decision-overturned-"
LOOP_CANDIDATE_LABEL = "loop-candidate-"
LOOP_SLUG_LENGTH = 30
STOP_BLOCKING_ITEM_OPEN = "blocking-item-open"
STOP_CRITICAL_QUESTION = "critical-question"
STOP_PUSH_REFUSED = "push-refused"
STOP_OTHER = "other"
STOP_COUNT_MISMATCH = "candidate-count-mismatch"
STOP_SOURCE_MISSING = "filed-item-names-no-session"
STOP_LOOP_START_FAILED = "loop-start-failed"
STOP_MASTER_PLAN_MISSING = "master-plan-missing"
STOP_PARKED_GATES = "parked-gates"
REFUSE_OPEN_RUN = "open-run-exists"
REFUSE_UNCOMMITTED = "backlog-phase-uncommitted"
REFUSE_PARKED_CAN_RUN = "parked-work-can-run"
REFUSE_OTHER_CHECKOUT = "work-in-other-checkout"
# The refusal of a run or a chain that waits for a gate which no copy of the ledger holds. A ledger never deletes a record.
REFUSE_LOST_GATE = "gate-not-in-ledger"
MANUAL_STOP_REASONS = (STOP_CRITICAL_QUESTION, STOP_PUSH_REFUSED, STOP_OTHER)
# A --boundary run may be repeated after one of these, once the cause is fixed.
BOUNDARY_RETRY_STOPS = (STOP_COUNT_MISMATCH, STOP_SOURCE_MISSING, STOP_UNANSWERED_QUESTION,
                        STOP_LOOP_START_FAILED)

ACTIONS = ("init", "enter", "admit", "boundary", "loop_candidate", "stop", "resume", "status", "land")
# The outcomes of --land. Each is the first word of its `land` history row.
LAND_LANDED = "landed"
LAND_REFUSED = "refused"
LAND_SKIPPED = "skipped"
LAND_DISABLED = "disabled"
# --land runs git as GIT_COMMAND, and stops a call that outlives GIT_TIMEOUT_SECONDS.
GIT_COMMAND = ("git",)
GIT_TIMEOUT_SECONDS = 60
# How git is asked in a nested repository, which may come from anywhere. The folder of git is named, so
# that git never answers for a repository further up. Without the optional locks, git writes no index, and
# so starts no hook. No real protocol is called `none`, so git fetches no missing object of a partial clone.
NESTED_GIT = ("--no-optional-locks", "--git-dir=.git", "--work-tree=.", "-c", "core.fsmonitor=false")
NESTED_GIT_ENV = {"GIT_ALLOW_PROTOCOL": "none", "GIT_NO_LAZY_FETCH": "1"}
# The keys of a repository's own configuration with which `git status` starts no command. Any other key
# is a reason not to ask git, because no list of the dangerous ones stays complete.
HARMLESS_GIT_KEY_RE = re.compile(
    r"(?:advice|alias|apply|author|blame|branch|checkout|clone|color|column|commit|committer|credential|extensions|feature"
    r"|fetch|gc|gitflow|github|gui|http|i18n|index|init|log|maintenance|merge|pack|pull|push|rebase|receive|rerere|stash"
    r"|status|submodule|tag|url|user|vscode)\..*"
    r"|core\.(?:abbrev|attributesfile|autocrlf|bare|bigfilethreshold|checkstat|commentchar|commitgraph|compression|editor"
    r"|eol|excludesfile|filemode|fscache|hidedotfiles|hookspath|ignorecase|ignorestat|logallrefupdates|longpaths"
    r"|multipackindex|precomposeunicode|preloadindex|protecthfs|protectntfs|quotepath|repositoryformatversion|safecrlf"
    r"|sharedrepository|sparsecheckout|sparsecheckoutcone|splitindex|symlinks|trustctime|untrackedcache|whitespace"
    r"|worktree)"
    r"|diff\.(?:algorithm|ignoresubmodules|renamelimit|renames|submodule)"
    r"|lfs\.(?:repositoryformatversion|(?:.*\.)?(?:access|locksverify|url))"
    r"|remote\.(?:pushdefault|.*\.(?:fetch|gh-resolved|mirror|partialclonefilter|promisor|prune|push|pushurl"
    r"|skipdefaultupdate|skipfetchall|tagopt|url))")
GIT_WORDS = frozenset({"", "true", "false", "yes", "no", "on", "off", "1", "0"})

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
_CLAIM_LINE_RE = re.compile(r"^[ \t]*(?:[-*][ \t]+)?(?:\*\*)?claim(?:\*\*)?[ \t]*:(?:\*\*)?", re.IGNORECASE | re.MULTILINE)
_REFUSED_CLAIM_RE = re.compile(r"\W*refused tool call\b", re.IGNORECASE)
_LOOP_LABEL_RE = re.compile(rf"{LOOP_CANDIDATE_LABEL}([0-9]+)(?:-|\Z)")
_FACT_FIELD_RE = re.compile(r"^[ \t]*(?:[-*][ \t]+)?([A-Z_]+):[ \t]*([^\r\n]*)")
_ID_TOKEN_RE = re.compile(r"[A-Za-z0-9-]+")
# Every character at which a reader may split lines, not only the newline.
_LINE_BREAK_RE = re.compile(r"\r\n|[\n\r\v\f\x1c-\x1e\x85\u2028\u2029]")
# A backlog id as evidence cites it: digits, or a letter prefix and digits (`{NNN}`, `{PREFIX}-{NNN}`).
_BACKLOG_ID_TOKEN_RE = re.compile(r"^(?:[A-Za-z]+-)?\d+$")
# How git writes these bytes in a quoted path. It writes any other byte outside printable ASCII in octal.
_GIT_ESCAPES = {ord(char): f"\\{letter}" for char, letter in zip('\a\b\t\n\v\f\r"\\', 'abtnvfr"\\', strict=True)}


class AutoRunStop(Exception):
    """A stop on a live run: the literal, the detail, extra JSON keys.

    `notes` are lines to print after the stop summary. The JSON line does not carry them.
    """

    def __init__(self, literal: str, detail: str, **extra):
        super().__init__(detail)
        self.literal = literal
        self.detail = detail
        self.extra = extra
        self.notes: list[str] = []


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
    gates = data.get("gates", [])
    if not isinstance(gates, list) or not all(is_gate_entry(gate) for gate in gates):
        raise LoopExit(EXIT_STATE_FILE, "state file key gates needs a list of gates with the keys id, question, blocks and "
                                        f"where, and at as a text when it is there: {state_text(path)}")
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
    if holds and folder.is_relative_to(git_root(Path(config["_project_root"]).resolve())):
        return config
    own = Path(config["_config_path"])
    main_root = main_checkout_root(own.parent)
    twins = [] if main_root is None else [main_root / own.name]
    if not holds:
        # The same project in the checkout that holds the state file.
        twins.append(git_root(folder) / own.relative_to(git_root(own.parent)))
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


def write_stop(state: dict, path: Path, subcommand: str, literal: str, detail: str, *, config: dict) -> list[str]:
    """Record a stop, save the state, and return the stop summary lines."""
    note_gates(config, state)
    state["phase"] = "stopped"
    state["ended"] = now_iso()
    state["stop"] = {"reason": literal, "detail": detail, "subcommand": subcommand, "at": state["ended"]}
    add_history(state, f"stop:{subcommand}", f"{literal}: {detail}")
    save_state(path, state)
    return stop_summary(state, path, config=config)


def end_plan_complete(state: dict, subcommand: str, *, open_gates: "list[str] | tuple" = ()) -> str:
    """End the run normally on a finished plan: phase done, a stop record.

    A filed item that is still open, a last verification verdict of FAIL, or an open or a
    rejected gate ends the run as plan-complete-open-items. Any other end stays plan-complete.
    Both ends store the open item ids and the last verdict. `open_gates` holds the gate ids, and
    the stop record has that key only when there is one.
    The caller adds its history row, saves, and exits 0. Returns the line to print.
    """
    open_items = sorted(item for item, rec in state["items"].items() if not rec.get("closed"))
    last_verdict = state.get("last_verdict")
    literal = STOP_PLAN_COMPLETE_OPEN if open_items or open_gates or last_verdict == "FAIL" else STOP_PLAN_COMPLETE
    state["phase"] = "done"
    state["ended"] = now_iso()
    state["stop"] = {"reason": literal, "detail": f"{state['plan']} is complete",
                     "subcommand": subcommand, "at": state["ended"],
                     "open_items": open_items, "last_verdict": last_verdict}
    if open_gates:
        state["stop"]["open_gates"] = list(open_gates)
    return f"Plan complete: {state['plan']}"


def stop_summary(state: dict, path: Path, resume: bool = True, *, config: dict) -> list[str]:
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
    unfiled = unfiled_loop_candidates(state)
    lines += [f"Loop candidate not filed: {label} ({row.get('class')}): {loop_candidate_claim(row)}"
              for label, row in unfiled]
    # Only --boundary marks a filed row, so a stop between --admit and --boundary cannot tell which are filed.
    if unfiled and filing_ran(state, state["current"].get("session")):
        lines.append("Filing ran in the open attempt: its candidates file shows which of these loop candidates it holds")
    lines.append(f"State file: {state_text(path)}")
    if resume:
        lines.append(f"Resume: {resume_command(state)}")
    return lines + checkout_lines(config, state, path)


def one_line(value) -> str:
    """The text on one line, so a printed candidate field can never open a second line."""
    return " ".join(str(value or "").split())


def loop_candidate_label(number: int, row: dict) -> str:
    """The label a loop candidate is printed and filed under. Rows are only appended, so its number never changes.

    The filing path uses a label as a file name and as part of an agent name, so the text is a short slug.
    """
    slug = re.sub(r"[^A-Za-z0-9]+", "-", str(row.get("label") or "")).strip("-")[:LOOP_SLUG_LENGTH]
    return f"{LOOP_CANDIDATE_LABEL}{number}-{slug}".rstrip("-")


def loop_candidate_claim(row: dict) -> str:
    """The claim on one line. The loop may record none, and its label then says what it found."""
    return one_line(row.get("claim")) or one_line(row.get("label"))


def loop_candidate_of(state: dict, label: str) -> dict | None:
    """The loop candidate whose printed label this is, read by its number, or None for any other label."""
    match = _LOOP_LABEL_RE.match(one_line(label))
    number = int(match.group(1)) if match else 0
    return state["loop_candidates"][number - 1] if 1 <= number <= len(state["loop_candidates"]) else None


def unfiled_loop_candidates(state: dict) -> list[tuple[str, dict]]:
    """Each loop candidate no --boundary has taken, with its printed label.

    A row written before `taken_by` existed counts as untaken.
    """
    return [(loop_candidate_label(number, row), row)
            for number, row in enumerate(state["loop_candidates"], start=1) if not row.get("taken_by")]


def free_item_slots(state: dict, session: str) -> int:
    """How many items this attempt can hold and still file loop candidates.

    Half of the session's limit stays free for its own findings, because a second attempt counts
    against the same limit. Below the run's item cap, one full session stays free for the next one.
    """
    filed = sum(1 for item in state["items"].values() if item.get("session") == session)
    slots = MAX_ITEMS_PER_SESSION // 2 - filed
    if state["caps"]["max_items"] > 0:
        slots = min(slots, state["caps"]["max_items"] - state["counters"]["items_filed"] - MAX_ITEMS_PER_SESSION)
    return max(0, slots)


def loop_candidate_lines(state: dict, session: str) -> list[str]:
    """One line with the counts, then a candidate block for each row that fits the free slots."""
    rows = unfiled_loop_candidates(state)
    if not rows:
        return []
    slots = free_item_slots(state, session)
    lines = [f"Loop candidates: {len(rows)} not filed, {min(len(rows), slots)} printed, free item slots {slots}"]
    # --boundary refuses a filed item that does not name the session, so the source line names it.
    found_by = f"{state['current']['orchestration']} {session}, backlog loop"
    for label, row in rows[:slots]:
        lines += [f"- label: {label}", f"  class: {one_line(row.get('class'))}",
                  f"  claim: {loop_candidate_claim(row)}",
                  f"  source: {found_by} {row.get('loop_run')}, {one_line(row.get('source'))}",
                  "  blocks-session: no"]
    return lines


def refuse(state: dict, path: Path, subcommand: str, stop: AutoRunStop, *, config: dict) -> int:
    """Print the stop summary, what waits for the user, the notes of the stop, the marker and the JSON line; exit 1."""
    lines = write_stop(state, path, subcommand, stop.literal, stop.detail, config=config)
    waiting, values = waiting_report(config, state)
    emit(
        [*lines, *waiting, *stop.notes, marker(state, path)],
        {**base_payload(state, path), "error": stop.detail, "stop": stop.literal, "resume": resume_command(state),
         **values, **stop.extra},
    )
    return EXIT_USAGE


def print_refusal(notes: list[str], refusal: str, message: str, *, after: "list[str] | tuple" = (), **extra) -> int:
    """Print a refusal that writes nothing: the notes, one line, the `after` lines, no marker, the JSON line; exit 1."""
    text = f"{refusal}: {message}"
    emit([*notes, text, *after], {"error": text, "refusal": refusal, **extra})
    return EXIT_USAGE


# ---------------------------------------------------------------------------
# What waits for the user
#
# `ledger_report` and `answer_blocks` only read the decision ledger. They take no run state and print
# nothing, so another script can import and call them.
# ---------------------------------------------------------------------------


class LedgerReport(NamedTuple):
    """The ledger part of a final message: its text lines and its JSON values."""

    lines: list[str]
    values: dict


def waiting_gates(ledgers: list[Ledger]) -> list[dict]:
    """The records of the open and the rejected gates."""
    return [record for ledger in ledgers for record in ledger.data["records"]
            if record["kind"] == GATE and record["status"] in HOLDING]


def in_id_order(ids) -> list[str]:
    """Each record id once, in the order of the numbers."""
    return sorted(set(ids), key=lambda record_id: int(record_id[1:]))


def gate_entry(record: dict) -> dict:
    """The id of a gate, and what tells its question from another one.

    A new ledger counts from D1 again, so an id alone can name another gate. `where` is the session of the block
    `session end`, else None.
    """
    where = (record["source"] or {}).get("where") if BLOCK_SESSION_END in record["blocks"] else None
    return {"id": record["id"], "question": _one_line(record["question"]), "blocks": sorted(set(record["blocks"])), "where": where}


def timed_gate_entry(record: dict) -> dict:
    """What a run records of a gate: its `gate_entry`, and `at`, the time at which it was parked."""
    return {**gate_entry(record), "at": record["at"]}


def is_gate_entry(value) -> bool:
    """True for an entry of `timed_gate_entry`, and for one with no `at`, as an older version wrote it."""
    return (isinstance(value, dict) and set(value) - {"at"} == {"id", "question", "blocks", "where"}
            and isinstance(value.get("at", ""), str)
            and isinstance(value["id"], str) and _ID_RE.fullmatch(value["id"]) is not None
            and isinstance(value["question"], str) and isinstance(value["where"], (str, type(None)))
            and isinstance(value["blocks"], list) and all(isinstance(block, str) for block in value["blocks"]))


def gate_records(ledgers: list[Ledger]) -> list[dict]:
    """The record of each gate, whatever its status."""
    return [record for ledger in ledgers for record in ledger.data["records"] if record["kind"] == GATE]


def still_waits(record: dict) -> bool:
    """True for a gate that is open or rejected, and for one whose answer no turn applied."""
    return record["status"] in HOLDING or is_answer_due(record)


def parked_after(record: dict, gate: dict) -> bool:
    """True when the record was parked later than the recorded gate.

    The two times can have different UTC offsets, so their texts do not compare. With no time in the entry, as an older
    version wrote it, or with a text that is no time, nothing tells which one is later, and the answer is False."""
    try:
        return datetime.fromisoformat(record["at"]).timestamp() > datetime.fromisoformat(gate["at"]).timestamp()
    except (KeyError, ValueError, OverflowError, OSError):
        return False


def is_kept(gate: "dict | str", records: list[dict]) -> bool:
    """True when one of the gate records is the recorded gate: the same question for the same work.

    Under its own id it counts with any status. Under another id it is the gate that a person parked again. It counts
    while it still waits, and with any status when it was parked after the recorded one. A withdrawn or an applied one
    that was not parked later can be an earlier gate in an older copy of a lost ledger. A chain state of an older script
    holds only the id of a gate, as a text, and then the id decides."""
    if isinstance(gate, str):
        return any(record["id"] == gate for record in records)
    asked = {key: value for key, value in gate.items() if key != "at"}
    return any((record["id"] == gate["id"] or still_waits(record) or parked_after(record, gate))
               and gate_entry({**record, "id": gate["id"]}) == asked for record in records)


def check_gates_kept(config: dict, plan, gates: list, whose: str, **extra) -> None:
    """Refuse when a gate that the state of a run or a chain recorded stands in no copy of its ledger, by `is_kept`.

    An answered, a rejected and a withdrawn gate keep their rows, so a missing one means that the ledger is lost,
    or is another or an older one. A decision is no such gate. A `plan` of None has no ledger. A copy that cannot be
    read raises, with exit code 2. `extra` goes into the JSON line of the refusal.
    """
    if not gates:
        return
    records = gate_records([] if plan is None else find_ledgers(config, plan))
    lost = [gate for gate in gates if not is_kept(gate, records)]
    if not lost:
        return
    if isinstance(lost[0], str):
        ids, names = lost, ", ".join(lost)
        way = ("A new ledger counts from D1, so first record again, in its old order, what stood before the gate")
    else:
        ids = in_id_order(gate["id"] for gate in lost)
        names = "; ".join(f"{gate['id']} (blocks {', '.join(gate['blocks'])}{' of ' + gate['where'] if gate['where'] else ''}: "
                          f"{gate['question']})" for gate in lost)
        # An entry of a chain or of an older run holds no time, and `parked_after` then counts no closed gate.
        timed = all("at" in gate for gate in lost)
        way = ("Give it the same question and the same blocks. Its new id can be another one. Under another id, a gate "
               "that was withdrawn or whose answer was applied "
               + ("counts only when it was parked after the time that the state holds for the lost one" if timed
                  else "does not count"))
    raise LoopExit(EXIT_USAGE, f"{REFUSE_LOST_GATE}: no decision ledger of the {whose} holds the gate {names}, so nobody can "
                               "tell whether the user answered. Put the ledger file back, or ask each question again with "
                               f"plan_decisions.py park. {way}. When the plan no longer holds a block, a person adds "
                               "--lost-gate to that call and then answers the question",
                   refusal=REFUSE_LOST_GATE, gates=ids, **extra)


def check_run_gates(config: dict, state: dict, path: Path) -> None:
    """The same check for the gates that a run recorded. A state of an older script has no such key."""
    check_gates_kept(config, project_path(config, state["plan"]), state.get("gates", []), "run", run=state["run_id"],
                     state=state_text(path))


def note_gates(config: dict, state: dict) -> None:
    """Bring the state key `gates` up to date, in memory only: the gates that still wait for the user or for a turn.

    These are the open and the rejected gates, and each one whose answer no turn applied. A gate that the ledger
    lost stays, so the next call refuses. A ledger that cannot be read changes nothing and loses no stop.
    """
    try:
        ledgers = find_ledgers(config, project_path(config, state["plan"]))
    except (LoopExit, OSError):
        return
    records = gate_records(ledgers)
    lost = [gate for gate in state.get("gates", []) if not is_kept(gate, records)]
    gates: list[dict] = []
    for gate in (*lost, *(timed_gate_entry(record) for record in records if still_waits(record))):
        if gate not in gates:  # two copies of a ledger that differ can hold one gate twice
            gates.append(gate)
    if gates:
        state["gates"] = sorted(gates, key=lambda gate: int(gate["id"][1:]))
    else:
        state.pop("gates", None)


def answer_state(record: dict) -> str:
    """The status of an answered record, with the letter of the choice when the answer names one."""
    letter = record["answer"].get("letter") if record["answer"] else None
    return f"{record['status']}, choice {letter}" if letter else record["status"]


def answer_text_lines(record: dict) -> list[str]:
    """The lines of the answer as typed. An empty answer is one empty line."""
    return _LINE_BREAK_RE.split(record["answer"]["text"] if record["answer"] else "")


def ledger_report(config: dict, plan) -> LedgerReport:
    """What the decision ledger of `plan` leaves for the user, as lines and JSON values.

    `plan` is a plan name or the path of a Master Plan. A ledger that cannot be read raises nothing.
    It gives one line, and `ledger_error` holds it, so an empty list never reads as "no gate".
    """
    try:
        ledgers = find_ledgers(config, plan)
    except (LoopExit, OSError) as exc:
        where, reason = (state_text(exc.path), exc.reason) if isinstance(exc, LedgerError) else (plan, exc)
        line = one_line(f"Decision ledger not read: {where}: {reason}")
        return LedgerReport([line], {"parked": [], "assumed_decisions": [], "ledger_error": line})
    lines: list[str] = []
    for ledger in ledgers:
        lines += summary_lines(ledger)
        lines += [f"Answer not applied: {record['id']} ({answer_state(record)}): {answer_text_lines(record)[0]}".rstrip()
                  for record in pending_answers(ledger)]
    unreviewed = [record for ledger in ledgers for record in ledger.data["records"] if record["status"] in UNREVIEWED]
    return LedgerReport(lines, {"parked": waiting_gates(ledgers), "assumed_decisions": unreviewed})


def answer_blocks(config: dict, plan) -> tuple[list[str], list[dict]]:
    """One block of lines and one JSON record for each answer of `plan` that no turn applied yet.

    `plan` is a plan name or the path of a Master Plan. A ledger that cannot be read raises, with exit
    code 2. The prefix stands before every line of an answer, so none of them can read as a marker.
    """
    lines: list[str] = []
    records: list[dict] = []
    for ledger in find_ledgers(config, plan):
        for record in pending_answers(ledger):
            lines.append(f"New answer: {record['id']} ({record['kind']}, {answer_state(record)})")
            lines += [f"  | {line}" for line in answer_text_lines(record)]
            lines.append(f"  effect: {one_line(record['effect']) or 'none'}")
            lines.append(f"  used by: {one_line(', '.join(record['used_by'])) or 'none'}")
            records.append({key: record[key] for key in ("id", "kind", "status", "answer", "effect", "used_by")})
    return lines, records


def assumed_item_lines(state: dict) -> tuple[list[str], dict[str, list[str]]]:
    """One line for each filed item whose questions --boundary answered, and the labels of each one by item id."""
    assumed = {item_id: list(state["items"][item_id]["assumed"]) for item_id in sorted(state["items"])
               if state["items"][item_id].get("assumed")}
    return [f"Assumed answers of item {item_id}: {', '.join(labels)}" for item_id, labels in assumed.items()], assumed


def waiting_report(config: dict, state: dict) -> tuple[list[str], dict]:
    """The ledger lines and the assumed answers of a final message, with their JSON values."""
    report = ledger_report(config, project_path(config, state["plan"]))
    lines, assumed = assumed_item_lines(state)
    return [*report.lines, *lines], {**report.values, "assumed_items": assumed}


# ---------------------------------------------------------------------------
# The checkout that holds the work
#
# `claude --bg` creates a run in the main checkout and works in a linked worktree. The state file
# stays behind, and the plan rows change in the worktree. An --enter in the main checkout would read
# the old rows and open a closed session again. `record_checkout`, `check_checkout` and
# `work_checkout` read `run_id`, `plan` and `checkout` of a state and no other key, so they serve a
# run state and a chain state.
# ---------------------------------------------------------------------------


def same_folder(left: Path, right: Path) -> bool:
    """True when two paths name one folder, through case, slashes, links and junctions."""
    try:
        return os.path.samefile(left, right)
    except OSError:
        return os.path.normcase(os.path.realpath(left)) == os.path.normcase(os.path.realpath(right))


def home_folder(config: dict, path: Path) -> Path:
    """The project folder of the checkout that holds the state file `path`.

    The file stands two levels below the plans folder of its checkout. Where that place does not end
    as the plans folder of this project does, such as a plans folder that all checkouts share, it is
    the project folder of this call.
    """
    own = Path(config["_project_root"]).resolve()
    plans = Path(config["_plans_dir"]).resolve()
    holder = path.resolve().parent.parent
    if not plans.is_relative_to(own):
        return own
    below = plans.relative_to(own)
    folders = (holder, *holder.parents)
    if len(below.parts) >= len(folders):
        return own
    home = folders[len(below.parts)]
    return home if same_folder(home / below, holder) else own


def recorded_folder(config: dict, state: dict) -> Path | None:
    """The folder under the state key `checkout` while it still holds the plan, else None.

    The folder of a removed worktree may be gone, or an empty rest of it may stand. A chain has no
    plan before its design boundary, and a plan outside the project says nothing about the folder.
    The configuration file shows the project there.
    """
    value = state.get("checkout")
    if not value or not isinstance(value, str):
        return None
    return Path(value) if holds_plan(config, state, Path(value)) else None


def config_place(config: dict) -> Path | None:
    """The configuration file relative to the project folder, or None when it lies outside the project.

    The paths of the config come first as they are written, because the planwise folder can be a link
    to a place outside. The resolved paths then serve two spellings of one folder.
    """
    own, planwise = Path(config["_project_root"]), Path(config["_planwise_root"])
    for project, folder in ((own, planwise), (own.resolve(), planwise.resolve())):
        if folder.is_relative_to(project):
            return folder.relative_to(project) / "config.yaml"
    return None


def holds_plan(config: dict, state: dict, folder: Path) -> bool:
    """The test of `recorded_folder`, for any project folder.

    With no plan inside the project, the configuration file stands for it. A planwise folder outside
    the project says nothing about the folder of the work, so the answer is then False.
    """
    plan = state.get("plan")
    if not plan or Path(plan).is_absolute():
        plan = config_place(config)
    return plan is not None and folder.is_dir() and (folder / plan).is_file()


def compare_histories(first: list, second: list) -> str:
    """Which of two histories went further: `same`, `first`, `second`, or `differ` when neither is the start of the other."""
    shared = min(len(first), len(second))
    if first[:shared] != second[:shared]:
        return "differ"
    if len(first) == len(second):
        return "same"
    return "first" if len(first) > shared else "second"


def refuse_copies(kind: str, first: Path, second: Path) -> LoopExit:
    """The refusal of two copies of one file that differ."""
    return LoopExit(EXIT_USAGE, f"the {kind} {state_text(first)} and {state_text(second)} differ: "
                                "keep the one that is right, and remove the other one")


def history_of(path: Path, state: dict) -> list | None:
    """The history of the state file `path`, or None when it is missing or no state file of the kind of `state`.

    A file that stays unreadable is an error with exit code 2: nobody can tell how far it went.
    """
    try:
        data = json.loads(_read_retrying(lambda place: place.read_text(encoding="utf-8"), path))
    except (FileNotFoundError, NotADirectoryError, ValueError):
        return None
    except OSError as exc:
        raise LoopExit(EXIT_STATE_FILE, f"the copy {state_text(path)} of the state file cannot be read, and it may "
                                        f"have gone further: {one_line(exc)}")
    if not isinstance(data, dict) or data.get("schema_version") != state.get("schema_version"):
        return None
    # A chain state has other keys, so a key counts only where `state` has it in the shape of a run state.
    if any(isinstance(state.get(key), kind) and not isinstance(data.get(key), kind)
           for key, kind in REQUIRED_KEYS.items()):
        return None
    return data["history"]


def further_copy(config: dict, state: dict, path: Path, *, here: bool = False) -> Path | None:
    """The copy of the state file `path` in another checkout whose history is ahead of `state`, or None.

    Of several copies that are ahead, the furthest one counts, and two of them that differ are a refusal.
    With `here` a copy that differs from `state` is a refusal too.
    """
    home, place = home_folder(config, path), path.resolve()
    if not place.is_relative_to(home):  # a plans folder that all checkouts share
        return None
    main = main_checkout_root(home) or home
    root = git_root(main)
    furthest, rows = None, state["history"]
    for folder in (main, *(worktree / main.relative_to(root) for worktree in linked_worktrees(root))):
        copy = folder / place.relative_to(home)
        theirs = history_of(copy, state)
        if theirs is None:
            continue
        order = compare_histories(state["history"], theirs)
        if order == "differ" and here:
            raise refuse_copies("state files", path, copy)
        if order != "second":
            continue
        order = compare_histories(rows, theirs)
        if order == "differ":
            raise refuse_copies("state files", furthest, copy)
        if order == "second":
            furthest, rows = copy, theirs
    return furthest


def open_state(config: dict, run: str | None, load: Callable[[Path], dict], *,
               here: bool = False) -> tuple[Path, dict]:
    """The path and the state behind a `--run` value, a bare id or a path: the copy that went furthest.

    A state file that was committed and merged leaves an older copy behind, and the lookup finds the copy
    of this checkout first. A call that went on with an older copy would make the two differ. `load`
    reads and validates a file. A file that it refuses is an error, also when a good copy lies elsewhere.

    A copy may already differ from the file that the lookup found, so that neither history is the start
    of the other. With `here`, for `--resume --here`, that is a refusal. Every other call goes on with
    the file that the lookup found.
    """
    path = resolve_state_path(config, run)
    state = load(path)
    further = further_copy(config, state, path, here=here)
    return (path, state) if further is None else (further, load(further))


def record_checkout(config: dict, state: dict, path: Path) -> None:
    """Set or remove the state key `checkout`, in memory only.

    A recorded folder that still holds the plan stays, whichever checkout the call comes from. The one
    exception is the folder of a state file in an ordinary checkout, which only `--resume --here` records:
    a call from another folder replaces it, because `claude --bg` enters there and then works in a new
    worktree. In a linked worktree the bare run id finds the file from no other checkout, so the record stays.

    With no record, a linked worktree is always named, also when it holds the state file: a merge can bring
    a copy of the file to another checkout. The key is absent where the work lies beside the state file in
    an ordinary checkout. A call from another folder on a state file in a linked worktree, such as a
    `--stop` from the main checkout by path, says nothing about the work, so it records nothing.

    A known limit: for a run of the main checkout, the key appears with the first saving call in the
    worktree. A session that dies
    before that call leaves no key, and it closed no session either.
    """
    own, home = Path(config["_project_root"]), home_folder(config, path)
    folder = recorded_folder(config, state)
    if folder is not None:
        if same_folder(folder, home) and not same_folder(own, home) and main_checkout_root(home) is None:
            state["checkout"] = state_text(own)
        return
    if same_folder(own, home) == (main_checkout_root(home) is not None):
        state["checkout"] = state_text(own)
    else:
        state.pop("checkout", None)


def check_checkout(config: dict, state: dict, path: Path, *, repeat: str) -> None:
    """Refuse a call from a checkout that does not hold the work. `repeat` is the command to repeat there.

    Without a recorded folder, only a state file in a linked worktree says where the work lies. An
    older state file in the main checkout names no worktree, so it refuses nothing.
    """
    folder = recorded_folder(config, state)
    if folder is None:
        home = home_folder(config, path)
        folder = home if main_checkout_root(home) is not None else None
    if folder is None or same_folder(folder, Path(config["_project_root"])):
        return
    where = state_text(folder)
    raise LoopExit(EXIT_USAGE, f"{REFUSE_OTHER_CHECKOUT}: the work of {state['run_id']} lies in {where}. "
                               f"Repeat this command in that folder: {repeat}. "
                               "A person who has merged its branch here can add --here to --resume.",
                   refusal=REFUSE_OTHER_CHECKOUT, checkout=where, run=state["run_id"], state=state_text(path))


def work_checkout(config: dict, state: dict, path: Path) -> str:
    """The folder that holds the work, absolute, with forward slashes: the recorded one, else the home folder."""
    return state_text(recorded_folder(config, state) or home_folder(config, path))


def checkout_lines(config: dict, state: dict, path: Path) -> list[str]:
    """The line of a final message that names the recorded folder, when it is not the one of the state file."""
    folder = recorded_folder(config, state)
    if folder is None or same_folder(folder, home_folder(config, path)):
        return []
    return [f"Checkout: {state_text(folder)}"]


def lost_worktree(config: dict, home: Path) -> Path | None:
    """The linked worktree that holds the project folder `home`, when its `.git` file is gone. Else None.

    Such a folder names no main checkout, as an ordinary checkout names none. The main checkout of this project
    still lists it, so the list decides. A folder that git lists no more reads as an ordinary checkout, and so
    does a listed one that holds a `.git` of another kind: a clone stands there after the worktree was deleted.
    """
    own = Path(config["_project_root"])
    main = main_checkout_root(own) or own
    root = git_root(main)
    return next((worktree for worktree in linked_worktrees(root) if not os.path.lexists(worktree / ".git")
                 and same_folder(worktree / main.relative_to(root), home)), None)


def state_target_here(config: dict, state: dict, path: Path) -> Path | None:
    """The place in this checkout for a state file of a linked worktree, or None when it stays where it is.

    It stays when it lies in this checkout, or in a plans folder that all checkouts share. It stays too when
    the folder here is a link to the folder of the file, or `path` is a link here to the file: the move would
    then delete the only copy. It also stays in an ordinary checkout: the bare run id finds it there from
    every linked worktree, and the removal of a worktree must never delete the only copy.

    A file that stands at the place already is an older copy when `state` goes on from its history.
    Any other file there is a refusal.
    """
    home, place = home_folder(config, path), path.resolve()
    target = Path(config["_plans_dir"]) / place.parent.name / place.name
    if same_folder(Path(config["_project_root"]), home):
        return None
    if any(same_folder(target.parent, folder) for folder in (place.parent, path.parent)):
        return None
    if os.path.lexists(target):
        rows = history_of(target, state)
        if rows is None or compare_histories(state["history"], rows) not in ("same", "first"):
            raise refuse_copies("state files", path, target)
    return None if main_checkout_root(home) is None and lost_worktree(config, home) is None else target


def move_state_here(config: dict, state: dict, path: Path) -> Path:
    """Move the state file `path` of another linked worktree to this checkout.

    Return the place to save to and to print. Call it after the last change of `state`: a moved file holds
    `state` already. When the file stays where it is, the function returns `path` and writes nothing. When the
    old file cannot be deleted, the target gets its old bytes back, or goes away again. The function takes
    the name of the folder from `path`, so it serves a run state and a chain state.
    """
    target = state_target_here(config, state, path)
    if target is None:
        return path
    old = target.read_bytes().decode("utf-8") if target.exists() else None
    new_folder = not target.parent.exists()
    target.parent.mkdir(parents=True, exist_ok=True)
    save_state(target, state)
    try:
        remove_retrying(path)
    except OSError as exc:
        reason = f"the state file {state_text(path)} could not be deleted after its copy, so it stays the one: {exc}"
        try:
            if old is None:
                remove_retrying(target)
            else:
                write_text_atomic(target, old)
        except OSError as second:
            reason += f". Remove the copy {state_text(target)} by hand: {second}"
        if new_folder:
            with contextlib.suppress(OSError):  # an empty folder does no harm
                target.parent.rmdir()
        raise LoopExit(EXIT_USAGE, one_line(reason))
    return target


def worked_elsewhere(config: dict, state: dict, path: Path) -> bool:
    """True when the work lay in another folder than this one, also when that folder is gone."""
    value = state.get("checkout")
    last = Path(value) if value and isinstance(value, str) else home_folder(config, path)
    return not same_folder(last, Path(config["_project_root"]))


def take_baseline(config: dict, state: dict, path: Path) -> None:
    """Take `git_baseline` and `config_baseline` in this checkout, and name its folder.

    An ordinary checkout that holds the state file is not named. When git cannot run, all three keys stay
    as they are.
    """
    baseline = dirty_baseline(config)
    if baseline is None:
        return
    state["git_baseline"] = baseline
    state["config_baseline"] = config_digest(config)
    own = Path(config["_project_root"])
    if same_folder(own, home_folder(config, path)) and main_checkout_root(own) is None:
        state.pop("baseline_checkout", None)
    else:
        state["baseline_checkout"] = state_text(own)


def renew_baseline(config: dict, state: dict, path: Path, *, moved: bool = False) -> bool:
    """Take the baseline again when it says nothing about the work that goes on here. True when it did.

    That is so when `--here` moved the work from another folder to this one, and when the folder of the
    baseline is another one that no longer holds the plan. `path` is the place of the state file after the call.
    """
    value = state.get("baseline_checkout")
    folder = Path(value) if value and isinstance(value, str) else home_folder(config, path)
    gone = not same_folder(folder, Path(config["_project_root"])) and not holds_plan(config, state, folder)
    if not (moved or gone):
        return False
    state["git_baseline"] = {}  # without git, no path of the other folder may count here
    state["config_baseline"] = None
    take_baseline(config, state, path)
    return True


def loop_run_for_here(config: dict, work: Path, loop_id: str) -> tuple[Path, Path | None]:
    """The run file of the loop, and the path to copy it to, or None when this checkout finds it as it is.

    A loop run file is never committed, so a merge does not bring it. When this checkout and `work`, the
    recorded one, both hold it, the copy that went further wins, and the one of `work` when both are the
    same. Two copies that differ are a refusal.
    """
    folder, name = Path(config["_backlog_dir"]) / LOOP_RUNS_DIRNAME, f"{loop_id}.json"
    own, place = Path(config["_project_root"]).resolve(), folder.resolve()
    if place.is_relative_to(own) and not same_folder(work, own):
        theirs, ours = work / place.relative_to(own) / name, folder / name
        if theirs.is_file():
            order = compare_histories(load_run(ours)["history"], load_run(theirs)["history"]) if ours.is_file() else None
            if order == "differ":
                raise refuse_copies("loop run files", ours, theirs)
            return (ours, None) if order == "first" else (theirs, ours)
    found = state_file(folder, name)
    if found.is_file():
        return found, None
    raise LoopExit(EXIT_USAGE, f"--here needs the run file of loop {loop_id}: copy {name} from the checkout that ran "
                               f"the loop to {state_text(folder / name)}")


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


def candidate_labels(path: Path | None) -> list[str]:
    """The label of each candidate block, in file order: each block opens with a `label:` line."""
    if path is None or not path.is_file():
        return []
    text = path.read_text(encoding="utf-8", errors="replace")
    return [one_line(text[match.end():].split("\n", 1)[0]) for match in _CANDIDATE_LINE_RE.finditer(text)]


def count_candidates(path: Path | None) -> int:
    """Count candidate blocks: each block opens with a `label:` line."""
    return len(candidate_labels(path))


def refused_candidates(path: Path | None, state: dict, retired: list[str]) -> list[str]:
    """The label of each candidate that a refused tool call gave, without the retired ones.

    The claim of such a candidate starts `Refused tool call:`. A loop candidate also counts by the claim that the
    loop recorded, because a session can reword the printed block. The fact sheet can spell a retired label with
    other marks or another case, and a loop candidate is the same one by its number.
    """
    if path is None or not path.is_file():
        return []

    def plain(label: str) -> str:
        return one_line(label).strip("`*\"' ").casefold()

    gone = {plain(label) for label in retired}
    gone_rows = [row for label in gone if (row := loop_candidate_of(state, label)) is not None]
    text = path.read_text(encoding="utf-8", errors="replace")
    starts = list(_CANDIDATE_LINE_RE.finditer(text))
    found = []
    for start, end in zip(starts, [*(match.start() for match in starts[1:]), len(text)], strict=True):
        label, _, block = text[start.end():end].partition("\n")
        row = loop_candidate_of(state, plain(label))
        claims = [block[match.end():].split("\n", 1)[0] for match in _CLAIM_LINE_RE.finditer(block)]
        if row is not None:
            claims.append(loop_candidate_claim(row))
        is_gone = plain(label) in gone or any(row is other for other in gone_rows)
        if not is_gone and any(_REFUSED_CLAIM_RE.match(claim) for claim in claims):
            found.append(one_line(label))
    return found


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


def uncommitted_paths(config: dict, warned: Callable[[], object] | None = None, *, nested: bool = False,
                      options: tuple[str, ...] = ()) -> dict[str, str]:
    """Every path `git status` reports, from the root of the repository, each with its name before a rename.

    A path that was not renamed stands with its own name. Raises on a git failure. `warned` is called when
    git succeeds with a message, because git only warns about a folder that it cannot list. `options` holds
    more options of `git status`. With `nested`, the project folder is a repository that may come from
    anywhere. Git enters none of its submodules then, so one is only named for another commit.
    """
    root = Path(config["_project_root"])
    try:
        done = subprocess.run(
            ["git", "-C", str(root), *(NESTED_GIT if nested else ()), "-c", "status.renames=true", "status",
             "--porcelain", "-z", "--untracked-files=all", *(("--ignore-submodules=dirty",) if nested else ()), *options],
            capture_output=True, check=False,  # bytes: a text read would change a line break in a file name
            env={**os.environ, **NESTED_GIT_ENV} if nested else None,
        )
    except OSError as exc:
        raise LoopExit(EXIT_USAGE, f"git status could not start: {exc}")
    if done.returncode != 0:
        raise LoopExit(EXIT_USAGE, f"git status failed in {root.as_posix()}: "
                                   f"{done.stderr.decode('utf-8', 'replace').strip()}")
    if done.stderr and warned:
        warned()
    paths = {}
    fields = iter(done.stdout.decode("utf-8", "replace").split("\0"))
    for field in fields:
        if field:
            # `XY path`. After a rename or a copy, the next field is the old name.
            paths[field[3:]] = next(fields) if {"R", "C"} & set(field[:2]) else field[3:]
    return paths


def path_digest(config: dict, rel: str) -> str:
    """The sha256 of the bytes of a path that `git status` printed, or `absent` for a deleted path."""
    try:
        return hashlib.sha256((repository_root(config) / rel).read_bytes()).hexdigest()
    except OSError:
        return "absent"


def repository_root(config: dict) -> Path:
    """The folder that `git status` prints its paths from: the nearest one upward that holds `.git`.

    Outside git it is the project folder. A `checkout_view` of a worktree whose `.git` file is gone names its
    root itself, because a search upward could end in the main checkout. Reads files only, and runs no git process.
    """
    return config.get("_repository_root") or git_root(Path(config["_project_root"]).resolve())


def git_root(project: Path) -> Path:
    """`repository_root` for any project folder."""
    return next((folder for folder in (project, *project.parents) if (folder / ".git").exists()), project)


def cap_free_digest(data: bytes) -> str:
    """The digest of a config.yaml without its two session-cap lines and without its line endings."""
    kept = [line for line in data.splitlines() if not SESSION_CAP_LINE_RE.match(line)]
    return hashlib.sha256(b"\n".join(kept)).hexdigest()


def config_digest(config: dict) -> str | None:
    try:
        return cap_free_digest(Path(config["_config_path"]).read_bytes())
    except OSError:
        return None


def only_the_cap_changed(config: dict, state: dict, own: str) -> bool:
    """True when config.yaml, `own` for git, differs in its session-cap lines only, from its commit or, when it was
    dirty at the baseline already, from its text at that time.

    A person may change the session cap while a run goes on, and the run must not commit that. Any
    other change of the file counts, because a backlog item may have made it.
    """
    now = config_digest(config)
    if now is None:
        return False
    if own in (state.get("git_baseline") or {}) and now == state.get("config_baseline"):
        return True
    try:
        committed = run_git(repository_root(config), "show", f"HEAD:{own}", text=False)
    except GitUnavailable:
        return False
    return committed.returncode == 0 and now == cap_free_digest(committed.stdout)


def run_file_prefixes(config: dict) -> tuple[str, ...]:
    """The folders of the run state files, the loop run files and the decision ledgers, as `git status` prints them."""
    root = repository_root(config)
    folders = [folder.resolve() for folder in (runs_dir_of(config), Path(config["_backlog_dir"]) / LOOP_RUNS_DIRNAME,
                                               Path(config["_plans_dir"]) / PLAN_DECISIONS_DIRNAME)]
    return tuple((folder.relative_to(root) if folder.is_relative_to(root) else folder).as_posix() + "/"
                 for folder in folders)


def held_paths_of(config: dict, state: dict, counts: Callable[[dict], bool] = is_holding) -> list[str]:
    """The held paths of the open and the rejected gates of this plan, relative to the project folder.

    `counts` picks other records. A ledger that cannot be read raises, with exit code 2.
    """
    found: list[str] = []
    for ledger in find_ledgers(config, project_path(config, state["plan"])):
        for record in ledger.data["records"]:
            if counts(record):
                found += [text.strip().replace("\\", "/") for text in record["held_paths"]]
    return found


def held_entry(config: dict, text: str) -> str | None:
    """A held path as the ledger holds it, brought into the project folder, or None when it covers nothing there.

    An absolute path inside the project or its repository becomes relative to the project folder, on
    Windows without regard to case. A leading slash that leads to no place in the repository stands for
    the project folder. The slash at the end stays, because it marks a folder.
    """
    if not text.strip():
        return None
    end = "/" if text.endswith("/") else ""
    spellings = (Path(config["_project_root"]).resolve(), Path(config["_project_root"]))  # a link can lead there
    project = spellings[0].as_posix().rstrip("/")
    absolute = text.startswith("/") or Path(text).is_absolute()
    full = posixpath.normpath(text if absolute else posixpath.join(project, text))

    def lies_below(root: str) -> bool:
        return os.path.normcase(f"{full}/").startswith(os.path.normcase(f"{root}/"))

    for root in (folder.as_posix().rstrip("/") for folder in spellings):
        if lies_below(root):
            return (full[len(root) + 1:] or ".") + end
    for folder in spellings if absolute else ():
        if lies_below((config.get("_repository_root") or git_root(folder)).as_posix().rstrip("/")):
            return os.path.relpath(full, folder).replace(os.sep, "/") + end
    if text.startswith("/"):
        return (full.lstrip("/") or ".") + end
    # The slash makes a Windows path absolute for posixpath too.
    return None if absolute else posixpath.relpath(f"/{full}", f"/{project}") + end


def is_real_name(config: dict, name: str) -> bool:
    """Whether a file or folder has this name, which is relative to the project folder.

    It counts when it stands on the disk, in the index or in the last commit of the repository that holds it, so a
    deleted one counts too. A repository that could start a command of its own is not asked.
    The answer stays in `config`, because each uncommitted path asks for it again.
    """
    place = Path(os.path.normpath(Path(config["_project_root"]).resolve() / name))
    known = config.setdefault("_real_names", {})
    if place not in known:
        known[place] = os.path.lexists(place)
        home = next((folder for folder in place.parents if is_repository(folder)), None)
        if not known[place] and home is not None:
            listing = ("ls-files", "-z", "--with-tree=HEAD", "--", f":(literal){place.relative_to(home).as_posix()}")
            try:
                if home == repository_root(config):
                    listed = run_git(home, *listing, text=False)
                    known[place] = listed.returncode == 0 and bool(listed.stdout)
                elif not own_command(home):
                    listed = nested_git(home, *listing)
                    known[place] = listed.returncode == 0 and bool(listed.stdout)
            except GitUnavailable:
                pass  # the name then reads as a pattern, which holds more and never less
    return known[place]


def is_held_path(config: dict, names: tuple[str, str], held: list[str]) -> bool:
    """Whether a held path covers one of `names`, a pair of `uncommitted_paths`: a renamed file stays held.

    A held path is relative to the project folder, and `git status` prints from the root of the
    repository. Both are compared in the project folder, so its own path never reads as a pattern. The name of a
    real file or folder is no pattern either: a web framework names files such as `app/[id]/page.tsx` or
    `routes/$user.tsx`. As far as such names go, the entry covers only what lies there.
    """
    project = "/" + Path(config["_project_root"]).resolve().as_posix()
    paths = [posixpath.relpath("/" + (repository_root(config) / name).as_posix(), project) for name in set(names)]
    entries = (held_entry(config, text) for text in held)
    for entry in (entry for entry in entries if entry is not None):
        covered = [path for path in paths if covers(entry, path)]
        real = next((start for start in real_name_starts(entry) if is_real_name(config, start)), None) if covered else None
        if any(real is None or covers(real, path, literal=True) for path in covered):
            return True
    return False


def project_checkouts(config: dict) -> set[Path]:
    """The main checkout and each linked worktree of the project's repository.

    A `checkout_view` of a worktree whose `.git` file is gone holds them itself, because that folder leads to none.
    """
    if "_checkouts" in config:
        return config["_checkouts"]
    root = repository_root(config)
    main = main_checkout_root(root) or root
    return {folder.resolve() for folder in (main, *linked_worktrees(main))}


def is_repository(place: Path) -> bool:
    """Whether a folder has a `.git` of its own. A linked worktree and a submodule have a file of that name."""
    return os.path.isdir(place) and os.path.exists(place / ".git") and not is_link(place)


def nested_git(place: Path, *args: str, stdin: bytes | None = None) -> subprocess.CompletedProcess:
    """`run_git` in a repository that may come from anywhere, with bytes as its output."""
    return run_git(place, *NESTED_GIT, *args, text=False, env=NESTED_GIT_ENV, stdin=stdin)


def own_command(place: Path) -> str:
    """Why `git status` in the repository `place` could start a command of that repository, or an empty text.

    A repository can come with its folder of git, as in an unpacked archive, and its own configuration can
    then name a command. A key counts as harmless when it is on the list, or when the user has it too, with
    the same value. A git failure is a reason too.
    """
    try:
        done = nested_git(place, "config", "--show-scope", "-z", "--list")
    except GitUnavailable as exc:
        return str(exc)
    if done.returncode != 0:
        return "git cannot read it"
    fields = done.stdout.decode("utf-8", "replace").split("\0")
    settings = [(scope in ("system", "global", "command"), setting)
                for scope, setting in zip(fields[::2], fields[1::2], strict=False)]
    of_user = {setting for users, setting in settings if users}
    for users, setting in settings:
        key, _, value = setting.partition("\n")
        harmless = value.lower() in GIT_WORDS if key == "core.fsmonitor" else HARMLESS_GIT_KEY_RE.fullmatch(key)
        if not users and not harmless and setting not in of_user:
            return f"its own git configuration sets `{key}`, which could start a command"
    return ""


def submodules(place: Path) -> list[str]:
    """Each submodule of the repository `place` that has a `.git` on the disk. Raises on a git failure.

    A link raises too. Git for Windows enters a junction, and that leads to a repository elsewhere.
    """
    done = nested_git(place, "ls-files", "-z", "--stage")
    names = [os.fsdecode(line.split(b"\t", 1)[1]) for line in done.stdout.split(b"\0") if line.startswith(b"160000 ")]
    names = [name for name in names if os.path.exists(place / name / ".git")]
    if done.returncode != 0 or any(is_link(place / name) for name in names):
        raise GitUnavailable(f"the submodules of {place.as_posix()} cannot be read")
    return names


def git_folders(place: Path) -> tuple[Path, Path]:
    """The git folder of a checkout, and the one that it shares with every other checkout of its repository.

    The two differ in a linked worktree only. Reads files only, and runs no git process.
    """
    own = place / ".git"
    try:
        if own.is_file():
            own = place / own.read_text(encoding="utf-8", errors="replace").partition("gitdir:")[2].strip()
        named = own / "commondir"
        shared = own / named.read_text(encoding="utf-8", errors="replace").strip() if named.is_file() else own
        return own.resolve(), shared.resolve()
    except (OSError, ValueError):  # ValueError: a NUL byte, which no path may carry
        return own, own


def same_repository(first: Path, second: Path) -> bool:
    """Whether two folders with a `.git` are checkouts of one repository."""
    return git_folders(first)[1] == git_folders(second)[1]


def has_git(place: Path) -> bool:
    """Whether the `.git` in a folder is one for git, and not an empty folder or a file that leads nowhere."""
    return os.path.exists(git_folders(place)[0] / "HEAD")


def is_part_of_project(root: Path, place: Path) -> bool:
    """Whether the `.git` in the folder `place` is none for git, and the project's own git tracks files there."""
    if has_git(place):
        return False
    try:
        done = run_git(root, "ls-files", "-z", "--", f":(literal){place.relative_to(root).as_posix()}", text=False)
    except GitUnavailable:
        return False
    return done.returncode == 0 and bool(done.stdout)


def nested_repositories(config: dict, dirty: dict[str, str], held: list[str],
                        unlisted: Callable[[OSError], object]) -> dict[str, str]:
    """Each repository inside the project's own in which a held path can cover a file, with its name before a rename.

    `git status` prints such a repository as one name, or not at all when the project ignores it. So each
    one is looked for, in the folders that a held path reaches and in no other one. `unlisted` is called for
    a folder that cannot be listed. One that is gone in the meantime holds no work. The other checkouts of
    the project never count. A linked worktree of a nested repository is left out when the same held path
    reaches the main checkout of that repository too, and names no place in the worktree.
    """
    root, project = repository_root(config), "/" + Path(config["_project_root"]).resolve().as_posix()
    entries = {held_entry(config, text) for text in held} - {None}

    def relative(place: Path) -> str:
        return posixpath.relpath("/" + place.as_posix(), project)

    reached = {place: hits for place, hits in repositories_below(config, entries, relative, unlisted).items()
               if not is_part_of_project(root, place)}
    mains = {}
    for place, hits in reached.items():
        own, shared = git_folders(place)
        if own == shared:
            mains[shared] = hits
    left_out: dict[Path, set[str]] = {}
    found = {}
    for place in sorted(reached):  # a folder stands before what lies in it
        hits = reached[place] - set().union(*(left_out.get(above, set()) for above in place.parents))
        own, shared = git_folders(place)
        if own != shared:
            left_out[place] = {entry for entry in hits & mains.get(shared, set())
                               if not covers(relative(place), fixed_folder(entry))}
            hits = hits - left_out[place]
        if hits:
            name = place.relative_to(root).as_posix()
            found[name] = name
    for name, old in ((name.rstrip("/"), old.rstrip("/")) for name, old in dirty.items() if name != old):
        if name in found or (is_repository(root / name) and any(reaches(entry, relative(root / old)) for entry in entries)):
            found[name] = old
    return found


def repositories_below(config: dict, entries: set[str], relative: Callable[[Path], str],
                       unlisted: Callable[[OSError], object]) -> dict[Path, set[str]]:
    """Each repository below the project's own, also one inside another, with the held paths that reach or cover it.

    `relative` gives the name of a place as the held paths `entries` spell it.
    """
    def skipped(error: OSError) -> None:
        if not isinstance(error, (FileNotFoundError, NotADirectoryError)):
            unlisted(error)

    checkouts, found = project_checkouts(config), {}
    for text, below, _files in os.walk(repository_root(config), onerror=skipped):
        folder, inside = Path(text), []
        for name in below:
            place = folder / name
            try:
                if name == ".git" or place in checkouts or is_link(place):
                    continue
            except OSError as exc:
                skipped(exc)
                continue
            spelled = relative(place)
            hits = {entry for entry in entries if reaches(entry, spelled)}
            if hits:
                inside.append(name)
            if is_repository(place) and (hits := hits | {entry for entry in entries if covers(entry, spelled)}):
                found[place] = hits
        below[:] = inside
    return found


def nested_paths(config: dict, name: str, old: str, warned: Callable[[], object] | None = None) -> dict[str, str]:
    """`uncommitted_paths` of the nested repository `name`, from the root of the project's repository.

    A repository that could start a command of its own is not asked, and that raises as a git failure does.
    """
    place = repository_root(config) / name
    if reason := own_command(place):
        raise LoopExit(EXIT_USAGE, reason)
    inner = uncommitted_paths({"_project_root": str(place)}, warned, nested=True)
    return {f"{name}/{new}": f"{old}/{before}" for new, before in inner.items()}


def held_path_lines(config: dict, held: list[str]) -> list[str]:
    """One line for each uncommitted path that a gate holds, whatever the baseline says about it.

    A file of a nested repository counts as uncommitted when the git of that repository says so. Without a
    held path it starts no git process. A git failure gives one `note:` line, because these lines only
    inform. A failure in a nested repository leaves the other lines as they are.
    """
    if not held:
        return []
    try:
        dirty = uncommitted_paths(config)
    except LoopExit as exc:
        return [f"note: the held paths were not checked: {one_line(exc.message)}"]
    notes = []

    def unlisted(error: OSError) -> None:
        if not notes:  # one folder is enough to say that the search is not complete
            notes.append("note: the held paths in nested repositories were not all checked: cannot list the folder "
                         f"{path_line(state_text(Path(error.filename or repository_root(config))))}: "
                         f"{one_line(error.strerror)}")

    for name, old in nested_repositories(config, dirty, held, unlisted).items():
        try:
            # A name with a slash at its end is one more repository, which stands in the list by itself.
            dirty = {**dirty, **{new: before for new, before in nested_paths(config, name, old).items()
                                 if not new.endswith("/")}}
        except LoopExit as exc:
            notes.append(f"note: the held paths in {path_line(name)} were not checked: {one_line(exc.message)}")
    return [f"Held path, not committed: {path_line(names[0])}" for names in dirty.items()
            if is_held_path(config, names, held)] + notes


def checkout_view(config: dict, folder: Path) -> dict:
    """The configuration of this project as a call in its other checkout `folder` reads it."""
    own, view = Path(config["_project_root"]).resolve(), {**config, "_project_root": str(folder)}
    for key in ("_plans_dir", "_backlog_dir"):
        place = Path(config[key]).resolve()
        if place.is_relative_to(own):
            view[key] = str(folder / place.relative_to(own))
    lost = lost_worktree(config, folder)
    if lost is not None:
        view.update(_repository_root=lost.resolve(), _checkouts=project_checkouts(config))
    return view


def is_missing(path: Path) -> bool:
    """Whether nothing stands at a path. A path that may not be looked at is not missing."""
    try:
        os.lstat(path)
    except PermissionError:
        return False
    except (OSError, ValueError):
        return True
    return False


def same_content(first: Path, second: Path) -> bool:
    """Whether two paths hold the same bytes, are links to the same target, or are both missing or both folders.

    Two files with a different executable bit differ. An unreadable file is a no. No byte is read through
    a link. The files of a folder are not compared here: `files_below` names them.
    """
    if is_missing(first) or is_missing(second):
        return is_missing(first) and is_missing(second)
    try:
        if is_link(first) or is_link(second):
            return is_link(first) and is_link(second) and os.readlink(first) == os.readlink(second)
        if first.is_dir() or second.is_dir():
            return first.is_dir() and second.is_dir()
        if (os.lstat(first).st_mode ^ os.lstat(second).st_mode) & EXECUTABLE_BIT:
            return False
        return first.read_bytes() == second.read_bytes()
    except OSError:
        return False


def files_below(place: Path) -> set[str]:
    """Each file and each link below a folder, relative to it, without what lies in a `.git`.

    A file or a link gives `.` for itself, and a missing path nothing. A nested repository gives the files
    that its git knows, also a deleted one, and not the ignored ones. All else is walked. Another checkout
    of that repository inside it is left out.
    """
    if not os.path.lexists(place):
        return set()
    if is_link(place) or not place.is_dir():
        return {"."}
    repository = os.path.exists(place / ".git")
    names = files_of_git(place) if repository else None
    found = set()
    for name in walked_files(place) if names is None else names:
        if repository and is_repository(place / name) and same_repository(place, place / name):
            continue
        if os.path.isdir(place / name) and not is_link(place / name):  # a repository of its own
            found |= {f"{name}/{tail}" for tail in files_below(place / name)}
        else:
            found.add(name)
    return found


def files_of_git(place: Path) -> set[str] | None:
    """The tracked files of the repository `place` and the untracked ones that it does not ignore, or None.

    None stands for a git failure, and also for a message of git, which only warns about a folder that it
    cannot list. No command that the repository names is started. A name that leads through a link gives the
    link: on Windows, git lists the files behind a junction.
    """
    try:
        done = nested_git(place, "ls-files", "-z", "--cached", "--others", "--exclude-standard")
    except GitUnavailable:
        return None
    if done.returncode != 0 or done.stderr:
        return None
    names = {os.fsdecode(name).rstrip("/") for name in done.stdout.split(b"\0") if name}
    try:
        return set(cut_at_links(place, names).values())
    except OSError:
        return None


def cut_at_links(place: Path, names: set[str]) -> dict[str, str]:
    """Each name below `place`, with the link that it leads through, or else with itself."""
    links = sorted(folder for folder in {above.as_posix() for name in names for above in PurePosixPath(name).parents}
                   if is_link(place / folder))
    return {name: next((link for link in links if name.startswith(f"{link}/")), name) for name in names}


def walked_files(place: Path) -> set[str]:
    """Each file and each link below a folder. A folder below with its own `.git` is one name, as for `git status`.

    A folder that cannot be listed is a refusal of `--here`, because held work may lie in it.
    """
    def unreadable(error: OSError) -> None:
        raise error

    found = set()
    try:
        for folder, below, files in os.walk(place, onerror=unreadable):
            single = {name for name in below if name != ".git" and (
                is_link(Path(folder) / name) or os.path.exists(Path(folder) / name / ".git"))}
            below[:] = [name for name in below if name != ".git" and name not in single]
            found.update((Path(folder) / name).relative_to(place).as_posix() for name in {*files, *single} - {".git"})
    except OSError as exc:
        raise unlisted_folder(exc, place)
    return found


def unlisted_folder(exc: OSError, place: Path) -> LoopExit:
    """The refusal of `--here` for a folder that cannot be listed. `place` stands for an error without a name."""
    return LoopExit(EXIT_USAGE, f"--here cannot list the folder {state_text(Path(exc.filename or place))}, and held "
                                f"work may lie in it: {one_line(exc.strerror)}. Make the folder readable, "
                                "then run the command again")


def uncommitted_below(there: dict, name: str, old: str) -> dict[str, str] | None:
    """`nested_paths` with the link in place of each name that leads through one, or None when git fails.

    An untracked repository inside this one is left out, because `nested_repositories` names it by itself. After a
    warning of git, every link counts that git neither tracks nor ignores: on Windows, git prints no
    junction whose target is missing. A folder that cannot be listed is a refusal of `--here`.
    """
    root, warnings = repository_root(there), []
    try:
        paths = nested_paths(there, name, old, lambda: warnings.append(name))
        if warnings:
            links = {tail for tail in walked_files(root / name) if is_link(root / name / tail)}
            paths |= {f"{name}/{tail}": f"{old}/{tail}" for tail in unknown_to_git(root / name, links)}
        stops = cut_at_links(root, {*paths, *paths.values()})
    except (LoopExit, GitUnavailable, OSError):  # an unlisted folder is refused by the caller, which then walks it again
        return None
    return {stops[new]: stops[before] for new, before in paths.items() if not new.endswith("/")}


def unknown_to_git(place: Path, names: set[str]) -> set[str]:
    """Those of `names` that the git of the repository `place` neither tracks nor ignores."""
    if not names:
        return names
    tracked = nested_git(place, "ls-files", "-z", "--cached")
    ignored = nested_git(place, "check-ignore", "-z", "--stdin", stdin=b"\0".join(map(os.fsencode, names)))
    if tracked.returncode != 0 or ignored.returncode not in (0, 1):  # 1: it ignores none of them
        raise GitUnavailable(f"git failed in {place.as_posix()}")
    return names - {os.fsdecode(name) for done in (tracked, ignored) for name in done.stdout.split(b"\0")}


def names_without_git(there: dict, held: list[str]) -> dict[str, str]:
    """What stands for `uncommitted_paths` of the checkout `there` when git fails: each file, and each missing held path.

    A held path that is missing there may be a file that the work deleted.
    """
    root = repository_root(there)
    project = Path(there["_project_root"]).resolve()
    names = {os.path.relpath(project / entry, root).replace(os.sep, "/")
             for entry in (held_entry(there, text) for text in held) if entry is not None}
    names = {name for name in names if not name.startswith("..") and not os.path.lexists(root / name)}
    names |= walked_files(root)
    return {name: name for name in names}


def check_held_work(config: dict, state: dict, path: Path) -> None:
    """Refuse `--here` while the checkout of the work holds uncommitted held work that this checkout lacks.

    The run never commits held work, so no merge brings it, and neither does an answer: only a withdrawn
    gate counts no more. A file that is missing here or has other bytes counts, and so does one that was
    deleted there and stands here. When git fails there, or the `.git` file is gone, each held path counts
    as uncommitted. The run files, the decision ledgers and the other checkouts of the repository never
    count. A folder that cannot be listed is a refusal too.

    Git prints a nested repository or a submodule as one name, or not at all when the project ignores it.
    When git prints it and a held path covers all of it, each file below it is compared, without the ignored
    ones. Else its own git says which of its files are uncommitted. All of them count when that git fails, or
    when the repository could start a command of its own.
    """
    work = Path(work_checkout(config, state, path))
    if same_folder(work, Path(config["_project_root"])):
        return
    held = held_paths_of(config, state, lambda record: record["kind"] == GATE and record["status"] != "withdrawn")
    if not held:
        return
    there = checkout_view(config, work)
    root, here, prefixes = repository_root(there), repository_root(config), run_file_prefixes(there)
    project = Path(config["_project_root"]).resolve()
    # An absolute held path may name this checkout. Its place in the project is the same there. One that leads
    # into a worktree inside this checkout names a place in that worktree only.
    held = [*held, *(entry for entry in (held_entry(config, text) for text in held) if entry is not None and not (
        here in root.parents and Path(os.path.normpath(project / entry)).is_relative_to(root)))]
    try:
        # In a lost worktree inside the main checkout, git would answer for the main checkout.
        names = (names_without_git(there, held) if "_repository_root" in there
                 else uncommitted_paths(there, lambda: walked_files(repository_root(there))))
    except LoopExit:
        names = names_without_git(there, held)
    checkouts = project_checkouts(there)

    def unlisted(error: OSError) -> None:
        raise unlisted_folder(error, root)

    nested = nested_repositories(there, names, held, unlisted)
    inner: dict[str, str] = {}
    for name, old in nested.items():
        paths = uncommitted_below(there, name, old)
        if paths is None:
            paths = {f"{name}/{tail}": f"{old}/{tail}" for tail in files_below(root / name) | files_below(here / name)}
        inner |= paths
    left = set()
    for names_of_one in (names | inner).items():
        if root / names_of_one[0] in checkouts:
            continue
        whole = is_held_path(there, names_of_one, held)
        name = names_of_one[0].rstrip("/")
        if is_repository(root / name) and (not whole if name in nested else has_git(root / name)):
            continue  # `inner` names its uncommitted files, or it is another checkout of a repository that stands there
        places = [place / name for place in (root, here) for name in set(names_of_one)]
        tails = {tail for tail in set().union(*map(files_below, places))
                 if not all(is_missing(place / tail) for place in places)}
        for tail in tails or {"."}:
            pair = tuple(posixpath.normpath(posixpath.join(name, tail)) for name in names_of_one)
            if not pair[0].startswith(prefixes) and (whole or is_held_path(there, pair, held)):
                left |= {name for name in pair if not same_content(root / name, here / name)}
    if left:
        raise LoopExit(EXIT_USAGE, f"--here would leave held work behind. {state_text(root)} holds these paths "
                                   f"uncommitted, and here they are missing or differ: {', '.join(map(path_line, sorted(left)))}. "
                                   "No merge brings them: copy each one to the same place in this checkout, or delete it "
                                   "here when it was deleted there. Where this checkout has a newer version of a file, "
                                   "merge the two and put the result into both places. Then run the command again",
                       held_paths=sorted(left))


def path_line(rel: str) -> str:
    """A path on one printed line. A file name can hold a line break on Linux."""
    return _LINE_BREAK_RE.sub(" ", rel)


def dirty_baseline(config: dict) -> dict[str, str] | None:
    """Each dirty path with the digest of its bytes, or None when git cannot run."""
    try:
        dirty = uncommitted_paths(config)
    except LoopExit:
        return None
    prefixes = run_file_prefixes(config)
    return {rel: path_digest(config, rel) for rel in dirty if not rel.startswith(prefixes)}


def new_dirty_paths(config: dict, state: dict, *, held: list[str]) -> list[str]:
    """Dirty paths that are new since the baseline, or whose bytes changed since it.

    The run state files, the loop run files, the decision ledgers and the held paths never count, and
    neither does a nested repository whose only change is held work. Raises on a git failure.
    """
    baseline = state.get("git_baseline") or {}
    prefixes = run_file_prefixes(config)
    return [rel for rel, old in uncommitted_paths(config).items()
            if not rel.startswith(prefixes) and not is_held_path(config, (rel, old), held)
            and not in_baseline(config, baseline, rel) and not (held and only_held_work(config, (rel, old), held))]


def only_held_work(config: dict, names: tuple[str, str], held: list[str]) -> bool:
    """Whether a path of `git status` is a nested repository with uncommitted files that are all held.

    A submodule with another commit than the project records has one more change, so it is a no. A git
    failure is a no too.
    """
    if not is_repository(repository_root(config) / names[0].rstrip("/")):
        return False
    try:
        if not names[0].endswith("/") and names[0] in (  # git ends the name of an untracked repository with a slash
                uncommitted_paths(config, options=("--ignore-submodules=dirty",))):
            return False
        inner = work_below(config, *(name.rstrip("/") for name in names))
    except (LoopExit, GitUnavailable, OSError):
        return False
    return bool(inner) and all(is_held_path(config, pair, held) for pair in inner.items())


def work_below(config: dict, name: str, old: str) -> dict[str, str]:
    """`nested_paths` with the files of each repository inside `name` in place of that repository.

    One without an uncommitted file stands with its own name when it is untracked. Another checkout of the
    repository `name` is no change of it. Raises on a git failure.
    """
    place, found = repository_root(config) / name, {}
    inside = [(f"{name}/{part}", f"{old}/{part}", {}) for part in submodules(place)]
    for new, before in nested_paths(config, name, old).items():
        if not new.endswith("/"):
            found[new] = before
        elif not same_repository(place, repository_root(config) / new):
            inside.append((new.rstrip("/"), before.rstrip("/"), {new: before}))
    for new, before, without in inside:
        found |= work_below(config, new, before) or without
    return found


def in_baseline(config: dict, baseline: dict, rel: str) -> bool:
    """Whether the path stands in the baseline with the bytes that it has now.

    An older script looked for each file in a wrong place in two cases, and stored `absent` for it: in a
    project in a subfolder of its repository, and under a name that git had escaped, such as
    `caf\\303\\251.txt`. There `absent` counts as no change. The cost is small: in such a project, a file
    that was deleted at the baseline and comes back is not listed.
    """
    stored = baseline.get(rel)
    blind = repository_root(config) != Path(config["_project_root"]).resolve()
    if stored is None:
        escaped = "".join(_GIT_ESCAPES.get(byte) or (chr(byte) if 32 <= byte < 127 else f"\\{byte:03o}")
                          for byte in rel.encode("utf-8")).strip('"')  # that script cut the quotes off both ends
        stored, blind = baseline.get(escaped), blind or escaped != rel
    return stored == path_digest(config, rel) or (blind and stored == "absent")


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
    # git names each path from the repository root, and a project can be a folder below it. The planwise folder
    # can be a link that leads out of it, also to another drive.
    place, root = Path(config["_config_path"]).resolve(), repository_root(config)
    if not place.is_relative_to(root):
        return None
    own = place.relative_to(root).as_posix()
    return own if own in dirty and only_the_cap_changed(config, state, own) else None


def require_master(config: dict, state: dict) -> Path:
    """The run's Master Plan; a missing file is a stop, never a finished plan."""
    master = project_path(config, state["plan"])
    if not master.is_file():
        raise AutoRunStop(STOP_MASTER_PLAN_MISSING, f"Master Plan not found: {state['plan']}")
    return master


@contextlib.contextmanager
def double_folder_stop():
    """A plan with two folders or two files for one number is a stop: only a person knows which one counts."""
    try:
        yield
    except DoubleFolder as exc:
        raise AutoRunStop(STOP_PLAN_AWAITING_USER, str(exc)) from exc


@contextlib.contextmanager
def stop_as_refusal(**extra):
    """A stop as a refusal, for a call that writes nothing: --init has no run yet, and --resume only checks."""
    try:
        yield
    except AutoRunStop as stop:
        raise LoopExit(EXIT_USAGE, f"{stop.literal}: {stop.detail}", refusal=stop.literal, **extra) from stop


def open_session_lines(config: dict, master: Path, held: HeldState | None = None) -> list[str]:
    """`first_open_session` past the held sessions, with the stop for a double folder."""
    with double_folder_stop():
        return first_open_session(master, Path(config["_project_root"]), held=frozenset(held.sessions if held else ()))


def read_held(config: dict, master: Path) -> tuple[HeldState, list[str]]:
    """What the gates of the plan hold, and one line to print for each warning of that reading.

    A ledger that cannot be read raises, with exit code 2: it may hold a gate, so no caller goes on.
    """
    with double_folder_stop():
        held = held_state(master.parent, config)
    return held, list(held.warnings)


def holding_gates(held: HeldState) -> list[str]:
    """The id of each gate that holds work, once, in the order of their numbers."""
    return in_id_order(gate for gates in held.nodes.values() for gate in gates)


def open_gate_ids(config: dict, master: Path) -> list[str]:
    """The id of each open or rejected gate of the plan, also one whose work is all complete.

    A ledger that cannot be read raises, with exit code 2.
    """
    return in_id_order(record["id"] for record in waiting_gates(find_ledgers(config, master)))


def parked_problem(master: Path, session: str, held: HeldState) -> tuple[str, list[str], list[str]] | None:
    """Why the session cannot close PARKED, with its runnable and its waiting tasks, or None when it can.

    It can when no task can run or waits for one that can, and a gate holds an open task or the end
    of the session. `held.nodes` never holds a complete node.
    """
    with double_folder_stop():
        graph = load_graph(master.parent)
    try:
        tasks = runnable_tasks(graph, session, set(held.nodes))
    except KeyError:
        return f"the plan files hold no session {session}", [], []
    if tasks.runnable or tasks.waiting:
        return (f"{session} still has work that no gate holds: runnable {', '.join(tasks.runnable) or 'none'}; "
                f"waiting {', '.join(tasks.waiting) or 'none'}"), tasks.runnable, tasks.waiting
    if tasks.held or f"{session}-END" in held.nodes:
        return None
    return (f"every task of {session} is complete and no gate holds its end. Close the session with "
            "--outcome=COMPLETE"), [], []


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
    with stop_as_refusal():
        held, held_notes = read_held(config, master)
        resolved = open_session_lines(config, master, held)
    head = first_line(resolved)
    if head.startswith("NEXT_HELD:"):
        report = ledger_report(config, master)
        # The refusal is the last text line here. No run state exists, so no assumed answer does either.
        return print_refusal([*held_notes, *resolved[1:], *report.lines], STOP_PARKED_GATES, head,
                             gates=holding_gates(held), **report.values, assumed_items={})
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
        "git_baseline": {},
        "config_baseline": None,
        "history": [],
    }
    add_history(state, "init", head)
    try:
        take_baseline(config, state, path)
        record_checkout(config, state, path)
        save_state(path, state)
    except BaseException:
        # allocate_run_path claimed an empty file. Remove it, so --status never lists it as unreadable.
        with contextlib.suppress(OSError):
            remove_retrying(path)
        raise
    land_setting = get_auto_run_land(config)
    questions_setting = get_auto_run_questions(config)
    decisions_setting = get_auto_run_decisions(config)
    lines = [f"Auto run {run_id} for {plan}", *resolved, *held_notes, *warnings, *notes,
             f"Session cap: {'off' if cap is None else cap} ({cap_source})",
             f"Land at done: context.auto_run_land is {land_setting}",
             f"Unattended questions: {questions_setting}",
             f"Decisions: {decisions_setting}",
             "Plan size: " + ("not recorded" if size is None else
                              f"{size['sessions']} sessions, {size['tasks']} tasks, route {size['route']}"),
             marker(state, path)]
    emit(lines, {**base_payload(state, path), "next": head, "warnings": warnings, "settings_read": settings_read,
                 "notes": notes, "prompts_denied": bool(args.prompts_denied), "auto_run_land": land_setting,
                 "questions": questions_setting, "decisions": decisions_setting, "plan_size": size,
                 "session_cap": cap, "session_cap_source": cap_source})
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
    path, state = open_state(config, args.run, load_state)
    if state["phase"] == "done":
        # A finished run is the normal end, not a stop: exit 0 on the done marker, write nothing.
        waiting, values = waiting_report(config, state)
        emit([f"Run {state['run_id']} has ended: {state['plan']} is complete", *checkout_lines(config, state, path),
              *waiting, marker(state, path)],
             {**base_payload(state, path), "stop": (state.get("stop") or {}).get("reason"), **values})
        return EXIT_OK
    flag = "" if args.max_sessions is None else f" {SESSION_FLAG} {args.max_sessions}"
    check_checkout(config, state, path, repeat=f"auto_run.py --enter --run {state['run_id']}{flag}")
    check_run_gates(config, state, path)
    held_paths = held_paths_of(config, state)
    renewed = renew_baseline(config, state, path)
    record_checkout(config, state, path)
    decisions = get_auto_run_decisions(config)
    notes: list[str] = []
    # A run stopped during its backlog phase still holds the loop: reconcile it first.
    if state["phase"] == "backlog" or state["current"].get("loop_run"):
        dirty = new_dirty_paths(config, state, held=held_paths)
        cap_edit = cap_edit_path(config, state, path, dirty)
        if cap_edit:
            dirty.remove(cap_edit)
        if dirty:
            lines = [f"{REFUSE_UNCOMMITTED}: commit the backlog phase's changes, then run --enter again",
                     *map(path_line, dirty),
                     *held_path_lines(config, held_paths)]
            emit(lines, {**base_payload(state, path), "error": REFUSE_UNCOMMITTED, "paths": dirty})
            return EXIT_UNCOMMITTED
        try:
            notes = reconcile_loop(config, state)
        except LoopExit as exc:
            if renewed and "loop_state" in exc.extra:  # the loop has not ended, and it goes on from here
                # Without this save, the next --enter would take a later baseline and miss what the loop leaves.
                saved = load_state(path)
                keys = ("git_baseline", "baseline_checkout", "config_baseline")
                for key in keys:
                    saved.pop(key, None)
                saved.update((key, state[key]) for key in keys if key in state)
                save_state(path, saved)
            raise
        if cap_edit:
            notes.append(f"{cap_edit}: only the session cap changed, so the run leaves the change uncommitted")
    notes += held_path_lines(config, held_paths)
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
    plan_notes: list[str] = []  # what the held state and the resolver say; a stop prints them too

    try:
        blocking = [item for item, rec in state["items"].items() if rec.get("blocks_session") and not rec.get("closed")]
        if blocking:
            raise AutoRunStop(STOP_BLOCKING_ITEM_OPEN,
                              f"blocking item(s) {', '.join(blocking)} left open by the backlog loop", items=blocking)
        if state["counters"]["items_filed"] >= state["caps"]["max_items"] and state["caps"]["max_items"] > 0:
            raise AutoRunStop(STOP_ITEM_CAP, f"{state['counters']['items_filed']} items filed, cap "
                                             f"{state['caps']['max_items']}")
        if resuming:
            open_session_lines(config, project_path(config, state["plan"]))  # two folders stop a resume too
            return resume_attempt(state, path, open_session, notes, decisions=decisions, config=config)
        master = require_master(config, state)
        held, plan_notes = read_held(config, master)
        open_gates = open_gate_ids(config, master)
        resolved = open_session_lines(config, master, held)
        head = first_line(resolved)
        plan_notes += resolved[1:]
        notes += plan_notes
        # Before every other reading: a plan with held work is never a finished one.
        if head.startswith("NEXT_HELD:"):
            raise AutoRunStop(STOP_PARKED_GATES, head, gates=holding_gates(held))
        if head == "NEXT: none" or is_complete(master_status(master)):
            # A finished plan is the run's normal end, as in --boundary: phase done, exit 0.
            lines = [*notes, f"Decisions: {decisions}", end_plan_complete(state, "enter", open_gates=open_gates)]
            add_history(state, "enter", f"plan complete: {state['plan']}")
            land, land_lines = land_at_done(config, state)
            save_state(path, state)
            waiting, values = waiting_report(config, state)
            emit([*lines, *stop_summary(state, path, resume=False, config=config), *waiting, *land_lines,
                  marker(state, path)],
                 {**base_payload(state, path), "stop": state["stop"]["reason"],
                  "open_items": state["stop"]["open_items"], "land": land, "next": head,
                  "decisions": decisions, **values})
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
        stop.notes = plan_notes
        return refuse(state, path, "enter", stop, config=config)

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
    return finish_enter(state, path, session, notes, resume, decisions=decisions, config=config)


def resume_attempt(state: dict, path: Path, session: str, notes: list[str], *, decisions: str, config: dict) -> int:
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
    return finish_enter(state, path, session, notes, True, decisions=decisions, config=config)


def finish_enter(state: dict, path: Path, session: str, notes: list[str], resume: bool, *, decisions: str,
                 config: dict) -> int:
    """Save the entered attempt and print the new answers, its lines, the decisions setting, the Filing status and the
    JSON line. The answers are read before the save, so a ledger that cannot be read leaves the state file as it is.
    """
    new_answers, answers = answer_blocks(config, project_path(config, state["plan"]))
    note_gates(config, state)
    save_state(path, state)
    record = state["sessions"][session]
    current = state["current"]
    filing = "done" if filing_ran(state, session) else "pending"
    lines = [*notes, *new_answers, f"Orchestration: {current['orchestration']}", f"Owner token: {current['owner_token']}",
             f"Resume: {'yes' if resume else 'no'}", f"Attempt: {record['attempts']}",
             f"Decisions: {decisions}", f"Filing: {filing}"]
    # After filing the blocks are in the candidates file, and --boundary has yet to mark the rows.
    if filing == "pending":
        lines += loop_candidate_lines(state, session)
    emit(lines, {**base_payload(state, path), "session": session, "orchestration": current["orchestration"],
                 "owner_token": current["owner_token"], "resume": resume, "attempt": record["attempts"],
                 "backlog_snapshot": len(current.get("backlog_snapshot") or []), "filing": filing,
                 "decisions": decisions, "answers": answers})
    return EXIT_OK


def _opens(row: dict, session: str) -> bool:
    """An --enter row of the session: a new attempt or a resume."""
    detail = str(row.get("detail", ""))
    return row.get("event") == "enter" and detail.startswith((f"{session} attempt ", f"{session} resume attempt "))


def _closes(row: dict, session: str) -> bool:
    """A --boundary row that closes the session's attempt: COMPLETE, INCOMPLETE or PARKED, never CHECKPOINT."""
    detail = str(row.get("detail", ""))
    return row.get("event") == "boundary" and detail.startswith(
        tuple(f"{session} {outcome} " for outcome in CLOSING_OUTCOMES))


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


def close_counted(state: dict, session: str) -> bool:
    """True when an earlier --boundary of the open attempt already counted its close.

    A --boundary that stops on a failed loop start has already added the close to
    `sessions_closed` or `incomplete`, or to neither for PARKED, and recorded the items. Its stop
    row stays in the history after a resuming --enter clears the stop record, so the retry counts
    the close once.
    """
    opening = attempt_opening_row(state, session)
    if opening is None:
        return False
    return any(row.get("event") == "stop:boundary"
               and str(row.get("detail", "")).startswith(f"{STOP_LOOP_START_FAILED}: ")
               for row in state["history"][opening + 1:])


_COUNTED_AS_RE = re.compile(rf" \(counted ({'|'.join(CLOSING_OUTCOMES)})\)\Z")


def counted_as(state: dict, session: str) -> str | None:
    """The outcome that the open attempt's last counted close holds, or None.

    The stop row's detail ends "(counted COMPLETE)", "(counted INCOMPLETE)" or "(counted PARKED)".
    PARKED adds to no counter, so a retry with another outcome takes nothing back. A row written
    before the outcome was recorded has no such ending, and reads None: the retry then counts
    the close once and moves nothing. A retry that stops as the second INCOMPLETE has already
    moved the count, so its stop row reads INCOMPLETE.
    """
    opening = attempt_opening_row(state, session)
    if opening is None:
        return None
    for row in reversed(state["history"][opening + 1:]):
        detail = str(row.get("detail", ""))
        if row.get("event") != "stop:boundary":
            continue
        if detail.startswith(f"{STOP_INCOMPLETE_TWICE}: "):
            return "INCOMPLETE"
        if detail.startswith(f"{STOP_LOOP_START_FAILED}: "):
            found = _COUNTED_AS_RE.search(detail)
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
    path, state = open_state(config, args.run, load_state)
    record_checkout(config, state, path)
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
        return refuse(state, path, "admit", stop, config=config)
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
    try:
        done = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
    except OSError as error:
        raise AutoRunStop(STOP_LOOP_START_FAILED, f"backlog_loop.py --init could not start: {error}") from error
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
    path, state = open_state(config, args.run, load_state)
    record_checkout(config, state, path)
    if args.outcome is None:
        raise LoopExit(EXIT_USAGE, "--boundary needs --outcome=COMPLETE, --outcome=INCOMPLETE, --outcome=PARKED "
                                   "or --outcome=CHECKPOINT")
    session = state["current"].get("session")
    retry = state["phase"] == "stopped" and (state.get("stop") or {}).get("reason") in BOUNDARY_RETRY_STOPS
    # A closed attempt was counted already. A stop that a retry repairs leaves its attempt open.
    if not session or (state["phase"] != "run" and not retry) or not attempt_is_open(state, session):
        raise LoopExit(EXIT_USAGE, "--boundary needs an entered session in phase run: run --enter first")
    plan_notes: list[str] = []  # what the held state and the resolver say; a stop prints them too
    if args.outcome != "CHECKPOINT":
        # Before the first change of the state and the first side effect. An error after the answers were
        # written or the loop was started would leave no record of them.
        try:
            master = require_master(config, state)
            check_run_gates(config, state, path)  # a lost gate could end the plan and land its branch
            held, plan_notes = read_held(config, master)
            open_gates = open_gate_ids(config, master)
            open_session_lines(config, master, held)  # two folders stop the close, also without a ledger
            problem = parked_problem(master, session, held) if args.outcome == "PARKED" else None
        except AutoRunStop as stop:
            stop.notes = plan_notes
            return refuse(state, path, "boundary", stop, config=config)
        if problem is not None:
            message, runnable, waiting = problem
            return print_refusal(plan_notes, REFUSE_PARKED_CAN_RUN, message, runnable=runnable, waiting=waiting)
    # Only a failed loop start comes after the session and its items were counted. Read it from
    # the attempt's history, not from the stop record, which a resuming --enter clears.
    counted = close_counted(state, session)
    earlier = counted_as(state, session) if counted else None
    if retry:
        state["phase"], state["stop"], state["ended"] = "run", None, None
    record = state["sessions"][session]
    lines = [f"Closing session {session}: {state['current'].get('orchestration')}"]
    assumed: dict[str, list[str]] = {}
    not_assumed: dict[str, str] = {}

    if args.outcome == "CHECKPOINT":
        record["attempts"] = max(0, record["attempts"] - 1)
        record["outcome"] = "CHECKPOINT"
        add_history(state, "boundary", f"{session} CHECKPOINT")
        note_gates(config, state)
        save_state(path, state)
        emit([*lines, "Checkpoint: the same session resumes", marker(state, path)],
             {**base_payload(state, path), "session": session, "outcome": "CHECKPOINT", "filed": []})
        return EXIT_OK

    lines += plan_notes
    settled = False  # True once the close stands, and only the next session is left to resolve
    closing_row = None  # set once the close is counted and the answers are written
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
        # The counts agree, so every candidate of the file is settled, whatever stops this boundary below.
        # A row the session left out of the file stays untaken, and the next --enter prints it.
        for label in candidate_labels(args.candidates_file):
            row = loop_candidate_of(state, label)
            if row is not None and not row.get("taken_by"):
                row["taken_by"] = session
        unnamed = [item for item in filed
                   if session not in items[item].read_text(encoding="utf-8", errors="replace")]
        if unnamed:
            raise AutoRunStop(STOP_SOURCE_MISSING, f"filed item(s) {', '.join(unnamed)} do not name session {session}",
                              items=unnamed)
        repeats = []
        for block in facts:
            if block.get("DISPOSITION", "").split()[:1] != ["DUPLICATE"]:
                continue
            # The loop saw the fault beside the open item: no fix of that item failed.
            exempt = (RELEASE_REVIEW_LABEL, DECISION_OVERTURNED_LABEL)
            if block["LABEL"].startswith(exempt) or loop_candidate_of(state, block["LABEL"]):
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
        named = [item for item in filed if any(same_id(item, r) for r in refused)]
        if questions_setting == "assume" and any(item not in named for item in unanswered):
            # No script can map a label to its filed id, so the count decides. Nothing is written yet.
            refusals = refused_candidates(args.candidates_file, state, retired)
            if len(refusals) > len(named):
                raise LoopExit(EXIT_USAGE, f"--refused names {len(named)} filed id(s), and {len(refusals)} candidate(s) are "
                                           f"refused tool calls: {', '.join(refusals)}. Run --boundary again, and name "
                                           f"the filed id of each one in --refused. A retired candidate does not "
                                           f"count when it has the same label in the fact sheet")
        # A retry that names the outcome the earlier boundary counted adds 0. A retry that
        # names another outcome takes the earlier count back and counts its own. PARKED counts nothing.
        moved = earlier is not None and earlier != args.outcome
        if moved and earlier == "COMPLETE":
            state["counters"]["sessions_closed"] = max(0, state["counters"]["sessions_closed"] - 1)
        if moved and earlier == "INCOMPLETE":
            record["incomplete"] = max(0, record["incomplete"] - 1)
        adds = 0 if counted and not moved else 1
        # The second INCOMPLETE stops before the session's items are recorded, so no
        # item the loop never ran can block every resume.
        if args.outcome == "INCOMPLETE":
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

        closing_row = f"{session} {args.outcome} filed {len(filed)} retired {len(retired)}"
        loop_id = None
        if filed:
            try:
                loop_id, _loop_payload = start_loop(config, args, state, filed)
            except AutoRunStop as stop:
                # The stop row records the outcome this boundary counted, for the retry to read.
                if stop.literal == STOP_LOOP_START_FAILED:
                    stop.detail = f"{stop.detail} (counted {args.outcome})"
                raise
            if loop_id is None:
                lines.append(f"Loop: {LOOP_NO_ELIGIBLE} The filed items stay open.")
        if loop_id:
            record["loop_run"] = loop_id
            state["current"]["loop_run"] = loop_id
            for item_id in filed:
                state["items"][item_id]["loop_run"] = loop_id
            state["phase"] = "backlog"
            # The backlog phase is judged against the tree as it stood when the loop started.
            try:
                take_baseline(config, state, path)
            except OSError as error:  # a stop would hide the live loop, and the older baseline only names more paths
                lines.append(f"The baseline of the loop was not taken, so the older one counts: {error}")
            lines.append(f"Loop run {loop_id} started over {len(filed)} item(s)")
            next_line = None
        else:
            settled = True
            require_master(config, state)  # a file that vanished since the look above is no finished plan
            status = master_status(master)
            resolved = open_session_lines(config, master, held)
            next_line = first_line(resolved)
            plan_notes += resolved[1:]
            # Before every other reading: a plan with held work is never a finished one.
            if next_line.startswith("NEXT_HELD:"):
                raise AutoRunStop(STOP_PARKED_GATES, next_line, gates=holding_gates(held))
            if is_complete(status) or next_line == "NEXT: none":
                lines.append(end_plan_complete(state, "boundary", open_gates=open_gates))
            elif awaits_user(status):
                raise AutoRunStop(STOP_PLAN_AWAITING_USER, f"Master Plan status: {status}")
            elif next_line.startswith("NEXT_UNSCAFFOLDED:"):
                raise AutoRunStop(STOP_NEXT_UNSCAFFOLDED, next_line)
            else:
                lines += resolved
        state["current"]["next"] = next_line
    except AutoRunStop as stop:
        # The close was counted, so its row goes first and the next --enter does not open the session again.
        if settled:
            add_history(state, "boundary", closing_row)
        stop.notes = plan_notes
        return refuse(state, path, "boundary", stop, config=config)
    except OSError as error:
        if closing_row is None:
            raise  # nothing is written yet, so the same call can run again
        # Without this record nobody would learn which questions were answered.
        add_history(state, "boundary", closing_row)
        stop = AutoRunStop(STOP_OTHER, f"a file could not be read or written: {error}")
        stop.notes = plan_notes
        return refuse(state, path, "boundary", stop, config=config)

    add_history(state, "boundary", closing_row)
    land, land_lines = land_at_done(config, state) if state["phase"] == "done" else (None, [])
    note_gates(config, state)
    save_state(path, state)
    payload = {**base_payload(state, path), "session": session, "outcome": args.outcome, "filed": filed,
               "retired": retired, "candidates": candidates, "loop_run": loop_id, "next": next_line,
               "assumed": assumed, "not_assumed": not_assumed}
    if state["phase"] == "done":
        waiting, values = waiting_report(config, state)
        lines += [*stop_summary(state, path, resume=False, config=config), *waiting, *land_lines]
        payload.update(values, open_items=state["stop"]["open_items"], land=land)
    emit([*lines, marker(state, path)], payload)
    return EXIT_OK


def cmd_loop_candidate(args, config: dict) -> int:
    path, state = open_state(config, args.run, load_state)
    record_checkout(config, state, path)
    if state["phase"] != "backlog":
        raise LoopExit(EXIT_USAGE, "--loop-candidate applies in phase backlog only")
    if not args.label or args.kind not in ("bug", "error"):
        raise LoopExit(EXIT_USAGE, "--loop-candidate needs --label TEXT and --class bug|error")
    # A loop can meet one finding in each of its items. A finding that returns after it was filed is a new row,
    # because the fix may have failed: the preflight of the next session judges it.
    found = [one_line(value) for value in (args.label, args.kind, args.claim, args.source)]
    for label, row in unfiled_loop_candidates(state):
        if [one_line(row.get(key)) for key in ("label", "class", "claim", "source")] == found:
            emit([f"Already recorded: {label}"],
                 {**base_payload(state, path), "loop_candidates": len(state["loop_candidates"])})
            return EXIT_OK
    entry = {"at": now_iso(), "label": args.label, "class": args.kind, "claim": args.claim,
             "source": args.source, "loop_run": state["current"].get("loop_run")}
    state["loop_candidates"].append(entry)
    add_history(state, "loop-candidate", args.label)
    save_state(path, state)
    emit([f"Recorded loop candidate {len(state['loop_candidates'])}: {args.label}"],
         {**base_payload(state, path), "loop_candidates": len(state["loop_candidates"])})
    return EXIT_OK


def cmd_stop(args, config: dict) -> int:
    path, state = open_state(config, args.run, load_state)
    record_checkout(config, state, path)
    if args.reason is None:
        raise LoopExit(EXIT_USAGE, f"--stop needs --reason {'|'.join(MANUAL_STOP_REASONS)}")
    if state["phase"] in ("done", "stopped"):
        raise LoopExit(EXIT_USAGE, f"run {state['run_id']} has already ended (phase {state['phase']})")
    lines = write_stop(state, path, "stop", args.reason, args.detail or args.reason, config=config)
    waiting, values = waiting_report(config, state)
    emit([*lines, *waiting, marker(state, path)],
         {**base_payload(state, path), "stop": args.reason, "resume": resume_command(state), **values})
    return EXIT_OK


def cmd_resume(args, config: dict) -> int:
    """Put a stopped run back into a live phase. The next --enter does the work, or a --boundary while the
    attempt of the current session is still open.

    Every check runs before the first change, so a refusal leaves the state and the run file of the
    loop as they are. With `--here` the writes come in the order decision ledger, loop run file, state
    file here, deletion of the old state file.
    """
    path, state = open_state(config, args.run, load_state, here=args.here)
    run = state["run_id"]
    if state["phase"] != "stopped":
        raise LoopExit(EXIT_USAGE, f"run {run} is in phase {state['phase']}, not stopped: only a stopped run resumes",
                       phase=state["phase"], state=state_text(path))
    master = project_path(config, state["plan"])
    if not args.here:
        check_checkout(config, state, path, repeat=f"auto_run.py --resume --run {run}")
    elif not master.is_file():
        raise LoopExit(EXIT_USAGE, "--here needs the Master Plan of the run in this checkout: "
                                   f"{state_text(master)} does not exist")
    else:
        check_held_work(config, state, path)
    check_run_gates(config, state, path)
    phase, loop_path, copy_to = "run", None, None
    loop_id = state["current"].get("loop_run")
    if loop_id:
        if args.here:
            loop_path, copy_to = loop_run_for_here(config, Path(work_checkout(config, state, path)), loop_id)
        else:
            loop_path = state_file(Path(config["_backlog_dir"]) / LOOP_RUNS_DIRNAME, f"{loop_id}.json")
        phase = "backlog" if load_run(loop_path).get("ended") is None else "run"
    reason = (state.get("stop") or {}).get("reason")
    # A plan file that is gone is no reason to refuse: the next --enter stops on it.
    if reason == STOP_PARKED_GATES and master.is_file():
        with stop_as_refusal(run=run, state=state_text(path)):
            held, notes = read_held(config, master)
            resolved = open_session_lines(config, master, held)
        head = first_line(resolved)
        if head.startswith("NEXT_HELD:"):
            waiting, values = waiting_report(config, state)
            return print_refusal([*notes, *resolved[1:]], STOP_PARKED_GATES, head,
                                 after=[*checkout_lines(config, state, path), *waiting], run=run, state=state_text(path),
                                 gates=holding_gates(held), **values)
    brought = None
    if args.here:
        target = state_target_here(config, state, path) or path  # the last refusal of the move, before the first write
        brought = bring_ledger_here(config, master)
        renew_baseline(config, state, target, moved=worked_elsewhere(config, state, path))
        state["checkout"] = state_text(Path(config["_project_root"]))
    else:
        renew_baseline(config, state, path)
        record_checkout(config, state, path)
    state["phase"], state["stop"], state["ended"] = phase, None, None
    add_history(state, "resume", f"after stop {reason}")
    lines = [f"Run {run} resumes in phase {phase} after stop {reason}"]
    if brought is not None:
        lines.append(f"Decision ledger copied to {state_text(brought)}")
    if copy_to is not None:
        # The state still names the other checkout until the save, so a repeat after a failure copies again.
        copy_to.parent.mkdir(parents=True, exist_ok=True)
        write_text_atomic(copy_to, loop_path.read_bytes().decode("utf-8"))
        lines.append(f"Loop run file copied to {state_text(copy_to)}")
    place = move_state_here(config, state, path) if args.here else path
    if place == path:
        save_state(path, state)
    else:
        path = place
        lines.append(f"State file moved to {state_text(path)}")
    emit([*lines, marker(state, path)], {**base_payload(state, path), "resumed_from": reason})
    return EXIT_OK


def status_lines(config: dict, state: dict, path: Path, *, checkout: str) -> list[str]:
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
        f"Checkout: {checkout}",
    ]
    if state.get("stop"):
        lines.append(f"stop: {state['stop'].get('reason')}: {state['stop'].get('detail')}")
    return [line for line in lines if not line.startswith(MARKER_PREFIX)]


def cmd_status(args, config: dict) -> int:
    if args.run:
        path, state = open_state(config, args.run, load_state)
        checkout = work_checkout(config, state, path)
        emit(status_lines(config, state, path, checkout=checkout),
             {**base_payload(state, path), "checkout": checkout, "record": state})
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


def run_git(repo: Path, *args: str, text: bool = True, env: dict[str, str] | None = None,
            stdin: bytes | None = None) -> subprocess.CompletedProcess:
    """One git call in `repo`, with no credential prompt and a timeout. Without `text`, its output is bytes.

    `env` holds more variables of the environment. `stdin` goes with a call without `text`.
    Raises GitUnavailable when git cannot start or outlives GIT_TIMEOUT_SECONDS.
    """
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never", **(env or {})}
    try:
        return subprocess.run([*GIT_COMMAND, "-C", str(repo), *args], capture_output=True,
                              encoding="utf-8" if text else None, errors="replace" if text else None, check=False,
                              env=env, input=stdin, timeout=GIT_TIMEOUT_SECONDS)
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
    path, state = open_state(config, args.run, load_state)
    record_checkout(config, state, path)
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
    parser.add_argument("--resume", action="store_true",
                        help="Put a stopped run back into a live phase and print its marker.")
    parser.add_argument("--status", action="store_true", help="Print one run, or list every run.")
    parser.add_argument("--land", action="store_true",
                        help="At phase done: push the current branch onto origin's default branch, "
                             "fast-forward only.")
    parser.add_argument("--run", default=None, help="Run id (file stem) or path to the state file.")
    parser.add_argument("--here", action="store_true",
                        help="With --resume: the branch of the work is merged into this checkout, so the run moves "
                             "here, with its state file and its loop run file.")
    parser.add_argument("--plan", default=None, help="With --init: the Master Plan file.")
    parser.add_argument("--max-sessions", type=int, default=None, dest="max_sessions",
                        help="With --init or --enter: the session cap of this run. Without it, the run follows "
                             "context.auto_run_session_cap and context.auto_run_max_sessions.")
    parser.add_argument("--max-items", type=int, default=DEFAULT_MAX_ITEMS, dest="max_items",
                        help=f"With --init: the filed-item cap (default {DEFAULT_MAX_ITEMS}).")
    parser.add_argument("--prompts-denied", action="store_true", dest="prompts_denied",
                        help="With --init: the session offers no plan-mode tools, so its launch denies prompts.")
    parser.add_argument("--count", type=int, default=None, help="With --admit: the number of items to file.")
    parser.add_argument("--outcome", choices=list(OUTCOMES), default=None,
                        help="With --boundary: the outcome. PARKED closes a session in which only held tasks remain.")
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
                "give exactly one of --init, --enter, --admit, --boundary, --loop-candidate, --stop, --resume, "
                "--status, --land",
            )
        if args.here and actions != ["resume"]:
            raise LoopExit(EXIT_USAGE, "--here goes with --resume only")
        try:
            config = load_config(Path(__file__), config_path=args.config)
        except FileNotFoundError as exc:
            raise LoopExit(EXIT_USAGE, str(exc))
        handler = {
            "init": cmd_init, "enter": cmd_enter, "admit": cmd_admit, "boundary": cmd_boundary,
            "loop_candidate": cmd_loop_candidate, "stop": cmd_stop, "resume": cmd_resume, "status": cmd_status,
            "land": cmd_land,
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
