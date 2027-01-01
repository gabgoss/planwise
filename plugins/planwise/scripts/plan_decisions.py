#!/usr/bin/env python3
"""The decision ledger of an unattended plan run.

An unattended run settles a question by its own recommendation and records it here as an
assumed decision. A question that only the user can answer becomes a gate. The user reads
and answers both later. This script owns the ledger `{plans_dir}/Plan-Decisions/<PlanName>.json`,
one file per plan, and is its only writer.

  assume    record a settled question as an assumed decision
  park      record a question for the user as a gate, with the work that it blocks
  list      print the records and the answers; writes nothing
  answer    record the user's answer to one record, or confirm several decisions with --keep
  apply     record where an answer took effect; the status stays as it is
  withdraw  take a record back, with the reason
  runnable  sort the tasks of one session by what the open gates hold; writes nothing

Each subcommand prints short human lines and then ONE final line that is a single-line JSON
object. `list --json` and `runnable --json` print the JSON line alone.

`--plan` takes a plan name (the name of the plan folder), the path of a Master Plan, a run id,
a chain id, or the path of a ledger file.

The search for a ledger, a run id or a chain id covers this checkout, its main checkout and each
linked worktree. An id that names two plans is refused. Two copies of one ledger are compared by
their history: a copy whose history starts with the whole history of the other one replaces it.
When each copy has rows that the other one lacks, both are listed and every write is refused.

`list` without `--plan` names each ledger with an open gate, an unreviewed decision or an answer that
is not applied. `--open` prints only the open gates and the unreviewed decisions. Both can leave out a
rejected gate, which still holds its work. Each ledger with such a gate gets one `note:` line, which is
also in `notes`.

A gate holds work while it is `open` or `rejected`: the work in its `blocks`, and everything that
stands behind that work in the plan files. `dependents` is that list as `park` computed it, the
ends of sessions (`PNT-S01-02-END`) included. An entry of `blocks` that names nothing in the plan
holds the whole plan. `park` refuses such an entry when the plan is built. Before that, it takes each
entry that has the form of a task id or a session id, and refuses any other text.

`park --lost-gate` is for a person who asks a question again after the ledger was lost, while the plan no
longer holds the work in its `blocks`. It takes such an entry of a built plan too, when it has the form of an
id. The open gate then holds all open work of the plan, and the user's `answer` releases it. So the flag alone
releases nothing, and the record keeps the question, the blocks and the answer.

An overturned decision affects the work in its `used_by` and everything behind it. `answer` and
`list` read that work from the plan files of every checkout, and the ledger never stores it. An
entry of `used_by` that names nothing in any of them gets a warning, which is also in `notes`.

A record has an id `D1`, `D2` and so on, and no id is used twice. An assumed decision is
`assumed`, `confirmed`, `overturned`, `stale` or `withdrawn`. A gate is `open`, `answered`,
`rejected` or `withdrawn`. The history gets one row for each changed record, and no row is ever
changed or removed. The row of an answer holds its full text.

An answer holds its date, its text and `letter`, the choice given with `--letter`, or null. An
overturned decision makes the decisions that rest on it `stale`, through every level. A gate, an
applied decision and a decision that is overturned itself keep their status, and `answer` names them
under `keeps_status`. The user's answer to an overturned one thus stays due until `apply`.

`assume` and `park` write only while `context.auto_run_decisions` in config.yaml reads `recommend`,
as an absent key does. With `stop` or an unknown value they refuse, and the run stops at a critical
question. The other subcommands never read the key, so a gate that was parked before still holds its
work.

`assume` refuses a record with a gate class and a record of a refused tool call. Such a question
belongs to the user, so it goes to `park`. A new record may rest on an overturned or a withdrawn one,
and then one `note:` line, which is also in `notes`, names each of them in `based_on`.

Each write takes one lock, the one of the place where its ledger stands, and holds it from a second
search to the save. When that search finds the ledger in another place, the write starts again there.
The real path of the `Plan-Decisions` folder, with every link resolved, gives the place, so two
repositories that link to one folder wait for each other. The file is `planwise-decisions-<PlanName>.lock`
in the `.git` folder of the main checkout that holds the real folder, and so all checkouts of a repository
share it. Without a main checkout (a submodule, a bare repository or no git at all) it is
`<PlanName>.json.lock` beside the ledger. Each write removes the file again. A file that a crash left
behind is open to every user. On a network mount, a file that this user may only read cannot be locked,
and the refusal says so.

`--resume --here` of a run and of a chain calls `bring_ledger_here`. When the furthest copy lies in another linked
worktree, it copies that one to this checkout under the same lock. The old worktree can then go away, and the copy
there stays until it does. A furthest copy in an ordinary checkout stays there, and no copy is made.

One case stays open, when a checkout links its plans to a place outside the repository. Two checkouts
that have no ledger yet, or two equal copies, can then write in both places at the same moment. The
copies read as diverged after that, so both are listed and every write is refused.

A link to a folder is followed. A link that leads nowhere on the way to a ledger hides its records, and a
ledger file that is itself a link would be replaced by a save, so each one is a copy that cannot be read.
One dead link is no such copy: a relative link of a linked worktree whose same text resolves in another
checkout. The worktree only sits at another depth, so it is left out, and one `note:` line, which is also
in `notes`, names it.

Exit codes: 0 done; 1 a refusal or a usage error, and nothing was written; 2 a copy of the ledger
cannot be read, and the file keeps its bytes. `list` prints what it can read before it exits 2.
"""

import argparse
import contextlib
import errno
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import NamedTuple

try:
    import yaml

    HAS_YAML = True
except ImportError:  # the script runs without PyYAML, as config_loader does
    HAS_YAML = False

# Import shared helpers from the sibling scripts
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__
from atomic_replace import remove_retrying, write_text_atomic
from backlog_loop import LoopExit, emit, now_iso, state_text
from backlog_questions import QuestionError, validate_answer_text
from config_loader import get_auto_run_decisions, load_config
from constants import PLAN_BUILD_DIRNAME, PLAN_DECISIONS_DIRNAME
from file_lock import NO_LOCKS, try_lock
from install_check import linked_worktrees, main_checkout_root
from parse_plans import EXEC_DIR_PREFIX, META_DIR_PREFIX
from plan_copies import DoubleFolder
from plan_dependencies import (
    PlanGraph,
    held_closure,
    held_sessions,
    load_graph,
    runnable_tasks,
)

SCHEMA_VERSION = 1
EXIT_OK = 0
EXIT_REFUSED = 1
EXIT_LEDGER = 2

# The classes of a question that only the user can answer:
#   money           it spends money
#   person-act      only a person can do the act
#   person-fact     only the user holds the fact
#   permission      a refused tool call, a credential or a grant
#   irreversible    it deletes or overwrites user data
#   accept-failure  it waives or changes a requirement
GATE_CLASSES = ("money", "person-act", "person-fact", "permission", "irreversible", "accept-failure")
PERMISSION = "permission"

ASSUMED = "assumed"
GATE = "gate"
STATUSES = {
    ASSUMED: ("assumed", "confirmed", "overturned", "stale", "withdrawn"),
    GATE: ("open", "answered", "rejected", "withdrawn"),
}
UNREVIEWED = ("assumed", "stale")
# The statuses whose answer changes work, so it stays due until it is applied.
ANSWER_DUE = ("answered", "overturned", "rejected")
CLOSED = ("answered", "rejected", "withdrawn")
# The statuses of a gate that holds work. A rejected gate holds it until `withdraw`.
HOLDING = ("open", "rejected")

BLOCK_SESSION_END = "session end"
BLOCK_PLAN = "plan"

NOT_STARTED = "not_started"
IN_PROGRESS = "in_progress"
COMPLETE = "complete"
GROUPS = (NOT_STARTED, IN_PROGRESS, COMPLETE)  # of the work that an overturned decision affects

LOCK_WAIT = 5.0  # seconds a writer waits for another one
LOCK_PAUSE = 0.05  # seconds between two tries
READ_WAIT = 0.5  # seconds a read waits while Windows replaces the file or removes its folder
LOCK_PREFIX = "planwise-decisions-"  # of the lock file in the git folder

_NONE = type(None)
LEDGER_KEYS = {"schema_version": int, "plan": str, "created": str, "records": list, "history": list}
# The keys of a record, in the order they are written, and the types of each value.
RECORD_KEYS = {
    "id": (str,),
    "kind": (str,),
    "status": (str,),
    "gate_class": (str, _NONE),
    "question": (str,),
    "choices": (list,),
    "recommended": (str, _NONE),
    "reason": (str, _NONE),
    "evidence": (str, _NONE),
    "context": (str, _NONE),
    "effect": (str, _NONE),
    "source": (dict, _NONE),
    "used_by": (list,),
    "blocks": (list,),
    "dependents": (list,),
    "held_paths": (list,),
    "based_on": (list,),
    "answer": (dict, _NONE),
    "applied": (dict, _NONE),
    "reason_withdrawn": (str, _NONE),
    "at": (str,),
}
TEXT_LISTS = ("used_by", "blocks", "dependents", "held_paths", "based_on")

COMMON_FILE_KEYS = ("question", "choices", "recommended", "reason", "evidence", "context", "effect", "source",
                    "based_on", "used_by", "refused_tool_call")
GATE_FILE_KEYS = ("gate_class", "blocks", "held_paths")
SOURCE_KEYS = ("run", "where", "task")

_ID_RE = re.compile(r"D[1-9][0-9]*")
_RUN_ID_RE = re.compile(r"[0-9]{8}-[0-9]{6}(?:-[0-9]+)?")
# The form of a session id, for a plan that is not built. A task id adds its step. The plan reader takes any
# abbreviation that a file name can hold. Here a space or a list sign in it marks free text.
_SESSION_ID_RE = re.compile(r"\w[^\s,;/\\]*-S\d+-\d+")
# A character that no file name holds on Windows. A colon would name a hidden stream of a file.
_NAME_REFUSED_RE = re.compile(r'[<>:"|?*\x00-\x1f]')
_MASTER_SUFFIX = "-Master-Plan.md"
_NESTED_PREFIXES = (META_DIR_PREFIX, EXEC_DIR_PREFIX)
_TASK_NUMBERS_RE = re.compile(r"-S([0-9]+)-([0-9]+)-([0-9]+)([A-Za-z]?)\Z")
_NOT_STARTED_RE = re.compile(r"[^A-Z0-9]*(?:PENDING|NOT[\s_-]*STARTED)\b")


