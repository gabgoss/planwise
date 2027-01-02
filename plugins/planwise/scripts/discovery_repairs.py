#!/usr/bin/env python3
"""Keep the repairs of a Discovery plan: the only writer of its `Repairs` table.

The Recovery file of the session that holds the closing task has one table in its
section ``## User-Action Gate``::

  | # | Task | Kind | Repair | State |

Each row is one piece of work that a task of the plan still owes. An orchestrator
adds rows, starts a run of the task that must act, and records what the run
returned. This script picks the mode of each run from the states of the rows,
writes the block for the prompt, and hands each change on to the tasks that
depend on the changed one.

A kind is ``repair`` (a finding, an answer or a reject reason), ``place`` (one
wrong place in a file), ``report`` (a change in a task that this one depends on)
or ``left`` (what a PARTIAL return left). A row is open until it reads ``DONE``.

Command line::

  discovery_repairs.py --meta-dir DIR --closing ID add --task ID [--place] --text-file FILE
  discovery_repairs.py --meta-dir DIR --closing ID start --task ID
  discovery_repairs.py --meta-dir DIR --closing ID finish --task ID --status=STATUS
                       [--done N,N] [--left-file FILE] [--changed-file FILE | --unchanged]
  discovery_repairs.py --meta-dir DIR --closing ID status

``add`` prints the number of the new row. ``start`` prints the block for the
prompt. ``finish`` prints each row that it changed or added. ``status`` prints the
open rows, a producer before the tasks that depend on it. ``-`` in place of a
file reads UTF-8 text from stdin.

A PARTIAL return needs ``--left-file``, and that text becomes a row of the kind
``left``. A run over ``place`` rows alone takes none, because each row that
``--done`` does not name stays open and holds its own work.

``status`` holds two groups of rows back, each under its own heading. A row of the
closing task waits while the approaches gate reads OPEN, and its line also names each
task that it waits for. After that, it follows the rule of every other row. A row
waits for another task in two cases:

* A direct producer of its task does not read COMPLETE in the ``## Step Completion
  Status`` table of its session's Recovery file. The line shows that status. A
  producer with no such file or row, or with two such files, is refused.
* A task that its task depends on, directly or through other tasks, has an open row
  in any state. The line shows ``open row``.

So nothing earlier can change a row that ``status`` offers. A producer of another
plan holds nothing back.

``start`` refuses the closing task while the approaches gate reads OPEN, and while a
task that it depends on has an open row. It refuses no other task for either reason.

Every command prints a note on stderr for each file outside ``Outputs/`` whose name starts
with a task id and that is not read as a task file. A note changes no exit code.

A cell holds its text on one line: a pipe as ``\\|``, and a line break as a
character reference such as ``&#10;``.

``add``, ``start`` and ``finish`` hold the system's lock on ``{Recovery file}.lock`` from
the read of the Recovery file to the end of the write. Another command waits a few
seconds for it and is then refused. The system frees the lock when a process ends, so
a file that a crash left behind stops nobody, and the next command removes it.
``status`` only reads and takes no lock.

It exits 0 when it is done, and 2 for an input that it refuses. A refusal changes
nothing in the plan. ``status`` exits 1 while an open row needs the work of a task: a
row that can run, or a row that waits for another task. It exits 0 when no row is
open, or when the approaches gate alone holds each open row back.
"""

import argparse
import contextlib
import os
import re
import sys
import time
import traceback
from collections.abc import Iterator
from graphlib import CycleError, TopologicalSorter
from pathlib import Path
from typing import NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

from atomic_replace import write_text_atomic
from dispatch_preflight import (
    depends_entries,
    header_field,
    named_producers,
    runs_on,
    step_statuses,
)
from markdown_parser import split_row_cells, split_row_raw
from parse_plans import normalize_status
from plan_copies import double_at
from plan_files import files_below
from release_review import _open_locked, _release
from scoped_rules import fence_flags

LOCK_WAIT = 5  # seconds that a command waits for another one on the same Recovery file
LOCK_PAUSE = 0.05  # seconds between two tries

SECTION = "## User-Action Gate"
COLUMNS = ["#", "Task", "Kind", "Repair", "State"]
REPAIR, PLACE, REPORT, LEFT_WORK = KINDS = ("repair", "place", "report", "left")

OPEN, LEFT, CUT_OFF, DONE = "OPEN", "LEFT", "CUT OFF", "DONE"
WHOLE_FILE, REST_CHECKED, RUN_CUT_OFF = "whole file", "rest checked", "cut off"
RUNNING = {WHOLE_FILE: "RUNNING", REST_CHECKED: "RUNNING, rest checked", RUN_CUT_OFF: "RUNNING, cut off"}
IN_FLIGHT = frozenset(RUNNING.values())
STATES = frozenset({OPEN, LEFT, CUT_OFF, DONE}) | IN_FLIGHT

