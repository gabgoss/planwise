"""Read the files of one plan into a graph of its tasks, and say what an open gate holds.

`load_graph` reads a plan folder. The graph has one node per task and one end node per session.
A need is an order: a task waits until each node it needs is complete. A path edge is no order:
while a task is held, it also holds each later task that reads or writes a path it writes.

Three queries read the graph. `held_closure` lists what stands behind a set of open nodes,
`runnable_tasks` sorts the tasks of one session, and `held_sessions` names the sessions that a
hold stops as a whole.

The rule for text that cannot be read: it holds work and never releases it. A task whose
`**Depends On:**` header cannot be read needs every earlier task, and a session whose
`**Prerequisite:**` line cannot be read needs every earlier session. Each such state adds one
line to `PlanGraph.warnings`. The readings of the headers, the registers and the paths come from
the scripts that check a dispatch, so the graph and those checks agree.

An entry of the Depends On header can also name a whole earlier session, such as `cross-session: PNT-S01-02`.
The task then needs each task of that session and its end. Such an entry is read only in a header that
holds full ids alone, with no note and no short number, because other text can name a second session.

Such a need is a fallback, and it never closes a circle. The needs that the plan states stand first.
Then each fallback is added in plan order, unless its target already waits for the node, and a
warning names each one that was left out. A circle of stated needs stays, because no reader can tell
which line is wrong: its open tasks keep waiting, and one warning names all nodes that wait for each
other.

The Prerequisite line of a session is read when it has the plain form: the names of what must be
complete, with status words and a short note. Two examples:

    **Prerequisite:** PNT-S01-02 and PNT-S02-01 COMPLETE (the ledger exists)
    **Prerequisite:** Sprints 01-03 COMPLETE

- Write a name as a full session id, as `Session-NN` for a session of the same sprint, as `Session-NN
  of Sprint-MM`, as `Sprint-MM Session-NN`, or as sprints: `Sprint-MM`, `Sprints 02 and 03`, `Sprints
  01, 02, and 04`, `Sprints 01-04`. The folder name may follow the number, as in `Session-NN-Alpha`.
  A list or a range needs the plural `Sprints`. `Sprint-MM-NN` is prose, because it often means session
  NN of sprint MM.
- Join names with a comma, `and`, `&`, `+` or a semicolon. Write each name in full. For a session of
  another sprint, write `Session-NN of Sprint-MM` and never `Sprint-MM, Session-NN`.
- After a name may stand `COMPLETE`, `COMPLETED`, `done`, `closed`, `committed`, `all`, `both`, `is` or
  `are`, a date as `on 2030-01-15` or in brackets, and a note in brackets. A full stop may end the line.
- A note holds no digit, no bracket, no session or sprint word, no number word up to `twelve`, and no
  word that can widen the list, such as `before`, `all`, `other`, `remaining` or `above`. It does not
  start with a word that adds or sets a condition, such as `and`, `plus`, `with` or `if`.
- The line stands alone. It is prose when the text above the first `## ` heading holds a second
  Prerequisite line, or when the next line that is not blank is bold text and no `**Name:**` header.

Each named session is a stated need, also a later one, which adds a warning. `Sprint-MM Session-NN`
names one session, and the others of that sprint are fallbacks, which a warning names. `none` as the
first word is no need, and a warning quotes the line when it goes on to name a session.

Any other line is prose, and gives no stated need. The session waits for every earlier session by
fallbacks. A later session that the prose names gives a need after the fallbacks. It is left out, with
a warning, when that session already waits for this one.

This is a library. Every function only reads, and none prints. `load_graph` raises an `OSError`
when it cannot list the plan folder. A query raises a `KeyError` for an id the graph lacks,
because an unknown id would otherwise hold nothing.

A path with a wildcard or a placeholder meets each path it can stand for. A register row whose
producer cannot be read holds its consumers. A producer cell that reads `external` is no need and
adds no warning, because nothing in the plan makes that value.

Cannot see:
- a need that no header, register row, prerequisite or shared path states;
- text in a bracketed note, unless it holds a full task id, such as `- (after task 02)`: the author
  states that the task has no dependency;
- a session that a note names by its folder name alone, such as `(Beta too)`, and a note that asks for
  more work in words that no rule above lists, such as `(the ledger needs a review)`;
- which later session prose means by a `Session-NN` beside the name of another sprint: it gives no need;
- a condition after the word `none`: the word counts, and a warning quotes a line that names a session;
- the other tasks of a session whose end was left out as a fallback: one task of it waits for this
  node, so the node waits for none of them;
- a register consumer in words that hold no id and no number, such as `external` or `the user`,
  also beside an id, a row whose consumers belong to another plan, and a later table of the section
  with other columns;
- a Required Context cell that names no path, beside a cell that does: the example table of the
  section has such cells in every task file;
- a write that an Output states only as its `Outputs/` folder: each task writes a report there;
- a path relative to a folder that the other path names in front of a wildcard, such as `a.md` for
  `docs/**`;
- a Markdown file of a session folder that has no task id in its name and no Task ID header;
- the state of a session beyond its Status line, when the plan has no tracking table;
- that a task of a session is open when the tracking row of the session reads complete: the row
  decides, so no later task waits for that task, and a warning names it. A gate on the task still holds.
"""

import os
import posixpath
import re
import sys
from collections import Counter
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from typing import NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__
from check_prior_sprint_outputs import (
    is_complete,
    only_mentions_complete,
    plan_group_files,
    read_plan_tracking_rows,
)
from dispatch_preflight import (
    _REMOTE_PREFIX_RE,
    BLIND_PROMPT_SUFFIX,
    declares_no_output,
    depends_entries,
    enumerated_sprints,
    header_field,
    named_producers,
    normalise_path,
    required_context_outputs,
    runs_on,
    shared_writes,
    span_path,
    step_statuses,
    unfenced,
    write_targets,
)
from markdown_parser import fenced_lines, retried_cells, split_row_cells
from parse_plans import normalize_status
from resolve_next_session import scan_orchestrations, session_key
from scaffold_depends import (
    _CONSUMES_TABLE,
    _ID,
    _KEYS_TABLE,
    MASTER_FILE_RE,
    register_cuts,
    register_pairs,
)
from token_saver_scan import parse_required_context, resolve_context_path

_ORCHESTRATION = "-Orchestration.md"
_MASTER_PLAN = "-Master-Plan.md"
_SIGNOFF = "Sprint-Signoff.md"
_SESSION_ID_RE = re.compile(r"(.+)-S(\d+)-(\d+)\Z")
_FILE_ID_RE = re.compile(r"(.+-S\d+-\d+-\d+[A-Za-z]?)-")
_CODE_SPAN_RE = re.compile(r"`([^`]+)`")
_LINK_RE = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")

# More shapes of an id in a register cell. `scaffold_depends` holds the ones it reads too.
_BARE_SESSION_RE = re.compile(r"(?<![\w-])E?S\d+-\d+", re.IGNORECASE)
_BARE_TASK_OR_SESSION_RE = re.compile(r"\b(?:task|session|step)s?[\s-]*\d", re.IGNORECASE)
_CUT_ID_RE = re.compile(r"[–-]\d")
_EXTERNAL_RE = re.compile(r"external\b", re.IGNORECASE)