def _refuse(message: str) -> LoopExit:
    return LoopExit(EXIT_REFUSED, message)


class LedgerError(LoopExit):
    """A copy of a ledger that cannot be read. Its gates are unknown, so no caller may go on as if
    the copy were empty."""

    def __init__(self, path: Path, reason: str):
        super().__init__(EXIT_LEDGER, f"the ledger cannot be read: {state_text(path)}: {reason}")
        self.path, self.reason = path, reason


def _one_line(text) -> str:
    return " ".join(str(text).split())


# ---------------------------------------------------------------------------
# Reading JSON
# ---------------------------------------------------------------------------


class BadJson(ValueError):
    """The text is no single JSON object that this script can use."""


def _no_double_key(pairs: list) -> dict:
    found = dict(pairs)
    if len(found) != len(pairs):
        names = [name for name, _ in pairs]
        raise BadJson(f"the key {next(name for name in names if names.count(name) > 1)} stands twice")
    return found


def parse_object(data: bytes) -> dict:
    """The one JSON object in `data`. Raises ValueError for anything else, and for a text that
    cannot be written as UTF-8 again."""
    try:
        found = json.loads(data.decode("utf-8-sig"), object_pairs_hook=_no_double_key)
    except RecursionError:
        raise BadJson("the JSON is nested too deep") from None
    if not isinstance(found, dict):
        raise BadJson("it holds no JSON object")
    json.dumps(found, ensure_ascii=False).encode("utf-8")
    return found


def read_input(name: str, flag: str) -> bytes:
    """The bytes of the file `name`, or of standard input for `-`."""
    if name == "-":
        return sys.stdin.buffer.read()
    try:
        return Path(name).read_bytes()
    except OSError as exc:
        raise _refuse(f"{flag} cannot be read: {exc}") from exc


# ---------------------------------------------------------------------------
# Finding the ledger
# ---------------------------------------------------------------------------


class Checkout(NamedTuple):
    """One working copy of the repository. `project` is None when nothing names the project folder."""

    root: Path
    project: "Path | None"
    plans: Path


class Ledger(NamedTuple):
    """One copy of a ledger. `plan` is the plan name that its file name gives, and `checkout` is the
    root folder of the checkout that holds it."""

    plan: str
    path: Path
    checkout: Path
    data: dict


def _same_path_key(path: Path) -> str:
    return os.path.normcase(os.path.realpath(path))


def _git_roots(plans: Path) -> "tuple[Path | None, Path | None]":
    """The root of the checkout that holds `plans`, and the root of its main checkout, by file reads
    only. Outside git both are None. A submodule and a bare repository have no main checkout."""
    base = next((folder for folder in (plans, *plans.parents) if (folder / ".git").exists()), None)
    if base is None:
        return None, None
    return base, base if (base / ".git").is_dir() else main_checkout_root(base)


def _checkouts(config: dict) -> "list[Checkout]":
    """This checkout, its main checkout and each linked worktree, each one once, by file reads only.
    Outside git, and beside a bare repository, this checkout is the only one."""
    plans = Path(os.path.abspath(config["_plans_dir"]))
    project = Path(os.path.abspath(config["_project_root"])) if config["_project_root"] else None
    base, main = _git_roots(plans)
    found = [Checkout(base or project or plans, project, plans)]
    if main is None:
        return found
    seen = {_same_path_key(plans)}
    below = project.relative_to(base) if project and project.is_relative_to(base) else None
    for root in (main, *linked_worktrees(main)):
        twin = root / plans.relative_to(base)
        if _same_path_key(twin) not in seen:
            seen.add(_same_path_key(twin))
            found.append(Checkout(root, None if below is None else root / below, twin))
    return found


def _read_retrying(read, path: Path):
    """`read(path)`, tried again until `READ_WAIT` ends while it raises `PermissionError`. Windows
    refuses a read for a moment while another process replaces the file or removes the folder."""
    deadline = time.monotonic() + READ_WAIT
    while True:
        try:
            return read(path)
        except PermissionError:
            if time.monotonic() >= deadline:
                raise
        time.sleep(LOCK_PAUSE)


def _link_text(place: Path) -> "str | None":
    """The target that a symbolic link or a junction names, from the entry itself. None for no link."""
    try:
        return os.readlink(place)
    except (OSError, ValueError):  # ValueError: a Windows entry of another kind
        return None


def _is_link(place: Path) -> bool:
    return _link_text(place) is not None


def _check_links(folder: Path) -> None:
    """Refuse a ledger folder behind a link that leads nowhere: its records are somewhere else."""
    for place in filter(_is_link, (folder, *folder.parents)):
        try:
            _read_retrying(os.stat, place)
        except OSError as exc:
            raise LedgerError(folder, f"the link {state_text(place)} leads nowhere: {_one_line(exc)}") from exc


def _is_gone(place: Path) -> bool:
    """True when nothing stands there. A place that this user may not look at is not gone."""
    try:
        os.stat(place)
    except FileNotFoundError:
        return True
    except OSError:
        return False
    return False


def _misplaced_link(checkout: Checkout) -> "Path | None":
    """The dead link that leaves a linked worktree out of the search, else None. Its text is relative,
    and the same text at the same place of another checkout resolves. A committed link does this in a
    worktree at another depth, so the text makes it dead and no ledger is missing."""
    base, main = _git_roots(checkout.plans)
    if main is None or base == main:
        return None
    folder = checkout.plans / PLAN_DECISIONS_DIRNAME
    for place in (folder, *folder.parents):
        if place == base:
            break
        text = _link_text(place)
        if text is None or os.path.isabs(text) or not _is_gone(place):
            continue
        twins = [root / place.relative_to(base) for root in (main, *linked_worktrees(main))]
        if any(_link_text(twin) == text and os.path.exists(twin) for twin in twins):
            return place
    return None


def _link_notes(config: dict) -> "list[str]":
    """One note for each worktree that `find_ledgers` leaves out."""
    return [f"note: the worktree {state_text(checkout.root)} is left out: its link {state_text(place)} leads nowhere "
            "from there, and the same link text resolves in another checkout"
            for checkout in _checkouts(config) if (place := _misplaced_link(checkout))]


def _ledger_names(folder: Path) -> "list[str]":
    try:
        return [name for name in _read_retrying(os.listdir, folder) if name.endswith(".json")]
    except (FileNotFoundError, NotADirectoryError):
        return []
    except OSError as exc:
        raise LedgerError(folder, _one_line(exc)) from exc


def _newest(copies: "list[Ledger]") -> "list[Ledger]":
    """The copies that no other copy replaces. A copy is replaced by one whose history goes on from
    its own, and by an earlier one with the same history. Two results mean diverged copies."""
    rows = [copy.data["history"] for copy in copies]
    return [copy for place, copy in enumerate(copies) if not any(
        other[:len(rows[place])] == rows[place] and (len(other) > len(rows[place]) or number < place)
        for number, other in enumerate(rows) if number != place)]


def find_ledgers(config: dict, plan=None, *, unreadable: "list | None" = None) -> "list[Ledger]":
    """The ledgers of one plan, or of every plan, over every checkout of the repository.

    `plan` is a plan name, or the path of a Master Plan as a `Path` or as a text. A text is a path only when it
    ends in the file name of a Master Plan, because the folder of a plan can have a name such as `Notes.md`.
    A plan with no ledger gives an empty list. Two entries for one plan are diverged copies.

    A copy that cannot be read raises `LedgerError`, which has exit code 2, because its gates are
    unknown. A caller that passes a list as `unreadable` gets `(path, reason)` there instead, and
    the other copies as the result. A worktree that `_misplaced_link` names is left out, and
    `_link_notes` gives the note for it."""
    wanted = None
    if plan is not None:
        is_path = isinstance(plan, Path) or plan.endswith(_MASTER_SUFFIX)
        wanted = f"{_given_path(config, str(plan)).resolve().parent.name if is_path else _checked_name(plan)}.json"
    copies: dict[str, list[Ledger]] = {}
    for checkout in _checkouts(config):
        folder = checkout.plans / PLAN_DECISIONS_DIRNAME
        if _misplaced_link(checkout):
            continue
        try:
            _check_links(folder)
            names = [wanted] if wanted else _ledger_names(folder)
        except LedgerError as exc:
            if unreadable is None:
                raise
            unreadable.append((exc.path, exc.reason))
            continue
        for name in names:
            try:
                data = read_ledger(folder / name)
            except LedgerError as exc:
                if unreadable is None:
                    raise
                unreadable.append((exc.path, exc.reason))
                continue
            if data is not None:
                copies.setdefault(name, []).append(Ledger(name[:-5], folder / name, checkout.root, data))
    return [copy for name in sorted(copies) for copy in _newest(copies[name])]


def _diverged(copies: "list[Ledger]") -> str:
    places = " and ".join(state_text(copy.path) for copy in copies)
    return f"the copies of the ledger {copies[0].plan} have diverged: {places}"


def _only_copy(copies: "list[Ledger]") -> "Ledger | None":
    """The one ledger that a write can go on from, or None. Diverged copies are refused, because a write would have to choose."""
    if len(copies) > 1:
        raise _refuse(f"{_diverged(copies)}. Nothing was written. Each copy has a change that the other one lacks, "
                      "so move all but one of them away first")
    return copies[0] if copies else None


def _run_files(config: dict, run: str) -> "list[tuple[str, Path]]":
    """The state files that a run id or a chain id names in any checkout, each with its kind. The
    files of this checkout come first."""
    # These two scripts may import this one, so an import at the top could go in a circle.
    from auto_run import RUNS_DIRNAME
    from plan_chain import CHAINS_DIRNAME

    places = [(kind, checkout.plans / folder / f"{run}.json") for checkout in _checkouts(config)
              for kind, folder in (("run", RUNS_DIRNAME), ("chain", CHAINS_DIRNAME))]
    return [(kind, path) for kind, path in places if path.is_file()]


def _named_plan(kind: str, path: Path) -> "str | None":
    """The plan that a state file names. The folder of its Master Plan gives the name. A chain that has
    recorded no Master Plan yet can hold the name alone."""
    try:
        data = parse_object(_read_retrying(Path.read_bytes, path))
    except (OSError, ValueError) as exc:
        raise _refuse(f"the state file of the {kind} {path.stem} cannot be read: {_one_line(exc)}") from exc
    name = "".join(str(data.get("plan") or "").replace("\\", "/").split("/")[-2:-1])
    if kind == "chain" and not name:
        name = data.get("plan_name")
    return name if isinstance(name, str) and name else None