# The task id that starts a file name. It takes no `META`, which marks a task output of a Discovery plan.
_NAMED_ID_RE = re.compile(r"[A-Za-z0-9]+-S\d+-\d+-\d+[A-Za-z]?(?![A-Za-z0-9])")
# A name such as `PN-S02-01-01Jars.md`, which runs on after the number, names no step. It still gets a note.
_ID_START_RE = re.compile(r"[A-Za-z0-9]+-S\d+-\d+-\d")
# {id}-{Agent}-{Task}.md, the name that a build gives a task file. `pick_task_file` weighs it together with the header.
_TASK_FILE_RE = re.compile(rf"{_NAMED_ID_RE.pattern}-(?:Opus|Sonnet|Haiku)-.+\.md")
_SEPARATOR_CELL_RE = re.compile(r":?-+:?")
_SECTION_END_RE = re.compile(r"#{1,2} ")
_LINE_BREAKS = "\n\r\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029"  # each one ends a line for some reader of the file
_REFERENCE_RE = re.compile(r"&#([0-9]+);")
# The characters that a cell holds as a reference. Any other reference is text that a person wrote.
_REFERENCED = {str(ord(char)): char for char in map(chr, range(0x3001)) if char.isspace()} | {"38": "&"}


class InputError(Exception):
    """An input that the script refuses. Nothing is written."""


class Row(NamedTuple):
    number: int
    task: str
    kind: str
    text: str
    state: str
    line: int  # index into the lines of the file

    @property
    def is_open(self) -> bool:
        return self.state != DONE


class Table(NamedTuple):
    path: Path
    raw: bytes
    lines: list[str]
    rows: list[Row]
    header: int  # index of the header line
    end: int  # index of the line after the last row
    gate_status: str  # the status of the approaches gate, empty when the section has no such row


class NewRow(NamedTuple):
    task: str
    kind: str
    text: str
    state: str = OPEN


class Task(NamedTuple):
    path: Path
    text: str
    session: str
    step: tuple[int, str]


# --- A cell ------------------------------------------------------------------


def encode_cell(text: str) -> str:
    """`text` as one line that `decode_cell` turns back into the same text."""
    line = text.replace("&#", "&#38;#")
    start, end = len(line) - len(line.lstrip()), len(line.rstrip())
    # A table reader strips a cell, so the white space at its two ends needs the same care as a line break.
    line = "".join(
        f"&#{ord(char)};" if char in _LINE_BREAKS or not start <= i < end else char for i, char in enumerate(line)
    )
    return line.replace("|", "\\|")


def decode_cell(cell: str) -> str:
    """The text of a cell that `split_row_cells` returned, which holds its pipes unescaped."""
    return _REFERENCE_RE.sub(lambda match: _REFERENCED.get(match.group(1), match.group(0)), cell)


def with_state(line: str, state: str) -> str:
    """The table row `line` with another state. Every other byte of it stays."""
    body = line.removesuffix("\r")
    segments = split_row_raw(body)
    segments[len(COLUMNS)] = f" {state} "
    return "|".join(segments) + line[len(body):]


# --- The table ---------------------------------------------------------------


def _is_separator(line: str) -> bool:
    return all(_SEPARATOR_CELL_RE.fullmatch(cell) for cell in split_row_cells(line))


def _pipe_blocks(lines: list[str], fenced: list[bool], start: int, end: int) -> list[tuple[int, int]]:
    """(first, end) of each run of unfenced lines that start with a pipe."""
    blocks, first = [], None
    for i in range(start, end + 1):
        piped = i < end and not fenced[i] and lines[i].lstrip().startswith("|")
        if piped and first is None:
            first = i
        elif not piped and first is not None:
            blocks.append((first, i))
            first = None
    return blocks


def _gate_status(lines: list[str], blocks: list[tuple[int, int]], path: Path) -> str:
    found = []
    for first, end in blocks:
        header = split_row_cells(lines[first])
        if "Gate" not in header or "Status" not in header:
            continue
        for line in lines[first + 1:end]:
            cells = [cell.strip("*` ") for cell in split_row_cells(line)]
            if len(cells) == len(header) and cells[header.index("Gate")].casefold() == "approaches":
                found.append(cells[header.index("Status")].upper())
    if len(found) > 1:
        raise InputError(f"{path}: {len(found)} gate rows are named `approaches`")
    return found[0] if found else ""


def _read_row(line: str, index: int, path: Path) -> Row:
    place, cells = f"{path}:{index + 1}", split_row_cells(line)
    if len(cells) != len(COLUMNS):
        raise InputError(f"{place}: the row has {len(cells)} cells, not {len(COLUMNS)}")
    number, task, kind, text, state = cells
    if not re.fullmatch(r"[0-9]+", number):
        raise InputError(f"{place}: `{number}` is no row number")
    if kind not in KINDS:
        raise InputError(f"{place}: unknown kind `{kind}`; it takes {', '.join(KINDS)}")
    if state not in STATES:
        raise InputError(f"{place}: unknown state `{state}`; it takes one of {'; '.join(sorted(STATES))}")
    if not text:
        raise InputError(f"{place}: the row has no text")
    return Row(int(number), task, kind, decode_cell(text), state, index)