# A Prerequisite header at any place where a line can hold one, and a line that opens with a `**Name:**` header.
_PREREQUISITE_RE = re.compile(r"(?:^|\|)[\s>*+-]*\*\*Prerequisite(?::\*\*|\*\*:)", re.IGNORECASE)
_HEADER_RE = re.compile(r"\*\*(?![^*]*S\d+-\d)[^*:]+(?::\*\*|\*\*:)")

# The plain form of a Prerequisite line. The module docstring states it for the author of a plan.
_NUMBER = r"\d{1,2}(?!\d)"
_TITLE = r"(?:-(?!E?SP?\d)[A-Z][A-Za-z0-9]*)?"  # the name after the number of a folder
_SPRINTS = rf"{_NUMBER}(?:\s*(?:[–—-]|\bto\b)\s*{_NUMBER})?"
_NAME = (
    rf"(?<![\w-])(?:(?P<id>{_ID})"
    rf"|(?i:Sprint(?:\s+|-))(?P<before>{_NUMBER}){_TITLE}\s+(?i:Session)-(?P<beside>{_NUMBER}){_TITLE}"
    rf"|(?i:Session)-(?P<single>{_NUMBER}){_TITLE}\s+(?i:of\s+Sprint(?:\s+|-))(?P<of>{_NUMBER}){_TITLE}"
    rf"|(?i:Session)-(?P<bare>{_NUMBER}){_TITLE}"
    # `enumerated_sprints` reads both forms whole. The first one is `Sprints 01, 02, and 04`.
    rf"|(?P<sprints>(?i:Sprints\s+{_NUMBER}(?:\s*,\s*{_NUMBER})+\s*,\s*and\s+{_NUMBER}"
    rf"|Sprints?(?:\s+|-){_SPRINTS}(?:\s*(?:,|&|\band\b)\s*{_SPRINTS})*)){_TITLE})(?!\w)"
)
_NAME_RE = re.compile(_NAME)
_DATE = r"\d{4}-\d{2}-\d{2}"
_ADDS = r"and|plus|with|also|including|together|as|or|but|if|unless|when|once"  # no note starts with one
_WIDENS = (r"before|earlier|previous|prior|preceding|rest|others?|everything|all|each|every|except|until|after"
           r"|remaining|whole|entire|any|both|predecessors?|above|below|following|signoff|ones"
           r"|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve")
_NOTE = rf"\((?![^\w()]*(?:{_ADDS})\b)(?![^()]*(?:session|sprint|\b(?:{_WIDENS})\b))[^()\[\]{{}}<>\d]+\)"
_AFTER = (rf"(?i:\s+(?:COMPLETED?|done|closed|committed|all|both|is|are)\b|\s+on\s+{_DATE}(?![\w-])|\s*\({_DATE}\)"
          rf"|\s*{_NOTE})*")
_LIST_SIGN = r"(?i:\s*,\s*and\s+|\s*[,;&+]\s*|\s+and\s+)"
# `Sprint-MM-NN` and `Sprint MM and NN`: a second number after the singular word.
_NOT_ONE_SPRINT = rf"(?!(?i:Sprint(?:\s+|-){_NUMBER}\s*(?:[–—,&-]|to\b|and\b)\s*{_NUMBER})(?!\w))"
_ONE_NAME = _NOT_ONE_SPRINT + re.sub(r"\?P<\w+>", "?:", _NAME) + _AFTER
_PLAIN_RE = re.compile(rf"{_ONE_NAME}(?:{_LIST_SIGN}{_ONE_NAME})*\s*\.?")
# What names a session after the word `none`. `first session` only gives the reason.
_NAMED_AFTER_NONE_RE = re.compile(
    r"(?<![A-Za-z0-9])E?S\d+-\d|(?<!first )(?:session|sprint)|(?:session|sprint)s?[\s-]*\d", re.IGNORECASE)

# The shapes of a path that stands for more than one file, or that carries more than the path.
_WILD_RE = re.compile(r"\*\*/|\*+|\?|\{[^{}]*\}|<[^<>]*>|\[[^\[\]]*\]|[{<\[].*\Z|\$\w+|%\w+%")
_CHOICE_RE = re.compile(r"\{([^{}]*,[^{}]*)\}")
_RELATIVE_RE = re.compile(r"\A(?:\.{1,2}/|~/)+")
_ANCHOR_RE = re.compile(r"(\.\w+)(?:#\S*|::\S*|:\d\S*)\Z")
_MOST_CHOICES = 64


@dataclass
class Node:
    """One task, or the end of one session."""

    id: str
    session: str
    kind: str  # "task" or "end"
    path: Path | None = None
    status: str = ""
    complete: bool = False
    reads: set[str] | None = None  # None: they cannot be known
    writes: set[str] | None = None
    needs: dict[str, str] = field(default_factory=dict)  # needed node id -> the reason


@dataclass
class PlanGraph:
    """The nodes of a plan in plan order (sprint, session, task), and what could not be read."""

    nodes: dict[str, Node] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


class TaskLists(NamedTuple):
    """The task ids of one session, each in exactly one list, in plan order."""

    runnable: list[str]
    waiting: list[str]
    held: list[str]
    complete: list[str]


@dataclass
class _Session:
    """What the loader knows of one session while it reads the plan."""

    numbers: tuple[int, int]
    id: str
    path: Path | None = None  # the Orchestration, or None for a tracking row with no folder
    tasks: dict[tuple[int, str], str] = field(default_factory=dict)  # step key -> node id

    @property
    def end(self) -> str:
        return f"{self.id}-END"


def _outside_brackets(text: str) -> str:
    """`text` with no bracketed note, backtick or bold marker."""
    depth, kept = 0, []
    for char in text.replace("`", "").replace("**", ""):
        if char == "(":
            depth += 1
        elif char == ")" and depth:
            depth -= 1
        elif not depth:
            kept.append(char)
    return "".join(kept).strip()


def _beside_prerequisite(text: str) -> str:
    """What the header block adds to its Prerequisite line: each further Prerequisite line, or bold text
    directly under the line that is no header of its own. An empty text means that the line stands alone."""
    block = []
    for line in unfenced(text.splitlines()):
        if line.startswith("## "):
            break
        block.append(line.strip())
    places = [i for i, line in enumerate(block) for _ in _PREREQUISITE_RE.finditer(line)]
    if len(places) > 1:
        return " / ".join(block[i] for i in dict.fromkeys(places[1:]))
    under = next(filter(None, block[places[0] + 1:]), "") if places else ""
    return under if under.startswith("**") and not _HEADER_RE.match(under) else ""


def _split_session_id(text: str) -> tuple[str, int, int] | None:
    m = _SESSION_ID_RE.match(text)
    return (m.group(1).casefold(), int(m.group(2)), int(m.group(3))) if m else None


def _full_task_id(text: str) -> tuple[tuple[str, int, int], tuple[int, str]] | None:
    """The session and the step key of a whole or lettered full task id, else ``None``."""
    for _label, session, step in named_producers(text):
        if session is not None:
            return _split_session_id(session), step
    return None