def _target_of_id(config: dict, run: str) -> "Target":
    """The plan of a run id or a chain id. Two of them that started in one second share an id."""
    files = _run_files(config, run)
    if not files:
        raise _refuse(f"--plan {run}: no run and no chain has this id")
    named = [(name, path) for kind, path in files if (name := _named_plan(kind, path))]
    if not named:
        raise _refuse(f"the {files[0][0]} {run} names no plan yet, so pass the plan name")
    if len({name for name, _ in named}) > 1:
        both = " and ".join(f"{name} ({state_text(path)})" for name, path in named)
        raise _refuse(f"the id {run} names more than one plan, so pass the plan name: {both}")
    name, path = named[0]
    return Target(config, _checked_name(name), beside=_beside(path))


def _beside(state_path: Path) -> Path:
    return state_path.parent.parent / PLAN_DECISIONS_DIRNAME


def _is_folder_name(name: str) -> bool:
    """True when a folder can have this name on every platform."""
    bad = name in ("", ".", "..") or name != name.strip() or name.endswith(".") or _NAME_REFUSED_RE.search(name)
    return not (bad or "/" in name or "\\" in name)


def is_plan_name(name: str) -> bool:
    """True when a folder can have this name on every platform, and `--plan` takes it as a name.

    `resolve_plan` reads a name that ends in `.md` or `.json` as a path, and one of the form of a run id as that id.
    """
    return _is_folder_name(name) and not name.lower().endswith((".md", ".json")) and not _RUN_ID_RE.fullmatch(name)


def _checked_name(name: str) -> str:
    """The name of a plan or of its existing folder. It checks the characters only, because a path can lead to any folder."""
    if not _is_folder_name(name):
        raise _refuse(f"--plan {name!r} is no plan name. Pass the name of the plan folder, the path of a Master Plan, "
                      "a run id, a chain id or the path of a ledger file")
    return name


def _given_path(config: dict, text: str) -> Path:
    """The path as typed: absolute, or relative to the project root, or to the working folder."""
    in_project = Path(config["_project_root"]) / text  # an absolute text replaces the root
    return in_project if in_project.exists() else Path(text).absolute()


def _lock_place(folder: Path, plan: str) -> Path:
    """The lock file for the ledger of `plan` in the `Plan-Decisions` folder `folder`. It depends on the
    real folder alone, so every process that can write this ledger gets this file, by any path."""
    real = Path(os.path.realpath(folder))
    _, main = _git_roots(real)
    return real / f"{plan}.json.lock" if main is None else main / ".git" / f"{LOCK_PREFIX}{plan}.lock"


class Target:
    """What `--plan` names: the plan, the config of its repository, and the folder `beside` for a
    ledger that no checkout holds yet."""

    def __init__(self, config: dict, plan: str, beside: "Path | None" = None, notes=()):
        self.config, self.plan, self.beside, self.notes = config, plan, beside, list(notes)
        folders = _plan_folders(Path(config["_plans_dir"]), plan)
        if len(folders) > 1:
            self.notes.append(f"warning: {_two_folders(plan, folders)}")

    def path(self, run: "str | None" = None) -> Path:
        """The ledger file that a write goes to. `run` is the run or the chain that a new record
        names as its source. Diverged copies are refused, because a write would have to choose.
        Another writer can make or extend a copy at any time, so only an answer inside the lock counts."""
        found = _only_copy(find_ledgers(self.config, self.plan))
        beside = found.path.parent if found else self.beside
        if beside is None and run and _RUN_ID_RE.fullmatch(run):
            beside = next((_beside(path) for _, path in _run_files(self.config, run)), None)
        if beside is None:
            beside = _checkouts(self.config)[0].plans / PLAN_DECISIONS_DIRNAME
        _check_links(beside)  # a first ledger must not land behind the dead link of a worktree that is left out
        return beside / f"{self.plan}.json"

    def note_checkout(self, path: Path) -> None:
        """Add a note when the ledger at `path` stands in another checkout."""
        own, *others = _checkouts(self.config)
        place = _same_path_key(path.parent)
        if place == _same_path_key(own.plans / PLAN_DECISIONS_DIRNAME):
            others = []  # a folder that this checkout shares by a link is no other place
        self.notes += [f"note: the ledger stands in another checkout: {state_text(other.root)}" for other in others
                       if _same_path_key(other.plans / PLAN_DECISIONS_DIRNAME) == place]


def resolve_plan(config: dict, text: str) -> Target:
    """Read one of the five forms of `--plan`."""
    if text.lower().endswith(".json") and not _RUN_ID_RE.fullmatch(text[:-5]):
        path = _given_path(config, text)
        folder = path.parent
        if folder.name != PLAN_DECISIONS_DIRNAME or not folder.parent.is_dir():
            raise _refuse(f"--plan {text} is no ledger file: a ledger stands in a {PLAN_DECISIONS_DIRNAME} folder")
        if _same_path_key(folder.parent) not in [_same_path_key(checkout.plans) for checkout in _checkouts(config)]:
            # A ledger of another repository: its plans and its checkouts count, not the ones here.
            config = {**config, "_plans_dir": folder.parent, "_project_root": None}
        return Target(config, _checked_name(path.stem), beside=folder)
    if text.lower().endswith(".md"):
        path = _given_path(config, text)
        if not path.name.endswith(_MASTER_SUFFIX) or not path.is_file():
            raise _refuse(f"--plan {text} is no Master Plan file")
        return Target(config, _checked_name(path.resolve().parent.name))
    run = text[:-5] if text.lower().endswith(".json") else text
    if _RUN_ID_RE.fullmatch(run):
        return _target_of_id(config, run)
    name = _checked_name(text)
    notes = []
    if not _plan_folders(Path(config["_plans_dir"]), name):
        notes.append(f"note: no plan folder has the name {name} in {state_text(Path(config['_plans_dir']))}")
    return Target(config, name, notes=notes)


# ---------------------------------------------------------------------------
# The plan files: what a gate holds, and what an overturned decision affects
# ---------------------------------------------------------------------------


class HeldState(NamedTuple):
    """What the gates of a plan hold: node id to the ids of its gates, the `(sprint, session)` pairs
    that are held as a whole, and what could not be read."""

    nodes: "dict[str, list[str]]"
    sessions: "list[tuple[int, int]]"
    warnings: "list[str]"


class PlanReading(NamedTuple):
    """The graphs of one plan, one for each checkout that holds it, and the plan folders that could
    not be read."""

    graphs: "list[PlanGraph]"
    unread: "list[dict]"


def _plan_folders(plans: Path, plan: str) -> "list[Path]":
    """Each entry that has the name of the plan. A Meta plan and the plan that it scaffolds stand inside
    the folder of their plan, so two plans can each hold one of the same name."""
    places = [plans / plan]
    if plan.lower().startswith(tuple(prefix.lower() for prefix in _NESTED_PREFIXES)):
        with contextlib.suppress(FileNotFoundError, NotADirectoryError):
            places += [plans / name / plan for name in sorted(os.listdir(plans)) if name != PLAN_BUILD_DIRNAME]
    return [place for place in places if os.path.lexists(place)]


def _two_folders(plan: str, folders: "list[Path]") -> str:
    return (f"two plan folders have the name {plan}, so nobody can tell which one its ledger means: "
            f"{' and '.join(map(state_text, folders))}")


def _graph(folder: Path, project: "Path | None") -> "PlanGraph | None":
    """The graph of the plan in `folder`, or None when it is not built: the folder is absent or holds
    no Orchestration. Raises OSError for a folder that cannot be read."""
    try:
        os.listdir(folder)
    except FileNotFoundError:
        return None
    if next(folder.glob("Sprint-*/Session-*/*-Orchestration.md"), None) is None:
        return None
    return load_graph(folder, project_root=project)


def _own_graph(config: dict, plan: str, folder: "Path | None" = None) -> "PlanGraph | None":
    """The graph of the plan in this checkout. Refuses when two plan folders here have its name,
    because nobody can tell which one the ledger means."""
    own = _checkouts(config)[0]
    try:
        found = _plan_folders(own.plans, plan)
        if len(found) > 1:
            raise _refuse(_two_folders(plan, found))
        folder = folder or next(iter(found), None)
        return None if folder is None else _graph(folder, own.project)
    except OSError as exc:
        raise _refuse(f"the plan {plan} cannot be read: {_one_line(exc)}") from exc


def _nodes_of(graph: PlanGraph, name: str) -> "list[str]":
    """The nodes that a task id or a session id names: the task, or each task of the session and its end."""
    return [node.id for node in graph.nodes.values()
            if node.session == name or (node.id == name and node.kind == "task")]


def unknown_blocks(graph: PlanGraph, record: dict) -> "list[str]":
    """The entries of the record's `blocks` that name nothing in the plan, in their order. `plan` always
    names something. `session end` does when `source.where` names a session of the plan."""
    sessions = {node.session for node in graph.nodes.values()}

    def is_known(block: str) -> bool:
        if block == BLOCK_SESSION_END:
            return (record["source"] or {}).get("where") in sessions
        return block == BLOCK_PLAN or bool(_nodes_of(graph, block))

    return [block for block in record["blocks"] if not is_known(block)]


def _unknown_text(unknown: "list[str]", record: dict) -> str:
    where = (record["source"] or {}).get("where")
    return ", ".join(f"{block} (source.where is {where})" if block == BLOCK_SESSION_END else block for block in unknown)


def _held_by(graph: PlanGraph, record: dict, whole: bool = False) -> "list[str]":
    """The nodes that one gate holds, in plan order. `whole` makes it hold every open node."""
    blocks = record["blocks"]
    if whole or BLOCK_PLAN in blocks:
        starts = [node.id for node in graph.nodes.values() if not node.complete]
    else:
        starts = [nid for block in blocks if block != BLOCK_SESSION_END for nid in _nodes_of(graph, block)]
        if BLOCK_SESSION_END in blocks:
            where = record["source"]["where"]
            starts += [node.id for node in graph.nodes.values() if node.session == where and node.kind == "end"]
    held = held_closure(graph, starts, paths=record["held_paths"])
    return [nid for nid in graph.nodes if nid in held]