def parse_table(path: Path, raw: bytes) -> Table:
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise InputError(f"{path}: not UTF-8 text: {exc}") from exc
    lines, fenced = text.split("\n"), fence_flags(text)
    heads = [i for i, line in enumerate(lines) if not fenced[i] and line.split("<!--")[0].strip() == SECTION]
    if len(heads) != 1:
        raise InputError(f"{path}: {len(heads)} sections `{SECTION}`, not one")
    start = heads[0] + 1
    end = next((i for i in range(start, len(lines)) if not fenced[i] and _SECTION_END_RE.match(lines[i])), len(lines))
    blocks = _pipe_blocks(lines, fenced, start, end)
    tables = [block for block in blocks if split_row_cells(lines[block[0]]) == COLUMNS]
    if not tables:
        raise InputError(f"{path}:{heads[0] + 1}: the section has no table `| {' | '.join(COLUMNS)} |`")
    if len(tables) > 1:
        raise InputError(f"{path}:{tables[1][0] + 1}: a second table `| {' | '.join(COLUMNS)} |`")
    first, stop = tables[0]
    if stop < first + 2 or not _is_separator(lines[first + 1]) or len(split_row_cells(lines[first + 1])) != len(COLUMNS):
        raise InputError(f"{path}:{first + 1}: no separator row of {len(COLUMNS)} cells under the header")
    # A row that a blank line or a lost pipe parts from its table would drop out without a word.
    if stop < end and not fenced[stop] and len(split_row_raw(lines[stop])) > 1:
        raise InputError(f"{path}:{stop + 1}: a table row that does not start with a pipe")
    for begin, after in blocks:
        if begin > first and (after < begin + 2 or not _is_separator(lines[begin + 1])):
            raise InputError(f"{path}:{begin + 1}: a table row that belongs to no table")
    rows = [_read_row(lines[i], i, path) for i in range(first + 2, stop)]
    seen: set[int] = set()
    for row in rows:
        if row.number in seen:
            raise InputError(f"{path}:{row.line + 1}: the number {row.number} is repeated")
        seen.add(row.number)
    return Table(path, raw, lines, rows, first, stop, _gate_status(lines, blocks, path))


def new_numbers(rows: list[Row], count: int) -> list[int]:
    first = max((row.number for row in rows), default=0) + 1
    return list(range(first, first + count))


def render(table: Table, states: dict[int, str], added: list[NewRow]) -> str:
    """The text of the file with the new states and the added rows."""
    lines = list(table.lines)
    for row in table.rows:
        if row.number in states:
            lines[row.line] = with_state(lines[row.line], states[row.number])
    ending = "\r" if lines[table.header].endswith("\r") else ""
    new = [
        f"| {number} | {row.task} | {row.kind} | {encode_cell(row.text)} | {row.state} |{ending}"
        for number, row in zip(new_numbers(table.rows, len(added)), added, strict=True)
    ]
    if new and table.end == len(lines):  # the file ends in the table, with no line break after it
        lines[-1] += ending
        new[-1] = new[-1].removesuffix("\r")
    lines[table.end:table.end] = new
    return "\n".join(lines)


@contextlib.contextmanager
def locked(path: Path) -> Iterator[None]:
    """Keep every other command of this script away from `path`. The lock file stands beside it."""
    lock = path.resolve()
    lock = lock.with_name(f"{lock.name}.lock")
    deadline, handle, notes = time.monotonic() + LOCK_WAIT, None, []
    while handle is None:
        problem = None
        try:
            handle = _open_locked(lock, notes, path)
        except (PermissionError, FileNotFoundError) as exc:
            problem = exc  # for a moment, Windows refuses a file that another process is removing
        if handle is None:
            if time.monotonic() >= deadline:
                if problem:
                    raise InputError(f"could not lock {path}, so nothing was written: {problem}") from problem
                raise InputError(f"another command works on {path} and did not end in {LOCK_WAIT} s, "
                                 "so nothing was written; run the command again")
            time.sleep(LOCK_PAUSE)
    try:
        for note in notes:
            print(note, file=sys.stderr)
        yield
    finally:
        _release(handle, lock)


def save(table: Table, states: dict[int, str], added: list[NewRow]) -> None:
    text = render(table, states, added)
    # The lock stops this script alone. A person or an editor can still change the file.
    if table.path.read_bytes() != table.raw:
        raise InputError(f"{table.path}: the file changed while this command ran; run the command again")
    write_text_atomic(table.path, text)