class _Named(NamedTuple):
    """The sessions that the names in a Prerequisite line stand for."""

    needs: dict[str, None]  # the end node of each named session, the own one left out
    beside: dict[str, None]  # the other sessions of the sprint, for `Sprint-MM Session-NN`
    own: list[str]  # each name of the own session or the own sprint
    lost: list[str]  # why a name stands for no session


class _Cell(NamedTuple):
    """What one register cell names."""

    tasks: list  # (session key, step key) of each full task id
    sessions: list  # each session of the plan it names
    between: list[str]  # the task ids that a range or a list adds to the ids it spells out
    whole: bool  # false when a range or a list adds to the ids
    prose: bool  # true when an entry names nothing: as a producer it may hide a need


def _register_rows(lines: list[str], table: tuple):
    """``(row, columns, width)`` for each row of each table in a register section, fences left out.

    ``columns`` holds the places of the producer and the consumer. It is ``None`` for a row whose
    columns are unknown: a row with no header, or the first table with other column names. A later
    table with other names is no register.
    """
    heading, *names, _default = table
    title = re.compile(rf"{re.escape(heading[3:])}\b", re.IGNORECASE)
    fenced = fenced_lines(lines)
    level, blocks, block = 0, [], None
    for i, line in enumerate(lines):
        mark = None if i in fenced else re.match(r"(#{1,6})\s+(.*)", line)
        if mark and title.match(mark.group(2)):
            level = min(level, len(mark.group(1))) or len(mark.group(1))
        elif mark and len(mark.group(1)) <= level:
            level = 0
        if not level or i in fenced or not line.lstrip().startswith("|"):
            block = None
            continue
        if block is None:
            blocks.append(block := [])
        block.append(line.strip())
    for place, block in enumerate(blocks):
        header = split_row_cells(block[0])
        if len(block) < 2 or not set("".join(split_row_cells(block[1]))) <= set("-: "):
            yield from ((row, None, 0) for row in block)
        elif all(name in header for name in names):
            columns = [header.index(name) for name in names]
            yield from ((row, columns, len(header)) for row in block[2:])
        elif place == 0:
            yield from ((row, None, 0) for row in block[2:])