def is_holding(record: dict) -> bool:
    """A gate that still holds work. `apply` changes nothing here."""
    return record["kind"] == GATE and record["status"] in HOLDING and bool(record["blocks"])


def _hold(graph: "PlanGraph | None", ledgers: "list[Ledger]") -> HeldState:
    """What the gates of these copies of one ledger hold. Diverged copies hold what each one holds."""
    warnings = [f"warning: {_diverged(ledgers)}"] if len(ledgers) > 1 else []
    if graph is None:
        return HeldState({}, [], [*warnings, "warning: the plan is not built, so no gate can be matched to its work"])
    warnings += [f"warning: {line}" for line in graph.warnings]
    gates: dict[str, list[str]] = {}
    for ledger in ledgers:
        for record in ledger.data["records"]:
            if not is_holding(record):
                continue
            unknown = unknown_blocks(graph, record)
            if unknown:
                warnings.append(f"warning: {record['id']} blocks work that is not in the plan, so it holds the whole "
                                f"plan: {_unknown_text(unknown, record)}")
            for nid in _held_by(graph, record, whole=bool(unknown)):
                if record["id"] not in gates.setdefault(nid, []):
                    gates[nid].append(record["id"])
    nodes = {nid: gates[nid] for nid in graph.nodes if nid in gates}
    return HeldState(nodes, held_sessions(graph, nodes), warnings)


def held_state(plan_root, config: dict) -> HeldState:
    """What the open and the rejected gates of the plan in `plan_root` hold. A copy of the ledger that
    cannot be read raises `LedgerError`. `warnings` starts with the note for each worktree that the search
    left out, and the lines of the graph follow. A plan with no ledger holds nothing and gives only those
    notes, because its one ledger may stand behind the dead link of such a worktree."""
    folder = Path(plan_root).resolve()
    ledgers = find_ledgers(config, folder.name)
    if not ledgers:
        return HeldState({}, [], _link_notes(config))
    held = _hold(_own_graph(config, folder.name, folder), ledgers)
    return held._replace(warnings=[*_link_notes(config), *held.warnings])


def read_plans(config: dict, plan: str) -> PlanReading:
    """The plan as every checkout holds it. Nobody can tell which copy of a file is newer, so none is
    chosen. A checkout where the plan is not built adds nothing."""
    graphs, unread, found = [], [], []

    def cannot_read(path: Path, reason) -> None:
        unread.append({"path": state_text(path), "reason": _one_line(reason)})

    for checkout in _checkouts(config):
        try:
            found += [(checkout, folder) for folder in _plan_folders(checkout.plans, plan)]
        except OSError as exc:
            cannot_read(checkout.plans, exc)
    if len({folder.relative_to(checkout.plans) for checkout, folder in found}) > 1:
        for _, folder in found:
            cannot_read(folder, "plan folders at two places have this name, so nobody can tell which plan is meant")
        return PlanReading([], unread)
    for checkout, folder in found:
        try:
            graph = _graph(folder, checkout.project)
        except (OSError, DoubleFolder) as exc:
            cannot_read(folder, exc)
            continue
        if graph is not None:
            graphs.append(graph)
    return PlanReading(graphs, unread)


def _plan_order(task: str) -> tuple:
    numbers = _TASK_NUMBERS_RE.search(task)
    return (0, *map(int, numbers.groups()[:3]), numbers[4], task) if numbers else (1, 0, 0, 0, "", task)


def _group_of(task: str, graphs: "list[PlanGraph]") -> str:
    """How far a task is, over every checkout. The furthest reading decides, and a checkout with no
    such task or with no status for it says nothing."""
    nodes = [graph.nodes[task] for graph in graphs if task in graph.nodes]
    if any(node.complete for node in nodes):
        return COMPLETE
    states = [node.status.upper() for node in nodes if re.search(r"\w", node.status)]
    return IN_PROGRESS if any(not _NOT_STARTED_RE.match(state) for state in states) else NOT_STARTED


def affected_work(reading: PlanReading, record: dict) -> "dict | None":
    """The tasks that rest on an overturned decision, finished ones included, in three groups. None
    when no checkout gives a plan. A task counts when the graph of one checkout reaches it."""
    if not reading.graphs:
        return None
    tasks = set()
    for graph in reading.graphs:
        starts = [nid for entry in record["used_by"] for nid in _nodes_of(graph, entry)]
        reached = held_closure(graph, starts, through_complete=True)
        tasks |= {nid for nid in reached if graph.nodes[nid].kind == "task"}
    groups = {name: [] for name in GROUPS}
    for task in sorted(tasks, key=_plan_order):
        groups[_group_of(task, reading.graphs)].append(task)
    return groups


def _unknown_users(reading: PlanReading, record: dict) -> "list[str]":
    """One warning when `used_by` has an entry that names nothing in any checkout, because the work
    that the entry means is then in no group. Empty when no checkout gives a plan to compare with."""
    unknown = [entry for entry in record["used_by"] if not any(_nodes_of(graph, entry) for graph in reading.graphs)]
    if not reading.graphs or not unknown:
        return []
    names = ", ".join(map(_one_line, unknown))
    return [f"warning: used_by of {record['id']} names work that no plan folder holds, so its groups can be too small: {names}"]


def _affected_lines(affected: "dict | None", unread: "list[dict]") -> "list[str]":
    if affected is None:
        why = "".join(f"; {entry['path']}: {entry['reason']}" for entry in unread)
        return [f"affected work: unknown, because no checkout has a plan that is built and can be read{why}"]
    lines = [f"affected, {name.replace('_', ' ')}: {', '.join(affected[name]) or 'none'}" for name in GROUPS]
    return lines + [f"warning: a plan folder cannot be read, so these groups can be too small: {entry['path']}: "
                    f"{entry['reason']}" for entry in unread]


# ---------------------------------------------------------------------------
# The store
# ---------------------------------------------------------------------------


def _is_choice(choice) -> bool:
    return isinstance(choice, dict) and all(isinstance(choice.get(key), str) for key in ("letter", "text"))


def _record_fault(record) -> "str | None":
    """What is wrong with the shape of one stored record, or None."""
    if not isinstance(record, dict):
        return "a record is no object"
    for key, kinds in RECORD_KEYS.items():
        if key not in record or not isinstance(record[key], kinds):
            return f"a record lacks the key {key}, or its value has another type"
    if not _ID_RE.fullmatch(record["id"]):
        return f"{record['id']!r} is no record id"
    if record["status"] not in STATUSES.get(record["kind"], ()):
        return f"{record['id']} has an unknown kind or status"
    if not all(isinstance(entry, str) for key in TEXT_LISTS for entry in record[key]):
        return f"{record['id']} has a list entry that is no text"
    if not all(_is_choice(choice) for choice in record["choices"]):
        return f"{record['id']} has a choice without a letter or a text"
    answer = record["answer"]
    if answer is not None and not all(isinstance(answer.get(key), str) for key in ("date", "text")):
        return f"{record['id']} has an answer without a date or a text"
    if answer is not None and not isinstance(answer.get("letter", 0), (str, _NONE)):
        return f"{record['id']} has an answer without a letter, which may be null"
    return None


def _ledger_fault(ledger: dict) -> "str | None":
    version = ledger.get("schema_version", SCHEMA_VERSION)
    if version != SCHEMA_VERSION:
        return f"schema_version {version!r} is not {SCHEMA_VERSION}"
    wrong = [key for key, kind in LEDGER_KEYS.items() if type(ledger.get(key)) is not kind]
    if wrong:
        return f"it lacks the keys {', '.join(wrong)}, or a value has another type"
    fault = next((fault for fault in map(_record_fault, ledger["records"]) if fault), None)
    if fault:
        return fault
    ids = [record["id"] for record in ledger["records"]]
    if len(set(ids)) != len(ids):
        return "two records have one id"
    if not all(isinstance(row, dict) for row in ledger["history"]):
        return "a history row is no object"
    return None


def read_ledger(path: Path) -> "dict | None":
    """The checked ledger, or None when no file is there. Any other failure is exit 2."""
    if _is_link(path):  # the lock and the save would not follow it
        raise LedgerError(path, "the file is a link, so put the file itself there, or link the folder")
    try:
        data = _read_retrying(Path.read_bytes, path)
    except (FileNotFoundError, NotADirectoryError):
        return None
    except OSError as exc:
        raise LedgerError(path, _one_line(exc)) from exc
    try:
        ledger = parse_object(data)
        fault = _ledger_fault(ledger)
    except ValueError as exc:
        fault = _one_line(exc)
    if fault:
        raise LedgerError(path, fault)
    return ledger


def _missing_folders(folder: Path) -> "list[Path]":
    """`folder` and its parents that do not exist, the innermost one first. A link that leads nowhere
    exists: this write did not make it, so it must not remove it."""
    return [place for place in (folder, *folder.parents) if not os.path.lexists(place)]


def _remove_empty(folders: "list[Path]") -> None:
    """Remove the folders that this write made. One that is in use stays, with those around it."""
    with contextlib.suppress(OSError):
        for folder in folders:
            folder.rmdir()


def _save(path: Path, ledger: dict) -> None:
    _save_text(path, json.dumps(ledger, indent=2, ensure_ascii=False) + "\n")


def _save_text(path: Path, text: str) -> None:
    """Write the text of a ledger. The failed first save of another plan can remove the folder while it is
    empty, because that writer holds another lock. The folder is then made again, once."""
    for is_last in (False, True):
        new_folders = _missing_folders(path.parent)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            write_text_atomic(path, text)
            return
        except OSError as exc:
            went_away = isinstance(exc, (FileNotFoundError, FileExistsError)) or not path.parent.is_dir()
            _remove_empty(new_folders)
            if is_last or not went_away:
                raise _refuse(f"the ledger could not be saved, so nothing was written: {_one_line(exc)}") from exc


def _is_file_at(handle: int, path: Path) -> bool:
    """True while `path` still names the open file. Its last holder may have removed it."""
    try:
        return os.path.samestat(os.fstat(handle), os.stat(path))
    except OSError:
        return False


class ForeignLock(PermissionError):
    """The lock file of another user, on a file system that locks only a file open for writing."""