# --- The plan ----------------------------------------------------------------


def _raise(error: OSError) -> None:
    raise error


def _markdown_files(meta_dir: Path) -> list[Path]:
    """Every Markdown file of the plan. A folder that cannot be listed is an error, never an empty one.

    A second plan below the folder, such as a saved one in `Outputs/`, is left out. `files_below` passes over a folder that cannot be listed, so the walk here finds it.
    """
    if not meta_dir.is_dir():
        raise InputError(f"no folder {meta_dir}")
    found = [
        Path(folder) / name
        for folder, _, names in os.walk(meta_dir, onerror=_raise) for name in names if name.endswith(".md")
    ]
    own = set(files_below(meta_dir, outputs=True))
    return sorted(path for path in found if path in own)


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as exc:
        raise InputError(f"{path}: not UTF-8 text: {exc}") from exc


def _has_task_header(path: Path) -> bool:
    """True when the header holds a `**Task ID:**` and a `**Depends On:**` line, each with a value or without one."""
    # A byte that is no UTF-8 text must not hide a task file. The line at the end gives an empty last field a follower.
    text = path.read_bytes().decode("utf-8-sig", errors="replace") + "\n---\n"
    return all(any(header_field(text, name)) for name in ("Task ID", "Depends On"))


def pick_task_file(candidates: list[Path]) -> Path | None:
    """The task file among the files whose names carry the id of one step, or None when no file claims to be it.

    A file with the header of a task file and with its name form wins over every other one. Without such a file, one of
    the two is enough, so a broken task file is picked and refused later, not lost. Two equal claims are refused.
    """
    headed = {path for path in candidates if _has_task_header(path)}
    formed = {path for path in candidates if _TASK_FILE_RE.fullmatch(path.name)}
    claims = sorted(headed & formed or headed | formed)
    if len(claims) > 1:
        places = "".join(f"\n  {path}" for path in claims)
        raise InputError(f"{len(claims)} files claim to be the task file of one step, not one{places}")
    return claims[0] if claims else None


def _note_skipped(path: Path) -> None:
    print(f"note: {path}: the name carries a task id, and the file is not read as a task file", file=sys.stderr)


def find_tasks(meta_dir: Path, files: list[Path]) -> dict[str, Task]:
    """The task files of the plan by task id.

    A candidate stands outside `Outputs/`, and its name starts with a task id. `-02` and `-2` name one step, so the
    candidates are grouped by session and step, and `pick_task_file` picks one of each group. Each other candidate,
    such as a task output in a wrong folder, is skipped with a note on stderr: a refusal would also stop the
    `add --place` that gets it moved.
    """
    steps: dict[tuple[str, tuple[int, str]], list[Path]] = {}
    for path in files:
        if "Outputs" in path.relative_to(meta_dir).parts[:-1]:
            continue
        if named := _NAMED_ID_RE.match(path.name):
            ((_, session, step),) = named_producers(named.group(0))
            steps.setdefault((session, step), []).append(path)
        elif _ID_START_RE.match(path.name):
            _note_skipped(path)
    tasks: dict[str, Task] = {}
    for (session, step), candidates in steps.items():
        path = pick_task_file(candidates)
        for other in candidates:
            if other != path:
                _note_skipped(other)
        if path is None:
            continue
        text = _read_text(path)
        task_id = header_field(text, "Task ID")[0].strip("`* ")
        if task_id != _NAMED_ID_RE.match(path.name).group(0):
            raise InputError(f"{path}: the file name and its **Task ID:** line `{task_id}` name two tasks")
        tasks[task_id] = Task(path, text, session, step)
    return tasks


def _plan_name(session: str) -> str:
    return session.partition("-")[0]


def find_producers(tasks: dict[str, Task]) -> dict[str, set[str]]:
    """Task id to the ids of the tasks that it depends on directly."""
    by_step = {(task.session, task.step): task_id for task_id, task in tasks.items()}
    producers: dict[str, set[str]] = {}
    for task_id, task in tasks.items():
        cell, following = header_field(task.text, "Depends On")
        if not cell or runs_on(following):
            raise InputError(f"{task.path}: the **Depends On:** line is missing, empty or runs onto the next line")
        producers[task_id] = set()
        own_steps = {step for session, step in by_step if session == task.session}
        for entry in depends_entries(cell):
            named = named_producers(entry, own_steps)
            if not named:
                raise InputError(f"{task.path}: the **Depends On:** entry `{entry}` names no task")
            for label, session, step in named:
                producer = by_step.get((session or task.session, step))
                if producer:
                    producers[task_id].add(producer)
                elif _plan_name(session or task.session) == _plan_name(task.session):
                    raise InputError(f"{task.path}: the **Depends On:** entry `{label}` has no task file in the folder")
    return producers