class _Loader:
    """One reading of a plan folder. `load` returns the graph."""

    def __init__(self, plan_root: Path, project_root: Path):
        self.root = plan_root
        self.project = project_root
        self.graph = PlanGraph()
        self.sessions: dict[tuple[int, int], _Session] = {}
        self.texts: dict[str, str] = {}  # task id -> the text of its file
        self.forced: dict[str, str] = {}  # node id -> why it needs every earlier task
        self.later: dict[str, dict[str, str]] = {}  # node id -> the later sessions that prose names
        self.fallbacks: dict[str, dict[str, str]] = {}  # node id -> the needs for text that cannot be read
        self.master: Path | None = None

    def warn(self, text: str) -> None:
        self.graph.warnings.append(text)

    def read(self, path: Path, who: str) -> str | None:
        """The text of a file, or ``None`` with a warning when it cannot be read."""
        try:
            return path.read_text(encoding="utf-8")
        except (OSError, UnicodeError) as exc:
            self.warn(f"{who}: cannot read {path.name}: {exc}")
            return None

    def need(self, node: str, needed: str, reason: str) -> None:
        """Add a need. Until `add_fallbacks` runs, only the needs that the plan states come here."""
        self.graph.nodes[node].needs.setdefault(needed, reason)

    def fall_back(self, node: str, needed: str, reason: str) -> None:
        """A need for text that cannot be read. `add_fallbacks` adds it when it closes no circle."""
        self.fallbacks.setdefault(node, {}).setdefault(needed, reason)

    def force(self, node: str, reason: str) -> None:
        self.forced.setdefault(node, reason)

    def load(self) -> PlanGraph:
        os.listdir(self.root)  # the one error that a caller sees
        self.find_sessions()
        for session in self.ordered():
            self.add_nodes(session)
        for session in self.ordered():
            self.read_headers(session)
            self.read_prerequisite(session)
        for session in self.ordered():
            still_open = [tid for tid in session.tasks.values() if not self.graph.nodes[tid].complete]
            if still_open and self.graph.nodes[session.end].complete:
                self.warn(f"{session.id}: the session reads complete, but these tasks do not: {', '.join(still_open)}")
        self.read_registers()
        self.add_signoffs()
        self.warn_circles()  # the needs that follow close no circle
        self.add_forced()
        self.add_fallbacks()
        self.add_later()  # last, so that a mention in prose gives way to a fallback of the later session
        return self.graph

    def ordered(self) -> list[_Session]:
        return [self.sessions[numbers] for numbers in sorted(self.sessions)]

    def before(self, session: _Session) -> list[_Session]:
        return [other for other in self.ordered() if other.numbers < session.numbers]

    # --- the sessions and their status --------------------------------------

    def find_sessions(self) -> None:
        """The sessions on disk, then the tracking rows with no folder, and each session's status."""
        found = scan_orchestrations(self.root)
        for numbers, path in found.items():
            self.sessions[numbers] = _Session(numbers, path.name.removesuffix(_ORCHESTRATION), path)
        used = set(found.values())
        for path in sorted(self.root.glob(f"Sprint-*/Session-*/*{_ORCHESTRATION}")):
            if path not in used:
                self.warn(f"{path.name.removesuffix(_ORCHESTRATION)}: this Orchestration is not in the graph, "
                          f"because its name gives no session number or another file has the same one: {path.name}")
        covered = {path.parent for path in used}
        for folder in sorted(self.root.glob("Sprint-*/Session-*")):
            if folder.is_dir() and folder not in covered:
                self.warn(f"{folder.name}: this session folder holds no Orchestration, so its tasks are not in the "
                          f"graph: {folder.relative_to(self.root).as_posix()}")

        masters = sorted(self.root.glob(f"*{_MASTER_PLAN}"))
        prefixes = Counter(_SESSION_ID_RE.sub(r"\1", session.id) for session in self.sessions.values())
        abbrev = prefixes.most_common(1)[0][0] if prefixes else None
        self.master = next((path for path in masters if path.name == f"{abbrev}{_MASTER_PLAN}"), None)
        if self.master is None and masters:
            self.master = masters[0]
        for path in masters:
            if path != self.master:
                self.warn(f"the plan: a second Master Plan is not read: {path.name}")
        if self.master is None:
            self.warn("the plan: no Master Plan, so no tracking table and no Contract Keys table is read")
        elif abbrev is None:
            abbrev = self.master.name.removesuffix(_MASTER_PLAN)

        rows, readable = None, True
        if self.master is not None:
            group = plan_group_files(self.master)
            texts = [self.read(path, "the plan") for path in group]  # each unreadable file gets its warning
            readable = None not in texts
            if readable:
                rows = read_plan_tracking_rows(group)
                if rows is None and any("## Session Completion Tracking" in text for text in texts):
                    self.warn("the plan: cannot read the tracking table, so the Status line of each Orchestration "
                              "decides")
        cells: dict[tuple[int, int], list[str]] = {}
        for row in rows or []:
            numbers = session_key(row[0], row[1]) if len(row) >= 3 else None
            if numbers is None:
                self.warn(f"the tracking table: this row names no session: {' | '.join(row)}")
                continue
            cells.setdefault(numbers, []).append(row[2])
            if numbers not in self.sessions:
                sid = f"{abbrev}-S{numbers[0]:02d}-{numbers[1]:02d}"
                self.sessions[numbers] = _Session(numbers, sid)
                self.warn(f"{sid}: no Orchestration on disk for the tracking row: {row[0]} | {row[1]}")

        self.statuses: dict[tuple[int, int], tuple[str, bool]] = {}
        for numbers, session in self.sessions.items():
            if rows is not None:
                states = cells.get(numbers, [])
                if not states:
                    self.warn(f"{session.id}: no row in the tracking table, so the session counts as open")
                # Two rows for one session: each must read complete, and each other one gets its warning.
                done = [self.reads_complete(session, text) for text in states]
                self.statuses[numbers] = (states[-1] if states else "",
                                          bool(states) and all(done))
            elif not readable:
                self.statuses[numbers] = ("", False)

    def reads_complete(self, session: _Session, status: str) -> bool:
        """Whether a session status reads complete. A status that only holds the word further on,
        such as `PARTIAL (2 of 3 tasks COMPLETE)`, counts as open and gets a warning."""
        if is_complete(status):
            return True
        if only_mentions_complete(status):
            self.warn(f"{session.id}: the status holds the word complete but does not start with it, so the session "
                      f"counts as open: {status}")
        return False

    # --- the nodes ----------------------------------------------------------

    def add_nodes(self, session: _Session) -> None:
        """The task nodes of one session in step order, then its end node."""
        steps: dict[tuple[int, str], str] = {}
        files: dict[tuple[int, str], Node] = {}
        if session.path is not None:
            recovery = session.path.with_name(f"{session.id}-Recovery.md")
            text = self.read(recovery, session.id)
            if text is not None:
                steps = step_statuses(text)
                if not steps:
                    self.warn(f"{session.id}: no step row can be read in {recovery.name}")
            files = self.task_files(session)
            for step in sorted(files.keys() | steps.keys()):
                if step in files:
                    if steps and step not in steps:
                        self.warn(f"{files[step].id}: no step row in {recovery.name}, so the task counts as open")
                    continue
                tid = f"{session.id}-{step[0]:02d}{step[1]}"
                files[step] = Node(tid, session.id, "task")
                self.warn(f"{tid}: no task file for the step row in {recovery.name}: {step[0]}{step[1]}")
                self.force(tid, "its step row has no task file")
        for step in sorted(files):
            node = files[step]
            node.status = steps.get(step, "")
            # Upper case first, as the dispatch check reads the same cell.
            node.complete = normalize_status(node.status.upper()) == "COMPLETE"
            session.tasks[step] = node.id
            self.graph.nodes[node.id] = node
        end = Node(session.end, session.id, "end", session.path, reads=set(), writes=set())
        if not session.tasks:  # no task file says what the session reads or writes
            end.reads = end.writes = None
        if session.numbers in self.statuses:
            end.status, end.complete = self.statuses[session.numbers]
        for tid in session.tasks.values():
            end.needs[tid] = "a session ends after each of its tasks"
        self.graph.nodes[end.id] = end
        if session.path is not None and not session.tasks:
            self.warn(f"{session.id}: no task file and no step row can be read")

    def task_files(self, session: _Session) -> dict[tuple[int, str], Node]:
        """Step key to node for each task file in the session folder."""
        own = _split_session_id(session.id)
        nodes: dict[tuple[int, str], Node] = {}
        for path in sorted(session.path.parent.glob("*.md")):
            if path.name.endswith(BLIND_PROMPT_SUFFIX):
                continue
            m = _FILE_ID_RE.match(path.name)
            by_name = _full_task_id(m.group(1)) if m else None
            text = self.read(path, m.group(1)) if by_name else self.quiet_read(path)
            header = ""
            if text is not None:
                words = header_field(text, "Task ID")[0].replace("`", "").replace("*", "").split()
                header = words[0] if words else ""
            by_header = _full_task_id(header)
            if by_header is None and not by_name:
                if header:  # else an Orchestration, a Recovery or a note: it states no task
                    self.warn(f"{session.id}: this task file is not in the graph, because its **Task ID:** header "
                              f"holds no task id: {header} in {path.name}")
                continue
            if text is not None and by_header is None:
                self.warn(f"{m.group(1)}: no task id in the **Task ID:** header of {path.name}: {header or 'none'}")
            trusted = by_header is not None
            if trusted and by_header[0] != own:
                other = self.sessions.get(by_header[0][1:])
                if other and other.path and other.path.parent == path.parent and _split_session_id(other.id) == by_header[0]:
                    continue  # two sessions share the folder, and the other one takes the file
                self.warn(f"{header}: the **Task ID:** header names another session than the folder: {path.name}")
                trusted = False
            step = by_header[1] if trusted else by_name[1] if by_name and by_name[0] == own else None
            if step is None:
                self.warn(f"{session.id}: this task file is not in the graph, because no id of this session names it: "
                          f"{path.name}")
                continue
            tid = header if trusted else f"{session.id}-{step[0]:02d}{step[1]}"
            if step in nodes:
                first = nodes[step]
                self.warn(f"{first.id}: two files hold this task id, {first.path.name} and {path.name}")
                self.force(first.id, "two files hold its task id")
                first.reads = first.writes = None
                self.texts.pop(first.id, None)
                continue
            node = nodes[step] = Node(tid, session.id, "task", path)
            if text is None:
                self.force(tid, "its file cannot be read")
                continue
            node.reads, node.writes = self.reads(text, path), self.writes(text)
            self.texts[tid] = text
            if not trusted:
                self.force(tid, "its Task ID header cannot be read")
        return nodes

    def quiet_read(self, path: Path) -> str | None:
        """The text of a file whose name holds no task id. The reader of an Orchestration or a
        Recovery reports its own error, so only another file adds a warning here."""
        if path.name.endswith((_ORCHESTRATION, "-Recovery.md")):
            return None
        return self.read(path, path.parent.name)

    # --- the paths ----------------------------------------------------------

    def writes(self, text: str) -> set[str] | None:
        found = write_targets(text)
        if not found:
            return set() if found is not None and declares_no_output(text) else None
        return {normalise_path(path) for path in found}

    def reads(self, text: str, task: Path) -> set[str] | None:
        """The paths of the File cells, and the ``Outputs/`` paths of the section."""
        found: set[str] = set()
        for row in parse_required_context(text):
            cell = _LINK_RE.sub(r"\1", row["file_cell"])
            spans = _CODE_SPAN_RE.findall(cell) or [cell.replace("*", "").strip(" <>")]
            named = set(filter(None, map(span_path, spans)))
            # The reader of an Output value also finds a later path of a span and a path outside one.
            named |= write_targets(f"**Output:** {cell}", keep_locators=True) or set()
            for path in sorted(named):
                if normalise_path(path).rsplit("/", 1)[-1] == task.name:
                    continue  # the row that names the task file itself
                found.add(self.path_text(path, task))
        if not found:
            return None
        return found | set(required_context_outputs(text) or [])

    def path_text(self, path: str, task: Path) -> str:
        """An existing file as its path from the project root, any other path as written."""
        live = resolve_context_path(path, task, self.root, self.project)
        if live is None:
            return normalise_path(path)
        live = Path(os.path.normpath(live))
        return live.relative_to(self.project).as_posix() if live.is_relative_to(self.project) else live.as_posix()

    # --- the needs ----------------------------------------------------------

    def read_headers(self, session: _Session) -> None:
        for tid in session.tasks.values():
            if tid in self.texts:
                self.read_depends(session, tid, self.texts[tid])

    def read_depends(self, session: _Session, tid: str, text: str) -> None:
        value, following = header_field(text, "Depends On")
        unread = []
        entries = depends_entries(value)
        full_ids_only = "(" not in value and all(_split_session_id(entry) or _full_task_id(entry) for entry in entries)
        if not value:
            unread.append(f"no value, and the next line reads: {following}" if following else "no line or no value")
        elif not entries and not _outside_brackets(value).strip(" ,;&"):
            unread.append(f"only a note: {value}")
        elif runs_on(following):
            unread.append(f"the value runs onto the next line: {value} / {following.strip()}")
        for entry in entries:
            producers = named_producers(entry, session.tasks)
            whole = None if producers else self.session_of(_split_session_id(_REMOTE_PREFIX_RE.sub("", entry)))
            if whole and whole.numbers < session.numbers and full_ids_only:
                # Its tasks too: a gate on an open step holds, also when the session already reads complete.
                for needed in (*whole.tasks.values(), whole.end):
                    self.need(tid, needed, f"the Depends On header names it: {entry}")
            elif not producers:
                unread.append(f"names no task: {entry}")
            for label, other, step in producers:
                needed = self.task_id(_split_session_id(other), step) if other else session.tasks.get(step)
                if needed is None:
                    unread.append(f"matches no task of the plan: {label} in {entry}")
                else:
                    self.need(tid, needed, f"the Depends On header names it: {entry}")
        if unread:
            self.warn(f"{tid}: cannot read the **Depends On:** header: {'; '.join(unread)}")
            self.force(tid, "its Depends On header cannot be read")

    def session_of(self, key: tuple[str, int, int] | None) -> _Session | None:
        session = self.sessions.get(key[1:]) if key else None
        return session if session and _split_session_id(session.id) == key else None

    def task_id(self, key: tuple[str, int, int], step: tuple[int, str]) -> str | None:
        session = self.session_of(key)
        return session.tasks.get(step) if session else None

    def read_prerequisite(self, session: _Session) -> None:
        """The needs of each task of the session, or of its end node when it has no task."""
        if session.path is None:
            self.wait_for_earlier(session, "a session with no folder stands after every earlier session")
            return
        text = self.read(session.path, session.id)
        if text is None:
            self.wait_for_earlier(session, "the Prerequisite line cannot be read")
            return
        if self.statuses.get(session.numbers) is None:
            end = self.graph.nodes[session.end]
            end.status = header_field(text, "Status")[0]
            end.complete = self.reads_complete(session, end.status)
        self.read_line(session, *header_field(text, "Prerequisite"), _beside_prerequisite(text))

    @staticmethod
    def holders(session: _Session) -> list[str]:
        return list(session.tasks.values()) or [session.end]

    def wait_for_earlier(self, session: _Session, reason: str) -> None:
        for holder in self.holders(session):
            for other in self.before(session):
                self.fall_back(holder, other.end, reason)

    def read_line(self, session: _Session, value: str, following: str, beside_it: str = "") -> None:
        """The needs of one Prerequisite value. ``following`` is the line after it, and ``beside_it`` is
        other text of the header block that adds to it."""
        if beside_it:
            value = f"{value} / {beside_it}"
        text = value.replace("`", "").replace("**", "").strip()
        named = self.named_sessions(session, text)
        if beside_it:
            unread = f"the header block holds a second line for it: {value}"
        elif not text:
            unread = f"no value, and the next line reads: {following}" if following else "no line or no value"
        elif runs_on(following):
            unread = f"the value runs onto the next line: {value} / {following.strip()}"
        elif none := re.match(r"none\b", text, re.IGNORECASE):
            if _NAMED_AFTER_NONE_RE.search(text, none.end()):
                self.warn(f"{session.id}: the **Prerequisite:** line starts with none, so it gives no need, but it "
                          f"goes on to name a session or a sprint: {value}")
            return
        elif not _PLAIN_RE.fullmatch(text):
            unread = f"it holds more than names, status words and a plain note: {value}"
        else:
            unread = f"{'; '.join(named.lost)}: {value}" if named.lost else ""

        ends = {other.end: other for other in self.ordered()}
        later = [end for end in named.needs if ends[end].numbers > session.numbers]
        reason = f"the Prerequisite line names it: {value}"
        if unread:
            self.warn(f"{session.id}: cannot read the **Prerequisite:** line, so every earlier session holds this one: "
                      f"{unread}. Only the plain form is read: names of sessions or sprints joined by commas or `and`, "
                      "with COMPLETE and a short note in brackets")
            self.wait_for_earlier(session, "the Prerequisite line cannot be read")
            for holder in self.holders(session):
                self.later.setdefault(holder, {}).update(dict.fromkeys(later, reason))
            return
        beside = [end for end in named.beside if end not in named.needs]
        if named.own:
            self.warn(f"{session.id}: the **Prerequisite:** line names this session or its own sprint, which gives no "
                      f"need on this session or a later one of the sprint: {', '.join(named.own)} in {value}")
        if later:
            self.warn(f"{session.id}: waits for a later session, against the plan order, because its **Prerequisite:** "
                      f"line names {', '.join(ends[end].id for end in later)}: {value}")
        if beside:
            self.warn(f"{session.id}: the **Prerequisite:** line names one session of a sprint, and these other "
                      f"sessions of that sprint hold it too: {', '.join(ends[end].id for end in beside)} ({value})")
        for holder in self.holders(session):
            for end in named.needs:
                self.need(holder, end, reason)
            for end in beside:
                self.fall_back(holder, end, f"the Prerequisite line names another session of its sprint: {value}")

    def named_sessions(self, session: _Session, text: str) -> _Named:
        """What each name in the text stands for. In prose the names count for later sessions only."""
        named = _Named({}, {}, [], [])
        home = session.numbers[0]
        names = [(m, enumerated_sprints(m["sprints"] or "")) for m in _NAME_RE.finditer(text)]
        elsewhere = {number for m, listed in names
                     for number in (*listed, int(m["before"] or m["of"] or home))} - {home}
        for m, listed in names:
            for number in sorted(listed):
                if number == home:
                    named.own.append(f"Sprint {number:02d}")
                elif not any(numbers[0] == number for numbers in self.sessions):
                    named.lost.append(f"matches no session of the plan: Sprint {number:02d}")
                named.needs.update(self.whole_sprint(session, number))
            if listed:
                continue
            if m["bare"] and elsewhere:
                named.lost.append(f"does not say which sprint holds {m.group(0)}")
                continue
            if m["id"]:
                other = self.session_of(_split_session_id(m["id"]))
            else:
                sprint = int(m["before"] or m["of"] or home)
                other = self.sessions.get((sprint, int(m["beside"] or m["single"] or m["bare"])))
                if m["before"]:
                    named.beside.update(self.whole_sprint(session, sprint))
            if other is None:
                named.lost.append(f"matches no session of the plan: {m.group(0)}")
            elif other is session:
                named.own.append(m.group(0))
            else:
                named.needs[other.end] = None
        return named

    def whole_sprint(self, session: _Session, number: int) -> dict[str, None]:
        """The sessions of a sprint that ``session`` can wait for. In its own sprint these are the earlier ones."""
        return {other.end: None for other in self.ordered()
                if other.numbers[0] == number and (number != session.numbers[0] or other.numbers < session.numbers)}

    def read_registers(self) -> None:
        """The needs of the Contract Keys rows and the Consumes rows."""
        files: dict[str, str] = {}
        paths = [(path, None) for path in (plan_group_files(self.master) if self.master else [])]
        for sprint in sorted({numbers[0] for numbers in self.sessions}):
            folders = {s.path.parent.parent for s in self.sessions.values() if s.path and s.numbers[0] == sprint}
            plans = sorted(path for folder in folders for path in folder.glob("*-Sprint-Plan.md"))
            if folders and not plans:
                self.warn(f"Sprint-{sprint:02d}: no Sprint Plan, so no Consumes table is read")
            paths += [(path, sprint) for path in plans]
        for path, sprint in paths:
            # `find_sessions` has already named an unreadable file of the Master Plan.
            before = len(self.graph.warnings)
            text = self.read(path, path.name)
            if text is not None:
                files[path.relative_to(self.root).as_posix()] = text
                continue
            if sprint is None:
                del self.graph.warnings[before:]
            for session in self.ordered():
                if sprint is None or session.numbers[0] == sprint:
                    for tid in session.tasks.values():
                        self.force(tid, f"{path.name} cannot be read, so its rows are unknown")

        regular = set()
        prefixes = sorted({_SESSION_ID_RE.sub(r"\1", session.id) for session in self.sessions.values()})
        for abbrev in prefixes:
            for producer, consumer, source in register_pairs(files, abbrev):
                made, used = _full_task_id(producer), _full_task_id(consumer)
                regular.add((made, used))
                if made == used:
                    continue  # one task defines and uses the name, so nothing waits
                needed, holder = self.task_id(*made), self.task_id(*used)
                if holder is None:
                    self.warn(f"{source}: the consumer matches no task of the plan: {consumer}")
                elif needed is None:
                    self.warn(f"{holder}: {source}: the producer matches no task of the plan: {producer}")
                    self.force(holder, f"{source} names a producer that is not in the plan")
                else:
                    self.need(holder, needed, source)
        own = {prefix.casefold() for prefix in prefixes}
        for name, text in files.items():
            table = _KEYS_TABLE if MASTER_FILE_RE.search(name) else _CONSUMES_TABLE
            self.read_other_rows(name, text.split("\n"), table, regular, own)

    def read_other_rows(self, name: str, lines: list[str], table: tuple, regular: set, own: set[str]) -> None:
        """The rows `register_pairs` cannot read whole. Each task such a row names as a consumer is forced."""
        for line, columns, width in _register_rows(lines, table):
            cells = retried_cells(line, split_row_cells(line), width) if width else split_row_cells(line)
            short = columns is None or max(columns) >= len(cells)
            texts = [" ".join(cells)] * 2 if short else [cells[place] for place in columns]
            made, used = map(self.read_cell, texts)
            holders = [tid for task in used.tasks if (tid := self.task_id(*task))] + used.between
            for session in used.sessions:
                holders += list(session.tasks.values()) or [session.end]
            source = f"the {table[0][3:]} row {cells[0]} of {Path(name).name}"
            lost = [task for task in used.tasks if task[0][0] in own and not self.task_id(*task)]
            if not holders and not lost:
                if not used.tasks and _BARE_TASK_OR_SESSION_RE.search(texts[1]):
                    self.warn(f"{source}: the consumer names no task by its id, so the row holds nothing: {line}")
                continue  # no consumer is in the plan
            read = (
                not short and made.whole and not made.prose and used.whole and not made.sessions and not used.sessions
                and not any(step[1] for _key, step in made.tasks + used.tasks)
                and all((a, b) in regular for a in made.tasks for b in used.tasks if b[0][0] in own)
            )
            external = not made.tasks and not made.sessions and _EXTERNAL_RE.match(_outside_brackets(texts[0]))
            if read and made.tasks or external and not short:
                continue  # `register_pairs` read the row, or nothing in the plan makes the value
            self.warn(f"{source}: each task it names needs every earlier task, because its ids cannot be paired: {line}")
            for holder in holders:
                self.force(holder, f"{source} cannot be read")

    def read_cell(self, cell: str) -> _Cell:
        """The full task ids and the sessions of the plan that a register cell names."""
        tasks, sessions, between, whole, prose = [], [], [], True, False
        for entry in depends_entries(cell):
            seen = False
            for word in [entry, *entry.split()]:
                task = _full_task_id(word)
                key = _split_session_id(word)
                seen = seen or bool(task or key)
                if task and task not in tasks:
                    tasks.append(task)
                elif not task and key and (session := self.session_of(key)) and session not in sessions:
                    sessions.append(session)
            if seen or span_path(entry) or _EXTERNAL_RE.match(entry):
                continue
            prose = True
            if tasks and _CUT_ID_RE.match(entry):  # `-03` or `-02-03` after an id: any task of its sprint
                whole = False
                sessions += [session for session in self.ordered()
                             if session.numbers[0] == tasks[-1][0][1] and session not in sessions]
        text = cell.replace("`", "").replace("**", "")
        for m in _BARE_SESSION_RE.finditer(text):
            numbers = tuple(int(number) for number in re.findall(r"\d+", m.group(0)))
            if (session := self.sessions.get(numbers)) and session not in sessions:
                sessions.append(session)
        for first, last in register_cuts(cell):
            whole = False
            if first is None:
                continue
            session = self.session_of(_split_session_id(first) or _split_session_id(first.rsplit("-", 1)[0]))
            if session:  # with no last id, a short number may be any task of the session
                between += self.tasks_between(first, last) if last else session.tasks.values()
        if not tasks and not sessions:
            for number in sorted(enumerated_sprints(text)):
                sessions += [session for session in self.ordered() if session.numbers[0] == number]
        return _Cell(tasks, sessions, between, whole, prose)

    def tasks_between(self, first: str, last: str) -> list[str]:
        """The tasks from one named task or session to another, both included, in plan order."""
        places = []
        for text in (first, last):
            task = _full_task_id(text)
            key = task[0] if task else _split_session_id(text)
            places.append((key[1:], task[1] if task else None))
        (low, low_step), (high, high_step) = places
        return [
            tid for session in self.ordered() for step, tid in session.tasks.items()
            if (session.numbers, step) >= (low, low_step or (0, ""))
            and (session.numbers < high or session.numbers == high and (high_step is None or step <= high_step))
        ]

    def add_signoffs(self) -> None:
        for session in self.ordered():
            for tid in session.tasks.values():
                if not any(path.endswith(_SIGNOFF) for path in self.graph.nodes[tid].writes or ()):
                    continue
                for other in self.ordered():
                    if other.numbers[0] == session.numbers[0] and other is not session:
                        self.need(tid, other.end, "a sprint signoff stands after every other session of its sprint")

    def add_forced(self) -> None:
        """Each node of `forced` needs every earlier task, and the end of each earlier session with no task."""
        earlier: list[str] = []
        for session in self.ordered():
            for node in [*session.tasks.values(), session.end]:
                if node in self.forced:
                    for needed in earlier:
                        self.fall_back(node, needed, self.forced[node])
                if node != session.end or not session.tasks:
                    earlier.append(node)

    def warn_circles(self) -> None:
        """One warning for each set of nodes that wait for each other by needs the plan states."""
        nodes = self.graph.nodes
        dependents = _dependents(self.graph)
        needs = {nid: list(node.needs) for nid, node in nodes.items()}
        seen: set[str] = set()
        for nid in nodes:
            if nid in seen:
                continue
            members = _reached(nid, dependents) & _reached(nid, needs)
            seen |= members
            if members:
                self.warn("the needs that the plan states form a circle, so its open members can wait for each other for "
                          f"good: {', '.join(other for other in nodes if other in members)}")

    def add_later(self) -> None:
        """Add the needs on later sessions that prose names, each unless it closes a circle."""
        added, left_out = self.add_open(self.later)
        for (session, reason, targets), holders in added.items():
            self.warn(f"{session}: {', '.join(holders)} wait for {', '.join(targets)} of a later session, against the "
                      f"plan order ({reason})")
        for (session, reason, targets), holders in left_out.items():
            self.warn(f"{session}: no need of {', '.join(holders)} is added on {', '.join(targets)}, because each of "
                      f"these later sessions already waits for this one, directly or through others ({reason})")

    def add_fallbacks(self) -> None:
        """Add the needs for text that cannot be read, each unless it closes a circle."""
        _added, left_out = self.add_open(self.fallbacks)
        for (_session, reason, targets), holders in left_out.items():
            self.warn(f"{', '.join(holders)}: {reason}, but no need is added on {', '.join(targets)}, because each of "
                      "these already waits for it, directly or through others")

    def add_open(self, wanted: dict[str, dict[str, str]]) -> tuple[dict, dict]:
        """Add each wanted need, in plan order, unless its target already waits for the node.

        It returns the needs it added and the needs it left out, each as (session, reason, targets)
        -> the nodes. A need of a node adds nothing to the nodes that wait for it, so one walk per
        node is enough. The next node's walk sees the needs that stand by then.
        """
        dependents = _dependents(self.graph)
        added: dict[tuple, list[str]] = {}
        left_out: dict[tuple, list[str]] = {}
        for nid, node in self.graph.nodes.items():
            missing = {needed: why for needed, why in wanted.get(nid, {}).items() if needed not in node.needs}
            if not missing:
                continue
            waiting = _reached(nid, dependents)
            for result, closes in ((added, False), (left_out, True)):
                by_reason: dict[str, list[str]] = {}
                for needed, reason in missing.items():
                    if (needed in waiting) is closes:
                        by_reason.setdefault(reason, []).append(needed)
                        if not closes:
                            self.need(nid, needed, reason)
                            dependents.setdefault(needed, []).append(nid)
                for reason, targets in by_reason.items():
                    result.setdefault((node.session, reason, tuple(targets)), []).append(nid)
        return added, left_out