def _open_lock_file(lock: Path) -> "tuple[int, bool]":
    """The open lock file, and True when it is open to read only. The process that makes the file opens
    it to every user, because a narrow umask would shut them out after a crash."""
    try:
        return os.open(lock, os.O_RDWR), False
    except FileNotFoundError:
        handle = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o666)
        if os.name != "nt":
            with contextlib.suppress(OSError):  # some mounts keep no modes
                os.fchmod(handle, 0o666)
        return handle, False
    except PermissionError:
        if os.name == "nt" or not lock.exists():
            raise
        # The file of another user. A local disk locks it through this handle too. A network mount can
        # answer EBADF, because it locks only a file that is open for writing.
        return os.open(lock, os.O_RDONLY), True


def _open_locked(lock: Path, notes: "list[str]") -> "int | None":
    """The open lock file when this process has the lock now, else None. A system without locks
    must not stop a run, so there the file is taken as it is, and `notes` gets one line."""
    if lock.parent.name != ".git":  # never make a git folder
        lock.parent.mkdir(parents=True, exist_ok=True)
    handle, read_only = _open_lock_file(lock)
    taken = False
    try:
        taken = try_lock(handle) and _is_file_at(handle, lock)
    except OSError as exc:
        if read_only and exc.errno == errno.EBADF:
            raise ForeignLock(exc.errno, exc.strerror) from exc
        if exc.errno not in NO_LOCKS:
            raise
        taken = True
        notes.append(f"note: this system offers no lock for {state_text(lock.parent)}, so let one writer end before "
                     "the next one starts")
    finally:
        if not taken:
            os.close(handle)
    return handle if taken else None


def _release(handle: int, lock: Path) -> None:
    """Remove the lock file and free the lock. A process that waits may take the file over, and then
    that process removes it."""
    if os.name == "nt":  # Windows removes no open file, so this cannot take a file that is in use
        os.close(handle)
        with contextlib.suppress(OSError):
            remove_retrying(lock)
        return
    if _is_file_at(handle, lock):
        with contextlib.suppress(OSError):  # a file that stays stops nobody
            lock.unlink()
    os.close(handle)


@contextlib.contextmanager
def _locked(lock: Path, notes: "list[str]", deadline: float):
    """Keep every other writer of the ledger away, from the search inside the lock to the save. The system
    frees the lock of a process that died, so a lock file that a crash left behind stops nobody."""
    new_folders = _missing_folders(lock.parent)  # none for a lock in the git folder
    handle = None
    try:
        while handle is None:
            refusal = None
            try:
                handle = _open_locked(lock, notes)
            except OSError as exc:
                # Another process holds or removes the file, or removes the empty folder. A folder that
                # went away between two looks reads as "exists", and a file in its place stays there.
                if not isinstance(exc, (PermissionError, FileNotFoundError, FileExistsError)) or lock.parent.is_file():
                    raise _refuse(f"the ledger could not be locked, so nothing was written: {_one_line(exc)}") from exc
                refusal = exc
            if handle is None:
                if time.monotonic() >= deadline:
                    if isinstance(refusal, ForeignLock):
                        raise _refuse(f"the lock file {state_text(lock)} could not be taken in {LOCK_WAIT:g} s, so "
                                      "nothing was written. Another user's file stands there, which this user may not "
                                      "write, and this file system locks only a file that is open for writing. Remove "
                                      "it when no run is live, and run the command again")
                    why = f" The system says: {_one_line(refusal)}." if refusal else ""
                    raise _refuse(f"the lock file {state_text(lock)} could not be taken in {LOCK_WAIT:g} s, so nothing "
                                  "was written. Either another writer holds it, or this session may not write "
                                  f"there.{why} Run the command again, or allow the write")
                time.sleep(LOCK_PAUSE)
        yield
    finally:
        if handle is not None:
            _release(handle, lock)
        _remove_empty(new_folders)  # a refusal writes no ledger, so its folder stays empty


@contextlib.contextmanager
def change_ledger(target: Target, *, run: "str | None" = None, record_id: "str | None" = None):
    """Yield the path of the ledger and the ledger, and save it when the block ends without an error.
    The place of the ledger gives the lock, so a first search stands before it. The search that counts,
    the read and the save stand inside it. `run` is the source of a new record. `record_id` is a record
    that must be there already, so a plan with no ledger is refused."""
    deadline = time.monotonic() + LOCK_WAIT
    path = target.path(run)
    while True:
        lock = _lock_place(path.parent, target.plan)
        with _locked(lock, target.notes, deadline):
            path = target.path(run)
            if _same_path_key(_lock_place(path.parent, target.plan)) == _same_path_key(lock):
                target.note_checkout(path)
                target.notes += _link_notes(target.config)
                ledger = read_ledger(path)
                if ledger is None:
                    if record_id is not None:
                        raise _refuse(f"the plan {target.plan} has no ledger, so there is no record {record_id}")
                    ledger = {"schema_version": SCHEMA_VERSION, "plan": target.plan, "created": now_iso(),
                              "records": [], "history": []}
                yield path, ledger
                _save(path, ledger)
                return
        if time.monotonic() >= deadline:
            raise _refuse(f"the ledger of {target.plan} moved to another place again and again for {LOCK_WAIT:g} s, so "
                          "nothing was written. Run the command again")


def _stays_in_main(ledger: Ledger, main: Path) -> bool:
    """True when `ledger` was found in the main checkout and no removal of a worktree takes it away.

    The folders are compared, because a worktree whose .git file is gone names no main checkout either. A link in
    the main checkout can lead into a worktree, also into one that git does not list here, so the real folder of the
    ledger counts too."""
    if _same_path_key(ledger.checkout) != _same_path_key(main):
        return False
    real = Path(_same_path_key(ledger.path.parent))
    return main_checkout_root(real) is None and not any(
        real.is_relative_to(_same_path_key(root)) for root in linked_worktrees(main))


def bring_ledger_here(config: dict, plan) -> "Path | None":
    """Copy the furthest copy of the ledger of `plan` out of another linked worktree to this checkout, and return the new path.

    `plan` is what `find_ledgers` takes. Without a ledger, or when that copy lies here already, nothing is
    written and the result is None. The same holds when it lies in an ordinary checkout, as for a state file in
    `state_target_here` of auto_run.py: every linked worktree finds it there, and an answer in a second copy
    would go away with its worktree. A copy here that the other one goes on from is replaced. Diverged
    copies are refused, and an unreadable one is exit 2. The old copy stays where it is.

    The lock is the one of the place where the furthest copy stands, as in `change_ledger`, and the
    search that counts, the read and the save stand inside it."""
    plans = Path(os.path.abspath(config["_plans_dir"]))
    own, main = plans / PLAN_DECISIONS_DIRNAME, _git_roots(plans)[1]
    deadline = time.monotonic() + LOCK_WAIT
    while True:
        found = _only_copy(find_ledgers(config, plan))
        if found is None or _same_path_key(found.path.parent) == _same_path_key(own):
            return None
        if main is not None and _stays_in_main(found, main):
            return None
        with _locked(_lock_place(found.path.parent, found.plan), [], deadline):
            again = _only_copy(find_ledgers(config, plan))
            if again is not None and again.path == found.path:
                _check_links(own)  # the copy must not land behind a dead link
                try:
                    text = _read_retrying(Path.read_bytes, found.path).decode("utf-8")
                except (OSError, ValueError) as exc:
                    raise LedgerError(found.path, _one_line(exc)) from exc
                _save_text(own / found.path.name, text)
                return own / found.path.name
        if time.monotonic() >= deadline:
            raise _refuse(f"the ledger of {found.plan} moved to another place again and again for {LOCK_WAIT:g} s, so "
                          "nothing was written. Run the command again")


def add_row(ledger: dict, event: str, record_id: str, detail: str) -> None:
    ledger["history"].append({"at": now_iso(), "event": event, "id": record_id, "detail": detail})


def next_id(ledger: dict) -> str:
    """One past the highest id that the file ever gave, so no id is used twice."""
    ids = [entry.get("id") for entry in (*ledger["records"], *ledger["history"])]
    return f"D{max((int(name[1:]) for name in ids if isinstance(name, str) and _ID_RE.fullmatch(name)), default=0) + 1}"


# ---------------------------------------------------------------------------
# The record file
# ---------------------------------------------------------------------------


def _text(data: dict, key: str) -> "str | None":
    value = data.get(key)
    if value is not None and not isinstance(value, str):
        raise _refuse(f"{key} must be a text")
    return value if value and value.strip() else None


def _texts(data: dict, key: str) -> "list[str]":
    value = data.get(key)
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(entry, str) and entry.strip() for entry in value):
        raise _refuse(f"{key} must be a list of texts")
    return list(value)


def _known_keys(data: dict, known: tuple, where: str) -> None:
    unknown = [key for key in data if key not in known]
    if unknown:
        raise _refuse(f"unknown key in {where}: {', '.join(unknown)}")


def _letter(value, key: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z]", value):
        raise _refuse(f"{key} must be one letter")
    return value.upper()


def _read_choices(data: dict) -> "list[dict]":
    value = data.get("choices")
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(choice, dict) for choice in value):
        raise _refuse('choices must be a list of {"letter": "A", "text": "..."}')
    choices = []
    for choice in value:
        _known_keys(choice, ("letter", "text"), "choices")
        text = _text(choice, "text")
        if text is None:
            raise _refuse("choices has an entry without a text")
        choices.append({"letter": _letter(choice.get("letter"), "the letter of an entry of choices"), "text": text})
    letters = [choice["letter"] for choice in choices]
    double = next((letter for letter in letters if letters.count(letter) > 1), None)
    if double:
        raise _refuse(f"choices has two entries with the letter {double}")
    return choices


def _read_source(data: dict) -> "dict | None":
    value = data.get("source")
    if value is None:
        return None
    if not isinstance(value, dict):
        raise _refuse(f"source must be an object with the keys {', '.join(SOURCE_KEYS)}")
    _known_keys(value, SOURCE_KEYS, "source")
    return {key: _text(value, key) for key in SOURCE_KEYS}


def _check_assume(data: dict, refused_call: bool) -> None:
    if refused_call:
        raise _refuse("refused_tool_call is true: a refused tool call stays with the user, so it is never an assumed "
                      f"decision. Record it with park and the gate_class {PERMISSION}")
    held = [key for key in GATE_FILE_KEYS if key in data]
    if held:
        raise _refuse(f"assume takes no {', '.join(held)}: a question of a gate class stays with the user. Record it "
                      "with park")
    if data.get("recommended") is None:
        raise _refuse("recommended is missing: an assumed decision needs one recommended choice")