def find_depths(producers: dict[str, set[str]]) -> dict[str, int]:
    """Task id to the length of its longest chain of producers, so a producer is always lower."""
    depths: dict[str, int] = {}
    try:
        for task_id in TopologicalSorter(producers).static_order():
            depths[task_id] = 1 + max((depths[producer] for producer in producers[task_id]), default=-1)
    except CycleError as exc:
        raise InputError(f"the **Depends On:** lines form a circle: {' -> '.join(exc.args[1])}") from exc
    return depths


def find_earlier(producers: dict[str, set[str]]) -> dict[str, set[str]]:
    """Task id to the ids of every task that it depends on, directly or through other tasks."""
    depths = find_depths(producers)
    earlier: dict[str, set[str]] = {}
    for task_id in sorted(producers, key=depths.__getitem__):
        earlier[task_id] = producers[task_id].union(*(earlier[producer] for producer in producers[task_id]))
    return earlier


class Plan(NamedTuple):
    closing: str
    tasks: dict[str, Task]
    table: Table
    meta_dir: Path
    files: list[Path]


def find_recovery(meta_dir: Path, files: list[Path], session: str) -> Path:
    name = f"{session}-Recovery.md"
    found = [path for path in files if path.name == name]
    if len(found) != 1:
        places = "".join(f"\n  {path}" for path in found)
        raise InputError(f"{len(found)} files named {name} under {meta_dir}, not one{places}")
    return found[0]


@contextlib.contextmanager
def open_plan(meta_dir: Path, closing: str, writes: bool) -> Iterator[Plan]:
    """The task files and the table of the plan. Every command starts here, so each one refuses the same faults.

    A command that writes holds the lock from the read of the table to the end of the block.
    """
    named = named_producers(closing)
    if not named or named[0][1] is None or named[0][0] != closing:
        raise InputError(f"--closing `{closing}` is no full task id such as `PN-S02-01-04`")
    files = _markdown_files(meta_dir)
    tasks = find_tasks(meta_dir, files)
    require_task(tasks, closing, "--closing")
    recovery = find_recovery(meta_dir, files, named[0][1])
    with locked(recovery) if writes else contextlib.nullcontext():
        table = parse_table(recovery, recovery.read_bytes())
        for row in table.rows:
            require_task(tasks, row.task, f"{table.path}:{row.line + 1}")
        yield Plan(closing, tasks, table, meta_dir, files)


def require_task(tasks: dict[str, Task], task_id: str, place: str) -> None:
    if task_id not in tasks:
        raise InputError(f"{place}: no task file of `{task_id}` in the folder")


def closing_waits(plan: Plan) -> bool:
    """True while the approaches gate holds the closing task back."""
    status = plan.table.gate_status
    if status not in ("OPEN", "RATIFIED"):
        shown = f"reads `{status}`" if status else "has no row"
        raise InputError(f"{plan.table.path}: the gate `approaches` {shown}; it takes OPEN or RATIFIED")
    return status == "OPEN"


def find_waits(plan: Plan, producers: dict[str, set[str]], task_ids: set[str]) -> dict[str, list[str]]:
    """Each id of `task_ids`, the tasks with an open row, to what it waits for.

    That is each direct producer that does not read COMPLETE, with its status, and each other earlier task
    with an open row. A COMPLETE task keeps its status while it owes a repair, so the status alone is not enough.
    """
    earlier = find_earlier(producers)
    steps: dict[str, dict[tuple[int, str], str]] = {}
    unfinished: dict[str, str] = {}
    for producer in sorted({producer for task_id in task_ids for producer in producers[task_id]}):
        task = plan.tasks[producer]
        recovery = find_recovery(plan.meta_dir, plan.files, task.session)
        if task.session not in steps:
            steps[task.session] = step_statuses(_read_text(recovery))
        status = steps[task.session].get(task.step)
        if status is None:
            raise InputError(f"{recovery}: the table `## Step Completion Status` has no row of {producer}")
        if normalize_status(status.upper()) != "COMPLETE":
            unfinished[producer] = f"{producer} ({status or 'no status'})"
    waits: dict[str, list[str]] = {}
    for task_id in task_ids:
        held = {other: f"{other} (open row)" for other in earlier[task_id] & task_ids}
        held |= {producer: unfinished[producer] for producer in producers[task_id] & unfinished.keys()}
        waits[task_id] = [held[other] for other in sorted(held)]
    return waits


# --- The states --------------------------------------------------------------


def choose_mode(rows: list[Row]) -> str:
    """The mode of a run over the open rows of one task, from their states before the run.

    One wrong place says nothing about the rest of a file, so a `place` row does not count.
    """
    states = {row.state for row in rows if row.kind != PLACE}
    if states & (IN_FLIGHT | {CUT_OFF}):
        return RUN_CUT_OFF
    return REST_CHECKED if states == {LEFT} else WHOLE_FILE