def _dependents(graph: PlanGraph) -> dict[str, list[str]]:
    """Node id -> the nodes that need it."""
    found: dict[str, list[str]] = {}
    for node in graph.nodes.values():
        for needed in node.needs:
            found.setdefault(needed, []).append(node.id)
    return found


def _reached(start: str, edges: dict[str, list[str]]) -> set[str]:
    """Every node that one or more edges lead to. The start is in it only when a circle leads back."""
    found: set[str] = set()
    todo = list(edges.get(start, ()))
    while todo:
        nid = todo.pop()
        if nid not in found:
            found.add(nid)
            todo += edges.get(nid, ())
    return found


def load_graph(plan_root, *, project_root=None) -> PlanGraph:
    """The graph of the plan in ``plan_root``. Only a folder that cannot be listed raises.

    ``project_root`` resolves the paths of Required Context. Its default is the nearest folder
    from ``plan_root`` upward that holds ``.git``, else ``plan_root`` itself.
    """
    root = Path(plan_root).resolve()
    if project_root is None:
        project = next((folder for folder in (root, *root.parents) if (folder / ".git").exists()), root)
    else:
        project = Path(project_root).resolve()
    return _Loader(root, project).load()


def _path_edge(first: Node, later: Node) -> bool:
    """Whether a held ``first`` holds ``later`` over a path. Paths that cannot be known count as shared."""
    if first.writes is None:
        return True
    return _touches(later, first.writes)