def _check_park(data: dict, refused_call: bool, source: "dict | None") -> None:
    gate_class = data.get("gate_class")
    if gate_class not in GATE_CLASSES:
        found = "is missing" if gate_class is None else f"{gate_class!r} is unknown"
        raise _refuse(f"gate_class {found}. The classes are {', '.join(GATE_CLASSES)}")
    if refused_call and gate_class != PERMISSION:
        raise _refuse(f"refused_tool_call is true, so gate_class must be {PERMISSION}, not {gate_class}")
    if data.get("blocks") is None:
        raise _refuse("blocks is missing. Name the work that waits for this gate, or give an empty list when no work waits")
    if BLOCK_SESSION_END in _texts(data, "blocks"):
        if not (source or {}).get("where"):
            raise _refuse(f"blocks has `{BLOCK_SESSION_END}`, so source.where must be a session id")
    elif _texts(data, "held_paths"):
        raise _refuse(f"held_paths needs the entry `{BLOCK_SESSION_END}` in blocks")


def read_record_file(name: str, kind: str) -> dict:
    """The new record, without its id, after every check that needs no ledger."""
    try:
        data = parse_object(read_input(name, "--record-file"))
    except ValueError as exc:
        raise _refuse(f"the record file cannot be used: {_one_line(exc)}") from exc
    _known_keys(data, COMMON_FILE_KEYS + GATE_FILE_KEYS, "the record file")
    refused_call = data.get("refused_tool_call")
    if refused_call is not None and not isinstance(refused_call, bool):
        raise _refuse("refused_tool_call must be true or false")
    source = _read_source(data)
    if kind == GATE:
        _check_park(data, bool(refused_call), source)
    else:
        _check_assume(data, bool(refused_call))
    question = _text(data, "question")
    if question is None:
        raise _refuse("question is missing or empty")
    choices = _read_choices(data)
    recommended = data.get("recommended")
    if kind == GATE and not choices and isinstance(recommended, str) and not recommended.strip():
        recommended = None  # with no choices there is no letter to name, so an empty one reads as absent
    if recommended is not None:
        recommended = _letter(recommended, "recommended")
        if recommended not in [choice["letter"] for choice in choices]:
            raise _refuse(f"recommended names {recommended}, and choices has no such letter")
    effect = _text(data, "effect")
    if effect and len(effect.splitlines()) > 1:
        raise _refuse("effect must be one line")
    return {
        "kind": kind,
        "status": STATUSES[kind][0],
        "gate_class": data.get("gate_class"),
        "question": question,
        "choices": choices,
        "recommended": recommended,
        "reason": _text(data, "reason"),
        "evidence": _text(data, "evidence"),
        "context": _text(data, "context"),
        "effect": effect,
        "source": source,
        "used_by": _texts(data, "used_by"),
        "blocks": _texts(data, "blocks"),
        "held_paths": _texts(data, "held_paths"),
        "based_on": _texts(data, "based_on"),
    }


# ---------------------------------------------------------------------------
# assume and park
# ---------------------------------------------------------------------------


def _check_block_forms(values: dict, graph: "PlanGraph | None" = None) -> None:
    """Refuse a block that can name no work, for a plan that is not built. A built plan needs no
    form, because its own ids decide. With the `graph` of a built plan, check only the blocks that it does
    not hold, and take each id that starts with the abbreviation of the plan, whatever signs that has."""
    names = {node.session.rsplit("-S", 1)[0] for node in graph.nodes.values()} if graph is not None else set()
    session = "|".join([_SESSION_ID_RE.pattern, *(re.escape(name) + r"-S\d+-\d+" for name in sorted(names))])
    session_id, task_id = re.compile(session), re.compile(rf"(?:{session})-\d+[A-Za-z]?")
    for block in unknown_blocks(graph, values) if graph is not None else values["blocks"]:
        if block == BLOCK_SESSION_END:
            if not session_id.fullmatch(values["source"]["where"]):
                raise _refuse(f"blocks has `{BLOCK_SESSION_END}`, so source.where must be a session id, not "
                              f"{values['source']['where']!r}")
        elif block != BLOCK_PLAN and not any(form.fullmatch(block) for form in (session_id, task_id)):
            raise _refuse(f"blocks has the entry {block!r}, which is no task id, no session id, not "
                          f"`{BLOCK_SESSION_END}` and not `{BLOCK_PLAN}`")


def _dependents(target: Target, values: dict, lost: bool) -> "list[str]":
    """What a new gate holds. Refuses a block that names nothing in the plan. A plan that is not built
    has no work to compare with, so there every block with the form of an id is taken. A `lost` gate, which
    a person asks again, may name work that the plan no longer holds. It then holds the whole plan, as `_hold`
    reads it."""
    graph = _own_graph(target.config, target.plan)
    if graph is None:
        _check_block_forms(values)
        target.notes.append(f"note: the plan {target.plan} is not built in this checkout, so the blocks were not "
                            "checked")
        return []
    unknown = unknown_blocks(graph, values)
    if unknown and lost:
        _check_block_forms(values, graph)
        holds = ("The gate holds the whole plan until the user answers it" if _held_by(graph, values, whole=True) else
                 "No work of the plan is open, so the gate holds nothing. A run ends with the gate open and lands nothing")
        target.notes.append(f"note: blocks names work that the plan {target.plan} no longer holds: "
                            f"{_unknown_text(unknown, values)}. {holds}")
    elif unknown:
        raise _refuse(f"blocks names work that the plan {target.plan} does not hold: {_unknown_text(unknown, values)}. "
                      f"Correct a wrong id. When the plan dropped that work, name the block `{BLOCK_PLAN}` instead, without "
                      "held_paths: the gate then holds the whole plan. Only a person who asks the gate of a lost ledger "
                      "again keeps its blocks and adds --lost-gate")
    return _held_by(graph, values, whole=bool(unknown))


def _fallen_bases(target: Target, ledger: dict, based_on: "list[str]") -> "list[str]":
    """The note for a new record that rests on an overturned or a withdrawn one, else nothing. A stale
    base needs none, because the new decision names it to decide it again."""
    states = {record["id"]: record["status"] for record in ledger["records"]}
    fallen = [name for name in dict.fromkeys(based_on) if states[name] in ("overturned", "withdrawn")]
    if not fallen:
        return []
    note = f"note: based_on names what no longer stands: {', '.join(f'{name} ({states[name]})' for name in fallen)}"
    if any(states[name] == "overturned" for name in fallen):
        note += (". The user's answer replaced the recommendation of an overturned decision, and "
                 f"`list --plan {target.plan}` shows the words")
    return [note]


def _check_decisions_key(config: dict) -> None:
    """Refuse a new record unless the config lets an unattended run record one."""
    if get_auto_run_decisions(config) == "recommend":
        return
    context = config.get("context")
    value = context.get("auto_run_decisions") if isinstance(context, dict) else None
    known = isinstance(value, str) and value.strip().lower() == "stop"
    unknown = "" if known or not (isinstance(context, dict) and "auto_run_decisions" in context) \
        else f" (its value {value!r} is unknown)"
    raise _refuse(f"context.auto_run_decisions reads stop{unknown}, so the run stops at a critical question and "
                  "nothing was written. Set it to recommend to record assumed decisions and gates")


def _add_record(args, config: dict, kind: str, *, lost: bool = False) -> "tuple[dict, Path, str, list[str]]":
    _check_decisions_key(config)
    values = read_record_file(args.record_file, kind)
    target = resolve_plan(config, args.plan)
    notes = target.notes
    if kind == GATE:
        values["dependents"] = _dependents(target, values, lost)
    with change_ledger(target, run=(values["source"] or {}).get("run")) as (path, ledger):
        known = {record["id"] for record in ledger["records"]}
        unknown = [entry for entry in values["based_on"] if entry not in known]
        if unknown:
            raise _refuse(f"based_on names {', '.join(unknown)}, and the ledger has no such record")
        notes += _fallen_bases(target, ledger, values["based_on"])
        given = {"id": next_id(ledger), **values, "at": now_iso()}
        # A key that nothing fills yet is an empty list where a list belongs, else null.
        record = {key: given.get(key, [] if list in kinds else None) for key, kinds in RECORD_KEYS.items()}
        ledger["records"].append(record)
        add_row(ledger, "assumed" if kind == ASSUMED else "parked", record["id"], record["question"])
        plan = ledger["plan"]
    return record, path, plan, notes


def _written(path: Path, plan: str, notes: "list[str]", **keys) -> dict:
    return {"plan": plan, "ledger": state_text(path), **keys, "notes": notes}


def cmd_assume(args, config: dict) -> int:
    record, path, plan, notes = _add_record(args, config, ASSUMED)
    emit([*notes, f"{record['id']} assumed: choice {record['recommended']}, in {state_text(path)}"],
         _written(path, plan, notes, id=record["id"], kind=ASSUMED, status=record["status"]))
    return EXIT_OK


def cmd_park(args, config: dict) -> int:
    record, path, plan, notes = _add_record(args, config, GATE, lost=args.lost_gate)
    lines = [f"{record['id']} parked: blocks {', '.join(record['blocks']) or 'nothing'}, in {state_text(path)}"]
    if record["dependents"]:
        lines.append(f"waits: {_waiting_text(record)}")
    emit([*notes, *lines], _written(path, plan, notes, id=record["id"], kind=GATE, status=record["status"],
                                    gate_class=record["gate_class"], blocks=record["blocks"],
                                    dependents=record["dependents"]))
    return EXIT_OK


# ---------------------------------------------------------------------------
# answer
# ---------------------------------------------------------------------------


def _record_id(text: str, flag: str) -> str:
    found = text.strip().upper()
    if not _ID_RE.fullmatch(found):
        raise _refuse(f"{flag} {text!r} is no record id such as D3")
    return found


def _find_record(ledger: dict, record_id: str) -> dict:
    record = next((record for record in ledger["records"] if record["id"] == record_id), None)
    if record is None:
        raise _refuse(f"the ledger has no record {record_id}")
    return record


def _answerable(ledger: dict, record_id: str) -> dict:
    record = _find_record(ledger, record_id)
    if record["status"] in CLOSED:
        raise _refuse(f"{record_id} is {record['status']}, so it takes no answer")
    if record["applied"] is not None:
        raise _refuse(f"{record_id} is applied already, so it takes no other answer")
    return record