def start_states(rows: list[Row]) -> dict[int, str]:
    mode = choose_mode(rows)
    return {row.number: RUNNING[WHOLE_FILE if row.kind == PLACE else mode] for row in rows}


def finish_states(rows: list[Row], status: str, done: list[int] | None) -> dict[int, str]:
    """The new state of each row in flight. `done` is None when the return names no finished row."""
    states = {}
    for row in rows:
        if status == "COMPLETE":
            finished = done is None or row.number in done
            states[row.number] = DONE if finished else OPEN
        elif status == "PARTIAL":
            # The new row of the kind `left` holds all that is left now, so it replaces the older one.
            finished = row.number in (done or ()) or row.kind == LEFT_WORK
            states[row.number] = DONE if finished else LEFT
        else:
            states[row.number] = CUT_OFF if row.state == RUNNING[RUN_CUT_OFF] else OPEN
    return states


# --- The prompt --------------------------------------------------------------


def _fenced(text: str) -> str:
    """`text` in a fence that no line of it can close."""
    longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
    mark = "`" * max(3, longest + 1)
    return f"{mark}text\n{text}\n{mark}"


def _row_names(rows: list[Row]) -> str:
    return ("row " if len(rows) == 1 else "rows ") + ", ".join(str(row.number) for row in rows)


def prompt_block(rows: list[Row], mode: str, is_closing: bool) -> str:
    """The section of the prompt for a run over `rows`."""
    places = [row for row in rows if row.kind == PLACE]
    others = [row for row in rows if row.kind != PLACE]
    rules = []
    if others and is_closing:
        rules.append(f"Do the work of {_row_names(others)}.")
    elif others and mode == REST_CHECKED:
        rules += [
            f"The last run returned PARTIAL. Do the work of {_row_names(others)}, and take the rest of your files as checked.",
            ("Open only the Required Context files that this work needs. "
             "This sentence wins over an instruction to read every listed file."),
        ]
    elif others:
        cut_off = mode == RUN_CUT_OFF
        rules.append(
            f"{'The last run never returned. ' if cut_off else ''}Do the work of {_row_names(others)}, "
            "and go over the whole of your files with all the rules of your task file."
        )
        if cut_off:
            rules.append("In your status block, name every work item, decision, convention and section of your files.")
    if places:
        rules += [
            f"For {_row_names(places)}, repair that place and change nothing else in the file. Read no source for it.",
            "When such a row names an old and a new path, you may write both and remove the old file.",
            f"No change report is due for {_row_names(places)}.",
        ]
    rules.append("In your status block, name the number of each row that is finished.")
    if others:
        rules += [
            "Also name each work item, decision, convention and section that this run added, changed or moved.",
            "Also name each work item, decision, convention and section that a row names.",
            "Also name each overflow file of your part.",
            "When you return PARTIAL, also name all that is left, unread sources and unchecked items included.",
        ]
        if not is_closing and mode != RUN_CUT_OFF:
            rules.append("When this run changed no text of your files, write `nothing changed` in your status block.")
    listed = [f"Row {row.number}, kind `{row.kind}`:\n\n{_fenced(row.text)}" for row in rows]
    work = "\n".join(f"- {rule}" for rule in rules)
    return "\n\n".join(["## Repairs", "Each row below is work for this run.", *listed, f"What to do:\n\n{work}"])


# --- The commands ------------------------------------------------------------


def _read_piped(args: argparse.Namespace) -> bytes:
    """The bytes of stdin when an option names it. A text-mode stdin decodes a pipe with the code page of the console."""
    named = [getattr(args, option, None) for option in ("text_file", "left_file", "changed_file")]
    return sys.stdin.buffer.read() if "-" in named else b""


def _read_input(name: str, piped: bytes) -> str:
    """The text of a file or of stdin, without the line break that ends the file."""
    try:
        text = (piped if name == "-" else Path(name).read_bytes()).decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise InputError(f"{name}: not UTF-8 text: {exc}") from exc
    if not text.strip():
        raise InputError(f"{name}: the text is empty")
    return text.removesuffix("\n").removesuffix("\r") if text.endswith("\n") else text


def _cmd_add(plan: Plan, args: argparse.Namespace) -> int:
    row = NewRow(args.task, PLACE if args.place else REPAIR, _read_input(args.text_file, args.piped))
    save(plan.table, {}, [row])
    print(new_numbers(plan.table.rows, 1)[0])
    return 0