def _touches(node: Node, paths: set[str]) -> bool:
    if not paths:
        return False
    if node.reads is None or node.writes is None:
        return True
    return any(_meet(a, b) for a in paths for b in node.reads | node.writes)


@cache
def _spellings(path: str) -> tuple[str, ...]:
    """The forms of a path to compare: no leading ``../``, no line number or anchor, one case, each
    choice of ``{a,b}`` by itself, and a last part with no extension also as a folder."""
    path = _ANCHOR_RE.sub(r"\1", path)
    if "/../" in path.lstrip("./"):
        path = posixpath.normpath(path) + ("/" if path.endswith("/") else "")
    path = _RELATIVE_RE.sub("", path).casefold()
    forms, done = [path], []
    while forms:
        form = forms.pop()
        choice = _CHOICE_RE.search(form)
        if choice and len(forms) + len(done) < _MOST_CHOICES:
            forms += [form[:choice.start()] + part.strip() + form[choice.end():] for part in choice.group(1).split(",")]
            continue
        done.append(form)
        last = form.rsplit("/", 1)[-1]
        if last and "." not in last and not _WILD_RE.search(last):
            done.append(f"{form}/")
    # The parser that skips the folder of the reports knows it by this one case.
    return tuple(re.sub(r"(\A|/)outputs/\Z", r"\1Outputs/", form) or "**" for form in done)