def _new_status(record: dict, letter: "str | None", reject: bool) -> str:
    if letter and letter not in [choice["letter"] for choice in record["choices"]]:
        raise _refuse(f"--letter {letter} names no choice of {record['id']}")
    if record["kind"] == GATE:
        return "rejected" if reject else "answered"
    if reject:
        raise _refuse(f"--reject is for a gate, and {record['id']} is an assumed decision. Answer it with another choice")
    return "confirmed" if letter and letter == record["recommended"] else "overturned"


def _write_answer(ledger: dict, record: dict, status: str, text: str, letter: "str | None") -> None:
    record["status"] = status
    record["answer"] = {"date": now_iso()[:10], "text": text, "letter": letter}
    add_row(ledger, status, record["id"], f"choice {letter}: {text}" if letter else text)


def _behind(ledger: dict, record_id: str) -> "list[dict]":
    """Every record that rests on `record_id`, through every level."""
    reached, found = {record_id}, []
    grew = True
    while grew:
        grew = False
        for record in ledger["records"]:
            if record["id"] not in reached and reached.intersection(record["based_on"]):
                reached.add(record["id"])
                found.append(record)
                grew = True
    return found


def _mark_behind(ledger: dict, record_id: str) -> "tuple[list[str], list[str]]":
    """Make the decisions behind an overturned one stale. Returns their ids, and the ids of the
    records behind it that keep their status: a gate, an applied decision, because `answer` refuses
    an applied record and nobody could review it again, and a decision that is overturned itself,
    because `stale` would hide an answer that is still due."""
    stale, kept = [], []
    for record in _behind(ledger, record_id):
        if record["status"] == "withdrawn":
            continue
        if record["kind"] == GATE or record["applied"] is not None or record["status"] == "overturned":
            kept.append(record["id"])
            continue
        stale.append(record["id"])
        if record["status"] != "stale":
            record["status"] = "stale"
            add_row(ledger, "stale", record["id"], f"it rests on {record_id}, which was overturned")
    return stale, kept


def _answer_text(name: str) -> str:
    try:
        text = read_input(name, "--text-file").decode("utf-8-sig")
        return validate_answer_text(text, "the section it is copied into")
    except UnicodeDecodeError as exc:
        raise _refuse(f"--text-file is no UTF-8 text: {_one_line(exc)}") from exc
    except QuestionError as exc:
        raise _refuse(str(exc)) from exc


def cmd_answer(args, config: dict) -> int:
    if (args.id is None) == (args.keep is None):
        raise _refuse("usage error: give one of --id and --keep")
    if args.keep is not None and (args.letter is not None or args.reject):
        raise _refuse("usage error: --keep takes no --letter and no --reject")
    if args.letter is not None and args.reject:
        raise _refuse("usage error: give one of --letter and --reject")
    if args.keep is None:
        ids = [_record_id(args.id, "--id")]
    else:
        ids = list(dict.fromkeys(_record_id(part, "--keep") for part in args.keep.split(",")))
    letter = _letter(args.letter, "--letter") if args.letter is not None else None
    text = _answer_text(args.text_file)
    target = resolve_plan(config, args.plan)
    notes = target.notes
    lines, stale, kept, affected, unread = [], [], [], None, []
    with change_ledger(target, record_id=ids[0]) as (path, ledger):
        records = [_answerable(ledger, record_id) for record_id in ids]
        if args.keep is not None:
            others = [record["id"] for record in records if record["kind"] == GATE]
            if others:
                raise _refuse(f"--keep takes assumed decisions only, and {', '.join(others)} is a gate, so nothing was "
                              "written")
        for record in records:
            status = "confirmed" if args.keep is not None else _new_status(record, letter, args.reject)
            _write_answer(ledger, record, status, text, letter)
            lines.append(f"{record['id']} {status}")
            if status == "overturned":
                stale, kept = _mark_behind(ledger, record["id"])
        plan = ledger["plan"]
    shown = notes  # the text gives the warnings of the affected work beside its groups
    if stale:
        lines.append(f"stale now: {', '.join(stale)}")
    if kept:
        lines.append(f"rests on {ids[0]} and keeps its status: {', '.join(kept)}")
    if records[0]["status"] == "overturned":  # only --id overturns, and it takes one record
        reading = read_plans(target.config, target.plan)
        affected, unread = affected_work(reading, records[0]), reading.unread
        unknown = _unknown_users(reading, records[0])
        lines += _affected_lines(affected, unread) + unknown
        notes = [*notes, *unknown]
    answered = [{"id": record["id"], "kind": record["kind"], "status": record["status"]} for record in records]
    emit([*shown, *lines], _written(path, plan, notes, answered=answered, stale=stale, keeps_status=kept,
                                    affected=affected, affected_unread=unread))
    return EXIT_OK


# ---------------------------------------------------------------------------
# apply and withdraw
# ---------------------------------------------------------------------------


def _change_record(args, config: dict, text: str, flag: str, change) -> "tuple[dict, Path, str, list[str]]":
    """Run `change(ledger, record)` on the record of `--id`, and save the ledger."""
    if not text.strip():
        raise _refuse(f"{flag} is empty")
    record_id = _record_id(args.id, "--id")
    target = resolve_plan(config, args.plan)
    with change_ledger(target, record_id=record_id) as (path, ledger):
        record = _find_record(ledger, record_id)
        change(ledger, record)
        plan = ledger["plan"]
    return record, path, plan, target.notes


def cmd_apply(args, config: dict) -> int:
    def change(ledger: dict, record: dict) -> None:
        if record["applied"] is not None:
            raise _refuse(f"{record['id']} is applied already, at {record['applied'].get('where')}")
        if record["status"] not in ANSWER_DUE:
            raise _refuse(f"{record['id']} is {record['status']}, so it has no answer that changes work")
        record["applied"] = {"where": args.where, "at": now_iso()}
        add_row(ledger, "applied", record["id"], args.where)

    record, path, plan, notes = _change_record(args, config, args.where, "--where", change)
    emit([*notes, f"{record['id']} applied: {_one_line(args.where)}, and it stays {record['status']}"],
         _written(path, plan, notes, id=record["id"], kind=record["kind"], status=record["status"],
                  applied=record["applied"]))
    return EXIT_OK


def cmd_withdraw(args, config: dict) -> int:
    def change(ledger: dict, record: dict) -> None:
        if record["status"] == "withdrawn":
            raise _refuse(f"{record['id']} is withdrawn already")
        # A rejected gate still holds its work after `apply`, and only this command releases it.
        if record["applied"] is not None and record["status"] != "rejected":
            raise _refuse(f"{record['id']} is {record['status']} and applied, so it cannot be withdrawn")
        record["status"], record["reason_withdrawn"] = "withdrawn", args.reason
        add_row(ledger, "withdrawn", record["id"], args.reason)

    record, path, plan, notes = _change_record(args, config, args.reason, "--reason", change)
    emit([*notes, f"{record['id']} withdrawn: {_one_line(args.reason)}"],
         _written(path, plan, notes, id=record["id"], kind=record["kind"], status=record["status"],
                  reason_withdrawn=record["reason_withdrawn"]))
    return EXIT_OK


# ---------------------------------------------------------------------------
# runnable
# ---------------------------------------------------------------------------


def cmd_runnable(args, config: dict) -> int:
    target = resolve_plan(config, args.plan)
    ledgers = find_ledgers(target.config, target.plan)
    graph = _own_graph(target.config, target.plan)
    if graph is None:
        raise _refuse(f"the plan {target.plan} is not built in this checkout, so it has no session {args.session}")
    if args.session not in {node.session for node in graph.nodes.values()}:
        raise _refuse(f"--session {args.session}: the plan {target.plan} holds no such session")
    held = _hold(graph, ledgers)
    target.notes += _link_notes(target.config)
    lists = runnable_tasks(graph, args.session, held.nodes)
    gates = {task: held.nodes[task] for task in lists.held}
    shown = {**lists._asdict(), "held": [f"{task} ({', '.join(ids)})" for task, ids in gates.items()]}
    lines = [f"{name}: {', '.join(tasks) or 'none'}" for name, tasks in shown.items()]
    emit([] if args.json else [*target.notes, *lines, *held.warnings],
         {"plan": target.plan, "session": args.session, **lists._asdict(), "gates": gates,
          "warnings": held.warnings, "notes": target.notes})
    return EXIT_OK


# ---------------------------------------------------------------------------
# list
# ---------------------------------------------------------------------------


def is_waiting(record: dict) -> bool:
    """An open gate or an unreviewed decision."""
    return record["status"] == "open" or record["status"] in UNREVIEWED


def is_answer_due(record: dict) -> bool:
    """An answer that changes work and that no turn applied yet."""
    return record["status"] in ANSWER_DUE and record["applied"] is None


def question_entry(ledger: dict, path: Path, record: dict) -> dict:
    """One entry of the payload. Its first nine keys are those of a parsed backlog question block,
    so one set of dialog rules serves both."""
    options = " ".join(f"({choice['letter']}) {_one_line(choice['text'])}" for choice in record["choices"])
    recommendation = record["reason"]
    if record["recommended"]:
        recommendation = f"{record['recommended']}. {record['reason'] or ''}".strip()
    answer = record["answer"]
    return {
        "q": int(record["id"][1:]),
        "question": record["question"],
        "options": f"Options: {options}" if options else None,
        "choices": record["choices"],
        "recommendation": recommendation,
        "recommended": record["recommended"],
        "reason": record["reason"],
        "evidence": record["evidence"],
        "context": record["context"],
        "plan": ledger["plan"],
        "ledger": state_text(path),
        **{key: record[key] for key in ("id", "kind", "status", "gate_class", "effect", "used_by", "based_on",
                                        "blocks", "dependents")},
        "answer": {key: answer[key] for key in ("date", "text", "letter")} if answer else None,
        "applied": record["applied"],
    }


def _waiting_text(record: dict) -> str:
    """The work that waits for a gate. A gate that was parked before the plan was built has no
    dependents, so its blocks stand in for them, and it never reads as harmless."""
    return ", ".join(record["dependents"] or record["blocks"]) or "nothing"