def _cmd_start(plan: Plan, args: argparse.Namespace) -> int:
    is_closing = args.task == plan.closing
    if is_closing:
        if closing_waits(plan):
            raise InputError(f"{args.task} waits, because the gate `approaches` reads OPEN")
        # Its first run has no row of its own, and it too would fold answers into a part that is about to change.
        earlier = find_earlier(find_producers(plan.tasks))[args.task]
        owing = [row for row in plan.table.rows if row.is_open and row.task in earlier]
        if owing:
            named = "; ".join(
                f"{task_id} ({_row_names([row for row in owing if row.task == task_id])})"
                for task_id in sorted({row.task for row in owing})
            )
            raise InputError(f"{args.task} waits, because a task that it depends on has an open row: {named}")
    rows = [row for row in plan.table.rows if row.task == args.task and row.is_open]
    if not rows:
        print(f"{args.task} has no open row, so nothing is written")
        return 0
    save(plan.table, start_states(rows), [])
    print(prompt_block(rows, choose_mode(rows), is_closing))
    return 0


def _check_finish(args: argparse.Namespace, rows: list[Row], report_due: bool, is_closing: bool) -> None:
    """Refuse a return that lacks a text or carries one that no row would hold."""
    numbers = {row.number for row in rows}
    unknown = [number for number in args.done or () if number not in numbers]
    if unknown:
        raise InputError(f"--done names {', '.join(map(str, unknown))}, which is not in flight for {args.task}")
    if args.done is not None and args.status == "BLOCKED":
        raise InputError("--done takes no BLOCKED return, because such a run finishes no row")
    only_places = bool(rows) and all(row.kind == PLACE for row in rows)
    if args.status == "PARTIAL" and only_places and args.left_file is not None:
        raise InputError("a PARTIAL return of a run over `place` rows alone takes no --left-file, because the open "
                         "rows hold the work; name the finished rows with --done")
    if args.status == "PARTIAL" and not only_places and args.left_file is None:
        raise InputError("a PARTIAL return needs --left-file with all that is left")
    if args.status != "PARTIAL" and args.left_file is not None:
        raise InputError(f"a {args.status} return takes no --left-file; record left work as PARTIAL")
    after_cut_off = any(row.state == RUNNING[RUN_CUT_OFF] for row in rows)
    # A blocked run of the mode `cut off` leaves its rows in that mode, and the next run then names everything.
    excused = args.status == "BLOCKED" and after_cut_off
    if report_due and not excused and args.changed_file is None and not args.unchanged:
        raise InputError(f"a {args.status} return with rows needs --changed-file with the change report, or --unchanged")
    if (args.changed_file is not None or args.unchanged) and not rows and not is_closing:
        raise InputError(f"no row of {args.task} is in flight, so a change report would be lost; "
                         "run `start` before a repair, and leave --changed-file and --unchanged out for a first run")
    if args.unchanged and after_cut_off:
        raise InputError("--unchanged does not fit a run after one that was cut off, because no report ever named "
                         "what that one changed; --changed-file is needed")
    if args.left_file == "-" and args.changed_file == "-":
        raise InputError("only one text can come from stdin")


def _cmd_finish(plan: Plan, args: argparse.Namespace) -> int:
    is_closing = args.task == plan.closing
    rows = [row for row in plan.table.rows if row.task == args.task and row.state in IN_FLIGHT]
    report_due = not is_closing and any(row.kind != PLACE for row in rows)
    _check_finish(args, rows, report_due, is_closing)
    added = []
    if args.left_file is not None:
        added.append(NewRow(args.task, LEFT_WORK, _read_input(args.left_file, args.piped), LEFT))
    report = None if args.changed_file is None else _read_input(args.changed_file, args.piped)
    if report is not None and report_due:
        producers = find_producers(plan.tasks)
        text = f"{args.task} returned {args.status} and changed what this report names. Follow it in your files.\n\n{report}"
        added += [
            NewRow(task_id, REPORT, text)
            for task_id in sorted(plan.tasks) if args.task in producers[task_id] and task_id != plan.closing
        ]
    states = finish_states(rows, args.status, args.done)
    if states or added:
        save(plan.table, states, added)
    else:
        print(f"no row of {args.task} is in flight, so nothing is written")
    for number, state in states.items():
        print(f"row {number}: {state}")
    for number, row in zip(new_numbers(plan.table.rows, len(added)), added, strict=True):
        print(f"row {number}: new, kind `{row.kind}`, for {row.task}: {row.state}")
    if report is not None and not report_due:
        why = "it is the closing task" if is_closing else "only `place` rows were in flight"
        print(f"the change report of {args.task} adds no row, because {why}")
    elif args.unchanged:
        print(f"{args.task} changed nothing, so no dependent got a row")
    elif report is not None and not any(row.kind == REPORT for row in added):
        print(f"the change report adds no row, because no task but the closing task depends on {args.task}")
    return 0


def _status_line(row: Row, waits: list[str]) -> str:
    first, *more = row.text.strip().splitlines()
    shown = first if len(first) <= 100 else first[:100].rstrip()
    held = f"waits for {', '.join(waits)} | " if waits else ""
    line = (f"row {row.number} | {row.task} | {row.kind} | {row.state} | {held}"
            f"{shown}{' ...' if more or shown != first else ''}")
    if row.state in IN_FLIGHT:
        line += ("\n  when no run of this task is in flight now: a run that began was cut off, so use `start`; when the spawn "
                 "itself was refused, no run began, so dispatch with the block that `start` printed")
    return line