@cache
def _meet(first: str, second: str) -> bool:
    """Whether two paths can name one file. A wildcard or a placeholder meets each path it can stand for."""
    for a in _spellings(first):
        for b in _spellings(second):
            wild_a, wild_b = _WILD_RE.search(a), _WILD_RE.search(b)
            if not wild_a and not wild_b:
                met = bool(shared_writes({a}, {b}))
            elif wild_a and wild_b:
                met = _patterns_meet(a, b)
            else:
                met = _pattern_meets(a, b) if wild_a else _pattern_meets(b, a)
            if met:
                return True
    return False


def _climb_and_rest(path: str) -> tuple[int, str]:
    """The length of the leading ``../`` parts, and what follows them in lower case. The root itself has no rest."""
    path = posixpath.normpath(path)
    climb = re.match(r"(?:\.\./)*", f"{path}/").end()
    return climb, "" if path == "." else path[climb:].casefold()


def real_name_starts(entry: str) -> list[str]:
    """The starts of a held path that hold the characters of a wildcard, the longest one first.

    Each one can be the name of a real file or folder, such as `app/[id]/page.tsx` and `app/[id]` of the entry
    `app/[id]/page.tsx:42`.
    """
    parts = _ANCHOR_RE.sub(r"\1", entry).rstrip("/").split("/")
    starts = ["/".join(parts[:count]) for count in range(len(parts), 0, -1)]
    return [start for start in starts if _WILD_RE.search(start)]