def _entry_lines(entry: dict) -> "list[str]":
    kind = f"gate ({entry['gate_class']})" if entry["kind"] == GATE else "decision"
    lines = [f"{entry['id']} {kind} {entry['status']}: {_one_line(entry['question'])}"]
    if entry["options"]:
        lines.append(entry["options"])
    if entry["recommendation"]:
        lines.append(f"Recommendation: {_one_line(entry['recommendation'])}")
    if entry["kind"] == GATE:
        lines.append(f"waits: {_waiting_text(entry)}")
    if entry["answer"]:
        applied = ", not applied" if is_answer_due(entry) else ""
        choice = f", choice {entry['answer']['letter']}" if entry["answer"]["letter"] else ""
        lines.append(f"answer of {entry['answer']['date']}{choice}{applied}:")
        lines.extend(f"  | {line}" for line in entry["answer"]["text"].split("\n"))
    return lines


def _hidden_gates(ledger: Ledger, shown: "set[tuple]") -> "list[str]":
    """The note for the gates of a ledger that hold work and that `list` does not print, else nothing.
    `shown` has the printed records that hold work. A copy can print the same gate as withdrawn.
    Only a rejected gate can be one, because an open gate is always printed."""
    gates = [record["id"] for record in ledger.data["records"]
             if is_holding(record) and _shown_key(ledger, record) not in shown]
    if not gates:
        return []
    note = (f"note: {ledger.plan} still holds work for {', '.join(gates)}, which this list leaves out. A rejected gate "
            "holds its work: the plan needs a change, and then `withdraw` releases it")
    return [note]


def _shown_key(ledger: Ledger, record: dict) -> tuple:
    """What tells a gate from others. Two diverged copies can give one id to two questions, or to one
    question that blocks other work. `source.where` gives the block `session end` its session."""
    where = str((record["source"] or {}).get("where"))
    return ledger.plan, record["id"], record["question"], tuple(record["blocks"]), tuple(record["held_paths"]), where


def _listed(args, records: "list[dict]") -> "list[dict]":
    """The records of one ledger that `list` prints."""
    if args.plan is None and not any(is_waiting(record) or is_answer_due(record) for record in records):
        return []
    return [record for record in records if not args.open or is_waiting(record)]


def cmd_list(args, config: dict) -> int:
    notes: list[str] = []
    wanted = None
    if args.plan is not None:
        target = resolve_plan(config, args.plan)
        config, notes, wanted = target.config, target.notes, target.plan
    broken: list[tuple[Path, str]] = []  # one broken ledger must not hide the others
    ledgers = find_ledgers(config, wanted, unreadable=broken)
    copies = {ledger.plan: [copy for copy in ledgers if copy.plan == ledger.plan] for ledger in ledgers}
    notes += _link_notes(config)
    notes += [f"note: {_diverged(group)}. A write is refused" for group in copies.values() if len(group) > 1]
    chosen = [(ledger, _listed(args, ledger.data["records"])) for ledger in ledgers]
    shown = {_shown_key(ledger, record) for ledger, records in chosen for record in records if is_holding(record)}
    for ledger in ledgers:
        notes += [line for line in _hidden_gates(ledger, shown) if line not in notes]  # or two diverged copies
    readings: dict[str, PlanReading] = {}
    lines, questions = list(notes), []
    for (plan, path, checkout, data), records in chosen:
        if records:
            lines.append(f"{_one_line(data['plan'])}: {state_text(path)}, in the checkout {state_text(checkout)}")
        for record in records:
            entry = question_entry(data, path, record)
            entry.update(checkout=state_text(checkout), affected=None, affected_unread=[])
            lines.extend(_entry_lines(entry))
            if record["status"] == "overturned" and is_answer_due(record):
                if plan not in readings:
                    readings[plan] = read_plans(config, plan)
                entry.update(affected=affected_work(readings[plan], record), affected_unread=readings[plan].unread)
                unknown = _unknown_users(readings[plan], record)
                lines.extend([*_affected_lines(entry["affected"], entry["affected_unread"]), *unknown])
                notes += [line for line in unknown if line not in notes]  # diverged copies share a record
            questions.append(entry)
    if not questions and not broken:
        lines.append("no open gate and no unreviewed decision" if args.open else "no record to list")
    faults = [LedgerError(path, reason).message for path, reason in broken]
    payload = {"questions": questions, "notes": notes,
               "unreadable": [{"path": state_text(path), "reason": reason} for path, reason in broken]}
    if faults:
        payload["error"] = "; ".join(faults)
    emit([] if args.json else [*lines, *(f"warning: {fault}" for fault in faults)], payload)
    return EXIT_LEDGER if faults else EXIT_OK


# ---------------------------------------------------------------------------
# The final message of a run
# ---------------------------------------------------------------------------


def summary_lines(ledger: "Ledger | None") -> "list[str]":
    """What waits for the user, as the last lines of a run: the open gates, the rejected gates and the
    unreviewed decisions, then how to answer. Empty when nothing waits, and for None."""
    records = ledger.data["records"] if ledger else []
    lines = [f"Parked gate {record['id']} ({record['gate_class']}): {_one_line(record['question'])} | "
             f"holds: {_waiting_text(record)}" for record in records if record["status"] == "open"]
    lines += [f"Rejected gate {record['id']} ({record['gate_class']}): {_one_line(record['question'])} | "
              "the plan needs a change" for record in records if record["status"] == "rejected"]
    for record in records:
        if record["status"] in UNREVIEWED:
            choice = next((choice["text"] for choice in record["choices"]
                           if choice["letter"] == record["recommended"]), "")
            lines.append(f"Assumed {record['id']}: ({record['recommended']}) {_one_line(choice)} | "
                         f"effect: {record['effect'] or 'not stated'}")
    if lines:
        # The file name finds the ledger again, whatever name the ledger holds inside.
        lines += [f"Answer: /planwise run --answer {ledger.plan}", f"Ledger: {state_text(ledger.path)}"]
    return lines


def pending_answers(ledger: "Ledger | None") -> "list[dict]":
    """The records whose answer changes work and that no turn applied yet, in the order of the ledger."""
    return [record for record in ledger.data["records"] if is_answer_due(record)] if ledger else []


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


class DecisionParser(argparse.ArgumentParser):
    """argparse exits 2 on a usage error; here 2 means an unreadable ledger, so use 1."""

    def error(self, message):
        raise _refuse(f"usage error: {message}")


def build_parser() -> argparse.ArgumentParser:
    parser = DecisionParser(description="The decision ledger of an unattended plan run.", allow_abbrev=False)
    parser.add_argument("--config", type=Path, default=None, help="Path to config.yaml.")
    commands = parser.add_subparsers(dest="command", required=True, metavar="<subcommand>")
    plan_help = "Plan name, Master Plan path, run id, chain id or ledger path."

    def command(name: str, handler, text: str, plan_required: bool = True) -> argparse.ArgumentParser:
        sub = commands.add_parser(name, help=text, description=text, allow_abbrev=False)
        sub.add_argument("--plan", required=plan_required, default=None, help=plan_help)
        sub.set_defaults(handler=handler)
        return sub

    for name, handler, text in (("assume", cmd_assume, "Record a settled question as an assumed decision."),
                                ("park", cmd_park, "Record a question that only the user can answer as a gate.")):
        sub = command(name, handler, text)
        sub.add_argument("--record-file", required=True, dest="record_file", metavar="FILE",
                         help="A JSON file with the record, or - for standard input.")
        if name == "park":
            sub.add_argument("--lost-gate", action="store_true", dest="lost_gate",
                             help="For a person who asks the question of a lost ledger again: blocks may name work "
                                  "that the plan no longer holds. The gate holds the whole plan until its answer.")
    sub = command("list", cmd_list, "Print the records and the answers.", plan_required=False)
    sub.add_argument("--open", action="store_true", help="Only the open gates and the unreviewed decisions.")
    sub.add_argument("--json", action="store_true", help="Print the JSON line only.")
    sub = command("answer", cmd_answer, "Record the user's answer.")
    sub.add_argument("--id", default=None, help="The record to answer, such as D3.")
    sub.add_argument("--keep", default=None, metavar="IDS", help="Confirm these decisions, such as D1,D2.")
    sub.add_argument("--text-file", required=True, dest="text_file", metavar="FILE",
                     help="A file with the answer text, or - for standard input.")
    sub.add_argument("--letter", default=None, help="With --id: the choice that the answer picks.")
    sub.add_argument("--reject", action="store_true", help="With --id: the user refuses what the gate asks for.")
    sub = command("apply", cmd_apply, "Record where an answer took effect.")
    sub.add_argument("--id", required=True, help="The answered, overturned or rejected record, such as D3.")
    sub.add_argument("--where", required=True, metavar="TEXT", help="The place of the change, such as a task id.")
    sub = command("withdraw", cmd_withdraw, "Take a record back. It then holds nothing.")
    sub.add_argument("--id", required=True, help="The record to withdraw, such as D3.")
    sub.add_argument("--reason", required=True, metavar="TEXT", help="Why the record is withdrawn.")
    sub = command("runnable", cmd_runnable, "Sort the tasks of one session by what the open gates hold.")
    sub.add_argument("--session", required=True, metavar="ID", help="The session id, such as PNT-S01-01.")
    sub.add_argument("--json", action="store_true", help="Print the JSON line only.")
    return parser


def _fix_stdout() -> None:
    encoding = getattr(sys.stdout, "encoding", None)
    if encoding and encoding.lower() != "utf-8" and hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")


def main(argv: "list[str] | None" = None) -> int:
    _fix_stdout()
    try:
        args = build_parser().parse_args(argv)
        refusals = (OSError, ValueError, SystemExit) + ((yaml.YAMLError,) if HAS_YAML else ())
        try:
            config = load_config(Path(__file__), config_path=args.config)
        except refusals as exc:  # one line, never a traceback
            if isinstance(exc, SystemExit):
                # load_config exits with a bare status code, which reads as "1".
                message = "config.yaml not found or not loadable"
            else:
                message = (str(exc).strip().splitlines() or [type(exc).__name__])[0]
            raise _refuse(f"the config did not load: {message}") from exc
        return args.handler(args, config)
    except LoopExit as exc:
        emit([exc.message], {"error": exc.message, **exc.extra})
        return exc.code
    except DoubleFolder as exc:  # the plan is read before the ledger changes, so nothing was written
        emit([str(exc)], {"error": str(exc)})
        return EXIT_REFUSED
    except OSError as exc:  # one line, never a traceback
        message = f"a file could not be read or written: {_one_line(exc)}"
        emit([message], {"error": message})
        return EXIT_REFUSED


if __name__ == "__main__":
    sys.exit(main())