def _cmd_status(plan: Plan, args: argparse.Namespace) -> int:
    producers = find_producers(plan.tasks)
    depths = find_depths(producers)
    rows = sorted((row for row in plan.table.rows if row.is_open), key=lambda row: (depths[row.task], row.number))
    waits = find_waits(plan, producers, {row.task for row in rows})
    held = [row for row in rows if row.task == plan.closing]
    if held and not closing_waits(plan):
        held = []
    waiting = [row for row in rows if waits[row.task] and row not in held]
    ready = [row for row in rows if row not in held and row not in waiting]
    print(f"open rows that can run: {len(ready)}")
    for row in ready:
        print(_status_line(row, []))
    if waiting:
        print(f"rows that wait for another task: {len(waiting)}")
        for row in waiting:
            print(_status_line(row, waits[row.task]))
    if held:
        print(f"rows that wait for the gate `approaches`: {len(held)}")
        for row in held:
            print(_status_line(row, waits[row.task]))
    # An answer of the user opens the gate. Every other open row needs the work of a task.
    return 1 if ready or waiting or any(waits[row.task] for row in held) else 0


# --- The command line --------------------------------------------------------


def _numbers(value: str) -> list[int]:
    """The numbers of `--done`. An empty value says that no row is finished."""
    parts = [part.strip() for part in value.split(",")] if value.strip() else []
    if not all(re.fullmatch(r"[0-9]+", part) for part in parts):
        raise argparse.ArgumentTypeError(f"{value!r} is no list of row numbers such as 1,3")
    return [int(part) for part in parts]


def build_parser() -> argparse.ArgumentParser:
    # No abbreviation: a misspelled flag must fail, never be read as another one.
    parser = argparse.ArgumentParser(description="Keep the Repairs table of a Discovery plan.", allow_abbrev=False)
    parser.add_argument("--meta-dir", required=True, type=Path, metavar="DIR", help="the Meta-{Abbrev} folder of the plan")
    parser.add_argument("--closing", required=True, metavar="ID", help="the id of the closing task, such as PN-S02-01-04")
    commands = parser.add_subparsers(dest="command", required=True)

    command = commands.add_parser("add", help="add one OPEN row and print its number", allow_abbrev=False)
    command.add_argument("--task", required=True, metavar="ID", help="the task that must act")
    command.add_argument("--place", action="store_true",
                         help="the row is one wrong place, such as an open code fence or a file in a wrong folder")
    command.add_argument("--text-file", required=True, metavar="FILE", help="the text of the row, or - for stdin")
    command.set_defaults(func=_cmd_add)

    command = commands.add_parser(
        "start", help="set the open rows of a task to in flight and print the block for its prompt", allow_abbrev=False)
    command.add_argument("--task", required=True, metavar="ID", help="the task, with no run of it in flight")
    command.set_defaults(func=_cmd_start)

    command = commands.add_parser("finish", help="record what a run returned", allow_abbrev=False)
    command.add_argument("--task", required=True, metavar="ID", help="the task that returned")
    command.add_argument("--status", required=True, choices=("COMPLETE", "PARTIAL", "BLOCKED"))
    command.add_argument("--done", type=_numbers, metavar="N,N",
                         help="the finished rows; without it, COMPLETE finishes every row in flight and PARTIAL none")
    command.add_argument("--left-file", metavar="FILE",
                         help="all that a PARTIAL return left, or - for stdin; a run over `place` rows alone takes none")
    changes = command.add_mutually_exclusive_group()
    changes.add_argument("--changed-file", metavar="FILE", help="the change report of the run, or - for stdin")
    changes.add_argument("--unchanged", action="store_true",
                         help="the run changed nothing in its files, so no dependent gets a row; "
                              "refused for a run after one that was cut off")
    command.set_defaults(func=_cmd_finish)

    command = commands.add_parser(
        "status", allow_abbrev=False,
        help="print the open rows, producers first; exit 1 while one can run or waits for another task")
    command.set_defaults(func=_cmd_status)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", newline="\n")  # the text of a row leaves with its own line breaks
    if said := double_at(args.meta_dir):
        print(f"error: {said}", file=sys.stderr)
        return 2
    try:
        args.piped = _read_piped(args)  # before the lock, so a slow pipe holds no other command back
        with open_plan(args.meta_dir, args.closing, writes=args.command != "status") as plan:
            if "task" in args:
                require_task(plan.tasks, args.task, "--task")
            return args.func(plan, args)
    except (InputError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
    except Exception:  # noqa: BLE001 -- the default exit code 1 would read as `an open row needs work`
        traceback.print_exc()
    return 2


if __name__ == "__main__":
    sys.exit(main())