def covers(entry: str, path: str, literal: bool = False) -> bool:
    """Whether the held path ``entry`` covers the concrete file ``path``. Both are relative to one root.

    With ``literal``, the entry is the name of a real file or folder, and no part of it is a wildcard.

    An entry covers itself and everything below it. A wildcard, a choice in braces and the case of a
    letter mean what they mean in ``_meet``. The difference is the anchor: ``_meet`` lets a path leave
    out its first folders, so there ``docs/a.md`` meets ``other/docs/a.md``. Here both names start at
    the root, so that entry does not cover that file.
    """
    if not entry.strip():
        return False
    climbs, rests = zip(*map(_climb_and_rest, (entry, path)), strict=True)
    if not rests[0]:  # the root itself, or a folder above it
        return climbs[1] <= climbs[0]
    if climbs[0] != climbs[1]:
        return False
    if f"{rests[1]}/".startswith(f"{rests[0]}/"):
        return True
    if literal:
        return False
    if rests[0].startswith("~/"):  # the home folder of the user, which `_spellings` would cut off
        return False
    for form in _spellings(rests[0] + ("/" if entry.endswith("/") else "")):
        name = form.rstrip("/").casefold()
        folder = form.endswith("/") or not _WILD_RE.search(name.rsplit("/", 1)[-1])
        if re.fullmatch(_pattern(name) + ("(?:/.*)?" if folder else ""), rests[1]):
            return True
    return False


def fixed_folder(entry: str) -> str:
    """The part of a held path that holds no wildcard: its folder before the first one, or all of it."""
    wild = _WILD_RE.search(entry)
    return entry if wild is None else entry[:wild.start()].rpartition("/")[0] or "."


def reaches(entry: str, folder: str) -> bool:
    """Whether the held path ``entry`` can cover something below ``folder``. Both are relative to one root.

    A search for held files enters such a folder and no other one. ``covers`` says what the entry covers.
    """
    if not entry.strip():
        return False
    (climb, rest), (folder_climb, names) = map(_climb_and_rest, (entry, folder))
    if not rest:  # the root itself, or a folder above it
        return folder_climb <= climb
    if not names:
        return folder_climb >= climb
    if folder_climb != climb:
        return False
    if f"{names}/".startswith(f"{rest}/"):
        return True
    parts = names.split("/")
    for form in _spellings(rest + ("/" if entry.endswith("/") else "")):
        form = form.casefold()
        # From a wildcard that may hold a slash on, the entry reaches any depth.
        wide = next((m.start() for m in _WILD_RE.finditer(form) if m.group(0) not in ("*", "?")), None)
        folders = form[:wide].split("/")[:-1]
        if len(parts) > len(folders) and wide is None and not form.endswith("/"):
            continue
        if all(re.fullmatch(_pattern(name), part) for name, part in zip(folders, parts, strict=False)):
            return True
    return False


def _pattern(path: str) -> str:
    """``path`` as a regular expression. One star stays in its folder. A placeholder may hold a slash."""
    out, at = "", 0
    for m in _WILD_RE.finditer(path):
        token = m.group(0)
        out += re.escape(path[at:m.start()])
        out += "(?:.*/)?" if token == "**/" else "[^/]*" if token in ("*", "?") else ".*"
        at = m.end()
    return out + re.escape(path[at:]) + (".*" if path.endswith("/") else "")


def _pattern_meets(pattern: str, path: str) -> bool:
    if path.endswith("/"):
        return path != "Outputs/" and not path.endswith("/Outputs/") and _patterns_meet(pattern, f"{path}**")
    if re.search(rf"(?:\A|/){_pattern(pattern)}\Z", path):
        return True
    # The path may leave out the first folders of the pattern, as a relative path does.
    while "/" in pattern:
        pattern = pattern.split("/", 1)[1]
        if pattern and not pattern.startswith("**") and re.fullmatch(_pattern(pattern), path):
            return True
    return False


def _patterns_meet(first: str, second: str) -> bool:
    """Whether the text before the first wildcard and the text after the last one agree."""
    heads, tails = [], []
    for path in (first, second):
        marks = list(_WILD_RE.finditer(path))
        heads.append(path[:marks[0].start()])
        tails.append("" if path.endswith("/") else path[marks[-1].end():])
    if not (tails[0].endswith(tails[1]) or tails[1].endswith(tails[0])):
        return False
    for a, b in (heads, heads[::-1]):
        starts = [0, *(m.end() for m in re.finditer("/", a) if m.end() < len(a))]
        if not a or any(a[i:].startswith(b) or b.startswith(a[i:]) for i in starts):
            return True
    return False


def held_closure(graph: PlanGraph, starts, *, paths=(), through_complete=False) -> set[str]:
    """The ids of every open node that is in ``starts`` or downstream of it.

    ``paths`` holds the held paths of a gate at a session's end: each task later than the first
    start that reads or writes one is a start too. A complete node is never in the result and
    stops the walk, unless ``through_complete`` is true.
    """
    nodes = graph.nodes
    order = {nid: place for place, nid in enumerate(nodes)}
    tasks = [node for node in nodes.values() if node.kind == "task"]
    dependents = _dependents(graph)
    todo = [nodes[nid].id for nid in starts]
    held_paths = {normalise_path(str(path)) for path in paths}
    if todo and held_paths:
        first = min(order[nid] for nid in todo)
        todo += [task.id for task in tasks if order[task.id] > first and _touches(task, held_paths)]
    found: set[str] = set()
    while todo:
        node = nodes[todo.pop()]
        if node.id in found or (node.complete and not through_complete):
            continue
        found.add(node.id)
        todo += dependents.get(node.id, [])
        if node.kind == "task" or node.writes is None:  # or the end of a session with no task file
            todo += [task.id for task in tasks
                     if order[task.id] > order[node.id] and task.id not in found and _path_edge(node, task)]
    return found


def runnable_tasks(graph: PlanGraph, session: str, held) -> TaskLists:
    """The tasks of ``session`` in four lists. A path edge is no reason to wait.

    A needed task of another session that reads complete is no reason either, also when its own step row
    reads otherwise. The session row decides, or the later task would wait for that step for good.
    """
    if f"{session}-END" not in graph.nodes:
        raise KeyError(session)

    def is_done(nid: str) -> bool:
        node = graph.nodes[nid]
        return node.complete or (node.session != session and graph.nodes[f"{node.session}-END"].complete)

    lists = TaskLists([], [], [], [])
    for node in graph.nodes.values():
        if node.session != session or node.kind != "task":
            continue
        if node.complete:
            lists.complete.append(node.id)
        elif node.id in held:
            lists.held.append(node.id)
        elif all(map(is_done, node.needs)):
            lists.runnable.append(node.id)
        else:
            lists.waiting.append(node.id)
    return lists


def held_sessions(graph: PlanGraph, held) -> list[tuple[int, int]]:
    """``(sprint, session)`` of each session that is not complete and whose open nodes are all held."""
    out = []
    for end in graph.nodes.values():
        if end.kind != "end" or end.complete:
            continue
        if all(node.id in held for node in graph.nodes.values() if node.session == end.session and not node.complete):
            out.append(_split_session_id(end.session)[1:])
    return out
